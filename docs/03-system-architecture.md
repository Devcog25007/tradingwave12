# 03 — System Architecture

| Field | Value |
|---|---|
| Status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |
| Related | [SRS](02-SRS.md) · [Data model](04-data-model.md) · [Compliance](05-compliance-matrix.md) |

---

## 1. Architectural principles

1. **Distinct services for distinct risk.** Strategy authoring, backtesting, paper trading, live execution, market data and broker connectivity are separate deployables with separate credentials, scaling and failure domains (brief §16).
2. **One strategy semantics, three engines.** Backtest, paper and live all execute the same Strategy DSL through the same **strategy runtime library** (`wave-core`) and the same indicator library. Engines differ only in their *clock*, *data source* and *fill source*.
3. **Event-sourced trading path.** Every market event, signal, order intent, risk decision and broker response is an immutable event on Kafka/Redpanda and persisted; state is derived and replayable.
4. **Fail closed.** Missing risk, eligibility, algo-tag or reconciliation answers stop order flow; they never default to "allow".
5. **Least privilege for money movement.** Only the broker-gateway can decrypt broker tokens and talk to broker order endpoints. Paper, backtest and AI services physically cannot.
6. **Compliance as configuration.** Jurisdiction rules, algo IDs, OPS caps, allowed order types and market eligibility are data, editable by compliance staff under maker-checker.
7. **Regulatory hosting flexibility.** Indian exchange rules require algo-provider strategies to run on the broker's servers (see §6). The live **execution node** is therefore designed as a self-contained, deployable unit that can run in TradingWave's cloud *or* inside a partner broker's infrastructure without code changes.

---

## 2. Context (C4 level 1)

```mermaid
flowchart LR
    U[Trader / Developer] -->|HTTPS, WSS| TW[(TradingWave Platform)]
    ADM[TradingWave Ops & Compliance] -->|HTTPS + MFA| TW
    TW -->|OAuth, REST, WS, static IP| BRK[Indian Brokers<br/>e.g. Zerodha / Upstox / Angel One / Dhan / Fyers]
    BRK -->|Orders tagged with Algo ID| EXC[NSE / BSE / MCX]
    MDV[Licensed Market Data Vendor] -->|Ticks, history| TW
    TW -->|Payments, e-mandates| PG[Payment Aggregator]
    TW -->|Prompts via AI gateway| LLM[LLM Providers]
    TW -->|Email / Push / Messaging| MSG[Notification Providers]
    EXC -.->|Algo registration, empanelment| TW
```

---

## 3. Service catalogue (C4 level 2)

| # | Service | Lang / runtime | Responsibility | Owns data | Scales on |
|---|---|---|---|---|---|
| 1 | **web-app** | Next.js 15 (React, TS, Tailwind) | Public site, user dashboard, builder UI, terminal | — | CDN + SSR pods |
| 2 | **admin-app** | Next.js | Super-admin console (separate domain, SSO + MFA, IP allow-list) | — | small |
| 3 | **api-gateway** | Envoy / Kong + FastAPI BFF | AuthN (JWT), rate limiting, routing, WebSocket fan-out, API keys | API keys, rate-limit state (Redis) | requests |
| 4 | **identity-svc** | FastAPI | Users, orgs, RBAC, MFA, sessions, consents (DPDP), eligibility profile | `users`, `orgs`, `consents` | low |
| 5 | **strategy-svc** | FastAPI + `wave-core` | Strategy CRUD, DSL validation, versioning, folders, AI-draft intake | `strategies`, `strategy_versions` | low |
| 6 | **backtest-orchestrator** | FastAPI | Job queue, quotas, result storage, progress streaming | `backtest_runs` | jobs |
| 7 | **backtest-workers** | Python (`wave-core`, NumPy/Polars) → Rust hot loop (PyO3) when justified | Deterministic event-driven simulation | results → object store | CPU (autoscale, spot) |
| 8 | **market-data-svc** | Python asyncio ingest; Rust bar-builder if needed | Feed handlers, normalisation, bar building, instrument master, data quality | `ticks`, `ohlcv_*`, `instruments` (Timescale) | instruments, ticks/s |
| 9 | **strategy-runtime** | Python asyncio (`wave-core`) | Runs deployed strategies (paper & live) on live bars/ticks; emits *signals* only | runtime state snapshots | deployments (sharded) |
| 10 | **paper-engine** | Python | Simulated OMS/fills/charges for paper deployments | `paper_*` | deployments |
| 11 | **oms (execution-svc)** | Python asyncio; Rust for OPS throttle / state machine if latency budget demands | Order state machine, idempotency, slicing, reconciliation, kill switch | `orders`, `order_events`, `fills`, `positions` | orders/s |
| 12 | **risk-svc** | Python (in-process library + service) | Pre-trade synchronous checks, at-risk streaming checks, circuit breakers | `risk_limits`, `risk_events` | orders/s |
| 13 | **broker-gateway** | Python asyncio, one adapter plugin per broker | Universal Broker Adapter, token vault access, static-IP egress, postback ingestion | `broker_connections` (encrypted tokens) | accounts |
| 14 | **waveai-svc** | Python (agent framework) + AI gateway | Agents, tool registry (read-only by default), guardrails, credit metering | `ai_sessions`, `ai_tool_calls` | requests |
| 15 | **billing-svc** | FastAPI | Plans, entitlements, subscriptions, invoices (GST), payment webhooks | `plans`, `subscriptions`, `invoices` | low |
| 16 | **notification-svc** | Python | Alert routing, templates, channels, preferences | `notifications` | events |
| 17 | **marketplace-svc** *(later)* | FastAPI | Listings, creators, RA verification, subscriptions, payouts | `listings`, `creators` | low |
| 18 | **audit-svc** | Python / Go | Append-only hash-chained audit log, WORM anchoring, export | `audit_log` | events |
| 19 | **compliance-svc** | FastAPI | Eligibility rules, algo registry (exchange algo IDs), jurisdiction config, disclosures | `eligibility_rules`, `algo_registrations` | low |

Shared libraries: `wave-core` (DSL parser, indicator library, strategy runtime, fill & charge models, decimal money types), `wave-contracts` (Protobuf/Avro event schemas, OpenAPI), `wave-adapters` (broker adapter SDK + conformance tests).

### 3.1 Container view

```mermaid
flowchart TB
    subgraph Edge
      CDN[CDN + WAF]
      GW[api-gateway]
    end
    subgraph Apps
      WEB[web-app]
      ADMIN[admin-app]
    end
    subgraph Core["Core services (stateless)"]
      ID[identity-svc]
      STR[strategy-svc]
      BTO[backtest-orchestrator]
      BIL[billing-svc]
      NTF[notification-svc]
      AI[waveai-svc]
      CMP[compliance-svc]
      AUD[audit-svc]
    end
    subgraph Compute
      BTW[backtest-workers]
    end
    subgraph TradingPath["Trading path (isolated namespace)"]
      MD[market-data-svc]
      RT[strategy-runtime]
      PAPER[paper-engine]
      OMS[oms]
      RISK[risk-svc]
      BG[broker-gateway]
    end
    subgraph Data
      PG[(PostgreSQL)]
      TS[(TimescaleDB)]
      RD[(Redis)]
      K[(Kafka / Redpanda)]
      OBJ[(Object storage<br/>results, snapshots, WORM)]
      KMS[(KMS / Secrets)]
    end
    CDN --> WEB & ADMIN
    WEB & ADMIN --> GW
    GW --> ID & STR & BTO & BIL & NTF & AI & CMP & OMS
    BTO --> BTW --> TS & OBJ
    MD --> K & TS
    K --> RT
    RT -->|paper signals| PAPER
    RT -->|live signals| OMS
    OMS <--> RISK
    OMS --> BG
    BG -->|static IP egress| BROKER[(Broker APIs)]
    BROKER -->|postbacks / WS| BG --> K
    OMS & PAPER & RISK --> K --> AUD & NTF
    BG --> KMS
    Core --> PG
    TradingPath --> PG
    GW --> RD
```

---

## 4. Key event flows

### 4.1 Topics (Kafka / Redpanda)

| Topic | Key | Producer → Consumers | Retention |
|---|---|---|---|
| `md.ticks.v1` | instrument_token | market-data → runtime, paper, risk, terminal fan-out | 3 days |
| `md.bars.1m.v1` | instrument_token | market-data → runtime, paper | 30 days |
| `strategy.signals.v1` | deployment_id | runtime → oms / paper-engine | 30 days + archive |
| `orders.commands.v1` | account_id | oms → broker-gateway | 7 days |
| `orders.events.v1` | account_id | broker-gateway, oms → oms, risk, audit, notification, UI | 30 days + archive (5y in DB/WORM) |
| `risk.events.v1` | account_id | risk → oms, notification, audit | 30 days |
| `control.killswitch.v1` | scope | admin/user → runtime, oms, broker-gateway | compacted |
| `audit.events.v1` | entity_id | all → audit-svc | 7 days (persisted 5y) |
| `billing.events.v1` | org_id | billing → identity, entitlements | 30 days |

Partitioning by `account_id` on order topics guarantees per-account ordering. Exactly-once semantics for OMS state is achieved with the **transactional outbox** pattern (Postgres → Debezium/outbox relay → Kafka) plus idempotent consumers.

### 4.2 Live signal → order → fill

```mermaid
sequenceDiagram
    autonumber
    participant MD as market-data-svc
    participant RT as strategy-runtime
    participant OMS as oms
    participant RISK as risk-svc
    participant CMP as compliance-svc (cached)
    participant BG as broker-gateway
    participant BR as Broker API
    participant AUD as audit-svc

    MD->>RT: bar close (md.bars.1m)
    RT->>RT: evaluate DSL (pure, deterministic)
    RT->>OMS: Signal{deployment, leg, side, qty, limit, signal_id}
    OMS->>OMS: idempotency key = H(deployment, signal_id, leg, attempt)
    OMS->>CMP: eligibility + algo_id for (account, exchange, strategy_version)
    alt missing algo_id / ineligible
        OMS-->>AUD: RISK_REJECTED (C-ALGOID / C-ELIG)
    else ok
        OMS->>RISK: pre-trade check (sync, <5 ms budget)
        alt fail or timeout
            RISK-->>OMS: REJECT (fail closed)
            OMS-->>AUD: RISK_REJECTED
        else pass
            OMS->>OMS: OPS token bucket (≤ min(broker, 10/s per exch-seg, plan))
            OMS->>BG: PlaceOrder{tag=algo_id, client_order_id}
            BG->>BR: HTTPS from static egress IP
            BR-->>BG: ack(order_id) / reject
            BG-->>OMS: orders.events (ACKED/REJECTED)
            BR-->>BG: postback / WS update (partial fill, fill)
            BG-->>OMS: orders.events (PARTIALLY_FILLED / FILLED)
            OMS-->>RT: fill event (position update)
        end
    end
    OMS-->>AUD: every transition (hash-chained)
```

### 4.3 Reconciliation loop

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> RISK_REJECTED
    NEW --> RISK_PASSED
    RISK_PASSED --> SENT
    SENT --> SEND_FAILED
    SENT --> ACKED
    SENT --> UNKNOWN: timeout / no ack
    ACKED --> PARTIALLY_FILLED
    PARTIALLY_FILLED --> PARTIALLY_FILLED
    PARTIALLY_FILLED --> FILLED
    ACKED --> FILLED
    ACKED --> CANCELLED
    PARTIALLY_FILLED --> CANCELLED
    ACKED --> REJECTED
    ACKED --> EXPIRED
    UNKNOWN --> ACKED: reconciled from broker order book
    UNKNOWN --> REJECTED: reconciled
    UNKNOWN --> FILLED: reconciled
    FILLED --> [*]
    CANCELLED --> [*]
    REJECTED --> [*]
    EXPIRED --> [*]
    RISK_REJECTED --> [*]
    SEND_FAILED --> [*]
```

Reconciler triggers: every broker event; 5 s timer for non-terminal orders; reconnect; EOD. While any order of a deployment is `UNKNOWN`, that deployment cannot send new entry orders (exits allowed only after manual or automatic reconciliation confirms position).

### 4.4 Kill switch

```mermaid
sequenceDiagram
    participant User as User / Admin
    participant GW as api-gateway
    participant OMS as oms
    participant RT as strategy-runtime
    participant BG as broker-gateway
    User->>GW: POST /killswitch {scope, square_off?} + MFA
    GW->>OMS: command (also published to control.killswitch.v1, compacted)
    OMS->>RT: halt deployments in scope (stop emitting signals)
    OMS->>OMS: block new orders in scope (in-memory flag + Redis + DB)
    OMS->>BG: cancel all open orders in scope (parallel, OPS-throttled)
    opt square_off confirmed
        OMS->>BG: exit orders for open positions (marketable limit)
    end
    OMS-->>User: progress stream until all orders terminal
```

Exchange-level kill switch for an algo ID remains available to exchanges/brokers independently (SEBI framework); TradingWave surfaces broker-reported algo halts as `critical` alerts.

### 4.5 Backtest

```mermaid
flowchart LR
    A[User submits run] --> B[backtest-orchestrator<br/>quota + entitlement]
    B --> C[Resolve data snapshot ID<br/>point-in-time instrument master]
    C --> D[Queue job]
    D --> E[worker: wave-core sim<br/>SimClock + HistoricalFeed + SimFills]
    E --> F[Trade ledger + equity series]
    F --> G[Metrics computed from ledger]
    G --> H[(Object store + backtest_runs row<br/>result_hash)]
    H --> I[WS progress / done event]
```

### 4.6 Engine parity

```mermaid
flowchart TB
    DSL[Strategy DSL version<br/>content-hashed] --> CORE[wave-core runtime]
    subgraph Backtest
      C1[SimClock] --- D1[Historical snapshot] --- F1[SimFill + charges]
    end
    subgraph Paper
      C2[MarketClock] --- D2[Live stream] --- F2[SimFill + charges]
    end
    subgraph Live
      C3[MarketClock] --- D3[Live stream] --- F3[OMS → broker fills]
    end
    CORE --> Backtest & Paper & Live
```

---

## 5. Data stores

| Store | Use | Notes |
|---|---|---|
| PostgreSQL 16 (primary + sync standby, multi-AZ) | OLTP: users, strategies, deployments, orders, billing, audit index | RLS per `org_id`; logical schemas per service; PgBouncer |
| TimescaleDB (separate cluster) | Ticks, bars, instrument master history, equity curves, risk metrics time series | Hypertables + compression + continuous aggregates (see [Data model](04-data-model.md)) |
| Redis 7 (cluster) | Sessions, rate limits, OPS buckets, latest quotes, kill-switch flags, entitlement cache | Not a source of truth for orders |
| Kafka / Redpanda (3+ brokers, RF=3) | Event backbone | Schema registry (Protobuf); outbox relay |
| Object storage (S3-compatible) | Backtest results, data snapshots (Parquet), WORM audit anchors, exports | Object Lock (compliance mode) for audit |
| KMS + secrets manager | Data-encryption keys, broker token wrapping, service secrets | Per-tenant DEKs |

---

## 6. Deployment topology

### 6.1 Regulatory driver

Under the NSE/BSE detailed operational modalities for the SEBI retail-algo framework, algo strategies offered by empanelled **algo providers** must run on the broker's servers, with order messages originating from the broker's server; static IP whitelisting applies to API order flow (see [Compliance §3](05-compliance-matrix.md)). Hence two supported topologies:

| Topology | When | Where the trading path runs |
|---|---|---|
| **T1 — TradingWave cloud** | Backtest, paper trading, analytics, UI, AI (all segments); live trading only where counsel + broker confirm the hosting model is acceptable (e.g. user-owned, broker-approved arrangements, or non-Indian jurisdictions) | TradingWave VPC in Mumbai region |
| **T2 — Broker-hosted execution node** | Live algo trading for Indian retail through an empanelled-algo-provider arrangement | A packaged **execution node** (strategy-runtime + oms + risk + broker-gateway + local Postgres/Redis) deployed into the partner broker's infrastructure/cloud tenancy; control plane (UI, strategy authoring, approvals, monitoring) stays in TradingWave cloud |

```mermaid
flowchart LR
    subgraph TWCloud["TradingWave cloud — India region (control plane)"]
      UI[web/admin apps]
      CP[identity · strategy · backtest · paper · billing · AI · compliance · audit]
      MDc[market-data-svc]
    end
    subgraph BrokerInfra["Partner broker infrastructure (T2)"]
      EN[Execution node<br/>runtime · oms · risk · broker-gateway]
      ENDB[(local Postgres / Redis)]
      BOMS[Broker OMS / RMS]
    end
    CP -- "signed deployment bundle<br/>(strategy version hash, limits, algo ID)" --> EN
    EN -- "order/audit events (mTLS, outbound only)" --> CP
    EN --> BOMS --> EXCH[(Exchange)]
    MDc -. "market data (if licensed) or broker feed" .-> EN
```

Execution-node design constraints (T2):
- Ships as signed OCI images + Helm chart; no inbound connections required from TradingWave; config via signed bundles.
- Client personal data minimised on the node; the broker remains the data controller for its client data where agreed (broker confidentiality requirement).
- Same code and tests as T1; selected by configuration only.

### 6.2 T1 cloud layout

```mermaid
flowchart TB
    subgraph Region["Primary region: India (Mumbai)"]
      subgraph AZa[AZ-a]
        K8a[EKS/GKE node pools]
        PGa[(PG primary)]
        TSa[(Timescale primary)]
      end
      subgraph AZb[AZ-b]
        K8b[node pools]
        PGb[(PG sync standby)]
        TSb[(Timescale replica)]
      end
      subgraph AZc[AZ-c]
        K8c[node pools]
        KAF[(Kafka brokers spread a/b/c)]
      end
      NAT[NAT gateways with<br/>static Elastic IPs<br/>registered with brokers]
    end
    DR["DR region: India (Hyderabad) — warm standby<br/>(details in later DR plan)"]
    Region -. async replication .-> DR
    K8a & K8b --> NAT --> BROKERS[(Broker APIs)]
```

Kubernetes namespaces and isolation:

| Namespace | Services | Egress allowed |
|---|---|---|
| `edge` | api-gateway | internal |
| `core` | identity, strategy, billing, notification, compliance, audit, marketplace | payment, email, push providers |
| `compute` | backtest workers (spot/preemptible pools) | object store only |
| `ai` | waveai-svc, AI gateway | LLM providers only |
| `trading-paper` | paper-engine, runtime (paper shard) | **none external** |
| `trading-live` | runtime (live shard), oms, risk, broker-gateway | broker APIs via static-IP NAT only |
| `data` | market-data-svc | data vendors only |

Live-path pods run on dedicated, non-preemptible nodes with CPU pinning; deploy freeze during market hours (NFR-AVL-04).

---

## 7. Cross-cutting concerns

| Concern | Approach |
|---|---|
| AuthN | OIDC (identity-svc as IdP or managed Auth provider), short-lived JWT (5 min) + refresh rotation; service-to-service mTLS (SPIFFE IDs) |
| AuthZ | RBAC + attribute checks (org, account ownership, entitlement, eligibility) at gateway and in services |
| Secrets | KMS envelope encryption; broker tokens decryptable only by broker-gateway's IAM role |
| Observability | OpenTelemetry → Prometheus/Grafana (metrics), Tempo/Jaeger (traces), Loki (logs), Sentry (errors) |
| Time | Chrony/PTP on nodes; trading calendar service; all storage UTC |
| Config & flags | GitOps (Argo CD); feature flags with audit (live trading flags default off) |
| CI/CD | GitHub Actions → build, test, SBOM, sign (cosign) → staging → prod with manual approval; trading-path changes need two approvers |
| Schema evolution | Protobuf with backward-compatibility checks in CI; DB migrations per service (Alembic) |

## 8. Technology decisions (ADR summary)

| ADR | Decision | Rationale | Revisit when |
|---|---|---|---|
| ADR-001 | Python asyncio for OMS/runtime; Rust via PyO3 only for proven hot spots (backtest inner loop, bar builder, OPS throttle) | Team velocity, shared code with research; retail latency budget (≤ 50 ms internal) achievable in Python | P99 budget breached in load tests |
| ADR-002 | Redpanda (Kafka API) | Lower ops overhead, Kafka-compatible clients | Managed Kafka cheaper at scale |
| ADR-003 | TimescaleDB for time series | SQL + Postgres ecosystem, compression, continuous aggregates | Tick volume > ~5 TB hot → evaluate ClickHouse for analytics tier |
| ADR-004 | Strategy DSL (JSON) as the single strategy contract | Visual, AI and code paths converge; enables validation, hashing, registration with exchange | — |
| ADR-005 | Execution node packaged for broker hosting (T2) | Exchange hosting requirement for algo providers | Regulatory change |
| ADR-006 | Decimal / integer-tick money types | Determinism and audit | — |

## 9. Planned detailed designs (later phases)

Broker integration architecture, market data architecture, execution engine design, risk management specification, security architecture, API documentation, backup & DR plan — listed in the [README](../README.md) as planned deliverables.
