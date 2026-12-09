"""FastAPI application factory."""

from __future__ import annotations

import hmac
import html
import json
from collections.abc import Callable
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError

from .brokers.base import Broker
from .brokers.paper import PaperBroker
from .brokers.retry import RetryingBroker
from .config import Settings
from .models import Alert
from .notifiers import ConsoleNotifier, Notifier
from .reconcile import as_dicts
from .service import BridgeService
from .store import Store

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TradingView Alert Bridge</title>
<style>
 body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#12151a;
 color:#dfe3e8;margin:0;padding:40px 24px;line-height:1.6}}
 main{{max-width:860px;margin:0 auto}}
 h1{{font-size:24px;margin:0 0 8px}} h2{{font-size:16px;margin:36px 0 12px;color:#9aa4b2}}
 .banner{{display:inline-block;padding:6px 12px;border:1px solid #3b4452;border-radius:6px;
 font-size:13px;letter-spacing:.04em;color:#c9d1db}}
 .state{{font-size:18px;margin-top:20px}} .on{{color:#ff7b72}} .off{{color:#56d364}}
 table{{width:100%;border-collapse:collapse;font-size:14px}}
 th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #262c36}}
 th{{color:#9aa4b2;font-weight:600}} .muted{{color:#7b8696}}
</style></head><body><main>
<h1>TradingView Alert Bridge</h1>
<div class="banner">PAPER TRADING &mdash; demo</div>
<div class="state">Kill switch:
 <strong class="{kill_class}">{kill_text}</strong></div>
<h2>Open positions (broker view)</h2>
<table><tr><th>Symbol</th><th>Qty</th><th>Avg price</th></tr>{positions}</table>
<h2>Last 20 orders and rejections</h2>
<table><tr><th>Time (UTC)</th><th>Result</th><th>Symbol</th><th>Action</th><th>Detail</th></tr>
{events}</table>
</main></body></html>"""


def _render_page(service: BridgeService) -> str:
    killed = service.store.is_killed()
    positions = "".join(
        f"<tr><td>{html.escape(p.symbol)}</td><td>{p.qty}</td><td>{p.avg_price:.2f}</td></tr>"
        for p in service.broker.get_positions().values()
    ) or '<tr><td colspan="3" class="muted">flat</td></tr>'
    events = "".join(
        f"<tr><td>{html.escape(e.ts[:19].replace('T', ' '))}</td><td>{html.escape(e.kind)}</td>"
        f"<td>{html.escape(e.symbol)}</td><td>{html.escape(e.action)}</td>"
        f"<td>{html.escape(e.detail)}</td></tr>"
        for e in service.store.recent_events(20)
    ) or '<tr><td colspan="5" class="muted">nothing yet</td></tr>'
    return PAGE.format(
        kill_class="on" if killed else "off",
        kill_text="ON (entries blocked)" if killed else "OFF",
        positions=positions,
        events=events,
    )


def create_app(
    settings: Settings,
    broker: Broker | None = None,
    notifier: Notifier | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Build the app. Everything with side effects is injectable, which keeps tests offline."""
    if broker is None:
        broker = PaperBroker(settings.paper_db_path, settings.slippage_bps, clock, settings.tz)
    service = BridgeService(
        settings,
        RetryingBroker(broker),
        Store(settings.bridge_db_path),
        notifier or ConsoleNotifier(),
        clock,
    )
    app = FastAPI(title="TradingView Alert Bridge", docs_url=None, redoc_url=None)
    app.state.service = service

    def require_admin(x_admin_token: str = Header(default="")) -> None:
        expected = settings.admin_token
        if not expected or not hmac.compare_digest(x_admin_token.encode(), expected.encode()):
            raise HTTPException(status_code=403, detail="admin token required")

    @app.post("/webhook")
    async def webhook(request: Request) -> JSONResponse:
        # TradingView sends text/plain when the message is not recognised as JSON,
        # so parse the raw body instead of relying on the content type.
        try:
            alert = Alert.model_validate(json.loads(await request.body()))
        except (ValueError, ValidationError) as exc:
            errors = exc.errors(include_input=False, include_url=False) if isinstance(
                exc, ValidationError
            ) else [{"msg": "body is not valid JSON"}]
            safe = [{"loc": list(e.get("loc", ())), "msg": e["msg"]} for e in errors]
            return JSONResponse({"status": "invalid", "errors": safe}, status_code=422)
        decision = await run_in_threadpool(service.handle_alert, alert)
        return JSONResponse(decision.to_response(), status_code=decision.http_status)

    @app.post("/admin/kill", dependencies=[Depends(require_admin)])
    def kill() -> dict[str, object]:
        return {"killed": True, "cancelled_orders": service.kill()}

    @app.post("/admin/resume", dependencies=[Depends(require_admin)])
    def resume() -> dict[str, object]:
        service.resume()
        return {"killed": False}

    @app.get("/reconcile")
    def reconcile_view() -> dict[str, object]:
        mismatches = service.reconcile()
        return {"ok": not mismatches, "mismatches": as_dicts(mismatches)}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def status_page() -> str:
        return _render_page(service)

    return app
