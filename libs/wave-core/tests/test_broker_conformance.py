"""Universal Broker Adapter conformance suite.

Every adapter must pass this suite against an in-process fake (no network)
before it is tried against the broker's UAT. To add a broker: write a
``Harness`` factory that returns the adapter wired to a fake transport plus
the hooks the suite needs (move a price, build a postback), and add it to
``HARNESSES``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest

from wave_core.brokers import ADAPTERS, DISABLED_ADAPTERS
from wave_core.brokers.angelone import AngelOneAdapter, InstrumentMaster
from wave_core.brokers.base import (
    BrokerAdapter,
    BrokerError,
    BrokerOrder,
    DuplicateOrder,
    Funds,
    InstrumentNotFound,
    LiveTradingDisabled,
    OrderNotFound,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Product,
)
from wave_core.brokers.mock import MockBroker
from wave_core.brokers.testing import DEFAULT_TOTP_SECRET, FakeSmartAPI

SYM = "NSE:RELIANCE"
PX = Decimal("1300")


@dataclass
class Harness:
    name: str
    adapter: BrokerAdapter
    set_price: Callable[[str, Decimal], None]
    postback: Callable[[BrokerOrder], dict[str, Any]]
    gated: bool  # real adapter: egress needs the deployment flag + per-call confirmation
    egress: dict[str, Any] = field(default_factory=lambda: {"confirm_live": True})
    disarmed: Callable[[], BrokerAdapter] | None = None
    egress_calls: Callable[[], int] = lambda: 0


def mock_harness() -> Harness:
    b = MockBroker()
    b.set_quote(SYM, PX)
    b.set_quote("NSE:SBIN", Decimal("800"))
    return Harness("mock", b, b.set_quote, lambda o: {"order_id": o.broker_order_id}, gated=False)


def angelone_harness() -> Harness:
    fake = FakeSmartAPI()
    fake.add_instrument(SYM, "2885", PX)
    fake.add_instrument("NSE:SBIN", "3045", Decimal("800"))
    t = [0.0]

    def make(live: bool) -> AngelOneAdapter:
        a = AngelOneAdapter(fake.api_key, fake.client_code, transport=fake.transport, live_trading_enabled=live,
                            instrument_master=InstrumentMaster(), monotonic=lambda: t[0],
                            sleep=lambda s: t.__setitem__(0, t[0] + s))
        a.login(fake.pin, totp_secret=DEFAULT_TOTP_SECRET)
        return a

    order_paths = ("placeOrder", "modifyOrder", "cancelOrder")
    return Harness("angelone", make(True), fake.set_price, lambda o: fake.postback_for(o.broker_order_id), gated=True,
                   disarmed=lambda: make(False),
                   egress_calls=lambda: sum(1 for c in fake.transport.calls if c.path.endswith(order_paths)))


def sandbox_harness() -> Harness:
    from wave_core.execution import SandboxBroker

    b = SandboxBroker()
    b.set_quote(SYM, PX)
    b.set_quote("NSE:SBIN", Decimal("800"))

    def postback(o: BrokerOrder) -> dict[str, Any]:
        cur = b.get_order(o.broker_order_id)
        return {"order_id": cur.broker_order_id, "client_order_id": cur.client_order_id, "status": cur.status.value,
                "filled_qty": cur.filled_qty, "avg_price": str(cur.avg_price) if cur.avg_price is not None else None}

    return Harness("sandbox", b, b.set_quote, postback, gated=False)


HARNESSES = {"mock": mock_harness, "angelone": angelone_harness, "sandbox": sandbox_harness}


@pytest.fixture(params=sorted(HARNESSES))
def h(request: pytest.FixtureRequest) -> Harness:
    return HARNESSES[request.param]()


def req(cid: str, **kw: Any) -> OrderRequest:
    base: dict[str, Any] = dict(client_order_id=cid, algo_id="ALGO-TEST", symbol=SYM, side=OrderSide.BUY, qty=10,
                                order_type=OrderType.LIMIT, product=Product.INTRADAY, limit_price=Decimal("1200"))
    base.update(kw)
    return OrderRequest(**base)


def find(a: BrokerAdapter, oid: str) -> BrokerOrder:
    return next(o for o in a.order_book() if o.broker_order_id == oid)


# ------------------------------------------------------------------ contract


def test_manifest_is_well_formed(h: Harness) -> None:
    m = h.adapter.manifest
    assert m.code and m.name and m.exchanges and m.products
    assert set(m.order_types) <= {t.value for t in OrderType}
    assert set(m.products) <= {p.value for p in Product}
    assert "LIMIT" in m.order_types
    assert m.live_enabled is False
    d = m.to_dict()
    assert d["live_enabled"] is False and d["capabilities"]["order_types"] == list(m.order_types)


def test_instruments_and_quote(h: Harness) -> None:
    syms = {i["symbol"] for i in h.adapter.instruments("NSE")}
    assert SYM in syms
    q = h.adapter.quote(SYM)
    assert isinstance(q["ltp"], Decimal) and q["ltp"] == PX
    with pytest.raises(InstrumentNotFound):
        h.adapter.quote("NSE:DOESNOTEXIST")


def test_preflight_rejects_bad_orders(h: Harness) -> None:
    a = h.adapter
    with pytest.raises(OrderRejected, match="algo_id"):
        a.place_order(req("p1", algo_id=""), **h.egress)
    with pytest.raises(OrderRejected, match="limit_price"):
        a.place_order(req("p2", limit_price=None), **h.egress)
    with pytest.raises(OrderRejected, match="qty"):
        a.place_order(req("p3", qty=0), **h.egress)
    with pytest.raises(OrderRejected):
        a.place_order(req("p4", symbol="NYSE:IBM"), **h.egress)
    with pytest.raises(OrderRejected, match="trigger_price"):
        a.place_order(req("p5", order_type=OrderType.SL), **h.egress)
    assert a.order_book() == []


def test_idempotency_key_is_enforced(h: Harness) -> None:
    h.adapter.place_order(req("dup1"), **h.egress)
    with pytest.raises(DuplicateOrder):
        h.adapter.place_order(req("dup1"), **h.egress)
    assert len(h.adapter.order_book()) == 1


def test_resting_limit_modify_fill_lifecycle(h: Harness) -> None:
    a = h.adapter
    o = a.place_order(req("life1"), **h.egress)
    assert o.status == OrderStatus.ACKED and o.client_order_id == "life1" and o.algo_id == "ALGO-TEST"
    booked = find(a, o.broker_order_id)
    assert booked.status == OrderStatus.ACKED and booked.client_order_id == "life1" and booked.filled_qty == 0
    a.modify_order(o.broker_order_id, limit_price=Decimal("1310"), **h.egress)  # now marketable at 1300
    filled = find(a, o.broker_order_id)
    assert filled.status == OrderStatus.FILLED and filled.filled_qty == 10 and filled.avg_price == PX
    trades = a.trade_book()
    assert len(trades) == 1
    t = trades[0]
    assert t["order_id"] == o.broker_order_id and t["symbol"] == SYM and t["side"] == "BUY"
    assert t["qty"] == 10 and Decimal(str(t["price"])) == PX
    pos = a.positions()
    assert [(p.symbol, p.product, p.net_qty, p.avg_price) for p in pos] == [(SYM, Product.INTRADAY, 10, PX)]


def test_sell_limit_fills_when_price_crosses(h: Harness) -> None:
    a = h.adapter
    o = a.place_order(req("sell1", side=OrderSide.SELL, qty=4, limit_price=Decimal("1310")), **h.egress)
    assert find(a, o.broker_order_id).status == OrderStatus.ACKED
    h.set_price(SYM, Decimal("1311"))
    f = find(a, o.broker_order_id)
    assert f.status == OrderStatus.FILLED and f.avg_price == Decimal("1311")
    assert a.positions()[0].net_qty == -4


def test_cancel_resting_order(h: Harness) -> None:
    a = h.adapter
    o = a.place_order(req("cx1", limit_price=Decimal("1000")), **h.egress)
    assert a.cancel_order(o.broker_order_id, **h.egress).status == OrderStatus.CANCELLED
    assert find(a, o.broker_order_id).status == OrderStatus.CANCELLED
    with pytest.raises(BrokerError):
        a.cancel_order(o.broker_order_id, **h.egress)
    with pytest.raises(BrokerError):
        a.modify_order(o.broker_order_id, limit_price=Decimal("1001"), **h.egress)
    assert a.positions() == [] and a.trade_book() == []


def test_unknown_order_is_not_found(h: Harness) -> None:
    with pytest.raises(OrderNotFound):
        h.adapter.cancel_order("999999999", **h.egress)


def test_funds_and_profile(h: Harness) -> None:
    f = h.adapter.funds()
    assert isinstance(f, Funds) and isinstance(f.available, Decimal) and f.available > 0
    assert isinstance(f.used_margin, Decimal)
    p = h.adapter.profile()
    assert p["client_code"]
    assert "email" not in p and "mobileno" not in p and not any("token" in k.lower() for k in p)
    assert isinstance(h.adapter.holdings(), list)


def test_postback_normalisation(h: Harness) -> None:
    a = h.adapter
    o = a.place_order(req("pb1", limit_price=Decimal("1350")), **h.egress)  # marketable -> fills
    ev = a.normalize_postback(h.postback(o))
    assert ev["broker_order_id"] == o.broker_order_id and ev["client_order_id"] == "pb1"
    assert ev["status"] == OrderStatus.FILLED.value and ev["filled_qty"] == 10
    assert ev["status"] in {s.value for s in OrderStatus}


def test_live_egress_is_double_keyed(h: Harness) -> None:
    if not h.gated:
        pytest.skip("test-only adapter has no live egress")
    before = h.egress_calls()
    with pytest.raises(LiveTradingDisabled, match="confirmation"):
        h.adapter.place_order(req("g1"))  # armed adapter, no per-call confirmation
    assert h.disarmed is not None
    off = h.disarmed()
    for call in (lambda: off.place_order(req("g2"), confirm_live=True),
                 lambda: off.modify_order("1", limit_price=Decimal("1"), confirm_live=True),
                 lambda: off.cancel_order("1", confirm_live=True),
                 lambda: off.place_order(req("g3"))):
        with pytest.raises(LiveTradingDisabled):
            call()
    assert h.egress_calls() == before  # the gate fires before any order request leaves the process
    assert off.funds().available > 0  # read-only calls still work on a disarmed adapter


# ------------------------------------------------------------------ placeholder adapters


@pytest.mark.parametrize("code", DISABLED_ADAPTERS)
def test_placeholder_adapters_refuse_everything(code: str) -> None:
    a = ADAPTERS[code]()  # type: ignore[call-arg]
    for call in (lambda: a.place_order(req("c1"), confirm_live=True), lambda: a.login_url("s"),
                 lambda: a.funds(), lambda: a.positions(), lambda: a.order_book()):
        with pytest.raises(LiveTradingDisabled):
            call()
