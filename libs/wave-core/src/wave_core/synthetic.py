"""Deterministic synthetic OHLCV generator (flagged ``synthetic``).

Purpose: let the product run end-to-end (charts, backtests, paper) before a
licensed market-data vendor is wired in Phase 2. **These are not real prices**
and every API surface that returns them marks them ``synthetic: true``.

Determinism and consistency guarantees
--------------------------------------
* The same symbol always yields the same prices, on any machine with the
  same numpy version (PCG64 seeded from SHA-256 of the symbol).
* A bar's value does not depend on the requested range: daily open/close are
  chained year by year from 2015, and each day's 1-minute path is seeded by
  ``(symbol, date)``. Every timeframe is aggregated from that 1-minute path,
  so a 15m bar, its 1m bars and the daily bar always agree.
* Sessions: NSE equity hours 09:15-15:30 IST, Monday-Friday. Exchange holidays
  are NOT modelled yet (no trading calendar until Phase 2).
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from functools import lru_cache

import numpy as np

from .bars import IST, Bars, timeframe_minutes
from .instruments import get_instrument, symbol_seed

EPOCH_YEAR = 2015
SESSION_OPEN = time(9, 15)
SESSION_MINUTES = 375  # 09:15 -> 15:30
MAX_BARS = 250_000


class SyntheticDataError(ValueError):
    pass


def trading_days(start: date, end: date) -> list[date]:
    out = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _year_days(year: int) -> list[date]:
    return trading_days(date(year, 1, 1), date(year, 12, 31))


def _profile(symbol: str) -> tuple[float, float, float, float]:
    """(base_price, daily_vol, drift, avg_daily_volume) for a symbol."""
    inst = get_instrument(symbol)
    s = symbol_seed(symbol, "profile")
    rng = np.random.default_rng(s)
    base = inst.base_price if inst else float(100 + (s % 2900))
    vol = float(rng.uniform(0.011, 0.021))
    drift = float(rng.uniform(-0.0001, 0.0004))
    adv = float(rng.uniform(5e5, 8e6))
    return base, vol, drift, adv


@lru_cache(maxsize=1024)
def _daily_open_close(symbol: str, year: int) -> tuple[tuple[date, ...], np.ndarray, np.ndarray]:
    base, vol, drift, _ = _profile(symbol)
    if year < EPOCH_YEAR:
        raise SyntheticDataError(f"synthetic data starts in {EPOCH_YEAR}")
    if year == EPOCH_YEAR:
        prev_close = base / math.exp(drift * 252 * (2026 - EPOCH_YEAR))  # so ~2026 levels are near base
    else:
        prev_close = float(_daily_open_close(symbol, year - 1)[2][-1])
    days = _year_days(year)
    rng = np.random.default_rng(symbol_seed(symbol, "daily", str(year)))
    gaps = rng.normal(0.0, vol * 0.25, len(days))
    rets = rng.normal(drift, vol, len(days))
    opens = np.empty(len(days))
    closes = np.empty(len(days))
    for i in range(len(days)):
        o = max(prev_close * math.exp(gaps[i]), 1.0)
        c = max(o * math.exp(rets[i]), 1.0)
        opens[i], closes[i] = o, c
        prev_close = c
    return tuple(days), opens, closes


def _day_open_close(symbol: str, d: date) -> tuple[float, float]:
    days, opens, closes = _daily_open_close(symbol, d.year)
    i = days.index(d)
    return float(opens[i]), float(closes[i])


def _round_tick(x: np.ndarray, tick: float, mode: str) -> np.ndarray:
    q = x / tick
    if mode == "up":
        q = np.ceil(q - 1e-9)
    elif mode == "down":
        q = np.floor(q + 1e-9)
    else:
        q = np.round(q)
    return np.round(q * tick, 4)


def minute_bars_for_day(symbol: str, d: date) -> dict[str, np.ndarray]:
    """375 one-minute bars for a trading day: Brownian bridge from open to close."""
    inst = get_instrument(symbol)
    tick = inst.tick_size if inst else 0.05
    _, vol, _, adv = _profile(symbol)
    o_day, c_day = _day_open_close(symbol, d)
    rng = np.random.default_rng(symbol_seed(symbol, "intraday", d.isoformat()))
    n = SESSION_MINUTES
    k = np.arange(n, dtype=np.float64)
    u_shape = 1.0 + 0.9 * ((k - n / 2) / (n / 2)) ** 2  # busier open/close
    sig_m = vol / math.sqrt(n)
    inc = rng.normal(0.0, sig_m, n) * u_shape / math.sqrt(float(np.mean(u_shape**2)))
    w = np.concatenate([[0.0], np.cumsum(inc)])
    frac = np.arange(n + 1) / n
    bridge = w - frac * w[-1]
    logp = math.log(o_day) + frac * (math.log(c_day) - math.log(o_day)) + bridge
    p = np.exp(logp)
    o = _round_tick(p[:-1], tick, "nearest")
    c = _round_tick(p[1:], tick, "nearest")
    wick = np.abs(rng.normal(0.0, sig_m * 0.6, (2, n)))
    h = _round_tick(np.maximum(o, c) * np.exp(wick[0]), tick, "up")
    lo = _round_tick(np.minimum(o, c) * np.exp(-wick[1]), tick, "down")
    h = np.maximum(h, np.maximum(o, c))
    lo = np.minimum(lo, np.minimum(o, c))
    vshape = u_shape / u_shape.sum()
    v = np.floor(adv * vshape * rng.lognormal(0.0, 0.35, n)).astype(np.float64)
    return {"o": o, "h": h, "l": lo, "c": c, "v": v}


def _aggregate(m: dict[str, np.ndarray], minutes: int) -> dict[str, np.ndarray]:
    idx = np.arange(0, SESSION_MINUTES, minutes)
    return {
        "o": m["o"][idx],
        "h": np.maximum.reduceat(m["h"], idx),
        "l": np.minimum.reduceat(m["l"], idx),
        "c": np.append(m["c"][idx[1:] - 1], m["c"][-1]),
        "v": np.add.reduceat(m["v"], idx),
        "offset": idx,
    }


def generate_bars(
    symbol: str,
    timeframe: str,
    start: date,
    end: date,
    until: datetime | None = None,
) -> Bars:
    """Synthetic bars for [start, end] (inclusive dates, IST).

    ``until`` (aware datetime) drops bars that would not have *closed* by then,
    so callers never receive "future" bars relative to a simulated clock.
    """
    if end < start:
        raise SyntheticDataError("end must not be before start")
    if start.year < EPOCH_YEAR:
        raise SyntheticDataError(f"synthetic data is available from {EPOCH_YEAR}-01-01")
    minutes = timeframe_minutes(timeframe)
    days = trading_days(start, end)
    per_day = 1 if timeframe == "1d" else math.ceil(SESSION_MINUTES / minutes)
    if len(days) * per_day > MAX_BARS:
        raise SyntheticDataError(
            f"range too large: {len(days) * per_day} bars (max {MAX_BARS}); narrow the dates or use a larger timeframe"
        )
    ts: list[datetime] = []
    close_ts: list[datetime] = []
    cols: dict[str, list[np.ndarray]] = {k: [] for k in ("o", "h", "l", "c", "v")}
    day_ids: list[np.ndarray] = []
    for d in days:
        m = minute_bars_for_day(symbol, d)
        open_dt = datetime.combine(d, SESSION_OPEN, tzinfo=IST)
        if timeframe == "1d":
            agg = _aggregate(m, SESSION_MINUTES)
            starts = [open_dt]
            ends = [open_dt + timedelta(minutes=SESSION_MINUTES)]
        else:
            agg = _aggregate(m, minutes)
            starts = [open_dt + timedelta(minutes=int(x)) for x in agg["offset"]]
            ends = [min(s + timedelta(minutes=minutes), open_dt + timedelta(minutes=SESSION_MINUTES)) for s in starts]
        keep = [i for i in range(len(starts)) if until is None or ends[i] <= until]
        if not keep:
            continue
        ts.extend(starts[i] for i in keep)
        close_ts.extend(ends[i] for i in keep)
        for k in cols:
            cols[k].append(agg[k][keep])
        day_ids.append(np.full(len(keep), d.toordinal(), dtype=np.int64))

    def cat(k: str) -> np.ndarray:
        return np.concatenate(cols[k]).astype(np.float64) if cols[k] else np.array([], dtype=np.float64)

    return Bars(
        ts=ts,
        close_ts=close_ts,
        open=cat("o"),
        high=cat("h"),
        low=cat("l"),
        close=cat("c"),
        volume=cat("v"),
        day_id=np.concatenate(day_ids) if day_ids else np.array([], dtype=np.int64),
        timeframe=timeframe,
        synthetic=True,
        meta={"source": "synthetic", "symbol": symbol, "generator": "wave-core/synthetic-v1"},
    )
