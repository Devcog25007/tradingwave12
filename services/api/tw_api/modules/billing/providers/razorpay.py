"""Razorpay adapter (Orders, Payments, recurring payments on saved tokens, Refunds, webhooks).

Test mode and live mode differ only by the key pair (``rzp_test_…`` / ``rzp_live_…``). Signatures:

* checkout: ``HMAC_SHA256(order_id + "|" + payment_id, key_secret)``
* webhooks: ``HMAC_SHA256(raw_body, webhook_secret)`` in ``X-Razorpay-Signature``

The HTTP transport is injectable (``httpx.MockTransport`` in tests); nothing here logs keys or card data.
"""

from __future__ import annotations

from typing import Any

import httpx

from .base import Customer, Order, Payment, ProviderError, ProviderInfo, RefundResult, hmac_hex, same


class RazorpayProvider:
    name = "razorpay"

    def __init__(self, key_id: str, key_secret: str, webhook_secret: str | None, *, base_url: str,
                 timeout: float = 15.0, transport: httpx.BaseTransport | None = None) -> None:
        self.key_id = key_id
        self._secret = key_secret
        self._webhook_secret = webhook_secret
        self._client = httpx.Client(base_url=base_url.rstrip("/"), auth=(key_id, key_secret), timeout=timeout,
                                    transport=transport, headers={"Content-Type": "application/json"})

    def info(self) -> ProviderInfo:
        mode = "live" if self.key_id.startswith("rzp_live_") else "test"
        return ProviderInfo("razorpay", mode, self.key_id, bool(self._webhook_secret),
                            {"key_id": self.key_id[:12] + "…", "checkout": "Razorpay Standard Checkout"})

    def _call(self, method: str, path: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            r = self._client.request(method, path, json=json)
        except httpx.TimeoutException as exc:
            raise ProviderError("Payment provider timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError("Payment provider unreachable", retryable=True) from exc
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400:
            err = (body.get("error") or {}) if isinstance(body, dict) else {}
            raise ProviderError(str(err.get("description") or f"Razorpay error {r.status_code}"),
                                retryable=r.status_code >= 500 or r.status_code == 429, code=err.get("code"))
        return body

    def ensure_customer(self, customer: Customer, existing_ref: str | None) -> str:
        if existing_ref:
            return existing_ref
        payload: dict[str, Any] = {"name": customer.name[:50], "email": customer.email, "fail_existing": "0"}
        if customer.contact:
            payload["contact"] = customer.contact
        if customer.gstin:
            payload["gstin"] = customer.gstin
        return str(self._call("POST", "/v1/customers", payload)["id"])

    def create_order(self, *, amount_minor: int, currency: str, receipt: str, notes: dict[str, str],
                     customer_ref: str | None) -> Order:
        payload: dict[str, Any] = {"amount": amount_minor, "currency": currency, "receipt": receipt[:40],
                                   "notes": notes, "payment_capture": 1}
        if customer_ref:
            payload["customer_id"] = customer_ref
        o = self._call("POST", "/v1/orders", payload)
        return Order(str(o["id"]), int(o["amount"]), str(o["currency"]), str(o.get("receipt") or receipt))

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool:
        return same(hmac_hex(self._secret, f"{order_id}|{payment_id}".encode()), signature)

    @staticmethod
    def _payment(p: dict[str, Any]) -> Payment:
        raw = str(p.get("status") or "")
        status = raw if raw in ("captured", "authorized", "failed") else "pending"
        return Payment(str(p["id"]), p.get("order_id"), status, int(p.get("amount") or 0), p.get("method"),
                       p.get("token_id"), p.get("error_description"))

    def fetch_payment(self, payment_id: str) -> Payment:
        return self._payment(self._call("GET", f"/v1/payments/{payment_id}"))

    def charge_recurring(self, *, customer_ref: str | None, token: str, amount_minor: int, currency: str,
                         receipt: str, notes: dict[str, str], customer: Customer) -> Payment:
        if not customer_ref:
            raise ProviderError("No Razorpay customer for this subscription", code="NO_CUSTOMER")
        order = self.create_order(amount_minor=amount_minor, currency=currency, receipt=receipt, notes=notes,
                                  customer_ref=customer_ref)
        payload: dict[str, Any] = {"email": customer.email, "contact": customer.contact or "", "amount": amount_minor,
                                   "currency": currency, "order_id": order.id, "customer_id": customer_ref,
                                   "token": token, "recurring": "1", "description": receipt, "notes": notes}
        r = self._call("POST", "/v1/payments/create/recurring", payload)
        # Recurring debits settle asynchronously; payment.captured / payment.failed webhooks finalise the invoice.
        return Payment(str(r["razorpay_payment_id"]), order.id, "pending", amount_minor)

    def refund(self, payment_id: str, amount_minor: int, notes: dict[str, str]) -> RefundResult:
        r = self._call("POST", f"/v1/payments/{payment_id}/refund",
                       {"amount": amount_minor, "speed": "normal", "notes": notes})
        raw = str(r.get("status") or "")
        status = raw if raw in ("processed", "failed") else "pending"
        return RefundResult(str(r["id"]), status, int(r.get("amount") or amount_minor))

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        if not self._webhook_secret or not signature:
            return False
        return same(hmac_hex(self._webhook_secret, body), signature)
