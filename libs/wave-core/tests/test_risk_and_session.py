from __future__ import annotations

import random
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from wave_core.execution import (
    OPS_HARD_CAP,
    PLATFORM_DEFAULT_LIMITS,
    InstrumentRules,
    OpsThrottle,
    Order,
    OrderIntent,
    OrderState,
    Position,
    RiskEngine,
    RiskLimits,
    RiskSnapshot,
    TradingCalendar,
    client_key,
    merge_limits,
    order_key,
)
from wave_core.execution.positions import Fill, build_book

D = Decimal


def intent(side: str = "BUY", qty: int = 10, px: str | None = "850", sym: str = "NSE:SBIN", otype: str = "LIMIT",
           strategy: str | None = "s1", trigger: str | None = None) -> OrderIntent:
    return OrderIntent("K1234567", "acc", sym, side, qty, otype, "MIS", D(px) if px else None,
                       D(trigger) if trigger else None, strategy_id=strategy, algo_tag="TW")


def snap(net: int = 0, avg: str = "850", ltp: str = "850", realized: str = "0", open_orders=()) -> RiskSnapshot:  # type: ignore[no-untyped-def]
    pos = {"NSE:SBIN": Position("NSE:SBIN", net, D(avg))} if net else {}
    return RiskSnapshot(pos, {}, list(open_orders), {"NSE:SBIN": D(ltp), "NFO:NIFTY-FUT": D("26000")}, D(realized))


def code(limits: RiskLimits, i: OrderIntent, s: RiskSnapshot | None = None, rules=None) -> str:  # type: ignore[no-untyped-def]
    eng = RiskEngine(limits) if rules is None else RiskEngine(limits, rules)
    return eng.check(i, s or snap()).code


def test_approves_a_normal_order() -> None:
    d = RiskEngine(PLATFORM_DEFAULT_LIMITS).check(intent(), snap())
    assert d.approved and d.code == "ok" and {c.name for c in d.checks} >= {"price_band", "order_size", "exposure"}


@pytest.mark.parametrize("kw,expected", [
    ({"otype": "MARKET", "px": None}, "order_type_not_allowed"),
    ({"otype": "SL-M", "px": None, "trigger": "849"}, "order_type_not_allowed"),
    ({"qty": 0}, "invalid_qty"),
    ({"px": "850.03"}, "tick_size"),
    ({"otype": "SL", "trigger": None}, "tick_size"),
    ({"px": "900"}, "price_band"),
    ({"px": "800"}, "price_band"),
    ({"qty": 20_000, "px": "850"}, "max_order_qty"),
    ({"qty": 2_000, "px": "850"}, "max_order_value"),
    ({"sym": "NSE:NOPE"}, "unknown_instrument"),
    ({"sym": "NSE:TCS", "px": "3400"}, "no_reference_price"),
])
def test_each_pre_trade_check(kw: dict, expected: str) -> None:  # type: ignore[type-arg]
    assert code(PLATFORM_DEFAULT_LIMITS, intent(**kw)) == expected


def test_lot_size_and_freeze_qty() -> None:
    fut = intent(sym="NFO:NIFTY-FUT", qty=100, px="26000")
    assert code(RiskLimits(), fut) == "lot_size"  # lot 65
    frozen = lambda s: InstrumentRules(65, D("0.05"), 1755, "NSE_FO")  # noqa: E731
    ok = intent(sym="NFO:NIFTY-FUT", qty=65, px="26000")
    assert code(RiskLimits(), ok, rules=frozen) == "ok"
    assert code(RiskLimits(), intent(sym="NFO:NIFTY-FUT", qty=65 * 28, px="26000"), rules=frozen) == "freeze_qty"


def test_exposure_counts_working_orders_and_lets_exits_through() -> None:
    lim = RiskLimits(max_symbol_exposure=D("100000"), price_band_pct=D("5"))
    assert code(lim, intent(qty=100), snap()) == "ok"  # 85,000
    working = Order("w", intent(qty=50))
    working.state = OrderState.OPEN
    assert code(lim, intent(qty=100), snap(open_orders=[working])) == "symbol_exposure"  # 127,500
    # long 200: a 100-share sell reduces risk and passes even though exposure is over the limit
    d = RiskEngine(lim).check(intent("SELL", 100), snap(net=200))
    assert d.approved and d.reducing
    # a sell that flips the position is not "reducing"
    assert code(lim, intent("SELL", 400), snap(net=200)) == "symbol_exposure"


def test_strategy_and_gross_exposure() -> None:
    lim = RiskLimits(max_strategy_exposure=D("50000"))
    s = snap()
    s.strategy_exposure["s1"] = D("45000")
    assert code(lim, intent(qty=10), s) == "strategy_exposure"
    assert code(lim, intent(qty=10, strategy="s2"), s) == "ok"
    assert code(RiskLimits(max_gross_exposure=D("100000")), intent(qty=10), snap(net=110)) == "gross_exposure"


def test_daily_loss_limit_blocks_new_risk_only() -> None:
    lim = RiskLimits(daily_loss_limit=D("10000"))
    losing = snap(net=100, avg="950", ltp="850", realized="-500")  # unrealised -10,000 => -10,500
    assert code(lim, intent("BUY", 10), losing) == "daily_loss_limit"
    assert code(lim, intent("SELL", 100), losing) == "ok"  # exit allowed


def test_max_open_orders() -> None:
    o = Order("w", intent())
    o.state = OrderState.OPEN
    assert code(RiskLimits(max_open_orders=1), intent(), snap(open_orders=[o])) == "max_open_orders"


def test_merge_takes_the_most_restrictive_and_caps_ops() -> None:
    admin = RiskLimits(max_order_value=D("500000"), max_open_orders=20, max_orders_per_second=50)
    user = RiskLimits(max_order_value=D("100000"), max_order_qty=500, allow_market_orders=True)
    m = merge_limits(PLATFORM_DEFAULT_LIMITS, admin, user)
    assert m.max_order_value == D("100000") and m.max_open_orders == 20 and m.max_order_qty == 500
    assert m.max_orders_per_second == OPS_HARD_CAP and m.allow_market_orders is False
    assert merge_limits().max_orders_per_second == OPS_HARD_CAP
    assert RiskLimits.from_dict(m.to_dict()) == m
    tighter = RiskLimits(max_order_value=D("50000"))
    assert RiskLimits(max_order_value=D("100000")).loosens(tighter) == []
    assert tighter.loosens(RiskLimits(max_order_value=D("80000"))) == ["max_order_value"]
    assert tighter.loosens(RiskLimits()) == ["max_order_value"]  # removing a limit loosens it


def test_ops_throttle_never_exceeds_ten_per_second_under_load() -> None:
    th = OpsThrottle(rate=50)  # asked for more than the exchange threshold
    rng = random.Random(1)
    t = 0.0
    accepted: list[float] = []
    for _ in range(20_000):  # ~2,000 attempts per simulated second
        t += rng.uniform(0, 0.001)
        if th.try_acquire("acc|NSE_EQ", t):
            accepted.append(t)
    j = 0
    worst = 0
    for i in range(len(accepted)):
        while accepted[i] - accepted[j] >= 1.0:
            j += 1
        worst = max(worst, i - j + 1)
    assert worst == OPS_HARD_CAP
    assert len(accepted) >= OPS_HARD_CAP * int(t)  # the cap is used, not starved
    assert th.try_acquire("acc|NSE_FO", t)  # separate bucket per exchange segment


def test_positions_average_cost_and_realised() -> None:
    t = datetime(2026, 12, 14, 5, 0, tzinfo=UTC)
    book = build_book([Fill("NSE:SBIN", "BUY", 10, D("100"), t), Fill("NSE:SBIN", "BUY", 10, D("110"), t),
                       Fill("NSE:SBIN", "SELL", 15, D("120"), t), Fill("NSE:SBIN", "SELL", 10, D("100"), t)],
                      today=date(2026, 12, 14))
    p = book["NSE:SBIN"]
    assert p.net_qty == -5 and p.avg_price == D("100")
    assert p.realized_pnl == D("15") * 15 + D("-5") * 5 and p.realized_today == p.realized_pnl


def test_trading_calendar_sessions_and_holidays() -> None:
    cal = TradingCalendar()
    mon_open = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)  # 09:30 IST
    assert cal.status("NSE", mon_open).reason == "open"
    assert cal.status("NSE", datetime(2026, 12, 14, 3, 30, tzinfo=UTC)).reason == "before_open"  # 09:00 IST
    assert cal.status("NSE", datetime(2026, 12, 14, 10, 0, tzinfo=UTC)).reason == "after_close"  # 15:30 IST
    assert cal.status("MCX", datetime(2026, 12, 14, 15, 0, tzinfo=UTC)).is_open  # 20:30 IST
    assert cal.status("NSE", datetime(2026, 12, 12, 5, 0, tzinfo=UTC)).reason == "weekend"
    assert cal.status("XYZ", mon_open).reason == "unknown_exchange"
    hol = cal.with_holidays("NSE", [date(2026, 12, 14)])
    st = hol.status("NSE", mon_open)
    assert st.reason == "holiday" and st.opens_at is not None and st.opens_at.date() == date(2026, 12, 15)
    assert hol.is_open("BSE", mon_open)  # holidays are per exchange
    assert TradingCalendar(always_open=True).status("NSE", datetime(2026, 12, 12, tzinfo=UTC)).reason == "simulated"


def test_idempotency_keys() -> None:
    k = order_key("dep", "sig", "entry", 0)
    assert k == order_key("dep", "sig", "entry", 0) and len(k) == 19 and k.startswith("TW")
    assert k != order_key("dep", "sig", "entry", 1)
    assert client_key("my-key-123") == "my-key-123"
    assert len(client_key("x" * 32)) == 19
    with pytest.raises(ValueError):
        client_key("bad key!")
