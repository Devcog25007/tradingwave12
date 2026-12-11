"""WaveAI agents.

Each agent is a narrow role with its own tool allow-list. An agent always gathers its facts deterministically
through read tools first (so the answer is grounded in the user's own data, and works with no LLM), then either:

* **LLM mode** - a provider from the gateway writes the reply from those facts and may ask for more read tools or
  propose a write (which becomes a confirm card), or
* **Rule-based mode** - the agent composes the reply itself from the same facts.

Agents never see broker data and have no tool that can place orders, deploy live or change risk limits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from wave_core.indicators.registry import list_indicators
from wave_core.instruments import INSTRUMENTS

Call = Callable[[str, dict[str, Any]], dict[str, Any]]  # invoke a tool, returns its card (with "result")

READ_COMMON = frozenset({"list_strategies", "get_strategy", "list_indicators", "search_instruments", "dsl_reference"})


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    tagline: str
    description: str
    tools: frozenset[str]
    starters: tuple[str, ...]
    focus: str
    gather: Callable[[Call, str, dict[str, Any]], dict[str, Any]]
    compose: Callable[[str, dict[str, Any]], str]
    context: tuple[str, ...] = field(default_factory=tuple)  # which context ids the UI may pass

    def public(self) -> dict[str, Any]:
        from .tools import REGISTRY

        tools = [REGISTRY.tools[t].public() for t in sorted(self.tools) if t in REGISTRY.tools]
        return {"id": self.id, "name": self.name, "tagline": self.tagline, "description": self.description,
                "starters": list(self.starters), "context": list(self.context), "tools": tools,
                "can_write": any(t["access"] == "write" for t in tools)}


# ------------------------------------------------------------------ formatting helpers

def inr(x: Any) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    sign = "-" if v < 0 else ""
    return f"{sign}₹{abs(v):,.0f}"


def pct(x: Any, digits: int = 1) -> str:
    try:
        return f"{float(x) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "n/a"


def num(x: Any, digits: int = 2) -> str:
    try:
        return f"{float(x):.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def _result(card: dict[str, Any]) -> dict[str, Any]:
    return card.get("result") or {} if card.get("status") == "executed" else {}


def _symbols_in(text: str) -> list[str]:
    """Instruments named in the text, one per ticker: the future if "fut" is mentioned, else NSE before BSE."""
    t = text.upper()
    wants_fut = bool(re.search(r"\bFUT(?:URES?)?\b|\bF&O\b", t))
    by_ticker: dict[str, list[str]] = {}
    for sym in INSTRUMENTS:
        ticker = sym.split(":", 1)[1].replace("-FUT", "")
        if re.search(rf"(?<![A-Z0-9]){re.escape(ticker)}(?![A-Z0-9])", t):
            by_ticker.setdefault(ticker, []).append(sym)
    out = []
    for syms in by_ticker.values():
        futs = [s for s in syms if s.endswith("-FUT")]
        eq = sorted((s for s in syms if not s.endswith("-FUT")), key=lambda s: (not s.startswith("NSE:"), s))
        out.append((futs if wants_fut and futs else eq or futs)[0])
    return out[:3]


def _indicators_in(text: str) -> list[str]:
    t = text.lower()
    names = [i["name"] for i in list_indicators()]
    alias = {"bollinger bands": "bollinger", "bb": "bollinger", "moving average": "sma", "williams": "williams_r",
             "stochastic": "stochastic", "parabolic sar": "psar", "momentum": "mom"}
    found = [n for n in names if re.search(rf"\b{re.escape(n)}\b", t)]
    found += [v for k, v in alias.items() if k in t and v not in found]
    return found[:4]


# ------------------------------------------------------------------ strategy builder

_EXPLAIN = re.compile(r"\b(explain|describe|what does|summari[sz]e|review|check)\b", re.IGNORECASE)


def _strategy_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    if ctx.get("strategy_id") and _EXPLAIN.search(msg):
        facts["strategy"] = _result(call("get_strategy", {"strategy_id": ctx["strategy_id"]}))
        return facts
    card = call("draft_strategy", {"prompt": msg})
    d = _result(card)
    if d:
        facts["draft"] = d
        if d.get("valid"):
            facts["proposal"] = call("create_draft_strategy", {"dsl": d["dsl"], "name": d["dsl"].get("name")})
    return facts


def _strategy_compose(msg: str, f: dict[str, Any]) -> str:
    if f.get("strategy"):
        s = f["strategy"]
        warn = "".join(f"\n- {w}" for w in s.get("warnings", []))
        return (f"**{s['strategy']['name']}** (v{s['strategy']['version']}) reads as:\n\n{s.get('preview')}"
                + (f"\n\nValidator warnings:{warn}" if warn else "\n\nIt passes the DSL validator with no warnings."))
    d = f.get("draft")
    if not d:
        return "I couldn't draft that. Describe the instrument, timeframe, entry and exit rules, and stop loss."
    lines = []
    if d.get("valid"):
        lines.append("Here's a draft that passes the DSL validator:")
    else:
        lines.append("I drafted what I could, but it **needs your input** before it can be saved:")
    lines.append(f"\n{d.get('preview') or ''}")
    if d.get("needs_input"):
        lines.append("\nTell me:" + "".join(f"\n- {n}" for n in d["needs_input"]))
    if d.get("assumptions"):
        lines.append("\nDefaults I applied:" + "".join(f"\n- {a}" for a in d["assumptions"]))
    if d.get("valid"):
        lines.append("\nNothing is saved yet. Confirm **Save draft strategy** below, then backtest it or open it in the builder.")
    return "\n".join(lines)


# ------------------------------------------------------------------ backtest explainer

def _bt_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    bid = ctx.get("backtest_id")
    if not bid:
        lst = _result(call("list_backtests", {"strategy_id": ctx.get("strategy_id"), "limit": 5}))
        done = [b for b in lst.get("backtests", []) if b.get("status") == "completed"]
        if not done:
            return {"none": True}
        bid = done[0]["id"]
    return {"backtest": _result(call("get_backtest", {"backtest_id": bid}))}


def backtest_flags(b: dict[str, Any]) -> list[str]:
    m, ts = b.get("metrics") or {}, b.get("trade_stats") or {}
    out = []
    n = int(m.get("trades") or 0)
    skipped = [x for x in (b.get("notes") or []) if "insufficient capital" in x]
    if n == 0:
        out.append("No trades were taken. Either the entry never triggered in this window, or sizing couldn't fit the "
                   "capital." + (f" {len(skipped)} entries were skipped for insufficient capital for one lot; re-run "
                                 "with more virtual capital." if skipped else ""))
    elif skipped:
        out.append(f"{len(skipped)} entry signals were skipped for insufficient capital for one lot.")
    if 0 < n < 30:
        out.append(f"Only {n} trades. That is too few to tell skill from luck; widen the date range or test more instruments.")
    if (m.get("sharpe") or 0) > 3 and n < 100:
        out.append("A Sharpe above 3 on under 100 trades is a classic overfitting sign. Check it out of sample.")
    if (m.get("net_pnl") or 0) > 0 and (ts.get("top_decile_share_of_profits") or 0) > 0.6:
        out.append("Most of the simulated profit came from the top 10% of trades, so results hinge on a few outliers.")
    if ts.get("charges_share_of_gross") and ts["charges_share_of_gross"] > 0.3:
        out.append(f"Charges ate {pct(ts['charges_share_of_gross'], 0)} of gross P&L; the edge is thin after costs.")
    if (m.get("max_drawdown") or 0) < -0.2:
        out.append(f"Max drawdown of {pct(abs(m['max_drawdown']))} is deep; check sizing and the stop loss.")
    if (ts.get("max_consecutive_losses") or 0) >= 6:
        out.append(f"{ts['max_consecutive_losses']} losses in a row at worst. Size so a streak like that is survivable.")
    if float(b.get("slippage_bps") or 0) == 0:
        out.append("Slippage was 0 bps. Re-run with realistic slippage (5-10 bps for liquid large caps).")
    if b.get("synthetic"):
        out.append("This ran on synthetic bars, which exercise the logic but say nothing about real market behaviour.")
    return out


ROBUSTNESS = [
    "Walk-forward: optimise on one period, test on the next, and compare.",
    "Re-run on 3-5 other liquid instruments without changing parameters.",
    "Stress costs: double slippage and check whether the result survives.",
    "Nudge each parameter ±20% (e.g. EMA 9→7/11); a robust rule degrades gracefully.",
]


def _bt_compose(msg: str, f: dict[str, Any]) -> str:
    if f.get("none") or not f.get("backtest"):
        return ("I couldn't find a completed backtest to explain. Run one from **Backtest** (or ask the strategy agent "
                "to draft and backtest an idea), then ask me again.")
    b = f["backtest"]
    m, ts = b.get("metrics") or {}, b.get("trade_stats") or {}
    if b.get("status") != "completed":
        return f"That backtest is **{b.get('status')}**" + (f": {b['error']}" if b.get("error") else ".")
    lines = [
        f"**Simulated run on {b['symbol']} ({b['timeframe']}), {b['start']} to {b['end']}**, {inr(b['capital'])} virtual capital.",
        "",
        f"- Trades: {m.get('trades', 0)} ({ts.get('long', 0)} long / {ts.get('short', 0)} short)"
        + (f", win rate {pct(m.get('win_rate'))}" if m.get("trades") else ""),
        f"- Hypothetical net P&L {inr(m.get('net_pnl'))} after {inr(m.get('total_charges'))} modelled charges",
        f"- Max drawdown {pct(abs(m.get('max_drawdown') or 0))}, Sharpe {num(m.get('sharpe'))}, Sortino {num(m.get('sortino'))}",
        f"- Profit factor {num(m.get('profit_factor'))}, expectancy {inr(m.get('expectancy'))} per trade",
    ]
    if ts.get("exit_reasons"):
        lines.append("- Exits: " + ", ".join(f"{k} {v}" for k, v in sorted(ts["exit_reasons"].items(), key=lambda x: -x[1])))
    flags = backtest_flags(b)
    if flags:
        lines += ["", "**What to watch**"] + [f"- {x}" for x in flags]
    lines += ["", "**Robustness checks to run next**"] + [f"- {x}" for x in ROBUSTNESS]
    return "\n".join(lines)


# ------------------------------------------------------------------ research

def _research_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    facts: dict[str, Any] = {"snapshots": [], "indicators": [], "instruments": []}
    for sym in _symbols_in(msg):
        facts["snapshots"].append(_result(call("market_snapshot", {"symbol": sym, "timeframe": "1d", "days": 90})))
    for ind in _indicators_in(msg):
        r = _result(call("list_indicators", {"q": ind}))
        facts["indicators"] += [i for i in r.get("indicators", []) if i["name"] == ind]
    if not facts["snapshots"] and not facts["indicators"]:
        words = [w for w in re.findall(r"[A-Za-z]{3,}", msg) if w.lower() not in {"what", "about", "tell", "show", "the", "and", "for", "with", "research", "instrument", "instruments"}]
        if words:
            facts["instruments"] = _result(call("search_instruments", {"q": words[0]})).get("instruments", [])[:8]
    return facts


def _research_compose(msg: str, f: dict[str, Any]) -> str:
    out = []
    for s in f.get("snapshots", []):
        if not s:
            continue
        out += [f"**{s['symbol']}**, last {s['bars']} daily bars (synthetic data):",
                f"- Last close {num(s['last_close'])}; window high {num(s['high'])}, low {num(s['low'])}",
                f"- Change over the window {num(s['change_pct_over_window'])}%; daily return stdev {num(s['bar_return_stdev_pct'], 3)}%",
                f"- Average volume {s['avg_volume']:,}", ""]
    for i in f.get("indicators", []):
        params = ", ".join(f"{p['name']}={p['default']}" for p in i.get("params", [])) or "none"
        out += [f"**{i['label']}** (`{i['name']}`, {i.get('category', 'indicator')})",
                f"- Parameters: {params}", f"- Outputs: {', '.join(i.get('outputs', []))}",
                f"- In the DSL: `{{\"ind\": \"{i['name']}\", \"params\": {{...}}}}`", ""]
    if f.get("instruments"):
        out.append("Matching instruments:")
        out += [f"- {i['symbol']} · {i['name']} · {i['segment']} · lot {i['lot_size']}" for i in f["instruments"]]
    if not out:
        return ("Name an instrument (e.g. RELIANCE, NIFTY futures) or an indicator (e.g. RSI, Supertrend) and I'll pull "
                "its descriptive statistics or catalogue entry. I describe data; I don't forecast prices.")
    out.append("Descriptive only: none of this is a forecast or a recommendation.")
    return "\n".join(out).strip()


# ------------------------------------------------------------------ analytics

def _analytics_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    lst = _result(call("list_backtests", {"strategy_id": ctx.get("strategy_id"), "limit": 10}))
    strategies = {s["id"]: s["name"] for s in _result(call("list_strategies", {})).get("strategies", [])}
    return {"runs": [b for b in lst.get("backtests", []) if b.get("status") == "completed"], "names": strategies}


def _analytics_compose(msg: str, f: dict[str, Any]) -> str:
    runs = f.get("runs") or []
    if not runs:
        return "No completed backtests yet. Run a few and I'll compare them side by side."
    lines = [f"**{len(runs)} completed simulated runs** (newest first):", "",
             "| Strategy | Symbol · TF | Trades | Win | Max DD | Sharpe | PF |", "|---|---|---|---|---|---|---|"]
    for b in runs:
        m = b.get("metrics") or {}
        lines.append(f"| {f['names'].get(b['strategy_id'], b['strategy_id'][:8])} v{b['strategy_version']} | "
                     f"{b['symbol']} · {b['timeframe']} | {m.get('trades', 0)} | {pct(m.get('win_rate'), 0)} | "
                     f"{pct(abs(m.get('max_drawdown') or 0))} | {num(m.get('sharpe'))} | {num(m.get('profit_factor'))} |")
    thin = [b for b in runs if int((b.get("metrics") or {}).get("trades") or 0) < 30]
    lines.append("")
    if thin:
        lines.append(f"- {len(thin)} of {len(runs)} runs have fewer than 30 trades; treat their ratios as noise.")
    sharpe = [float((b.get('metrics') or {}).get('sharpe') or 0) for b in runs]
    if len(runs) > 1:
        lines.append(f"- Sharpe ranges from {num(min(sharpe))} to {num(max(sharpe))} across runs; a wide spread for the "
                     "same idea on different windows suggests sensitivity to the period tested.")
    lines.append("- All figures are hypothetical results on synthetic data and don't indicate future performance.")
    return "\n".join(lines)


# ------------------------------------------------------------------ risk monitor / portfolio

def _paper_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    accounts = _result(call("list_paper_accounts", {})).get("accounts", [])
    if ctx.get("account_id"):
        accounts = [a for a in accounts if a["id"] == ctx["account_id"]] or accounts
    details = [(_a, _result(call("get_paper_account", {"account_id": _a["id"]}))) for _a in accounts[:5]]
    strategies = _result(call("list_strategies", {})).get("strategies", [])
    return {"accounts": details, "strategies": strategies}


def risk_warnings(f: dict[str, Any]) -> list[tuple[str, str]]:
    """(severity, message) pairs for paper accounts and strategy risk settings."""
    out: list[tuple[str, str]] = []
    for a, d in f.get("accounts", []):
        cap, eq = float(a.get("virtual_capital") or 0), float(a.get("equity") or 0)
        if cap and eq < cap * 0.8:
            out.append(("critical", f"{a['name']}: equity {inr(eq)} is {pct(1 - eq / cap)} below its starting capital."))
        elif cap and eq < cap * 0.9:
            out.append(("warn", f"{a['name']}: equity is {pct(1 - eq / cap)} below starting capital."))
        for p in d.get("positions", []):
            mv = abs(float(p.get("ltp") or 0) * float(p.get("qty") or 0))
            if eq and mv / eq > 0.3:
                out.append(("warn", f"{a['name']}: {p['symbol']} is {pct(mv / eq, 0)} of equity, a concentrated position."))
            if not p.get("stop"):
                out.append(("warn", f"{a['name']}: open {p['symbol']} position has no stop level."))
        running = [x for x in d.get("deployments", []) if x.get("status") == "running"]
        if len(running) > 5:
            out.append(("info", f"{a['name']}: {len(running)} deployments running at once; watch correlated exposure."))
        charges = float(a.get("total_charges") or 0)
        if cap and charges > cap * 0.01:
            out.append(("warn", f"{a['name']}: modelled charges are {inr(charges)}, over 1% of capital."))
    for s in f.get("strategies", []):
        risk, sizing = s.get("risk") or {}, s.get("sizing") or {}
        if risk.get("stop_loss_pct") in (None, 0):
            out.append(("warn", f"Strategy {s['name']} has no stop loss."))
        if sizing.get("mode") == "pct_capital" and float(sizing.get("value") or 0) > 25:
            out.append(("warn", f"Strategy {s['name']} sizes {sizing['value']}% of capital per trade."))
    return out


def _risk_compose(msg: str, f: dict[str, Any]) -> str:
    if not f.get("accounts") and not f.get("strategies"):
        return "You have no paper accounts or strategies yet, so there is nothing to monitor."
    w = risk_warnings(f)
    head = f"Checked {len(f.get('accounts', []))} paper account(s) and {len(f.get('strategies', []))} strategy setting(s)."
    if not w:
        return head + "\n\nNo warnings: drawdowns, concentration, stops, charges and sizing are within the monitor's thresholds."
    icon = {"critical": "🔴", "warn": "🟠", "info": "🔵"}
    order = {"critical": 0, "warn": 1, "info": 2}
    return head + "\n\n" + "\n".join(f"- {icon[s]} {m}" for s, m in sorted(w, key=lambda x: order[x[0]])) + (
        "\n\nThese are paper (simulated) accounts. The monitor can't change limits or close positions; make changes on "
        "**Paper** or in the strategy builder.")


def _portfolio_compose(msg: str, f: dict[str, Any]) -> str:
    if not f.get("accounts"):
        return "No paper accounts yet. Create one on **Paper** and I'll summarise it here."
    lines = []
    exposure: dict[str, float] = {}
    for a, d in f["accounts"]:
        pnl = d.get("pnl") or {}
        running = sum(1 for x in d.get("deployments", []) if x.get("status") == "running")
        lines += [f"**{a['name']}** (paper)",
                  f"- Equity {inr(pnl.get('equity'))} on {inr(pnl.get('virtual_capital'))} virtual capital; cash {inr(pnl.get('cash'))}",
                  f"- Realised {inr(pnl.get('realized'))}, unrealised {inr(pnl.get('unrealized'))}, charges {inr(pnl.get('total_charges'))}",
                  f"- {len(d.get('positions', []))} open position(s), {running} running deployment(s)", ""]
        for p in d.get("positions", []):
            exposure[p["symbol"]] = exposure.get(p["symbol"], 0) + float(p.get("ltp") or 0) * float(p.get("qty") or 0)
    if exposure:
        lines.append("**Net exposure by symbol**")
        lines += [f"- {k}: {inr(v)}" for k, v in sorted(exposure.items(), key=lambda x: -abs(x[1]))]
    lines.append("\nSimulated balances only. Linked broker holdings are not visible to WaveAI.")
    return "\n".join(lines).strip()


# ------------------------------------------------------------------ developer support

def _dev_gather(call: Call, msg: str, ctx: dict[str, Any]) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    m = re.search(r"\{.*\}", msg, re.DOTALL)
    if m:
        try:
            dsl = json.loads(m.group(0))
            facts["validation"] = _result(call("validate_dsl", {"dsl": dsl}))
        except json.JSONDecodeError as exc:
            facts["json_error"] = f"line {exc.lineno} column {exc.colno}: {exc.msg}"
    if re.search(r"\b(api|endpoint|curl|http|rest|token|auth|request|python|javascript|sdk|webhook)\b", msg, re.IGNORECASE):
        topic = next((w for w in ("backtest", "strateg", "paper", "auth", "indicator", "instrument", "bars", "ai")
                      if w in msg.lower()), "")
        facts["api"] = _result(call("api_reference", {"topic": topic}))
    if not facts or re.search(r"\b(dsl|schema|operand|operator|condition|field|json)\b", msg, re.IGNORECASE):
        facts["dsl"] = _result(call("dsl_reference", {}))
    return facts


def _dev_compose(msg: str, f: dict[str, Any]) -> str:
    out = []
    if f.get("json_error"):
        out.append(f"That JSON doesn't parse ({f['json_error']}).")
    v = f.get("validation")
    if v:
        if v.get("valid"):
            out.append("Your DSL **validates**. It reads as:\n\n" + v.get("preview", ""))
        else:
            out.append("Your DSL has **errors**:" + "".join(f"\n- {e}" for e in v.get("errors", [])))
        if v.get("warnings"):
            out.append("Warnings:" + "".join(f"\n- {w}" for w in v["warnings"]))
    if f.get("api"):
        a = f["api"]
        out.append(f"**REST API** (base `{a['base_url']}`, header `{a['auth']}`, interactive docs at `{a['docs']}`):\n"
                   + "\n".join(f"- `{e['method']} {e['path']}`: {e['what']}" for e in a["endpoints"]))
        out.append("Example:\n```bash\ncurl -X POST $API/api/v1/strategies/validate -H \"Authorization: Bearer $TOKEN\" "
                   "-H 'Content-Type: application/json' -d '{\"dsl\": {...}}'\n```")
        out.append(a["note"])
    if f.get("dsl"):
        d = f["dsl"]
        out.append("**Strategy DSL v1**: top-level fields " + ", ".join(f"`{x}`" for x in d["fields"]) + ".\n"
                   + "- Operands: " + "; ".join(f"`{o}`" for o in d["operands"]) + "\n"
                   + "- Operators: " + ", ".join(f"`{o}`" for o in d["operators"]) + "; groups combine with `AND`/`OR`\n"
                   + "- Timeframes: " + ", ".join(d["timeframes"]) + "; sizing modes: " + ", ".join(d["sizing_modes"]))
        out.append("Minimal example:\n```json\n" + json.dumps(d["example"], indent=2) + "\n```")
    return "\n\n".join(out)


# ------------------------------------------------------------------ catalogue

AGENTS: dict[str, Agent] = {a.id: a for a in (
    Agent("strategy", "Strategy Builder", "Plain English → validated DSL",
          "Turns your trading idea into Strategy DSL, always checked by the validator. Saving a draft needs your confirmation.",
          READ_COMMON | {"draft_strategy", "validate_dsl", "create_draft_strategy", "start_backtest"},
          ("Buy NIFTY futures on 15m when EMA 20 crosses above EMA 50 with 1% stop loss",
           "Mean reversion on HDFCBANK: buy when RSI 14 below 30, exit above 55, stop loss 2%",
           "Short INFY on 5 min when RSI crosses below 70, sl 0.5% target 1% intraday"),
          "Draft Strategy DSL from the user's description. Never invent rules the user did not state; list gaps as needs_input.",
          _strategy_gather, _strategy_compose, ("strategy_id",)),
    Agent("backtest", "Backtest Explainer", "What happened, and how fragile is it?",
          "Explains a simulated run: trades, drawdowns, costs, overfitting signs and robustness checks to run next.",
          READ_COMMON | {"list_backtests", "get_backtest", "start_backtest"},
          ("Explain my latest backtest", "Is this result overfit?", "Why did charges matter so much?"),
          "Explain the backtest facts: trade count, drawdown, cost drag, overfitting signs, robustness tests. Results are hypothetical.",
          _bt_gather, _bt_compose, ("backtest_id", "strategy_id")),
    Agent("research", "Research", "Indicators, instruments, descriptive stats",
          "Looks up indicators and instruments and describes recent (synthetic) price behaviour. No forecasts.",
          READ_COMMON | {"market_snapshot"},
          ("How does Supertrend work and what are its parameters?", "Describe RELIANCE's recent price range",
           "Which F&O instruments are in the master?"),
          "Describe indicators, instruments and historical statistics only. Never forecast prices or suggest securities.",
          _research_gather, _research_compose),
    Agent("analytics", "Analytics", "Compare runs side by side",
          "Compares your completed backtests on trades, drawdown, Sharpe and profit factor, and flags thin samples.",
          READ_COMMON | {"list_backtests", "get_backtest"},
          ("Compare my recent backtests", "Which runs have too few trades to trust?"),
          "Compare the user's backtest runs descriptively. Do not call any strategy a recommendation.",
          _analytics_gather, _analytics_compose, ("strategy_id",)),
    Agent("risk", "Risk Monitor", "Paper & strategy risk warnings",
          "Checks paper accounts and strategy settings for drawdown, concentration, missing stops, cost drag and oversizing.",
          READ_COMMON | {"list_paper_accounts", "get_paper_account"},
          ("Any risk warnings on my paper accounts?", "Which strategies have no stop loss?"),
          "Report risk warnings on paper accounts and strategy risk settings. You cannot change limits or close positions.",
          _paper_gather, _risk_compose, ("account_id",)),
    Agent("portfolio", "Portfolio", "Your paper book at a glance",
          "Summarises paper equity, P&L, open positions and exposure across accounts.",
          READ_COMMON | {"list_paper_accounts", "get_paper_account", "start_paper_deployment"},
          ("Summarise my paper portfolio", "What's my net exposure by symbol?"),
          "Summarise the user's paper (simulated) portfolio descriptively.",
          _paper_gather, _portfolio_compose, ("account_id",)),
    Agent("developer", "Developer Support", "DSL & API help",
          "Answers DSL and REST API questions, and validates DSL you paste.",
          READ_COMMON | {"validate_dsl", "api_reference"},
          ("How do I backtest a strategy through the API?", "Explain the DSL operand types",
           'Validate: {"schema_version": "1.0", "name": "x"}'),
          "Answer DSL and API questions precisely; validate DSL the user pastes. Never describe an order-placement API.",
          _dev_gather, _dev_compose),
)}
