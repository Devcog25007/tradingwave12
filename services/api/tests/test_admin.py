"""Phase 11 super-admin console: RBAC, MFA-gated mutations, users, billing ops, flags, config, monitoring, audit."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tw_api.core.db import new_session

from .billing_helpers import make_admin, subscribe_paid, with_profile
from .conftest import EMA_DSL, PASSWORD, signup

ADMIN_GETS = ["/admin/users", "/admin/stats", "/admin/billing/overview", "/admin/billing/subscriptions",
              "/admin/billing/invoices", "/admin/billing/refunds", "/admin/billing/webhooks", "/admin/config",
              "/admin/flags", "/admin/system", "/admin/security", "/admin/audit"]


@pytest.fixture
def admin(client):  # type: ignore[no-untyped-def]
    return make_admin(client)


def _last(admin, action: str) -> dict:  # type: ignore[no-untyped-def]
    items = admin.get("/admin/audit", params={"action": action, "limit": 1}).json()["items"]
    assert items, action
    return items[0]


@pytest.mark.parametrize("path", ADMIN_GETS)
def test_admin_endpoints_refuse_non_admins(user, path):
    assert user.get(path).status_code == 403


def test_admin_endpoints_answer_admins(admin):
    for path in ADMIN_GETS:
        r = admin.get(path)
        assert r.status_code == 200, (path, r.text)


def test_mutations_need_an_mfa_verified_session(client, admin):
    target = signup(client, "Target")
    # same admin without the MFA step: password-only session
    s = new_session(bypass_tenancy=True)
    from tw_api.modules.identity.models import User

    row = s.execute(select(User).where(User.email == admin.email)).scalar_one()
    row.mfa_enrolled = False
    s.commit()
    pwd = client.post("/api/v1/auth/login", json={"email": admin.email, "password": PASSWORD}).json()
    row.mfa_enrolled = True
    s.commit()
    s.close()
    h = {"Authorization": f"Bearer {pwd['access_token']}"}
    r = client.post(f"/api/v1/admin/users/{target.user['id']}/suspend", json={"reason": "Chargeback fraud review"},
                    headers=h)
    assert r.status_code == 403 and "MFA" in r.json()["detail"]
    assert client.get("/api/v1/admin/users", headers=h).status_code == 200  # reads are fine


def test_search_suspend_reactivate(client, admin):
    t = signup(client, "Ishaan")
    found = admin.get("/admin/users", params={"q": t.email}).json()
    assert [u["email"] for u in found] == [t.email] and found[0]["plan"] == "free"
    assert admin.post(f"/admin/users/{t.user['id']}/suspend", json={"reason": "no"}).status_code == 422  # reason too short
    r = admin.post(f"/admin/users/{t.user['id']}/suspend", json={"reason": "KYC mismatch flagged by ops"})
    assert r.status_code == 200 and r.json()["status"] == "suspended"
    assert t.get("/strategies").status_code == 401  # existing session is cut off
    assert client.post("/api/v1/auth/login", json={"email": t.email, "password": PASSWORD}).status_code == 401
    assert admin.get("/admin/users", params={"status": "suspended", "q": t.email}).json()[0]["status"] == "suspended"
    ev = _last(admin, "admin.user_suspended")
    assert ev["data"]["reason"] == "KYC mismatch flagged by ops" and ev["data"]["before"] == {"is_active": True}
    assert ev["data"]["admin_mfa"] is True and ev["actor"] == admin.email
    assert admin.post(f"/admin/users/{t.user['id']}/reactivate", json={"reason": "KYC documents verified"}).status_code == 200
    assert client.post("/api/v1/auth/login", json={"email": t.email, "password": PASSWORD}).status_code == 200


def test_admin_cannot_act_on_self(admin):
    assert admin.post(f"/admin/users/{admin.user['id']}/suspend", json={"reason": "testing self"}).status_code == 409
    assert admin.post(f"/admin/users/{admin.user['id']}/role", json={"role": "trader", "reason": "testing self"}
                      ).status_code == 409


def test_role_change_rules(client, admin):
    t = signup(client, "Meera")
    r = admin.post(f"/admin/users/{t.user['id']}/role", json={"role": "viewer", "reason": "Read-only analyst seat"})
    assert r.status_code == 409  # only owner of their org
    assert admin.post(f"/admin/users/{t.user['id']}/role", json={"role": "admin", "reason": "Joining ops team"}
                      ).status_code == 409  # needs MFA first
    import pyotp

    secret = t.post("/auth/mfa/setup").json()["secret"]
    t.post("/auth/mfa/enable", json={"code": pyotp.TOTP(secret).now()})
    r = admin.post(f"/admin/users/{t.user['id']}/role", json={"role": "admin", "reason": "Joining ops team"})
    assert r.status_code == 200 and r.json()["is_platform_admin"] is True
    ev = _last(admin, "admin.user_role_changed")
    assert ev["data"]["before"]["platform_admin"] is False and ev["data"]["after"]["platform_admin"] is True
    r = admin.post(f"/admin/users/{t.user['id']}/role", json={"role": "owner", "reason": "Left the ops team"})
    assert r.status_code == 200 and r.json()["is_platform_admin"] is False
    assert t.get("/admin/users").status_code == 403


def test_mfa_reset(client, admin):
    import pyotp

    t = signup(client, "Rohan")
    secret = t.post("/auth/mfa/setup").json()["secret"]
    t.post("/auth/mfa/enable", json={"code": pyotp.TOTP(secret).now()})
    r = admin.post(f"/admin/users/{t.user['id']}/mfa-reset", json={"reason": "Lost phone, identity verified on call"})
    assert r.status_code == 200 and r.json()["mfa_enrolled"] is False
    login = client.post("/api/v1/auth/login", json={"email": t.email, "password": PASSWORD}).json()
    assert "access_token" in login and not login.get("mfa_required")
    assert admin.post(f"/admin/users/{t.user['id']}/mfa-reset", json={"reason": "second time around"}).status_code == 409


def test_user_detail_shows_plan_usage_no_secrets(client, admin):
    t = with_profile(signup(client, "Detail"))
    subscribe_paid(t)
    t.post("/strategies", json={"name": "ORB", "dsl": EMA_DSL})
    d = admin.get(f"/admin/users/{t.user['id']}").json()
    assert d["plan"] == "pro" and d["subscription"]["status"] == "active"
    assert {u["feature"]: u["used"] for u in d["usage"]}["strategies"] == 1
    assert d["recent_events"] and "password" not in str(d).lower()


# ------------------------------------------------------------------ billing ops


def test_billing_overview_mrr_and_plan_mix(client, admin):
    before = admin.get("/admin/billing/overview").json()
    a = with_profile(signup(client, "MrrA"))
    subscribe_paid(a, "pro", "month")
    b = with_profile(signup(client, "MrrB"))
    subscribe_paid(b, "elite", "year")
    after = admin.get("/admin/billing/overview").json()
    assert after["mrr_minor"] - before["mrr_minor"] == 99_900 + round(2_499_000 / 12)
    assert after["arr_minor"] == after["mrr_minor"] * 12
    assert after["plan_mix"]["pro"] >= 1 and after["plan_mix"]["elite"] >= 1
    assert after["last_30_days"]["collected_minor"] - before["last_30_days"]["collected_minor"] == 117_882 + 2_948_820
    subs = admin.get("/admin/billing/subscriptions", params={"plan": "elite"}).json()
    assert any(s["owner_email"] == b.email for s in subs)


def test_refund_small_is_immediate_large_needs_second_admin(client, admin):
    u = with_profile(signup(client, "Refund"))
    inv = subscribe_paid(u, "elite", "year")["invoice"]
    # small refund: below the ₹10,000 dual-control threshold
    r = admin.post(f"/admin/billing/invoices/{inv['id']}/refund",
                   json={"amount_minor": 500_000, "reason": "Goodwill credit for outage on 2 Dec"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "processed" and r.json()["credit_note_no"].startswith("TW/CN/")
    assert u.get(f"/billing/invoices/{inv['id']}").json()["status"] == "partially_refunded"
    # large refund: maker-checker
    r = admin.post(f"/admin/billing/invoices/{inv['id']}/refund", json={"reason": "Customer cancelled in week one"})
    big = r.json()
    assert big["status"] == "pending_approval" and big["amount_minor"] == 2_948_820 - 500_000
    assert admin.post(f"/admin/billing/refunds/{big['id']}/approve", json={"reason": "approving my own"}
                      ).status_code == 409
    checker = make_admin(client, "Checker")
    r = checker.post(f"/admin/billing/refunds/{big['id']}/approve", json={"reason": "Verified with finance"})
    assert r.status_code == 200 and r.json()["status"] == "processed" and r.json()["approved_by"] == checker.email
    assert u.get(f"/billing/invoices/{inv['id']}").json()["status"] == "refunded"
    assert admin.post(f"/admin/billing/invoices/{inv['id']}/refund", json={"reason": "Nothing left to refund"}
                      ).status_code == 409
    actions = {e["action"] for e in admin.get("/admin/audit", params={"action": "billing.refund"}).json()["items"]}
    assert {"billing.refund_requested", "billing.refund_processed", "billing.refund_approved"} <= actions


def test_admin_cancel_subscription_and_run_cycle(client, admin):
    u = with_profile(signup(client, "AdmCancel"))
    sub = subscribe_paid(u)["subscription"]
    r = admin.post(f"/admin/billing/subscriptions/{sub['id']}/cancel",
                   json={"reason": "Duplicate account merged", "immediate": True})
    assert r.status_code == 200 and u.get("/billing/summary").json()["plan"] == "free"
    r = admin.post("/admin/billing/run-cycle", json={"reason": "Manual run after deploy"})
    assert r.status_code == 200 and "result" in r.json()


# ------------------------------------------------------------------ flags, settings, config


def test_feature_flags_toggle_and_take_effect(client, admin):
    flags = {f["key"]: f for f in admin.get("/admin/flags").json()["flags"]}
    assert flags["live_trading"]["enabled"] is False and flags["live_trading"]["locked"] is True
    r = admin.put("/admin/flags/signup.open", json={"enabled": False, "reason": "Pausing sign-ups during migration"})
    assert r.status_code == 200
    try:
        resp = client.post("/api/v1/auth/signup", json={"email": "late@example.com", "password": PASSWORD,
                                                         "full_name": "Late"})
        assert resp.status_code == 503
    finally:
        admin.put("/admin/flags/signup.open", json={"enabled": True, "reason": "Migration finished"})
    ev = _last(admin, "admin.flag_changed")
    assert ev["data"]["before"] is False and ev["data"]["after"] is True


def test_waveai_kill_switch(client, admin, user):
    admin.put("/admin/flags/waveai.enabled", json={"enabled": False, "reason": "Provider incident"})
    try:
        assert user.post("/ai/chat", json={"agent": "developer", "message": "hello"}).status_code == 503
    finally:
        admin.put("/admin/flags/waveai.enabled", json={"enabled": True, "reason": "Provider recovered"})


def test_live_trading_and_marketplace_flags_cannot_be_enabled(admin):
    for key in ("live_trading", "marketplace"):
        r = admin.put(f"/admin/flags/{key}", json={"enabled": True, "reason": "Trying to switch it on"})
        assert r.status_code == 409
    assert _last(admin, "admin.flag_change_refused")["data"]["requested"] is True
    assert admin.put("/admin/flags/nope", json={"enabled": True, "reason": "Unknown flag"}).status_code == 404


def test_platform_settings_validate_and_apply(client, admin):
    assert admin.put("/admin/settings/billing.grace_days", json={"value": 30, "reason": "Too long"}).status_code == 422
    r = admin.put("/admin/settings/billing.refund_dual_control_inr", json={"value": 1000, "reason": "Tighter control"})
    assert r.status_code == 200
    try:
        u = with_profile(signup(client, "Threshold"))
        inv = subscribe_paid(u)["invoice"]
        rr = admin.post(f"/admin/billing/invoices/{inv['id']}/refund",
                        json={"amount_minor": 200_000 - 82_118, "reason": "Above the new threshold"})
        assert rr.json()["status"] == "pending_approval"
    finally:
        admin.put("/admin/settings/billing.refund_dual_control_inr", json={"value": 10_000, "reason": "Restore default"})


def test_config_never_exposes_secrets(admin):
    body = admin.get("/admin/config").json()
    assert body["live_trading"]["enabled"] is False and body["live_trading"]["locked"] is True
    assert {b["id"] for b in body["brokers"]} >= {"angelone", "zerodha"}
    assert body["payments"]["provider"] == "mock"
    dump = str(body)
    for secret in ("mock_key_secret", "mock_webhook_secret", "ZGV2LW9ubHktZGF0YS1r", "dev-only-insecure-jwt"):
        assert secret not in dump
    assert body["broker_gateway"]["mac_address"].count("••") == 3


# ------------------------------------------------------------------ monitoring and audit


def test_system_monitoring_reports_services_and_jobs(admin):
    body = admin.get("/admin/system").json()
    ids = {s["id"]: s for s in body["services"]}
    assert ids["database"]["status"] == "ok" and ids["redis"]["status"] == "not_configured"
    assert ids["market_data"]["status"] == "degraded"
    assert "by_status" in body["jobs"]["backtests"] and "webhooks_24h" in body["jobs"]["billing"]
    assert body["uptime_seconds"] is not None


def test_security_summary_counts_failed_logins(client, admin):
    t = signup(client, "Brute")
    for _ in range(3):
        client.post("/api/v1/auth/login", json={"email": t.email, "password": "Wrong-pass-123"})
    body = admin.get("/admin/security").json()
    assert body["failed_logins"] >= 3
    assert any(x["email"] == t.email and x["count"] >= 3 for x in body["top_failed_emails"])
    assert body["users"]["admins_without_mfa"] >= 0


def test_audit_search_filters_and_chain_verifies(client, admin):
    t = signup(client, "Audited")
    res = admin.get("/admin/audit", params={"actor": t.email, "action": "auth."}).json()
    assert res["items"] and all(i["action"].startswith("auth.") for i in res["items"])
    res = admin.get("/admin/audit", params={"org_id": t.user["org_id"]}).json()
    assert all(i["org_id"] == t.user["org_id"] for i in res["items"])
    v = admin.post("/admin/audit/verify")
    assert v.status_code == 200 and v.json()["ok"] is True
    assert _last(admin, "admin.audit_verified")["data"]["ok"] is True
