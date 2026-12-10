# NOVA Trading Bot

NOVA is developed in safe, testable stages. The current dashboard uses Nobitex public market data and simulates trades only.

## Current implementation

- Streamlit dashboard reads public Nobitex order books from \`GET /v3/orderbook/all\`.
- Technical indicators use public 15-minute OHLC candles from \`GET /market/udf/history\`.
- Paper markets: BTCIRT, ETHIRT, XRPIRT.
- The separate worker reads public order books, calculates 15-minute indicators, runs a persistent PAPER-only strategy, and stores snapshots, account state, open position, closed trades, and cycle summaries in SQLite.
- No account login, API token, real order, or withdrawal is implemented.
- Streamlit Community Cloud and the phone's Termux worker are separate processes; the phone database is not automatically shared with the hosted dashboard.

## Run the read-only worker

Python 3.12+; no extra packages are required:

\`\`\`bash
python worker.py
\`\`\`

Optional environment variables are listed in \`.env.example\`. The database defaults to \`data/nova.sqlite3\`.

## Docker

\`\`\`bash
docker build -t nova-worker .
docker run -d --name nova-worker --restart unless-stopped \\
  -v nova-data:/data \\
  -e NOVA_DB_PATH=/data/nova.sqlite3 nova-worker
\`\`\`

Use a persistent volume. A web-app sleep policy or ephemeral filesystem is not suitable for a continuous worker.

## Persistent worker paper trading

- Default simulated starting balance: 10,000,000 toman (100,000,000 rial); configurable with `NOVA_INITIAL_TOMAN` before first database creation.
- The worker checks public order books every 20 seconds and refreshes 15-minute candle indicators about once per minute.
- SQLite persists the paper balance, open position, trade history, market snapshots, and worker-cycle summaries across restarts.
- The account is initialized only when its database is first created. Deleting the database resets the simulation history.

## Paper trading rules

- Risk budget per trade: 0.5% of account equity.
- Daily loss stop: 1% of equity at the start of the UTC day.
- Stop loss: 1.5%; take profit: 3%.
- One open position maximum; no leverage.
- Simulated fee assumption: 0.1% per side.
- Buy entries use the public best ask; exits use the public best bid.
- All P&L is simulated and displayed in IRR (rial); the initial balance input is in toman.

The dashboard's own paper account lives in Streamlit session state and may reset. The Termux/Docker worker has a separate persistent SQLite paper account that survives worker restarts. The dashboard does not automatically read the phone's SQLite database.

## Not implemented

- Real exchange trading or account connection.
- Automated profit withdrawals or wallet transfers.
- Guaranteed profit or daily returns.
- A guaranteed 24/7 execution service. The Streamlit dashboard scans while its browser session is active; the Termux worker runs only while Android keeps it alive. Android battery management, loss of connectivity, or a closed Termux process can interrupt it.

## Safety roadmap

1. Confirm public market data and candle consistency.
2. Add durable paper-trade storage, reconciliation, monitoring, and restart recovery.
3. Validate strategy and risk controls over an extended paper-trading period.
4. Only then consider spot trading with minimum permissions and explicit user approval.
5. Profit transfer remains disabled until destination/network validation, withdrawal allowlisting, strict limits, idempotency, and human approval are designed and tested.

Never commit passwords, API keys, private keys, seed phrases, or one-time codes. Positive returns are not guaranteed.


## Independent Toobit spot paper worker

The optional `toobit_worker.py` is separate from the Nobitex worker and uses Toobit's public spot-market endpoints only. It does not use account credentials, place orders, use leverage, or withdraw funds.

Run it in a second Termux session or after safely stopping the other worker:

```bash
python -u toobit_worker.py
```

- Default paper balance: 1,000 USDT; set `TOOBIT_INITIAL_USDT` before the first database is created to change it.
- It selects up to 10 active USDT spot pairs by 24-hour quote volume (configurable with `TOOBIT_MAX_MARKETS`), excluding stablecoin bases and common leveraged-token suffixes.
- It uses completed 15-minute candles, EMA20/EMA50 and RSI14, one open simulated position, no leverage, 0.5% risk budget, 1% daily loss stop, 1.5% stop loss, 3% take profit, and a 0.1% simulated fee per side.
- Its independent SQLite database is `data/toobit_paper.sqlite3`; it does not read or modify `data/nova.sqlite3`.
- Poll interval defaults to 30 seconds; set `TOOBIT_POLL_SECONDS` to change it.
- Public market-data availability does not establish eligibility to use Toobit's account or trading services. Check current regional terms with Toobit directly; do not use VPN/proxy or inaccurate details to bypass regional restrictions.

This worker is experimental paper-trading software. Validate API connectivity, symbol metadata, fills, fees, and accounting over an extended test before relying on its results.


## Independent XAU/USD gold paper worker

The optional `gold_worker.py` maintains one simulated account for international XAU/USD spot gold per troy ounce, using the public XAUS API.

Run:

```bash
python -u gold_worker.py
```

The XAU/USD feed needs no API key. The worker checks spot and chart-feed freshness before using a quote. If the feed or history is stale/unavailable, the market is skipped rather than generating a signal from stale prices.

Default simulated balance: 1,000 USD. Set `GOLD_XAU_INITIAL_USD` before first database creation to change it. The database is `data/gold_paper.sqlite3`, separate from both crypto worker databases. Poll interval defaults to 120 seconds (`GOLD_POLL_SECONDS`).

The worker uses no leverage, one open simulated position, a 0.5% risk budget, 1% daily loss stop, 1.5% stop loss, 3% take profit, and a 0.1% simulated fee per side. These are experimental rules, not a profit promise. XAU/USD is a spot reference feed, not a broker execution price; broker spreads, slippage, and execution costs are not modeled.

No broker connection, account credentials, real orders, leverage, or withdrawals are implemented. The worker is experimental and must be paper-tested before any real-money consideration.

## Shared paper-trading dashboard

A separate Streamlit page is available at `pages/1_داشبورد_مشترک.py`. It reads exported SQLite snapshots from the NOVA and XAU/USD Termux workers. It does not connect to the phone in real time; re-export and upload the files to refresh the report.

On Termux, from the repository folder:

```bash
python export_dashboard_data.py
```

If Termux storage permission has not been granted, run `termux-setup-storage` once and approve access. The export helper uses SQLite's backup API to create consistent copies in Android's Download folder when available. Upload `nova_dashboard.sqlite3` and `gold_dashboard.sqlite3` using the two upload controls on the shared dashboard page. These are paper-trading databases only; never upload credentials or wallet secrets.
