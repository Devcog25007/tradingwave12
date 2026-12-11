"""Test helpers shared by the wave-core suite."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from wave_core.bars import IST, Bars


def make_bars(rows: list[tuple[float, float, float, float]], timeframe: str = "15m", start: datetime | None = None) -> Bars:
    """Hand-built bars (o, h, l, c) on one or more sessions, 15m apart."""
    start = start or datetime(2025, 6, 2, 9, 15, tzinfo=IST)
    recs: list[dict[str, Any]] = []
    t = start
    for o, h, lo, c in rows:
        recs.append({"ts": t, "o": o, "h": h, "l": lo, "c": c, "v": 1000})
        t += timedelta(minutes=15)
        if t.hour == 15 and t.minute >= 30:
            nxt = t + timedelta(days=1)
            t = nxt.replace(hour=9, minute=15)
    return Bars.from_records(recs, timeframe)


def base_dsl(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "schema_version": "1.0",
        "name": "EMA crossover",
        "timeframe": "15m",
        "instruments": ["NSE:RELIANCE"],
        "entry": {
            "side": "long",
            "logic": "AND",
            "conditions": [
                {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_above", "right": {"ind": "ema", "params": {"period": 21}}}
            ],
        },
        "exit": {
            "logic": "OR",
            "conditions": [
                {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_below", "right": {"ind": "ema", "params": {"period": 21}}}
            ],
        },
        "risk": {"stop_loss_pct": 1.0, "target_pct": 2.0, "trailing_sl_pct": None, "partial_booking": [{"at_pct": 1.0, "qty_pct": 50}]},
        "sizing": {"mode": "pct_capital", "value": 10},
        "session": {"start": "09:20", "end": "15:10", "square_off": "15:15"},
    }
    d.update(over)
    return d
