"""Admin: security posture and audit-log search with hash-chain verification."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.db import utcnow
from ...core.deps import ADMIN, Ctx, get_privileged_session, require
from ..audit.models import AuditLog
from ..audit.service import to_public, verify_chain
from ..identity.models import User
from .common import admin_audit

router = APIRouter()


@router.get("/security")
def security(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    day = utcnow() - timedelta(hours=24)

    def count(*where: Any) -> int:
        return int(db.execute(select(func.count()).select_from(AuditLog).where(*where)).scalar_one())

    def users(*where: Any) -> int:
        return int(db.execute(select(func.count()).select_from(User).where(*where)).scalar_one())

    failed = db.execute(select(AuditLog.actor_email, AuditLog.ip).where(
        AuditLog.action == "auth.login_failed", AuditLog.ts >= day)).all()
    by_email = Counter(e or "unknown" for e, _ in failed).most_common(5)
    by_ip = Counter(ip or "unknown" for _, ip in failed).most_common(5)
    return {
        "window_hours": 24,
        "logins": count(AuditLog.action == "auth.login", AuditLog.ts >= day),
        "failed_logins": len(failed),
        "mfa_failures": count(AuditLog.action == "auth.mfa_failed", AuditLog.ts >= day),
        "admin_actions": count(AuditLog.action.like("admin.%"), AuditLog.ts >= day),
        "denied_ai_tools": count(AuditLog.action == "ai.tool_denied", AuditLog.ts >= day),
        "live_gate_hits": count(AuditLog.action.like("live.%"), AuditLog.ts >= day),
        "top_failed_emails": [{"email": e, "count": n} for e, n in by_email],
        "top_failed_ips": [{"ip": i, "count": n} for i, n in by_ip],
        "users": {"total": users(), "suspended": users(User.is_active.is_(False)),
                  "mfa_enrolled": users(User.mfa_enrolled.is_(True)),
                  "admins": users(User.is_platform_admin.is_(True)),
                  "admins_without_mfa": users(User.is_platform_admin.is_(True), User.mfa_enrolled.is_(False))},
    }


@router.get("/audit")
def audit_search(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
                 actor: str = Query("", max_length=320), action: str = Query("", max_length=80),
                 entity: str = Query("", max_length=80), org_id: str = Query("", max_length=36),
                 since: datetime | None = None, until: datetime | None = None,
                 before_seq: int | None = None, limit: int = Query(100, ge=1, le=1000)) -> dict[str, Any]:
    """Filters combine with AND. ``action`` matches a prefix (``billing.`` finds every billing event)."""
    stmt = select(AuditLog)
    if actor:
        stmt = stmt.where((func.lower(AuditLog.actor_email).like(f"%{actor.lower()}%")) | (AuditLog.actor == actor))
    if action:
        stmt = stmt.where(AuditLog.action.like(f"{action}%"))
    if entity:
        stmt = stmt.where(AuditLog.entity == entity)
    if org_id:
        stmt = stmt.where(AuditLog.org_id == _uuid_or_none(org_id))
    if since:
        stmt = stmt.where(AuditLog.ts >= since)
    if until:
        stmt = stmt.where(AuditLog.ts <= until)
    if before_seq:
        stmt = stmt.where(AuditLog.seq < before_seq)
    rows = db.execute(stmt.order_by(AuditLog.seq.desc()).limit(limit)).scalars().all()
    admin_audit(db, ctx, "admin.audit_searched", filters={k: v for k, v in {
        "actor": actor, "action": action, "entity": entity, "org_id": org_id}.items() if v}, results=len(rows))
    db.commit()
    return {"items": [to_public(r) for r in rows], "next_before_seq": rows[-1].seq if len(rows) == limit else None}


def _uuid_or_none(v: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(v)
    except ValueError:
        return None


@router.post("/audit/verify")
def audit_verify(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    result = verify_chain(db)
    admin_audit(db, ctx, "admin.audit_verified", ok=result["ok"], length=result["length"],
                broken_at=result.get("broken_at"))
    db.commit()
    return result | {"verified_at": utcnow().isoformat()}
