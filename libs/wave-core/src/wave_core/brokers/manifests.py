"""Capability manifests for the Phase-6 broker shortlist.

Values summarise each broker's public API documentation and are marked
``verified: False``: they must be confirmed with the broker (partner terms,
sandbox/UAT access, current rate limits) during Phase 6. ``live_enabled`` is
False for every broker until the regulatory gate (Compliance §10) is cleared.
"""

from __future__ import annotations

from .angelone import ANGELONE_MANIFEST
from .base import CapabilityManifest

_EQ_FO = ("NSE", "BSE", "NFO", "BFO", "MCX", "CDS")
_SEGMENTS = ("NSE_EQ", "BSE_EQ", "NSE_FO", "BSE_FO", "MCX_FO", "CDS")
_ORDER_TYPES = ("MARKET", "LIMIT", "SL", "SL-M")
_PRODUCTS = ("MIS", "CNC", "NRML")
_COMMON_NOTES = (
    "Retail API orders require a whitelisted static IP and an exchange algo ID tag under the SEBI retail algo framework; confirm the broker's implementation.",
    "Session tokens expire daily; a fresh login is required each trading day.",
)

MANIFESTS: dict[str, CapabilityManifest] = {
    "zerodha": CapabilityManifest(
        code="zerodha", name="Zerodha (Kite Connect)", exchanges=_EQ_FO, segments=_SEGMENTS,
        order_types=_ORDER_TYPES, products=_PRODUCTS, auth="oauth_request_token",
        session_validity="until ~06:00 IST next day", order_rate_limit_per_sec=10,
        websocket_market_data=True, order_postbacks=True, static_ip_required=True,
        supports_gtt=True, supports_basket=True, adapter_version="0.0.0-planned",
        docs_url="https://kite.trade/docs/connect/v3/", notes=_COMMON_NOTES,
    ),
    "upstox": CapabilityManifest(
        code="upstox", name="Upstox API", exchanges=_EQ_FO, segments=_SEGMENTS,
        order_types=_ORDER_TYPES, products=_PRODUCTS, auth="oauth2_authorization_code",
        session_validity="until ~03:30 IST next day", order_rate_limit_per_sec=None,
        websocket_market_data=True, order_postbacks=True, static_ip_required=True,
        supports_gtt=True, supports_basket=False, adapter_version="0.0.0-planned",
        docs_url="https://upstox.com/developer/api-documentation/", notes=_COMMON_NOTES,
    ),
    "angelone": ANGELONE_MANIFEST,  # launch broker: real adapter, read-only (see angelone.py)
    "dhan": CapabilityManifest(
        code="dhan", name="Dhan (DhanHQ)", exchanges=_EQ_FO, segments=_SEGMENTS,
        order_types=_ORDER_TYPES, products=_PRODUCTS, auth="access_token_or_oauth",
        session_validity="per token validity", order_rate_limit_per_sec=None,
        websocket_market_data=True, order_postbacks=True, static_ip_required=True,
        supports_gtt=True, supports_basket=False, adapter_version="0.0.0-planned",
        docs_url="https://dhanhq.co/docs/", notes=_COMMON_NOTES,
    ),
    "fyers": CapabilityManifest(
        code="fyers", name="Fyers API", exchanges=_EQ_FO, segments=_SEGMENTS,
        order_types=_ORDER_TYPES, products=_PRODUCTS, auth="oauth2_authorization_code",
        session_validity="trading day", order_rate_limit_per_sec=None,
        websocket_market_data=True, order_postbacks=True, static_ip_required=True,
        supports_gtt=True, supports_basket=True, adapter_version="0.0.0-planned",
        docs_url="https://myapi.fyers.in/docsv3", notes=_COMMON_NOTES,
    ),
}


def list_manifests() -> list[dict[str, object]]:
    return [MANIFESTS[k].to_dict() for k in ("zerodha", "upstox", "angelone", "dhan", "fyers")]
