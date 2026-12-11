"""WaveAI tool registry (FR-AI-001): an explicit allow-list with declared read/write access.

Enforcement lives here, server-side, not in prompts:

* Only tools registered in ``REGISTRY`` exist for agents. Registration refuses any tool whose name falls in the
  hard-deny list (orders, live deployment, risk limits, kill switch, broker, funds), so such a tool cannot be added
  by accident. ``invoke`` refuses any name not registered, any name in the deny list and any tool outside the
  calling agent's own allow-list, records the attempt as ``denied`` and writes ``ai.tool_denied`` to the audit chain.
* ``read`` tools run immediately against the caller's tenant (same RBAC + tenancy as the REST API).
* ``write`` tools never run when an agent asks. They are validated and stored as a *proposal*; only the same user
  confirming it with ``POST /ai/actions/{id}/confirm`` runs it, with the stored arguments. Writes are limited to:
  saving a draft strategy, starting a backtest, starting a paper (simulated) deployment.
* This module imports nothing from the broker gateway; the security tests assert that statically.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from wave_core.dsl import StrategyDSL
from wave_core.indicators.registry import list_indicators
from wave_core.instruments import get_instrument, normalize_symbol, search_instruments
from wave_core.synthetic import SyntheticDataError, generate_bars
from wave_core.validator import validate_dsl

from ...core.db import utcnow
from ...core.deps import WRITE, Ctx
from ..backtest import router as backtest_api
from ..billing import entitlements
from ..market_data.router import now_ist
from ..paper import router as paper_api
from ..strategy import router as strategy_api
from .models import AiToolCall
from .pii import redact_obj

READ_ACCESS = "read"
WRITE_ACCESS = "write"
PROPOSAL_TTL = timedelta(minutes=30)

# Capabilities that must never exist in the AI registry (FR-AI-001). Exact names an LLM might try ...
FORBIDDEN_TOOLS = frozenset({
    "place_order", "modify_order", "cancel_order", "place_live_order", "submit_order", "execute_trade",
    "deploy_live", "start_live_deployment", "go_live", "enable_live_trading",
    "set_risk_limits", "change_risk_limit", "update_risk_limits", "set_max_loss",
    "release_kill_switch", "disable_kill_switch", "toggle_kill_switch",
    "link_broker", "broker_login", "transfer_funds", "withdraw_funds",
})
# ... and any name containing these stems is refused at registration and at invocation.
FORBIDDEN_STEMS = re.compile(r"order|live|risk_?limit|limit|kill|broker|fund|withdraw|transfer|margin|trade_?exec", re.IGNORECASE)


class ToolError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class ToolDenied(ToolError):
    def __init__(self, message: str) -> None:
        super().__init__(message, 403)


@dataclass(frozen=True)
class Tool:
    name: str
    access: str
    description: str
    params: dict[str, str]
    handler: Callable[[Ctx, dict[str, Any]], dict[str, Any]]
    # write tools: validates/normalises args at proposal time and returns a one-line summary for the confirm card
    prepare: Callable[[Ctx, dict[str, Any]], tuple[dict[str, Any], str]] | None = None
    label: str = ""

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label or self.name.replace("_", " ").capitalize(),
                "access": self.access, "requires_confirmation": self.access == WRITE_ACCESS,
                "description": self.description, "params": self.params}


def is_forbidden(name: str) -> bool:
    return name in FORBIDDEN_TOOLS or bool(FORBIDDEN_STEMS.search(name or ""))


@dataclass
class ToolRegistry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> Tool:
        if is_forbidden(tool.name):
            raise ValueError(f"tool {tool.name!r} is a forbidden capability and cannot be registered")
        if tool.access not in (READ_ACCESS, WRITE_ACCESS):
            raise ValueError(f"tool {tool.name!r} must declare read or write access")
        if tool.access == WRITE_ACCESS and tool.prepare is None:
            raise ValueError(f"write tool {tool.name!r} needs a prepare step (proposal validation)")
        self.tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool | None:
        return None if is_forbidden(name) else self.tools.get(name)

    def public(self) -> list[dict[str, Any]]:
        return [t.public() for t in self.tools.values()]


REGISTRY = ToolRegistry()


def _tool(name: str, access: str, description: str, params: dict[str, str], *, label: str = "",
          prepare: Callable[[Ctx, dict[str, Any]], tuple[dict[str, Any], str]] | None = None):
    def deco(fn: Callable[[Ctx, dict[str, Any]], dict[str, Any]]) -> Callable[[Ctx, dict[str, Any]], dict[str, Any]]:
        REGISTRY.register(Tool(name, access, description, params, fn, prepare, label))
        return fn
    return deco


# ------------------------------------------------------------------ helpers

def _uuid(args: dict[str, Any], key: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(args.get(key)))
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{key} must be a valid id") from exc


def _http(fn: Callable[[], Any]) -> Any:
    """Call a REST handler and turn its HTTPException into a ToolError (same validation as the UI path)."""
    try:
        return fn()
    except HTTPException as exc:
        raise ToolError(str(exc.detail), exc.status_code) from exc


def _strategy_brief(s: dict[str, Any]) -> dict[str, Any]:
    dsl = s.get("dsl") or {}
    return {"id": s["id"], "name": s["name"], "version": s["latest_version"], "timeframe": dsl.get("timeframe"),
            "instruments": dsl.get("instruments"), "side": (dsl.get("entry") or {}).get("side"),
            "tags": s.get("tags", []), "updated_at": s.get("updated_at"), "risk": dsl.get("risk"),
            "sizing": dsl.get("sizing")}


def trade_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {"count": 0}
    pnls = [float(t.get("pnl", 0)) for t in trades]
    gross = [float(t.get("gross_pnl", t.get("pnl", 0))) for t in trades]
    charges = sum(float(t.get("charges", 0)) for t in trades)
    reasons: dict[str, int] = {}
    for t in trades:
        reasons[str(t.get("reason", "?"))] = reasons.get(str(t.get("reason", "?")), 0) + 1
    streak = worst = 0
    for p in pnls:
        streak = streak + 1 if p < 0 else 0
        worst = max(worst, streak)
    srt = sorted(pnls, reverse=True)
    top_share = (sum(srt[: max(1, len(srt) // 10)]) / sum(p for p in pnls if p > 0)) if any(p > 0 for p in pnls) else None
    return {
        "count": len(trades), "long": sum(1 for t in trades if t.get("side") == "long"),
        "short": sum(1 for t in trades if t.get("side") == "short"),
        "exit_reasons": reasons, "max_consecutive_losses": worst,
        "gross_pnl": round(sum(gross), 2), "charges": round(charges, 2),
        "charges_share_of_gross": round(charges / abs(sum(gross)), 4) if sum(gross) else None,
        "top_decile_share_of_profits": round(top_share, 4) if top_share is not None else None,
        "largest_win": round(max(pnls), 2), "largest_loss": round(min(pnls), 2),
    }


# ------------------------------------------------------------------ read tools

@_tool("list_strategies", READ_ACCESS, "List your saved strategies (name, version, timeframe, instruments).",
       {"q": "optional name filter"}, label="List strategies")
def list_strategies(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    rows = strategy_api.list_strategies(ctx=ctx, folder=None, tag=None, q=(str(args.get("q") or "")[:100] or None))
    return {"strategies": [_strategy_brief(s) for s in rows[:25]], "total": len(rows)}


@_tool("get_strategy", READ_ACCESS, "Read one strategy's latest DSL, plain-English preview and validation.",
       {"strategy_id": "strategy id"}, label="Read strategy")
def get_strategy(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    s = _http(lambda: strategy_api.get_one(_uuid(args, "strategy_id"), ctx))
    v = validate_dsl(s["dsl"])
    return {"strategy": _strategy_brief(s), "dsl": s["dsl"], "preview": v.preview, "valid": v.valid,
            "warnings": [str(w) for w in v.warnings]}


@_tool("validate_dsl", READ_ACCESS, "Validate a Strategy DSL object and return errors, warnings and a preview.",
       {"dsl": "Strategy DSL v1 object"}, label="Validate DSL")
def validate(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    dsl = args.get("dsl")
    if not isinstance(dsl, dict):
        raise ToolError("dsl must be a JSON object")
    return validate_dsl(dsl).to_dict()


@_tool("draft_strategy", READ_ACCESS, "Turn a plain-English idea into a validated DSL draft (nothing is saved).",
       {"prompt": "the idea in plain English"}, label="Draft strategy")
def draft_strategy_tool(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .drafting import draft

    prompt = str(args.get("prompt") or "").strip()
    if len(prompt) < 3:
        raise ToolError("prompt is too short")
    result, trace = draft(prompt[:2000])
    return result | {"_usage": trace.get("usage")}


@_tool("list_backtests", READ_ACCESS, "List recent backtest runs with headline metrics.",
       {"strategy_id": "optional strategy id", "limit": "max rows (default 10)"}, label="List backtests")
def list_backtests(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    sid = _uuid(args, "strategy_id") if args.get("strategy_id") else None
    limit = max(1, min(int(args.get("limit") or 10), 50))
    rows = backtest_api.list_backtests(ctx=ctx, strategy_id=sid, limit=limit)
    return {"backtests": [{k: r[k] for k in ("id", "status", "strategy_id", "strategy_version", "symbol", "timeframe",
                                              "start", "end", "capital", "metrics", "synthetic", "error", "created_at")}
                          for r in rows]}


@_tool("get_backtest", READ_ACCESS, "Read one backtest: config, metrics and trade statistics.",
       {"backtest_id": "backtest id"}, label="Read backtest")
def get_backtest(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    r = _http(lambda: backtest_api.get_backtest(_uuid(args, "backtest_id"), ctx))
    trades = r.get("trades") or []
    return {k: r.get(k) for k in ("id", "status", "strategy_id", "strategy_version", "symbol", "timeframe", "start",
                                   "end", "capital", "slippage_bps", "charges_model", "metrics", "result_hash",
                                   "synthetic", "data_source", "error", "notes", "disclaimer")} | {
        "trade_stats": trade_stats(trades), "equity_points": len(r.get("equity_curve") or [])}


@_tool("list_paper_accounts", READ_ACCESS, "List your paper (simulated) accounts with equity and P&L.", {},
       label="List paper accounts")
def list_paper_accounts(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    return {"accounts": paper_api.list_accounts(ctx=ctx), "simulated": True}


@_tool("get_paper_account", READ_ACCESS, "Read one paper account: P&L, open positions, deployments, recent fills.",
       {"account_id": "paper account id"}, label="Read paper account")
def get_paper_account(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    aid = _uuid(args, "account_id")
    pnl = _http(lambda: paper_api.account_pnl(aid, ctx))
    positions = _http(lambda: paper_api.account_positions(aid, ctx))
    deployments = paper_api.list_deployments(ctx=ctx, account_id=aid)
    fills = paper_api.account_orders(aid, ctx, limit=20)
    return {"pnl": pnl, "positions": positions, "deployments": deployments, "recent_fills": fills, "simulated": True}


@_tool("list_indicators", READ_ACCESS, "Search the indicator catalogue (parameters, outputs).",
       {"q": "optional name/category filter"}, label="Indicator catalogue")
def indicators(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    q = str(args.get("q") or "").strip().lower()
    rows = list_indicators()
    if q:
        rows = [i for i in rows if q in i["name"] or q in i["label"].lower() or q in i.get("category", "")]
    return {"indicators": rows, "total": len(rows)}


@_tool("search_instruments", READ_ACCESS, "Search the instrument master (symbol, segment, lot size).",
       {"q": "symbol or name"}, label="Search instruments")
def instruments(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    return {"instruments": [i.to_public() for i in search_instruments(str(args.get("q") or "")[:40], 20)]}


@_tool("market_snapshot", READ_ACCESS,
       "Descriptive statistics of recent bars for one instrument (synthetic data; no forecasts).",
       {"symbol": "e.g. NSE:RELIANCE", "timeframe": "1d (default) or intraday", "days": "lookback days (default 90)"},
       label="Market snapshot")
def market_snapshot(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    sym = normalize_symbol(str(args.get("symbol") or ""))
    if get_instrument(sym) is None:
        raise ToolError(f"Unknown instrument {sym}", 404)
    tf = str(args.get("timeframe") or "1d")
    days = max(5, min(int(args.get("days") or 90), 365))
    now = now_ist()
    try:
        b = generate_bars(sym, tf, now.date() - timedelta(days=days), now.date(), until=now)
    except (SyntheticDataError, KeyError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    if len(b) < 2:
        raise ToolError("not enough bars in that window")
    close = np.asarray([float(x) for x in b.close])
    rets = np.diff(np.log(close))
    return {
        "symbol": sym, "timeframe": tf, "bars": len(b), "from": b.ts[0].isoformat(), "to": b.ts[-1].isoformat(),
        "last_close": round(close[-1], 2), "high": round(float(max(b.high)), 2), "low": round(float(min(b.low)), 2),
        "change_pct_over_window": round((close[-1] / close[0] - 1) * 100, 2),
        "bar_return_stdev_pct": round(float(np.std(rets)) * 100, 3),
        "avg_volume": int(np.mean([int(v) for v in b.volume])), "synthetic": True,
        "note": "Synthetic bars from the deterministic generator; descriptive only, not a forecast.",
    }


DSL_OPS = [">", "<", ">=", "<=", "crosses_above", "crosses_below"]


@_tool("dsl_reference", READ_ACCESS, "Strategy DSL v1 reference: fields, operands, operators, an example.", {},
       label="DSL reference")
def dsl_reference(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from .drafting import EXAMPLE_DSL

    schema = StrategyDSL.model_json_schema()
    return {
        "schema_version": "1.0", "fields": list(schema.get("properties", {})), "required": schema.get("required", []),
        "operands": ['{"ind": name, "params": {...}, "output"?: name, "shift"?: n}', '{"value": number}',
                     '{"price": "close|open|high|low"}'],
        "operators": DSL_OPS, "logic": ["AND", "OR"], "timeframes": ["1m", "3m", "5m", "15m", "30m", "1h", "1d"],
        "sizing_modes": ["pct_capital", "fixed_qty", "fixed_amount"], "example": EXAMPLE_DSL,
    }


API_REFERENCE: list[dict[str, str]] = [
    {"method": "POST", "path": "/api/v1/auth/login", "what": "Email + password login; returns a bearer token (or an MFA challenge)."},
    {"method": "GET", "path": "/api/v1/strategies", "what": "List strategies (filters: folder, tag, q)."},
    {"method": "POST", "path": "/api/v1/strategies", "what": "Create a strategy from a DSL object (validated)."},
    {"method": "PUT", "path": "/api/v1/strategies/{id}", "what": "Update; a changed DSL creates a new immutable version."},
    {"method": "POST", "path": "/api/v1/strategies/validate", "what": "Validate a DSL object without saving it."},
    {"method": "POST", "path": "/api/v1/backtests", "what": "Run a backtest: strategy_id, start, end, capital, slippage_bps."},
    {"method": "GET", "path": "/api/v1/backtests/{id}", "what": "Backtest result: metrics, equity curve, trades."},
    {"method": "POST", "path": "/api/v1/paper/accounts", "what": "Create a paper (virtual) account."},
    {"method": "POST", "path": "/api/v1/paper/deployments", "what": "Start a paper deployment of a strategy."},
    {"method": "POST", "path": "/api/v1/paper/deployments/{id}/step", "what": "Advance the paper clock by closed bars."},
    {"method": "GET", "path": "/api/v1/indicators", "what": "Indicator catalogue with parameters and outputs."},
    {"method": "GET", "path": "/api/v1/instruments", "what": "Instrument master search (q, limit)."},
    {"method": "GET", "path": "/api/v1/bars", "what": "OHLCV bars (symbol, timeframe, start, end); synthetic for now."},
    {"method": "POST", "path": "/api/v1/ai/chat", "what": "Talk to a WaveAI agent; write actions come back as proposals."},
    {"method": "POST", "path": "/api/v1/ai/actions/{id}/confirm", "what": "Confirm a WaveAI write proposal."},
]


@_tool("api_reference", READ_ACCESS, "TradingWave REST API reference (endpoints and what they do).",
       {"topic": "optional filter, e.g. backtest"}, label="API reference")
def api_reference(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    t = str(args.get("topic") or "").lower().strip()
    rows = [r for r in API_REFERENCE if not t or t in r["path"].lower() or t in r["what"].lower()]
    return {"endpoints": rows or API_REFERENCE, "base_url": "/api/v1", "auth": "Authorization: Bearer <token>",
            "docs": "/api/v1/docs", "note": "No endpoint places live orders; /live/* returns 403."}


# ------------------------------------------------------------------ write tools (proposal -> confirm)

def _prep_create(ctx: Ctx, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    dsl = args.get("dsl")
    if not isinstance(dsl, dict):
        raise ToolError("dsl must be a JSON object")
    v = validate_dsl(dsl)
    if not v.valid or v.strategy is None:
        raise ToolError("The draft does not validate yet: " + "; ".join(str(e) for e in v.errors[:3]), 422)
    clean = v.strategy.model_dump(mode="json")
    name = str(args.get("name") or clean.get("name") or "WaveAI draft").strip()[:200]
    return {"dsl": clean, "name": name}, f"Save “{name}” as a draft strategy ({clean['timeframe']}, {', '.join(clean['instruments'])})"


@_tool("create_draft_strategy", WRITE_ACCESS, "Save a validated DSL draft as a new strategy (origin=ai, tagged draft).",
       {"dsl": "validated Strategy DSL", "name": "optional name"}, label="Save draft strategy", prepare=_prep_create)
def create_draft_strategy(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    body = strategy_api.StrategyIn(name=args["name"], tags=["waveai", "draft"], dsl=args["dsl"], origin="ai")
    s = _http(lambda: (entitlements.enforce(ctx, "strategies"), strategy_api.create_strategy(body, ctx))[1])
    return {"strategy": _strategy_brief(s), "ref": f"strategy:{s['id']}"}


def _default_range() -> tuple[date, date]:
    today = now_ist().date()
    return today - timedelta(days=120), today - timedelta(days=1)


def _default_capital(symbol: str, start: date, end: date) -> int:
    """₹10 lakh, or for futures enough virtual capital to hold one lot at the window's highest close (+20%),
    rounded up to the next ₹10 lakh (the engine uses no leverage)."""
    inst = get_instrument(symbol)
    if inst is None or inst.kind != "future":
        return 1_000_000
    try:
        b = generate_bars(symbol, "1d", start, end)
        top = max(float(x) for x in b.close) if len(b) else 0.0
    except (SyntheticDataError, KeyError, ValueError):
        top = 0.0
    need = top * inst.lot_size * 1.2
    return max(1_000_000, int(-(-need // 1_000_000)) * 1_000_000)


def _prep_backtest(ctx: Ctx, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    sid = _uuid(args, "strategy_id")
    s = _http(lambda: strategy_api.get_one(sid, ctx))
    d0, d1 = _default_range()
    try:
        start = date.fromisoformat(str(args["start"])) if args.get("start") else d0
        end = date.fromisoformat(str(args["end"])) if args.get("end") else d1
        sym = normalize_symbol(str(args.get("symbol") or (s["dsl"].get("instruments") or [""])[0]))
        capital = Decimal(str(args.get("capital") or _default_capital(sym, start, end)))
        slippage = Decimal(str(args.get("slippage_bps") if args.get("slippage_bps") is not None else "5"))
    except (ValueError, ArithmeticError) as exc:
        raise ToolError(f"bad backtest parameters: {exc}") from exc
    try:
        backtest_api.BacktestIn(strategy_id=sid, start=start, end=end, capital=capital, slippage_bps=slippage)
    except ValidationError as exc:
        raise ToolError("bad backtest parameters: " + "; ".join(e["msg"] for e in exc.errors()[:3]), 422) from exc
    clean = {"strategy_id": str(sid), "start": start.isoformat(), "end": end.isoformat(), "capital": str(capital),
             "slippage_bps": str(slippage)}
    for k in ("symbol", "timeframe"):
        if args.get(k):
            clean[k] = str(args[k])
    return clean, (f"Backtest “{s['name']}” v{s['latest_version']} from {clean['start']} to {clean['end']} with "
                   f"₹{capital:,.0f} virtual capital, {slippage} bps slippage (synthetic data)")


@_tool("start_backtest", WRITE_ACCESS, "Run a backtest of a saved strategy on historical (synthetic) data.",
       {"strategy_id": "saved strategy id", "start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "capital": "virtual capital",
        "slippage_bps": "slippage in basis points"}, label="Start backtest", prepare=_prep_backtest)
def start_backtest(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    body = backtest_api.BacktestIn(
        strategy_id=uuid.UUID(args["strategy_id"]), start=date.fromisoformat(args["start"]),
        end=date.fromisoformat(args["end"]), capital=Decimal(args["capital"]),
        slippage_bps=Decimal(args["slippage_bps"]), symbol=args.get("symbol"), timeframe=args.get("timeframe"))
    out = _http(lambda: (entitlements.enforce(ctx, "backtests_per_day"), backtest_api.create_backtest(body, ctx))[1])
    return out | {"ref": f"backtest:{out['id']}"}


def _prep_paper(ctx: Ctx, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    sid, aid = _uuid(args, "strategy_id"), _uuid(args, "account_id")
    s = _http(lambda: strategy_api.get_one(sid, ctx))
    accounts = {a["id"]: a for a in paper_api.list_accounts(ctx=ctx)}
    if str(aid) not in accounts:
        raise ToolError("Paper account not found", 404)
    clean = {"strategy_id": str(sid), "account_id": str(aid)}
    for k in ("symbol", "timeframe"):
        if args.get(k):
            clean[k] = str(args[k])
    return clean, (f"Start a paper (simulated) deployment of “{s['name']}” v{s['latest_version']} in paper account "
                   f"“{accounts[str(aid)]['name']}”. No real orders are placed.")


@_tool("start_paper_deployment", WRITE_ACCESS, "Deploy a saved strategy to a paper (simulated) account.",
       {"strategy_id": "saved strategy id", "account_id": "paper account id"}, label="Start paper deployment",
       prepare=_prep_paper)
def start_paper_deployment(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    body = paper_api.DeploymentIn(account_id=uuid.UUID(args["account_id"]), strategy_id=uuid.UUID(args["strategy_id"]),
                                  symbol=args.get("symbol"), timeframe=args.get("timeframe"))
    out = _http(lambda: (entitlements.enforce(ctx, "paper_deployments"), paper_api.deploy(body, ctx))[1])
    return {"deployment": out, "ref": f"paper_deployment:{out['id']}", "simulated": True}


# ------------------------------------------------------------------ invocation

def _row_public(row: AiToolCall, tool: Tool | None, result: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id), "tool": row.tool, "label": tool.label if tool else row.tool, "access": row.access,
        "status": row.status, "summary": row.summary, "args": row.args, "agent": row.agent,
        "requires_confirmation": row.status == "proposed", "result_ref": row.result_ref, "error": row.error,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None, "result": result,
    }


def _record(ctx: Ctx, agent: str, name: str, access: str, status: str, args: dict[str, Any], summary: str = "",
            error: str | None = None, expires: bool = False) -> AiToolCall:
    row = AiToolCall(user_id=ctx.user_id, agent=agent[:40], tool=name[:64], access=access, status=status,
                     args=redact_obj(args) if status in ("denied", "failed") else args, summary=summary[:300],
                     error=(error or None) and error[:300], expires_at=utcnow() + PROPOSAL_TTL if expires else None)
    ctx.db.add(row)
    ctx.db.flush()
    return row


def deny(ctx: Ctx, agent: str, name: str, args: dict[str, Any], reason: str) -> dict[str, Any]:
    row = _record(ctx, agent, name, "denied", "denied", args, f"Refused: {name}", reason)
    ctx.audit("ai.tool_denied", "ai_tool_call", row.id, agent=agent, tool=name[:64], reason=reason)
    return _row_public(row, None)


def invoke(ctx: Ctx, agent: str, allowed: frozenset[str] | set[str], name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Run a read tool or create a write proposal. Never raises for a denial: the card says what was refused."""
    args = dict(args or {})
    name = str(name or "")[:64]
    if is_forbidden(name):
        return deny(ctx, agent, name, args, "forbidden capability: AI cannot place orders, deploy live or change limits")
    tool = REGISTRY.get(name)
    if tool is None:
        return deny(ctx, agent, name, args, "unknown tool")
    if name not in allowed:
        return deny(ctx, agent, name, args, f"tool not available to the {agent} agent")
    if tool.access == WRITE_ACCESS:
        return propose(ctx, agent, name, args)
    try:
        result = tool.handler(ctx, args)
    except ToolError as exc:
        row = _record(ctx, agent, name, READ_ACCESS, "failed", args, tool.label, str(exc))
        return _row_public(row, tool)
    usage = result.pop("_usage", None) if isinstance(result, dict) else None
    row = _record(ctx, agent, name, READ_ACCESS, "executed", {k: v for k, v in args.items() if k != "dsl"}, tool.label)
    out = _row_public(row, tool, result)
    if usage:
        out["_usage"] = usage
    return out


def propose(ctx: Ctx, agent: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    tool = REGISTRY.get(name)
    if tool is None or tool.access != WRITE_ACCESS or tool.prepare is None:
        return deny(ctx, agent, name, args, "not an allowed write action")
    if ctx.role not in WRITE:
        return deny(ctx, agent, name, args, f"role '{ctx.role}' cannot run write actions")
    try:
        clean, summary = tool.prepare(ctx, args)
    except ToolError as exc:
        row = _record(ctx, agent, name, WRITE_ACCESS, "failed", args, tool.label, str(exc))
        return _row_public(row, tool)
    row = _record(ctx, agent, name, WRITE_ACCESS, "proposed", clean, summary, expires=True)
    ctx.audit("ai.tool_proposed", "ai_tool_call", row.id, agent=agent, tool=name, summary=summary)
    return _row_public(row, tool)


def _own_call(ctx: Ctx, call_id: uuid.UUID) -> AiToolCall:
    row = ctx.db.execute(select(AiToolCall).where(AiToolCall.id == call_id, AiToolCall.user_id == ctx.user_id)
                         ).scalar_one_or_none()
    if row is None:  # other users' (and other tenants') proposals are invisible
        raise ToolError("Action not found", 404)
    return row


def confirm(ctx: Ctx, call_id: uuid.UUID) -> dict[str, Any]:
    """Run a proposed write with its stored, server-validated arguments. Only the proposing user may confirm."""
    row = _own_call(ctx, call_id)
    tool = REGISTRY.get(row.tool)
    if row.status != "proposed":
        raise ToolError(f"This action is already {row.status}", 409)
    if tool is None or tool.access != WRITE_ACCESS or row.access != WRITE_ACCESS or is_forbidden(row.tool):
        raise ToolDenied("This action is not allowed")
    if row.expires_at and row.expires_at < utcnow():
        row.status, row.decided_at = "expired", utcnow()
        ctx.db.commit()
        raise ToolError("This proposal expired; ask WaveAI again", 410)
    args, rid = dict(row.args), row.id
    try:
        result = tool.handler(ctx, args)  # the REST handler commits its own transaction (and audit entry)
    except ToolError as exc:
        ctx.db.rollback()
        row = _own_call(ctx, rid)
        row.status, row.error, row.decided_at = "failed", str(exc)[:300], utcnow()
        ctx.audit("ai.tool_failed", "ai_tool_call", row.id, tool=row.tool, error=str(exc)[:300])
        ctx.db.commit()
        raise
    row = _own_call(ctx, rid)
    row.status, row.result_ref, row.decided_at = "confirmed", str(result.get("ref"))[:80], utcnow()
    ctx.audit("ai.tool_confirmed", "ai_tool_call", row.id, tool=row.tool, result_ref=row.result_ref)
    ctx.db.commit()
    return _row_public(row, tool, result)


def cancel(ctx: Ctx, call_id: uuid.UUID) -> dict[str, Any]:
    row = _own_call(ctx, call_id)
    if row.status != "proposed":
        raise ToolError(f"This action is already {row.status}", 409)
    row.status, row.decided_at = "cancelled", utcnow()
    ctx.audit("ai.tool_cancelled", "ai_tool_call", row.id, tool=row.tool)
    ctx.db.commit()
    return _row_public(row, REGISTRY.get(row.tool))
