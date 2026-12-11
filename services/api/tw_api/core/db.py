"""Database engine, session factory, base model and tenancy enforcement.

Tenancy (fail-closed):
* Every tenant-owned model inherits ``TenantScoped`` (an ``org_id`` column).
* Each request session carries ``session.info["org_id"]``. A ``do_orm_execute``
  hook adds ``WHERE org_id = :org`` to every ORM SELECT/UPDATE/DELETE that
  touches a TenantScoped entity (``with_loader_criteria``). With no org in the
  session the criterion is ``org_id IS NULL`` -> no rows: queries fail closed.
* A ``before_flush`` hook stamps ``org_id`` on new rows and refuses writes
  whose ``org_id`` differs from the session's org.
* Only explicitly privileged sessions (``bypass_tenancy=True``: auth flows,
  platform admin, seeding) skip the filter.
Postgres Row-Level Security is the planned second layer (see README gaps).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Uuid, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker, with_loader_criteria
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator

from .config import get_settings
from .ids import uuid7


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC datetimes on every backend (SQLite drops tzinfo)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime not allowed")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, dict[str, Any]: JSONType, list[Any]: JSONType}


class TenantScoped:
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, nullable=False)


class TenancyViolation(RuntimeError):
    pass


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid7)


@event.listens_for(Session, "do_orm_execute")
def _tenant_filter(state: Any) -> None:
    if state.session.info.get("bypass_tenancy"):
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.is_select and (state.is_column_load or state.is_relationship_load):
        return
    org = state.session.info.get("org_id")
    state.statement = state.statement.options(
        with_loader_criteria(TenantScoped, lambda cls: cls.org_id == org, include_aliases=True)
    )


@event.listens_for(Session, "before_flush")
def _tenant_stamp(session: Session, flush_context: Any, instances: Any) -> None:
    if session.info.get("bypass_tenancy"):
        return
    org = session.info.get("org_id")
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, TenantScoped):
            if org is None:
                raise TenancyViolation("write to tenant data without an org context")
            if obj.org_id is None:
                obj.org_id = org
            elif obj.org_id != org:
                raise TenancyViolation("cross-tenant write blocked")
    for obj in session.deleted:
        if isinstance(obj, TenantScoped) and obj.org_id != org:
            raise TenancyViolation("cross-tenant delete blocked")


_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kw: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kw["poolclass"] = StaticPool
        eng = create_engine(url, **kw)

        @event.listens_for(eng, "connect")
        def _fk_on(dbapi_conn: Any, _: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return eng
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)


def init_engine(url: str | None = None) -> Engine:
    global _engine, _factory
    _engine = make_engine(url or get_settings().database_url)
    _factory = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=True)
    return _engine


def get_engine() -> Engine:
    return _engine or init_engine()


def new_session(*, org_id: uuid.UUID | None = None, bypass_tenancy: bool = False) -> Session:
    if _factory is None:
        init_engine()
    assert _factory is not None
    s = _factory()
    s.info["org_id"] = org_id
    s.info["bypass_tenancy"] = bypass_tenancy
    return s


def get_db() -> Iterator[Session]:
    s = new_session()
    try:
        yield s
    finally:
        s.close()


def create_all() -> None:
    from .. import models  # noqa: F401  (register mappers)

    Base.metadata.create_all(get_engine())
