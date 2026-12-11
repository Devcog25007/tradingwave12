"""End-to-end API tests: auth, tenancy isolation, strategies, backtests, paper, live gate, audit."""

from __future__ import annotations

import copy
from datetime import date, timedelta

import pyotp

from .conftest import EMA_DSL, PASSWORD, signup


def _last_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["live_trading"] is False
    assert body["db"] == "ok"


def test_signup_login_me(client, user):
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert "access_token" in r.json()
    me = user.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == user.email


def test_bad_password_rejected(client, user):
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": "wrong-password-1"})
    assert r.status_code in (400, 401)


def test_unauthenticated_rejected(client):
    assert client.get("/api/v1/strategies").status_code == 401


def test_mfa_flow(client):
    u = signup(client, "Mfa")
    setup = u.post("/auth/mfa/setup").json()
    code = pyotp.TOTP(setup["secret"]).now()
    assert u.post("/auth/mfa/enable", json={"code": code}).status_code == 200
    r = client.post("/api/v1/auth/login", json={"email": u.email, "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body.get("mfa_required") is True
    assert "access_token" not in body


def test_strategy_crud_versions_duplicate(user):
    r = user.post("/strategies", json={"name": "EMA", "dsl": EMA_DSL, "tags": ["trend"]})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    dsl2 = copy.deepcopy(EMA_DSL)
    dsl2["risk"]["stop_loss_pct"] = 1.5
    r = user.put(f"/strategies/{sid}", json={"name": "EMA", "dsl": dsl2, "tags": ["trend"]})
    assert r.status_code == 200, r.text
    versions = user.get(f"/strategies/{sid}/versions").json()
    assert len(versions) >= 2
    dup = user.post(f"/strategies/{sid}/duplicate")
    assert dup.status_code == 201
    assert dup.json()["id"] != sid


def test_validate_rejects_bad_dsl(user):
    bad = copy.deepcopy(EMA_DSL)
    bad["entry"]["conditions"][0]["left"] = {"ind": "does_not_exist", "params": {}}
    r = user.post("/strategies/validate", json={"dsl": bad})
    assert r.status_code == 200
    assert r.json()["valid"] is False


def test_tenant_isolation(user, other):
    sid = user.post("/strategies", json={"name": "Private", "dsl": EMA_DSL}).json()["id"]
    assert other.get(f"/strategies/{sid}").status_code == 404
    assert all(s["id"] != sid for s in other.get("/strategies").json())


def test_backtest_is_deterministic(user):
    sid = user.post("/strategies", json={"name": "BT", "dsl": EMA_DSL}).json()["id"]
    end = _last_weekday(date.today() - timedelta(days=3))
    body = {"strategy_id": sid, "start": (end - timedelta(days=30)).isoformat(), "end": end.isoformat()}
    a = user.post("/backtests", json=body)
    b = user.post("/backtests", json=body)
    assert a.status_code == 201, a.text
    assert a.json()["status"] == "completed", a.json()
    assert a.json()["result_hash"] == b.json()["result_hash"]
    full = user.get(f"/backtests/{a.json()['id']}").json()
    assert full["synthetic"] is True
    assert "sharpe" in str(full["metrics"]).lower()
    assert full["equity_curve"]


def test_paper_trading_flow(user):
    sid = user.post("/strategies", json={"name": "Paper", "dsl": EMA_DSL}).json()["id"]
    acct = user.post("/paper/accounts", json={"name": "Sim", "virtual_capital": 500000})
    assert acct.status_code == 201, acct.text
    aid = acct.json()["id"]
    dep = user.post("/paper/deployments", json={"account_id": aid, "strategy_id": sid})
    assert dep.status_code == 201, dep.text
    did = dep.json()["id"]
    assert user.post(f"/paper/deployments/{did}/step?n=50").status_code == 200
    pnl = user.get(f"/paper/accounts/{aid}/pnl").json()
    assert pnl["simulated"] is True
    assert user.post(f"/paper/deployments/{did}/stop").status_code == 200
    reset = user.post(f"/paper/accounts/{aid}/reset").json()
    assert float(reset.get("cash", 500000)) == 500000


def test_live_trading_hard_disabled(client, user):
    for method in ("get", "post", "delete"):
        r = getattr(user, method)("/live/orders")
        assert r.status_code == 403
    assert client.post("/api/v1/live/orders").status_code == 403
    brokers = user.get("/brokers").json()
    assert brokers and all(b.get("live_enabled") is False for b in brokers)


def test_ai_draft_has_no_llm(user):
    r = user.post("/ai/strategy-draft", json={"prompt": "Buy RELIANCE when RSI 14 crosses above 30, stop loss 1%"})
    assert r.status_code == 200, r.text
    assert r.json()["llm_used"] is False
    assert "dsl" in r.json()


def test_audit_chain_verifies(user):
    user.post("/strategies", json={"name": "Audited", "dsl": EMA_DSL})
    assert user.get("/audit").status_code == 200
    v = user.get("/audit/verify")
    assert v.status_code == 200
    assert v.json().get("ok", v.json().get("valid")) is True


def test_admin_requires_admin(user):
    assert user.get("/admin/users").status_code == 403


def test_market_data_catalogue(user):
    assert len(user.get("/indicators").json()) > 5
    assert user.get("/instruments").status_code == 200
