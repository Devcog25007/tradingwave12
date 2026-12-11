"""Provider selection: Razorpay when keys are configured, else the offline mock."""

from __future__ import annotations

import threading

from ....core.config import get_settings
from .base import Customer, Order, Payment, PaymentProvider, ProviderError, ProviderInfo, RefundResult
from .mock import MockProvider
from .razorpay import RazorpayProvider

__all__ = ["Customer", "MockProvider", "Order", "Payment", "PaymentProvider", "ProviderError", "ProviderInfo",
           "RazorpayProvider", "RefundResult", "get_provider", "set_provider"]

_lock = threading.Lock()
_provider: PaymentProvider | None = None


def _build() -> PaymentProvider:
    s = get_settings()
    choice = s.billing_provider.lower()
    has_keys = bool(s.razorpay_key_id and s.razorpay_key_secret)
    if choice == "razorpay" or (choice == "auto" and has_keys):
        if not has_keys:
            raise RuntimeError("BILLING_PROVIDER=razorpay needs RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET")
        assert s.razorpay_key_id and s.razorpay_key_secret
        return RazorpayProvider(s.razorpay_key_id, s.razorpay_key_secret, s.razorpay_webhook_secret,
                                base_url=s.razorpay_base_url, timeout=s.billing_http_timeout)
    return MockProvider(s.razorpay_webhook_secret)


def get_provider() -> PaymentProvider:
    global _provider
    with _lock:
        if _provider is None:
            _provider = _build()
        return _provider


def set_provider(provider: PaymentProvider | None) -> None:
    """Swap the process-wide provider (tests); ``None`` rebuilds from settings on next use."""
    global _provider
    with _lock:
        _provider = provider
