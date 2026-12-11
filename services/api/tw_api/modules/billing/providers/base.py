"""Payment provider contract. Billing logic talks only to this interface; Razorpay and the offline mock
implement it, and another aggregator (Cashfree, PayU, Stripe for international) is one more adapter."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, code: str | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code


@dataclass(frozen=True)
class Customer:
    name: str
    email: str
    contact: str | None = None
    gstin: str | None = None


@dataclass(frozen=True)
class Order:
    id: str
    amount_minor: int
    currency: str
    receipt: str


@dataclass(frozen=True)
class Payment:
    id: str
    order_id: str | None
    status: str  # captured | authorized | pending | failed
    amount_minor: int
    method: str | None = None
    token: str | None = None  # recurring mandate token, when the customer authorised one
    error: str | None = None


@dataclass(frozen=True)
class RefundResult:
    id: str
    status: str  # processed | pending | failed
    amount_minor: int
    error: str | None = None


@dataclass
class ProviderInfo:
    name: str
    mode: str  # mock | test | live
    public_key: str | None
    webhook_configured: bool
    details: dict[str, Any] = field(default_factory=dict)


class PaymentProvider(Protocol):
    name: str

    def info(self) -> ProviderInfo: ...

    def ensure_customer(self, customer: Customer, existing_ref: str | None) -> str: ...

    def create_order(self, *, amount_minor: int, currency: str, receipt: str, notes: dict[str, str],
                     customer_ref: str | None) -> Order: ...

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool: ...

    def fetch_payment(self, payment_id: str) -> Payment: ...

    def charge_recurring(self, *, customer_ref: str | None, token: str, amount_minor: int, currency: str,
                         receipt: str, notes: dict[str, str], customer: Customer) -> Payment: ...

    def refund(self, payment_id: str, amount_minor: int, notes: dict[str, str]) -> RefundResult: ...

    def verify_webhook(self, body: bytes, signature: str) -> bool: ...


def hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
