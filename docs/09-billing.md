# 09 — Subscription & Billing (Phase 10)

| Field | Value |
|---|---|
| Status | Working build — payments run against Razorpay test mode or the offline mock provider |
| Version | 0.1.0 (2026-12-11) |
| Code | `services/api/tw_api/modules/billing/`, `apps/web/app/pricing`, `apps/web/app/app/billing` |
| Requirements | PRD M18 (US-M18-1, AC1–AC3), SRS FR-BIL-001…004 |

## 1. Plans

Plans are data (`billing_plans`), seeded from `catalog.py` by migration `0004` and upserted on start-up in development. Prices are in minor units and **exclude GST**. Limits are per organisation; blank means unlimited.

| | Free | Pro | Elite | Institutional |
|---|---:|---:|---:|---:|
| Monthly (INR, ex-GST) | ₹0 | ₹999 | ₹2,499 | ₹14,999 |
| Yearly (INR, ex-GST) | ₹0 | ₹9,990 | ₹24,990 | ₹1,49,990 |
| Monthly / yearly (USD, no GST) | $0 | $14 / $140 | $32 / $320 | $189 / $1,890 |
| Saved strategies | 5 | 25 | 100 | Unlimited |
| Backtests per day | 10 | 100 | 500 | 5,000 |
| Running paper deployments | 1 | 5 | 20 | 100 |
| WaveAI requests per day | 30 | 200 | 1,000 | 5,000 |
| Linked broker accounts | 1 | 2 | 5 | 25 |
| Free trial | — | 14 days | 14 days | — (sales-led) |

Yearly = ten months. Institutional is set up by the sales team (self-serve checkout answers 409 with the contact details). The web pricing page reads `apps/web/lib/plans.json`; `tests/test_billing.py::test_web_pricing_catalogue_matches_backend` fails if the two drift.

Pricing and AI allowances are a proposal for PRD open question Q4 and need client sign-off.

## 2. Entitlements (FR-BIL-001)

`entitlements.py` answers `can(org, feature, qty)`:

* **Plan in force** comes from the current subscription and its dates: `trialing`/`active` keep the plan until the period end (plus the grace period, so a late cycle job never downgrades anyone early), `past_due` keeps it until `grace_until`, everything else is Free. The resolved plan is cached per process for at most 60 s and cleared on every local subscription change.
* **Usage** is counted live from the owning tables: non-archived strategies, backtests created since midnight IST, running paper deployments, WaveAI requests today (from `ai_usage`), linked broker accounts.
* **Concurrency**: on Postgres a transaction-scoped advisory lock per org and feature serialises the check with the insert that follows, so two parallel requests cannot both take the last slot.
* **Enforcement points**: `Depends(entitled("strategies"))` on create / duplicate strategy, `backtests_per_day` on `POST /backtests`, `paper_deployments` on `POST /paper/deployments`; the broker link and WaveAI quota call `enforce()` directly, as do the WaveAI write tools (they call REST handlers without FastAPI dependencies).
* **Over the limit** the API answers `402` with a structured detail the UI turns into an upsell card:

```json
{"detail": {"code": "plan_limit", "feature": "strategies", "limit": 5, "used": 5, "plan": "free",
            "upgrade_to": "pro", "message": "Your Free plan includes 5 saved strategies. Upgrade to Pro for 25, or archive a strategy you no longer use."}}
```

* **Lowering a plan never deletes or stops anything.** Existing items over the new limit keep working; only new ones are refused (FR-BIL-004: no deployment is stopped mid-session for billing reasons).

## 3. Subscription lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending: checkout started
    pending --> active: first payment captured
    pending --> expired: unpaid after 24 h
    [*] --> trialing: start trial (once per workspace)
    trialing --> past_due: trial ends, conversion invoice raised
    trialing --> cancelled: end trial
    active --> active: renewal paid (AutoPay) / upgrade paid
    active --> past_due: renewal debit failed or no mandate
    past_due --> active: invoice paid within grace
    past_due --> cancelled: grace period over (Free)
    active --> cancelled: cancel at period end / downgrade to Free
```

| Action | Rule |
|---|---|
| Upgrade (higher plan, or monthly → yearly) | Charged now: new price × remaining fraction of the period, minus credit for the unused fraction of the current plan. The plan switches when that invoice is paid. Changing interval restarts the period; negative balances become account credit applied to the next invoice. |
| Downgrade (lower plan, yearly → monthly) | Scheduled for the end of the paid period (`pending_plan_code`); no refund. |
| Cancel | Trials end immediately; paid plans run to the period end (`cancel_at_period_end`). Both can be undone with `POST /billing/resume` before they take effect. |
| Renewal | The billing cycle job raises a renewal invoice and debits the saved mandate (UPI AutoPay / card e-mandate). Without a mandate, or on a failed debit, the subscription is `past_due` and keeps its plan for the grace period (platform setting, default 3 days). |
| Dunning | Unpaid past the grace period → `cancelled` with reason `payment_failed`; open invoices are voided. |

The cycle runs from `service.run_cycle()`; it is idempotent and safe to run often. In production schedule it every 15 minutes (Kubernetes CronJob calling `POST /api/v1/admin/billing/run-cycle` with a service admin, or a worker calling the function); admins can also run it from the console.

## 4. GST invoices (FR-BIL-003)

* SAC `997331`, GST 18%. Place of supply is the customer's GSTIN state (B2B) or chosen billing state (B2C). Same state as the supplier (Karnataka, from `BILLING_SUPPLIER_GSTIN`) → CGST 9% + SGST 9%; otherwise IGST 18%. Customers outside India are invoiced in USD as export of services under LUT with no GST.
* Components are computed on integer paise and rounded half-up per component.
* GSTINs are validated (format, state code and check digit).
* A tax invoice number is assigned only when an invoice is **paid**, from a gapless counter per Indian financial year (`billing_sequences`, row-locked on Postgres): `TW/2026-27/000001`. Unpaid invoices are proformas. Refunds issue credit notes `TW/CN/2026-27/00001`.
* Supplier and customer details are snapshotted onto each invoice, so later profile changes never rewrite an issued document.
* The web app renders a printable tax invoice at `/app/billing/invoice?id=…`.

Open: tax advisor review of SAC, invoice layout and e-invoicing (IRN) thresholds — the Phase 10 exit criterion.

## 5. Payments

`providers/` holds a provider-adapter contract (`base.py`) with two implementations:

| Provider | When | Notes |
|---|---|---|
| `RazorpayProvider` | `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` set (`BILLING_PROVIDER=auto`) or `BILLING_PROVIDER=razorpay` | Orders, Standard Checkout, payment fetch, recurring debits on saved tokens (`/v1/payments/create/recurring`), refunds, customers with GSTIN. Test vs live mode follows the key prefix. HTTP transport is injectable; tests use `httpx.MockTransport`. |
| `MockProvider` | No keys (development, CI, the demo API) | Same shapes and signature scheme with fixed development secrets; the web app shows an explicit "test checkout" dialog. Refused in production by `Settings.check()`. |

Checkout flow: `POST /billing/subscribe` (or `/change`, `/invoices/{id}/pay`) creates the invoice and a provider order → the browser opens Razorpay Checkout → `POST /billing/payments/confirm` verifies `HMAC_SHA256(order_id|payment_id, key_secret)`, fetches the payment, checks the amount and marks the invoice paid. Confirm is idempotent.

**Webhooks** — `POST /api/v1/billing/webhooks/razorpay`:

* `X-Razorpay-Signature` must equal `HMAC_SHA256(raw_body, RAZORPAY_WEBHOOK_SECRET)`; otherwise 400.
* Idempotency on `X-Razorpay-Event-Id` (fallback: body hash) through the unique `billing_webhook_events(provider, event_id)`; repeats answer `{"status": "duplicate"}`.
* Handled: `payment.captured` / `order.paid` (pay the invoice; amount must match), `payment.failed` (record, move a renewal to `past_due`), `refund.processed` / `refund.failed`. Anything else is logged as `ignored`.
* Configure in the Razorpay dashboard for those events; the endpoint needs no auth header.

## 6. Audit

Every lifecycle step appends to the hash-chained audit log: `billing.profile_updated`, `billing.checkout_started`, `billing.trial_started`, `billing.invoice_issued`, `billing.invoice_paid`, `billing.subscription_activated`, `billing.payment_failed`, `billing.payment_signature_invalid`, `billing.subscription_past_due`, `billing.upgrade_started`, `billing.downgrade_scheduled`, `billing.downgrade_applied`, `billing.cancel_scheduled`, `billing.subscription_cancelled`, `billing.scheduled_change_undone`, `billing.checkout_expired`, `billing.refund_*`. Webhook-driven changes are attributed to `provider:razorpay`, cycle changes to `system:billing-cycle`.

## 7. API

| Method | Path | Who |
|---|---|---|
| GET | `/billing/plans`, `/billing/states` | public |
| GET | `/billing/summary`, `/billing/invoices`, `/billing/invoices/{id}`, `/billing/profile` | any member |
| PUT | `/billing/profile` | owner |
| POST | `/billing/subscribe`, `/billing/preview`, `/billing/change`, `/billing/cancel`, `/billing/resume`, `/billing/invoices/{id}/pay`, `/billing/payments/confirm` | owner |
| POST | `/billing/webhooks/razorpay` | Razorpay (signature) |

## 8. Configuration

| Env var | Default | Purpose |
|---|---|---|
| `BILLING_PROVIDER` | `auto` | `auto`, `razorpay` or `mock` |
| `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` | unset | API keys (`rzp_test_…` for test mode) |
| `RAZORPAY_WEBHOOK_SECRET` | unset | Webhook signing secret |
| `BILLING_SUPPLIER_NAME` / `BILLING_SUPPLIER_GSTIN` / `BILLING_SUPPLIER_ADDRESS` | development placeholders | Printed on invoices; production refuses the placeholder GSTIN |
| `BILLING_INVOICE_PREFIX` | `TW` | Invoice and credit-note series prefix |
| `BILLING_GRACE_DAYS` | `3` | Default grace period (admins can override in platform settings) |
| `BILLING_TRIAL_DAYS` | `14` | Upper bound on trial length |
| `BILLING_REFUND_DUAL_CONTROL_INR` | `10000` | Default maker-checker threshold for refunds |

## 9. Tests

`tests/test_billing.py` (catalogue parity, limits and 402s, AI tool path, profile/GSTIN, checkout → GST invoice, IGST and export, sequential numbering, signature tampering and declines, tenant isolation, trial → conversion → dunning, AutoPay renewal success and failure, cancel/resume, prorated upgrade, interval change, scheduled downgrade, non-destructive downgrade, checkout switch, webhooks with idempotency and amount checks) and `tests/test_billing_units.py` (GST maths and rounding, GSTIN check digit, financial year boundary in IST, calendar month/leap-year arithmetic, Razorpay adapter requests, recurring, refunds, errors and webhook signatures, production config guard). All offline.

## 10. Open items

* Razorpay Subscriptions / e-mandate registration flow (UPI AutoPay mandate creation with `recurring: 1` and token expiry handling) to be verified end to end in Razorpay test mode with a merchant account; the adapter currently debits saved tokens returned by checkout.
* Pre-debit notifications 24 h before mandate debits (RBI e-mandate rule) — needs the notification service (M17).
* Tax advisor review; e-invoicing (IRN) if turnover crosses the threshold.
* Stripe (or Razorpay International) adapter for non-INR card acceptance.
