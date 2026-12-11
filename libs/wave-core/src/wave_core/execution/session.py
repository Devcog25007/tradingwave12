"""Trading-session awareness for the OMS (IST).

Session windows and holidays are **data**, not code: the defaults below are the normal-market hours the rest of
the platform already uses (NSE/BSE equity and NSE F&O 09:15–15:30 IST, as in ``wave_core.synthetic``), plus an
MCX window that must be confirmed against the current MCX circular (its evening close moves with US daylight
saving). The holiday list is empty by default because the repository has no exchange holiday calendar yet; the
operator loads each exchange's published list (``TradingCalendar.with_holidays``) — until then only weekends are
treated as closed. Status: pending verification against exchange circulars (see docs/11-execution-engine.md).

Pre-open, after-market orders (AMO) and special sessions (e.g. Muhurat trading) are out of scope for Phase 7:
the OMS refuses new orders outside the normal window instead of queuing them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from ..bars import IST


@dataclass(frozen=True)
class SessionWindow:
    open: time
    close: time
    weekdays: frozenset[int] = frozenset({0, 1, 2, 3, 4})
    verified: bool = False  # True once checked against the exchange's current circular
    note: str = ""


DEFAULT_SESSIONS: dict[str, SessionWindow] = {
    "NSE": SessionWindow(time(9, 15), time(15, 30), note="NSE equity normal market"),
    "BSE": SessionWindow(time(9, 15), time(15, 30), note="BSE equity normal market"),
    "NFO": SessionWindow(time(9, 15), time(15, 30), note="NSE equity derivatives"),
    "BFO": SessionWindow(time(9, 15), time(15, 30), note="BSE equity derivatives"),
    "MCX": SessionWindow(time(9, 0), time(23, 30),
                         note="MCX commodities; evening close varies with US DST — confirm per circular"),
}


@dataclass(frozen=True)
class SessionStatus:
    exchange: str
    is_open: bool
    reason: str  # open | weekend | holiday | before_open | after_close | unknown_exchange | simulated
    now_ist: datetime
    opens_at: datetime | None
    closes_at: datetime | None

    def to_dict(self) -> dict[str, object]:
        return {"exchange": self.exchange, "is_open": self.is_open, "reason": self.reason,
                "now_ist": self.now_ist.isoformat(),
                "opens_at": self.opens_at.isoformat() if self.opens_at else None,
                "closes_at": self.closes_at.isoformat() if self.closes_at else None}


@dataclass(frozen=True)
class TradingCalendar:
    sessions: Mapping[str, SessionWindow] = field(default_factory=lambda: dict(DEFAULT_SESSIONS))
    holidays: Mapping[str, frozenset[date]] = field(default_factory=dict)
    always_open: bool = False  # sandbox "simulated session": every check passes and says so

    def with_holidays(self, exchange: str, days: Iterable[date]) -> TradingCalendar:
        h = dict(self.holidays)
        h[exchange] = frozenset(days) | h.get(exchange, frozenset())
        return replace(self, holidays=h)

    def is_trading_day(self, exchange: str, d: date) -> bool:
        w = self.sessions.get(exchange)
        if w is None:
            return False
        return d.weekday() in w.weekdays and d not in self.holidays.get(exchange, frozenset())

    def status(self, exchange: str, now: datetime) -> SessionStatus:
        local = now.astimezone(IST)
        w = self.sessions.get(exchange)
        if self.always_open:
            return SessionStatus(exchange, True, "simulated", local, None, None)
        if w is None:
            return SessionStatus(exchange, False, "unknown_exchange", local, None, None)
        d = local.date()
        o = datetime.combine(d, w.open, IST)
        c = datetime.combine(d, w.close, IST)
        if d.weekday() not in w.weekdays:
            return SessionStatus(exchange, False, "weekend", local, self.next_open(exchange, local), None)
        if d in self.holidays.get(exchange, frozenset()):
            return SessionStatus(exchange, False, "holiday", local, self.next_open(exchange, local), None)
        if local < o:
            return SessionStatus(exchange, False, "before_open", local, o, c)
        if local >= c:
            return SessionStatus(exchange, False, "after_close", local, self.next_open(exchange, local), None)
        return SessionStatus(exchange, True, "open", local, o, c)

    def is_open(self, exchange: str, now: datetime) -> bool:
        return self.status(exchange, now).is_open

    def next_open(self, exchange: str, now: datetime) -> datetime | None:
        w = self.sessions.get(exchange)
        if w is None:
            return None
        local = now.astimezone(IST)
        d = local.date()
        for i in range(0, 15):
            day = d + timedelta(days=i)
            o = datetime.combine(day, w.open, IST)
            if self.is_trading_day(exchange, day) and o > local:
                return o
        return None

    def session_close(self, exchange: str, now: datetime) -> datetime | None:
        st = self.status(exchange, now)
        return st.closes_at


SANDBOX_CALENDAR = TradingCalendar(always_open=True)
