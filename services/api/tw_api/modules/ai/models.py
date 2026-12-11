"""waveai-svc tables.

``ai_tool_calls`` records every tool invocation an agent makes or proposes. Read tools run immediately
(status ``executed``); write tools are stored as ``proposed`` and run only when the same user confirms them
through ``POST /ai/actions/{id}/confirm`` (status ``confirmed``). Denied calls are kept too (``denied``), so attempts
to reach a forbidden capability are visible. Arguments are stored as the server validated them: the confirm step
executes these stored arguments, never arguments re-sent by the client.

``ai_usage`` meters requests and tokens per user and org per day (FR-AI-005).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, TenantScoped, utcnow, uuid_pk


class AiToolCall(TenantScoped, Base):
    __tablename__ = "ai_tool_calls"
    __table_args__ = (Index("ix_ai_tool_calls_user_status", "user_id", "status"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    agent: Mapped[str] = mapped_column(String(40))
    tool: Mapped[str] = mapped_column(String(64))
    access: Mapped[str] = mapped_column(String(10))  # read | write | denied
    status: Mapped[str] = mapped_column(String(20))  # executed | proposed | confirmed | cancelled | denied | failed | expired
    args: Mapped[dict[str, Any]] = mapped_column(default=dict)
    summary: Mapped[str] = mapped_column(String(300), default="")
    result_ref: Mapped[str | None] = mapped_column(String(80), default=None)  # e.g. "strategy:<id>"
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class AiUsage(TenantScoped, Base):
    __tablename__ = "ai_usage"
    __table_args__ = (UniqueConstraint("org_id", "user_id", "day", "engine", name="uq_ai_usage_bucket"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    engine: Mapped[str] = mapped_column(String(64))  # "rule-based" or "llm:<provider>"
    requests: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    refusals: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
