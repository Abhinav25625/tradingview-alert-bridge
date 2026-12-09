"""Shared fixtures. No network, no real clock, no .env loading."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from bridge.app import create_app
from bridge.brokers import PaperBroker
from bridge.config import Settings

IST = ZoneInfo("Asia/Kolkata")
SECRET = "test-secret"
ADMIN = "test-admin"


class FakeClock:
    """Mutable clock. Default: Wednesday 2026-12-09 11:00 IST (inside the window)."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 9, 11, 0, tzinfo=IST)

    def __call__(self) -> datetime:
        return self.now

    def set(self, y: int, mo: int, d: int, h: int, mi: int) -> None:
        self.now = datetime(y, mo, d, h, mi, tzinfo=IST)


class FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send(self, title: str, message: str) -> None:
        self.messages.append((title, message))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        webhook_secret=SECRET,
        admin_token=ADMIN,
        max_qty=100,
        max_position=150,
        daily_loss_limit=1000.0,
        duplicate_window_seconds=30,
        slippage_bps=0.0,
        paper_db_path=str(tmp_path / "paper.db"),
        bridge_db_path=str(tmp_path / "bridge.db"),
        log_path=str(tmp_path / "bridge.log"),
    )


@pytest.fixture
def broker(settings, clock) -> PaperBroker:
    return PaperBroker(settings.paper_db_path, settings.slippage_bps, clock, settings.tz)


@pytest.fixture
def client(settings, broker, notifier, clock) -> TestClient:
    return TestClient(create_app(settings, broker=broker, notifier=notifier, clock=clock))


_counter = {"n": 0}


def alert(**overrides) -> dict:
    """A valid alert payload with a unique alert_id and price (so it is never a duplicate)."""
    _counter["n"] += 1
    payload = {
        "secret": SECRET,
        "alert_id": f"a{_counter['n']}",
        "symbol": "NIFTY25DECFUT",
        "action": "BUY",
        "qty": 50,
        "price": 100.0,
        "strategy": f"s{_counter['n']}",  # unique, so payloads never look identical
    }
    payload.update(overrides)
    return {k: v for k, v in payload.items() if v is not None}
