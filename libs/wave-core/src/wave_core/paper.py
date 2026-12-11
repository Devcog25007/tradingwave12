"""Paper-trading engine.

Reuses the exact ``StrategyEngine`` (fill model, slippage, charge models) used
by backtests; only the clock differs: the paper clock advances one bar at a
time and state is persisted between steps.

Isolation guarantee: this module has no route to a broker. It does not import
``wave_core.brokers`` (or any network client), it accepts no adapter object,
and every fill is produced by the simulator. ``tests/test_paper.py`` asserts
both the import graph and that stepping works with all sockets disabled.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .backtest import engine_config_for
from .bars import Bars
from .dsl import StrategyDSL
from .engine import BarOutcome, Portfolio, RuntimeState, StrategyEngine
from .instruments import Instrument


def default_charges_model(dsl: StrategyDSL, inst: Instrument) -> str:
    if inst.kind == "future":
        return "india_fno_futures"
    if dsl.session and dsl.session.square_off:
        return "india_equity_intraday"
    return "india_equity_delivery"


@dataclass
class PaperStep:
    index: int
    bar_ts: str
    outcome: BarOutcome
    equity: Decimal
    last_price: Decimal


class PaperEngine:
    def __init__(self, dsl: StrategyDSL, symbol: str, charges_model: str, slippage_bps: Decimal = Decimal("0")) -> None:
        self.dsl = dsl
        self.cfg = engine_config_for(symbol, charges_model, slippage_bps)

    def _engine(self, bars: Bars) -> StrategyEngine:
        # Indicators are causal, so recomputing on the window [start..i] gives
        # exactly the values a streaming runtime would have had at bar i.
        return StrategyEngine(self.dsl, bars, self.cfg)

    def step(self, bars: Bars, state: RuntimeState, pf: Portfolio) -> PaperStep:
        """Process the next unprocessed bar (``state.last_index + 1``) of ``bars``."""
        i = state.last_index + 1
        if i >= len(bars):
            raise IndexError("no new bar available yet")
        eng = self._engine(bars.head(i + 1))
        out = eng.process_bar(i, state, pf)
        return PaperStep(i, bars.ts[i].isoformat(), out, eng.mark_to_market(i, state, pf), eng._px(i, "close"))

    def flatten(self, bars: Bars, state: RuntimeState, pf: Portfolio) -> BarOutcome:
        """Close any open position at the last processed bar's close (deployment stop)."""
        i = state.last_index
        if i < 0:
            state.pending = None
            return BarOutcome()
        eng = self._engine(bars.head(i + 1))
        return eng.close_out(i, state, pf, "deployment_stopped")
