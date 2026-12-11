"""Broker adapter registry.

Angel One (SmartAPI) is the Phase-6 launch broker and has a real adapter
(``angelone.py``: read-only calls work, order egress is double-key gated).
The rest of the shortlist are placeholders: every method raises
``LiveTradingDisabled`` — nothing here talks to a broker, and nothing
pretends to. Implementing one means replacing these bodies and passing the
conformance suite (``tests/test_broker_conformance.py``) with a fake
transport, then against the broker's UAT.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, NoReturn

from .angelone import AngelOneAdapter
from .base import BrokerAdapter, BrokerOrder, BrokerPosition, Funds, LiveTradingDisabled, OrderRequest
from .manifests import MANIFESTS


class _DisabledAdapter(BrokerAdapter):
    code: str = ""

    def __init__(self) -> None:
        self.manifest = MANIFESTS[self.code]

    def _blocked(self) -> NoReturn:
        raise LiveTradingDisabled(
            f"{self.manifest.name}: adapter not implemented and live trading is disabled pending the regulatory gate"
        )

    def login_url(self, state: str) -> str:
        self._blocked()

    def exchange_token(self, request_token: str) -> dict[str, Any]:
        self._blocked()

    def instruments(self, exchange: str) -> list[dict[str, Any]]:
        self._blocked()

    def quote(self, symbol: str) -> dict[str, Any]:
        self._blocked()

    def place_order(self, req: OrderRequest, *, confirm_live: bool = False) -> BrokerOrder:
        self._blocked()

    def modify_order(self, broker_order_id: str, *, qty: int | None = None,
                     limit_price: Decimal | None = None, trigger_price: Decimal | None = None,
                     confirm_live: bool = False) -> BrokerOrder:
        self._blocked()

    def cancel_order(self, broker_order_id: str, *, confirm_live: bool = False) -> BrokerOrder:
        self._blocked()

    def order_book(self) -> list[BrokerOrder]:
        self._blocked()

    def trade_book(self) -> list[dict[str, Any]]:
        self._blocked()

    def positions(self) -> list[BrokerPosition]:
        self._blocked()

    def funds(self) -> Funds:
        self._blocked()

    def normalize_postback(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._blocked()


class ZerodhaAdapter(_DisabledAdapter):
    code = "zerodha"


class UpstoxAdapter(_DisabledAdapter):
    code = "upstox"


class DhanAdapter(_DisabledAdapter):
    code = "dhan"


class FyersAdapter(_DisabledAdapter):
    code = "fyers"


DISABLED_ADAPTERS: tuple[str, ...] = ("zerodha", "upstox", "dhan", "fyers")

ADAPTERS: dict[str, type[BrokerAdapter]] = {
    "zerodha": ZerodhaAdapter,
    "upstox": UpstoxAdapter,
    "angelone": AngelOneAdapter,
    "dhan": DhanAdapter,
    "fyers": FyersAdapter,
}

__all__ = ["ADAPTERS", "DISABLED_ADAPTERS", "AngelOneAdapter", "DhanAdapter", "FyersAdapter", "UpstoxAdapter",
           "ZerodhaAdapter"]
