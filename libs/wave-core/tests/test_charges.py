"""Charge models vs hand calculations (see charges.py for rate sources)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from wave_core.charges import ChargeModel, describe_schedules, schedule_for

D = Decimal


def test_equity_intraday_buy_and_sell() -> None:
    m = ChargeModel("india_equity_intraday")
    buy = m.compute("buy", 100, D("1000"), "NSE", date(2025, 6, 2))
    # turnover 1,00,000: brokerage min(20, 30)=20; exch 3.07; sebi 0.10; stamp 0.003%=3.00; gst 18% of 23.17=4.17
    assert (buy.brokerage, buy.stt, buy.exchange_txn, buy.sebi_fee, buy.stamp_duty, buy.gst) == (
        D("20.00"), D("0.00"), D("3.07"), D("0.10"), D("3.00"), D("4.17"))
    assert buy.total == D("30.34")
    sell = m.compute("sell", 100, D("1000"), "NSE", date(2025, 6, 2))
    assert sell.stt == D("25.00") and sell.stamp_duty == D("0.00") and sell.total == D("52.34")
    small = m.compute("buy", 10, D("500"), "NSE", date(2025, 6, 2))
    assert small.brokerage == D("1.50")  # 0.03% of 5,000 is below the Rs 20 cap


def test_equity_delivery() -> None:
    m = ChargeModel("india_equity_delivery")
    buy = m.compute("buy", 10, D("2000"), "NSE", date(2025, 6, 2))
    # 20,000: brokerage 0; STT 0.1% = 20; exch 0.614; sebi 0.02; stamp 0.015% = 3; gst 18% of 0.634 = 0.11
    assert buy.stt == D("20.00") and buy.stamp_duty == D("3.00") and buy.total == D("23.74")
    sell = m.compute("sell", 10, D("2000"), "NSE", date(2025, 6, 2))
    assert sell.dp_charges == D("13.50") and sell.stt == D("20.00")
    big = m.compute("buy", 20000, D("1000"), "NSE", date(2025, 6, 2))  # 2 crore turnover
    assert big.stamp_duty == D("1500.00")  # capped


def test_futures_stt_changes_on_1_april_2026() -> None:
    m = ChargeModel("india_fno_futures")
    new = m.compute("sell", 65, D("26000"), "NFO", date(2026, 6, 1))
    # 16,90,000: STT 0.05% = 845; exch 0.00183% = 30.93; sebi 1.69; gst 18% of 52.617 = 9.47
    assert new.version == "IN-2026.04"
    assert (new.stt, new.exchange_txn, new.sebi_fee, new.gst, new.total) == (D("845.00"), D("30.93"), D("1.69"), D("9.47"), D("907.09"))
    old = m.compute("sell", 65, D("26000"), "NFO", date(2025, 6, 2))
    assert old.version == "IN-2024.10" and old.stt == D("338.00") and old.total == D("400.09")
    assert m.compute("buy", 65, D("26000"), "NFO", date(2026, 6, 1)).stamp_duty == D("33.80")


def test_schedule_selection_and_metadata() -> None:
    assert schedule_for(date(2026, 3, 31))[0].version == "IN-2024.10"
    assert schedule_for(date(2026, 4, 1))[0].version == "IN-2026.04"
    sch, fallback = schedule_for(date(2020, 1, 1))
    assert fallback and sch.version == "IN-2024.10"
    meta = describe_schedules()
    assert all(s["verified"] is False and s["sources"] for s in meta)


def test_unknown_model_or_exchange() -> None:
    with pytest.raises(ValueError):
        ChargeModel("india_options")
    with pytest.raises(ValueError):
        ChargeModel("india_fno_futures").compute("buy", 1, D("1"), "BSE", date(2025, 1, 1))
