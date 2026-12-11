"""TradingWave API — Phase-1 modular monolith.

Each router maps to a future deployable service (identity-svc, strategy-svc,
backtest-orchestrator, market-data-svc, paper-engine, broker-gateway,
waveai-svc, audit-svc, admin). They share one process and database today and
communicate only through their own tables + wave-core, so they can be split
along these lines without rewriting the domain code.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from wave_core import ENGINE_VERSION

from . import __version__
from .core.config import Settings, get_settings
from .core.db import TenancyViolation, create_all, get_engine, init_engine, new_session
from .core.ratelimit import RateLimitMiddleware
from .modules.admin.router import router as admin_router
from .modules.ai.gateway import gateway as ai_gateway
from .modules.ai.router import router as ai_router
from .modules.audit.router import router as audit_router
from .modules.backtest.router import router as backtest_router
from .modules.billing.router import router as billing_router
from .modules.billing.service import seed_plans
from .modules.brokers.router import router as brokers_router
from .modules.execution.router import router as execution_router
from .modules.identity.router import router as identity_router
from .modules.market_data.router import router as market_data_router
from .modules.paper.router import router as paper_router
from .modules.strategy.router import router as strategy_router

log = logging.getLogger("tw_api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    init_engine(settings.database_url)
    if settings.auto_create_schema:
        create_all()
        with new_session(bypass_tenancy=True) as db:
            seed_plans(db)
            db.commit()

    app = FastAPI(
        title="TradingWave API",
        version=__version__,
        description=(
            "Market data is **synthetic**; broker accounts (Angel One) link **read-only**; the execution engine "
            "(OMS, risk, kill switch) runs against a **sandbox broker only**; real-broker trading is **disabled** "
            "(403) pending the regulatory gate; "
            "WaveAI agents use an LLM only when a provider key is configured server-side, otherwise rule-based; "
            "AI tools are read-only except confirmed drafts, backtests and paper deployments."
        ),
        openapi_url=f"{settings.api_prefix}/openapi.json",
        docs_url=f"{settings.api_prefix}/docs",
        redoc_url=f"{settings.api_prefix}/redoc",
    )
    app.state.started_at = time.time()
    app.add_middleware(RateLimitMiddleware, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
        expose_headers=["X-Data-Source", "X-Data-Synthetic", "X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
    )

    @app.exception_handler(TenancyViolation)
    async def _tenancy(_: Request, exc: TenancyViolation) -> JSONResponse:
        log.error("tenancy violation: %s", exc)
        return JSONResponse({"detail": "Not found"}, status_code=404)

    def health() -> dict[str, Any]:
        db_ok = True
        try:
            with get_engine().connect() as c:
                c.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "version": __version__,
            "engine": ENGINE_VERSION,
            "db": "ok" if db_ok else "unavailable",
            "env": settings.env,
            "market_data": "synthetic",
            "live_trading": False,
            "execution": "sandbox",
            "broker_accounts": "read-only",
            "ai": "llm" if ai_gateway.configured() else "rule-based",
        }

    app.add_api_route("/health", health, methods=["GET"], tags=["health"], include_in_schema=False)
    app.add_api_route(f"{settings.api_prefix}/health", health, methods=["GET"], tags=["health"])

    for r in (identity_router, strategy_router, market_data_router, backtest_router, paper_router, execution_router,
              brokers_router, ai_router, billing_router, audit_router, admin_router):
        app.include_router(r, prefix=settings.api_prefix)
    return app

