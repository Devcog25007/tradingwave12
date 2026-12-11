"""billing-svc tables (Phase 10).

Money columns are integers in minor units (paise for INR). An organisation has at most one *current*
subscription (status trialing / active / past_due); ended subscriptions stay for history. With no current
subscription the organisation is on the Free plan.

Invoices carry their GST breakdown and supplier/customer snapshot, so a later change to the billing profile or
supplier details never rewrites an issued invoice. A tax invoice number is assigned only when an invoice is paid,
from a per-financial-year counter, so the series has no gaps from abandoned checkouts.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, TenantScoped, utcnow, uuid_pk

MINOR = BigInteger


class Plan(Base):
    __tablename__ = "billing_plans"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    rank: Mapped[int] = mapped_column(Integer)
    tagline: Mapped[str] = mapped_column(String(200), default="")
    prices: Mapped[dict[str, Any]] = mapped_column(default=dict)
    entitlements: Mapped[dict[str, Any]] = mapped_column(default=dict)
    highlights: Mapped[list[Any]] = mapped_column(default=list)
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    contact_sales: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class BillingProfile(TenantScoped, Base):
    """Who is invoiced: legal name, GSTIN (B2B), state for place of supply, currency."""

    __tablename__ = "billing_profiles"
    __table_args__ = (UniqueConstraint("org_id", name="uq_billing_profiles_org"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    legal_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(20), default=None)
    gstin: Mapped[str | None] = mapped_column(String(15), default=None)
    address: Mapped[str | None] = mapped_column(String(400), default=None)
    state_code: Mapped[str | None] = mapped_column(String(2), default=None)
    country_code: Mapped[str] = mapped_column(String(2), default="IN")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    provider_customer_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    trial_used: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class Subscription(TenantScoped, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (Index("ix_subscriptions_status_period", "status", "current_period_end"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    plan_code: Mapped[str] = mapped_column(String(32), ForeignKey("billing_plans.code"))
    interval: Mapped[str] = mapped_column(String(8))  # month | year
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    # pending (awaiting first payment) | trialing | active | past_due | cancelled | expired
    status: Mapped[str] = mapped_column(String(16), index=True)
    current_period_start: Mapped[datetime | None] = mapped_column(default=None)
    current_period_end: Mapped[datetime | None] = mapped_column(default=None)
    trial_end: Mapped[datetime | None] = mapped_column(default=None)
    grace_until: Mapped[datetime | None] = mapped_column(default=None)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    pending_plan_code: Mapped[str | None] = mapped_column(String(32), default=None)
    pending_interval: Mapped[str | None] = mapped_column(String(8), default=None)
    credit_minor: Mapped[int] = mapped_column(MINOR, default=0)  # proration credit carried to the next invoice
    mandate_ref: Mapped[str | None] = mapped_column(String(64), default=None)  # provider token for recurring charges
    provider: Mapped[str] = mapped_column(String(16))
    cancel_reason: Mapped[str | None] = mapped_column(String(40), default=None)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)


class Invoice(TenantScoped, Base):
    __tablename__ = "invoices"
    __table_args__ = (Index("ix_invoices_org_created", "org_id", "created_at"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    subscription_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("subscriptions.id"), index=True)
    invoice_no: Mapped[str | None] = mapped_column(String(32), unique=True, default=None)
    financial_year: Mapped[str | None] = mapped_column(String(7), default=None)
    # signup | trial_conversion | renewal | proration
    kind: Mapped[str] = mapped_column(String(20))
    # open | paid | void | refunded | partially_refunded
    status: Mapped[str] = mapped_column(String(20), index=True)
    plan_code: Mapped[str] = mapped_column(String(32))
    interval: Mapped[str] = mapped_column(String(8))
    period_start: Mapped[datetime | None] = mapped_column(default=None)
    period_end: Mapped[datetime | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    lines: Mapped[list[Any]] = mapped_column(default=list)  # [{description, sac, amount_minor}]
    subtotal_minor: Mapped[int] = mapped_column(MINOR)
    credit_applied_minor: Mapped[int] = mapped_column(MINOR, default=0)
    taxable_minor: Mapped[int] = mapped_column(MINOR)
    cgst_minor: Mapped[int] = mapped_column(MINOR, default=0)
    sgst_minor: Mapped[int] = mapped_column(MINOR, default=0)
    igst_minor: Mapped[int] = mapped_column(MINOR, default=0)
    total_minor: Mapped[int] = mapped_column(MINOR)
    refunded_minor: Mapped[int] = mapped_column(MINOR, default=0)
    tax_regime: Mapped[str] = mapped_column(String(16))
    sac_code: Mapped[str] = mapped_column(String(8))
    place_of_supply: Mapped[str | None] = mapped_column(String(2), default=None)
    customer: Mapped[dict[str, Any]] = mapped_column(default=dict)  # snapshot of the billing profile
    supplier: Mapped[dict[str, Any]] = mapped_column(default=dict)
    provider: Mapped[str] = mapped_column(String(16))
    provider_order_id: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    provider_payment_id: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    payment_method: Mapped[str | None] = mapped_column(String(24), default=None)
    last_payment_error: Mapped[str | None] = mapped_column(String(300), default=None)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    paid_at: Mapped[datetime | None] = mapped_column(default=None)
    voided_at: Mapped[datetime | None] = mapped_column(default=None)


class DocumentSequence(Base):
    """Gapless counters per financial year: ``invoice:2026-27``, ``credit_note:2026-27``."""

    __tablename__ = "billing_sequences"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, default=0)


class Refund(TenantScoped, Base):
    __tablename__ = "billing_refunds"
    id: Mapped[uuid.UUID] = uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id"), index=True)
    amount_minor: Mapped[int] = mapped_column(MINOR)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    reason: Mapped[str] = mapped_column(String(300))
    # pending_approval | processing | processed | failed | rejected
    status: Mapped[str] = mapped_column(String(20), index=True)
    credit_note_no: Mapped[str | None] = mapped_column(String(32), unique=True, default=None)
    provider_refund_id: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    requested_by: Mapped[str] = mapped_column(String(320))
    approved_by: Mapped[str | None] = mapped_column(String(320), default=None)
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class WebhookEvent(Base):
    """Every accepted provider webhook, keyed by the provider's event id (idempotency)."""

    __tablename__ = "billing_webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_billing_webhook_event"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    provider: Mapped[str] = mapped_column(String(16))
    event_id: Mapped[str] = mapped_column(String(80))
    event_type: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16))  # processed | ignored | failed
    detail: Mapped[str | None] = mapped_column(String(300), default=None)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    received_at: Mapped[datetime] = mapped_column(default=utcnow)
