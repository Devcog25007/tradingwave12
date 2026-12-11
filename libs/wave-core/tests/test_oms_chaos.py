"""OMS against SandboxBroker: idempotency, partial fills, reconciliation, recovery and chaos.

Exit criterion (docs/06 Phase 7): broker timeouts, duplicate / dropped / re-ordered postbacks and disconnects
end with **0 duplicate orders and 0 unreconciled orders**. ``assert_consistent`` is that check.
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from wave_core.brokers import OrderRequest, OrderSide, OrderType, Product, SessionExpired
from wave_core.execution import (
    PLATFORM_DEFAULT_LIMITS,
    SANDBOX_CALENDAR,
    ChaosConfig,
    KillSwitch,
    OrderIntent,
    OrderManager,
    OrderState,
    RiskEngine,
    RiskLimits,
    SandboxBroker,
    TradingCalendar,
    order_key,
)

D = Decimal
STATE_FOR = {"ACKED": OrderState.OPEN, "PARTIALLY_FILLED": OrderState.PARTIALLY_FILLED, "FILLED": OrderState.FILLED,
             "CANCELLED": OrderState.CANCELLED, "REJECTED": OrderState.REJECTED, "EXPIRED": OrderState.EXPIRED}
BIG = RiskLimits(max_order_value=D("1e12"), max_symbol_exposure=D("1e12"), max_strategy_exposure=D("1e12"),
                 max_gross_exposure=D("1e12"), daily_loss_limit=D("1e12"), max_open_orders=100_000,
                 max_order_qty=1_000_000, price_band_pct=D("20"))


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)  # Monday 09:30 IST
        self.m = 1000.0

    def now(self) -> datetime:
        return self.t

    def mono(self) -> float:
        return self.m

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)
        self.m += seconds


def make(chaos: ChaosConfig | None = None, fill: int | None = None, limits: RiskLimits = PLATFORM_DEFAULT_LIMITS,
         broker: SandboxBroker | None = None, calendar: TradingCalendar = SANDBOX_CALENDAR):
    clk = Clock()
    b = broker or SandboxBroker(max_fill_per_tick=fill, chaos=chaos)
    b.set_quote("NSE:SBIN", D("850"))
    b.set_quote("NSE:INFY", D("1550"))
    oms = OrderManager(b, risk=RiskEngine(limits), calendar=calendar, clock=clk.now, mono=clk.mono,
                       reconcile_grace=timedelta(seconds=5))
    return oms, b, clk


def intent(key: str, side: str = "BUY", qty: int = 10, px: str = "849", sym: str = "NSE:SBIN",
           dep: str = "dep-1", strat: str = "str-1", account: str = "acc-1") -> OrderIntent:
    return OrderIntent(key, account, sym, side, qty, "LIMIT", "MIS", D(px), deployment_id=dep, strategy_id=strat,
                       user_id="user-1", org_id="org-1", algo_tag="TW-SANDBOX")


def settle(oms: OrderManager, b: SandboxBroker, clk: Clock) -> None:
    """Recover from whatever chaos happened: reconnect, wait out the grace period, reconcile, drain events."""
    b.chaos = ChaosConfig()  # the network heals
    b.reconnect()
    oms.on_reconnect()
    clk.advance(10)
    for _ in range(3):
        oms.pump(b.drain_events())
        oms.reconcile()


def assert_consistent(oms: OrderManager, b: SandboxBroker) -> dict[str, int]:
    store = oms.store
    orders = list(store.orders.values())  # type: ignore[attr-defined]
    book = {o.broker_order_id: o for o in b.order_book()}
    # --- 0 duplicate orders: one OMS order per key, one broker order per OMS order, no orphans at the broker
    keys = Counter((o.intent.account_id, o.client_order_id) for o in orders)
    assert max(keys.values(), default=1) == 1, "duplicate OMS orders for one idempotency key"
    broker_keys = Counter(o.client_order_id for o in book.values())
    assert max(broker_keys.values(), default=1) == 1, "duplicate broker orders for one idempotency key"
    mine = {o.broker_order_id for o in orders if o.broker_order_id}
    assert set(book) <= mine, f"orphan broker orders: {set(book) - mine}"
    # --- 0 unreconciled: every OMS order agrees with the broker
    unreconciled = []
    for o in orders:
        assert not o.needs_reconcile, (o.id, o.state, [e.kind for e in o.events])
        o.check_invariants()
        if o.broker_order_id is None:
            assert o.state == OrderState.REJECTED, (o.state, o.reject_reason)
            assert o.client_order_id not in broker_keys
            continue
        bo = book[o.broker_order_id]
        if STATE_FOR[bo.status.value] != o.state or bo.filled_qty != o.filled_qty:
            unreconciled.append((o.id, o.state, bo.status, o.filled_qty, bo.filled_qty))
    assert not unreconciled, unreconciled
    # --- fills: OMS executions match the broker trade book, nothing double counted
    trades = Counter()
    for t in b.trade_book():
        trades[t["order_id"]] += t["qty"]
    execs = Counter()
    for e in store.executions.values():  # type: ignore[attr-defined]
        execs[store.get(e.order_id).broker_order_id] += e.qty  # type: ignore[union-attr]
    assert +trades == +execs
    return {"orders": len(orders), "broker_orders": len(book), "filled": sum(trades.values())}


# ------------------------------------------------------------------ deterministic scenarios


def test_happy_path_partial_fills_via_postbacks() -> None:
    oms, b, clk = make(fill=3)
    o = oms.submit(intent("K-happy-0001", qty=10))
    assert o.state == OrderState.OPEN and o.broker_order_id
    for px in ("848", "849", "848.5", "847"):
        b.set_quote("NSE:SBIN", D(px))
        oms.pump(b.drain_events())
    assert o.state == OrderState.FILLED and o.filled_qty == 10
    assert [e.kind for e in o.events].count("fill") == 4
    pos = oms.snapshot("acc-1").positions["NSE:SBIN"]
    assert pos.net_qty == 10
    assert_consistent(oms, b)


def test_resubmitting_the_same_key_never_creates_a_second_order() -> None:
    oms, b, _ = make()
    i = intent(order_key("dep-1", "signal-42", "entry", 0))
    first = oms.submit(i)
    for _ in range(5):
        assert oms.submit(i) is first
    assert b.place_calls == 1 and oms.stats["duplicate_submits"] == 5
    assert_consistent(oms, b)


def test_response_lost_after_accept_is_reconciled_not_resent() -> None:
    oms, b, clk = make(chaos=ChaosConfig(timeout_after_accept=1.0))
    o = oms.submit(intent("K-lost-resp1"))
    assert o.state == OrderState.SUBMITTED and o.needs_reconcile and o.broker_order_id is None
    assert b.place_calls == 1
    # the deployment is frozen while it has an order in an unknown state
    blocked = oms.submit(intent("K-lost-resp2"))
    assert blocked.state == OrderState.REJECTED and blocked.reject_reason == "unreconciled_orders"
    # retrying the same key returns the same order; nothing new goes to the broker
    assert oms.submit(intent("K-lost-resp1")) is o and b.place_calls == 1
    oms.pump(b.drain_events())  # the postback identifies it by client_order_id
    assert o.state == OrderState.OPEN and not o.needs_reconcile and o.broker_order_id
    settle(oms, b, clk)
    assert_consistent(oms, b)


def test_request_lost_before_accept_resolves_to_rejected_after_grace() -> None:
    oms, b, clk = make(chaos=ChaosConfig(timeout_before_accept=1.0))
    o = oms.submit(intent("K-lost-req01"))
    assert o.state == OrderState.SUBMITTED and o.needs_reconcile and b.place_calls == 0
    b.chaos = ChaosConfig()
    rep = oms.reconcile()
    assert o.id in rep.unresolved  # still inside the grace window: do not guess
    clk.advance(6)
    rep = oms.reconcile()
    assert rep.resolved_not_found == 1 and o.state == OrderState.REJECTED
    assert o.reject_reason == "not_found_at_broker"
    # a deliberate re-send uses the next attempt key
    again = oms.submit(intent(order_key("dep-1", "sig", "entry", 1)))
    assert again.state == OrderState.OPEN
    assert_consistent(oms, b)


def test_duplicate_order_at_broker_is_adopted() -> None:
    oms, b, clk = make()
    # a previous process sent this key and crashed before recording the answer
    b.place_order(OrderRequest("K-crashed-001", "TW-SANDBOX", "NSE:SBIN", OrderSide.BUY, 10, OrderType.LIMIT,
                               Product.INTRADAY, D("849")))
    o = oms.submit(intent("K-crashed-001"))
    assert o.state == OrderState.OPEN and o.broker_order_id and not o.needs_reconcile
    assert len(b.order_book()) == 1
    assert_consistent(oms, b)


def test_duplicate_and_reordered_postbacks_do_not_double_count() -> None:
    oms, b, clk = make(chaos=ChaosConfig(seed=3, duplicate_postback=1.0, reorder_postback=0.5), fill=2)
    o = oms.submit(intent("K-dupes-0001", qty=10))
    for k in range(6):
        b.set_quote("NSE:SBIN", D("848") - k)
    oms.pump(b.drain_events())
    assert o.state == OrderState.FILLED and o.filled_qty == 10
    assert oms.stats["duplicate_events"] > 0
    settle(oms, b, clk)
    assert_consistent(oms, b)


def test_dropped_postbacks_trigger_gap_resync() -> None:
    oms, b, clk = make(chaos=ChaosConfig(seed=3, drop_postback=0.5), fill=2)
    o = oms.submit(intent("K-gaps-00001", qty=10))
    for k in range(8):
        b.set_quote("NSE:SBIN", D("848") - k)
        oms.pump(b.drain_events())
    oms.reconcile()
    assert o.state == OrderState.FILLED and o.filled_qty == 10
    assert oms.stats["gaps"] >= 1 and oms.stats["resyncs"] >= 1
    assert_consistent(oms, b)


def test_disconnect_blocks_new_orders_and_reconnect_recovers_fills() -> None:
    oms, b, clk = make(fill=5)
    o = oms.submit(intent("K-disc-00001", qty=10))
    b.disconnect()
    oms.on_disconnect()
    b.set_quote("NSE:SBIN", D("848"))  # fills while we are deaf: events lost
    b.set_quote("NSE:SBIN", D("847"))
    assert oms.pump(b.drain_events()) == 0 and o.filled_qty == 0
    blocked = oms.submit(intent("K-disc-00002"))
    assert blocked.reject_reason == "order_stream_disconnected"
    b.reconnect()
    rep = oms.on_reconnect()
    assert rep.clean and o.state == OrderState.FILLED and o.filled_qty == 10
    assert_consistent(oms, b)


def test_cancel_with_lost_response_then_reconcile() -> None:
    oms, b, clk = make(chaos=ChaosConfig(cancel_timeout_after_accept=1.0))
    o = oms.submit(intent("K-cancel-001"))
    oms.cancel(o)
    assert o.needs_reconcile and o.state == OrderState.OPEN
    b.chaos = ChaosConfig()
    oms.reconcile()
    assert o.state == OrderState.CANCELLED and not o.needs_reconcile
    assert oms.cancel(o) is o  # cancelling a terminal order is a no-op
    assert_consistent(oms, b)


def test_broker_reject_and_expiry() -> None:
    oms, b, clk = make()
    b.reject_next("RMS: insufficient funds")
    r = oms.submit(intent("K-reject-001"))
    assert r.state == OrderState.REJECTED and "insufficient" in (r.reject_reason or "")
    o = oms.submit(intent("K-expire-001"))
    b.expire_day()
    oms.pump(b.drain_events())
    assert o.state == OrderState.EXPIRED
    assert_consistent(oms, b)


def test_session_expiry_hook_blocks_until_restored() -> None:
    class Expiring(SandboxBroker):
        expired = True

        def place_order(self, req, *, confirm_live=False):  # type: ignore[no-untyped-def]
            if self.expired:
                raise SessionExpired("token expired at 00:00 IST")
            return super().place_order(req, confirm_live=confirm_live)

    b = Expiring()
    oms, b, clk = make(broker=b)
    calls = []
    oms.on_session_expired = lambda: calls.append(1)
    o = oms.submit(intent("K-sess-00001"))
    assert o.reject_reason == "broker_session_expired" and calls == [1]
    nxt = oms.submit(intent("K-sess-00002"))
    assert nxt.reject_reason == "broker_session_expired" and b.place_calls == 0
    b.expired = False
    oms.session_restored()
    assert oms.submit(intent("K-sess-00003")).state == OrderState.OPEN
    assert_consistent(oms, b)


def test_closed_market_is_refused_before_the_broker() -> None:
    oms, b, clk = make(calendar=TradingCalendar())
    clk.t = datetime(2026, 12, 12, 5, 0, tzinfo=UTC)  # Saturday
    o = oms.submit(intent("K-closed-001"))
    assert o.reject_reason == "market_closed" and b.place_calls == 0
    assert o.events[-1].detail["session"] == "weekend"


def test_risk_failures_fail_closed() -> None:
    class Boom(RiskEngine):
        def check(self, intent, snap):  # type: ignore[no-untyped-def]
            raise TimeoutError("risk service did not answer in 5 ms")

    oms, b, clk = make()
    oms.risk = Boom(PLATFORM_DEFAULT_LIMITS)
    assert oms.submit(intent("K-risk-00001")).reject_reason == "risk_unavailable"
    oms.risk = None
    assert oms.submit(intent("K-risk-00002")).reject_reason == "risk_unavailable"
    oms.risk = RiskEngine(PLATFORM_DEFAULT_LIMITS)
    assert oms.submit(intent("K-risk-00003", sym="NSE:TCS", px="3400")).reject_reason == "no_reference_price"
    assert b.place_calls == 0


def test_kill_switch_drill_500_open_orders() -> None:
    oms, b, clk = make(limits=BIG)
    for k in range(500):
        clk.advance(0.11)  # stay under 10 orders/s
        o = oms.submit(intent(f"K-kill-{k:05d}", qty=1, px="800", dep=f"dep-{k % 5}"))
        assert o.state == OrderState.OPEN, o.reject_reason
    other = oms.submit(intent("K-other-acct", account="acc-2", px="800"))
    rep = oms.kill(KillSwitch("ks-1", "account", "acc-1", "drill"))
    assert len(rep.cancelled) == 500 and not rep.pending
    assert rep.elapsed_ms < 2000, rep.elapsed_ms  # in-process P99 budget for the drill
    assert b.open_order_count() == 1 and other.state == OrderState.OPEN  # other account untouched
    blocked = oms.submit(intent("K-kill-after", px="800"))
    assert blocked.reject_reason == "kill_switch"
    assert_consistent(oms, b)


@pytest.mark.parametrize("scope,target,hits", [("deployment", "dep-1", 1), ("strategy", "str-2", 1),
                                               ("user", "user-1", 3), ("org", "org-1", 3), ("platform", None, 3)])
def test_kill_switch_scopes(scope: str, target: str | None, hits: int) -> None:
    oms, b, clk = make()
    oms.submit(intent("K-scope-0001", dep="dep-1", strat="str-1"))
    oms.submit(intent("K-scope-0002", dep="dep-2", strat="str-2"))
    oms.submit(intent("K-scope-0003", dep="dep-3", strat="str-3"))
    rep = oms.kill(KillSwitch("ks", scope, target))
    assert len(rep.cancelled) == hits


# ------------------------------------------------------------------ randomized chaos (seeded)


def chaos_run(seed: int, steps: int = 160) -> dict[str, int]:
    rng = random.Random(seed)
    chaos = ChaosConfig(seed=seed, timeout_before_accept=0.08, timeout_after_accept=0.12,
                        cancel_timeout_after_accept=0.15, duplicate_postback=0.25, drop_postback=0.15,
                        reorder_postback=0.2, order_book_unavailable=0.1)
    oms, b, clk = make(chaos=chaos, fill=rng.choice([None, 1, 3, 7]), limits=BIG)
    px = {"NSE:SBIN": D("850"), "NSE:INFY": D("1550")}
    intents: list[OrderIntent] = []
    for step in range(steps):
        clk.advance(rng.choice([0.01, 0.05, 0.2, 1.0]))
        op = rng.random()
        if op < 0.35:
            sym = rng.choice(list(px))
            limit = (px[sym] * (1 + D(rng.randint(-15, 15)) / 1000) / D("0.05")).quantize(D("1")) * D("0.05")
            i = intent(order_key(seed, step), rng.choice(["BUY", "SELL"]), rng.randint(1, 20), str(limit), sym,
                       dep=f"dep-{rng.randint(1, 4)}")
            intents.append(i)
            oms.submit(i)
        elif op < 0.45 and intents:
            oms.submit(rng.choice(intents))  # retry / duplicate signal
        elif op < 0.65:
            sym = rng.choice(list(px))
            px[sym] = (px[sym] * (1 + D(rng.randint(-10, 10)) / 1000) / D("0.05")).quantize(D("1")) * D("0.05")
            b.set_quote(sym, px[sym])
        elif op < 0.75:
            working = [o for o in oms.store.working() if not o.terminal]
            if working:
                oms.cancel(rng.choice(working))
        elif op < 0.88:
            evs = b.drain_events()
            if rng.random() < 0.3:
                evs = evs + evs[: rng.randint(0, len(evs))]  # replayed delivery
            oms.pump(evs)
        elif op < 0.90:
            b.disconnect()
            oms.on_disconnect()
        elif op < 0.97:
            b.reconnect()
            oms.on_reconnect()
        else:
            oms.reconcile()
    settle(oms, b, clk)
    return assert_consistent(oms, b)


@pytest.mark.parametrize("seed", range(40))
def test_chaos_zero_duplicates_zero_unreconciled(seed: int) -> None:
    out = chaos_run(seed)
    assert out["orders"] > 0
