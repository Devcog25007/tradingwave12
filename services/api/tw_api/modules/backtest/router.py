"""Backtest API (orchestrator front-end)."""

from __future__ import annotations

import math
import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from wave_core.bars import TIMEFRAME_MINUTES
from wave_core.dsl import StrategyDSL
from wave_core.instruments import get_instrument, normalize_symbol
from wave_core.paper import default_charges_model
from wave_core.synthetic import SESSION_MINUTES, trading_days
from wave_core.validator import validate_dsl

from ...core.config import get_settings
from ...core.deps import READ, Ctx, require
from ..billing.entitlements import entitled
from ..market_data.router import now_ist
from ..strategy.router import get_strategy, latest_version
from . import orchestrator
from .models import BacktestRun

router = APIRouter(prefix="/backtests", tags=["backtest"])
ChargesModel = Literal["india_equity_intraday", "india_equity_delivery", "india_fno_futures"]


class BacktestIn(BaseModel):
    strategy_id: uuid.UUID
    symbol: str | None = None
    timeframe: str | None = None
    start: date
    end: date
    capital: Decimal = Field(Decimal("1000000"), gt=0, le=Decimal("10000000000"))
    slippage_bps: Decimal = Field(Decimal("0"), ge=0, le=500)
    charges_model: ChargesModel | None = None


def _summary(r: BacktestRun) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "status": r.status,
        "strategy_id": str(r.strategy_id),
        "strategy_version": r.version_no,
        "symbol": r.symbol,
        "timeframe": r.timeframe,
        "start": r.start_date.isoformat(),
        "end": r.end_date.isoformat(),
        "capital": float(r.capital),
        "slippage_bps": float(r.slippage_bps),
        "charges_model": r.charges_model,
        "metrics": r.metrics,
        "result_hash": r.result_hash,
        "engine_version": r.engine_version,
        "synthetic": r.data_source == "synthetic",
        "data_source": r.data_source,
        "error": r.error,
        "created_at": r.created_at.isoformat(),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    }


def _full(r: BacktestRun) -> dict[str, Any]:
    res = r.result or {}
    return _summary(r) | {
        "equity_curve": res.get("equity_curve", []),
        "drawdown": res.get("drawdown", []),
        "trades": res.get("trades", []),
        "charges_versions": res.get("charges_versions", []),
        "notes": res.get("notes", []),
        "config": res.get("config"),
        "data": res.get("data"),
        "disclaimer": orchestrator.DISCLAIMER,
    }


@router.post("", status_code=201)
def create_backtest(body: BacktestIn, ctx: Ctx = Depends(entitled("backtests_per_day"))) -> dict[str, Any]:
    s = get_strategy(ctx, body.strategy_id)
    v = latest_version(ctx, s)
    dsl_dict = dict(v.dsl)
    symbol = normalize_symbol(body.symbol or dsl_dict["instruments"][0])
    inst = get_instrument(symbol)
    if inst is None:
        raise HTTPException(422, f"Unknown instrument {symbol}")
    timeframe = body.timeframe or dsl_dict["timeframe"]
    if timeframe not in TIMEFRAME_MINUTES:
        raise HTTPException(422, f"timeframe must be one of {', '.join(TIMEFRAME_MINUTES)}")
    # Re-validate the stored strategy for this run's instrument/timeframe (segment rules may differ).
    run_dsl = dsl_dict | {"instruments": [symbol], "timeframe": timeframe}
    check = validate_dsl(run_dsl)
    if not check.valid or check.strategy is None:
        raise HTTPException(422, "Strategy cannot run on this instrument/timeframe: " + "; ".join(str(e) for e in check.errors[:5]))
    dsl: StrategyDSL = check.strategy
    today = now_ist().date()
    try:
        orchestrator.validate_range(body.start, body.end, today)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    per_day = 1 if timeframe == "1d" else math.ceil(SESSION_MINUTES / TIMEFRAME_MINUTES[timeframe])
    n_bars = len(trading_days(body.start, body.end)) * per_day
    if n_bars > get_settings().max_backtest_bars:
        raise HTTPException(422, f"~{n_bars} bars requested; the limit is {get_settings().max_backtest_bars}.")
    charges_model = body.charges_model or default_charges_model(dsl, inst)
    params = {
        "strategy_version_id": str(v.id), "content_hash": v.content_hash, "symbol": symbol, "timeframe": timeframe,
        "start": body.start.isoformat(), "end": body.end.isoformat(), "capital": str(body.capital),
        "slippage_bps": str(body.slippage_bps), "charges_model": charges_model, "engine": orchestrator.engine_version(),
    }
    run = BacktestRun(
        strategy_id=s.id, strategy_version_id=v.id, version_no=v.version_no, symbol=symbol, timeframe=timeframe,
        start_date=body.start, end_date=body.end, capital=body.capital, slippage_bps=body.slippage_bps,
        charges_model=charges_model, status="queued", engine_version=orchestrator.engine_version(),
        config_hash=orchestrator.config_hash(params), created_by=ctx.user_id,
    )
    ctx.db.add(run)
    ctx.db.flush()
    orchestrator.submit(ctx.db, run, dsl)
    ctx.audit("backtest.run", "backtest", run.id, strategy_id=str(s.id), version=v.version_no, status=run.status,
              result_hash=run.result_hash, config_hash=run.config_hash)
    ctx.db.commit()
    return {"id": str(run.id), "status": run.status, "result_hash": run.result_hash, "error": run.error}


@router.get("")
def list_backtests(ctx: Ctx = Depends(require(READ)), strategy_id: uuid.UUID | None = None, limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(max(1, min(limit, 200)))
    if strategy_id:
        stmt = stmt.where(BacktestRun.strategy_id == strategy_id)
    return [_summary(r) for r in ctx.db.execute(stmt).scalars()]


@router.get("/{backtest_id}")
def get_backtest(backtest_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    r = ctx.db.execute(select(BacktestRun).where(BacktestRun.id == backtest_id)).scalar_one_or_none()
    if r is None:
        raise HTTPException(404, "Backtest not found")
    return _full(r)
