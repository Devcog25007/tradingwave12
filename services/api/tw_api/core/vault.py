"""Envelope encryption for broker credentials and sessions (KMS-ready).

``SecretBox`` seals a JSON document with AES-256-GCM under the *current* key
of a ``KeyProvider``. The sealed blob is self-describing::

    0x01 | len(kid) | kid | nonce(12) | ciphertext+tag

so keys can be rotated without a migration: new writes use the current key,
reads look the key up by ``kid``. The AAD binds every blob to its purpose and
row (``broker_account:<id>:secrets``), so a blob copied to another row or
column fails authentication.

Providers:

* ``EnvKeyProvider`` — keys from ``BROKER_ENCRYPTION_KEYS`` ("kid:b64,...",
  first is current) or, when unset, ``DATA_ENCRYPTION_KEY`` as kid ``data-1``.
* ``KmsKeyProvider`` — envelope mode: a KMS-wrapped data key per kid is
  unwrapped once via an injected ``unwrap(kid, wrapped) -> bytes`` callable
  (AWS KMS ``Decrypt``, GCP KMS, Vault transit). The plaintext data key only
  lives in process memory. Wiring a cloud SDK is a deployment task (Phase 12).
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

VERSION = 1


class VaultError(Exception):
    pass


class KeyProvider(Protocol):
    def current_kid(self) -> str: ...

    def key(self, kid: str) -> bytes: ...


def _b64key(v: str) -> bytes:
    k = base64.b64decode(v)
    if len(k) != 32:
        raise VaultError("encryption keys must be 32 bytes, base64-encoded")
    return k


class EnvKeyProvider:
    def __init__(self, spec: str | None, fallback_b64: str) -> None:
        self._keys: dict[str, bytes] = {}
        order: list[str] = []
        if spec:
            for part in spec.split(","):
                kid, _, b64 = part.strip().partition(":")
                if not kid or not b64:
                    raise VaultError("BROKER_ENCRYPTION_KEYS must look like 'kid:base64key[,kid2:base64key]'")
                self._keys[kid] = _b64key(b64)
                order.append(kid)
        self._keys.setdefault("data-1", _b64key(fallback_b64))  # always readable: legacy / default
        self._current = order[0] if order else "data-1"

    def current_kid(self) -> str:
        return self._current

    def key(self, kid: str) -> bytes:
        try:
            return self._keys[kid]
        except KeyError:
            raise VaultError(f"unknown key id {kid!r}") from None


class KmsKeyProvider:
    """Envelope keys unwrapped by a KMS. ``wrapped`` maps kid -> KMS ciphertext of a 32-byte data key."""

    def __init__(self, wrapped: dict[str, bytes], current: str, unwrap: Callable[[str, bytes], bytes]) -> None:
        if current not in wrapped:
            raise VaultError("current kid must be one of the wrapped keys")
        self._wrapped, self._current, self._unwrap = wrapped, current, unwrap
        self._cache: dict[str, bytes] = {}

    def current_kid(self) -> str:
        return self._current

    def key(self, kid: str) -> bytes:
        if kid not in self._cache:
            if kid not in self._wrapped:
                raise VaultError(f"unknown key id {kid!r}")
            k = self._unwrap(kid, self._wrapped[kid])
            if len(k) != 32:
                raise VaultError("KMS returned a data key of the wrong length")
            self._cache[kid] = k
        return self._cache[kid]


class SecretBox:
    def __init__(self, keys: KeyProvider) -> None:
        self._keys = keys

    def seal(self, doc: dict[str, Any], aad: str) -> bytes:
        kid = self._keys.current_kid().encode()
        nonce = os.urandom(12)
        ct = AESGCM(self._keys.key(kid.decode())).encrypt(nonce, json.dumps(doc, separators=(",", ":")).encode(),
                                                          aad.encode())
        return bytes([VERSION, len(kid)]) + kid + nonce + ct

    def open(self, blob: bytes, aad: str) -> dict[str, Any]:
        if not blob or blob[0] != VERSION:
            raise VaultError("unsupported secret blob version")
        n = blob[1]
        kid = blob[2:2 + n].decode()
        nonce, ct = blob[2 + n:14 + n], blob[14 + n:]
        try:
            pt = AESGCM(self._keys.key(kid)).decrypt(nonce, ct, aad.encode())
        except InvalidTag:
            raise VaultError("secret blob failed authentication") from None
        doc = json.loads(pt)
        if not isinstance(doc, dict):
            raise VaultError("secret blob is not an object")
        return doc

    def kid_of(self, blob: bytes) -> str:
        return blob[2:2 + blob[1]].decode()


@lru_cache
def get_secret_box() -> SecretBox:
    s = get_settings()
    return SecretBox(EnvKeyProvider(s.broker_encryption_keys, s.data_encryption_key))
