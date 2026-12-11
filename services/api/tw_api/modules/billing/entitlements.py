"""Entitlement service (FR-BIL-001): ``can(org, feature, qty)`` answered server-side.

* The plan in force comes from the organisation's current subscription and its dates, so a lapsed subscription
  falls back to Free even before the billing cycle job runs. Plan resolution is cached per process for at most
  ``CACHE_TTL`` seconds and cleared on every local subscription change.
* Usage is always counted live from the owning tables (never cached), inside the caller's transaction. On
  Postgres a transaction-scoped advisory lock per org and feature serialises concurrent checks, so two parallel
  requests cannot both take the last slot.
* Lowering a plan never deletes or stops anything: resources over the new limit stay, and only new ones are
  refused until usage is back under the limit (FR-BIL-004).

Use ``Depends(entitled("strategies"))`` on a route, or ``enforce(ctx, feature)`` in code that runs a handler
directly (WaveAI write tools).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from wave_core.bars import IST

from ...core.db import utcnow
from ...core.deps import WRITE, Ctx, require
from ..platform import flags
from .catalog import BY_CODE, FEATURE_LABELS, FEATURES, FREE, PLANS
from .models import Plan, Subscription

CACHE_TTL = 60.0
CURRENT = ("trialing", "active", "past_due")

_lock = threading.Lock()
_plan_cache: dict[uuid.UUID, tuple[float, str]] = {}
_limits_cache: dict[str, tuple[float, dict[str, int | None], str]] = {}


def invalidate(org_id: uuid.UUID | None = None) -> None:
    with _lock:
        if org_id is None:
            _plan_cache.clear()
            _limits_cache.clear()
        else:
            _plan_cache.pop(org_id, None)


def current_subscription(db: Session, org_id: uuid.UUID) -> Subscription | None:
    return db.execute(
        select(Subscription).where(Subscription.org_id == org_id, Subscription.status.in_(CURRENT))
        .order_by(Subscription.created_at.desc()).limit(1)
    ).scalar_one_or_none()


def plan_in_force(sub: Subscription | None, now: datetime, grace_days: int) -> str:
    if sub is None or sub.current_period_end is None:
        return FREE.code
    if sub.status in ("trialing", "active"):
        # tolerate a late cycle job for the grace period before falling back to Free
        return sub.plan_code if now < sub.current_period_end + timedelta(days=grace_days) else FREE.code
    if sub.status == "past_due":
        return sub.plan_code if sub.grace_until and now < sub.grace_until else FREE.code
    return FREE.code


def effective_plan_code(db: Session, org_id: uuid.UUID, *, fresh: bool = False) -> str:
    t = time.monotonic()
    if not fresh:
        with _lock:
            hit = _plan_cache.get(org_id)
            if hit and t - hit[0] < CACHE_TTL:
                return hit[1]
    code = plan_in_force(current_subscription(db, org_id), utcnow(), flags.setting(db, "billing.grace_days"))
    with _lock:
        _plan_cache[org_id] = (t, code)
    return code


def plan_limits(db: Session, code: str) -> tuple[dict[str, int | None], str]:
    """(limits, plan name) from ``billing_plans`` (catalogue fallback if the row is missing)."""
    t = time.monotonic()
    with _lock:
        hit = _limits_cache.get(code)
        if hit and t - hit[0] < CACHE_TTL:
            return hit[1], hit[2]
    row = db.get(Plan, code)
    if row is not None:
        limits, name = {f: row.entitlements.get(f) for f in FEATURES}, row.name
    else:
        p = BY_CODE.get(code, FREE)
        limits, name = dict(p.limits), p.name
    with _lock:
        _limits_cache[code] = (t, limits, name)
    return limits, name


def _ist_day_start(now: datetime) -> datetime:
    d = now.astimezone(IST)
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def usage(db: Session, org_id: uuid.UUID, feature: str, now: datetime | None = None) -> int:
    from ..ai.models import AiUsage
    from ..backtest.models import BacktestRun
    from ..brokers.models import BrokerAccount
    from ..paper.models import PaperDeployment
    from ..strategy.models import Strategy

    now = now or utcnow()
    if feature == "strategies":
        stmt = select(func.count()).select_from(Strategy).where(Strategy.org_id == org_id,
                                                                Strategy.archived_at.is_(None))
    elif feature == "backtests_per_day":
        stmt = select(func.count()).select_from(BacktestRun).where(BacktestRun.org_id == org_id,
                                                                   BacktestRun.created_at >= _ist_day_start(now))
    elif feature == "paper_deployments":
        stmt = select(func.count()).select_from(PaperDeployment).where(PaperDeployment.org_id == org_id,
                                                                       PaperDeployment.status == "running")
    elif feature == "ai_requests_per_day":
        stmt = select(func.coalesce(func.sum(AiUsage.requests), 0)).where(
            AiUsage.org_id == org_id, AiUsage.day == now.astimezone(IST).date())
    elif feature == "live_deployments":
        from ..execution.models import LiveDeployment

        stmt = select(func.count()).select_from(LiveDeployment).where(LiveDeployment.org_id == org_id,
                                                                      LiveDeployment.status == "armed")
    elif feature == "broker_accounts":
        stmt = select(func.count()).select_from(BrokerAccount).where(BrokerAccount.org_id == org_id,
                                                                     BrokerAccount.status != "unlinked")
    else:
        raise KeyError(feature)
    return int(db.execute(stmt).scalar_one())


@dataclass(frozen=True)
class Check:
    feature: str
    plan: str
    plan_name: str
    limit: int | None
    used: int
    qty: int = 1

    @property
    def allowed(self) -> bool:
        return self.limit is None or self.used + self.qty <= self.limit

    def remaining(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.used)


def check(db: Session, org_id: uuid.UUID, feature: str, qty: int = 1) -> Check:
    code = effective_plan_code(db, org_id)
    limits, name = plan_limits(db, code)
    used = usage(db, org_id, feature)
    return Check(feature, code, name, limits.get(feature), used, qty)


def upgrade_for(feature: str, current: str, needed: int) -> str | None:
    rank = BY_CODE[current].rank if current in BY_CODE else 0
    for p in PLANS:
        lim = p.limits.get(feature)
        if p.rank > rank and (lim is None or lim >= needed):
            return p.code
    return None


_HINT = {
    "strategies": "archive a strategy you no longer use",
    "backtests_per_day": "the count resets at midnight IST",
    "paper_deployments": "stop a running paper deployment",
    "ai_requests_per_day": "the count resets at midnight IST",
    "broker_accounts": "unlink an account you no longer use",
    "live_deployments": "disarm a deployment you are not using",
}


def limit_error(c: Check) -> HTTPException:
    label = FEATURE_LABELS[c.feature].lower()
    up = upgrade_for(c.feature, c.plan, (c.limit or 0) + 1)
    msg = f"Your {c.plan_name} plan includes {c.limit} {label}."
    if up:
        lim = BY_CODE[up].limits.get(c.feature)
        amount = "unlimited" if lim is None else f"{lim:,}"
        msg += f" Upgrade to {BY_CODE[up].name} for {amount}, or {_HINT[c.feature]}."
    else:
        msg += f" Contact us to raise it, or {_HINT[c.feature]}."
    return HTTPException(402, {"code": "plan_limit", "message": msg, "feature": c.feature, "limit": c.limit,
                               "used": c.used, "plan": c.plan, "upgrade_to": up})


def enforce(ctx: Ctx, feature: str, qty: int = 1) -> Check:
    if ctx.db.get_bind().dialect.name == "postgresql":
        ctx.db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"ent:{ctx.org_id}:{feature}"})
    c = check(ctx.db, ctx.org_id, feature, qty)
    if not c.allowed:
        raise limit_error(c)
    return c


def entitled(feature: str, roles: frozenset[str] = WRITE) -> Callable[..., Ctx]:
    if feature not in FEATURES:
        raise ValueError(f"unknown entitlement {feature!r}")

    def dep(ctx: Ctx = Depends(require(roles))) -> Ctx:
        enforce(ctx, feature)
        return ctx

    return dep


def snapshot(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    code = effective_plan_code(db, org_id, fresh=True)
    limits, name = plan_limits(db, code)
    out = []
    for f in FEATURES:
        used = usage(db, org_id, f)
        lim = limits.get(f)
        out.append({"feature": f, "label": FEATURE_LABELS[f], "limit": lim, "used": used,
                    "remaining": None if lim is None else max(0, lim - used),
                    "over_limit": lim is not None and used > lim,
                    "resets": "daily" if f.endswith("_per_day") else None})
    return {"plan": code, "plan_name": name, "usage": out}
