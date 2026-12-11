"""Execution tables (Phase 7): execution accounts, live deployments, orders, order events, executions, risk limits
and kill switches.

``orders`` / ``order_events`` / ``executions`` are the OMS's durable state (append-only events, 5-year retention
per docs/04). ``risk_limits`` and ``kill_switches`` hold platform-wide rows, so they are not tenant-scoped: every
query on them filters by organisation / user explicitly.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, TenantScoped, utcnow, uuid_pk

MONEY = Numeric(20, 6)


class ExecutionAccount(TenantScoped, Base):
    """Where orders go. ``kind='sandbox'`` executes against the in-process SandboxBroker; ``kind='broker'`` (a linked
    real-broker account) cannot be created while the regulatory gate is closed."""

    __tablename__ = "execution_accounts"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="sandbox")  # sandbox | broker
    broker: Mapped[str] = mapped_column(String(32), default="sandbox")
    broker_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("broker_accounts.id"), default=None)
    label: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | closed
    starting_cash: Mapped[Decimal] = mapped_column(MONEY)
    event_seq: Mapped[int] = mapped_column(Integer, default=0)  # last order-update stream sequence applied
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LiveDeployment(TenantScoped, Base):
    __tablename__ = "live_deployments"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("execution_accounts.id"), index=True)
    strategy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("strategies.id"), index=True)
    strategy_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("strategy_versions.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    symbol: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16), default="sandbox")  # sandbox | live
    # exchange algo ID once issued (C-ALGOID); sandbox uses a generic tag. Every order carries it.
    algo_tag: Mapped[str] = mapped_column(String(32), default="TW-SANDBOX")
    status: Mapped[str] = mapped_column(String(16), default="armed")  # armed | disarmed | stopped
    risk_limits: Mapped[dict[str, Any]] = mapped_column(default=dict)  # deployment layer (may only tighten)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    armed_at: Mapped[datetime | None] = mapped_column(default=None)
    disarmed_at: Mapped[datetime | None] = mapped_column(default=None)
    status_reason: Mapped[str | None] = mapped_column(String(200), default=None)
    stopped_at: Mapped[datetime | None] = mapped_column(default=None)


class OrderRow(TenantScoped, Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("account_id", "client_order_id", name="uq_orders_account_client_order_id"),
        Index("ix_orders_account_state", "account_id", "state"),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("execution_accounts.id"))
    deployment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("live_deployments.id"), index=True,
                                                            default=None)
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    client_order_id: Mapped[str] = mapped_column(String(32))  # idempotency key
    broker_order_id: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    order_type: Mapped[str] = mapped_column(String(8))
    product: Mapped[str] = mapped_column(String(8))
    limit_price: Mapped[Decimal | None] = mapped_column(MONEY, default=None)
    trigger_price: Mapped[Decimal | None] = mapped_column(MONEY, default=None)
    algo_tag: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16), default="manual")
    state: Mapped[str] = mapped_column(String(20))
    filled_qty: Mapped[int] = mapped_column(Integer, default=0)
    avg_fill_price: Mapped[Decimal | None] = mapped_column(MONEY, default=None)
    reject_reason: Mapped[str | None] = mapped_column(String(200), default=None)
    needs_reconcile: Mapped[bool] = mapped_column(Boolean, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(default=None)


class OrderEventRow(TenantScoped, Base):
    __tablename__ = "order_events"
    __table_args__ = (UniqueConstraint("order_id", "seq", name="uq_order_events_order_seq"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("orders.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column()
    from_state: Mapped[str | None] = mapped_column(String(20), default=None)
    to_state: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class ExecutionRow(TenantScoped, Base):
    __tablename__ = "executions"
    __table_args__ = (UniqueConstraint("account_id", "exec_id", name="uq_executions_account_exec"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    exec_id: Mapped[str] = mapped_column(String(96))
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("orders.id"), index=True)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("execution_accounts.id"), index=True)
    deployment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(MONEY)
    ts: Mapped[datetime] = mapped_column()


class RiskLimitRow(Base):
    """Risk limits per layer: platform (admin), org (admin), user (the user). Not tenant-scoped (platform row)."""

    __tablename__ = "risk_limits"
    __table_args__ = (UniqueConstraint("scope", "target_id", name="uq_risk_limits_scope_target"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    scope: Mapped[str] = mapped_column(String(16))  # platform | org | user
    target_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, default=None)
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_by: Mapped[str | None] = mapped_column(String(320), default=None)
    reason: Mapped[str | None] = mapped_column(String(300), default=None)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class KillSwitchRow(Base):
    """Engaged kill switches. Release of an admin-engaged (or platform) switch needs two different admins."""

    __tablename__ = "kill_switches"
    __table_args__ = (Index("ix_kill_switches_status_scope", "status", "scope"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    scope: Mapped[str] = mapped_column(String(16))  # deployment | strategy | account | user | org | platform
    target_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, default=None)  # None for platform
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | release_pending | released
    reason: Mapped[str] = mapped_column(String(300))
    engaged_by: Mapped[str] = mapped_column(String(64))
    engaged_by_email: Mapped[str | None] = mapped_column(String(320), default=None)
    engaged_by_role: Mapped[str] = mapped_column(String(16))  # user | admin
    engaged_at: Mapped[datetime] = mapped_column(default=utcnow)
    report: Mapped[dict[str, Any]] = mapped_column(default=dict)
    release_requested_by: Mapped[str | None] = mapped_column(String(64), default=None)
    release_requested_email: Mapped[str | None] = mapped_column(String(320), default=None)
    release_requested_at: Mapped[datetime | None] = mapped_column(default=None)
    release_reason: Mapped[str | None] = mapped_column(Text, default=None)
    released_by: Mapped[str | None] = mapped_column(String(64), default=None)
    released_by_email: Mapped[str | None] = mapped_column(String(320), default=None)
    released_at: Mapped[datetime | None] = mapped_column(default=None)
