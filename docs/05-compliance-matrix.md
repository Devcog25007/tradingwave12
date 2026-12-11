# 05 — Compliance Implementation Matrix

| Field | Value |
|---|---|
| Status | Phase 0 — Draft for client approval |
| Version | 0.1.0 (2026-12-10) |
| Research cut-off | 10 December 2026 |

> ## ⚠️ Legal review required before live trading
> This matrix is an **engineering interpretation** of public regulatory documents, prepared so that the system is designed with the right controls from day one. **It is not legal advice.** TradingWave SHALL obtain a written opinion from qualified Indian securities, FEMA and data-protection counsel — and, for each international market, local counsel — **before enabling any live order flow** for real users. Regulations and exchange circulars change frequently; every row below must be re-verified at the time of legal review.
>
> Status legend: **✅ Verified** = read in the primary source (link given) · **🟡 Secondary** = from reputable secondary reporting, primary not read in full · **❓ Unverified / interpretation** = engineering assumption requiring counsel confirmation.

---

## 1. Regulatory landscape at a glance

```mermaid
flowchart TB
    SEBI[SEBI] -->|Feb 4 2025 retail algo circular| EXCH[NSE / BSE / MCX<br/>implementation standards, operational modalities, FAQs]
    EXCH --> BRK[Stock broker = principal<br/>API, static IP, OAuth+2FA, RMS, algo ID tagging]
    BRK --> AP[Algo Provider = broker's agent<br/>exchange empanelment]
    AP --> TW[TradingWave]
    RBI[RBI / FEMA] -->|LRS, forex ETPs, Alert List| TW
    FIU[FIU-IND / PMLA] -->|VDA SP registration| CRYPTO[Crypto venues TradingWave integrates]
    MEITY[MeitY / DPDP Act 2023 + Rules 2025] --> TW
    CBDT[Income-tax: s.115BBH, s.194S] -.->|reporting features| TW
```

---

## 2. Key findings (summary)

1. **Broker is principal; TradingWave (as algo provider/fintech) is the broker's agent.** All algo orders via broker APIs must carry an exchange-provided unique identifier. ✅ [SEBI circular SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013, 4 Feb 2025, para 5.I(a)–(b)](https://www.sebi.gov.in/sebi_data/attachdocs/feb-2025/1738665456458.pdf)
2. **Algo providers must be empanelled with each exchange** where their algos trade; brokers must do due diligence and deal only with empanelled providers. ✅ SEBI circular para 5.I(d), 5.III; ✅ [NSE/INVG/67858, 5 May 2025, §E](https://nsearchives.nseindia.com/content/circulars/INVG67858.pdf)
3. **Each algo needs exchange permission; any change in logic needs fresh approval.** ✅ SEBI circular para 5.II(a)–(b)
4. **Threshold OPS = 10 orders/sec per exchange/segment** (initial). Client algos below it need not be individually registered but still get a **generic algo ID** tag; above it they must be registered. Broker must reject orders above the threshold. ✅ NSE/INVG/67858 §B, §F
5. **No open APIs:** access only via unique vendor-client-specific API key + **static IP** whitelisted by the broker; **OAuth only**; **2FA**. ✅ SEBI circular para 5.I(d); ✅ NSE/INVG/67858 §A, §I
6. **Static IP:** client may register a primary + optional secondary; change at most once per calendar week; one client per IP except family. ✅ NSE/INVG/67858 §A.2, §A.6, §A.7. Exchange FAQs clarify client static IP is required only for "tech-savvy" clients using APIs; for algo-provider platforms hosted on the broker, it is the broker server's IP. ✅ [NSE FAQ, 3 Nov 2025, Q3, Q6, Q10](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/FAQ_Retail%20Algo_03112025_NSE.pdf). MCX (25 Nov 2026) warned that static-IP access is exclusively for tech-savvy retail investors and that brokers/empanelled algo providers must not give it to others; penalties per client. 🟡 [TeamLease RegTech summary of MCX/COMP/663/2026](https://teamleaseregtech.com/updates/article/61642/mcx-notified-regarding-compliance-with-the-guidelines-on-safer-partici)
7. **Hosting:** "all the strategies shall be run on the brokers servers. The order messages shall be originated from brokers server" for algo-provider algos. ✅ NSE FAQ Q5 (quoting NSE/INVG/69255, 22 Jul 2025, Annexure I para 14); BSE equivalent 🟡 [BSE draft FAQ 3 Nov 2025](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=358fa2ea-4aa0-4443-bb00-84b42b4bb47f&id=20251103-47). **This is the single biggest architectural driver** → Topology T2 in [Architecture §6](03-system-architecture.md).
8. **White-box vs black-box:** black-box algo providers must register as **SEBI Research Analysts**, keep a research report per algo, and re-register on any logic change. ✅ SEBI circular para 5.V; an RA must become an algo provider before offering black-box algos. ✅ NSE FAQ Q4
9. **API sessions must be logged out daily** before the next trading day; **audit trail ≥ 5 years** with actual user/user-ID identification. ✅ NSE/INVG/67858 §A.8, §I(a)
10. **Market orders are not permitted for algo orders** (NSE consolidated circular), and IOC + market orders not allowed via algo in the commodity segment. ✅ NSE FAQ Q11 (quoting NSE/MSD/67753, 29 Apr 2025, 8.1.1.12 and 8.1.2.1)
11. **Timeline:** originally 1 Aug 2025, extended to 1 Oct 2025 with a glide path; **applicable to all stock brokers from 1 April 2026.** ✅ [SEBI circular SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/132, 30 Sep 2025](https://www.sebi.gov.in/sebi_data/attachdocs/sep-2025/1759232056254.pdf). The Feb 2025 circular has been subsumed into the SEBI Master Circular for Stock Brokers (June 2025). 🟡 [Neolex](https://www.neolex.in/sebi/sebi-cir-2025-13)
12. **No past/expected return claims.** Brokers providing algo services must not refer to past or expected returns of an algorithm, or associate with platforms that do. ✅ [SEBI/HO/MIRSD/DOP/P/CIR/2022/117, 2 Sep 2022](https://www.sebi.gov.in/sebi_data/attachdocs/sep-2022/1662126014448.pdf). SEBI-regulated persons and their agents may not associate with unregistered persons giving advice or making return claims. 🟡 [SEBI circular 22 Oct 2024](https://www.sebi.gov.in/sebi_data/attachdocs/oct-2024/1729594417893.pdf) (excerpt read)
13. **Forex:** residents may deal in forex only with authorised persons, on RBI-authorised ETPs or recognised Indian exchanges; LRS (USD 250,000/FY) **excludes remittances for margins/margin calls to overseas exchanges/counterparties**; RBI maintains an Alert List of unauthorised platforms. ✅ [RBI LRS Master Direction](https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=10192); ✅ [RBI FAQ](https://www.rbi.org.in/Scripts/FAQDisplay.aspx?Id=146); 🟡 [RBI Alert List, updated 19 Nov 2025](https://www.rbi.org.in/Scripts/BS_ViewContent.aspx?Id=4235)
14. **Crypto (VDA):** VDA service providers serving India — onshore **or offshore** — must register with **FIU-IND** as reporting entities under PMLA (notification of 7 Mar 2023). ✅ [PIB, 28 Dec 2023](https://www.pib.gov.in/pressreleasepage.aspx?lang=2&prid=1991372&reg=3); 🟡 [FIU-IND VDA SP circular 15 Sep 2025](https://fiuindia.gov.in/pdfs/downloads/VDASP15092025.pdf). VDA income taxed at 30% (s.115BBH) with 1% TDS on transfers (s.194S). ✅ [Income Tax Dept](https://www.incometaxindia.gov.in/w/section-115bbh-5), ✅ [TDS 194S](https://www.incometaxindia.gov.in/w/tds-on-payment-for-the-transfer-of-virtual-digital-assets-vdas-)
15. **DPDP:** Rules notified 13/14 Nov 2025; phased: Board provisions immediately, Consent Manager provisions from 13 Nov 2026, **substantive Data Fiduciary obligations (notice, consent, security safeguards, breach intimation, rights) from 13 May 2027**. Penalties up to ₹250 crore (security safeguards failure), ₹200 crore (breach notification / children). ✅ [MeitY notification G.S.R. 843(E)](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf); ✅ [PIB backgrounder](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)

---

## 3. SEBI retail algo framework → system controls

Control IDs (`C-*`) are referenced from the [PRD](01-PRD.md) and [SRS](02-SRS.md).

| # | Requirement (source) | Status | Control ID | System control | Owner service | Evidence |
|---|---|---|---|---|---|---|
| 3.1 | Broker is principal; algo provider is broker's agent (SEBI 5.I(a)) | ✅ | C-ROLE | Live trading only through a contracted partner broker; partner agreement reference stored per `brokers` row; live flag off until signed | compliance-svc, admin | Signed agreement, config audit |
| 3.2 | All API algo orders tagged with exchange unique identifier (SEBI 5.I(b), 5.II(b); NSE §G) | ✅ | C-ALGOID | `algo_registrations` table; OMS blocks orders with no approved algo ID (or generic ID category where permitted); tag mapped into broker API field by adapter | oms, compliance-svc, broker-gateway | `orders.algo_id` non-null for 100% live orders; daily report |
| 3.3 | Algo provider empanelment with each exchange (SEBI 5.III(a); NSE §E.1) | ✅ | C-EMPANEL | Business process: apply for NSE/BSE/MCX empanelment; admin console records empanelment status per exchange; segment flags gated on it | compliance (ops) | Exchange empanelment letters |
| 3.4 | Empanelment criteria incl. ≥2 yrs securities-market experience of a director/partner, ISO 27001:2022 etc. | 🟡 (NSE/INVG/69255 Annex 2 via secondary; BSE/MCX amendments 🟡) | C-EMPANEL-CRIT | ISMS programme (ISO 27001:2022), SOC 2 readiness, cyber-incident self-declaration; team composition check | security, mgmt | Certificates, audit reports |
| 3.5 | Exchange permission per algo; fresh approval on any change (SEBI 5.II(a)–(b); NSE §D.3) | ✅ | C-ALGOCHG | Strategy versions are immutable and content-hashed; any change → new version → new registration workflow; OMS binds algo ID to `strategy_version_id` (not strategy) | strategy-svc, compliance-svc | Version history ↔ registration rows |
| 3.6 | OPS threshold 10/s per exchange/segment; broker rejects above threshold (NSE §B.2, §B.5, §F) | ✅ | C-OPS | Token-bucket per (account, exchange, segment) at ≤ min(broker cap, 10, plan cap), keyed to broker calendar second; strategy validator estimates worst-case OPS; above-threshold strategies require registered algo ID | oms, risk-svc | OPS metrics; zero broker OPS rejects |
| 3.7 | No open APIs; vendor-client-specific API key + static IP; OAuth only; 2FA (SEBI 5.I(d); NSE §I(c)–(e)) | ✅ | C-API | Broker linking via official OAuth only; no password/TOTP capture (⚠️ open item: the Phase-6 Angel One build accepts SmartAPI client code + PIN + TOTP for read-only self-linking — needs counsel's view; see [07 §2.3](07-broker-integration.md)); per-client vendor API keys stored encrypted; egress via registered static IPs; TradingWave MFA for its own users | broker-gateway, identity-svc | Pen-test, config review |
| 3.8 | Static IP rules: primary+secondary, ≤1 change/week, 1 client/IP except family (NSE §A) | ✅ | C-STATICIP | Static-IP registry per broker; NAT Elastic IPs; change-control with weekly limit; never offer "static IP as a service" to non-tech-savvy clients (MCX Nov 2026 warning 🟡) | broker-gateway, ops | IP registry audit |
| 3.9 | Strategies of algo providers run on broker servers; order messages originate from broker server (NSE/INVG/69255 para 14 per NSE FAQ Q5) | ✅ (via FAQ) | C-HOST | **Topology T2**: packaged execution node deployable on partner-broker infrastructure; control plane in TradingWave cloud; minimal client data on node | platform | Deployment records, broker sign-off |
| 3.10 | Daily logout of API sessions (NSE §A.8) | ✅ | C-SESSION | Token expiry tracked; forced re-auth per trading day; deployments pause safely until re-auth | broker-gateway | Session logs |
| 3.11 | Audit trail ≥ 5 years identifying actual user (NSE §I(a)) | ✅ | C-AUDIT | Append-only hash-chained `audit_log`, `order_events`, `risk_decisions`; WORM anchors; 5-year retention; export within 1 business day | audit-svc | Retention policy, export drill |
| 3.12 | Security per SEBI Cyber Security & Cyber Resilience Framework (CSCRF) 20 Aug 2024 (NSE §I(b)) | 🟡 (cited by NSE; CSCRF not read in full) | C-CSCRF | Gap assessment vs CSCRF in Phase 1; VAPT, SOC monitoring, incident reporting | security | Gap report |
| 3.13 | White-box vs black-box; black-box provider must be SEBI RA with research report per algo (SEBI 5.V) | ✅ | C-BLACKBOX | `logic_visibility` on strategy versions; marketplace blocks black-box listings unless creator RA number verified **and** TradingWave route satisfies the RA-as-algo-provider requirement; research report artefact required per version | strategy-svc, marketplace-svc | RA verification records |
| 3.14 | Exchange/broker kill switch per algo ID (SEBI 5.IV(a)(iii)) | ✅ | C-KILL | Internal kill switch at deployment/account/user/platform scope; ingest and honour broker/exchange algo halts | oms | Kill-switch drills (monthly) |
| 3.15 | Broker handles grievances; prominent disclosure of all charges; shared fees must not create conflicts (SEBI 5.II(c), 5.III(d)) | ✅ | C-FEES | Fee disclosure page and pre-deployment summary of TradingWave subscription + broker charges; grievance routing to broker + TradingWave support log | billing-svc, web-app | Disclosure versions |
| 3.16 | Restricted order types/contracts may be specified by exchanges; no market orders for algos; no IOC/market in commodity algo (NSE §B.4; NSE FAQ Q11) | ✅ | C-ORDTYPE | Exchange-rule table consumed by DSL validator and OMS; marketable-limit with protection band instead of market | compliance-svc, oms | Rule table audit |
| 3.17 | Mock trading sessions participation for non-tech-savvy entities (NSE FAQ Q9) | ✅ | C-MOCK | Participate in exchange mock sessions via partner broker before go-live and as scheduled | ops | Mock participation evidence |
| 3.18 | No reference to past/expected returns; no association with platforms doing so (SEBI 2022/117) | ✅ | C-PERF | Marketing review; marketplace and share links strip return figures; AI output filter; disclaimers on all analytics | web-app, waveai-svc, marketplace | Content review logs |
| 3.19 | No association with unregistered advisers/return-claimers (SEBI Aug/Oct 2024 regs) | 🟡 | C-FINFLU | Affiliate/influencer programme requires SEBI-registration check or education-only contract; no return claims | marketing, compliance | Contracts |
| 3.20 | Family definition for registered client algos: self, spouse, dependent children, dependent parents (SEBI 5.I(c)) | ✅ | C-FAMILY | Multi-account module enforces family-only sharing of a registered client algo | identity-svc | Account-link records |

### 3.21 TradingWave operating model — open decision ❓

Two viable routes (counsel + partner broker to confirm):

| Route | Description | Pros | Cons |
|---|---|---|---|
| A. Empanelled Algo Provider | TradingWave empanels with NSE/BSE/MCX; registers strategies; hosts execution node on partner broker servers | Broker-neutral, scalable to multiple brokers | Empanelment criteria, ISO 27001, per-algo registration effort, broker hosting integration |
| B. Broker-provided tech / white-label | Strategies are registered as broker-provided algos; TradingWave supplies technology to the broker | Faster with one broker | Broker lock-in; commercial dependency |
| C. Tech-savvy client tools | Users host their own algos with own static IP; TradingWave only supplies authoring/backtest tools | Simplest regulatory footprint | Excludes most retail users; MCX Nov 2026 warning on misuse makes this narrow |

Recommendation for Phase 1 planning: **design for A, launch via whichever of A/B the first partner broker supports**, keep C out of scope for live trading.

---

## 4. Exchange procedures (NSE / BSE / MCX)

| Item | NSE | BSE | MCX | Control |
|---|---|---|---|---|
| Implementation standards | NSE/INVG/67858 (5 May 2025) ✅ | Equivalent notice 🟡 | MCX/CTCL/235/2025 (6 May 2025) 🟡 | C-ALGOID, C-OPS, C-API |
| Operational modalities / SOP | NSE/INVG/69255 (22 Jul 2025), corrigenda NSE/INVG/69289, NSE/INVG/70309 (19 Sep 2025) 🟡; newer criteria reportedly NSE/INVG/73992 (30 Apr 2026) ❓ | Notice 20250829-12 (29 Aug 2025) 🟡 | MCX/CTCL/364/2025 (25 Jul 2025), amendment MCX/CTCL/471/2025, Master Circular CTCL MCX/CTCL/256/2026 (30 Apr 2026) 🟡 | C-EMPANEL, C-HOST |
| FAQs | 3 Nov 2025 ✅ | Draft FAQ 3 Nov 2025 🟡 | MCX FAQ page 🟡 | — |
| Algo ID tagging specifics | Generic code `99999` for unregistered client algos within 10 OPS; NNF/location-ID digit rules 🟡 | Location-ID digit rules 🟡 | Per CTCL circulars 🟡 | Adapter maps tag fields per broker spec |
| Static-IP misuse | — | — | MCX/COMP/663/2026 (25 Nov 2026) 🟡 | C-STATICIP |

Engineering action: the **exchange-rule table** (order-type restrictions, OPS threshold, tag formats, session times) is data-driven so circular updates become config changes reviewed by compliance, not code releases.

---

## 5. RBI / FEMA

| # | Requirement | Status | Control ID | System control |
|---|---|---|---|---|
| 5.1 | Residents may undertake forex only with authorised persons, for permitted purposes, on RBI-authorised ETPs or recognised Indian exchanges (NSE, BSE, MSE) | ✅ RBI FAQ | C-FX | Indian residents: forex limited to **exchange-traded currency derivatives on Indian exchanges** via Indian brokers. Offshore forex/CFD integrations (e.g. MetaTrader brokers, OANDA) **disabled for residents** by eligibility rules |
| 5.2 | LRS limit USD 250,000 per FY; remittances for margins/margin calls to overseas exchanges/counterparties not permitted | ✅ LRS Master Direction | C-LRS | TradingWave never handles remittances; international equity access (later) only via brokers that handle LRS themselves; no margin/leveraged offshore products for residents; UI disclosure |
| 5.3 | RBI Alert List of unauthorised forex platforms (updated 19 Nov 2025; list not exhaustive) | 🟡 | C-ALERTLIST | Broker onboarding checklist rejects any listed entity; quarterly re-check; never advertise or link to listed entities (Alert List also covers promoters/advertisers) |
| 5.4 | Overseas crypto purchase by residents under LRS | ❓ Not settled in sources read | C-CRYPTO-LRS | Treat as **legal-review item**; crypto for Indian residents disabled until counsel opinion |
| 5.5 | Electronic Trading Platforms Directions 2025 (16 Jun 2025) | 🟡 (cited in Alert List) | C-ETP | If TradingWave ever offers forex execution itself, it would need ETP authorisation — explicitly out of scope |

---

## 6. FIU-IND / PMLA (crypto)

| # | Requirement | Status | Control ID | System control |
|---|---|---|---|---|
| 6.1 | VDA SPs (exchange VDA↔fiat, VDA↔VDA, transfer, safekeeping, issuer-related services) are PMLA reporting entities; must register with FIU-IND — applies to offshore entities serving India | ✅ PIB 28 Dec 2023; ✅ FIU AML guidelines | C-VASP | Crypto venue adapters enabled for Indian users **only** if the venue appears on FIU-IND's registered list (checked at onboarding + quarterly). Store FIU registration reference per venue |
| 6.2 | Would TradingWave itself be a VDA SP? | ❓ | C-VASP-SELF | TradingWave never custodies VDAs, never exchanges VDA/fiat, never transfers VDAs on users' behalf outside the user's own exchange account via the exchange's API. Whether automated order routing to a registered exchange triggers "on behalf of another person" registration needs **counsel opinion** before any crypto live trading |
| 6.3 | Income-tax: 30% on VDA income (s.115BBH); 1% TDS on transfer consideration (s.194S); no loss set-off | ✅ | C-VDA-TAX | Reporting only: P&L reports show VDA trades separately; TDS is deducted by exchanges, not TradingWave |
| 6.4 | Revised FIU-IND VDA guidelines (Sep 2025 circular; Jan 2026 AML/CFT guidelines reported) | 🟡 | — | Re-verify at legal review |

---

## 7. DPDP Act 2023 + DPDP Rules 2025

| # | Requirement | Status | Effective | Control ID | System control |
|---|---|---|---|---|---|
| 7.1 | Phased commencement: Board provisions 13 Nov 2025; Consent Manager 13 Nov 2026; core obligations 13 May 2027 | ✅ G.S.R. 843(E) | — | C-DPDP-TL | Build to full compliance **before** 13 May 2027 regardless of launch date |
| 7.2 | Standalone, itemised notice in clear language with purposes and means to withdraw consent / exercise rights (Rule 3, s.5) | ✅ Rules text | 13 May 2027 | C-NOTICE | Versioned notices; `consents` table per purpose; withdrawal as easy as giving consent |
| 7.3 | Reasonable security safeguards incl. encryption/masking, access control, logging, backups (Rule 6, s.8(5)) | ✅ (rule heading + PIB) | 13 May 2027 | C-SECSAFE | KMS encryption, RLS, access logs, backups; penalty exposure up to ₹250 cr |
| 7.4 | Personal data breach intimation to Board and affected principals (Rule 7, s.8(6)) | ✅ (rule heading) | 13 May 2027 | C-BREACH | Breach runbook with notification templates and timers; exact timelines to confirm with counsel ❓ |
| 7.5 | Erasure on withdrawal/purpose completion unless retention legally required; data minimisation | ✅ (Lok Sabha answer summary) | 13 May 2027 | C-RETENTION | Retention matrix ([Data model §4](04-data-model.md)): trading records kept 5 yrs (exchange requirement) — legal basis to document; marketing data erased on withdrawal |
| 7.6 | Grievance redressal ≤ 90 days (Rule 14(3)) | 🟡 | 13 May 2027 | C-GRIEV | Grievance officer, ticketing with SLA |
| 7.7 | Children's data: verifiable parental consent | ✅ (s.9 in Act) | 13 May 2027 | C-CHILD | Platform restricted to 18+ (trading accounts are adult-only); age attestation at sign-up |
| 7.8 | Processors under valid contract; fiduciary remains responsible (s.8(1)–(2)) | ✅ Act text | 13 May 2027 | C-PROC | DPAs with cloud, LLM, email, payment vendors; LLM no-training terms |
| 7.9 | Significant Data Fiduciary (if notified): DPO in India, independent audit, DPIA | ✅ s.10 | if notified | C-SDF | Design DPIA process now; unlikely at launch scale ❓ |
| 7.10 | Cross-border transfer restrictions (s.16 — negative list by notification) | ❓ | 13 May 2027 | C-XBORDER | Primary hosting in India; inventory of cross-border flows (LLM providers, Sentry, email) |

---

## 8. Other applicable obligations (to confirm)

| Item | Status | Note |
|---|---|---|
| GST on SaaS subscriptions; e-invoicing thresholds | ❓ | Billing-svc designed for GST invoices; tax advisor to confirm |
| RBI e-mandate rules for recurring payments | ❓ | Delegated to RBI-authorised payment aggregator |
| CERT-In cyber incident reporting directions (2022) | ❓ | Include in incident runbook; verify reporting window |
| SEBI Research Analyst / Investment Adviser regulations — WaveAI must not give personalised advice | ❓ | Guardrail C-PERF/FR-AI-003; counsel to confirm boundary for AI explanations |
| Market data licensing (NSE/BSE/MCX via vendors) | ❓ | Display vs non-display fees; redistribution terms |
| International (SEC/FINRA, ESMA/MiFID II, MAS, etc.) | ❓ | Per-jurisdiction review in the international phase; eligibility engine is data-driven |

---

## 9. Control → test mapping (preview)

| Control | Automated test (Phase 1+) |
|---|---|
| C-ALGOID | OMS property test: no order reaches broker-gateway without valid algo ID; contract test per adapter that tag field is populated |
| C-OPS | Load test firing 50 signals in 1 s → ≤ 10 orders/s leave per exchange/segment; remainder queued or rejected per policy |
| C-API / C-SESSION | Adapter tests: token expiry → deployment paused; no password fields exist in any schema |
| C-HOST | Execution node deploys in isolated "broker" test VPC with outbound-only connectivity |
| C-AUDIT | Hash-chain verifier job daily; tamper injection test fails verification |
| C-PERF | Snapshot tests on share/marketplace pages: no return figures; AI red-team prompts |
| C-FX / C-VASP | Eligibility engine tests: resident user cannot enable offshore forex or unregistered crypto venue |
| C-NOTICE / C-RETENTION | Consent withdrawal E2E test → marketing data erased, trading records retained with legal basis flag |

---

## 10. Unverified items requiring counsel / further research

1. Whether TradingWave's chosen operating model (Route A/B/C) is acceptable, and whether TradingWave must itself empanel per exchange before *any* live order.
2. Exact current empanelment criteria (NSE/INVG/73992 of 30 Apr 2026 reported; MCX Master Circular 30 Apr 2026) — primary documents not read.
3. BSE and MCX tag-format and hosting specifics (read only via secondary summaries).
4. Whether static IP of TradingWave's cloud is acceptable for any live flow, versus mandatory broker hosting (NSE FAQ Q5/Q10 suggest broker hosting for algo providers).
5. SEBI CSCRF (20 Aug 2024) applicability to an empanelled algo provider vs broker.
6. Crypto: LRS treatment of overseas crypto purchases; whether algorithmic routing to a registered VDA SP makes TradingWave a reporting entity; current FIU-IND registered list.
7. DPDP breach-notification timelines and cross-border transfer notifications; legal basis for 5-year retention of trading records.
8. Whether WaveAI explanations of backtests could be construed as investment advice/research.
9. Marketplace revenue-sharing with RAs and broker fee-sharing disclosures.
10. All international jurisdictions.

## 11. Sources consulted (10 Dec 2026)

- SEBI, *Safer participation of retail investors in Algorithmic trading*, SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013, 4 Feb 2025 — https://www.sebi.gov.in/sebi_data/attachdocs/feb-2025/1738665456458.pdf
- SEBI, extension of timeline, SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/132, 30 Sep 2025 — https://www.sebi.gov.in/sebi_data/attachdocs/sep-2025/1759232056254.pdf
- NSE, Implementation Standards, NSE/INVG/67858, 5 May 2025 — https://nsearchives.nseindia.com/content/circulars/INVG67858.pdf
- NSE, FAQs on retail algo, 3 Nov 2025 — https://nsearchives.nseindia.com/web/sites/default/files/inline-files/FAQ_Retail%20Algo_03112025_NSE.pdf
- SEBI, performance/return claims by algo platforms, SEBI/HO/MIRSD/DOP/P/CIR/2022/117, 2 Sep 2022 — https://www.sebi.gov.in/sebi_data/attachdocs/sep-2022/1662126014448.pdf
- SEBI, association with certain persons, 22 Oct 2024 — https://www.sebi.gov.in/sebi_data/attachdocs/oct-2024/1729594417893.pdf
- MCX SOP and circulars (secondary): https://teamleaseregtech.com/updates/article/44981/ ; https://teamleaseregtech.com/updates/article/61642/
- BSE draft FAQ, 3 Nov 2025 — https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=358fa2ea-4aa0-4443-bb00-84b42b4bb47f&id=20251103-47
- RBI, LRS Master Direction — https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=10192
- RBI, FAQ on forex transactions — https://www.rbi.org.in/Scripts/FAQDisplay.aspx?Id=146
- RBI, Alert List — https://www.rbi.org.in/Scripts/BS_ViewContent.aspx?Id=4235
- PIB, FIU-IND action on offshore VDA SPs, 28 Dec 2023 — https://www.pib.gov.in/pressreleasepage.aspx?lang=2&prid=1991372&reg=3
- FIU-IND, AML/CFT guidelines for VDA SPs (10 Mar 2023) — https://fiuindia.gov.in/pdfs/AML_legislation/AMLCFTguidelines10032023.pdf ; VDA SP registration circular 15 Sep 2025 — https://fiuindia.gov.in/pdfs/downloads/VDASP15092025.pdf
- Income Tax Dept, s.115BBH — https://www.incometaxindia.gov.in/w/section-115bbh-5 ; s.194S TDS — https://www.incometaxindia.gov.in/w/tds-on-payment-for-the-transfer-of-virtual-digital-assets-vdas-
- MeitY, DPDP commencement notification G.S.R. 843(E) — https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf
- PIB, DPDP Rules 2025 backgrounder (penalties) — https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf
- DPDP Act 2023 text — https://www.indiacode.nic.in/bitstream/123456789/22037/1/a2023-22.pdf
