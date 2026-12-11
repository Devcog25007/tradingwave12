"""Feature flags and platform settings.

Flags and settings are declared here (key, default, description); the database only stores overrides, so a fresh
deployment behaves exactly as declared. Reads are cached for ``TTL`` seconds per process; an admin change clears
the local cache immediately (other replicas pick it up within ``TTL``).

Locked flags mirror a deployment-level control and can never be changed from the console: ``live_trading`` follows
``LIVE_TRADING_ENABLED`` (always false before the Phase 7 regulatory gate) and ``marketplace`` stays off until the
Phase 9 legal sign-off.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.db import utcnow
from .models import FeatureFlag, PlatformSetting

TTL = 30.0


@dataclass(frozen=True)
class FlagDef:
    key: str
    label: str
    description: str
    default: bool
    locked_reason: str | None = None


@dataclass(frozen=True)
class SettingDef:
    key: str
    label: str
    description: str
    default: int
    minimum: int
    maximum: int
    unit: str


FLAGS: dict[str, FlagDef] = {f.key: f for f in (
    FlagDef("signup.open", "Open sign-up", "New users can create an account from the public site.", True),
    FlagDef("waveai.enabled", "WaveAI", "Agents, chat and AI strategy drafting. Off returns 503 to every AI request.",
            True),
    FlagDef("billing.checkout", "Plan checkout", "Users can start trials, buy and upgrade plans. Existing "
            "subscriptions, renewals and invoices are unaffected.", True),
    FlagDef("paper.new_deployments", "New paper deployments", "Users can start new paper deployments. Running "
            "deployments keep running.", True),
    FlagDef("execution.sandbox", "Sandbox execution", "Users can create sandbox accounts, arm deployments and "
            "send orders to the sandbox broker (no real broker is ever reached). Off answers 503; working sandbox "
            "orders can still be cancelled.", True),
    FlagDef("live_trading", "Live order placement", "Order egress to real brokers.", False,
            locked_reason="Locked by LIVE_TRADING_ENABLED=false and the regulatory gate (pending legal review). Only "
                          "the sandbox broker executes orders; every real-broker route answers 403."),
    FlagDef("marketplace", "Strategy marketplace", "Listings, creator payouts and strategy subscriptions.", False,
            locked_reason="Legal-gated (Phase 9): requires counsel sign-off on the marketplace model."),
)}

SETTINGS: dict[str, SettingDef] = {s.key: s for s in (
    SettingDef("billing.grace_days", "Payment grace period", "Days a past-due subscription keeps its plan before it "
               "falls back to Free (FR-BIL-004).", 3, 0, 14, "days"),
    SettingDef("billing.refund_dual_control_inr", "Refund dual-control threshold", "Refunds above this amount need "
               "a second admin to approve (maker-checker).", 10_000, 0, 10_000_000, "INR"),
)}

_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _cached(key: str, load: Any) -> Any:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL:
            return hit[1]
    value = load()
    with _lock:
        _cache[key] = (now, value)
    return value


def _locked_value(key: str) -> bool | None:
    # live_trading reads false even if LIVE_TRADING_ENABLED were set in a dev environment: no route places orders.
    return False if FLAGS[key].locked_reason else None


def enabled(db: Session, key: str) -> bool:
    d = FLAGS[key]
    locked = _locked_value(key)
    if locked is not None:
        return locked

    def load() -> bool:
        row = db.get(FeatureFlag, key)
        return d.default if row is None else bool(row.enabled)

    return bool(_cached(f"flag:{key}", load))


def setting(db: Session, key: str) -> int:
    d = SETTINGS[key]

    def load() -> int:
        row = db.get(PlatformSetting, key)
        if row is None:
            return d.default if key != "billing.grace_days" else get_settings().billing_grace_days
        return int(row.value.get("v", d.default))

    return int(_cached(f"setting:{key}", load))


def list_flags(db: Session) -> list[dict[str, Any]]:
    rows = {r.key: r for r in db.execute(select(FeatureFlag)).scalars()}
    out = []
    for d in FLAGS.values():
        r = rows.get(d.key)
        locked = _locked_value(d.key)
        out.append({
            "key": d.key, "label": d.label, "description": d.description, "default": d.default,
            "enabled": locked if locked is not None else (d.default if r is None else r.enabled),
            "locked": d.locked_reason is not None, "locked_reason": d.locked_reason,
            "updated_by": r.updated_by if r else None, "updated_at": r.updated_at.isoformat() if r else None,
        })
    return out


def list_settings(db: Session) -> list[dict[str, Any]]:
    rows = {r.key: r for r in db.execute(select(PlatformSetting)).scalars()}
    out = []
    for d in SETTINGS.values():
        r = rows.get(d.key)
        out.append({
            "key": d.key, "label": d.label, "description": d.description, "value": setting(db, d.key),
            "default": d.default, "min": d.minimum, "max": d.maximum, "unit": d.unit,
            "updated_by": r.updated_by if r else None, "updated_at": r.updated_at.isoformat() if r else None,
        })
    return out


class FlagError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def set_flag(db: Session, key: str, value: bool, actor: str) -> tuple[bool, bool]:
    """Returns (before, after). Locked flags raise FlagError(409)."""
    d = FLAGS.get(key)
    if d is None:
        raise FlagError("Unknown feature flag", 404)
    if d.locked_reason:
        raise FlagError(d.locked_reason, 409)
    before = enabled(db, key)
    row = db.get(FeatureFlag, key)
    if row is None:
        row = FeatureFlag(key=key, enabled=value)
        db.add(row)
    row.enabled, row.updated_by, row.updated_at = value, actor, utcnow()
    db.flush()
    clear_cache()
    return before, value


def set_setting(db: Session, key: str, value: int, actor: str) -> tuple[int, int]:
    d = SETTINGS.get(key)
    if d is None:
        raise FlagError("Unknown setting", 404)
    if not d.minimum <= value <= d.maximum:
        raise FlagError(f"{d.label} must be between {d.minimum} and {d.maximum} {d.unit}")
    before = setting(db, key)
    row = db.get(PlatformSetting, key)
    if row is None:
        row = PlatformSetting(key=key, value={"v": value})
        db.add(row)
    row.value, row.updated_by, row.updated_at = {"v": value}, actor, utcnow()
    db.flush()
    clear_cache()
    return before, value
