"""Static instrument master (Phase-1 seed).

This is a *seed* list so the product works end-to-end before the licensed
point-in-time instrument master (Phase 2) is loaded. Lot sizes and tick sizes
are illustrative and MUST be verified against the exchange contract master
before any real use; F&O lot sizes change periodically.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass

SUPPORTED_EXCHANGES = {"NSE", "BSE", "NFO"}
KNOWN_BUT_UNSUPPORTED = {"MCX": "MCX commodities are planned (Phase 2 market data)", "CDS": "Currency derivatives are planned"}


@dataclass(frozen=True)
class Instrument:
    symbol: str  # canonical "EXCHANGE:TICKER"
    exchange: str
    segment: str  # NSE_EQ | BSE_EQ | NSE_FO
    kind: str  # equity | future
    name: str
    lot_size: int
    tick_size: float
    base_price: float  # anchor for the synthetic generator only

    def to_public(self) -> dict[str, object]:
        d = asdict(self)
        d.pop("base_price")
        d["synthetic"] = True
        return d


_EQ = [
    ("RELIANCE", "Reliance Industries", 1300.0),
    ("TCS", "Tata Consultancy Services", 3400.0),
    ("INFY", "Infosys", 1550.0),
    ("HDFCBANK", "HDFC Bank", 1000.0),
    ("ICICIBANK", "ICICI Bank", 1350.0),
    ("SBIN", "State Bank of India", 850.0),
    ("AXISBANK", "Axis Bank", 1150.0),
    ("KOTAKBANK", "Kotak Mahindra Bank", 2100.0),
    ("ITC", "ITC", 420.0),
    ("LT", "Larsen & Toubro", 3700.0),
    ("BHARTIARTL", "Bharti Airtel", 1950.0),
    ("HINDUNILVR", "Hindustan Unilever", 2400.0),
    ("BAJFINANCE", "Bajaj Finance", 950.0),
    ("MARUTI", "Maruti Suzuki", 12500.0),
    ("SUNPHARMA", "Sun Pharmaceutical", 1700.0),
    ("WIPRO", "Wipro", 260.0),
    ("TATASTEEL", "Tata Steel", 160.0),
    ("ADANIENT", "Adani Enterprises", 2400.0),
    ("ASIANPAINT", "Asian Paints", 2400.0),
    ("TITAN", "Titan Company", 3500.0),
]

_FUT = [
    ("NIFTY-FUT", "NIFTY 50 continuous future", 65, 26000.0),
    ("BANKNIFTY-FUT", "NIFTY BANK continuous future", 30, 59000.0),
    ("RELIANCE-FUT", "Reliance continuous future", 500, 1305.0),
    ("SBIN-FUT", "SBI continuous future", 750, 855.0),
]


def _build() -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for t, n, p in _EQ:
        out[f"NSE:{t}"] = Instrument(f"NSE:{t}", "NSE", "NSE_EQ", "equity", n, 1, 0.05, p)
    for t, n, p in _EQ[:8]:
        out[f"BSE:{t}"] = Instrument(f"BSE:{t}", "BSE", "BSE_EQ", "equity", n, 1, 0.05, p)
    for t, n, lot, p in _FUT:
        out[f"NFO:{t}"] = Instrument(f"NFO:{t}", "NFO", "NSE_FO", "future", n, lot, 0.05, p)
    return out


INSTRUMENTS: dict[str, Instrument] = _build()


def normalize_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    if ":" not in s:
        s = f"NSE:{s}"
    return s


def get_instrument(symbol: str) -> Instrument | None:
    return INSTRUMENTS.get(normalize_symbol(symbol))


def search_instruments(q: str = "", limit: int = 50) -> list[Instrument]:
    ql = q.strip().upper()
    hits = [
        i
        for i in INSTRUMENTS.values()
        if not ql or ql in i.symbol or ql in i.name.upper()
    ]
    # exact ticker first, then alphabetical: deterministic ordering
    hits.sort(key=lambda i: (i.symbol.split(":")[1] != ql, i.symbol))
    return hits[:limit]


def symbol_seed(*parts: str) -> int:
    h = hashlib.sha256("|".join(parts).encode()).digest()
    return int.from_bytes(h[:8], "big")
