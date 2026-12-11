"""Indicator golden tests against independent pandas references (rel 1e-9),
plus a causality (no look-ahead) property for every registered indicator."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from wave_core.bars import Bars
from wave_core.indicators import REGISTRY, IndicatorParamError, compute, list_indicators, resolve_params

RTOL = 1e-9


def frame(b: Bars) -> pd.DataFrame:
    return pd.DataFrame({"o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.volume, "day": b.day_id})


def seeded_ewm(s: pd.Series, n: int, alpha: float) -> pd.Series:
    """TA-Lib style: seed with SMA of first n valid values, then recursive EWM."""
    s = s.dropna()
    out = pd.Series(np.nan, index=range(len(s)))
    if len(s) < n:
        return out
    vals = s.to_numpy()
    seeded = pd.Series(np.concatenate([[vals[:n].mean()], vals[n:]]))
    out.iloc[n - 1 :] = seeded.ewm(alpha=alpha, adjust=False).mean().to_numpy()
    return out


def ref_ema(s: pd.Series, n: int) -> pd.Series:
    lead = int(s.isna().cumprod().sum())
    tail = seeded_ewm(s.iloc[lead:], n, 2 / (n + 1))
    return pd.Series(np.concatenate([np.full(lead, np.nan), tail.to_numpy()]))


def ref_wilder(s: pd.Series, n: int) -> pd.Series:
    lead = int(s.isna().cumprod().sum())
    tail = seeded_ewm(s.iloc[lead:], n, 1 / n)
    return pd.Series(np.concatenate([np.full(lead, np.nan), tail.to_numpy()]))


def ref_wma(s: pd.Series, n: int) -> pd.Series:
    w = np.arange(1, n + 1, dtype=float)
    return s.rolling(n).apply(lambda x: float(np.dot(x, w) / w.sum()), raw=True)


def ref_atr(df: pd.DataFrame, n: int) -> pd.Series:
    pc = df.c.shift(1)
    tr = pd.concat([df.h - df.l, (df.h - pc).abs(), (df.l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = df.h.iloc[0] - df.l.iloc[0]
    return ref_wilder(tr, n)


def close(a: np.ndarray, b: pd.Series | np.ndarray) -> None:
    b = np.asarray(b, dtype=float)
    assert a.shape == b.shape
    assert np.array_equal(np.isnan(a), np.isnan(b)), "NaN warm-up pattern differs"
    m = ~np.isnan(a)
    np.testing.assert_allclose(a[m], b[m], rtol=RTOL, atol=1e-9)


def test_registry_has_at_least_25_indicators() -> None:
    assert len(REGISTRY) >= 25
    names = {d["name"] for d in list_indicators()}
    required = {"sma", "ema", "wma", "rsi", "macd", "bollinger", "atr", "supertrend", "vwap", "stochastic", "adx", "cci",
                "roc", "mom", "obv", "donchian", "keltner", "williams_r", "mfi", "ichimoku", "psar", "hma", "dema", "tema", "pivots"}
    assert required <= names
    for d in list_indicators():
        assert d["label"] and d["outputs"]
        for p in d["params"]:
            assert {"name", "type", "default"} <= set(p)


@pytest.mark.parametrize("n", [5, 20])
def test_moving_averages(random_bars: Bars, n: int) -> None:
    df = frame(random_bars)
    close(compute("sma", random_bars, {"period": n})["value"], df.c.rolling(n).mean())
    close(compute("ema", random_bars, {"period": n})["value"], ref_ema(df.c, n))
    close(compute("wma", random_bars, {"period": n})["value"], ref_wma(df.c, n))
    e1 = ref_ema(df.c, n)
    e2 = ref_ema(e1, n)
    e3 = ref_ema(e2, n)
    close(compute("dema", random_bars, {"period": n})["value"], 2 * e1 - e2)
    close(compute("tema", random_bars, {"period": n})["value"], 3 * e1 - 3 * e2 + e3)
    raw = 2 * ref_wma(df.c, n // 2) - ref_wma(df.c, n)
    lead = int(raw.isna().cumprod().sum())
    hma_tail = ref_wma(raw.iloc[lead:].reset_index(drop=True), int(math.sqrt(n)))
    close(compute("hma", random_bars, {"period": n})["value"], np.concatenate([np.full(lead, np.nan), hma_tail]))


def test_sma_on_other_source(random_bars: Bars) -> None:
    df = frame(random_bars)
    close(compute("sma", random_bars, {"period": 10, "source": "hlc3"})["value"], ((df.h + df.l + df.c) / 3).rolling(10).mean())
    close(compute("sma", random_bars, {"period": 10, "source": "volume"})["value"], df.v.rolling(10).mean())


def test_rsi(random_bars: Bars) -> None:
    df = frame(random_bars)
    d = df.c.diff()
    ag = ref_wilder(d.clip(lower=0).iloc[1:].reset_index(drop=True), 14)
    al = ref_wilder((-d).clip(lower=0).iloc[1:].reset_index(drop=True), 14)
    rsi = 100 - 100 / (1 + ag / al)
    ref = np.concatenate([[np.nan], rsi.to_numpy()])
    close(compute("rsi", random_bars, {"period": 14})["value"], ref)


def test_macd(random_bars: Bars) -> None:
    df = frame(random_bars)
    line = ref_ema(df.c, 12) - ref_ema(df.c, 26)
    sig = ref_ema(line, 9)
    out = compute("macd", random_bars, {})
    close(out["macd"], line)
    close(out["signal"], sig)
    close(out["hist"], line - sig)


def test_bands_and_channels(random_bars: Bars) -> None:
    df = frame(random_bars)
    mid = df.c.rolling(20).mean()
    sd = df.c.rolling(20).std(ddof=0)
    bb = compute("bollinger", random_bars, {"period": 20, "std": 2})
    close(bb["upper"], mid + 2 * sd)
    close(bb["lower"], mid - 2 * sd)
    close(compute("stddev", random_bars, {"period": 20})["value"], sd)
    dc = compute("donchian", random_bars, {"period": 20})
    close(dc["upper"], df.h.rolling(20).max())
    close(dc["lower"], df.l.rolling(20).min())
    kc = compute("keltner", random_bars, {"period": 20, "atr_period": 10, "multiplier": 2})
    close(kc["upper"], ref_ema(df.c, 20) + 2 * ref_atr(df, 10))
    close(kc["lower"], ref_ema(df.c, 20) - 2 * ref_atr(df, 10))
    close(compute("highest", random_bars, {"period": 15})["value"], df.h.rolling(15).max())
    close(compute("lowest", random_bars, {"period": 15, "source": "close"})["value"], df.c.rolling(15).min())


def test_atr(random_bars: Bars) -> None:
    close(compute("atr", random_bars, {"period": 14})["value"], ref_atr(frame(random_bars), 14))


def test_oscillators(random_bars: Bars) -> None:
    df = frame(random_bars)
    hh, ll = df.h.rolling(14).max(), df.l.rolling(14).min()
    raw = 100 * (df.c - ll) / (hh - ll)
    k = raw.rolling(3).mean()
    st = compute("stochastic", random_bars, {"k": 14, "d": 3, "smooth": 3})
    close(st["k"], k)
    close(st["d"], k.rolling(3).mean())
    close(compute("williams_r", random_bars, {"period": 14})["value"], -100 * (hh - df.c) / (hh - ll))
    tp = (df.h + df.l + df.c) / 3
    md = tp.rolling(20).apply(lambda w: np.mean(np.abs(w - w.mean())), raw=True)
    close(compute("cci", random_bars, {"period": 20})["value"], (tp - tp.rolling(20).mean()) / (0.015 * md))
    close(compute("roc", random_bars, {"period": 12})["value"], 100 * (df.c / df.c.shift(12) - 1))
    close(compute("mom", random_bars, {"period": 10})["value"], df.c - df.c.shift(10))


def test_volume_indicators(random_bars: Bars) -> None:
    df = frame(random_bars)
    obv = (np.sign(df.c.diff()).fillna(0) * df.v).cumsum()
    close(compute("obv", random_bars, {})["value"], obv)
    tp = (df.h + df.l + df.c) / 3
    flow = tp * df.v
    pos = flow.where(tp.diff() > 0, 0.0).rolling(14).sum()
    neg = flow.where(tp.diff() < 0, 0.0).rolling(14).sum()
    mfi = 100 - 100 / (1 + pos / neg)
    mfi.iloc[:14] = np.nan
    close(compute("mfi", random_bars, {"period": 14})["value"], mfi)
    pv = (tp * df.v).groupby(df.day).cumsum()
    vv = df.v.groupby(df.day).cumsum()
    close(compute("vwap", random_bars, {})["value"], pv / vv)


def test_pivots_and_ichimoku(random_bars: Bars) -> None:
    df = frame(random_bars)
    daily = df.groupby("day").agg(h=("h", "max"), l=("l", "min"), c=("c", "last")).shift(1)
    pp = ((daily.h + daily.l + daily.c) / 3).reindex(df.day).to_numpy()
    r1 = (2 * ((daily.h + daily.l + daily.c) / 3) - daily.l).reindex(df.day).to_numpy()
    out = compute("pivots", random_bars, {})
    close(out["pp"], pp)
    close(out["r1"], r1)
    ich = compute("ichimoku", random_bars, {})
    t = (df.h.rolling(9).max() + df.l.rolling(9).min()) / 2
    k = (df.h.rolling(26).max() + df.l.rolling(26).min()) / 2
    close(ich["tenkan"], t)
    close(ich["kijun"], k)
    close(ich["senkou_a"], ((t + k) / 2).shift(26))
    close(ich["senkou_b"], ((df.h.rolling(52).max() + df.l.rolling(52).min()) / 2).shift(26))


def test_aroon(random_bars: Bars) -> None:
    df = frame(random_bars)
    n = 25
    up = df.h.rolling(n + 1).apply(lambda w: 100 * (n - int(np.argmax(w[::-1]))) / n, raw=True)
    dn = df.l.rolling(n + 1).apply(lambda w: 100 * (n - int(np.argmin(w[::-1]))) / n, raw=True)
    out = compute("aroon", random_bars, {"period": n})
    close(out["up"], up)
    close(out["down"], dn)


def _adx_loop(h: np.ndarray, lo: np.ndarray, c: np.ndarray, n: int) -> np.ndarray:
    """Plain-Python Wilder ADX reference (independent of the vectorised code)."""
    trs, pdms, mdms = [], [], []
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], lo[i - 1] - lo[i]
        pdms.append(up if up > dn and up > 0 else 0.0)
        mdms.append(dn if dn > up and dn > 0 else 0.0)
        trs.append(max(h[i] - lo[i], abs(h[i] - c[i - 1]), abs(lo[i] - c[i - 1])))
    out = [math.nan] * len(c)
    st = sp = sm = None
    dxs: list[float] = []
    adx = None
    for j in range(len(trs)):
        if j < n - 1:
            continue
        if j == n - 1:
            st, sp, sm = sum(trs[:n]) / n, sum(pdms[:n]) / n, sum(mdms[:n]) / n
        else:
            st = (st * (n - 1) + trs[j]) / n  # type: ignore[operator]
            sp = (sp * (n - 1) + pdms[j]) / n  # type: ignore[operator]
            sm = (sm * (n - 1) + mdms[j]) / n  # type: ignore[operator]
        pdi, mdi = 100 * sp / st, 100 * sm / st  # type: ignore[operator]
        dxs.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0)
        if len(dxs) == n:
            adx = sum(dxs) / n
        elif len(dxs) > n:
            adx = (adx * (n - 1) + dxs[-1]) / n  # type: ignore[operator]
        if adx is not None:
            out[j + 1] = adx
    return np.array(out)


def test_adx_matches_loop_reference(random_bars: Bars) -> None:
    b = random_bars
    close(compute("adx", b, {"period": 14})["adx"], _adx_loop(b.high, b.low, b.close, 14))


def test_trend_indicator_properties(random_bars: Bars) -> None:
    st = compute("supertrend", random_bars, {"period": 10, "multiplier": 3})
    m = ~np.isnan(st["value"])
    up = st["direction"][m] == 1
    c = random_bars.close[m]
    assert np.all(st["value"][m][up] <= c[up] + 1e-9) or up.sum() == 0
    assert set(np.unique(st["direction"][m])) <= {-1.0, 1.0}
    sar = compute("psar", random_bars, {})["value"]
    assert np.isnan(sar[0]) and not np.isnan(sar[2:]).any()


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_all_indicators_are_causal(random_bars: Bars, name: str) -> None:
    """Value at i computed from the full series == value computed from bars[:i+1]."""
    full = compute(name, random_bars, {})
    for k in (60, 151, 333, len(random_bars) - 1):
        part = compute(name, random_bars.head(k + 1), {})
        for out in full:
            a, b = full[out][: k + 1], part[out]
            assert np.array_equal(np.isnan(a), np.isnan(b)), f"{name}.{out} differs at prefix {k}"
            m = ~np.isnan(a)
            np.testing.assert_allclose(a[m], b[m], rtol=1e-12, atol=1e-12, err_msg=f"{name}.{out} prefix {k}")


def test_param_validation() -> None:
    assert resolve_params("ema", {"period": 9}) == {"period": 9, "source": "close"}
    with pytest.raises(IndicatorParamError, match="unknown parameter"):
        resolve_params("ema", {"length": 9})
    with pytest.raises(IndicatorParamError, match="integer"):
        resolve_params("ema", {"period": 9.5})
    with pytest.raises(IndicatorParamError, match=">="):
        resolve_params("rsi", {"period": 1})
    with pytest.raises(IndicatorParamError, match="source"):
        resolve_params("sma", {"source": "vwap"})
    with pytest.raises(IndicatorParamError, match="fast"):
        resolve_params("macd", {"fast": 30, "slow": 26})
    with pytest.raises(IndicatorParamError, match="unknown indicator"):
        resolve_params("zigzag", {})
