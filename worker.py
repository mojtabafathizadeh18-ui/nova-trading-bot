"""NOVA persistent PAPER-trading worker. Public market data only; never places orders."""
import json
import logging
import os
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API_BASE = os.getenv("NOBITEX_API_BASE", "https://apiv2.nobitex.ir").rstrip("/")
DATABASE_PATH = os.getenv("NOVA_DB_PATH", "data/nova.sqlite3")
POLL_SECONDS = max(10, int(os.getenv("NOVA_POLL_SECONDS", "20")))
INITIAL_CASH = float(os.getenv("NOVA_INITIAL_TOMAN", "10000000")) * 10
MARKETS = {"BTC": "BTCIRT", "ETH": "ETHIRT", "XRP": "XRPIRT"}
RISK_PER_TRADE = 0.005
DAILY_LOSS_LIMIT = 0.01
STOP_DISTANCE = 0.015
TAKE_PROFIT_DISTANCE = 0.03
FEE_RATE = 0.001
COOLDOWN_SECONDS = 300
MIN_NOTIONAL = 100000
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nova.paper")
indicator_cache = {}
last_indicator_fetch = 0.0


def utc_now():
    return datetime.now(timezone.utc)


def connect_db():
    folder = os.path.dirname(DATABASE_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS market_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, market TEXT NOT NULL,
        observed_at TEXT NOT NULL, best_bid REAL NOT NULL, best_ask REAL NOT NULL,
        mid_price REAL NOT NULL, spread REAL NOT NULL, source TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_market_time ON market_snapshots(market, observed_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS paper_account (
        id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL, initial_cash REAL NOT NULL,
        position_json TEXT, day TEXT NOT NULL, day_start_equity REAL NOT NULL,
        last_entry TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS paper_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, opened TEXT NOT NULL, closed TEXT NOT NULL,
        market TEXT NOT NULL, entry REAL NOT NULL, exit REAL NOT NULL, qty REAL NOT NULL,
        fees REAL NOT NULL, net REAL NOT NULL, reason TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS worker_cycles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL,
        markets_ok INTEGER NOT NULL, equity REAL, daily_pnl REAL, note TEXT)""")
    conn.execute("INSERT OR IGNORE INTO paper_account VALUES (1, ?, ?, NULL, ?, ?, NULL)",
                 (INITIAL_CASH, INITIAL_CASH, utc_now().date().isoformat(), INITIAL_CASH))
    conn.commit()
    return conn


def api_get(path, params=None, timeout=8):
    query = urllib.parse.urlencode(params or {})
    url = f"{API_BASE}{path}" + (f"?{query}" if query else "")
    request = urllib.request.Request(url, headers={
        "User-Agent": "NOVA-Paper-Trading-Worker/3.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_books():
    payload = api_get("/v3/orderbook/all", timeout=10)
    if payload.get("status") != "ok":
        raise RuntimeError(f"Orderbook status: {payload.get('status')}")
    result = {}
    for symbol, market in MARKETS.items():
        book = payload.get(market) or {}
        bids, asks = book.get("bids") or [], book.get("asks") or []
        if not bids or not asks:
            continue
        bid = max(float(x[0]) for x in bids)
        ask = min(float(x[0]) for x in asks)
        if bid > 0 and ask >= bid:
            result[symbol] = {"market": market, "bid": bid, "ask": ask}
    return result


def ema(values, period):
    alpha = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


def compute_indicator(market):
    now = int(time.time())
    payload = api_get("/market/udf/history", {
        "symbol": market, "resolution": "15",
        "from": now - 160 * 15 * 60, "to": now,
    }, timeout=8)
    if payload.get("s") != "ok":
        raise RuntimeError(f"OHLC status: {payload.get('s', 'unknown')}")
    closes = [float(x) for x in payload.get("c", []) if x is not None]
    # Drop the latest candle because it may still be forming.
    closes = closes[:-1]
    if len(closes) < 60:
        raise ValueError(f"Not enough completed candles: {len(closes)}")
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
    signal = "صعودی" if e20 > e50 and 50 <= rsi < 70 else (
        "نزولی" if e20 < e50 and 30 < rsi <= 50 else "انتظار")
    return {"ema20": e20, "ema50": e50, "rsi": rsi, "signal": signal}


def refresh_indicators():
    global indicator_cache, last_indicator_fetch
    now = time.monotonic()
    if now - last_indicator_fetch < 60:
        return indicator_cache
    fresh = {}
    errors = []
    for symbol, market in MARKETS.items():
        try:
            fresh[symbol] = compute_indicator(market)
        except Exception as exc:
            errors.append(f"{market}: {type(exc).__name__}: {exc}")
    last_indicator_fetch = now
    # Never reuse old signals after a failed/partial refresh.
    indicator_cache = fresh
    if errors:
        log.warning("Candle analysis incomplete: %s", " | ".join(errors))
    return fresh


def load_account(conn):
    row = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
    return dict(row)


def save_account(conn, account):
    conn.execute("""UPDATE paper_account SET cash=?, position_json=?, day=?,
        day_start_equity=?, last_entry=? WHERE id=1""", (
        account["cash"], json.dumps(account["position"]) if account["position"] else None,
        account["day"], account["day_start_equity"], account["last_entry"]))
    conn.commit()


def get_position(account):
    raw = account.get("position_json")
    return json.loads(raw) if raw else None


def last_known_bid(conn, market):
    row = conn.execute(
        "SELECT best_bid, observed_at FROM market_snapshots WHERE market=? ORDER BY id DESC LIMIT 1",
        (market,)).fetchone()
    if not row:
        return None, None
    return float(row["best_bid"]), row["observed_at"]


def trade_close(conn, account, position, exit_price, reason):
    exit_fee = position["qty"] * exit_price * FEE_RATE
    gross = position["qty"] * (exit_price - position["entry"])
    net = gross - position["entry_fee"] - exit_fee
    account["cash"] += position["qty"] * exit_price - exit_fee
    conn.execute("""INSERT INTO paper_trades
        (opened, closed, market, entry, exit, qty, fees, net, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
        position["opened"], utc_now().isoformat(timespec="seconds"),
        position["market"], position["entry"], exit_price, position["qty"],
        position["entry_fee"] + exit_fee, net, reason))
    account["position"] = None
    log.info("PAPER CLOSE %s reason=%s net=%.0f IRR", position["market"], reason, net)


def main():
    conn = connect_db()
    account = load_account(conn)
    account["position"] = get_position(account)
    log.info("NOVA PAPER worker v3 started; markets=%s interval=%ss initial_cash=%.0f IRR db=%s",
             ",".join(MARKETS.values()), POLL_SECONDS, account["initial_cash"], DATABASE_PATH)
    log.info("READ-ONLY exchange access. No real orders, account access, or withdrawals.")
    while True:
        started = time.monotonic()
        note = "ok"
        books = {}
        try:
            books = fetch_books()
            stamp = utc_now().isoformat(timespec="seconds")
            for symbol, book in books.items():
                bid, ask = book["bid"], book["ask"]
                conn.execute("""INSERT INTO market_snapshots
                    (market, observed_at, best_bid, best_ask, mid_price, spread, source)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (book["market"], stamp, bid, ask, (bid + ask) / 2,
                     ask - bid, "nobitex_public_all"))
                log.info("%s bid=%.0f ask=%.0f", book["market"], bid, ask)
            conn.commit()
        except Exception as exc:
            note = f"orderbook error: {type(exc).__name__}: {exc}"
            log.error(note)

        account = load_account(conn)
        account["position"] = get_position(account)
        today = utc_now().date().isoformat()
        position = account["position"]
        equity_before = account["cash"]
        if position:
            mark_bid = books.get(position["symbol"], {}).get("bid")
            if mark_bid is None:
                mark_bid, mark_time = last_known_bid(conn, position["market"])
                if mark_bid is not None:
                    note = f"{note}; using last-known {position['market']} price from {mark_time}"
            if mark_bid is not None:
                equity_before += position["qty"] * mark_bid
        if account["day"] != today:
            account["day"] = today
            account["day_start_equity"] = equity_before

        # Always evaluate exits from fresh bid prices, even if candles are unavailable.
        position = account["position"]
        if position and position["symbol"] in books:
            bid = books[position["symbol"]]["bid"]
            if bid <= position["stop"]:
                trade_close(conn, account, position, bid, "stop_loss")
            elif bid >= position["target"]:
                trade_close(conn, account, position, bid, "take_profit")

        indicators = {}
        if books:
            indicators = refresh_indicators()
        position = account["position"]
        market_value = 0.0
        unrealized = 0.0
        if position:
            bid = books.get(position["symbol"], {}).get("bid")
            if bid is None:
                bid, mark_time = last_known_bid(conn, position["market"])
                if bid is not None:
                    note = f"{note}; position valued with stale last-known price from {mark_time}"
            if bid is not None:
                market_value = position["qty"] * bid
                unrealized = position["qty"] * (bid - position["entry"]) - position["entry_fee"] - market_value * FEE_RATE
        equity = account["cash"] + market_value
        realized_today = conn.execute(
            "SELECT COALESCE(SUM(net),0) FROM paper_trades WHERE substr(closed,1,10)=?",
            (today,)).fetchone()[0]
        daily_pnl = realized_today + unrealized
        daily_limit = account["day_start_equity"] * DAILY_LOSS_LIMIT

        if account["position"] is None and books and indicators and daily_pnl > -daily_limit:
            eligible = [(s, v) for s, v in indicators.items()
                        if s in books and v["signal"] == "صعودی" and 50 <= v["rsi"] <= 65]
            last_entry = account["last_entry"]
            cooldown = False
            if last_entry:
                try:
                    cooldown = (utc_now() - datetime.fromisoformat(last_entry)).total_seconds() < COOLDOWN_SECONDS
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
                        "symbol": symbol, "market": books[symbol]["market"], "entry": ask,
                        "qty": qty, "entry_fee": fee, "stop": ask * (1 - STOP_DISTANCE),
                        "target": ask * (1 + TAKE_PROFIT_DISTANCE), "opened": opened}
                    account["last_entry"] = opened
                    log.info("PAPER OPEN %s entry=%.0f qty=%.8f stop=%.0f target=%.0f",
                             symbol, ask, qty, ask * (1 - STOP_DISTANCE), ask * (1 + TAKE_PROFIT_DISTANCE))
        elif daily_pnl <= -daily_limit:
            log.error("DAILY LOSS LIMIT reached: %.0f IRR; new entries blocked", daily_pnl)

        account["position"] = account.get("position")
        save_account(conn, account)
        conn.execute("""INSERT INTO worker_cycles
            (observed_at, markets_ok, equity, daily_pnl, note) VALUES (?, ?, ?, ?, ?)""",
            (utc_now().isoformat(timespec="seconds"), len(books), equity, daily_pnl, note))
        conn.commit()
        position = account["position"]
        log.info("PAPER STATUS cash=%.0f equity=%.0f daily_pnl=%.0f open_position=%s indicators=%s",
                 account["cash"], equity, daily_pnl,
                 position["market"] if position else "none", len(indicators))
        elapsed = time.monotonic() - started
        time.sleep(max(1, POLL_SECONDS - int(elapsed)))


if __name__ == "__main__":
    main()
