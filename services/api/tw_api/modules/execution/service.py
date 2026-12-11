"""Execution service layer: wires the wave-core OMS to the database, the sandbox broker, risk limits, kill switches
and the audit chain.

* Each request builds an ``OrderManager`` for one execution account under a per-account lock (process lock, plus a
  transaction-scoped advisory lock on Postgres), applies the operation, drains the sandbox's order-update stream
  back into the OMS, persists, and commits once. Every order transition is appended to the hash-chained audit log
  in the same transaction (``order.<kind>``).
* ``SqlOrderStore`` implements the OMS ``OrderStore`` protocol on ``orders`` / ``order_events`` / ``executions``.
* The sandbox broker is process-local. When a process (re)starts it is rebuilt from the persisted working orders
  and positions, so a restart does not orphan orders. A multi-instance deployment would move it (and the OPS
  throttle buckets) to a shared service / Redis — see docs/11.
* Only ``kind='sandbox'`` accounts ever reach an adapter here. Real-broker accounts are refused upstream by the live
  gate (``gates.py``) and, if one ever got this far, ``SandboxBroker`` is the only adapter this module constructs.
"""

from __future__ import annotations

import logging
import random
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session
from wave_core.bars import IST
from wave_core.execution import (
    PLATFORM_DEFAULT_LIMITS,
    SANDBOX_CALENDAR,
    Execution,
    Fill,
    KillSwitch,
    KillSwitchSet,
    OpsThrottle,
    Order,
    OrderEvent,
    OrderIntent,
    OrderManager,
    OrderState,
    RiskEngine,
    RiskLimits,
    SandboxBroker,
    build_book,
    merge_limits,
)
from wave_core.instruments import get_instrument
from wave_core.synthetic import SyntheticDataError, generate_bars

from ...core.db import utcnow
from ...core.deps import Ctx
from ...core.security import decrypt, verify_totp
from ..audit.service import append
from .models import ExecutionAccount, ExecutionRow, KillSwitchRow, LiveDeployment, OrderEventRow, OrderRow, RiskLimitRow

log = logging.getLogger("tw_api.execution")
TERMINAL_STATES = ("filled", "cancelled", "rejected", "expired")
ACTIVE_KS = ("active", "release_pending")
THROTTLE = OpsThrottle()
_SANDBOXES: dict[uuid.UUID, SandboxBroker] = {}
_LOCKS: dict[uuid.UUID, threading.RLock] = {}
_REG_LOCK = threading.Lock()


def reset_sandboxes() -> None:
    """Tests: forget process-local sandbox state (simulates a restart)."""
    with _REG_LOCK:
        _SANDBOXES.clear()


def _lock_for(account_id: uuid.UUID) -> threading.RLock:
    with _REG_LOCK:
        return _LOCKS.setdefault(account_id, threading.RLock())


@contextmanager
def account_lock(db: Session, account_id: uuid.UUID) -> Iterator[None]:
    lk = _lock_for(account_id)
    with lk:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"oms:{account_id}"})
        yield


# ------------------------------------------------------------------ prices (synthetic market data)


def tick_round(px: Decimal, symbol: str) -> Decimal:
    inst = get_instrument(symbol)
    tick = Decimal(str(inst.tick_size)) if inst else Decimal("0.05")
    return (px / tick).quantize(Decimal("1")) * tick


def synthetic_ltp(symbol: str) -> Decimal | None:
    inst = get_instrument(symbol)
    if inst is None:
        return None
    now = datetime.now(IST)
    try:
        bars = generate_bars(symbol, "15m", (now - timedelta(days=10)).date(), now.date(), until=now)
    except SyntheticDataError:
        bars = None
    if bars is None or len(bars) == 0:
        return tick_round(Decimal(str(inst.base_price)), symbol)
    return tick_round(Decimal(str(round(float(bars.close[-1]), 2))), symbol)


def sandbox_for(db: Session, acc: ExecutionAccount) -> SandboxBroker:
    if acc.kind != "sandbox":  # defence in depth: real-broker accounts never get an adapter here
        raise HTTPException(403, "Live trading disabled pending regulatory gate")
    with _REG_LOCK:
        b = _SANDBOXES.get(acc.id)
    if b is not None:
        return b
    b = SandboxBroker(cash=acc.starting_cash, max_fill_per_tick=None)
    b._seq = acc.event_seq  # continue the order-update stream numbering across restarts
    rows = db.execute(select(OrderRow).where(OrderRow.account_id == acc.id,
                                             OrderRow.broker_order_id.is_not(None))).scalars().all()
    status_of = {"open": "ACKED", "submitted": "ACKED", "partially_filled": "PARTIALLY_FILLED", "filled": "FILLED",
                 "cancelled": "CANCELLED", "rejected": "REJECTED", "expired": "EXPIRED"}
    symbols = set()
    for r in rows:
        symbols.add(r.symbol)
        b.restore_order(broker_order_id=r.broker_order_id or "", client_order_id=r.client_order_id,
                        algo_id=r.algo_tag, symbol=r.symbol, side=r.side, qty=r.qty, order_type=r.order_type,
                        product=r.product, status=status_of.get(r.state, "ACKED"), filled_qty=r.filled_qty,
                        avg_price=r.avg_fill_price, limit_price=r.limit_price, trigger_price=r.trigger_price)
    for key, p in build_book(_fills(db, acc.id)).items():
        b.restore_position(p.symbol, "MIS", p.net_qty, p.avg_price)
        symbols.add(p.symbol)
    for s in symbols:
        px = synthetic_ltp(s)
        if px is not None:
            b._quotes[s] = px  # seed without triggering fills
    with _REG_LOCK:
        _SANDBOXES.setdefault(acc.id, b)
        return _SANDBOXES[acc.id]


def ensure_quote(b: SandboxBroker, symbol: str) -> Decimal | None:
    q = b.quotes().get(symbol)
    if q is None:
        q = synthetic_ltp(symbol)
        if q is not None:
            b._quotes[symbol] = q
    return q


def random_walk(b: SandboxBroker, symbol: str, rng: random.Random) -> Decimal:
    cur = ensure_quote(b, symbol) or Decimal("100")
    step = Decimal(str(round(rng.gauss(0, 0.0015), 5)))
    return max(tick_round(cur * (1 + step), symbol), Decimal("0.05"))


# ------------------------------------------------------------------ SQL order store


def _fills(db: Session, account_id: uuid.UUID) -> list[Fill]:
    rows = db.execute(select(ExecutionRow).where(ExecutionRow.account_id == account_id)
                      .order_by(ExecutionRow.ts)).scalars()
    return [Fill(r.symbol, r.side, r.qty, r.price, r.ts, str(r.strategy_id) if r.strategy_id else None,
                 str(r.deployment_id) if r.deployment_id else None) for r in rows]


def _intent(r: OrderRow) -> OrderIntent:
    return OrderIntent(r.client_order_id, str(r.account_id), r.symbol, r.side, r.qty, r.order_type, r.product,
                       r.limit_price, r.trigger_price, str(r.deployment_id) if r.deployment_id else None,
                       str(r.strategy_id) if r.strategy_id else None, str(r.user_id), str(r.org_id), r.algo_tag,
                       r.source)


class SqlOrderStore:
    def __init__(self, db: Session, acc: ExecutionAccount) -> None:
        self.db = db
        self.acc = acc
        self._orders: dict[str, Order] = {}
        self._rows: dict[str, OrderRow] = {}

    def _load(self, r: OrderRow) -> Order:
        key = str(r.id)
        if key in self._orders:
            return self._orders[key]
        evs = self.db.execute(select(OrderEventRow).where(OrderEventRow.order_id == r.id)
                              .order_by(OrderEventRow.seq)).scalars().all()
        o = Order(key, _intent(r), OrderState(r.state), r.filled_qty, r.avg_fill_price, r.broker_order_id,
                  r.reject_reason, r.needs_reconcile, r.cancel_requested, r.created_at, r.updated_at, r.submitted_at,
                  [OrderEvent(e.seq, e.ts, e.from_state, e.to_state, e.kind, dict(e.detail or {})) for e in evs],
                  r.version)
        self._orders[key] = o
        self._rows[key] = r
        return o

    def _q(self) -> Any:
        return select(OrderRow).where(OrderRow.account_id == self.acc.id)

    def get(self, order_id: str) -> Order | None:
        if order_id in self._orders:
            return self._orders[order_id]
        r = self.db.execute(self._q().where(OrderRow.id == uuid.UUID(order_id))).scalar_one_or_none()
        return self._load(r) if r else None

    def by_client_id(self, account_id: str, client_order_id: str) -> Order | None:
        if account_id != str(self.acc.id):
            return None
        r = self.db.execute(self._q().where(OrderRow.client_order_id == client_order_id)).scalar_one_or_none()
        return self._load(r) if r else None

    def by_broker_id(self, broker_order_id: str) -> Order | None:
        r = self.db.execute(self._q().where(OrderRow.broker_order_id == broker_order_id)).scalars().first()
        return self._load(r) if r else None

    def add(self, order: Order) -> None:
        i = order.intent
        r = OrderRow(id=uuid.UUID(order.id), org_id=self.acc.org_id, user_id=uuid.UUID(i.user_id or str(self.acc.user_id)),
                     account_id=self.acc.id, deployment_id=uuid.UUID(i.deployment_id) if i.deployment_id else None,
                     strategy_id=uuid.UUID(i.strategy_id) if i.strategy_id else None, client_order_id=i.client_order_id,
                     symbol=i.symbol, side=i.side, qty=i.qty, order_type=i.order_type, product=i.product,
                     limit_price=i.limit_price, trigger_price=i.trigger_price, algo_tag=i.algo_tag, source=i.source,
                     state=order.state.value, created_at=order.created_at or utcnow(),
                     updated_at=order.updated_at or utcnow())
        self.db.add(r)
        self.db.flush()  # no ORM relationship: insert the order before its events / executions
        self._orders[order.id] = order
        self._rows[order.id] = r
        self.save(order, list(order.events))

    def save(self, order: Order, new_events: list[OrderEvent]) -> None:
        r = self._rows.get(order.id)
        if r is None:
            got = self.get(order.id)
            r = self._rows[order.id] if got is not None else None
        if r is None:  # pragma: no cover - the OMS only saves orders it loaded or added
            raise KeyError(order.id)
        r.state = order.state.value
        r.filled_qty = order.filled_qty
        r.avg_fill_price = order.avg_fill_price
        r.broker_order_id = order.broker_order_id
        r.reject_reason = (order.reject_reason or None) and order.reject_reason[:200]
        r.needs_reconcile = order.needs_reconcile
        r.cancel_requested = order.cancel_requested
        r.version = order.version
        r.submitted_at = order.submitted_at
        r.updated_at = order.updated_at or utcnow()
        for e in new_events:
            self.db.add(OrderEventRow(org_id=self.acc.org_id, order_id=r.id, seq=e.seq, ts=e.ts,
                                      from_state=e.from_state, to_state=e.to_state, kind=e.kind,
                                      detail=_jsonable(e.detail)))
        self.db.flush()

    def add_execution(self, order: Order, ex: Execution) -> bool:
        exists = self.db.execute(select(ExecutionRow.id).where(ExecutionRow.account_id == self.acc.id,
                                                               ExecutionRow.exec_id == ex.exec_id)).first()
        if exists:
            return False
        i = order.intent
        self.db.add(ExecutionRow(org_id=self.acc.org_id, exec_id=ex.exec_id, order_id=uuid.UUID(order.id),
                                 account_id=self.acc.id,
                                 deployment_id=uuid.UUID(i.deployment_id) if i.deployment_id else None,
                                 strategy_id=uuid.UUID(i.strategy_id) if i.strategy_id else None, symbol=ex.symbol,
                                 side=ex.side, qty=ex.qty, price=ex.price, ts=ex.ts))
        self.db.flush()
        return True

    def working(self, account_id: str | None = None) -> list[Order]:
        rows = self.db.execute(self._q().where(or_(OrderRow.state.not_in(TERMINAL_STATES),
                                                   OrderRow.needs_reconcile.is_(True)))).scalars().all()
        return [self._load(r) for r in rows]

    def fills(self, account_id: str) -> list[Fill]:
        self.db.flush()
        return _fills(self.db, self.acc.id)


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, Decimal):
            out[k] = str(v)
        elif isinstance(v, dict):
            out[k] = _jsonable(v)
        elif isinstance(v, list | tuple):
            out[k] = [str(x) if isinstance(x, Decimal) else x for x in v]
        else:
            out[k] = v
    return out


# ------------------------------------------------------------------ limits and kill switches


def _limit_row(db: Session, scope: str, target: uuid.UUID | None) -> RiskLimitRow | None:
    q = select(RiskLimitRow).where(RiskLimitRow.scope == scope)
    q = q.where(RiskLimitRow.target_id.is_(None)) if target is None else q.where(RiskLimitRow.target_id == target)
    return db.execute(q).scalar_one_or_none()


def limit_layers(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, RiskLimits | None]:
    p = _limit_row(db, "platform", None)
    o = _limit_row(db, "org", org_id)
    u = _limit_row(db, "user", user_id)
    return {"platform": RiskLimits.from_dict(p.limits) if p else PLATFORM_DEFAULT_LIMITS,
            "org": RiskLimits.from_dict(o.limits) if o else None,
            "user": RiskLimits.from_dict(u.limits) if u else None}


def effective_limits(db: Session, org_id: uuid.UUID, user_id: uuid.UUID,
                     dep: LiveDeployment | None = None) -> RiskLimits:
    layers = limit_layers(db, org_id, user_id)
    dl = RiskLimits.from_dict(dep.risk_limits) if dep is not None and dep.risk_limits else None
    return merge_limits(layers["platform"], layers["org"], layers["user"], dl)


def set_limit_row(db: Session, scope: str, target: uuid.UUID | None, org_id: uuid.UUID | None, limits: RiskLimits,
                  by: str, reason: str | None) -> RiskLimitRow:
    row = _limit_row(db, scope, target)
    if row is None:
        row = RiskLimitRow(scope=scope, target_id=target, org_id=org_id)
        db.add(row)
    row.limits = {k: v for k, v in limits.to_dict().items() if v is not None and v is not False} | (
        {"allow_market_orders": True} if limits.allow_market_orders else {})
    row.updated_by, row.reason, row.updated_at = by, reason, utcnow()
    db.flush()
    return row


def active_switches(db: Session, org_id: uuid.UUID | None) -> list[KillSwitchRow]:
    q = select(KillSwitchRow).where(KillSwitchRow.status.in_(ACTIVE_KS))
    if org_id is not None:
        q = q.where(or_(KillSwitchRow.scope == "platform", KillSwitchRow.org_id == org_id))
    return list(db.execute(q.order_by(KillSwitchRow.engaged_at)).scalars())


def to_switch(r: KillSwitchRow) -> KillSwitch:
    return KillSwitch(str(r.id), r.scope, str(r.target_id) if r.target_id else None, r.reason)


# ------------------------------------------------------------------ OMS wiring


def monotonic() -> float:
    return time.monotonic()


def risk_engine(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, dep: LiveDeployment | None = None) -> RiskEngine | None:
    """The risk engine for an order, or None when limits cannot be loaded — the OMS then rejects (fail closed)."""
    try:
        return RiskEngine(effective_limits(db, org_id, user_id, dep))
    except Exception:  # noqa: BLE001
        log.exception("risk limits unavailable; failing closed")
        return None


class Audit:
    """Who the order-event audit rows are attributed to."""

    def __init__(self, actor: str, email: str | None, ip: str | None) -> None:
        self.actor, self.email, self.ip = actor, email, ip


def build_oms(db: Session, acc: ExecutionAccount, who: Audit) -> tuple[OrderManager, SandboxBroker]:
    broker = sandbox_for(db, acc)
    store = SqlOrderStore(db, acc)

    def audit_event(order: Order, ev: OrderEvent) -> None:
        append(db, f"order.{ev.kind}", actor=who.actor, actor_email=who.email, org_id=acc.org_id, entity="order",
               entity_id=order.id, ip=who.ip,
               data={"client_order_id": order.client_order_id, "account_id": str(acc.id),
                     "deployment_id": order.intent.deployment_id, "symbol": order.intent.symbol,
                     "side": order.intent.side, "qty": order.intent.qty, "algo_tag": order.intent.algo_tag,
                     "from": ev.from_state, "to": ev.to_state, "seq": ev.seq, "detail": _jsonable(ev.detail)})

    oms = OrderManager(broker, store, risk=risk_engine(db, acc.org_id, acc.user_id),
                       calendar=SANDBOX_CALENDAR, kill_switches=KillSwitchSet(to_switch(r) for r in
                                                                             active_switches(db, acc.org_id)),
                       throttle=THROTTLE, mono=lambda: monotonic(), ltp=lambda s: ensure_quote(broker, s),
                       on_event=audit_event,
                       id_factory=lambda: str(uuid.uuid4()))
    oms.stream_seq = acc.event_seq
    return oms, broker


def drain(oms: OrderManager, broker: SandboxBroker, acc: ExecutionAccount) -> int:
    n = 0
    for _ in range(5):  # events can cause reconciles that cause more events
        evs = broker.drain_events()
        if not evs:
            break
        n += oms.pump(evs)
    acc.event_seq = max(acc.event_seq, oms.stream_seq)
    return n


# ------------------------------------------------------------------ MFA step-up


def verify_step_up(ctx: Ctx, code: str | None, action: str) -> None:
    """Fresh TOTP code for a dangerous action (arm, loosen limits, release a kill switch). Replay-protected."""
    from ..identity.models import MfaFactor, User

    user = ctx.db.get(User, ctx.user_id)
    if user is None or not user.mfa_enrolled:
        raise HTTPException(403, {"code": "mfa_required", "message": "Turn on two-factor authentication in Settings "
                                  "before arming live execution."})
    factor = ctx.db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id,
                                                    MfaFactor.enabled.is_(True))).scalar_one_or_none()
    step = None
    if factor is not None and code:
        step = verify_totp(decrypt(factor.secret_encrypted, aad=str(factor.id)), code, factor.last_used_step)
    if step is None or factor is None:
        ctx.audit("execution.step_up_failed", "user", ctx.user_id, step_up_action=action)
        ctx.db.commit()
        raise HTTPException(403, {"code": "mfa_step_up", "message": "Enter a current code from your authenticator "
                                  "app to confirm this action."})
    factor.last_used_step = step


# ------------------------------------------------------------------ public shapes


def iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def money(v: Decimal | None) -> float | None:
    return float(v) if v is not None else None


def account_public(a: ExecutionAccount) -> dict[str, Any]:
    return {"id": str(a.id), "kind": a.kind, "broker": a.broker, "label": a.label, "status": a.status,
            "starting_cash": money(a.starting_cash), "sandbox": a.kind == "sandbox", "created_at": iso(a.created_at)}


def deployment_public(d: LiveDeployment) -> dict[str, Any]:
    return {"id": str(d.id), "account_id": str(d.account_id), "strategy_id": str(d.strategy_id),
            "strategy_version_id": str(d.strategy_version_id), "version_no": d.version_no, "name": d.name,
            "symbol": d.symbol, "mode": d.mode, "sandbox": d.mode == "sandbox", "algo_tag": d.algo_tag,
            "status": d.status, "status_reason": d.status_reason, "risk_limits": d.risk_limits or {},
            "created_at": iso(d.created_at), "armed_at": iso(d.armed_at), "disarmed_at": iso(d.disarmed_at),
            "stopped_at": iso(d.stopped_at)}


def order_public(r: OrderRow, events: list[OrderEventRow] | None = None,
                 execs: list[ExecutionRow] | None = None) -> dict[str, Any]:
    out = {"id": str(r.id), "account_id": str(r.account_id),
           "deployment_id": str(r.deployment_id) if r.deployment_id else None,
           "strategy_id": str(r.strategy_id) if r.strategy_id else None, "client_order_id": r.client_order_id,
           "broker_order_id": r.broker_order_id, "symbol": r.symbol, "side": r.side, "qty": r.qty,
           "order_type": r.order_type, "product": r.product, "limit_price": money(r.limit_price),
           "trigger_price": money(r.trigger_price), "algo_tag": r.algo_tag, "source": r.source, "state": r.state,
           "filled_qty": r.filled_qty, "avg_fill_price": money(r.avg_fill_price), "reject_reason": r.reject_reason,
           "needs_reconcile": r.needs_reconcile, "cancel_requested": r.cancel_requested,
           "created_at": iso(r.created_at), "updated_at": iso(r.updated_at), "sandbox": True}
    if events is not None:
        out["events"] = [{"seq": e.seq, "ts": iso(e.ts), "from": e.from_state, "to": e.to_state, "kind": e.kind,
                          "detail": e.detail} for e in events]
    if execs is not None:
        out["executions"] = [execution_public(x) for x in execs]
    return out


def execution_public(x: ExecutionRow) -> dict[str, Any]:
    return {"id": str(x.id), "exec_id": x.exec_id, "order_id": str(x.order_id), "account_id": str(x.account_id),
            "deployment_id": str(x.deployment_id) if x.deployment_id else None, "symbol": x.symbol, "side": x.side,
            "qty": x.qty, "price": money(x.price), "ts": iso(x.ts)}


def kill_public(r: KillSwitchRow) -> dict[str, Any]:
    return {"id": str(r.id), "scope": r.scope, "target_id": str(r.target_id) if r.target_id else None,
            "org_id": str(r.org_id) if r.org_id else None, "status": r.status, "reason": r.reason,
            "engaged_by": r.engaged_by_email or r.engaged_by, "engaged_by_role": r.engaged_by_role,
            "engaged_at": iso(r.engaged_at), "report": r.report or {},
            "release_requested_by": r.release_requested_email, "release_requested_at": iso(r.release_requested_at),
            "release_reason": r.release_reason, "released_by": r.released_by_email, "released_at": iso(r.released_at),
            "release_needs": "two admins" if r.engaged_by_role == "admin" or r.scope in ("platform", "org")
            else "owner with MFA, or two admins"}


def positions_public(db: Session, acc: ExecutionAccount, broker: SandboxBroker | None) -> list[dict[str, Any]]:
    from wave_core.execution.positions import build_book as _bb

    today = datetime.now(IST).date()
    out = []
    for sym, p in sorted(_bb(_fills(db, acc.id), today=today).items()):
        ltp = broker.quotes().get(sym) if broker else None
        if p.net_qty == 0 and p.realized_pnl == 0:
            continue
        out.append({"account_id": str(acc.id), "symbol": sym, "net_qty": p.net_qty, "avg_price": money(p.avg_price),
                    "ltp": money(ltp), "unrealized_pnl": money(p.unrealized(ltp)),
                    "realized_pnl": money(p.realized_pnl), "realized_today": money(p.realized_today),
                    "buy_qty": p.buy_qty, "sell_qty": p.sell_qty})
    return out


# ------------------------------------------------------------------ kill switch engagement


def engage(db: Session, *, scope: str, target_id: uuid.UUID | None, org_id: uuid.UUID | None, reason: str,
           actor: str, email: str | None, role: str, ip: str | None) -> tuple[KillSwitchRow, dict[str, Any]]:
    """Record the switch, disarm deployments in scope, cancel working orders in scope on every affected account."""
    import time as _t

    t0 = _t.perf_counter()
    row = KillSwitchRow(scope=scope, target_id=target_id, org_id=org_id, reason=reason, engaged_by=actor,
                        engaged_by_email=email, engaged_by_role=role, status="active")
    db.add(row)
    db.flush()
    ks = to_switch(row)
    # deployments in scope -> disarmed (strategy runtime stops emitting signals for them)
    dq = select(LiveDeployment).where(LiveDeployment.status == "armed")
    if scope != "platform":
        dq = dq.where(LiveDeployment.org_id == org_id) if org_id else dq
    disarmed = 0
    for d in db.execute(dq).scalars():
        probe = OrderIntent("probe", str(d.account_id), d.symbol, "BUY", 1, deployment_id=str(d.id),
                            strategy_id=str(d.strategy_id), user_id=str(d.user_id), org_id=str(d.org_id))
        if ks.matches(probe):
            d.status, d.disarmed_at, d.status_reason = "disarmed", utcnow(), f"kill switch ({scope})"
            disarmed += 1
    # accounts with working orders in scope
    aq = select(ExecutionAccount).join(OrderRow, OrderRow.account_id == ExecutionAccount.id).where(
        OrderRow.state.not_in(TERMINAL_STATES)).distinct()
    if scope != "platform" and org_id is not None:
        aq = aq.where(ExecutionAccount.org_id == org_id)
    cancelled = pending = 0
    who = Audit(actor, email, ip)
    for acc in db.execute(aq).scalars().all():
        with account_lock(db, acc.id):
            oms, broker = build_oms(db, acc, who)
            oms.kill_switches.engage(ks)
            rep = oms.kill(ks)
            drain(oms, broker, acc)
            cancelled += len(rep.cancelled)
            pending += len(rep.pending)
    report = {"cancelled_orders": cancelled, "pending_cancels": pending, "disarmed_deployments": disarmed,
              "elapsed_ms": round((_t.perf_counter() - t0) * 1000, 1)}
    row.report = report
    append(db, "killswitch.engaged", actor=actor, actor_email=email, org_id=org_id, entity="kill_switch",
           entity_id=row.id, ip=ip, data={"scope": scope, "target_id": str(target_id) if target_id else None,
                                          "reason": reason, "role": role, **report})
    return row, report
