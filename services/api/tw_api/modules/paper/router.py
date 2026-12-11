"""paper-engine API: virtual accounts, deployments and a demo clock.

The paper clock advances one bar per ``POST /paper/deployments/{id}/step`` over
synthetic bars that have already closed in real (IST) time. All execution goes
through ``wave_core.paper.PaperEngine`` — the same fill and charge models as
backtests — and nothing in this module can reach a broker.
"""

from __future__ import annotations

import math
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from wave_core.bars import IST, TIMEFRAME_MINUTES, Bars
from wave_core.dsl import StrategyDSL
from wave_core.engine import BarOutcome, Fill, Portfolio, RuntimeState
from wave_core.instruments import get_instrument, normalize_symbol
from wave_core.paper import PaperEngine, default_charges_model
from wave_core.synthetic import SESSION_MINUTES, generate_bars
from wave_core.validator import required_warmup, validate_dsl

from ...core.config import get_settings
from ...core.db import utcnow
from ...core.deps import READ, WRITE, Ctx, require
from ..billing.entitlements import entitled
from ..market_data.router import now_ist
from ..platform import flags
from ..strategy.models import StrategyVersion
from ..strategy.router import get_strategy, latest_version
from .models import PaperAccount, PaperDeployment, PaperOrder

router = APIRouter(prefix="/paper", tags=["paper"])
ZERO = Decimal("0")


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    virtual_capital: Decimal = Field(gt=0, le=Decimal("1000000000"))


class DeploymentIn(BaseModel):
    account_id: uuid.UUID
    strategy_id: uuid.UUID
    symbol: str | None = None
    timeframe: str | None = None
    slippage_bps: Decimal = Field(Decimal("5"), ge=0, le=500)


# ---------------------------------------------------------------- helpers


def _trading_days_back(d: date, n: int) -> date:
    """The trading day ``n`` trading days before ``d`` (weekends only; no holiday calendar yet)."""
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def _account(ctx: Ctx, account_id: uuid.UUID, lock: bool = False) -> PaperAccount:
    stmt = select(PaperAccount).where(PaperAccount.id == account_id)
    if lock:
        stmt = stmt.with_for_update()
    a = ctx.db.execute(stmt).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "Paper account not found")
    return a


def _deployment(ctx: Ctx, dep_id: uuid.UUID) -> PaperDeployment:
    d = ctx.db.execute(select(PaperDeployment).where(PaperDeployment.id == dep_id)).scalar_one_or_none()
    if d is None:
        raise HTTPException(404, "Deployment not found")
    return d


def _dsl_for(ctx: Ctx, d: PaperDeployment) -> StrategyDSL:
    v = ctx.db.execute(select(StrategyVersion).where(StrategyVersion.id == d.strategy_version_id)).scalar_one()
    r = validate_dsl(dict(v.dsl) | {"instruments": [d.symbol], "timeframe": d.timeframe})
    if r.strategy is None:  # pragma: no cover - validated at deploy time; versions are immutable
        raise HTTPException(409, "Strategy version no longer validates")
    return r.strategy


def _window(d: PaperDeployment, until: datetime) -> Bars:
    return generate_bars(d.symbol, d.timeframe, d.data_start, until.astimezone(IST).date(), until=until)


def _position(d: PaperDeployment) -> dict[str, Any] | None:
    pos = (d.state or {}).get("position")
    if not pos:
        return None
    qty, avg, sign = int(pos["qty"]), Decimal(pos["entry_price"]), int(pos["direction"])
    ltp = d.last_price if d.last_price is not None else avg
    return {
        "deployment_id": str(d.id),
        "symbol": d.symbol,
        "side": "long" if sign == 1 else "short",
        "qty": qty * sign,
        "avg_price": float(avg),
        "ltp": float(ltp),
        "unrealized_pnl": float((ltp - avg) * qty * sign),
        "stop": float(pos["stop"]) if pos.get("stop") else None,
        "target": float(pos["target"]) if pos.get("target") else None,
        "entry_ts": pos["entry_ts"],
    }


def _open_value(ctx: Ctx, account_id: uuid.UUID) -> tuple[Decimal, Decimal]:
    """(signed market value of open positions, unrealized P&L) for an account."""
    mv = upl = ZERO
    for d in ctx.db.execute(select(PaperDeployment).where(PaperDeployment.account_id == account_id)).scalars():
        p = _position(d)
        if p:
            mv += Decimal(str(p["ltp"])) * p["qty"]
            upl += Decimal(str(p["unrealized_pnl"]))
    return mv, upl


def _account_public(ctx: Ctx, a: PaperAccount) -> dict[str, Any]:
    mv, upl = _open_value(ctx, a.id)
    return {
        "id": str(a.id),
        "name": a.name,
        "virtual_capital": float(a.virtual_capital),
        "cash": float(a.cash),
        "equity": float(a.cash + mv),
        "realized_pnl": float(a.realized_pnl),
        "unrealized_pnl": float(upl),
        "total_charges": float(a.total_charges),
        "created_at": a.created_at.isoformat(),
        "reset_at": a.reset_at.isoformat() if a.reset_at else None,
        "simulated": True,
    }


def _dep_public(d: PaperDeployment) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "account_id": str(d.account_id),
        "strategy_id": str(d.strategy_id),
        "strategy_version": d.version_no,
        "symbol": d.symbol,
        "timeframe": d.timeframe,
        "charges_model": d.charges_model,
        "slippage_bps": float(d.slippage_bps),
        "status": d.status,
        "sim_start": d.sim_start.isoformat(),
        "cursor": d.cursor_ts.astimezone(IST).isoformat() if d.cursor_ts else None,
        "bars_processed": d.bars_processed,
        "last_price": float(d.last_price) if d.last_price is not None else None,
        "position": _position(d),
        "created_at": d.created_at.isoformat(),
        "stopped_at": d.stopped_at.isoformat() if d.stopped_at else None,
        "synthetic": True,
    }


def _order_public(o: PaperOrder) -> dict[str, Any]:
    return {
        "id": str(o.id),
        "deployment_id": str(o.deployment_id),
        "symbol": o.symbol,
        "side": o.side,
        "qty": o.qty,
        "price": float(o.price),
        "order_type": o.order_type,
        "status": o.status,
        "reason": o.reason,
        "charges": float(o.charges),
        "ts": o.fill_ts.astimezone(IST).isoformat(),
        "created_at": o.created_at.isoformat(),
    }


def _record(ctx: Ctx, d: PaperDeployment, out: BarOutcome) -> list[dict[str, Any]]:
    rows = []
    for f in out.fills:
        rows.append(_store_fill(ctx, d, f))
    if out.fills:
        ctx.audit("paper.fills", "paper_deployment", d.id, fills=[{"side": r["side"], "qty": r["qty"], "price": r["price"],
                                                                    "reason": r["reason"]} for r in rows])
    return rows


def _store_fill(ctx: Ctx, d: PaperDeployment, f: Fill) -> dict[str, Any]:
    o = PaperOrder(
        account_id=d.account_id, deployment_id=d.id, symbol=d.symbol, side=f.side, qty=f.qty, price=f.price,
        order_type=f.order_type, status="filled", reason=f.reason, position_id=f.position_id,
        charges=f.charges.total, charges_detail=f.charges.to_dict(), fill_ts=datetime.fromisoformat(f.ts),
    )
    ctx.db.add(o)
    ctx.db.flush()
    return _order_public(o)


# ---------------------------------------------------------------- accounts


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    a = PaperAccount(name=body.name.strip(), virtual_capital=body.virtual_capital, cash=body.virtual_capital)
    ctx.db.add(a)
    ctx.db.flush()
    ctx.audit("paper.account_create", "paper_account", a.id, virtual_capital=str(body.virtual_capital))
    ctx.db.commit()
    return _account_public(ctx, a)


@router.get("/accounts")
def list_accounts(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    rows = ctx.db.execute(select(PaperAccount).order_by(PaperAccount.created_at)).scalars()
    return [_account_public(ctx, a) for a in rows]


@router.post("/accounts/{account_id}/reset")
def reset_account(account_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    a = _account(ctx, account_id, lock=True)
    stopped = 0
    for d in ctx.db.execute(select(PaperDeployment).where(PaperDeployment.account_id == a.id)).scalars():
        if d.status == "running":
            d.status, d.stopped_at = "stopped", utcnow()
            stopped += 1
        d.state = RuntimeState(last_index=(d.state or {}).get("last_index", -1)).to_dict()  # drop positions
    a.cash, a.realized_pnl, a.total_charges, a.reset_at = a.virtual_capital, ZERO, ZERO, utcnow()
    ctx.audit("paper.account_reset", "paper_account", a.id, deployments_stopped=stopped)
    ctx.db.commit()
    return _account_public(ctx, a)


@router.get("/accounts/{account_id}/orders")
def account_orders(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)), limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    a = _account(ctx, account_id)
    stmt = select(PaperOrder).where(PaperOrder.account_id == a.id)
    if a.reset_at:
        stmt = stmt.where(PaperOrder.created_at >= a.reset_at)
    rows = ctx.db.execute(stmt.order_by(PaperOrder.fill_ts.desc(), PaperOrder.created_at.desc()).limit(limit)).scalars()
    return [_order_public(o) for o in rows]


@router.get("/accounts/{account_id}/positions")
def account_positions(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    a = _account(ctx, account_id)
    deps = ctx.db.execute(select(PaperDeployment).where(PaperDeployment.account_id == a.id)).scalars()
    return [p for d in deps if (p := _position(d))]


@router.get("/accounts/{account_id}/pnl")
def account_pnl(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    a = _account(ctx, account_id)
    mv, upl = _open_value(ctx, a.id)
    equity = a.cash + mv
    return {
        "account_id": str(a.id),
        "virtual_capital": float(a.virtual_capital),
        "cash": float(a.cash),
        "realized": float(a.realized_pnl),
        "unrealized": float(upl),
        "total": float(equity - a.virtual_capital),
        "equity": float(equity),
        "total_charges": float(a.total_charges),
        "realized_pnl": float(a.realized_pnl),
        "unrealized_pnl": float(upl),
        "simulated": True,
    }


# ---------------------------------------------------------------- deployments


@router.post("/deployments", status_code=201)
def deploy(body: DeploymentIn, ctx: Ctx = Depends(entitled("paper_deployments"))) -> dict[str, Any]:
    if not flags.enabled(ctx.db, "paper.new_deployments"):
        raise HTTPException(503, "Starting new paper deployments is paused for maintenance. Running ones continue.")
    a = _account(ctx, body.account_id)
    s = get_strategy(ctx, body.strategy_id)
    v = latest_version(ctx, s)
    symbol = normalize_symbol(body.symbol or v.dsl["instruments"][0])
    inst = get_instrument(symbol)
    if inst is None:
        raise HTTPException(422, f"Unknown instrument {symbol}")
    timeframe = body.timeframe or v.dsl["timeframe"]
    if timeframe not in TIMEFRAME_MINUTES:
        raise HTTPException(422, f"timeframe must be one of {', '.join(TIMEFRAME_MINUTES)}")
    r = validate_dsl(dict(v.dsl) | {"instruments": [symbol], "timeframe": timeframe})
    if r.strategy is None:
        raise HTTPException(422, "Strategy cannot run on this instrument/timeframe: " + "; ".join(str(e) for e in r.errors[:5]))
    dsl = r.strategy
    charges_model = default_charges_model(dsl, inst)
    if charges_model == "india_equity_delivery" and dsl.entry.side == "short":
        raise HTTPException(422, "Short equity strategies must be intraday (set a square-off).")

    now = now_ist()
    per_day = 1 if timeframe == "1d" else math.ceil(SESSION_MINUTES / TIMEFRAME_MINUTES[timeframe])
    lookback = 60 if timeframe == "1d" else get_settings().paper_lookback_days
    sim_day = _trading_days_back(now.date(), lookback)
    warm_days = math.ceil(required_warmup(dsl) / per_day) + 2
    data_start = _trading_days_back(sim_day, warm_days)
    sim_start = datetime.combine(sim_day, time(9, 15), tzinfo=IST)
    warm = generate_bars(symbol, timeframe, data_start, sim_day, until=sim_start)
    d = PaperDeployment(
        account_id=a.id, strategy_id=s.id, strategy_version_id=v.id, version_no=v.version_no, symbol=symbol,
        timeframe=timeframe, charges_model=charges_model, slippage_bps=body.slippage_bps, status="running",
        data_start=data_start, sim_start=sim_start, state=RuntimeState(last_index=len(warm) - 1).to_dict(),
        created_by=ctx.user_id,
    )
    ctx.db.add(d)
    ctx.db.flush()
    ctx.audit("paper.deploy", "paper_deployment", d.id, account_id=str(a.id), strategy_id=str(s.id),
              version=v.version_no, symbol=symbol, timeframe=timeframe, charges_model=charges_model)
    ctx.db.commit()
    return _dep_public(d)


@router.get("/deployments")
def list_deployments(ctx: Ctx = Depends(require(READ)), account_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    stmt = select(PaperDeployment).order_by(PaperDeployment.created_at.desc())
    if account_id:
        stmt = stmt.where(PaperDeployment.account_id == account_id)
    return [_dep_public(d) for d in ctx.db.execute(stmt).scalars()]


@router.post("/deployments/{deployment_id}/step")
def step(deployment_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE)), n: int = Query(1, ge=1, le=500)) -> dict[str, Any]:
    """Advance the simulated clock by ``n`` bars (default 1) that have already closed."""
    d = _deployment(ctx, deployment_id)
    if d.status != "running":
        raise HTTPException(409, f"Deployment is {d.status}")
    a = _account(ctx, d.account_id, lock=True)
    dsl = _dsl_for(ctx, d)
    bars = _window(d, now_ist())
    st = RuntimeState.from_dict(d.state)
    pf = Portfolio(cash=Decimal(a.cash), realized_pnl=Decimal(a.realized_pnl), total_charges=Decimal(a.total_charges))
    eng = PaperEngine(dsl, d.symbol, d.charges_model, Decimal(d.slippage_bps))
    if st.last_index + 1 >= len(bars):
        raise HTTPException(409, "Caught up with the market clock: no newer closed bar yet.")
    fills: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    notes: list[str] = []
    processed = []
    for _ in range(n):
        if st.last_index + 1 >= len(bars):
            break
        res = eng.step(bars, st, pf)
        fills += _record(ctx, d, res.outcome)
        trades += [t.to_dict() for t in res.outcome.trades]
        notes += res.outcome.notes
        processed.append(res)
    last = processed[-1]
    i = last.index
    d.state = st.to_dict()
    d.cursor_ts = bars.ts[i]
    d.last_price = last.last_price
    d.bars_processed += len(processed)
    a.cash, a.realized_pnl, a.total_charges = pf.cash, pf.realized_pnl, pf.total_charges
    ctx.db.commit()
    return {
        "deployment": _dep_public(d),
        "bars_advanced": len(processed),
        "bar": {"ts": bars.ts[i].isoformat(), "o": float(bars.open[i]), "h": float(bars.high[i]),
                "l": float(bars.low[i]), "c": float(bars.close[i]), "v": int(bars.volume[i]), "synthetic": True},
        "fills": fills,
        "trades": trades,
        "notes": notes,
        "equity": float(last.equity),
        "caught_up": st.last_index + 1 >= len(bars),
    }


@router.post("/deployments/{deployment_id}/stop")
def stop(deployment_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    d = _deployment(ctx, deployment_id)
    if d.status != "running":
        raise HTTPException(409, f"Deployment is already {d.status}")
    a = _account(ctx, d.account_id, lock=True)
    st = RuntimeState.from_dict(d.state)
    fills: list[dict[str, Any]] = []
    if st.position is not None and d.cursor_ts is not None:
        pf = Portfolio(cash=Decimal(a.cash), realized_pnl=Decimal(a.realized_pnl), total_charges=Decimal(a.total_charges))
        bars = _window(d, d.cursor_ts.astimezone(IST) + timedelta(minutes=TIMEFRAME_MINUTES[d.timeframe]))
        out = PaperEngine(_dsl_for(ctx, d), d.symbol, d.charges_model, Decimal(d.slippage_bps)).flatten(bars, st, pf)
        fills = _record(ctx, d, out)
        a.cash, a.realized_pnl, a.total_charges = pf.cash, pf.realized_pnl, pf.total_charges
    st.pending = None
    d.state = st.to_dict()
    d.status, d.stopped_at = "stopped", utcnow()
    ctx.audit("paper.stop", "paper_deployment", d.id, flattened=bool(fills))
    ctx.db.commit()
    return {"deployment": _dep_public(d), "fills": fills}
