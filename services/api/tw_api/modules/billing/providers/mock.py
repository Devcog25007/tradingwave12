"""Offline payment provider for development, demos and tests (used when no Razorpay keys are set).

It follows Razorpay's shapes and signature scheme with fixed development secrets, so the checkout → confirm →
webhook path is exercised end to end without network. Behaviour can be steered per test:
``provider.next_checkout`` / ``provider.next_recurring`` set the outcome of the next payment ("captured" or
"failed"). Never used in production (``Settings.check`` refuses it).
"""

from __future__ import annotations

import secrets
import threading
from typing import Any

from .base import Customer, Order, Payment, ProviderError, ProviderInfo, RefundResult, hmac_hex, same

MOCK_KEY_ID = "rzp_mock_tradingwave"
MOCK_KEY_SECRET = "mock_key_secret_dev_only"
MOCK_WEBHOOK_SECRET = "mock_webhook_secret_dev_only"


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(7)}"


class MockProvider:
    name = "mock"

    def __init__(self, webhook_secret: str | None = None) -> None:
        self._webhook_secret = webhook_secret or MOCK_WEBHOOK_SECRET
        self._lock = threading.Lock()
        self.orders: dict[str, Order] = {}
        self.payments: dict[str, Payment] = {}
        self.refunds: dict[str, RefundResult] = {}
        self.next_checkout = "captured"
        self.next_recurring = "captured"

    def info(self) -> ProviderInfo:
        return ProviderInfo("mock", "mock", MOCK_KEY_ID, True,
                            {"note": "Offline test provider: no money moves. Set RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET "
                                     "and RAZORPAY_WEBHOOK_SECRET to use Razorpay."})

    def ensure_customer(self, customer: Customer, existing_ref: str | None) -> str:
        return existing_ref or _id("cust")

    def create_order(self, *, amount_minor: int, currency: str, receipt: str, notes: dict[str, str],
                     customer_ref: str | None) -> Order:
        if amount_minor <= 0:
            raise ProviderError("Order amount must be positive")
        o = Order(_id("order"), amount_minor, currency, receipt)
        with self._lock:
            self.orders[o.id] = o
        return o

    def sign(self, order_id: str, payment_id: str) -> str:
        return hmac_hex(MOCK_KEY_SECRET, f"{order_id}|{payment_id}".encode())

    def sign_webhook(self, body: bytes) -> str:
        return hmac_hex(self._webhook_secret, body)

    def simulate_checkout(self, order_id: str, *, method: str = "upi", autopay: bool = True) -> dict[str, Any]:
        """What Razorpay Checkout hands the browser after the customer pays (or fails to)."""
        with self._lock:
            order = self.orders.get(order_id)
            if order is None:
                raise ProviderError("Unknown order", code="BAD_REQUEST_ERROR")
            outcome, self.next_checkout = self.next_checkout, "captured"
            pid = _id("pay")
            token = _id("token") if autopay and outcome == "captured" else None
            err = "Payment declined by the bank (test)" if outcome == "failed" else None
            self.payments[pid] = Payment(pid, order_id, outcome, order.amount_minor, method, token, err)
        if outcome == "failed":
            return {"error": {"code": "BAD_REQUEST_ERROR", "description": err,
                              "metadata": {"order_id": order_id, "payment_id": pid}}}
        return {"razorpay_order_id": order_id, "razorpay_payment_id": pid,
                "razorpay_signature": self.sign(order_id, pid)}

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool:
        return same(self.sign(order_id, payment_id), signature)

    def fetch_payment(self, payment_id: str) -> Payment:
        p = self.payments.get(payment_id)
        if p is None:
            raise ProviderError("The id provided does not exist", code="BAD_REQUEST_ERROR")
        return p

    def charge_recurring(self, *, customer_ref: str | None, token: str, amount_minor: int, currency: str,
                         receipt: str, notes: dict[str, str], customer: Customer) -> Payment:
        order = self.create_order(amount_minor=amount_minor, currency=currency, receipt=receipt, notes=notes,
                                  customer_ref=customer_ref)
        with self._lock:
            outcome, self.next_recurring = self.next_recurring, "captured"
            p = Payment(_id("pay"), order.id, outcome, amount_minor, "upi", token,
                        "Mandate debit failed: insufficient funds (test)" if outcome == "failed" else None)
            self.payments[p.id] = p
        return p

    def refund(self, payment_id: str, amount_minor: int, notes: dict[str, str]) -> RefundResult:
        if payment_id not in self.payments:
            raise ProviderError("The payment id provided does not exist", code="BAD_REQUEST_ERROR")
        r = RefundResult(_id("rfnd"), "processed", amount_minor)
        with self._lock:
            self.refunds[r.id] = r
        return r

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        return bool(signature) and same(self.sign_webhook(body), signature)
