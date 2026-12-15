"""Read-only audit of the three PAPER trading databases. Never modifies databases."""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DBS = {
    "NOVA": ROOT / "data" / "nova.sqlite3",
    "TOOBIT": ROOT / "data" / "toobit_paper.sqlite3",
    "GOLD": ROOT / "data" / "gold_paper.sqlite3",
}

def connect(path):
    return sqlite3.connect("file:" + str(path.resolve()) + "?mode=ro", uri=True)

def rows(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()

def audit(name, path):
    print("\\n" + "=" * 68 + "\\n" + name + " | " + str(path))
    if not path.is_file():
        print("DATABASE MISSING")
        return
    try:
        c = connect(path)
        tables = {r[0] for r in rows(c, "SELECT name FROM sqlite_master WHERE type='table'")}
        print("TABLES:", ", ".join(sorted(tables)))
        if name == "NOVA":
            acct = rows(c, "SELECT cash,initial_cash,position_json,day,day_start_equity FROM paper_account WHERE id=1")
            trades = rows(c, "SELECT market,opened,closed,entry,exit,qty,fees,net,reason FROM paper_trades ORDER BY id")
            cycles = rows(c, "SELECT observed_at,markets_ok,note FROM worker_cycles ORDER BY id DESC LIMIT 100")
            pos = json.loads(acct[0][2]) if acct and acct[0][2] else None
            symbol = pos.get("market") if pos else None
            snap = rows(c, "SELECT best_bid,observed_at FROM market_snapshots WHERE market=? ORDER BY id DESC LIMIT 1", (symbol,)) if symbol else []
            cash, initial = (acct[0][0], acct[0][1]) if acct else (None, None)
        elif name == "TOOBIT":
            acct = rows(c, "SELECT cash,initial_cash,position_json,day,day_start_equity FROM account WHERE id=1")
            trades = rows(c, "SELECT symbol,opened,closed,entry,exit,qty,fees,net,reason FROM trades ORDER BY id")
            cycles = rows(c, "SELECT observed_at,markets_ok,note FROM cycles ORDER BY id DESC LIMIT 100")
            pos = json.loads(acct[0][2]) if acct and acct[0][2] else None
            symbol = pos.get("symbol") if pos else None
            snap = rows(c, "SELECT bid,observed_at FROM snapshots WHERE symbol=? ORDER BY id DESC LIMIT 1", (symbol,)) if symbol else []
            cash, initial = (acct[0][0], acct[0][1]) if acct else (None, None)
        else:
            acct = rows(c, "SELECT cash,initial_cash,position_json,day,day_start_equity FROM accounts WHERE market='XAUUSD'")
            trades = rows(c, "SELECT market,opened,closed,entry,exit,qty,fees,net,reason FROM trades ORDER BY id")
            cycles = rows(c, "SELECT observed_at,price,note FROM cycles ORDER BY id DESC LIMIT 100")
            pos = json.loads(acct[0][2]) if acct and acct[0][2] else None
            snap = rows(c, "SELECT price,observed_at FROM snapshots WHERE market='XAUUSD' ORDER BY id DESC LIMIT 1") if pos else []
            cash, initial = (acct[0][0], acct[0][1]) if acct else (None, None)

        nets = [float(t[7]) for t in trades]
        wins = [v for v in nets if v > 0]
        losses = [v for v in nets if v < 0]
        fees = sum(float(t[6]) for t in trades)
        realized = sum(nets)
        print("INITIAL CASH:", initial, "| CASH:", cash)
        print("CLOSED TRADES:", len(trades), "| WINS:", len(wins), "| LOSSES:", len(losses))
        print("WIN RATE %:", round(100 * len(wins) / len(trades), 2) if trades else "n/a")
        print("REALIZED NET PNL:", round(realized, 8), "| RECORDED FEES:", round(fees, 8))
        print("AVG WIN:", round(sum(wins)/len(wins), 8) if wins else "n/a",
              "| AVG LOSS:", round(sum(losses)/len(losses), 8) if losses else "n/a")
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        print("PROFIT FACTOR:", round(gross_profit/gross_loss, 4) if gross_loss else ("infinite/no losses" if gross_profit else "n/a"))
        if acct:
            print("ACCOUNT DAY:", acct[0][3], "| DAY START EQUITY:", acct[0][4])
        if pos:
            print("OPEN POSITION:", json.dumps(pos, ensure_ascii=False))
            if snap:
                price = float(snap[0][0])
                qty = float(pos["qty"])
                entry = float(pos["entry"])
                fee_in = float(pos.get("entry_fee", 0))
                fee_out = qty * price * 0.001
                unrealized = qty * (price-entry) - fee_in - fee_out
                equity = float(cash) + qty * price
                print("LATEST MARK:", price, "| MARK TIME:", snap[0][1])
                print("EST. OPEN NET PNL AFTER 0.1% EXIT FEE:", round(unrealized, 8))
                print("EST. EQUITY INCLUDING OPEN POSITION:", round(equity, 8))
            else:
                print("OPEN POSITION MARK: unavailable")
        else:
            print("OPEN POSITION: none")
        print("CYCLES STORED (last up to 100):", len(cycles))
        if cycles:
            print("LATEST CYCLE:", cycles[0])
            errors = [r for r in cycles if r[-1] and not (str(r[-1]) == "ok" or str(r[-1]).startswith("source="))]
            print("NON-OK NOTES IN LAST 100:", len(errors))
            for e in errors[:5]:
                print("  NOTE:", e[-1])
        print("RECENT CLOSED TRADES:")
        for t in trades[-5:]:
            print(" ", t)
        c.close()
    except Exception as exc:
        print("AUDIT ERROR:", type(exc).__name__, str(exc))

if __name__ == "__main__":
    for name, path in DBS.items():
        audit(name, path)
    print("\\nREAD-ONLY AUDIT COMPLETE. No database rows were changed.")
