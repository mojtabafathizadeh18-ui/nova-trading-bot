"""NOVA read-only Nobitex market-data collector.

Reads the official public all-orderbooks endpoint and stores selected markets
in SQLite. It never authenticates, places orders, or initiates withdrawals.
"""
import json
import logging
import os
import sqlite3
import time
import urllib.request
from datetime import datetime, timezone

API_BASE = os.getenv("NOBITEX_API_BASE", "https://apiv2.nobitex.ir").rstrip("/")
DATABASE_PATH = os.getenv("NOVA_DB_PATH", "data/nova.sqlite3")
POLL_SECONDS = max(10, int(os.getenv("NOVA_POLL_SECONDS", "20")))
MARKETS = [x.strip().upper() for x in os.getenv(
    "NOVA_MARKETS", "BTCIRT,ETHIRT,XRPIRT"
).split(",") if x.strip()]
USER_AGENT = "NOVA-ReadOnly-Market-Worker/2.0"
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nova.worker")


def connect_db():
    folder = os.path.dirname(DATABASE_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS market_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            best_bid REAL NOT NULL,
            best_ask REAL NOT NULL,
            mid_price REAL NOT NULL,
            spread REAL NOT NULL,
            source TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_market_time "
                 "ON market_snapshots(market, observed_at)")
    conn.commit()
    return conn


def fetch_all_orderbooks():
    request = urllib.request.Request(
        f"{API_BASE}/v3/orderbook/all",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("status") != "ok":
        raise RuntimeError(f"Unexpected Nobitex response: {payload.get('status')}")
    return payload


def main():
    conn = connect_db()
    log.info("NOVA read-only worker started; markets=%s interval=%ss db=%s",
             ",".join(MARKETS), POLL_SECONDS, DATABASE_PATH)
    failures = 0
    while True:
        started = time.monotonic()
        successful = 0
        try:
            books = fetch_all_orderbooks()
            observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            for market in MARKETS:
                book = books.get(market) or {}
                bids, asks = book.get("bids") or [], book.get("asks") or []
                if not bids or not asks:
                    log.warning("Market unavailable in all-orderbooks response: %s", market)
                    continue
                bid = max(float(level[0]) for level in bids)
                ask = min(float(level[0]) for level in asks)
                if bid <= 0 or ask < bid:
                    log.warning("Invalid bid/ask for %s: %s / %s", market, bid, ask)
                    continue
                conn.execute(
                    "INSERT INTO market_snapshots "
                    "(market, observed_at, best_bid, best_ask, mid_price, spread, source) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (market, observed_at, bid, ask, (bid + ask) / 2,
                     ask - bid, "nobitex_public_all"),
                )
                log.info("%s bid=%s ask=%s", market, bid, ask)
                successful += 1
            conn.commit()
        except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
            log.warning("Nobitex market read failed: %s", exc)
        failures = 0 if successful else failures + 1
        elapsed = time.monotonic() - started
        delay = max(1, POLL_SECONDS - int(elapsed))
        if failures >= 5:
            delay = min(300, delay * 2)
            log.error("No market succeeded for %s cycles; backing off", failures)
        time.sleep(delay)


if __name__ == "__main__":
    main()
