"""OMS state machine: transition table, invariants and idempotence.

Property-based with Hypothesis when it is installed (``pip install -e "libs/wave-core[test]"``); the same
properties also run over seeded random sequences so they are exercised without Hypothesis too.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from wave_core.execution import (
    TERMINAL,
    TRANSITIONS,
    BrokerUpdate,
    IllegalTransition,
    Order,
    OrderIntent,
    OrderState,
    can_transition,
)

try:  # optional dependency
    from hypothesis import given, settings
    from hypothesis import strategies as st

    HAVE_HYPOTHESIS = True
except ImportError:  # pragma: no cover - exercised only without hypothesis
    HAVE_HYPOTHESIS = False

T0 = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
STATUSES = ["ACKED", "PARTIALLY_FILLED", "FILLED", "CANCELLED", "REJECTED", "EXPIRED", "BOGUS"]


def submitted_order(qty: int = 100) -> Order:
    o = Order("o1", OrderIntent("TWKEY0000000000001", "acc", "NSE:SBIN", "BUY", qty, "LIMIT", "MIS", Decimal("850"),
                                algo_tag="SBX"))
    o.created(T0)
    o.transition(OrderState.PENDING_RISK, T0, "risk")
    o.transition(OrderState.SUBMITTED, T0, "submit")
    return o


def run_updates(o: Order, updates: list[BrokerUpdate]) -> list:  # type: ignore[type-arg]
    execs = []
    for k, u in enumerate(updates):
        prev_state, prev_filled = o.state, o.filled_qty
        _, ex, _ = o.apply_update(u, T0 + timedelta(seconds=k))
        o.check_invariants()
        assert o.filled_qty >= prev_filled, "filled qty must be monotonic"
        if prev_state in TERMINAL:
            assert o.state == prev_state, "terminal states are absorbing"
        if ex is not None:
            execs.append(ex)
    return execs


def check_properties(qty: int, raw: list[tuple[int, int, int]]) -> None:
    """raw = [(status index, cumulative qty, price ticks)] — arbitrary, possibly contradictory updates."""
    updates = [BrokerUpdate(STATUSES[s % len(STATUSES)], c, Decimal(800 + p) / 1, "B1", "TWKEY0000000000001")
               for s, c, p in raw]
    o = submitted_order(qty)
    execs = run_updates(o, updates)
    assert sum(e.qty for e in execs) == o.filled_qty  # every unit filled is booked exactly once
    assert len({e.exec_id for e in execs}) == len(execs)  # stable, unique execution ids
    # every recorded transition is legal (events carry from/to)
    for ev in o.events:
        if ev.kind in ("late_fill", "note", "reconcile", "duplicate_at_broker", "timeout", "cancel_requested"):
            continue
        if ev.from_state is not None and ev.from_state != ev.to_state:
            assert can_transition(OrderState(ev.from_state), OrderState(ev.to_state)), ev
    # replaying the whole stream (duplicate postbacks / resync) changes nothing
    state, filled, n_events = o.state, o.filled_qty, len(o.events)
    assert run_updates(o, updates) == []
    assert (o.state, o.filled_qty) == (state, filled)
    assert len(o.events) == n_events


def test_transition_table_shape() -> None:
    for s in TERMINAL:
        assert TRANSITIONS[s] == frozenset()
    assert can_transition(OrderState.NEW, OrderState.PENDING_RISK)
    assert can_transition(OrderState.PENDING_RISK, OrderState.SUBMITTED)
    assert not can_transition(OrderState.NEW, OrderState.SUBMITTED)  # risk can never be skipped
    assert not can_transition(OrderState.SUBMITTED, OrderState.PENDING_RISK)
    assert not can_transition(OrderState.PARTIALLY_FILLED, OrderState.OPEN)
    assert not can_transition(OrderState.PARTIALLY_FILLED, OrderState.REJECTED)


def test_illegal_transition_raises() -> None:
    o = submitted_order()
    with pytest.raises(IllegalTransition):
        o.transition(OrderState.NEW, T0, "x")
    o.transition(OrderState.CANCELLED, T0, "cancel")
    with pytest.raises(IllegalTransition):
        o.transition(OrderState.OPEN, T0, "ack")


def test_partial_fills_and_average_price() -> None:
    o = submitted_order(10)
    execs = run_updates(o, [
        BrokerUpdate("ACKED", 0, None, "B1"),
        BrokerUpdate("PARTIALLY_FILLED", 4, Decimal("850"), "B1"),
        BrokerUpdate("PARTIALLY_FILLED", 4, Decimal("850"), "B1"),  # duplicate postback
        BrokerUpdate("PARTIALLY_FILLED", 7, Decimal("851"), "B1"),
        BrokerUpdate("ACKED", 0, None, "B1"),  # stale, re-ordered ack
        BrokerUpdate("FILLED", 10, Decimal("851.4"), "B1"),
    ])
    assert o.state == OrderState.FILLED and o.filled_qty == 10
    assert [e.qty for e in execs] == [4, 3, 3]
    assert [e.exec_id for e in execs] == ["B1:4", "B1:7", "B1:10"]
    assert execs[1].price == Decimal("852.3333")  # (851*7 - 850*4) / 3
    notional = sum(e.price * e.qty for e in execs)
    assert abs(notional / 10 - Decimal("851.4")) < Decimal("0.001")


def test_cancel_with_partial_fill_and_late_fill_is_booked() -> None:
    o = submitted_order(10)
    run_updates(o, [BrokerUpdate("PARTIALLY_FILLED", 3, Decimal("850"), "B1"),
                    BrokerUpdate("CANCELLED", 3, Decimal("850"), "B1")])
    assert o.state == OrderState.CANCELLED and o.filled_qty == 3
    # re-ordered: a fill that happened before the cancel arrives after it -> booked, state stays cancelled
    execs = run_updates(o, [BrokerUpdate("PARTIALLY_FILLED", 5, Decimal("850"), "B1")])
    assert [e.qty for e in execs] == [2] and o.state == OrderState.CANCELLED and o.filled_qty == 5
    assert o.events[-1].kind == "late_fill"


def test_fill_for_never_sent_order_is_ignored() -> None:
    o = Order("o2", OrderIntent("K2xxxxxx", "acc", "NSE:SBIN", "BUY", 5, limit_price=Decimal("1")))
    o.created(T0)
    changed, ex, why = o.apply_update(BrokerUpdate("FILLED", 5, Decimal("1"), "B9"), T0)
    assert not changed and ex is None and "never sent" in why and o.filled_qty == 0


def test_seeded_random_sequences() -> None:
    rng = random.Random(20261211)
    for _ in range(400):
        qty = rng.randint(1, 50)
        raw = [(rng.randrange(len(STATUSES)), rng.randint(0, qty + 5), rng.randint(0, 50))
               for _ in range(rng.randint(0, 25))]
        check_properties(qty, raw)


if HAVE_HYPOTHESIS:

    @settings(max_examples=300, deadline=None)
    @given(qty=st.integers(1, 200),
           raw=st.lists(st.tuples(st.integers(0, 6), st.integers(0, 220), st.integers(0, 100)), max_size=30))
    def test_hypothesis_state_machine_properties(qty: int, raw: list[tuple[int, int, int]]) -> None:
        check_properties(qty, raw)
