"""RFC 6238 TOTP (HMAC-SHA1, 6 digits, 30 s) — stdlib only.

Used to derive the one-time code SmartAPI's login requires when the user has
chosen to store their TOTP secret for daily re-authentication.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time


def _key(secret: str) -> bytes:
    s = secret.strip().replace(" ", "").upper()
    s += "=" * (-len(s) % 8)
    try:
        return base64.b32decode(s, casefold=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("TOTP secret is not valid base32") from exc


def totp_at(secret: str, for_time: float, *, step: int = 30, digits: int = 6) -> str:
    counter = int(for_time) // step
    mac = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_now(secret: str, *, now: float | None = None) -> str:
    return totp_at(secret, time.time() if now is None else now)


def is_valid_secret(secret: str) -> bool:
    try:
        return len(_key(secret)) >= 10
    except ValueError:
        return False
