# 07 — Broker Integration: Angel One SmartAPI + Research Pack

| Field | Value |
|---|---|
| Status | Phase 6 — **in progress, working build (read-only)** |
| Version | 0.6.0 (2026-12-10) |
| Research cut-off | 10 December 2026 |
| Launch broker | Angel One (SmartAPI) |
| Code | `libs/wave-core/src/wave_core/brokers/` (adapter SDK), `services/api/tw_api/modules/brokers/` (linking API), `apps/web/app/app/brokers/page.tsx` |

> ⚠️ **Live order egress is OFF.** Users can link an Angel One account to *read* profile, funds, positions, holdings, order book, trade book and quotes. Placing, modifying or cancelling orders is blocked at three layers: (1) no API route calls an order method and `/live/*` returns 403; (2) the adapter refuses egress unless it was built with `LIVE_TRADING_ENABLED=true` (refused in production by config check until Phase 7) **and** the call passes `confirm_live=True`; (3) the regulatory gate in [Compliance §10](05-compliance-matrix.md) must be cleared before Phase 7.

Verification legend: ✅ read in the primary source (link given) · 🟡 secondary source or partially confirmed · ❓ from prior knowledge, **not verified** during this research — confirm with the broker before relying on it.

---

## 1. What was built

```mermaid
flowchart LR
    UI[Brokers page<br/>link · status · funds · positions] -->|/api/v1/brokers/accounts/*| API[broker routes<br/>owner-only, audited]
    API --> VAULT[(broker_accounts<br/>sealed secrets + session)]
    API --> AD[AngelOneAdapter<br/>wave-core]
    AD -->|HttpTransport| SA[SmartAPI<br/>apiconnect.angelone.in]
    AD -. tests .-> FAKE[FakeSmartAPI<br/>+ MockBroker matching]
    AD -->|place/modify/cancel| GATE{{LIVE_TRADING_ENABLED<br/>AND confirm_live}}
    GATE -->|default| X[LiveTradingDisabled]
```

| Piece | Where | Status |
|---|---|---|
| `BrokerAdapter` contract + normalised errors (`AuthenticationError`, `SessionExpired`, `RateLimited`, `BrokerUnavailable`, `InstrumentNotFound`, `OrderNotFound`, `OrderRejected`, `DuplicateOrder`, `LiveTradingDisabled`) | `brokers/base.py` | ✅ working |
| Injectable `HttpTransport` (stdlib `UrllibTransport`, TLS ≥ 1.2, HTTPS only) | `brokers/transport.py` | ✅ working |
| `AngelOneAdapter` — every contract method + `login`, `renew_session`, `logout`, `profile`, `holdings`, publisher-login `login_url`/`exchange_token` | `brokers/angelone.py` | ✅ implemented, tested against a wire-faithful fake; **not yet run against a real Angel One account** |
| Scrip-master loader (`InstrumentMaster`, daily refresh, symbol ↔ token) | `brokers/angelone.py` | ✅ working (downloads the full dump on first quote) |
| Client-side throttle per documented rate limits | `brokers/angelone.py` | ✅ working |
| Conformance suite (Mock + AngelOne) | `tests/test_broker_conformance.py` | ✅ 26 cases (25 pass, 1 skipped: Mock has no live gate) |
| Sealed credential storage (`core/vault.py`, AES-256-GCM, key ids, AAD per row, KMS-ready) | API | ✅ working (env keys); KMS provider is an interface, cloud SDK wiring is Phase 12 |
| `broker_accounts` table, Alembic `0002` | API | ✅ |
| Link / status / re-auth / unlink / read-only portfolio endpoints, audit events | API | ✅ |
| Brokers page: link form, status + session expiry, funds, positions, holdings, locked order placement | web | ✅ |
| Publisher-login (redirect) flow in the API/UI | adapter only | ⏳ adapter methods exist; needs a TradingWave **vendor** API key + redirect URL registration with Angel One |
| Postback webhook ingestion / order-update WebSocket client | adapter normaliser only | ⏳ Phase 7 (OMS) |
| Market-data WebSocket (`smart-stream`) | — | ⏳ Phase 7 / market-data service |
| Order placement through the API | — | 🔒 deliberately absent until the regulatory gate |

## 2. Angel One SmartAPI — integration spec

Primary sources: SmartAPI docs <https://smartapi.angelbroking.com/docs> (single-page docs covering Introduction, User, Orders, Portfolio, Postback, WebSocket, Instruments, Rate Limit) ✅ and the official client <https://github.com/angel-one/smartapi-python> (`SmartApi/smartConnect.py`) ✅.

### 2.1 Base URLs

| Purpose | URL | Source |
|---|---|---|
| REST root | `https://apiconnect.angelone.in` | ✅ docs "Root API endpoint"; ✅ `smartConnect.py` `_rootUrl` |
| Publisher login | `https://smartapi.angelone.in/publisher-login?api_key=…&redirect_url=…&state=…` | ✅ docs "Login Flow" |
| Instrument master | `https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json` (docs also list the `angelbroking.com` host) | ✅ docs "Instruments"; ✅ fetched (HTTP 206 on a byte range, JSON array) |
| Order-status WebSocket | `wss://tns.angelone.in/smart-order-update` (Bearer JWT; max 3 connections per client code; ping every 10 s) | ✅ docs "Websocket Order Status" |
| Market-data WebSocket 2.0 | `wss://smartapisocket.angelone.in/smart-stream` | ✅ docs "WebSocket Streaming 2.0" |

### 2.2 Headers (every request)

| Header | Value | Adapter |
|---|---|---|
| `Content-Type`, `Accept` | `application/json` | constant |
| `X-UserType` | `USER` ("Must be USER") | constant |
| `X-SourceID` | `WEB` ("Must be WEB") | constant |
| `X-ClientLocalIP`, `X-ClientPublicIP`, `X-MACAddress` | client network identity | `BROKER_CLIENT_LOCAL_IP`, `BROKER_CLIENT_PUBLIC_IP` (must be the registered static egress IP), `BROKER_MAC_ADDRESS` |
| `X-PrivateKey` | SmartAPI app API key | per linked account (sealed) |
| `Authorization` | `Bearer <jwtToken>` — all calls except `loginByPassword` | session (sealed) |

Source: ✅ docs "Header Parameters"; ✅ `smartConnect.py` `requestHeaders()`.

### 2.3 Authentication and session

| Flow | Request | Response | Notes |
|---|---|---|---|
| Direct login | `POST /rest/auth/angelbroking/user/v1/loginByPassword` `{clientcode, password: <PIN>, totp}` | `data.jwtToken`, `data.refreshToken`, `data.feedToken` | ✅ docs: "you need a client code, valid pin and TOTP" |
| Publisher login | Redirect user to publisher-login URL; Angel One redirects back to the app's registered URL with `auth_token` & `feed_token` query params | — | ✅ docs "Login Flow". Adapter: `login_url(state)`, `exchange_token(auth_token, feed_token=, refresh_token=)` verifies with getProfile |
| Renew | `POST /rest/auth/angelbroking/jwt/v1/generateTokens` `{refreshToken}` + Bearer JWT | new `jwtToken`, `refreshToken`, `feedToken` | ✅ docs + client |
| Profile | `GET /rest/secure/angelbroking/user/v1/getProfile` | `clientcode`, `name`, `email`, `mobileno`, `exchanges`, `products`, `brokerid` | ✅ — adapter drops email/mobile (DPDP minimisation) |
| Logout | `POST /rest/secure/angelbroking/user/v1/logout` `{clientcode}` | — | ✅ docs recommend logging out daily |
| Validity | "The session established via SmartAPI remains active till 12 midnight, unless the user chooses to log out." | | ✅ docs. Adapter sets `expires_at` = next 00:00 IST and refuses calls after it **without** a network round-trip |

**Re-auth policy (API `POST /brokers/accounts/{id}/reauth`):** (1) session still valid → `generateTokens`; (2) user supplies PIN + current TOTP → full login; (3) user opted in to `remember_login` → login with the sealed PIN and a TOTP derived from the sealed secret (RFC 6238, `brokers/totp.py`, verified against the RFC test vectors). Otherwise 422 asks for PIN + TOTP. Every attempt is audited (`broker.reauth` / `broker.reauth_failed`, method only).

> **Compliance flag (needs legal review before production).** Control **C-API** in the compliance matrix says *"Broker linking via official OAuth only; no password/TOTP capture"* (SEBI circular para 5.I(d): "OAuth based authentication only"). SmartAPI's documented retail login is client code + PIN + TOTP, and this build accepts those (PIN + TOTP secret stored only on explicit opt-in). That is defensible for a *tech-savvy client using their own API key* but conflicts with C-API for an algo-provider model. **Recommendation:** production default = publisher-login redirect with a TradingWave vendor API key (adapter support exists); keep the PIN/TOTP path for self-hosted/tech-savvy users only, pending counsel's opinion and Angel One's written confirmation.

### 2.4 Endpoints used and rate limits

Rate limits are per client code ✅ <https://smartapi.angelbroking.com/docs/RateLimit>. Place/modify/cancel share one cumulative bucket of **9 req/s** ✅. Exceeding a limit returns **403 "Access denied because of exceeding access rate"** ✅. The adapter spaces calls per route client-side (`_Throttle`) so it never trips the limit itself.

| Adapter method | Method + path | Limit (req/s · /min · /h) |
|---|---|---|
| `login` | POST `/rest/auth/angelbroking/user/v1/loginByPassword` | 1 · NA · NA |
| `renew_session` | POST `/rest/auth/angelbroking/jwt/v1/generateTokens` | 1 · NA · 1000 |
| `profile`, `exchange_token` | GET `/rest/secure/angelbroking/user/v1/getProfile` | 3 · NA · 1000 |
| `logout` | POST `/rest/secure/angelbroking/user/v1/logout` | 1 |
| `funds` | GET `/rest/secure/angelbroking/user/v1/getRMS` | 2 |
| `place_order` 🔒 | POST `/rest/secure/angelbroking/order/v1/placeOrder` | 9 · 500 · 1000 (shared) |
| `modify_order` 🔒 | POST `/rest/secure/angelbroking/order/v1/modifyOrder` | shared |
| `cancel_order` 🔒 | POST `/rest/secure/angelbroking/order/v1/cancelOrder` | shared |
| `order_book` | GET `/rest/secure/angelbroking/order/v1/getOrderBook` | 1 |
| `trade_book` | GET `/rest/secure/angelbroking/order/v1/getTradeBook` | 1 |
| `quote` | POST `/rest/secure/angelbroking/order/v1/getLtpData` `{exchange, tradingsymbol, symboltoken}` | 10 · 500 · 5000 |
| `positions` | GET `/rest/secure/angelbroking/order/v1/getPosition` | 1 |
| `holdings` | GET `/rest/secure/angelbroking/portfolio/v1/getHolding` | 1 |
| (future) batch quotes | POST `/rest/secure/angelbroking/market/v1/quote/` `{mode: LTP\|OHLC\|FULL, exchangeTokens}` — 50 symbols/request | table: 10/s; Market Data section text says "1 request per second" — **conflict in the docs**, treat as 1/s 🟡 |

### 2.5 Orders

Order constants ✅ docs "Order Constants":

| Param | SmartAPI values | Canonical mapping (adapter) |
|---|---|---|
| `variety` | `NORMAL`, `STOPLOSS`, `ROBO` | LIMIT/MARKET → `NORMAL`; SL/SL-M → `STOPLOSS`; ROBO (bracket) not used |
| `transactiontype` | `BUY`, `SELL` | `OrderSide` |
| `ordertype` | `MARKET`, `LIMIT`, `STOPLOSS_LIMIT`, `STOPLOSS_MARKET` | MARKET, LIMIT, SL, SL-M |
| `producttype` | `DELIVERY`, `CARRYFORWARD`, `MARGIN`, `INTRADAY`, `BO` | CNC ↔ DELIVERY, NRML ↔ CARRYFORWARD, MIS ↔ INTRADAY; reads map MARGIN → NRML, BO → MIS |
| `duration` | `DAY`, `IOC` | always `DAY` |
| `exchange` | `BSE`, `NSE`, `NFO`, `MCX`, `BFO` (+ `CDS`, `NCDEX` appear in getProfile `exchanges`) | manifest routes NSE, BSE, NFO, BFO, MCX, CDS |
| other | `tradingsymbol`, `symboltoken`, `quantity`, `price`, `triggerprice`, `squareoff`/`stoploss`/`trailingStopLoss` (ROBO only), `disclosedquantity`, `ordertag` (< 20 chars), `scripconsent` | `ordertag` carries the TradingWave `client_order_id` (≤ 19 chars, idempotency key) |

- **Manifest order types are `LIMIT` and `SL` only.** Angel One: "Market orders and Immediate Or Cancel (IOC) orders are now strictly prohibited for algorithmic trading" (effective 1 Apr 2026) ✅ <https://www.angelone.in/news/market-updates/what-s-changing-in-angel-one-s-smartapi-access-from-april-1-2026>. SmartAPI also converts market orders to limit orders under MPP ✅ docs. IOC is not allowed for commodities ✅ docs.
- `placeOrder` returns only `orderid`/`uniqueorderid`; "the status of the order is not known at the moment of placing" ✅ → adapter returns `ACKED` and the OMS learns the outcome from postbacks / order book.
- Orders after market hours become AMO ✅. Postbacks for AMO arrive at 09:00 IST ✅.
- **Algo ID tagging:** SmartAPI exposes no algo-ID field; per the exchange standards the broker applies the exchange identifier (generic `99999`-class ID below 10 OPS) server-side. ❓ Confirm with Angel One how TradingWave's registered algo IDs (above 10 OPS) are mapped. The adapter keeps `algo_id` locally per order.

**Status normalisation** (`AngelOneAdapter.map_status`): `complete` → FILLED; `cancelled`, `cancelled after market order` → CANCELLED; `rejected` → REJECTED; any working state (`open`, `open pending`, `trigger pending`, `validation pending`, `modify pending`, `modified`, `after market order req received`, unknown) → ACKED, or PARTIALLY_FILLED when `0 < filledshares < quantity`. WebSocket codes AB01–AB11 map to the same strings ✅ docs.

### 2.6 Errors

Envelope: `{status, message, errorcode, data}` ✅. Mapping (`_unwrap`):

| Signal | Raised |
|---|---|
| `AG8001` invalid token, `AG8002` expired, `AG8003` missing, `AB8050`/`AB8051` refresh token, `AB1010` AMX session expired, `AB1011` client not login, `error_type: TokenException`, HTTP 401 | `SessionExpired` (session cleared, API marks account `session_expired`, HTTP **409**) |
| Any failure on `loginByPassword`; `AB1000`–`AB1002`, `AB1005`, `AB1031`, `AB1032` | `AuthenticationError` (HTTP 400) |
| HTTP 403 "exceeding access rate", HTTP 429 | `RateLimited` (HTTP 429) |
| `AB1009` symbol not found, `AB1018` | `InstrumentNotFound` (404) |
| `AB1013` order not found | `OrderNotFound` |
| `AB1006` client blocked, `AB1008` variety, `AB1012` product, `AB2002` ROBO blocked, `AB4008` ordertag, any order-route failure | `OrderRejected` |
| `AB1004`, `AB2000`, `AB2001`, 5xx, network error, non-JSON body | `BrokerUnavailable` (502) |

Error messages carry only the broker's `message` + `errorcode`; never headers, keys, PINs or tokens (tested).

### 2.7 Instruments

`OpenAPIScripMaster.json` — a JSON array regenerated daily ✅; fields `token, symbol, name, expiry, strike, lotsize, instrumenttype, exch_seg, tick_size, freeze_qty, is_cas_enabled` ✅ (fetched). `exch_seg` values observed: `NSE`, `NFO`, `BSE`, `BFO`, `MCX` ✅ (sampled). `strike` and `tick_size` appear to be in **paise** (e.g. MAHABANK tick `1.000000` = ₹0.01) — inferred 🟡, verify in UAT. Canonical symbols: NSE cash `RELIANCE-EQ` ↔ `NSE:RELIANCE`; everything else `EXCHANGE:tradingsymbol`. The dump is tens of MB: one `InstrumentMaster` per process, refreshed when the IST date changes.

### 2.8 Funds, positions, holdings

- `getRMS` → `Funds(available=net, used_margin=utiliseddebits, cash=availablecash, collateral=collateral)` ✅ field names; semantic choice of `net` as "available margin" is ours.
- `getPosition` → rows with `netqty ≠ 0` as `BrokerPosition` (avg = `avgnetprice`/`netprice`; `ltp`, `pnl` when present) ✅.
- `getHolding` → symbol, ISIN, qty, avg, LTP, P&L ✅.

### 2.9 Static IP and SEBI retail-algo rules

- "Effective from 01-Apr-2026, API order execution will only be accepted if it originates from your registered primary static IP." Secondary IP allowed; change at most once per calendar week; one client per IP except family ✅ Angel One notice (above) and ✅ <https://smartapi.angelone.in/exchange-regulations>.
- For non-order APIs a static IP is not mandatory 🟡 SmartAPI forum <https://smartapi.angelone.in/smartapi/forum/topic/5352/static-ip-based-api-keys-now-live-old-flow-still-supported-temporarily>. Hence read-only linking works from any egress; order egress needs the registered IP.
- Threshold 10 orders/s per exchange/segment; above it the algo must be exchange-registered ✅ Angel One notice; ✅ NSE/INVG/67858.
- Retail algos from empanelled providers must be hosted on the broker's servers; only tech-savvy clients self-host with their own static IP ✅ Angel One notice; ✅ NSE FAQ 3 Nov 2025. This keeps **Topology T2** ([Architecture §6](03-system-architecture.md)) the production path for TradingWave-run algos.

### 2.10 Security design

| Control | Implementation |
|---|---|
| Encryption at rest | `SecretBox` AES-256-GCM; blob = `0x01 · kid · nonce · ct`; AAD `broker_account:<id>:secrets` (or `:session`) binds a blob to its row and column |
| Key management | `EnvKeyProvider` (`BROKER_ENCRYPTION_KEYS="kid:b64,…"`, first = current; else `DATA_ENCRYPTION_KEY` as `data-1`) — rotation without migration; `KmsKeyProvider` for KMS-wrapped data keys (cloud wiring Phase 12) |
| What is sealed | API key + client code always; PIN + TOTP secret **only** with `remember_login`; JWT/refresh/feed tokens |
| What is visible | masked client code (`R1***45`), status, session expiry, last auth time, last error |
| Audit | `broker.link`, `broker.link_failed`, `broker.reauth` (method), `broker.reauth_failed`, `broker.unlink` — hash-chained, no secrets |
| Access | owner-only (other org members get 404); WRITE role to link/re-auth/unlink, READ to view |
| Validation | secret fields are `SecretStr`; pattern checks done in the handler so 422 responses never echo input |
| Unlink | broker logout (best effort) + secrets and session blobs wiped, row kept for audit |
| Data minimisation | profile email / mobile never leave the adapter |

## 3. Conformance suite

`libs/wave-core/tests/test_broker_conformance.py` runs the same cases against every registered harness (an adapter wired to a fake transport plus hooks to move a price and build a postback): manifest shape; instruments + quote (Decimal, unknown symbol → `InstrumentNotFound`); pre-flight rejections (missing algo ID, missing limit/trigger, qty ≤ 0, unsupported exchange); idempotency (`DuplicateOrder`); resting LIMIT → modify → fill → trade book → positions; SELL fill on price cross; cancel + double-cancel/modify refusal; unknown order → `OrderNotFound`; funds/profile/holdings shape and no PII/token keys; postback normalisation; **double-keyed live gate with zero order requests on the wire**. `FakeSmartAPI` speaks SmartAPI's routes, headers, envelope and error codes and delegates matching to `MockBroker`, so both adapters must behave identically. Adding a broker = new adapter + fake + harness entry, then the same suite against the broker's UAT.

## 4. What the operator must do

1. **Angel One account + SmartAPI app** at <https://smartapi.angelone.in> → "New Login" → My Apps → Add App: app name, redirect URL (https, not localhost), optional postback URL (HTTPS/443), **primary static IP** (and secondary) ✅/🟡 per Angel One notice and secondary guides. Enable TOTP for the account.
2. **Static egress IP** for the API (NAT/Elastic IP) and set `BROKER_CLIENT_PUBLIC_IP` / `BROKER_CLIENT_LOCAL_IP` / `BROKER_MAC_ADDRESS`. Not required for read-only linking; required before any order egress.
3. Set `DATA_ENCRYPTION_KEY` (and ideally `BROKER_ENCRYPTION_KEYS`) from a KMS/secret manager; keep `LIVE_TRADING_ENABLED=false`.
4. Run `alembic upgrade head` (adds `broker_accounts`).
5. UAT: link a real account and confirm the 🟡/❓ items: paise units in the scrip master, `getHolding` vs `getAllHolding`, publisher-login query parameters (incl. whether `refresh_token` is returned), algo-ID mapping, postback payloads.
6. Legal: resolve the C-API flag (§2.3), empanelment route, and Angel One partner/vendor terms before Phase 7.

## 5. Research pack — other brokers

Costs are per-user API/data fees, not brokerage, unless stated. 🟡 cost/static-IP figures for Zerodha, Upstox, Dhan and Angel One come from OneTradeJournal's survey "checked 13 Oct 2026" <https://onetradejournal.com/trading-apis>, which cites each broker's own pages; everything marked ❓ was **not verified** in this research cycle.

| Broker / API | Auth & session | Instruments | Market data | Order types / products | Limits | Commercial permissions | Cost | Verification |
|---|---|---|---|---|---|---|---|---|
| **Angel One SmartAPI** (launch) | Client code + PIN + TOTP, or publisher-login redirect; session to 00:00 IST | Daily JSON scrip master | REST LTP/quote (50 symbols), WS 2.0 (`smart-stream`), historical candles | LIMIT, SL (MARKET/IOC prohibited for algos); DELIVERY/INTRADAY/CARRYFORWARD/MARGIN; GTT | Orders 9/s cumulative; per-route table §2.4 | Static-IP API key; retail algo rules; vendor/partner terms ❓ | API ₹0, data ₹0 incl. historical 🟡; brokerage ₹20/order 🟡 | ✅ docs (this doc) |
| **Zerodha Kite Connect** | OAuth-style `request_token` → `access_token` (checksum with api_secret); valid until ~06:00 next day ❓ | Daily CSV instrument dump ❓ | WebSocket ticker (3 connections × 3000 instruments ❓); historical on Connect plan | MARKET, LIMIT, SL, SL-M; CNC/MIS/NRML/MTF; GTT, iceberg, AMO ❓ | 10 orders/s; quote 1/s; historical 3/s ❓ | Static IP primary + secondary per developer account 🟡; platform (multi-user) apps need Zerodha approval ❓ | Personal ₹0 (no data); Connect ₹500/month per app 🟡 | 🟡 / ❓ |
| **Upstox API** | OAuth 2.0 authorization code; token till ~03:30 next day ❓ | Daily JSON instruments (gzip) ❓ | WebSocket v3 (protobuf) ❓; historical | MARKET, LIMIT, SL, SL-M; I/D/MTF; GTT ❓ | ~50/s, 500/min standard ❓ | Static IPs (primary + secondary) API 🟡; sandbox exists 🟡 | API ₹0, data ₹0 🟡; ₹10/API order till 31 Dec 2026 per staff 🟡 | 🟡 / ❓ |
| **Dhan (DhanHQ v2)** | Access token from web console or partner OAuth ❓ (validity under new rules ❓) | Daily CSV security list ❓ | Live feed WS + 20-depth ❓; Data API subscription | MARKET, LIMIT, SL, SL-M; CNC/INTRADAY/MARGIN/MTF; super & forever orders ❓ | ~25 orders/s ❓ | 1 primary + 1 secondary static IP 🟡; partner programme ❓ | Trading API ₹0; Data API ₹499 + taxes / 30 days 🟡 | 🟡 / ❓ |
| **Fyers API v3** | OAuth auth code → access token (day); refresh token with PIN ❓ | Symbol master CSV/JSON ❓ | Data + order WebSockets ❓ | MARKET, LIMIT, SL, SL-M; CNC/INTRADAY/MARGIN/CO/BO ❓ | 10/s, 200/min ❓ | Static IP per SEBI rules ❓ | Standard plan free 🟡 (cited by survey) | ❓ |
| **Alice Blue (ANT API)** | Vendor/OAuth + user session ❓ | Contract master ❓ | WebSocket ❓ | MKT, L, SL, SL-M; CNC/MIS/NRML ❓ | ❓ | Static IP ❓ | Order API reported ₹0 🟡 (survey list, detail not opened) | ❓ |
| **5paisa Xstream** | OAuth request token / TOTP login ❓ | Scrip master ❓ | WebSocket feed ❓ | MKT, L, SL; delivery/intraday ❓ | ❓ | Static IP ❓ | Order API reported ₹0 🟡 (survey list) | ❓ |
| **Kotak Neo Trade API** | Consumer key/secret + TOTP + MPIN (v2) ❓ | Scrip master files ❓ | WebSocket ❓ | MKT, L, SL, SL-M; CNC/MIS/NRML/CO/BO ❓ | ❓ | Static IP whitelisting page exists 🟡 | ₹0 brokerage on Trade Free plans 🟡 | ❓ |
| **Interactive Brokers** (international) | TWS/IB Gateway socket API (local session) or Client Portal Web API; third-party OAuth needs IBKR approval ❓ | Contract search via API ❓ | Paid market-data subscriptions per exchange ❓ | MKT, LMT, STP, STP LMT, TRAIL, many algos ❓ | Client Portal ~10 req/s; TWS message pacing ❓ | Indian residents: LRS excludes margin remittances to overseas exchanges ✅ ([Compliance §13](05-compliance-matrix.md)) → non-India jurisdictions only | Commissions + data fees ❓ | ❓ |
| **OANDA v20** (forex, international) | Bearer personal access token per account ❓ | Instruments endpoint per account ❓ | Pricing stream (HTTP streaming) ❓ | MARKET, LIMIT, STOP, MARKET_IF_TOUCHED; TP/SL/trailing on fill ❓ | ~100–120 req/s per connection, ≤ 20 streams ❓ | **Not for Indian residents**: forex only via RBI-authorised persons/ETPs ✅ ([Compliance §13](05-compliance-matrix.md)); RBI Alert List risk | Spread-based ❓ | ❓ |
| **Crypto** (e.g. Binance, Coinbase Advanced, Kraken; India: CoinDCX, Mudrex ❓) | API key + HMAC/Ed25519 signing ❓ | Exchange-info endpoints ❓ | WebSocket streams ❓ | Spot LIMIT/MARKET/STOP; derivatives venue-specific ❓ | Weight-based limits (Binance ~6000 weight/min ❓) | India: VDA providers must be FIU-IND reporting entities ✅; 30% tax + 1% TDS ✅ ([Compliance §14](05-compliance-matrix.md)); per-venue registration status ❓ | Maker/taker fees ❓ | ❓ |

**Recommendation.** Keep Angel One as launch broker: free API and data 🟡, complete REST + WebSocket surface ✅, published rate limits ✅, publisher-login redirect available for an OAuth-style vendor flow ✅. Next adapters: Zerodha (largest retail base; paid data) and Upstox (sandbox for UAT) — each needs its fake + harness to pass the conformance suite first.

## 6. Sources

- Angel One SmartAPI documentation (single page: Introduction, Response structure, Error Codes, User, Orders, Portfolio, Postback, WebSocket Streaming 2.0, Websocket Order Status, Instruments, Live Market Data, Rate Limit) — <https://smartapi.angelbroking.com/docs> ✅ (fetched 10 Dec 2026)
- Angel One SmartAPI Rate Limit — <https://smartapi.angelbroking.com/docs/RateLimit> ✅
- angel-one/smartapi-python, `SmartApi/smartConnect.py` — <https://github.com/angel-one/smartapi-python> ✅
- Angel One, "What's Changing in Angel One's SmartAPI Access from April 1, 2026" (25 Feb 2026, upd. 13 Mar 2026) — <https://www.angelone.in/news/market-updates/what-s-changing-in-angel-one-s-smartapi-access-from-april-1-2026> ✅
- SmartAPI exchange regulations notice — <https://smartapi.angelone.in/exchange-regulations> 🟡 (search excerpt)
- SmartAPI forum, static-IP based API keys — <https://smartapi.angelone.in/smartapi/forum/topic/5352/static-ip-based-api-keys-now-live-old-flow-still-supported-temporarily> 🟡 (search excerpt)
- NSE/INVG/67858 (5 May 2025) and NSE FAQ (3 Nov 2025) — see [Compliance matrix](05-compliance-matrix.md) ✅
- OneTradeJournal, "Trading APIs in India" (checked 13 Oct 2026) — <https://onetradejournal.com/trading-apis> 🟡 secondary
