"""Indicator implementations (pure numpy, causal).

Conventions
-----------
* Every function takes float64 arrays and returns arrays of the same length.
* Warm-up positions are ``NaN``. A comparison against NaN is always False in
  the engine, so a strategy simply cannot fire before its indicators exist.
* **Causality**: the value at index ``i`` depends only on inputs ``[0..i]``.
  This is enforced for every registered indicator by a prefix test
  (``tests/test_indicators.py::test_all_indicators_are_causal``).
* Moving-average seeding follows TA-Lib: EMA/Wilder averages are seeded with
  the simple mean of the first ``n`` valid values.
* Standard deviations are population (ddof=0), as in most charting packages.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

F = NDArray[np.float64]

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _nan(n: int) -> F:
    return np.full(n, np.nan, dtype=np.float64)


def _first_valid(x: F) -> int:
    idx = np.flatnonzero(~np.isnan(x))
    return int(idx[0]) if idx.size else len(x)


def _windows(x: F, n: int) -> NDArray[np.float64]:
    return np.lib.stride_tricks.sliding_window_view(x, n)


def rolling_mean(x: F, n: int) -> F:
    out = _nan(len(x))
    if n <= 0 or len(x) < n:
        return out
    out[n - 1 :] = _windows(x, n).mean(axis=1)
    return out


def rolling_max(x: F, n: int) -> F:
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1 :] = _windows(x, n).max(axis=1)
    return out


def rolling_min(x: F, n: int) -> F:
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1 :] = _windows(x, n).min(axis=1)
    return out


def rolling_std(x: F, n: int) -> F:
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1 :] = _windows(x, n).std(axis=1, ddof=0)
    return out


def rolling_sum(x: F, n: int) -> F:
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1 :] = _windows(x, n).sum(axis=1)
    return out


def _on_valid(fn, x: F, *args) -> F:  # type: ignore[no-untyped-def]
    """Apply ``fn`` to the contiguous valid tail of ``x`` (after leading NaNs)."""
    f = _first_valid(x)
    out = _nan(len(x))
    if f < len(x):
        out[f:] = fn(x[f:], *args)
    return out


def shift(x: F, k: int) -> F:
    """Shift forward by k bars (value at i is x[i-k]); k >= 0 only (causal)."""
    if k < 0:
        raise ValueError("negative shift would look ahead")
    if k == 0:
        return x
    out = _nan(len(x))
    out[k:] = x[:-k]
    return out


def _ema_core(x: F, n: int, alpha: float) -> F:
    out = _nan(len(x))
    if len(x) < n:
        return out
    prev = float(np.mean(x[:n]))
    out[n - 1] = prev
    for i in range(n, len(x)):
        prev = alpha * x[i] + (1.0 - alpha) * prev
        out[i] = prev
    return out


# --------------------------------------------------------------------------
# moving averages
# --------------------------------------------------------------------------


def sma(x: F, period: int) -> F:
    return _on_valid(rolling_mean, x, period)


def ema(x: F, period: int) -> F:
    return _on_valid(_ema_core, x, period, 2.0 / (period + 1.0))


def wilder(x: F, period: int) -> F:
    """Wilder's smoothing (RMA): EMA with alpha = 1/period, SMA-seeded."""
    return _on_valid(_ema_core, x, period, 1.0 / period)


def _wma_core(x: F, n: int) -> F:
    out = _nan(len(x))
    if len(x) < n:
        return out
    w = np.arange(1, n + 1, dtype=np.float64)
    out[n - 1 :] = _windows(x, n) @ w / w.sum()
    return out


def wma(x: F, period: int) -> F:
    return _on_valid(_wma_core, x, period)


def dema(x: F, period: int) -> F:
    e1 = ema(x, period)
    return 2.0 * e1 - ema(e1, period)


def tema(x: F, period: int) -> F:
    e1 = ema(x, period)
    e2 = ema(e1, period)
    e3 = ema(e2, period)
    return 3.0 * e1 - 3.0 * e2 + e3


def hma(x: F, period: int) -> F:
    half = max(1, period // 2)
    root = max(1, int(math.sqrt(period)))
    raw = 2.0 * wma(x, half) - wma(x, period)
    return wma(raw, root)


# --------------------------------------------------------------------------
# momentum / oscillators
# --------------------------------------------------------------------------


def rsi(x: F, period: int) -> F:
    n = len(x)
    out = _nan(n)
    if n <= period:
        return out
    d = np.diff(x)
    gain = np.where(d > 0, d, 0.0)
    loss = np.where(d < 0, -d, 0.0)
    ag = wilder(gain, period)
    al = wilder(loss, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(al == 0.0, 100.0, 100.0 - 100.0 / (1.0 + ag / al))
    r = np.where(np.isnan(ag) | np.isnan(al), np.nan, r)
    out[1:] = r
    return out


def macd(x: F, fast: int, slow: int, signal: int) -> dict[str, F]:
    line = ema(x, fast) - ema(x, slow)
    sig = ema(line, signal)
    return {"macd": line, "signal": sig, "hist": line - sig}


def roc(x: F, period: int) -> F:
    prev = shift(x, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        return 100.0 * (x / prev - 1.0)


def mom(x: F, period: int) -> F:
    return x - shift(x, period)


def stochastic(h: F, low: F, c: F, k: int, d: int, smooth: int) -> dict[str, F]:
    hh = rolling_max(h, k)
    ll = rolling_min(low, k)
    rng = hh - ll
    with np.errstate(divide="ignore", invalid="ignore"):
        raw = np.where(rng == 0.0, 50.0, 100.0 * (c - ll) / rng)
    raw = np.where(np.isnan(rng), np.nan, raw)
    kk = sma(raw, smooth)
    dd = sma(kk, d)
    return {"k": kk, "d": dd}


def williams_r(h: F, low: F, c: F, period: int) -> F:
    hh = rolling_max(h, period)
    ll = rolling_min(low, period)
    rng = hh - ll
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(rng == 0.0, -50.0, -100.0 * (hh - c) / rng)
    return np.where(np.isnan(rng), np.nan, out)


def cci(h: F, low: F, c: F, period: int) -> F:
    tp = (h + low + c) / 3.0
    out = _nan(len(tp))
    if len(tp) < period:
        return out
    w = _windows(tp, period)
    m = w.mean(axis=1)
    md = np.abs(w - m[:, None]).mean(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        val = np.where(md == 0.0, 0.0, (tp[period - 1 :] - m) / (0.015 * md))
    out[period - 1 :] = val
    return out


def mfi(h: F, low: F, c: F, v: F, period: int) -> F:
    tp = (h + low + c) / 3.0
    flow = tp * v
    dtp = np.diff(tp, prepend=np.nan)
    pos = np.where(dtp > 0, flow, 0.0)
    neg = np.where(dtp < 0, flow, 0.0)
    pos[0] = np.nan
    neg[0] = np.nan
    ps = _on_valid(rolling_sum, pos, period)
    ns = _on_valid(rolling_sum, neg, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(ns == 0.0, 100.0, 100.0 - 100.0 / (1.0 + ps / ns))
    return np.where(np.isnan(ps) | np.isnan(ns), np.nan, out)


def obv(c: F, v: F) -> F:
    sign = np.sign(np.diff(c, prepend=c[0] if len(c) else 0.0))
    return np.cumsum(sign * v)


# --------------------------------------------------------------------------
# volatility / bands / trend
# --------------------------------------------------------------------------


def true_range(h: F, low: F, c: F) -> F:
    pc = shift(c, 1)
    tr = np.maximum(h - low, np.maximum(np.abs(h - pc), np.abs(low - pc)))
    if len(tr):
        tr[0] = h[0] - low[0]
    return tr


def atr(h: F, low: F, c: F, period: int) -> F:
    return wilder(true_range(h, low, c), period)


def bollinger(x: F, period: int, std: float) -> dict[str, F]:
    mid = sma(x, period)
    sd = _on_valid(rolling_std, x, period)
    return {"upper": mid + std * sd, "middle": mid, "lower": mid - std * sd}


def stddev(x: F, period: int) -> F:
    return _on_valid(rolling_std, x, period)


def donchian(h: F, low: F, period: int) -> dict[str, F]:
    up = rolling_max(h, period)
    lo = rolling_min(low, period)
    return {"upper": up, "middle": (up + lo) / 2.0, "lower": lo}


def keltner(h: F, low: F, c: F, period: int, atr_period: int, multiplier: float) -> dict[str, F]:
    mid = ema(c, period)
    a = atr(h, low, c, atr_period)
    return {"upper": mid + multiplier * a, "middle": mid, "lower": mid - multiplier * a}


def supertrend(h: F, low: F, c: F, period: int, multiplier: float) -> dict[str, F]:
    n = len(c)
    a = atr(h, low, c, period)
    hl2 = (h + low) / 2.0
    ub = hl2 + multiplier * a
    lb = hl2 - multiplier * a
    st = _nan(n)
    direction = _nan(n)
    fub = _nan(n)
    flb = _nan(n)
    start = _first_valid(a)
    for i in range(start, n):
        if i == start:
            fub[i], flb[i] = ub[i], lb[i]
            direction[i] = 1.0 if c[i] > hl2[i] else -1.0
        else:
            fub[i] = ub[i] if (ub[i] < fub[i - 1] or c[i - 1] > fub[i - 1]) else fub[i - 1]
            flb[i] = lb[i] if (lb[i] > flb[i - 1] or c[i - 1] < flb[i - 1]) else flb[i - 1]
            if direction[i - 1] == -1.0 and c[i] > fub[i - 1]:
                direction[i] = 1.0
            elif direction[i - 1] == 1.0 and c[i] < flb[i - 1]:
                direction[i] = -1.0
            else:
                direction[i] = direction[i - 1]
        st[i] = flb[i] if direction[i] == 1.0 else fub[i]
    return {"value": st, "direction": direction}


def adx(h: F, low: F, c: F, period: int) -> dict[str, F]:
    n = len(c)
    up = np.diff(h, prepend=np.nan)
    dn = -np.diff(low, prepend=np.nan)
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = true_range(h, low, c)
    pdm[0] = mdm[0] = tr[0] = np.nan  # first bar has no previous bar
    s_tr, s_p, s_m = wilder(tr, period), wilder(pdm, period), wilder(mdm, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = np.where(s_tr == 0, 0.0, 100.0 * s_p / s_tr)
        mdi = np.where(s_tr == 0, 0.0, 100.0 * s_m / s_tr)
        tot = pdi + mdi
        dx = np.where(tot == 0, 0.0, 100.0 * np.abs(pdi - mdi) / tot)
    nanmask = np.isnan(s_tr)
    pdi[nanmask] = np.nan
    mdi[nanmask] = np.nan
    dx[nanmask] = np.nan
    out = wilder(dx, period) if n else dx
    return {"adx": out, "plus_di": pdi, "minus_di": mdi}


def aroon(h: F, low: F, period: int) -> dict[str, F]:
    n = len(h)
    up, down = _nan(n), _nan(n)
    if n > period:
        wh = _windows(h, period + 1)
        wl = _windows(low, period + 1)
        # bars since the highest high / lowest low within the last period+1 bars
        # (ties -> most recent, as in TradingView)
        since_h = np.argmax(wh[:, ::-1], axis=1)
        since_l = np.argmin(wl[:, ::-1], axis=1)
        up[period:] = 100.0 * (period - since_h) / period
        down[period:] = 100.0 * (period - since_l) / period
    return {"up": up, "down": down}


def psar(h: F, low: F, step: float, max_step: float) -> F:
    n = len(h)
    out = _nan(n)
    if n < 2:
        return out
    long = h[1] >= h[0]  # initial trend from the first two bars
    af = step
    ep = h[1] if long else low[1]
    sar = low[0] if long else h[0]
    out[1] = sar
    for i in range(2, n):
        sar = sar + af * (ep - sar)
        if long:
            sar = min(sar, low[i - 1], low[i - 2])
            if low[i] < sar:
                long, sar, ep, af = False, ep, low[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, max_step)
        else:
            sar = max(sar, h[i - 1], h[i - 2])
            if h[i] > sar:
                long, sar, ep, af = True, ep, h[i], step
            elif low[i] < ep:
                ep, af = low[i], min(af + step, max_step)
        out[i] = sar
    return out


def ichimoku(h: F, low: F, tenkan: int, kijun: int, senkou_b: int, displacement: int) -> dict[str, F]:
    """Ichimoku, causal form.

    ``senkou_a`` / ``senkou_b`` are the cloud values *displayed at the current
    bar* (i.e. computed ``displacement`` bars ago). The chikou span is omitted
    on purpose: it plots today's close in the past and is look-ahead when used
    as a signal.
    """
    t = (rolling_max(h, tenkan) + rolling_min(low, tenkan)) / 2.0
    k = (rolling_max(h, kijun) + rolling_min(low, kijun)) / 2.0
    sa = shift((t + k) / 2.0, displacement)
    sb = shift((rolling_max(h, senkou_b) + rolling_min(low, senkou_b)) / 2.0, displacement)
    return {"tenkan": t, "kijun": k, "senkou_a": sa, "senkou_b": sb}


# --------------------------------------------------------------------------
# session-aware
# --------------------------------------------------------------------------


def vwap(h: F, low: F, c: F, v: F, day_id: NDArray[np.int64]) -> F:
    """Session-anchored VWAP on typical price, resetting each IST trading day."""
    tp = (h + low + c) / 3.0
    out = _nan(len(c))
    if not len(c):
        return out
    starts = np.flatnonzero(np.diff(day_id, prepend=day_id[0] - 1) != 0)
    ends = np.append(starts[1:], len(c))
    for s, e in zip(starts, ends, strict=True):
        cv = np.cumsum(v[s:e])
        cpv = np.cumsum(tp[s:e] * v[s:e])
        with np.errstate(divide="ignore", invalid="ignore"):
            seg = np.where(cv == 0, tp[s:e], cpv / cv)
        out[s:e] = seg
    return out


def pivots(h: F, low: F, c: F, day_id: NDArray[np.int64]) -> dict[str, F]:
    """Classic floor pivots from the *previous* session's high/low/close."""
    n = len(c)
    keys = ("pp", "r1", "s1", "r2", "s2", "r3", "s3")
    out = {k: _nan(n) for k in keys}
    if not n:
        return out
    starts = np.flatnonzero(np.diff(day_id, prepend=day_id[0] - 1) != 0)
    ends = np.append(starts[1:], n)
    for j in range(1, len(starts)):
        ps, pe = starts[j - 1], ends[j - 1]
        ph, pl, pc = h[ps:pe].max(), low[ps:pe].min(), c[pe - 1]
        pp = (ph + pl + pc) / 3.0
        vals = {
            "pp": pp,
            "r1": 2 * pp - pl,
            "s1": 2 * pp - ph,
            "r2": pp + (ph - pl),
            "s2": pp - (ph - pl),
            "r3": ph + 2 * (pp - pl),
            "s3": pl - 2 * (ph - pp),
        }
        for k in keys:
            out[k][starts[j] : ends[j]] = vals[k]
    return out
