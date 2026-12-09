"""Notifications. Off by default: the console notifier is used unless env vars are set.

Notifier failures are logged and swallowed. A broken notification channel must
never stop or double an order.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Protocol

log = logging.getLogger("bridge")


class Notifier(Protocol):
    def send(self, title: str, message: str) -> None: ...


class ConsoleNotifier:
    def send(self, title: str, message: str) -> None:
        print(f"[notify] {title}: {message}", flush=True)


class NtfyNotifier:
    """Posts to an ntfy.sh topic (https://ntfy.sh)."""

    def __init__(self, topic: str, server: str = "https://ntfy.sh", timeout: float = 5.0) -> None:
        self._url = f"{server.rstrip('/')}/{urllib.parse.quote(topic)}"
        self._timeout = timeout

    def send(self, title: str, message: str) -> None:
        req = urllib.request.Request(
            self._url, data=message.encode(), headers={"Title": title}, method="POST"
        )
        _safe_open(req, self._timeout)


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str, timeout: float = 5.0) -> None:
        self._url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self._chat_id = chat_id
        self._timeout = timeout

    def send(self, title: str, message: str) -> None:
        body = json.dumps({"chat_id": self._chat_id, "text": f"{title}\n{message}"}).encode()
        req = urllib.request.Request(
            self._url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        _safe_open(req, self._timeout)


def _safe_open(req: urllib.request.Request, timeout: float) -> None:
    try:
        with urllib.request.urlopen(req, timeout=timeout):  # noqa: S310 (fixed https URLs)
            pass
    except Exception as exc:  # never let a notification break trading
        log.warning("notification failed", extra={"data": {"error": type(exc).__name__}})


class MultiNotifier:
    def __init__(self, notifiers: list[Notifier]) -> None:
        self._notifiers = notifiers

    def send(self, title: str, message: str) -> None:
        for n in self._notifiers:
            n.send(title, message)


def build_notifier(env: Mapping[str, str]) -> Notifier:
    """Console always; ntfy / Telegram only when their variables are non-empty."""
    notifiers: list[Notifier] = [ConsoleNotifier()]
    if env.get("NTFY_TOPIC"):
        notifiers.append(NtfyNotifier(env["NTFY_TOPIC"], env.get("NTFY_SERVER", "https://ntfy.sh")))
    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
        notifiers.append(TelegramNotifier(env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]))
    return notifiers[0] if len(notifiers) == 1 else MultiNotifier(notifiers)
