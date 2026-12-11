"""Admin: broker / API configuration (read-only, never secrets), feature flags and platform settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from wave_core.brokers.manifests import list_manifests

from ...core.config import get_settings
from ...core.deps import ADMIN, Ctx, get_privileged_session, require, require_admin_mfa
from ...core.vault import EnvKeyProvider
from ..ai.gateway import gateway
from ..billing.providers import get_provider
from ..brokers.models import BrokerAccount
from ..platform import flags
from .common import Reason, admin_audit

router = APIRouter()


class FlagIn(Reason):
    enabled: bool


class SettingIn(Reason):
    value: int = Field(ge=0)


def _mask_mac(mac: str) -> str:
    parts = mac.split(":")
    return ":".join(parts[:3] + ["••"] * (len(parts) - 3)) if len(parts) == 6 else "set"


@router.get("/config")
def config(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    s = get_settings()
    counts: dict[str, dict[str, int]] = {}
    for broker, status, n in db.execute(select(BrokerAccount.broker, BrokerAccount.status, func.count())
                                        .group_by(BrokerAccount.broker, BrokerAccount.status)).all():
        counts.setdefault(broker, {})[status] = int(n)
    kid = EnvKeyProvider(s.broker_encryption_keys, s.data_encryption_key).current_kid()
    pay = get_provider().info()
    chain = gateway.status()
    out = {
        "environment": s.env,
        "live_trading": {
            "enabled": False, "env_value": s.live_trading_enabled, "locked": True,
            "reason": "Order egress stays off until the Phase 7 regulatory gate: LIVE_TRADING_ENABLED is refused in "
                      "production, adapters need a per-call confirmation, and no API route places orders "
                      "(/live/* answers 403).",
        },
        "brokers": [m | {"accounts": counts.get(str(m["id"]), {})} for m in list_manifests()],
        "broker_gateway": {
            "client_public_ip": s.broker_client_public_ip, "client_local_ip": s.broker_client_local_ip,
            "mac_address": _mask_mac(s.broker_mac_address), "http_timeout_seconds": s.broker_http_timeout,
            "static_ip_registered": s.broker_client_public_ip not in ("127.0.0.1", "0.0.0.0"),
            "credential_key_id": kid,
        },
        "payments": {"provider": pay.name, "mode": pay.mode, "key_id": pay.public_key,
                     "webhook_secret_configured": pay.webhook_configured, "details": pay.details,
                     "supplier_gstin": s.supplier_gstin, "invoice_prefix": s.invoice_prefix},
        "ai_providers": {"chain": chain, "configured": sum(1 for p in chain if p["configured"])},
        "api": {"prefix": s.api_prefix, "cors_origins": s.cors_list, "rate_limit_per_minute": s.rate_limit_default,
                "auth_rate_limit_per_minute": s.rate_limit_auth, "jwt_ttl_minutes": s.jwt_ttl_minutes,
                "redis": "configured" if s.redis_url else "not configured (in-memory rate limits)",
                "admin_require_mfa": s.admin_require_mfa},
    }
    admin_audit(db, ctx, "admin.config_viewed")
    db.commit()
    return out


@router.get("/flags")
def get_flags(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    return {"flags": flags.list_flags(db), "settings": flags.list_settings(db)}


@router.put("/flags/{key}")
def put_flag(key: str, body: FlagIn, ctx: Ctx = Depends(require_admin_mfa),
             db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    try:
        before, after = flags.set_flag(db, key, body.enabled, ctx.email)
    except flags.FlagError as exc:
        admin_audit(db, ctx, "admin.flag_change_refused", "feature_flag", key, reason=body.reason,
                    requested=body.enabled, refusal=str(exc))
        db.commit()
        raise HTTPException(exc.status, str(exc)) from exc
    admin_audit(db, ctx, "admin.flag_changed", "feature_flag", key, reason=body.reason, before=before, after=after)
    db.commit()
    return {"flags": flags.list_flags(db), "settings": flags.list_settings(db)}


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, ctx: Ctx = Depends(require_admin_mfa),
                db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    try:
        before, after = flags.set_setting(db, key, body.value, ctx.email)
    except flags.FlagError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    admin_audit(db, ctx, "admin.setting_changed", "platform_setting", key, reason=body.reason, before=before,
                after=after)
    db.commit()
    return {"flags": flags.list_flags(db), "settings": flags.list_settings(db)}
