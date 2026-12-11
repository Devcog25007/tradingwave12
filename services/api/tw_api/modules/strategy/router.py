"""strategy-svc: CRUD, versioning, validation and plain-English preview."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from wave_core import INDICATOR_LIB_VERSION
from wave_core.dsl import SCHEMA_VERSION, content_hash
from wave_core.validator import validate_dsl

from ...core.db import utcnow
from ...core.deps import READ, WRITE, Ctx, require
from ..billing.entitlements import entitled
from .models import Strategy, StrategyVersion

router = APIRouter(prefix="/strategies", tags=["strategy"])


class StrategyIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    folder: str | None = Field(None, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=20)
    dsl: dict[str, Any]
    origin: str = Field("visual", pattern="^(visual|ai|code)$")


class StrategyUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    folder: str | None = Field(None, max_length=200)
    tags: list[str] | None = Field(None, max_length=20)
    dsl: dict[str, Any] | None = None


class ValidateIn(BaseModel):
    dsl: dict[str, Any]


def _invalid(errors: list[str]) -> HTTPException:
    return HTTPException(422, detail="Invalid strategy: " + "; ".join(errors[:5]))


def _validated(dsl: dict[str, Any]) -> dict[str, Any]:
    r = validate_dsl(dsl)
    if not r.valid or r.strategy is None:
        raise _invalid([str(e) for e in r.errors])
    return r.strategy.model_dump(mode="json")


def latest_version(ctx: Ctx, s: Strategy) -> StrategyVersion:
    v = ctx.db.execute(
        select(StrategyVersion).where(StrategyVersion.strategy_id == s.id, StrategyVersion.version_no == s.latest_version)
    ).scalar_one()
    return v


def get_strategy(ctx: Ctx, strategy_id: uuid.UUID) -> Strategy:
    s = ctx.db.execute(
        select(Strategy).where(Strategy.id == strategy_id, Strategy.archived_at.is_(None))
    ).scalar_one_or_none()
    if s is None:  # also the answer for other tenants' ids: never reveal existence
        raise HTTPException(404, "Strategy not found")
    return s


def to_public(ctx: Ctx, s: Strategy, v: StrategyVersion | None = None) -> dict[str, Any]:
    v = v or latest_version(ctx, s)
    return {
        "id": str(s.id),
        "name": s.name,
        "folder": s.folder,
        "tags": list(s.tags or []),
        "latest_version": s.latest_version,
        "dsl": v.dsl,
        "content_hash": v.content_hash,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
    }


def _add_version(ctx: Ctx, s: Strategy, dsl: dict[str, Any], no: int, origin: str) -> StrategyVersion:
    v = StrategyVersion(
        strategy_id=s.id, version_no=no, dsl_schema_version=SCHEMA_VERSION, dsl=dsl, content_hash=content_hash(dsl),
        indicator_lib_version=INDICATOR_LIB_VERSION, origin=origin, created_by=ctx.user_id,
    )
    ctx.db.add(v)
    return v


@router.post("/validate")
def validate(body: ValidateIn, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return validate_dsl(body.dsl).to_dict()


@router.get("")
def list_strategies(
    ctx: Ctx = Depends(require(READ)),
    folder: str | None = None,
    tag: str | None = None,
    q: str | None = Query(None, max_length=100),
) -> list[dict[str, Any]]:
    stmt = select(Strategy).where(Strategy.archived_at.is_(None)).order_by(Strategy.updated_at.desc())
    if folder is not None:
        stmt = stmt.where(Strategy.folder == folder)
    rows = list(ctx.db.execute(stmt).scalars())
    if tag:
        rows = [r for r in rows if tag in (r.tags or [])]
    if q:
        rows = [r for r in rows if q.lower() in r.name.lower()]
    return [to_public(ctx, r) for r in rows]


@router.post("", status_code=201)
def create_strategy(body: StrategyIn, ctx: Ctx = Depends(entitled("strategies"))) -> dict[str, Any]:
    dsl = _validated(body.dsl)
    s = Strategy(name=(body.name or dsl["name"]).strip(), folder=body.folder, tags=sorted(set(body.tags)),
                 latest_version=1, created_by=ctx.user_id)
    ctx.db.add(s)
    ctx.db.flush()
    v = _add_version(ctx, s, dsl, 1, body.origin)
    ctx.db.flush()
    ctx.audit("strategy.create", "strategy", s.id, version=1, content_hash=v.content_hash)
    ctx.db.commit()
    return to_public(ctx, s, v)


@router.get("/{strategy_id}")
def get_one(strategy_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return to_public(ctx, get_strategy(ctx, strategy_id))


@router.put("/{strategy_id}")
def update_strategy(strategy_id: uuid.UUID, body: StrategyUpdate, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    s = get_strategy(ctx, strategy_id)
    changes: dict[str, Any] = {}
    if body.name is not None and body.name.strip() != s.name:
        s.name, changes["name"] = body.name.strip(), body.name.strip()
    if body.folder is not None and body.folder != s.folder:
        s.folder, changes["folder"] = body.folder or None, body.folder
    if body.tags is not None:
        s.tags, changes["tags"] = sorted(set(body.tags)), sorted(set(body.tags))
    v = latest_version(ctx, s)
    if body.dsl is not None:
        dsl = _validated(body.dsl)
        if content_hash(dsl) != v.content_hash:
            s.latest_version += 1
            v = _add_version(ctx, s, dsl, s.latest_version, "visual")
            changes["version"] = s.latest_version
    if changes:
        s.updated_at = utcnow()
        ctx.db.flush()
        ctx.audit("strategy.update", "strategy", s.id, **changes)
    ctx.db.commit()
    return to_public(ctx, s, v)


@router.delete("/{strategy_id}")
def delete_strategy(strategy_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> JSONResponse:
    s = get_strategy(ctx, strategy_id)
    s.archived_at = utcnow()  # soft delete: versions stay for audit/backtest history
    ctx.audit("strategy.archive", "strategy", s.id)
    ctx.db.commit()
    return JSONResponse({"id": str(s.id), "archived": True})


@router.post("/{strategy_id}/duplicate", status_code=201)
def duplicate(strategy_id: uuid.UUID, ctx: Ctx = Depends(entitled("strategies"))) -> dict[str, Any]:
    src = get_strategy(ctx, strategy_id)
    sv = latest_version(ctx, src)
    s = Strategy(name=f"{src.name} (copy)"[:200], folder=src.folder, tags=list(src.tags or []), latest_version=1,
                 created_by=ctx.user_id)
    ctx.db.add(s)
    ctx.db.flush()
    v = _add_version(ctx, s, dict(sv.dsl), 1, sv.origin)
    ctx.db.flush()
    ctx.audit("strategy.duplicate", "strategy", s.id, source=str(src.id), source_version=sv.version_no)
    ctx.db.commit()
    return to_public(ctx, s, v)


@router.get("/{strategy_id}/versions")
def versions(strategy_id: uuid.UUID, ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    s = get_strategy(ctx, strategy_id)
    rows = ctx.db.execute(
        select(StrategyVersion).where(StrategyVersion.strategy_id == s.id).order_by(StrategyVersion.version_no.desc())
    ).scalars()
    return [
        {
            "id": str(v.id),
            "version": v.version_no,
            "version_no": v.version_no,
            "content_hash": v.content_hash,
            "dsl_schema_version": v.dsl_schema_version,
            "indicator_lib_version": v.indicator_lib_version,
            "origin": v.origin,
            "dsl": v.dsl,
            "created_at": v.created_at.isoformat(),
        }
        for v in rows
    ]
