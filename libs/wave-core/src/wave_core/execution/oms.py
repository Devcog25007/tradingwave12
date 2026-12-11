"""Order Management System (Phase 7): submit, cancel, broker events, reconciliation, kill switch.

The OMS owns the order state machine (``orders.py``) and talks to a broker only through the
``BrokerAdapter`` contract. Persistence is pluggable (``OrderStore``): ``InMemoryOrderStore`` here for tests and
the sandbox, a SQL store in the API. All clocks are injected so behaviour is deterministic under test.

Guarantees (proved by tests/test_oms_*.py against MockBroker / SandboxBroker with chaos):

* **No duplicate orders.** One order per ``client_order_id`` per account: a repeated submit returns the existing
  order; a broker ``DuplicateOrder`` is resolved by reconciliation, never by re-sending under a new key.
* **No lost or double-counted fills.** Fills come from cumulative broker quantities; executions have stable ids.
* **No unreconciled orders at rest.** A timeout leaves the order ``submitted`` + ``needs_reconcile``; event-stream
  gaps, disconnects and timeouts trigger ``reconcile()`` against the broker order book. While a deployment has an
  order in that state it may not send new orders.
* **Fail closed.** Kill switch, closed session, expired broker session, disconnected order stream, risk engine
  error / missing reference price and the OPS throttle all reject *before* anything reaches the broker.
"""

from __future__ import annotations

import time as _time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from ..bars import IST
from ..brokers.base import (
    BrokerAdapter,
    BrokerError,
    BrokerOrder,
    BrokerUnavailable,
    DuplicateOrder,
    LiveTradingDisabled,
    OrderNotFound,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderType,
    Product,
    SessionExpired,
)
from .killswitch import KillSwitch, KillSwitchSet
from .orders import BrokerUpdate, Execution, Order, OrderEvent, OrderIntent, OrderState
from .positions import Fill, build_book
from .risk import OpsThrottle, RiskEngine, RiskSnapshot, default_instrument_rules, segment_of
from .session import TradingCalendar

ZERO = Decimal("0")


class OrderStore(Protocol):
    def get(self, order_id: str) -> Order | None: ...
    def by_client_id(self, account_id: str, client_order_id: str) -> Order | None: ...
    def by_broker_id(self, broker_order_id: str) -> Order | None: ...
    def add(self, order: Order) -> None: ...
    def save(self, order: Order, new_events: list[OrderEvent]) -> None: ...
    def add_execution(self, order: Order, execution: Execution) -> bool: ...
    def working(self, account_id: str | None = None) -> list[Order]: ...
    def fills(self, account_id: str) -> list[Fill]: ...


class InMemoryOrderStore:
    def __init__(self) -> None:
        self.orders: dict[str, Order] = {}
        self.executions: dict[str, Execution] = {}
        self._exec_meta: dict[str, Order] = {}

    def get(self, order_id: str) -> Order | None:
        return self.orders.get(order_id)

    def by_client_id(self, account_id: str, client_order_id: str) -> Order | None:
        for o in self.orders.values():
            if o.intent.account_id == account_id and o.client_order_id == client_order_id:
                return o
        return None

    def by_broker_id(self, broker_order_id: str) -> Order | None:
        for o in self.orders.values():
            if o.broker_order_id == broker_order_id:
                return o
        return None

    def add(self, order: Order) -> None:
        self.orders[order.id] = order

    def save(self, order: Order, new_events: list[OrderEvent]) -> None:
        self.orders[order.id] = order

    def add_execution(self, order: Order, execution: Execution) -> bool:
        if execution.exec_id in self.executions:
            return False
        self.executions[execution.exec_id] = execution
        self._exec_meta[execution.exec_id] = order
        return True

    def working(self, account_id: str | None = None) -> list[Order]:
        return [o for o in self.orders.values()
                if (account_id is None or o.intent.account_id == account_id)
                and (not o.terminal or o.needs_reconcile)]

    def fills(self, account_id: str) -> list[Fill]:
        out = []
        for eid, e in self.executions.items():
            o = self._exec_meta[eid]
            if o.intent.account_id == account_id:
                out.append(Fill(e.symbol, e.side, e.qty, e.price, e.ts, o.intent.strategy_id, o.intent.deployment_id))
        return out


@dataclass
class ReconcileReport:
    checked: int = 0
    updated: int = 0
    resolved_not_found: int = 0
    unresolved: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)  # broker orders carrying our keys that we do not know
    error: str | None = None

    @property
    def clean(self) -> bool:
        return self.error is None and not self.unresolved and not self.orphans

    def to_dict(self) -> dict[str, Any]:
        return {"checked": self.checked, "updated": self.updated, "resolved_not_found": self.resolved_not_found,
                "unresolved": list(self.unresolved), "orphans": list(self.orphans), "error": self.error,
                "clean": self.clean}


@dataclass
class KillReport:
    switch: KillSwitch
    cancelled: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)  # cancel not yet confirmed (timeout) -> reconcile
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"switch_id": self.switch.id, "scope": self.switch.scope, "target": self.switch.target,
                "cancelled": len(self.cancelled), "pending": len(self.pending), "elapsed_ms": round(self.elapsed_ms, 2)}


def _now() -> datetime:
    return datetime.now(UTC)


class OrderManager:
    def __init__(
        self,
        broker: BrokerAdapter,
        store: OrderStore | None = None,
        *,
        risk: RiskEngine | None,
        calendar: TradingCalendar,
        kill_switches: KillSwitchSet | None = None,
        throttle: OpsThrottle | None = None,
        clock: Callable[[], datetime] = _now,
        mono: Callable[[], float] = _time.monotonic,
        ltp: Callable[[str], Decimal | None] | None = None,
        confirm_live: bool = False,
        on_session_expired: Callable[[], None] | None = None,
        on_event: Callable[[Order, OrderEvent], None] | None = None,
        reconcile_grace: timedelta = timedelta(seconds=5),
        id_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
    ) -> None:
        self.broker = broker
        self.store: OrderStore = store if store is not None else InMemoryOrderStore()
        self.risk = risk
        self.calendar = calendar
        self.kill_switches = kill_switches or KillSwitchSet()
        self.throttle = throttle or OpsThrottle()
        self.clock = clock
        self.mono = mono
        self.ltp = ltp or self._broker_ltp
        self.confirm_live = confirm_live  # only ever True for a real adapter behind every gate (never in Phase 7)
        self.on_session_expired = on_session_expired
        self.on_event = on_event
        self.reconcile_grace = reconcile_grace
        self.id_factory = id_factory
        self.broker_session_ok = True
        self.stream_connected = True
        self.stream_seq = 0  # last order-update sequence number applied
        self.stats = {"duplicate_submits": 0, "duplicate_events": 0, "gaps": 0, "resyncs": 0, "orphan_events": 0}

    # ------------------------------------------------------------------ helpers
    def _broker_ltp(self, symbol: str) -> Decimal | None:
        try:
            q = self.broker.quote(symbol)
        except BrokerError:
            return None
        v = q.get("ltp")
        return Decimal(str(v)) if v is not None else None

    def _persist(self, order: Order, before: int) -> None:
        new = order.events[before:]
        self.store.save(order, new)
        if self.on_event:
            for ev in new:
                self.on_event(order, ev)

    def _reject(self, order: Order, reason: str, **detail: Any) -> Order:
        before = len(order.events)
        order.transition(OrderState.REJECTED, self.clock(), "reject", reason=reason, **detail)
        self._persist(order, before)
        return order

    def snapshot(self, account_id: str) -> RiskSnapshot:
        fills = self.store.fills(account_id)
        today = self.clock().astimezone(IST).date()
        book = build_book(fills, today=today)
        ltp: dict[str, Decimal] = {}
        working = [o for o in self.store.working(account_id) if not o.terminal]
        for sym in {*book.keys(), *(o.intent.symbol for o in working)}:
            px = self.ltp(sym)
            if px is not None:
                ltp[sym] = px
        strat: dict[str, Decimal] = {}
        for k, p in build_book(fills, key="strategy").items():
            sid = k.split("|", 1)[0]
            if sid != "-":
                strat[sid] = strat.get(sid, ZERO) + p.exposure(ltp.get(p.symbol))
        realized = sum((p.realized_today for p in book.values()), ZERO)
        return RiskSnapshot(book, strat, working, ltp, realized)

    def deployment_blocked(self, deployment_id: str | None) -> bool:
        if not deployment_id:
            return False
        return any(o.needs_reconcile and o.intent.deployment_id == deployment_id for o in self.store.working())

    # ------------------------------------------------------------------ submit
    def submit(self, intent: OrderIntent, *, snapshot: RiskSnapshot | None = None) -> Order:
        existing = self.store.by_client_id(intent.account_id, intent.client_order_id)
        if existing is not None:
            self.stats["duplicate_submits"] += 1
            return existing
        now = self.clock()
        order = Order(self.id_factory(), intent)
        order.created(now)
        self.store.add(order)
        if self.on_event:
            self.on_event(order, order.events[-1])
        # --- gates that never reach risk or the broker
        ks = self.kill_switches.blocking(intent)
        if ks is not None:
            return self._reject(order, "kill_switch", scope=ks.scope, switch_id=ks.id)
        st = self.calendar.status(intent.exchange, now)
        if not st.is_open:
            return self._reject(order, "market_closed", session=st.reason)
        if not self.broker_session_ok:
            return self._reject(order, "broker_session_expired")
        if not self.stream_connected:
            return self._reject(order, "order_stream_disconnected")
        if self.deployment_blocked(intent.deployment_id):
            return self._reject(order, "unreconciled_orders")
        before = len(order.events)
        order.transition(OrderState.PENDING_RISK, now, "risk", session=st.reason)
        self._persist(order, before)
        # --- risk (fail closed)
        if self.risk is None:
            return self._reject(order, "risk_unavailable", message="risk engine not configured")
        try:
            snap = snapshot if snapshot is not None else self.snapshot(intent.account_id)
            decision = self.risk.check(intent, snap)
        except Exception as exc:  # noqa: BLE001 - any risk failure rejects the order
            return self._reject(order, "risk_unavailable", message=f"{type(exc).__name__}: {exc}"[:200])
        if not decision.approved:
            return self._reject(order, decision.code, message=decision.message,
                                checks=[c.name for c in decision.checks])
        seg = segment_of(intent.symbol, getattr(self.risk, "rules", default_instrument_rules))
        rate = self.risk.limits.max_orders_per_second
        if not self.throttle.try_acquire(f"{intent.account_id}|{seg}", self.mono(), rate):
            return self._reject(order, "ops_throttle", segment=seg, limit_per_sec=rate or self.throttle.rate)
        # --- send
        before = len(order.events)
        order.transition(OrderState.SUBMITTED, self.clock(), "submit", algo_tag=intent.algo_tag, segment=seg,
                         reducing=decision.reducing or None)
        self._persist(order, before)
        req = OrderRequest(intent.client_order_id, intent.algo_tag, intent.symbol, OrderSide(intent.side), intent.qty,
                           OrderType(intent.order_type), Product(intent.product), intent.limit_price,
                           intent.trigger_price)
        before = len(order.events)
        try:
            bo = self.broker.place_order(req, confirm_live=self.confirm_live)
        except DuplicateOrder:
            order.needs_reconcile = True
            order.note(self.clock(), "duplicate_at_broker", note="broker already has this key; reconciling")
            self._persist(order, before)
            self.reconcile_order(order)
            return order
        except SessionExpired as exc:
            self.broker_session_ok = False
            if self.on_session_expired:
                self.on_session_expired()
            # SessionExpired is raised on the broker's auth answer: the order was not accepted
            order.transition(OrderState.REJECTED, self.clock(), "reject", reason="broker_session_expired",
                             message=str(exc)[:200])
            self._persist(order, before)
            return order
        except LiveTradingDisabled as exc:
            order.transition(OrderState.REJECTED, self.clock(), "reject", reason="live_trading_disabled",
                             message=str(exc)[:200])
            self._persist(order, before)
            return order
        except OrderRejected as exc:
            order.transition(OrderState.REJECTED, self.clock(), "reject", reason="broker_rejected",
                             message=str(exc)[:200])
            self._persist(order, before)
            return order
        except (BrokerUnavailable, TimeoutError, BrokerError) as exc:
            order.needs_reconcile = True
            order.note(self.clock(), "timeout", message=str(exc)[:200])
            self._persist(order, before)
            return order
        self._apply_broker_order(order, bo, "place_response", before)
        return order

    # ------------------------------------------------------------------ broker updates
    def _apply(self, order: Order, u: BrokerUpdate, before: int | None = None) -> bool:
        b = len(order.events) if before is None else before
        changed, execution, _ = order.apply_update(u, self.clock())
        if execution is not None:
            self.store.add_execution(order, execution)
        if changed or len(order.events) != b:
            self._persist(order, b)
        else:
            self.store.save(order, [])
        return changed

    def _apply_broker_order(self, order: Order, bo: BrokerOrder, source: str, before: int | None = None) -> bool:
        text = (bo.events[-1].get("text") if bo.events else None) if bo.status.value == "REJECTED" else None
        return self._apply(order, BrokerUpdate(bo.status.value, bo.filled_qty, bo.avg_price, bo.broker_order_id,
                                               bo.client_order_id, None, text, source), before)

    def on_broker_event(self, payload: dict[str, Any]) -> Order | None:
        """Postback / WebSocket order update. Duplicates are harmless; a sequence gap triggers a resync."""
        try:
            ev = self.broker.normalize_postback(payload)
        except (BrokerError, KeyError, ValueError):
            self.stats["orphan_events"] += 1
            return None
        seq = ev.get("seq")
        gap = False
        if isinstance(seq, int):
            if seq <= self.stream_seq:
                self.stats["duplicate_events"] += 1
            elif seq > self.stream_seq + 1:
                gap = True
                self.stats["gaps"] += 1
            self.stream_seq = max(self.stream_seq, seq)
        order = None
        if ev.get("broker_order_id"):
            order = self.store.by_broker_id(str(ev["broker_order_id"]))
        if order is None and ev.get("client_order_id"):
            order = self._find_client(str(ev["client_order_id"]))
        if order is None:
            self.stats["orphan_events"] += 1
        else:
            avg = ev.get("avg_price")
            self._apply(order, BrokerUpdate(str(ev["status"]), int(ev.get("filled_qty") or 0),
                                            Decimal(str(avg)) if avg not in (None, "") else None,
                                            ev.get("broker_order_id"), ev.get("client_order_id"), seq,
                                            ev.get("text"), "postback"))
        if gap:
            self.stats["resyncs"] += 1
            self.reconcile()
        return order

    def _find_client(self, client_order_id: str) -> Order | None:
        for o in self.store.working():
            if o.client_order_id == client_order_id:
                return o
        return None

    def pump(self, events: Iterable[dict[str, Any]]) -> int:
        n = 0
        for e in events:
            self.on_broker_event(e)
            n += 1
        return n

    # ------------------------------------------------------------------ connectivity / session hooks
    def on_disconnect(self) -> None:
        self.stream_connected = False

    def on_reconnect(self) -> ReconcileReport:
        self.stream_connected = True
        self.stats["resyncs"] += 1
        return self.reconcile()

    def session_restored(self) -> None:
        self.broker_session_ok = True

    # ------------------------------------------------------------------ reconciliation
    def reconcile_order(self, order: Order) -> bool:
        return not self.reconcile(only=[order]).unresolved

    def reconcile(self, account_id: str | None = None, *, only: list[Order] | None = None,
                  force: bool = False, retry_cancel: bool = True) -> ReconcileReport:
        rep = ReconcileReport()
        try:
            book = self.broker.order_book()
        except BrokerError as exc:
            rep.error = f"{type(exc).__name__}: {exc}"[:200]
            for o in only or self.store.working(account_id):
                if not o.terminal:
                    rep.unresolved.append(o.id)
            return rep
        by_bid = {b.broker_order_id: b for b in book}
        by_cid = {b.client_order_id: b for b in book}
        targets = only if only is not None else self.store.working(account_id)
        now = self.clock()
        known: set[str] = set()
        for o in targets:
            rep.checked += 1
            bo = by_bid.get(o.broker_order_id or "") or by_cid.get(o.client_order_id)
            if bo is not None:
                known.add(bo.broker_order_id)
                if self._apply_broker_order(o, bo, "order_book"):
                    rep.updated += 1
                if retry_cancel and o.cancel_requested and not o.terminal:
                    self._send_cancel(o)
                if o.needs_reconcile:
                    rep.unresolved.append(o.id)
                continue
            if o.terminal:
                o.needs_reconcile = False
                self.store.save(o, [])
                continue
            # not at the broker
            if o.state == OrderState.SUBMITTED and o.broker_order_id is None:
                age = now - (o.submitted_at or now)
                if force or age >= self.reconcile_grace:
                    before = len(o.events)
                    o.transition(OrderState.REJECTED, now, "reconcile", reason="not_found_at_broker",
                                 note="never reached the broker; safe to re-send under a new attempt key")
                    self._persist(o, before)
                    rep.resolved_not_found += 1
                    continue
            o.needs_reconcile = True
            self.store.save(o, [])
            rep.unresolved.append(o.id)
        if only is None:
            for b in book:
                if b.broker_order_id in known:
                    continue
                o = self.store.by_broker_id(b.broker_order_id)
                if o is None:
                    o = self.store.by_client_id(account_id, b.client_order_id) if account_id else None
                if o is None and account_id is None:
                    o = self._find_any_client(b.client_order_id)
                if o is None:
                    rep.orphans.append(b.broker_order_id)
        return rep

    def _find_any_client(self, client_order_id: str) -> Order | None:
        get_all = getattr(self.store, "orders", None)
        if isinstance(get_all, dict):
            for o in get_all.values():
                if o.client_order_id == client_order_id:
                    return o
        return self._find_client(client_order_id)

    # ------------------------------------------------------------------ cancel / kill
    def _send_cancel(self, order: Order) -> bool:
        before = len(order.events)
        try:
            bo = self.broker.cancel_order(order.broker_order_id or "", confirm_live=self.confirm_live)
        except (OrderRejected, OrderNotFound):
            self.reconcile(only=[order], retry_cancel=False)  # already terminal / unknown at the broker
            return order.terminal
        except LiveTradingDisabled as exc:
            order.note(self.clock(), "cancel_failed", message=str(exc)[:200])
            self._persist(order, before)
            return False
        except BrokerError as exc:
            order.needs_reconcile = True
            order.note(self.clock(), "cancel_timeout", message=str(exc)[:200])
            self._persist(order, before)
            return False
        self._apply_broker_order(order, bo, "place_response", before)
        return order.terminal

    def cancel(self, order: Order, *, reason: str = "user") -> Order:
        if order.terminal:
            return order
        before = len(order.events)
        if not order.cancel_requested:
            order.cancel_requested = True
            order.note(self.clock(), "cancel_requested", reason=reason)
            self._persist(order, before)
        if order.state in (OrderState.NEW, OrderState.PENDING_RISK):
            return self._reject(order, "cancelled_before_submit")
        if order.broker_order_id is None:
            self.reconcile(only=[order])  # find out whether it reached the broker; cancel follows if so
            return order
        self._send_cancel(order)
        return order

    def cancel_where(self, pred: Callable[[Order], bool], *, reason: str) -> tuple[list[str], list[str]]:
        done, pending = [], []
        for o in list(self.store.working()):
            if o.terminal or not pred(o):
                continue
            self.cancel(o, reason=reason)
            (done if o.terminal else pending).append(o.id)
        return done, pending

    def kill(self, ks: KillSwitch) -> KillReport:
        t0 = _time.perf_counter()
        self.kill_switches.engage(ks)
        done, pending = self.cancel_where(lambda o: ks.matches(o.intent), reason=f"kill_switch:{ks.scope}")
        return KillReport(ks, done, pending, (_time.perf_counter() - t0) * 1000)
