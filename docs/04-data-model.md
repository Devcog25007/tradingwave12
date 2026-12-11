# 04 — Data Model

| Field | Value |
|---|---|
| Status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |
| Engines | PostgreSQL 16 (OLTP) · TimescaleDB 2.x (time series) · object storage (Parquet snapshots, results, WORM audit anchors) |

Conventions
- Primary keys: `UUIDv7` (time-ordered) unless noted; Timescale hypertables use composite keys on `(instrument_id, ts)`.
- Every tenant-scoped table has `org_id` and a PostgreSQL **Row-Level Security** policy `org_id = current_setting('app.org_id')::uuid`.
- Money/price: `NUMERIC(20,6)` (or `BIGINT` paise/ticks inside hot paths); quantities `BIGINT`. No `float` in money columns.
- Timestamps: `TIMESTAMPTZ` stored in UTC; exchange timestamps preserved separately where relevant.
- Soft delete via `archived_at`; trading and audit rows are **never** deleted (retention ≥ 5 years).
- Each service owns its schema (`identity.*`, `strategy.*`, `trading.*`, `paper.*`, `md.*`, `billing.*`, `ai.*`, `compliance.*`, `audit.*`); cross-service reads go through APIs/events, not joins.

---

## 1. Entity-relationship diagram (OLTP core)

```mermaid
erDiagram
    ORGS ||--o{ ORG_MEMBERS : has
    USERS ||--o{ ORG_MEMBERS : joins
    USERS ||--o{ MFA_FACTORS : secures
    USERS ||--o{ CONSENTS : grants
    USERS ||--|| ELIGIBILITY_PROFILES : has
    ORGS ||--o{ BROKER_CONNECTIONS : links
    BROKERS ||--o{ BROKER_CONNECTIONS : provides
    BROKER_CONNECTIONS ||--o{ TRADING_ACCOUNTS : exposes
    ORGS ||--o{ STRATEGIES : owns
    STRATEGIES ||--o{ STRATEGY_VERSIONS : versions
    STRATEGY_VERSIONS ||--o{ BACKTEST_RUNS : tested_by
    STRATEGY_VERSIONS ||--o{ DEPLOYMENTS : deployed_as
    STRATEGY_VERSIONS ||--o{ ALGO_REGISTRATIONS : registered_as
    TRADING_ACCOUNTS ||--o{ DEPLOYMENTS : runs
    PAPER_ACCOUNTS ||--o{ DEPLOYMENTS : runs
    DEPLOYMENTS ||--o{ SIGNALS : emits
    SIGNALS ||--o{ ORDERS : creates
    ORDERS ||--o{ ORDER_EVENTS : transitions
    ORDERS ||--o{ FILLS : fills
    TRADING_ACCOUNTS ||--o{ POSITIONS : holds
    INSTRUMENTS ||--o{ ORDERS : traded
    INSTRUMENTS ||--o{ POSITIONS : held
    DEPLOYMENTS ||--o{ RISK_LIMITS : constrained_by
    TRADING_ACCOUNTS ||--o{ RISK_LIMITS : constrained_by
    ORDERS ||--o{ RISK_DECISIONS : checked_by
    PAPER_ACCOUNTS ||--o{ PAPER_ORDERS : places
    PAPER_ORDERS ||--o{ PAPER_FILLS : fills
    ORGS ||--o{ SUBSCRIPTIONS : pays
    PLANS ||--o{ SUBSCRIPTIONS : priced_by
    SUBSCRIPTIONS ||--o{ INVOICES : bills
    ORGS ||--o{ API_KEYS : issues
    ORGS ||--o{ AI_SESSIONS : chats
    AI_SESSIONS ||--o{ AI_TOOL_CALLS : invokes
    USERS ||--o{ NOTIFICATIONS : receives
    ORGS ||--o{ AUDIT_LOG : records

    ORGS {
        uuid id PK
        text name
        text type "individual|team|enterprise"
        text country_code
        timestamptz created_at
    }
    USERS {
        uuid id PK
        citext email UK
        text password_hash "argon2id"
        text full_name
        text country_of_residence
        text tax_residency
        bool mfa_enrolled
        timestamptz created_at
    }
    ORG_MEMBERS {
        uuid org_id FK
        uuid user_id FK
        text role "owner|trader|viewer|developer"
    }
    MFA_FACTORS {
        uuid id PK
        uuid user_id FK
        text kind "totp|webauthn"
        bytea secret_encrypted
    }
    CONSENTS {
        uuid id PK
        uuid user_id FK
        text purpose
        text notice_version
        timestamptz given_at
        timestamptz withdrawn_at
    }
    ELIGIBILITY_PROFILES {
        uuid user_id PK
        text residency_status "resident|nri|foreign"
        text pan_hash
        jsonb segment_permissions
        text risk_profile
        timestamptz verified_at
    }
    BROKERS {
        text code PK "zerodha|upstox|angelone|dhan|fyers"
        text name
        jsonb capability_manifest
        text adapter_version
        bool live_enabled
    }
    BROKER_CONNECTIONS {
        uuid id PK
        uuid org_id FK
        uuid user_id FK
        text broker_code FK
        text broker_client_id
        bytea access_token_ct "KMS envelope"
        bytea dek_wrapped
        timestamptz token_expires_at
        text status
    }
    TRADING_ACCOUNTS {
        uuid id PK
        uuid connection_id FK
        text segment "NSE_EQ|NSE_FO|BSE_EQ|MCX_FO|CDS"
        text static_ip_ref
        text status
    }
    PAPER_ACCOUNTS {
        uuid id PK
        uuid org_id FK
        numeric virtual_capital
        timestamptz reset_at
    }
    STRATEGIES {
        uuid id PK
        uuid org_id FK
        text name
        text folder
        text_array tags
        timestamptz archived_at
    }
    STRATEGY_VERSIONS {
        uuid id PK
        uuid strategy_id FK
        int version_no
        text dsl_schema_version
        jsonb dsl
        char64 content_hash UK
        text indicator_lib_version
        text origin "visual|ai|code|marketplace"
        text logic_visibility "white_box|black_box"
        timestamptz created_at
    }
    ALGO_REGISTRATIONS {
        uuid id PK
        uuid strategy_version_id FK
        text exchange "NSE|BSE|MCX"
        text broker_code FK
        text algo_id "exchange-assigned"
        text category "generic_unregistered|registered"
        text status "applied|approved|revoked"
        timestamptz approved_at
    }
    BACKTEST_RUNS {
        uuid id PK
        uuid strategy_version_id FK
        text data_snapshot_id
        text engine_version
        char64 config_hash
        bigint seed
        char64 result_hash
        text status
        jsonb metrics
        text result_uri
    }
    DEPLOYMENTS {
        uuid id PK
        uuid strategy_version_id FK
        text mode "paper|live"
        uuid trading_account_id FK
        uuid paper_account_id FK
        numeric multiplier
        text status "pending|running|paused|stopped|killed"
        text topology "T1|T2"
        timestamptz confirmed_at
        uuid confirmed_by
    }
    SIGNALS {
        uuid id PK
        uuid deployment_id FK
        timestamptz ts
        text side
        bigint qty
        numeric limit_price
        jsonb context "bar ts, inputs hash"
    }
    ORDERS {
        uuid id PK
        uuid org_id FK
        uuid trading_account_id FK
        uuid deployment_id FK
        uuid signal_id FK
        bigint instrument_id FK
        text client_order_id UK "idempotency key"
        text broker_order_id
        text exchange_order_id
        text algo_id
        text side
        text order_type
        text product
        bigint qty
        bigint filled_qty
        numeric limit_price
        numeric avg_price
        text state
        text egress_ip
        timestamptz created_at
    }
    ORDER_EVENTS {
        bigint seq PK
        uuid order_id FK
        text from_state
        text to_state
        jsonb payload
        timestamptz ts
    }
    FILLS {
        uuid id PK
        uuid order_id FK
        text exchange_trade_id
        bigint qty
        numeric price
        jsonb charges
        timestamptz ts
    }
    POSITIONS {
        uuid trading_account_id FK
        bigint instrument_id FK
        text product
        bigint net_qty
        numeric avg_price
        numeric realised_pnl
    }
    INSTRUMENTS {
        bigint id PK
        text exchange
        text segment
        text symbol
        text exchange_token
        int lot_size
        numeric tick_size
        int freeze_qty
        date expiry
        numeric strike
        text option_type
        date valid_from
        date valid_to
    }
    RISK_LIMITS {
        uuid id PK
        text scope "deployment|account|user|platform"
        uuid scope_id
        jsonb limits
        int version
        timestamptz effective_from
    }
    RISK_DECISIONS {
        uuid id PK
        uuid order_id FK
        text check_name
        text result "pass|fail|error"
        jsonb detail
        timestamptz ts
    }
    PAPER_ORDERS {
        uuid id PK
        uuid paper_account_id FK
        uuid deployment_id FK
        text state
        bigint qty
        numeric price
    }
    PAPER_FILLS {
        uuid id PK
        uuid paper_order_id FK
        bigint qty
        numeric price
        jsonb charges
    }
    PLANS {
        text code PK
        jsonb entitlements
        numeric price_inr
        text interval
    }
    SUBSCRIPTIONS {
        uuid id PK
        uuid org_id FK
        text plan_code FK
        text status
        text gateway_ref
        timestamptz current_period_end
    }
    INVOICES {
        uuid id PK
        uuid subscription_id FK
        text invoice_no UK
        text gstin
        text place_of_supply
        numeric taxable_value
        numeric gst_amount
    }
    API_KEYS {
        uuid id PK
        uuid org_id FK
        text key_hash
        text_array scopes
        inet_array ip_allowlist
        timestamptz expires_at
    }
    AI_SESSIONS {
        uuid id PK
        uuid org_id FK
        uuid user_id FK
        text model_id
        int credits_used
    }
    AI_TOOL_CALLS {
        uuid id PK
        uuid session_id FK
        text tool
        text access "read|write"
        bool user_confirmed
        jsonb redacted_io
    }
    NOTIFICATIONS {
        uuid id PK
        uuid user_id FK
        text class "critical|trade|system|billing|marketing"
        text channel
        text status
    }
    AUDIT_LOG {
        bigint seq PK
        uuid org_id
        text actor
        text action
        text entity
        jsonb before_after
        char64 prev_hash
        char64 row_hash
        timestamptz ts
    }
```

---

## 2. Key tables — notes

| Table | Why it matters | Critical constraints / indexes |
|---|---|---|
| `strategy_versions` | Immutable contract shared by all engines; hash used for exchange registration and audit | `UNIQUE(content_hash)`; trigger blocks UPDATE once referenced by a live deployment |
| `algo_registrations` | Maps (strategy version, exchange, broker) → exchange algo ID; OMS refuses orders without an approved row (or the generic ID category where permitted) | `UNIQUE(strategy_version_id, exchange, broker_code)`; status maker-checker |
| `orders` | Live order of record | `UNIQUE(client_order_id)`; partial index on non-terminal `state`; RLS |
| `order_events` | Append-only state transitions (event-sourced) | INSERT-only grant; `seq` bigserial; FK to orders |
| `risk_decisions` | Evidence that every order was checked | One row per check per order; retained 5 years |
| `broker_connections` | Encrypted broker tokens | Column-level encryption; only `broker_gateway` DB role can SELECT `access_token_ct` |
| `audit_log` | Tamper-evident trail | INSERT-only; `row_hash = SHA256(prev_hash || canonical(row))`; daily root anchored to WORM object store |
| `instruments` | Point-in-time instrument master | `UNIQUE(exchange, exchange_token, valid_from)`; `EXCLUDE` constraint prevents overlapping validity |
| `paper_*` | Physically separate from live | Separate schema `paper`, separate DB role; no FK to live tables |

---

## 3. Time-series model (TimescaleDB)

| Hypertable | Chunk interval | Partitioning | Compression | Retention (hot) | Notes |
|---|---|---|---|---|---|
| `md.ticks` (`instrument_id, ts, exch_ts, ltp, ltq, bid, ask, bid_qty, ask_qty, oi, volume, seq`) | 1 day | time + space (`instrument_id`, 16 partitions) | after 2 days, `segmentby instrument_id, orderby ts` | 90 days hot; older to Parquet in object storage | Tick replay for incidents and tick backtests (V2) |
| `md.ohlcv_1m` (`instrument_id, ts, o, h, l, c, v, oi, quality_flags`) | 7 days | `instrument_id` | after 7 days | 10 years | Base bar; built deterministically from ticks or vendor |
| `md.ohlcv_5m/15m/1h` | continuous aggregates over `ohlcv_1m` | — | inherit | 10 years | Real-time aggregates enabled |
| `md.ohlcv_1d` | 1 year | — | after 1 year | 20+ years | Corporate-action-adjusted view + raw |
| `md.corporate_actions` | regular table | — | — | permanent | Split/bonus/dividend factors, effective dated |
| `trading.equity_snapshots` (`deployment_id, ts, equity, mtm, margin_used`) | 7 days | `deployment_id` | after 7 days | 5 years | Live/paper equity curves |
| `trading.risk_metrics` (`scope_id, ts, metric, value`) | 1 day | — | after 3 days | 1 year | At-risk monitoring history |
| `obs.latency_samples` | 1 day | — | after 1 day | 30 days | Signal→send latency SLI evidence |

Example DDL (abridged):

```sql
CREATE TABLE md.ohlcv_1m (
  instrument_id BIGINT      NOT NULL,
  ts            TIMESTAMPTZ NOT NULL,   -- bar open, UTC
  o NUMERIC(18,4) NOT NULL, h NUMERIC(18,4) NOT NULL,
  l NUMERIC(18,4) NOT NULL, c NUMERIC(18,4) NOT NULL,
  v BIGINT NOT NULL, oi BIGINT,
  quality_flags SMALLINT NOT NULL DEFAULT 0,
  PRIMARY KEY (instrument_id, ts)
);
SELECT create_hypertable('md.ohlcv_1m', 'ts', 'instrument_id', 16,
                         chunk_time_interval => INTERVAL '7 days');
ALTER TABLE md.ohlcv_1m SET (timescaledb.compress,
  timescaledb.compress_segmentby = 'instrument_id',
  timescaledb.compress_orderby   = 'ts');
SELECT add_compression_policy('md.ohlcv_1m', INTERVAL '7 days');

CREATE MATERIALIZED VIEW md.ohlcv_15m WITH (timescaledb.continuous) AS
SELECT instrument_id, time_bucket('15 minutes', ts) AS ts,
       first(o, ts) o, max(h) h, min(l) l, last(c, ts) c, sum(v) v, last(oi, ts) oi
FROM md.ohlcv_1m GROUP BY 1, 2;
```

> IST session alignment: `time_bucket` with an `origin`/offset aligned to 09:15 IST (03:45 UTC) for NSE/BSE equity and to MCX session start, so 15m/1h bars match broker/exchange charts.

### 3.1 Data snapshots for deterministic backtests

A **data snapshot** is a content-addressed manifest (`snapshot_id = SHA256(manifest)`) listing Parquet files (instrument, range, vendor version, corporate-action version, instrument-master version). Backtests read only from snapshots, never from mutable hot tables, which makes FR-BT-007 / NFR-DET-01 achievable even when vendors correct historical data.

---

## 4. Data classification and retention

| Class | Examples | Storage protection | Retention |
|---|---|---|---|
| **Restricted** | Broker tokens, MFA secrets, API key material | KMS envelope encryption, column-level, single service role | Until revoked; tokens expire daily |
| **Confidential – personal** | Name, email, phone, PAN hash, IP addresses, KYC flags | Encrypted at rest, RLS, access logged | Per purpose (DPDP); erase on withdrawal unless retention legally required |
| **Confidential – trading** | Orders, fills, positions, risk decisions, algo IDs | Encrypted at rest, RLS, INSERT-only for events | ≥ 5 years (exchange audit-trail standard) |
| **Confidential – IP** | Strategy DSL, code strategies | Encrypted at rest; black-box logic hidden from subscribers | Life of account + 5 years if traded live |
| **Licensed** | Market data | Per vendor licence (display/non-display) | Per licence |
| **Internal** | Metrics, logs | PII-scrubbed | 30 days – 1 year |

## 5. Open items

- Choose historical data vendor(s) and confirm licence permits backtesting by end users and storage for 10+ years.
- Confirm whether PAN must be stored at all (vs broker-verified flag) — DPDP minimisation, counsel input.
- Decide Timescale self-managed vs Timescale Cloud (region availability in India).
