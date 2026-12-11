"""Semantic validation and plain-English preview for Strategy DSL v1.

Error codes (stable, used by UI and tests):
  SCHEMA            structural problem (missing field, wrong type)
  SCHEMA_VERSION    unsupported schema_version
  TIMEFRAME         unsupported timeframe
  INSTRUMENT        malformed / unknown instrument
  SEGMENT           rule that the instrument's market segment does not allow
  UNKNOWN_INDICATOR indicator not in the registry
  BAD_PARAMS        indicator parameter missing range/type, or bad output name
  LOOKAHEAD         anything that would read data not yet available at bar close
  CONDITION         degenerate condition (e.g. constant vs constant)
  NO_ENTRY / NO_EXIT
  RISK / SIZING / SESSION
Warnings use the same shape and never make a strategy invalid.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import time
from typing import Any

from pydantic import ValidationError

from .bars import TIMEFRAME_MINUTES
from .dsl import (
    SCHEMA_VERSION,
    Condition,
    ConditionGroup,
    IndicatorOperand,
    PriceOperand,
    StrategyDSL,
    ValueOperand,
    iter_conditions,
)
from .indicators import IndicatorParamError, get_spec, resolve_params, warmup_bars
from .instruments import KNOWN_BUT_UNSUPPORTED, SUPPORTED_EXCHANGES, get_instrument

EXCHANGE_HOURS = {"NSE": (time(9, 15), time(15, 30)), "BSE": (time(9, 15), time(15, 30)), "NFO": (time(9, 15), time(15, 30))}
MAX_SHIFT = 500
_SYMBOL_RE = re.compile(r"^[A-Z]{2,5}:[A-Z0-9&\-_.]{1,40}$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass
class Issue:
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


@dataclass
class ValidationResult:
    valid: bool
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    strategy: StrategyDSL | None = None
    preview: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": [str(e) for e in self.errors],
            "warnings": [str(w) for w in self.warnings],
            "issues": [e.to_dict() | {"severity": "error"} for e in self.errors]
            + [w.to_dict() | {"severity": "warning"} for w in self.warnings],
            "preview": self.preview,
        }


def parse_hhmm(s: str) -> time | None:
    m = _HHMM.match(s or "")
    return time(int(m.group(1)), int(m.group(2))) if m else None


def _loc(loc: tuple[Any, ...]) -> str:
    # pydantic union branches add class names to loc; drop them for readability
    parts = [str(p) for p in loc if not (isinstance(p, str) and p[:1].isupper())]
    return ".".join(parts)


def validate_dsl(raw: dict[str, Any] | StrategyDSL) -> ValidationResult:
    errors: list[Issue] = []
    warnings: list[Issue] = []

    if isinstance(raw, dict) and raw.get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION:
        return ValidationResult(
            False, [Issue("SCHEMA_VERSION", "schema_version", f"unsupported schema_version; expected {SCHEMA_VERSION!r}")]
        )
    try:
        s = raw if isinstance(raw, StrategyDSL) else StrategyDSL.model_validate(raw)
    except ValidationError as exc:
        seen: set[str] = set()
        for e in exc.errors():
            msg = f"{_loc(e['loc'])}: {e['msg']}"
            if msg not in seen:
                seen.add(msg)
                errors.append(Issue("SCHEMA", _loc(e["loc"]), e["msg"]))
        return ValidationResult(False, errors)

    # ---- timeframe ---------------------------------------------------------
    if s.timeframe not in TIMEFRAME_MINUTES:
        errors.append(Issue("TIMEFRAME", "timeframe", f"unsupported timeframe {s.timeframe!r}; use one of {', '.join(TIMEFRAME_MINUTES)}"))

    # ---- instruments -------------------------------------------------------
    instruments = []
    for i, sym in enumerate(s.instruments):
        path = f"instruments.{i}"
        if not _SYMBOL_RE.match(sym):
            errors.append(Issue("INSTRUMENT", path, f"{sym!r} must look like EXCHANGE:SYMBOL, e.g. NSE:RELIANCE"))
            continue
        exch = sym.split(":")[0]
        if exch in KNOWN_BUT_UNSUPPORTED:
            errors.append(Issue("SEGMENT", path, f"{exch}: {KNOWN_BUT_UNSUPPORTED[exch]}"))
            continue
        if exch not in SUPPORTED_EXCHANGES:
            errors.append(Issue("INSTRUMENT", path, f"unknown exchange {exch!r}"))
            continue
        inst = get_instrument(sym)
        if inst is None:
            errors.append(Issue("INSTRUMENT", path, f"{sym} is not in the instrument master"))
            continue
        instruments.append(inst)
    if len(set(s.instruments)) != len(s.instruments):
        errors.append(Issue("INSTRUMENT", "instruments", "duplicate instruments"))
    segments = {i.segment for i in instruments}
    is_fno = any(i.kind == "future" for i in instruments)
    is_equity = any(i.kind == "equity" for i in instruments)

    # ---- conditions --------------------------------------------------------
    if not s.entry.conditions:
        errors.append(Issue("NO_ENTRY", "entry.conditions", "at least one entry condition is required"))
    max_warmup = 0
    for prefix, group in (("entry", s.entry), ("exit", s.exit)):
        max_warmup = max(max_warmup, _check_group(group, prefix, errors, warnings))

    # ---- risk --------------------------------------------------------------
    r = s.risk
    for name, lo, hi in (("stop_loss_pct", 0.0, 50.0), ("target_pct", 0.0, 500.0), ("trailing_sl_pct", 0.0, 50.0)):
        v = getattr(r, name)
        if v is not None and not (lo < v <= hi):
            errors.append(Issue("RISK", f"risk.{name}", f"must be > {lo:g} and <= {hi:g} (percent)"))
    total_q = 0.0
    last_at = 0.0
    for j, pb in enumerate(r.partial_booking):
        p = f"risk.partial_booking.{j}"
        if pb.at_pct <= 0:
            errors.append(Issue("RISK", f"{p}.at_pct", "must be > 0 (percent profit)"))
        if not (0 < pb.qty_pct < 100):
            errors.append(Issue("RISK", f"{p}.qty_pct", "must be between 0 and 100 (exclusive)"))
        if pb.at_pct <= last_at:
            errors.append(Issue("RISK", f"{p}.at_pct", "partial booking levels must be strictly increasing"))
        last_at = pb.at_pct
        total_q += pb.qty_pct
        if r.target_pct is not None and pb.at_pct >= r.target_pct:
            warnings.append(Issue("RISK", f"{p}.at_pct", "is at or beyond the target, so it will never trigger before the target"))
    if total_q >= 100:
        errors.append(Issue("RISK", "risk.partial_booking", "partial bookings must leave some quantity open (total qty_pct < 100)"))

    has_exit_rules = bool(s.exit.conditions) or r.stop_loss_pct or r.target_pct or r.trailing_sl_pct
    if not has_exit_rules and not (s.session and s.session.square_off):
        errors.append(Issue("NO_EXIT", "exit", "add an exit condition, stop loss, target, trailing stop or intraday square-off"))

    # ---- sizing ------------------------------------------------------------
    z = s.sizing
    if z.value <= 0:
        errors.append(Issue("SIZING", "sizing.value", "must be > 0"))
    if z.mode == "pct_capital" and z.value > 100:
        errors.append(Issue("SIZING", "sizing.value", "pct_capital cannot exceed 100 (no leverage in v1)"))
    if z.mode == "risk_pct":
        if r.stop_loss_pct is None:
            errors.append(Issue("SIZING", "sizing.mode", "risk_pct sizing needs a stop_loss_pct"))
        if z.value > 10:
            errors.append(Issue("SIZING", "sizing.value", "risk per trade above 10% of capital is not allowed"))
    if z.mode in ("fixed_qty", "lots") and z.value != int(z.value):
        errors.append(Issue("SIZING", "sizing.value", f"{z.mode} must be a whole number"))
    if z.mode == "lots" and is_equity:
        errors.append(Issue("SEGMENT", "sizing.mode", "lots sizing applies to F&O instruments only"))
    if z.mode == "fixed_qty" and is_fno:
        for inst in instruments:
            if inst.kind == "future" and int(z.value) % inst.lot_size != 0:
                errors.append(
                    Issue("SEGMENT", "sizing.value", f"{inst.symbol} trades in lots of {inst.lot_size}; quantity must be a multiple")
                )

    # ---- session -----------------------------------------------------------
    if s.session is not None:
        ss = s.session
        st, en = parse_hhmm(ss.start), parse_hhmm(ss.end)
        sq = parse_hhmm(ss.square_off) if ss.square_off else None
        if st is None:
            errors.append(Issue("SESSION", "session.start", "use HH:MM (24h, IST)"))
        if en is None:
            errors.append(Issue("SESSION", "session.end", "use HH:MM (24h, IST)"))
        if ss.square_off and sq is None:
            errors.append(Issue("SESSION", "session.square_off", "use HH:MM (24h, IST)"))
        if st and en and st >= en:
            errors.append(Issue("SESSION", "session", "start must be before end"))
        for inst in instruments:
            o, c = EXCHANGE_HOURS[inst.exchange]
            if st and st < o:
                errors.append(Issue("SESSION", "session.start", f"{inst.exchange} opens at {o:%H:%M} IST"))
            if en and en > c:
                errors.append(Issue("SESSION", "session.end", f"{inst.exchange} closes at {c:%H:%M} IST"))
            if sq and sq > c:
                errors.append(Issue("SESSION", "session.square_off", f"{inst.exchange} closes at {c:%H:%M} IST"))
        if sq and en and sq < en:
            errors.append(Issue("SESSION", "session.square_off", "square-off must be at or after the entry window end"))
        if sq and sq > time(15, 20):
            warnings.append(
                Issue("SESSION", "session.square_off", "brokers usually auto square-off intraday (MIS) positions around 15:20-15:25 IST; verify with your broker")
            )
        if s.timeframe == "1d":
            warnings.append(Issue("SESSION", "session", "entry window is ignored on daily bars; square-off happens at the day's close"))

    # Short positions in the cash market must be intraday (no short delivery).
    if s.entry.side == "short" and is_equity and not (s.session and s.session.square_off):
        errors.append(
            Issue(
                "SEGMENT",
                "entry.side",
                "short selling equity is intraday-only in India; set session.square_off or trade futures",
            )
        )
    if len(segments) > 1:
        warnings.append(Issue("SEGMENT", "instruments", "instruments span several segments; charges are modelled per backtest run"))
    if max_warmup > 1000:
        warnings.append(Issue("CONDITION", "entry", f"indicators need {max_warmup} bars of history before the first signal"))

    valid = not errors
    return ValidationResult(valid, errors, warnings, s if valid else None, preview(s) if valid else "")


def _check_group(group: ConditionGroup, path: str, errors: list[Issue], warnings: list[Issue]) -> int:
    wu = 0
    for i, c in enumerate(group.conditions):
        p = f"{path}.conditions.{i}"
        if isinstance(c, ConditionGroup):
            if not c.conditions:
                errors.append(Issue("CONDITION", p, "empty condition group"))
            wu = max(wu, _check_group(c, p, errors, warnings))
            continue
        scales = []
        for side in ("left", "right"):
            o = getattr(c, side)
            w, scale = _check_operand(o, f"{p}.{side}", errors)
            wu = max(wu, w)
            scales.append(scale)
        if isinstance(c.left, ValueOperand) and isinstance(c.right, ValueOperand):
            errors.append(Issue("CONDITION", p, "compares two constants; it is always true or always false"))
        if c.left == c.right:
            errors.append(Issue("CONDITION", p, "compares an operand with itself"))
        if "price" in scales and "osc" in scales:
            warnings.append(Issue("CONDITION", p, "compares a price-scale value with an oscillator; check this is intended"))
    return wu


def _check_operand(o: Any, path: str, errors: list[Issue]) -> tuple[int, str]:
    if isinstance(o, ValueOperand):
        return 0, "const"
    if isinstance(o, PriceOperand):
        if o.shift < 0:
            errors.append(Issue("LOOKAHEAD", f"{path}.shift", "negative shift reads future bars"))
        elif o.shift > MAX_SHIFT:
            errors.append(Issue("BAD_PARAMS", f"{path}.shift", f"shift must be <= {MAX_SHIFT}"))
        return max(o.shift, 0) + 1, "price"
    assert isinstance(o, IndicatorOperand)
    try:
        spec = get_spec(o.ind)
    except IndicatorParamError:
        errors.append(Issue("UNKNOWN_INDICATOR", f"{path}.ind", f"unknown indicator {o.ind!r}"))
        return 0, "?"
    if not spec.causal:
        errors.append(Issue("LOOKAHEAD", f"{path}.ind", f"{o.ind} is not causal and cannot be used for signals"))
    try:
        resolve_params(o.ind, dict(o.params))
        w = warmup_bars(o.ind, dict(o.params))
    except IndicatorParamError as exc:
        errors.append(Issue("BAD_PARAMS", f"{path}.params", str(exc)))
        w = 0
    if o.output is not None and o.output not in spec.outputs:
        errors.append(Issue("BAD_PARAMS", f"{path}.output", f"{o.ind} outputs are {', '.join(spec.outputs)}"))
    if o.shift < 0:
        errors.append(Issue("LOOKAHEAD", f"{path}.shift", "negative shift reads future bars"))
    elif o.shift > MAX_SHIFT:
        errors.append(Issue("BAD_PARAMS", f"{path}.shift", f"shift must be <= {MAX_SHIFT}"))
    scale = "price" if spec.price_scale and (o.output or spec.default_output) != "direction" else "osc"
    return w + max(o.shift, 0), scale


def required_warmup(s: StrategyDSL) -> int:
    """Bars of history the strategy's operands need before they produce values."""
    scratch: list[Issue] = []
    w = 0
    for g in (s.entry, s.exit):
        w = max(w, _check_group(g, "", scratch, []))
    return w


# --------------------------------------------------------------------------
# plain-English preview
# --------------------------------------------------------------------------

_TF_WORDS = {"1m": "1-minute", "3m": "3-minute", "5m": "5-minute", "10m": "10-minute", "15m": "15-minute",
             "30m": "30-minute", "1h": "hourly", "1d": "daily"}
_OP_WORDS = {">": "is above", "<": "is below", ">=": "is at or above", "<=": "is at or below",
             "crosses_above": "crosses above", "crosses_below": "crosses below"}
_SIZING = {
    "fixed_qty": "{v:g} shares/units per trade",
    "pct_capital": "{v:g}% of current capital per trade",
    "fixed_amount": "₹{v:,.0f} per trade",
    "lots": "{v:g} lot(s) per trade",
    "risk_pct": "risk {v:g}% of capital per trade (sized from the stop loss)",
}


def _num(x: float) -> str:
    return f"{x:g}"


def describe_operand(o: Any) -> str:
    if isinstance(o, ValueOperand):
        return _num(o.value)
    ago = ""
    if getattr(o, "shift", 0) == 1:
        ago = " of the previous bar"
    elif getattr(o, "shift", 0) > 1:
        ago = f" {o.shift} bars ago"
    if isinstance(o, PriceOperand):
        return f"the {o.price} price{ago}"
    spec = get_spec(o.ind)
    params = resolve_params(o.ind, dict(o.params))
    shown = [_num(v) if isinstance(v, int | float) else str(v) for k, v in params.items() if not (k == "source" and v == "close")]
    name = o.ind.upper() if len(o.ind) <= 5 else spec.label.split(" (")[0]
    base = f"{name}({', '.join(shown)})" if shown else name
    out = o.output or spec.default_output
    if out == o.ind:
        base = f"{base} line"
    elif out != "value" and len(spec.outputs) > 1:
        base = f"{base} {out.replace('_', ' ')}"
    return base + ago


def describe_condition(c: Condition | ConditionGroup) -> str:
    if isinstance(c, ConditionGroup):
        joiner = " and " if c.logic == "AND" else " or "
        inner = joiner.join(describe_condition(x) for x in c.conditions)
        return f"({inner})" if len(c.conditions) > 1 else inner
    return f"{describe_operand(c.left)} {_OP_WORDS[c.op]} {describe_operand(c.right)}"


def _group_text(g: ConditionGroup) -> str:
    joiner = " AND " if g.logic == "AND" else " OR "
    return joiner.join(describe_condition(x) for x in g.conditions)


def preview(s: StrategyDSL) -> str:
    side = s.entry.side
    lines = [
        f"Go {side.upper()} on {', '.join(s.instruments)} using {_TF_WORDS.get(s.timeframe, s.timeframe)} bars "
        f"when {_group_text(s.entry)}."
    ]
    if s.exit.conditions:
        lines.append(f"Exit when {_group_text(s.exit)}.")
    r = s.risk
    adverse, favourable = ("below", "above") if side == "long" else ("above", "below")
    risk_bits = []
    if r.stop_loss_pct:
        risk_bits.append(f"stop loss {_num(r.stop_loss_pct)}% {adverse} entry")
    if r.target_pct:
        risk_bits.append(f"target {_num(r.target_pct)}% {favourable} entry")
    if r.trailing_sl_pct:
        risk_bits.append(f"trailing stop {_num(r.trailing_sl_pct)}% from the best price since entry")
    for pb in r.partial_booking:
        risk_bits.append(f"book {_num(pb.qty_pct)}% of the position at +{_num(pb.at_pct)}%")
    if risk_bits:
        lines.append(("Risk: " + "; ".join(risk_bits) + "."))
    lines.append(f"Position size: {_SIZING[s.sizing.mode].format(v=s.sizing.value)}.")
    if s.session:
        if s.timeframe != "1d":
            lines.append(f"New entries only between {s.session.start} and {s.session.end} IST.")
        if s.session.square_off:
            lines.append(f"Open positions are squared off at {s.session.square_off} IST (intraday).")
    lines.append("Signals are evaluated on bar close and orders fill at the next bar's open.")
    return " ".join(lines)


__all__ = ["Issue", "ValidationResult", "validate_dsl", "preview", "required_warmup", "describe_operand", "parse_hhmm", "iter_conditions"]
