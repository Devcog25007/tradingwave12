"""broker-gateway tables. Credentials and sessions are stored only as sealed blobs
(``core/vault.py``); no plaintext API key, PIN, TOTP secret or token ever hits a column."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, LargeBinary, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, TenantScoped, utcnow, uuid_pk


class BrokerAccount(TenantScoped, Base):
    __tablename__ = "broker_accounts"
    __table_args__ = (Index("ix_broker_accounts_user_broker", "user_id", "broker"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    broker: Mapped[str] = mapped_column(String(32))
    client_code_hint: Mapped[str] = mapped_column(String(32))  # masked, e.g. "A1***56"
    label: Mapped[str | None] = mapped_column(String(120), default=None)
    # linked | session_expired | auth_failed | unlinked
    status: Mapped[str] = mapped_column(String(20), default="linked")
    secrets_blob: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # api key, client code, [pin, totp secret]
    session_blob: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # jwt / refresh / feed tokens
    key_id: Mapped[str | None] = mapped_column(String(64), default=None)
    stores_login_secrets: Mapped[bool] = mapped_column(Boolean, default=False)
    session_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_auth_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    unlinked_at: Mapped[datetime | None] = mapped_column(default=None)
