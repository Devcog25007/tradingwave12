"""Backtest engine semantics: fills, protective orders, sessions, no look-ahead, determinism."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import numpy as np
import pytest

from helpers import base_dsl, make_bars
from wave_core.backtest import BacktestConfig, run_backtest
from wave_core.bars import Bars
from wave_core.dsl import Session, StrategyDSL
from wave_core.engine import SignalEvaluator
from wave_core.synthetic import generate_bars

FLAT = (100.0, 100.4, 99.6, 100.0)


def breakout_dsl(side: str = "long", level: float = 101.0, **risk: Any) -> StrategyDSL:
    op = "crosses_above" if side == "long" else "crosses_below"
    exit_op = "<" if side == "long" else ">"
    return StrategyDSL.model_validate(
        {
            "name": "breakout",
            "timeframe": "15m",
            "instruments": ["NSE:RELIANCE"],
            "entry": {"side": side, "conditions": [{"left": {"price": "close"}, "op": op, "right": {"value": level}}]},
            "exit": {"conditions": [{"left": {"price": "close"}, "op": exit_op, "right": {"value": 1.0 if side == 'long' else 1e9}}]},
            "risk": {"stop_loss_pct": None, "target_pct": None, "trailing_sl_pct": None, "partial_booking": [], **risk},
            "sizing": {"mode": "fixed_qty", "value": 10},
        }
    )


def run(dsl: StrategyDSL, bars: Bars, slippage: str = "0", model: str = "india_equity_delivery", capital: str = "100000"):
    return run_backtest(dsl, bars, BacktestConfig("NSE:RELIANCE", Decimal(capital), model, Decimal(slippage)))


def test_signal_on_close_fills_at_next_open_with_slippage() -> None:
    rows = [FLAT] * 3 + [(100.0, 102.5, 99.9, 102.0), (103.0, 103.5, 102.5, 103.0), (103.0, 103.2, 102.8, 103.0)]
    bars = make_bars(rows)
    res = run(breakout_dsl(), bars, slippage="10")
    t = res.trades[0]
    assert t["entry_ts"] == bars.ts[4].isoformat(), "must fill on the bar after the signal bar"
    assert t["entry"] == pytest.approx(103.15)  # 103 * 1.001 = 103.103 -> tick 0.05 rounded up
    assert t["reason"] == "end_of_data"
    assert t["exit"] == pytest.approx(102.85)  # 103 * 0.999 = 102.897 -> rounded down


def _entry_then(bar5: tuple[float, float, float, float], *more: tuple[float, float, float, float], **risk: Any):
    rows = [FLAT] * 3 + [(100.0, 101.6, 99.9, 101.5), (100.0, 100.2, 99.9, 100.0), bar5, *more]
    bars = make_bars(rows)
    return bars, run(breakout_dsl(**risk), bars)


def test_stop_assumed_before_target_when_both_in_range() -> None:
    bars, res = _entry_then((100.0, 103.0, 98.5, 101.0), stop_loss_pct=1.0, target_pct=2.0)
    t = res.trades[0]
    assert (t["entry"], t["exit"], t["reason"]) == (100.0, 99.0, "stop_loss")


def test_gap_through_stop_fills_at_open() -> None:
    _, res = _entry_then((97.0, 97.5, 96.5, 97.0), stop_loss_pct=1.0)
    t = res.trades[0]
    assert (t["exit"], t["reason"]) == (97.0, "stop_loss")


def test_target_fills_at_level_and_gap_fills_at_open() -> None:
    _, res = _entry_then((100.0, 102.5, 99.5, 102.2), stop_loss_pct=1.0, target_pct=2.0)
    assert (res.trades[0]["exit"], res.trades[0]["reason"]) == (102.0, "target")
    _, res = _entry_then((104.0, 104.5, 103.5, 104.0), target_pct=2.0)
    assert res.trades[0]["exit"] == 104.0


def test_partial_booking_then_target() -> None:
    _, res = _entry_then(
        (100.0, 101.2, 99.8, 101.0), (101.0, 102.3, 100.8, 102.0),
        target_pct=2.0, partial_booking=[{"at_pct": 1.0, "qty_pct": 50}],
    )
    legs = [(t["qty"], t["exit"], t["reason"]) for t in res.trades]
    assert legs == [(5, 101.0, "partial_1pct"), (5, 102.0, "target")]
    assert len({t["position_id"] for t in res.trades}) == 1
    assert res.metrics["trades"] == 1  # one round trip


def test_trailing_stop_ratchets_after_the_bar() -> None:
    _, res = _entry_then((100.0, 105.0, 99.8, 104.5), (104.5, 104.8, 103.5, 103.8), trailing_sl_pct=1.0)
    t = res.trades[0]
    # best price 105 from bar 5 -> trail 103.95; hit on bar 6 (low 103.5)
    assert (t["exit"], t["reason"]) == (103.95, "trailing_stop")
    assert t["exit_ts"] == make_bars([FLAT] * 7).ts[6].isoformat()


def test_intraday_square_off_and_entry_window() -> None:
    rows = [FLAT] * 3 + [(100.0, 101.6, 99.9, 101.5)] + [FLAT] * 22
    bars = make_bars(rows)
    d = breakout_dsl().model_copy(deep=True)
    d.session = Session(start="09:20", end="15:10", square_off="15:15")
    res = run(d, bars, model="india_equity_intraday")
    t = res.trades[0]
    assert t["reason"] == "square_off"
    sq = [i for i, ts in enumerate(bars.close_ts) if ts.hour == 15 and ts.minute == 15][0]
    assert t["exit_ts"] == bars.close_ts[sq].isoformat()

    d.session.start = "10:30"  # type: ignore[union-attr]  # signal bar closes 10:15 -> outside window
    assert run(d, bars, model="india_equity_intraday").trades == []


def test_short_side_profits_when_price_falls() -> None:
    rows = [FLAT] * 3 + [(100.0, 100.1, 98.5, 98.8), (98.0, 98.2, 97.0, 97.2), (96.0, 96.2, 95.5, 95.6)]
    bars = make_bars(rows)
    d = breakout_dsl(side="short", level=99.0)
    d.session = Session(start="09:15", end="15:10", square_off="15:15")
    res = run(d, bars, model="india_equity_intraday")
    t = res.trades[0]
    assert t["side"] == "short" and t["entry"] == 98.0 and t["exit"] == 95.6
    assert t["gross_pnl"] == pytest.approx(24.0)


def test_equity_reconciles_with_trades_and_charges(bars_15m: Bars) -> None:
    res = run(StrategyDSL.model_validate(base_dsl()), bars_15m, slippage="5", model="india_equity_intraday", capital="1000000")
    assert res.metrics["trades"] > 5
    total = sum(Decimal(str(t["pnl"])) for t in res.trades)
    assert Decimal(str(res.metrics["net_pnl"])) == total
    leg_charges = sum(Decimal(str(t["charges"])) for t in res.trades)
    assert Decimal(str(res.metrics["total_charges"])) == leg_charges
    assert res.metrics["max_drawdown"] <= 0
    assert 0 <= res.metrics["win_rate"] <= 1
    assert res.charges_versions == ["IN-2024.10"]


def test_no_lookahead_future_bars_cannot_change_past_decisions(bars_15m: Bars) -> None:
    """Replace everything after bar k with garbage: every decision up to k must be identical."""
    dsl = StrategyDSL.model_validate(base_dsl())
    k = len(bars_15m) // 2
    rng = np.random.default_rng(99)
    noise = rng.uniform(0.5, 1.5, len(bars_15m) - k - 1)

    def perturb(a: np.ndarray) -> np.ndarray:
        b = a.copy()
        b[k + 1 :] = a[k + 1 :] * noise
        return b

    o, c = perturb(bars_15m.open), perturb(bars_15m.close)
    h = np.maximum(perturb(bars_15m.high), np.maximum(o, c))
    lo = np.minimum(perturb(bars_15m.low), np.minimum(o, c))
    other = Bars(bars_15m.ts, bars_15m.close_ts, o, h, lo, c, bars_15m.volume, bars_15m.day_id, bars_15m.timeframe, True)

    s1, s2 = SignalEvaluator(dsl, bars_15m), SignalEvaluator(dsl, other)
    assert np.array_equal(s1.entry[: k + 1], s2.entry[: k + 1])
    assert np.array_equal(s1.exit[: k + 1], s2.exit[: k + 1])

    cutoff = bars_15m.close_ts[k]
    r1 = run(dsl, bars_15m, model="india_equity_intraday", capital="1000000")
    r2 = run(dsl, other, model="india_equity_intraday", capital="1000000")
    f1 = [f for f in r1.fills if datetime.fromisoformat(f["ts"]) <= cutoff]
    f2 = [f for f in r2.fills if datetime.fromisoformat(f["ts"]) <= cutoff]
    assert f1 and f1 == f2


def test_entry_never_fills_at_signal_bar_price(bars_15m: Bars) -> None:
    res = run(StrategyDSL.model_validate(base_dsl()), bars_15m, model="india_equity_intraday", capital="1000000")
    idx = {t.isoformat(): i for i, t in enumerate(bars_15m.ts)}
    for f in res.fills:
        if f["reason"] == "entry_signal":
            i = idx[f["ts"]]
            assert f["price"] == pytest.approx(float(bars_15m.open[i]))  # zero slippage -> the open of the fill bar


def test_determinism_result_hash(bars_15m: Bars) -> None:
    dsl = StrategyDSL.model_validate(base_dsl())
    hashes = {run(dsl, bars_15m, "5", "india_equity_intraday", "500000").result_hash for _ in range(3)}
    assert len(hashes) == 1
    other = run(dsl, bars_15m, "6", "india_equity_intraday", "500000").result_hash
    assert other not in hashes


def test_sizing_modes() -> None:
    rows = [FLAT] * 3 + [(100.0, 101.6, 99.9, 101.5), (100.0, 100.2, 99.9, 100.0)]
    bars = make_bars(rows)
    d = breakout_dsl(stop_loss_pct=2.0)
    for mode, value, expected in (("pct_capital", 10, 100), ("fixed_amount", 5000, 50), ("risk_pct", 1, 500), ("fixed_qty", 7, 7)):
        d.sizing.mode, d.sizing.value = mode, value  # type: ignore[assignment]
        res = run(d, bars, capital="100000")
        assert res.trades[0]["qty"] == expected, mode
    d.sizing.mode, d.sizing.value = "fixed_qty", 5000  # type: ignore[assignment]
    res = run(d, bars, capital="100000")
    assert res.trades[0]["qty"] == 995  # capped: no leverage (100000 / (100 * 1.005))


def test_futures_lot_sizing_and_charges_guard() -> None:
    bars = generate_bars("NFO:NIFTY-FUT", "1d", datetime(2025, 1, 1).date(), datetime(2025, 6, 30).date())
    dsl = StrategyDSL.model_validate(
        base_dsl(instruments=["NFO:NIFTY-FUT"], timeframe="1d", session=None, sizing={"mode": "lots", "value": 2})
    )
    res = run_backtest(dsl, bars, BacktestConfig("NFO:NIFTY-FUT", Decimal("10000000"), "india_fno_futures"))
    assert all(t["qty"] % 65 == 0 for t in res.trades)
    with pytest.raises(ValueError, match="futures"):
        run_backtest(dsl, bars, BacktestConfig("NFO:NIFTY-FUT", Decimal("10000000"), "india_equity_intraday"))
