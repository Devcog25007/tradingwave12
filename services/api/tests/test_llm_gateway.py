"""LLM gateway: priority order, failover on quota exhaustion, cooldown, and rule-based fallback."""

from __future__ import annotations

import pytest

from tw_api.modules.ai import gateway as gw
from tw_api.modules.ai.gateway import ProviderError, gateway

from .conftest import EMA_DSL


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for p in gw.PROVIDERS.values():
        monkeypatch.delenv(p.key_env, raising=False)
    monkeypatch.setenv("LLM_PRIORITY", "gemini,groq,openrouter")
    gateway.reset()
    yield
    gateway.reset()


def _fake(behaviour: dict[str, object], calls: list[str]):
    def call(self, p, messages, client, model=None):  # noqa: ANN001
        calls.append(p.id)
        b = behaviour[p.id]
        if isinstance(b, Exception):
            raise b
        return b
    return call


def test_no_keys_falls_back_to_rule_based(user):
    r = user.post("/ai/strategy-draft", json={"prompt": "Buy RELIANCE when RSI 14 crosses above 30"})
    assert r.status_code == 200
    assert r.json()["engine"] == "rule-based"
    assert r.json()["llm_used"] is False


def test_priority_and_failover_on_quota(user, monkeypatch):
    import json
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "test")
    calls: list[str] = []
    ok = json.dumps({"dsl": EMA_DSL, "needs_input": [], "assumptions": []})
    monkeypatch.setattr(gw.LLMGateway, "_call", _fake(
        {"gemini": ProviderError("quota", exhausted=True), "groq": ok, "openrouter": ok}, calls))
    r = user.post("/ai/strategy-draft", json={"prompt": "EMA 9/21 crossover on RELIANCE 15m"}).json()
    assert r["engine"] == "llm:groq" and r["llm_used"] is True
    assert calls == ["gemini", "groq"]
    # Gemini is now cooling down: the next request goes straight to Groq.
    calls.clear()
    user.post("/ai/strategy-draft", json={"prompt": "EMA 9/21 crossover on RELIANCE 15m"})
    assert calls == ["groq"]
    status = {p["id"]: p for p in user.get("/ai/providers").json()["chain"]}
    assert status["gemini"]["state"] == "cooldown"
    assert status["groq"]["state"] == "ready"


def test_invalid_llm_output_uses_rule_based(user, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(gw.LLMGateway, "_call", _fake({"gemini": '{"dsl": {"name": "x"}}'}, []))
    monkeypatch.setenv("LLM_PRIORITY", "gemini")
    r = user.post("/ai/strategy-draft", json={"prompt": "Buy TCS when close above SMA 200"}).json()
    assert r["engine"] == "rule-based"


def test_all_exhausted_uses_rule_based(user, monkeypatch):
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "test")
    err = ProviderError("quota", exhausted=True)
    monkeypatch.setattr(gw.LLMGateway, "_call", _fake({"gemini": err, "groq": err, "openrouter": err}, []))
    r = user.post("/ai/strategy-draft", json={"prompt": "Buy INFY daily when RSI 14 below 30"}).json()
    assert r["engine"] == "rule-based"


def test_providers_endpoint_never_leaks_keys(user, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    body = user.get("/ai/providers").text
    assert "super-secret-value" not in body


def test_retired_model_404_switches_to_listed_model(monkeypatch):
    import json

    import httpx
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("LLM_PRIORITY", "gemini")
    gw._RESOLVED.clear()
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "models/text-embedding-004"}, {"id": "models/gemini-3-flash"}]})
        model = json.loads(req.content)["model"]
        seen.append(model)
        if model == "gemini-2.5-flash":
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"dsl": {}}'}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        data, trace = gateway.complete_json("sys", "user", client=c)
    assert seen == ["gemini-2.5-flash", "gemini-3-flash"]
    assert trace["model"] == "gemini-3-flash"
    gw._RESOLVED.clear()


def test_openrouter_rotates_free_models_on_429(monkeypatch):
    import json as _json
    monkeypatch.setenv("LLM_PRIORITY", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(gateway, "_free_models", lambda p, c: ["a/busy:free", "b/ok:free"])
    seen: list[str] = []

    def call(self, p, messages, client, model=None):  # noqa: ANN001
        m = model or p.model
        seen.append(m)
        if m != "b/ok:free":
            raise ProviderError("quota/rate limit (429)", exhausted=True, rate_limited=True)
        return _json.dumps({"dsl": EMA_DSL})

    monkeypatch.setattr(gw.LLMGateway, "_call", call)
    data, trace = gateway.complete_json("s", "u")
    assert trace["provider"] == "openrouter" and trace["model"] == "b/ok:free"
    assert seen[0] == "google/gemma-4-31b-it:free" and "b/ok:free" in seen
