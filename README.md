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
