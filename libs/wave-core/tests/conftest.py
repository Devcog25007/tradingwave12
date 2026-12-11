from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from wave_core.bars import IST, Bars
from wave_core.synthetic import generate_bars

from helpers import base_dsl


@pytest.fixture(scope="session")
def bars_15m() -> Bars:
    return generate_bars("NSE:RELIANCE", "15m", date(2025, 1, 1), date(2025, 3, 31))


@pytest.fixture(scope="session")
def random_bars() -> Bars:
    """Random-walk OHLCV over ~8 intraday sessions (for indicator goldens)."""
    rng = np.random.default_rng(7)
    n = 600
    c = 1000 * np.exp(np.cumsum(rng.normal(0, 0.004, n)))
    o = np.concatenate([[1000.0], c[:-1]]) * np.exp(rng.normal(0, 0.001, n))
    h = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, 0.002, n)))
    lo = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, 0.002, n)))
    v = rng.integers(1_000, 50_000, n).astype(float)
    recs = []
    t0 = datetime(2025, 1, 6, 9, 15, tzinfo=IST)
    day, k = 0, 0
    for i in range(n):
        if k == 75:  # 75 five-minute bars per session
            day += 1
            k = 0
        ts = t0 + timedelta(days=day) + timedelta(minutes=5 * k)
        k += 1
        recs.append({"ts": ts, "o": o[i], "h": h[i], "l": lo[i], "c": c[i], "v": v[i]})
    return Bars.from_records(recs, "5m")


@pytest.fixture
def ema_dsl() -> dict[str, Any]:
    return base_dsl()


@pytest.fixture(scope="session")
def today() -> date:
    return date(2025, 6, 2)
