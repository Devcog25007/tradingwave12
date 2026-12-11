# 06 — Development Roadmap

| Field | Value |
|---|---|
| Status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |

> **Approval gate.** Each phase starts only after the client approves the previous phase's deliverables in writing (GitHub release tag + sign-off note). Durations are indicative estimates for a core team of ~8–10 engineers (2 frontend, 4 backend/platform, 1 quant/data, 1 QA/SDET, 1 DevOps/SRE, plus design and compliance support) and will be re-estimated at each gate.

```mermaid
gantt
    title TradingWave — indicative plan (assumes Phase 1 kickoff 4 Jan 2027)
    dateFormat  YYYY-MM-DD
    axisFormat  %b %Y
    section Foundation
    P0 Blueprint (done when approved)      :active, p0, 2026-12-10, 32d
    P1 Foundation & Auth                   :p1, 2027-01-11, 42d
    P2 Market Data                         :p2, 2027-02-08, 42d
    section Build & Test
    P3 Strategy Builder                    :p3, 2027-02-22, 42d
    P4 Backtester & Analytics              :p4, 2027-03-15, 49d
    P5 Paper Trading                       :p5, 2027-04-26, 28d
    section Go live (gated)
    P6 Broker Adapter (1 Indian broker)    :p6, 2027-05-10, 42d
    P7 Live Execution / OMS / Risk         :p7, 2027-06-07, 49d
    section Expand
    P8 WaveAI                              :p8, 2027-05-24, 56d
    P9 Marketplace (legal-gated)           :p9, 2027-08-02, 42d
    P10 Billing                            :p10, 2027-06-21, 28d
    P11 Admin (full)                       :p11, 2027-07-05, 28d
    P12 Hardening & GA                     :p12, 2027-07-26, 42d
```

Phases 8, 10 and 11 can run in parallel with execution work once the platform foundation is stable. Live trading (P7 exit) is additionally blocked by the regulatory gate in [Compliance](05-compliance-matrix.md).

---

## Phase 0 — Blueprint *(this repository)*

| Deliverables | Exit criteria |
|---|---|
| README, PRD, SRS, system architecture, data model, compliance matrix, roadmap | Client reviews and approves; open questions (PRD §9) answered or owners assigned; legal counsel engaged for compliance review |

## Phase 1 — Foundation & Auth

| Deliverables | Exit criteria |
|---|---|
| Monorepo layout (`apps/web`, `apps/admin`, `services/*`, `libs/wave-core`, `libs/wave-contracts`), CI (lint, type-check, tests, SBOM, image signing) | CI green on main; branch protection + 2 reviewers for `services/oms`, `services/risk`, `services/broker-gateway` |
| Infrastructure as code (Terraform) for dev/staging in India region; Kubernetes, Postgres, Timescale, Redis, Redpanda, object store, KMS | `make up` local stack via Docker Compose; staging deploy via GitOps |
| identity-svc: sign-up/sign-in, email verification, MFA (TOTP + WebAuthn), RBAC, orgs, consents (DPDP notice v1), RLS scaffold | Cross-tenant access tests pass; MFA step-up works; OWASP ASVS L2 checklist for auth ≥ 90% |
| api-gateway with JWT, rate limiting, WebSocket fan-out skeleton | P95 < 50 ms for auth endpoints in staging |
| Design system v0 (tokens: dark navy, teal/blue accents; typography; base components) and public-site shell | Lighthouse ≥ 90 perf/accessibility on shell pages |
| audit-svc v1 (hash-chained append-only log) | Daily chain verification job passes; tamper test fails as expected |
| Observability baseline (Prometheus, Grafana, Loki, Tempo, Sentry) | Dashboards for every service; alert routing to on-call |
| Requirements trace matrix (`requirements.csv`) in CI | Every SRS ID mapped to a planned test |

## Phase 2 — Market Data

| Deliverables | Exit criteria |
|---|---|
| Vendor/broker feed handler(s) for NSE/BSE/MCX; canonical tick schema; Kafka topics | 5,000 instruments streamed in staging; tick→topic P99 < 20 ms |
| Bar builder (1m base) + Timescale hypertables + continuous aggregates; IST session alignment | Bars match vendor/broker reference bars for 20 sample instruments × 20 days (≥ 99.9% exact OHLCV) |
| Point-in-time instrument master incl. F&O expiries, lot sizes, freeze qty; trading calendar | Daily load automated; historical as-of queries correct for lot-size changes |
| Historical data import + immutable Parquet snapshots | Snapshot hash reproducible; 10 years daily + ≥ 3 years 1-minute for NIFTY 500 + F&O underlyings |
| Data-quality checks and dashboard | Gaps/spikes flagged, none silently patched |

## Phase 3 — Strategy Builder

| Deliverables | Exit criteria |
|---|---|
| Strategy DSL v1 JSON Schema + validator (look-ahead, symbol, segment checks) | 100% of DSL examples validate; fuzz tests produce no crashes |
| `wave-core` indicator library (≥ 40 indicators) with golden tests | All golden tests within 1e-9 relative |
| Visual drag-and-drop builder (entry/exit, SL/target/trailing/partial, sizing, session filters, MTF) | Usability test with 5 target users: 4/5 build a crossover strategy unaided in < 10 min |
| Strategy CRUD, versioning, diff, folders, tags; plain-English rule preview | Deployed-version immutability enforced at DB level |
| NL → DSL draft (M02) behind a feature flag | Output always passes validator or is flagged `needs_input`; no return claims in outputs (red-team set) |

## Phase 4 — Backtester & Analytics

| Deliverables | Exit criteria |
|---|---|
| Orchestrator + workers; event-driven engine; fill, slippage and Indian charge models (versioned) | Determinism: 1,000 random re-runs reproduce result hashes |
| Options backtesting on real historical contracts (weekly + monthly expiries) | Reconciles to hand-calculated reference trades for 10 test strategies |
| Analytics (all PRD M06 metrics), comparison, CSV/PDF export, disclaimers | Metrics match independent pandas reference within 1e-6 |
| Performance optimisation (Rust hot loop via PyO3 only if needed) | NFR-PERF-06 met |

## Phase 5 — Paper Trading

| Deliverables | Exit criteria |
|---|---|
| strategy-runtime (paper shard) on live bars; paper-engine with shared fill/charge models | Network policy proves no egress to broker endpoints (automated test) |
| Virtual accounts, multiple deployments, reset, live dashboard, notifications v1 | 1,000 concurrent paper deployments in staging for a full market week without data loss |
| Live-to-sim parity report (paper vs backtest for the same period) | Median divergence within agreed tolerance (PRD §6) |

## Phase 6 — Broker Adapter (start with one Indian broker)

> **Status (2026-12-10): in progress — working build, read-only.** Launch broker: **Angel One (SmartAPI)**. Done: Universal Broker Adapter SDK with normalised error taxonomy and injectable HTTP transport; `AngelOneAdapter` covering every contract method (login by client code + PIN + TOTP, publisher-login token exchange, renew, logout, profile, funds, positions, holdings, order/trade book, LTP, scrip master, postback/WebSocket normalisation); conformance suite passing for MockBroker and Angel One against a wire-faithful fake; sealed credential storage (AES-256-GCM, key ids, KMS-ready) with `broker_accounts` table; link / re-auth / unlink API with audit; Brokers page with funds, positions, holdings and session status. Order egress is double-key locked and no API route places orders. Open exit criteria: broker partner terms / written confirmation, conformance run against a real Angel One account (UAT), static-IP egress + whitelisting, security review of token encryption, publisher-login (vendor key) flow, legal opinion on PIN/TOTP capture vs control C-API. Spec and research pack: [07 — Broker Integration](07-broker-integration.md).

| Deliverables | Exit criteria |
|---|---|
| Client chooses launch broker (shortlist: Zerodha, Upstox, Angel One, Dhan, Fyers) and partner/agreement path | Signed partner terms or written broker confirmation of integration route |
| Universal Broker Adapter SDK + conformance suite; first adapter (OAuth link, instruments, quotes, place/modify/cancel, order/trade book, positions, funds, postbacks); capability manifest | Conformance suite 100% pass against broker sandbox/UAT; token encryption verified by security review |
| Static-IP egress (NAT + Elastic IPs) and session-expiry handling | Broker whitelisting confirmed; daily re-auth flow works |
| Broker integration research pack for remaining Indian brokers + IBKR/OANDA/crypto (documentation deliverable) | Each broker documented: instruments, auth, data, order types, limits, commercial permissions |

## Phase 7 — Live Execution (OMS, Risk, Kill Switch)

| Deliverables | Exit criteria |
|---|---|
| OMS state machine, idempotency, partial fills, reconciliation, WebSocket recovery, session awareness | Property-based state-machine tests; chaos tests (broker timeouts, duplicate postbacks, disconnects) pass with 0 duplicate orders and 0 unreconciled orders |
| risk-svc pre-trade and at-risk checks; OPS throttle (≤ 10/s per exchange/segment); fail-closed | Load test confirms OPS cap; risk outage halts orders |
| Kill switch at 4 scopes; compliance-svc with algo registry + exchange rule table | Kill-switch drill: P99 ≤ 2 s for 500 open orders |
| Execution-node packaging for broker-hosted topology (T2) | Deploys and runs in an isolated "broker" VPC with outbound-only links |
| **Regulatory gate** | Legal opinion received; empanelment/registration route active; algo IDs issued for launch strategies; external pen test passed; exchange mock session participated |
| Controlled pilot: internal + ≤ 50 invited users, small limits | 4 weeks with 0 P1 incidents, 0 untagged orders, 0 risk-bypass orders |

## Phase 8 — WaveAI

> **Status (2026-12-10): working build.** Done: AI gateway with provider abstraction and failover, per-user and per-org metering with daily quotas, operator-attested no-training switch; tool registry with declared read/write access, a hard-deny list (orders, live deployment, risk limits, kill switch, broker, funds) enforced at registration and invocation, and writes (draft strategy, backtest, paper deployment) only as proposals confirmed by the same user; seven agents (strategy builder, backtest explainer, research, analytics, risk monitor, portfolio, developer support) that answer from read tools with an LLM when a key is configured, else in an honestly labelled rule-based mode; input refusals and output filter for advice and return claims, SEBI-style disclaimer; AI audit entries in the hash chain with PII redaction (also applied before anything reaches a provider); WaveAI workspace UI. Security suite (no AI path can order, deploy live or change limits), red-team set and evaluation thresholds pass in CI. Open exit criteria: DPDP review sign-off, contractual no-training terms with the production provider, client-agreed evaluation thresholds, counsel's view on backtest explanations vs research. Design, tools and evaluation: [08 — WaveAI](08-waveai.md).

| Deliverables | Exit criteria |
|---|---|
| AI gateway (provider abstraction, metering, no-training terms), tool registry with read/write permissions | Security test: no AI path can deploy live, place orders or change limits |
| Agents: strategy, backtest explainer, research, analytics, risk monitor, portfolio, developer support | Evaluation suite (accuracy, refusal of advice/return claims) ≥ agreed thresholds |
| AI audit logging with PII redaction | DPDP review sign-off |

## Phase 9 — Strategy Marketplace *(legal-gated)*

| Deliverables | Exit criteria |
|---|---|
| Creator onboarding (KYC, SEBI RA verification for black-box), listings, moderation, subscriptions, payouts | Counsel sign-off on model; no return figures anywhere in listings (automated check) |

## Phase 10 — Subscription & Billing

> **Status (2026-12-11): working build.** Done: plans as data (Free, Pro, Elite, Institutional; INR and USD), entitlement service with live usage counts, 60 s plan cache and advisory-locked checks, enforced on strategies, backtests/day, paper deployments, WaveAI requests and broker accounts (402 with upgrade hint and web upsell states); subscription lifecycle (trial once per workspace, checkout, AutoPay renewals, past-due grace, dunning to Free, cancel/resume, prorated upgrades, scheduled downgrades, account credit); GST invoices (CGST+SGST / IGST / export under LUT, SAC 997331, GSTIN validation, gapless per-FY numbering, credit notes for refunds); Razorpay adapter (orders, checkout signature, recurring debits on saved tokens, refunds) behind a provider contract with an offline mock; signature-verified idempotent webhooks; billing events in the audit chain; Alembic 0004; `/pricing` and `/app/billing`. Open exit criteria: end-to-end run in Razorpay test mode with a merchant account incl. UPI AutoPay mandate registration and pre-debit notifications, tax advisor review of invoice format and SAC, client sign-off on prices and limits (PRD Q4). Design: [09 — Billing](09-billing.md).

| Deliverables | Exit criteria |
|---|---|
| Plans/entitlements service, payment aggregator integration (UPI AutoPay, cards, netbanking), GST invoicing, dunning | End-to-end test of sign-up → pay → invoice → upgrade → cancel; tax advisor review of invoice format |

## Phase 11 — Admin (full)

> **Status (2026-12-11): working build.** Done: RBAC-protected console with MFA-verified sessions and a mandatory reason for every change, each audited with before/after; users (search, detail, suspend/reactivate, role change incl. platform admin with last-admin / only-owner protection, MFA reset); subscriptions and billing (MRR/ARR, plan mix, collections, GST, churn, invoices, provider refunds with maker-checker above a configurable threshold, billing cycle, webhook log); broker and API configuration without secrets; feature flags and platform settings with live trading and marketplace locked; system health and job counters; security summary, audit search and chain verification. Open exit criteria: maker-checker for kill-switch release, risk overrides and impersonation (with Phase 7), algo registry and marketplace moderation (Phases 7 and 9), server-side 15-minute admin idle timeout, separate admin domain with SSO and IP allow-list, admin pen test. Design: [10 — Admin](10-admin.md).

| Deliverables | Exit criteria |
|---|---|
| Users, subscriptions, brokers, API configs, algo registry, marketplace moderation, analytics, system monitoring, security and audit log search; maker-checker | Every sensitive action audited and dual-controlled; admin pen test passed |

## Phase 12 — Hardening & General Availability

| Deliverables | Exit criteria |
|---|---|
| Performance and soak tests at NFR-PERF-07 capacity; DR drill (RPO/RTO); security architecture review; third-party pen test; ISO 27001 readiness | All NFRs met in pre-prod; DR drill within targets; critical/high pen-test findings closed |
| Developer API v1 public docs (OpenAPI), webhooks | API contract tests; 90-day deprecation policy published |
| Runbooks: incident, broker outage, exchange halt, data breach (DPDP), kill switch | Tabletop exercises completed |
| GA launch readiness review | Client + counsel + security sign-off |

---

## Proposed Phase 1 scope (for approval)

**Goal:** a secure, observable, multi-tenant platform skeleton on which every later phase builds — no trading features yet.

1. Monorepo, coding standards, CI/CD with SBOM + signed images, branch protection.
2. Terraform for dev/staging in an India cloud region; Docker Compose local stack (Postgres, Timescale, Redis, Redpanda, MinIO).
3. identity-svc (sign-up/in, email verify, MFA TOTP+WebAuthn, RBAC, orgs, DPDP consent records) with Postgres RLS.
4. api-gateway (JWT, rate limits, WebSocket skeleton) and OpenAPI generation.
5. audit-svc v1 (hash-chained, WORM anchoring).
6. Next.js app shell: public landing page, auth screens, empty dashboard; design tokens (dark navy / teal) in light + dark modes; WCAG 2.2 AA baseline.
7. Observability stack and on-call alert routing.
8. Requirements trace matrix in CI; ADR log.
9. Parallel non-code track: engage counsel on Compliance §10 items; decide operating route (A/B); shortlist launch broker and market-data vendor; start ISO 27001 ISMS.

**Phase 1 exit criteria:** staging environment live; auth + MFA + RLS tests green; audit chain verified; dashboards and alerts working; client demo and written approval to start Phase 2.
