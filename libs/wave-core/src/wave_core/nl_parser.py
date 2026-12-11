"""Rule-based natural-language -> Strategy DSL drafting (no LLM).

The parser recognises a fixed grammar of common retail phrasings. It never
invents a rule it did not read: anything it cannot determine is returned in
``needs_input`` and any default it applied is listed in ``assumptions``. The
draft is then run through the regular validator.

Examples it handles:
  "buy when 9 ema crosses above 21 ema, stop loss 1%, target 2%"
  "short NIFTY futures when rsi(14) crosses below 70 on 5 min, sl 0.5% target 1% intraday"
  "go long on TCS daily when close is above 200 sma and rsi > 50, exit when rsi < 40, risk 1% per trade"
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .instruments import INSTRUMENTS, get_instrument
from .validator import validate_dsl

_IND_ALIASES = {
    "ema": "ema", "sma": "sma", "ma": "sma", "wma": "wma", "hma": "hma", "dema": "dema", "tema": "tema",
    "moving average": "sma", "exponential moving average": "ema", "simple moving average": "sma",
    "vwap": "vwap", "rsi": "rsi", "cci": "cci", "mfi": "mfi", "atr": "atr", "adx": "adx",
    "williams %r": "williams_r", "williams r": "williams_r", "roc": "roc", "momentum": "mom",
}
_MA_PAT = r"(ema|sma|wma|hma|dema|tema|ma)"
# "... with 1% stop loss", "... and a 2% target": a risk clause joined without punctuation ends the rule text.
# "..., exit above 55": an exit with no subject reuses the entry's indicator.
_SHORT_EXIT = r"(?:exit|cover)\s+(?:when\s+(?:it\s+)?(?:is\s+|goes\s+|crosses\s+)?)?(above|below|over|under)\s+(\d+(?:\.\d+)?)\b"
_RISK_TAIL = r"\s+(?:with|and)\s+(?:an?\s+)?(?:\d+(?:\.\d+)?\s*%\s*)?(?:stop|sl\b|target|tp\b|take\s*profit|trailing)"
_NUM = r"(\d+(?:\.\d+)?)"

_TF_PATTERNS = [
    (r"\b1\s*(?:min|minute|m)\b", "1m"), (r"\b3\s*(?:min|minute|m)\b", "3m"), (r"\b5\s*(?:min|minute|m)\b", "5m"),
    (r"\b10\s*(?:min|minute|m)\b", "10m"), (r"\b15\s*(?:min|minute|m)\b", "15m"), (r"\b30\s*(?:min|minute|m)\b", "30m"),
    (r"\b(?:1\s*h|1\s*hour|hourly|60\s*(?:min|minute|m))\b", "1h"), (r"\b(?:daily|1\s*d|1\s*day|eod)\b", "1d"),
]

_OPS = [
    (r"\bcrosses?\s+above\b|\bcross(?:es)?\s+over\b|\bcrossover\s+above\b", "crosses_above"),
    (r"\bcrosses?\s+below\b|\bcrosses?\s+under\b|\bcrossunder\b", "crosses_below"),
    (r">=|\b(?:is\s+)?at\s+or\s+above\b", ">="),
    (r"<=|\b(?:is\s+)?at\s+or\s+below\b", "<="),
    (r">|\b(?:is\s+|goes\s+|stays\s+)?(?:above|greater\s+than|more\s+than|over)\b", ">"),
    (r"<|\b(?:is\s+|goes\s+|stays\s+)?(?:below|less\s+than|under)\b", "<"),
]


@dataclass
class DraftResult:
    dsl: dict[str, Any]
    preview: str
    needs_input: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    valid: bool = False
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dsl": self.dsl,
            "preview": self.preview,
            "needs_input": self.needs_input,
            "assumptions": self.assumptions,
            "valid": self.valid,
            "errors": self.errors,
        }


def _operand(text: str) -> dict[str, Any] | None:
    t = text.strip().lower()
    t = re.sub(r"^(the|a|an)\s+", "", t)
    t = re.sub(r"\s+(line|value|level)$", "", t)
    m = re.fullmatch(rf"{_NUM}", t)
    if m:
        return {"value": float(m.group(1))}
    m = re.fullmatch(r"(?:price|close|closing price|ltp|close price)", t)
    if m:
        return {"price": "close"}
    if t in ("open", "high", "low"):
        return {"price": t}
    # "9 ema" / "9-period ema" / "ema 9" / "ema(9)" / "9ema"
    m = re.fullmatch(rf"(\d+)\s*-?\s*(?:period\s+|day\s+|bar\s+)?{_MA_PAT}", t) or re.fullmatch(
        rf"{_MA_PAT}\s*\(?\s*(\d+)\s*\)?", t
    )
    if m:
        a, b = m.groups()
        period, name = (int(a), b) if a.isdigit() else (int(b), a)
        return {"ind": _IND_ALIASES[name], "params": {"period": period}}
    m = re.fullmatch(r"(rsi|cci|mfi|adx|atr|roc|williams %r|williams r)\s*\(?\s*(\d+)?\s*\)?", t)
    if m:
        ind = _IND_ALIASES[m.group(1)]
        op: dict[str, Any] = {"ind": ind, "params": {}}
        if m.group(2):
            op["params"]["period"] = int(m.group(2))
        if ind == "adx":
            op["output"] = "adx"
        return op
    if t == "vwap":
        return {"ind": "vwap", "params": {}}
    m = re.fullmatch(r"(?:macd)(?:\s+line)?", t)
    if m:
        return {"ind": "macd", "params": {}, "output": "macd"}
    if re.fullmatch(r"(?:macd\s+)?signal(?:\s+line)?", t):
        return {"ind": "macd", "params": {}, "output": "signal"}
    m = re.fullmatch(r"(upper|lower|middle)\s+(?:bollinger(?:\s+band)?|band|bb)", t)
    if m:
        return {"ind": "bollinger", "params": {}, "output": m.group(1)}
    if re.fullmatch(r"supertrend", t):
        return {"ind": "supertrend", "params": {}, "output": "value"}
    m = re.fullmatch(r"(?:(\d+)\s*(?:day|bar|period)\s+)?(high|low)", t)
    if m and m.group(1):
        ind = "highest" if m.group(2) == "high" else "lowest"
        return {"ind": ind, "params": {"period": int(m.group(1))}, "shift": 1}
    return None


def _parse_condition(text: str) -> dict[str, Any] | None:
    t = text.strip().lower()
    t = re.sub(r"\b(price|close)\s+(crosses|is|goes)\b", r"\1 \2", t)
    # special phrasings first
    if re.search(r"macd\s+(?:line\s+)?crosses\s+above\s+(?:the\s+)?signal", t):
        return {"left": {"ind": "macd", "params": {}, "output": "macd"}, "op": "crosses_above",
                "right": {"ind": "macd", "params": {}, "output": "signal"}}
    if re.search(r"macd\s+(?:line\s+)?crosses\s+below\s+(?:the\s+)?signal", t):
        return {"left": {"ind": "macd", "params": {}, "output": "macd"}, "op": "crosses_below",
                "right": {"ind": "macd", "params": {}, "output": "signal"}}
    if re.search(r"supertrend\s+(?:turns\s+)?(?:green|bullish|up)", t):
        return {"left": {"price": "close"}, "op": "crosses_above", "right": {"ind": "supertrend", "params": {}, "output": "value"}}
    if re.search(r"supertrend\s+(?:turns\s+)?(?:red|bearish|down)", t):
        return {"left": {"price": "close"}, "op": "crosses_below", "right": {"ind": "supertrend", "params": {}, "output": "value"}}
    for pat, op in _OPS:
        m = re.search(rf"^(.*?)\s*(?:{pat})\s*(.*)$", t)
        if m:
            left, right = _operand(m.group(1)), _operand(m.group(2))
            if left and right:
                return {"left": left, "op": op, "right": right}
    return None


def _parse_rules(text: str) -> tuple[list[dict[str, Any]], str, list[str]]:
    """Split on and/or and parse each clause. Returns (conditions, logic, unparsed)."""
    logic = "OR" if re.search(r"\bor\b", text) and not re.search(r"\band\b", text) else "AND"
    parts = [p for p in re.split(r"\s+(?:and|or)\s+|,\s*", text) if p.strip()]
    conds, bad = [], []
    for p in parts:
        c = _parse_condition(p)
        (conds if c else bad).append(c if c else p.strip())
    return conds, logic, bad  # type: ignore[return-value]


def _opposite(c: dict[str, Any]) -> dict[str, Any] | None:
    flip = {"crosses_above": "crosses_below", "crosses_below": "crosses_above", ">": "<", "<": ">"}
    if c["op"] in flip:
        return {"left": c["left"], "op": flip[c["op"]], "right": c["right"]}
    return None


def draft_strategy(prompt: str) -> DraftResult:
    raw = " ".join(prompt.strip().split())
    text = raw.lower()
    needs: list[str] = []
    assumptions: list[str] = []

    # --- side ---------------------------------------------------------------
    if re.search(r"\b(short|sell short|go short)\b", text) or re.match(r"^\s*sell\b", text):
        side = "short"
    elif re.search(r"\b(buy|long|go long)\b", text):
        side = "long"
    else:
        side = "long"
        needs.append("side: should the strategy buy (long) or sell short?")

    # --- instrument ---------------------------------------------------------
    instrument = None
    m = re.search(r"\b(nse|bse|nfo)\s*:\s*([a-z0-9&\-]+)", text)
    if m:
        instrument = f"{m.group(1).upper()}:{m.group(2).upper()}"
    else:
        wants_fut = bool(re.search(r"\bfut(?:ure|ures)?\b", text))
        for sym, inst in sorted(INSTRUMENTS.items()):
            ticker = sym.split(":")[1].replace("-FUT", "").lower()
            if re.search(rf"\b{re.escape(ticker)}\b", text):
                if wants_fut == (inst.kind == "future") and inst.exchange in ("NSE", "NFO"):
                    instrument = sym
                    break
    if instrument is None or get_instrument(instrument) is None:
        if instrument:
            needs.append(f"instrument: {instrument} is not in the instrument master; pick a listed symbol")
        else:
            needs.append("instrument: which symbol should this trade (e.g. NSE:RELIANCE)?")
        instrument = "NSE:RELIANCE"
        assumptions.append("instrument defaulted to NSE:RELIANCE until you choose one")
    inst = get_instrument(instrument)
    assert inst is not None

    # --- timeframe ----------------------------------------------------------
    timeframe = None
    for pat, tf in _TF_PATTERNS:
        if re.search(pat, text):
            timeframe = tf
            break
    if timeframe is None:
        timeframe = "15m"
        needs.append("timeframe: which bar size (e.g. 5m, 15m, 1h, daily)?")
        assumptions.append("timeframe defaulted to 15m")

    # --- risk -----------------------------------------------------------------
    def pct(pattern: str, src: str | None = None) -> float | None:
        s = text if src is None else src
        mm = re.search(pattern + rf"\s*(?:of|at|=|:)?\s*{_NUM}\s*%", s)
        if mm:
            return float(mm.group(1))
        # reversed order: "1% stop loss", "2% target", "1.5% trailing stop"
        mm = re.search(rf"{_NUM}\s*%\s*" + pattern, s)
        return float(mm.group(1)) if mm else None

    trail_pat = r"trailing\s+(?:stop(?:\s*-?\s*loss)?|sl\b)"
    trailing = pct(trail_pat)
    text_wo_trailing = re.sub(rf"(?:{trail_pat}\s*(?:of|at|=|:)?\s*\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*%\s*{trail_pat})", "", text)
    stop = pct(r"(?:stop\s*-?\s*loss|\bsl\b|\bstop\b)", text_wo_trailing)
    target = pct(r"(?:target|take\s*profit|\btp\b|profit\s+target)")
    partials = []
    for mm in re.finditer(rf"book\s+{_NUM}\s*%\s*(?:of\s+(?:the\s+)?(?:position|qty|quantity)\s+)?at\s+\+?{_NUM}\s*%", text):
        partials.append({"at_pct": float(mm.group(2)), "qty_pct": float(mm.group(1))})

    # --- sizing -------------------------------------------------------------
    sizing: dict[str, Any]
    if mm := re.search(rf"risk\s+{_NUM}\s*%", text):
        sizing = {"mode": "risk_pct", "value": float(mm.group(1))}
    elif mm := re.search(rf"{_NUM}\s*%\s*(?:of\s+)?(?:capital|equity|account)", text):
        sizing = {"mode": "pct_capital", "value": float(mm.group(1))}
    elif mm := re.search(r"(\d+)\s*lots?\b", text):
        sizing = {"mode": "lots", "value": int(mm.group(1))}
    elif mm := re.search(r"(\d+)\s*(?:shares|qty|quantity|units)\b", text):
        sizing = {"mode": "fixed_qty", "value": int(mm.group(1))}
    elif mm := re.search(r"(?:₹|rs\.?|inr)\s*([\d,]+)\s*(?:per trade|each trade)?", text):
        sizing = {"mode": "fixed_amount", "value": float(mm.group(1).replace(",", ""))}
    else:
        sizing = {"mode": "lots", "value": 1} if inst.kind == "future" else {"mode": "pct_capital", "value": 10}
        assumptions.append(f"position size defaulted to {'1 lot' if inst.kind == 'future' else '10% of capital'}")

    # --- session ------------------------------------------------------------
    session = None
    intraday = bool(re.search(r"\bintraday\b|\bmis\b|square\s*-?\s*off", text)) or (side == "short" and inst.kind == "equity")
    if intraday:
        sq = re.search(r"square\s*-?\s*off\s*(?:at|by)?\s*(\d{1,2})[:.](\d{2})", text)
        square_off = f"{int(sq.group(1)):02d}:{sq.group(2)}" if sq else "15:15"
        session = {"start": "09:20", "end": "15:00", "square_off": square_off}
        if not sq:
            assumptions.append("intraday: entries 09:20-15:00 IST, square-off 15:15 IST")
        if side == "short" and inst.kind == "equity" and not re.search(r"\bintraday\b|\bmis\b|square", text):
            assumptions.append("short equity must be intraday in India, so an intraday square-off was added")

    # --- entry / exit clauses -------------------------------------------------
    entry_text = exit_text = ""
    em = re.search(rf"\b(?:when|if|once)\b\s+(.*?)(?=(?:[,.;]?\s*(?:and\s+)?(?:exit|sell|close|cover)\s+(?:when|if|on)\b)|[,.;]?\s*(?:and\s+)?{_SHORT_EXIT}|[,.;]\s*(?:stop|sl\b|target|tp\b|take|trailing|risk|book|intraday|square|on\s+\d|using|\d+(?:\.\d+)?\s*%)|{_RISK_TAIL}|$)", text)
    if em:
        entry_text = em.group(1)
    xm = re.search(rf"\b(?:exit|sell|close|cover)\s+(?:when|if|on)\s+(.*?)(?=[,.;]\s*(?:stop|sl\b|target|tp\b|take|trailing|risk|book|intraday|square|on\s+\d|using|\d+(?:\.\d+)?\s*%)|{_RISK_TAIL}|$)", text)
    if xm:
        exit_text = xm.group(1)
    # strip trailing qualifiers ("on 15 min", "on reliance", "daily")
    def clean(s: str) -> str:
        s = re.sub(r"\b(?:intraday|mis|positional|delivery)\b", " ", s)
        s = " ".join(s.split())
        s = re.sub(r"\b(?:on|in|using|with)\s+(?:the\s+)?(?:\d+\s*(?:min|minute|m|h|hour)s?\b|daily|hourly|chart|candles?|bars?|timeframe).*$", "", s)
        s = re.sub(r"\b(?:on|for|in)\s+(?:nse|bse|nfo)?:?\s*[a-z0-9&\-]+(?:\s+fut(?:ures?)?)?\s*$", "", s)
        return s.strip(" ,.;")

    entry_conds, entry_logic, bad_entry = _parse_rules(clean(entry_text)) if entry_text else ([], "AND", [])
    if not entry_conds:
        needs.append("entry: describe when to enter, e.g. '9 ema crosses above 21 ema' or 'rsi(14) below 30'")
    for b in bad_entry:
        needs.append(f"entry: could not understand '{b}'")

    exit_conds, exit_logic, bad_exit = _parse_rules(clean(exit_text)) if exit_text else ([], "OR", [])
    for b in bad_exit:
        needs.append(f"exit: could not understand '{b}'")
    short_exit = re.search(_SHORT_EXIT, text)
    if not exit_text and short_exit and entry_conds and "ind" in entry_conds[0]["left"]:
        left = entry_conds[0]["left"]
        exit_conds = [{"left": left, "op": ">" if short_exit.group(1) in ("above", "over") else "<",
                       "right": {"value": float(short_exit.group(2))}}]
        exit_logic = "OR"
        assumptions.append(f"exit compares the entry indicator ({left['ind'].upper()}) with {short_exit.group(2)}")
    elif not exit_text and len(entry_conds) == 1 and entry_conds[0]["op"].startswith("crosses"):
        opp = _opposite(entry_conds[0])
        if opp:
            exit_conds, exit_logic = [opp], "OR"
            assumptions.append("exit on the opposite crossover (not stated in the prompt)")
    if not exit_conds and stop is None and target is None and trailing is None and session is None:
        needs.append("exit: add an exit rule, stop loss, target or intraday square-off")

    name = _name(entry_conds, side, instrument)
    dsl: dict[str, Any] = {
        "schema_version": "1.0",
        "name": name,
        "timeframe": timeframe,
        "instruments": [instrument],
        "entry": {"side": side, "logic": entry_logic, "conditions": entry_conds},
        "exit": {"logic": "OR" if exit_logic == "OR" or len(exit_conds) <= 1 else "AND", "conditions": exit_conds},
        "risk": {"stop_loss_pct": stop, "target_pct": target, "trailing_sl_pct": trailing, "partial_booking": partials},
        "sizing": sizing,
        "session": session,
    }
    if sizing["mode"] == "risk_pct" and stop is None:
        needs.append("stop loss: risk-based sizing needs a stop loss percentage")

    v = validate_dsl(dsl)
    errors = [str(e) for e in v.errors]
    if not v.valid:
        for e in errors:
            top = e.split(":")[0].split(".")[0]
            if not any(n.startswith(top) for n in needs):
                needs.append(f"fix: {e}")
    text_preview = v.preview or "Incomplete draft: answer the questions in needs_input to finish this strategy."
    return DraftResult(dsl=dsl, preview=text_preview, needs_input=_dedupe(needs), assumptions=assumptions,
                       valid=v.valid and not needs, errors=errors)


def _name(conds: list[dict[str, Any]], side: str, instrument: str) -> str:
    def op_name(o: dict[str, Any]) -> str:
        if "value" in o:
            return f"{o['value']:g}"
        if "price" in o:
            return o["price"]
        p = o.get("params", {}).get("period")
        return f"{o['ind'].upper()}{p if p else ''}"

    if conds:
        c = conds[0]
        verb = {"crosses_above": "x↑", "crosses_below": "x↓"}.get(c["op"], c["op"])
        return f"{side.title()} {op_name(c['left'])} {verb} {op_name(c['right'])} · {instrument.split(':')[1]}"
    return f"Draft strategy · {instrument.split(':')[1]}"


def _dedupe(xs: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out
