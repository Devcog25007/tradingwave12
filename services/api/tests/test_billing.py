"""Phase 10: plans, entitlements, subscription lifecycle, GST invoices, payments, webhooks (mock provider)."""

from __future__ import annotations

import json
import pathlib
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from tw_api.core.db import new_session, utcnow
from tw_api.modules.audit.models import AuditLog
from tw_api.modules.billing import entitlements
from tw_api.modules.billing.catalog import BY_CODE, PLANS

from .billing_helpers import (
    PROFILE,
    edit_sub,
    invoices,
    pay,
    provider,
    run_cycle,
    signed_webhook,
    sub_row,
    subscribe_paid,
    with_profile,
)
from .conftest import EMA_DSL, signup

WEB_PLANS = pathlib.Path(__file__).resolve().parents[3] / "apps" / "web" / "lib" / "plans.json"


def _org(u) -> str:  # type: ignore[no-untyped-def]
    return u.user["org_id"]


def _actions(org_id: str) -> list[str]:
    s = new_session(bypass_tenancy=True)
    try:
        return [a.action for a in s.execute(select(AuditLog).where(AuditLog.org_id == uuid.UUID(org_id))
                                            .order_by(AuditLog.seq)).scalars()]
    finally:
        s.close()


# ------------------------------------------------------------------ catalogue


def test_public_plans_are_priced_ex_gst_with_limits(client):
    r = client.get("/api/v1/billing/plans")
    assert r.status_code == 200
    body = r.json()
    codes = [p["code"] for p in body["plans"]]
    assert codes == ["free", "pro", "elite", "institutional"]
    pro = body["plans"][1]
    assert pro["prices"]["INR"] == {"month": 99_900, "year": 999_000} and pro["trial_days"] == 14
    assert body["plans"][3]["contact_sales"] is True and body["plans"][3]["limits"]["strategies"] is None
    assert body["tax"]["rate_pct"] == 18.0 and body["tax"]["sac"] == "997331"


def test_web_pricing_catalogue_matches_backend():
    web = json.loads(WEB_PLANS.read_text())
    assert [p["code"] for p in web["plans"]] == [p.code for p in PLANS]
    for wp in web["plans"]:
        p = BY_CODE[wp["code"]]
        assert wp["prices"] == p.prices and wp["limits"] == p.limits and wp["trial_days"] == p.trial_days
        assert wp["name"] == p.name and wp["contact_sales"] == p.contact_sales


# ------------------------------------------------------------------ entitlements


def test_free_plan_limits_are_enforced_server_side(user):
    summary = user.get("/billing/summary").json()
    assert summary["plan"] == "free" and summary["subscription"] is None
    limits = {x["feature"]: x["limit"] for x in summary["usage"]}
    assert limits["strategies"] == 5
    for i in range(5):
        assert user.post("/strategies", json={"name": f"S{i}", "dsl": EMA_DSL}).status_code == 201
    r = user.post("/strategies", json={"name": "one too many", "dsl": EMA_DSL})
    assert r.status_code == 402
    d = r.json()["detail"]
    assert d["code"] == "plan_limit" and d["feature"] == "strategies" and d["limit"] == 5 and d["used"] == 5
    assert d["upgrade_to"] == "pro" and "Upgrade to Pro" in d["message"]
    sid = user.get("/strategies").json()[0]["id"]
    assert user.post(f"/strategies/{sid}/duplicate").status_code == 402  # duplicate counts too
    assert user.delete(f"/strategies/{sid}").status_code == 200  # archive frees a slot
    assert user.post("/strategies", json={"name": "fits again", "dsl": EMA_DSL}).status_code == 201
    used = {x["feature"]: x for x in user.get("/billing/summary").json()["usage"]}
    assert used["strategies"]["used"] == 5 and used["strategies"]["remaining"] == 0


def test_paper_deployment_limit_and_ai_tool_path_share_the_check(user):
    from tw_api.modules.ai import tools

    sid = user.post("/strategies", json={"name": "EMA", "dsl": EMA_DSL}).json()["id"]
    acc = user.post("/paper/accounts", json={"name": "Sim", "virtual_capital": 1_000_000}).json()["id"]
    assert user.post("/paper/deployments", json={"account_id": acc, "strategy_id": sid}).status_code == 201
    r = user.post("/paper/deployments", json={"account_id": acc, "strategy_id": sid})
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "paper_deployments"
    card = user.post("/ai/actions", json={"tool": "start_paper_deployment",
                                          "args": {"strategy_id": sid, "account_id": acc}}).json()
    assert card["status"] == "proposed"
    r = user.post(f"/ai/actions/{card['id']}/confirm")
    assert r.status_code == 402 and "paper deployments" in r.json()["detail"]
    assert tools.REGISTRY.get("start_paper_deployment") is not None


def test_ai_requests_count_against_the_plan(client, monkeypatch):
    u = signup(client, "Quota")
    real = entitlements.plan_limits

    def tight(db, code):  # type: ignore[no-untyped-def]
        limits, name = real(db, code)
        return limits | {"ai_requests_per_day": 2}, name

    monkeypatch.setattr(entitlements, "plan_limits", tight)
    for _ in range(2):
        assert u.post("/ai/chat", json={"agent": "developer", "message": "How do I run a backtest?"}).status_code == 200
    r = u.post("/ai/chat", json={"agent": "developer", "message": "And paper trading?"})
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "ai_requests_per_day"
    assert u.post("/ai/strategy-draft", json={"prompt": "Buy RELIANCE when RSI 14 crosses above 30"}).status_code == 402


def test_limits_are_per_organisation(user, other):
    for i in range(5):
        user.post("/strategies", json={"name": f"A{i}", "dsl": EMA_DSL})
    assert other.post("/strategies", json={"name": "B", "dsl": EMA_DSL}).status_code == 201


def test_plan_in_force_falls_back_to_free_when_lapsed():
    from tw_api.modules.billing.models import Subscription

    now = utcnow()
    s = Subscription(plan_code="pro", status="active", current_period_end=now + timedelta(days=1))
    assert entitlements.plan_in_force(s, now, 3) == "pro"
    s.current_period_end = now - timedelta(days=2)
    assert entitlements.plan_in_force(s, now, 3) == "pro"  # late cycle job tolerated within grace
    s.current_period_end = now - timedelta(days=4)
    assert entitlements.plan_in_force(s, now, 3) == "free"
    s.status, s.grace_until = "past_due", now + timedelta(hours=1)
    assert entitlements.plan_in_force(s, now, 3) == "pro"
    s.grace_until = now - timedelta(seconds=1)
    assert entitlements.plan_in_force(s, now, 3) == "free"
    assert entitlements.plan_in_force(None, now, 3) == "free"


# ------------------------------------------------------------------ profile


def test_billing_profile_validates_gstin_and_sets_place_of_supply(user):
    assert user.put("/billing/profile", json={"gstin": "27AABCU9603R1ZX"}).status_code == 422  # bad check digit
    r = user.put("/billing/profile", json=PROFILE | {"gstin": "27AABCU9603R1ZN"})
    assert r.status_code == 200, r.text
    assert r.json()["state_code"] == "27" and r.json()["state"] == "Maharashtra"
    assert user.put("/billing/profile", json={"country_code": "SG", "gstin": "27AABCU9603R1ZN"}).status_code == 422


def test_only_owner_can_buy(client, user):
    from tw_api.modules.identity.models import OrgMember

    s = new_session(bypass_tenancy=True)
    m = s.execute(select(OrgMember).where(OrgMember.org_id == uuid.UUID(_org(user)))).scalar_one()
    m.role = "trader"
    s.commit()
    s.close()
    assert user.post("/billing/subscribe", json={"plan_code": "pro"}).status_code == 403
    assert user.get("/billing/summary").json()["can_manage"] is False


# ------------------------------------------------------------------ checkout, invoices, GST


def test_checkout_pay_activates_plan_and_issues_gst_invoice(user):
    with_profile(user)
    r = user.post("/billing/subscribe", json={"plan_code": "pro", "interval": "month"})
    assert r.status_code == 201, r.text
    co = r.json()["checkout"]
    assert co["amount_minor"] == 117_882 and co["currency"] == "INR" and co["order_id"].startswith("order_")
    assert user.get("/billing/summary").json()["plan"] == "free"  # nothing until paid
    out = pay(user, co)
    assert out.status_code == 200, out.text
    inv = out.json()["invoice"]
    assert inv["status"] == "paid" and inv["invoice_no"].startswith("TW/20")
    assert inv["taxable_minor"] == 99_900 and inv["cgst_minor"] == 8_991 and inv["sgst_minor"] == 8_991
    assert inv["igst_minor"] == 0 and inv["tax_regime"] == "intra_state" and inv["place_of_supply"] == "29"
    assert inv["supplier"]["gstin"] == "29AAJCT4821K1ZW" and inv["customer"]["legal_name"] == "Kavya Raghunathan"
    sub = out.json()["subscription"]
    assert sub["status"] == "active" and sub["plan_code"] == "pro" and sub["autopay"] is True
    summary = user.get("/billing/summary").json()
    assert summary["plan"] == "pro"
    assert {x["feature"]: x["limit"] for x in summary["usage"]}["strategies"] == 25
    assert {"billing.checkout_started", "billing.invoice_paid", "billing.subscription_activated"} <= set(_actions(_org(user)))


def test_inter_state_customer_pays_igst_and_export_pays_none(client):
    a = with_profile(signup(client, "Mumbai"), state_code="27")
    inv = subscribe_paid(a, "elite", "year")["invoice"]
    assert inv["igst_minor"] == 449_820 and inv["cgst_minor"] == 0 and inv["total_minor"] == 2_948_820
    b = with_profile(signup(client, "Singapore"), country_code="SG", state_code=None)
    co = b.post("/billing/subscribe", json={"plan_code": "pro", "interval": "month"}).json()["checkout"]
    assert co["currency"] == "USD" and co["amount_minor"] == 1_400
    inv = pay(b, co).json()["invoice"]
    assert inv["tax_regime"] == "export_lut" and inv["total_minor"] == 1_400 and inv["place_of_supply"] is None


def test_invoice_numbers_are_sequential(client):
    nos = []
    for name in ("SeqA", "SeqB"):
        u = with_profile(signup(client, name))
        nos.append(subscribe_paid(u)["invoice"]["invoice_no"])
    a, b = (int(n.rsplit("/", 1)[1]) for n in nos)
    assert b == a + 1 and nos[0].rsplit("/", 1)[0] == nos[1].rsplit("/", 1)[0]


def test_tampered_signature_and_failed_payment(user):
    with_profile(user)
    co = user.post("/billing/subscribe", json={"plan_code": "pro"}).json()["checkout"]
    sim = user.post("/billing/mock/checkout", json={"order_id": co["order_id"]}).json()
    bad = {"invoice_id": co["invoice_id"]} | sim | {"razorpay_signature": "0" * 64}
    assert user.post("/billing/payments/confirm", json=bad).status_code == 400
    assert "billing.payment_signature_invalid" in _actions(_org(user))
    r = pay(user, co, outcome="failed")
    assert r.status_code == 402 and r.json()["detail"]["code"] == "payment_failed"
    assert user.get("/billing/summary").json()["plan"] == "free"
    good = {"invoice_id": co["invoice_id"]} | sim
    assert user.post("/billing/payments/confirm", json=good).status_code == 200  # the earlier good payment still counts
    assert user.post("/billing/payments/confirm", json=good).status_code == 200  # idempotent


def test_other_tenant_cannot_see_or_pay_my_invoice(user, other):
    with_profile(user)
    co = user.post("/billing/subscribe", json={"plan_code": "pro"}).json()["checkout"]
    assert other.get(f"/billing/invoices/{co['invoice_id']}").status_code == 404
    assert other.post(f"/billing/invoices/{co['invoice_id']}/pay").status_code == 404
    assert other.post("/billing/mock/checkout", json={"order_id": co["order_id"]}).status_code == 404


def test_institutional_and_free_are_not_self_serve(user):
    with_profile(user)
    assert user.post("/billing/subscribe", json={"plan_code": "institutional"}).status_code == 409
    assert user.post("/billing/subscribe", json={"plan_code": "free"}).status_code == 409
    assert user.post("/billing/subscribe", json={"plan_code": "gold"}).status_code == 404


def test_state_required_before_paying_in_india(user):
    assert user.post("/billing/subscribe", json={"plan_code": "pro"}).status_code == 422


# ------------------------------------------------------------------ trial


def test_trial_once_then_conversion_invoice_and_dunning(user):
    r = user.post("/billing/subscribe", json={"plan_code": "elite", "trial": True})
    assert r.status_code == 201 and r.json()["checkout"] is None
    sub = r.json()["subscription"]
    assert sub["status"] == "trialing" and sub["trial_end"]
    assert user.get("/billing/summary").json()["plan"] == "elite"
    with_profile(user)
    # trial ends -> conversion invoice, no mandate -> past_due with grace, plan kept during grace
    edit_sub(_org(user), current_period_end=utcnow() - timedelta(minutes=1))
    assert run_cycle()["past_due"] >= 1
    s = user.get("/billing/summary").json()
    assert s["subscription"]["status"] == "past_due" and s["plan"] == "elite"
    assert s["open_invoice"]["kind"] == "trial_conversion"
    # pay the open invoice -> active
    co = user.post(f"/billing/invoices/{s['open_invoice']['id']}/pay").json()["checkout"]
    assert pay(user, co).status_code == 200
    assert user.get("/billing/summary").json()["subscription"]["status"] == "active"
    # a second trial is refused
    user.post("/billing/cancel", json={"immediate": True})
    assert user.post("/billing/subscribe", json={"plan_code": "pro", "trial": True}).status_code == 409


def test_unpaid_past_due_falls_back_to_free_after_grace(user):
    user.post("/billing/subscribe", json={"plan_code": "pro", "trial": True})
    with_profile(user)
    edit_sub(_org(user), current_period_end=utcnow() - timedelta(minutes=1))
    run_cycle()
    edit_sub(_org(user), grace_until=utcnow() - timedelta(seconds=1))
    assert run_cycle()["cancelled_unpaid"] >= 1
    s = user.get("/billing/summary").json()
    assert s["plan"] == "free" and s["subscription"] is None and s["open_invoice"] is None
    row = sub_row(_org(user))
    assert row.status == "cancelled" and row.cancel_reason == "payment_failed"


# ------------------------------------------------------------------ renewals


def test_autopay_renewal_success_and_failure(client):
    u = with_profile(signup(client, "Renew"))
    subscribe_paid(u)
    end = sub_row(_org(u)).current_period_end
    edit_sub(_org(u), current_period_end=utcnow() - timedelta(minutes=1))
    assert run_cycle()["renewed"] >= 1
    renewal = [i for i in invoices(_org(u)) if i.kind == "renewal"][0]
    assert renewal.status == "paid" and renewal.invoice_no and renewal.total_minor == 117_882
    assert sub_row(_org(u)).current_period_end > utcnow()
    assert end is not None
    # next cycle: bank declines the mandate debit
    provider().next_recurring = "failed"
    edit_sub(_org(u), current_period_end=utcnow() - timedelta(minutes=1))
    run_cycle()
    row = sub_row(_org(u))
    assert row.status == "past_due" and row.grace_until is not None
    assert "billing.subscription_past_due" in _actions(_org(u))


def test_cancel_at_period_end_and_resume(user):
    with_profile(user)
    subscribe_paid(user)
    r = user.post("/billing/cancel")
    assert r.status_code == 200 and r.json()["subscription"]["cancel_at_period_end"] is True
    assert user.get("/billing/summary").json()["plan"] == "pro"  # paid period is honoured
    assert user.post("/billing/resume").status_code == 200
    user.post("/billing/cancel")
    edit_sub(_org(user), current_period_end=utcnow() - timedelta(minutes=1))
    assert run_cycle()["cancelled"] >= 1
    assert user.get("/billing/summary").json()["plan"] == "free"
    assert not [i for i in invoices(_org(user)) if i.kind == "renewal"]


# ------------------------------------------------------------------ upgrades / downgrades


def test_upgrade_mid_period_is_prorated(user):
    with_profile(user)
    subscribe_paid(user, "pro", "month")
    now = utcnow()
    edit_sub(_org(user), current_period_start=now - timedelta(days=15), current_period_end=now + timedelta(days=15))
    pv = user.post("/billing/preview", json={"plan_code": "elite", "interval": "month"}).json()
    assert pv["type"] == "upgrade"
    assert pv["credit_minor"] == pytest.approx(99_900 / 2, abs=10)
    assert pv["charge_minor"] == pytest.approx(249_900 / 2, abs=10)
    assert pv["total_minor"] == pytest.approx(round((pv["charge_minor"] - pv["credit_minor"]) * 1.18), abs=2)
    r = user.post("/billing/change", json={"plan_code": "elite", "interval": "month"})
    assert r.status_code == 200 and r.json()["checkout"]
    assert user.get("/billing/summary").json()["plan"] == "pro"  # switches when paid
    inv = pay(user, r.json()["checkout"]).json()["invoice"]
    assert inv["kind"] == "proration" and len(inv["lines"]) == 2 and inv["lines"][1]["amount_minor"] < 0
    s = user.get("/billing/summary").json()
    assert s["plan"] == "elite" and s["subscription"]["current_period_end"].startswith(
        (now + timedelta(days=15)).date().isoformat()[:7])


def test_monthly_to_yearly_restarts_period_with_credit(user):
    with_profile(user)
    subscribe_paid(user, "pro", "month")
    pv = user.post("/billing/preview", json={"plan_code": "pro", "interval": "year"}).json()
    assert pv["type"] == "upgrade" and pv["charge_minor"] == 999_000 and pv["credit_minor"] > 99_000
    out = pay(user, user.post("/billing/change", json={"plan_code": "pro", "interval": "year"}).json()["checkout"])
    sub = out.json()["subscription"]
    assert sub["interval"] == "year" and sub["current_period_end"] > (utcnow() + timedelta(days=360)).isoformat()


def test_downgrade_is_scheduled_for_period_end(user):
    with_profile(user)
    subscribe_paid(user, "elite", "month")
    r = user.post("/billing/change", json={"plan_code": "pro", "interval": "month"})
    assert r.status_code == 200 and r.json()["checkout"] is None
    assert r.json()["subscription"]["pending_plan_code"] == "pro"
    assert user.get("/billing/summary").json()["plan"] == "elite"
    edit_sub(_org(user), current_period_end=utcnow() - timedelta(minutes=1))
    counts = run_cycle()
    assert counts["downgraded"] >= 1
    s = user.get("/billing/summary").json()
    assert s["plan"] == "pro" and s["subscription"]["plan_code"] == "pro"
    renewal = [i for i in invoices(_org(user)) if i.kind == "renewal"][-1]
    assert renewal.plan_code == "pro" and renewal.taxable_minor == 99_900


def test_downgrade_keeps_existing_resources(client):
    u = with_profile(signup(client, "Keep"))
    subscribe_paid(u, "pro")
    for i in range(7):
        assert u.post("/strategies", json={"name": f"K{i}", "dsl": EMA_DSL}).status_code == 201
    u.post("/billing/cancel", json={"immediate": True})
    assert len(u.get("/strategies").json()) == 7  # nothing deleted
    s = {x["feature"]: x for x in u.get("/billing/summary").json()["usage"]}
    assert s["strategies"]["over_limit"] is True
    assert u.post("/strategies", json={"name": "new", "dsl": EMA_DSL}).status_code == 402


def test_checkout_switch_pauses_purchases_not_plans(client, user):
    from tw_api.modules.platform import flags

    s = new_session(bypass_tenancy=True)
    flags.set_flag(s, "billing.checkout", False, "ops@tradingwave.in")
    s.commit()
    try:
        with_profile(user)
        assert user.post("/billing/subscribe", json={"plan_code": "pro"}).status_code == 503
    finally:
        flags.set_flag(s, "billing.checkout", True, "ops@tradingwave.in")
        s.commit()
        s.close()


# ------------------------------------------------------------------ webhooks


def _captured(order_id: str, amount: int, pid: str = "pay_wh0000000001") -> dict:
    return {"entity": "event", "event": "payment.captured", "payload": {"payment": {"entity": {
        "id": pid, "order_id": order_id, "amount": amount, "currency": "INR", "status": "captured",
        "method": "upi", "token_id": "token_wh00000001"}}}}


def test_webhook_signature_required(client):
    body = json.dumps(_captured("order_x", 100)).encode()
    r = client.post("/api/v1/billing/webhooks/razorpay", content=body,
                    headers={"X-Razorpay-Signature": "deadbeef", "Content-Type": "application/json"})
    assert r.status_code == 400


def test_webhook_marks_invoice_paid_once(client, user):
    with_profile(user)
    co = user.post("/billing/subscribe", json={"plan_code": "pro"}).json()["checkout"]
    ev = _captured(co["order_id"], co["amount_minor"])
    r = signed_webhook(client, ev, "evt_PJ7xQm2c1")
    assert r.status_code == 200 and r.json()["status"] == "processed"
    assert user.get("/billing/summary").json()["plan"] == "pro"
    again = signed_webhook(client, ev, "evt_PJ7xQm2c1")
    assert again.json()["status"] == "duplicate"
    assert len([i for i in invoices(_org(user)) if i.invoice_no]) == 1
    assert sub_row(_org(user)).mandate_ref == "token_wh00000001"
    # a different event for an already-paid invoice is ignored, not double-applied
    assert signed_webhook(client, ev, "evt_PJ7xQm2c2").json()["status"] == "ignored"


def test_webhook_amount_mismatch_is_rejected(client, user):
    with_profile(user)
    co = user.post("/billing/subscribe", json={"plan_code": "pro"}).json()["checkout"]
    r = signed_webhook(client, _captured(co["order_id"], 100), "evt_mismatch_1")
    assert r.json()["status"] == "failed"
    assert user.get("/billing/summary").json()["plan"] == "free"


def test_webhook_unknown_order_is_ignored(client):
    assert signed_webhook(client, _captured("order_notours", 500), "evt_foreign_1").json()["status"] == "ignored"
