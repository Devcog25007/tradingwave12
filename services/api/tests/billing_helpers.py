from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from typing import Any

import pyotp
from sqlalchemy import select

from tw_api.core.db import new_session
from tw_api.modules.billing.models import Invoice, Subscription
from tw_api.modules.billing.providers import MockProvider, get_provider
from tw_api.modules.identity.models import User as UserRow

from .conftest import PASSWORD, User, signup

PROFILE = {"legal_name": "Kavya Raghunathan", "email": "accounts@kavyacapital.in", "phone": "+919845012345",
           "address": "12, 3rd Cross, Indiranagar, Bengaluru 560038", "state_code": "29", "country_code": "IN"}


def provider() -> MockProvider:
    p = get_provider()
    assert isinstance(p, MockProvider)
    return p


def with_profile(u: User, **kw: Any) -> User:
    r = u.put("/billing/profile", json=PROFILE | kw)
    assert r.status_code == 200, r.text
    return u


def pay(u: User, checkout: dict[str, Any], *, outcome: str = "captured", method: str = "upi",
        autopay: bool = True) -> Any:
    sim = u.post("/billing/mock/checkout", json={"order_id": checkout["order_id"], "method": method,
                                                 "outcome": outcome, "autopay": autopay}).json()
    if "error" in sim:
        md = sim["error"]["metadata"]
        body = {"invoice_id": checkout["invoice_id"], "razorpay_order_id": md["order_id"],
                "razorpay_payment_id": md["payment_id"],
                "razorpay_signature": provider().sign(md["order_id"], md["payment_id"])}
    else:
        body = {"invoice_id": checkout["invoice_id"]} | sim
    return u.post("/billing/payments/confirm", json=body)


def subscribe_paid(u: User, plan: str = "pro", interval: str = "month", **kw: Any) -> dict[str, Any]:
    r = u.post("/billing/subscribe", json={"plan_code": plan, "interval": interval})
    assert r.status_code == 201, r.text
    out = pay(u, r.json()["checkout"], **kw)
    assert out.status_code == 200, out.text
    return out.json()


def edit_sub(org_id: str, **fields: Any) -> None:
    s = new_session(bypass_tenancy=True)
    try:
        sub = s.execute(select(Subscription).where(Subscription.org_id == uuid.UUID(org_id))
                        .order_by(Subscription.created_at.desc())).scalars().first()
        assert sub is not None
        for k, v in fields.items():
            setattr(sub, k, v)
        s.commit()
    finally:
        s.close()
    from tw_api.modules.billing import entitlements

    entitlements.invalidate()


def sub_row(org_id: str) -> Subscription:
    s = new_session(bypass_tenancy=True)
    try:
        return s.execute(select(Subscription).where(Subscription.org_id == uuid.UUID(org_id))
                         .order_by(Subscription.created_at.desc())).scalars().first()  # type: ignore[return-value]
    finally:
        s.close()


def invoices(org_id: str) -> list[Invoice]:
    s = new_session(bypass_tenancy=True)
    try:
        return list(s.execute(select(Invoice).where(Invoice.org_id == uuid.UUID(org_id))
                              .order_by(Invoice.created_at)).scalars())
    finally:
        s.close()


def run_cycle(now: datetime | None = None) -> dict[str, int]:
    from tw_api.modules.billing import service

    s = new_session(bypass_tenancy=True)
    try:
        out = service.run_cycle(s, now)
        s.commit()
        return out
    finally:
        s.close()


def make_admin(client: Any, name: str = "Admin") -> User:
    """A platform admin whose session is MFA-verified (required for admin mutations)."""
    u = signup(client, name)
    secret = u.post("/auth/mfa/setup").json()["secret"]
    assert u.post("/auth/mfa/enable", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    s = new_session(bypass_tenancy=True)
    try:
        row = s.execute(select(UserRow).where(UserRow.email == u.email)).scalar_one()
        row.is_platform_admin = True
        s.commit()
    finally:
        s.close()
    mfa_token = client.post("/api/v1/auth/login", json={"email": u.email, "password": PASSWORD}).json()["mfa_token"]
    code = pyotp.TOTP(secret).at(time.time() + 30)  # next step: the enable code's step can't be replayed
    r = client.post("/api/v1/auth/mfa/verify", json={"mfa_token": mfa_token, "code": code})
    assert r.status_code == 200, r.text
    u.token, u.user = r.json()["access_token"], r.json()["user"]
    u.totp = secret  # type: ignore[attr-defined]
    return u


def signed_webhook(client: Any, event: dict[str, Any], event_id: str | None = None) -> Any:
    body = json.dumps(event).encode()
    headers = {"Content-Type": "application/json", "X-Razorpay-Signature": provider().sign_webhook(body)}
    if event_id:
        headers["X-Razorpay-Event-Id"] = event_id
    return client.post("/api/v1/billing/webhooks/razorpay", content=body, headers=headers)
