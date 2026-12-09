# NOVA Trading Bot

NOVA is being developed in safe stages. Current exchange integration work targets Nobitex.

## Current status

- Streamlit dashboard: existing Kraken-based paper-trading prototype (v5.0).
- Nobitex background worker: read-only public order-book collector.
- Worker stores timestamped bid/ask/mid-price snapshots in SQLite.
- No account login, API token, real order, or withdrawal is implemented.
- The worker is separate from Streamlit. It runs only while deployed on an always-on worker service.

## Run the Nobitex read-only worker

Python 3.12+; no extra packages are required:

```bash
python worker.py
```

Optional environment variables are listed in `.env.example`. The database is created at `data/nova.sqlite3` by default.

## Docker

```bash
docker build -t nova-worker .
docker run -d --name nova-worker --restart unless-stopped \
  -v nova-data:/data \
  -e NOVA_DB_PATH=/data/nova.sqlite3 nova-worker
```

Use a persistent disk/volume with any hosting provider. A web-app sleep policy or ephemeral filesystem is not suitable for a continuous worker. Do not put credentials in the image or repository.

## Safety roadmap

1. Verify the read-only market collector and persistent storage.
2. Build a paper-trading engine against Nobitex market data and persist every simulated order/trade.
3. Validate risk controls and reconciliation over an extended test period.
4. Only then consider live spot trading with a dedicated API key restricted to the minimum required permissions.
5. Profit transfer remains disabled until destination/network validation, withdrawal allowlisting, limits, and explicit human approval are implemented and tested.

Never commit passwords, API keys, private keys, seed phrases, or one-time codes. Profit and positive daily returns are not guaranteed.
