"""The real-broker live gate.

A request that would send orders to a real broker (creating a ``kind='broker'`` execution account, or a deployment
with ``mode='live'``) is checked against every gate below and answered **403** — audited as ``live.blocked`` — unless
all of them pass. In this build they cannot all pass: ``REGULATORY_GATE_CLEARED`` is a code constant that changes
only through a reviewed release after the items in docs/05 §10 are closed (legal opinion, empanelment / operating
route, algo IDs, pen test, exchange mock session), and no real-broker execution path is wired at all.
Compliance status of every item: pending legal review.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session
from wave_core.brokers import MANIFESTS

from ...core.config import get_settings
from ...core.deps import Ctx
from ..platform import flags

REGULATORY_GATE_CLEARED = False
REAL_BROKER_EXECUTION_WIRED = False
LIVE_DISABLED = "Live trading disabled pending regulatory gate"


def live_gates(db: Session) -> list[dict[str, Any]]:
    s = get_settings()
    return [
        {"gate": "regulatory_gate", "ok": REGULATORY_GATE_CLEARED,
         "detail": "Legal opinion, operating route, exchange algo IDs, pen test and mock session — pending legal "
                   "review (docs/05 §10)"},
        {"gate": "LIVE_TRADING_ENABLED", "ok": bool(s.live_trading_enabled) and not s.is_production,
         "detail": "Deployment-wide order-egress switch; refused in production until the regulatory gate clears"},
        {"gate": "feature_flag.live_trading", "ok": flags.enabled(db, "live_trading"),
         "detail": "Locked off in the admin console"},
        {"gate": "broker_adapter", "ok": any(m.live_enabled for m in MANIFESTS.values()),
         "detail": "No broker adapter is certified for live order egress"},
        {"gate": "real_broker_execution", "ok": REAL_BROKER_EXECUTION_WIRED,
         "detail": "This build executes only against the sandbox broker"},
    ]


def require_live(ctx: Ctx, what: str, **data: Any) -> None:
    """Raise 403 (after auditing ``live.blocked``) unless every gate passes — which it cannot in this build."""
    gates = live_gates(ctx.db)
    if all(g["ok"] for g in gates):  # pragma: no cover - unreachable while REGULATORY_GATE_CLEARED is False
        return
    ctx.audit("live.blocked", "live", what, failed=[g["gate"] for g in gates if not g["ok"]], **data)
    ctx.db.commit()
    raise HTTPException(403, {"code": "live_locked", "message": LIVE_DISABLED, "gates": gates})
