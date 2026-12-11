"""broker-gateway service layer: sealed credential storage and adapter construction.

Only this module ever opens a credential blob, and it only hands the
plaintext to a wave-core adapter in memory. Nothing here logs, returns or
audits a secret: API responses carry the masked client code, status and
session expiry, never tokens, API keys, PINs or TOTP material.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from wave_core.brokers import (
    MANIFESTS,
    AngelOneAdapter,
    AngelOneSession,
    BrokerOrder,
    BrokerPosition,
    Funds,
)
from wave_core.brokers.transport import HttpTransport, UrllibTransport

from ...core.config import get_settings
from ...core.db import utcnow
from ...core.vault import get_secret_box
from .models import BrokerAccount

SUPPORTED_BROKERS = ("angelone",)
_TRANSPORT: HttpTransport | None = None


def to_json(x: Any) -> Any:
    """Decimals -> float (API money convention, as in paper/backtest); recurse into lists/dicts."""
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, dict):
        return {k: to_json(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [to_json(v) for v in x]
    return x


def get_broker_transport() -> HttpTransport:
    """FastAPI dependency (overridden in tests with a fake transport)."""
    global _TRANSPORT
    if _TRANSPORT is None:
        _TRANSPORT = UrllibTransport()
    return _TRANSPORT


def mask_client_code(code: str) -> str:
    code = code.strip().upper()
    return code[:2] + "***" + code[-2:] if len(code) > 4 else code[:1] + "***"


def _aad(acc_id: Any, part: str) -> str:
    return f"broker_account:{acc_id}:{part}"


def seal_secrets(acc: BrokerAccount, doc: dict[str, Any]) -> None:
    box = get_secret_box()
    acc.secrets_blob = box.seal(doc, _aad(acc.id, "secrets"))
    acc.key_id = box.kid_of(acc.secrets_blob)


def open_secrets(acc: BrokerAccount) -> dict[str, Any]:
    if acc.secrets_blob is None:
        raise LookupError("account has no stored credentials")
    return get_secret_box().open(acc.secrets_blob, _aad(acc.id, "secrets"))


def store_session(acc: BrokerAccount, session: AngelOneSession | None) -> None:
    if session is None:
        acc.session_blob = None
        acc.session_expires_at = None
        if acc.status == "linked":
            acc.status = "session_expired"
        return
    acc.session_blob = get_secret_box().seal(session.to_dict(), _aad(acc.id, "session"))
    acc.session_expires_at = session.expires_at
    acc.status = "linked"
    acc.last_auth_at = utcnow()
    acc.last_error = None


def load_session(acc: BrokerAccount) -> AngelOneSession | None:
    if acc.session_blob is None:
        return None
    return AngelOneSession.from_dict(get_secret_box().open(acc.session_blob, _aad(acc.id, "session")))


def make_adapter(api_key: str, client_code: str, transport: HttpTransport,
                 session: AngelOneSession | None = None) -> AngelOneAdapter:
    s = get_settings()
    return AngelOneAdapter(
        api_key, client_code, transport=transport, session=session,
        live_trading_enabled=s.live_trading_enabled,  # no API route calls order egress in Phase 6
        client_public_ip=s.broker_client_public_ip, client_local_ip=s.broker_client_local_ip,
        mac_address=s.broker_mac_address, timeout=s.broker_http_timeout,
    )


def adapter_for(acc: BrokerAccount, transport: HttpTransport) -> AngelOneAdapter:
    sec = open_secrets(acc)
    # the row's expiry is authoritative (it can be cut short by an expiry/auth failure)
    session = load_session(acc) if effective_status(acc) == "linked" else None
    a = make_adapter(sec["api_key"], sec["client_code"], transport, session)
    a.on_session_change = lambda sess: store_session(acc, sess)
    return a


def effective_status(acc: BrokerAccount, now: datetime | None = None) -> str:
    if acc.status == "linked" and (acc.session_expires_at is None or (now or utcnow()) >= acc.session_expires_at):
        return "session_expired"
    return acc.status


def account_out(acc: BrokerAccount) -> dict[str, Any]:
    m = MANIFESTS[acc.broker]
    status = effective_status(acc)
    return {
        "id": str(acc.id),
        "broker": acc.broker,
        "broker_name": m.name,
        "client_code": acc.client_code_hint,
        "label": acc.label,
        "status": status,
        "session_active": status == "linked",
        "session_expires_at": acc.session_expires_at.isoformat() if acc.session_expires_at else None,
        "last_auth_at": acc.last_auth_at.isoformat() if acc.last_auth_at else None,
        "last_error": acc.last_error,
        "auto_reauth": acc.stores_login_secrets,
        "created_at": acc.created_at.isoformat() if acc.created_at else None,
        "read_only": True,
        "order_placement": "locked",
        "order_placement_reason": "Live trading is locked pending legal and compliance review (regulatory gate).",
    }


def order_out(o: BrokerOrder) -> dict[str, Any]:
    last = o.events[-1] if o.events else {}
    return {
        "broker_order_id": o.broker_order_id, "client_order_id": o.client_order_id, "symbol": o.symbol,
        "side": o.side.value, "qty": o.qty, "order_type": o.order_type.value, "product": o.product.value,
        "status": o.status.value, "filled_qty": o.filled_qty, "avg_price": o.avg_price, "limit_price": o.limit_price,
        "trigger_price": o.trigger_price, "broker_status": last.get("broker_status"), "text": last.get("text"),
    }


def position_out(p: BrokerPosition) -> dict[str, Any]:
    return {"symbol": p.symbol, "product": p.product.value, "net_qty": p.net_qty, "avg_price": p.avg_price,
            "ltp": p.ltp, "pnl": p.pnl}


def funds_out(f: Funds) -> dict[str, Any]:
    return {"currency": "INR", "available": f.available, "used_margin": f.used_margin, "cash": f.cash,
            "collateral": f.collateral}
