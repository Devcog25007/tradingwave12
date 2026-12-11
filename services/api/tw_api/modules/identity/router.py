"""identity-svc: sign-up, sign-in, MFA (TOTP), current user."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.db import utcnow
from ...core.deps import Ctx, client_ip, get_ctx, get_privileged_session
from ...core.security import (
    TokenError,
    access_token,
    burn_password_check,
    decode_token,
    decrypt,
    encrypt,
    hash_password,
    mfa_token,
    new_totp_secret,
    password_problems,
    totp_uri,
    verify_password,
    verify_totp,
)
from ..audit.service import append
from ..platform import flags
from .models import MfaFactor, Org, OrgMember, User

router = APIRouter(prefix="/auth", tags=["identity"])


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class MfaVerifyIn(BaseModel):
    mfa_token: str
    code: str


class CodeIn(BaseModel):
    code: str


def _membership(db: Session, user: User) -> OrgMember:
    m = db.execute(
        select(OrgMember).where(OrgMember.user_id == user.id, OrgMember.org_id == user.default_org_id)
    ).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "account has no organisation membership")
    return m


def user_public(user: User, member: OrgMember) -> dict[str, object]:
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "mfa_enrolled": user.mfa_enrolled,
        "org_id": str(member.org_id),
        "role": "admin" if user.is_platform_admin else member.role,
        "created_at": user.created_at.isoformat(),
    }


def _issue(db: Session, user: User, *, mfa: bool = False) -> dict[str, object]:
    m = _membership(db, user)
    role = "admin" if user.is_platform_admin else m.role
    return {"access_token": access_token(user.id, m.org_id, role, mfa=mfa), "token_type": "bearer",
            "user": user_public(user, m)}


def create_user_with_org(db: Session, email: str, password: str, full_name: str, *, role: str = "owner",
                         platform_admin: bool = False, org_name: str | None = None) -> User:
    org = Org(name=org_name or f"{full_name}'s workspace", type="individual", country_code="IN")
    db.add(org)
    db.flush()
    user = User(email=email.lower(), password_hash=hash_password(password), full_name=full_name,
                default_org_id=org.id, is_platform_admin=platform_admin)
    db.add(user)
    db.flush()
    db.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
    db.flush()
    return user


@router.post("/signup", status_code=201)
def signup(body: SignupIn, request: Request, db: Session = Depends(get_privileged_session)) -> dict[str, object]:
    if not flags.enabled(db, "signup.open"):
        raise HTTPException(503, "New sign-ups are paused. Please try again later.")
    email = body.email.lower()
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(422, "Password needs " + ", ".join(problems) + ".")
    if db.execute(select(func.count()).select_from(User).where(User.email == email)).scalar_one():
        raise HTTPException(409, "An account with this email already exists.")
    user = create_user_with_org(db, email, body.password, body.full_name.strip())
    append(db, "auth.signup", actor=str(user.id), actor_email=email, org_id=user.default_org_id,
           entity="user", entity_id=user.id, ip=client_ip(request))
    db.commit()
    return _issue(db, user)


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_privileged_session)) -> dict[str, object]:
    email = body.email.lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None:
        burn_password_check(body.password)
    if user is None or not user.is_active or not verify_password(user.password_hash, body.password):
        append(db, "auth.login_failed", actor="anonymous", actor_email=email,
               org_id=user.default_org_id if user else None, ip=client_ip(request))
        db.commit()
        raise HTTPException(401, "Invalid email or password.")
    if user.mfa_enrolled:
        append(db, "auth.login_mfa_challenge", actor=str(user.id), actor_email=email, org_id=user.default_org_id,
               ip=client_ip(request))
        db.commit()
        return {"mfa_required": True, "mfa_token": mfa_token(user.id)}
    user.last_login_at = utcnow()
    append(db, "auth.login", actor=str(user.id), actor_email=email, org_id=user.default_org_id, ip=client_ip(request))
    db.commit()
    return _issue(db, user)


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, request: Request, db: Session = Depends(get_privileged_session)) -> dict[str, object]:
    try:
        claims = decode_token(body.mfa_token, typ="mfa")
    except TokenError as exc:
        raise HTTPException(401, f"MFA session {exc}; sign in again.") from exc
    user = db.get(User, uuid.UUID(claims["sub"]))
    factor = (
        db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.enabled.is_(True))).scalar_one_or_none()
        if user else None
    )
    if user is None or factor is None:
        raise HTTPException(401, "MFA is not set up for this account.")
    step = verify_totp(decrypt(factor.secret_encrypted, aad=str(factor.id)), body.code, factor.last_used_step)
    if step is None:
        append(db, "auth.mfa_failed", actor=str(user.id), actor_email=user.email, org_id=user.default_org_id,
               ip=client_ip(request))
        db.commit()
        raise HTTPException(401, "Invalid or already-used code.")
    factor.last_used_step = step
    user.last_login_at = utcnow()
    append(db, "auth.login", actor=str(user.id), actor_email=user.email, org_id=user.default_org_id,
           data={"mfa": True}, ip=client_ip(request))
    db.commit()
    return _issue(db, user, mfa=True)


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx)) -> dict[str, object]:
    user = ctx.db.get(User, ctx.user_id)
    member = ctx.db.execute(select(OrgMember).where(OrgMember.user_id == ctx.user_id)).scalar_one()
    assert user is not None
    return user_public(user, member) | {"session_mfa": ctx.mfa}


@router.post("/mfa/setup")
def mfa_setup(ctx: Ctx = Depends(get_ctx)) -> dict[str, str]:
    """Start TOTP enrolment. Replaces any pending (not yet enabled) secret."""
    user = ctx.db.get(User, ctx.user_id)
    assert user is not None
    if user.mfa_enrolled:
        raise HTTPException(409, "MFA is already enabled.")
    for f in ctx.db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id)).scalars():
        ctx.db.delete(f)
    secret = new_totp_secret()
    factor = MfaFactor(id=uuid.uuid4(), user_id=user.id, kind="totp", enabled=False, secret_encrypted=b"")
    factor.secret_encrypted = encrypt(secret, aad=str(factor.id))
    ctx.db.add(factor)
    ctx.audit("auth.mfa_setup_started", "user", user.id)
    ctx.db.commit()
    return {"secret": secret, "otpauth_uri": totp_uri(secret, user.email)}


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, object]:
    user = ctx.db.get(User, ctx.user_id)
    assert user is not None
    factor = ctx.db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id)).scalar_one_or_none()
    if factor is None:
        raise HTTPException(400, "Call /auth/mfa/setup first.")
    if factor.enabled:
        raise HTTPException(409, "MFA is already enabled.")
    step = verify_totp(decrypt(factor.secret_encrypted, aad=str(factor.id)), body.code, None)
    if step is None:
        raise HTTPException(400, "That code is not valid; check your authenticator's clock and try the current code.")
    factor.enabled = True
    factor.last_used_step = step
    user.mfa_enrolled = True
    ctx.audit("auth.mfa_enabled", "user", user.id)
    ctx.db.commit()
    return {"mfa_enrolled": True}
