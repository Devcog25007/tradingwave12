"""Performance metrics computed from the equity series and the trade ledger.

Conventions (returned to API clients):
* Ratios are fractions: cagr 0.12 == 12%, win_rate 0.55 == 55%.
* max_drawdown is <= 0 (e.g. -0.18 == an 18% peak-to-trough fall).
* Sharpe/Sortino use daily returns (last equity of each IST trading day),
  risk-free rate 0, annualised with sqrt(252).
* Trade statistics are per round trip (a position, including partial exits).
* profit_factor is null when there are no losing trades (undefined).
"""

from __future__ import annotations

import math
from collections import OrderedDict
from datetime import datetime
from decimal import Decimal
from typing import Any

import numpy as np

from .engine import TradeRecord
from .money import ZERO

TRADING_DAYS = 252


def drawdown_series(equity: np.ndarray, initial: float) -> np.ndarray:
    peak = np.maximum.accumulate(np.concatenate([[initial], equity]))[1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(peak > 0, equity / peak - 1.0, 0.0)


def daily_returns(equity: np.ndarray, day_id: np.ndarray, initial: float) -> np.ndarray:
    if len(equity) == 0:
        return np.array([])
    last_idx = np.flatnonzero(np.diff(day_id, append=day_id[-1] + 1) != 0)
    eod = np.concatenate([[initial], equity[last_idx]])
    return eod[1:] / eod[:-1] - 1.0


def compute_metrics(
    initial: Decimal,
    final: Decimal,
    equity: np.ndarray,
    day_id: np.ndarray,
    first_ts: datetime | None,
    last_ts: datetime | None,
    trades: list[TradeRecord],
    total_charges: Decimal,
) -> dict[str, Any]:
    init_f = float(initial)
    net = final - initial
    dd = drawdown_series(equity, init_f) if len(equity) else np.array([0.0])
    r = daily_returns(equity, day_id, init_f)

    cagr: float | None = None
    if first_ts and last_ts and final > 0:
        years = (last_ts - first_ts).total_seconds() / (365.25 * 86400)
        if years > 0:
            cagr = (float(final) / init_f) ** (1.0 / years) - 1.0

    sharpe = sortino = None
    if len(r) >= 2:
        sd = float(np.std(r, ddof=1))
        mean = float(np.mean(r))
        sharpe = mean / sd * math.sqrt(TRADING_DAYS) if sd > 0 else 0.0
        downside = float(np.sqrt(np.mean(np.minimum(r, 0.0) ** 2)))
        sortino = mean / downside * math.sqrt(TRADING_DAYS) if downside > 0 else None

    rt: OrderedDict[int, Decimal] = OrderedDict()
    for t in trades:
        rt[t.position_id] = rt.get(t.position_id, ZERO) + t.pnl
    pnls = list(rt.values())
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gp, gl = sum(wins, ZERO), -sum(losses, ZERO)

    def r6(x: float | None) -> float | None:
        return None if x is None or not math.isfinite(x) else round(x, 6)

    return {
        "net_pnl": float(net),
        "net_pnl_pct": r6(float(net) / init_f),
        "final_equity": float(final),
        "cagr": r6(cagr),
        "max_drawdown": r6(float(dd.min())),
        "sharpe": r6(sharpe),
        "sortino": r6(sortino),
        "win_rate": r6(len(wins) / len(pnls)) if pnls else 0.0,
        "profit_factor": r6(float(gp / gl)) if gl > 0 else None,
        "expectancy": float((sum(pnls, ZERO) / len(pnls)).quantize(Decimal("0.01"))) if pnls else 0.0,
        "avg_win": float((gp / len(wins)).quantize(Decimal("0.01"))) if wins else 0.0,
        "avg_loss": float((-gl / len(losses)).quantize(Decimal("0.01"))) if losses else 0.0,
        "trades": len(pnls),
        "total_charges": float(total_charges),
    }
