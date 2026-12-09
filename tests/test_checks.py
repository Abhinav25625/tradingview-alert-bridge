from __future__ import annotations

from tests.conftest import ADMIN, SECRET, alert


def test_secret_accepted(client):
    r = client.post("/webhook", json=alert())
    assert r.status_code == 200
    assert r.json()["status"] == "accepted"


def test_wrong_secret_rejected_and_not_echoed(client, notifier):
    r = client.post("/webhook", json=alert(secret="wrong-secret"))
    assert r.status_code == 401
    assert r.json()["check"] == "secret"
    assert "wrong-secret" not in r.text
    assert notifier.messages == []  # unauthenticated requests never notify


def test_unset_server_secret_rejects_everything(settings, broker, notifier, clock):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from bridge.app import create_app

    app = create_app(replace(settings, webhook_secret=""), broker, notifier, clock)
    r = TestClient(app).post("/webhook", json=alert(secret=""))
    assert r.status_code == 401


def test_invalid_payload_is_422_without_leaking_secret(client):
    r = client.post("/webhook", json=alert(action="HOLD"))
    assert r.status_code == 422
    assert SECRET not in r.text
    assert client.post("/webhook", content=b"not json").status_code == 422
    assert client.post("/webhook", json=alert(qty=None)).status_code == 422  # BUY needs qty


def test_text_plain_body_is_accepted(client):
    import json

    r = client.post("/webhook", content=json.dumps(alert()), headers={"Content-Type": "text/plain"})
    assert r.status_code == 200


def test_action_is_case_insensitive(client):
    assert client.post("/webhook", json=alert(action="buy")).json()["status"] == "accepted"


def test_duplicate_alert_id_blocked(client):
    payload = alert(alert_id="same-id")
    assert client.post("/webhook", json=payload).json()["status"] == "accepted"
    r = client.post("/webhook", json={**payload, "price": 101.0})  # different payload, same id
    assert r.json()["check"] == "duplicate"


def test_identical_payload_blocked_within_window_then_allowed(client, clock):
    first = alert(alert_id=None)
    assert client.post("/webhook", json=first).json()["status"] == "accepted"
    assert client.post("/webhook", json=first).json()["check"] == "duplicate"
    clock.set(2026, 12, 9, 11, 1)  # 60 s later, window is 30 s
    assert client.post("/webhook", json=first).json()["status"] == "accepted"


def test_outside_window_and_weekend_blocked(client, clock):
    clock.set(2026, 12, 9, 9, 19)
    r = client.post("/webhook", json=alert())
    assert r.json()["check"] == "trading_window"
    clock.set(2026, 12, 9, 15, 15)  # end is exclusive
    assert client.post("/webhook", json=alert()).json()["check"] == "trading_window"
    clock.set(2026, 12, 12, 11, 0)  # Saturday
    assert "weekend" in client.post("/webhook", json=alert()).json()["reason"]
    clock.set(2026, 12, 9, 9, 20)  # start is inclusive
    assert client.post("/webhook", json=alert()).json()["status"] == "accepted"


def test_max_qty_blocked(client):
    r = client.post("/webhook", json=alert(qty=101))
    assert r.json()["check"] == "max_qty"


def test_max_position_blocked_but_reducing_allowed(client):
    assert client.post("/webhook", json=alert(qty=100)).json()["status"] == "accepted"
    r = client.post("/webhook", json=alert(qty=51))  # 100 + 51 > 150
    assert r.json()["check"] == "max_position"
    assert client.post("/webhook", json=alert(qty=50)).json()["status"] == "accepted"  # = 150
    r = client.post("/webhook", json=alert(action="SELL", qty=100))  # reduces to 50
    assert r.json()["status"] == "accepted"


def _lose_money(client):
    client.post("/webhook", json=alert(qty=100, price=100.0))
    # sell 100 at 80 -> realized -2000, beyond the 1000 limit
    r = client.post("/webhook", json=alert(action="EXIT", qty=None, price=80.0))
    assert r.json()["status"] == "accepted"


def test_daily_loss_limit_blocks_entries_but_allows_exit(client):
    _lose_money(client)
    r = client.post("/webhook", json=alert(price=100.0))
    assert r.json()["check"] == "daily_loss"
    # a new position opened elsewhere (e.g. by hand) can still be exited
    client.app.state.service.store.apply_fill("NIFTY25DECFUT", 10)
    client.app.state.service.broker.place_order("NIFTY25DECFUT", "BUY", 10, 100.0)
    r = client.post("/webhook", json=alert(action="EXIT", qty=None, price=100.0))
    assert r.json()["status"] == "accepted"


def test_daily_loss_resets_next_day(client, clock):
    _lose_money(client)
    clock.set(2026, 12, 10, 11, 0)
    assert client.post("/webhook", json=alert()).json()["status"] == "accepted"


def test_exit_without_position_rejected(client):
    r = client.post("/webhook", json=alert(action="EXIT", qty=None))
    assert r.json()["check"] == "exit_position"


def test_exit_allowed_outside_window(client, clock):
    client.post("/webhook", json=alert())
    clock.set(2026, 12, 9, 16, 30)
    r = client.post("/webhook", json=alert(action="EXIT", qty=None))
    assert r.json()["status"] == "accepted"


def test_kill_switch_blocks_entries_allows_exit_and_resume_works(client):
    client.post("/webhook", json=alert())
    assert client.post("/admin/kill", headers={"X-Admin-Token": ADMIN}).json()["killed"] is True
    r = client.post("/webhook", json=alert())
    assert r.json()["check"] == "kill_switch"
    assert "ON" in client.get("/").text
    r = client.post("/webhook", json=alert(action="EXIT", qty=None))
    assert r.json()["status"] == "accepted"
    assert client.post("/admin/resume", headers={"X-Admin-Token": ADMIN}).json()["killed"] is False
    assert client.post("/webhook", json=alert()).json()["status"] == "accepted"


def test_admin_token_required(client):
    assert client.post("/admin/kill").status_code == 403
    assert client.post("/admin/kill", headers={"X-Admin-Token": "nope"}).status_code == 403
    assert client.post("/admin/resume", headers={"X-Admin-Token": SECRET}).status_code == 403
    assert client.app.state.service.store.is_killed() is False


def test_admin_disabled_when_no_token_configured(settings, broker, notifier, clock):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from bridge.app import create_app

    c = TestClient(create_app(replace(settings, admin_token=""), broker, notifier, clock))
    assert c.post("/admin/kill", headers={"X-Admin-Token": ""}).status_code == 403


def test_kill_state_survives_restart(settings, broker, notifier, clock):
    from fastapi.testclient import TestClient

    from bridge.app import create_app

    c1 = TestClient(create_app(settings, broker, notifier, clock))
    c1.post("/admin/kill", headers={"X-Admin-Token": ADMIN})
    c2 = TestClient(create_app(settings, broker, notifier, clock))
    assert c2.post("/webhook", json=alert()).json()["check"] == "kill_switch"
