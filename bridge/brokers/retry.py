"""Safe retries around broker calls.

Why only transient errors are retried
-------------------------------------
Retrying an order is only safe when we KNOW the first attempt did not reach the
broker. ``TransientBrokerError`` is reserved for that case (connection refused,
DNS failure, a 503 returned before any processing).

``AmbiguousOrderError`` (a timeout after the request was sent, a dropped
connection) means the order may or may not exist. Retrying could place it twice,
so it is raised straight to the caller, which stops trading and asks a human to
check the broker. Any call that returns normally is final: an accepted order is
never re-sent.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date
from typing import TypeVar

from .base import Broker, Order, Position, Side, TransientBrokerError

T = TypeVar("T")
log = logging.getLogger("bridge")


def call_with_retry(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``fn``; on ``TransientBrokerError`` wait (exponential backoff) and try again.

    Every other exception, including ``AmbiguousOrderError``, propagates immediately.
    """
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except TransientBrokerError as exc:
            if attempt == attempts:
                raise
            delay = min(max_delay, base_delay * 2 ** (attempt - 1))
            log.warning(
                "transient broker error, retrying",
                extra={"data": {"attempt": attempt, "delay_s": delay, "error": str(exc)}},
            )
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


class RetryingBroker(Broker):
    """Decorator that adds ``call_with_retry`` to every call of another broker."""

    def __init__(
        self,
        inner: Broker,
        attempts: int = 3,
        base_delay: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self._attempts = attempts
        self._base_delay = base_delay
        self._sleep = sleep

    def _call(self, fn: Callable[[], T]) -> T:
        return call_with_retry(
            fn, attempts=self._attempts, base_delay=self._base_delay, sleep=self._sleep
        )

    def place_order(self, symbol: str, side: Side, qty: int, price: float) -> Order:
        return self._call(lambda: self._inner.place_order(symbol, side, qty, price))

    def get_positions(self) -> dict[str, Position]:
        return self._call(self._inner.get_positions)

    def cancel_all(self) -> int:
        return self._call(self._inner.cancel_all)

    def square_off(self, symbol: str, price: float) -> Order | None:
        return self._call(lambda: self._inner.square_off(symbol, price))

    def realized_pnl(self, day: date) -> float:
        return self._call(lambda: self._inner.realized_pnl(day))
