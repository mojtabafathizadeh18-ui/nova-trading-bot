"""Independent Toobit spot PAPER worker. Public market data only; never places orders."""
import json
import logging
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API_BASE = os.getenv("TOOBIT_API_BASE", "https://api.toobit.com").rstrip("/")
DB_PATH = os.getenv("TOOBIT_DB_PATH", "data/toobit_paper.sqlite3")
POLL_SECONDS = max(20, int(os.getenv("TOOBIT_POLL_SECONDS", "30")))
INITIAL_USDT = float(os.getenv("TOOBIT_INITIAL_USDT", "1000"))
MAX_MARKETS = max(3, min(20, int(os.getenv("TOOBIT_MAX_MARKETS", "10"))))
FEE_RATE = 0.001
RISK_PER_TRADE = 0.005
DAILY_LOSS_LIMIT = 0.01
STOP_DISTANCE = 0.015
TAKE_PROFIT_DISTANCE = 0.03
COOLDOWN_SECONDS = 300
MIN_NOTIONAL = 5.0
STABLE_BASES = {"USDT", "USDC", "BUSD", "FDUSD", "TUSD", "DAI", "USDE"}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR", "3L", "3S", "5L", "5S")

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nova.toobit.paper")
last_market_refresh = 0.0
market_symbols = []
indicator_cache = {}
last_indicator_refresh = 0.0


def utc_now():
    return datetime.now(timezone.utc)


def db_connect():
    folder = os.path.dirname(DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS account (
        id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL,
        initial_cash REAL NOT NULL, position_json TEXT, day TEXT NOT NULL,
        day_start_equity REAL NOT NULL, last_entry TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, opened TEXT NOT NULL,
        closed TEXT NOT NULL, symbol TEXT NOT NULL, entry REAL NOT NULL,
        exit REAL NOT NULL, qty REAL NOT NULL, fees REAL NOT NULL,
        net REAL NOT NULL, reason TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cycles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL,
        markets_ok INTEGER NOT NULL, equity REAL, daily_pnl REAL, note TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL,
        symbol TEXT NOT NULL, bid REAL NOT NULL, ask REAL NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_toobit_snapshots_symbol_id ON snapshots(symbol,id)")
    conn.execute("INSERT OR IGNORE INTO account VALUES (1, ?, ?, NULL, ?, ?, NULL)",
                 (INITIAL_USDT, INITIAL_USDT, utc_now().date().isoformat(), INITIAL_USDT))
    conn.commit()
    return conn


def api_get(path, params=None, timeout=10):
    query = urllib.parse.urlencode(params or {})
    url = API_BASE + path + (("?" + query) if query else "")
    req = urllib.request.Request(url, headers={
        "User-Agent": "NOVA-Toobit-Paper-Worker/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            reset_ms = exc.headers.get("X-Api-Limit-Reset-Timestamp")
            wait_seconds = 30
            if reset_ms:
                try:
                    wait_seconds = max(5, min(60, int(reset_ms) / 1000 - time.time()))
                except (TypeError, ValueError):
                    pass
            log.warning("Toobit rate limit (429); backing off for %.0f seconds", wait_seconds)
            time.sleep(wait_seconds)
        raise


def fetch_markets():
    global market_symbols, last_market_refresh
    now = time.monotonic()
    if market_symbols and now - last_market_refresh < 900:
        return market_symbols
    info = api_get("/api/v1/exchangeInfo")
    tickers = api_get("/quote/v1/ticker/24hr")
    if isinstance(info, dict):
        rows = info.get("symbols", [])
    else:
        rows = []
    allowed = set()
    for row in rows:
        symbol = str(row.get("symbol", "")).upper()
        base = str(row.get("baseAsset", "")).upper()
        quote = str(row.get("quoteAsset", "")).upper()
        status = str(row.get("status", "")).upper()
        if (quote == "USDT" and status == "TRADING" and symbol
                and base not in STABLE_BASES
                and not base.endswith(LEVERAGED_SUFFIXES)
                and re.fullmatch(r"[A-Z0-9]+", symbol)):
            allowed.add(symbol)
    ranked = []
    for row in tickers if isinstance(tickers, list) else []:
        symbol = str(row.get("s", "")).upper()
        if symbol in allowed:
            try:
                volume = float(row.get("qv", 0) or 0)
                if volume > 0:
                    ranked.append((volume, symbol))
            except (TypeError, ValueError):
                continue
    ranked.sort(reverse=True)
    market_symbols = [symbol for _, symbol in ranked[:MAX_MARKETS]]
    last_market_refresh = now
    if not market_symbols:
        raise RuntimeError("No eligible active USDT spot markets returned by exchangeInfo/ticker")
    log.info("Selected %d liquid USDT spot markets: %s",
             len(market_symbols), ",".join(market_symbols))
    return market_symbols


def fetch_books(symbols):
    rows = api_get("/quote/v1/ticker/bookTicker")
    wanted = set(symbols)
    result = {}
    for row in rows if isinstance(rows, list) else []:
        symbol = str(row.get("s", "")).upper()
        if symbol not in wanted:
            continue
        try:
            bid, ask = float(row["b"]), float(row["a"])
            if bid > 0 and ask >= bid:
                result[symbol] = {"bid": bid, "ask": ask}
        except (KeyError, TypeError, ValueError):
            continue
    return result


def ema(values, period):
    alpha = 2.0 / (period + 1)
    value = values[0]
    for item in values[1:]:
        value = alpha * item + (1 - alpha) * value
    return value


def fetch_indicator(symbol):
    rows = api_get("/quote/v1/klines", {
        "symbol": symbol, "interval": "15m", "limit": 100
    })
    closes = [float(row[4]) for row in rows if len(row) > 4]
    # Exclude the still-forming candle.
    closes = closes[:-1]
    if len(closes) < 60:
        raise ValueError("Not enough completed 15m candles")
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:14]) / 14
    avg_loss = sum(losses[:14]) / 14
    for i in range(14, len(gains)):
        avg_gain = (avg_gain * 13 + gains[i]) / 14
        avg_loss = (avg_loss * 13 + losses[i]) / 14
    rsi = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    e20, e50 = ema(closes, 20), ema(closes, 50)
    signal = "bullish" if e20 > e50 and 50 <= rsi < 70 else (
        "bearish" if e20 < e50 and 30 < rsi <= 50 else "wait")
    return {"ema20": e20, "ema50": e50, "rsi": rsi, "signal": signal}


def refresh_indicators(symbols):
    global indicator_cache, last_indicator_refresh
    now = time.monotonic()
    if now - last_indicator_refresh < 60:
        return indicator_cache
    fresh = {}
    errors = []
    # Keep request volume bounded; market ranking is by 24h USDT quote volume.
    for symbol in symbols:
        try:
            fresh[symbol] = fetch_indicator(symbol)
        except Exception as exc:
            errors.append(symbol + ": " + type(exc).__name__ + ": " + str(exc))
    last_indicator_refresh = now
    # Clear stale signals after any refresh, including partial failures.
    indicator_cache = fresh
    if errors:
        log.warning("Candle analysis incomplete: %s", " | ".join(errors[:8]))
    return fresh


def load_account(conn):
    row = conn.execute("SELECT * FROM account WHERE id=1").fetchone()
    account = dict(row)
    account["position"] = json.loads(account["position_json"]) if account["position_json"] else None
    return account


def save_account(conn, account):
    conn.execute("""UPDATE account SET cash=?, position_json=?, day=?,
        day_start_equity=?, last_entry=? WHERE id=1""", (
        account["cash"], json.dumps(account["position"]) if account["position"] else None,
        account["day"], account["day_start_equity"], account["last_entry"]))
    conn.commit()


def last_bid(conn, symbol):
    row = conn.execute(
        "SELECT bid, observed_at FROM snapshots WHERE symbol=? ORDER BY id DESC LIMIT 1",
        (symbol,)).fetchone()
    return (float(row["bid"]), row["observed_at"]) if row else (None, None)


def close_position(conn, account, position, price, reason):
    exit_fee = position["qty"] * price * FEE_RATE
    gross = position["qty"] * (price - position["entry"])
    net = gross - position["entry_fee"] - exit_fee
    account["cash"] += position["qty"] * price - exit_fee
    conn.execute("""INSERT INTO trades
        (opened,closed,symbol,entry,exit,qty,fees,net,reason)
        VALUES (?,?,?,?,?,?,?,?,?)""", (
        position["opened"], utc_now().isoformat(timespec="seconds"),
        position["symbol"], position["entry"], price, position["qty"],
        position["entry_fee"] + exit_fee, net, reason))
    account["position"] = None
    log.info("PAPER CLOSE %s reason=%s net=%.4f USDT", position["symbol"], reason, net)


def main():
    conn = db_connect()
    account = load_account(conn)
    log.info("NOVA TOOBIT PAPER worker started; poll=%ss initial_cash=%.2f USDT db=%s",
             POLL_SECONDS, account["initial_cash"], DB_PATH)
    log.info("PUBLIC MARKET DATA ONLY. No account keys, orders, leverage, or withdrawals.")
    while True:
        started = time.monotonic()
        note = "ok"
        books = {}
        symbols = []
        try:
            symbols = fetch_markets()
            books = fetch_books(symbols)
            stamp = utc_now().isoformat(timespec="seconds")
            for symbol, book in books.items():
                conn.execute("INSERT INTO snapshots(observed_at,symbol,bid,ask) VALUES(?,?,?,?)",
                             (stamp, symbol, book["bid"], book["ask"]))
                log.info("%s bid=%.8g ask=%.8g", symbol, book["bid"], book["ask"])
            conn.commit()
        except Exception as exc:
            note = "market data error: " + type(exc).__name__ + ": " + str(exc)
            log.error(note)

        account = load_account(conn)
        today = utc_now().date().isoformat()
        position = account["position"]

        # A position is valued and managed only with a bid from this cycle.
        # Last-known snapshots are diagnostic only and are never treated as live prices.
        fresh_position_bid = (
            books.get(position["symbol"], {}).get("bid") if position else None
        )
        if position and fresh_position_bid is None:
            _, last_time = last_bid(conn, position["symbol"])
            note += "; OPEN POSITION MARK UNAVAILABLE"
            if last_time:
                note += " (last snapshot " + str(last_time) + ")"

        # Exits require a fresh bid; stale prices never trigger exits.
        if position and fresh_position_bid is not None:
            if fresh_position_bid <= position["stop"]:
                close_position(conn, account, position, fresh_position_bid, "stop_loss")
            elif fresh_position_bid >= position["target"]:
                close_position(conn, account, position, fresh_position_bid, "take_profit")

        indicators = refresh_indicators(symbols) if books and symbols else {}
        position = account["position"]
        mark = books.get(position["symbol"], {}).get("bid") if position else None
        mark_is_fresh = (position is None) or (mark is not None)
        market_value = position["qty"] * mark if position and mark is not None else 0.0
        unrealized = 0.0
        if position and mark is not None:
            unrealized = (position["qty"] * (mark - position["entry"])
                          - position["entry_fee"] - market_value * FEE_RATE)

        # Do not publish a fabricated cash-only equity while an open position
        # has no current bid. SQLite cycle fields are nullable by design.
        equity = account["cash"] + market_value if mark_is_fresh else None
        realized_today = conn.execute(
            "SELECT COALESCE(SUM(net),0) FROM trades WHERE substr(closed,1,10)=?",
            (today,)).fetchone()[0]
        daily_pnl = (realized_today + unrealized) if mark_is_fresh else None

        # Roll the daily baseline only when the account can be valued reliably.
        if account["day"] != today and equity is not None:
            account["day"] = today
            account["day_start_equity"] = equity
        daily_limit = account["day_start_equity"] * DAILY_LOSS_LIMIT

        if (account["position"] is None and books and indicators
                and daily_pnl is not None and daily_pnl > -daily_limit):
            eligible = [(s, v) for s, v in indicators.items()
                        if s in books and v["signal"] == "bullish" and 50 <= v["rsi"] <= 65]
            cooldown = False
            if account["last_entry"]:
                try:
                    cooldown = (utc_now() - datetime.fromisoformat(account["last_entry"])).total_seconds() < COOLDOWN_SECONDS
                except ValueError:
                    pass
            if eligible and not cooldown:
                symbol, ind = max(eligible, key=lambda x: x[1]["ema20"] / x[1]["ema50"] - 1)
                ask = books[symbol]["ask"]
                risk_budget = equity * RISK_PER_TRADE
                qty = min(risk_budget / (ask * STOP_DISTANCE),
                          account["cash"] / (ask * (1 + FEE_RATE)))
                notional = qty * ask
                if qty > 0 and notional >= MIN_NOTIONAL:
                    fee = notional * FEE_RATE
                    opened = utc_now().isoformat(timespec="seconds")
                    account["cash"] -= notional + fee
                    account["position"] = {
                        "symbol": symbol, "entry": ask, "qty": qty,
                        "entry_fee": fee, "stop": ask * (1 - STOP_DISTANCE),
                        "target": ask * (1 + TAKE_PROFIT_DISTANCE), "opened": opened}
                    account["last_entry"] = opened
                    log.info("PAPER OPEN %s entry=%.8g qty=%.8g stop=%.8g target=%.8g",
                             symbol, ask, qty, ask * (1 - STOP_DISTANCE), ask * (1 + TAKE_PROFIT_DISTANCE))
        elif daily_pnl is not None and daily_pnl <= -daily_limit:
            log.error("DAILY LOSS LIMIT reached: %.4f USDT; new entries blocked", daily_pnl)
        elif daily_pnl is None:
            log.warning("Account equity unavailable because the open position has no fresh bid; entries blocked")

        save_account(conn, account)
        conn.execute("INSERT INTO cycles(observed_at,markets_ok,equity,daily_pnl,note) VALUES(?,?,?,?,?)",
                     (utc_now().isoformat(timespec="seconds"), len(books), equity, daily_pnl, note))
        conn.commit()
        position = account["position"]
        equity_text = "unavailable" if equity is None else "%.4f" % equity
        pnl_text = "unavailable" if daily_pnl is None else "%.4f" % daily_pnl
        log.info("PAPER STATUS cash=%.4f equity=%s daily_pnl=%s open_position=%s markets=%d indicators=%d",
                 account["cash"], equity_text, pnl_text,
                 position["symbol"] if position else "none", len(books), len(indicators))
        elapsed = time.monotonic() - started
        time.sleep(max(1, POLL_SECONDS - int(elapsed)))


if __name__ == "__main__":
    main()
