"""Super-admin console API (Phase 11), role ``admin`` only.

Sub-routers: users, billing, platform (config, flags, settings), system monitoring, security and audit. They use
a tenancy-bypassing session by design; mutations need an MFA-verified admin session and a reason, and every
mutation and sensitive read is written to the hash-chained audit log (see ``common.py``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.deps import ADMIN, Ctx, get_privileged_session, require
from ..audit.models import AuditLog
from ..backtest.models import BacktestRun
from ..identity.models import Org, User
from ..paper.models import PaperAccount, PaperDeployment
from ..strategy.models import Strategy
from . import billing, platform, risk, security, system, users

router = APIRouter(prefix="/admin", tags=["admin"])
for _sub in (users.router, billing.router, platform.router, system.router, security.router, risk.router):
    router.include_router(_sub)


@router.get("/stats")
def stats(ctx: Ctx = Depends(require(ADMIN)), db: Session = Depends(get_privileged_session)) -> dict[str, Any]:
    def count(model: Any, *where: Any) -> int:
        return int(db.execute(select(func.count()).select_from(model).where(*where)).scalar_one())

    return {
        "users": count(User),
        "orgs": count(Org),
        "mfa_enrolled_users": count(User, User.mfa_enrolled.is_(True)),
        "strategies": count(Strategy, Strategy.archived_at.is_(None)),
        "backtests": count(BacktestRun),
        "backtests_failed": count(BacktestRun, BacktestRun.status == "failed"),
        "paper_accounts": count(PaperAccount),
        "paper_deployments_running": count(PaperDeployment, PaperDeployment.status == "running"),
        "audit_events": count(AuditLog),
        "users_suspended": count(User, User.is_active.is_(False)),
        "live_trading_enabled": "false",
        "market_data": "synthetic",
    }
