from __future__ import annotations

from bridge.brokers import Position
from bridge.reconcile import reconcile
from tests.conftest import alert


def test_reconcile_pure():
    book = {"A": 10, "B": 5}
    broker = {"A": Position("A", 10, 1.0), "C": Position("C", -3, 1.0)}
    result = {(m.symbol, m.bridge_qty, m.broker_qty) for m in reconcile(book, broker)}
    assert result == {("B", 5, 0), ("C", 0, -3)}


def test_endpoint_clean_then_mismatch_after_manual_trade(client, broker):
    client.post("/webhook", json=alert(qty=50))
    assert client.get("/reconcile").json() == {"ok": True, "mismatches": []}

    # Someone trades in the broker app: the bridge never saw this fill.
    broker.place_order("NIFTY25DECFUT", "BUY", 25, 100.0)
    body = client.get("/reconcile").json()
    assert body["ok"] is False
    assert body["mismatches"] == [
        {"symbol": "NIFTY25DECFUT", "bridge_qty": 50, "broker_qty": 75}
    ]
