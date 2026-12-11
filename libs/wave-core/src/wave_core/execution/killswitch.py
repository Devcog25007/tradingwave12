"""Kill switch scopes and matching.

Scopes, from narrowest to widest: ``deployment``, ``strategy``, ``account``, ``user`` (a person's whole book; the
organisation-level variant is ``org``) and ``platform``. An engaged switch blocks every new order whose
intent matches its scope and target, and the OMS cancels every working order that matches it. Release is not
part of this module: who may release which switch (owner with MFA, or two admins for admin-engaged and
platform switches) is enforced by the API.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .orders import OrderIntent

SCOPES = ("deployment", "strategy", "account", "user", "org", "platform")


@dataclass(frozen=True)
class KillSwitch:
    id: str
    scope: str
    target: str | None  # id of the deployment / strategy / account / user / org; None for platform
    reason: str = ""

    def __post_init__(self) -> None:
        if self.scope not in SCOPES:
            raise ValueError(f"unknown kill-switch scope {self.scope!r}")
        if self.scope != "platform" and not self.target:
            raise ValueError("a scoped kill switch needs a target")

    def matches(self, intent: OrderIntent) -> bool:
        if self.scope == "platform":
            return True
        value = {
            "deployment": intent.deployment_id,
            "strategy": intent.strategy_id,
            "account": intent.account_id,
            "user": intent.user_id,
            "org": intent.org_id,
        }[self.scope]
        return value is not None and str(value) == str(self.target)


class KillSwitchSet:
    def __init__(self, switches: Iterable[KillSwitch] = ()) -> None:
        self.switches: list[KillSwitch] = list(switches)

    def engage(self, ks: KillSwitch) -> None:
        self.switches.append(ks)

    def release(self, ks_id: str) -> None:
        self.switches = [s for s in self.switches if s.id != ks_id]

    def blocking(self, intent: OrderIntent) -> KillSwitch | None:
        for s in self.switches:
            if s.matches(intent):
                return s
        return None
