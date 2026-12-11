"""Shared pieces for the super-admin console.

Every admin endpoint uses a tenancy-bypassing session by design and requires the platform ``admin`` role; every
mutation also needs an MFA-verified session (``require_admin_mfa``), a written reason, and is appended to the
hash-chained audit log with its before / after state (PRD M20 AC2) in the same transaction as the change.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.deps import Ctx
from ..audit.service import append


class Reason(BaseModel):
    reason: str = Field(min_length=5, max_length=300, description="Why: recorded in the audit log")


def admin_audit(db: Session, ctx: Ctx, action: str, entity: str | None = None, entity_id: Any = None, *,
                org_id: Any = None, reason: str | None = None, before: Any = None, after: Any = None,
                **data: Any) -> None:
    payload: dict[str, Any] = dict(data)
    if reason is not None:
        payload["reason"] = reason
    if before is not None or after is not None:
        payload["before"], payload["after"] = before, after
    payload["admin_mfa"] = ctx.mfa
    append(db, action, actor=str(ctx.user_id), actor_email=ctx.email, org_id=org_id, entity=entity,
           entity_id=entity_id, data=payload, ip=ctx.ip)


def iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None
