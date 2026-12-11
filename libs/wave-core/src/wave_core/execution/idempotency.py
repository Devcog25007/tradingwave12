"""Idempotency keys (``client_order_id``).

``order_key(deployment, signal, leg, attempt)`` is deterministic: the same strategy signal always maps to the same
key, so a retried request, a duplicated signal or a restarted runtime cannot create a second order. The key is
19 characters (``TW`` + 17 base32 characters of a SHA-256), which fits the tightest broker field we map it to
(Angel One ``ordertag`` < 20 characters, see docs/07 §2.5). ``attempt`` is only incremented by a deliberate,
audited re-send after the previous attempt was reconciled as never having reached the broker.
"""

from __future__ import annotations

import base64
import hashlib
import re

KEY_LEN = 19
_VALID = re.compile(r"^[A-Za-z0-9_-]{6,32}$")


def order_key(*parts: object) -> str:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return "TW" + base64.b32encode(h).decode().rstrip("=")[: KEY_LEN - 2]


def client_key(user_supplied: str) -> str:
    """Normalise a caller-supplied idempotency key (``Idempotency-Key`` header or ``client_order_id``)."""
    k = user_supplied.strip()
    if not _VALID.match(k):
        raise ValueError("idempotency key must be 6-32 characters of letters, digits, '-' or '_'")
    return k if len(k) <= KEY_LEN else order_key("client", k)
