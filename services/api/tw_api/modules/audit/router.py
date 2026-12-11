from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from ...core.deps import AUDIT, Ctx, require
from ...core.db import new_session
from .models import AuditLog
from .service import to_public, verify_chain

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
def list_audit(ctx: Ctx = Depends(require(AUDIT)), limit: int = Query(100, ge=1, le=1000),
               before_seq: int | None = None, action: str | None = None) -> list[dict[str, Any]]:
    """Platform admins see every tenant; org owners see their own organisation's events."""
    stmt = select(AuditLog).order_by(AuditLog.seq.desc()).limit(limit)
    if not ctx.is_admin:
        stmt = stmt.where(AuditLog.org_id == ctx.org_id)
    if before_seq:
        stmt = stmt.where(AuditLog.seq < before_seq)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return [to_public(r) for r in ctx.db.execute(stmt).scalars()]


@router.get("/verify")
def verify(ctx: Ctx = Depends(require(AUDIT))) -> dict[str, Any]:
    """Recompute the whole (global) hash chain. Reveals only ok/length, never other tenants' rows."""
    with new_session(bypass_tenancy=True) as s:
        out = verify_chain(s)
    if not ctx.is_admin:
        out.pop("head", None)
    return out
