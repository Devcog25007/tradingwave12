"""Execution API (Phase 7): sandbox accounts, live deployments, orders, positions, risk limits, kill switches.

Only the sandbox broker executes. Anything that would reach a real broker goes through ``gates.require_live`` and
is answered 403 (audited). Dangerous actions need more than a session:

=============================  ===========================================================================
create / arm a deployment      WRITE role + entitlement ``live_deployments`` + an execution account
                               + MFA step-up (fresh TOTP) + typed confirmation ``ARM <SYMBOL>``
loosen own risk limits         MFA step-up (tightening needs nothing extra)
release own kill switch        MFA step-up; admin-engaged / platform switches need two admins
emergency stop / kill switch   WRITE role only — stopping must always be easy
=============================  ===========================================================================

Every request is written to the hash-chained audit log, and every order transition too (``order.<kind>``).
"""

from __future__ import annotations

import random
import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ...core.db import utcnow
from ...core.deps import READ, WRITE, Ctx, require
from ...core.ids import uuid7
from ..billing import entitlements
from ..platform import flags
from ..strategy.models import Strategy
from ..strategy.router import get_strategy, latest_version
from .gates import LIVE_DISABLED, live_gates, require_live
from .models import ExecutionAccount, ExecutionRow, KillSwitchRow, LiveDeployment, OrderEventRow, OrderRow
from .service import (
    ACTIVE_KS,
    TERMINAL_STATES,
    Audit,
    account_lock,
    account_public,
    active_switches,
    build_oms,
    deployment_public,
    drain,
    effective_limits,
    engage,
    ensure_quote,
    execution_public,
    kill_public,
    limit_layers,
    order_public,
    positions_public,
    random_walk,
    risk_engine,
    sandbox_for,
    set_limit_row,
    tick_round,
    verify_step_up,
)

router = APIRouter(prefix="/execution", tags=["execution"])

SYMBOL_RE = r"^[A-Z]+:[A-Za-z0-9&\-_.]+$"


def _who(ctx: Ctx) -> Audit:
    return Audit(str(ctx.user_id), ctx.email, ctx.ip)


def _sandbox_enabled(ctx: Ctx) -> None:
    if not flags.enabled(ctx.db, "execution.sandbox"):
        raise HTTPException(503, "Sandbox execution is paused by the platform administrator.")


# ---------------------------------------------------------------- schemas


class LimitsIn(BaseModel):
    max_order_value: Decimal | None = Field(None, gt=0)
    max_order_qty: int | None = Field(None, gt=0)
    max_symbol_exposure: Decimal | None = Field(None, gt=0)
    max_strategy_exposure: Decimal | None = Field(None, gt=0)
    max_gross_exposure: Decimal | None = Field(None, gt=0)
    daily_loss_limit: Decimal | None = Field(None, gt=0)
    max_open_orders: int | None = Field(None, gt=0)
    price_band_pct: Decimal | None = Field(None, gt=0, le=20)
    max_orders_per_second: int | None = Field(None, gt=0, le=10)

    def limits(self) -> Any:
        from wave_core.execution import RiskLimits

        return RiskLimits.from_dict(self.model_dump(exclude_none=True))


class AccountIn(BaseModel):
    kind: Literal["sandbox", "broker"] = "sandbox"
    label: str = Field("Sandbox account", min_length=1, max_length=120)
    starting_cash: Decimal = Field(Decimal("1000000"), gt=0, le=Decimal("1000000000"))
    broker_account_id: uuid.UUID | None = None


class DeploymentIn(BaseModel):
    account_id: uuid.UUID
    strategy_id: uuid.UUID
    symbol: str | None = Field(None, pattern=SYMBOL_RE)
    mode: Literal["sandbox", "live"] = "sandbox"
    algo_tag: str | None = Field(None, min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_\-]+$",
                                 description="Exchange algo ID once issued; sandbox defaults to TW-SANDBOX")
    risk_limits: LimitsIn | None = None
    confirm: str = Field(description="Type exactly: ARM <SYMBOL>, e.g. ARM NSE:SBIN")
    mfa_code: str = Field(min_length=6, max_length=8)


class ArmIn(BaseModel):
    confirm: str
    mfa_code: str = Field(min_length=6, max_length=8)


class ReasonIn(BaseModel):
    reason: str = Field("Stopped from the live page", min_length=3, max_length=300)


class OrderIn(BaseModel):
    side: Literal["BUY", "SELL"]
    qty: int = Field(gt=0, le=1_000_000)
    order_type: Literal["LIMIT", "SL", "MARKET", "SL-M"] = "LIMIT"
    product: Literal["MIS", "CNC", "NRML"] = "MIS"
    limit_price: Decimal | None = Field(None, gt=0)
    trigger_price: Decimal | None = Field(None, gt=0)
    client_order_id: str | None = Field(None, min_length=6, max_length=32)
    algo_tag: str | None = Field(None, min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_\-]+$",
                                 description="Per-order exchange algo ID; defaults to the deployment's tag")


class TickIn(BaseModel):
    symbol: str | None = Field(None, pattern=SYMBOL_RE)
    price: Decimal | None = Field(None, gt=0)
    steps: int = Field(1, ge=1, le=50)


class UserLimitsIn(LimitsIn):
    mfa_code: str | None = None
    reason: str | None = Field(None, max_length=300)


class KillIn(BaseModel):
    scope: Literal["deployment", "strategy", "account", "user"]
    target_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=300)


class ReleaseIn(BaseModel):
    mfa_code: str = Field(min_length=6, max_length=8)
    reason: str = Field("Released by owner", min_length=3, max_length=300)


# ---------------------------------------------------------------- helpers


def _account(ctx: Ctx, account_id: uuid.UUID) -> ExecutionAccount:
    a = ctx.db.execute(select(ExecutionAccount).where(ExecutionAccount.id == account_id,
                                                      ExecutionAccount.user_id == ctx.user_id,
                                                      ExecutionAccount.status == "active")).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Execution account not found")
    return a


def _deployment(ctx: Ctx, dep_id: uuid.UUID) -> LiveDeployment:
    d = ctx.db.execute(select(LiveDeployment).where(LiveDeployment.id == dep_id,
                                                    LiveDeployment.user_id == ctx.user_id)).scalar_one_or_none()
    if d is None:
        raise HTTPException(404, "Deployment not found")
    return d


def _order(ctx: Ctx, order_id: uuid.UUID) -> OrderRow:
    r = ctx.db.execute(select(OrderRow).where(OrderRow.id == order_id,
                                              OrderRow.user_id == ctx.user_id)).scalar_one_or_none()
    if r is None:
        raise HTTPException(404, "Order not found")
    return r


def _check_confirm(text: str, symbol: str) -> None:
    expected = f"ARM {symbol}"
    if text.strip() != expected:
        raise HTTPException(422, {"code": "confirmation_mismatch",
                                  "message": f"Type exactly “{expected}” to arm this deployment."})


def _blocking_switch(ctx: Ctx, d: LiveDeployment) -> KillSwitchRow | None:
    from wave_core.execution import OrderIntent

    from .service import to_switch

    probe = OrderIntent("probe", str(d.account_id), d.symbol, "BUY", 1, deployment_id=str(d.id),
                        strategy_id=str(d.strategy_id), user_id=str(d.user_id), org_id=str(d.org_id))
    for r in active_switches(ctx.db, ctx.org_id):
        if to_switch(r).matches(probe):
            return r
    return None


def _entitled_to_arm(ctx: Ctx) -> None:
    entitlements.enforce(ctx, "live_deployments")


def _order_detail(ctx: Ctx, r: OrderRow) -> dict[str, Any]:
    evs = ctx.db.execute(select(OrderEventRow).where(OrderEventRow.order_id == r.id)
                         .order_by(OrderEventRow.seq)).scalars().all()
    ex = ctx.db.execute(select(ExecutionRow).where(ExecutionRow.order_id == r.id)
                        .order_by(ExecutionRow.ts)).scalars().all()
    return order_public(r, list(evs), list(ex))


# ---------------------------------------------------------------- status


@router.get("/status", summary="Execution mode, gates, sessions and effective risk limits")
def status(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    from datetime import UTC, datetime

    from wave_core.execution import OPS_HARD_CAP, TradingCalendar

    now = datetime.now(UTC)
    cal = TradingCalendar()
    switches = [kill_public(r) for r in active_switches(ctx.db, ctx.org_id)]
    return {
        "mode": "sandbox", "sandbox_enabled": flags.enabled(ctx.db, "execution.sandbox"), "live_trading": False,
        "live_message": LIVE_DISABLED, "gates": live_gates(ctx.db),
        "compliance": "Regulatory gate open (not cleared) — all compliance items pending legal review",
        "ops_limit_per_second": OPS_HARD_CAP,
        "sessions": [cal.status(x, now).to_dict() for x in ("NSE", "BSE", "NFO", "MCX")],
        "sandbox_session": "simulated (always open); real-broker sessions follow the exchange calendar",
        "holiday_calendar": "not loaded — weekends only until the exchange holiday lists are configured",
        "effective_limits": effective_limits(ctx.db, ctx.org_id, ctx.user_id).to_dict(),
        "kill_switches": switches, "blocked": any(s["scope"] in ("platform", "org", "user") for s in switches),
    }


# ---------------------------------------------------------------- accounts


@router.get("/accounts")
def list_accounts(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    rows = ctx.db.execute(select(ExecutionAccount).where(ExecutionAccount.user_id == ctx.user_id,
                                                         ExecutionAccount.status == "active")
                          .order_by(ExecutionAccount.created_at)).scalars()
    return [account_public(a) for a in rows]


@router.post("/accounts", status_code=201, summary="Create a sandbox execution account (real broker: 403)")
def create_account(body: AccountIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    if body.kind == "broker":
        require_live(ctx, "execution_account", broker_account_id=str(body.broker_account_id or ""))
    _sandbox_enabled(ctx)
    n = ctx.db.execute(select(func.count()).select_from(ExecutionAccount).where(
        ExecutionAccount.user_id == ctx.user_id, ExecutionAccount.status == "active")).scalar_one()
    if n >= 5:
        raise HTTPException(409, "You already have 5 sandbox accounts")
    a = ExecutionAccount(id=uuid7(), org_id=ctx.org_id, user_id=ctx.user_id, kind="sandbox", broker="sandbox",
                         label=body.label.strip(), starting_cash=body.starting_cash)
    ctx.db.add(a)
    ctx.audit("execution.account_created", "execution_account", a.id, kind="sandbox", label=a.label,
              starting_cash=str(a.starting_cash))
    ctx.db.commit()
    return account_public(a)


@router.post("/accounts/{account_id}/tick", summary="Sandbox: move prices and process broker events")
def sandbox_tick(account_id: uuid.UUID, body: TickIn | None = None, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    body = body or TickIn()
    _sandbox_enabled(ctx)
    acc = _account(ctx, account_id)
    with account_lock(ctx.db, acc.id):
        oms, broker = build_oms(ctx.db, acc, _who(ctx))
        symbols = [body.symbol] if body.symbol else sorted({o.intent.symbol for o in oms.store.working()} |
                                                          {p["symbol"] for p in positions_public(ctx.db, acc, broker)})
        rng = random.Random(f"{acc.id}:{acc.event_seq}:{broker.last_seq}")
        moved: dict[str, float] = {}
        for _ in range(body.steps):
            for s in symbols:
                px = tick_round(body.price, s) if body.price is not None else random_walk(broker, s, rng)
                broker.set_quote(s, px)
                moved[s] = float(px)
            drain(oms, broker, acc)
        ctx.audit("execution.sandbox_tick", "execution_account", acc.id, prices=moved, steps=body.steps)
        ctx.db.commit()
    return {"prices": moved, "event_seq": acc.event_seq}


@router.get("/accounts/{account_id}/quote", summary="Sandbox last price for a symbol")
def sandbox_quote(account_id: uuid.UUID, symbol: str = Query(pattern=SYMBOL_RE),
                  ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    acc = _account(ctx, account_id)
    with account_lock(ctx.db, acc.id):
        px = ensure_quote(sandbox_for(ctx.db, acc), symbol)
    if px is None:
        raise HTTPException(404, f"Unknown instrument {symbol}")
    return {"symbol": symbol, "ltp": float(px), "synthetic": True}


@router.post("/accounts/{account_id}/reconcile", summary="Reconcile orders against the broker order book")
def reconcile(account_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    acc = _account(ctx, account_id)
    with account_lock(ctx.db, acc.id):
        oms, broker = build_oms(ctx.db, acc, _who(ctx))
        drain(oms, broker, acc)
        rep = oms.reconcile(str(acc.id))
        drain(oms, broker, acc)
        ctx.audit("execution.reconciled", "execution_account", acc.id, **rep.to_dict())
        ctx.db.commit()
    return rep.to_dict()


# ---------------------------------------------------------------- deployments


@router.get("/deployments")
def list_deployments(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    rows = ctx.db.execute(select(LiveDeployment).where(LiveDeployment.user_id == ctx.user_id)
                          .order_by(LiveDeployment.created_at.desc())).scalars()
    return [deployment_public(d) for d in rows]


@router.post("/deployments", status_code=201, summary="Create and arm a deployment (MFA step-up + typed confirm)")
def create_deployment(body: DeploymentIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    if body.mode == "live":
        require_live(ctx, "deployment", account_id=str(body.account_id), strategy_id=str(body.strategy_id))
    _sandbox_enabled(ctx)
    acc = _account(ctx, body.account_id)
    if acc.kind != "sandbox":  # pragma: no cover - broker accounts cannot be created while the gate is closed
        require_live(ctx, "deployment", account_id=str(acc.id))
    s: Strategy = get_strategy(ctx, body.strategy_id)
    v = latest_version(ctx, s)
    from wave_core.instruments import get_instrument, normalize_symbol

    symbol = normalize_symbol(body.symbol or (v.dsl.get("instruments") or ["NSE:RELIANCE"])[0])
    if get_instrument(symbol) is None:
        raise HTTPException(422, f"Unknown instrument {symbol}")
    _check_confirm(body.confirm, symbol)
    now = utcnow()
    d = LiveDeployment(id=uuid7(), org_id=ctx.org_id, user_id=ctx.user_id, account_id=acc.id, strategy_id=s.id,
                       strategy_version_id=v.id, version_no=v.version_no, name=s.name, symbol=symbol, mode="sandbox",
                       algo_tag=body.algo_tag or "TW-SANDBOX", status="armed", created_by=ctx.user_id, armed_at=now)
    limits = body.risk_limits.limits().to_dict() if body.risk_limits else {}
    d.risk_limits = {k: x for k, x in limits.items() if x is not None and x is not False}
    blocker = _blocking_switch(ctx, d)
    if blocker is not None:
        raise HTTPException(409, f"A kill switch ({blocker.scope}) is engaged; release it before arming.")
    verify_step_up(ctx, body.mfa_code, "deployment.create")
    _entitled_to_arm(ctx)
    ctx.db.add(d)
    ctx.db.flush()
    ctx.audit("execution.deployment_created", "live_deployment", d.id, mode="sandbox", symbol=symbol,
              strategy_id=str(s.id), version_no=v.version_no, algo_tag=d.algo_tag, account_id=str(acc.id),
              step_up=True, confirmation=body.confirm.strip())
    ctx.audit("execution.deployment_armed", "live_deployment", d.id, step_up=True)
    ctx.db.commit()
    return deployment_public(d)


@router.post("/deployments/{dep_id}/arm", summary="Re-arm a disarmed deployment (MFA step-up + typed confirm)")
def arm(dep_id: uuid.UUID, body: ArmIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    _sandbox_enabled(ctx)
    d = _deployment(ctx, dep_id)
    if d.status == "armed":
        return deployment_public(d)
    if d.status == "stopped":
        raise HTTPException(409, "A stopped deployment cannot be re-armed; create a new one")
    _check_confirm(body.confirm, d.symbol)
    blocker = _blocking_switch(ctx, d)
    if blocker is not None:
        raise HTTPException(409, f"A kill switch ({blocker.scope}) is engaged; release it before arming.")
    verify_step_up(ctx, body.mfa_code, "deployment.arm")
    _entitled_to_arm(ctx)
    d.status, d.armed_at, d.status_reason = "armed", utcnow(), None
    ctx.audit("execution.deployment_armed", "live_deployment", d.id, step_up=True, confirmation=body.confirm.strip())
    ctx.db.commit()
    return deployment_public(d)


@router.post("/deployments/{dep_id}/disarm", summary="Disarm: no new orders; working orders stay")
def disarm(dep_id: uuid.UUID, body: ReasonIn | None = None, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    d = _deployment(ctx, dep_id)
    if d.status == "armed":
        d.status, d.disarmed_at, d.status_reason = "disarmed", utcnow(), (body.reason if body else "disarmed")
        ctx.audit("execution.deployment_disarmed", "live_deployment", d.id, reason=d.status_reason)
        ctx.db.commit()
    return deployment_public(d)


@router.post("/deployments/{dep_id}/stop", summary="Stop: disarm permanently and cancel its working orders")
def stop(dep_id: uuid.UUID, body: ReasonIn | None = None, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    d = _deployment(ctx, dep_id)
    acc = ctx.db.get(ExecutionAccount, d.account_id)
    assert acc is not None
    cancelled = 0
    with account_lock(ctx.db, acc.id):
        oms, broker = build_oms(ctx.db, acc, _who(ctx))
        done, _pending = oms.cancel_where(lambda o: o.intent.deployment_id == str(d.id), reason="deployment_stopped")
        drain(oms, broker, acc)
        cancelled = len(done)
    d.status, d.stopped_at = "stopped", utcnow()
    d.status_reason = body.reason if body else "stopped"
    ctx.audit("execution.deployment_stopped", "live_deployment", d.id, cancelled_orders=cancelled,
              reason=d.status_reason)
    ctx.db.commit()
    return deployment_public(d) | {"cancelled_orders": cancelled}


# ---------------------------------------------------------------- orders


@router.post("/deployments/{dep_id}/orders", status_code=201, summary="Send an order through OMS + risk (sandbox)")
def place(dep_id: uuid.UUID, body: OrderIn, response: Response, ctx: Ctx = Depends(require(WRITE)),
          idempotency_key: str | None = Header(None, alias="Idempotency-Key")) -> dict[str, Any]:
    from wave_core.execution import OrderIntent, client_key, order_key

    _sandbox_enabled(ctx)
    d = _deployment(ctx, dep_id)
    if d.mode != "sandbox":  # pragma: no cover - live deployments cannot exist while the gate is closed
        require_live(ctx, "order", deployment_id=str(d.id))
    if d.status != "armed":
        raise HTTPException(409, f"Deployment is {d.status}; arm it before sending orders")
    raw_key = body.client_order_id or idempotency_key
    try:
        key = client_key(raw_key) if raw_key else order_key(d.id, uuid.uuid4().hex)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    acc = ctx.db.get(ExecutionAccount, d.account_id)
    assert acc is not None
    intent = OrderIntent(key, str(acc.id), d.symbol, body.side, body.qty, body.order_type, body.product,
                         body.limit_price, body.trigger_price, str(d.id), str(d.strategy_id), str(ctx.user_id),
                         str(ctx.org_id), body.algo_tag or d.algo_tag, "manual")
    with account_lock(ctx.db, acc.id):
        oms, broker = build_oms(ctx.db, acc, _who(ctx))
        ensure_quote(broker, d.symbol)
        oms.risk = risk_engine(ctx.db, ctx.org_id, ctx.user_id, d)
        replay = oms.store.by_client_id(str(acc.id), key) is not None
        order = oms.submit(intent)
        drain(oms, broker, acc)
        ctx.audit("execution.order_requested", "order", order.id, client_order_id=key, replay=replay,
                  state=order.state.value, reject_reason=order.reject_reason, algo_tag=intent.algo_tag)
        ctx.db.commit()
    if replay:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    row = _order(ctx, uuid.UUID(order.id))
    return _order_detail(ctx, row) | {"accepted": row.state not in ("rejected",), "idempotent_replay": replay}


@router.get("/orders")
def list_orders(ctx: Ctx = Depends(require(READ)), deployment_id: uuid.UUID | None = None,
                account_id: uuid.UUID | None = None, state: str | None = Query(None, max_length=20),
                limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    q = select(OrderRow).where(OrderRow.user_id == ctx.user_id)
    if deployment_id:
        q = q.where(OrderRow.deployment_id == deployment_id)
    if account_id:
        q = q.where(OrderRow.account_id == account_id)
    if state == "working":
        q = q.where(OrderRow.state.not_in(TERMINAL_STATES))
    elif state:
        q = q.where(OrderRow.state == state)
    return [order_public(r) for r in ctx.db.execute(q.order_by(OrderRow.created_at.desc()).limit(limit)).scalars()]


@router.get("/orders/{order_id}", summary="Order with its state timeline and executions")
def get_order(order_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return _order_detail(ctx, _order(ctx, order_id))


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    r = _order(ctx, order_id)
    acc = ctx.db.get(ExecutionAccount, r.account_id)
    assert acc is not None
    with account_lock(ctx.db, acc.id):
        oms, broker = build_oms(ctx.db, acc, _who(ctx))
        o = oms.store.get(str(r.id))
        assert o is not None
        oms.cancel(o, reason="user")
        drain(oms, broker, acc)
        ctx.audit("execution.order_cancel_requested", "order", r.id, state=o.state.value)
        ctx.db.commit()
    return _order_detail(ctx, _order(ctx, order_id))


@router.get("/executions")
def list_executions(ctx: Ctx = Depends(require(READ)), account_id: uuid.UUID | None = None,
                    limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    q = select(ExecutionRow).join(ExecutionAccount, ExecutionAccount.id == ExecutionRow.account_id).where(
        ExecutionAccount.user_id == ctx.user_id)
    if account_id:
        q = q.where(ExecutionRow.account_id == account_id)
    return [execution_public(x) for x in ctx.db.execute(q.order_by(ExecutionRow.ts.desc()).limit(limit)).scalars()]


@router.get("/positions")
def positions(ctx: Ctx = Depends(require(READ)), account_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    from .service import _SANDBOXES

    q = select(ExecutionAccount).where(ExecutionAccount.user_id == ctx.user_id, ExecutionAccount.status == "active")
    if account_id:
        q = q.where(ExecutionAccount.id == account_id)
    out: list[dict[str, Any]] = []
    for acc in ctx.db.execute(q).scalars().all():
        broker = _SANDBOXES.get(acc.id) or sandbox_for(ctx.db, acc)
        out += positions_public(ctx.db, acc, broker)
    return out


# ---------------------------------------------------------------- risk limits


def _limits_view(ctx: Ctx) -> dict[str, Any]:
    layers = limit_layers(ctx.db, ctx.org_id, ctx.user_id)
    return {"layers": {k: (v.to_dict() if v is not None else None) for k, v in layers.items()},
            "effective": effective_limits(ctx.db, ctx.org_id, ctx.user_id).to_dict(),
            "note": "The most restrictive value of each limit applies. Your limits can only tighten the platform "
                    "and organisation limits set by administrators."}


@router.get("/risk-limits")
def get_limits(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return _limits_view(ctx)


@router.put("/risk-limits", summary="Set my risk limits (loosening needs MFA step-up)")
def put_limits(body: UserLimitsIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    from wave_core.execution import RiskLimits

    current = limit_layers(ctx.db, ctx.org_id, ctx.user_id)["user"] or RiskLimits()
    new = RiskLimits.from_dict(body.model_dump(exclude={"mfa_code", "reason"}, exclude_none=True))
    loosened = current.loosens(new)
    if loosened:
        verify_step_up(ctx, body.mfa_code, "risk_limits.loosen")
    set_limit_row(ctx.db, "user", ctx.user_id, ctx.org_id, new, ctx.email, body.reason)
    ctx.audit("execution.risk_limits_changed", "risk_limits", ctx.user_id, before=current.to_dict(),
              after=new.to_dict(), loosened=loosened, step_up=bool(loosened), reason=body.reason)
    ctx.db.commit()
    return _limits_view(ctx)


# ---------------------------------------------------------------- kill switch


def _target_org_check(ctx: Ctx, scope: str, target: uuid.UUID | None) -> uuid.UUID:
    if scope == "user":
        if target not in (None, ctx.user_id):
            raise HTTPException(403, "You can only engage a kill switch for yourself")
        return ctx.user_id
    if target is None:
        raise HTTPException(422, f"target_id is required for scope {scope}")
    if scope == "deployment":
        _deployment(ctx, target)
    elif scope == "account":
        _account(ctx, target)
    elif scope == "strategy":
        get_strategy(ctx, target)
    return target


@router.get("/kill-switches")
def kill_switches(ctx: Ctx = Depends(require(READ)), include_released: bool = False) -> list[dict[str, Any]]:
    q = select(KillSwitchRow).where((KillSwitchRow.org_id == ctx.org_id) | (KillSwitchRow.scope == "platform"))
    if not include_released:
        q = q.where(KillSwitchRow.status.in_(ACTIVE_KS))
    return [kill_public(r) for r in ctx.db.execute(q.order_by(KillSwitchRow.engaged_at.desc()).limit(200)).scalars()]


@router.post("/kill-switches", status_code=201, summary="Engage a kill switch (cancels working orders, blocks new)")
def engage_kill(body: KillIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    target = _target_org_check(ctx, body.scope, body.target_id)
    row, report = engage(ctx.db, scope=body.scope, target_id=target, org_id=ctx.org_id, reason=body.reason,
                         actor=str(ctx.user_id), email=ctx.email, role="user", ip=ctx.ip)
    ctx.db.commit()
    return kill_public(row) | {"report": report}


@router.post("/emergency-stop", summary="Stop everything I run: user-scope kill switch")
def emergency_stop(body: ReasonIn | None = None, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    reason = body.reason if body else "Emergency stop"
    existing = ctx.db.execute(select(KillSwitchRow).where(
        KillSwitchRow.scope == "user", KillSwitchRow.target_id == ctx.user_id,
        KillSwitchRow.status.in_(ACTIVE_KS))).scalars().first()
    row, report = engage(ctx.db, scope="user", target_id=ctx.user_id, org_id=ctx.org_id,
                         reason=f"EMERGENCY STOP: {reason}", actor=str(ctx.user_id), email=ctx.email, role="user",
                         ip=ctx.ip)
    if existing is not None:  # keep one active user switch; the new engagement still swept orders
        row.status = "released"
        row.released_at, row.released_by, row.released_by_email = utcnow(), str(ctx.user_id), ctx.email
        row.release_reason = "superseded: an emergency stop was already engaged"
        row = existing
    ctx.audit("execution.emergency_stop", "kill_switch", row.id, reason=reason, **report)
    ctx.db.commit()
    return kill_public(row) | {"report": report}


@router.post("/kill-switches/{ks_id}/release", summary="Release my own kill switch (MFA step-up)")
def release_own(ks_id: uuid.UUID, body: ReleaseIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    r = ctx.db.get(KillSwitchRow, ks_id)
    if r is None or r.status not in ACTIVE_KS or (r.scope != "platform" and r.org_id != ctx.org_id):
        raise HTTPException(404, "Active kill switch not found")
    if r.engaged_by_role != "user" or r.scope in ("platform", "org"):
        raise HTTPException(403, "This kill switch was engaged by an administrator; its release needs two admins.")
    if r.engaged_by != str(ctx.user_id):
        raise HTTPException(403, "Only the person who engaged this kill switch (or two admins) can release it.")
    verify_step_up(ctx, body.mfa_code, "kill_switch.release")
    r.status, r.released_at, r.released_by, r.released_by_email = "released", utcnow(), str(ctx.user_id), ctx.email
    r.release_reason = body.reason
    ctx.audit("killswitch.released", "kill_switch", r.id, scope=r.scope, reason=body.reason, step_up=True,
              note="Deployments stay disarmed; re-arm each one with MFA and typed confirmation.")
    ctx.db.commit()
    return kill_public(r)
