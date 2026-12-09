# Adding your broker

The bridge talks to brokers only through the `Broker` interface in
`bridge/brokers/base.py`. The shipped `PaperBroker` is the reference
implementation. This project contains no live broker adapters on purpose.

## What you implement

| Method | Contract |
| --- | --- |
| `place_order(symbol, side, qty, price)` | Send an order, return an `Order` with status `FILLED` or `REJECTED`. |
| `get_positions()` | Open positions keyed by symbol, as the **broker** reports them. |
| `cancel_all()` | Cancel working orders, return the count. |
| `square_off(symbol, price)` | Close the whole position in a symbol, or return `None` if flat. |
| `realized_pnl(day)` | Realized P&L for the exchange-local day (feeds the daily loss limit). |

## Error contract (important)

* Raise `TransientBrokerError` **only** when you are sure the request never
  reached the broker (connection refused, DNS failure, HTTP 503 from a gateway
  before processing). These are retried with backoff.
* Raise `AmbiguousOrderError` when the outcome is unknown (timeout after the
  request was sent, connection dropped mid-response). These are never retried:
  the bridge engages the kill switch so a human can check the broker. Retrying
  could place the order twice.
* Raise `BrokerError` for definite failures (invalid session, bad parameters).

## Notes per venue

* **Zerodha Kite Connect**: `kite.place_order(...)`, `kite.positions()["net"]`,
  `kite.orders()` for working orders. Access tokens expire daily, so plan the
  login flow. Indian retail algo trading is subject to SEBI/exchange rules.
* **Kotak Neo**: session via TOTP/MPIN login; map the SDK's order and position
  calls to the methods above.
* **Interactive Brokers**: use `ib_insync` / `ib_async` against TWS or IB
  Gateway; positions come from `ib.positions()`. Contracts need a full
  definition, so add a symbol-to-contract map.
* **Alpaca**: REST `POST /v2/orders`, `GET /v2/positions`, `DELETE /v2/orders`.
  Start on the paper endpoint.
* **Binance**: spot or futures REST; sign requests, send a `newClientOrderId`
  so a lost response can be looked up instead of re-sent.

Whatever the venue, send a client-generated order id when the API supports it:
it lets you query an order after an ambiguous failure.

## Skeleton

```python
from datetime import date

from bridge.brokers import Broker, Order, Position, Side


class MyBroker(Broker):
    def __init__(self, api_key: str, api_secret: str) -> None:
        ...  # create the SDK client here

    def place_order(self, symbol: str, side: Side, qty: int, price: float) -> Order:
        raise NotImplementedError

    def get_positions(self) -> dict[str, Position]:
        raise NotImplementedError

    def cancel_all(self) -> int:
        raise NotImplementedError

    def square_off(self, symbol: str, price: float) -> Order | None:
        raise NotImplementedError

    def realized_pnl(self, day: date) -> float:
        raise NotImplementedError
```

Pass it in with `create_app(settings, broker=MyBroker(...))`. The app wraps it in
`RetryingBroker` automatically. Test it against the broker's sandbox first, and
extend `tests/` with a fake that raises each error type.
