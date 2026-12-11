"""broker-gateway / execution front-door.

Phase 6: users can link an Angel One account **read-only** (profile, funds,
positions, holdings, order/trade book, quotes). Credentials and sessions are
sealed with ``core/vault.py``; every link / re-auth / unlink (and failure) is
written to the hash-chained audit log, without secrets.

Live trading stays hard-disabled: every ``/live/*`` call returns 403 and is
audited, and no route in this API calls an adapter's place/modify/cancel.

Broker errors map to HTTP without colliding with the web app's 401 handler:
session expired -> 409, rate limited -> 429, broker down -> 502,
login rejected -> 400.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select
from wave_core.brokers import (
    AngelOneAdapter,
    AuthenticationError,
    BrokerError,
    BrokerUnavailable,
    InstrumentNotFound,
    RateLimited,
    SessionExpired,
    list_manifests,
)
from wave_core.brokers.totp import is_valid_secret
from wave_core.brokers.transport import HttpTransport

from ...core.db import utcnow
from ...core.deps import READ, WRITE, Ctx, client_ip, get_session, optional_ctx, require
from ...core.ids import uuid7
from ..audit.service import append
from ..billing import entitlements
from .models import BrokerAccount
from .service import (
    account_out,
    adapter_for,
    funds_out,
    get_broker_transport,
    make_adapter,
    mask_client_code,
    open_secrets,
    order_out,
    position_out,
    seal_secrets,
    store_session,
    to_json,
)

router = APIRouter(tags=["brokers", "live"])
LIVE_DISABLED = "Live trading disabled pending regulatory gate"
T = TypeVar("T")


@router.get("/brokers")
def brokers() -> list[dict[str, Any]]:
    return list_manifests()


# ---------------------------------------------------------------- schemas


class LinkIn(BaseModel):
    broker: Literal["angelone"] = "angelone"
    client_code: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9]+$")
    api_key: SecretStr = Field(min_length=4, max_length=128)
    pin: SecretStr = Field(min_length=4, max_length=12)
    totp: SecretStr | None = Field(None, description="Current 6-digit code from the authenticator app")
    totp_secret: SecretStr | None = Field(None, description="Base32 TOTP secret (only stored when remember_login)")
    remember_login: bool = Field(False, description="Seal PIN + TOTP secret so the session can be renewed each day")
    label: str | None = Field(None, max_length=120)


class ReauthIn(BaseModel):
    pin: SecretStr | None = Field(None, min_length=4, max_length=12)
    totp: SecretStr | None = None


def _check_pin(pin: str) -> None:
    if not pin.isdigit():
        raise HTTPException(422, "PIN must be digits only")


def _check_totp(totp: str | None, secret: str | None) -> None:
    if totp is not None and not (totp.isdigit() and len(totp) == 6):
        raise HTTPException(422, "TOTP code must be 6 digits")
    if secret is not None and not is_valid_secret(secret):
        raise HTTPException(422, "TOTP secret must be the base32 key shown when you enabled TOTP on SmartAPI")


def _sv(x: SecretStr | None) -> str | None:
    return x.get_secret_value().strip() if x is not None else None


# ---------------------------------------------------------------- helpers


def _account(ctx: Ctx, account_id: uuid.UUID) -> BrokerAccount:
    acc = ctx.db.execute(select(BrokerAccount).where(
        BrokerAccount.id == account_id, BrokerAccount.user_id == ctx.user_id, BrokerAccount.status != "unlinked",
    )).scalar_one_or_none()
    if acc is None:
        raise HTTPException(404, "Broker account not found")
    return acc


def _http(exc: BrokerError) -> HTTPException:
    if isinstance(exc, SessionExpired):
        return HTTPException(409, f"Broker session expired — re-authenticate the account. ({exc})")
    if isinstance(exc, AuthenticationError):
        return HTTPException(400, str(exc))
    if isinstance(exc, RateLimited):
        return HTTPException(429, str(exc), headers={"Retry-After": "1"})
    if isinstance(exc, InstrumentNotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, BrokerUnavailable):
        return HTTPException(502, str(exc))
    return HTTPException(502, str(exc))


@contextmanager
def _broker_call(ctx: Ctx, acc: BrokerAccount) -> Iterator[None]:
    """Commit any session change the adapter made (renewal / expiry) and translate broker errors."""
    try:
        yield
    except SessionExpired as exc:
        store_session(acc, None)
        acc.status = "session_expired"
        ctx.db.commit()
        raise _http(exc) from None
    except BrokerError as exc:
        ctx.db.commit()
        raise _http(exc) from None
    ctx.db.commit()


def _read(ctx: Ctx, account_id: uuid.UUID, transport: HttpTransport, fn: Callable[[AngelOneAdapter], T]) -> T:
    acc = _account(ctx, account_id)
    a = adapter_for(acc, transport)
    with _broker_call(ctx, acc):
        return to_json(fn(a))  # type: ignore[no-any-return]
    raise AssertionError("unreachable")  # pragma: no cover


# ---------------------------------------------------------------- account linking


@router.get("/brokers/accounts", summary="My linked broker accounts (no secrets)")
def list_accounts(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    rows = ctx.db.execute(select(BrokerAccount).where(
        BrokerAccount.user_id == ctx.user_id, BrokerAccount.status != "unlinked",
    ).order_by(BrokerAccount.created_at)).scalars().all()
    return [account_out(a) for a in rows]


@router.post("/brokers/accounts", status_code=201, summary="Link an Angel One account (read-only)")
def link_account(body: LinkIn, ctx: Ctx = Depends(require(WRITE)),
                 transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    pin, totp, secret, api_key = _sv(body.pin), _sv(body.totp), _sv(body.totp_secret), _sv(body.api_key)
    assert pin is not None and api_key is not None
    _check_pin(pin)
    _check_totp(totp, secret)
    if totp is None and secret is None:
        raise HTTPException(422, "Provide the current TOTP code or your TOTP secret")
    if body.remember_login and secret is None:
        raise HTTPException(422, "remember_login needs the TOTP secret (a one-time code cannot be reused)")
    code = body.client_code.strip().upper()
    hint = mask_client_code(code)
    existing = ctx.db.execute(select(BrokerAccount).where(
        BrokerAccount.user_id == ctx.user_id, BrokerAccount.broker == body.broker, BrokerAccount.status != "unlinked",
    )).scalars().first()
    if existing is not None:
        raise HTTPException(409, "An Angel One account is already linked — unlink it first")
    entitlements.enforce(ctx, "broker_accounts")

    acc = BrokerAccount(id=uuid7(), org_id=ctx.org_id, user_id=ctx.user_id, broker=body.broker,
                        client_code_hint=hint, label=body.label, stores_login_secrets=body.remember_login)
    a = make_adapter(api_key, code, transport)
    try:
        a.login(pin, totp=totp, totp_secret=secret if totp is None else None)
    except BrokerError as exc:
        ctx.audit("broker.link_failed", "broker_account", None, broker=body.broker, client_code=hint,
                  reason=type(exc).__name__)
        ctx.db.commit()
        raise _http(exc) from None
    doc: dict[str, Any] = {"api_key": api_key, "client_code": code}
    if body.remember_login:
        doc.update(pin=pin, totp_secret=secret)
    seal_secrets(acc, doc)
    store_session(acc, a.session)
    ctx.db.add(acc)
    ctx.audit("broker.link", "broker_account", acc.id, broker=body.broker, client_code=hint,
              stores_login_secrets=body.remember_login, session_expires_at=acc.session_expires_at, key_id=acc.key_id)
    ctx.db.commit()
    return account_out(acc)


@router.get("/brokers/accounts/{account_id}", summary="Linked account status")
def get_account(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return account_out(_account(ctx, account_id))


@router.post("/brokers/accounts/{account_id}/reauth", summary="Renew an expired/expiring broker session")
def reauth(account_id: uuid.UUID, body: ReauthIn | None = None, ctx: Ctx = Depends(require(WRITE)),
           transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    body = body or ReauthIn(pin=None, totp=None)
    acc = _account(ctx, account_id)
    a = adapter_for(acc, transport)
    pin, totp = _sv(body.pin), _sv(body.totp)
    if pin is not None:
        _check_pin(pin)
    _check_totp(totp, None)
    method = None
    try:
        if a.session_valid() and pin is None:
            try:
                a.renew_session()
                method = "refresh_token"
            except SessionExpired:
                a = adapter_for(acc, transport)  # session cleared; fall through to a full login
        if method is None:
            if pin is not None and totp is not None:
                a.login(pin, totp=totp)
                method = "pin_totp"
            elif acc.stores_login_secrets:
                sec = open_secrets(acc)
                a.login(sec["pin"], totp_secret=sec["totp_secret"])
                method = "stored_secrets"
            else:
                raise HTTPException(422, "Session expired: enter your Angel One PIN and current TOTP code")
    except BrokerError as exc:
        if isinstance(exc, AuthenticationError):
            acc.status = "auth_failed"
            acc.last_error = str(exc)[:300]
        ctx.audit("broker.reauth_failed", "broker_account", acc.id, broker=acc.broker, client_code=acc.client_code_hint,
                  reason=type(exc).__name__)
        ctx.db.commit()
        raise _http(exc) from None
    ctx.audit("broker.reauth", "broker_account", acc.id, broker=acc.broker, client_code=acc.client_code_hint,
              method=method, session_expires_at=acc.session_expires_at)
    ctx.db.commit()
    return account_out(acc)


@router.delete("/brokers/accounts/{account_id}", summary="Unlink: log out at the broker and destroy stored credentials")
def unlink(account_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE)),
           transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    acc = _account(ctx, account_id)
    logged_out = False
    try:
        a = adapter_for(acc, transport)
        if a.session_valid():
            a.logout()
            logged_out = True
    except (BrokerError, LookupError, ValueError):
        pass  # unlinking must always succeed locally
    acc.secrets_blob = None
    acc.session_blob = None
    acc.session_expires_at = None
    acc.stores_login_secrets = False
    acc.status = "unlinked"
    acc.unlinked_at = utcnow()
    ctx.audit("broker.unlink", "broker_account", acc.id, broker=acc.broker, client_code=acc.client_code_hint,
              broker_logout=logged_out)
    ctx.db.commit()
    return {"id": str(acc.id), "status": "unlinked", "credentials_destroyed": True}


# ---------------------------------------------------------------- read-only portfolio views


@router.get("/brokers/accounts/{account_id}/profile")
def profile(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
            transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    return _read(ctx, account_id, transport, lambda a: a.profile())


@router.get("/brokers/accounts/{account_id}/funds")
def funds(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
          transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    return _read(ctx, account_id, transport, lambda a: funds_out(a.funds()))


@router.get("/brokers/accounts/{account_id}/positions")
def positions(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
              transport: HttpTransport = Depends(get_broker_transport)) -> list[dict[str, Any]]:
    return _read(ctx, account_id, transport, lambda a: [position_out(p) for p in a.positions()])


@router.get("/brokers/accounts/{account_id}/holdings")
def holdings(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
             transport: HttpTransport = Depends(get_broker_transport)) -> list[dict[str, Any]]:
    return _read(ctx, account_id, transport, lambda a: a.holdings())


@router.get("/brokers/accounts/{account_id}/orders", summary="Today's order book (read-only)")
def orders(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
           transport: HttpTransport = Depends(get_broker_transport)) -> list[dict[str, Any]]:
    return _read(ctx, account_id, transport, lambda a: [order_out(o) for o in a.order_book()])


@router.get("/brokers/accounts/{account_id}/trades", summary="Today's trade book (read-only)")
def trades(account_id: uuid.UUID, ctx: Ctx = Depends(require(READ)),
           transport: HttpTransport = Depends(get_broker_transport)) -> list[dict[str, Any]]:
    return _read(ctx, account_id, transport, lambda a: a.trade_book())


@router.get("/brokers/accounts/{account_id}/quote")
def quote(account_id: uuid.UUID, symbol: str = Query(min_length=3, max_length=64, pattern=r"^[A-Z]+:[A-Za-z0-9&\-_.]+$"),
          ctx: Ctx = Depends(require(READ)), transport: HttpTransport = Depends(get_broker_transport)) -> dict[str, Any]:
    return _read(ctx, account_id, transport, lambda a: a.quote(symbol))


# ---------------------------------------------------------------- live gate


@router.api_route("/live", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
@router.api_route("/live/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                  summary="Live trading (disabled: always 403)",
                  responses={403: {"description": LIVE_DISABLED}})
def live_gate(request: Request, path: str = "", ctx: Ctx | None = Depends(optional_ctx), db=Depends(get_session)) -> JSONResponse:  # type: ignore[no-untyped-def]
    session = ctx.db if ctx else db
    append(
        session, "live.blocked",
        actor=str(ctx.user_id) if ctx else "anonymous",
        actor_email=ctx.email if ctx else None,
        org_id=ctx.org_id if ctx else None,
        entity="live", entity_id=path or None,
        data={"method": request.method, "path": f"/live/{path}".rstrip("/")},
        ip=client_ip(request),
    )
    session.commit()
    return JSONResponse({"detail": LIVE_DISABLED}, status_code=403)
