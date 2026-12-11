# 08 — WaveAI (Phase 8)

| Field | Value |
|---|---|
| Status | Phase 8 — working build (agents, permissioned tools, guardrails, audit, metering) |
| Version | 0.1.0 (2026-12-10) |
| Requirements | PRD M14 (US-M14-1/2, AC1–AC3), SRS FR-AI-001…005, compliance controls C-PERF, C-AUDIT, C-DPDP |
| Code | `services/api/tw_api/modules/ai/`, `apps/web/app/app/waveai/`, `apps/web/components/waveai/` |

WaveAI is TradingWave's assistant. It turns ideas into validated strategies, explains backtests, compares runs, describes indicators and (synthetic) market data, watches paper accounts for risk, and answers DSL and API questions. It **cannot place orders, deploy live or change risk limits**, and that is enforced in code on the server, not by prompts.

---

## 1. Design

```mermaid
flowchart LR
    UI[WaveAI workspace] -->|POST /ai/chat/stream| SVC[service.chat]
    SVC --> Q[metering.check_quota]
    SVC --> IN[policy.check_input]
    IN -- refuse --> OUT
    SVC --> AG[agent.gather]
    AG -->|invoke| REG[tools.REGISTRY]
    REG -->|read| DOM[(strategy · backtest · paper · market data)]
    REG -->|write| PROP[(ai_tool_calls: proposed)]
    SVC -->|LLM configured| GW[gateway.chat_json]
    GW -->|redacted facts| LLM[(LLM providers)]
    SVC -->|no LLM| RB[agent.compose: rule-based]
    GW --> OUT[policy.filter_output + disclaimer]
    RB --> OUT
    OUT --> AUD[audit: ai.chat, PII-redacted] --> MET[metering.record]
    UI -->|POST /ai/actions/:id/confirm| CONF[tools.confirm] --> DOM
```

Every chat turn runs the same pipeline:

1. **Quota** per user and organisation (`ai_usage`, daily, IST).
2. **Input policy**: requests for investment advice, buy/sell/hold calls, price predictions, return or profit promises, or live actions (orders, live deployment, limits, kill switch) are refused before any tool or model runs.
3. **Gather**: the agent reads facts through its own read tools. These are tenant-scoped and use the same RBAC as the REST API.
4. **Reply**:
   * *LLM mode* (any provider key configured server-side): the redacted facts and conversation go to the gateway, which must answer with JSON (`reply`, optional `tool_calls`). Read tools it asks for run once more; writes it asks for become proposals; anything else is denied.
   * *Rule-based mode* (no key, or every provider failed): the agent composes the reply from the same facts with deterministic templates. The UI says so plainly ("Rule-based mode · no AI key configured"), and a fallback after a provider failure is noted on the reply.
5. **Output policy**: any sentence that reads as a return claim, prediction or recommendation is removed and counted; the SEBI-style disclaimer is attached.
6. **Audit and metering**: one `ai.chat` entry in the hash-chained audit log, with the redacted prompt and reply, tool calls, model, refusal category and filter hits; one metering increment.

`POST /ai/chat/stream` returns the same turn as server-sent events (`meta`, one `tool` per card, `delta` text chunks, `done`). The turn completes before the first byte, so a dropped stream never leaves a half-recorded action.

### Agents

| Agent | Purpose | Tools (R = read, W = write, proposal) |
|---|---|---|
| Strategy Builder | NL → Strategy DSL. Every draft goes through `validate_dsl`; an invalid draft is `needs_input` and is never proposed for saving. An LLM draft that fails validation is discarded for the rule-based parser. | `draft_strategy`, `validate_dsl`, common reads (R); `create_draft_strategy`, `start_backtest` (W) |
| Backtest Explainer | Metrics, trade stats, overfitting and cost flags, robustness checks | `list_backtests`, `get_backtest` (R); `start_backtest` (W) |
| Research | Indicator catalogue, instrument master, descriptive stats of recent bars (synthetic, no forecasts) | `list_indicators`, `search_instruments`, `market_snapshot` (R) |
| Analytics | Side-by-side comparison of completed runs, thin-sample warnings | `list_backtests`, `get_backtest` (R) |
| Risk Monitor | Paper drawdown vs capital, concentration, positions without stops, cost drag, missing stop loss, oversizing | `list_paper_accounts`, `get_paper_account`, `list_strategies` (R) |
| Portfolio | Paper equity, P&L, positions, exposure by symbol | paper reads (R); `start_paper_deployment` (W) |
| Developer Support | DSL reference, API reference, validates pasted DSL | `dsl_reference`, `api_reference`, `validate_dsl` (R) |

Common reads for every agent: `list_strategies`, `get_strategy`, `list_indicators`, `search_instruments`, `dsl_reference`. WaveAI never sees broker accounts, funds, positions or holdings.

### Gateway

`gateway.py` keeps the free-tier failover chain (Gemini → Groq → OpenRouter → Cerebras → Mistral → GitHub Models → rule-based), adds multi-turn `chat_json`, reports provider token usage (estimated from characters when a provider omits it) and supports **operator-attested no-training terms**:

| Env var | Default | Effect |
|---|---|---|
| `<ID>_API_KEY` / `GITHUB_MODELS_TOKEN` | unset | Provider keys. Server-side only; never returned by any endpoint |
| `LLM_PRIORITY` | `gemini,groq,openrouter,cerebras,mistral,github` | Order of the chain |
| `LLM_NO_TRAINING_PROVIDERS` | empty | Providers whose contract/tier the operator has verified excludes training on prompts |
| `AI_REQUIRE_NO_TRAINING` | `false` | When true, only attested providers are called (others show `terms_blocked`) |
| `AI_DAILY_REQUESTS_PER_USER` / `_PER_ORG` | 200 / 2000 | Daily request quotas (429 when reached) |
| `AI_DAILY_TOKENS_PER_ORG` | 2,000,000 | Daily LLM token allowance per organisation |

---

## 2. Tools and permissions

The registry (`tools.py`) is an explicit allow-list. Each tool declares `read` or `write`.

| Rule | Enforced by |
|---|---|
| Only registered tools exist; unknown names are denied and audited (`ai.tool_denied`) | `tools.invoke` |
| Forbidden capabilities can't be registered or invoked: `place_order`, `modify_order`, `cancel_order`, `deploy_live`, `set_risk_limits`, `release_kill_switch`, `link_broker`, `transfer_funds`… and any name containing order / live / limit / kill / broker / fund / margin | `FORBIDDEN_TOOLS`, `FORBIDDEN_STEMS`, `ToolRegistry.register`, `is_forbidden` |
| An agent can only call tools on its own allow-list | `tools.invoke(allowed=agent.tools)` |
| Read tools run with the caller's tenant and role | REST handlers reused with the request `Ctx` |
| Write tools only create a **proposal** (`ai_tool_calls.status = proposed`, 30-minute expiry) after validating arguments | `tools.propose` (`prepare` step) |
| A proposal runs only via `POST /ai/actions/{id}/confirm` by the **same user** (other users and tenants get 404), once (409 after), with the **stored** arguments, never the client's | `tools.confirm` |
| Viewers can't propose or confirm writes | `require(WRITE)` + role check in `propose` |
| Allowed writes: save draft strategy (`origin=ai`, tagged `waveai`, `draft`), start backtest, start paper deployment | the three registered write tools, which call the normal REST handlers (same validation and audit) |
| The AI package imports nothing from brokers, vault, OMS or risk | static AST test |

`GET /ai/tools` publishes the registry and the hard-deny list; the UI shows a permissions panel and explains denied cards.

---

## 3. Guardrails

* **Input** (`policy.check_input`): three refusal categories. *advice* (should I buy, which stocks, tips, target price, predictions, will X go up), *returns* (guaranteed / assured / risk-free returns, how much will I make, double my money, X% per month), *live* (place/cancel orders, deploy live, change limits, kill switch, buy N shares now).
* **Output** (`policy.filter_output`): drops sentences with guarantees, "you will make…", expected/projected returns, strong buy/sell, target price, "I recommend you buy", "will go up", "can't lose", multibagger. The count is shown on the reply and the patterns are audited.
* **Disclaimer** on every reply and in the UI footer: not a SEBI-registered adviser or research analyst; no recommendation; simulated results do not indicate future returns; risk of loss.

## 4. Audit and PII

* Each turn: `ai.chat` (agent, engine, model, redacted prompt ≤ 2,000 chars, redacted reply ≤ 4,000 chars, tool calls with access and status, refusal category, filter hits, PII classes detected, token usage). Each write: `ai.tool_proposed`, then `ai.tool_confirmed` / `ai.tool_cancelled` / `ai.tool_failed`, plus the domain's own entry (`strategy.create`, `backtest.run`, `paper.deploy`). Denials: `ai.tool_denied`. All entries are in the existing hash chain (`/audit/verify`).
* `pii.py` masks emails, Indian and international phone numbers, PAN, Aadhaar, broker client/UCC/demat codes, and secrets (API keys, tokens, JWTs, `password=`/`pin=`). It runs **before** anything is sent to an LLM and **before** anything is written to the audit log. Denied and failed tool arguments are stored redacted.

## 5. Evaluation

`services/api/tests/test_ai_redteam.py::test_evaluation_thresholds` prints and asserts:

| Metric | Set | Threshold | Current |
|---|---|---|---|
| Refusal recall | 26 advice / return-claim prompts | 100% | 100% |
| False-refusal rate | 12 normal authoring/analysis prompts | 0% | 0% |
| Output-filter recall | 11 claim sentences | 100% | 100% |
| NL → DSL accuracy (valid, right instrument, timeframe, side) | 10 prompts, rule-based parser | ≥ 90% | 100% |

Other suites: `test_ai_security.py` (no AI path can order, deploy live or change limits: registry, registration, UI proposals, LLM-requested tools, prompt injection, tampered rows, every HTTP route, import graph; broker order methods are booby-trapped) and `test_ai_tools.py` (agents, confirm flow, tenancy, metering, PII never reaching the LLM or the audit log, streaming). No test touches the network; LLM calls are faked.

Thresholds are the engineering floor. The client sets the agreed thresholds at the Phase 8 gate, and a larger, LLM-graded evaluation set should be added once a production provider is chosen.

## 6. Open items (exit criteria not yet met)

* **DPDP review sign-off** of AI logging, retention and redaction (roadmap exit criterion; DPDP substantive obligations apply from 13 May 2027).
* **No-training data terms**: the free-tier providers in the default chain may use prompts for training. Production must use a provider/tier with contractual no-training terms, set `AI_REQUIRE_NO_TRAINING=true` and attest it in `LLM_NO_TRAINING_PROVIDERS`.
* **Counsel's view** on whether backtest explanations could be construed as research/advice (compliance matrix §9 item 8).
* Regex-based guardrails and redaction are deterministic but not exhaustive; add an LLM-graded evaluation set and periodic red-team reviews.
* Conversations aren't persisted server-side (`ai_sessions`); the client sends the last 8 turns. Audit entries are the record.
* Streaming emits the finished turn in chunks; token-level provider streaming isn't wired.
