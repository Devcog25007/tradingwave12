"""Strategy DSL v1 — pydantic models.

The DSL is the immutable contract shared by the backtest, paper and (later)
live engines. Structural typing lives here; semantic checks (look-ahead,
unknown indicators, parameter ranges, segment rules) live in ``validator.py``
so that errors can be reported all at once with stable codes.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"

Op = Literal[">", "<", ">=", "<=", "crosses_above", "crosses_below"]
PriceField = Literal["close", "open", "high", "low"]
SizingMode = Literal["fixed_qty", "pct_capital", "fixed_amount", "lots", "risk_pct"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndicatorOperand(_Strict):
    ind: str
    params: dict[str, float | int | str] = Field(default_factory=dict)
    output: str | None = None
    # Bars back. 0 = the bar being evaluated. Negative values would read the
    # future and are rejected by the validator as LOOKAHEAD.
    shift: int = 0


class ValueOperand(_Strict):
    value: float


class PriceOperand(_Strict):
    price: PriceField
    shift: int = 0


Operand = Union[IndicatorOperand, ValueOperand, PriceOperand]


class Condition(_Strict):
    left: Operand
    op: Op
    right: Operand


class ConditionGroup(_Strict):
    logic: Literal["AND", "OR"] = "AND"
    conditions: list[Union[Condition, "ConditionGroup"]] = Field(default_factory=list)


class EntryRules(ConditionGroup):
    side: Literal["long", "short"] = "long"


class ExitRules(ConditionGroup):
    logic: Literal["AND", "OR"] = "OR"


class PartialBooking(_Strict):
    at_pct: float
    qty_pct: float


class Risk(_Strict):
    stop_loss_pct: float | None = None
    target_pct: float | None = None
    trailing_sl_pct: float | None = None
    partial_booking: list[PartialBooking] = Field(default_factory=list)


class Sizing(_Strict):
    mode: SizingMode = "pct_capital"
    value: float = 10.0


class Session(_Strict):
    start: str = "09:15"
    end: str = "15:30"
    square_off: str | None = None


class StrategyDSL(_Strict):
    schema_version: str = SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=200)
    timeframe: str = "15m"
    instruments: list[str] = Field(min_length=1)
    entry: EntryRules
    exit: ExitRules = Field(default_factory=ExitRules)
    risk: Risk = Field(default_factory=Risk)
    sizing: Sizing = Field(default_factory=Sizing)
    session: Session | None = None


ConditionGroup.model_rebuild()
EntryRules.model_rebuild()
ExitRules.model_rebuild()
StrategyDSL.model_rebuild()


def canonical_json(obj: Any) -> str:
    """Canonical JSON used for hashing (sorted keys, no whitespace)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def content_hash(dsl: StrategyDSL | dict[str, Any]) -> str:
    data = dsl.model_dump(mode="json") if isinstance(dsl, StrategyDSL) else dsl
    return hashlib.sha256(canonical_json(data).encode()).hexdigest()


def iter_conditions(group: ConditionGroup) -> list[Condition]:
    out: list[Condition] = []
    for c in group.conditions:
        if isinstance(c, Condition):
            out.append(c)
        else:
            out.extend(iter_conditions(c))
    return out
