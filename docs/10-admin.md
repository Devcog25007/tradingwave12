# 10 — Super Admin Console (Phase 11)

| Field | Value |
|---|---|
| Status | Working build |
| Version | 0.1.0 (2026-12-11) |
| Code | `services/api/tw_api/modules/admin/`, `services/api/tw_api/modules/platform/`, `apps/web/app/admin/` |
| Requirements | PRD M20 (US-M20-1, AC1–AC3), SRS FR-ADM-001/002, FR-AUTH-003 |

## 1. Access model

* Every `/admin/*` route requires the platform `admin` role (`users.is_platform_admin`). Other users get 403.
* **Mutations need an MFA-verified session.** Access tokens carry `amr` (`["pwd"]` or `["pwd","mfa"]`); `require_admin_mfa` refuses changes from a password-only session with 403. The console shows a read-only banner until the admin signs in with their authenticator code. `ADMIN_REQUIRE_MFA` cannot be turned off in production.
* **Every change needs a reason** (5–300 characters) and is appended to the hash-chained audit log in the same transaction as the change, with actor, IP, `before`/`after` and `admin_mfa`.
* Sensitive reads are audited too: user list and detail, configuration view, audit searches, chain verification.
* A token minted for an admin who has since been demoted is rejected (401).
* Admins never see secrets: broker credentials stay sealed, configuration shows key ids and prefixes only (PRD M20 AC3).

## 2. Sections

| Section | API | What it does |
|---|---|---|
| Overview | `GET /admin/stats`, billing overview, system | Users, MFA, MRR/ARR, paying workspaces, 30-day collections, strategies, backtests, paper deployments, audit events, service status |
| Users | `GET /admin/users?q=&status=&role=`, `GET /admin/users/{id}` | Search by name, email or organisation; detail with plan, subscription, usage against limits, broker links (masked client code), last 25 events |
| | `POST /admin/users/{id}/suspend`, `/reactivate` | Suspension cuts existing sessions at their next request and blocks sign-in; data is kept |
| | `POST /admin/users/{id}/role` | Org role (owner, trader, developer, viewer) or platform admin. Granting admin requires the user to have MFA; the last active admin and an organisation's only owner are protected; admins can't change their own role or status |
| | `POST /admin/users/{id}/mfa-reset` | Removes TOTP factors after out-of-band identity verification |
| Subscriptions & billing | `GET /admin/billing/overview` | MRR and ARR (paying, trials excluded, yearly ÷ 12, per currency), plan mix, status counts, 30-day collected / taxable / GST / refunded, churn reasons, outstanding, refunds awaiting approval |
| | `GET /admin/billing/subscriptions`, `POST …/{id}/cancel` | Filter by status / plan; cancel at period end or immediately |
| | `GET /admin/billing/invoices`, `POST …/{id}/refund` | Search by invoice number, order or payment id; refund full or partial through the payment provider |
| | `GET /admin/billing/refunds`, `POST …/{id}/approve`, `…/reject` | **Maker-checker**: refunds above the dual-control threshold (default ₹10,000) wait for a *different* admin |
| | `POST /admin/billing/run-cycle`, `GET /admin/billing/webhooks` | Run renewals / dunning now; webhook delivery log |
| Brokers & APIs | `GET /admin/config` | Live-trading lock (read-only), broker adapters with capability and linked-account counts, broker gateway identity (egress IP, masked MAC, credential key id), payment provider mode and webhook status, WaveAI provider chain, API limits, CORS, Redis |
| Flags & settings | `GET /admin/flags`, `PUT /admin/flags/{key}`, `PUT /admin/settings/{key}` | Feature flags and numeric platform settings (below) |
| System health | `GET /admin/system` | Database (latency), Redis, WaveAI gateway, payments, broker gateway, market data; backtest jobs by status and p95 runtime, paper deployments, pending AI confirmations, broker sessions, webhook results, open / past-due invoices, audit length. The page refreshes every 30 s |
| Security & audit | `GET /admin/security`, `GET /admin/audit`, `POST /admin/audit/verify` | 24-hour sign-ins, failed sign-ins (top emails / IPs), MFA failures, MFA adoption, admins without MFA, admin actions, denied AI tools, live-gate hits; audit search by actor, action prefix, entity, organisation and IST date range with paging; full chain verification |

## 3. Feature flags and settings

Declared in `modules/platform/flags.py`; the database stores overrides only, reads are cached 30 s per process and cleared locally on change.

| Key | Default | Effect when off |
|---|---|---|
| `signup.open` | on | `POST /auth/signup` → 503 |
| `waveai.enabled` | on | Every WaveAI request → 503 |
| `billing.checkout` | on | Trials, purchases and upgrades → 503; renewals and invoices continue |
| `paper.new_deployments` | on | New paper deployments → 503; running ones continue |
| `live_trading` | off, **locked** | Mirrors `LIVE_TRADING_ENABLED`; cannot be changed from the console (409, and the attempt is audited). No route places orders |
| `marketplace` | off, **locked** | Legal-gated (Phase 9) |

| Setting | Default | Range |
|---|---|---|
| `billing.grace_days` | 3 (`BILLING_GRACE_DAYS`) | 0–14 days |
| `billing.refund_dual_control_inr` | 10,000 | 0–1,00,00,000 INR |

## 4. Audit actions

`admin.users_list`, `admin.user_viewed`, `admin.user_suspended`, `admin.user_reactivated`, `admin.user_role_changed`, `admin.user_mfa_reset`, `admin.subscription_cancelled`, `admin.refund_approved`, `admin.refund_rejected`, `admin.billing_cycle_run`, `admin.config_viewed`, `admin.flag_changed`, `admin.flag_change_refused`, `admin.setting_changed`, `admin.audit_searched`, `admin.audit_verified` — plus the `billing.*` events the underlying operations write.

## 5. Tests

`tests/test_admin.py`: every admin GET refused for non-admins and served to admins; password-only admin sessions refused for mutations; search and suspend / reactivate (session cut-off, sign-in blocked, before/after in audit); self-protection; role rules (only-owner, MFA before admin, demotion); MFA reset; user detail without secrets; MRR / ARR / plan mix / collections arithmetic; small refund processed with credit note, large refund needing a second admin; admin cancel and billing cycle; flags that switch sign-up and WaveAI off; locked live-trading and marketplace flags; settings validation and the refund threshold taking effect; configuration without secrets; system monitoring; failed-login summary; audit filters and chain verification.

## 6. Open items (Phase 11 exit criteria)

* Maker-checker for the remaining sensitive actions named in PRD M20 AC1 (kill-switch release, risk-limit overrides, read-only impersonation) lands with Phase 7.
* Algo registry and marketplace moderation screens follow Phases 7 and 9.
* 15-minute idle timeout for admin sessions (FR-ADM-002) is not enforced yet: admin tokens simply expire after `JWT_TTL_MINUTES` (60). A server-side idle check needs session storage (Redis).
* Separate admin domain with SSO and IP allow-list (architecture §2) is a deployment task.
* Admin penetration test.
