"""Paper-trading tables. Physically separate from any live trading data:
no foreign keys to live tables, and no broker identifiers anywhere."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, ForeignKey, Integer, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, TenantScoped, utcnow, uuid_pk

MONEY = Numeric(20, 6)


class PaperAccount(TenantScoped, Base):
    __tablename__ = "paper_accounts"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(120))
    virtual_capital: Mapped[Decimal] = mapped_column(MONEY)
    cash: Mapped[Decimal] = mapped_column(MONEY)
    realized_pnl: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    total_charges: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    reset_at: Mapped[datetime | None] = mapped_column(default=None)


class PaperDeployment(TenantScoped, Base):
    __tablename__ = "paper_deployments"
    id: Mapped[uuid.UUID] = uuid_pk()
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("paper_accounts.id"), index=True)
    strategy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("strategies.id"))
    strategy_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("strategy_versions.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str] = mapped_column(String(8))
    charges_model: Mapped[str] = mapped_column(String(40))
    slippage_bps: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="running")
    data_start: Mapped[date] = mapped_column(Date)  # warm-up window start (fixed => deterministic indicators)
    sim_start: Mapped[datetime] = mapped_column()
    cursor_ts: Mapped[datetime | None] = mapped_column(default=None)  # open time of the last processed bar
    last_price: Mapped[Decimal | None] = mapped_column(MONEY, default=None)
    state: Mapped[dict[str, Any]] = mapped_column(default=dict)
    bars_processed: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    stopped_at: Mapped[datetime | None] = mapped_column(default=None)


class PaperOrder(TenantScoped, Base):
    """A simulated order and its (single) simulated fill."""

    __tablename__ = "paper_orders"
    id: Mapped[uuid.UUID] = uuid_pk()
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("paper_accounts.id"), index=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("paper_deployments.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(MONEY)
    order_type: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="filled")
    reason: Mapped[str] = mapped_column(String(40))
    position_id: Mapped[int] = mapped_column(Integer)
    charges: Mapped[Decimal] = mapped_column(MONEY)
    charges_detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    fill_ts: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
