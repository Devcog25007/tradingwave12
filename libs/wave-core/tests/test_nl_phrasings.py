"""NL parser phrasings used by WaveAI starters: risk clauses joined with "with", reversed "1% stop loss", decimal
percentages after a comma, and a subject-less exit ("exit above 55") that reuses the entry indicator."""

from __future__ import annotations

import pytest

from wave_core.nl_parser import draft_strategy


def test_with_clause_stop_loss_is_not_part_of_the_entry_rule() -> None:
    r = draft_strategy("Buy NIFTY futures on 15m when EMA 20 crosses above EMA 50 with 1% stop loss")
    assert r.valid, r.needs_input
    assert r.dsl["instruments"] == ["NFO:NIFTY-FUT"]
    assert r.dsl["risk"]["stop_loss_pct"] == 1.0
    assert len(r.dsl["entry"]["conditions"]) == 1


@pytest.mark.parametrize(("prompt", "key", "value"), [
    ("buy RELIANCE 15m when rsi 14 crosses above 30 with a 2% target", "target_pct", 2.0),
    ("buy TCS daily when close above 200 sma, 1.5% trailing stop", "trailing_sl_pct", 1.5),
    ("buy INFY daily when close above 50 ema, 3% stop loss", "stop_loss_pct", 3.0),
])
def test_reversed_and_decimal_percentages(prompt: str, key: str, value: float) -> None:
    r = draft_strategy(prompt)
    assert r.valid, r.needs_input
    assert r.dsl["risk"][key] == value


def test_subjectless_exit_reuses_entry_indicator() -> None:
    r = draft_strategy("Mean reversion on HDFCBANK daily: buy when RSI 14 below 30, exit above 55, stop loss 2%")
    assert r.valid, r.needs_input
    (exit_cond,) = r.dsl["exit"]["conditions"]
    assert exit_cond["left"]["ind"] == "rsi" and exit_cond["op"] == ">" and exit_cond["right"] == {"value": 55.0}
    assert any("entry indicator" in a for a in r.assumptions)


def test_close_price_is_not_mistaken_for_an_exit_verb() -> None:
    r = draft_strategy("buy TCS daily when close above 200 sma, 1.5% trailing stop")
    assert r.dsl["entry"]["conditions"][0]["left"] == {"price": "close"}
