"""Request context: authentication, tenancy binding and RBAC."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import new_session
from .security import TokenError, decode_token

bearer = HTTPBearer(auto_error=False)

# Permissions by role. "admin" is the platform-admin role (users.is_platform_admin).
READ = frozenset({"owner", "trader", "viewer", "developer", "admin"})
WRITE = frozenset({"owner", "trader", "developer", "admin"})
AUDIT = frozenset({"owner", "admin"})
ADMIN = frozenset({"admin"})


@dataclass
class Ctx:
    db: Session
    user_id: uuid.UUID
    email: str
    org_id: uuid.UUID
    role: str
    ip: str | None
    mfa: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def audit(self, action: str, entity: str | None = None, entity_id: Any = None, **data: Any) -> None:
        from ..modules.audit.service import append

        append(self.db, action, actor=str(self.user_id), actor_email=self.email, org_id=self.org_id,
               entity=entity, entity_id=entity_id, data=data, ip=self.ip)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_session() -> Iterator[Session]:
    s = new_session()
    try:
        yield s
    finally:
        s.close()


def get_privileged_session() -> Iterator[Session]:
    """Tenancy-bypassing session: auth flows and platform-admin views only."""
    s = new_session(bypass_tenancy=True)
    try:
        yield s
    finally:
        s.close()


def _unauthorized(msg: str = "Not authenticated") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, msg, headers={"WWW-Authenticate": "Bearer"})


def get_ctx(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_session),
) -> Ctx:
    from ..modules.identity.models import OrgMember, User

    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        claims = decode_token(creds.credentials, typ="access")
        user_id = uuid.UUID(claims["sub"])
        org_id = uuid.UUID(claims["org"])
    except (TokenError, KeyError, ValueError) as exc:
        raise _unauthorized(str(exc) if isinstance(exc, TokenError) else "invalid token") from exc
    db.info["org_id"] = org_id  # bind tenancy before any tenant query
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("user not found or disabled")
    member = db.execute(select(OrgMember).where(OrgMember.user_id == user_id)).scalar_one_or_none()
    if member is None:
        raise _unauthorized("no membership in this organisation")
    role = "admin" if user.is_platform_admin else member.role
    if claims.get("role") == "admin" and role != "admin":
        raise _unauthorized("admin role revoked; sign in again")
    return Ctx(db=db, user_id=user.id, email=user.email, org_id=org_id, role=role, ip=client_ip(request),
               mfa="mfa" in (claims.get("amr") or []))


def require(roles: frozenset[str]) -> Callable[[Ctx], Ctx]:
    def dep(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"role '{ctx.role}' is not allowed to do this")
        return ctx

    return dep


def require_admin_mfa(ctx: Ctx = Depends(require(ADMIN))) -> Ctx:
    """Admin mutations: platform admin whose current session was verified with a second factor (PRD M20 AC1)."""
    from .config import get_settings

    if get_settings().admin_require_mfa and not ctx.mfa:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This admin action needs an MFA-verified session. "
                                                       "Enable MFA in Settings and sign in again.")
    return ctx


def optional_ctx(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_session),
) -> Ctx | None:
    if creds is None:
        return None
    try:
        return get_ctx(request, creds, db)
    except HTTPException:
        return None
