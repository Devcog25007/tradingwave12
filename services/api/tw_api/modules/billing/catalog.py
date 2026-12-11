"""Plan catalogue (source of the ``billing_plans`` rows).

Prices are in minor units (paise / cents), **exclusive of GST**. Limits are per organisation; ``None`` means
unlimited. The web pricing page reads the same catalogue from ``apps/web/lib/plans.json``; a test keeps the two
identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

FEATURES = ("strategies", "backtests_per_day", "paper_deployments", "ai_requests_per_day", "broker_accounts",
            "live_deployments")
FEATURE_LABELS = {
    "strategies": "Saved strategies",
    "backtests_per_day": "Backtests per day",
    "paper_deployments": "Running paper deployments",
    "ai_requests_per_day": "WaveAI requests per day",
    "broker_accounts": "Linked broker accounts",
    "live_deployments": "Armed execution deployments",
}
INTERVALS = ("month", "year")


@dataclass(frozen=True)
class PlanDef:
    code: str
    name: str
    rank: int
    tagline: str
    prices: dict[str, dict[str, int]]  # currency -> interval -> minor units (ex-GST)
    limits: dict[str, int | None]
    highlights: tuple[str, ...] = field(default_factory=tuple)
    trial_days: int = 0
    contact_sales: bool = False

    def price(self, interval: str, currency: str = "INR") -> int:
        return self.prices[currency][interval]

    def to_row(self) -> dict[str, Any]:
        return {"code": self.code, "name": self.name, "rank": self.rank, "tagline": self.tagline,
                "prices": self.prices, "entitlements": dict(self.limits), "highlights": list(self.highlights),
                "trial_days": self.trial_days, "contact_sales": self.contact_sales, "active": True}


PLANS: tuple[PlanDef, ...] = (
    PlanDef(
        "free", "Free", 0, "Learn the workflow and test ideas on synthetic data",
        {"INR": {"month": 0, "year": 0}, "USD": {"month": 0, "year": 0}},
        {"strategies": 5, "backtests_per_day": 10, "paper_deployments": 1, "ai_requests_per_day": 30,
         "broker_accounts": 1, "live_deployments": 1},
        ("Visual, plain-English and code builders", "Indian charge models in every backtest",
         "Read-only Angel One account view", "Community help centre"),
    ),
    PlanDef(
        "pro", "Pro", 1, "For active systematic traders",
        {"INR": {"month": 99_900, "year": 9_99_000}, "USD": {"month": 1_400, "year": 14_000}},
        {"strategies": 25, "backtests_per_day": 100, "paper_deployments": 5, "ai_requests_per_day": 200,
         "broker_accounts": 2, "live_deployments": 3},
        ("Everything in Free", "All WaveAI agents with higher quotas", "Email support within 2 business days"),
        trial_days=14,
    ),
    PlanDef(
        "elite", "Elite", 2, "For full-time traders running many systems",
        {"INR": {"month": 2_49_900, "year": 24_99_000}, "USD": {"month": 3_200, "year": 32_000}},
        {"strategies": 100, "backtests_per_day": 500, "paper_deployments": 20, "ai_requests_per_day": 1_000,
         "broker_accounts": 5, "live_deployments": 10},
        ("Everything in Pro", "Priority support within 4 business hours", "Early access to new brokers"),
        trial_days=14,
    ),
    PlanDef(
        "institutional", "Institutional", 3, "For prop desks, family offices and advisory teams",
        {"INR": {"month": 14_99_900, "year": 1_49_99_000}, "USD": {"month": 18_900, "year": 1_89_000}},
        {"strategies": None, "backtests_per_day": 5_000, "paper_deployments": 100, "ai_requests_per_day": 5_000,
         "broker_accounts": 25, "live_deployments": 50},
        ("Everything in Elite", "Dedicated account manager", "Invoicing against purchase orders",
         "Broker-hosted execution node (when live trading opens)"),
        contact_sales=True,
    ),
)

BY_CODE = {p.code: p for p in PLANS}
FREE = BY_CODE["free"]
