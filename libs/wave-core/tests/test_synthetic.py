from __future__ import annotations

from datetime import date, datetime, time

import numpy as np
import pytest

from wave_core.bars import IST
from wave_core.synthetic import SyntheticDataError, generate_bars


def test_deterministic_and_seeded_by_symbol() -> None:
    a = generate_bars("NSE:TCS", "5m", date(2025, 3, 3), date(2025, 3, 7))
    b = generate_bars("NSE:TCS", "5m", date(2025, 3, 3), date(2025, 3, 7))
    c = generate_bars("NSE:INFY", "5m", date(2025, 3, 3), date(2025, 3, 7))
    assert np.array_equal(a.close, b.close) and a.ts == b.ts
    assert not np.array_equal(a.close, c.close)
    assert a.synthetic and a.meta["source"] == "synthetic"


def test_values_do_not_depend_on_requested_range() -> None:
    wide = generate_bars("NSE:SBIN", "15m", date(2025, 2, 1), date(2025, 2, 28))
    narrow = generate_bars("NSE:SBIN", "15m", date(2025, 2, 12), date(2025, 2, 12))
    i = wide.ts.index(narrow.ts[0])
    assert np.array_equal(wide.close[i : i + len(narrow)], narrow.close)


def test_timeframes_are_consistent_aggregations() -> None:
    d = date(2025, 4, 8)
    m1 = generate_bars("NSE:ITC", "1m", d, d)
    m15 = generate_bars("NSE:ITC", "15m", d, d)
    d1 = generate_bars("NSE:ITC", "1d", d, d)
    assert len(m1) == 375 and len(m15) == 25 and len(d1) == 1
    assert m15.open[0] == m1.open[0] and m15.close[0] == m1.close[14]
    assert m15.high[0] == m1.high[:15].max() and m15.low[0] == m1.low[:15].min()
    assert d1.high[0] == m1.high.max() and d1.close[0] == m1.close[-1] and d1.volume[0] == m1.volume.sum()
    assert np.all(m1.high >= np.maximum(m1.open, m1.close)) and np.all(m1.low <= np.minimum(m1.open, m1.close))


def test_ist_session_bars_and_weekends() -> None:
    b = generate_bars("NSE:LT", "1h", date(2025, 5, 2), date(2025, 5, 5))  # Fri, Sat, Sun, Mon
    days = sorted({t.date() for t in b.ts})
    assert days == [date(2025, 5, 2), date(2025, 5, 5)]
    first = [t for t in b.ts if t.date() == days[0]]
    assert first[0].timetz() == time(9, 15, tzinfo=IST) and first[-1].time() == time(15, 15)
    assert b.close_ts[len(first) - 1].time() == time(15, 30)  # last hourly bar is 15 minutes long
    assert all(t.utcoffset().total_seconds() == 19800 for t in b.ts)  # type: ignore[union-attr]


def test_until_drops_unclosed_bars_and_limits() -> None:
    cut = datetime(2025, 5, 2, 10, 0, tzinfo=IST)
    b = generate_bars("NSE:LT", "15m", date(2025, 5, 2), date(2025, 5, 2), until=cut)
    assert [t.time() for t in b.ts] == [time(9, 15), time(9, 30), time(9, 45)]
    with pytest.raises(SyntheticDataError):
        generate_bars("NSE:LT", "1m", date(2016, 1, 1), date(2025, 1, 1))
    with pytest.raises(SyntheticDataError):
        generate_bars("NSE:LT", "1d", date(2010, 1, 1), date(2011, 1, 1))
