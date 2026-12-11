"""SandboxBroker: an in-process broker for demonstrating and testing live execution without any egress.

It extends ``MockBroker`` (same adapter contract and conformance behaviour) with what a real broker does that the
mock does not:

* **partial fills** — ``max_fill_per_tick`` caps how much of a resting order fills on each price update;
* **an event stream** — every state change is emitted as a postback-style event with a stream sequence number
  (``drain_events``), like Angel One's order-update WebSocket / postbacks;
* **chaos injection** — seeded probabilities for lost requests, lost responses (order accepted but the caller
  sees a timeout), duplicated / dropped / re-ordered postbacks, order-book outages, plus explicit
  ``disconnect()`` / ``reconnect()`` (events produced while disconnected are lost);
* **broker-side rejects** (``reject_next``) and **end-of-day expiry** (``expire_day``);
* ``restore_order`` so a process restart can rebuild the sandbox book from the OMS's persisted orders.

It never opens a socket. Real-broker order egress stays behind ``LIVE_TRADING_ENABLED`` + the per-call
confirmation + the regulatory gate (see ``wave_core.brokers.base`` and docs/11).
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ..brokers.base import (
    BrokerOrder,
    BrokerUnavailable,
    CapabilityManifest,
    DuplicateOrder,
    OrderNotFound,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Product,
    validate_order_request,
)
from ..brokers.mock import MockBroker

SANDBOX_MANIFEST = CapabilityManifest(
    code="sandbox", name="TradingWave sandbox broker", exchanges=("NSE", "BSE", "NFO"),
    segments=("NSE_EQ", "BSE_EQ", "NSE_FO"), order_types=("LIMIT", "SL", "MARKET", "SL-M"),
    products=("MIS", "CNC", "NRML"), auth="none", session_validity="process", order_rate_limit_per_sec=10,
    websocket_market_data=False, order_postbacks=True, static_ip_required=False, supports_gtt=False,
    supports_basket=False, adapter_version="1.0.0", live_enabled=False, status="sandbox",
    notes=("Simulated broker for execution demos and tests; no orders leave TradingWave.",),
)

WORKING = (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED)


@dataclass(frozen=True)
class ChaosConfig:
    seed: int = 0
    timeout_before_accept: float = 0.0  # request lost: broker never saw the order
    timeout_after_accept: float = 0.0  # response lost: broker has the order, caller sees a timeout
    cancel_timeout_after_accept: float = 0.0
    duplicate_postback: float = 0.0
    drop_postback: float = 0.0
    reorder_postback: float = 0.0
    order_book_unavailable: float = 0.0


class SandboxBroker(MockBroker):
    def __init__(self, cash: Decimal = Decimal("1000000"), *, max_fill_per_tick: int | None = None,
                 chaos: ChaosConfig | None = None) -> None:
        super().__init__(cash)
        self.manifest = SANDBOX_MANIFEST
        self.max_fill_per_tick = max_fill_per_tick
        self.chaos = chaos or ChaosConfig()
        self._rng = random.Random(self.chaos.seed)
        self._seq = 0
        self._outbox: list[dict[str, Any]] = []
        self.connected = True
        self.events_lost = 0
        self._reject_next: str | None = None
        self.place_calls = 0  # requests that reached the broker (accepted or rejected)
        self._counter = 0

    # ----------------------------------------------------------------- chaos helpers
    def _roll(self, p: float) -> bool:
        return p > 0 and self._rng.random() < p

    def disconnect(self) -> None:
        self.connected = False

    def reconnect(self) -> None:
        self.connected = True

    def reject_next(self, text: str = "RMS: margin shortfall (sandbox)") -> None:
        self._reject_next = text

    def _emit(self, o: BrokerOrder, text: str | None = None) -> None:
        self._seq += 1
        ev = {"seq": self._seq, "order_id": o.broker_order_id, "client_order_id": o.client_order_id,
              "status": o.status.value, "filled_qty": o.filled_qty,
              "avg_price": str(o.avg_price) if o.avg_price is not None else None, "text": text}
        if not self.connected or self._roll(self.chaos.drop_postback):
            self.events_lost += 1
            return
        if self._outbox and self._roll(self.chaos.reorder_postback):
            self._outbox.insert(len(self._outbox) - 1, ev)
        else:
            self._outbox.append(ev)
        if self._roll(self.chaos.duplicate_postback):
            self._outbox.append(dict(ev))

    def drain_events(self) -> list[dict[str, Any]]:
        if not self.connected:
            return []
        out, self._outbox = self._outbox, []
        return out

    @property
    def last_seq(self) -> int:
        return self._seq

    # ----------------------------------------------------------------- orders
    def place_order(self, req: OrderRequest, *, confirm_live: bool = False) -> BrokerOrder:
        validate_order_request(req, self.manifest)
        if self._roll(self.chaos.timeout_before_accept):
            raise BrokerUnavailable("sandbox: request timed out before the broker accepted it")
        self.place_calls += 1
        if req.client_order_id in self._by_client:
            raise DuplicateOrder(f"client_order_id {req.client_order_id} already used")
        self._counter += 1
        oid = f"SBX{self._counter:07d}"
        o = BrokerOrder(oid, req.client_order_id, req.algo_id, req.symbol, req.side, req.qty, req.order_type,
                        req.product, OrderStatus.ACKED, limit_price=req.limit_price, trigger_price=req.trigger_price)
        self._orders[oid] = o
        self._by_client[req.client_order_id] = oid
        if self._reject_next is not None:
            text, self._reject_next = self._reject_next, None
            o.status = OrderStatus.REJECTED
            o.events.append({"to": "REJECTED", "text": text})
            self._emit(o, text)
        else:
            o.events.append({"to": OrderStatus.ACKED.value})
            self._emit(o)
            self._try_fill(o)
        if self._roll(self.chaos.timeout_after_accept):
            raise BrokerUnavailable("sandbox: response lost after the broker accepted the order")
        return copy.deepcopy(o)

    def _book(self, o: BrokerOrder, qty: int, px: Decimal) -> None:
        signed = qty if o.side == OrderSide.BUY else -qty
        key = (o.symbol, o.product)
        net, avg = self._pos.get(key, (0, Decimal("0")))
        new = net + signed
        if net == 0 or (net > 0) == (signed > 0):
            avg = (avg * abs(net) + px * qty) / abs(new) if new else Decimal("0")
        elif new == 0:
            avg = Decimal("0")
        elif (new > 0) != (net > 0):
            avg = px
        self._pos[key] = (new, avg)
        self._cash -= px * signed
        self._trades.append({"order_id": o.broker_order_id, "symbol": o.symbol, "side": o.side.value, "qty": qty,
                             "price": px})

    def _try_fill(self, o: BrokerOrder) -> None:
        px = self._quotes.get(o.symbol)
        if px is None or o.status not in WORKING or not self._marketable(o, px):
            return
        remaining = o.qty - o.filled_qty
        qty = remaining if self.max_fill_per_tick is None else min(remaining, self.max_fill_per_tick)
        if qty <= 0:
            return
        prev = o.filled_qty
        o.filled_qty = prev + qty
        o.avg_price = ((o.avg_price or Decimal("0")) * prev + px * qty) / o.filled_qty
        o.status = OrderStatus.FILLED if o.filled_qty == o.qty else OrderStatus.PARTIALLY_FILLED
        o.events.append({"to": o.status.value, "qty": qty, "price": str(px)})
        self._book(o, qty, px)
        self._emit(o)

    def modify_order(self, broker_order_id: str, *, qty: int | None = None,
                     limit_price: Decimal | None = None, trigger_price: Decimal | None = None,
                     confirm_live: bool = False) -> BrokerOrder:
        o = super().modify_order(broker_order_id, qty=qty, limit_price=limit_price, trigger_price=trigger_price)
        self._emit(o)
        return copy.deepcopy(o)

    def cancel_order(self, broker_order_id: str, *, confirm_live: bool = False) -> BrokerOrder:
        o = self._get(broker_order_id)
        if o.status not in WORKING:
            raise OrderRejected(f"order {broker_order_id} is {o.status.value}; cannot cancel")
        o.status = OrderStatus.CANCELLED
        o.events.append({"to": OrderStatus.CANCELLED.value})
        self._emit(o)
        if self._roll(self.chaos.cancel_timeout_after_accept):
            raise BrokerUnavailable("sandbox: cancel response lost after the broker accepted it")
        return copy.deepcopy(o)

    def expire_day(self) -> int:
        n = 0
        for o in self._orders.values():
            if o.status in WORKING:
                o.status = OrderStatus.EXPIRED
                o.events.append({"to": OrderStatus.EXPIRED.value})
                self._emit(o)
                n += 1
        return n

    def order_book(self) -> list[BrokerOrder]:
        if not self.connected or self._roll(self.chaos.order_book_unavailable):
            raise BrokerUnavailable("sandbox: order book unavailable")
        return [copy.deepcopy(o) for o in self._orders.values()]

    def get_order(self, broker_order_id: str) -> BrokerOrder:
        return copy.deepcopy(self._get(broker_order_id))

    def open_order_count(self) -> int:
        return sum(1 for o in self._orders.values() if o.status in WORKING)

    def quotes(self) -> dict[str, Decimal]:
        return dict(self._quotes)

    def restore_order(self, *, broker_order_id: str, client_order_id: str, algo_id: str, symbol: str, side: str,
                      qty: int, order_type: str, product: str, status: str, filled_qty: int,
                      avg_price: Decimal | None, limit_price: Decimal | None,
                      trigger_price: Decimal | None) -> None:
        """Rebuild one order (no events, no position change) after a process restart."""
        if broker_order_id in self._orders:
            return
        o = BrokerOrder(broker_order_id, client_order_id, algo_id or "SANDBOX", symbol, OrderSide(side), qty,
                        OrderType(order_type), Product(product), OrderStatus(status), filled_qty=filled_qty,
                        avg_price=avg_price, limit_price=limit_price, trigger_price=trigger_price)
        self._orders[broker_order_id] = o
        self._by_client[client_order_id] = broker_order_id
        n = int(broker_order_id[3:]) if broker_order_id.startswith("SBX") and broker_order_id[3:].isdigit() else 0
        self._counter = max(self._counter, n)  # keep generated ids ahead of restored ones

    def restore_position(self, symbol: str, product: str, net_qty: int, avg_price: Decimal) -> None:
        if net_qty:
            self._pos[(symbol, Product(product))] = (net_qty, avg_price)

    def normalize_postback(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "order_id" not in payload:
            raise OrderNotFound("postback without order_id")
        return {
            "broker_order_id": payload["order_id"],
            "client_order_id": payload.get("client_order_id"),
            "status": payload["status"],
            "filled_qty": int(payload.get("filled_qty") or 0),
            "avg_price": payload.get("avg_price"),
            "seq": payload.get("seq"),
            "text": payload.get("text"),
        }
