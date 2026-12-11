"""billing-svc API: public plan catalogue, the organisation's plan / usage / invoices, checkout, plan changes,
cancellation, payment confirmation and the payment-provider webhook.

Money-moving actions need the organisation ``owner`` (or a platform admin); every member can read the plan and
usage. Amounts are integers in minor units (paise).
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.deps import READ, Ctx, get_privileged_session, require
from ..identity.models import User
from ..platform import flags
from . import entitlements, service
from .catalog import FEATURE_LABELS
from .models import Invoice, Plan
from .providers import MockProvider, ProviderError, get_provider
from .tax import GST_RATE, SAC_CODE, STATES

router = APIRouter(prefix="/billing", tags=["billing"])
OWNER = frozenset({"owner", "admin"})
Interval = Literal["month", "year"]


class ProfileIn(BaseModel):
    legal_name: str | None = Field(None, min_length=2, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(None, pattern=r"^\+?[0-9]{10,15}$")
    gstin: str | None = Field(None, max_length=15)
    address: str | None = Field(None, max_length=400)
    state_code: str | None = Field(None, pattern=r"^\d{2}$")
    country_code: str | None = Field(None, pattern=r"^[A-Za-z]{2}$")


class SubscribeIn(BaseModel):
    plan_code: str = Field(max_length=32)
    interval: Interval = "month"
    trial: bool = False


class ChangeIn(BaseModel):
    plan_code: str = Field(max_length=32)
    interval: Interval = "month"


class CancelIn(BaseModel):
    immediate: bool = False


class ConfirmIn(BaseModel):
    invoice_id: uuid.UUID
    razorpay_order_id: str = Field(max_length=64)
    razorpay_payment_id: str = Field(max_length=64)
    razorpay_signature: str = Field(max_length=128)


class MockCheckoutIn(BaseModel):
    order_id: str = Field(max_length=64)
    method: Literal["upi", "card", "netbanking"] = "upi"
    outcome: Literal["captured", "failed"] = "captured"
    autopay: bool = True


def _actor(ctx: Ctx) -> service.Actor:
    return service.Actor(str(ctx.user_id), ctx.email, ctx.ip)


def _user(ctx: Ctx) -> User:
    u = ctx.db.get(User, ctx.user_id)
    assert u is not None
    return u


def _current(ctx: Ctx) -> Any:
    sub = entitlements.current_subscription(ctx.db, ctx.org_id)
    if sub is None:
        raise HTTPException(409, "You are on the Free plan; choose a plan first")
    return sub


def _invoice(ctx: Ctx, invoice_id: uuid.UUID) -> Invoice:
    inv = ctx.db.get(Invoice, invoice_id)
    if inv is None or inv.org_id != ctx.org_id:
        raise HTTPException(404, "Invoice not found")
    return inv


def plan_public(p: Plan) -> dict[str, Any]:
    return {"code": p.code, "name": p.name, "rank": p.rank, "tagline": p.tagline, "prices": p.prices,
            "limits": p.entitlements, "highlights": p.highlights, "trial_days": p.trial_days,
            "contact_sales": p.contact_sales}


@router.get("/plans", summary="Public plan catalogue (prices exclude GST)")
def plans(db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    rows = db.execute(select(Plan).where(Plan.active.is_(True)).order_by(Plan.rank)).scalars()
    return {"plans": [plan_public(p) for p in rows], "features": FEATURE_LABELS,
            "tax": {"name": "GST", "rate_pct": float(GST_RATE * 100), "sac": SAC_CODE,
                    "note": "Indian customers pay 18% GST on top of the listed price. Customers outside India are "
                            "billed in USD without GST (export of services)."},
            "currencies": ["INR", "USD"]}


@router.get("/states", summary="Indian states and union territories with GST state codes")
def states() -> list[dict[str, str]]:
    return [{"code": c, "name": n} for c, n in sorted(STATES.items(), key=lambda x: x[1])]


@router.get("/summary", summary="Current plan, subscription, usage against limits, open invoice")
def summary(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    sub = entitlements.current_subscription(ctx.db, ctx.org_id)
    snap = entitlements.snapshot(ctx.db, ctx.org_id)
    open_inv = ctx.db.execute(select(Invoice).where(Invoice.org_id == ctx.org_id, Invoice.status == "open")
                              .order_by(Invoice.created_at.desc())).scalars().first()
    info = get_provider().info()
    from .models import BillingProfile

    prof = ctx.db.execute(select(BillingProfile).where(BillingProfile.org_id == ctx.org_id)).scalar_one_or_none()
    return snap | {
        "subscription": service.subscription_public(sub),
        "open_invoice": service.invoice_public(open_inv) if open_inv else None,
        "profile": service.profile_public(prof) if prof else None,
        "can_manage": ctx.role in OWNER,
        "checkout_enabled": flags.enabled(ctx.db, "billing.checkout"),
        "provider": {"name": info.name, "mode": info.mode, "key_id": info.public_key},
    }


@router.get("/profile")
def get_profile(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    prof = service.get_profile(ctx.db, ctx.org_id, user=_user(ctx))
    ctx.db.commit()
    return service.profile_public(prof)


@router.put("/profile")
def put_profile(body: ProfileIn, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    prof = service.get_profile(ctx.db, ctx.org_id, user=_user(ctx))
    changes = service.update_profile(ctx.db, prof, body.model_dump(exclude_unset=True))
    if changes:
        ctx.audit("billing.profile_updated", "billing_profile", prof.id, fields=sorted(changes))
    ctx.db.commit()
    return service.profile_public(prof)


@router.post("/subscribe", status_code=201, summary="Start a free trial or check out a paid plan")
def subscribe(body: SubscribeIn, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    out = service.start(ctx.db, ctx.org_id, _user(ctx), body.plan_code, body.interval, body.trial, _actor(ctx))
    ctx.db.commit()
    return out


@router.post("/preview", summary="What a plan change would cost now (proration) and when it takes effect")
def preview(body: ChangeIn, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    return service.preview_change(ctx.db, _current(ctx), body.plan_code, body.interval)


@router.post("/change", summary="Upgrade (charged now, prorated) or downgrade (at period end)")
def change(body: ChangeIn, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    out = service.change_plan(ctx.db, _current(ctx), _user(ctx), body.plan_code, body.interval, _actor(ctx))
    ctx.db.commit()
    return out


@router.post("/cancel", summary="Cancel at the end of the paid period (trials end immediately)")
def cancel(body: CancelIn | None = None, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    out = service.cancel(ctx.db, _current(ctx), _actor(ctx), immediate=bool(body and body.immediate))
    ctx.db.commit()
    return out


@router.post("/resume", summary="Undo a scheduled cancellation or downgrade")
def resume(ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    out = service.resume(ctx.db, _current(ctx), _actor(ctx))
    ctx.db.commit()
    return out


@router.get("/invoices")
def invoices(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    rows = ctx.db.execute(select(Invoice).where(Invoice.org_id == ctx.org_id, Invoice.status != "void")
                          .order_by(Invoice.created_at.desc()).limit(200)).scalars()
    return [service.invoice_public(i) for i in rows]


@router.get("/invoices/{invoice_id}")
def invoice(invoice_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return service.invoice_public(_invoice(ctx, invoice_id))


@router.post("/invoices/{invoice_id}/pay", summary="Get a checkout for an open invoice")
def pay(invoice_id: uuid.UUID, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    out = service.pay_invoice(ctx.db, _invoice(ctx, invoice_id), _user(ctx))
    ctx.db.commit()
    return out


@router.post("/payments/confirm", summary="Verify the checkout signature and apply the payment")
def confirm(body: ConfirmIn, ctx: Ctx = Depends(require(OWNER))) -> Any:
    inv = _invoice(ctx, body.invoice_id)
    paid = service.confirm_payment(ctx.db, inv, body.razorpay_order_id, body.razorpay_payment_id,
                                   body.razorpay_signature, _actor(ctx))
    ctx.db.commit()
    if paid is None:
        return JSONResponse({"status": "processing", "invoice_id": str(inv.id),
                             "message": "Payment is processing; your plan updates as soon as it is captured."},
                            status_code=202)
    sub = entitlements.current_subscription(ctx.db, ctx.org_id)
    return {"status": "paid", "invoice": service.invoice_public(paid), "subscription": service.subscription_public(sub)}


@router.post("/mock/checkout", summary="Offline test checkout (mock provider only)", include_in_schema=False)
def mock_checkout(body: MockCheckoutIn, ctx: Ctx = Depends(require(OWNER))) -> dict[str, Any]:
    prov = get_provider()
    if not isinstance(prov, MockProvider) or get_settings().is_production:
        raise HTTPException(404, "Not found")
    inv = ctx.db.execute(select(Invoice).where(Invoice.provider_order_id == body.order_id,
                                               Invoice.org_id == ctx.org_id)).scalar_one_or_none()
    if inv is None:
        raise HTTPException(404, "Order not found")
    prov.next_checkout = body.outcome
    try:
        return prov.simulate_checkout(body.order_id, method=body.method, autopay=body.autopay)
    except ProviderError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/webhooks/razorpay", summary="Razorpay webhook (signature-verified, idempotent)")
async def webhook(request: Request) -> dict[str, Any]:
    from ...core.db import new_session

    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(413, "Webhook body too large")
    db = new_session(bypass_tenancy=True)
    try:
        out = service.handle_webhook(db, body, request.headers.get("x-razorpay-signature", ""),
                                     request.headers.get("x-razorpay-event-id"))
        db.commit()
        return out
    finally:
        db.close()
