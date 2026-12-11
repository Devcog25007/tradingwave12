"""Passwords (argon2id), JWTs, TOTP and field encryption."""

from __future__ import annotations

import base64
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

_ph = PasswordHasher()  # argon2id with library defaults (RFC 9106 recommended parameters)
ISSUER = "tradingwave"
ALGO = "HS256"


class TokenError(Exception):
    pass


# ---------------------------------------------------------------- passwords


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


_DUMMY_HASH = _ph.hash("timing-equaliser")


def burn_password_check(password: str) -> None:
    """Run a verify against a dummy hash so unknown emails cost the same time."""
    verify_password(_DUMMY_HASH, password)


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("at least 10 characters")
    if password.lower() == password or password.upper() == password:
        problems.append("upper- and lower-case letters")
    if not any(c.isdigit() for c in password):
        problems.append("a digit")
    return problems


# ---------------------------------------------------------------- JWT


def create_token(sub: uuid.UUID, *, typ: str, ttl: timedelta, claims: dict[str, Any] | None = None) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "iss": ISSUER,
        "sub": str(sub),
        "typ": typ,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    payload.update(claims or {})
    return jwt.encode(payload, get_settings().jwt_secret, algorithm=ALGO)


def access_token(user_id: uuid.UUID, org_id: uuid.UUID, role: str, *, mfa: bool = False) -> str:
    """``amr`` records how the session was authenticated; admin mutations require ``mfa`` in it."""
    s = get_settings()
    return create_token(user_id, typ="access", ttl=timedelta(minutes=s.jwt_ttl_minutes),
                        claims={"org": str(org_id), "role": role, "amr": ["pwd", "mfa"] if mfa else ["pwd"]})


def mfa_token(user_id: uuid.UUID) -> str:
    return create_token(user_id, typ="mfa", ttl=timedelta(minutes=get_settings().mfa_token_ttl_minutes))


def decode_token(token: str, *, typ: str) -> dict[str, Any]:
    try:
        data = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGO], issuer=ISSUER,
                          options={"require": ["exp", "iat", "sub", "typ"]})
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token expired") from exc
    except jwt.PyJWTError as exc:
        raise TokenError("invalid token") from exc
    if data.get("typ") != typ:
        raise TokenError("wrong token type")
    return data


# ---------------------------------------------------------------- TOTP


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="TradingWave")


def verify_totp(secret: str, code: str, last_used_step: int | None) -> int | None:
    """Return the matched time-step if valid and not replayed, else None (±1 step window)."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    now_step = int(datetime.now(UTC).timestamp()) // totp.interval
    for step in (now_step, now_step - 1, now_step + 1):
        if totp.at(step * totp.interval) == code:
            if last_used_step is not None and step <= last_used_step:
                return None  # replay of an already-used (or older) code
            return step
    return None


# ---------------------------------------------------------------- field encryption


def _key() -> bytes:
    key = base64.b64decode(get_settings().data_encryption_key)
    if len(key) != 32:
        raise RuntimeError("DATA_ENCRYPTION_KEY must be 32 bytes, base64-encoded")
    return key


def encrypt(plaintext: str, aad: str) -> bytes:
    """AES-256-GCM; output = nonce(12) || ciphertext+tag. ``aad`` binds it to a row."""
    nonce = os.urandom(12)
    return nonce + AESGCM(_key()).encrypt(nonce, plaintext.encode(), aad.encode())


def decrypt(blob: bytes, aad: str) -> str:
    return AESGCM(_key()).decrypt(blob[:12], blob[12:], aad.encode()).decode()
