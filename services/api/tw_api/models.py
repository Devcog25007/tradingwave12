"""Import every ORM model so metadata (create_all / Alembic) sees all tables."""

from .modules.ai.models import AiToolCall, AiUsage
from .modules.audit.models import AuditLog
from .modules.backtest.models import BacktestRun
from .modules.billing.models import (
    BillingProfile,
    DocumentSequence,
    Invoice,
    Plan,
    Refund,
    Subscription,
    WebhookEvent,
)
from .modules.brokers.models import BrokerAccount
from .modules.identity.models import MfaFactor, Org, OrgMember, User
from .modules.paper.models import PaperAccount, PaperDeployment, PaperOrder
from .modules.platform.models import FeatureFlag, PlatformSetting
from .modules.strategy.models import Strategy, StrategyVersion

__all__ = [
    "AiToolCall",
    "AiUsage",
    "AuditLog",
    "BacktestRun",
    "BillingProfile",
    "BrokerAccount",
    "DocumentSequence",
    "FeatureFlag",
    "Invoice",
    "MfaFactor",
    "Org",
    "OrgMember",
    "PaperAccount",
    "PaperDeployment",
    "PaperOrder",
    "Plan",
    "PlatformSetting",
    "Refund",
    "Strategy",
    "StrategyVersion",
    "Subscription",
    "User",
    "WebhookEvent",
]
