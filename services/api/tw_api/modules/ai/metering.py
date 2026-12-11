"""Per-user and per-org AI metering and daily quotas (FR-AI-005 "credit metering").

Every WaveAI request is counted in ``ai_usage`` (one row per org, user, IST day and engine), including rule-based
answers and refusals, so usage is visible even with no LLM configured. Quotas count requests across engines:

  AI_DAILY_REQUESTS_PER_USER  default 200
  AI_DAILY_REQUESTS_PER_ORG   default 2000
  AI_DAILY_TOKENS_PER_ORG     default 2_000_000 (LLM tokens; rule-based answers use none)
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from wave_core.bars import IST

from ...core.db import utcnow
from ...core.deps import Ctx
from ..billing import entitlements
from ..platform import flags
from .models import AiUsage


def _limit(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def limits() -> dict[str, int]:
    return {
        "requests_per_user_per_day": _limit("AI_DAILY_REQUESTS_PER_USER", 200),
        "requests_per_org_per_day": _limit("AI_DAILY_REQUESTS_PER_ORG", 2000),
        "tokens_per_org_per_day": _limit("AI_DAILY_TOKENS_PER_ORG", 2_000_000),
    }


def today() -> date:
    return datetime.now(IST).date()


def _totals(ctx: Ctx, *, user: bool, since: date) -> dict[str, int]:
    stmt = select(func.coalesce(func.sum(AiUsage.requests), 0), func.coalesce(func.sum(AiUsage.prompt_tokens), 0),
                  func.coalesce(func.sum(AiUsage.completion_tokens), 0), func.coalesce(func.sum(AiUsage.tool_calls), 0),
                  func.coalesce(func.sum(AiUsage.refusals), 0)).where(AiUsage.day >= since)
    if user:
        stmt = stmt.where(AiUsage.user_id == ctx.user_id)
    r, pt, ct, tc, rf = ctx.db.execute(stmt).one()
    return {"requests": int(r), "prompt_tokens": int(pt), "completion_tokens": int(ct), "tool_calls": int(tc),
            "refusals": int(rf)}


def check_quota(ctx: Ctx) -> None:
    """Raise 429 when the user or org has used today's allowance. Org totals are tenant-filtered automatically."""
    if not flags.enabled(ctx.db, "waveai.enabled"):
        raise HTTPException(503, "WaveAI is temporarily switched off by the platform team. Your strategies, backtests "
                                 "and paper deployments are unaffected.")
    entitlements.enforce(ctx, "ai_requests_per_day")
    lim = limits()
    d = today()
    mine, org = _totals(ctx, user=True, since=d), _totals(ctx, user=False, since=d)
    if mine["requests"] >= lim["requests_per_user_per_day"]:
        raise HTTPException(429, "Daily WaveAI request limit reached for your account. It resets at midnight IST.")
    if org["requests"] >= lim["requests_per_org_per_day"]:
        raise HTTPException(429, "Daily WaveAI request limit reached for your organisation. It resets at midnight IST.")
    if org["prompt_tokens"] + org["completion_tokens"] >= lim["tokens_per_org_per_day"]:
        raise HTTPException(429, "Daily WaveAI token allowance reached for your organisation. It resets at midnight IST.")


def record(ctx: Ctx, engine: str, *, usage: dict[str, Any] | None = None, tool_calls: int = 0,
           refused: bool = False) -> None:
    """Add one request to the caller's bucket (inside the caller's transaction)."""
    d = today()
    row = ctx.db.execute(select(AiUsage).where(AiUsage.user_id == ctx.user_id, AiUsage.day == d,
                                               AiUsage.engine == engine[:64])).scalar_one_or_none()
    if row is None:
        row = AiUsage(user_id=ctx.user_id, day=d, engine=engine[:64], requests=0, prompt_tokens=0,
                      completion_tokens=0, tool_calls=0, refusals=0)
        ctx.db.add(row)
    row.requests += 1
    row.prompt_tokens += int((usage or {}).get("prompt_tokens") or 0)
    row.completion_tokens += int((usage or {}).get("completion_tokens") or 0)
    row.tool_calls += tool_calls
    row.refusals += int(refused)
    row.updated_at = utcnow()
    ctx.db.flush()


def summary(ctx: Ctx) -> dict[str, Any]:
    d = today()
    month = d - timedelta(days=29)
    by_engine = ctx.db.execute(
        select(AiUsage.engine, func.sum(AiUsage.requests)).where(AiUsage.day >= month, AiUsage.user_id == ctx.user_id)
        .group_by(AiUsage.engine)).all()
    return {
        "day": d.isoformat(),
        "limits": limits(),
        "user": {"today": _totals(ctx, user=True, since=d), "last_30_days": _totals(ctx, user=True, since=month)},
        "org": {"today": _totals(ctx, user=False, since=d), "last_30_days": _totals(ctx, user=False, since=month)},
        "by_engine_30d": {e: int(n) for e, n in by_engine},
    }
