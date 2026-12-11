# 01 — Product Requirements Document (PRD)

| Field | Value |
|---|---|
| Product | TradingWave — AI-powered multi-market algorithmic trading SaaS |
| Tagline | Trade Smarter. Automate Better. |
| Document status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |
| Companion docs | [SRS](02-SRS.md) · [Architecture](03-system-architecture.md) · [Data model](04-data-model.md) · [Compliance](05-compliance-matrix.md) · [Roadmap](06-roadmap.md) |

> **Regulatory gate.** Nothing in this PRD authorises live trading. Every live-execution feature is gated behind the controls in the [Compliance Matrix](05-compliance-matrix.md) and a written sign-off from qualified Indian securities counsel. See §8.

---

## 1. Vision and product thesis

TradingWave is the single place where a trader goes **CREATE → BACKTEST → ANALYZE → PAPER TRADE → CONNECT BROKER → DEPLOY → MONITOR → OPTIMIZE**. It is simple enough for a first-time systematic trader, deep enough for a professional quant, and engineered so the same core can serve institutional desks.

**Thesis.** Indian retail algo participation is now formally regulated (SEBI, Feb 2025; applicable to all brokers from 1 April 2026). Most existing tools are either broker-locked (one broker, one UI) or unregulated "strategy shops" selling return claims. A broker-neutral, compliance-first platform that treats **determinism, auditability and risk control** as product features — not afterthoughts — has a defensible position.

**Positioning.** Institutional-grade engineering, retail-grade usability. Premium dark-navy UI with teal/blue accents (see brief §11).

### 1.1 Goals (first production release — India)

1. A trader can build a strategy (visual, natural-language or code) and get a statistically honest backtest on NSE/BSE/F&O/MCX data in under 2 minutes for a 5-year daily or 1-year 1-minute run on a single instrument.
2. A trader can run the same strategy, unchanged, in paper trading with realistic Indian charges and slippage.
3. A trader can deploy that strategy live through **one** supported Indian broker, with every order tagged, risk-checked, reconciled and audit-logged, only after the compliance path in §8 is cleared.
4. The platform earns recurring subscription revenue with GST-compliant invoicing.

### 1.2 Non-goals (first production release)

- No proprietary trading, pooled funds, portfolio management or discretionary advice by TradingWave.
- No **return or performance claims** in marketing, marketplace listings or AI output (see Compliance C-PERF).
- No offshore forex/CFD, and no crypto derivatives for Indian residents, until legal sign-off (Compliance §5–6).
- No co-location / HFT. TradingWave targets the retail and semi-professional band (orders/sec well below exchange thresholds unless the algo is registered).
- No mobile-native apps in v1 (responsive web only; native apps are a later phase).

---

## 2. Personas

| ID | Persona | Profile | Primary jobs-to-be-done | Key fears |
|---|---|---|---|---|
| P1 | **Riya — Aspiring systematic trader** | 26, salaried, trades NSE cash and Nifty options manually; no coding | Turn her rules ("buy when 20 EMA crosses 50 EMA on 15m, SL 1%") into an automated, tested system | Losing money to a bug; jargon; hidden charges |
| P2 | **Arjun — Professional discretionary-to-quant trader** | 38, full-time F&O trader, Python-literate, ₹50L+ capital | Code complex multi-leg options strategies, run walk-forward tests, deploy across 2 broker accounts | Look-ahead bias, unrealistic fills, broker API outages |
| P3 | **Meera — Strategy creator / research analyst** | SEBI-registered RA building strategies for subscribers | Publish strategies in the marketplace, earn revenue, stay compliant | Regulatory exposure, IP leakage |
| P4 | **Vikram — Family-office / small-prop desk lead** | Manages several accounts, needs oversight | Multi-account deployment, consolidated risk, role-based team access, audit trails | Unauthorised orders, no kill switch |
| P5 | **Sana — Developer / integrator** | Builds tools on top of TradingWave | REST/WebSocket APIs, webhooks (e.g. TradingView alerts), sandbox | Breaking API changes, rate limits |
| P6 | **Ops/Compliance admin (internal)** | TradingWave staff | Monitor platform health, users, brokers, algos, incidents; respond to exchange/broker queries | Missing evidence during an audit |
| P7 | **International trader (later)** | Non-resident or resident of US/EU/SG | Trade US equities / permitted forex/crypto via licensed brokers | Jurisdiction eligibility, data residency |

---

## 3. Module catalogue (20 modules)

Priority key: **MVP** = first production release (India) · **V2** = next major release · **Later** = roadmap backlog.
Each user story carries acceptance criteria (AC) in Given/When/Then form. Requirement IDs in the [SRS](02-SRS.md) trace back to the story IDs here (e.g. `US-M01-1`).

### M01 — Visual Drag-and-Drop Strategy Builder · **MVP**

| ID | User story |
|---|---|
| US-M01-1 | As Riya, I want to compose entry/exit rules from blocks (indicator, comparator, value, AND/OR group) so I can build a strategy without code. |
| US-M01-2 | As Riya, I want to set stop-loss, target, trailing SL, partial booking and position sizing on the same canvas. |
| US-M01-3 | As Arjun, I want multi-timeframe conditions (e.g. 1h trend filter + 5m trigger) and session filters (e.g. 09:20–15:00 IST, no entries after 14:45). |
| US-M01-4 | As any user, I want to save, version, duplicate, tag and folder my strategies. |

**Acceptance criteria**
- AC1: Given a canvas with ≥1 entry and ≥1 exit rule, when I save, the strategy is serialised to the **Strategy DSL** (canonical JSON, versioned schema) and validated server-side; invalid graphs show inline errors on the offending block.
- AC2: Nested AND/OR groups to depth ≥ 4 are supported; evaluation order is deterministic and shown in a read-only "rule preview" in plain English.
- AC3: Every save creates an immutable `strategy_version`; editing a version that is deployed live forces a **new** version and never mutates the running one.
- AC4: Undo/redo ≥ 50 steps; keyboard-accessible (WCAG 2.2 AA) block placement.
- AC5: A strategy using a future bar's value (e.g. `close[+1]`) is rejected at validation with error `DSL_LOOKAHEAD`.

### M02 — AI Natural-Language Strategy Builder · **MVP (assistive)**

| ID | User story |
|---|---|
| US-M02-1 | As Riya, I want to type "Sell Bank Nifty weekly straddle at 09:20, exit at 15:15 or 30% combined SL" and get an editable strategy. |
| US-M02-2 | As any user, I want the AI to explain ambiguities and ask before assuming (e.g. "which expiry?"). |

**AC**
- AC1: Output is **always** Strategy DSL rendered in the visual builder; the AI never produces an executable order or deploys anything.
- AC2: Generated DSL passes the same validator as M01; unresolved fields are marked `needs_input` and block save.
- AC3: The AI output carries a visible "AI-generated — review before use" badge until the user has run ≥1 backtest and explicitly confirmed.
- AC4: The AI does not state expected returns or win probabilities (C-PERF).

### M03 — Technical Indicator Library · **MVP**

| ID | User story |
|---|---|
| US-M03-1 | As any user, I want a library of standard indicators (SMA, EMA, WMA, VWAP, RSI, MACD, Bollinger, ATR, SuperTrend, ADX, Stochastic, CCI, OBV, Ichimoku, Pivot points, Donchian, Keltner, Heikin-Ashi, Parabolic SAR, option Greeks/IV, OI/PCR) usable in builder, backtest, paper and live. |

**AC**
- AC1: MVP ships ≥ 40 indicators; each has unit tests against a golden dataset (TA-Lib or published reference values) with tolerance ≤ 1e-9 relative.
- AC2: The **same** indicator implementation is used in backtest, paper and live (single library, versioned); results for identical inputs are bit-identical across engines.
- AC3: Warm-up period is explicit; signals are suppressed until warm-up completes.

### M04 — Custom Indicator Builder · **V2**

| ID | User story |
|---|---|
| US-M04-1 | As Arjun, I want to write a custom indicator in a sandboxed Python subset (or formula editor) and reuse it in strategies. |

**AC**
- AC1: Custom code runs in an isolated sandbox (no network, no filesystem, CPU/memory/time limits); violations fail the run with a clear error.
- AC2: Custom indicators are versioned and pinned by strategy versions.
- AC3: Static analysis rejects references to future bars.

### M05 — Advanced Historical Backtesting Engine · **MVP**

| ID | User story |
|---|---|
| US-M05-1 | As any user, I want to backtest over a chosen date range, instruments, timeframe and capital. |
| US-M05-2 | As Arjun, I want to configure brokerage, statutory charges (STT/CTT, exchange txn, SEBI fee, stamp duty, GST), slippage model and fill model. |
| US-M05-3 | As Arjun, I want options backtests with real historical expiries, strikes and lot sizes, including weekly expiries. |
| US-M05-4 | As Arjun (V2), I want parameter optimisation and walk-forward analysis with out-of-sample reporting. |

**AC**
- AC1: Event-driven, bar-by-bar engine; orders generated on bar *t* fill no earlier than bar *t+1* open (or tick-level when tick data is available); configurable.
- AC2: Corporate actions (splits, bonuses, dividends) are applied point-in-time; survivorship-bias-free universes for index constituents (as-of membership).
- AC3: Lot size, tick size, freeze quantity, circuit limits and trading holidays come from the point-in-time **instrument master**; orders violating them are rejected in the simulation exactly as an exchange would.
- AC4: Identical inputs (strategy version, data snapshot ID, config, engine version, random seed) produce **bit-identical** results (determinism hash stored with the run).
- AC5: A 1-instrument, 1-year, 1-minute backtest completes in ≤ 60 s P95; progress is streamed.

### M06 — Strategy Performance Analytics · **MVP**

| ID | User story |
|---|---|
| US-M06-1 | As any user, I want equity curve, drawdown curve, CAGR, Sharpe, Sortino, Calmar, max DD, profit factor, win rate, expectancy, avg win/loss, exposure, trade list and monthly returns heatmap. |
| US-M06-2 | As Arjun, I want to compare up to 5 runs side by side and export to CSV/PDF. |

**AC**
- AC1: Every metric has a documented formula (risk-free rate, annualisation factor 252 trading days for India) in an in-app glossary.
- AC2: Metrics are recomputed from the trade ledger, not cached approximations; values match an independent pandas reference implementation in CI.
- AC3: Reports carry the disclaimer "Hypothetical results; past performance does not indicate future results" and are **not** shareable publicly with return figures (C-PERF).

### M07 — Virtual Paper Trading Engine · **MVP**

| ID | User story |
|---|---|
| US-M07-1 | As any user, I want to deploy multiple strategies into virtual accounts with virtual capital and see simulated orders, positions, P&L and charges in real time. |
| US-M07-2 | As any user, I want to compare paper performance against the backtest of the same version. |

**AC**
- AC1: Paper engine has **no network route** to any broker order endpoint (enforced by network policy and separate credentials, not just code paths) — see SRS NFR-SAF-01.
- AC2: Uses live market data and the same fill/charge models as the backtester.
- AC3: Paper orders are stored in `paper_orders`, physically separate from `orders` (live).
- AC4: Virtual account can be reset; history is retained for audit.

### M08 — Multi-Broker Integration System · **MVP (1 broker), V2 (3+)**

| ID | User story |
|---|---|
| US-M08-1 | As any user, I want to connect my broker account via the broker's official OAuth login, without giving TradingWave my broker password. |
| US-M08-2 | As any user, I want to see the connection status, token expiry and permissions of each linked account. |

**AC**
- AC1: Only official broker APIs and OAuth flows are used; screen-scraping or credential storage of broker passwords is prohibited.
- AC2: Broker access tokens are envelope-encrypted with KMS-managed keys; never logged; never returned to the browser.
- AC3: Daily forced re-authentication is supported (exchange standard: API sessions logged out before the next trading day).

### M09 — Live Algorithmic Execution Engine · **MVP (gated)**

| ID | User story |
|---|---|
| US-M09-1 | As Arjun, I want to deploy a strategy version live to a specific broker account with explicit confirmation and limits. |
| US-M09-2 | As any user, I want an emergency stop that cancels open orders and (optionally) squares off positions for one deployment, one account, or everything. |

**AC**
- AC1: Live deployment requires: verified KYC-linked broker account, completed risk profile, accepted risk disclosure, ≥1 completed backtest and ≥ N paper-trading sessions (N configurable, default 5), MFA re-prompt, and typed confirmation.
- AC2: Every order carries an idempotency key; duplicate submissions within the dedupe window are rejected.
- AC3: Every order carries the exchange-assigned algo ID / tag required by the broker (C-ALGOID).
- AC4: Pre-trade risk checks (M12) run before every order; a failed check blocks the order and alerts.
- AC5: Kill switch latency: from click to "cancel requests sent for all open orders" ≤ 2 s P99.

### M10 — Universal Broker Adapter · **MVP**

| ID | User story |
|---|---|
| US-M10-1 | As the platform, I need one canonical order/position/instrument model so strategies are broker-agnostic. |

**AC**
- AC1: Adapter interface covers auth, instruments, quotes/stream, place/modify/cancel, order book, trade book, positions, holdings, funds/margins, postback/webhook ingestion.
- AC2: Each adapter publishes a **capability manifest** (supported segments, order types, product types, rate limits, max OPS, AMO support, GTT support) consumed by the builder and risk engine.
- AC3: Adapter conformance suite (record/replay against broker sandbox) must pass before an adapter is enabled.

### M11 — Multi-Account Management · **V2**

| ID | User story |
|---|---|
| US-M11-1 | As Vikram, I want to link multiple broker accounts (own and family, where permitted) and deploy a strategy to a selected set with per-account multipliers. |

**AC**
- AC1: Each account is linked by its own holder's OAuth consent; TradingWave never places orders in an account without that holder's consent.
- AC2: Cross-account aggregation is read-only for reporting; orders are always account-scoped.
- AC3: Family sharing respects the SEBI "family" definition (self, spouse, dependent children, dependent parents) where relevant to registered algos.

### M12 — Portfolio and Risk Management · **MVP**

| ID | User story |
|---|---|
| US-M12-1 | As any user, I want per-strategy, per-account and global limits: max loss/day, max orders/day, max position size, max open positions, max notional, allowed instruments, trading window. |
| US-M12-2 | As Vikram, I want a consolidated real-time view of exposure, margin utilisation and Greeks. |

**AC**
- AC1: Pre-trade checks: price band (LTP ± configurable %, and exchange circuit), quantity ≤ freeze qty, lot multiple, notional cap, OPS throttle (≤ broker/exchange threshold), self-trade prevention within the user's accounts, fat-finger check.
- AC2: Post-trade/at-risk checks: daily MTM loss breach triggers auto-pause and optional square-off.
- AC3: Risk limits are evaluated in the execution path synchronously; risk service unavailability **fails closed** (no orders).

### M13 — Professional Trading Terminal · **V2**

| ID | User story |
|---|---|
| US-M13-1 | As Arjun, I want advanced charts, option chain, watchlists, order ticket, positions and strategy overlays in one workspace. |

**AC**
- AC1: Charts render 10k candles at ≥ 55 fps on a mid-range laptop; tick updates are throttled to the display refresh rate.
- AC2: Manual orders from the terminal are tagged as non-algo and pass the same risk checks.
- AC3: Layouts are saveable per user.

### M14 — WaveAI Trading Assistant · **V2 (MVP: M02 only)**

| ID | User story |
|---|---|
| US-M14-1 | As any user, I want an assistant that explains backtest results, spots overfitting, and suggests robustness tests. |
| US-M14-2 | As P5, I want the assistant to help me with API usage and code. |

**AC**
- AC1: Agents (strategy, backtest, research, analytics, risk monitor, portfolio, developer) operate with **read-only tools** by default; any write action (save strategy, start backtest) requires user confirmation; **no agent can deploy live, change risk limits or place orders** (enforced by the tool permission layer, not by prompt).
- AC2: Every AI interaction is logged (prompt, tool calls, outputs, model version) for audit, with PII minimisation.
- AC3: No personalised buy/sell recommendations on specific securities (would constitute investment advice/research requiring SEBI registration — legal review item).

### M15 — Strategy Marketplace · **Later (legal-gated)**

| ID | User story |
|---|---|
| US-M15-1 | As Meera (SEBI RA), I want to publish strategies to subscribers. |
| US-M15-2 | As Riya, I want to discover and subscribe to strategies with transparent logic and fees. |

**AC**
- AC1: Black-box strategies may only be listed by creators who are SEBI-registered Research Analysts **and** listed through an exchange-empanelled algo provider route (C-BLACKBOX).
- AC2: Listings show logic description, risk metrics and fees; **no past/expected return figures** (C-PERF).
- AC3: Creator KYC, RA registration number verification, revenue share and payouts are recorded.

### M16 — Developer API and Webhooks · **V2 (MVP: internal API only)**

| ID | User story |
|---|---|
| US-M16-1 | As Sana, I want REST + WebSocket APIs with scoped API keys to manage strategies, run backtests and read results. |
| US-M16-2 | As Sana, I want inbound webhooks (e.g. TradingView alerts) to trigger **paper** deployments, and (gated) live deployments of registered strategies. |

**AC**
- AC1: OpenAPI 3.1 spec published; semantic versioning; deprecation window ≥ 90 days.
- AC2: API keys are scoped (read, backtest, paper, live) and IP-allow-listable; live scope requires MFA to create.
- AC3: Inbound webhooks are HMAC-signed and replay-protected (timestamp + nonce).

### M17 — Notifications and Alerts · **MVP**

| ID | User story |
|---|---|
| US-M17-1 | As any user, I want alerts for fills, rejections, risk breaches, token expiry, disconnects and backtest completion via in-app, email, push and Telegram/WhatsApp (where permitted). |

**AC**
- AC1: Critical alerts (risk breach, kill switch, broker disconnect during live session) are delivered in-app ≤ 2 s and email ≤ 60 s P95.
- AC2: Users can configure channels per alert class; critical class cannot be fully muted.

### M18 — Subscription and Billing · **MVP**

| ID | User story |
|---|---|
| US-M18-1 | As any user, I want to choose a plan (Free/Starter/Pro/Elite/Enterprise), pay via UPI/cards/netbanking, and get GST invoices. |

**AC**
- AC1: Plan entitlements (backtests/day, live deployments, accounts, data depth, AI credits) are enforced server-side by an entitlement service.
- AC2: GST-compliant invoices (GSTIN, HSN/SAC, place of supply); recurring payments comply with RBI e-mandate rules via the payment gateway.
- AC3: Dunning, proration, refunds and cancellation flows; no live deployment is silently stopped on payment failure without notice (grace period + alert).

### M19 — User Dashboard · **MVP**

| ID | User story |
|---|---|
| US-M19-1 | As any user, I want a home view of my strategies, deployments (paper/live), P&L today, alerts, broker status and recent backtests. |

**AC**
- AC1: First meaningful paint ≤ 1.5 s on 4G for the dashboard shell; live widgets stream via WebSocket.
- AC2: Live vs paper are visually unmistakable (distinct badge + colour + label), never colour alone.

### M20 — Super Admin Dashboard · **MVP (core), V2 (full)**

| ID | User story |
|---|---|
| US-M20-1 | As P6, I want to manage users, plans, broker configs, algo registry (exchange algo IDs), marketplace moderation, feature flags, system health and audit logs. |
| US-M20-2 | As P6, I want a platform-wide kill switch per broker, per segment, per algo ID. |

**AC**
- AC1: Admin actions require MFA and are dual-controlled (maker-checker) for: global kill switch release, risk-limit overrides, user impersonation (read-only), refunds above threshold.
- AC2: Every admin action is written to the append-only audit log with actor, reason and before/after.
- AC3: Admins can never view decrypted broker tokens.

---

## 4. Scope summary

| Module | MVP (India v1) | V2 | Later |
|---|:-:|:-:|:-:|
| M01 Visual builder | ● | | |
| M02 NL builder | ● (assistive) | | |
| M03 Indicators | ● (≥40) | +more | |
| M04 Custom indicators | | ● | |
| M05 Backtester | ● | optimisation, walk-forward | Monte Carlo, portfolio-level |
| M06 Analytics | ● | | |
| M07 Paper trading | ● | | |
| M08 Broker integration | ● 1 broker | 3+ Indian brokers | IBKR, OANDA, crypto |
| M09 Live execution | ● gated | | |
| M10 Universal adapter | ● | | |
| M11 Multi-account | | ● | |
| M12 Risk | ● | portfolio Greeks | |
| M13 Terminal | basic charts | ● | |
| M14 WaveAI | (via M02) | ● | autonomous research jobs |
| M15 Marketplace | | | ● legal-gated |
| M16 Developer API | internal | ● | |
| M17 Notifications | ● | | |
| M18 Billing | ● | | multi-currency |
| M19 User dashboard | ● | | |
| M20 Super admin | ● core | ● full | |

**Market coverage at MVP:** NSE Equity (cash), NSE F&O (NFO), BSE Equity, MCX commodity futures/options — subject to the chosen broker's API coverage. Exchange-traded currency derivatives: V2. International: Later, per-jurisdiction.

---

## 5. Key user journeys

```mermaid
journey
    title Riya: idea to first live deployment
    section Create
      Describe idea to WaveAI: 4: Riya
      Edit blocks in visual builder: 4: Riya
    section Validate
      Run 3-year backtest: 5: Riya
      Review analytics and AI robustness notes: 4: Riya
    section Rehearse
      Paper trade 5 sessions: 4: Riya
    section Go live
      Connect broker via OAuth: 3: Riya
      Accept risk disclosure, set limits, MFA confirm: 3: Riya
      Monitor; use emergency stop if needed: 4: Riya
```

---

## 6. Success metrics

| Category | Metric | Target (6 months after GA) |
|---|---|---|
| Activation | % sign-ups completing first backtest within 24 h | ≥ 45% |
| Engagement | Weekly active builders / MAU | ≥ 35% |
| Funnel | Backtest → paper conversion | ≥ 25% |
| Funnel | Paper (≥5 sessions) → live conversion | ≥ 10% |
| Revenue | Free → paid conversion | ≥ 4% |
| Revenue | Monthly logo churn (paid) | ≤ 5% |
| Quality | Backtest vs paper divergence (same version, same period) on fills | ≤ 5 bps median slippage gap |
| Reliability | Live order path availability during market hours | ≥ 99.95% |
| Safety | Orders sent without passing risk checks | **0** |
| Safety | Unreconciled live orders at EOD | **0** (all resolved or escalated by T+0 22:00 IST) |
| Compliance | Live orders missing exchange algo tag | **0** |
| Support | P1 incident MTTR | ≤ 30 min |

---

## 7. Assumptions and dependencies

1. TradingWave will operate as (or through) an **exchange-empanelled algo provider** acting as agent of partner broker(s), or in a broker white-label arrangement — the exact model is decided in Phase 7 with counsel (see Compliance §3.4).
2. Historical data licences (NSE/BSE/MCX via authorised vendors) are procured; redistributing exchange real-time data to end users requires vendor/exchange licensing.
3. At least one Indian broker agrees to an API/partner arrangement covering vendor API keys, hosting model and algo registration.
4. Payment gateway with RBI-compliant recurring mandates (e.g. Razorpay, Cashfree, PayU — vendor TBD).
5. LLM provider(s) with India-compatible data processing terms (vendor TBD; DPDP data-processor contract).

## 8. Regulatory gating (summary)

Live trading for Indian residents is **disabled by default** at the feature-flag level and can only be enabled per broker + segment after:

1. Written legal opinion from Indian securities counsel on TradingWave's role under the SEBI retail-algo framework.
2. Exchange empanelment as Algo Provider (or documented broker-hosted alternative) and strategy registration / algo-ID process agreed with the broker.
3. Broker due-diligence completed and partner agreement signed.
4. Security audit (ISO 27001-aligned controls; external penetration test) passed.

Full detail: [05-compliance-matrix.md](05-compliance-matrix.md).

## 9. Open questions for the client

| # | Question | Needed by |
|---|---|---|
| Q1 | Which Indian broker is the launch partner? (Shortlist: Zerodha, Upstox, Angel One, Dhan, Fyers) | Phase 6 start |
| Q2 | Will TradingWave seek its own exchange empanelment as Algo Provider, or launch via a broker-hosted/white-label route? | Phase 1 end |
| Q3 | Is any marketplace creator expected to be SEBI-RA registered at launch? | Phase 10 |
| Q4 | Plan pricing and AI-credit allowances | Phase 11 |
| Q5 | Cloud region preference (AWS ap-south-1 Mumbai vs GCP asia-south1) and data-residency stance | Phase 1 |
