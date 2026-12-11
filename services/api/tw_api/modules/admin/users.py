"""Admin: user search, detail, suspend / reactivate, role change, MFA reset."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ...core.deps import ADMIN, Ctx, get_privileged_session, require, require_admin_mfa
from ..audit.models import AuditLog
from ..audit.service import to_public
from ..billing import entitlements
from ..billing.service import subscription_public
from ..brokers.models import BrokerAccount
from ..identity.models import ROLES, MfaFactor, Org, OrgMember, User
from .common import Reason, admin_audit, iso

router = APIRouter()


class RoleIn(Reason):
    role: Literal["owner", "trader", "viewer", "developer", "admin"]


def _row(u: User, role: str, org_name: str, plan: str | None = None) -> dict[str, Any]:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name, "mfa_enrolled": u.mfa_enrolled,
            "org_id": str(u.default_org_id), "org_name": org_name, "role": "admin" if u.is_platform_admin else role,
            "org_role": role, "is_platform_admin": u.is_platform_admin, "is_active": u.is_active,
            "status": "active" if u.is_active else "suspended", "plan": plan, "created_at": iso(u.created_at),
            "last_login_at": iso(u.last_login_at)}


def _get(db: Session, user_id: uuid.UUID) -> tuple[User, OrgMember, Org]:
    row = db.execute(
        select(User, OrgMember, Org)
        .join(OrgMember, (OrgMember.user_id == User.id) & (OrgMember.org_id == User.default_org_id))
        .join(Org, Org.id == User.default_org_id).where(User.id == user_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "User not found")
    return row[0], row[1], row[2]


@router.get("/users")
def users(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
          q: str = Query("", max_length=120), status: Literal["", "active", "suspended"] = "",
          role: str = Query("", max_length=20), limit: int = Query(200, ge=1, le=1000),
          offset: int = Query(0, ge=0)) -> list[dict[str, Any]]:
    stmt = (select(User, OrgMember.role, Org.name)
            .join(OrgMember, (OrgMember.user_id == User.id) & (OrgMember.org_id == User.default_org_id))
            .join(Org, Org.id == User.default_org_id))
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like),
                              func.lower(Org.name).like(like)))
    if status:
        stmt = stmt.where(User.is_active.is_(status == "active"))
    if role == "admin":
        stmt = stmt.where(User.is_platform_admin.is_(True))
    elif role:
        stmt = stmt.where(OrgMember.role == role, User.is_platform_admin.is_(False))
    rows = db.execute(stmt.order_by(User.created_at).offset(offset).limit(limit)).all()
    out = [_row(u, r, n, entitlements.effective_plan_code(db, u.default_org_id)) for u, r, n in rows]
    admin_audit(db, ctx, "admin.users_list", query=q[:60] or None, status=status or None, results=len(out))
    db.commit()
    return out


@router.get("/users/{user_id}")
def user_detail(user_id: uuid.UUID, ctx: Ctx = Depends(require(ADMIN)),
                db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    u, m, org = _get(db, user_id)
    sub = entitlements.current_subscription(db, org.id)
    brokers = db.execute(select(BrokerAccount.broker, BrokerAccount.status, BrokerAccount.client_code_hint)
                         .where(BrokerAccount.user_id == u.id, BrokerAccount.status != "unlinked")).all()
    events = db.execute(select(AuditLog).where(or_(AuditLog.actor == str(u.id), AuditLog.entity_id == str(u.id)))
                        .order_by(AuditLog.seq.desc()).limit(25)).scalars()
    out = _row(u, m.role, org.name, entitlements.effective_plan_code(db, org.id, fresh=True)) | {
        "org_type": org.type, "country_code": org.country_code,
        "subscription": subscription_public(sub),
        "usage": entitlements.snapshot(db, org.id)["usage"],
        "broker_accounts": [{"broker": b, "status": s, "client_code": c} for b, s, c in brokers],
        "recent_events": [to_public(e) for e in events],
    }
    admin_audit(db, ctx, "admin.user_viewed", "user", u.id, org_id=org.id)
    db.commit()
    return out


def _not_self(ctx: Ctx, u: User) -> None:
    if u.id == ctx.user_id:
        raise HTTPException(409, "You can't do this to your own account; ask another admin")


@router.post("/users/{user_id}/suspend")
def suspend(user_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
            db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    u, m, org = _get(db, user_id)
    _not_self(ctx, u)
    if not u.is_active:
        raise HTTPException(409, "User is already suspended")
    u.is_active = False
    admin_audit(db, ctx, "admin.user_suspended", "user", u.id, org_id=org.id, reason=body.reason,
                before={"is_active": True}, after={"is_active": False})
    db.commit()
    return _row(u, m.role, org.name)


@router.post("/users/{user_id}/reactivate")
def reactivate(user_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
               db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    u, m, org = _get(db, user_id)
    if u.is_active:
        raise HTTPException(409, "User is already active")
    u.is_active = True
    admin_audit(db, ctx, "admin.user_reactivated", "user", u.id, org_id=org.id, reason=body.reason,
                before={"is_active": False}, after={"is_active": True})
    db.commit()
    return _row(u, m.role, org.name)


@router.post("/users/{user_id}/role")
def change_role(user_id: uuid.UUID, body: RoleIn, ctx: Ctx = Depends(require_admin_mfa),
                db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    u, m, org = _get(db, user_id)
    _not_self(ctx, u)
    before = {"org_role": m.role, "platform_admin": u.is_platform_admin}
    if body.role == "admin":
        if u.is_platform_admin:
            raise HTTPException(409, "User is already a platform admin")
        if not u.mfa_enrolled:
            raise HTTPException(409, "The user must enable MFA before they can be made an admin")
        u.is_platform_admin = True
    else:
        assert body.role in ROLES
        if u.is_platform_admin:
            admins = db.execute(select(func.count()).select_from(User).where(User.is_platform_admin.is_(True),
                                                                             User.is_active.is_(True))).scalar_one()
            if admins <= 1:
                raise HTTPException(409, "At least one active platform admin must remain")
        if m.role == "owner" and body.role != "owner":
            owners = db.execute(select(func.count()).select_from(OrgMember).where(
                OrgMember.org_id == org.id, OrgMember.role == "owner")).scalar_one()
            if owners <= 1:
                raise HTTPException(409, "This is the organisation's only owner; make someone else owner first")
        u.is_platform_admin = False
        m.role = body.role
    after = {"org_role": m.role, "platform_admin": u.is_platform_admin}
    if before == after:
        raise HTTPException(409, "No change")
    admin_audit(db, ctx, "admin.user_role_changed", "user", u.id, org_id=org.id, reason=body.reason,
                before=before, after=after)
    db.commit()
    return _row(u, m.role, org.name)


@router.post("/users/{user_id}/mfa-reset")
def mfa_reset(user_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
              db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    u, m, org = _get(db, user_id)
    _not_self(ctx, u)
    factors = db.execute(select(MfaFactor).where(MfaFactor.user_id == u.id)).scalars().all()
    if not factors and not u.mfa_enrolled:
        raise HTTPException(409, "User has no MFA factor to reset")
    for f in factors:
        db.delete(f)
    u.mfa_enrolled = False
    admin_audit(db, ctx, "admin.user_mfa_reset", "user", u.id, org_id=org.id, reason=body.reason,
                before={"mfa_enrolled": True, "factors": len(factors)}, after={"mfa_enrolled": False, "factors": 0})
    db.commit()
    return _row(u, m.role, org.name)
