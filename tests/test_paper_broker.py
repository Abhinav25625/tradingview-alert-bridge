from __future__ import annotations

from datetime import date

import pytest

from bridge.brokers import PaperBroker
from bridge.brokers.paper import apply_fill

DAY = date(2026, 12, 9)


def make(tmp_path, clock, bps=0.0):
    return PaperBroker(tmp_path / "p.db", bps, clock)


def test_apply_fill_math():
    assert apply_fill(0, 0.0, 10, 100.0) == (10, 100.0, 0.0)
    assert apply_fill(10, 100.0, 10, 110.0) == (20, 105.0, 0.0)  # re-average
    assert apply_fill(10, 100.0, -4, 110.0) == (6, 100.0, 40.0)  # partial close long
    assert apply_fill(-10, 100.0, 10, 90.0) == (0, 0.0, 100.0)  # short closed at a profit
    assert apply_fill(10, 100.0, -15, 90.0) == (-5, 90.0, -100.0)  # flip


def test_slippage_is_adverse_on_both_sides(tmp_path, clock):
    b = make(tmp_path, clock, bps=10)  # 0.10 %
    assert b.place_order("X", "BUY", 1, 100.0).price == pytest.approx(100.1)
    assert b.place_order("X", "SELL", 1, 100.0).price == pytest.approx(99.9)


def test_round_trip_realized_pnl_with_slippage(tmp_path, clock):
    b = make(tmp_path, clock, bps=10)
    b.place_order("X", "BUY", 10, 100.0)  # fills 100.1
    b.place_order("X", "SELL", 10, 110.0)  # fills 109.89
    assert b.realized_pnl(DAY) == pytest.approx(10 * (109.89 - 100.1))
    assert b.get_positions() == {}
    assert b.realized_pnl(date(2026, 12, 10)) == 0.0


def test_short_pnl_and_square_off(tmp_path, clock):
    b = make(tmp_path, clock)
    b.place_order("X", "SELL", 5, 100.0)
    assert b.get_positions()["X"].qty == -5
    order = b.square_off("X", 90.0)
    assert order is not None and order.side == "BUY" and order.status == "FILLED"
    assert b.realized_pnl(DAY) == pytest.approx(50.0)
    assert b.square_off("X", 90.0) is None  # already flat


def test_orders_have_ids_status_and_state_persists(tmp_path, clock):
    b = make(tmp_path, clock)
    o1 = b.place_order("X", "BUY", 5, 100.0)
    o2 = b.place_order("X", "BUY", 0, 100.0)
    assert (o1.order_id, o1.status) == ("PAPER-000001", "FILLED")
    assert (o2.order_id, o2.status) == ("PAPER-000002", "REJECTED")
    assert o1.ts.endswith("+00:00")
    again = PaperBroker(tmp_path / "p.db", 0.0, clock)  # reopen the same file
    assert again.get_positions()["X"].qty == 5
