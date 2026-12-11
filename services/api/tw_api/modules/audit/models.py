"""Append-only, hash-chained audit log.

row_hash = SHA256(prev_hash || canonical_json(row fields)). One global chain,
so deleting or editing any row (any tenant) breaks verification. UPDATE and
DELETE are blocked in the ORM here and by a trigger in Postgres (migration).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Integer, String, Uuid, event
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, utcnow

SEQ_TYPE = BigInteger().with_variant(Integer, "sqlite")  # SQLite autoincrement needs INTEGER PRIMARY KEY


class AuditLog(Base):
    __tablename__ = "audit_log"
    seq: Mapped[int] = mapped_column(SEQ_TYPE, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, default=None)
    actor: Mapped[str] = mapped_column(String(64))
    actor_email: Mapped[str | None] = mapped_column(String(320), default=None)
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity: Mapped[str | None] = mapped_column(String(80), default=None)
    entity_id: Mapped[str | None] = mapped_column(String(64), default=None)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    ip: Mapped[str | None] = mapped_column(String(64), default=None)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    prev_hash: Mapped[str] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64), unique=True)


@event.listens_for(AuditLog, "before_update")
def _no_update(mapper: Any, conn: Any, target: AuditLog) -> None:
    raise RuntimeError("audit_log is append-only")


@event.listens_for(AuditLog, "before_delete")
def _no_delete(mapper: Any, conn: Any, target: AuditLog) -> None:
    raise RuntimeError("audit_log is append-only")
