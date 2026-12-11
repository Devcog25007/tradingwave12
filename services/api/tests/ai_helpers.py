"""Shared helpers for the WaveAI test suites. No test here touches the network: every LLM call is a fake."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import select, update

from tw_api.core.db import new_session
from tw_api.modules.ai import gateway as gw
from tw_api.modules.ai.gateway import gateway
from tw_api.modules.identity.models import OrgMember
from tw_api.modules.identity.models import User as UserRow

from .conftest import User


@pytest.fixture
def no_llm(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Rule-based mode: every provider key removed, gateway health reset."""
    for p in gw.PROVIDERS.values():
        monkeypatch.delenv(p.key_env, raising=False)
    monkeypatch.delenv("AI_REQUIRE_NO_TRAINING", raising=False)
    gateway.reset()
    yield
    gateway.reset()


def fake_llm(monkeypatch: pytest.MonkeyPatch, responder: Callable[[list[dict[str, str]]], Any],
             seen: list[list[dict[str, str]]] | None = None) -> None:
    """Configure one fake provider whose replies come from ``responder(messages)`` (dict -> JSON, or str)."""
    for p in gw.PROVIDERS.values():
        monkeypatch.delenv(p.key_env, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_PRIORITY", "groq")
    gateway.reset()

    def call(self, p, messages, client, model=None):
        if seen is not None:
            seen.append(messages)
        out = responder(messages)
        return out if isinstance(out, str) else json.dumps(out)

    monkeypatch.setattr(gw.LLMGateway, "_call", call)


def set_role(u: User, role: str) -> None:
    s = new_session(bypass_tenancy=True)
    try:
        uid = s.execute(select(UserRow.id).where(UserRow.email == u.email)).scalar_one()
        s.execute(update(OrgMember).where(OrgMember.user_id == uid).values(role=role))
        s.commit()
    finally:
        s.close()


def chat(u: User, agent: str, message: str, **kw: Any) -> dict[str, Any]:
    r = u.post("/ai/chat", {"agent": agent, "message": message, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def audit_rows(u: User, action: str) -> list[dict[str, Any]]:
    r = u.get("/audit", params={"limit": 1000, "action": action})
    assert r.status_code == 200, r.text
    return r.json()
