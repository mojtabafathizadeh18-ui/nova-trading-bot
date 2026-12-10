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


## Independent gold paper worker: Iran 18K and global XAU/USD

The optional `gold_worker.py` maintains two separate simulated accounts:
- `IRAN_GRAM18`: 18-karat gold per gram in toman, using the Talasanj public API.
- `XAUUSD`: international spot gold per troy ounce in USD, using the XAUS public API.

Run:

```bash
python -u gold_worker.py
```

The global XAU/USD feed needs no API key. The Iran feed requires a free Talasanj API key for automated polling/history. Obtain it from the official Talasanj bot/documentation, then set it locally in Termux (never paste it into chat or commit it):
```bash
export TALASANJ_KEY='YOUR_KEY'
```
Talasanj's free API requires visible attribution wherever its prices are displayed: «قیمت‌ها از طلاسنج» with a link to https://talasanj.info. It documents 20-second price updates, 20,000 daily requests on the free keyed plan, and a minute-level intraday history endpoint. Without the key, the Iran market stays disabled; the code does not repeatedly consume the no-key trial quota.

XAUS provides keyless XAU/USD spot and 15-minute chart data; the worker checks feed freshness before using a quote. If a feed or history is stale/unavailable, that market is skipped rather than generating a signal from stale prices.

Default independent paper balances are 10,000,000 toman for Iran 18K and 1,000 USD for XAU/USD. Override before first database creation with `GOLD_IRAN_INITIAL_TOMAN` and `GOLD_XAU_INITIAL_USD`. The database is `data/gold_paper.sqlite3`, separate from both crypto worker databases. Poll interval defaults to 120 seconds (`GOLD_POLL_SECONDS`).

Both markets use separate paper accounts, no leverage, one position per market, 0.5% risk budget, 1% daily loss stop, 1.5% stop loss, 3% take profit, and a 0.1% simulated fee per side. These are experimental rules, not a profit promise. Local 18K spot quotations are indicative and are not executable dealer bids/asks; real jewelry/physical-gold spreads, taxes, and fees are not modeled. XAU/USD is a spot reference feed, not a broker execution price.

No broker connection, account credentials, real orders, leverage, or withdrawals are implemented. Check each data provider's terms and local laws before use. The worker is experimental and must be paper-tested before any real-money consideration.
