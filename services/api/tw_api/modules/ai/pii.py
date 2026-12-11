"""PII redaction for WaveAI (FR-AI-004, DPDP data minimisation).

Applied twice: to everything sent to an LLM provider, and to everything written to the AI audit trail.
Redaction is deliberately conservative: it would rather over-mask an odd token than leak an identifier.

Masked classes
  EMAIL    user@example.com
  PHONE    Indian mobiles (+91 / 0 / bare 10-digit starting 6-9) and other +CC international numbers
  PAN      ABCDE1234F (Indian Permanent Account Number)
  AADHAAR  12 digits, optionally grouped 4-4-4
  BROKER   broker client / UCC codes: "client code A123456", "ucc: AB1234", bare A1234567-style codes
  SECRET   long API-key / token-looking strings, JWTs, and values after key=/token=/secret=/password=
"""

from __future__ import annotations

import re
from typing import Any

_RULES: list[tuple[str, re.Pattern[str]]] = [
    # JWTs and bearer tokens first, before the shorter patterns eat their pieces.
    ("SECRET", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("SECRET", re.compile(r"(?i)\b(?:api[_ -]?key|secret|token|password|passwd|pin|totp)\b\s*[:=]\s*\S+")),
    ("SECRET", re.compile(r"\b(?:sk|pk|rk|gsk|ghp|gho|github_pat|AIza)[-_A-Za-z0-9]{16,}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PAN", re.compile(r"\b[A-Za-z]{3}[PCHFATBLJGpchfatbljg][A-Za-z]\d{4}[A-Za-z]\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b")),
    ("PHONE", re.compile(r"(?<![\w.])(?:\+91[\s-]?|0091[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?![\w.])")),
    ("PHONE", re.compile(r"(?<![\w.])\+\d{1,3}[\s-]?\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}(?![\w.])")),
    ("BROKER", re.compile(r"(?i)\b(?:client[ _-]?(?:code|id)|ucc|user[ _-]?id|login[ _-]?id|demat(?:[ _-]?(?:a/?c|account|no))?|dp[ _-]?id)\b\s*(?:is|:|=|-|#)?\s*[A-Za-z0-9]{4,20}\b")),
    # Bare broker-style client codes (Angel One "A123456", "AB12345", Zerodha "ZX1234"): 1-3 letters + 4-8 digits.
    ("BROKER", re.compile(r"\b[A-Z]{1,3}\d{4,8}\b")),
]


def redact(text: str | None) -> str:
    """Return ``text`` with PII replaced by ``[REDACTED:<CLASS>]`` markers."""
    if not text:
        return text or ""
    out = text
    for label, pat in _RULES:
        out = pat.sub(f"[REDACTED:{label}]", out)
    return out


def redact_obj(obj: Any, *, max_str: int = 4000) -> Any:
    """Recursively redact every string in a JSON-like object (dict keys are left as-is)."""
    if isinstance(obj, str):
        s = redact(obj)
        return s if len(s) <= max_str else s[:max_str] + "…"
    if isinstance(obj, dict):
        return {k: redact_obj(v, max_str=max_str) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, max_str=max_str) for v in obj]
    return obj


def find_pii(text: str) -> list[str]:
    """PII classes present in ``text`` (for audit flags; the values themselves are never returned)."""
    return sorted({label for label, pat in _RULES if pat.search(text or "")})
