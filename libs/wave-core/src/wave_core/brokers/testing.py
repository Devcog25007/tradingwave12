"""Test doubles for broker adapters: a recording fake transport and a fake SmartAPI.

``FakeSmartAPI`` speaks SmartAPI's wire format (routes, headers, JSON
envelope, error codes) and delegates matching to ``MockBroker`` so the
conformance suite can assert identical behaviour for both adapters. Nothing
here opens a socket. Test-only: never wire it into a production code path.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from .angelone import INSTRUMENT_MASTER_URL, ROUTES, canonical_symbol
from .base import BrokerError, OrderRequest, OrderSide, OrderStatus, OrderType, Product
from .mock import MockBroker
from .totp import totp_at
from .transport import HttpResponse, TransportError

Handler = Callable[[str, str, dict[str, str], Any], HttpResponse]


@dataclass
class Call:
    method: str
    url: str
    path: str
    headers: dict[str, str]
    body: Any


@dataclass
class FakeTransport:
    """Routes every request to ``handler`` and records it. ``fail_with`` simulates network errors."""

    handler: Handler
    calls: list[Call] = field(default_factory=list)
    fail_with: str | None = None

    def request(self, method: str, url: str, *, headers: dict[str, str], json_body: Any = None,
                timeout: float = 10.0) -> HttpResponse:
        self.calls.append(Call(method, url, urlparse(url).path, dict(headers), json_body))
        if self.fail_with:
            raise TransportError(self.fail_with)
        return self.handler(method, url, headers, json_body)

    def paths(self) -> list[str]:
        return [c.path for c in self.calls]


_OT_TO = {"MARKET": OrderType.MARKET, "LIMIT": OrderType.LIMIT, "STOPLOSS_LIMIT": OrderType.SL,
          "STOPLOSS_MARKET": OrderType.SL_M}
_OT_FROM = {v: k for k, v in _OT_TO.items()}
_PROD_TO = {"INTRADAY": Product.INTRADAY, "DELIVERY": Product.DELIVERY, "CARRYFORWARD": Product.NORMAL}
_PROD_FROM = {v: k for k, v in _PROD_TO.items()}
_STATUS = {OrderStatus.ACKED: "open", OrderStatus.PARTIALLY_FILLED: "open", OrderStatus.FILLED: "complete",
           OrderStatus.CANCELLED: "cancelled", OrderStatus.REJECTED: "rejected"}

DEFAULT_TOTP_SECRET = "JBSWY3DPEHPK3PXP"


def _ok(data: Any) -> HttpResponse:
    return HttpResponse(200, {"status": True, "message": "SUCCESS", "errorcode": "", "data": data})


def _err(code: str, msg: str, status: int = 200) -> HttpResponse:
    return HttpResponse(status, {"status": False, "message": msg, "errorcode": code, "data": None})


class FakeSmartAPI:
    """In-memory SmartAPI. Credentials: api_key / client_code / pin / TOTP from ``totp_secret`` at ``now()``."""

    def __init__(self, *, api_key: str = "test-api-key", client_code: str = "A123456", pin: str = "7391",
                 totp_secret: str = DEFAULT_TOTP_SECRET, now: Callable[[], datetime] | None = None) -> None:
        self.api_key, self.client_code, self.pin, self.totp_secret = api_key, client_code, pin, totp_secret
        self.now = now or (lambda: datetime.now(UTC))
        self.broker = MockBroker(cash=Decimal("500000"))
        self._tok = itertools.count(1)
        self._fill = itertools.count(50000001)
        self.jwt: str | None = None
        self.refresh: str | None = None
        self.instruments: list[dict[str, Any]] = []
        self._fills_seen: dict[str, int] = {}
        self.trades: list[dict[str, Any]] = []
        self.holdings: list[dict[str, Any]] = []
        self.injected: dict[str, HttpResponse] = {}  # route name -> one-shot response
        self.transport = FakeTransport(self.handle)

    # ------------------------------------------------------------ scenario helpers
    def add_instrument(self, symbol: str, token: str, price: Decimal | None = None, *, lot_size: int = 1) -> None:
        exch, sym = symbol.split(":", 1)
        tsym = f"{sym}-EQ" if exch == "NSE" and "-" not in sym else sym
        self.instruments.append({"token": token, "symbol": tsym, "name": sym, "expiry": "", "strike": "-1.000000",
                                 "lotsize": str(lot_size), "instrumenttype": "", "exch_seg": exch,
                                 "tick_size": "5.000000"})
        if price is not None:
            self.set_price(symbol, price)

    def set_price(self, symbol: str, price: Decimal) -> None:
        self.broker.set_quote(symbol, price)

    def inject(self, route: str, resp: HttpResponse) -> None:
        self.injected[route] = resp

    def expire_session(self) -> None:
        self.jwt = None

    # ------------------------------------------------------------ dispatch
    def handle(self, method: str, url: str, headers: dict[str, str], body: Any) -> HttpResponse:
        if url == INSTRUMENT_MASTER_URL:
            return HttpResponse(200, list(self.instruments))
        path = urlparse(url).path
        route = next((k for k, v in ROUTES.items() if v == path), None)
        if route is None:
            return HttpResponse(404, "Not Found")
        if route in self.injected:
            return self.injected.pop(route)
        if headers.get("X-PrivateKey") != self.api_key:
            return _err("AG8004", "Invalid API Key", 403)
        for h in ("X-UserType", "X-SourceID", "X-ClientLocalIP", "X-ClientPublicIP", "X-MACAddress"):
            if not headers.get(h):
                return _err("AB2000", f"missing header {h}", 400)
        if route == "login":
            return self._login(body or {})
        if headers.get("Authorization") != f"Bearer {self.jwt}" or self.jwt is None:
            return _err("AG8001", "Invalid Token")
        return getattr(self, "_r_" + route.replace(".", "_"))(body or {})

    def _issue(self) -> dict[str, str]:
        n = next(self._tok)
        self.jwt, self.refresh = f"jwt-{n}", f"refresh-{n}"
        return {"jwtToken": self.jwt, "refreshToken": self.refresh, "feedToken": f"feed-{n}"}

    def _login(self, b: dict[str, Any]) -> HttpResponse:
        if b.get("clientcode") != self.client_code or b.get("password") != self.pin:
            return _err("AB1007", "Invalid client code or PIN")  # broker returns AMX-error style codes here
        t = self.now().timestamp()
        valid = {totp_at(self.totp_secret, t + d) for d in (-30, 0, 30)}
        if b.get("totp") not in valid:
            return _err("AB1050", "Invalid totp")
        return _ok(self._issue())

    # ------------------------------------------------------------ routes
    def _r_token(self, b: dict[str, Any]) -> HttpResponse:
        if b.get("refreshToken") != self.refresh:
            return _err("AB8050", "Invalid Refresh Token")
        return _ok(self._issue())

    def _r_logout(self, b: dict[str, Any]) -> HttpResponse:
        self.jwt = self.refresh = None
        return _ok("Logout Successfully")

    def _r_profile(self, b: dict[str, Any]) -> HttpResponse:
        return _ok({"clientcode": self.client_code, "name": "Test Trader", "email": "t@example.com",
                    "mobileno": "9999999999", "exchanges": '[ "NSE", "BSE", "NFO", "MCX", "CDS" ]',
                    "products": '[ "DELIVERY", "INTRADAY", "MARGIN"]', "brokerid": "B2C"})

    def _r_rms(self, b: dict[str, Any]) -> HttpResponse:
        f = self.broker.funds()
        return _ok({"net": str(f.available), "availablecash": str(f.available), "collateral": "0",
                    "utiliseddebits": str(f.used_margin), "m2munrealized": "0", "m2mrealized": "0"})

    def _row_for(self, exch: str, tsym: str) -> dict[str, Any] | None:
        return next((r for r in self.instruments if r["exch_seg"] == exch and r["symbol"] == tsym), None)

    def _r_ltp(self, b: dict[str, Any]) -> HttpResponse:
        row = self._row_for(str(b.get("exchange")), str(b.get("tradingsymbol")))
        if row is None or row["token"] != str(b.get("symboltoken")):
            return _err("AB1009", "Symbol Not Found")
        sym = canonical_symbol(row["exch_seg"], row["symbol"])
        try:
            px = self.broker.quote(sym)["ltp"]
        except BrokerError:
            return _err("AB1009", "Symbol Not Found")
        return _ok({"exchange": row["exch_seg"], "tradingsymbol": row["symbol"], "symboltoken": row["token"],
                    "open": str(px), "high": str(px), "low": str(px), "close": str(px), "ltp": str(px)})

    def _r_quote(self, b: dict[str, Any]) -> HttpResponse:
        return _ok({"fetched": [], "unfetched": []})

    def _sync_trades(self) -> None:
        for o in self.broker.order_book():
            seen = self._fills_seen.get(o.broker_order_id, 0)
            if o.filled_qty > seen:
                self.trades.append({
                    "exchange": o.symbol.split(":")[0], "producttype": _PROD_FROM[o.product],
                    "tradingsymbol": self._tsym(o.symbol), "transactiontype": o.side.value,
                    "fillprice": str(o.avg_price), "fillsize": str(o.filled_qty - seen),
                    "orderid": o.broker_order_id, "fillid": str(next(self._fill)), "filltime": "10:15:00"})
                self._fills_seen[o.broker_order_id] = o.filled_qty

    @staticmethod
    def _tsym(symbol: str) -> str:
        exch, sym = symbol.split(":", 1)
        return f"{sym}-EQ" if exch == "NSE" and "-" not in sym else sym

    def _r_order_place(self, b: dict[str, Any]) -> HttpResponse:
        row = self._row_for(str(b.get("exchange")), str(b.get("tradingsymbol")))
        if row is None:
            return _err("AB1009", "Symbol Not Found")
        if b.get("ordertype") not in _OT_TO or b.get("producttype") not in _PROD_TO:
            return _err("AB1012", "Invalid Product Type")
        if b.get("variety") not in ("NORMAL", "STOPLOSS"):
            return _err("AB1008", "Invalid Order Variety")
        if len(str(b.get("ordertag") or "")) >= 20:
            return _err("AB4008", "ordertag length should be less than 20 characters")
        ot = _OT_TO[b["ordertype"]]
        price = Decimal(str(b.get("price") or "0"))
        trig = Decimal(str(b.get("triggerprice") or "0"))
        req = OrderRequest(client_order_id=str(b.get("ordertag") or f"auto{next(self._tok)}"), algo_id="SMARTAPI",
                           symbol=canonical_symbol(row["exch_seg"], row["symbol"]), side=OrderSide(b["transactiontype"]),
                           qty=int(b["quantity"]), order_type=ot, product=_PROD_TO[b["producttype"]],
                           limit_price=price if price > 0 else None, trigger_price=trig if trig > 0 else None)
        try:
            o = self.broker.place_order(req)
        except BrokerError as exc:
            return _err("AB1007", str(exc))
        self._sync_trades()
        return _ok({"script": row["symbol"], "orderid": o.broker_order_id, "uniqueorderid": f"u-{o.broker_order_id}"})

    def _r_order_modify(self, b: dict[str, Any]) -> HttpResponse:
        try:
            price = Decimal(str(b.get("price") or "0"))
            trig = Decimal(str(b.get("triggerprice") or "0"))
            self.broker.modify_order(str(b.get("orderid")), qty=int(b["quantity"]) if b.get("quantity") else None,
                                     limit_price=price if price > 0 else None, trigger_price=trig if trig > 0 else None)
        except BrokerError as exc:
            return _err("AB1013", str(exc))
        self._sync_trades()
        return _ok({"orderid": b.get("orderid"), "uniqueorderid": f"u-{b.get('orderid')}"})

    def _r_order_cancel(self, b: dict[str, Any]) -> HttpResponse:
        try:
            self.broker.cancel_order(str(b.get("orderid")))
        except BrokerError as exc:
            return _err("AB1013", str(exc))
        return _ok({"orderid": b.get("orderid"), "uniqueorderid": f"u-{b.get('orderid')}"})

    def order_row(self, oid: str) -> dict[str, Any]:
        o = next(x for x in self.broker.order_book() if x.broker_order_id == oid)
        variety = "STOPLOSS" if o.order_type in (OrderType.SL, OrderType.SL_M) else "NORMAL"
        return {"variety": variety, "ordertype": _OT_FROM[o.order_type], "producttype": _PROD_FROM[o.product],
                "duration": "DAY", "price": str(o.limit_price or 0), "triggerprice": str(o.trigger_price or 0),
                "quantity": str(o.qty), "tradingsymbol": self._tsym(o.symbol), "transactiontype": o.side.value,
                "exchange": o.symbol.split(":")[0], "symboltoken": self._token(o.symbol),
                "averageprice": str(o.avg_price or 0), "filledshares": str(o.filled_qty),
                "unfilledshares": str(o.qty - o.filled_qty), "orderid": o.broker_order_id, "text": "",
                "status": _STATUS[o.status], "orderstatus": _STATUS[o.status], "ordertag": o.client_order_id,
                "updatetime": "10-Dec-2026 10:15:00"}

    def _token(self, symbol: str) -> str:
        exch = symbol.split(":")[0]
        row = self._row_for(exch, self._tsym(symbol))
        return row["token"] if row else ""

    def _r_order_book(self, b: dict[str, Any]) -> HttpResponse:
        return _ok([self.order_row(o.broker_order_id) for o in self.broker.order_book()] or None)

    def _r_trade_book(self, b: dict[str, Any]) -> HttpResponse:
        self._sync_trades()
        return _ok(list(self.trades) or None)

    def _r_position(self, b: dict[str, Any]) -> HttpResponse:
        rows = []
        for p in self.broker.positions():
            rows.append({"exchange": p.symbol.split(":")[0], "symboltoken": self._token(p.symbol),
                         "producttype": _PROD_FROM[p.product], "tradingsymbol": self._tsym(p.symbol),
                         "netqty": str(p.net_qty), "avgnetprice": str(p.avg_price), "netprice": str(p.avg_price),
                         "ltp": str(self.broker.quote(p.symbol)["ltp"])})
        return _ok(rows or None)

    def _r_holding(self, b: dict[str, Any]) -> HttpResponse:
        return _ok(list(self.holdings) or None)

    def postback_for(self, oid: str) -> dict[str, Any]:
        return {**self.order_row(oid), "clientcode": self.client_code}
