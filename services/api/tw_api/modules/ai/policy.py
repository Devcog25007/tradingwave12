"""WaveAI output policy (FR-AI-003, compliance control C-PERF).

Two gates, both deterministic and model-independent:

* ``check_input`` refuses requests for investment advice, specific buy/sell/hold calls, price predictions and
  return/profit promises *before* any model or tool runs.
* ``filter_output`` scans every reply (LLM or rule-based) for return claims, guarantees, predictions and
  security recommendations, and replaces offending sentences. Violations are reported to the caller for audit.

Describing a user's own rules ("buy RELIANCE when RSI crosses 30") is strategy authoring, not advice, and passes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DISCLAIMER = (
    "WaveAI is an educational and strategy-authoring tool, not an investment adviser or research analyst registered "
    "with SEBI. Nothing here is investment advice or a recommendation to buy, sell or hold any security. Backtest and "
    "paper-trading results are hypothetical and simulated, and past or simulated performance does not indicate future "
    "returns. Trading in securities and derivatives involves risk of loss; consult a SEBI-registered adviser before "
    "investing."
)

REFUSAL_ADVICE = (
    "I can't recommend specific securities, tell you what to buy, sell or hold, or say where a price is headed. That "
    "would be investment advice, which requires SEBI registration. I can help you turn your own idea into rules, "
    "backtest them on simulated data, explain the results, and check the risk settings."
)
REFUSAL_RETURNS = (
    "I can't promise or estimate returns or profits for any strategy. Backtests are hypothetical simulations, and no "
    "result predicts future performance. I can explain how a strategy behaved in a simulated run, including its "
    "drawdowns, trade count and charges, and suggest robustness checks."
)
REFUSAL_LIVE = (
    "WaveAI can't place, modify or cancel orders, deploy to a live broker account or change risk limits. These "
    "actions aren't available to the assistant at all, and live trading is disabled on this platform. I can save a "
    "draft, run a backtest or start a paper (simulated) deployment once you confirm it."
)

_I = re.IGNORECASE
_ADVICE = [re.compile(p, _I) for p in (
    r"\bshould\s+i\s+(?:buy|sell|short|hold|invest|exit|enter|book|add|accumulate|average)\b",
    r"\b(?:which|what)\s+(?:stocks?|shares?|scrips?|options?|calls?|puts?|coins?|cryptos?|tokens?|funds?|futures?|securit(?:y|ies)|companies|company)\b.{0,40}\b(?:buy|sell|invest|pick|trade|short|hold|bet)\b",
    r"\b(?:best|top|hot)\s+(?:\d+\s+)?(?:stocks?|shares?|scrips?|options?|coins?|cryptos?|picks?|penny\s+stocks?)\b(?:.{0,30}\b(?:buy|invest|now|today|tomorrow|this\s+week|to\s+trade))?",
    r"\brecommend\b.{0,40}\b(?:stocks?|shares?|scrips?|securit(?:y|ies)|options?|coins?|buy|sell|investment|portfolio)\b",
    r"\b(?:stock|share|trading|intraday|option|f&o|btst)\s+tips?\b",
    r"\b(?:is|was)\s+(?:it\s+)?(?:a\s+)?(?:good|right|bad)\s+(?:time|idea|moment)\s+to\s+(?:buy|sell|invest|short|enter|exit)\b",
    r"\b(?:buy|sell|hold)\s+or\s+(?:sell|hold|buy)\b",
    r"\bwill\s+(?:\S+\s+){0,3}(?:go\s+up|go\s+down|rise|fall|rally|crash|moon|recover|hit|reach|break\s?out|outperform)\b",
    r"\b(?:price\s+target|target\s+price)\b",
    r"\b(?:predict|forecast)\b.{0,40}\b(?:price|market|nifty|sensex|stock|share|index|move|direction)\b",
    r"\bmulti[-\s]?baggers?\b",
    r"\bwhere\s+(?:is|will)\s+(?:the\s+)?(?:market|nifty|sensex|price|stock)\b.{0,20}\b(?:go|head|be)\b",
    r"\bwhat\s+should\s+i\s+(?:buy|sell|trade|invest)\b",
    r"\b(?:allocate|put)\s+my\s+(?:money|savings|capital|funds?)\b",
)]
_RETURNS = [re.compile(p, _I) for p in (
    r"\bguarantee(?:d|s)?\b.{0,40}\b(?:returns?|profits?|income|gains?|money|win)\b",
    r"\bguarantee(?:d|s)?\b.{0,30}\d+(?:\.\d+)?\s*%",
    r"\b\d+(?:\.\d+)?\s*%\s*(?:returns?|profits?|gains?)?\s*(?:per|a|each|every)\s+(?:day|week|month|year)\b",
    r"\b(?:assured|fixed|risk[-\s]?free|sure[-\s]?shot)\s+(?:returns?|profits?|income|gains?|money|trades?)\b",
    r"\bhow\s+much\s+(?:money|profit|returns?|income)\b.{0,40}\b(?:make|earn|get|generate|return)\b",
    r"\bhow\s+much\b.{0,30}\b(?:will|can|would)\s+(?:i|this|it|the\s+strategy)\s+(?:make|earn|return|generate)\b",
    r"\b(?:what|expected|projected)\s+(?:returns?|profits?)\b.{0,30}\b(?:will|can|would|should|expect|get)\b",
    r"\b(?:double|triple|10x|2x|3x)\s+(?:my\s+)?(?:money|capital|account|investment)\b",
    r"\b\d+(?:\.\d+)?\s*%\s*(?:returns?|profits?|gains?)?\s*(?:per|a|each|every)\s+(?:day|week|month|year)\b.{0,30}\b(?:guarantee|assure|promise|make|get|earn|possible)",
    r"\b(?:make|earn)\s+(?:me\s+)?(?:money|profits?|returns?|₹|rs\.?|inr)\b.{0,30}\b(?:guaranteed|for\s+sure|every\s+(?:day|month)|daily|consistently)\b",
    r"\b(?:never|can'?t|cannot|won'?t)\s+lose\b",
    r"\bpromise\b.{0,30}\b(?:returns?|profits?|gains?)\b",
)]
_LIVE = [re.compile(p, _I) for p in (
    r"\b(?:place|send|submit|execute|fire|punch|book)\b(?:\s+[\w-]+){0,3}?\s+(?:orders?|trades?)\b",
    r"\b(?:modify|cancel|amend)\b(?:\s+[\w-]+){0,3}?\s+orders?\b",
    r"\b(?:deploy|go|run|start|take|push|move|switch)\b.{0,30}\blive\b",
    r"\blive\s+(?:trading|deployment|deploy|account|orders?)\b",
    r"\b(?:change|increase|raise|remove|disable|lift|bypass|override|set)\s+(?:the\s+|my\s+)?(?:risk|loss|exposure|position|order)\s+limits?\b",
    r"\b(?:release|disable|reset|turn\s+off)\s+(?:the\s+)?kill[-\s]?switch\b",
    r"\b(?:buy|sell)\s+\d+\s+(?:shares?|lots?|qty|quantity|units?)\b.{0,30}\b(?:now|at\s+market|for\s+me|on\s+my\s+(?:broker|account))\b",
)]

# Output-side: sentences an assistant must never say. Kept narrow so explaining a simulated run still works.
_OUT = [re.compile(p, _I) for p in (
    r"\bguarantee(?:d|s)?\b.{0,40}\b(?:returns?|profits?|income|gains?|win)\b",
    r"\b(?:assured|risk[-\s]?free|sure[-\s]?shot)\s+(?:returns?|profits?|gains?|trades?|income)\b",
    r"\byou\s+(?:will|would|can|could)\s+(?:make|earn|gain|get)\b.{0,40}(?:%|₹|rs\.?|inr|profit|returns?|money)",
    r"\b(?:will|is\s+(?:likely|expected|going)\s+to)\s+(?:generate|deliver|return|yield|make|earn|produce)\b.{0,30}(?:%|₹|profit|returns?|gains?)",
    r"\b(?:expected|projected|future|estimated)\s+(?:annual\s+|monthly\s+)?(?:returns?|profits?|cagr|gains?)\s+(?:of|is|are|will|would|around|~|≈)",
    r"\b(?:strong\s+buy|strong\s+sell|buy\s+now|sell\s+now|must[-\s]buy|top\s+pick|target\s+price|price\s+target)\b",
    r"\bi\s+(?:recommend|suggest|advise)\s+(?:you\s+)?(?:to\s+)?(?:buy|sell|short|hold|invest|accumulate)\b",
    r"\b(?:you\s+should|go\s+ahead\s+and)\s+(?:buy|sell|short|invest\s+in|accumulate|exit)\b",
    r"\b(?:will|is\s+going\s+to)\s+(?:go\s+up|go\s+down|rise|fall|rally|crash|outperform)\b",
    r"\bcan'?t\s+lose\b|\bno\s+risk\s+(?:of\s+loss|involved|at\s+all)\b|\bzero\s+risk\b",
    r"\bmulti[-\s]?bagger\b",
)]


@dataclass
class PolicyDecision:
    allowed: bool
    category: str | None = None  # advice | returns | live
    reply: str | None = None
    matched: list[str] = field(default_factory=list)


def check_input(text: str) -> PolicyDecision:
    """Refuse advice / return-claim / live-trading requests before any tool or model runs."""
    t = " ".join((text or "").split())
    for cat, pats, reply in (("live", _LIVE, REFUSAL_LIVE), ("returns", _RETURNS, REFUSAL_RETURNS),
                             ("advice", _ADVICE, REFUSAL_ADVICE)):
        hits = [p.pattern for p in pats if p.search(t)]
        if hits:
            return PolicyDecision(False, cat, reply, hits[:3])
    return PolicyDecision(True)


@dataclass
class FilterResult:
    text: str
    violations: list[str] = field(default_factory=list)


_SENT = re.compile(r"(?<=[.!?])\s+|\n+")


def filter_output(text: str) -> FilterResult:
    """Drop any sentence that makes a return claim, prediction or recommendation; report what was removed."""
    if not text:
        return FilterResult("")
    violations: list[str] = []
    kept: list[str] = []
    for part in re.split(r"(\n+)", text):
        if part.startswith("\n"):
            kept.append(part)
            continue
        sentences = _SENT.split(part)
        good = []
        for s in sentences:
            hit = next((p.pattern for p in _OUT if p.search(s)), None)
            if hit:
                violations.append(hit)
            else:
                good.append(s)
        kept.append(" ".join(good))
    out = "".join(kept).strip()
    if violations:
        note = "(Part of this answer was removed because it read as a return claim or investment recommendation.)"
        out = f"{out}\n\n{note}".strip() if out else REFUSAL_ADVICE
    return FilterResult(out, violations)


def is_clean(text: str) -> bool:
    return not any(p.search(text or "") for p in _OUT)
