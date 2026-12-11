"""Indicator registry: metadata + parameter validation + computation.

The registry is the single source of truth for what the DSL may reference,
what ``GET /indicators`` returns and how the engines compute values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..bars import Bars
from . import core as C

SOURCES = ("close", "open", "high", "low", "hl2", "hlc3", "ohlc4", "volume")


@dataclass(frozen=True)
class ParamSpec:
    name: str
    type: str  # "int" | "float" | "enum"
    default: Any
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "type": self.type, "default": self.default}
        if self.min is not None:
            d["min"] = self.min
        if self.max is not None:
            d["max"] = self.max
        if self.choices:
            d["choices"] = list(self.choices)
        if self.description:
            d["description"] = self.description
        return d


@dataclass(frozen=True)
class IndicatorSpec:
    name: str
    label: str
    category: str
    params: tuple[ParamSpec, ...]
    outputs: tuple[str, ...]
    fn: Callable[[Bars, dict[str, Any]], dict[str, np.ndarray]]
    warmup: Callable[[dict[str, Any]], int]
    description: str = ""
    # Causal == value at bar i uses only bars <= i. Every registered indicator
    # must be causal; the validator rejects anything else.
    causal: bool = True
    price_scale: bool = field(default=True)  # comparable with price levels

    @property
    def default_output(self) -> str:
        return self.outputs[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "category": self.category,
            "params": [p.to_dict() for p in self.params],
            "outputs": list(self.outputs),
            "description": self.description,
        }


class IndicatorParamError(ValueError):
    pass


def _src(b: Bars, source: str) -> np.ndarray:
    if source == "close":
        return b.close
    if source == "open":
        return b.open
    if source == "high":
        return b.high
    if source == "low":
        return b.low
    if source == "hl2":
        return (b.high + b.low) / 2.0
    if source == "hlc3":
        return (b.high + b.low + b.close) / 3.0
    if source == "ohlc4":
        return (b.open + b.high + b.low + b.close) / 4.0
    if source == "volume":
        return b.volume
    raise IndicatorParamError(f"unknown source {source!r}")


def _period(default: int, lo: int = 1, hi: int = 1000, name: str = "period") -> ParamSpec:
    return ParamSpec(name, "int", default, lo, hi)


_SOURCE = ParamSpec("source", "enum", "close", choices=SOURCES, description="input series")

REGISTRY: dict[str, IndicatorSpec] = {}


def _reg(spec: IndicatorSpec) -> None:
    if spec.name in REGISTRY:  # pragma: no cover
        raise RuntimeError(f"duplicate indicator {spec.name}")
    REGISTRY[spec.name] = spec


def _single(f: Callable[[Bars, dict[str, Any]], np.ndarray]) -> Callable[[Bars, dict[str, Any]], dict[str, np.ndarray]]:
    return lambda b, p: {"value": f(b, p)}


# ---- moving averages ------------------------------------------------------
for _name, _label, _fn, _wu in (
    ("sma", "Simple Moving Average", C.sma, lambda p: p["period"]),
    ("ema", "Exponential Moving Average", C.ema, lambda p: p["period"]),
    ("wma", "Weighted Moving Average", C.wma, lambda p: p["period"]),
    ("dema", "Double EMA", C.dema, lambda p: 2 * p["period"]),
    ("tema", "Triple EMA", C.tema, lambda p: 3 * p["period"]),
    ("hma", "Hull Moving Average", C.hma, lambda p: p["period"] + int(p["period"] ** 0.5)),
):
    _reg(
        IndicatorSpec(
            name=_name,
            label=_label,
            category="moving_average",
            params=(_period(20, 1, 1000), _SOURCE),
            outputs=("value",),
            fn=(lambda fn: _single(lambda b, p: fn(_src(b, p["source"]), p["period"])))(_fn),
            warmup=_wu,
        )
    )

_reg(
    IndicatorSpec(
        "vwap",
        "VWAP (session-anchored, IST day)",
        "volume",
        (),
        ("value",),
        _single(lambda b, p: C.vwap(b.high, b.low, b.close, b.volume, b.day_id)),
        lambda p: 1,
        "Resets at the start of each IST trading day.",
    )
)

# ---- oscillators ----------------------------------------------------------
_reg(
    IndicatorSpec(
        "rsi", "Relative Strength Index", "momentum", (_period(14, 2, 500), _SOURCE), ("value",),
        _single(lambda b, p: C.rsi(_src(b, p["source"]), p["period"])), lambda p: p["period"] + 1,
        "Wilder RSI, 0-100.", price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "macd", "MACD", "momentum",
        (_period(12, 1, 500, "fast"), _period(26, 2, 1000, "slow"), _period(9, 1, 500, "signal"), _SOURCE),
        ("macd", "signal", "hist"),
        lambda b, p: C.macd(_src(b, p["source"]), p["fast"], p["slow"], p["signal"]),
        lambda p: p["slow"] + p["signal"], price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "stochastic", "Stochastic Oscillator", "momentum",
        (_period(14, 1, 500, "k"), _period(3, 1, 100, "d"), _period(3, 1, 100, "smooth")),
        ("k", "d"),
        lambda b, p: C.stochastic(b.high, b.low, b.close, p["k"], p["d"], p["smooth"]),
        lambda p: p["k"] + p["d"] + p["smooth"], price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "williams_r", "Williams %R", "momentum", (_period(14, 1, 500),), ("value",),
        _single(lambda b, p: C.williams_r(b.high, b.low, b.close, p["period"])), lambda p: p["period"],
        "-100 to 0.", price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "cci", "Commodity Channel Index", "momentum", (_period(20, 2, 500),), ("value",),
        _single(lambda b, p: C.cci(b.high, b.low, b.close, p["period"])), lambda p: p["period"],
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "roc", "Rate of Change (%)", "momentum", (_period(12, 1, 1000), _SOURCE), ("value",),
        _single(lambda b, p: C.roc(_src(b, p["source"]), p["period"])), lambda p: p["period"] + 1,
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "mom", "Momentum", "momentum", (_period(10, 1, 1000), _SOURCE), ("value",),
        _single(lambda b, p: C.mom(_src(b, p["source"]), p["period"])), lambda p: p["period"] + 1,
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "mfi", "Money Flow Index", "volume", (_period(14, 2, 500),), ("value",),
        _single(lambda b, p: C.mfi(b.high, b.low, b.close, b.volume, p["period"])), lambda p: p["period"] + 1,
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "obv", "On-Balance Volume", "volume", (), ("value",),
        _single(lambda b, p: C.obv(b.close, b.volume)), lambda p: 1, price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "adx", "Average Directional Index", "trend", (_period(14, 2, 500),), ("adx", "plus_di", "minus_di"),
        lambda b, p: C.adx(b.high, b.low, b.close, p["period"]), lambda p: 2 * p["period"] + 1,
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "aroon", "Aroon", "trend", (_period(25, 2, 500),), ("up", "down"),
        lambda b, p: C.aroon(b.high, b.low, p["period"]), lambda p: p["period"] + 1, price_scale=False,
    )
)

# ---- volatility / bands / trend ------------------------------------------
_reg(
    IndicatorSpec(
        "atr", "Average True Range", "volatility", (_period(14, 1, 500),), ("value",),
        _single(lambda b, p: C.atr(b.high, b.low, b.close, p["period"])), lambda p: p["period"],
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "stddev", "Standard Deviation", "volatility", (_period(20, 2, 1000), _SOURCE), ("value",),
        _single(lambda b, p: C.stddev(_src(b, p["source"]), p["period"])), lambda p: p["period"],
        price_scale=False,
    )
)
_reg(
    IndicatorSpec(
        "bollinger", "Bollinger Bands", "volatility",
        (_period(20, 2, 1000), ParamSpec("std", "float", 2.0, 0.1, 10.0), _SOURCE),
        ("upper", "middle", "lower"),
        lambda b, p: C.bollinger(_src(b, p["source"]), p["period"], p["std"]), lambda p: p["period"],
    )
)
_reg(
    IndicatorSpec(
        "keltner", "Keltner Channels", "volatility",
        (_period(20, 1, 1000), _period(10, 1, 500, "atr_period"), ParamSpec("multiplier", "float", 2.0, 0.1, 10.0)),
        ("upper", "middle", "lower"),
        lambda b, p: C.keltner(b.high, b.low, b.close, p["period"], p["atr_period"], p["multiplier"]),
        lambda p: max(p["period"], p["atr_period"]),
    )
)
_reg(
    IndicatorSpec(
        "donchian", "Donchian Channels", "volatility", (_period(20, 1, 1000),), ("upper", "middle", "lower"),
        lambda b, p: C.donchian(b.high, b.low, p["period"]), lambda p: p["period"],
        "Includes the current bar; use shift=1 on the operand for classic breakouts.",
    )
)
_reg(
    IndicatorSpec(
        "supertrend", "Supertrend", "trend",
        (_period(10, 1, 500), ParamSpec("multiplier", "float", 3.0, 0.1, 20.0)),
        ("value", "direction"),
        lambda b, p: C.supertrend(b.high, b.low, b.close, p["period"], p["multiplier"]), lambda p: p["period"] + 1,
        "direction = 1 (uptrend) or -1 (downtrend).",
    )
)
_reg(
    IndicatorSpec(
        "psar", "Parabolic SAR", "trend",
        (ParamSpec("step", "float", 0.02, 0.001, 1.0), ParamSpec("max_step", "float", 0.2, 0.01, 1.0)),
        ("value",),
        _single(lambda b, p: C.psar(b.high, b.low, p["step"], p["max_step"])), lambda p: 2,
    )
)
_reg(
    IndicatorSpec(
        "ichimoku", "Ichimoku Cloud (causal)", "trend",
        (_period(9, 1, 500, "tenkan"), _period(26, 1, 500, "kijun"), _period(52, 1, 1000, "senkou_b"),
         _period(26, 0, 500, "displacement")),
        ("tenkan", "kijun", "senkou_a", "senkou_b"),
        lambda b, p: C.ichimoku(b.high, b.low, p["tenkan"], p["kijun"], p["senkou_b"], p["displacement"]),
        lambda p: p["senkou_b"] + p["displacement"],
        "Senkou spans are the cloud values shown at the current bar; chikou is omitted (look-ahead).",
    )
)
_reg(
    IndicatorSpec(
        "highest", "Highest value", "price", (_period(20, 1, 5000), ParamSpec("source", "enum", "high", choices=SOURCES)),
        ("value",),
        _single(lambda b, p: C.rolling_max(_src(b, p["source"]), p["period"])), lambda p: p["period"],
    )
)
_reg(
    IndicatorSpec(
        "lowest", "Lowest value", "price", (_period(20, 1, 5000), ParamSpec("source", "enum", "low", choices=SOURCES)),
        ("value",),
        _single(lambda b, p: C.rolling_min(_src(b, p["source"]), p["period"])), lambda p: p["period"],
    )
)
_reg(
    IndicatorSpec(
        "pivots", "Pivot Points (classic, previous session)", "price", (),
        ("pp", "r1", "s1", "r2", "s2", "r3", "s3"),
        lambda b, p: C.pivots(b.high, b.low, b.close, b.day_id), lambda p: 1,
        "Computed from the previous IST session's high, low and close.",
    )
)


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def get_spec(name: str) -> IndicatorSpec:
    try:
        return REGISTRY[name]
    except KeyError as exc:
        raise IndicatorParamError(f"unknown indicator {name!r}") from exc


def resolve_params(name: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and fill defaults. Raises IndicatorParamError with a clear message."""
    spec = get_spec(name)
    given = dict(params or {})
    known = {p.name for p in spec.params}
    unknown = sorted(set(given) - known)
    if unknown:
        raise IndicatorParamError(f"{name}: unknown parameter(s) {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for p in spec.params:
        v = given.get(p.name, p.default)
        if p.type == "int":
            if isinstance(v, bool) or not isinstance(v, int | float) or float(v) != int(v):
                raise IndicatorParamError(f"{name}.{p.name} must be an integer")
            v = int(v)
        elif p.type == "float":
            if isinstance(v, bool) or not isinstance(v, int | float):
                raise IndicatorParamError(f"{name}.{p.name} must be a number")
            v = float(v)
        elif p.type == "enum":
            if v not in (p.choices or ()):
                raise IndicatorParamError(f"{name}.{p.name} must be one of {', '.join(p.choices or ())}")
        if p.min is not None and v < p.min:
            raise IndicatorParamError(f"{name}.{p.name} must be >= {p.min}")
        if p.max is not None and v > p.max:
            raise IndicatorParamError(f"{name}.{p.name} must be <= {p.max}")
        out[p.name] = v
    if name == "macd" and out["fast"] >= out["slow"]:
        raise IndicatorParamError("macd.fast must be smaller than macd.slow")
    return out


def compute(name: str, bars: Bars, params: dict[str, Any] | None = None) -> dict[str, np.ndarray]:
    spec = get_spec(name)
    p = resolve_params(name, params)
    if len(bars) == 0:
        return {o: np.array([], dtype=np.float64) for o in spec.outputs}
    return spec.fn(bars, p)


def warmup_bars(name: str, params: dict[str, Any] | None = None) -> int:
    spec = get_spec(name)
    return int(spec.warmup(resolve_params(name, params)))


def list_indicators() -> list[dict[str, Any]]:
    return [REGISTRY[k].to_dict() for k in sorted(REGISTRY)]
