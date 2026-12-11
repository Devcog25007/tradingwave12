"""GST for TradingWave subscriptions.

* Supply of online software services, SAC ``997331`` (licensing of the right to use software); the code and the
  invoice layout are pending the tax advisor review listed as the Phase 10 exit criterion.
* GST 18%: CGST 9% + SGST 9% when the place of supply is the supplier's state, else IGST 18%.
* Customers outside India: export of services under LUT, zero-rated (no GST charged), invoiced in their currency.
* Amounts are integers in minor units; each tax component is rounded half-up to the paisa.
* Invoice numbers are sequential per Indian financial year (1 April to 31 March): ``TW/2026-27/000042``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from wave_core.bars import IST

SAC_CODE = "997331"
GST_RATE = Decimal("0.18")
HALF = Decimal("0.09")

STATES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
}

_GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        v = _ALNUM.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _ALNUM[(36 - total % 36) % 36]


def valid_gstin(gstin: str) -> bool:
    g = gstin.strip().upper()
    return bool(_GSTIN_RE.match(g)) and g[:2] in STATES and gstin_check_char(g[:14]) == g[14]


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class TaxBreakdown:
    taxable_minor: int
    cgst_minor: int
    sgst_minor: int
    igst_minor: int
    regime: str  # intra_state | inter_state | export_lut
    rate_pct: str

    @property
    def tax_minor(self) -> int:
        return self.cgst_minor + self.sgst_minor + self.igst_minor

    @property
    def total_minor(self) -> int:
        return self.taxable_minor + self.tax_minor


def compute_gst(taxable_minor: int, *, supplier_state: str, place_of_supply: str | None,
                country_code: str = "IN") -> TaxBreakdown:
    if taxable_minor < 0:
        raise ValueError("taxable value cannot be negative")
    if country_code.upper() != "IN":
        return TaxBreakdown(taxable_minor, 0, 0, 0, "export_lut", "0")
    if place_of_supply is None or place_of_supply == supplier_state:
        half = _round(Decimal(taxable_minor) * HALF)
        return TaxBreakdown(taxable_minor, half, half, 0, "intra_state", "18")
    return TaxBreakdown(taxable_minor, 0, 0, _round(Decimal(taxable_minor) * GST_RATE), "inter_state", "18")


def financial_year(d: date | datetime) -> str:
    if isinstance(d, datetime):
        d = d.astimezone(IST).date()
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def invoice_number(prefix: str, fy: str, seq: int) -> str:
    return f"{prefix}/{fy}/{seq:06d}"


def credit_note_number(prefix: str, fy: str, seq: int) -> str:
    return f"{prefix}/CN/{fy}/{seq:05d}"
