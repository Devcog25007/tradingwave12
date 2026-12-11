"""Deterministic, event-driven strategy engine (shared by backtest and paper).

Execution semantics (documented contract, enforced by tests)
-----------------------------------------------------------
1. Conditions are evaluated on **bar close** using indicator values that only
   depend on bars <= the current bar.
2. A signal produced at the close of bar ``i`` becomes a market order that
   fills at the **open of bar i+1**, adjusted by ``slippage_bps`` against the
   trader and rounded to the tick against the trader. Nothing ever fills at
   the price of the bar that produced the signal.
3. Inside a bar, after any open fill, protective orders are checked against
   the bar's high/low in a *pessimistic* order: stop loss (incl. trailing)
   first, then partial-booking levels, then target. A gap through a level
   fills at the open. Stops get slippage; limit levels (partials/target) do not.
4. The trailing stop ratchets using the bar's high (long) / low (short) *after*
   the bar is processed, so it only affects later bars.
5. Intraday (``session.square_off`` set): new entries are only taken from bars
   whose close is inside [session.start, session.end]; an entry that would fill
   on a different day or at/after square-off is cancelled; open positions are
   closed at the close of the first bar whose close time >= square_off.
6. One position per strategy instance; no pyramiding in DSL v1.
7. Money is Decimal; charges come from the versioned charge model on each fill.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Any

import numpy as np

from .bars import Bars
from .charges import ChargeBreakdown, ChargeModel
from .dsl import Condition, ConditionGroup, IndicatorOperand, PriceOperand, StrategyDSL, ValueOperand
from .indicators import compute, get_spec
from .indicators.core import shift as shift_series
from .money import D, ZERO, money, round_to_tick
from .validator import parse_hhmm

BPS = Decimal("10000")
HUNDRED = Decimal("100")


# --------------------------------------------------------------------------
# configuration and state (all JSON-serialisable for paper persistence)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EngineConfig:
    symbol: str
    exchange: str
    lot_size: int
    tick_size: Decimal
    charges_model: str
    slippage_bps: Decimal = Decimal("0")


@dataclass
class Portfolio:
    cash: Decimal
    realized_pnl: Decimal = ZERO
    total_charges: Decimal = ZERO


@dataclass
class Position:
    id: int
    direction: int  # +1 long, -1 short
    qty: int
    initial_qty: int
    entry_price: Decimal
    entry_ts: str
    entry_charges: Decimal
    entry_charges_left: Decimal
    stop: Decimal | None
    target: Decimal | None
    best_price: Decimal
    partial_done: list[int] = field(default_factory=list)


@dataclass
class Pending:
    action: str  # "entry" | "exit"
    reason: str
    signal_index: int
    signal_ts: str


@dataclass
class RuntimeState:
    position: Position | None = None
    pending: Pending | None = None
    next_position_id: int = 1
    last_index: int = -1

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(asdict(self))

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> RuntimeState:
        if not d:
            return cls()
        pos = d.get("position")
        pend = d.get("pending")
        return cls(
            position=Position(
                id=pos["id"], direction=pos["direction"], qty=pos["qty"], initial_qty=pos["initial_qty"],
                entry_price=Decimal(pos["entry_price"]), entry_ts=pos["entry_ts"],
                entry_charges=Decimal(pos["entry_charges"]), entry_charges_left=Decimal(pos["entry_charges_left"]),
                stop=Decimal(pos["stop"]) if pos["stop"] is not None else None,
                target=Decimal(pos["target"]) if pos["target"] is not None else None,
                best_price=Decimal(pos["best_price"]), partial_done=list(pos["partial_done"]),
            ) if pos else None,
            pending=Pending(**pend) if pend else None,
            next_position_id=d.get("next_position_id", 1),
            last_index=d.get("last_index", -1),
        )


@dataclass(frozen=True)
class Fill:
    ts: str
    side: str  # "buy" | "sell"
    qty: int
    price: Decimal
    order_type: str  # "market" | "stop" | "limit"
    reason: str
    position_id: int
    charges: ChargeBreakdown


@dataclass(frozen=True)
class TradeRecord:
    position_id: int
    entry_ts: str
    exit_ts: str
    side: str  # "long" | "short"
    qty: int
    entry: Decimal
    exit: Decimal
    gross_pnl: Decimal
    charges: Decimal
    pnl: Decimal  # net of all charges attributable to this leg
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id, "entry_ts": self.entry_ts, "exit_ts": self.exit_ts,
            "side": self.side, "qty": self.qty, "entry": float(self.entry), "exit": float(self.exit),
            "gross_pnl": float(self.gross_pnl), "charges": float(self.charges), "pnl": float(self.pnl),
            "reason": self.reason,
        }


@dataclass
class BarOutcome:
    fills: list[Fill] = field(default_factory=list)
    trades: list[TradeRecord] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _jsonable(x: Any) -> Any:
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_jsonable(v) for v in x]
    return x


# --------------------------------------------------------------------------
# signal evaluation
# --------------------------------------------------------------------------


class SignalEvaluator:
    """Pre-computes causal operand series and evaluates condition trees."""

    def __init__(self, dsl: StrategyDSL, bars: Bars) -> None:
        self.dsl = dsl
        self.bars = bars
        self._cache: dict[str, dict[str, np.ndarray]] = {}
        self.entry = self._group(dsl.entry)
        self.exit = self._group(dsl.exit) if dsl.exit.conditions else np.zeros(len(bars), dtype=bool)

    def _series(self, o: Any) -> np.ndarray:
        n = len(self.bars)
        if isinstance(o, ValueOperand):
            return np.full(n, float(o.value))
        if isinstance(o, PriceOperand):
            base = {"close": self.bars.close, "open": self.bars.open, "high": self.bars.high, "low": self.bars.low}[o.price]
            return shift_series(base, o.shift)
        assert isinstance(o, IndicatorOperand)
        key = f"{o.ind}|{sorted(o.params.items())}"
        if key not in self._cache:
            self._cache[key] = compute(o.ind, self.bars, dict(o.params))
        out = o.output or get_spec(o.ind).default_output
        return shift_series(self._cache[key][out], o.shift)

    def _cond(self, c: Condition) -> np.ndarray:
        a, b = self._series(c.left), self._series(c.right)
        with np.errstate(invalid="ignore"):
            if c.op == ">":
                r = a > b
            elif c.op == "<":
                r = a < b
            elif c.op == ">=":
                r = a >= b
            elif c.op == "<=":
                r = a <= b
            else:
                pa, pb = shift_series(a, 1), shift_series(b, 1)
                if c.op == "crosses_above":
                    r = (a > b) & (pa <= pb)
                else:
                    r = (a < b) & (pa >= pb)
        valid = ~(np.isnan(a) | np.isnan(b))
        if c.op in ("crosses_above", "crosses_below"):
            valid &= ~(np.isnan(shift_series(a, 1)) | np.isnan(shift_series(b, 1)))
        return np.asarray(r & valid, dtype=bool)

    def _group(self, g: ConditionGroup) -> np.ndarray:
        parts = [self._group(c) if isinstance(c, ConditionGroup) else self._cond(c) for c in g.conditions]
        if not parts:
            return np.zeros(len(self.bars), dtype=bool)
        out = parts[0].copy()
        for p in parts[1:]:
            out = (out & p) if g.logic == "AND" else (out | p)
        return out


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------


class StrategyEngine:
    def __init__(self, dsl: StrategyDSL, bars: Bars, config: EngineConfig) -> None:
        self.dsl = dsl
        self.bars = bars
        self.cfg = config
        self.signals = SignalEvaluator(dsl, bars)
        self.charges = ChargeModel(config.charges_model)
        self.direction = 1 if dsl.entry.side == "long" else -1
        sess = dsl.session
        self.intraday = bool(sess and sess.square_off)
        self.win_start = parse_hhmm(sess.start) if sess else None
        self.win_end = parse_hhmm(sess.end) if sess else None
        self.square_off = parse_hhmm(sess.square_off) if sess and sess.square_off else None
        self.daily = bars.timeframe == "1d"
        r = dsl.risk
        self.sl = D(r.stop_loss_pct) if r.stop_loss_pct else None
        self.tp = D(r.target_pct) if r.target_pct else None
        self.trail = D(r.trailing_sl_pct) if r.trailing_sl_pct else None
        self.partials = [(D(p.at_pct), D(p.qty_pct)) for p in dsl.risk.partial_booking]

    # ---- helpers ----------------------------------------------------------
    def _px(self, i: int, col: str) -> Decimal:
        return D(float(getattr(self.bars, col)[i]))

    def _ts(self, i: int) -> str:
        return self.bars.ts[i].isoformat()

    def _close_ts(self, i: int) -> str:
        return self.bars.close_ts[i].isoformat()

    def _slip(self, price: Decimal, side: str) -> Decimal:
        bps = self.cfg.slippage_bps
        if side == "buy":
            return round_to_tick(price * (1 + bps / BPS), self.cfg.tick_size, "up")
        return round_to_tick(price * (1 - bps / BPS), self.cfg.tick_size, "down")

    def _lot_floor(self, q: Decimal | int) -> int:
        lot = self.cfg.lot_size
        n = int(D(q).to_integral_value(rounding=ROUND_FLOOR))
        return (n // lot) * lot

    def _entry_window_ok(self, i: int) -> bool:
        if self.daily or self.win_start is None or self.win_end is None:
            return True
        t = self.bars.close_ts[i].timetz().replace(tzinfo=None)
        if not (self.win_start <= t <= self.win_end):
            return False
        return not (self.square_off and t >= self.square_off)

    def size(self, price: Decimal, cash: Decimal) -> int:
        z = self.dsl.sizing
        v = D(z.value)
        lot = self.cfg.lot_size
        if z.mode == "fixed_qty":
            q = Decimal(int(v))
        elif z.mode == "lots":
            q = Decimal(int(v) * lot)
        elif z.mode == "pct_capital":
            q = cash * v / HUNDRED / price
        elif z.mode == "fixed_amount":
            q = v / price
        else:  # risk_pct
            assert self.sl is not None
            q = (cash * v / HUNDRED) / (price * self.sl / HUNDRED)
        qty = self._lot_floor(q)
        # No leverage in v1: notional (plus a 0.5% buffer for charges) must fit in cash.
        affordable = self._lot_floor(cash / (price * Decimal("1.005"))) if cash > 0 else 0
        return max(0, min(qty, affordable))

    def _fill(self, ts: str, side: str, qty: int, price: Decimal, otype: str, reason: str, pid: int, pf: Portfolio) -> Fill:
        day = datetime.fromisoformat(ts).date()
        ch = self.charges.compute(side, qty, price, self.cfg.exchange, day)
        notional = price * qty
        pf.cash += (notional if side == "sell" else -notional) - ch.total
        pf.total_charges += ch.total
        return Fill(ts, side, qty, price, otype, reason, pid, ch)

    def _open_position(self, i: int, st: RuntimeState, pf: Portfolio, out: BarOutcome) -> None:
        raw = self._px(i, "open")
        side = "buy" if self.direction == 1 else "sell"
        price = self._slip(raw, side)
        qty = self.size(price, pf.cash)
        if qty <= 0:
            out.notes.append(f"{self._ts(i)} entry skipped: insufficient capital for one lot")
            return
        pid = st.next_position_id
        st.next_position_id += 1
        f = self._fill(self._ts(i), side, qty, price, "market", "entry_signal", pid, pf)
        out.fills.append(f)
        d = self.direction
        stop = price * (1 - d * self.sl / HUNDRED) if self.sl else None
        target = price * (1 + d * self.tp / HUNDRED) if self.tp else None
        tick = self.cfg.tick_size
        st.position = Position(
            id=pid, direction=d, qty=qty, initial_qty=qty, entry_price=price, entry_ts=f.ts,
            entry_charges=f.charges.total, entry_charges_left=f.charges.total,
            stop=round_to_tick(stop, tick, "nearest") if stop is not None else None,
            target=round_to_tick(target, tick, "nearest") if target is not None else None,
            best_price=price,
        )

    def _exit(self, st: RuntimeState, pf: Portfolio, out: BarOutcome, ts: str, qty: int, price: Decimal,
              otype: str, reason: str) -> None:
        pos = st.position
        assert pos is not None and 0 < qty <= pos.qty
        side = "sell" if pos.direction == 1 else "buy"
        f = self._fill(ts, side, qty, price, otype, reason, pos.id, pf)
        out.fills.append(f)
        if qty == pos.qty:
            entry_alloc = pos.entry_charges_left
        else:
            entry_alloc = money(pos.entry_charges * qty / pos.initial_qty)
        pos.entry_charges_left -= entry_alloc
        gross = (price - pos.entry_price) * qty * pos.direction
        charges = entry_alloc + f.charges.total
        net = money(gross - charges)
        pf.realized_pnl += net
        out.trades.append(
            TradeRecord(pos.id, pos.entry_ts, ts, "long" if pos.direction == 1 else "short", qty,
                        pos.entry_price, price, money(gross), charges, net, reason)
        )
        pos.qty -= qty
        if pos.qty == 0:
            st.position = None

    def _effective_stop(self, pos: Position) -> Decimal | None:
        stops = [s for s in (pos.stop,) if s is not None]
        if self.trail is not None:
            trail = pos.best_price * (1 - pos.direction * self.trail / HUNDRED)
            stops.append(round_to_tick(trail, self.cfg.tick_size, "nearest"))
        if not stops:
            return None
        return max(stops) if pos.direction == 1 else min(stops)

    def _intrabar(self, i: int, st: RuntimeState, pf: Portfolio, out: BarOutcome, gap_check: bool) -> None:
        pos = st.position
        if pos is None:
            return
        o, h, lo = self._px(i, "open"), self._px(i, "high"), self._px(i, "low")
        ts = self._ts(i)
        d = pos.direction
        stop = self._effective_stop(pos)
        exit_side = "sell" if d == 1 else "buy"
        # 1) stop (pessimistic: assumed to trade before any favourable level)
        if stop is not None:
            hit = (lo <= stop) if d == 1 else (h >= stop)
            if hit:
                gapped = gap_check and ((o <= stop) if d == 1 else (o >= stop))
                level = o if gapped else stop
                reason = "trailing_stop" if (pos.stop is None or stop != pos.stop) and self.trail else "stop_loss"
                self._exit(st, pf, out, ts, pos.qty, self._slip(level, exit_side), "stop", reason)
                return
        # 2) partial bookings
        for k, (at, qpct) in enumerate(self.partials):
            if k in pos.partial_done or st.position is None:
                continue
            level = round_to_tick(pos.entry_price * (1 + d * at / HUNDRED), self.cfg.tick_size, "nearest")
            if (h >= level) if d == 1 else (lo <= level):
                pos.partial_done.append(k)
                q = self._lot_floor(Decimal(pos.initial_qty) * qpct / HUNDRED)
                q = min(q, pos.qty - self.cfg.lot_size) if pos.qty > self.cfg.lot_size else 0
                if q > 0:
                    gapped = gap_check and ((o >= level) if d == 1 else (o <= level))
                    self._exit(st, pf, out, ts, q, o if gapped else level, "limit", f"partial_{_num(at)}pct")
        # 3) target
        pos = st.position
        if pos is not None and pos.target is not None:
            tgt = pos.target
            if (h >= tgt) if d == 1 else (lo <= tgt):
                gapped = gap_check and ((o >= tgt) if d == 1 else (o <= tgt))
                self._exit(st, pf, out, ts, pos.qty, o if gapped else tgt, "limit", "target")

    # ---- main step ---------------------------------------------------------
    def process_bar(self, i: int, st: RuntimeState, pf: Portfolio) -> BarOutcome:
        """Advance the simulation over bar ``i``. Must be called with i increasing by 1."""
        if i != st.last_index + 1:
            raise ValueError(f"bars must be processed in order: expected {st.last_index + 1}, got {i}")
        out = BarOutcome()
        bar_day = self.bars.day_id[i]

        # 1. execute the order produced at the previous bar's close, at this open
        had_position_at_open = st.position is not None
        if st.pending is not None:
            p = st.pending
            st.pending = None
            if p.action == "entry" and st.position is None:
                sig_day = self.bars.day_id[p.signal_index]
                open_t = self.bars.ts[i].timetz().replace(tzinfo=None)
                if self.intraday and (bar_day != sig_day or (self.square_off and open_t >= self.square_off)):
                    out.notes.append(f"{self._ts(i)} intraday entry cancelled (outside session)")
                else:
                    self._open_position(i, st, pf, out)
            elif p.action == "exit" and st.position is not None:
                side = "sell" if st.position.direction == 1 else "buy"
                self._exit(st, pf, out, self._ts(i), st.position.qty, self._slip(self._px(i, "open"), side),
                           "market", p.reason)

        # 2. protective orders inside the bar
        self._intrabar(i, st, pf, out, gap_check=had_position_at_open)

        # 3. trailing reference ratchets with this bar's extreme (affects later bars only)
        pos = st.position
        if pos is not None:
            ext = self._px(i, "high") if pos.direction == 1 else self._px(i, "low")
            if (ext > pos.best_price) if pos.direction == 1 else (ext < pos.best_price):
                pos.best_price = ext

        # 4. bar close: intraday square-off, then signals for the next bar
        close_t = self.bars.close_ts[i].timetz().replace(tzinfo=None)
        squared = False
        if self.intraday and self.square_off and close_t >= self.square_off and st.position is not None:
            side = "sell" if st.position.direction == 1 else "buy"
            self._exit(st, pf, out, self._close_ts(i), st.position.qty, self._slip(self._px(i, "close"), side),
                       "market", "square_off")
            squared = True
        if st.position is not None:
            if self.signals.exit[i]:
                st.pending = Pending("exit", "exit_signal", i, self._close_ts(i))
        elif not squared and self.signals.entry[i] and self._entry_window_ok(i):
            st.pending = Pending("entry", "entry_signal", i, self._close_ts(i))

        st.last_index = i
        return out

    def close_out(self, i: int, st: RuntimeState, pf: Portfolio, reason: str) -> BarOutcome:
        """Flatten at bar ``i``'s close (end of data, deployment stop)."""
        out = BarOutcome()
        st.pending = None
        if st.position is not None:
            side = "sell" if st.position.direction == 1 else "buy"
            self._exit(st, pf, out, self._close_ts(i), st.position.qty, self._slip(self._px(i, "close"), side),
                       "market", reason)
        return out

    def mark_to_market(self, i: int, st: RuntimeState, pf: Portfolio) -> Decimal:
        pos = st.position
        if pos is None:
            return pf.cash
        return pf.cash + self._px(i, "close") * pos.qty * pos.direction


def _num(x: Decimal) -> str:
    s = format(x.normalize(), "f")
    return s.replace(".", "_")
