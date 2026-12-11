# 02 — Software Requirements Specification (SRS)

| Field | Value |
|---|---|
| Status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |
| Traces to | [PRD](01-PRD.md) user stories `US-Mxx-n` · [Compliance controls](05-compliance-matrix.md) `C-*` |

Keywords **SHALL**, **SHOULD**, **MAY** follow RFC 2119. Each requirement has a stable ID; IDs are never reused.

ID scheme: `FR-<AREA>-nnn` (functional), `NFR-<CLASS>-nn` (non-functional). Areas: AUTH, STR (strategy), IND, BT (backtest), AN (analytics), PT (paper), BRK (broker), EXE (execution/OMS), RSK, MD (market data), AI, MKT, API, NTF, BIL, DSH, ADM, AUD.

---

## 1. Scope and context

TradingWave is a multi-tenant SaaS composed of independently deployable services (see [Architecture](03-system-architecture.md)). This SRS covers the first production release (India) plus requirements that constrain the architecture for later international expansion.

### 1.1 Definitions

| Term | Meaning |
|---|---|
| Strategy DSL | Canonical, versioned JSON representation of a strategy; the only input accepted by backtest, paper and live engines |
| Strategy version | Immutable snapshot of a DSL document + pinned indicator library version |
| Deployment | A strategy version bound to an account (paper or live) with risk limits and schedule |
| OMS | Order Management System within the execution service |
| Algo ID / tag | Exchange-assigned identifier that SHALL accompany every algo order routed through a broker API (SEBI Feb 2025 framework) |
| OPS | Orders per second; exchange threshold currently ≤ 10 OPS per exchange/segment for unregistered client algos |
| Data snapshot | Immutable, content-addressed identifier of the market data used in a backtest |
| Market hours | Exchange-session times in IST per segment, from the trading calendar service |

---

## 2. Functional requirements

### 2.1 Identity, access and tenancy (AUTH)

| ID | Requirement | Trace |
|---|---|---|
| FR-AUTH-001 | The system SHALL support email+password (Argon2id hashing), Google and Apple sign-in. | M19 |
| FR-AUTH-002 | The system SHALL require TOTP or WebAuthn MFA for any user with a linked broker account, and SHALL re-prompt MFA (step-up) for: live deployment, risk-limit increase, API key with `live` scope, kill-switch release. | M09, M16, C-SEC |
| FR-AUTH-003 | The system SHALL implement RBAC with roles: `owner`, `trader`, `viewer`, `developer`, and staff roles `support`, `ops`, `compliance`, `admin`, `super_admin`. | M20 |
| FR-AUTH-004 | Every tenant-scoped table SHALL be protected by PostgreSQL Row-Level Security keyed on `org_id`; services SHALL set the tenant context per transaction. | NFR-SEC-03 |
| FR-AUTH-005 | The system SHALL record user KYC-lite data (name, PAN last 4 / hash, country of residence, tax residency) required for market-eligibility decisions, minimised per DPDP. | C-ELIG, C-DPDP |
| FR-AUTH-006 | The system SHALL evaluate **market eligibility** (country, residency, exchange, broker, instrument class) on every deployment and every order, using a rules table maintained by compliance staff. | C-ELIG |

### 2.2 Strategy authoring (STR)

| ID | Requirement | Trace |
|---|---|---|
| FR-STR-001 | Strategies SHALL be stored as Strategy DSL documents validated against a JSON Schema (`strategy-dsl/vN`). | US-M01-1 |
| FR-STR-002 | The DSL SHALL support: instruments/universe, timeframes (1m, 3m, 5m, 15m, 30m, 1h, 1d, and tick for V2), indicators, comparators (`>`, `<`, `crosses_above`, `crosses_below`, `between`), boolean groups (AND/OR/NOT, nested ≥ 4), entry rules, exit rules, stop-loss (fixed/ATR/%), target, trailing SL, partial exit, position sizing (fixed qty, fixed capital, % equity, risk-per-trade), session filters, re-entry rules, max trades per day, portfolio-level rules. | US-M01-1..3 |
| FR-STR-003 | The validator SHALL reject any expression referencing a bar index > current bar (`DSL_LOOKAHEAD`), any undefined symbol, and any instrument not tradeable on the selected segment. | US-M01 AC5 |
| FR-STR-004 | Saving SHALL create an immutable `strategy_version` with a content hash (SHA-256 of canonical JSON). Deployed versions SHALL be immutable. | US-M01-4 |
| FR-STR-005 | Users SHALL be able to duplicate, rename, tag, folder, archive and diff versions of strategies. | US-M01-4 |
| FR-STR-006 | Code strategies (V2) SHALL implement a documented Python interface (`on_bar`, `on_fill`, `on_timer`) executed in a sandbox with no network/filesystem access and CPU/memory/time quotas. | M01, M04 |
| FR-STR-007 | Each strategy version SHALL carry a classification: `white_box` (logic visible to the user) or `black_box` (logic hidden). Black-box versions SHALL be deployable live only through the marketplace path that satisfies C-BLACKBOX. | C-BLACKBOX |

### 2.3 Indicators (IND)

| ID | Requirement | Trace |
|---|---|---|
| FR-IND-001 | A single versioned indicator library SHALL be used by backtest, paper and live engines. | US-M03 AC2 |
| FR-IND-002 | Each indicator SHALL declare inputs, parameters with bounds, warm-up length and output series. | US-M03 AC3 |
| FR-IND-003 | Indicator implementations SHALL pass golden tests at ≤ 1e-9 relative tolerance. | US-M03 AC1 |
| FR-IND-004 (V2) | Custom indicators SHALL run in the same sandbox as code strategies and be versioned. | M04 |

### 2.4 Backtesting (BT)

| ID | Requirement | Trace |
|---|---|---|
| FR-BT-001 | The backtester SHALL be event-driven and process bars/ticks in timestamp order using a point-in-time data view. | M05 |
| FR-BT-002 | Default fill model: market-type exits fill at next bar open ± slippage; limit orders fill only if the next bar's range crosses the limit (conservative: touch ≠ fill unless configured). | M05 AC1 |
| FR-BT-003 | Slippage models: fixed ticks, % of price, spread-based (when quotes available), volume-participation cap (max % of bar volume). | US-M05-2 |
| FR-BT-004 | Charge models SHALL include brokerage (per-broker template), STT/CTT, exchange transaction charges, SEBI turnover fee, stamp duty, GST and IPFT where applicable, versioned by effective date. | US-M05-2 |
| FR-BT-005 | The engine SHALL enforce point-in-time lot size, tick size, freeze quantity, price bands, expiry calendar and trading holidays from the instrument master. | M05 AC3 |
| FR-BT-006 | Options backtests SHALL use historical option contracts (actual strikes/expiries, including weekly), and SHALL NOT synthesise prices for contracts lacking data unless the user explicitly selects a model-price mode, in which case results are flagged `synthetic`. | US-M05-3 |
| FR-BT-007 | Each run SHALL persist: strategy version hash, data snapshot ID, engine version, config hash, seed, and a result hash. Re-running with identical inputs SHALL reproduce the result hash. | NFR-DET-01 |
| FR-BT-008 | Runs SHALL be queued, cancellable, and stream progress via WebSocket. | US-M05 AC5 |
| FR-BT-009 (V2) | Grid/random/Bayesian parameter optimisation and walk-forward analysis with explicit in-sample/out-of-sample split; reports SHALL show OOS metrics separately and warn on overfitting (e.g. deflated Sharpe). | US-M05-4 |

### 2.5 Analytics (AN)

| ID | Requirement |
|---|---|
| FR-AN-001 | Compute and display: net P&L, CAGR, volatility, Sharpe, Sortino, Calmar, max drawdown (abs/%), drawdown duration, profit factor, win rate, expectancy, avg win/loss, largest win/loss, exposure %, number of trades, monthly/yearly returns, charges breakdown. |
| FR-AN-002 | Formulas and conventions (252 trading days, configurable risk-free rate, default 6.5% p.a. — to be confirmed by client) SHALL be documented in-app. |
| FR-AN-003 | Compare up to 5 runs; export CSV and PDF. |
| FR-AN-004 | Every rendered report SHALL include the hypothetical-results disclaimer and SHALL NOT be published to public URLs with return figures (C-PERF). |

### 2.6 Paper trading (PT)

| ID | Requirement |
|---|---|
| FR-PT-001 | Paper deployments SHALL consume the live market-data stream and use the backtester's fill and charge models. |
| FR-PT-002 | The paper engine SHALL be a separate service with **no credentials and no network egress** to broker order endpoints (enforced by Kubernetes NetworkPolicy and egress firewall). |
| FR-PT-003 | Paper orders, fills and positions SHALL be stored in dedicated tables (`paper_*`). |
| FR-PT-004 | Users SHALL be able to run ≥ 10 concurrent paper deployments (plan-dependent) and reset virtual capital. |

### 2.7 Broker integration (BRK)

| ID | Requirement |
|---|---|
| FR-BRK-001 | Each broker adapter SHALL implement the Universal Broker Adapter interface: `authorize`, `refresh/expire`, `instruments`, `quotes`, `stream`, `place`, `modify`, `cancel`, `orders`, `trades`, `positions`, `holdings`, `funds`, `ingest_postback`. |
| FR-BRK-002 | Each adapter SHALL ship a capability manifest (segments, order types, product types, validity, AMO/GTT, rate limits, OPS caps, session rules, algo-tag field mapping). |
| FR-BRK-003 | Broker linking SHALL use the broker's official OAuth/redirect login only. Broker passwords and TOTP secrets SHALL never be collected or stored. |
| FR-BRK-004 | Access tokens SHALL be encrypted at rest with per-tenant data keys wrapped by KMS, decrypted only inside the broker-gateway service memory. |
| FR-BRK-005 | The system SHALL detect token expiry, notify the user ≥ 30 min before session start when re-login is required, and pause dependent live deployments safely (no new entries; exits per policy). |
| FR-BRK-006 | The system SHALL honour the exchange standard that API sessions are logged out daily before the next trading day. |
| FR-BRK-007 | Where the broker requires a **static IP** for API order flow, outbound order traffic SHALL egress only from registered static IPs (NAT gateway with Elastic IPs), recorded per broker. | 
| FR-BRK-008 | An adapter SHALL be enabled for live use only after passing the conformance suite and being approved in the admin console (maker-checker). |

### 2.8 Execution / OMS (EXE)

| ID | Requirement |
|---|---|
| FR-EXE-001 | The OMS SHALL maintain an order state machine: `NEW → RISK_PASSED → SENT → ACKED → (PARTIALLY_FILLED)* → FILLED | CANCELLED | REJECTED | EXPIRED`, plus `RISK_REJECTED`, `SEND_FAILED`, `UNKNOWN` (needs reconciliation). Illegal transitions SHALL be rejected and alerted. |
| FR-EXE-002 | Every order SHALL carry a client order ID = deterministic idempotency key `hash(deployment_id, signal_id, leg, attempt)`; duplicate keys within the trading day SHALL be rejected. |
| FR-EXE-003 | Every live algo order SHALL include the exchange algo ID/tag mapped via the broker's API field; orders lacking a valid tag SHALL be blocked (C-ALGOID). |
| FR-EXE-004 | The OMS SHALL handle partial fills, and SHALL size exits from **filled** quantity, never from intended quantity. |
| FR-EXE-005 | Reconciliation SHALL run: on every broker postback/stream event; on a timer every 5 s for orders in non-terminal state; on reconnect; and at end of day. Divergence between internal and broker state SHALL set `UNKNOWN`, block new orders for that deployment, and alert. |
| FR-EXE-006 | On WebSocket disconnect the system SHALL reconnect with exponential backoff + jitter, re-subscribe, then run a full reconciliation before resuming signal-driven orders. |
| FR-EXE-007 | Trading-session awareness: no orders outside segment session (incl. pre-open, muhurat and special sessions from the calendar); configurable auto square-off time per product type before broker auto-square-off. |
| FR-EXE-008 | Emergency stop SHALL exist at four scopes: deployment, account, user, platform (admin). Actions: halt new orders; cancel open orders; optional square-off with confirmation. |
| FR-EXE-009 | The OMS SHALL enforce per-account OPS ≤ min(broker cap, exchange threshold, user plan cap) using a token bucket keyed on the broker's calendar second, so unregistered strategies never exceed 10 OPS per exchange/segment. |
| FR-EXE-010 | Market orders SHALL be disabled for algo orders where the exchange prohibits them (e.g. NSE commodity segment algo restrictions); the strategy SHALL use marketable-limit orders with a configurable protection band. |
| FR-EXE-011 | Live deployment SHALL require explicit user confirmation per FR-AUTH-002 and the preconditions in PRD M09 AC1. |

### 2.9 Risk (RSK)

| ID | Requirement |
|---|---|
| FR-RSK-001 | Pre-trade checks (synchronous, in order path): eligibility, instrument allow-list, trading window, price band/circuit, lot multiple, freeze qty (auto-slice only if broker supports iceberg/slicing), max order value, max position, max open orders, daily order count, OPS throttle, margin sufficiency (broker margin API where available), duplicate/idempotency, self-trade prevention. |
| FR-RSK-002 | At-risk checks (streaming): MTM loss per deployment/account/day, drawdown from peak, consecutive-loss count, abnormal order-reject rate (>N rejects/min triggers auto-pause). |
| FR-RSK-003 | Risk service failures SHALL fail closed. |
| FR-RSK-004 | Limit changes SHALL be versioned and audited; increases require MFA; decreases apply immediately. |
| FR-RSK-005 | Platform-level circuit breakers: per broker, per segment, per algo ID — controllable only by `ops`/`admin` roles with maker-checker for release. |

### 2.10 Market data (MD)

| ID | Requirement |
|---|---|
| FR-MD-001 | Ingest real-time ticks via licensed vendor/broker feeds; normalise to a canonical tick schema with exchange timestamp and receive timestamp. |
| FR-MD-002 | Build OHLCV bars (1m base) with deterministic rules; publish ticks and bars on Kafka topics partitioned by instrument token. |
| FR-MD-003 | Maintain a daily point-in-time instrument master (symbol, token, segment, lot size, tick size, expiry, strike, option type, freeze qty) with effective-dated history. |
| FR-MD-004 | Historical store in TimescaleDB hypertables with compression; immutable data snapshots for backtests. |
| FR-MD-005 | Data-quality checks: gaps, out-of-order ticks, zero/negative prices, spikes > N σ; failing bars are flagged, never silently patched. |
| FR-MD-006 | Market-data redistribution to end users SHALL respect vendor/exchange licence terms (display vs non-display use). |

### 2.11 WaveAI (AI)

| ID | Requirement |
|---|---|
| FR-AI-001 | AI agents SHALL access platform functions only through an allow-listed tool registry; each tool declares `read` or `write`; `write` tools require user confirmation; tools for live deployment, order placement, risk-limit change and kill-switch release SHALL NOT exist in the AI registry. |
| FR-AI-002 | AI-generated strategies SHALL pass the DSL validator and be labelled `origin=ai` until the user confirms after a backtest. |
| FR-AI-003 | AI output SHALL NOT include return predictions or personalised security recommendations; an output policy filter SHALL enforce this and log violations. |
| FR-AI-004 | Prompts, tool calls, responses and model IDs SHALL be logged with PII redaction; retention per data-retention policy. |
| FR-AI-005 | Model providers SHALL be accessed via an internal gateway enabling provider swap, rate limiting, cost metering (AI credits) and no-training data terms. |

### 2.12 Marketplace (MKT) — Later

| ID | Requirement |
|---|---|
| FR-MKT-001 | Creator onboarding SHALL capture KYC and, for black-box listings, verified SEBI RA registration. |
| FR-MKT-002 | Listings SHALL NOT display past or expected returns; moderation queue required before publish. |
| FR-MKT-003 | Subscriptions SHALL deploy only to the subscriber's own accounts with the subscriber's own risk limits. |

### 2.13 Developer API & webhooks (API)

| ID | Requirement |
|---|---|
| FR-API-001 | Public REST API documented in OpenAPI 3.1; WebSocket API for streams; versioned under `/v1`. |
| FR-API-002 | API keys: hashed at rest, scoped, expirable, IP allow-list optional (mandatory for `live` scope). |
| FR-API-003 | Rate limits per key and per org; `429` with `Retry-After`. |
| FR-API-004 | Inbound webhooks SHALL require HMAC-SHA256 signature, timestamp within ±30 s, and single-use nonce. |
| FR-API-005 | Outbound webhooks SHALL be signed, retried with backoff for 24 h, and visible in a delivery log. |

### 2.14 Notifications (NTF)

| ID | Requirement |
|---|---|
| FR-NTF-001 | Channels: in-app (WebSocket), email, web push; Telegram and WhatsApp Business API (V2). |
| FR-NTF-002 | Alert classes: `critical` (kill switch, risk breach, disconnect in session, reconciliation UNKNOWN), `trade` (fills/rejects), `system` (token expiry, backtest done), `billing`, `marketing` (opt-in only, DPDP consent). |
| FR-NTF-003 | Critical alerts cannot be disabled entirely; at least in-app + one other channel. |

### 2.15 Billing (BIL)

| ID | Requirement |
|---|---|
| FR-BIL-001 | Plans and entitlements stored as data; an entitlement service answers `can(org, feature, qty)` with caching ≤ 60 s. |
| FR-BIL-002 | Payments via an RBI-authorised payment aggregator; recurring via e-mandate (UPI AutoPay / card mandate). |
| FR-BIL-003 | GST invoices with sequential numbering per financial year, GSTIN capture for B2B, place of supply. |
| FR-BIL-004 | Payment failure → grace period (configurable, default 3 days) with notices; live deployments are never terminated mid-session for billing reasons; they are prevented from starting the next session. |

### 2.16 Dashboards (DSH, ADM)

| ID | Requirement |
|---|---|
| FR-DSH-001 | User dashboard per PRD M19. Live and paper SHALL be distinguished by label + icon + colour. |
| FR-ADM-001 | Admin console per PRD M20, including algo registry (exchange algo IDs per strategy/broker/exchange), broker config, feature flags, kill switches, user management, marketplace moderation, audit log search. |
| FR-ADM-002 | Maker-checker on sensitive admin actions; admin sessions time out after 15 min idle. |

### 2.17 Audit (AUD)

| ID | Requirement |
|---|---|
| FR-AUD-001 | All security-relevant and trading-relevant events SHALL be written to an append-only audit log (hash-chained per day; daily root hash anchored to WORM object storage). |
| FR-AUD-002 | Order lifecycle events SHALL be retained ≥ 5 years (exchange audit-trail standard for API orders), and include user, account, deployment, strategy version hash, algo ID, client IP / egress IP, risk-check results and broker responses. |
| FR-AUD-003 | Audit records SHALL be exportable for broker/exchange/regulator requests within 1 business day. |

---

## 3. Non-functional requirements

### 3.1 Performance and latency

| ID | Requirement |
|---|---|
| NFR-PERF-01 | Signal → order-sent (internal: strategy runtime emits signal → OMS → risk → broker gateway → HTTP request leaves the egress) **≤ 50 ms P99**, ≤ 15 ms P50, excluding broker/network latency. |
| NFR-PERF-02 | Tick ingest → bar close published ≤ 100 ms P99 after bar boundary. |
| NFR-PERF-03 | Tick ingest → strategy runtime receive ≤ 20 ms P99 (in-region). |
| NFR-PERF-04 | Kill switch: request → cancel requests dispatched for all open orders in scope ≤ 2 s P99 for ≤ 500 open orders. |
| NFR-PERF-05 | REST API P95 ≤ 200 ms for reads, ≤ 500 ms for writes (excluding long-running jobs). |
| NFR-PERF-06 | Backtest: 1 instrument × 1 year × 1-minute bars ≤ 60 s P95; 1 instrument × 10 years daily ≤ 10 s P95. |
| NFR-PERF-07 | Capacity at GA: 10,000 concurrent paper deployments, 2,000 concurrent live deployments, 5,000 subscribed instruments, 50,000 concurrent WebSocket clients. Horizontal scale beyond via partitioning. |

### 3.2 Availability and resilience

| ID | Requirement |
|---|---|
| NFR-AVL-01 | Live execution path (market data → strategy runtime → OMS → broker gateway) **99.95%** during Indian market hours (09:00–23:55 IST across NSE/BSE/MCX sessions). |
| NFR-AVL-02 | Non-trading services (UI, backtests, AI) 99.9% monthly. |
| NFR-AVL-03 | Multi-AZ deployment for all stateful components; RPO ≤ 1 min, RTO ≤ 15 min for the trading path; RPO ≤ 15 min, RTO ≤ 4 h for the rest. Cross-region DR design in the later DR plan. |
| NFR-AVL-04 | No deployments of execution-path services during market hours except emergency fixes approved by on-call lead. |
| NFR-AVL-05 | Graceful degradation: if AI, analytics or billing are down, live trading continues; if risk or reconciliation is down, live trading halts (fail-closed). |

### 3.3 Determinism

| ID | Requirement |
|---|---|
| NFR-DET-01 | Backtests SHALL be bit-reproducible given (strategy version hash, data snapshot ID, engine version, config hash, seed). |
| NFR-DET-02 | Strategy runtime SHALL be a pure function of (state, event); wall-clock reads, randomness and I/O are injected; the same event log replayed SHALL produce the same signals (enables incident replay). |
| NFR-DET-03 | Decimal arithmetic (Python `Decimal` / Rust `rust_decimal`, or integer paise/ticks) for prices, quantities, charges and P&L; no binary floats in money paths. Indicators MAY use float64 internally but rounding at the signal boundary is specified. |
| NFR-DET-04 | All timestamps stored in UTC with exchange timestamp preserved; display in IST (or user locale). Event ordering by (exchange_ts, sequence). |
| NFR-DET-05 | Live deployments SHALL persist every input event and emitted signal so any trading day can be replayed in the backtester ("live-to-sim parity" report). |

### 3.4 Auditability

| ID | Requirement |
|---|---|
| NFR-AUD-01 | Append-only, tamper-evident audit store (hash chain + WORM). |
| NFR-AUD-02 | Every live order traceable to: end user, account, strategy version hash, deployment, algo ID, egress IP, risk decisions, and the market data snapshot at decision time. |
| NFR-AUD-03 | Clock sync: all hosts NTP/PTP-synced to ≤ 1 ms of reference; drift alarms at 5 ms. |
| NFR-AUD-04 | Retention: trading/audit ≥ 5 years; security logs ≥ 1 year hot + archive; personal data per DPDP purpose-limitation (see compliance). |

### 3.5 Security

| ID | Requirement |
|---|---|
| NFR-SEC-01 | TLS 1.2+ (1.3 preferred) everywhere; mTLS between services in the execution path. |
| NFR-SEC-02 | Secrets in a managed secrets store; envelope encryption with KMS; key rotation ≥ annually; broker tokens decrypted only in broker-gateway memory. |
| NFR-SEC-03 | Tenant isolation via RLS + per-tenant data keys; automated tests asserting cross-tenant access is denied. |
| NFR-SEC-04 | WAF + bot protection + rate limiting at the edge; DDoS protection. |
| NFR-SEC-05 | OWASP ASVS Level 2 for web/API; annual third-party penetration test and before each go-live of a new broker; ISO/IEC 27001:2022-aligned ISMS (certification required for exchange algo-provider empanelment). |
| NFR-SEC-06 | SBOM generation, dependency scanning, container image signing, least-privilege IAM. |
| NFR-SEC-07 | Personal data breach response runbook meeting DPDP Rules notification obligations (to Board and affected principals). |

### 3.6 Safety (trading)

| ID | Requirement |
|---|---|
| NFR-SAF-01 | Paper and live are segregated at network, credential and database-table level. |
| NFR-SAF-02 | Fail-closed on risk, reconciliation, eligibility, algo-tag lookup or clock-skew failures. |
| NFR-SAF-03 | Feature flags default to **off** for live trading per broker × segment × jurisdiction. |
| NFR-SAF-04 | Two-person rule for production changes to risk rules, adapters and OMS. |

### 3.7 Usability and accessibility

| ID | Requirement |
|---|---|
| NFR-UX-01 | WCAG 2.2 AA; colour-contrast checked in both dark and light themes. |
| NFR-UX-02 | Responsive: desktop ≥ 1280, tablet 768–1279, mobile ≥ 360 px. |
| NFR-UX-03 | Core Web Vitals: LCP ≤ 2.5 s, INP ≤ 200 ms, CLS ≤ 0.1 at P75. |
| NFR-UX-04 | Reduced-motion preference honoured for all animations. |
| NFR-UX-05 | i18n-ready (English at launch; Hindi V2); currency and number formats per locale (₹ lakh/crore grouping for en-IN). |

### 3.8 Observability

| ID | Requirement |
|---|---|
| NFR-OBS-01 | Prometheus metrics (RED + USE) for every service; trading-specific SLIs: signal→send latency, reject rate, reconciliation lag, unknown-state count, OPS per account. |
| NFR-OBS-02 | Distributed tracing (OpenTelemetry) across signal → order → broker response. |
| NFR-OBS-03 | Sentry for frontend and backend exceptions with PII scrubbing. |
| NFR-OBS-04 | Grafana dashboards + paging alerts (on-call) for execution-path SLO burn. |

### 3.9 Maintainability and portability

| ID | Requirement |
|---|---|
| NFR-MNT-01 | Each service independently deployable (Docker, Helm), with its own schema migrations and contract tests. |
| NFR-MNT-02 | Test coverage: ≥ 85% lines for OMS, risk, adapters, backtester core; property-based tests for state machines; replay tests from recorded sessions. |
| NFR-MNT-03 | Cloud-portable: no proprietary managed service in the execution path without an abstraction. |
| NFR-MNT-04 | International readiness: jurisdiction, currency, calendar, charges and eligibility are data-driven, not hard-coded. |

---

## 4. External interfaces

| Interface | Direction | Protocol | Notes |
|---|---|---|---|
| Broker trading APIs | Out/in | HTTPS REST + WebSocket + postbacks | Per adapter manifest; static-IP egress where required |
| Market data vendor / broker feed | In | WebSocket/TCP | Licensed |
| Payment gateway | Out/in | HTTPS + webhooks | RBI-authorised PA |
| Email / push / messaging | Out | HTTPS | Transactional providers |
| LLM providers | Out | HTTPS | Via AI gateway |
| Exchange algo registration | Manual/broker-mediated | Broker/exchange portals | Algo IDs recorded in admin algo registry |

## 5. Constraints

- Regulatory constraints in [05-compliance-matrix.md](05-compliance-matrix.md) override any functional requirement here.
- Primary hosting region in India (e.g. Mumbai) for latency to exchanges/brokers and data-residency posture.

## 6. Traceability

A machine-readable trace matrix (`requirements.csv`: ID, text, PRD story, compliance control, test case IDs) will be generated in Phase 1 and kept in CI so that every requirement maps to ≥ 1 automated or manual test.
