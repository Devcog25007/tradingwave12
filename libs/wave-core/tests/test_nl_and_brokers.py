from __future__ import annotations

from decimal import Decimal

import pytest

from wave_core.brokers import MANIFESTS, list_manifests
from wave_core.brokers.base import (
    DuplicateOrder,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Product,
)
from wave_core.brokers.mock import MockBroker
from wave_core.nl_parser import draft_strategy

# ---------------------------------------------------------------- NL -> DSL


def test_reference_prompt_parses_to_valid_crossover() -> None:
    r = draft_strategy("buy RELIANCE on 15 min when 9 ema crosses above 21 ema, stop loss 1%, target 2%")
    assert r.valid and r.needs_input == []
    c = r.dsl["entry"]["conditions"][0]
    assert c == {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_above", "right": {"ind": "ema", "params": {"period": 21}}}
    assert r.dsl["risk"]["stop_loss_pct"] == 1.0 and r.dsl["risk"]["target_pct"] == 2.0
    assert r.dsl["exit"]["conditions"][0]["op"] == "crosses_below"
    assert any("opposite crossover" in a for a in r.assumptions)
    assert "EMA(9) crosses above EMA(21)" in r.preview


def test_gaps_are_reported_not_invented() -> None:
    r = draft_strategy("buy when 9 ema crosses above 21 ema, stop loss 1%, target 2%")
    assert any(n.startswith("instrument") for n in r.needs_input)
    assert any(n.startswith("timeframe") for n in r.needs_input)
    assert not r.valid
    r = draft_strategy("make me rich")
    assert any(n.startswith("entry") for n in r.needs_input)
    assert r.dsl["entry"]["conditions"] == []


def test_multi_condition_short_futures_intraday() -> None:
    r = draft_strategy("short NIFTY futures on 5 min when rsi(14) crosses below 70 and close is below vwap, sl 0.5% target 1% intraday")
    assert r.valid, (r.needs_input, r.errors)
    assert r.dsl["instruments"] == ["NFO:NIFTY-FUT"] and r.dsl["entry"]["side"] == "short"
    assert len(r.dsl["entry"]["conditions"]) == 2 and r.dsl["entry"]["logic"] == "AND"
    assert r.dsl["session"]["square_off"] == "15:15" and r.dsl["sizing"] == {"mode": "lots", "value": 1}


def test_explicit_exit_and_risk_sizing() -> None:
    r = draft_strategy("go long on TCS daily when close is above 200 sma and rsi > 50, exit when rsi < 40, risk 1% per trade, stop loss 2%")
    assert r.valid
    assert r.dsl["exit"]["conditions"] == [{"left": {"ind": "rsi", "params": {}}, "op": "<", "right": {"value": 40.0}}]
    assert r.dsl["sizing"] == {"mode": "risk_pct", "value": 1.0} and r.dsl["timeframe"] == "1d"


# ---------------------------------------------------------------- brokers


def test_manifests_cover_shortlist_and_live_is_disabled() -> None:
    assert set(MANIFESTS) == {"zerodha", "upstox", "angelone", "dhan", "fyers"}
    for m in list_manifests():
        assert m["live_enabled"] is False and m["verified"] is False
        assert m["capabilities"]["static_ip_required"] is True
    assert MANIFESTS["angelone"].account_linking is True and MANIFESTS["angelone"].status == "read-only"


def _req(cid: str, **kw: object) -> OrderRequest:
    base: dict[str, object] = dict(client_order_id=cid, algo_id="ALGO-TEST", symbol="NSE:RELIANCE", side=OrderSide.BUY,
                                   qty=10, order_type=OrderType.MARKET, product=Product.INTRADAY)
    base.update(kw)
    return OrderRequest(**base)  # type: ignore[arg-type]


def test_conformance_suite_on_mock_broker() -> None:
    b = MockBroker()
    b.set_quote("NSE:RELIANCE", Decimal("1300"))
    o = b.place_order(_req("c1"))
    assert o.status == OrderStatus.FILLED and o.avg_price == Decimal("1300")
    with pytest.raises(DuplicateOrder):
        b.place_order(_req("c1"))
    with pytest.raises(OrderRejected, match="algo_id"):
        b.place_order(_req("c2", algo_id=""))
    with pytest.raises(OrderRejected, match="limit_price"):
        b.place_order(_req("c3", order_type=OrderType.LIMIT))
    lim = b.place_order(_req("c4", side=OrderSide.SELL, order_type=OrderType.LIMIT, limit_price=Decimal("1310"), qty=4))
    assert lim.status == OrderStatus.ACKED
    b.modify_order(lim.broker_order_id, limit_price=Decimal("1305"))
    b.set_quote("NSE:RELIANCE", Decimal("1306"))
    assert lim.status == OrderStatus.FILLED and lim.avg_price == Decimal("1306")
    resting = b.place_order(_req("c5", order_type=OrderType.LIMIT, limit_price=Decimal("1200")))
    assert b.cancel_order(resting.broker_order_id).status == OrderStatus.CANCELLED
    pos = b.positions()
    assert len(pos) == 1 and pos[0].net_qty == 6 and pos[0].avg_price == Decimal("1300")
    assert len(b.trade_book()) == 2
    ev = b.normalize_postback({"order_id": o.broker_order_id})
    assert ev["status"] == "FILLED" and ev["client_order_id"] == "c1"
