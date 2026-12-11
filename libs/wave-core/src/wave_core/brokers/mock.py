"""In-memory MockBroker implementing the full adapter contract (tests only).

Deterministic behaviour: MARKET orders fill immediately at the configured
quote; LIMIT orders rest until ``set_quote`` crosses them; duplicate
``client_order_id`` values are rejected (idempotency). Never use in
production code paths.
"""

from __future__ import annotations

import itertools
from decimal import Decimal
from typing import Any

from .base import (
    BrokerAdapter,
    BrokerOrder,
    BrokerPosition,
    CapabilityManifest,
    DuplicateOrder,
    Funds,
    InstrumentNotFound,
    OrderNotFound,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Product,
    validate_order_request,
)

MOCK_MANIFEST = CapabilityManifest(
    code="mock", name="Mock broker (tests)", exchanges=("NSE", "BSE", "NFO"), segments=("NSE_EQ", "BSE_EQ", "NSE_FO"),
    order_types=("MARKET", "LIMIT", "SL", "SL-M"), products=("MIS", "CNC", "NRML"), auth="none",
    session_validity="process", order_rate_limit_per_sec=None, websocket_market_data=False, order_postbacks=True,
    static_ip_required=False, supports_gtt=False, supports_basket=False, adapter_version="1.0.0",
    live_enabled=False, status="test-only",
)


class MockBroker(BrokerAdapter):
    def __init__(self, cash: Decimal = Decimal("1000000")) -> None:
        self.manifest = MOCK_MANIFEST
        self._ids = itertools.count(1)
        self._orders: dict[str, BrokerOrder] = {}
        self._by_client: dict[str, str] = {}
        self._quotes: dict[str, Decimal] = {}
        self._trades: list[dict[str, Any]] = []
        self._pos: dict[tuple[str, Product], tuple[int, Decimal]] = {}
        self._cash = cash
        self._session: str | None = None

    # --- session ------------------------------------------------------------
    def login_url(self, state: str) -> str:
        return f"mock://login?state={state}"

    def exchange_token(self, request_token: str) -> dict[str, Any]:
        self._session = f"session-{request_token}"
        return {"access_token": self._session, "expires_in": 86400}

    # --- data ---------------------------------------------------------------
    def set_quote(self, symbol: str, price: Decimal) -> None:
        self._quotes[symbol] = price
        for o in list(self._orders.values()):
            if o.symbol == symbol and o.status in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED):
                self._try_fill(o)

    def instruments(self, exchange: str) -> list[dict[str, Any]]:
        return [{"symbol": s, "exchange": s.split(":")[0]} for s in sorted(self._quotes) if s.startswith(exchange + ":")]

    def quote(self, symbol: str) -> dict[str, Any]:
        if symbol not in self._quotes:
            raise InstrumentNotFound(f"no quote for {symbol}")
        return {"symbol": symbol, "ltp": self._quotes[symbol]}

    # --- orders -------------------------------------------------------------
    def place_order(self, req: OrderRequest, *, confirm_live: bool = False) -> BrokerOrder:
        validate_order_request(req, self.manifest)
        if req.client_order_id in self._by_client:
            raise DuplicateOrder(f"client_order_id {req.client_order_id} already used")
        oid = f"MOCK{next(self._ids):06d}"
        o = BrokerOrder(oid, req.client_order_id, req.algo_id, req.symbol, req.side, req.qty, req.order_type,
                        req.product, OrderStatus.ACKED, limit_price=req.limit_price, trigger_price=req.trigger_price)
        o.events.append({"to": OrderStatus.ACKED.value})
        self._orders[oid] = o
        self._by_client[req.client_order_id] = oid
        self._try_fill(o)
        return o

    def _marketable(self, o: BrokerOrder, px: Decimal) -> bool:
        if o.order_type == OrderType.MARKET:
            return True
        if o.order_type == OrderType.LIMIT:
            assert o.limit_price is not None
            return px <= o.limit_price if o.side == OrderSide.BUY else px >= o.limit_price
        assert o.trigger_price is not None
        return px >= o.trigger_price if o.side == OrderSide.BUY else px <= o.trigger_price

    def _try_fill(self, o: BrokerOrder) -> None:
        px = self._quotes.get(o.symbol)
        if px is None or not self._marketable(o, px):
            return
        qty = o.qty - o.filled_qty
        o.filled_qty = o.qty
        o.avg_price = px
        o.status = OrderStatus.FILLED
        o.events.append({"to": OrderStatus.FILLED.value, "qty": qty, "price": str(px)})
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
        self._trades.append({"order_id": o.broker_order_id, "symbol": o.symbol, "side": o.side.value, "qty": qty, "price": px})

    def _get(self, oid: str) -> BrokerOrder:
        try:
            return self._orders[oid]
        except KeyError as exc:
            raise OrderNotFound(f"unknown order {oid}") from exc

    def modify_order(self, broker_order_id: str, *, qty: int | None = None,
                     limit_price: Decimal | None = None, trigger_price: Decimal | None = None,
                     confirm_live: bool = False) -> BrokerOrder:
        o = self._get(broker_order_id)
        if o.status not in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED):
            raise OrderRejected(f"order {broker_order_id} is {o.status.value}; cannot modify")
        if qty is not None:
            o.qty = qty
        if limit_price is not None:
            o.limit_price = limit_price
        if trigger_price is not None:
            o.trigger_price = trigger_price
        o.events.append({"to": "MODIFIED"})
        self._try_fill(o)
        return o

    def cancel_order(self, broker_order_id: str, *, confirm_live: bool = False) -> BrokerOrder:
        o = self._get(broker_order_id)
        if o.status not in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED):
            raise OrderRejected(f"order {broker_order_id} is {o.status.value}; cannot cancel")
        o.status = OrderStatus.CANCELLED
        o.events.append({"to": OrderStatus.CANCELLED.value})
        return o

    def order_book(self) -> list[BrokerOrder]:
        return list(self._orders.values())

    def trade_book(self) -> list[dict[str, Any]]:
        return list(self._trades)

    def positions(self) -> list[BrokerPosition]:
        return [BrokerPosition(s, p, n, a) for (s, p), (n, a) in sorted(self._pos.items(), key=lambda kv: (kv[0][0], kv[0][1].value)) if n]

    def funds(self) -> Funds:
        return Funds(available=self._cash, used_margin=Decimal("0"))

    def profile(self) -> dict[str, Any]:
        return {"client_code": "MOCK", "name": "Mock account", "exchanges": list(self.manifest.exchanges),
                "products": list(self.manifest.products)}

    def normalize_postback(self, payload: dict[str, Any]) -> dict[str, Any]:
        o = self._get(payload["order_id"])
        return {
            "broker_order_id": o.broker_order_id,
            "client_order_id": o.client_order_id,
            "status": o.status.value,
            "filled_qty": o.filled_qty,
            "avg_price": str(o.avg_price) if o.avg_price is not None else None,
        }
