from __future__ import annotations

import copy
from typing import Any

import pytest

from helpers import base_dsl
from wave_core.dsl import content_hash
from wave_core.validator import validate_dsl


def codes(d: dict[str, Any]) -> set[str]:
    return {e.code for e in validate_dsl(d).errors}


def test_contract_example_is_valid_with_preview(ema_dsl: dict[str, Any]) -> None:
    r = validate_dsl(ema_dsl)
    assert r.valid, r.errors
    assert "EMA(9) crosses above EMA(21)" in r.preview
    assert "stop loss 1% below entry" in r.preview
    assert "next bar's open" in r.preview
    out = r.to_dict()
    assert out["valid"] is True and out["errors"] == [] and isinstance(out["preview"], str)


def test_lookahead_negative_shift_rejected(ema_dsl: dict[str, Any]) -> None:
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["right"]["shift"] = -1
    assert "LOOKAHEAD" in codes(d)
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["left"] = {"price": "close", "shift": -2}
    assert "LOOKAHEAD" in codes(d)


def test_unknown_indicator_and_bad_params(ema_dsl: dict[str, Any]) -> None:
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["left"]["ind"] = "zigzag"
    assert "UNKNOWN_INDICATOR" in codes(d)
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["left"]["params"] = {"period": 0}
    assert "BAD_PARAMS" in codes(d)
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["left"]["params"] = {"length": 9}
    assert "BAD_PARAMS" in codes(d)
    d = copy.deepcopy(ema_dsl)
    d["entry"]["conditions"][0]["left"] = {"ind": "macd", "params": {}, "output": "histogram"}
    assert "BAD_PARAMS" in codes(d)


def test_structural_errors_are_readable() -> None:
    r = validate_dsl({"name": "x", "instruments": ["NSE:TCS"], "entry": {"conditions": [{"left": {"ind": "ema"}, "op": "equals", "right": {"value": 1}}]}})
    assert not r.valid
    assert any(e.code == "SCHEMA" and "op" in e.path for e in r.errors)
    assert validate_dsl({**base_dsl(), "schema_version": "2.0"}).errors[0].code == "SCHEMA_VERSION"


@pytest.mark.parametrize(
    "patch,code",
    [
        ({"instruments": ["RELIANCE"]}, "INSTRUMENT"),
        ({"instruments": ["NSE:NOPE"]}, "INSTRUMENT"),
        ({"instruments": ["MCX:CRUDEOIL"]}, "SEGMENT"),
        ({"timeframe": "7m"}, "TIMEFRAME"),
        ({"sizing": {"mode": "pct_capital", "value": 150}}, "SIZING"),
        ({"sizing": {"mode": "lots", "value": 1}}, "SEGMENT"),
        ({"session": {"start": "09:00", "end": "15:10", "square_off": "15:15"}}, "SESSION"),
        ({"session": {"start": "11:00", "end": "10:00", "square_off": None}}, "SESSION"),
        ({"session": {"start": "09:20", "end": "15:10", "square_off": "15:45"}}, "SESSION"),
        ({"risk": {"stop_loss_pct": -1}}, "RISK"),
        ({"risk": {"partial_booking": [{"at_pct": 1, "qty_pct": 60}, {"at_pct": 1.5, "qty_pct": 50}]}}, "RISK"),
    ],
)
def test_semantic_errors(patch: dict[str, Any], code: str) -> None:
    assert code in codes(base_dsl(**patch))


def test_short_equity_must_be_intraday() -> None:
    d = base_dsl(session=None)
    d["entry"]["side"] = "short"
    assert "SEGMENT" in codes(d)
    d["instruments"] = ["NFO:NIFTY-FUT"]
    d["sizing"] = {"mode": "lots", "value": 1}
    assert validate_dsl(d).valid


def test_fno_quantity_must_be_lot_multiple() -> None:
    d = base_dsl(instruments=["NFO:NIFTY-FUT"], sizing={"mode": "fixed_qty", "value": 100})
    assert "SEGMENT" in codes(d)
    d["sizing"]["value"] = 130
    assert validate_dsl(d).valid


def test_needs_an_exit_and_entry() -> None:
    d = base_dsl(exit={"logic": "OR", "conditions": []}, risk={}, session=None)
    assert "NO_EXIT" in codes(d)
    d = base_dsl()
    d["entry"]["conditions"] = []
    assert "NO_ENTRY" in codes(d)


def test_nested_groups_and_warnings() -> None:
    d = base_dsl()
    d["entry"] = {
        "side": "long",
        "logic": "OR",
        "conditions": [
            {"logic": "AND", "conditions": [
                {"left": {"price": "close"}, "op": ">", "right": {"ind": "vwap", "params": {}}},
                {"left": {"ind": "rsi", "params": {"period": 14}}, "op": ">", "right": {"value": 55}},
            ]},
            {"left": {"ind": "supertrend", "params": {}, "output": "direction"}, "op": ">", "right": {"value": 0}},
        ],
    }
    r = validate_dsl(d)
    assert r.valid, r.errors
    assert "(the close price is above VWAP and RSI(14) is above 55) OR" in r.preview
    d["entry"]["conditions"][1] = {"left": {"ind": "rsi", "params": {}}, "op": ">", "right": {"ind": "ema", "params": {}}}
    assert any("oscillator" in w.message for w in validate_dsl(d).warnings)


def test_content_hash_is_stable_and_order_independent() -> None:
    a = base_dsl()
    b = dict(reversed(list(base_dsl().items())))
    assert content_hash(a) == content_hash(b)
    assert content_hash(a) != content_hash(base_dsl(name="other"))
