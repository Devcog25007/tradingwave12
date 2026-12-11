"""Phase 7 execution API: sandbox-only OMS, risk, kill switch, live gate, step-up, audit."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pyotp
import pytest
from sqlalchemy import select

from tw_api.core.config import get_settings
from tw_api.core.db import new_session
from tw_api.modules.execution import service as exec_service
from tw_api.modules.identity.models import MfaFactor, User as UserRow

from .billing_helpers import make_admin
from .conftest import EMA_DSL, User, signup


def mfa_user(client: Any, name: str = "Exec") -> User:
    u = signup(client, name)
    secret = u.post("/auth/mfa/setup").json()["secret"]
    assert u.post("/auth/mfa/enable", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    u.totp = secret  # type: ignore[attr-defined]
    return u


def code(u: User) -> str:
    """A fresh step-up code (clears the replay marker so tests can step up repeatedly within one 30 s window)."""
    s = new_session(bypass_tenancy=True)
    try:
        uid = s.execute(select(UserRow.id).where(UserRow.email == u.email)).scalar_one()
        f = s.execute(select(MfaFactor).where(MfaFactor.user_id == uid)).scalar_one()
        f.last_used_step = None
        s.commit()
    finally:
        s.close()
    return pyotp.TOTP(u.totp).now()  # type: ignore[attr-defined]


def setup_deployment(u: User, symbol: str = "NSE:SBIN", **extra: Any) -> tuple[str, str, dict[str, Any]]:
    acc = u.post("/execution/accounts", json={"label": "Sandbox"})
    assert acc.status_code == 201, acc.text
    sid = u.post("/strategies", json={"name": "Exec EMA", "dsl": EMA_DSL}).json()["id"]
    body = {"account_id": acc.json()["id"], "strategy_id": sid, "symbol": symbol, "confirm": f"ARM {symbol}",
            "mfa_code": code(u)} | extra
    d = u.post("/execution/deployments", json=body)
    assert d.status_code == 201, d.text
    return acc.json()["id"], d.json()["id"], d.json()


def ltp(u: User, account_id: str, symbol: str = "NSE:SBIN") -> Decimal:
    return Decimal(str(u.get(f"/execution/accounts/{account_id}/quote", params={"symbol": symbol}).json()["ltp"]))


def audit_actions(u: User) -> list[str]:
    return [e["action"] for e in u.get("/audit", params={"limit": 500}).json()]


@pytest.fixture
def trader(client):  # type: ignore[no-untyped-def]
    return mfa_user(client, "Trader")


# ------------------------------------------------------------------ live gate


def test_status_reports_sandbox_and_closed_regulatory_gate(user):
    st = user.get("/execution/status").json()
    assert st["mode"] == "sandbox" and st["live_trading"] is False
    gates = {g["gate"]: g["ok"] for g in st["gates"]}
    assert gates["regulatory_gate"] is False and gates["real_broker_execution"] is False
    assert st["ops_limit_per_second"] == 10 and "pending legal review" in st["compliance"]
    assert {s["exchange"] for s in st["sessions"]} == {"NSE", "BSE", "NFO", "MCX"}


def test_real_broker_routes_still_403_even_with_the_env_flag(trader, monkeypatch):
    monkeypatch.setattr(get_settings(), "live_trading_enabled", True)
    r = trader.post("/execution/accounts", json={"kind": "broker"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "live_locked"
    acc = trader.post("/execution/accounts", json={}).json()
    sid = trader.post("/strategies", json={"name": "S", "dsl": EMA_DSL}).json()["id"]
    r = trader.post("/execution/deployments", json={"account_id": acc["id"], "strategy_id": sid, "mode": "live",
                                                    "confirm": "ARM NSE:RELIANCE", "mfa_code": code(trader)})
    assert r.status_code == 403
    assert trader.post("/live/orders", json={}).status_code == 403
    assert audit_actions(trader).count("live.blocked") >= 3


# ------------------------------------------------------------------ arming


def test_arming_needs_mfa_typed_confirmation_and_entitlement(client, user, trader):
    acc = user.post("/execution/accounts", json={}).json()
    sid = user.post("/strategies", json={"name": "S", "dsl": EMA_DSL}).json()["id"]
    r = user.post("/execution/deployments", json={"account_id": acc["id"], "strategy_id": sid,
                                                  "confirm": "ARM NSE:RELIANCE", "mfa_code": "123456"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_required"

    acc = trader.post("/execution/accounts", json={}).json()
    sid = trader.post("/strategies", json={"name": "S", "dsl": EMA_DSL}).json()["id"]
    base = {"account_id": acc["id"], "strategy_id": sid, "symbol": "NSE:SBIN"}
    r = trader.post("/execution/deployments", json=base | {"confirm": "arm it", "mfa_code": code(trader)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "confirmation_mismatch"
    r = trader.post("/execution/deployments", json=base | {"confirm": "ARM NSE:SBIN", "mfa_code": "000000"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up"
    assert "execution.step_up_failed" in audit_actions(trader)
    r = trader.post("/execution/deployments", json=base | {"confirm": "ARM NSE:SBIN", "mfa_code": code(trader)})
    assert r.status_code == 201 and r.json()["status"] == "armed" and r.json()["sandbox"] is True
    assert r.json()["algo_tag"] == "TW-SANDBOX"
    # Free plan: one armed deployment
    r = trader.post("/execution/deployments", json=base | {"confirm": "ARM NSE:SBIN", "mfa_code": code(trader)})
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "live_deployments"
    # disarm frees the slot; re-arm needs step-up again
    dep = trader.get("/execution/deployments").json()[0]
    assert trader.post(f"/execution/deployments/{dep['id']}/disarm").json()["status"] == "disarmed"
    r = trader.post(f"/execution/deployments/{dep['id']}/arm", json={"confirm": "ARM NSE:SBIN", "mfa_code": "111111"})
    assert r.status_code == 403
    r = trader.post(f"/execution/deployments/{dep['id']}/arm", json={"confirm": "ARM NSE:SBIN",
                                                                     "mfa_code": code(trader)})
    assert r.status_code == 200 and r.json()["status"] == "armed"


# ------------------------------------------------------------------ orders


def test_order_lifecycle_blotter_timeline_positions_and_idempotency(trader):
    aid, did, _ = setup_deployment(trader, algo_tag="ALGO-TEST-01")
    px = ltp(trader, aid)
    limit = str(px - Decimal("1.00"))
    body = {"side": "BUY", "qty": 10, "order_type": "LIMIT", "limit_price": limit}
    def post_key(key: str):  # type: ignore[no-untyped-def]
        return trader.client.post(f"/api/v1/execution/deployments/{did}/orders", json=body,
                                  headers={**trader.h, "Idempotency-Key": key})

    r = post_key("k-0001")
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["state"] == "open" and o["accepted"] and o["algo_tag"] == "ALGO-TEST-01" and o["sandbox"] is True
    assert [e["kind"] for e in o["events"]] == ["created", "risk", "submit", "ack"]
    # same idempotency key -> same order, nothing new at the broker
    r2 = post_key("k-0001")
    assert r2.status_code == 200 and r2.json()["id"] == o["id"] and r2.headers["Idempotent-Replay"] == "true"
    assert len(trader.get("/execution/orders").json()) == 1
    # price crosses -> filled via the sandbox order-update stream
    t = trader.post(f"/execution/accounts/{aid}/tick", json={"symbol": "NSE:SBIN", "price": str(px - Decimal("2"))})
    assert t.status_code == 200, t.text
    full = trader.get(f"/execution/orders/{o['id']}").json()
    assert full["state"] == "filled" and full["filled_qty"] == 10
    assert full["events"][-1]["kind"] == "fill" and len(full["executions"]) == 1
    pos = trader.get("/execution/positions").json()
    assert pos[0]["symbol"] == "NSE:SBIN" and pos[0]["net_qty"] == 10
    assert len(trader.get("/execution/executions").json()) == 1
    # per-order algo tag override
    r3 = trader.post(f"/execution/deployments/{did}/orders",
                     json={"side": "SELL", "qty": 10, "limit_price": str(px + Decimal("5")), "algo_tag": "ALGO-X"})
    assert r3.json()["algo_tag"] == "ALGO-X" and r3.json()["state"] == "open"
    # cancel
    c = trader.post(f"/execution/orders/{r3.json()['id']}/cancel").json()
    assert c["state"] == "cancelled" and c["cancel_requested"] is True
    actions = audit_actions(trader)
    assert {"order.created", "order.submit", "order.ack", "order.fill", "order.cancel",
            "execution.order_requested", "execution.order_cancel_requested"} <= set(actions)
    assert trader.get("/audit/verify").json()["ok"] is True


def test_risk_rejections_and_user_limits(trader):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    r = trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1, "order_type": "MARKET"})
    assert r.status_code == 201 and r.json()["state"] == "rejected"
    assert r.json()["reject_reason"] == "order_type_not_allowed" and not r.json()["accepted"]
    far = str((px * Decimal("1.2")).quantize(Decimal("1")))
    assert trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1, "limit_price": far}
                       ).json()["reject_reason"] == "price_band"
    # tightening needs no step-up
    r = trader.put("/execution/risk-limits", json={"max_order_qty": 5})
    assert r.status_code == 200 and r.json()["effective"]["max_order_qty"] == 5
    assert trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 6, "limit_price": str(px)}
                       ).json()["reject_reason"] == "max_order_qty"
    # loosening does
    assert trader.put("/execution/risk-limits", json={"max_order_qty": 50}).status_code == 403
    r = trader.put("/execution/risk-limits", json={"max_order_qty": 50, "mfa_code": code(trader)})
    assert r.status_code == 200 and r.json()["effective"]["max_order_qty"] == 50
    # the user can never exceed the platform ceiling
    r = trader.put("/execution/risk-limits", json={"max_order_qty": 999_999, "mfa_code": code(trader)})
    assert r.json()["effective"]["max_order_qty"] == 10_000
    # a rejected order never reached the broker: no broker id
    assert all(o["broker_order_id"] is None for o in trader.get("/execution/orders", params={"state": "rejected"}).json())


def test_emergency_stop_cancels_blocks_and_owner_release_needs_mfa(trader):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    ids = [trader.post(f"/execution/deployments/{did}/orders",
                       json={"side": "BUY", "qty": 1, "limit_price": str(px - Decimal(k))}).json()["id"]
           for k in (1, 2, 3)]
    r = trader.post("/execution/emergency-stop", json={"reason": "Something looks wrong"})
    assert r.status_code == 200, r.text
    assert r.json()["report"]["cancelled_orders"] == 3 and r.json()["report"]["disarmed_deployments"] == 1
    assert all(trader.get(f"/execution/orders/{i}").json()["state"] == "cancelled" for i in ids)
    assert trader.get("/execution/deployments").json()[0]["status"] == "disarmed"
    assert trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1,
                                                                    "limit_price": str(px)}).status_code == 409
    arm = {"confirm": "ARM NSE:SBIN", "mfa_code": code(trader)}
    assert trader.post(f"/execution/deployments/{did}/arm", json=arm).status_code == 409  # switch engaged
    ks = trader.get("/execution/kill-switches").json()[0]
    assert ks["scope"] == "user" and ks["status"] == "active"
    assert trader.post(f"/execution/kill-switches/{ks['id']}/release", json={"mfa_code": "000000"}).status_code == 403
    rel = trader.post(f"/execution/kill-switches/{ks['id']}/release", json={"mfa_code": code(trader)})
    assert rel.status_code == 200 and rel.json()["status"] == "released"
    assert trader.post(f"/execution/deployments/{did}/arm", json=arm | {"mfa_code": code(trader)}).status_code == 200
    acts = audit_actions(trader)
    assert {"killswitch.engaged", "execution.emergency_stop", "killswitch.released"} <= set(acts)


def test_scoped_kill_switch_deployment(trader):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    oid = trader.post(f"/execution/deployments/{did}/orders",
                      json={"side": "BUY", "qty": 1, "limit_price": str(px - 1)}).json()["id"]
    r = trader.post("/execution/kill-switches", json={"scope": "deployment", "target_id": did, "reason": "test drill"})
    assert r.status_code == 201 and r.json()["report"]["cancelled_orders"] == 1
    assert trader.get(f"/execution/orders/{oid}").json()["state"] == "cancelled"


def test_admin_platform_kill_switch_and_maker_checker_release(client, trader):
    admin = make_admin(client, "RiskAdmin")
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    oid = trader.post(f"/execution/deployments/{did}/orders",
                      json={"side": "BUY", "qty": 1, "limit_price": str(px - 1)}).json()["id"]
    r = admin.post("/admin/risk/kill-switches", json={"scope": "platform", "reason": "Exchange incident drill"})
    assert r.status_code == 201, r.text
    ks = r.json()
    assert ks["report"]["cancelled_orders"] >= 1
    assert trader.get(f"/execution/orders/{oid}").json()["state"] == "cancelled"
    # the user cannot release an admin switch
    assert trader.post(f"/execution/kill-switches/{ks['id']}/release", json={"mfa_code": code(trader)}
                       ).status_code == 403
    # maker cannot also be checker
    assert admin.post(f"/admin/risk/kill-switches/{ks['id']}/approve-release", json={"reason": "all clear now"}
                      ).status_code == 409
    assert admin.post(f"/admin/risk/kill-switches/{ks['id']}/request-release", json={"reason": "incident closed"}
                      ).json()["status"] == "release_pending"
    assert admin.post(f"/admin/risk/kill-switches/{ks['id']}/approve-release", json={"reason": "self approve"}
                      ).status_code == 403
    checker = make_admin(client, "Checker2")
    r = checker.post(f"/admin/risk/kill-switches/{ks['id']}/approve-release", json={"reason": "verified closed"})
    assert r.status_code == 200 and r.json()["status"] == "released"
    ov = admin.get("/admin/risk/overview").json()
    assert ov["live_trading"] is False and any(k["id"] == ks["id"] for k in ov["kill_switches"])


def test_admin_limits_are_ceilings(client, trader):
    admin = make_admin(client, "LimitAdmin")
    r = admin.put("/admin/risk/limits", json={"scope": "org", "org_id": trader.user["org_id"],
                                              "limits": {"max_order_qty": 3}, "reason": "Pilot cohort limits"})
    assert r.status_code == 200, r.text
    assert trader.get("/execution/risk-limits").json()["effective"]["max_order_qty"] == 3
    r = trader.put("/execution/risk-limits", json={"max_order_qty": 100, "mfa_code": code(trader)})
    assert r.json()["effective"]["max_order_qty"] == 3
    assert admin.put("/admin/risk/limits", json={"scope": "org", "org_id": trader.user["org_id"],
                                                 "limits": {"max_order_qty": 3}, "reason": "x"}).status_code == 422
    assert trader.put("/admin/risk/limits", json={"scope": "platform", "limits": {}, "reason": "not an admin"}
                      ).status_code == 403


def test_sandbox_restart_restores_working_orders(trader):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    oid = trader.post(f"/execution/deployments/{did}/orders",
                      json={"side": "BUY", "qty": 4, "limit_price": str(px - 1)}).json()["id"]
    exec_service.reset_sandboxes()  # process restart
    rec = trader.post(f"/execution/accounts/{aid}/reconcile").json()
    assert rec["clean"] is True and rec["unresolved"] == []
    trader.post(f"/execution/accounts/{aid}/tick", json={"symbol": "NSE:SBIN", "price": str(px - 3)})
    assert trader.get(f"/execution/orders/{oid}").json()["state"] == "filled"


def test_tenancy_and_disarmed_deployments(client, trader):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    oid = trader.post(f"/execution/deployments/{did}/orders",
                      json={"side": "BUY", "qty": 1, "limit_price": str(px - 1)}).json()["id"]
    other = signup(client, "Nosy")
    assert other.get(f"/execution/orders/{oid}").status_code == 404
    assert other.post(f"/execution/orders/{oid}/cancel").status_code == 404
    assert other.get("/execution/orders").json() == []
    assert other.post(f"/execution/accounts/{aid}/tick", json={}).status_code == 404
    stop = trader.post(f"/execution/deployments/{did}/stop").json()
    assert stop["status"] == "stopped" and stop["cancelled_orders"] == 1
    assert trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1,
                                                                    "limit_price": str(px)}).status_code == 409


def test_sandbox_flag_pauses_new_sandbox_activity(client, trader):
    admin = make_admin(client, "FlagAdmin")
    aid, did, _ = setup_deployment(trader)
    assert admin.put("/admin/flags/execution.sandbox", json={"enabled": False, "reason": "Maintenance window"}
                     ).status_code == 200
    try:
        from tw_api.modules.platform import flags

        flags.clear_cache()
        assert trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1,
                                                                        "limit_price": "100"}).status_code == 503
    finally:
        admin.put("/admin/flags/execution.sandbox", json={"enabled": True, "reason": "Maintenance over"})
        flags.clear_cache()


def test_risk_outage_fails_closed(trader, monkeypatch):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)

    def down(*a, **k):  # type: ignore[no-untyped-def]
        raise ConnectionError("risk store unreachable")

    monkeypatch.setattr(exec_service, "limit_layers", down)
    r = trader.post(f"/execution/deployments/{did}/orders", json={"side": "BUY", "qty": 1, "limit_price": str(px)})
    assert r.status_code == 201 and r.json()["state"] == "rejected" and r.json()["reject_reason"] == "risk_unavailable"
    assert r.json()["broker_order_id"] is None


def test_ops_throttle_caps_ten_orders_per_second(trader, monkeypatch):
    aid, did, _ = setup_deployment(trader)
    px = ltp(trader, aid)
    monkeypatch.setattr(exec_service, "monotonic", lambda: 5_000_000.0)  # every request in the same instant
    exec_service.THROTTLE._hits.clear()
    states = [trader.post(f"/execution/deployments/{did}/orders",
                          json={"side": "BUY", "qty": 1, "limit_price": str(px - 1)}).json()
              for _ in range(12)]
    ok = [s for s in states if s["state"] == "open"]
    throttled = [s for s in states if s["reject_reason"] == "ops_throttle"]
    assert len(ok) == 10 and len(throttled) == 2
