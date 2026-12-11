"""GST arithmetic, GSTIN validation, invoice numbering, proration calendar and the Razorpay adapter (no network)."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, date, datetime

import httpx
import pytest

from tw_api.modules.billing.providers import Customer, ProviderError, RazorpayProvider
from tw_api.modules.billing.service import add_interval
from tw_api.modules.billing.tax import (
    compute_gst,
    credit_note_number,
    financial_year,
    gstin_check_char,
    invoice_number,
    valid_gstin,
)


def test_gst_intra_state_splits_cgst_sgst():
    t = compute_gst(99_900, supplier_state="29", place_of_supply="29")
    assert (t.cgst_minor, t.sgst_minor, t.igst_minor, t.total_minor) == (8_991, 8_991, 0, 117_882)
    assert t.regime == "intra_state"


def test_gst_inter_state_is_igst_and_rounds_half_up():
    t = compute_gst(12_345, supplier_state="29", place_of_supply="07")
    assert t.igst_minor == 2_222 and t.cgst_minor == 0 and t.regime == "inter_state"  # 2222.1 -> 2222
    assert compute_gst(25, supplier_state="29", place_of_supply="29").cgst_minor == 2  # 2.25 -> 2
    assert compute_gst(50, supplier_state="29", place_of_supply="29").cgst_minor == 5  # 4.5 -> 5 (half up)


def test_export_is_zero_rated():
    t = compute_gst(1_400, supplier_state="29", place_of_supply=None, country_code="US")
    assert t.tax_minor == 0 and t.regime == "export_lut" and t.total_minor == 1_400


def test_negative_taxable_rejected():
    with pytest.raises(ValueError):
        compute_gst(-1, supplier_state="29", place_of_supply="29")


@pytest.mark.parametrize(("gstin", "ok"), [
    ("27AABCU9603R1ZN", True), ("29AAJCT4821K1ZW", True), ("27AABCU9603R1ZM", False),
    ("99AABCU9603R1ZN", False), ("27aabcu9603r1zn", True), ("27AABCU9603R1Z", False), ("", False),
])
def test_gstin_validation(gstin, ok):
    assert valid_gstin(gstin) is ok


def test_gstin_check_char():
    assert gstin_check_char("27AABCU9603R1Z") == "N"


def test_financial_year_and_numbers():
    assert financial_year(date(2027, 3, 31)) == "2026-27"
    assert financial_year(date(2027, 4, 1)) == "2027-28"
    # 31 Mar 2027 20:00 UTC is already 1 Apr in IST
    assert financial_year(datetime(2027, 3, 31, 20, 0, tzinfo=UTC)) == "2027-28"
    assert invoice_number("TW", "2026-27", 42) == "TW/2026-27/000042"
    assert credit_note_number("TW", "2026-27", 7) == "TW/CN/2026-27/00007"


def test_add_interval_clamps_month_end_and_leap_day():
    assert add_interval(datetime(2027, 1, 31, tzinfo=UTC), "month") == datetime(2027, 2, 28, tzinfo=UTC)
    assert add_interval(datetime(2026, 12, 11, tzinfo=UTC), "month") == datetime(2027, 1, 11, tzinfo=UTC)
    assert add_interval(datetime(2028, 2, 29, tzinfo=UTC), "year") == datetime(2029, 2, 28, tzinfo=UTC)


# ------------------------------------------------------------------ Razorpay adapter


class FakeRazorpay:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.calls.append((request.method, request.url.path, body))
        assert request.headers["authorization"].startswith("Basic ")
        p = request.url.path
        if p == "/v1/customers":
            return httpx.Response(200, json={"id": "cust_Nr8sK1", "entity": "customer"})
        if p == "/v1/orders":
            if body["amount"] <= 0:
                return httpx.Response(400, json={"error": {"code": "BAD_REQUEST_ERROR",
                                                           "description": "The amount must be at least INR 1.00"}})
            return httpx.Response(200, json={"id": "order_Nr8sK2", "amount": body["amount"],
                                             "currency": body["currency"], "receipt": body["receipt"]})
        if p == "/v1/payments/pay_Nr8sK3":
            return httpx.Response(200, json={"id": "pay_Nr8sK3", "order_id": "order_Nr8sK2", "status": "captured",
                                             "amount": 117882, "method": "upi", "token_id": "token_Nr8sK4"})
        if p == "/v1/payments/create/recurring":
            return httpx.Response(200, json={"razorpay_payment_id": "pay_Nr8sK5", "razorpay_order_id": body["order_id"],
                                             "razorpay_signature": "sig"})
        if p == "/v1/payments/pay_Nr8sK3/refund":
            return httpx.Response(200, json={"id": "rfnd_Nr8sK6", "status": "processed", "amount": body["amount"]})
        if p == "/v1/payments/pay_down":
            return httpx.Response(503, json={"error": {"description": "Service unavailable"}})
        return httpx.Response(404, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "not found"}})


@pytest.fixture
def rzp() -> tuple[RazorpayProvider, FakeRazorpay]:
    fake = FakeRazorpay()
    p = RazorpayProvider("rzp_test_1DP5mmOlF5G5ag", "test_secret_kXb2", "whsec_test_9Lm", base_url="https://api.razorpay.com",
                         transport=httpx.MockTransport(fake.handler))
    return p, fake


def test_razorpay_order_customer_and_signature(rzp):
    p, fake = rzp
    cust = p.ensure_customer(Customer("Kavya Raghunathan", "accounts@kavyacapital.in", "+919845012345",
                                      "29AAJCT4821K1ZW"), None)
    assert cust == "cust_Nr8sK1" and fake.calls[0][2]["gstin"] == "29AAJCT4821K1ZW"
    assert p.ensure_customer(Customer("x", "y@z.in"), "cust_existing") == "cust_existing"
    o = p.create_order(amount_minor=117_882, currency="INR", receipt="inv_abc", notes={"k": "v"}, customer_ref=cust)
    assert o.id == "order_Nr8sK2" and fake.calls[-1][2]["payment_capture"] == 1
    sig = hmac.new(b"test_secret_kXb2", b"order_Nr8sK2|pay_Nr8sK3", hashlib.sha256).hexdigest()
    assert p.verify_payment_signature("order_Nr8sK2", "pay_Nr8sK3", sig)
    assert not p.verify_payment_signature("order_Nr8sK2", "pay_other", sig)
    pay = p.fetch_payment("pay_Nr8sK3")
    assert pay.status == "captured" and pay.token == "token_Nr8sK4"
    assert p.info().mode == "test" and "secret" not in json.dumps(p.info().__dict__)


def test_razorpay_recurring_refund_and_errors(rzp):
    p, fake = rzp
    r = p.charge_recurring(customer_ref="cust_Nr8sK1", token="token_Nr8sK4", amount_minor=117_882, currency="INR",
                           receipt="inv_r", notes={}, customer=Customer("K", "k@x.in", "+919845012345"))
    assert r.status == "pending" and r.id == "pay_Nr8sK5"
    assert fake.calls[-1][2]["recurring"] == "1" and fake.calls[-1][2]["token"] == "token_Nr8sK4"
    with pytest.raises(ProviderError):
        p.charge_recurring(customer_ref=None, token="t", amount_minor=1, currency="INR", receipt="r", notes={},
                           customer=Customer("K", "k@x.in"))
    rf = p.refund("pay_Nr8sK3", 50_000, {})
    assert rf.status == "processed" and rf.amount_minor == 50_000
    with pytest.raises(ProviderError) as e:
        p.create_order(amount_minor=0, currency="INR", receipt="r", notes={}, customer_ref=None)
    assert "at least" in str(e.value) and not e.value.retryable
    with pytest.raises(ProviderError) as e:
        p.fetch_payment("pay_down")
    assert e.value.retryable


def test_razorpay_webhook_signature(rzp):
    p, _ = rzp
    body = b'{"event":"payment.captured"}'
    good = hmac.new(b"whsec_test_9Lm", body, hashlib.sha256).hexdigest()
    assert p.verify_webhook(body, good)
    assert not p.verify_webhook(body + b" ", good)
    assert not p.verify_webhook(body, "")
    no_secret = RazorpayProvider("rzp_live_x", "s", None, base_url="https://api.razorpay.com")
    assert not no_secret.verify_webhook(body, good) and no_secret.info().mode == "live"


def test_production_refuses_mock_billing(monkeypatch):
    from tw_api.core.config import Settings

    s = Settings(TW_ENV="production", JWT_SECRET="x" * 40, DATA_ENCRYPTION_KEY="QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU=",
                 DATABASE_URL="postgresql+psycopg://u:p@db/tw", BILLING_SUPPLIER_GSTIN="27AABCU9603R1ZN")  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="RAZORPAY"):
        s.check()
