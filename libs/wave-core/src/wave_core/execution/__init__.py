"""Live execution engine (Phase 7): OMS state machine, risk, kill switch, sessions and the sandbox broker.

Only ``SandboxBroker`` / ``MockBroker`` execute orders in this build. Real-broker adapters keep refusing egress
(``LIVE_TRADING_ENABLED`` + per-call confirmation) and the API keeps every real-broker route behind the
regulatory gate. Design: docs/11-execution-engine.md.
"""

from .idempotency import client_key, order_key
from .killswitch import SCOPES, KillSwitch, KillSwitchSet
from .oms import InMemoryOrderStore, KillReport, OrderManager, OrderStore, ReconcileReport
from .orders import (
    BROKER_STATUS,
    TERMINAL,
    TRANSITIONS,
    BrokerUpdate,
    Execution,
    IllegalTransition,
    Order,
    OrderEvent,
    OrderIntent,
    OrderState,
    can_transition,
)
from .positions import Fill, Position, build_book
from .risk import (
    OPS_HARD_CAP,
    PLATFORM_DEFAULT_LIMITS,
    InstrumentRules,
    OpsThrottle,
    RiskDecision,
    RiskEngine,
    RiskLimits,
    RiskSnapshot,
    default_instrument_rules,
    merge_limits,
    segment_of,
)
from .sandbox import SANDBOX_MANIFEST, ChaosConfig, SandboxBroker
from .session import DEFAULT_SESSIONS, SANDBOX_CALENDAR, SessionStatus, SessionWindow, TradingCalendar

__all__ = [
    "BROKER_STATUS", "DEFAULT_SESSIONS", "OPS_HARD_CAP", "PLATFORM_DEFAULT_LIMITS", "SANDBOX_CALENDAR",
    "SANDBOX_MANIFEST", "SCOPES", "TERMINAL", "TRANSITIONS", "BrokerUpdate", "ChaosConfig", "Execution", "Fill",
    "IllegalTransition", "InMemoryOrderStore", "InstrumentRules", "KillReport", "KillSwitch", "KillSwitchSet",
    "OpsThrottle", "Order", "OrderEvent", "OrderIntent", "OrderManager", "OrderState", "OrderStore", "Position",
    "ReconcileReport", "RiskDecision", "RiskEngine", "RiskLimits", "RiskSnapshot", "SandboxBroker", "SessionStatus",
    "SessionWindow", "TradingCalendar", "build_book", "can_transition", "client_key", "default_instrument_rules",
    "merge_limits", "order_key", "segment_of",
]
