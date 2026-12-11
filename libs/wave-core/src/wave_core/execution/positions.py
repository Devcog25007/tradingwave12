"""Position book built from executions (average-cost method, Decimal arithmetic).

Used by the OMS for risk snapshots and by the API for the positions view. Realised P&L is booked when a fill
reduces or flips a position; a flip opens the remainder at the fill price.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from ..bars import IST

ZERO = Decimal("0")


@dataclass
class Position:
    symbol: str
    net_qty: int = 0
    avg_price: Decimal = ZERO
    realized_pnl: Decimal = ZERO
    realized_today: Decimal = ZERO
    buy_qty: int = 0
    sell_qty: int = 0

    def apply(self, side: str, qty: int, price: Decimal, today: bool = False) -> Decimal:
        signed = qty if side.upper() == "BUY" else -qty
        if signed > 0:
            self.buy_qty += qty
        else:
            self.sell_qty += qty
        realized = ZERO
        net = self.net_qty
        if net == 0 or (net > 0) == (signed > 0):
            new = net + signed
            self.avg_price = (self.avg_price * abs(net) + price * abs(signed)) / abs(new)
            self.net_qty = new
        else:
            closing = min(abs(net), abs(signed))
            direction = 1 if net > 0 else -1
            realized = (price - self.avg_price) * closing * direction
            new = net + signed
            if new == 0:
                self.avg_price = ZERO
            elif (new > 0) != (net > 0):
                self.avg_price = price  # flipped: remainder opens at the fill price
            self.net_qty = new
        self.realized_pnl += realized
        if today:
            self.realized_today += realized
        return realized

    def unrealized(self, ltp: Decimal | None) -> Decimal:
        if ltp is None or self.net_qty == 0:
            return ZERO
        return (ltp - self.avg_price) * self.net_qty

    def exposure(self, ltp: Decimal | None) -> Decimal:
        px = ltp if ltp is not None else self.avg_price
        return abs(self.net_qty) * px


@dataclass(frozen=True)
class Fill:
    symbol: str
    side: str
    qty: int
    price: Decimal
    ts: datetime
    strategy_id: str | None = None
    deployment_id: str | None = None


def build_book(fills: Iterable[Fill], *, today: date | None = None,
               key: str = "symbol") -> dict[str, Position]:
    """Replay fills in time order. ``key`` = "symbol" (account level) or "strategy" (per strategy id)."""
    book: dict[str, Position] = {}
    for f in sorted(fills, key=lambda x: x.ts):
        k = f.symbol if key == "symbol" else f"{f.strategy_id or '-'}|{f.symbol}"
        p = book.setdefault(k, Position(f.symbol))
        p.apply(f.side, f.qty, f.price, today=today is not None and f.ts.astimezone(IST).date() == today)
    return book
