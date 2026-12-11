"""NL -> Strategy DSL drafting, shared by ``POST /ai/strategy-draft`` and the strategy-builder agent.

Every draft, whichever engine wrote it, is re-run through ``wave_core.validator.validate_dsl`` here. A draft that
does not validate is never presented as ready: ``valid`` is false and ``needs_input`` says what is missing.
An LLM draft that fails validation is discarded and the deterministic rule-based parser answers instead.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from wave_core.indicators.registry import list_indicators
from wave_core.instruments import INSTRUMENTS
from wave_core.nl_parser import draft_strategy
from wave_core.validator import validate_dsl

from .gateway import AllProvidersExhausted, gateway
from .pii import redact

log = logging.getLogger("tw_api.ai")

EXAMPLE_DSL: dict[str, Any] = {
    "schema_version": "1.0", "name": "EMA crossover", "timeframe": "15m", "instruments": ["NSE:RELIANCE"],
    "entry": {"side": "long", "logic": "AND", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_above", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "exit": {"logic": "OR", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_below", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "risk": {"stop_loss_pct": 1.0, "target_pct": 2.0, "trailing_sl_pct": None, "partial_booking": []},
    "sizing": {"mode": "pct_capital", "value": 10},
    "session": {"start": "09:20", "end": "15:10", "square_off": "15:15"},
}


def indicator_names() -> str:
    try:
        return ", ".join(sorted(i["name"] for i in list_indicators()))
    except Exception:
        return "sma, ema, rsi, macd, bollinger, atr, vwap, supertrend"


def system_prompt() -> str:
    return (
        "You convert a trader's plain-English idea into TradingWave Strategy DSL v1 JSON. Reply with ONE JSON object: "
        '{"dsl": <strategy>, "needs_input": [questions for anything the user did not specify and you could not safely default], '
        '"assumptions": [defaults you applied]}.\n'
        "Rules: operands are {\"ind\": name, \"params\": {...}, \"output\"?: name} or {\"value\": number} or {\"price\": \"close|open|high|low\"}; "
        "ops are >, <, >=, <=, crosses_above, crosses_below; logic is AND or OR; timeframes 1m,3m,5m,15m,30m,1h,1d; "
        f"instruments MUST be chosen from this list only: {', '.join(INSTRUMENTS)}; sizing.mode is pct_capital, fixed_qty or fixed_amount. "
        f"Available indicators: {indicator_names()}.\n"
        "Never promise returns, never give investment advice, never add live-trading or broker instructions.\n"
        f"Example: {json.dumps(EXAMPLE_DSL)}"
    )


def fix_instruments(dsl: dict[str, Any]) -> list[str]:
    """Map near-miss symbols (NSE:NIFTY-FUT, NIFTY, NSE:NIFTY) onto the instrument master; returns notes."""
    notes: list[str] = []
    out = []
    for sym in dsl.get("instruments") or []:
        s = str(sym).strip().upper()
        if s in INSTRUMENTS:
            out.append(s)
            continue
        base = s.split(":", 1)[-1]
        cands = [k for k in INSTRUMENTS if k.split(":", 1)[1] in (base, f"{base}-FUT", base.replace("50", "") + "-FUT")]
        if cands:
            out.append(cands[0])
            notes.append(f"Mapped {sym} to {cands[0]} from the instrument master")
        else:
            out.append(s)
    if out:
        dsl["instruments"] = out
    return notes


def _llm_draft(prompt: str) -> dict[str, Any]:
    try:
        data, trace = gateway.complete_json(system_prompt(), redact(prompt))
    except AllProvidersExhausted as exc:
        return {"_trace": {"attempts": exc.attempts}}
    except Exception as exc:  # never let an LLM quirk break drafting; rule-based takes over
        log.exception("LLM draft failed")
        return {"_trace": {"attempts": [], "rejected": f"{type(exc).__name__}: {str(exc)[:160]}"}}
    dsl = data.get("dsl") if isinstance(data.get("dsl"), dict) else data
    fixes = fix_instruments(dsl) if isinstance(dsl, dict) else []
    v = validate_dsl(dsl)
    if not v.valid:
        trace["rejected"] = "failed validation: " + "; ".join(str(e) for e in v.errors[:3])
        return {"_trace": trace}
    needs = [str(x) for x in data.get("needs_input", []) if x][:10]
    return {
        "dsl": dsl, "preview": v.preview, "needs_input": needs,
        "assumptions": ([str(x) for x in data.get("assumptions", []) if x] + fixes)[:10],
        "valid": not needs, "errors": [], "_trace": trace,
    }


def draft(prompt: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (result, trace). ``result`` always carries engine/valid/needs_input/errors/preview/dsl."""
    trace: dict[str, Any] = {}
    out = _llm_draft(prompt) if gateway.configured() else {"_trace": {"attempts": [
        {"provider": p.id, "skipped": "no_key"} for p in gateway.priority()]}}
    trace = out.pop("_trace", {}) or {}
    if "dsl" in out:
        result, engine, llm_used = out, f"llm:{trace['provider']}", True
    else:
        result, engine, llm_used = draft_strategy(prompt).to_dict(), "rule-based", False
    # Final gate, whatever wrote the draft: the DSL validator decides.
    v = validate_dsl(result["dsl"])
    result["valid"] = bool(v.valid and not result.get("needs_input"))
    result["errors"] = [str(e) for e in v.errors]
    result["warnings"] = [str(w) for w in v.warnings]
    if v.valid:
        result["preview"] = v.preview
    if not v.valid and not result.get("needs_input"):
        result["needs_input"] = [f"fix: {e}" for e in result["errors"][:5]] or ["Describe the entry and exit rules."]
    result["status"] = "ready" if result["valid"] else "needs_input"
    # With no provider configured the mode is already shown as rule-based; a note only explains a fallback.
    note = None if llm_used or not gateway.configured() else (trace.get("rejected") or "; ".join(
        f"{a['provider']}: {a.get('error') or a.get('skipped')}" for a in trace.get("attempts", [])) or None)
    return result | {
        "engine": engine, "llm_used": llm_used,
        "provider": trace.get("label") if llm_used else None,
        "model": trace.get("model") if llm_used else None,
        "llm_note": note,
    }, trace
