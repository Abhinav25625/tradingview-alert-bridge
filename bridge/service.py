"""The bridge itself: run the safety pipeline, place the order, record what happened."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .brokers.base import AmbiguousOrderError, Broker, BrokerError, Order, TransientBrokerError
from .checks import CheckContext, DuplicateGuard, default_pipeline, run_checks
from .config import Settings
from .models import Alert
from .notifiers import Notifier
from .reconcile import Mismatch, reconcile
from .store import Store

log = logging.getLogger("bridge")


@dataclass(frozen=True)
class Decision:
    accepted: bool
    http_status: int
    check: str  # which check decided ("" when accepted)
    reason: str
    order: Order | None = None

    def to_response(self) -> dict[str, object]:
        body: dict[str, object] = {
            "status": "accepted" if self.accepted else "rejected",
            "reason": self.reason,
        }
        if self.check:
            body["check"] = self.check
        if self.order:
            body["order"] = {
                "order_id": self.order.order_id,
                "status": self.order.status,
                "side": self.order.side,
                "qty": self.order.qty,
                "price": self.order.price,
            }
        return body


class BridgeService:
    def __init__(
        self,
        settings: Settings,
        broker: Broker,
        store: Store,
        notifier: Notifier,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.broker = broker
        self.store = store
        self.notifier = notifier
        self.clock = clock or (lambda: datetime.now(UTC))
        self._pipeline = default_pipeline(DuplicateGuard())
        # One alert at a time: the checks read state that the order then changes.
        self._lock = threading.Lock()

    # -- webhook ----------------------------------------------------------

    def handle_alert(self, alert: Alert) -> Decision:
        with self._lock:
            now = self.clock()
            ctx = CheckContext(
                alert=alert,
                now=now,
                settings=self.settings,
                killed=self.store.is_killed(),
                net_position=self.store.net_position(alert.symbol),
                realized_pnl_today=self._realized_today(now),
            )
            failed = run_checks(ctx, self._pipeline)
            if failed:
                check, reason = failed
                return self._reject(alert, now, check, reason, 401 if check == "secret" else 200)
            return self._execute(alert, ctx, now)

    def _realized_today(self, now: datetime) -> float:
        return self.broker.realized_pnl(now.astimezone(self.settings.tz).date())

    def _execute(self, alert: Alert, ctx: CheckContext, now: datetime) -> Decision:
        side = "BUY" if ctx.signed_qty > 0 else "SELL"
        try:
            if alert.action == "EXIT":
                order = self.broker.square_off(alert.symbol, alert.price)
                if order is None:
                    return self._reject(alert, now, "exit_position", "already flat", 200)
            else:
                order = self.broker.place_order(alert.symbol, side, ctx.order_qty, alert.price)
        except AmbiguousOrderError as exc:
            # The order may or may not exist. Stop trading and let a human check the broker.
            self.store.set_killed(True)
            self._event(now, "ERROR", alert, None, str(exc))
            self.notifier.send(
                "AMBIGUOUS ORDER - kill switch ON", f"{alert.symbol} {alert.action}: {exc}"
            )
            log.error("ambiguous order", extra={"data": {"alert": alert.public_dict()}})
            return Decision(False, 502, "broker", "order outcome unknown; kill switch engaged")
        except TransientBrokerError as exc:  # retries exhausted; the order was never sent
            return self._reject(alert, now, "broker", f"broker unavailable: {exc}", 503)
        except BrokerError as exc:
            return self._reject(alert, now, "broker", f"broker error: {exc}", 502)

        if order.status != "FILLED":
            reason = f"broker rejected: {order.reason}"
            return self._reject(alert, now, "broker", reason, 200, order)

        filled = order.qty if order.side == "BUY" else -order.qty
        self.store.apply_fill(alert.symbol, filled)
        detail = f"{order.order_id} {order.side} {order.qty} @ {order.price}"
        self._event(now, "FILLED", alert, order.qty, detail)
        log.info("order filled", extra={"data": {"alert": alert.public_dict(), "order": detail}})
        self.notifier.send("Order filled (paper)", f"{alert.symbol} {detail}")
        return Decision(True, 200, "", "order filled", order)

    def _reject(
        self, alert: Alert, now: datetime, check: str, reason: str, status: int,
        order: Order | None = None,
    ) -> Decision:
        self._event(now, "REJECTED", alert, alert.qty, f"{check}: {reason}")
        log.warning(
            "alert rejected",
            extra={"data": {"check": check, "reason": reason, "alert": alert.public_dict()}},
        )
        # Never notify for failed-secret requests: anyone on the internet can trigger those.
        if check != "secret":
            self.notifier.send("Alert rejected", f"{alert.symbol} {alert.action}: {reason}")
        return Decision(False, status, check, reason, order)

    def _event(self, now: datetime, kind: str, alert: Alert, qty: int | None, detail: str) -> None:
        self.store.add_event(now.isoformat(), kind, alert.symbol, alert.action, qty, detail)

    # -- admin ------------------------------------------------------------

    def kill(self) -> int:
        """Engage the kill switch and cancel working orders. Positions are NOT closed."""
        with self._lock:
            self.store.set_killed(True)
            cancelled = self.broker.cancel_all()
            self.store.add_event(
                self.clock().isoformat(), "KILL", "", "", None, f"cancelled {cancelled}"
            )
        log.warning("kill switch ON", extra={"data": {"cancelled": cancelled}})
        self.notifier.send("Kill switch ON", "New entries blocked; EXIT still allowed.")
        return cancelled

    def resume(self) -> None:
        with self._lock:
            self.store.set_killed(False)
            self.store.add_event(self.clock().isoformat(), "RESUME", "", "", None, "")
        log.warning("kill switch OFF")
        self.notifier.send("Kill switch OFF", "Trading resumed.")

    def reconcile(self) -> list[Mismatch]:
        return reconcile(self.store.book(), self.broker.get_positions())
