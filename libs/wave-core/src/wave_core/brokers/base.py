"""Universal Broker Adapter (UBA) SDK — abstract contract.

Every broker integration implements ``BrokerAdapter``. The OMS and the
broker-gateway service only ever talk to this interface, so adding a broker
means writing one adapter plus passing the conformance suite
(``tests/test_brokers.py`` runs it against ``MockBroker``).

Order-placing methods require an ``algo_id`` tag (SEBI retail-algo framework:
every algo order must carry an exchange-issued identifier) and a
``client_order_id`` used as the idempotency key.

Live egress is double-keyed: a real adapter only sends place/modify/cancel
to a broker when it was constructed with ``live_trading_enabled=True``
(the deployment-wide ``LIVE_TRADING_ENABLED`` flag, default false) **and**
the individual call passes ``confirm_live=True``. Anything else raises
``LiveTradingDisabled`` before a byte leaves the process.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL = "SL"  # stop-loss limit
    SL_M = "SL-M"  # stop-loss market


class Product(str, Enum):
    INTRADAY = "MIS"
    DELIVERY = "CNC"
    NORMAL = "NRML"  # F&O carry-forward


class OrderStatus(str, Enum):
    ACKED = "ACKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"  # day order lapsed at session end (exchange/broker initiated)


class BrokerError(Exception):
    """Base class for adapter errors (normalised across brokers)."""


class LiveTradingDisabled(BrokerError):
    """Raised by real-broker adapters until the regulatory gate opens."""


class OrderRejected(BrokerError):
    pass


class DuplicateOrder(BrokerError):
    pass


class AuthenticationError(BrokerError):
    """Login failed (bad client code / PIN / TOTP / API key)."""


class SessionExpired(AuthenticationError):
    """The broker session (access/refresh token) is missing, invalid or past its validity."""


class RateLimited(BrokerError):
    """The broker throttled the request (or the adapter refused to exceed a documented limit)."""


class BrokerUnavailable(BrokerError):
    """Network failure, timeout, 5xx or an unparseable broker response."""


class InstrumentNotFound(BrokerError):
    pass


class OrderNotFound(BrokerError):
    pass


def require_live_egress(enabled: bool, confirm_live: bool, broker: str) -> None:
    """Double-key gate for any call that would send an order to a real broker."""
    if not enabled:
        raise LiveTradingDisabled(f"{broker}: live order egress is disabled (LIVE_TRADING_ENABLED is false)")
    if not confirm_live:
        raise LiveTradingDisabled(f"{broker}: live order egress requires an explicit per-call confirmation")


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    algo_id: str
    symbol: str  # canonical EXCHANGE:SYMBOL
    side: OrderSide
    qty: int
    order_type: OrderType
    product: Product
    limit_price: Decimal | None = None
    trigger_price: Decimal | None = None


@dataclass
class BrokerOrder:
    broker_order_id: str
    client_order_id: str
    algo_id: str
    symbol: str
    side: OrderSide
    qty: int
    order_type: OrderType
    product: Product
    status: OrderStatus
    filled_qty: int = 0
    avg_price: Decimal | None = None
    limit_price: Decimal | None = None
    trigger_price: Decimal | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class BrokerPosition:
    symbol: str
    product: Product
    net_qty: int
    avg_price: Decimal
    ltp: Decimal | None = None
    pnl: Decimal | None = None


@dataclass(frozen=True)
class Funds:
    available: Decimal
    used_margin: Decimal
    cash: Decimal | None = None
    collateral: Decimal | None = None


@dataclass(frozen=True)
class CapabilityManifest:
    code: str
    name: str
    exchanges: tuple[str, ...]
    segments: tuple[str, ...]
    order_types: tuple[str, ...]
    products: tuple[str, ...]
    auth: str
    session_validity: str
    order_rate_limit_per_sec: int | None
    websocket_market_data: bool
    order_postbacks: bool
    static_ip_required: bool
    supports_gtt: bool
    supports_basket: bool
    adapter_version: str
    live_enabled: bool = False
    account_linking: bool = False  # read-only account link (profile/funds/positions) implemented
    status: str = "planned"
    docs_url: str = ""
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.code,
            "key": self.code,
            "code": self.code,
            "name": self.name,
            "live_enabled": self.live_enabled,
            "account_linking": self.account_linking,
            "status": self.status,
            "segments": list(self.segments),
            "exchanges": list(self.exchanges),
            "capabilities": {
                "order_types": list(self.order_types),
                "products": list(self.products),
                "auth": self.auth,
                "session_validity": self.session_validity,
                "order_rate_limit_per_sec": self.order_rate_limit_per_sec,
                "websocket_market_data": self.websocket_market_data,
                "order_postbacks": self.order_postbacks,
                "static_ip_required": self.static_ip_required,
                "gtt": self.supports_gtt,
                "basket_orders": self.supports_basket,
            },
            "adapter_version": self.adapter_version,
            "docs_url": self.docs_url,
            "notes": " ".join(self.notes),
            "verified": False,
        }


class BrokerAdapter(abc.ABC):
    """The contract every broker integration implements."""

    manifest: CapabilityManifest

    # --- session ------------------------------------------------------------
    @abc.abstractmethod
    def login_url(self, state: str) -> str:
        """URL that starts the broker's OAuth/login flow."""

    @abc.abstractmethod
    def exchange_token(self, request_token: str) -> dict[str, Any]:
        """Exchange the login callback token for an access session."""

    # --- reference / data ---------------------------------------------------
    @abc.abstractmethod
    def instruments(self, exchange: str) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def quote(self, symbol: str) -> dict[str, Any]: ...

    # --- orders (live egress: gated, see module docstring) -------------------
    @abc.abstractmethod
    def place_order(self, req: OrderRequest, *, confirm_live: bool = False) -> BrokerOrder: ...

    @abc.abstractmethod
    def modify_order(self, broker_order_id: str, *, qty: int | None = None,
                     limit_price: Decimal | None = None, trigger_price: Decimal | None = None,
                     confirm_live: bool = False) -> BrokerOrder: ...

    @abc.abstractmethod
    def cancel_order(self, broker_order_id: str, *, confirm_live: bool = False) -> BrokerOrder: ...

    @abc.abstractmethod
    def order_book(self) -> list[BrokerOrder]: ...

    @abc.abstractmethod
    def trade_book(self) -> list[dict[str, Any]]: ...

    # --- portfolio ------------------------------------------------------------
    @abc.abstractmethod
    def positions(self) -> list[BrokerPosition]: ...

    @abc.abstractmethod
    def funds(self) -> Funds: ...

    def holdings(self) -> list[dict[str, Any]]:
        """Demat holdings (delivery). Optional: adapters without it return []."""
        return []

    def profile(self) -> dict[str, Any]:
        """Account profile (client code, name, enabled exchanges/products). Never contains secrets."""
        raise BrokerError(f"{self.manifest.code}: profile not supported")

    # --- events ---------------------------------------------------------------
    @abc.abstractmethod
    def normalize_postback(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Map a broker postback/WebSocket order update to the canonical event shape."""


def validate_order_request(req: OrderRequest, manifest: CapabilityManifest) -> None:
    """Pre-flight checks every adapter applies before talking to a broker."""
    if not req.algo_id:
        raise OrderRejected("algo_id is required on every algorithmic order")
    if not req.client_order_id:
        raise OrderRejected("client_order_id (idempotency key) is required")
    if req.qty <= 0:
        raise OrderRejected("qty must be positive")
    if req.order_type.value not in manifest.order_types:
        raise OrderRejected(f"{manifest.code} does not support {req.order_type.value}")
    if req.product.value not in manifest.products:
        raise OrderRejected(f"{manifest.code} does not support product {req.product.value}")
    if req.order_type in (OrderType.LIMIT, OrderType.SL) and req.limit_price is None:
        raise OrderRejected("limit_price required for LIMIT/SL orders")
    if req.order_type in (OrderType.SL, OrderType.SL_M) and req.trigger_price is None:
        raise OrderRejected("trigger_price required for stop orders")
    if req.symbol.split(":")[0] not in manifest.exchanges:
        raise OrderRejected(f"{manifest.code} adapter does not route to {req.symbol.split(':')[0]}")
