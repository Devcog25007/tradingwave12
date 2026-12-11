"""market-data-svc (Phase-1 slice): instruments, indicators and synthetic bars.

Every bar served here comes from the deterministic synthetic generator and is
flagged as such (``X-Data-Source: synthetic`` header, ``synthetic`` fields),
until a licensed vendor feed is wired in Phase 2.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from wave_core.bars import IST, TIMEFRAME_MINUTES
from wave_core.charges import describe_schedules
from wave_core.indicators import list_indicators
from wave_core.instruments import get_instrument, normalize_symbol, search_instruments
from wave_core.synthetic import SyntheticDataError, generate_bars

from ...core.config import get_settings

router = APIRouter(tags=["market_data"])
SYNTHETIC_HEADERS = {"X-Data-Source": "synthetic", "X-Data-Synthetic": "true"}


def now_ist() -> datetime:
    return datetime.now(IST)


@router.get("/indicators")
def indicators() -> list[dict[str, Any]]:
    return list_indicators()


@router.get("/charges/schedules", summary="Versioned Indian charge schedules (rates must be verified)")
def charge_schedules() -> list[dict[str, Any]]:
    return describe_schedules()


@router.get("/instruments")
def instruments(response: Response, q: str = Query("", max_length=40), limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    response.headers.update(SYNTHETIC_HEADERS)
    return [i.to_public() for i in search_instruments(q, limit)]


def default_range(timeframe: str, end: date) -> date:
    return end - timedelta(days=365 if timeframe == "1d" else 30 if timeframe in ("1h", "30m") else 7)


@router.get("/bars")
def bars(
    response: Response,
    symbol: str,
    timeframe: str = "1d",
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    if timeframe not in TIMEFRAME_MINUTES:
        raise HTTPException(422, f"timeframe must be one of {', '.join(TIMEFRAME_MINUTES)}")
    sym = normalize_symbol(symbol)
    if get_instrument(sym) is None:
        raise HTTPException(404, f"Unknown instrument {sym}")
    now = now_ist()
    end = min(end or now.date(), now.date())
    start = start or default_range(timeframe, end)
    try:
        b = generate_bars(sym, timeframe, start, end, until=now)
    except SyntheticDataError as exc:
        raise HTTPException(422, str(exc)) from exc
    limit = get_settings().max_api_bars
    if len(b) > limit:
        raise HTTPException(422, f"{len(b)} bars requested; the limit is {limit}. Narrow the range or use a larger timeframe.")
    response.headers.update(SYNTHETIC_HEADERS)
    return [r | {"synthetic": True} for r in b.to_records()]
