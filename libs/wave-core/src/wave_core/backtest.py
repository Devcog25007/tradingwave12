"""Backtest runner: historical clock + the shared StrategyEngine.

``run_backtest`` is a pure function of (DSL, bars, config). The result carries
``result_hash`` = SHA-256 of the canonical JSON of everything returned, so a
re-run with the same inputs must reproduce the same hash (NFR-DET-01).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import numpy as np

from . import ENGINE_VERSION, INDICATOR_LIB_VERSION
from .bars import Bars
from .charges import schedule_for
from .dsl import StrategyDSL, canonical_json, content_hash
from .engine import EngineConfig, Portfolio, RuntimeState, StrategyEngine, TradeRecord
from .instruments import get_instrument
from .metrics import compute_metrics, drawdown_series
from .money import D

MAX_CURVE_POINTS = 2000


@dataclass(frozen=True)
class BacktestConfig:
    symbol: str
    capital: Decimal
    charges_model: str
    slippage_bps: Decimal = Decimal("0")


@dataclass
class BacktestResult:
    metrics: dict[str, Any]
    equity_curve: list[dict[str, Any]]
    drawdown: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    fills: list[dict[str, Any]]
    charges_versions: list[str]
    notes: list[str]
    config: dict[str, Any]
    result_hash: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metrics": self.metrics,
            "equity_curve": self.equity_curve,
            "drawdown": self.drawdown,
            "trades": self.trades,
            "fills": self.fills,
            "charges_versions": self.charges_versions,
            "notes": self.notes,
            "config": self.config,
            "data": self.data,
            "result_hash": self.result_hash,
        }


def hash_result(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()


def engine_config_for(symbol: str, charges_model: str, slippage_bps: Decimal) -> EngineConfig:
    inst = get_instrument(symbol)
    if inst is None:
        raise ValueError(f"unknown instrument {symbol}")
    if charges_model == "india_fno_futures" and inst.kind != "future":
        raise ValueError("india_fno_futures charges apply to futures instruments only")
    if charges_model != "india_fno_futures" and inst.kind == "future":
        raise ValueError("futures instruments need charges_model india_fno_futures")
    return EngineConfig(
        symbol=inst.symbol,
        exchange=inst.exchange,
        lot_size=inst.lot_size,
        tick_size=D(inst.tick_size),
        charges_model=charges_model,
        slippage_bps=D(slippage_bps),
    )


def _sample(n: int) -> list[int]:
    if n <= MAX_CURVE_POINTS:
        return list(range(n))
    idx = np.linspace(0, n - 1, MAX_CURVE_POINTS).round().astype(int)
    return sorted(set(idx.tolist()))


def run_backtest(dsl: StrategyDSL, bars: Bars, cfg: BacktestConfig) -> BacktestResult:
    if cfg.capital <= 0:
        raise ValueError("capital must be positive")
    if cfg.charges_model == "india_equity_delivery" and dsl.entry.side == "short":
        raise ValueError("short selling is not possible with delivery charges (no short delivery in India)")
    ecfg = engine_config_for(cfg.symbol, cfg.charges_model, cfg.slippage_bps)
    engine = StrategyEngine(dsl, bars, ecfg)
    st = RuntimeState()
    pf = Portfolio(cash=D(cfg.capital))
    trades: list[TradeRecord] = []
    fills = []
    notes: list[str] = []
    n = len(bars)
    equity = np.zeros(n)
    for i in range(n):
        out = engine.process_bar(i, st, pf)
        if i == n - 1 and st.position is not None:
            tail = engine.close_out(i, st, pf, "end_of_data")
            out.fills += tail.fills
            out.trades += tail.trades
        trades += out.trades
        fills += out.fills
        notes += out.notes
        equity[i] = float(engine.mark_to_market(i, st, pf))
    if n and st.pending is not None:
        notes.append(f"signal at {st.pending.signal_ts} not executed: no further bars in range")

    final = engine.mark_to_market(n - 1, st, pf) if n else D(cfg.capital)
    metrics = compute_metrics(
        D(cfg.capital), final, equity, bars.day_id,
        bars.ts[0] if n else None, bars.close_ts[-1] if n else None, trades, pf.total_charges,
    )
    dd = drawdown_series(equity, float(cfg.capital)) if n else np.array([])
    idx = _sample(n)
    curve = [{"ts": bars.close_ts[i].isoformat(), "equity": round(float(equity[i]), 2)} for i in idx]
    ddc = [{"ts": bars.close_ts[i].isoformat(), "dd": round(float(dd[i]), 6)} for i in idx]
    versions = sorted({f.charges.version for f in fills})
    if n and schedule_for(bars.ts[0].date())[1]:
        notes.append("bars before 2024-10-01 are charged with the oldest modelled schedule (IN-2024.10)")
    config = {
        "engine_version": ENGINE_VERSION,
        "indicator_lib_version": INDICATOR_LIB_VERSION,
        "symbol": ecfg.symbol,
        "timeframe": bars.timeframe,
        "capital": str(cfg.capital),
        "slippage_bps": str(cfg.slippage_bps),
        "charges_model": cfg.charges_model,
        "strategy_hash": content_hash(dsl),
        "fill_model": "signal_on_close/fill_next_open+slippage_bps; stops pessimistic",
    }
    data = {
        "source": bars.meta.get("source", "external"),
        "synthetic": bars.synthetic,
        "generator": bars.meta.get("generator"),
        "bars": n,
        "first_ts": bars.ts[0].isoformat() if n else None,
        "last_ts": bars.ts[-1].isoformat() if n else None,
    }
    result = BacktestResult(
        metrics=metrics,
        equity_curve=curve,
        drawdown=ddc,
        trades=[t.to_dict() for t in trades],
        fills=[
            {
                "ts": f.ts, "side": f.side, "qty": f.qty, "price": float(f.price), "order_type": f.order_type,
                "reason": f.reason, "position_id": f.position_id, "charges": f.charges.to_dict(),
            }
            for f in fills
        ],
        charges_versions=versions,
        notes=notes,
        config=config,
        data=data,
    )
    payload = result.to_dict()
    payload.pop("result_hash")
    result.result_hash = hash_result(payload)
    return result
