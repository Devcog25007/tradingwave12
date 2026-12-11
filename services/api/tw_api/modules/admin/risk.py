"""Admin: risk limits and kill switches (Phase 7).

* Platform and per-organisation risk limits (ceilings every user limit is merged under). MFA-verified admin
  session + reason; audited with before / after.
* Kill switches at any scope including platform-wide. Engaging is one admin; **releasing** any switch engaged by an
  admin, at org or platform scope, or on a user's behalf needs two different admins (maker-checker): one requests
  the release, another approves it.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.db import utcnow
from ...core.deps import ADMIN, Ctx, get_privileged_session, require, require_admin_mfa
from ..execution.models import ExecutionAccount, KillSwitchRow, LiveDeployment, OrderRow, RiskLimitRow
from ..execution.router import LimitsIn
from ..execution.service import (
    ACTIVE_KS,
    TERMINAL_STATES,
    engage,
    kill_public,
    limit_layers,
    set_limit_row,
)
from ..identity.models import Org
from .common import Reason, admin_audit, iso

router = APIRouter(prefix="/risk")


class AdminLimitsIn(Reason):
    scope: Literal["platform", "org"]
    org_id: uuid.UUID | None = None
    limits: LimitsIn


class AdminKillIn(Reason):
    scope: Literal["deployment", "strategy", "account", "user", "org", "platform"]
    target_id: uuid.UUID | None = None


def _ks(db: Session, ks_id: uuid.UUID) -> KillSwitchRow:
    r = db.get(KillSwitchRow, ks_id)
    if r is None:
        raise HTTPException(404, "Kill switch not found")
    return r


@router.get("/overview")
def overview(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    from wave_core.execution import PLATFORM_DEFAULT_LIMITS

    since = utcnow() - timedelta(hours=24)

    def count(*where: Any) -> int:
        return int(db.execute(select(func.count()).select_from(OrderRow).where(*where)).scalar_one())

    states = dict(db.execute(select(OrderRow.state, func.count()).where(OrderRow.created_at >= since)
                             .group_by(OrderRow.state)).all())  # type: ignore[arg-type]
    rejects = dict(db.execute(select(OrderRow.reject_reason, func.count()).where(
        OrderRow.created_at >= since, OrderRow.state == "rejected").group_by(OrderRow.reject_reason)).all())  # type: ignore[arg-type]
    switches = db.execute(select(KillSwitchRow).order_by(KillSwitchRow.engaged_at.desc()).limit(100)).scalars().all()
    org_rows = db.execute(select(RiskLimitRow).where(RiskLimitRow.scope == "org")).scalars().all()
    names = dict(db.execute(select(Org.id, Org.name).where(Org.id.in_([r.target_id for r in org_rows] or [None]))).all())  # type: ignore[arg-type]
    plat = db.execute(select(RiskLimitRow).where(RiskLimitRow.scope == "platform")).scalar_one_or_none()
    return {
        "mode": "sandbox", "live_trading": False,
        "platform_limits": plat.limits if plat else PLATFORM_DEFAULT_LIMITS.to_dict(),
        "platform_limits_source": "custom" if plat else "default",
        "platform_limits_updated_by": plat.updated_by if plat else None,
        "org_limits": [{"org_id": str(r.target_id), "org_name": names.get(r.target_id), "limits": r.limits,
                        "updated_by": r.updated_by, "updated_at": iso(r.updated_at)} for r in org_rows],
        "armed_deployments": int(db.execute(select(func.count()).select_from(LiveDeployment).where(
            LiveDeployment.status == "armed")).scalar_one()),
        "sandbox_accounts": int(db.execute(select(func.count()).select_from(ExecutionAccount)).scalar_one()),
        "working_orders": count(OrderRow.state.not_in(TERMINAL_STATES)),
        "unreconciled_orders": count(OrderRow.needs_reconcile.is_(True)),
        "orders_24h": states, "rejects_24h": {k or "unknown": v for k, v in rejects.items()},
        "kill_switches": [kill_public(r) for r in switches],
        "active_kill_switches": sum(1 for r in switches if r.status in ACTIVE_KS),
        "pending_releases": sum(1 for r in switches if r.status == "release_pending"),
    }


@router.put("/limits", summary="Set platform or organisation risk limits (ceilings)")
def put_limits(body: AdminLimitsIn, ctx: Ctx = Depends(require_admin_mfa),
               db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    if body.scope == "org":
        if body.org_id is None or db.get(Org, body.org_id) is None:
            raise HTTPException(404, "Organisation not found")
        target, org = body.org_id, body.org_id
    else:
        target, org = None, None
    existing = db.execute(select(RiskLimitRow).where(RiskLimitRow.scope == body.scope,
                                                     (RiskLimitRow.target_id == target) if target else
                                                     RiskLimitRow.target_id.is_(None))).scalar_one_or_none()
    before = dict(existing.limits) if existing else None
    row = set_limit_row(db, body.scope, target, org, body.limits.limits(), ctx.email, body.reason)
    admin_audit(db, ctx, "admin.risk_limits_changed", "risk_limits", row.id, org_id=org, reason=body.reason,
                before=before, after=row.limits, scope=body.scope)
    db.commit()
    return {"scope": body.scope, "org_id": str(org) if org else None, "limits": row.limits}


@router.get("/limits/{org_id}")
def org_limits(org_id: uuid.UUID, ctx: Ctx = Depends(require(ADMIN)),
               db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    if db.get(Org, org_id) is None:
        raise HTTPException(404, "Organisation not found")
    layers = limit_layers(db, org_id, uuid.UUID(int=0))
    return {k: (v.to_dict() if v else None) for k, v in layers.items() if k != "user"}


@router.post("/kill-switches", status_code=201, summary="Engage a kill switch at any scope")
def admin_engage(body: AdminKillIn, ctx: Ctx = Depends(require_admin_mfa),
                 db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    org_id: uuid.UUID | None
    if body.scope == "platform":
        target, org_id = None, None
    else:
        if body.target_id is None:
            raise HTTPException(422, f"target_id is required for scope {body.scope}")
        target = body.target_id
        org_id = _org_of(db, body.scope, target)
    row, report = engage(db, scope=body.scope, target_id=target, org_id=org_id, reason=body.reason,
                         actor=str(ctx.user_id), email=ctx.email, role="admin", ip=ctx.ip)
    admin_audit(db, ctx, "admin.kill_switch_engaged", "kill_switch", row.id, org_id=org_id, reason=body.reason,
                scope=body.scope, target_id=str(target) if target else None, **report)
    db.commit()
    return kill_public(row) | {"report": report}


def _org_of(db: Session, scope: str, target: uuid.UUID) -> uuid.UUID:
    from ..identity.models import User
    from ..strategy.models import Strategy

    if scope == "org":
        if db.get(Org, target) is None:
            raise HTTPException(404, "Organisation not found")
        return target
    model: Any = {"deployment": LiveDeployment, "account": ExecutionAccount, "strategy": Strategy}.get(scope)
    if model is not None:
        obj = db.get(model, target)
        if obj is None:
            raise HTTPException(404, f"{scope} not found")
        return obj.org_id  # type: ignore[no-any-return]
    u = db.get(User, target)
    if u is None:
        raise HTTPException(404, "User not found")
    return u.default_org_id  # type: ignore[no-any-return]


@router.post("/kill-switches/{ks_id}/request-release", summary="Maker: ask for a kill switch to be released")
def request_release(ks_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
                    db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    r = _ks(db, ks_id)
    if r.status != "active":
        raise HTTPException(409, f"Kill switch is {r.status}")
    r.status, r.release_requested_by, r.release_requested_email = "release_pending", str(ctx.user_id), ctx.email
    r.release_requested_at, r.release_reason = utcnow(), body.reason
    admin_audit(db, ctx, "admin.kill_switch_release_requested", "kill_switch", r.id, org_id=r.org_id,
                reason=body.reason, scope=r.scope)
    db.commit()
    return kill_public(r)


@router.post("/kill-switches/{ks_id}/approve-release", summary="Checker: a second admin approves the release")
def approve_release(ks_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
                    db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    r = _ks(db, ks_id)
    if r.status != "release_pending":
        raise HTTPException(409, "No release request is pending for this kill switch")
    if r.release_requested_by == str(ctx.user_id):
        admin_audit(db, ctx, "admin.kill_switch_release_denied", "kill_switch", r.id, org_id=r.org_id,
                    reason=body.reason, rule="maker cannot approve their own request")
        db.commit()
        raise HTTPException(403, "Maker-checker: a different admin must approve this release")
    r.status, r.released_by, r.released_by_email, r.released_at = "released", str(ctx.user_id), ctx.email, utcnow()
    admin_audit(db, ctx, "admin.kill_switch_released", "kill_switch", r.id, org_id=r.org_id, reason=body.reason,
                scope=r.scope, maker=r.release_requested_email, checker=ctx.email)
    db.commit()
    return kill_public(r)


@router.post("/kill-switches/{ks_id}/reject-release", summary="Checker: keep the kill switch engaged")
def reject_release(ks_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
                   db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    r = _ks(db, ks_id)
    if r.status != "release_pending":
        raise HTTPException(409, "No release request is pending for this kill switch")
    r.status = "active"
    admin_audit(db, ctx, "admin.kill_switch_release_rejected", "kill_switch", r.id, org_id=r.org_id,
                reason=body.reason, maker=r.release_requested_email)
    r.release_requested_by = r.release_requested_email = None
    r.release_requested_at = None
    db.commit()
    return kill_public(r)
