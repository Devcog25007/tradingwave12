"""Paper engine: parity with the backtest, persistence round-trip, and broker isolation."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from decimal import Decimal

import pytest

from helpers import base_dsl
from wave_core.backtest import BacktestConfig, run_backtest
from wave_core.bars import Bars
from wave_core.dsl import StrategyDSL
from wave_core.engine import Portfolio, RuntimeState
from wave_core.paper import PaperEngine


def _step_all(bars: Bars, dsl: StrategyDSL, capital: Decimal) -> tuple[list[dict], Portfolio, RuntimeState]:
    eng = PaperEngine(dsl, "NSE:RELIANCE", "india_equity_intraday", Decimal("5"))
    st, pf = RuntimeState(), Portfolio(cash=capital)
    trades = []
    for _ in range(len(bars)):
        step = eng.step(bars, st, pf)
        trades += [t.to_dict() for t in step.outcome.trades]
        # persist and reload state between steps exactly like the API does
        st = RuntimeState.from_dict(json.loads(json.dumps(st.to_dict())))
        pf = Portfolio(Decimal(str(pf.cash)), Decimal(str(pf.realized_pnl)), Decimal(str(pf.total_charges)))
    return trades, pf, st


def test_paper_matches_backtest_bar_for_bar(bars_15m: Bars) -> None:
    bars = bars_15m.head(600)
    dsl = StrategyDSL.model_validate(base_dsl())
    capital = Decimal("1000000")
    bt = run_backtest(dsl, bars, BacktestConfig("NSE:RELIANCE", capital, "india_equity_intraday", Decimal("5")))
    paper_trades, pf, st = _step_all(bars, dsl, capital)
    expected = [t for t in bt.trades if t["reason"] != "end_of_data"]
    assert len(expected) > 5
    assert paper_trades == expected
    if st.position is None:
        assert float(pf.cash) == pytest.approx(bt.metrics["final_equity"])


def test_paper_runs_with_network_disabled(monkeypatch: pytest.MonkeyPatch, bars_15m: Bars) -> None:
    def no_network(*a: object, **k: object) -> None:
        raise AssertionError("paper engine attempted network access")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    _step_all(bars_15m.head(120), StrategyDSL.model_validate(base_dsl()), Decimal("1000000"))


def test_paper_module_cannot_reach_brokers() -> None:
    code = (
        "import sys, wave_core.paper\n"
        "bad=[m for m in sys.modules if m.startswith('wave_core.brokers') or m.split('.')[0] in "
        "('requests','httpx','urllib3','aiohttp','websockets')]\n"
        "print(','.join(bad)); sys.exit(1 if bad else 0)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, f"paper imports broker/network modules: {r.stdout}{r.stderr}"
    import inspect

    import wave_core.paper as paper

    sig = inspect.signature(paper.PaperEngine.__init__)
    assert not any("broker" in p or "adapter" in p for p in sig.parameters)


def test_step_beyond_available_bars(bars_15m: Bars) -> None:
    bars = bars_15m.head(3)
    eng = PaperEngine(StrategyDSL.model_validate(base_dsl()), "NSE:RELIANCE", "india_equity_intraday")
    st, pf = RuntimeState(), Portfolio(cash=Decimal("100000"))
    for _ in range(3):
        eng.step(bars, st, pf)
    with pytest.raises(IndexError):
        eng.step(bars, st, pf)
