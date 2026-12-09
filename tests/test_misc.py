from __future__ import annotations

import json
import logging

from bridge.config import Settings, load_env_file
from bridge.logging_setup import JsonFormatter
from bridge.notifiers import ConsoleNotifier, MultiNotifier, build_notifier
from tests.conftest import alert


def test_health_and_status_page(client):
    assert client.get("/health").json() == {"status": "ok"}
    client.post("/webhook", json=alert(symbol="<b>x</b>"))
    page = client.get("/").text
    assert "PAPER TRADING" in page
    assert "&lt;B&gt;X&lt;/B&gt;" in page and "<B>X</B>" not in page  # escaped


def test_notifier_receives_fill(client, notifier):
    client.post("/webhook", json=alert())
    assert notifier.messages and "filled" in notifier.messages[0][0].lower()


def test_notifications_off_by_default():
    assert isinstance(build_notifier({}), ConsoleNotifier)
    assert isinstance(build_notifier({"NTFY_TOPIC": ""}), ConsoleNotifier)
    assert isinstance(build_notifier({"NTFY_TOPIC": "t"}), MultiNotifier)


def test_settings_from_env():
    s = Settings.from_env({"MAX_QTY": "7", "WINDOW_START": "10:05", "WEBHOOK_SECRET": "s"})
    assert (s.max_qty, s.window_start.hour, s.window_start.minute) == (7, 10, 5)


def test_env_file_loader_reads_only_given_file_and_env_wins(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# c\nA=1\nB='two'\nBAD LINE\n")
    env = {"A": "keep"}
    load_env_file(f, env)
    assert env == {"A": "keep", "B": "two"}
    load_env_file(tmp_path / "missing", env)  # no error


def test_json_log_format():
    rec = logging.LogRecord("bridge", logging.INFO, "f", 1, "hello", None, None)
    rec.data = {"k": "v"}
    out = json.loads(JsonFormatter().format(rec))
    assert out["msg"] == "hello" and out["k"] == "v" and out["level"] == "INFO"
