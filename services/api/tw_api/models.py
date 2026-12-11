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
from .modules.execution.models import (
    ExecutionAccount,
    ExecutionRow,
    KillSwitchRow,
    LiveDeployment,
    OrderEventRow,
    OrderRow,
    RiskLimitRow,
)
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
    "ExecutionAccount",
    "ExecutionRow",
    "FeatureFlag",
    "Invoice",
    "KillSwitchRow",
    "LiveDeployment",
    "MfaFactor",
    "Org",
    "OrderEventRow",
    "OrderRow",
    "OrgMember",
    "PaperAccount",
    "PaperDeployment",
    "PaperOrder",
    "Plan",
    "PlatformSetting",
    "Refund",
    "RiskLimitRow",
    "Strategy",
    "StrategyVersion",
    "Subscription",
    "User",
    "WebhookEvent",
]
