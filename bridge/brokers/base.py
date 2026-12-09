"""Broker interface and shared types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import Literal

Side = Literal["BUY", "SELL"]


class BrokerError(Exception):
    """Base class for broker failures."""


class TransientBrokerError(BrokerError):
    """The request definitely did NOT reach the broker (connection refused, DNS, 503
    before processing). Safe to retry."""


class AmbiguousOrderError(BrokerError):
    """We cannot tell whether the order was accepted (timeout after sending, dropped
    connection). Never retried automatically: a retry could create a double order."""


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: int  # signed: long > 0, short < 0
    avg_price: float


@dataclass(frozen=True)
class Order:
    order_id: str
    ts: str  # ISO-8601, UTC
    symbol: str
    side: Side
    qty: int
    price: float  # fill price (0.0 if rejected)
    status: Literal["FILLED", "REJECTED"]
    reason: str = ""


class Broker(ABC):
    """Everything the bridge needs from a broker. Implement this to add a venue."""

    @abstractmethod
    def place_order(self, symbol: str, side: Side, qty: int, price: float) -> Order:
        """Send a market-style order. ``price`` is the alert price (a reference)."""

    @abstractmethod
    def get_positions(self) -> dict[str, Position]:
        """Open positions keyed by symbol (flat symbols omitted)."""

    @abstractmethod
    def cancel_all(self) -> int:
        """Cancel all working orders. Returns how many were cancelled."""

    @abstractmethod
    def square_off(self, symbol: str, price: float) -> Order | None:
        """Close the whole position in ``symbol``; ``None`` if already flat."""

    @abstractmethod
    def realized_pnl(self, day: date) -> float:
        """Realized P&L for the given trading day (exchange-local date)."""
