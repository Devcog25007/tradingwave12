"""Angel One SmartAPI adapter (Phase 6 launch broker).

Implements every ``BrokerAdapter`` method against the SmartAPI REST API
(https://smartapi.angelbroking.com/docs, reference client
https://github.com/angel-one/smartapi-python). Spec and sources:
``docs/07-broker-integration.md``.

Safety properties (tested in ``tests/test_angelone.py`` and the conformance
suite):

* **No live egress by default.** ``place_order`` / ``modify_order`` /
  ``cancel_order`` raise ``LiveTradingDisabled`` unless the adapter was built
  with ``live_trading_enabled=True`` *and* the call passes
  ``confirm_live=True``. The gate runs before validation and before any I/O.
* **Read-only calls** (profile, funds, positions, holdings, order/trade book,
  quotes, instruments) work once a session exists.
* **No secrets in logs, reprs or exceptions.** The API key, PIN, TOTP and
  tokens are held in fields excluded from ``repr``; error messages carry only
  the broker's ``errorcode``/``message``.
* **Documented rate limits are respected client-side** (per-route minimum
  interval) so the adapter never trips SmartAPI's 403 throttle on its own.
* **Session validity:** SmartAPI sessions last until 00:00 IST; the adapter
  refuses calls on an expired session without touching the network and
  raises ``SessionExpired`` so callers can re-authenticate.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

from .base import (
    AuthenticationError,
    BrokerAdapter,
    BrokerError,
    BrokerOrder,
    BrokerPosition,
    BrokerUnavailable,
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
    RateLimited,
    SessionExpired,
    require_live_egress,
    validate_order_request,
)
from .totp import totp_now
from .transport import HttpResponse, HttpTransport, TransportError, UrllibTransport

IST = timezone(timedelta(hours=5, minutes=30), "IST")

ROOT_URL = "https://apiconnect.angelone.in"
PUBLISHER_LOGIN_URL = "https://smartapi.angelone.in/publisher-login"
INSTRUMENT_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

ROUTES: dict[str, str] = {
    "login": "/rest/auth/angelbroking/user/v1/loginByPassword",
    "token": "/rest/auth/angelbroking/jwt/v1/generateTokens",
    "logout": "/rest/secure/angelbroking/user/v1/logout",
    "profile": "/rest/secure/angelbroking/user/v1/getProfile",
    "rms": "/rest/secure/angelbroking/user/v1/getRMS",
    "order.place": "/rest/secure/angelbroking/order/v1/placeOrder",
    "order.modify": "/rest/secure/angelbroking/order/v1/modifyOrder",
    "order.cancel": "/rest/secure/angelbroking/order/v1/cancelOrder",
    "order.book": "/rest/secure/angelbroking/order/v1/getOrderBook",
    "trade.book": "/rest/secure/angelbroking/order/v1/getTradeBook",
    "ltp": "/rest/secure/angelbroking/order/v1/getLtpData",
    "position": "/rest/secure/angelbroking/order/v1/getPosition",
    "holding": "/rest/secure/angelbroking/portfolio/v1/getHolding",
    "quote": "/rest/secure/angelbroking/market/v1/quote/",
}

# Requests/second per route, from https://smartapi.angelbroking.com/docs/RateLimit.
# Place/modify/cancel share one cumulative 9 rps bucket ("orders").
RATE_LIMITS: dict[str, float] = {
    "login": 1, "token": 1, "logout": 1, "profile": 3, "rms": 2,
    "orders": 9, "order.book": 1, "trade.book": 1, "ltp": 10, "position": 1, "holding": 1, "quote": 10,
}
_BUCKET = {"order.place": "orders", "order.modify": "orders", "order.cancel": "orders"}

# --- enum mapping (docs: "Order Constants") ---------------------------------
_OT_TO = {OrderType.MARKET: "MARKET", OrderType.LIMIT: "LIMIT", OrderType.SL: "STOPLOSS_LIMIT", OrderType.SL_M: "STOPLOSS_MARKET"}
_OT_FROM = {v: k for k, v in _OT_TO.items()}
_PROD_TO = {Product.INTRADAY: "INTRADAY", Product.DELIVERY: "DELIVERY", Product.NORMAL: "CARRYFORWARD"}
# Reads also see MARGIN (margin delivery) and BO (bracket order leg); map them to the nearest canonical product.
_PROD_FROM = {"INTRADAY": Product.INTRADAY, "DELIVERY": Product.DELIVERY, "CARRYFORWARD": Product.NORMAL,
              "MARGIN": Product.NORMAL, "BO": Product.INTRADAY}
_VARIETY = {OrderType.MARKET: "NORMAL", OrderType.LIMIT: "NORMAL", OrderType.SL: "STOPLOSS", OrderType.SL_M: "STOPLOSS"}

_TERMINAL = {"complete": OrderStatus.FILLED, "cancelled": OrderStatus.CANCELLED, "rejected": OrderStatus.REJECTED,
             "cancelled after market order": OrderStatus.CANCELLED}
# WebSocket order-status codes (docs: "Websocket Order Status").
_WS_STATUS = {"AB01": "open", "AB02": "cancelled", "AB03": "rejected", "AB04": "modified", "AB05": "complete",
              "AB06": "after market order req received", "AB07": "cancelled after market order",
              "AB08": "modify after market order req received", "AB09": "open pending", "AB10": "trigger pending",
              "AB11": "modify pending"}

# --- error mapping (docs: "Error Codes") ------------------------------------
_SESSION_CODES = {"AG8001", "AG8002", "AG8003", "AB8050", "AB8051", "AB1010", "AB1011"}
_AUTH_CODES = {"AB1000", "AB1001", "AB1002", "AB1005", "AB1031", "AB1032"}
_REJECT_CODES = {"AB1006", "AB1008", "AB1012", "AB2002", "AB4008", "AB1017"}
_NOT_FOUND = {"AB1009": InstrumentNotFound, "AB1018": InstrumentNotFound, "AB1013": OrderNotFound}
_UNAVAILABLE = {"AB1004", "AB2000", "AB2001"}

MAX_ORDERTAG = 19  # "length of the tag should be less than 20 characters"

ANGELONE_MANIFEST = CapabilityManifest(
    code="angelone", name="Angel One (SmartAPI)",
    exchanges=("NSE", "BSE", "NFO", "BFO", "MCX", "CDS"),
    segments=("NSE_EQ", "BSE_EQ", "NSE_FO", "BSE_FO", "MCX_FO", "CDS"),
    # SmartAPI accepts MARKET/IOC too, but Angel One prohibits Market and IOC orders for algo trading
    # from 1 Apr 2026, so the adapter only routes LIMIT and stop-loss-limit orders.
    order_types=("LIMIT", "SL"), products=("MIS", "CNC", "NRML"),
    auth="client_code_pin_totp | publisher_login_redirect",
    session_validity="until 00:00 IST (midnight) on the login day",
    order_rate_limit_per_sec=9, websocket_market_data=True, order_postbacks=True, static_ip_required=True,
    supports_gtt=True, supports_basket=False, adapter_version="0.6.0", live_enabled=False,
    account_linking=True, status="read-only",
    docs_url="https://smartapi.angelbroking.com/docs",
    notes=(
        "Read-only account linking is live (profile, funds, positions, holdings, order/trade book, quotes).",
        "Order egress is locked pending legal review and requires LIVE_TRADING_ENABLED plus per-call confirmation.",
        "From 1 Apr 2026 Angel One accepts API orders only from the registered static IP; Market and IOC orders are prohibited for algos.",
    ),
)


# =============================================================== session


def next_ist_midnight(now: datetime) -> datetime:
    """SmartAPI: 'The session established via SmartAPI remains active till 12 midnight'."""
    local = now.astimezone(IST)
    return datetime(local.year, local.month, local.day, tzinfo=IST) + timedelta(days=1)


@dataclass
class AngelOneSession:
    client_code: str
    jwt_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    feed_token: str = field(default="", repr=False)
    expires_at: datetime = field(default_factory=lambda: next_ist_midnight(datetime.now(UTC)))

    def to_dict(self) -> dict[str, Any]:
        """For encrypted storage only — never return this to a client."""
        return {"client_code": self.client_code, "jwt_token": self.jwt_token, "refresh_token": self.refresh_token,
                "feed_token": self.feed_token, "expires_at": self.expires_at.isoformat()}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> AngelOneSession:
        return cls(client_code=d["client_code"], jwt_token=d["jwt_token"], refresh_token=d.get("refresh_token", ""),
                   feed_token=d.get("feed_token", ""), expires_at=datetime.fromisoformat(d["expires_at"]))


# =============================================================== instruments


def _dec(x: Any) -> Decimal | None:
    if x is None or x == "":
        return None
    try:
        return Decimal(str(x).replace(" ", ""))
    except InvalidOperation:
        return None


def canonical_symbol(exchange: str, tradingsymbol: str) -> str:
    """NSE cash 'RELIANCE-EQ' -> 'NSE:RELIANCE' (platform convention); everything else verbatim."""
    if exchange == "NSE" and tradingsymbol.endswith("-EQ"):
        tradingsymbol = tradingsymbol[:-3]
    return f"{exchange}:{tradingsymbol}"


class InstrumentMaster:
    """SmartAPI scrip master (``OpenAPIScripMaster.json``), indexed for symbol <-> token resolution.

    The dump is regenerated daily and is large (tens of MB); share one instance per process and
    call ``refresh_if_stale`` rather than reloading per request.
    """

    def __init__(self, rows: list[dict[str, Any]] | None = None, *, loaded_on: str | None = None) -> None:
        self._rows: list[dict[str, Any]] = []
        self._by_sym: dict[tuple[str, str], dict[str, Any]] = {}
        self._by_token: dict[tuple[str, str], dict[str, Any]] = {}
        self.loaded_on = loaded_on
        self._lock = threading.Lock()
        if rows is not None:
            self._index(rows)

    def _index(self, rows: list[dict[str, Any]]) -> None:
        by_sym, by_tok = {}, {}
        for r in rows:
            ex, ts, tok = str(r.get("exch_seg", "")), str(r.get("symbol", "")), str(r.get("token", ""))
            if ex and ts:
                by_sym[(ex, ts)] = r
            if ex and tok:
                by_tok[(ex, tok)] = r
        self._rows, self._by_sym, self._by_token = rows, by_sym, by_tok

    @property
    def loaded(self) -> bool:
        return bool(self._rows)

    def load(self, transport: HttpTransport, url: str = INSTRUMENT_MASTER_URL, *, timeout: float = 60.0) -> None:
        try:
            resp = transport.request("GET", url, headers={"Accept": "application/json"}, timeout=timeout)
        except TransportError as exc:
            raise BrokerUnavailable(f"instrument master download failed: {exc}") from None
        if resp.status != 200 or not isinstance(resp.body, list):
            raise BrokerUnavailable(f"instrument master download failed (HTTP {resp.status})")
        with self._lock:
            self._index(resp.body)
            self.loaded_on = datetime.now(IST).date().isoformat()

    def refresh_if_stale(self, transport: HttpTransport, url: str = INSTRUMENT_MASTER_URL) -> None:
        if not self.loaded or self.loaded_on != datetime.now(IST).date().isoformat():
            self.load(transport, url)

    def resolve(self, symbol: str) -> dict[str, Any]:
        """Canonical 'EXCH:SYMBOL' -> scrip-master row. NSE cash tries 'SYMBOL-EQ' first."""
        try:
            exch, sym = symbol.split(":", 1)
        except ValueError:
            raise InstrumentNotFound(f"symbol must be EXCHANGE:SYMBOL, got {symbol!r}") from None
        candidates = [f"{sym}-EQ", sym] if exch == "NSE" and "-" not in sym else [sym]
        for c in candidates:
            row = self._by_sym.get((exch, c))
            if row is not None:
                return row
        raise InstrumentNotFound(f"{symbol} not found in the Angel One instrument master")

    def by_token(self, exchange: str, token: str) -> dict[str, Any] | None:
        return self._by_token.get((exchange, str(token)))

    def rows(self, exchange: str) -> list[dict[str, Any]]:
        return [r for r in self._rows if r.get("exch_seg") == exchange]

    @staticmethod
    def normalize(r: dict[str, Any]) -> dict[str, Any]:
        ex = str(r.get("exch_seg", ""))
        strike = _dec(r.get("strike"))
        tick = _dec(r.get("tick_size"))
        return {
            "symbol": canonical_symbol(ex, str(r.get("symbol", ""))),
            "exchange": ex,
            "tradingsymbol": r.get("symbol"),
            "token": str(r.get("token", "")),
            "name": r.get("name"),
            "instrument_type": r.get("instrumenttype") or "EQ",
            "expiry": r.get("expiry") or None,
            # Scrip-master strike and tick are quoted in paise (inferred from the dump; verify in UAT).
            "strike": (strike / 100) if strike is not None and strike > 0 else None,
            "lot_size": int(Decimal(str(r.get("lotsize") or 1))),
            "tick_size": (tick / 100) if tick is not None and tick > 0 else None,
        }


_SHARED_MASTER = InstrumentMaster()


# =============================================================== throttle


class _Throttle:
    """Per-route minimum spacing between calls (client-side guard for the documented limits)."""

    def __init__(self, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._clock, self._sleep = clock, sleep
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, bucket: str) -> None:
        rps = RATE_LIMITS.get(bucket)
        if not rps:
            return
        gap = 1.0 / rps
        with self._lock:
            now = self._clock()
            last = self._last.get(bucket)
            if last is not None and now - last < gap:
                self._sleep(gap - (now - last))
                now = self._clock()
            self._last[bucket] = now


# =============================================================== adapter


class AngelOneAdapter(BrokerAdapter):
    manifest = ANGELONE_MANIFEST

    def __init__(
        self,
        api_key: str,
        client_code: str | None = None,
        *,
        transport: HttpTransport | None = None,
        session: AngelOneSession | None = None,
        live_trading_enabled: bool = False,
        client_local_ip: str = "127.0.0.1",
        client_public_ip: str = "127.0.0.1",
        mac_address: str = "00:00:00:00:00:00",
        root_url: str = ROOT_URL,
        login_url_base: str = PUBLISHER_LOGIN_URL,
        instrument_master: InstrumentMaster | None = None,
        instrument_master_url: str = INSTRUMENT_MASTER_URL,
        now: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 10.0,
    ) -> None:
        if not api_key:
            raise AuthenticationError("Angel One API key is required")
        self._api_key = api_key
        self.client_code = client_code or (session.client_code if session else None)
        self._transport = transport or UrllibTransport()
        self.session = session
        self._live = live_trading_enabled
        self._ips = (client_local_ip, client_public_ip, mac_address)
        self._root = root_url.rstrip("/")
        self._login_base = login_url_base
        self._master = instrument_master if instrument_master is not None else _SHARED_MASTER
        self._master_url = instrument_master_url
        self._now = now or (lambda: datetime.now(UTC))
        self._throttle = _Throttle(monotonic, sleep)
        self._timeout = timeout
        self._algo_ids: dict[str, str] = {}  # broker_order_id -> algo_id (SmartAPI has no algo field)
        self._client_ids: dict[str, str] = {}  # client_order_id -> broker_order_id (idempotency)
        self.on_session_change: Callable[[AngelOneSession | None], None] | None = None

    def __repr__(self) -> str:  # never leak the key or tokens
        return f"AngelOneAdapter(client_code={self.client_code!r}, session={'yes' if self.session else 'no'}, live={self._live})"

    # ------------------------------------------------------------------ plumbing
    def _headers(self, auth: bool) -> dict[str, str]:
        local_ip, public_ip, mac = self._ips
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": local_ip,
            "X-ClientPublicIP": public_ip,
            "X-MACAddress": mac,
            "X-PrivateKey": self._api_key,
        }
        if auth:
            assert self.session is not None
            h["Authorization"] = f"Bearer {self.session.jwt_token}"
        return h

    def session_valid(self) -> bool:
        return self.session is not None and self._now() < self.session.expires_at

    def _require_session(self) -> None:
        if self.session is None:
            raise SessionExpired("Angel One: no active session — link or re-authenticate the account")
        if self._now() >= self.session.expires_at:
            raise SessionExpired("Angel One: session expired at 00:00 IST — re-authenticate")

    def _call(self, route: str, method: str = "GET", body: dict[str, Any] | None = None, *, auth: bool = True) -> Any:
        if auth:
            self._require_session()
        self._throttle.wait(_BUCKET.get(route, route))
        try:
            resp = self._transport.request(method, self._root + ROUTES[route], headers=self._headers(auth),
                                           json_body=body, timeout=self._timeout)
        except TransportError as exc:
            raise BrokerUnavailable(f"Angel One {route}: network error ({exc})") from None
        return self._unwrap(route, resp)

    def _unwrap(self, route: str, resp: HttpResponse) -> Any:
        body = resp.body
        text = body if isinstance(body, str) else ""
        if resp.status == 403 and (not isinstance(body, dict) or "rate" in str(body).lower() or "access denied" in str(body).lower()):
            raise RateLimited(f"Angel One {route}: rate limit exceeded")
        if resp.status == 429:
            raise RateLimited(f"Angel One {route}: rate limit exceeded")
        if resp.status == 401:
            self._expire()
            raise SessionExpired(f"Angel One {route}: unauthorised — re-authenticate")
        if resp.status >= 500:
            raise BrokerUnavailable(f"Angel One {route}: HTTP {resp.status}")
        if not isinstance(body, dict):
            raise BrokerUnavailable(f"Angel One {route}: unexpected response (HTTP {resp.status}) {text[:80]}")
        if body.get("error_type") == "TokenException":
            self._expire()
            raise SessionExpired(f"Angel One {route}: {body.get('message') or 'token invalid'}")
        ok = body.get("status") in (True, "true", "True")
        if ok and resp.status < 400:
            return body.get("data")
        code = str(body.get("errorcode") or "")
        msg = str(body.get("message") or "request failed")[:200]
        detail = f"Angel One {route}: {msg}" + (f" [{code}]" if code else "")
        if code in _SESSION_CODES:
            self._expire()
            raise SessionExpired(detail)
        if route == "login" or code in _AUTH_CODES:
            raise AuthenticationError(detail)
        if code in _NOT_FOUND:
            raise _NOT_FOUND[code](detail)
        if code in _REJECT_CODES or route.startswith("order."):
            raise OrderRejected(detail)
        if code in _UNAVAILABLE:
            raise BrokerUnavailable(detail)
        raise BrokerError(detail)

    def _expire(self) -> None:
        if self.session is not None:
            self.session = None
            if self.on_session_change:
                self.on_session_change(None)

    def _set_session(self, data: Any, client_code: str) -> AngelOneSession:
        if not isinstance(data, dict) or not data.get("jwtToken"):
            raise AuthenticationError("Angel One: login response did not contain a session token")
        jwt = str(data["jwtToken"])
        jwt = jwt[7:] if jwt.startswith("Bearer ") else jwt
        self.session = AngelOneSession(client_code=client_code, jwt_token=jwt,
                                       refresh_token=str(data.get("refreshToken") or ""),
                                       feed_token=str(data.get("feedToken") or ""),
                                       expires_at=next_ist_midnight(self._now()))
        self.client_code = client_code
        if self.on_session_change:
            self.on_session_change(self.session)
        return self.session

    # ------------------------------------------------------------------ session
    def login_url(self, state: str) -> str:
        """Publisher login: Angel One redirects to the app's registered URL with auth_token & feed_token."""
        return f"{self._login_base}?{urlencode({'api_key': self._api_key, 'state': state})}"

    def exchange_token(self, request_token: str, *, feed_token: str = "", refresh_token: str = "") -> dict[str, Any]:
        """Adopt the ``auth_token`` from a publisher-login redirect and verify it with getProfile."""
        if not request_token:
            raise AuthenticationError("Angel One: missing auth_token")
        provisional = AngelOneSession(client_code=self.client_code or "", jwt_token=request_token,
                                      refresh_token=refresh_token, feed_token=feed_token,
                                      expires_at=next_ist_midnight(self._now()))
        self.session = provisional
        try:
            prof = self.profile()
        except SessionExpired:
            self.session = None
            raise AuthenticationError("Angel One: auth_token rejected") from None
        provisional.client_code = prof.get("client_code") or provisional.client_code
        self.client_code = provisional.client_code
        if self.on_session_change:
            self.on_session_change(provisional)
        return self.session_summary()

    def login(self, pin: str, *, totp: str | None = None, totp_secret: str | None = None,
              client_code: str | None = None) -> dict[str, Any]:
        """loginByPassword: client code + PIN + current TOTP -> jwtToken / refreshToken / feedToken."""
        code = client_code or self.client_code
        if not code:
            raise AuthenticationError("Angel One: client code is required")
        if not pin:
            raise AuthenticationError("Angel One: PIN is required")
        if totp is None:
            if not totp_secret:
                raise AuthenticationError("Angel One: a TOTP code or TOTP secret is required")
            try:
                totp = totp_now(totp_secret, now=self._now().timestamp())
            except ValueError as exc:
                raise AuthenticationError(f"Angel One: {exc}") from None
        totp = totp.strip().replace(" ", "")
        if not (totp.isdigit() and len(totp) == 6):
            raise AuthenticationError("Angel One: TOTP must be 6 digits")
        data = self._call("login", "POST", {"clientcode": code, "password": pin, "totp": totp}, auth=False)
        self._set_session(data, code)
        return self.session_summary()

    def renew_session(self) -> dict[str, Any]:
        """generateTokens with the refresh token (same-day only: refresh tokens die at midnight too)."""
        self._require_session()
        assert self.session is not None
        if not self.session.refresh_token:
            raise SessionExpired("Angel One: no refresh token — full login required")
        data = self._call("token", "POST", {"refreshToken": self.session.refresh_token})
        if isinstance(data, dict) and not data.get("refreshToken"):
            data = {**data, "refreshToken": self.session.refresh_token}
        self._set_session(data, self.session.client_code)
        return self.session_summary()

    def logout(self) -> None:
        if self.session is None:
            return
        try:
            if self.session_valid():
                self._call("logout", "POST", {"clientcode": self.session.client_code})
        finally:
            self.session = None
            if self.on_session_change:
                self.on_session_change(None)

    def session_summary(self) -> dict[str, Any]:
        """Safe to show a user: no tokens."""
        s = self.session
        return {"client_code": s.client_code if s else self.client_code, "active": self.session_valid(),
                "expires_at": s.expires_at.isoformat() if s else None}

    def profile(self) -> dict[str, Any]:
        d = self._call("profile") or {}

        def _lst(v: Any) -> list[str]:
            if isinstance(v, list):
                return [str(x) for x in v]
            if isinstance(v, str):
                return [x.strip(' "[]') for x in v.split(",") if x.strip(' "[]')]
            return []

        # Data minimisation: email / mobile are deliberately not surfaced.
        return {"client_code": d.get("clientcode"), "name": d.get("name"), "broker_id": d.get("brokerid"),
                "exchanges": _lst(d.get("exchanges")), "products": _lst(d.get("products"))}

    # ------------------------------------------------------------------ reference / data
    def _ensure_master(self) -> None:
        self._master.refresh_if_stale(self._transport, self._master_url)

    def instruments(self, exchange: str) -> list[dict[str, Any]]:
        if exchange not in self.manifest.exchanges:
            raise InstrumentNotFound(f"Angel One adapter does not route to {exchange}")
        self._ensure_master()
        return [InstrumentMaster.normalize(r) for r in self._master.rows(exchange)]

    def resolve(self, symbol: str) -> dict[str, Any]:
        if not self._master.loaded:
            self._ensure_master()
        return self._master.resolve(symbol)

    def quote(self, symbol: str) -> dict[str, Any]:
        self._require_session()
        row = self.resolve(symbol)
        ex = str(row["exch_seg"])
        d = self._call("ltp", "POST", {"exchange": ex, "tradingsymbol": row["symbol"], "symboltoken": str(row["token"])})
        if isinstance(d, list):
            d = d[0] if d else {}
        if not isinstance(d, dict) or _dec(d.get("ltp")) is None:
            raise InstrumentNotFound(f"Angel One: no quote for {symbol}")
        return {"symbol": canonical_symbol(ex, str(row["symbol"])), "exchange": ex, "token": str(row["token"]),
                "ltp": _dec(d.get("ltp")), "open": _dec(d.get("open")), "high": _dec(d.get("high")),
                "low": _dec(d.get("low")), "close": _dec(d.get("close"))}

    # ------------------------------------------------------------------ orders (gated)
    def place_order(self, req: OrderRequest, *, confirm_live: bool = False) -> BrokerOrder:
        require_live_egress(self._live, confirm_live, self.manifest.name)
        validate_order_request(req, self.manifest)
        if len(req.client_order_id) > MAX_ORDERTAG:
            raise OrderRejected(f"client_order_id must be <= {MAX_ORDERTAG} chars (sent as SmartAPI ordertag)")
        if req.client_order_id in self._client_ids:
            raise DuplicateOrder(f"client_order_id {req.client_order_id} already used")
        self._require_session()
        row = self.resolve(req.symbol)
        params: dict[str, Any] = {
            "variety": _VARIETY[req.order_type],
            "tradingsymbol": row["symbol"],
            "symboltoken": str(row["token"]),
            "transactiontype": req.side.value,
            "exchange": row["exch_seg"],
            "ordertype": _OT_TO[req.order_type],
            "producttype": _PROD_TO[req.product],
            "duration": "DAY",  # IOC is prohibited for algo orders
            "quantity": str(req.qty),
            "price": str(req.limit_price) if req.limit_price is not None else "0",
            "triggerprice": str(req.trigger_price) if req.trigger_price is not None else "0",
            "squareoff": "0",
            "stoploss": "0",
            "ordertag": req.client_order_id,
        }
        d = self._call("order.place", "POST", params)
        oid = str((d or {}).get("orderid") or "")
        if not oid:
            raise OrderRejected("Angel One: placeOrder returned no order id")
        self._client_ids[req.client_order_id] = oid
        self._algo_ids[oid] = req.algo_id
        o = BrokerOrder(oid, req.client_order_id, req.algo_id, req.symbol, req.side, req.qty, req.order_type,
                        req.product, OrderStatus.ACKED, limit_price=req.limit_price, trigger_price=req.trigger_price)
        o.events.append({"to": OrderStatus.ACKED.value, "uniqueorderid": (d or {}).get("uniqueorderid")})
        return o

    def _raw_order(self, broker_order_id: str) -> dict[str, Any]:
        for r in self._call("order.book") or []:
            if str(r.get("orderid")) == str(broker_order_id):
                return dict(r)
        raise OrderNotFound(f"Angel One: order {broker_order_id} not in today's order book")

    def modify_order(self, broker_order_id: str, *, qty: int | None = None, limit_price: Decimal | None = None,
                     trigger_price: Decimal | None = None, confirm_live: bool = False) -> BrokerOrder:
        require_live_egress(self._live, confirm_live, self.manifest.name)
        raw = self._raw_order(broker_order_id)
        cur = self._order_from_row(raw)
        if cur.status not in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED):
            raise OrderRejected(f"order {broker_order_id} is {cur.status.value}; cannot modify")
        params = {
            "variety": raw.get("variety") or _VARIETY[cur.order_type],
            "orderid": str(broker_order_id),
            "ordertype": raw.get("ordertype"),
            "producttype": raw.get("producttype"),
            "duration": raw.get("duration") or "DAY",
            "price": str(limit_price if limit_price is not None else (cur.limit_price or 0)),
            "triggerprice": str(trigger_price if trigger_price is not None else (cur.trigger_price or 0)),
            "quantity": str(qty if qty is not None else cur.qty),
            "tradingsymbol": raw.get("tradingsymbol"),
            "symboltoken": str(raw.get("symboltoken") or ""),
            "exchange": raw.get("exchange"),
        }
        self._call("order.modify", "POST", params)
        cur.qty = qty if qty is not None else cur.qty
        cur.limit_price = limit_price if limit_price is not None else cur.limit_price
        cur.trigger_price = trigger_price if trigger_price is not None else cur.trigger_price
        cur.events.append({"to": "MODIFIED"})  # final state arrives by postback / order book
        return cur

    def cancel_order(self, broker_order_id: str, *, confirm_live: bool = False) -> BrokerOrder:
        require_live_egress(self._live, confirm_live, self.manifest.name)
        raw = self._raw_order(broker_order_id)
        cur = self._order_from_row(raw)
        if cur.status not in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED):
            raise OrderRejected(f"order {broker_order_id} is {cur.status.value}; cannot cancel")
        self._call("order.cancel", "POST", {"variety": raw.get("variety") or "NORMAL", "orderid": str(broker_order_id)})
        cur.status = OrderStatus.CANCELLED  # broker accepted the cancel; the OMS reconciles via postback
        cur.events.append({"to": OrderStatus.CANCELLED.value, "source": "cancel_ack"})
        return cur

    # ------------------------------------------------------------------ normalisation
    @staticmethod
    def map_status(raw: str | None, filled: int, qty: int) -> OrderStatus:
        s = (raw or "").strip().lower()
        if s in _TERMINAL:
            return _TERMINAL[s]
        if 0 < filled < qty:
            return OrderStatus.PARTIALLY_FILLED
        if qty and filled >= qty:
            return OrderStatus.FILLED
        return OrderStatus.ACKED  # open / *pending / modified / AMO received / unknown: treat as working

    def _order_from_row(self, r: dict[str, Any]) -> BrokerOrder:
        qty = int(Decimal(str(r.get("quantity") or 0)))
        filled = int(Decimal(str(r.get("filledshares") or 0)))
        raw_status = str(r.get("orderstatus") or r.get("status") or "")
        status = self.map_status(raw_status, filled, qty)
        avg, price, trig = _dec(r.get("averageprice")), _dec(r.get("price")), _dec(r.get("triggerprice"))
        oid = str(r.get("orderid") or "")
        ot = _OT_FROM.get(str(r.get("ordertype") or ""), OrderType.LIMIT)
        o = BrokerOrder(
            broker_order_id=oid,
            client_order_id=str(r.get("ordertag") or ""),
            algo_id=self._algo_ids.get(oid, ""),
            symbol=canonical_symbol(str(r.get("exchange") or ""), str(r.get("tradingsymbol") or "")),
            side=OrderSide(str(r.get("transactiontype") or "BUY").upper()),
            qty=qty,
            order_type=ot,
            product=_PROD_FROM.get(str(r.get("producttype") or ""), Product.NORMAL),
            status=status,
            filled_qty=filled,
            avg_price=avg if avg else None,
            limit_price=price if price else None,
            trigger_price=trig if trig else None,
        )
        o.events.append({"to": status.value, "broker_status": raw_status, "text": str(r.get("text") or "")[:200]})
        return o

    def order_book(self) -> list[BrokerOrder]:
        return [self._order_from_row(r) for r in (self._call("order.book") or [])]

    def trade_book(self) -> list[dict[str, Any]]:
        out = []
        for r in self._call("trade.book") or []:
            out.append({
                "order_id": str(r.get("orderid") or ""),
                "trade_id": str(r.get("fillid") or ""),
                "symbol": canonical_symbol(str(r.get("exchange") or ""), str(r.get("tradingsymbol") or "")),
                "side": str(r.get("transactiontype") or "").upper(),
                "qty": int(Decimal(str(r.get("fillsize") or 0))),
                "price": _dec(r.get("fillprice")),
                "product": _PROD_FROM.get(str(r.get("producttype") or ""), Product.NORMAL).value,
                "time": r.get("filltime"),
            })
        return out

    # ------------------------------------------------------------------ portfolio
    def positions(self) -> list[BrokerPosition]:
        out = []
        for r in self._call("position") or []:
            net = int(Decimal(str(r.get("netqty") or 0)))
            if not net:
                continue
            avg = _dec(r.get("avgnetprice")) or _dec(r.get("netprice")) or Decimal("0")
            out.append(BrokerPosition(
                symbol=canonical_symbol(str(r.get("exchange") or ""), str(r.get("tradingsymbol") or "")),
                product=_PROD_FROM.get(str(r.get("producttype") or ""), Product.NORMAL),
                net_qty=net, avg_price=avg, ltp=_dec(r.get("ltp")),
                pnl=_dec(r.get("pnl")) if r.get("pnl") is not None else _dec(r.get("unrealised")),
            ))
        return sorted(out, key=lambda p: (p.symbol, p.product.value))

    def holdings(self) -> list[dict[str, Any]]:
        d = self._call("holding") or []
        if isinstance(d, dict):  # getAllHolding shape: {"holdings": [...], "totalholding": {...}}
            d = d.get("holdings") or []
        return [{
            "symbol": canonical_symbol(str(r.get("exchange") or ""), str(r.get("tradingsymbol") or "")),
            "isin": r.get("isin"),
            "qty": int(Decimal(str(r.get("quantity") or 0))),
            "avg_price": _dec(r.get("averageprice")),
            "ltp": _dec(r.get("ltp")),
            "pnl": _dec(r.get("profitandloss")),
            "product": r.get("product"),
        } for r in d]

    def funds(self) -> Funds:
        d = self._call("rms") or {}
        net = _dec(d.get("net"))
        if net is None:
            raise BrokerUnavailable("Angel One: RMS response missing 'net'")
        return Funds(available=net, used_margin=_dec(d.get("utiliseddebits")) or Decimal("0"),
                     cash=_dec(d.get("availablecash")), collateral=_dec(d.get("collateral")))

    # ------------------------------------------------------------------ events
    def normalize_postback(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accepts a webhook postback body or a ``smart-order-update`` WebSocket message."""
        od = payload.get("orderData")
        data: dict[str, Any] = od if isinstance(od, dict) else payload
        if not data.get("orderid"):
            if payload.get("order-status") == "AB00":
                return {"event": "connected"}
            raise BrokerError("Angel One postback without orderid")
        if not (data.get("orderstatus") or data.get("status")) and payload.get("order-status") in _WS_STATUS:
            data = {**data, "orderstatus": _WS_STATUS[str(payload["order-status"])]}
        o = self._order_from_row(data)
        return {
            "broker_order_id": o.broker_order_id,
            "client_order_id": o.client_order_id,
            "status": o.status.value,
            "filled_qty": o.filled_qty,
            "avg_price": str(o.avg_price) if o.avg_price is not None else None,
            "broker_status": o.events[-1]["broker_status"],
            "text": o.events[-1]["text"],
            "symbol": o.symbol,
            "update_time": data.get("updatetime"),
        }

