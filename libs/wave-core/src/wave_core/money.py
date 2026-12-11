"""Decimal money and price helpers.

Rules:
- Money (cash, P&L, charges) is always ``Decimal`` and quantised to paise
  (0.01) with ROUND_HALF_UP only at the edges where a rupee amount is booked.
- Prices are rounded to the instrument tick size. Fill prices round *against*
  the trader (buy up, sell down) so the simulation never flatters results.
- Floats only appear in indicator maths (numpy) and are converted to Decimal
  via ``str(round(x, 10))`` so the conversion is deterministic.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 34  # IEEE 754 decimal128 precision; ample for INR amounts

PAISA = Decimal("0.01")
ZERO = Decimal("0")


def D(x: object) -> Decimal:
    """Deterministic conversion of int/float/str/Decimal to Decimal."""
    if isinstance(x, Decimal):
        return x
    if isinstance(x, bool):
        raise TypeError("bool is not a money value")
    if isinstance(x, int):
        return Decimal(x)
    if isinstance(x, float):
        return Decimal(repr(round(x, 10)))
    return Decimal(str(x))


def money(x: object) -> Decimal:
    """Quantise to paise, half-up (how contract notes round)."""
    return D(x).quantize(PAISA, rounding=ROUND_HALF_UP)


def round_to_tick(price: object, tick: object, direction: str = "nearest") -> Decimal:
    """Round a price to a tick multiple.

    direction: "nearest" | "up" | "down".
    """
    p, t = D(price), D(tick)
    if t <= 0:
        raise ValueError("tick must be positive")
    q = p / t
    if direction == "up":
        n = q.to_integral_value(rounding=ROUND_CEILING)
    elif direction == "down":
        n = q.to_integral_value(rounding=ROUND_FLOOR)
    else:
        n = q.to_integral_value(rounding=ROUND_HALF_UP)
    return (n * t).quantize(t)


def to_float(x: Decimal | None) -> float | None:
    return None if x is None else float(x)
