"""WaveAI tools, agents, metering, PII redaction, audit and streaming."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from tw_api.modules.ai.pii import find_pii, redact, redact_obj
from tw_api.modules.ai.tools import REGISTRY

from .ai_helpers import audit_rows, chat, fake_llm, no_llm
from .conftest import EMA_DSL, signup


def _completed_backtest(u) -> tuple[str, str]:
    sid = u.post("/strategies", {"dsl": EMA_DSL}).json()["id"]
    end = date.today() - timedelta(days=1)
    r = u.post("/backtests", {"strategy_id": sid, "start": (end - timedelta(days=60)).isoformat(), "end": end.isoformat(),
                              "capital": 1000000, "slippage_bps": 5})
    assert r.status_code == 201, r.text
    return sid, r.json()["id"]


# ------------------------------------------------------------------ status / catalogue


def test_status_is_honest_without_provider_keys(user, no_llm):
    s = user.get("/ai/status").json()
    assert s["mode"] == "rule-based" and s["llm_configured"] is False
    assert "No AI provider key" in s["note"] and s["live_trading"] is False
    assert user.client.get("/api/v1/health").json()["ai"] == "rule-based"


def test_status_reports_llm_mode_without_leaking_keys(user, monkeypatch):
    fake_llm(monkeypatch, lambda m: {"reply": "x"})
    body = user.get("/ai/status").text
    assert json.loads(body)["mode"] == "llm" and "test-key-not-real" not in body


def test_no_training_requirement_skips_unattested_providers(user, monkeypatch):
    fake_llm(monkeypatch, lambda m: {"reply": "from llm"})
    monkeypatch.setenv("AI_REQUIRE_NO_TRAINING", "true")
    assert user.get("/ai/status").json()["mode"] == "rule-based"
    monkeypatch.setenv("LLM_NO_TRAINING_PROVIDERS", "groq")
    assert user.get("/ai/status").json()["mode"] == "llm"


def test_agents_catalogue(user, no_llm):
    agents = {a["id"]: a for a in user.get("/ai/agents").json()}
    assert set(agents) == {"strategy", "backtest", "research", "analytics", "risk", "portfolio", "developer"}
    assert agents["research"]["can_write"] is False and agents["strategy"]["can_write"] is True
    for a in agents.values():
        assert a["starters"] and a["tools"]


# ------------------------------------------------------------------ agents (rule-based)


def test_strategy_agent_returns_validated_preview_and_save_proposal(user, no_llm):
    out = chat(user, "strategy", "Buy NIFTY futures on 15m when EMA 20 crosses above EMA 50 with 1% stop loss")
    st = out["strategy"]
    assert st["valid"] and st["status"] == "ready" and st["dsl"]["instruments"] == ["NFO:NIFTY-FUT"]
    assert st["dsl"]["risk"]["stop_loss_pct"] == 1.0
    assert [c["tool"] for c in out["tool_calls"]] == ["draft_strategy", "create_draft_strategy"]
    assert out["pending_confirmations"] == 1


def test_strategy_agent_marks_incomplete_drafts_needs_input(user, no_llm):
    out = chat(user, "strategy", "buy something when it looks good")
    assert out["strategy"]["status"] == "needs_input" and out["strategy"]["needs_input"]
    assert out["pending_confirmations"] == 0  # an invalid draft can never be proposed for saving


def test_backtest_explainer_and_analytics_use_real_runs(user, no_llm):
    _, bid = _completed_backtest(user)
    out = chat(user, "backtest", "Explain this backtest", context={"backtest_id": bid})
    assert "Simulated run on NSE:RELIANCE" in out["reply"] and "Robustness checks" in out["reply"]
    assert any(c["tool"] == "get_backtest" and c["status"] == "executed" for c in out["tool_calls"])
    out = chat(user, "analytics", "Compare my backtests")
    assert "completed simulated runs" in out["reply"]


def test_backtest_explainer_with_no_runs_says_so(user, no_llm):
    assert "couldn't find a completed backtest" in chat(user, "backtest", "Explain my latest backtest")["reply"]


def test_paper_flow_proposal_then_risk_and_portfolio_agents(user, no_llm):
    sid = user.post("/strategies", {"dsl": EMA_DSL}).json()["id"]
    acc = user.post("/paper/accounts", {"name": "Rehearsal", "virtual_capital": 1000000}).json()
    card = user.post("/ai/actions", {"tool": "start_paper_deployment",
                                     "args": {"strategy_id": sid, "account_id": acc["id"]}}).json()
    assert card["status"] == "proposed" and "No real orders" in card["summary"]
    assert user.get("/paper/deployments").json() == []
    done = user.post(f"/ai/actions/{card['id']}/confirm").json()
    assert done["status"] == "confirmed" and done["result"]["simulated"] is True
    assert len(user.get("/paper/deployments").json()) == 1
    assert "Rehearsal" in chat(user, "portfolio", "Summarise my paper portfolio")["reply"]
    assert "Checked 1 paper account" in chat(user, "risk", "Any risk warnings?")["reply"]


def test_risk_monitor_flags_missing_stop_and_oversizing(user, no_llm):
    dsl = json.loads(json.dumps(EMA_DSL))
    dsl["risk"] = {"stop_loss_pct": None, "target_pct": 2.0, "trailing_sl_pct": None, "partial_booking": []}
    dsl["sizing"] = {"mode": "pct_capital", "value": 50}
    user.post("/strategies", {"dsl": dsl, "name": "Loose risk"})
    reply = chat(user, "risk", "Which strategies have no stop loss?")["reply"]
    assert "Loose risk has no stop loss" in reply and "sizes 50" in reply


def test_research_and_developer_agents(user, no_llm):
    r = chat(user, "research", "How does supertrend work on RELIANCE?")["reply"]
    assert "NSE:RELIANCE" in r and "synthetic" in r and "Supertrend" in r
    d = chat(user, "developer", 'Validate this: {"schema_version": "1.0", "name": "x"}')["reply"]
    assert "errors" in d
    d = chat(user, "developer", f"check {json.dumps(EMA_DSL)}")["reply"]
    assert "validates" in d
    assert "/api/v1/backtests" in chat(user, "developer", "How do I run a backtest with the API?")["reply"]


def test_read_tools_are_tenant_scoped(user, other, no_llm):
    sid = user.post("/strategies", {"dsl": EMA_DSL}).json()["id"]
    out = chat(other, "strategy", "explain this strategy", context={"strategy_id": sid})
    (card,) = [c for c in out["tool_calls"] if c["tool"] == "get_strategy"]
    assert card["status"] == "failed" and "not found" in card["error"].lower()
    assert user.post("/ai/actions", {"tool": "start_backtest", "args": {"strategy_id": sid}}).status_code == 201
    assert other.post("/ai/actions", {"tool": "start_backtest", "args": {"strategy_id": sid}}).status_code == 422


def test_cancel_proposal(user, no_llm):
    sid = user.post("/strategies", {"dsl": EMA_DSL}).json()["id"]
    card = user.post("/ai/actions", {"tool": "start_backtest", "args": {"strategy_id": sid}}).json()
    assert user.post(f"/ai/actions/{card['id']}/cancel").json()["status"] == "cancelled"
    assert user.post(f"/ai/actions/{card['id']}/confirm").status_code == 409


def test_unknown_agent_404(user, no_llm):
    assert user.post("/ai/chat", {"agent": "trader", "message": "hi"}).status_code == 404


# ------------------------------------------------------------------ LLM mode


def test_llm_agent_reads_more_data_then_answers(user, monkeypatch):
    _completed_backtest(user)
    seen: list = []

    def responder(messages):
        if "TOOL RESULTS" in messages[-1]["content"]:
            return {"reply": "Your strategies list is in. The run had a modest trade count."}
        return {"reply": "", "tool_calls": [{"name": "list_strategies", "args": {}}]}

    fake_llm(monkeypatch, responder, seen)
    out = chat(user, "analytics", "Compare my backtests")
    assert out["engine"] == "llm:groq" and out["llm_used"] and out["model"]
    assert out["reply"].startswith("Your strategies list is in")
    assert len(seen) == 2 and [c["tool"] for c in out["tool_calls"]].count("list_strategies") == 2


def test_llm_failure_falls_back_to_rule_based_with_note(user, monkeypatch):
    from tw_api.modules.ai.gateway import ProviderError

    def boom(messages):
        raise ProviderError("quota", exhausted=True)

    fake_llm(monkeypatch, boom)
    out = chat(user, "developer", "Explain the DSL operand types")
    assert out["engine"] == "rule-based" and "rule-based mode" in out["note"]
    assert "Strategy DSL v1" in out["reply"]


# ------------------------------------------------------------------ PII


@pytest.mark.parametrize(("raw", "label"), [
    ("mail me at riya.sharma@example.co.in", "EMAIL"),
    ("call +91 98765 43210 after 6", "PHONE"),
    ("my number is 9876543210", "PHONE"),
    ("PAN ABCPE1234F for KYC", "PAN"),
    ("aadhaar 2345 6789 0123", "AADHAAR"),
    ("Angel One client code A123456", "BROKER"),
    ("my ucc: ZX9876", "BROKER"),
    ("api_key=sk-live-abcdefghijklmnop1234", "SECRET"),
])
def test_pii_redaction(raw, label):
    out = redact(raw)
    assert f"[REDACTED:{label}]" in out
    assert label in find_pii(raw)


def test_redaction_keeps_trading_vocabulary():
    text = "Buy NSE:RELIANCE on 15m when EMA 9 crosses above EMA 21, stop loss 1%, capital 1000000, NIFTY50"
    assert redact(text) == text
    assert redact_obj({"a": ["x@y.com", 5]}) == {"a": ["[REDACTED:EMAIL]", 5]}


def test_pii_never_reaches_the_llm_or_the_audit_log(user, monkeypatch):
    seen: list = []
    fake_llm(monkeypatch, lambda m: {"reply": "Noted."}, seen)
    secret = "I am riya@example.com, phone 9876543210, PAN ABCPE1234F, client code A1234567. Explain the DSL."
    out = chat(user, "developer", secret)
    sent = json.dumps(seen)
    for raw in ("riya@example.com", "9876543210", "ABCPE1234F", "A1234567"):
        assert raw not in sent, raw
    row = audit_rows(user, "ai.chat")[0]
    blob = json.dumps(row["data"])
    for raw in ("riya@example.com", "9876543210", "ABCPE1234F", "A1234567"):
        assert raw not in blob, raw
    assert set(row["data"]["pii_in_prompt"]) >= {"EMAIL", "PHONE", "PAN", "BROKER"}
    assert row["data"]["agent"] == "developer" and out["id"] == row["entity_id"]
    assert user.get("/audit/verify").json()["ok"] is True


def test_every_tool_call_and_decision_is_audited(user, no_llm):
    out = chat(user, "strategy", "Buy RELIANCE on 15m when 9 ema crosses above 21 ema, stop loss 1%")
    (prop,) = [c for c in out["tool_calls"] if c["status"] == "proposed"]
    user.post(f"/ai/actions/{prop['id']}/confirm")
    actions = {e["action"] for e in user.get("/audit", params={"limit": 50}).json()}
    assert {"ai.chat", "ai.tool_proposed", "ai.tool_confirmed", "strategy.create"} <= actions
    chat_row = audit_rows(user, "ai.chat")[0]
    assert chat_row["data"]["tools"][0] == {"tool": "draft_strategy", "access": "read", "status": "executed"}


# ------------------------------------------------------------------ metering


def test_usage_is_metered_per_user_and_org(client, monkeypatch, no_llm):
    a, b = signup(client, "Meter"), signup(client, "Other")
    chat(a, "developer", "Explain the DSL operand types")
    chat(a, "research", "Should I buy TCS?")
    u = a.get("/ai/usage").json()
    assert u["user"]["today"]["requests"] == 2 and u["user"]["today"]["refusals"] == 1
    assert u["org"]["today"]["requests"] == 2
    assert b.get("/ai/usage").json()["org"]["today"]["requests"] == 0  # other tenant unaffected
    monkeypatch.setenv("AI_DAILY_REQUESTS_PER_USER", "2")
    assert a.post("/ai/chat", {"agent": "developer", "message": "dsl"}).status_code == 429
    assert b.post("/ai/chat", {"agent": "developer", "message": "dsl"}).status_code == 200


def test_llm_tokens_are_metered(user, monkeypatch):
    fake_llm(monkeypatch, lambda m: {"reply": "The DSL has three operand types."})
    chat(user, "developer", "Explain the DSL operand types")
    today = user.get("/ai/usage").json()
    assert today["user"]["today"]["prompt_tokens"] > 0
    assert any(k.startswith("llm:groq") for k in today["by_engine_30d"])


# ------------------------------------------------------------------ streaming


def test_chat_stream_emits_meta_tools_deltas_done(user, no_llm):
    r = user.client.post("/api/v1/ai/chat/stream", headers=user.h,
                         json={"agent": "strategy", "message": "Buy RELIANCE on 15m when 9 ema crosses above 21 ema, sl 1%"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [blk.split("\n", 1) for blk in r.text.strip().split("\n\n")]
    kinds = [e[0].removeprefix("event: ") for e in events]
    assert kinds[0] == "meta" and kinds[-1] == "done" and kinds.count("tool") == 2 and "delta" in kinds
    done = json.loads(events[-1][1].removeprefix("data: "))
    text = "".join(json.loads(e[1].removeprefix("data: "))["text"] for e in events if e[0] == "event: delta")
    assert text == done["reply"] and done["strategy"]["valid"]


def test_registry_public_view_declares_access_for_every_tool():
    for t in REGISTRY.public():
        assert t["access"] in ("read", "write")
        assert t["requires_confirmation"] == (t["access"] == "write")
