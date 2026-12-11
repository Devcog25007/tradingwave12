"""OMS order model and state machine (Phase 7).

States (``OrderState``)::

    NEW ──▶ PENDING_RISK ──▶ SUBMITTED ──▶ OPEN ──▶ PARTIALLY_FILLED ──▶ FILLED
     │            │              │          │              │
     └──▶ REJECTED ◀─────────────┴──────────┘              ├──▶ CANCELLED
                                 ├──▶ CANCELLED / EXPIRED ◀┘──▶ EXPIRED
                                 └──▶ PARTIALLY_FILLED / FILLED (ack lost, fills arrive first)

* ``SUBMITTED`` means "sent to the broker, outcome not yet known". A timeout leaves the order here with
  ``needs_reconcile=True``; only a broker answer (postback, order book) moves it on. It never goes back to
  ``PENDING_RISK`` and is never re-sent under a new idempotency key automatically.
* Terminal states (``FILLED``, ``CANCELLED``, ``REJECTED``, ``EXPIRED``) are absorbing.
* ``filled_qty`` is monotonic, ``0 <= filled_qty <= qty``; ``FILLED`` iff ``filled_qty == qty``;
  ``PARTIALLY_FILLED`` iff ``0 < filled_qty < qty``. A cancelled/expired order may carry a partial fill.
* Broker updates carry the **cumulative** filled quantity and average price, so a duplicated or re-ordered
  postback can never double-count a fill: only an increase in the cumulative quantity creates an execution,
  and its id is ``<broker_order_id>:<cumulative qty>`` (stable across duplicates and resyncs).

Every accepted transition appends an ``OrderEvent``; rejected (illegal or stale) updates are reported back to
the caller and change nothing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any


class OrderState(str, Enum):
    NEW = "new"
    PENDING_RISK = "pending_risk"
    SUBMITTED = "submitted"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    EXPIRED = "expired"

    @property
    def terminal(self) -> bool:
        return self in TERMINAL

    @property
    def working(self) -> bool:
        """At (or possibly at) the broker and able to trade."""
        return self in (OrderState.SUBMITTED, OrderState.OPEN, OrderState.PARTIALLY_FILLED)


TERMINAL = frozenset({OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED, OrderState.EXPIRED})

TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.NEW: frozenset({OrderState.PENDING_RISK, OrderState.REJECTED}),
    OrderState.PENDING_RISK: frozenset({OrderState.SUBMITTED, OrderState.REJECTED}),
    OrderState.SUBMITTED: frozenset({OrderState.OPEN, OrderState.PARTIALLY_FILLED, OrderState.FILLED,
                                     OrderState.CANCELLED, OrderState.REJECTED, OrderState.EXPIRED}),
    OrderState.OPEN: frozenset({OrderState.PARTIALLY_FILLED, OrderState.FILLED, OrderState.CANCELLED,
                                OrderState.REJECTED, OrderState.EXPIRED}),
    OrderState.PARTIALLY_FILLED: frozenset({OrderState.PARTIALLY_FILLED, OrderState.FILLED, OrderState.CANCELLED,
                                            OrderState.EXPIRED}),
    OrderState.FILLED: frozenset(),
    OrderState.CANCELLED: frozenset(),
    OrderState.REJECTED: frozenset(),
    OrderState.EXPIRED: frozenset(),
}

# Broker-reported status (wave_core.brokers.OrderStatus values) -> OMS state.
BROKER_STATUS: dict[str, OrderState] = {
    "ACKED": OrderState.OPEN,
    "OPEN": OrderState.OPEN,
    "PARTIALLY_FILLED": OrderState.PARTIALLY_FILLED,
    "FILLED": OrderState.FILLED,
    "CANCELLED": OrderState.CANCELLED,
    "REJECTED": OrderState.REJECTED,
    "EXPIRED": OrderState.EXPIRED,
}


class IllegalTransition(ValueError):
    pass


def can_transition(src: OrderState, dst: OrderState) -> bool:
    return dst in TRANSITIONS[src]


@dataclass(frozen=True)
class OrderIntent:
    """What the strategy runtime (or a user) asks the OMS to do. ``client_order_id`` is the idempotency key."""

    client_order_id: str
    account_id: str
    symbol: str  # canonical EXCHANGE:SYMBOL
    side: str  # BUY | SELL
    qty: int
    order_type: str = "LIMIT"  # LIMIT | SL (MARKET / SL-M refused by the risk rule table)
    product: str = "MIS"
    limit_price: Decimal | None = None
    trigger_price: Decimal | None = None
    deployment_id: str | None = None
    strategy_id: str | None = None
    user_id: str | None = None
    org_id: str | None = None
    algo_tag: str = ""  # exchange algo ID (or generic tag) carried on every order (C-ALGOID)
    source: str = "manual"  # manual | strategy | kill_switch | square_off

    @property
    def exchange(self) -> str:
        return self.symbol.split(":", 1)[0]


@dataclass
class OrderEvent:
    seq: int
    ts: datetime
    from_state: str | None
    to_state: str
    kind: str  # created | risk | submit | ack | fill | cancel | reject | expire | reconcile | note
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        return d


@dataclass(frozen=True)
class Execution:
    exec_id: str  # "<broker_order_id>:<cumulative filled qty>" — stable across duplicate postbacks
    order_id: str
    symbol: str
    side: str
    qty: int
    price: Decimal
    ts: datetime


@dataclass(frozen=True)
class BrokerUpdate:
    """Canonical broker order update (postback, WebSocket message or an order-book row)."""

    status: str  # wave_core.brokers.OrderStatus value
    filled_qty: int  # cumulative
    avg_price: Decimal | None
    broker_order_id: str | None = None
    client_order_id: str | None = None
    seq: int | None = None  # stream sequence number when the source has one
    text: str | None = None
    source: str = "postback"  # postback | websocket | order_book | place_response


@dataclass
class Order:
    id: str
    intent: OrderIntent
    state: OrderState = OrderState.NEW
    filled_qty: int = 0
    avg_fill_price: Decimal | None = None
    broker_order_id: str | None = None
    reject_reason: str | None = None
    needs_reconcile: bool = False
    cancel_requested: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    submitted_at: datetime | None = None
    events: list[OrderEvent] = field(default_factory=list)
    version: int = 0

    # --- convenience -----------------------------------------------------------------
    @property
    def client_order_id(self) -> str:
        return self.intent.client_order_id

    @property
    def qty(self) -> int:
        return self.intent.qty

    @property
    def remaining_qty(self) -> int:
        return self.intent.qty - self.filled_qty

    @property
    def terminal(self) -> bool:
        return self.state.terminal

    def check_invariants(self) -> None:
        assert 0 <= self.filled_qty <= self.qty, (self.filled_qty, self.qty)
        if self.state == OrderState.FILLED:
            assert self.filled_qty == self.qty
        if self.state == OrderState.PARTIALLY_FILLED:
            assert 0 < self.filled_qty < self.qty
        if self.state in (OrderState.NEW, OrderState.PENDING_RISK):
            assert self.filled_qty == 0
        if self.filled_qty:
            assert self.avg_fill_price is not None

    # --- transitions ----------------------------------------------------------------
    def _event(self, ts: datetime, src: OrderState | None, kind: str, **detail: Any) -> OrderEvent:
        ev = OrderEvent(len(self.events) + 1, ts, src.value if src else None, self.state.value, kind,
                        {k: v for k, v in detail.items() if v is not None})
        self.events.append(ev)
        self.updated_at = ts
        self.version += 1
        return ev

    def created(self, ts: datetime) -> OrderEvent:
        self.created_at = ts
        return self._event(ts, None, "created", source=self.intent.source, algo_tag=self.intent.algo_tag)

    def transition(self, dst: OrderState, ts: datetime, kind: str, **detail: Any) -> OrderEvent:
        if not can_transition(self.state, dst):
            raise IllegalTransition(f"{self.state.value} -> {dst.value}")
        src = self.state
        self.state = dst
        if dst == OrderState.REJECTED and detail.get("reason"):
            self.reject_reason = str(detail["reason"])
        if dst == OrderState.SUBMITTED:
            self.submitted_at = ts
        if dst.terminal:
            self.needs_reconcile = False
        return self._event(ts, src, kind, **detail)

    def note(self, ts: datetime, kind: str, **detail: Any) -> OrderEvent:
        return self._event(ts, self.state, kind, **detail)

    def apply_update(self, u: BrokerUpdate, ts: datetime) -> tuple[bool, Execution | None, str]:
        """Apply a broker update. Returns (changed, new execution or None, explanation).

        Idempotent: replaying the same update (or an older one) changes nothing.
        """
        if u.broker_order_id and self.broker_order_id and u.broker_order_id != self.broker_order_id:
            return False, None, "broker_order_id mismatch"
        target = BROKER_STATUS.get(u.status.upper())
        if target is None:
            return False, None, f"unknown broker status {u.status!r}"
        if u.broker_order_id and not self.broker_order_id:
            self.broker_order_id = u.broker_order_id
        resolved = self.needs_reconcile and self.submitted_at is not None
        self.needs_reconcile = False  # any broker answer about this order resolves "sent, outcome unknown"
        cum = max(0, min(int(u.filled_qty or 0), self.qty))
        execution: Execution | None = None
        changed = False
        # 1) fills: only an increase of the cumulative quantity counts (dedupes duplicates / stale updates)
        if cum > self.filled_qty:
            if self.submitted_at is None:
                return False, None, f"fill reported for an order that was never sent ({self.state.value})"
            delta = cum - self.filled_qty
            new_avg = Decimal(str(u.avg_price)) if u.avg_price is not None else None
            if new_avg is None:
                return False, None, "fill without a price"
            if self.filled_qty and self.avg_fill_price is not None:
                px = (new_avg * cum - self.avg_fill_price * self.filled_qty) / delta
            else:
                px = new_avg
            px = px.quantize(Decimal("0.0001"))
            bid = self.broker_order_id or u.broker_order_id or self.id
            execution = Execution(f"{bid}:{cum}", self.id, self.intent.symbol, self.intent.side, delta, px, ts)
            self.filled_qty = cum
            self.avg_fill_price = new_avg
            changed = True
            if not self.state.terminal:
                dst = OrderState.FILLED if cum == self.qty else OrderState.PARTIALLY_FILLED
                self.transition(dst, ts, "fill", qty=delta, price=str(px), cumulative=cum, source=u.source,
                                broker_order_id=self.broker_order_id)
            else:
                # The broker is the source of truth for trades: a fill reported after we saw a terminal state
                # (cancel/fill race) is still booked, never dropped. Terminal states stay absorbing.
                self.note(ts, "late_fill", qty=delta, price=str(px), cumulative=cum, source=u.source)
        # 2) status (without fill change)
        if self.state.terminal:
            return changed, execution, "terminal"
        if target in (OrderState.PARTIALLY_FILLED, OrderState.FILLED):
            # status says (partially) filled but the cumulative qty did not move: nothing more to do
            if self.state == OrderState.SUBMITTED and not changed:
                self.transition(OrderState.OPEN, ts, "ack", source=u.source, broker_order_id=self.broker_order_id)
                changed = True
            return changed, execution, "fill status"
        if target == self.state:
            if resolved:
                self.note(ts, "reconcile", broker_status=u.status, source=u.source)
                changed = True
            return changed, execution, "no-op"
        if target == OrderState.OPEN and self.state == OrderState.PARTIALLY_FILLED:
            return changed, execution, "stale ack ignored"
        if not can_transition(self.state, target):
            return changed, execution, f"illegal {self.state.value}->{target.value} ignored"
        kind = {OrderState.OPEN: "ack", OrderState.CANCELLED: "cancel", OrderState.REJECTED: "reject",
                OrderState.EXPIRED: "expire"}[target]
        self.transition(target, ts, kind, source=u.source, broker_order_id=self.broker_order_id,
                        reason=(u.text or "rejected by broker") if target == OrderState.REJECTED else None, text=u.text)
        return True, execution, "status"

    # --- serialisation ------------------------------------------------------------
    def to_public(self) -> dict[str, Any]:
        i = self.intent
        return {
            "id": self.id, "client_order_id": i.client_order_id, "account_id": i.account_id,
            "deployment_id": i.deployment_id, "strategy_id": i.strategy_id, "symbol": i.symbol, "side": i.side,
            "qty": i.qty, "order_type": i.order_type, "product": i.product,
            "limit_price": str(i.limit_price) if i.limit_price is not None else None,
            "trigger_price": str(i.trigger_price) if i.trigger_price is not None else None,
            "algo_tag": i.algo_tag, "source": i.source, "state": self.state.value, "filled_qty": self.filled_qty,
            "avg_fill_price": str(self.avg_fill_price) if self.avg_fill_price is not None else None,
            "broker_order_id": self.broker_order_id, "reject_reason": self.reject_reason,
            "needs_reconcile": self.needs_reconcile, "cancel_requested": self.cancel_requested,
            "events": [e.to_dict() for e in self.events],
        }
