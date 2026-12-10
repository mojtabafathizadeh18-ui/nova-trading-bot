"""Independent PAPER-only gold worker for Iran 18K gold and global XAU/USD.
Public price feeds only. No broker connection, real orders, leverage, or withdrawals.
"""
import json
import logging
import os
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

TALASANJ_KEY = os.getenv("TALASANJ_KEY", "").strip()
TALASANJ_BASE = "https://talasanj.info/api/v1"
XAUS_BASE = "https://xaus.com/api/v1"
DB_PATH = os.getenv("GOLD_DB_PATH", "data/gold_paper.sqlite3")
POLL_SECONDS = max(60, int(os.getenv("GOLD_POLL_SECONDS", "120")))
IRAN_INITIAL_TOMAN = float(os.getenv("GOLD_IRAN_INITIAL_TOMAN", "10000000"))
XAU_INITIAL_USD = float(os.getenv("GOLD_XAU_INITIAL_USD", "1000"))
FEE_RATE = 0.001
RISK_PER_TRADE = 0.005
DAILY_LOSS_LIMIT = 0.01
STOP_DISTANCE = 0.015
TAKE_PROFIT_DISTANCE = 0.03
COOLDOWN_SECONDS = 900
MAX_PRICE_AGE_SECONDS = 180

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nova.gold.paper")


def now_utc():
    return datetime.now(timezone.utc)


def get_json(url, headers=None, timeout=15):
    request = urllib.request.Request(url, headers={
        "User-Agent": "NOVA-Gold-Paper-Worker/1.0", "Accept": "application/json",
        **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def talasanj_get(path, params=None):
    if not TALASANJ_KEY:
        raise RuntimeError("Iran gold feed needs TALASANJ_KEY; see setup instructions in README")
    query = urllib.parse.urlencode(params or {})
    headers = {"Authorization": "Bearer " + TALASANJ_KEY,
               "X-Client-Name": "NOVA-Gold-Paper",
               "X-Client-Url": "https://github.com/mojtabafathizadeh18-ui/nova-trading-bot"}
    return get_json(TALASANJ_BASE + path + (("?" + query) if query else ""), headers)


def ema(values, period):
    alpha = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


def indicator(closes):
    closes = [float(x) for x in closes if x is not None]
    if len(closes) < 60:
        raise ValueError("At least 60 completed candles/points are required")
    # Ignore the latest potentially incomplete point.
    closes = closes[:-1]
    if len(closes) < 60:
        raise ValueError("Not enough completed observations after excluding latest point")
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains, losses = [max(x, 0.0) for x in changes], [max(-x, 0.0) for x in changes]
    avg_gain, avg_loss = sum(gains[:14]) / 14, sum(losses[:14]) / 14
    for i in range(14, len(gains)):
        avg_gain = (avg_gain * 13 + gains[i]) / 14
        avg_loss = (avg_loss * 13 + losses[i]) / 14
    rsi = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    e20, e50 = ema(closes, 20), ema(closes, 50)
    signal = "bullish" if e20 > e50 and 50 <= rsi < 70 else (
        "bearish" if e20 < e50 and 30 < rsi <= 50 else "wait")
    return {"ema20": e20, "ema50": e50, "rsi": rsi, "signal": signal}


def fetch_iran_gold():
    # Talasanj provides Tehran market prices in toman and minute-level intraday history.
    snapshot = talasanj_get("/prices", {"unit": "toman"})
    prices = snapshot.get("prices", {})
    item = prices.get("gram18") or {}
    price = float(item.get("price", 0))
    updated = snapshot.get("updated_at")
    if price <= 0 or not updated:
        raise ValueError("Talasanj response missing gram18 price/timestamp")
    asof = datetime.fromisoformat(updated.replace("Z", "+00:00"))
    age = (now_utc() - asof.astimezone(timezone.utc)).total_seconds()
    if age < -30 or age > MAX_PRICE_AGE_SECONDS:
        raise ValueError(f"Talasanj price is stale/future (age={age:.0f}s)")
    hist = talasanj_get("/history", {"symbol": "gram18", "range": "1d"})
    points = hist.get("points", [])
    closes = [float(point[1]) for point in points if isinstance(point, (list, tuple)) and len(point) >= 2]
    return {"price": price, "closes": closes, "asof": asof.isoformat(),
            "currency": "TOMAN", "source": "Talasanj", "age": age}


def fetch_xau():
    spot = get_json(XAUS_BASE + "/spot")
    state = spot.get("data_state", {})
    if state.get("status") != "fresh":
        raise ValueError("XAUS spot feed is not fresh: " + str(state.get("status")))
    age = float(state.get("age_seconds", 999999))
    if age > MAX_PRICE_AGE_SECONDS:
        raise ValueError(f"XAUS spot price is stale (age={age:.0f}s)")
    price = float(spot.get("spot_usd_oz", 0))
    if price <= 0:
        raise ValueError("XAUS response missing spot_usd_oz")
    query = urllib.parse.urlencode({"symbol": "xau", "range": "5d", "interval": "15m"})
    chart = get_json(XAUS_BASE + "/chart?" + query)
    chart_state = chart.get("data_state", {})
    if chart_state.get("status") not in ("fresh", "archive"):
        raise ValueError("XAUS chart is not current: " + str(chart_state.get("status")))
    points = chart.get("points", [])
    closes = [float(point["c"]) for point in points if point.get("c") is not None]
    return {"price": price, "closes": closes, "asof": spot.get("price_as_of"),
            "currency": "USD", "source": "XAUS", "age": age}


def db_connect():
    folder = os.path.dirname(DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS accounts (
        market TEXT PRIMARY KEY, cash REAL NOT NULL, initial_cash REAL NOT NULL,
        position_json TEXT, day TEXT NOT NULL, day_start_equity REAL NOT NULL,
        last_entry TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, market TEXT NOT NULL,
        opened TEXT NOT NULL, closed TEXT NOT NULL, entry REAL NOT NULL,
        exit REAL NOT NULL, qty REAL NOT NULL, fees REAL NOT NULL,
        net REAL NOT NULL, reason TEXT NOT NULL, currency TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cycles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL,
        market TEXT NOT NULL, price REAL, equity REAL, daily_pnl REAL, note TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL,
        market TEXT NOT NULL, price REAL NOT NULL, source TEXT NOT NULL)""")
    today = now_utc().date().isoformat()
    for market, cash in (("IRAN_GRAM18", IRAN_INITIAL_TOMAN), ("XAUUSD", XAU_INITIAL_USD)):
        conn.execute("INSERT OR IGNORE INTO accounts VALUES (?,?,?,?,?,?,?)",
                     (market, cash, cash, None, today, cash, None))
    conn.commit()
    return conn


def load_account(conn, market):
    row = conn.execute("SELECT * FROM accounts WHERE market=?", (market,)).fetchone()
    account = dict(row)
    account["position"] = json.loads(account["position_json"]) if account["position_json"] else None
    return account


def save_account(conn, market, account):
    conn.execute("""UPDATE accounts SET cash=?,position_json=?,day=?,day_start_equity=?,last_entry=?
                    WHERE market=?""", (
        account["cash"], json.dumps(account["position"]) if account["position"] else None,
        account["day"], account["day_start_equity"], account["last_entry"], market))
    conn.commit()


def close_position(conn, market, account, position, price, reason, currency):
    exit_fee = position["qty"] * price * FEE_RATE
    gross = position["qty"] * (price - position["entry"])
    net = gross - position["entry_fee"] - exit_fee
    account["cash"] += position["qty"] * price - exit_fee
    conn.execute("""INSERT INTO trades
        (market,opened,closed,entry,exit,qty,fees,net,reason,currency)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", (
        market, position["opened"], now_utc().isoformat(timespec="seconds"),
        position["entry"], price, position["qty"], position["entry_fee"] + exit_fee,
        net, reason, currency))
    account["position"] = None
    log.info("PAPER CLOSE %s reason=%s net=%.2f %s", market, reason, net, currency)


def process_market(conn, market, feed):
    account = load_account(conn, market)
    today = now_utc().date().isoformat()
    price = feed["price"]
    conn.execute("INSERT INTO snapshots(observed_at,market,price,source) VALUES(?,?,?,?)",
                 (now_utc().isoformat(timespec="seconds"), market, price, feed["source"]))
    position = account["position"]
    equity = account["cash"] + (position["qty"] * price if position else 0)
    if account["day"] != today:
        account["day"] = today
        account["day_start_equity"] = equity

    # Fresh spot quote required for exits. Strategy indicators are based on completed data.
    if position:
        if price <= position["stop"]:
            close_position(conn, market, account, position, price, "stop_loss", feed["currency"])
        elif price >= position["target"]:
            close_position(conn, market, account, position, price, "take_profit", feed["currency"])

    ind = indicator(feed["closes"])
    position = account["position"]
    market_value = position["qty"] * price if position else 0.0
    unrealized = (position["qty"] * (price - position["entry"])
                  - position["entry_fee"] - market_value * FEE_RATE) if position else 0.0
    equity = account["cash"] + market_value
    realized = conn.execute(
        "SELECT COALESCE(SUM(net),0) FROM trades WHERE market=? AND substr(closed,1,10)=?",
        (market, today)).fetchone()[0]
    daily_pnl = realized + unrealized
    daily_limit = account["day_start_equity"] * DAILY_LOSS_LIMIT

    if account["position"] is None and daily_pnl > -daily_limit and ind["signal"] == "bullish" and 50 <= ind["rsi"] <= 65:
        cooldown = False
        if account["last_entry"]:
            try:
                cooldown = (now_utc() - datetime.fromisoformat(account["last_entry"])).total_seconds() < COOLDOWN_SECONDS
            except ValueError:
                pass
        if not cooldown:
            risk_budget = equity * RISK_PER_TRADE
            qty = min(risk_budget / (price * STOP_DISTANCE),
                      account["cash"] / (price * (1 + FEE_RATE)))
            notional = qty * price
            if qty > 0 and notional >= (100000 if feed["currency"] == "TOMAN" else 5):
                fee = notional * FEE_RATE
                opened = now_utc().isoformat(timespec="seconds")
                account["cash"] -= notional + fee
                account["position"] = {
                    "entry": price, "qty": qty, "entry_fee": fee,
                    "stop": price * (1 - STOP_DISTANCE),
                    "target": price * (1 + TAKE_PROFIT_DISTANCE), "opened": opened}
                account["last_entry"] = opened
                log.info("PAPER OPEN %s entry=%.4f qty=%.8f stop=%.4f target=%.4f",
                         market, price, qty, price * (1 - STOP_DISTANCE), price * (1 + TAKE_PROFIT_DISTANCE))
    elif daily_pnl <= -daily_limit:
        log.error("%s daily loss limit reached; new entries blocked", market)

    save_account(conn, market, account)
    conn.execute("INSERT INTO cycles(observed_at,market,price,equity,daily_pnl,note) VALUES(?,?,?,?,?,?)",
                 (now_utc().isoformat(timespec="seconds"), market, price, equity, daily_pnl,
                  "source=" + feed["source"] + "; age_seconds=" + str(round(feed["age"], 1))))
    conn.commit()
    pos = account["position"]
    log.info("GOLD STATUS %s price=%.4f %s cash=%.2f equity=%.2f daily_pnl=%.2f position=%s RSI=%.1f signal=%s",
             market, price, feed["currency"], account["cash"], equity, daily_pnl,
             "open" if pos else "none", ind["rsi"], ind["signal"])


def main():
    conn = db_connect()
    log.info("NOVA GOLD PAPER worker started; markets=Iran 18K gram + global XAU/USD; poll=%ss db=%s",
             POLL_SECONDS, DB_PATH)
    log.info("PAPER ONLY. No broker credentials, real orders, leverage, or withdrawals.")
    if not TALASANJ_KEY:
        log.warning("TALASANJ_KEY is not set: Iran 18K market will remain disabled; XAU/USD can still run.")
    while True:
        started = time.monotonic()
        for market, fetcher in (("IRAN_GRAM18", fetch_iran_gold), ("XAUUSD", fetch_xau)):
            try:
                feed = fetcher()
                process_market(conn, market, feed)
            except Exception as exc:
                note = type(exc).__name__ + ": " + str(exc)
                log.error("%s feed/strategy unavailable: %s", market, note)
                conn.execute("INSERT INTO cycles(observed_at,market,note) VALUES(?,?,?)",
                             (now_utc().isoformat(timespec="seconds"), market, note))
                conn.commit()
        elapsed = time.monotonic() - started
        time.sleep(max(5, POLL_SECONDS - int(elapsed)))


if __name__ == "__main__":
    main()
