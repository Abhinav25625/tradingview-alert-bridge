"""The safety pipeline.

Each check is a small function ``(CheckContext) -> str | None``. ``None`` means
"pass"; a string is the rejection reason. ``run_checks`` runs them in order and
stops at the first rejection, so the response always names exactly one cause.

EXIT alerts are risk-reducing, so the kill switch, trading window, quantity,
position and daily-loss checks let them through. The secret and duplicate checks
apply to everything.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .config import Settings
from .models import Alert


@dataclass(frozen=True)
class CheckContext:
    alert: Alert
    now: datetime  # timezone-aware
    settings: Settings
    killed: bool
    net_position: int  # bridge's own signed position in alert.symbol
    realized_pnl_today: float

    @property
    def is_exit(self) -> bool:
        return self.alert.action == "EXIT"

    @property
    def order_qty(self) -> int:
        """Quantity that would be sent: the alert's, or the whole position for EXIT."""
        return abs(self.net_position) if self.is_exit else int(self.alert.qty or 0)

    @property
    def signed_qty(self) -> int:
        if self.is_exit:
            return -self.net_position
        return self.order_qty if self.alert.action == "BUY" else -self.order_qty


Check = Callable[[CheckContext], str | None]


def check_secret(ctx: CheckContext) -> str | None:
    """Constant-time comparison. An unset server secret rejects everything."""
    expected = ctx.settings.webhook_secret
    if not expected:
        return "server has no WEBHOOK_SECRET configured"
    given = ctx.alert.secret.get_secret_value()
    if not hmac.compare_digest(given.encode(), expected.encode()):
        return "invalid secret"
    return None


class DuplicateGuard:
    """Blocks a repeated ``alert_id``, or an identical payload inside a short window.

    TradingView can deliver the same alert twice. The alert is recorded when it
    reaches this check, so a retry of an alert rejected later is also treated as a
    duplicate: failing safe beats double-trading.
    """

    def __init__(self) -> None:
        self._seen_ids: dict[str, float] = {}
        self._seen_fingerprints: dict[str, float] = {}
        self._lock = threading.Lock()

    def __call__(self, ctx: CheckContext) -> str | None:
        window = ctx.settings.duplicate_window_seconds
        now = ctx.now.timestamp()
        a = ctx.alert
        fingerprint = hashlib.sha256(
            f"{a.symbol}|{a.action}|{a.qty}|{a.price}|{a.strategy}".encode()
        ).hexdigest()
        with self._lock:
            self._expire(now, window)
            if a.alert_id and a.alert_id in self._seen_ids:
                return f"duplicate alert_id {a.alert_id}"
            if fingerprint in self._seen_fingerprints:
                return f"identical alert received within {window}s"
            if a.alert_id:
                self._seen_ids[a.alert_id] = now
            self._seen_fingerprints[fingerprint] = now
        return None

    def _expire(self, now: float, window: int) -> None:
        self._seen_fingerprints = {
            k: t for k, t in self._seen_fingerprints.items() if now - t < window
        }
        # alert_ids are kept for 24h: TradingView re-sends can be much later than the window.
        self._seen_ids = {k: t for k, t in self._seen_ids.items() if now - t < 86_400}


def check_kill_switch(ctx: CheckContext) -> str | None:
    if ctx.killed and not ctx.is_exit:
        return "kill switch is ON (only EXIT is allowed)"
    return None


def check_trading_window(ctx: CheckContext) -> str | None:
    if ctx.is_exit:
        return None
    local = ctx.now.astimezone(ctx.settings.tz)
    if local.weekday() >= 5:
        return f"outside trading window: {local:%A} is a weekend"
    s = ctx.settings
    if not (s.window_start <= local.time().replace(tzinfo=None) < s.window_end):
        return (
            f"outside trading window {s.window_start:%H:%M}-{s.window_end:%H:%M} "
            f"{s.timezone} (now {local:%H:%M})"
        )
    return None


def check_max_qty(ctx: CheckContext) -> str | None:
    if not ctx.is_exit and ctx.order_qty > ctx.settings.max_qty:
        return f"qty {ctx.order_qty} exceeds max per order {ctx.settings.max_qty}"
    return None


def check_max_position(ctx: CheckContext) -> str | None:
    if ctx.is_exit:
        return None
    resulting = abs(ctx.net_position + ctx.signed_qty)
    if resulting > ctx.settings.max_position:
        return f"position would become {resulting}, above max {ctx.settings.max_position}"
    return None


def check_daily_loss(ctx: CheckContext) -> str | None:
    if not ctx.is_exit and ctx.realized_pnl_today <= -ctx.settings.daily_loss_limit:
        return (
            f"daily loss limit reached (realized {ctx.realized_pnl_today:.2f}, "
            f"limit -{ctx.settings.daily_loss_limit:.2f})"
        )
    return None


def check_exit_has_position(ctx: CheckContext) -> str | None:
    if ctx.is_exit and ctx.net_position == 0:
        return f"EXIT for {ctx.alert.symbol} but no open position"
    return None


def run_checks(ctx: CheckContext, checks: list[tuple[str, Check]]) -> tuple[str, str] | None:
    """Return ``(check_name, reason)`` for the first failing check, else ``None``."""
    for name, check in checks:
        reason = check(ctx)
        if reason:
            return name, reason
    return None


def default_pipeline(guard: DuplicateGuard) -> list[tuple[str, Check]]:
    return [
        ("secret", check_secret),
        ("duplicate", guard),
        ("kill_switch", check_kill_switch),
        ("trading_window", check_trading_window),
        ("max_qty", check_max_qty),
        ("max_position", check_max_position),
        ("daily_loss", check_daily_loss),
        ("exit_position", check_exit_has_position),
    ]
