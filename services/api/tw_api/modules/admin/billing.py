"""Admin: subscription and revenue overview, subscriptions, invoices, refunds (maker-checker), billing cycle."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ...core.db import utcnow
from ...core.deps import ADMIN, Ctx, get_privileged_session, require, require_admin_mfa
from ..billing import entitlements, service
from ..billing.catalog import BY_CODE, PLANS
from ..billing.models import Invoice, Refund, Subscription, WebhookEvent
from ..billing.providers import get_provider
from ..identity.models import Org, OrgMember, User
from ..platform import flags
from .common import Reason, admin_audit, iso

router = APIRouter(prefix="/billing")


class RefundIn(Reason):
    amount_minor: int | None = Field(None, gt=0, description="Omit to refund the full refundable amount")


class CancelIn(Reason):
    immediate: bool = False


def _actor(ctx: Ctx) -> service.Actor:
    return service.Actor(str(ctx.user_id), ctx.email, ctx.ip)


def _owner_emails(db: Session, org_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not org_ids:
        return {}
    rows = db.execute(select(OrgMember.org_id, User.email).join(User, User.id == OrgMember.user_id)
                      .where(OrgMember.org_id.in_(org_ids), OrgMember.role == "owner")).all()
    out: dict[uuid.UUID, str] = {}
    for org_id, email in rows:
        out.setdefault(org_id, email)
    return out


def _org_names(db: Session, org_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not org_ids:
        return {}
    return dict(db.execute(select(Org.id, Org.name).where(Org.id.in_(org_ids))).all())  # type: ignore[arg-type]


@router.get("/overview")
def overview(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=30)
    subs = db.execute(select(Subscription).where(Subscription.status.in_(entitlements.CURRENT))).scalars().all()
    grace = flags.setting(db, "billing.grace_days")
    mrr: Counter[str] = Counter()
    by_status: Counter[str] = Counter()
    paying: Counter[str] = Counter()
    for s in subs:
        by_status[s.status] += 1
        if s.status == "trialing" or entitlements.plan_in_force(s, now, grace) == "free":
            continue
        p = BY_CODE.get(s.plan_code)
        if p is None:
            continue
        amount = p.price(s.interval, s.currency) if s.currency in p.prices else 0
        mrr[s.currency] += amount if s.interval == "month" else round(amount / 12)
        paying[s.plan_code] += 1
    orgs_total = int(db.execute(select(func.count()).select_from(Org)).scalar_one())
    mix = {p.code: 0 for p in PLANS}
    for s in subs:
        code = entitlements.plan_in_force(s, now, grace)
        mix[code] = mix.get(code, 0) + (1 if code != "free" else 0)
    mix["free"] = orgs_total - sum(v for k, v in mix.items() if k != "free")

    def total(*where: Any, col: Any = Invoice.total_minor) -> int:
        return int(db.execute(select(func.coalesce(func.sum(col), 0)).where(Invoice.currency == "INR", *where)
                              ).scalar_one())

    paid30 = (Invoice.paid_at >= since, Invoice.status.in_(("paid", "partially_refunded", "refunded")))
    refunds30 = int(db.execute(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
        Refund.status == "processed", Refund.decided_at >= since, Refund.currency == "INR")).scalar_one())
    ended30 = db.execute(select(Subscription.cancel_reason, func.count()).where(
        Subscription.ended_at >= since, Subscription.status == "cancelled").group_by(Subscription.cancel_reason)).all()
    pending_refunds = int(db.execute(select(func.count()).select_from(Refund).where(
        Refund.status == "pending_approval")).scalar_one())
    return {
        "currency": "INR",
        "mrr_minor": mrr.get("INR", 0), "arr_minor": mrr.get("INR", 0) * 12,
        "mrr_by_currency": dict(mrr),
        "paying_subscriptions": sum(paying.values()), "paying_by_plan": dict(paying),
        "status_counts": dict(by_status), "plan_mix": mix, "organisations": orgs_total,
        "last_30_days": {
            "collected_minor": total(*paid30), "taxable_minor": total(*paid30, col=Invoice.taxable_minor),
            "gst_minor": total(*paid30, col=Invoice.cgst_minor) + total(*paid30, col=Invoice.sgst_minor)
            + total(*paid30, col=Invoice.igst_minor),
            "refunded_minor": refunds30, "churned": {str(k or "unknown"): int(v) for k, v in ended30},
        },
        "outstanding_minor": total(Invoice.status == "open", Invoice.provider_order_id.is_not(None)),
        "past_due": by_status.get("past_due", 0), "refunds_awaiting_approval": pending_refunds,
        "provider": get_provider().info().__dict__,
    }


@router.get("/subscriptions")
def subscriptions(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
                  status: str = Query("", max_length=16), plan: str = Query("", max_length=32),
                  limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    stmt = select(Subscription).where(Subscription.status != "expired")
    if status:
        stmt = stmt.where(Subscription.status == status)
    if plan:
        stmt = stmt.where(Subscription.plan_code == plan)
    rows = db.execute(stmt.order_by(Subscription.created_at.desc()).limit(limit)).scalars().all()
    orgs = {r.org_id for r in rows}
    names, owners = _org_names(db, orgs), _owner_emails(db, orgs)
    return [(service.subscription_public(r) or {}) | {"org_id": str(r.org_id), "org_name": names.get(r.org_id),
                                                       "owner_email": owners.get(r.org_id)} for r in rows]


@router.post("/subscriptions/{sub_id}/cancel")
def cancel_subscription(sub_id: uuid.UUID, body: CancelIn, ctx: Ctx = Depends(require_admin_mfa),
                        db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    sub = db.get(Subscription, sub_id)
    if sub is None or sub.status not in entitlements.CURRENT:
        raise HTTPException(404, "No current subscription with that id")
    before = service.subscription_public(sub)
    out = service.cancel(db, sub, _actor(ctx), immediate=body.immediate, reason="cancelled_by_admin")
    admin_audit(db, ctx, "admin.subscription_cancelled", "subscription", sub.id, org_id=sub.org_id,
                reason=body.reason, before={"status": (before or {}).get("status")},
                after={"status": sub.status, "cancel_at_period_end": sub.cancel_at_period_end})
    db.commit()
    return out


@router.get("/invoices")
def invoices(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
             status: str = Query("", max_length=20), q: str = Query("", max_length=60),
             limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    stmt = select(Invoice).where(Invoice.status != "void")
    if status:
        stmt = stmt.where(Invoice.status == status)
    if q:
        stmt = stmt.where(or_(Invoice.invoice_no.ilike(f"%{q}%"), Invoice.provider_payment_id == q,
                              Invoice.provider_order_id == q))
    rows = db.execute(stmt.order_by(Invoice.created_at.desc()).limit(limit)).scalars().all()
    names = _org_names(db, {r.org_id for r in rows})
    return [service.invoice_public(r) | {"org_id": str(r.org_id), "org_name": names.get(r.org_id),
                                         "refundable_minor": r.total_minor - r.refunded_minor
                                         if r.status in ("paid", "partially_refunded") else 0} for r in rows]


@router.post("/invoices/{invoice_id}/refund", status_code=201)
def refund(invoice_id: uuid.UUID, body: RefundIn, ctx: Ctx = Depends(require_admin_mfa),
           db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    r = service.request_refund(db, inv, body.amount_minor, body.reason, _actor(ctx))
    db.commit()
    return service.refund_public(r, inv)


@router.get("/refunds")
def refunds(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
            status: str = Query("", max_length=20)) -> list[dict[str, Any]]:
    stmt = select(Refund, Invoice).join(Invoice, Invoice.id == Refund.invoice_id)
    if status:
        stmt = stmt.where(Refund.status == status)
    return [service.refund_public(r, i) for r, i in db.execute(stmt.order_by(Refund.created_at.desc()).limit(200))]


def _decide(refund_id: uuid.UUID, approve: bool, body: Reason, ctx: Ctx, db: Session) -> dict[str, Any]:
    r = db.get(Refund, refund_id)
    if r is None:
        raise HTTPException(404, "Refund not found")
    r = service.approve_refund(db, r, _actor(ctx), approve=approve)
    admin_audit(db, ctx, "admin.refund_approved" if approve else "admin.refund_rejected", "refund", r.id,
                org_id=r.org_id, reason=body.reason, after={"status": r.status})
    db.commit()
    return service.refund_public(r, db.get(Invoice, r.invoice_id))


@router.post("/refunds/{refund_id}/approve")
def approve(refund_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
            db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    return _decide(refund_id, True, body, ctx, db)


@router.post("/refunds/{refund_id}/reject")
def reject(refund_id: uuid.UUID, body: Reason, ctx: Ctx = Depends(require_admin_mfa),
           db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    return _decide(refund_id, False, body, ctx, db)


@router.post("/run-cycle", summary="Run renewals, trial conversions, dunning and expiries now")
def run_cycle(body: Reason, ctx: Ctx = Depends(require_admin_mfa),
              db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    counts = service.run_cycle(db)
    admin_audit(db, ctx, "admin.billing_cycle_run", reason=body.reason, result=counts)
    db.commit()
    return {"result": counts, "ran_at": iso(utcnow())}


@router.get("/webhooks")
def webhooks(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session),
             limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
    rows = db.execute(select(WebhookEvent).order_by(WebhookEvent.received_at.desc()).limit(limit)).scalars()
    return [{"id": str(w.id), "provider": w.provider, "event_id": w.event_id, "event_type": w.event_type,
             "status": w.status, "detail": w.detail, "org_id": str(w.org_id) if w.org_id else None,
             "received_at": iso(w.received_at)} for w in rows]
