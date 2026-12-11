"""WaveAI orchestration: guardrails -> agent tools -> (LLM | rule-based) reply -> output filter -> audit + metering.

Order of operations for every chat turn:
 1. quota check (per user and org);
 2. input policy: advice / return-claim / live-trading requests are refused before any tool or model runs;
 3. the agent gathers facts through its read tools (tenant-scoped, recorded in ``ai_tool_calls``);
 4. LLM mode: the redacted facts + conversation go to the gateway; the model may request more read tools (one extra
    round) or propose writes, which become confirm cards. Rule-based mode: the agent composes the reply itself;
 5. output policy filter + disclaimer;
 6. a redacted ``ai.chat`` entry in the hash-chained audit log, and a metering row.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from ...core.deps import Ctx
from . import metering, policy
from .agents import AGENTS, Agent
from .gateway import AllProvidersExhausted, gateway
from .pii import find_pii, redact, redact_obj
from .tools import REGISTRY, WRITE_ACCESS, invoke

log = logging.getLogger("tw_api.ai")

MAX_FACTS_CHARS = 12_000
MAX_HISTORY = 8
LLM_REPLY_AGENTS = frozenset({"backtest", "research", "analytics", "risk", "portfolio", "developer"})


def status() -> dict[str, Any]:
    chain = gateway.status()
    active = next((p for p in chain if p["state"] == "ready"), None)
    llm = gateway.configured()
    return {
        "mode": "llm" if llm else "rule-based",
        "llm_configured": llm,
        "active_provider": active["label"] if active else None,
        "active_model": active["model"] if active else None,
        "note": None if llm else (
            "No AI provider key is configured on the server, so WaveAI is running in rule-based mode: agents answer "
            "from your data with deterministic templates and the strategy builder uses the rule-based parser."),
        "require_no_training": gateway.require_no_training(),
        "live_trading": False,
        "disclaimer": policy.DISCLAIMER,
        "limits": metering.limits(),
    }


def _system(agent: Agent) -> str:
    tools = [REGISTRY.tools[t].public() for t in sorted(agent.tools) if t in REGISTRY.tools]
    return (
        f"You are WaveAI {agent.name}, an assistant inside TradingWave, an algorithmic-trading platform for Indian "
        f"markets. {agent.focus}\n"
        "Hard rules: never give investment advice; never recommend buying, selling or holding any specific security; "
        "never predict prices; never state, estimate or promise returns or profits. Backtests and paper results are "
        "hypothetical simulations, often on synthetic data: say so when you cite them. Placing orders, live deployment "
        "and changing risk limits are impossible for you; do not offer them.\n"
        "Answer only from FACTS and tool results. If something is missing, say what is missing.\n"
        f"Tools (read tools run immediately; write tools become proposals the user must confirm): {json.dumps(tools)}\n"
        'Reply with ONE JSON object: {"reply": "<concise markdown answer>", "tool_calls": [{"name": "<tool>", '
        '"args": {}}]}. Use tool_calls only when FACTS are insufficient, or for a write the user explicitly asked for.'
    )


def _facts_json(facts: dict[str, Any]) -> str:
    s = json.dumps(redact_obj(facts, max_str=1500), default=str, separators=(",", ":"))
    return s if len(s) <= MAX_FACTS_CHARS else s[:MAX_FACTS_CHARS] + "…(truncated)"


def _history(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    out = []
    for h in (history or [])[-MAX_HISTORY:]:
        role = "assistant" if h.get("role") in ("assistant", "ai") else "user"
        text = str(h.get("content") or h.get("text") or "")[:2000]
        if text:
            out.append({"role": role, "content": redact(text)})
    return out


def _llm_reply(agent: Agent, msg: str, facts: dict[str, Any], history: list[dict[str, str]] | None,
               call: Any) -> tuple[str | None, dict[str, Any]]:
    """Ask the gateway for a reply; returns (reply or None, trace). Tool requests are executed via ``call``."""
    messages = [{"role": "system", "content": _system(agent)}, *_history(history),
                {"role": "user", "content": f"FACTS:\n{_facts_json(facts)}\n\nUSER:\n{redact(msg)}"}]
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    trace: dict[str, Any] = {}
    for round_no in range(2):
        try:
            data, trace = gateway.chat_json(messages)
        except AllProvidersExhausted as exc:
            return None, {"attempts": exc.attempts, "usage": usage}
        except Exception as exc:
            log.exception("WaveAI LLM call failed")
            return None, {"attempts": [], "rejected": type(exc).__name__, "usage": usage}
        for k in usage:
            usage[k] += int((trace.get("usage") or {}).get(k) or 0)
        reply = data.get("reply") if isinstance(data.get("reply"), str) else None
        calls = data.get("tool_calls") if isinstance(data.get("tool_calls"), list) else []
        results = []
        for c in calls[:6]:
            if not isinstance(c, dict):
                continue
            card = call(str(c.get("name") or ""), c.get("args") if isinstance(c.get("args"), dict) else {})
            if card.get("status") == "executed":
                results.append({"tool": card["tool"], "result": card.get("result")})
        if results and round_no == 0:
            messages += [{"role": "assistant", "content": json.dumps({"reply": reply or "", "tool_calls": calls})[:4000]},
                         {"role": "user", "content": f"TOOL RESULTS:\n{_facts_json({'results': results})}\n"
                                                     "Now give the final JSON reply."}]
            continue
        return reply, trace | {"usage": usage}
    return None, trace | {"usage": usage}


def chat(ctx: Ctx, agent_id: str, message: str, history: list[dict[str, str]] | None = None,
         context: dict[str, Any] | None = None) -> dict[str, Any]:
    agent = AGENTS.get(agent_id)
    if agent is None:
        raise KeyError(agent_id)
    metering.check_quota(ctx)
    turn_id = str(uuid.uuid4())
    context = {k: str(v) for k, v in (context or {}).items() if k in agent.context and v}
    cards: list[dict[str, Any]] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}

    def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        card = invoke(ctx, agent.id, agent.tools, name, args)
        u = card.pop("_usage", None)
        if u:
            for k in usage:
                usage[k] += int(u.get(k) or 0)
        cards.append(card)
        return card

    decision = policy.check_input(message)
    engine, provider, model, note, strategy = "rule-based", None, None, None, None
    violations: list[str] = []
    if not decision.allowed:
        reply = decision.reply or policy.REFUSAL_ADVICE
        engine = "policy"
    else:
        facts = agent.gather(call, message, context)
        draft = facts.get("draft")
        if draft:
            strategy = {k: draft.get(k) for k in ("dsl", "preview", "valid", "status", "needs_input", "assumptions",
                                                  "errors", "warnings", "engine", "provider", "model", "llm_note")}
            if draft.get("llm_used"):
                engine, provider, model = draft["engine"], draft.get("provider"), draft.get("model")
            note = draft.get("llm_note")
        reply = None
        if agent.id in LLM_REPLY_AGENTS and gateway.configured():
            reply, trace = _llm_reply(agent, message, facts, history, call)
            for k in usage:
                usage[k] += int((trace.get("usage") or {}).get(k) or 0)
            if reply:
                engine, provider, model = f"llm:{trace.get('provider')}", trace.get("label"), trace.get("model")
            else:
                note = "AI provider unavailable (" + ("; ".join(
                    f"{a['provider']}: {a.get('error') or a.get('skipped')}" for a in trace.get("attempts", []))
                    or trace.get("rejected", "no answer")) + "); answered in rule-based mode."
        if not reply:
            reply = agent.compose(message, facts)
        filtered = policy.filter_output(reply)
        reply, violations = filtered.text, filtered.violations

    proposals = [c for c in cards if c.get("status") == "proposed"]
    out = {
        "id": turn_id, "agent": agent.id, "engine": engine, "llm_used": engine.startswith("llm:"),
        "provider": provider, "model": model, "reply": reply, "tool_calls": cards, "strategy": strategy,
        "refused": not decision.allowed, "refusal_category": decision.category,
        "policy": {"output_violations": len(violations), "input_category": decision.category},
        "pending_confirmations": len(proposals), "note": note, "disclaimer": policy.DISCLAIMER,
    }
    ctx.audit("ai.chat", "ai", turn_id, agent=agent.id, engine=engine, model=model,
              prompt=redact(message)[:2000], reply=redact(reply)[:4000],
              tools=[{"tool": c["tool"], "access": c["access"], "status": c["status"]} for c in cards],
              refused=decision.category, output_violations=violations[:5], pii_in_prompt=find_pii(message),
              context={k: v for k, v in context.items()}, usage=usage)
    metering.record(ctx, engine if engine != "policy" else "rule-based", usage=usage, tool_calls=len(cards),
                    refused=not decision.allowed)
    ctx.db.commit()
    return out


def propose_action(ctx: Ctx, tool: str, args: dict[str, Any], agent: str = "workspace") -> dict[str, Any]:
    """A write proposal raised from the UI (e.g. "Backtest" on a strategy preview). Still needs confirmation."""
    t = REGISTRY.get(tool)
    allowed = {tool} if t is not None and t.access == WRITE_ACCESS else set()
    card = invoke(ctx, agent, allowed, tool, args)
    ctx.db.commit()
    return card
