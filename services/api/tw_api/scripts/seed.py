"""Seed a development database: platform admin + a demo trader with a demo strategy.

Usage:  python -m tw_api.scripts.seed
Passwords come from SEED_ADMIN_PASSWORD / SEED_DEMO_PASSWORD; when unset in a
non-production environment a random password is generated and printed once.
Idempotent: existing users are left untouched.
"""

from __future__ import annotations

import os
import secrets
import string
import sys

from sqlalchemy import select
from wave_core import INDICATOR_LIB_VERSION
from wave_core.dsl import SCHEMA_VERSION, content_hash
from wave_core.validator import validate_dsl

from ..core.config import get_settings
from ..core.db import create_all, init_engine, new_session
from ..modules.audit.service import append
from ..modules.billing.service import seed_plans
from ..modules.identity.models import User
from ..modules.identity.router import create_user_with_org
from ..modules.strategy.models import Strategy, StrategyVersion

ADMIN_EMAIL = "admin@tradingwave.local"
DEMO_EMAIL = "demo@tradingwave.local"

DEMO_DSL = {
    "schema_version": "1.0",
    "name": "EMA crossover (demo)",
    "timeframe": "15m",
    "instruments": ["NSE:RELIANCE"],
    "entry": {"side": "long", "logic": "AND", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_above", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "exit": {"logic": "OR", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_below", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "risk": {"stop_loss_pct": 1.0, "target_pct": 2.0, "trailing_sl_pct": None, "partial_booking": [{"at_pct": 1.0, "qty_pct": 50}]},
    "sizing": {"mode": "pct_capital", "value": 10},
    "session": {"start": "09:20", "end": "15:10", "square_off": "15:15"},
}


def _password(env_name: str) -> tuple[str, bool]:
    pw = os.environ.get(env_name)
    if pw:
        return pw, False
    if get_settings().is_production:
        sys.exit(f"{env_name} must be set when seeding a production-like environment")
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "Tw-" + "".join(secrets.choice(alphabet) for _ in range(14))
        if any(c.isdigit() for c in pw) and any(c.islower() for c in pw) and any(c.isupper() for c in pw):
            return pw, True


def seed() -> None:
    s = get_settings()
    init_engine(s.database_url)
    if s.auto_create_schema:
        create_all()
    db = new_session(bypass_tenancy=True)
    try:
        seed_plans(db)
        created = []
        if db.execute(select(User).where(User.email == ADMIN_EMAIL)).scalar_one_or_none() is None:
            pw, generated = _password("SEED_ADMIN_PASSWORD")
            admin = create_user_with_org(db, ADMIN_EMAIL, pw, "TradingWave Admin", platform_admin=True,
                                         org_name="TradingWave Operations")
            append(db, "seed.admin_created", actor="system", org_id=admin.default_org_id, entity="user", entity_id=admin.id)
            created.append((ADMIN_EMAIL, pw if generated else "(from SEED_ADMIN_PASSWORD)"))
        if db.execute(select(User).where(User.email == DEMO_EMAIL)).scalar_one_or_none() is None:
            pw, generated = _password("SEED_DEMO_PASSWORD")
            demo = create_user_with_org(db, DEMO_EMAIL, pw, "Demo Trader", org_name="Demo Desk")
            dsl = validate_dsl(DEMO_DSL).strategy
            assert dsl is not None
            dump = dsl.model_dump(mode="json")
            st = Strategy(org_id=demo.default_org_id, name=dump["name"], folder="Demo", tags=["demo", "crossover"],
                          latest_version=1, created_by=demo.id)
            db.add(st)
            db.flush()
            db.add(StrategyVersion(org_id=demo.default_org_id, strategy_id=st.id, version_no=1,
                                   dsl_schema_version=SCHEMA_VERSION, dsl=dump, content_hash=content_hash(dump),
                                   indicator_lib_version=INDICATOR_LIB_VERSION, origin="visual", created_by=demo.id))
            append(db, "seed.demo_created", actor="system", org_id=demo.default_org_id, entity="strategy", entity_id=st.id)
            created.append((DEMO_EMAIL, pw if generated else "(from SEED_DEMO_PASSWORD)"))
        db.commit()
    finally:
        db.close()
    if not created:
        print("Seed: nothing to do (users already exist).")
    for email, pw in created:
        print(f"Seed: created {email}  password: {pw}")


if __name__ == "__main__":
    seed()
