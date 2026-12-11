"""Angel One SmartAPI adapter: wire format, auth/session, error mapping, safety. No network."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from wave_core.brokers.angelone import (
    ANGELONE_MANIFEST,
    IST,
    ROUTES,
    AngelOneAdapter,
    AngelOneSession,
    InstrumentMaster,
    canonical_symbol,
    next_ist_midnight,
)
from wave_core.brokers.base import (
    AuthenticationError,
    BrokerUnavailable,
    InstrumentNotFound,
    OrderRejected,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Product,
    RateLimited,
    SessionExpired,
)
from wave_core.brokers.testing import DEFAULT_TOTP_SECRET, FakeSmartAPI
from wave_core.brokers.totp import is_valid_secret, totp_at
from wave_core.brokers.transport import HttpResponse

T0 = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)  # 09:30 IST


class Clock:
    def __init__(self, t: datetime = T0) -> None:
        self.t = t
        self.mono = 0.0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.mono += s


def setup(live: bool = False, login: bool = True) -> tuple[FakeSmartAPI, AngelOneAdapter, Clock]:
    clk = Clock()
    fake = FakeSmartAPI(now=clk.now)
    fake.add_instrument("NSE:SBIN", "3045", Decimal("800"))
    a = AngelOneAdapter(fake.api_key, fake.client_code, transport=fake.transport, live_trading_enabled=live,
                        instrument_master=InstrumentMaster(), now=clk.now, monotonic=lambda: clk.mono,
                        sleep=clk.sleep, client_public_ip="203.0.113.7", client_local_ip="10.0.0.5",
                        mac_address="02:00:00:00:00:01")
    if login:
        a.login(fake.pin, totp=totp_at(DEFAULT_TOTP_SECRET, clk.now().timestamp()))
    return fake, a, clk


def test_rfc6238_vectors_and_secret_validation() -> None:
    sec = base64.b32encode(b"12345678901234567890").decode()
    assert totp_at(sec, 59, digits=8) == "94287082"
    assert totp_at(sec, 1111111109, digits=8) == "07081804"
    assert is_valid_secret(DEFAULT_TOTP_SECRET) and not is_valid_secret("not base32 !!")


def test_login_sends_documented_headers_and_body() -> None:
    fake, a, _ = setup()
    login = fake.transport.calls[0]
    assert login.method == "POST" and login.url == "https://apiconnect.angelone.in" + ROUTES["login"]
    assert login.body["clientcode"] == "A123456" and login.body["password"] == "7391" and len(login.body["totp"]) == 6
    hd = login.headers
    assert hd["X-PrivateKey"] == fake.api_key and hd["X-UserType"] == "USER" and hd["X-SourceID"] == "WEB"
    assert hd["X-ClientPublicIP"] == "203.0.113.7" and hd["X-ClientLocalIP"] == "10.0.0.5"
    assert hd["X-MACAddress"] == "02:00:00:00:00:01" and hd["Accept"] == "application/json"
    assert "Authorization" not in hd
    a.profile()
    assert fake.transport.calls[-1].headers["Authorization"] == f"Bearer {fake.jwt}"
    assert fake.transport.calls[-1].method == "GET"


def test_session_valid_until_ist_midnight() -> None:
    _, a, _ = setup()
    assert a.session is not None
    assert a.session.expires_at == datetime(2026, 12, 11, 0, 0, tzinfo=IST)
    # 23:59 IST is still today
    assert next_ist_midnight(datetime(2026, 12, 10, 18, 29, tzinfo=UTC)) == datetime(2026, 12, 11, tzinfo=IST)
    # 00:01 IST is already tomorrow
    assert next_ist_midnight(datetime(2026, 12, 10, 18, 31, tzinfo=UTC)) == datetime(2026, 12, 12, tzinfo=IST)
    assert a.session_summary() == {"client_code": "A123456", "active": True, "expires_at": "2026-12-11T00:00:00+05:30"}


def test_expired_session_fails_without_network() -> None:
    fake, a, clk = setup()
    n = len(fake.transport.calls)
    clk.t = T0 + timedelta(days=1)
    for call in (a.funds, a.positions, a.order_book, a.profile, lambda: a.quote("NSE:SBIN")):
        with pytest.raises(SessionExpired, match="re-authenticate"):
            call()
    assert len(fake.transport.calls) == n


def test_login_failures_map_to_authentication_error() -> None:
    fake, a, _ = setup(login=False)
    with pytest.raises(AuthenticationError):
        a.login("9999", totp="123456")
    with pytest.raises(AuthenticationError, match="Invalid totp"):
        a.login(fake.pin, totp="000000")
    n = len(fake.transport.calls)
    with pytest.raises(AuthenticationError, match="6 digits"):
        a.login(fake.pin, totp="12ab")
    with pytest.raises(AuthenticationError, match="base32"):
        a.login(fake.pin, totp_secret="!!!")
    with pytest.raises(AuthenticationError, match="TOTP"):
        a.login(fake.pin)
    assert len(fake.transport.calls) == n  # local validation, no request sent
    assert a.session is None


def test_token_errors_expire_the_session_and_notify() -> None:
    fake, a, _ = setup()
    seen: list[Any] = []
    a.on_session_change = seen.append
    fake.expire_session()  # broker-side invalidation -> AG8001 envelope
    with pytest.raises(SessionExpired, match="AG8001"):
        a.funds()
    assert a.session is None and seen == [None]


@pytest.mark.parametrize("resp,exc", [
    (HttpResponse(403, "Access denied because of exceeding access rate"), RateLimited),
    (HttpResponse(429, {"message": "slow down"}), RateLimited),
    (HttpResponse(502, "<html>bad gateway</html>"), BrokerUnavailable),
    (HttpResponse(200, "<html>maintenance</html>"), BrokerUnavailable),
    (HttpResponse(200, {"status": False, "errorcode": "AB2001", "message": "Internal Error"}), BrokerUnavailable),
    (HttpResponse(200, {"status": False, "errorcode": "AG8002", "message": "Token Expired"}), SessionExpired),
    (HttpResponse(403, {"error_type": "TokenException", "message": "Invalid session"}), SessionExpired),
    (HttpResponse(401, {"message": "nope"}), SessionExpired),
])
def test_error_mapping(resp: HttpResponse, exc: type[Exception]) -> None:
    fake, a, _ = setup()
    fake.inject("rms", resp)
    with pytest.raises(exc):
        a.funds()


def test_network_failure_is_unavailable() -> None:
    fake, a, _ = setup()
    fake.transport.fail_with = "ConnectionResetError"
    with pytest.raises(BrokerUnavailable, match="network"):
        a.positions()


def test_renew_and_logout() -> None:
    fake, a, _ = setup()
    old, old_refresh = fake.jwt, fake.refresh
    a.renew_session()
    assert fake.transport.calls[-1].body == {"refreshToken": old_refresh}
    assert fake.transport.calls[-1].headers["Authorization"] == f"Bearer {old}"
    assert fake.jwt != old and a.session is not None and a.session.jwt_token == fake.jwt
    a.logout()
    assert a.session is None and fake.jwt is None
    assert fake.transport.paths()[-1] == ROUTES["logout"]


def test_publisher_login_url_and_token_exchange() -> None:
    fake, a, _ = setup(login=False)
    url = a.login_url("st8")
    assert url == f"https://smartapi.angelone.in/publisher-login?api_key={fake.api_key}&state=st8"
    with pytest.raises(AuthenticationError):
        a.exchange_token("forged-token")
    issued = fake._issue()
    summary = a.exchange_token(issued["jwtToken"], feed_token=issued["feedToken"], refresh_token=issued["refreshToken"])
    assert summary["active"] is True and summary["client_code"] == fake.client_code


def test_secrets_never_leak_into_repr_or_errors() -> None:
    fake, a, _ = setup()
    assert a.session is not None
    secrets = [fake.api_key, fake.pin, a.session.jwt_token, a.session.refresh_token]
    text = repr(a) + repr(a.session) + str(a.session_summary()) + str(a.profile())
    fake.inject("rms", HttpResponse(200, {"status": False, "errorcode": "AB1004", "message": "Something Went Wrong"}))
    try:
        a.funds()
    except BrokerUnavailable as e:
        text += str(e)
    _, b, _ = setup(login=False)
    try:
        b.login("0000", totp="123456")
    except AuthenticationError as e:
        text += str(e)
    for s in secrets + ["0000"]:
        assert s not in text


def test_session_roundtrip_for_encrypted_storage() -> None:
    _, a, _ = setup()
    assert a.session is not None
    s2 = AngelOneSession.from_dict(a.session.to_dict())
    assert s2.jwt_token == a.session.jwt_token and s2.expires_at == a.session.expires_at


def test_place_order_wire_format_when_armed() -> None:
    fake, a, _ = setup(live=True)
    o = a.place_order(OrderRequest("cid-1", "ALGO1", "NSE:SBIN", OrderSide.BUY, 2, OrderType.SL, Product.DELIVERY,
                                   limit_price=Decimal("805"), trigger_price=Decimal("804")), confirm_live=True)
    body = fake.transport.calls[-1].body
    assert fake.transport.paths()[-1] == ROUTES["order.place"]
    assert body == {"variety": "STOPLOSS", "tradingsymbol": "SBIN-EQ", "symboltoken": "3045", "transactiontype": "BUY",
                    "exchange": "NSE", "ordertype": "STOPLOSS_LIMIT", "producttype": "DELIVERY", "duration": "DAY",
                    "quantity": "2", "price": "805", "triggerprice": "804", "squareoff": "0", "stoploss": "0",
                    "ordertag": "cid-1"}
    assert o.status == OrderStatus.ACKED and o.algo_id == "ALGO1"


def test_market_and_long_tags_are_refused_even_when_armed() -> None:
    fake, a, _ = setup(live=True)
    n = len(fake.transport.calls)
    with pytest.raises(OrderRejected, match="MARKET"):
        a.place_order(OrderRequest("m1", "A", "NSE:SBIN", OrderSide.BUY, 1, OrderType.MARKET, Product.INTRADAY),
                      confirm_live=True)
    with pytest.raises(OrderRejected, match="ordertag"):
        a.place_order(OrderRequest("x" * 20, "A", "NSE:SBIN", OrderSide.BUY, 1, OrderType.LIMIT, Product.INTRADAY,
                                   limit_price=Decimal("1")), confirm_live=True)
    assert len(fake.transport.calls) == n
    assert "MARKET" not in ANGELONE_MANIFEST.order_types


@pytest.mark.parametrize("raw,filled,qty,want", [
    ("complete", 5, 5, OrderStatus.FILLED),
    ("cancelled", 2, 5, OrderStatus.CANCELLED),
    ("rejected", 0, 5, OrderStatus.REJECTED),
    ("open", 2, 5, OrderStatus.PARTIALLY_FILLED),
    ("open", 0, 5, OrderStatus.ACKED),
    ("trigger pending", 0, 5, OrderStatus.ACKED),
    ("after market order req received", 0, 5, OrderStatus.ACKED),
    ("cancelled after market order", 0, 5, OrderStatus.CANCELLED),
    ("something new", 0, 5, OrderStatus.ACKED),
])
def test_status_mapping(raw: str, filled: int, qty: int, want: OrderStatus) -> None:
    assert AngelOneAdapter.map_status(raw, filled, qty) == want


def test_websocket_order_update_is_normalised() -> None:
    _, a, _ = setup()
    msg = {"user-id": "A123456", "status-code": "200", "order-status": "AB05", "error-message": "",
           "orderData": {"variety": "NORMAL", "ordertype": "LIMIT", "ordertag": "cid-9", "producttype": "DELIVERY",
                         "price": 551, "triggerprice": 0, "quantity": "1", "tradingsymbol": "SBIN-EQ",
                         "transactiontype": "BUY", "exchange": "NSE", "symboltoken": "3045", "averageprice": 550.5,
                         "filledshares": "1", "unfilledshares": "0", "orderid": "1111111", "text": "",
                         "status": "", "orderstatus": "", "updatetime": "25-Oct-2026 10:53:21"}}
    ev = a.normalize_postback(msg)
    assert ev["status"] == "FILLED" and ev["client_order_id"] == "cid-9" and ev["avg_price"] == "550.5"
    assert ev["symbol"] == "NSE:SBIN"
    assert a.normalize_postback({"order-status": "AB00", "orderData": {"orderid": ""}}) == {"event": "connected"}


def test_client_side_throttle_respects_documented_limits() -> None:
    _, a, clk = setup()
    a.order_book()
    a.order_book()  # getOrderBook: 1 request/second
    assert clk.slept and abs(clk.slept[-1] - 1.0) < 1e-9


def test_instrument_normalisation_and_resolution() -> None:
    m = InstrumentMaster([
        {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "expiry": "", "strike": "-1.000000",
         "lotsize": "1", "instrumenttype": "", "exch_seg": "NSE", "tick_size": "10.000000"},
        {"token": "43210", "symbol": "NIFTY30DEC2624000CE", "name": "NIFTY", "expiry": "30DEC2026",
         "strike": "2400000.000000", "lotsize": "65", "instrumenttype": "OPTIDX", "exch_seg": "NFO", "tick_size": "5.000000"},
    ])
    assert m.resolve("NSE:RELIANCE")["token"] == "2885"
    opt = InstrumentMaster.normalize(m.resolve("NFO:NIFTY30DEC2624000CE"))
    assert opt["strike"] == Decimal("24000") and opt["lot_size"] == 65 and opt["tick_size"] == Decimal("0.05")
    assert InstrumentMaster.normalize(m.resolve("NSE:RELIANCE"))["symbol"] == "NSE:RELIANCE"
    with pytest.raises(InstrumentNotFound):
        m.resolve("RELIANCE")
    assert canonical_symbol("BSE", "RELIANCE") == "BSE:RELIANCE"


def test_portfolio_reads_normalise_broker_rows() -> None:
    fake, a, _ = setup()
    fake.holdings.append({"tradingsymbol": "TATASTEEL-EQ", "exchange": "NSE", "isin": "INE081A01020", "quantity": 2,
                          "product": "DELIVERY", "averageprice": 111.87, "ltp": 130.15, "profitandloss": 37})
    h = a.holdings()
    assert h == [{"symbol": "NSE:TATASTEEL", "isin": "INE081A01020", "qty": 2, "avg_price": Decimal("111.87"),
                  "ltp": Decimal("130.15"), "pnl": Decimal("37"), "product": "DELIVERY"}]
    assert a.positions() == [] and a.order_book() == [] and a.trade_book() == []
    f = a.funds()
    assert f.available == Decimal("500000") and f.cash == Decimal("500000")
    p = a.profile()
    assert p["exchanges"] == ["NSE", "BSE", "NFO", "MCX", "CDS"] and p["name"] == "Test Trader"
