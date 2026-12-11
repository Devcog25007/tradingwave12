"""backtest-orchestrator (Phase-1 stub): runs jobs synchronously in-process.

The interface (``submit`` returns a run row with a status) matches the future
queue-based orchestrator: Phase 4 replaces ``_execute`` with "enqueue to
Redpanda, a worker runs wave-core, the row is updated on completion".
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session
from wave_core import ENGINE_VERSION
from wave_core.backtest import BacktestConfig, run_backtest
from wave_core.dsl import StrategyDSL, canonical_json
from wave_core.synthetic import generate_bars

from ...core.db import utcnow
from .models import BacktestRun

log = logging.getLogger("tw_api.backtest")
DISCLAIMER = (
    "Hypothetical, simulated results on synthetic data. They are not real trades, include modelled "
    "charges and slippage only, and do not indicate future returns."
)


def config_hash(params: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(params).encode()).hexdigest()


def submit(db: Session, run: BacktestRun, dsl: StrategyDSL) -> BacktestRun:
    run.status = "running"
    db.flush()
    try:
        _execute(run, dsl)
        run.status = "completed"
    except (ValueError, ArithmeticError) as exc:  # user-correctable problems (range, sizing, model mismatch)
        run.status, run.error = "failed", str(exc)
    except Exception as exc:  # noqa: BLE001 - record and surface, never 500 the whole request
        log.exception("backtest %s crashed", run.id)
        run.status, run.error = "failed", f"internal error: {type(exc).__name__}"
    run.finished_at = utcnow()
    return run


def _execute(run: BacktestRun, dsl: StrategyDSL) -> None:
    bars = generate_bars(run.symbol, run.timeframe, run.start_date, run.end_date)
    if len(bars) == 0:
        raise ValueError("no bars in the requested range")
    res = run_backtest(
        dsl, bars, BacktestConfig(run.symbol, Decimal(run.capital), run.charges_model, Decimal(run.slippage_bps))
    )
    run.metrics = res.metrics
    run.result_hash = res.result_hash
    run.data_source = "synthetic" if bars.synthetic else "vendor"
    run.result = {
        "equity_curve": res.equity_curve,
        "drawdown": res.drawdown,
        "trades": res.trades,
        "fills": res.fills,
        "charges_versions": res.charges_versions,
        "notes": res.notes,
        "config": res.config,
        "data": res.data,
    }


def engine_version() -> str:
    return ENGINE_VERSION


def validate_range(start: date, end: date, today: date) -> None:
    if start > end:
        raise ValueError("start must be on or before end")
    if end > today:
        raise ValueError("end cannot be in the future")
