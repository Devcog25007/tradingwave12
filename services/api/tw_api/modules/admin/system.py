"""Admin: system monitoring. Health of each component and job / queue counters from the owning tables."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from wave_core import ENGINE_VERSION

from ... import __version__
from ...core.config import get_settings
from ...core.db import utcnow
from ...core.deps import ADMIN, Ctx, get_privileged_session, require
from ..ai.gateway import gateway
from ..ai.models import AiToolCall, AiUsage
from ..audit.models import AuditLog
from ..backtest.models import BacktestRun
from ..billing.models import Invoice, Subscription, WebhookEvent
from ..billing.providers import get_provider
from ..brokers.models import BrokerAccount
from ..paper.models import PaperDeployment
from .common import iso

router = APIRouter()


def _grouped(db: Session, col: Any, *where: Any) -> dict[str, int]:
    return {str(k): int(n) for k, n in db.execute(select(col, func.count()).where(*where).group_by(col)).all()}


def _redis() -> dict[str, Any]:
    url = get_settings().redis_url
    if not url:
        return {"status": "not_configured", "detail": "In-memory rate limiting (single replica only)"}
    try:
        import redis

        t = time.perf_counter()
        redis.Redis.from_url(url, socket_timeout=0.3, socket_connect_timeout=0.3).ping()
        return {"status": "ok", "latency_ms": round((time.perf_counter() - t) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001 - any failure is a health result
        return {"status": "down", "detail": type(exc).__name__}


@router.get("/system")
def system(request: Request, ctx: Ctx = Depends(require(ADMIN)),
           db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    now = utcnow()
    day = now - timedelta(hours=24)
    t = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
        database = {"status": "ok", "latency_ms": round((time.perf_counter() - t) * 1000, 1),
                    "dialect": db.get_bind().dialect.name}
    except Exception as exc:  # noqa: BLE001
        database = {"status": "down", "detail": type(exc).__name__}
    chain = gateway.status()
    ready = [p for p in chain if p["state"] == "ready"]
    pay = get_provider().info()
    started = getattr(request.app.state, "started_at", None)
    bt_status = _grouped(db, BacktestRun.status)
    bt_day = _grouped(db, BacktestRun.status, BacktestRun.created_at >= day)
    durations = db.execute(select(BacktestRun.created_at, BacktestRun.finished_at).where(
        BacktestRun.finished_at.is_not(None), BacktestRun.created_at >= day).limit(2000)).all()
    secs = sorted((f - c).total_seconds() for c, f in durations if f and c)
    p95 = secs[int(0.95 * (len(secs) - 1))] if secs else None
    sessions = _grouped(db, BrokerAccount.status)
    hooks = _grouped(db, WebhookEvent.status, WebhookEvent.received_at >= day)
    last_audit = db.execute(select(AuditLog.ts).order_by(AuditLog.seq.desc()).limit(1)).scalar_one_or_none()
    services = [
        {"id": "api", "name": "API gateway", "status": "ok", "detail": f"v{__version__}, engine {ENGINE_VERSION}"},
        {"id": "database", "name": "PostgreSQL", "status": database["status"],
         "detail": f"{database.get('dialect', '')} · {database.get('latency_ms', '—')} ms"},
        {"id": "redis", "name": "Redis", **_redis()},
        {"id": "waveai", "name": "WaveAI gateway", "status": "ok" if ready else "degraded",
         "detail": f"{len(ready)} LLM provider(s) ready" if ready else "Rule-based mode (no LLM ready)"},
        {"id": "payments", "name": "Payments", "status": "ok",
         "detail": f"{pay.name} ({pay.mode})" + ("" if pay.webhook_configured else ", webhook secret missing")},
        {"id": "broker_gateway", "name": "Broker gateway", "status": "ok",
         "detail": "Read-only; order egress locked"},
        {"id": "market_data", "name": "Market data", "status": "degraded", "detail": "Synthetic feed (vendor pending)"},
    ]
    return {
        "checked_at": iso(now), "env": get_settings().env, "version": __version__,
        "uptime_seconds": int(time.time() - started) if started else None,
        "services": services,
        "jobs": {
            "backtests": {"by_status": bt_status, "last_24h": bt_day, "p95_runtime_seconds": p95,
                          "queued": bt_status.get("queued", 0) + bt_status.get("running", 0)},
            "paper_deployments": _grouped(db, PaperDeployment.status),
            "ai": {"pending_confirmations": int(db.execute(select(func.count()).select_from(AiToolCall).where(
                AiToolCall.status == "proposed", AiToolCall.expires_at > now)).scalar_one()),
                "requests_today": int(db.execute(select(func.coalesce(func.sum(AiUsage.requests), 0)).where(
                    AiUsage.day == now.date())).scalar_one())},
            "broker_sessions": sessions,
            "billing": {"webhooks_24h": hooks,
                        "past_due": int(db.execute(select(func.count()).select_from(Subscription).where(
                            Subscription.status == "past_due")).scalar_one()),
                        "open_invoices": int(db.execute(select(func.count()).select_from(Invoice).where(
                            Invoice.status == "open")).scalar_one())},
            "audit": {"events": int(db.execute(select(func.count()).select_from(AuditLog)).scalar_one()),
                      "last_event_at": iso(last_audit)},
        },
    }
