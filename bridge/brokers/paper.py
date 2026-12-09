"""Paper broker: simulated instant fills, positions and realized P&L in SQLite."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, tzinfo
from pathlib import Path

from .base import Broker, Order, Position, Side


def apply_fill(pos_qty: int, avg: float, signed_qty: int, fill: float) -> tuple[int, float, float]:
    """Pure position maths. Returns ``(new_qty, new_avg, realized_pnl)``.

    Adding to a position (or opening one) re-averages the entry price. Reducing it
    realizes ``(fill - avg)`` per unit for longs, ``(avg - fill)`` for shorts.
    A fill larger than the position closes it and opens the remainder at ``fill``.
    """
    if pos_qty == 0 or (pos_qty > 0) == (signed_qty > 0):
        new_qty = pos_qty + signed_qty
        new_avg = (abs(pos_qty) * avg + abs(signed_qty) * fill) / abs(new_qty)
        return new_qty, new_avg, 0.0

    closing = min(abs(pos_qty), abs(signed_qty))
    direction = 1 if pos_qty > 0 else -1
    realized = closing * (fill - avg) * direction
    new_qty = pos_qty + signed_qty
    if new_qty == 0:
        return 0, 0.0, realized
    if (new_qty > 0) != (pos_qty > 0):
        return new_qty, fill, realized  # flipped: remainder opened at the fill price
    return new_qty, avg, realized


class PaperBroker(Broker):
    """Fills every order immediately at ``price`` +/- slippage (adverse to you)."""

    def __init__(
        self,
        db_path: str | Path,
        slippage_bps: float = 0.0,
        clock: Callable[[], datetime] | None = None,
        tz: tzinfo = UTC,
    ) -> None:
        self._slip = slippage_bps / 10_000
        self._clock = clock or (lambda: datetime.now(UTC))
        self._tz = tz
        self._lock = threading.Lock()
        path = Path(db_path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, symbol TEXT, side TEXT,
                qty INTEGER, price REAL, status TEXT, reason TEXT);
            CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY, qty INTEGER, avg_price REAL);
            CREATE TABLE IF NOT EXISTS realized (
                trade_date TEXT, symbol TEXT, pnl REAL);
            """
        )

    # -- Broker interface -------------------------------------------------

    def place_order(self, symbol: str, side: Side, qty: int, price: float) -> Order:
        ts = self._clock().astimezone(UTC).isoformat(timespec="seconds")
        with self._lock, self._db:
            if qty <= 0 or price <= 0 or side not in ("BUY", "SELL"):
                return self._record(ts, symbol, side, qty, 0.0, "REJECTED", "invalid order")
            sign = 1 if side == "BUY" else -1
            fill = round(price * (1 + sign * self._slip), 4)
            row = self._db.execute(
                "SELECT qty, avg_price FROM positions WHERE symbol=?", (symbol,)
            ).fetchone()
            pos_qty, avg = row if row else (0, 0.0)
            new_qty, new_avg, realized = apply_fill(pos_qty, avg, sign * qty, fill)
            self._db.execute(
                "INSERT INTO positions(symbol, qty, avg_price) VALUES (?,?,?) "
                "ON CONFLICT(symbol) DO UPDATE SET qty=excluded.qty, avg_price=excluded.avg_price",
                (symbol, new_qty, new_avg),
            )
            if realized:
                trade_date = self._clock().astimezone(self._tz).date().isoformat()
                self._db.execute(
                    "INSERT INTO realized VALUES (?,?,?)", (trade_date, symbol, realized)
                )
            return self._record(ts, symbol, side, qty, fill, "FILLED", "")

    def get_positions(self) -> dict[str, Position]:
        with self._lock:
            rows = self._db.execute(
                "SELECT symbol, qty, avg_price FROM positions WHERE qty != 0"
            ).fetchall()
        return {s: Position(s, q, a) for s, q, a in rows}

    def cancel_all(self) -> int:
        return 0  # paper orders fill instantly, so nothing is ever working

    def square_off(self, symbol: str, price: float) -> Order | None:
        position = self.get_positions().get(symbol)
        if position is None:
            return None
        side: Side = "SELL" if position.qty > 0 else "BUY"
        return self.place_order(symbol, side, abs(position.qty), price)

    def realized_pnl(self, day: date) -> float:
        with self._lock:
            (total,) = self._db.execute(
                "SELECT COALESCE(SUM(pnl), 0) FROM realized WHERE trade_date=?",
                (day.isoformat(),),
            ).fetchone()
        return float(total)

    # -- internals ----------------------------------------------------------

    def _record(
        self, ts: str, symbol: str, side: Side, qty: int, price: float, status: str, reason: str
    ) -> Order:
        cur = self._db.execute(
            "INSERT INTO orders(ts, symbol, side, qty, price, status, reason) "
            "VALUES (?,?,?,?,?,?,?)",
            (ts, symbol, side, qty, price, status, reason),
        )
        order_id = f"PAPER-{cur.lastrowid:06d}"
        return Order(order_id, ts, symbol, side, qty, price, status, reason)  # type: ignore[arg-type]
