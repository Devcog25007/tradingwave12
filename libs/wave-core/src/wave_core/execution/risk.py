"""Pre-trade risk checks, limits and the OPS throttle (Phase 7).

The risk engine is a pure function of (order intent, limits, snapshot). The OMS calls it synchronously for every
new order and **fails closed**: an exception, a missing reference price or missing limits reject the order with
``risk_unavailable`` / ``no_reference_price`` — never "allow".

Limits come in layers (platform → organisation → user/account → deployment). ``merge_limits`` takes the most
restrictive non-empty value of each field, so a lower layer can only tighten what a higher layer allows.

Checks (codes in brackets are returned to the caller and written to the order timeline):

1. order type allowed by the exchange-rule table — market / stop-market orders refused for algo orders
   [``order_type_not_allowed``] (compliance matrix 3.16, C-ORDTYPE)
2. quantity positive, multiple of the lot size, at most the freeze quantity when known [``invalid_qty``,
   ``lot_size``, ``freeze_qty``]
3. limit / trigger price on the tick grid [``tick_size``]
4. price band / fat-finger: limit within ``price_band_pct`` of the reference (last traded) price; no reference
   price → reject [``price_band``, ``no_reference_price``]
5. max order quantity and max order value [``max_order_qty``, ``max_order_value``]
6. max open orders on the account [``max_open_orders``]
7. per-symbol, per-strategy and gross exposure after the order, counting working orders
   [``symbol_exposure``, ``strategy_exposure``, ``gross_exposure``]
8. daily loss limit: when realised + unrealised P&L today is at or below −limit, only risk-reducing orders pass
   [``daily_loss_limit``]

Risk-reducing orders (exits that shrink the account's net position in that symbol) skip 7 and 8 so a user can
always get flat; 1–6 still apply.

OPS throttle: at most ``max_orders_per_second`` (hard ceiling 10, the exchange threshold for unregistered client
algos per NSE/INVG/67858 — see docs/05 §2 item 4) new orders in any rolling one-second window per
(account, exchange segment) [``ops_throttle``].
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from ..instruments import get_instrument
from .orders import Order, OrderIntent
from .positions import Position

ZERO = Decimal("0")
OPS_HARD_CAP = 10  # orders/second per exchange segment (threshold for unregistered client algos)


@dataclass(frozen=True)
class RiskLimits:
    max_order_value: Decimal | None = None  # INR per order
    max_order_qty: int | None = None
    max_symbol_exposure: Decimal | None = None  # INR, |net position| x price per symbol on the account
    max_strategy_exposure: Decimal | None = None  # INR per strategy (all its symbols)
    max_gross_exposure: Decimal | None = None  # INR across the account
    daily_loss_limit: Decimal | None = None  # INR (positive number); breach blocks new risk
    max_open_orders: int | None = None
    price_band_pct: Decimal | None = None  # fat-finger band around the reference price, in percent
    max_orders_per_second: int | None = None  # capped at OPS_HARD_CAP
    allow_market_orders: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in asdict(self).items():
            out[k] = str(v) if isinstance(v, Decimal) else v
        return out

    @classmethod
    def from_dict(cls, d: Mapping[str, Any] | None) -> RiskLimits:
        if not d:
            return cls()
        kw: dict[str, Any] = {}
        for f in fields(cls):
            if f.name not in d or d[f.name] is None or d[f.name] == "":
                continue
            v = d[f.name]
            if f.name == "allow_market_orders":
                kw[f.name] = bool(v)
            elif f.name in ("max_order_qty", "max_open_orders", "max_orders_per_second"):
                kw[f.name] = int(v)
            else:
                kw[f.name] = Decimal(str(v))
        return cls(**kw)

    def loosens(self, other: RiskLimits) -> list[str]:
        """Fields where ``other`` is less restrictive than ``self`` (used to require step-up for loosening)."""
        out = []
        for f in fields(self):
            a, b = getattr(self, f.name), getattr(other, f.name)
            if f.name == "allow_market_orders":
                if b and not a:
                    out.append(f.name)
            elif a is not None and (b is None or b > a):
                out.append(f.name)
        return out


# Proposed platform defaults (client to confirm): sized for a retail pilot; every value is editable by an admin.
PLATFORM_DEFAULT_LIMITS = RiskLimits(
    max_order_value=Decimal("1000000"),
    max_order_qty=10_000,
    max_symbol_exposure=Decimal("2000000"),
    max_strategy_exposure=Decimal("2000000"),
    max_gross_exposure=Decimal("5000000"),
    daily_loss_limit=Decimal("50000"),
    max_open_orders=50,
    price_band_pct=Decimal("5"),
    max_orders_per_second=OPS_HARD_CAP,
    allow_market_orders=False,
)


def merge_limits(*layers: RiskLimits | None) -> RiskLimits:
    """Most restrictive non-empty value per field; OPS always capped at ``OPS_HARD_CAP``."""
    kw: dict[str, Any] = {}
    for f in fields(RiskLimits):
        vals = [getattr(x, f.name) for x in layers if x is not None]
        if f.name == "allow_market_orders":
            kw[f.name] = bool(vals) and all(vals)
            continue
        present = [v for v in vals if v is not None]
        kw[f.name] = min(present) if present else None
    ops = kw.get("max_orders_per_second")
    kw["max_orders_per_second"] = min(ops, OPS_HARD_CAP) if ops else OPS_HARD_CAP
    return RiskLimits(**kw)


@dataclass(frozen=True)
class InstrumentRules:
    lot_size: int = 1
    tick_size: Decimal = Decimal("0.05")
    freeze_qty: int | None = None  # exchange freeze limit per order; None = not loaded (pending contract master)
    segment: str = ""


def default_instrument_rules(symbol: str) -> InstrumentRules | None:
    inst = get_instrument(symbol)
    if inst is None:
        return None
    return InstrumentRules(inst.lot_size, Decimal(str(inst.tick_size)), None, inst.segment)


@dataclass
class RiskSnapshot:
    positions: dict[str, Position] = field(default_factory=dict)  # account level, by symbol
    strategy_exposure: dict[str, Decimal] = field(default_factory=dict)  # strategy id -> INR exposure
    open_orders: list[Order] = field(default_factory=list)  # working orders on the account
    ltp: dict[str, Decimal] = field(default_factory=dict)
    realized_today: Decimal = ZERO

    def unrealized(self) -> Decimal:
        return sum((p.unrealized(self.ltp.get(s)) for s, p in self.positions.items()), ZERO)


@dataclass(frozen=True)
class RiskCheck:
    name: str
    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    code: str  # "ok" or the first failing check
    message: str
    checks: tuple[RiskCheck, ...] = ()
    reducing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"approved": self.approved, "code": self.code, "message": self.message, "reducing": self.reducing,
                "checks": [asdict(c) for c in self.checks]}


def _signed(side: str, qty: int) -> int:
    return qty if side.upper() == "BUY" else -qty


class RiskEngine:
    def __init__(self, limits: RiskLimits,
                 rules: Callable[[str], InstrumentRules | None] = default_instrument_rules) -> None:
        self.limits = limits
        self.rules = rules

    def check(self, intent: OrderIntent, snap: RiskSnapshot) -> RiskDecision:
        lim = self.limits
        checks: list[RiskCheck] = []

        def fail(code: str, msg: str) -> RiskDecision:
            checks.append(RiskCheck(code, False, msg))
            return RiskDecision(False, code, msg, tuple(checks), reducing)

        def ok(code: str, msg: str = "") -> None:
            checks.append(RiskCheck(code, True, msg))

        pos = snap.positions.get(intent.symbol)
        net = pos.net_qty if pos else 0
        signed = _signed(intent.side, intent.qty)
        reducing = net != 0 and (net > 0) != (signed > 0) and abs(signed) <= abs(net)

        # 1 order type (exchange rule table)
        if intent.order_type in ("MARKET", "SL-M") and not lim.allow_market_orders:
            return fail("order_type_not_allowed", "Market and stop-market orders are not permitted for algo orders; "
                                                  "use LIMIT or SL with a price")
        if intent.order_type not in ("LIMIT", "SL", "MARKET", "SL-M"):
            return fail("order_type_not_allowed", f"Unknown order type {intent.order_type}")
        ok("order_type")
        # 2 quantity, lot size, freeze qty
        rules = self.rules(intent.symbol)
        if rules is None:
            return fail("unknown_instrument", f"{intent.symbol} is not in the instrument master")
        if intent.qty <= 0:
            return fail("invalid_qty", "Quantity must be positive")
        if intent.qty % rules.lot_size:
            return fail("lot_size", f"Quantity must be a multiple of the lot size {rules.lot_size}")
        if rules.freeze_qty is not None and intent.qty > rules.freeze_qty:
            return fail("freeze_qty", f"Quantity exceeds the exchange freeze limit {rules.freeze_qty}; slice the order")
        ok("quantity", f"lot {rules.lot_size}" + (f", freeze {rules.freeze_qty}" if rules.freeze_qty else ""))
        # 3 tick grid
        for label, px in (("limit", intent.limit_price), ("trigger", intent.trigger_price)):
            if px is not None:
                if px <= 0:
                    return fail("tick_size", f"{label} price must be positive")
                if (px / rules.tick_size) % 1 != 0:
                    return fail("tick_size", f"{label} price {px} is not a multiple of the tick {rules.tick_size}")
        if intent.order_type in ("LIMIT", "SL") and intent.limit_price is None:
            return fail("tick_size", "LIMIT and SL orders need a limit price")
        if intent.order_type in ("SL", "SL-M") and intent.trigger_price is None:
            return fail("tick_size", "Stop orders need a trigger price")
        ok("tick_size")
        # 4 price band (fat finger); fail closed without a reference price
        ref = snap.ltp.get(intent.symbol)
        if ref is None or ref <= 0:
            return fail("no_reference_price", f"No reference price for {intent.symbol}; cannot run price checks")
        px = intent.limit_price or ref
        if lim.price_band_pct is not None and intent.limit_price is not None:
            dev = abs(intent.limit_price - ref) / ref * 100
            if dev > lim.price_band_pct:
                return fail("price_band", f"Limit {intent.limit_price} is {dev:.2f}% from the last price {ref} "
                                          f"(band ±{lim.price_band_pct}%)")
        ok("price_band", f"ref {ref}")
        # 5 order size
        value = px * intent.qty
        if lim.max_order_qty is not None and intent.qty > lim.max_order_qty:
            return fail("max_order_qty", f"Quantity {intent.qty} exceeds the limit {lim.max_order_qty}")
        if lim.max_order_value is not None and value > lim.max_order_value:
            return fail("max_order_value", f"Order value ₹{value:,.2f} exceeds the limit ₹{lim.max_order_value:,.2f}")
        ok("order_size", f"value {value:.2f}")
        # 6 open orders
        if lim.max_open_orders is not None and len(snap.open_orders) >= lim.max_open_orders:
            return fail("max_open_orders", f"{len(snap.open_orders)} open orders; limit {lim.max_open_orders}")
        ok("open_orders", str(len(snap.open_orders)))
        if reducing:
            ok("exposure", "risk-reducing order: exposure and loss limits not applied")
            return RiskDecision(True, "ok", "approved (risk-reducing)", tuple(checks), True)
        # 7 exposure after the order, counting working orders in the same direction
        pending = sum(_signed(o.intent.side, o.remaining_qty) for o in snap.open_orders
                      if o.intent.symbol == intent.symbol)
        projected = abs(net + pending + signed) * px
        if lim.max_symbol_exposure is not None and projected > lim.max_symbol_exposure:
            return fail("symbol_exposure", f"{intent.symbol} exposure would be ₹{projected:,.2f}; "
                                           f"limit ₹{lim.max_symbol_exposure:,.2f}")
        if intent.strategy_id and lim.max_strategy_exposure is not None:
            cur = snap.strategy_exposure.get(intent.strategy_id, ZERO)
            pend_s = sum(abs(o.remaining_qty) * (o.intent.limit_price or ref) for o in snap.open_orders
                         if o.intent.strategy_id == intent.strategy_id)
            s_exp = cur + pend_s + value
            if s_exp > lim.max_strategy_exposure:
                return fail("strategy_exposure", f"Strategy exposure would be ₹{s_exp:,.2f}; "
                                                 f"limit ₹{lim.max_strategy_exposure:,.2f}")
        if lim.max_gross_exposure is not None:
            gross = sum((p.exposure(snap.ltp.get(s)) for s, p in snap.positions.items()), ZERO)
            gross += sum(abs(o.remaining_qty) * (o.intent.limit_price or snap.ltp.get(o.intent.symbol) or ZERO)
                         for o in snap.open_orders)
            if gross + value > lim.max_gross_exposure:
                return fail("gross_exposure", f"Gross exposure would be ₹{gross + value:,.2f}; "
                                              f"limit ₹{lim.max_gross_exposure:,.2f}")
        ok("exposure", f"symbol {projected:.2f}")
        # 8 daily loss
        if lim.daily_loss_limit is not None:
            pnl = snap.realized_today + snap.unrealized()
            if pnl <= -lim.daily_loss_limit:
                return fail("daily_loss_limit", f"Today's P&L ₹{pnl:,.2f} breached the daily loss limit "
                                                f"₹{lim.daily_loss_limit:,.2f}; only exits are allowed")
        ok("daily_loss")
        return RiskDecision(True, "ok", "approved", tuple(checks), False)


class OpsThrottle:
    """Rolling one-second window per key: at most ``rate`` acquisitions in any 1 s interval (rate ≤ 10)."""

    def __init__(self, rate: int = OPS_HARD_CAP, window_seconds: float = 1.0) -> None:
        self.rate = max(1, min(rate, OPS_HARD_CAP))
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def try_acquire(self, key: str, now: float, rate: int | None = None) -> bool:
        cap = max(1, min(rate or self.rate, OPS_HARD_CAP))
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= cap:
            return False
        q.append(now)
        return True

    def max_in_any_window(self, key: str) -> int:
        """Largest number of acquisitions inside any rolling window still held (for tests/metrics)."""
        q = list(self._hits.get(key, ()))
        best = 0
        j = 0
        for i in range(len(q)):
            while q[i] - q[j] >= self.window:
                j += 1
            best = max(best, i - j + 1)
        return best


def segment_of(symbol: str, rules: Callable[[str], InstrumentRules | None] = default_instrument_rules) -> str:
    r = rules(symbol)
    if r is not None and r.segment:
        return r.segment
    return symbol.split(":", 1)[0]


def with_ops(limits: RiskLimits, ops: int) -> RiskLimits:
    return replace(limits, max_orders_per_second=min(ops, OPS_HARD_CAP))


__all__: Sequence[str] = (
    "OPS_HARD_CAP", "PLATFORM_DEFAULT_LIMITS", "InstrumentRules", "OpsThrottle", "RiskCheck", "RiskDecision",
    "RiskEngine", "RiskLimits", "RiskSnapshot", "default_instrument_rules", "merge_limits", "segment_of",
)
