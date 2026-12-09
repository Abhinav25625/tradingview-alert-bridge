from __future__ import annotations

import pytest

from bridge.brokers import (
    AmbiguousOrderError,
    PaperBroker,
    RetryingBroker,
    TransientBrokerError,
    call_with_retry,
)
from tests.conftest import alert


class FlakyBroker(PaperBroker):
    """Raises the queued errors from place_order, then behaves like the paper broker."""

    def __init__(self, errors, *a, **kw):
        super().__init__(*a, **kw)
        self.errors = list(errors)
        self.calls = 0

    def place_order(self, symbol, side, qty, price):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return super().place_order(symbol, side, qty, price)


def test_retries_transient_with_backoff_then_succeeds():
    sleeps, calls = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise TransientBrokerError("down")
        return "ok"

    assert call_with_retry(fn, attempts=3, base_delay=1.0, sleep=sleeps.append) == "ok"
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]


def test_gives_up_after_max_attempts():
    calls = []

    def fn():
        calls.append(1)
        raise TransientBrokerError("down")

    with pytest.raises(TransientBrokerError):
        call_with_retry(fn, attempts=3, sleep=lambda s: None)
    assert len(calls) == 3


def test_never_retries_ambiguous_error():
    calls = []

    def fn():
        calls.append(1)
        raise AmbiguousOrderError("timeout after send")

    with pytest.raises(AmbiguousOrderError):
        call_with_retry(fn, attempts=5, sleep=lambda s: None)
    assert len(calls) == 1


def test_accepted_order_is_never_resent(tmp_path, clock):
    b = FlakyBroker([], tmp_path / "p.db", 0.0, clock)
    RetryingBroker(b, sleep=lambda s: None).place_order("X", "BUY", 5, 100.0)
    assert b.calls == 1
    assert b.get_positions()["X"].qty == 5


def _app_with(broker, settings, notifier, clock):
    from fastapi.testclient import TestClient

    from bridge.app import create_app

    return TestClient(create_app(settings, broker, notifier, clock))


def test_service_recovers_from_transient_error(settings, notifier, clock):
    b = FlakyBroker([TransientBrokerError("x")], settings.paper_db_path, 0.0, clock)
    c = _app_with(b, settings, notifier, clock)
    # RetryingBroker sleeps for real (0.5 s) once; acceptable in a single test.
    assert c.post("/webhook", json=alert()).json()["status"] == "accepted"
    assert b.calls == 2


def test_ambiguous_error_engages_kill_switch(settings, notifier, clock):
    b = FlakyBroker([AmbiguousOrderError("timeout")], settings.paper_db_path, 0.0, clock)
    c = _app_with(b, settings, notifier, clock)
    r = c.post("/webhook", json=alert())
    assert r.status_code == 502 and b.calls == 1
    assert c.app.state.service.store.is_killed() is True
    assert c.post("/webhook", json=alert()).json()["check"] == "kill_switch"
    assert any("AMBIGUOUS" in t for t, _ in notifier.messages)
