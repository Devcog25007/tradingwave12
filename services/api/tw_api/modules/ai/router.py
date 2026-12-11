"""waveai-svc API: agents, chat (JSON and streamed), tool registry, write proposals, metering, LLM chain status.

Permissions (server-side, independent of prompts):
* chat and every read tool need the READ role; proposing or confirming a write needs WRITE;
* writes run only through ``POST /ai/actions/{id}/confirm`` by the user who received the proposal;
* there is no AI route or tool that places orders, deploys live or changes risk limits (see tests/test_ai_security.py).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...core.deps import ADMIN, READ, WRITE, Ctx, require
from . import metering, policy, service, tools
from .agents import AGENTS
from .drafting import draft
from .gateway import gateway

router = APIRouter(prefix="/ai", tags=["ai"])


class DraftIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=2000)


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant|ai)$")
    content: str = Field(max_length=8000)


class ChatIn(BaseModel):
    agent: str = Field("strategy", max_length=40)
    message: str = Field(min_length=1, max_length=4000)
    history: list[Turn] = Field(default_factory=list, max_length=40)
    context: dict[str, str] = Field(default_factory=dict)


class ActionIn(BaseModel):
    tool: str = Field(max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    agent: str = Field("workspace", max_length=40)


@router.post("/strategy-draft")
def strategy_draft(body: DraftIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    metering.check_quota(ctx)
    decision = policy.check_input(body.prompt)
    if not decision.allowed:
        raise HTTPException(422, decision.reply or policy.REFUSAL_ADVICE)
    result, trace = draft(body.prompt)
    ctx.audit("ai.strategy_draft", "ai", None, engine=result["engine"], prompt_chars=len(body.prompt),
              valid=result["valid"], needs_input=len(result["needs_input"]),
              attempts=[{k: a[k] for k in ("provider", "ok", "error", "skipped") if k in a} for a in trace.get("attempts", [])])
    metering.record(ctx, result["engine"], usage=trace.get("usage"))
    ctx.db.commit()
    return result


@router.get("/status")
def ai_status(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    """Whether an LLM is configured (honest mode label for the UI), limits and the disclaimer. Never returns keys."""
    return service.status()


@router.get("/agents")
def agents(ctx: Ctx = Depends(require(READ))) -> list[dict[str, Any]]:
    return [a.public() for a in AGENTS.values()]


@router.get("/tools")
def tool_registry(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return {
        "tools": tools.REGISTRY.public(),
        "hard_denied": sorted(tools.FORBIDDEN_TOOLS),
        "policy": "Read tools run immediately. Write tools only create proposals that you confirm. Order placement, "
                  "live deployment, risk-limit and kill-switch changes do not exist for WaveAI.",
    }


def _chat(body: ChatIn, ctx: Ctx) -> dict[str, Any]:
    if body.agent not in AGENTS:
        raise HTTPException(404, f"Unknown agent {body.agent}")
    return service.chat(ctx, body.agent, body.message, [t.model_dump() for t in body.history], body.context)


@router.post("/chat")
def chat(body: ChatIn, ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return _chat(body, ctx)


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/chat/stream")
def chat_stream(body: ChatIn, ctx: Ctx = Depends(require(READ))) -> StreamingResponse:
    """Server-sent events: ``meta``, one ``tool`` per tool card, ``delta`` text chunks, then ``done`` with the full turn.

    The turn (tools, guardrails, audit, metering) completes before the first byte, so a dropped stream never leaves
    a half-recorded action; chunks are then streamed so the UI can render progressively.
    """
    out = _chat(body, ctx)

    def gen() -> Iterator[str]:
        yield _sse("meta", {k: out[k] for k in ("id", "agent", "engine", "llm_used", "provider", "model", "refused")})
        for card in out["tool_calls"]:
            yield _sse("tool", card)
        for chunk in re.findall(r"\S+\s*|\s+", out["reply"] or ""):
            yield _sse("delta", {"text": chunk})
        yield _sse("done", out)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _tool_http(exc: tools.ToolError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.post("/actions", status_code=201)
def propose(body: ActionIn, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    """Create a write proposal from the UI. It still has to be confirmed; forbidden tools come back as denied (403)."""
    card = service.propose_action(ctx, body.tool, body.args, body.agent)
    if card["status"] == "denied":
        raise HTTPException(403, card.get("error") or "This action is not allowed for WaveAI")
    if card["status"] == "failed":
        raise HTTPException(422, card.get("error") or "Invalid action")
    return card


@router.post("/actions/{call_id}/confirm")
def confirm(call_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    try:
        return tools.confirm(ctx, call_id)
    except tools.ToolError as exc:
        raise _tool_http(exc) from exc


@router.post("/actions/{call_id}/cancel")
def cancel(call_id: uuid.UUID, ctx: Ctx = Depends(require(WRITE))) -> dict[str, Any]:
    try:
        return tools.cancel(ctx, call_id)
    except tools.ToolError as exc:
        raise _tool_http(exc) from exc


@router.get("/usage")
def usage(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    return metering.summary(ctx)


@router.get("/providers")
def providers(ctx: Ctx = Depends(require(READ))) -> dict[str, Any]:
    """Priority chain and live health of each LLM provider (no keys are ever returned)."""
    chain = gateway.status()
    return {"chain": chain, "fallback": "rule-based", "active": next((p["id"] for p in chain if p["state"] == "ready"), "rule-based")}


@router.post("/providers/reset")
def providers_reset(ctx: Ctx = Depends(require(ADMIN))) -> dict[str, Any]:
    gateway.reset()
    ctx.audit("ai.providers_reset", "ai", None)
    ctx.db.commit()
    return {"ok": True}
