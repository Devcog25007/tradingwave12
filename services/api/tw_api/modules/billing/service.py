"""Subscription lifecycle, invoicing, payments, refunds and provider webhooks.

States::

    pending ──pay──▶ active ──period end──▶ renewal invoice ──paid──▶ active
       │                │  ▲                        └─failed / no mandate─▶ past_due ──grace over──▶ cancelled
       └─24 h unpaid─▶ expired                     └─pay──────────────────────┘
    trialing ──trial end──▶ conversion invoice (past_due until paid)
    active + cancel_at_period_end ──period end──▶ cancelled

Upgrades are charged now for the rest of the period (credit for unused time on the old plan); the new plan
starts when that invoice is paid. Downgrades and moves to Free take effect at the end of the paid period.
Every state change appends to the hash-chained audit log.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.db import utcnow
from ..audit.service import append
from ..identity.models import Org, User
from ..platform import flags
from . import entitlements
from .catalog import BY_CODE, FREE, INTERVALS, PLANS
from .models import BillingProfile, DocumentSequence, Invoice, Plan, Refund, Subscription, WebhookEvent
from .providers import Customer, Payment, ProviderError, get_provider
from .tax import SAC_CODE, STATES, compute_gst, credit_note_number, financial_year, invoice_number, valid_gstin

PENDING_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class Actor:
    id: str
    email: str | None = None
    ip: str | None = None

    @classmethod
    def system(cls, name: str = "billing-cycle") -> Actor:
        return cls(f"system:{name}")


def audit(db: Session, actor: Actor, action: str, org_id: uuid.UUID | None, entity: str, entity_id: Any,
          **data: Any) -> None:
    append(db, action, actor=actor.id, actor_email=actor.email, org_id=org_id, entity=entity, entity_id=entity_id,
           data=data, ip=actor.ip)


# ------------------------------------------------------------------ catalogue & helpers


def seed_plans(db: Session) -> int:
    """Upsert the catalogue into ``billing_plans``. Returns rows written."""
    n = 0
    for p in PLANS:
        row = db.get(Plan, p.code)
        data = p.to_row()
        if row is None:
            db.add(Plan(**data))
            n += 1
        elif any(getattr(row, k) != v for k, v in data.items()):
            for k, v in data.items():
                setattr(row, k, v)
            row.updated_at = utcnow()
            n += 1
    db.flush()
    entitlements.invalidate()
    return n


def plan_row(db: Session, code: str) -> Plan:
    row = db.get(Plan, code)
    if row is None or not row.active:
        raise HTTPException(404, "Unknown plan")
    return row


def price(plan: Plan, interval: str, currency: str) -> int:
    try:
        return int(plan.prices[currency][interval])
    except KeyError as exc:
        raise HTTPException(422, f"{plan.name} is not sold in {currency} per {interval}") from exc


def add_interval(dt: datetime, interval: str) -> datetime:
    months = 1 if interval == "month" else 12
    y, m = divmod(dt.month - 1 + months, 12)
    year, month = dt.year + y, m + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def money(minor: int, currency: str = "INR") -> str:
    sym = {"INR": "₹", "USD": "$"}.get(currency, currency + " ")
    return f"{sym}{Decimal(minor) / 100:,.2f}"


def _interval_label(interval: str) -> str:
    return "monthly" if interval == "month" else "yearly"


def _fmt(d: datetime) -> str:
    from wave_core.bars import IST

    return d.astimezone(IST).strftime("%d %b %Y")


# ------------------------------------------------------------------ profile


def get_profile(db: Session, org_id: uuid.UUID, *, user: User | None = None) -> BillingProfile:
    prof = db.execute(select(BillingProfile).where(BillingProfile.org_id == org_id)).scalar_one_or_none()
    if prof is None:
        org = db.get(Org, org_id)
        if user is None:
            raise HTTPException(409, "Organisation has no billing profile")
        country = (org.country_code if org else "IN") or "IN"
        prof = BillingProfile(org_id=org_id, legal_name=user.full_name, email=user.email, country_code=country,
                              currency="INR" if country == "IN" else "USD")
        db.add(prof)
        db.flush()
    return prof


def update_profile(db: Session, prof: BillingProfile, data: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    country = (data.get("country_code") or prof.country_code).upper()
    gstin = data.get("gstin", prof.gstin)
    gstin = gstin.strip().upper() if gstin else None
    if gstin:
        if country != "IN":
            raise HTTPException(422, "A GSTIN applies only to customers in India")
        if not valid_gstin(gstin):
            raise HTTPException(422, "That GSTIN is not valid. Check all 15 characters, including the check digit.")
    state = data.get("state_code", prof.state_code)
    if gstin:
        state = gstin[:2]  # place of supply for a registered recipient is the GSTIN's state
    if country == "IN" and state is not None and state not in STATES:
        raise HTTPException(422, "Unknown state code")
    if country != "IN":
        state = None
    currency = "INR" if country == "IN" else "USD"
    has_current = entitlements.current_subscription(db, prof.org_id) is not None
    if currency != prof.currency and has_current:
        raise HTTPException(409, "Billing country can't change the currency of an active subscription")
    new = {"legal_name": data.get("legal_name", prof.legal_name), "email": data.get("email", prof.email),
           "phone": data.get("phone", prof.phone), "gstin": gstin, "address": data.get("address", prof.address),
           "state_code": state, "country_code": country, "currency": currency}
    for k, v in new.items():
        if getattr(prof, k) != v:
            changes[k] = v
            setattr(prof, k, v)
    if changes:
        prof.updated_at = utcnow()
        db.flush()
    return changes


def profile_public(p: BillingProfile) -> dict[str, Any]:
    return {"legal_name": p.legal_name, "email": p.email, "phone": p.phone, "gstin": p.gstin, "address": p.address,
            "state_code": p.state_code, "state": STATES.get(p.state_code or ""), "country_code": p.country_code,
            "currency": p.currency, "trial_used": p.trial_used}


def _customer(p: BillingProfile) -> Customer:
    return Customer(p.legal_name, p.email, p.phone, p.gstin)


def _supplier() -> dict[str, Any]:
    s = get_settings()
    return {"name": s.supplier_legal_name, "gstin": s.supplier_gstin, "address": s.supplier_address,
            "state_code": s.supplier_gstin[:2], "state": STATES.get(s.supplier_gstin[:2])}


# ------------------------------------------------------------------ invoices


def _next_seq(db: Session, name: str) -> int:
    q = select(DocumentSequence).where(DocumentSequence.name == name)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    row = db.execute(q).scalar_one_or_none()
    if row is None:
        row = DocumentSequence(name=name, last_value=0)
        db.add(row)
    row.last_value += 1
    db.flush()
    return row.last_value


def build_invoice(db: Session, sub: Subscription, prof: BillingProfile, *, kind: str, plan: Plan, interval: str,
                  lines: list[dict[str, Any]], period_start: datetime | None, period_end: datetime | None,
                  use_credit: bool = True) -> Invoice:
    subtotal = sum(int(x["amount_minor"]) for x in lines)
    if subtotal < 0:
        sub.credit_minor += -subtotal
        lines = lines + [{"description": "Balance carried as credit to your next invoice", "sac": SAC_CODE,
                          "amount_minor": -subtotal}]
        subtotal = 0
    credit = min(sub.credit_minor, subtotal) if use_credit else 0
    taxable = subtotal - credit
    supplier = _supplier()
    pos = prof.state_code or supplier["state_code"]
    gst = compute_gst(taxable, supplier_state=supplier["state_code"], place_of_supply=pos,
                      country_code=prof.country_code)
    inv = Invoice(
        org_id=sub.org_id, subscription_id=sub.id, kind=kind, status="open", plan_code=plan.code, interval=interval,
        period_start=period_start, period_end=period_end, currency=sub.currency, lines=lines,
        subtotal_minor=subtotal, credit_applied_minor=credit, taxable_minor=taxable, cgst_minor=gst.cgst_minor,
        sgst_minor=gst.sgst_minor, igst_minor=gst.igst_minor, total_minor=gst.total_minor, tax_regime=gst.regime,
        sac_code=SAC_CODE, place_of_supply=pos if prof.country_code == "IN" else None,
        customer=profile_public(prof) | {"org_id": str(prof.org_id)}, supplier=supplier, provider=sub.provider,
        due_at=utcnow() + timedelta(days=flags.setting(db, "billing.grace_days")),
    )
    db.add(inv)
    db.flush()
    return inv


def _attach_order(db: Session, inv: Invoice, prof: BillingProfile) -> None:
    prov = get_provider()
    try:
        prof.provider_customer_ref = prov.ensure_customer(_customer(prof), prof.provider_customer_ref)
        order = prov.create_order(amount_minor=inv.total_minor, currency=inv.currency,
                                  receipt=f"inv_{inv.id.hex[:20]}",
                                  notes={"invoice_id": str(inv.id), "org_id": str(inv.org_id), "kind": inv.kind},
                                  customer_ref=prof.provider_customer_ref)
    except ProviderError as exc:
        raise HTTPException(502, f"Payment provider error: {exc}") from exc
    inv.provider_order_id = order.id
    db.flush()


def checkout_payload(inv: Invoice, prof: BillingProfile) -> dict[str, Any]:
    info = get_provider().info()
    plan = BY_CODE.get(inv.plan_code)
    return {
        "invoice_id": str(inv.id), "provider": info.name, "mode": info.mode, "key_id": info.public_key,
        "order_id": inv.provider_order_id, "amount_minor": inv.total_minor, "currency": inv.currency,
        "name": "TradingWave", "description": f"{plan.name if plan else inv.plan_code} "
                                              f"({_interval_label(inv.interval)}) · {inv.kind.replace('_', ' ')}",
        "prefill": {"name": prof.legal_name, "email": prof.email, "contact": prof.phone or ""},
        "recurring": True,
    }


def invoice_public(inv: Invoice) -> dict[str, Any]:
    return {
        "id": str(inv.id), "invoice_no": inv.invoice_no, "financial_year": inv.financial_year, "kind": inv.kind,
        "status": inv.status, "plan_code": inv.plan_code, "interval": inv.interval,
        "period_start": inv.period_start.isoformat() if inv.period_start else None,
        "period_end": inv.period_end.isoformat() if inv.period_end else None, "currency": inv.currency,
        "lines": inv.lines, "subtotal_minor": inv.subtotal_minor, "credit_applied_minor": inv.credit_applied_minor,
        "taxable_minor": inv.taxable_minor, "cgst_minor": inv.cgst_minor, "sgst_minor": inv.sgst_minor,
        "igst_minor": inv.igst_minor, "tax_minor": inv.cgst_minor + inv.sgst_minor + inv.igst_minor,
        "total_minor": inv.total_minor, "refunded_minor": inv.refunded_minor, "tax_regime": inv.tax_regime,
        "sac_code": inv.sac_code, "place_of_supply": inv.place_of_supply,
        "place_of_supply_state": STATES.get(inv.place_of_supply or ""), "customer": inv.customer,
        "supplier": inv.supplier, "provider": inv.provider, "payment_id": inv.provider_payment_id,
        "payment_method": inv.payment_method, "last_payment_error": inv.last_payment_error,
        "created_at": inv.created_at.isoformat(), "due_at": inv.due_at.isoformat() if inv.due_at else None,
        "paid_at": inv.paid_at.isoformat() if inv.paid_at else None,
    }


def subscription_public(sub: Subscription | None) -> dict[str, Any] | None:
    if sub is None:
        return None
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {
        "id": str(sub.id), "plan_code": sub.plan_code, "interval": sub.interval, "currency": sub.currency,
        "status": sub.status, "current_period_start": iso(sub.current_period_start),
        "current_period_end": iso(sub.current_period_end), "trial_end": iso(sub.trial_end),
        "grace_until": iso(sub.grace_until), "cancel_at_period_end": sub.cancel_at_period_end,
        "pending_plan_code": sub.pending_plan_code, "pending_interval": sub.pending_interval,
        "credit_minor": sub.credit_minor, "autopay": bool(sub.mandate_ref), "provider": sub.provider,
        "cancel_reason": sub.cancel_reason, "created_at": iso(sub.created_at), "ended_at": iso(sub.ended_at),
    }


# ------------------------------------------------------------------ payment application


def _void_open(db: Session, sub: Subscription, now: datetime, *, except_id: uuid.UUID | None = None) -> int:
    n = 0
    for inv in db.execute(select(Invoice).where(Invoice.subscription_id == sub.id, Invoice.status == "open")).scalars():
        if inv.id != except_id:
            inv.status, inv.voided_at = "void", now
            n += 1
    return n


def mark_paid(db: Session, inv: Invoice, payment: Payment, actor: Actor, now: datetime | None = None) -> Invoice:
    """Finalise a paid invoice (tax invoice number) and apply it to its subscription. Idempotent."""
    now = now or utcnow()
    if inv.status == "paid":
        return inv
    if inv.status != "open":
        raise HTTPException(409, f"Invoice is {inv.status}")
    if payment.amount_minor and payment.amount_minor != inv.total_minor:
        raise HTTPException(409, "Paid amount does not match the invoice")
    fy = financial_year(now)
    inv.invoice_no = invoice_number(get_settings().invoice_prefix, fy, _next_seq(db, f"invoice:{fy}"))
    inv.financial_year = fy
    inv.status, inv.paid_at = "paid", now
    inv.provider_payment_id, inv.payment_method, inv.last_payment_error = payment.id or None, payment.method, None
    sub = db.get(Subscription, inv.subscription_id)
    assert sub is not None
    before = sub.status
    sub.credit_minor = max(0, sub.credit_minor - inv.credit_applied_minor)
    if payment.token:
        sub.mandate_ref = payment.token
    if inv.kind in ("signup", "trial_conversion"):
        sub.current_period_start, sub.current_period_end = now, add_interval(now, inv.interval)
        inv.period_start, inv.period_end = sub.current_period_start, sub.current_period_end
    elif inv.kind == "renewal":
        sub.current_period_start, sub.current_period_end = inv.period_start, inv.period_end
    elif inv.kind == "proration":
        sub.plan_code, sub.interval = inv.plan_code, inv.interval
        sub.pending_plan_code = sub.pending_interval = None
        if inv.period_start and inv.period_end:
            sub.current_period_start, sub.current_period_end = inv.period_start, inv.period_end
    sub.status, sub.grace_until, sub.updated_at = "active", None, now
    db.flush()
    entitlements.invalidate(sub.org_id)
    audit(db, actor, "billing.invoice_paid", sub.org_id, "invoice", inv.id, invoice_no=inv.invoice_no, kind=inv.kind,
          total_minor=inv.total_minor, currency=inv.currency, payment_id=payment.id, method=payment.method)
    if before != "active" or inv.kind == "proration":
        audit(db, actor, "billing.subscription_activated", sub.org_id, "subscription", sub.id, plan=sub.plan_code,
              interval=sub.interval, previous_status=before,
              period_end=sub.current_period_end.isoformat() if sub.current_period_end else None)
    return inv


def _record_failure(db: Session, inv: Invoice, error: str, actor: Actor, now: datetime) -> None:
    inv.attempts += 1
    inv.last_payment_error = error[:300]
    sub = db.get(Subscription, inv.subscription_id)
    assert sub is not None
    if inv.kind in ("renewal", "trial_conversion") and sub.status in ("active", "trialing"):
        sub.status = "past_due"
        sub.grace_until = now + timedelta(days=flags.setting(db, "billing.grace_days"))
        sub.updated_at = now
        entitlements.invalidate(sub.org_id)
        audit(db, actor, "billing.subscription_past_due", sub.org_id, "subscription", sub.id,
              invoice_id=str(inv.id), grace_until=sub.grace_until.isoformat())
    audit(db, actor, "billing.payment_failed", inv.org_id, "invoice", inv.id, error=error[:200], attempts=inv.attempts)
    db.flush()


def confirm_payment(db: Session, inv: Invoice, order_id: str, payment_id: str, signature: str,
                    actor: Actor) -> Invoice | None:
    """Verify a checkout result. Returns the paid invoice, or None while the payment is still processing."""
    prov = get_provider()
    if inv.status == "paid" and inv.provider_payment_id == payment_id:
        return inv
    if inv.provider_order_id != order_id or not prov.verify_payment_signature(order_id, payment_id, signature):
        audit(db, actor, "billing.payment_signature_invalid", inv.org_id, "invoice", inv.id, order_id=order_id[:64])
        db.commit()
        raise HTTPException(400, "Payment signature could not be verified")
    try:
        p = prov.fetch_payment(payment_id)
    except ProviderError as exc:
        raise HTTPException(502, f"Payment provider error: {exc}") from exc
    if p.order_id and p.order_id != order_id:
        raise HTTPException(400, "Payment does not belong to this order")
    if p.status in ("captured", "authorized"):
        return mark_paid(db, inv, p, actor)
    if p.status == "failed":
        _record_failure(db, inv, p.error or "Payment failed", actor, utcnow())
        db.commit()
        raise HTTPException(402, {"code": "payment_failed", "message": p.error or "Payment failed"})
    return None


# ------------------------------------------------------------------ user-initiated lifecycle


def _require_checkout_open(db: Session) -> None:
    if not flags.enabled(db, "billing.checkout"):
        raise HTTPException(503, "Plan purchases are paused for maintenance. Your current plan is unaffected.")


def _validate_target(db: Session, plan_code: str, interval: str) -> Plan:
    if interval not in INTERVALS:
        raise HTTPException(422, "interval must be month or year")
    plan = plan_row(db, plan_code)
    if plan.contact_sales:
        raise HTTPException(409, f"{plan.name} is set up by our team. Write to sales@tradingwave.in or call "
                                 "+91 90190 88160.")
    return plan


def start(db: Session, org_id: uuid.UUID, user: User, plan_code: str, interval: str, trial: bool,
          actor: Actor) -> dict[str, Any]:
    _require_checkout_open(db)
    plan = _validate_target(db, plan_code, interval)
    if plan.code == FREE.code:
        raise HTTPException(409, "You are on Free whenever you have no paid plan")
    if entitlements.current_subscription(db, org_id) is not None:
        raise HTTPException(409, "You already have a plan; change it instead")
    prof = get_profile(db, org_id, user=user)
    now = utcnow()
    for old in db.execute(select(Subscription).where(Subscription.org_id == org_id,
                                                     Subscription.status == "pending")).scalars():
        old.status, old.ended_at, old.cancel_reason = "expired", now, "superseded"
        _void_open(db, old, now)
    prov = get_provider()
    sub = Subscription(org_id=org_id, plan_code=plan.code, interval=interval, currency=prof.currency,
                       status="pending", provider=prov.name, created_by=user.id)
    db.add(sub)
    db.flush()
    if trial:
        if not plan.trial_days:
            raise HTTPException(409, f"{plan.name} has no free trial")
        if prof.trial_used:
            raise HTTPException(409, "This workspace has already used its free trial")
        days = min(plan.trial_days, get_settings().trial_days)
        sub.status, sub.current_period_start = "trialing", now
        sub.current_period_end = sub.trial_end = now + timedelta(days=days)
        prof.trial_used = True
        db.flush()
        entitlements.invalidate(org_id)
        audit(db, actor, "billing.trial_started", org_id, "subscription", sub.id, plan=plan.code, interval=interval,
              trial_end=sub.trial_end.isoformat())
        return {"subscription": subscription_public(sub), "checkout": None}
    if prof.country_code == "IN" and not prof.state_code:
        raise HTTPException(422, "Add your billing state (place of supply) before paying")
    amount = price(plan, interval, prof.currency)
    end = add_interval(now, interval)
    inv = build_invoice(db, sub, prof, kind="signup", plan=plan, interval=interval, period_start=now, period_end=end,
                        lines=[{"description": f"TradingWave {plan.name} plan ({_interval_label(interval)})",
                                "sac": SAC_CODE, "amount_minor": amount}])
    _attach_order(db, inv, prof)
    audit(db, actor, "billing.checkout_started", org_id, "invoice", inv.id, plan=plan.code, interval=interval,
          total_minor=inv.total_minor, currency=inv.currency, order_id=inv.provider_order_id)
    return {"subscription": subscription_public(sub), "checkout": checkout_payload(inv, prof)}


def preview_change(db: Session, sub: Subscription, plan_code: str, interval: str,
                   now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    if interval not in INTERVALS:
        raise HTTPException(422, "interval must be month or year")
    target = plan_row(db, plan_code)
    current = plan_row(db, sub.plan_code)
    if target.code == sub.plan_code and interval == sub.interval:
        raise HTTPException(409, "That is already your plan")
    if sub.status == "past_due":
        raise HTTPException(409, "Pay the outstanding invoice before changing plans")
    if target.contact_sales:
        _validate_target(db, plan_code, interval)
    if sub.status == "trialing":
        return {"type": "trial_switch" if target.code != FREE.code else "cancel_trial", "effective_at": now.isoformat(),
                "credit_minor": 0, "charge_minor": 0, "taxable_minor": 0, "tax_minor": 0, "total_minor": 0,
                "currency": sub.currency, "new_period_end": sub.current_period_end.isoformat()
                if sub.current_period_end else None}
    assert sub.current_period_start and sub.current_period_end
    upgrade = target.rank > current.rank or (target.code == current.code and interval == "year")
    if not upgrade:
        return {"type": "downgrade", "effective_at": sub.current_period_end.isoformat(), "credit_minor": 0,
                "charge_minor": 0, "taxable_minor": 0, "tax_minor": 0, "total_minor": 0, "currency": sub.currency,
                "new_period_end": None}
    total_s = (sub.current_period_end - sub.current_period_start).total_seconds()
    left_s = max(0.0, (sub.current_period_end - now).total_seconds())
    frac = Decimal(str(left_s / total_s)) if total_s > 0 else Decimal(0)
    old_price = price(current, sub.interval, sub.currency)
    new_price = price(target, interval, sub.currency)
    credit = _round(Decimal(old_price) * frac)
    if interval == sub.interval:
        charge = _round(Decimal(new_price) * frac)
        period_start, period_end = sub.current_period_start, sub.current_period_end
    else:
        charge, period_start, period_end = new_price, now, add_interval(now, interval)
    net = charge - credit
    carried = max(0, -net)
    taxable = max(0, net - min(sub.credit_minor, max(0, net)))
    prof = get_profile(db, sub.org_id)
    gst = compute_gst(taxable, supplier_state=_supplier()["state_code"],
                      place_of_supply=prof.state_code or _supplier()["state_code"], country_code=prof.country_code)
    return {"type": "upgrade", "effective_at": now.isoformat(), "credit_minor": credit, "charge_minor": charge,
            "carried_credit_minor": carried, "existing_credit_minor": sub.credit_minor, "taxable_minor": taxable,
            "tax_minor": gst.tax_minor, "total_minor": gst.total_minor, "currency": sub.currency,
            "prorated_fraction": float(round(frac, 4)), "period_start": period_start.isoformat(),
            "new_period_end": period_end.isoformat()}


def change_plan(db: Session, sub: Subscription, user: User, plan_code: str, interval: str,
                actor: Actor) -> dict[str, Any]:
    _require_checkout_open(db)
    now = utcnow()
    pv = preview_change(db, sub, plan_code, interval, now)
    target = plan_row(db, plan_code)
    prof = get_profile(db, sub.org_id, user=user)
    if pv["type"] == "cancel_trial":
        return cancel(db, sub, actor, immediate=True)
    if pv["type"] == "trial_switch":
        if not target.trial_days:
            raise HTTPException(409, f"{target.name} has no trial; subscribe when your trial ends")
        before = sub.plan_code
        sub.plan_code, sub.interval, sub.updated_at = target.code, interval, now
        db.flush()
        entitlements.invalidate(sub.org_id)
        audit(db, actor, "billing.trial_plan_changed", sub.org_id, "subscription", sub.id, before=before,
              after=target.code, interval=interval)
        return {"change": pv, "subscription": subscription_public(sub), "checkout": None}
    if pv["type"] == "downgrade":
        if target.code == FREE.code:
            return cancel(db, sub, actor, immediate=False)
        sub.pending_plan_code, sub.pending_interval, sub.cancel_at_period_end = target.code, interval, False
        sub.updated_at = now
        db.flush()
        audit(db, actor, "billing.downgrade_scheduled", sub.org_id, "subscription", sub.id, before=sub.plan_code,
              after=target.code, interval=interval, effective_at=pv["effective_at"])
        return {"change": pv, "subscription": subscription_public(sub), "checkout": None}
    if prof.country_code == "IN" and not prof.state_code:
        raise HTTPException(422, "Add your billing state (place of supply) before paying")
    _void_open(db, sub, now)
    current = plan_row(db, sub.plan_code)
    lines = [{"description": f"TradingWave {target.name} plan ({_interval_label(interval)}), "
                             f"{_fmt(datetime.fromisoformat(pv['period_start']))} to "
                             f"{_fmt(datetime.fromisoformat(pv['new_period_end']))}"
                             + (f", prorated {pv['prorated_fraction'] * 100:.1f}%" if interval == sub.interval else ""),
              "sac": SAC_CODE, "amount_minor": pv["charge_minor"]},
             {"description": f"Unused time on {current.name} ({_interval_label(sub.interval)})", "sac": SAC_CODE,
              "amount_minor": -pv["credit_minor"]}]
    inv = build_invoice(db, sub, prof, kind="proration", plan=target, interval=interval, lines=lines,
                        period_start=datetime.fromisoformat(pv["period_start"]),
                        period_end=datetime.fromisoformat(pv["new_period_end"]))
    audit(db, actor, "billing.upgrade_started", sub.org_id, "invoice", inv.id, before=sub.plan_code,
          after=target.code, interval=interval, credit_minor=pv["credit_minor"], charge_minor=pv["charge_minor"],
          total_minor=inv.total_minor)
    if inv.total_minor == 0:
        mark_paid(db, inv, Payment("", None, "captured", 0, "credit"), actor, now)
        return {"change": pv, "subscription": subscription_public(sub), "checkout": None,
                "invoice": invoice_public(inv)}
    _attach_order(db, inv, prof)
    return {"change": pv, "subscription": subscription_public(sub), "checkout": checkout_payload(inv, prof)}


def cancel(db: Session, sub: Subscription, actor: Actor, *, immediate: bool, reason: str = "cancelled_by_user"
           ) -> dict[str, Any]:
    now = utcnow()
    if sub.status in ("trialing", "past_due", "pending") or immediate:
        before = sub.status
        sub.status, sub.ended_at, sub.cancel_reason, sub.updated_at = "cancelled", now, reason, now
        sub.cancel_at_period_end = False
        voided = _void_open(db, sub, now)
        db.flush()
        entitlements.invalidate(sub.org_id)
        audit(db, actor, "billing.subscription_cancelled", sub.org_id, "subscription", sub.id, plan=sub.plan_code,
              previous_status=before, immediate=True, reason=reason, voided_invoices=voided)
    else:
        sub.cancel_at_period_end, sub.pending_plan_code, sub.pending_interval = True, None, None
        sub.updated_at = now
        db.flush()
        audit(db, actor, "billing.cancel_scheduled", sub.org_id, "subscription", sub.id, plan=sub.plan_code,
              effective_at=sub.current_period_end.isoformat() if sub.current_period_end else None)
    return {"change": {"type": "cancel"}, "subscription": subscription_public(sub), "checkout": None}


def resume(db: Session, sub: Subscription, actor: Actor) -> dict[str, Any]:
    if sub.status != "active" or not (sub.cancel_at_period_end or sub.pending_plan_code):
        raise HTTPException(409, "There is no scheduled change to undo")
    before = {"cancel_at_period_end": sub.cancel_at_period_end, "pending_plan_code": sub.pending_plan_code}
    sub.cancel_at_period_end, sub.pending_plan_code, sub.pending_interval = False, None, None
    sub.updated_at = utcnow()
    db.flush()
    audit(db, actor, "billing.scheduled_change_undone", sub.org_id, "subscription", sub.id, before=before)
    return {"subscription": subscription_public(sub), "checkout": None}


def pay_invoice(db: Session, inv: Invoice, user: User) -> dict[str, Any]:
    if inv.status != "open":
        raise HTTPException(409, f"Invoice is {inv.status}")
    prof = get_profile(db, inv.org_id, user=user)
    _attach_order(db, inv, prof)
    return {"checkout": checkout_payload(inv, prof)}


# ------------------------------------------------------------------ billing cycle (scheduled job)


def _open_cycle_invoice(db: Session, sub: Subscription) -> Invoice | None:
    return db.execute(select(Invoice).where(Invoice.subscription_id == sub.id, Invoice.status == "open",
                                            Invoice.kind.in_(("renewal", "trial_conversion")))).scalars().first()


def _renew(db: Session, sub: Subscription, now: datetime, actor: Actor, kind: str) -> str:
    if _open_cycle_invoice(db, sub) is not None:
        return "awaiting_payment"
    plan = plan_row(db, sub.plan_code)
    prof = get_profile(db, sub.org_id)
    start = now if kind == "trial_conversion" else (sub.current_period_end or now)
    end = add_interval(start, sub.interval)
    inv = build_invoice(db, sub, prof, kind=kind, plan=plan, interval=sub.interval, period_start=start,
                        period_end=end, lines=[{
                            "description": f"TradingWave {plan.name} plan ({_interval_label(sub.interval)}), "
                                           f"{_fmt(start)} to {_fmt(end)}",
                            "sac": SAC_CODE, "amount_minor": price(plan, sub.interval, sub.currency)}])
    audit(db, actor, "billing.invoice_issued", sub.org_id, "invoice", inv.id, kind=kind, total_minor=inv.total_minor)
    if inv.total_minor == 0:
        mark_paid(db, inv, Payment("", None, "captured", 0, "credit"), actor, now)
        return "renewed"
    if not sub.mandate_ref:
        _record_failure(db, inv, "No AutoPay mandate on file; pay the invoice to continue", actor, now)
        return "past_due"
    prov = get_provider()
    try:
        p = prov.charge_recurring(customer_ref=prof.provider_customer_ref, token=sub.mandate_ref,
                                  amount_minor=inv.total_minor, currency=inv.currency,
                                  receipt=f"inv_{inv.id.hex[:20]}", notes={"invoice_id": str(inv.id)},
                                  customer=_customer(prof))
    except ProviderError as exc:
        _record_failure(db, inv, str(exc), actor, now)
        return "past_due"
    inv.provider_order_id = p.order_id
    if p.status == "captured":
        mark_paid(db, inv, p, actor, now)
        return "renewed"
    if p.status == "failed":
        _record_failure(db, inv, p.error or "Recurring debit failed", actor, now)
        return "past_due"
    inv.provider_payment_id = p.id
    return "charge_pending"


def run_cycle(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Advance every subscription whose period, trial or grace has ended. Safe to run repeatedly."""
    now = now or utcnow()
    actor = Actor.system()
    grace = flags.setting(db, "billing.grace_days")
    counts: dict[str, int] = {}

    def bump(k: str) -> None:
        counts[k] = counts.get(k, 0) + 1

    subs = db.execute(select(Subscription).where(Subscription.status.in_(("pending", "trialing", "active",
                                                                          "past_due")))).scalars().all()
    for sub in subs:
        if sub.status == "pending":
            if sub.created_at + PENDING_TTL <= now:
                sub.status, sub.ended_at, sub.cancel_reason = "expired", now, "checkout_abandoned"
                _void_open(db, sub, now)
                audit(db, actor, "billing.checkout_expired", sub.org_id, "subscription", sub.id)
                bump("expired")
            continue
        if sub.status == "past_due":
            if sub.grace_until and sub.grace_until <= now:
                cancel(db, sub, actor, immediate=True, reason="payment_failed")
                bump("cancelled_unpaid")
            continue
        if sub.current_period_end is None or sub.current_period_end > now:
            continue
        if sub.status == "trialing":
            if sub.cancel_at_period_end:
                cancel(db, sub, actor, immediate=True)
                bump("cancelled")
            else:
                bump(_renew(db, sub, now, actor, "trial_conversion"))
            continue
        # active, period over
        if sub.cancel_at_period_end:
            cancel(db, sub, actor, immediate=True)
            bump("cancelled")
            continue
        if sub.pending_plan_code:
            before, sub.plan_code = sub.plan_code, sub.pending_plan_code
            sub.interval = sub.pending_interval or sub.interval
            sub.pending_plan_code = sub.pending_interval = None
            audit(db, actor, "billing.downgrade_applied", sub.org_id, "subscription", sub.id, before=before,
                  after=sub.plan_code)
            bump("downgraded")
        if _open_cycle_invoice(db, sub) is not None and now >= sub.current_period_end + timedelta(days=grace):
            cancel(db, sub, actor, immediate=True, reason="payment_failed")
            bump("cancelled_unpaid")
            continue
        bump(_renew(db, sub, now, actor, "renewal"))
    db.flush()
    entitlements.invalidate()
    return counts


# ------------------------------------------------------------------ refunds (admin)


def _process_refund(db: Session, r: Refund, actor: Actor) -> Refund:
    inv = db.get(Invoice, r.invoice_id)
    assert inv is not None and inv.provider_payment_id
    try:
        res = get_provider().refund(inv.provider_payment_id, r.amount_minor,
                                    {"invoice_no": inv.invoice_no or "", "refund_id": str(r.id)})
    except ProviderError as exc:
        r.status, r.error, r.decided_at = "failed", str(exc)[:300], utcnow()
        audit(db, actor, "billing.refund_failed", inv.org_id, "refund", r.id, error=str(exc)[:200])
        db.flush()
        return r
    r.provider_refund_id = res.id
    if res.status == "processed":
        _finalise_refund(db, r, inv, actor)
    elif res.status == "failed":
        r.status, r.error = "failed", res.error
    else:
        r.status = "processing"
        audit(db, actor, "billing.refund_submitted", inv.org_id, "refund", r.id, provider_refund_id=res.id)
    db.flush()
    return r


def _finalise_refund(db: Session, r: Refund, inv: Invoice, actor: Actor) -> None:
    if r.status == "processed":
        return
    fy = financial_year(utcnow())
    r.credit_note_no = credit_note_number(get_settings().invoice_prefix, fy, _next_seq(db, f"credit_note:{fy}"))
    r.status, r.decided_at = "processed", r.decided_at or utcnow()
    inv.refunded_minor += r.amount_minor
    inv.status = "refunded" if inv.refunded_minor >= inv.total_minor else "partially_refunded"
    audit(db, actor, "billing.refund_processed", inv.org_id, "refund", r.id, invoice_no=inv.invoice_no,
          amount_minor=r.amount_minor, credit_note_no=r.credit_note_no, provider_refund_id=r.provider_refund_id)


def request_refund(db: Session, inv: Invoice, amount_minor: int | None, reason: str, actor: Actor) -> Refund:
    if inv.status not in ("paid", "partially_refunded") or not inv.provider_payment_id:
        raise HTTPException(409, "Only paid invoices with a provider payment can be refunded")
    pending = db.execute(select(Refund).where(Refund.invoice_id == inv.id,
                                              Refund.status.in_(("pending_approval", "processing")))).scalars().first()
    if pending is not None:
        raise HTTPException(409, "A refund for this invoice is already in progress")
    refundable = inv.total_minor - inv.refunded_minor
    amount = refundable if amount_minor is None else amount_minor
    if not 0 < amount <= refundable:
        raise HTTPException(422, f"Refund must be between {money(1, inv.currency)} and "
                                 f"{money(refundable, inv.currency)}")
    threshold = flags.setting(db, "billing.refund_dual_control_inr") * 100
    needs_approval = inv.currency == "INR" and amount > threshold
    r = Refund(org_id=inv.org_id, invoice_id=inv.id, amount_minor=amount, currency=inv.currency, reason=reason,
               status="pending_approval" if needs_approval else "processing", requested_by=actor.email or actor.id)
    db.add(r)
    db.flush()
    audit(db, actor, "billing.refund_requested", inv.org_id, "refund", r.id, invoice_no=inv.invoice_no,
          amount_minor=amount, reason=reason, dual_control=needs_approval)
    if not needs_approval:
        r.approved_by = r.requested_by
        _process_refund(db, r, actor)
    return r


def approve_refund(db: Session, r: Refund, actor: Actor, *, approve: bool) -> Refund:
    if r.status != "pending_approval":
        raise HTTPException(409, f"Refund is {r.status}")
    if (actor.email or actor.id) == r.requested_by:
        raise HTTPException(409, "A different admin must approve this refund (maker-checker)")
    r.approved_by = actor.email or actor.id
    if not approve:
        r.status, r.decided_at = "rejected", utcnow()
        audit(db, actor, "billing.refund_rejected", r.org_id, "refund", r.id)
        db.flush()
        return r
    audit(db, actor, "billing.refund_approved", r.org_id, "refund", r.id, amount_minor=r.amount_minor)
    r.status = "processing"
    return _process_refund(db, r, actor)


def refund_public(r: Refund, inv: Invoice | None = None) -> dict[str, Any]:
    return {"id": str(r.id), "invoice_id": str(r.invoice_id), "invoice_no": inv.invoice_no if inv else None,
            "org_id": str(r.org_id), "amount_minor": r.amount_minor, "currency": r.currency, "reason": r.reason,
            "status": r.status, "credit_note_no": r.credit_note_no, "provider_refund_id": r.provider_refund_id,
            "requested_by": r.requested_by, "approved_by": r.approved_by, "error": r.error,
            "created_at": r.created_at.isoformat(), "decided_at": r.decided_at.isoformat() if r.decided_at else None}


# ------------------------------------------------------------------ webhooks


def handle_webhook(db: Session, body: bytes, signature: str, event_id: str | None) -> dict[str, Any]:
    prov = get_provider()
    if not prov.verify_webhook(body, signature):
        raise HTTPException(400, "Invalid webhook signature")
    try:
        event = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "Webhook body is not JSON") from exc
    etype = str(event.get("event") or "unknown")[:60]
    eid = (event_id or hashlib.sha256(body).hexdigest())[:80]
    seen = select(WebhookEvent.id).where(WebhookEvent.provider == prov.name, WebhookEvent.event_id == eid)
    if db.execute(seen).first() is not None:
        return {"status": "duplicate", "event_id": eid}
    rec = WebhookEvent(provider=prov.name, event_id=eid, event_type=etype, status="processed")
    db.add(rec)
    try:
        db.flush()
    except IntegrityError:  # a concurrent delivery of the same event won the insert
        db.rollback()
        return {"status": "duplicate", "event_id": eid}
    actor = Actor(f"provider:{prov.name}")
    payload = event.get("payload") or {}
    try:
        status, detail, org = _apply_event(db, etype, payload, actor)
    except HTTPException as exc:
        status, detail, org = "failed", str(exc.detail)[:300], None
    rec.status, rec.detail, rec.org_id = status, detail, org
    db.flush()
    return {"status": status, "event_id": eid, "detail": detail}


def _apply_event(db: Session, etype: str, payload: dict[str, Any], actor: Actor
                 ) -> tuple[str, str | None, uuid.UUID | None]:
    if etype in ("payment.captured", "order.paid", "payment.failed"):
        p = ((payload.get("payment") or {}).get("entity")) or {}
        order_id, pid = p.get("order_id"), p.get("id")
        if not order_id:
            return "ignored", "no order id", None
        inv = db.execute(select(Invoice).where(Invoice.provider_order_id == order_id)).scalar_one_or_none()
        if inv is None:
            return "ignored", "order not issued by TradingWave billing", None
        if etype == "payment.failed":
            if inv.status == "open":
                _record_failure(db, inv, str(p.get("error_description") or "Payment failed"), actor, utcnow())
                return "processed", "payment failure recorded", inv.org_id
            return "ignored", f"invoice already {inv.status}", inv.org_id
        if inv.status != "open":
            return "ignored", f"invoice already {inv.status}", inv.org_id
        mark_paid(db, inv, Payment(str(pid or ""), order_id, "captured", int(p.get("amount") or 0), p.get("method"),
                                   p.get("token_id")), actor)
        return "processed", "invoice paid", inv.org_id
    if etype in ("refund.processed", "refund.failed"):
        rf = ((payload.get("refund") or {}).get("entity")) or {}
        r = db.execute(select(Refund).where(Refund.provider_refund_id == rf.get("id"))).scalar_one_or_none()
        if r is None:
            return "ignored", "unknown refund", None
        inv = db.get(Invoice, r.invoice_id)
        assert inv is not None
        if etype == "refund.failed":
            if r.status != "processed":
                r.status, r.error, r.decided_at = "failed", "Refund failed at the provider", utcnow()
                audit(db, actor, "billing.refund_failed", r.org_id, "refund", r.id)
            return "processed", "refund failed", r.org_id
        _finalise_refund(db, r, inv, actor)
        return "processed", "refund processed", r.org_id
    return "ignored", "event type not used", None
