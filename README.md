# TradingView Alert Bridge

[![tests](https://github.com/Abhinav25625/tradingview-alert-bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/Abhinav25625/tradingview-alert-bridge/actions/workflows/tests.yml)

A small FastAPI service that receives TradingView webhook alerts and turns them into orders through a pluggable broker layer. The point of the project is the safety logic around the order: authentication, duplicate protection, trading hours, size and loss limits, a kill switch, reconciliation and safe retries. It ships with a **paper broker only** (simulated fills), so you can run and read all of it without risking money.

## Features

- Pydantic-validated webhook (`POST /webhook`); accepts JSON sent as `application/json` or `text/plain` (TradingView uses both)
- Safety pipeline where each check is its own small function and every rejection returns a clear reason and is logged
  - shared secret, constant-time comparison
  - duplicate guard: same `alert_id`, or identical payload within N seconds
  - trading window (start/end time, timezone, weekdays only; default 09:20-15:15 Asia/Kolkata)
  - max quantity per order, max open position per symbol
  - daily loss limit: blocks new entries, still allows `EXIT`
  - kill switch with its own admin token: blocks everything except `EXIT`
- `Broker` abstract base class and a `PaperBroker` (slippage, positions, realized P&L, SQLite persistence)
- Reconciliation of the bridge's own position book against the broker (`GET /reconcile`)
- Retry wrapper that retries only transient errors and never re-sends an order whose outcome is unknown
- Notifications: console by default, optional ntfy and Telegram
- Read-only status page (`GET /`), health endpoint (`GET /health`), JSON-lines logging to `logs/bridge.log`
- Example Pine Script v5 strategy and a script that sends a test alert

## Architecture

```mermaid
flowchart LR
    TV[TradingView alert] -->|POST /webhook| API[FastAPI]
    API --> V[Pydantic validation]
    V --> C[Safety checks<br/>secret, duplicate, kill switch,<br/>window, qty, position, daily loss]
    C -->|rejected| R[Reason in response + log]
    C -->|accepted| B[Retrying broker wrapper]
    B --> P[Broker interface<br/>PaperBroker or your adapter]
    P --> S[(SQLite)]
    API --> N[Notifier<br/>console / ntfy / Telegram]
    API --> L[JSON log]
    P -.-> RC[GET /reconcile<br/>bridge book vs broker]
```

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # then edit WEBHOOK_SECRET and ADMIN_TOKEN
.venv/bin/uvicorn bridge.main:create --factory --host 127.0.0.1 --port 8000
```

Only `<project>/.env` is read, by explicit path. Real environment variables take precedence.

Send a test alert (from another terminal):

```bash
curl -s http://127.0.0.1:8000/webhook \
  -H 'Content-Type: application/json' \
  -d '{"secret":"change-me-webhook-secret","alert_id":"demo-1","symbol":"NIFTY25DECFUT","action":"BUY","qty":75,"price":24850.5,"strategy":"ema_cross"}'

python scripts/send_test_alert.py --action EXIT     # close the position
```

Outside 09:20-15:15 on weekdays (Asia/Kolkata) entries are rejected on purpose. To try the demo at any time, set `WINDOW_START=00:00` and `WINDOW_END=23:59` in `.env`. Open `http://127.0.0.1:8000/` for the status page.

Response codes: `200` with `"status": "accepted"` or `"rejected"` (and the `check` and `reason`), `401` for a bad secret, `422` for a malformed payload, `502`/`503` for broker failures. Business rejections use `200` so TradingView does not treat them as delivery failures.

Kill switch:

```bash
curl -X POST http://127.0.0.1:8000/admin/kill   -H 'X-Admin-Token: <ADMIN_TOKEN>'
curl -X POST http://127.0.0.1:8000/admin/resume -H 'X-Admin-Token: <ADMIN_TOKEN>'
```

## Setting up the TradingView alert

1. Add `pine/example_strategy.pine` to a chart (it is an example only) and set `secret` to your `WEBHOOK_SECRET`.
2. Create an alert on the strategy. In **Notifications**, enable **Webhook URL** and enter your public HTTPS URL ending in `/webhook` (TradingView cannot reach `127.0.0.1`; use a reverse proxy or tunnel for that).
3. Leave the alert message as `{{strategy.order.alert_message}}` so the JSON built in the script is sent.

The payload looks like this:

```json
{
  "secret": "...",
  "alert_id": "NIFTY25DECFUT-1733731200000-buy",
  "symbol": "NIFTY25DECFUT",
  "action": "BUY",
  "qty": 75,
  "price": 24850.5,
  "strategy": "ema_cross"
}
```

`action` is `BUY`, `SELL` or `EXIT` (case-insensitive). `EXIT` needs no `qty`: it closes the whole position in that symbol.

## Safety features, explained

- **Secret.** Compared with `hmac.compare_digest`. If the server has no secret configured, every alert is rejected. Failed-secret requests are never sent to notifiers, and the secret is never logged or echoed in error responses.
- **Duplicates.** TradingView can deliver an alert twice. A repeated `alert_id` is blocked for 24 hours, and an identical payload is blocked inside `DUPLICATE_WINDOW_SECONDS`. An alert is recorded when it reaches this check, so a retry of an alert that was rejected later is also treated as a duplicate: the bridge prefers missing a trade to doubling one.
- **Trading window.** Evaluated in the configured timezone using an injectable clock (which is what makes it testable).
- **Limits.** `MAX_QTY` per order; `MAX_POSITION` is checked against the position the order would create, so reducing a position is allowed even when the limit is hit. `BUY` and `SELL` are treated as entries; only `EXIT` is exempt from the risk checks.
- **Daily loss.** When realized P&L for the exchange-local day is at or below `-DAILY_LOSS_LIMIT`, entries are blocked and `EXIT` still works.
- **Kill switch.** Persisted in SQLite, so a restart does not silently re-enable trading. It blocks everything except `EXIT` and cancels working orders; it does not close positions by itself. Admin endpoints return 403 unless `ADMIN_TOKEN` is set and matches.
- **Retries.** `TransientBrokerError` means the request never reached the broker and is retried with exponential backoff. `AmbiguousOrderError` (for example a timeout after sending) is never retried, because a retry could place the order twice. The bridge then engages the kill switch and notifies you so a human can check the broker. See `bridge/brokers/retry.py`.
- **Reconciliation.** `GET /reconcile` lists symbols where the bridge's book and `broker.get_positions()` disagree, which usually means a manual trade or a fill the bridge did not see.
- **Notifications.** Failures in a notifier are logged and swallowed; they can never block or repeat an order.

The status page and `/reconcile` are unauthenticated and read-only. Keep the service on a private interface or put it behind a reverse proxy with authentication.

## Adding your broker

Implement the `Broker` interface in `bridge/brokers/base.py` and pass it to `create_app(settings, broker=...)`. See [`bridge/brokers/README.md`](bridge/brokers/README.md) for the error contract and notes on Zerodha Kite Connect, Kotak Neo, Interactive Brokers, Alpaca and Binance. This repository contains no live broker adapters.

## Running tests

```bash
export NTFY_TOPIC= TELEGRAM_BOT_TOKEN= TELEGRAM_CHAT_ID=
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

Tests use an injected clock, a fake notifier and temporary SQLite files. They make no network calls and never read a `.env` file.

## Project layout

```
bridge/
  app.py            FastAPI app factory, endpoints, status page
  checks.py         the safety checks and the pipeline
  service.py        runs checks, places orders, kill switch, reconcile
  models.py         pydantic alert model
  config.py         settings from environment, tiny .env reader
  store.py          SQLite: kill switch, position book, event log
  reconcile.py      book vs broker comparison
  notifiers.py      console / ntfy / Telegram
  logging_setup.py  JSON-lines logging
  main.py           uvicorn entry point
  brokers/          Broker interface, PaperBroker, retry wrapper, adapter guide
pine/example_strategy.pine
scripts/send_test_alert.py
tests/
```

## Disclaimer

This project is for education and demonstration. It trades on paper by default. It is not investment advice, and nothing here is a recommendation to trade any instrument. If you connect it to a real broker, you are responsible for testing it, for the orders it sends and for any resulting losses. In India, SEBI's rules for retail algorithmic trading apply to live API trading; check your broker's requirements before automating a real account. The software is provided as is, under the MIT license.

## Need a custom bot?

I build trading automation in Python to your rules: full source code, paper-trading demo first, runs on your own account.

- Upwork: https://www.upwork.com/freelancers/~019f39b02a5cbcd010
- Freelancer.com: https://www.freelancer.com/u/abhinavag301
- Fiverr: https://www.fiverr.com/abhinav301

Built by Abhinav.
