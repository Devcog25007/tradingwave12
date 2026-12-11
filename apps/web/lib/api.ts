/* TradingWave API client — typed against /workspace CONTRACT.md (v1). */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1").replace(/\/$/, "");

/* ----------------------------- Models ----------------------------- */
export type Role = "user" | "admin" | string;
export interface User {
  id: string;
  email: string;
  full_name: string;
  mfa_enrolled: boolean;
  org_id?: string | null;
  role: Role;
  session_mfa?: boolean;
}
export interface AuthOk { access_token: string; user: User }
export interface MfaChallenge { mfa_required: true; mfa_token: string }
export type LoginResult = AuthOk | MfaChallenge;

export type Op = ">" | "<" | ">=" | "<=" | "crosses_above" | "crosses_below";
export type PriceField = "close" | "open" | "high" | "low";
export type Operand =
  | { ind: string; params: Record<string, number | string>; output?: string }
  | { value: number }
  | { price: PriceField };
export interface Condition { left: Operand; op: Op; right: Operand }
export interface ConditionGroup { side?: "long" | "short"; logic: "AND" | "OR"; conditions: Condition[] }
export interface PartialBooking { at_pct: number; qty_pct: number }
export interface StrategyDSL {
  schema_version: "1.0";
  name: string;
  timeframe: string;
  instruments: string[];
  entry: ConditionGroup & { side: "long" | "short" };
  exit: ConditionGroup;
  risk: {
    stop_loss_pct: number | null;
    target_pct: number | null;
    trailing_sl_pct: number | null;
    partial_booking: PartialBooking[];
  };
  sizing: { mode: "pct_capital" | "fixed_qty" | "fixed_amount"; value: number };
  session: { start: string; end: string; square_off: string };
}
export interface Strategy {
  id: string;
  name: string;
  folder?: string | null;
  tags: string[];
  latest_version: number;
  dsl: StrategyDSL;
  created_at: string;
  updated_at: string;
}
export interface StrategyVersion { version: number; dsl: StrategyDSL; created_at: string; [k: string]: unknown }
export interface ValidateResult { valid: boolean; errors: (string | { loc?: unknown; msg?: string })[]; preview: string }
export interface AiDraft { dsl: StrategyDSL; preview: string; needs_input: string[]; assumptions?: string[]; engine?: string; llm_used?: boolean; provider?: string | null; model?: string | null }
export interface AiProvider { rank: number; id: string; label: string; model: string; configured: boolean; no_training_attested?: boolean; state: "ready" | "cooldown" | "no_key" | "terms_blocked"; cooldown_seconds_left: number; successes: number; failures: number; last_error: string | null }
export interface AiProviders { chain: AiProvider[]; fallback: string; active: string }
/* WaveAI (Phase 8) */
export interface AiStatus {
  mode: "llm" | "rule-based"; llm_configured: boolean; active_provider: string | null; active_model: string | null;
  note: string | null; require_no_training: boolean; live_trading: false; disclaimer: string;
  limits: { requests_per_user_per_day: number; requests_per_org_per_day: number; tokens_per_org_per_day: number };
}
export interface AiToolInfo { name: string; label: string; access: "read" | "write"; requires_confirmation: boolean; description: string; params: Record<string, string> }
export interface AiAgent { id: string; name: string; tagline: string; description: string; starters: string[]; context: string[]; tools: AiToolInfo[]; can_write: boolean }
export type AiToolStatus = "executed" | "proposed" | "confirmed" | "cancelled" | "denied" | "failed" | "expired";
export interface AiToolCard {
  id: string; tool: string; label: string; access: "read" | "write" | "denied"; status: AiToolStatus; summary: string;
  args: Record<string, unknown>; agent: string; requires_confirmation: boolean; result_ref: string | null; error: string | null;
  expires_at: string | null; result: Record<string, unknown> | null;
}
export interface AiStrategyDraft {
  dsl: StrategyDSL; preview: string; valid: boolean; status: "ready" | "needs_input"; needs_input: string[];
  assumptions: string[]; errors: string[]; warnings: string[]; engine: string; provider: string | null; model: string | null; llm_note: string | null;
}
export interface AiTurn {
  id: string; agent: string; engine: string; llm_used: boolean; provider: string | null; model: string | null; reply: string;
  tool_calls: AiToolCard[]; strategy: AiStrategyDraft | null; refused: boolean; refusal_category: "advice" | "returns" | "live" | null;
  policy: { output_violations: number; input_category: string | null }; pending_confirmations: number; note: string | null; disclaimer: string;
}
export interface AiChatRequest { agent: string; message: string; history: { role: "user" | "assistant"; content: string }[]; context?: Record<string, string> }
export type AiStreamEvent =
  | { event: "meta"; data: Pick<AiTurn, "id" | "agent" | "engine" | "llm_used" | "provider" | "model" | "refused"> }
  | { event: "tool"; data: AiToolCard }
  | { event: "delta"; data: { text: string } }
  | { event: "done"; data: AiTurn };
export interface AiUsageTotals { requests: number; prompt_tokens: number; completion_tokens: number; tool_calls: number; refusals: number }
export interface AiUsage { day: string; limits: AiStatus["limits"]; user: { today: AiUsageTotals; last_30_days: AiUsageTotals }; org: { today: AiUsageTotals; last_30_days: AiUsageTotals }; by_engine_30d: Record<string, number> }

export interface IndicatorParam { name: string; type: string; default: number | string }
export interface Indicator { name: string; label: string; params: IndicatorParam[]; outputs: string[] }
export interface Instrument { symbol: string; exchange: string; segment: string; lot_size: number; tick_size: number }
export interface Bar { ts: string | number; o: number; h: number; l: number; c: number; v: number }
export type ChargesModel = "india_equity_intraday" | "india_equity_delivery" | "india_fno_futures";
export interface BacktestRequest {
  strategy_id: string; symbol: string; timeframe: string; start: string; end: string;
  capital: number; slippage_bps: number; charges_model: ChargesModel;
}
export interface BacktestMetrics {
  net_pnl: number; cagr: number; max_drawdown: number; sharpe: number; sortino: number;
  win_rate: number; profit_factor: number; expectancy: number; trades: number; total_charges: number;
}
export interface Trade {
  entry_ts: string; exit_ts: string; side: string; qty: number; entry: number; exit: number;
  pnl: number; charges: number; reason: string;
}
export interface Backtest {
  id: string;
  status: "queued" | "running" | "completed" | "done" | "failed" | string;
  strategy_id?: string;
  symbol?: string;
  timeframe?: string;
  created_at?: string;
  metrics?: BacktestMetrics | null;
  equity_curve?: { ts: string; equity: number }[];
  drawdown?: { ts: string; dd: number }[];
  trades?: Trade[];
  result_hash?: string | null;
  synthetic?: boolean;
  error?: string | null;
}
export interface PaperAccount { id: string; name: string; virtual_capital: number; cash?: number; equity?: number; created_at?: string }
export interface Deployment {
  id: string; account_id: string; strategy_id: string; symbol: string; timeframe: string;
  status: string; created_at?: string; cursor?: string | number | null;
}
export interface PaperOrder { id: string; symbol: string; side: string; qty: number; price?: number; status: string; ts?: string; created_at?: string; [k: string]: unknown }
export interface PaperPosition { symbol: string; qty: number; avg_price: number; ltp?: number; unrealized_pnl?: number; [k: string]: unknown }
export interface PaperPnl { realized: number; unrealized: number; total?: number; equity?: number; [k: string]: unknown }
export interface BrokerManifest {
  id?: string; name: string; key?: string; live_enabled: boolean;
  capabilities?: Record<string, unknown> | string[]; segments?: string[]; notes?: string; [k: string]: unknown;
}
export type BrokerAccountStatus = "linked" | "session_expired" | "auth_failed" | "unlinked";
export interface BrokerAccount {
  id: string; broker: string; broker_name: string; client_code: string; label?: string | null;
  status: BrokerAccountStatus; session_active: boolean; session_expires_at: string | null; last_auth_at: string | null;
  last_error: string | null; auto_reauth: boolean; created_at?: string | null; read_only: boolean;
  order_placement: "locked" | string; order_placement_reason?: string;
}
export interface BrokerLinkRequest {
  broker: "angelone"; client_code: string; api_key: string; pin: string;
  totp?: string | null; totp_secret?: string | null; remember_login?: boolean; label?: string | null;
}
export interface BrokerFunds { currency: string; available: number; used_margin: number; cash: number | null; collateral: number | null }
export interface BrokerPosition { symbol: string; product: string; net_qty: number; avg_price: number; ltp: number | null; pnl: number | null }
export interface BrokerHolding { symbol: string; isin?: string | null; qty: number; avg_price: number | null; ltp: number | null; pnl: number | null }
export interface AuditEntry { id: string | number; ts?: string; created_at?: string; actor?: string; action: string; target?: string; hash?: string; [k: string]: unknown }
export interface AdminStats { [k: string]: number | string }

/* Billing (Phase 10). Amounts are integers in minor units (paise / cents). */
export type Feature = "strategies" | "backtests_per_day" | "paper_deployments" | "ai_requests_per_day" | "broker_accounts" | "live_deployments";
export type Interval = "month" | "year";
export type Currency = "INR" | "USD";
export interface PlanInfo {
  code: string; name: string; rank: number; tagline: string; prices: Record<string, Record<Interval, number>>;
  limits: Record<Feature, number | null>; highlights: string[]; trial_days: number; contact_sales: boolean;
}
export interface UsageRow { feature: Feature; label: string; limit: number | null; used: number; remaining: number | null; over_limit: boolean; resets: "daily" | null }
export type SubscriptionStatus = "pending" | "trialing" | "active" | "past_due" | "cancelled" | "expired";
export interface Subscription {
  id: string; plan_code: string; interval: Interval; currency: Currency; status: SubscriptionStatus;
  current_period_start: string | null; current_period_end: string | null; trial_end: string | null; grace_until: string | null;
  cancel_at_period_end: boolean; pending_plan_code: string | null; pending_interval: Interval | null; credit_minor: number;
  autopay: boolean; provider: string; cancel_reason: string | null; created_at: string | null; ended_at: string | null;
  org_id?: string; org_name?: string | null; owner_email?: string | null;
}
export interface InvoiceLine { description: string; sac: string; amount_minor: number }
export interface Invoice {
  id: string; invoice_no: string | null; financial_year: string | null; kind: "signup" | "trial_conversion" | "renewal" | "proration";
  status: "open" | "paid" | "void" | "refunded" | "partially_refunded"; plan_code: string; interval: Interval;
  period_start: string | null; period_end: string | null; currency: Currency; lines: InvoiceLine[];
  subtotal_minor: number; credit_applied_minor: number; taxable_minor: number; cgst_minor: number; sgst_minor: number; igst_minor: number;
  tax_minor: number; total_minor: number; refunded_minor: number; tax_regime: "intra_state" | "inter_state" | "export_lut";
  sac_code: string; place_of_supply: string | null; place_of_supply_state: string | null;
  customer: Record<string, string | null>; supplier: Record<string, string | null>; provider: string; payment_id: string | null;
  payment_method: string | null; last_payment_error: string | null; created_at: string; due_at: string | null; paid_at: string | null;
  org_id?: string; org_name?: string | null; refundable_minor?: number;
}
export interface BillingProfile {
  legal_name: string; email: string; phone: string | null; gstin: string | null; address: string | null; state_code: string | null;
  state: string | null; country_code: string; currency: Currency; trial_used: boolean;
}
export interface Checkout {
  invoice_id: string; provider: "razorpay" | "mock" | string; mode: "mock" | "test" | "live"; key_id: string | null; order_id: string;
  amount_minor: number; currency: Currency; name: string; description: string; prefill: { name: string; email: string; contact: string };
}
export interface BillingSummary {
  plan: string; plan_name: string; usage: UsageRow[]; subscription: Subscription | null; open_invoice: Invoice | null;
  profile: BillingProfile | null; can_manage: boolean; checkout_enabled: boolean; provider: { name: string; mode: string; key_id: string | null };
}
export interface PlanChange {
  type: "upgrade" | "downgrade" | "trial_switch" | "cancel_trial" | "cancel"; effective_at?: string; credit_minor?: number; charge_minor?: number;
  carried_credit_minor?: number; taxable_minor?: number; tax_minor?: number; total_minor?: number; currency?: Currency;
  prorated_fraction?: number; new_period_end?: string | null;
}
export interface BillingResult { subscription: Subscription | null; checkout: Checkout | null; change?: PlanChange; invoice?: Invoice }
export interface PlanLimitDetail { code: "plan_limit"; message: string; feature: Feature; limit: number; used: number; plan: string; upgrade_to: string | null }

/* Super admin (Phase 11) */
export interface AdminUser {
  id: string; email: string; full_name: string; mfa_enrolled: boolean; org_id: string; org_name: string; role: string; org_role: string;
  is_platform_admin: boolean; is_active: boolean; status: "active" | "suspended"; plan: string | null; created_at: string | null; last_login_at: string | null;
}
export interface AdminUserDetail extends AdminUser {
  org_type: string; country_code: string; subscription: Subscription | null; usage: UsageRow[];
  broker_accounts: { broker: string; status: string; client_code: string }[]; recent_events: AuditEntry[];
}
export interface BillingOverview {
  currency: "INR"; mrr_minor: number; arr_minor: number; mrr_by_currency: Record<string, number>; paying_subscriptions: number;
  paying_by_plan: Record<string, number>; status_counts: Record<string, number>; plan_mix: Record<string, number>; organisations: number;
  last_30_days: { collected_minor: number; taxable_minor: number; gst_minor: number; refunded_minor: number; churned: Record<string, number> };
  outstanding_minor: number; past_due: number; refunds_awaiting_approval: number;
  provider: { name: string; mode: string; public_key: string | null; webhook_configured: boolean };
}
export interface Refund {
  id: string; invoice_id: string; invoice_no: string | null; org_id: string; amount_minor: number; currency: Currency; reason: string;
  status: "pending_approval" | "processing" | "processed" | "failed" | "rejected"; credit_note_no: string | null; provider_refund_id: string | null;
  requested_by: string; approved_by: string | null; error: string | null; created_at: string; decided_at: string | null;
}
export interface WebhookLog { id: string; provider: string; event_id: string; event_type: string; status: string; detail: string | null; org_id: string | null; received_at: string }
export interface FeatureFlag { key: string; label: string; description: string; default: boolean; enabled: boolean; locked: boolean; locked_reason: string | null; updated_by: string | null; updated_at: string | null }
export interface PlatformSetting { key: string; label: string; description: string; value: number; default: number; min: number; max: number; unit: string; updated_by: string | null; updated_at: string | null }
export interface FlagsResponse { flags: FeatureFlag[]; settings: PlatformSetting[] }
export interface AdminConfig {
  environment: string;
  live_trading: { enabled: false; env_value: boolean; locked: true; reason: string };
  brokers: (BrokerManifest & { id: string; status?: string; account_linking?: boolean; accounts: Record<string, number>; docs_url?: string; adapter_version?: string })[];
  broker_gateway: { client_public_ip: string; client_local_ip: string; mac_address: string; http_timeout_seconds: number; static_ip_registered: boolean; credential_key_id: string };
  payments: { provider: string; mode: string; key_id: string | null; webhook_secret_configured: boolean; details: Record<string, string>; supplier_gstin: string; invoice_prefix: string };
  ai_providers: { chain: AiProvider[]; configured: number };
  api: { prefix: string; cors_origins: string[]; rate_limit_per_minute: number; auth_rate_limit_per_minute: number; jwt_ttl_minutes: number; redis: string; admin_require_mfa: boolean };
}
export interface ServiceHealth { id: string; name: string; status: "ok" | "degraded" | "down" | "not_configured"; detail?: string; latency_ms?: number }
export interface SystemStatus {
  checked_at: string; env: string; version: string; uptime_seconds: number | null; services: ServiceHealth[];
  jobs: {
    backtests: { by_status: Record<string, number>; last_24h: Record<string, number>; p95_runtime_seconds: number | null; queued: number };
    paper_deployments: Record<string, number>; ai: { pending_confirmations: number; requests_today: number };
    broker_sessions: Record<string, number>; billing: { webhooks_24h: Record<string, number>; past_due: number; open_invoices: number };
    audit: { events: number; last_event_at: string | null };
  };
}
export interface SecuritySummary {
  window_hours: number; logins: number; failed_logins: number; mfa_failures: number; admin_actions: number; denied_ai_tools: number; live_gate_hits: number;
  top_failed_emails: { email: string; count: number }[]; top_failed_ips: { ip: string; count: number }[];
  users: { total: number; suspended: number; mfa_enrolled: number; admins: number; admins_without_mfa: number };
}
export interface AuditSearch { items: AuditEntry[]; next_before_seq: number | null }

/* Execution engine (Phase 7) — sandbox broker only; real-broker routes answer 403 (regulatory gate). */
export type OrderState = "new" | "pending_risk" | "submitted" | "open" | "partially_filled" | "filled" | "cancelled" | "rejected" | "expired";
export interface LiveGate { gate: string; ok: boolean; detail: string }
export interface SessionInfo { exchange: string; is_open: boolean; reason: string; now_ist: string; opens_at: string | null; closes_at: string | null }
export interface RiskLimitsShape {
  max_order_value: string | null; max_order_qty: number | null; max_symbol_exposure: string | null; max_strategy_exposure: string | null;
  max_gross_exposure: string | null; daily_loss_limit: string | null; max_open_orders: number | null; price_band_pct: string | null;
  max_orders_per_second: number | null; allow_market_orders: boolean;
}
export interface KillSwitchInfo {
  id: string; scope: "deployment" | "strategy" | "account" | "user" | "org" | "platform"; target_id: string | null; org_id: string | null;
  status: "active" | "release_pending" | "released"; reason: string; engaged_by: string; engaged_by_role: "user" | "admin"; engaged_at: string;
  report: { cancelled_orders?: number; pending_cancels?: number; disarmed_deployments?: number; elapsed_ms?: number };
  release_requested_by: string | null; release_requested_at: string | null; release_reason: string | null; released_by: string | null;
  released_at: string | null; release_needs: string;
}
export interface ExecutionStatus {
  mode: "sandbox"; sandbox_enabled: boolean; live_trading: false; live_message: string; gates: LiveGate[]; compliance: string;
  ops_limit_per_second: number; sessions: SessionInfo[]; sandbox_session: string; holiday_calendar: string;
  effective_limits: RiskLimitsShape; kill_switches: KillSwitchInfo[]; blocked: boolean;
}
export interface ExecAccount { id: string; kind: "sandbox" | "broker"; broker: string; label: string; status: string; starting_cash: number; sandbox: boolean; created_at: string | null }
export interface LiveDeploymentInfo {
  id: string; account_id: string; strategy_id: string; strategy_version_id: string; version_no: number; name: string; symbol: string;
  mode: "sandbox" | "live"; sandbox: boolean; algo_tag: string; status: "armed" | "disarmed" | "stopped"; status_reason: string | null;
  risk_limits: Partial<RiskLimitsShape>; created_at: string | null; armed_at: string | null; disarmed_at: string | null; stopped_at: string | null;
}
export interface OrderEventInfo { seq: number; ts: string | null; from: string | null; to: string; kind: string; detail: Record<string, unknown> }
export interface ExecutionFill { id: string; exec_id: string; order_id: string; account_id: string; deployment_id: string | null; symbol: string; side: string; qty: number; price: number; ts: string | null }
export interface LiveOrder {
  id: string; account_id: string; deployment_id: string | null; strategy_id: string | null; client_order_id: string; broker_order_id: string | null;
  symbol: string; side: "BUY" | "SELL"; qty: number; order_type: string; product: string; limit_price: number | null; trigger_price: number | null;
  algo_tag: string; source: string; state: OrderState; filled_qty: number; avg_fill_price: number | null; reject_reason: string | null;
  needs_reconcile: boolean; cancel_requested: boolean; created_at: string | null; updated_at: string | null; sandbox: boolean;
  events?: OrderEventInfo[]; executions?: ExecutionFill[]; accepted?: boolean; idempotent_replay?: boolean;
}
export interface LivePosition {
  account_id: string; symbol: string; net_qty: number; avg_price: number | null; ltp: number | null; unrealized_pnl: number | null;
  realized_pnl: number | null; realized_today: number | null; buy_qty: number; sell_qty: number;
}
export interface LimitsView { layers: Record<"platform" | "org" | "user", RiskLimitsShape | null>; effective: RiskLimitsShape; note: string }
export interface OrderTicket {
  side: "BUY" | "SELL"; qty: number; order_type: "LIMIT" | "SL"; product?: "MIS" | "CNC" | "NRML"; limit_price?: number | null; trigger_price?: number | null;
  client_order_id?: string; algo_tag?: string;
}
export interface RiskOverview {
  mode: "sandbox"; live_trading: false; platform_limits: Partial<RiskLimitsShape>; platform_limits_source: "custom" | "default"; platform_limits_updated_by: string | null;
  org_limits: { org_id: string; org_name: string | null; limits: Partial<RiskLimitsShape>; updated_by: string | null; updated_at: string | null }[];
  armed_deployments: number; sandbox_accounts: number; working_orders: number; unreconciled_orders: number;
  orders_24h: Record<string, number>; rejects_24h: Record<string, number>; kill_switches: KillSwitchInfo[]; active_kill_switches: number; pending_releases: number;
}

/* ----------------------------- Errors ----------------------------- */
export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: unknown) { super(message); }
  /** Structured detail when the API returned an object, e.g. a 402 plan limit. */
  get detail(): Record<string, unknown> | null {
    const d = this.body && typeof this.body === "object" ? (this.body as { detail?: unknown }).detail : null;
    return d && typeof d === "object" && !Array.isArray(d) ? (d as Record<string, unknown>) : null;
  }
}
export function planLimit(e: unknown): PlanLimitDetail | null {
  return e instanceof ApiError && e.status === 402 && e.detail?.code === "plan_limit" ? (e.detail as unknown as PlanLimitDetail) : null;
}
export class ApiUnreachableError extends Error {
  constructor() { super(`TradingWave API is unreachable at ${API_URL}`); }
}

/* --------------------------- Health signal ------------------------- */
type Listener = (down: boolean) => void;
const listeners = new Set<Listener>();
let apiDown = false;
export function onApiStatus(fn: Listener) { listeners.add(fn); fn(apiDown); return () => { listeners.delete(fn); }; }
function setApiDown(v: boolean) { if (v !== apiDown) { apiDown = v; listeners.forEach((l) => l(v)); } }

/* ----------------------------- Token ------------------------------ */
const TOKEN_KEY = "tw.token";
let memToken: string | null = null;
export const tokenStore = {
  get(): string | null {
    if (memToken) return memToken;
    if (typeof window === "undefined") return null;
    try { memToken = window.localStorage.getItem(TOKEN_KEY); } catch { /* storage blocked */ }
    return memToken;
  },
  set(t: string | null) {
    memToken = t;
    if (typeof window === "undefined") return;
    try { if (t) window.localStorage.setItem(TOKEN_KEY, t); else window.localStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ }
  },
};

/* ----------------------------- Core ------------------------------- */
function detailToMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
    if (Array.isArray(d)) return d.map((x) => (x && typeof x === "object" && "msg" in x ? String((x as { msg: unknown }).msg) : String(x))).join("; ");
  }
  return fallback;
}

export async function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = init.body;
  if (init.json !== undefined) { headers.set("Content-Type", "application/json"); body = JSON.stringify(init.json); }
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers, body });
  } catch {
    setApiDown(true);
    throw new ApiUnreachableError();
  }
  setApiDown(res.status >= 502 && res.status <= 504);
  const text = await res.text();
  let data: unknown = null;
  if (text) { try { data = JSON.parse(text); } catch { data = text; } }
  if (!res.ok) {
    if (res.status === 401 && typeof window !== "undefined") {
      tokenStore.set(null);
      window.dispatchEvent(new Event("tw:unauthorized"));
    }
    const err = new ApiError(res.status, detailToMessage(data, `Request failed (${res.status})`), data);
    const limit = planLimit(err);
    if (limit && typeof window !== "undefined") window.dispatchEvent(new CustomEvent("tw:plan-limit", { detail: limit }));
    throw err;
  }
  return data as T;
}

/** POST that answers with server-sent events; calls ``onEvent`` per event. Same auth / health handling as ``request``. */
export async function streamEvents<E extends { event: string; data: unknown }>(
  path: string, json: unknown, onEvent: (e: E) => void | Promise<void>, signal?: AbortSignal,
): Promise<void> {
  const headers = new Headers({ Accept: "text/event-stream", "Content-Type": "application/json" });
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { method: "POST", headers, body: JSON.stringify(json), signal });
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    setApiDown(true);
    throw new ApiUnreachableError();
  }
  setApiDown(res.status >= 502 && res.status <= 504);
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => "");
    let data: unknown = text;
    try { data = JSON.parse(text); } catch { /* not JSON */ }
    if (res.status === 401 && typeof window !== "undefined") { tokenStore.set(null); window.dispatchEvent(new Event("tw:unauthorized")); }
    throw new ApiError(res.status, detailToMessage(data, `Request failed (${res.status})`), data);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (value) buf += decoder.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      let event = "message"; const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) await onEvent({ event, data: JSON.parse(data.join("\n")) } as E);
    }
    if (done) break;
  }
}

const qs = (o: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") p.set(k, String(v)); });
  const s = p.toString();
  return s ? `?${s}` : "";
};

/* Some endpoints may return either a bare list or {items:[...]}. Normalise. */
function list<T>(x: unknown): T[] {
  if (Array.isArray(x)) return x as T[];
  if (x && typeof x === "object") {
    for (const k of ["items", "results", "data", "brokers", "users", "entries"]) {
      const v = (x as Record<string, unknown>)[k];
      if (Array.isArray(v)) return v as T[];
    }
  }
  return [];
}

/* ----------------------------- Endpoints -------------------------- */
export const api = {
  health: () => request<{ status?: string; [k: string]: unknown }>("/health"),

  auth: {
    signup: (b: { email: string; password: string; full_name: string }) => request<AuthOk>("/auth/signup", { method: "POST", json: b }),
    login: (b: { email: string; password: string }) => request<LoginResult>("/auth/login", { method: "POST", json: b }),
    mfaVerify: (b: { mfa_token: string; code: string }) => request<AuthOk>("/auth/mfa/verify", { method: "POST", json: b }),
    mfaSetup: () => request<{ secret: string; otpauth_uri: string }>("/auth/mfa/setup", { method: "POST" }),
    mfaEnable: (code: string) => request<unknown>("/auth/mfa/enable", { method: "POST", json: { code } }),
    me: () => request<User>("/auth/me"),
  },

  strategies: {
    list: async () => list<Strategy>(await request<unknown>("/strategies")),
    get: (id: string) => request<Strategy>(`/strategies/${encodeURIComponent(id)}`),
    create: (b: { name: string; folder?: string | null; tags?: string[]; dsl: StrategyDSL }) => request<Strategy>("/strategies", { method: "POST", json: b }),
    update: (id: string, b: { name?: string; folder?: string | null; tags?: string[]; dsl?: StrategyDSL }) =>
      request<Strategy>(`/strategies/${encodeURIComponent(id)}`, { method: "PUT", json: b }),
    remove: (id: string) => request<unknown>(`/strategies/${encodeURIComponent(id)}`, { method: "DELETE" }),
    duplicate: (id: string) => request<Strategy>(`/strategies/${encodeURIComponent(id)}/duplicate`, { method: "POST" }),
    versions: async (id: string) => list<StrategyVersion>(await request<unknown>(`/strategies/${encodeURIComponent(id)}/versions`)),
    validate: (dsl: unknown) => request<ValidateResult>("/strategies/validate", { method: "POST", json: { dsl } }),
  },

  ai: {
    draft: (prompt: string) => request<AiDraft>("/ai/strategy-draft", { method: "POST", json: { prompt } }),
    providers: () => request<AiProviders>("/ai/providers"),
    status: () => request<AiStatus>("/ai/status"),
    agents: async () => list<AiAgent>(await request<unknown>("/ai/agents")),
    tools: () => request<{ tools: AiToolInfo[]; hard_denied: string[]; policy: string }>("/ai/tools"),
    chat: (b: AiChatRequest) => request<AiTurn>("/ai/chat", { method: "POST", json: b }),
    chatStream: (b: AiChatRequest, onEvent: (e: AiStreamEvent) => void | Promise<void>, signal?: AbortSignal) =>
      streamEvents<AiStreamEvent>("/ai/chat/stream", b, onEvent, signal),
    propose: (tool: string, args: Record<string, unknown>, agent = "workspace") =>
      request<AiToolCard>("/ai/actions", { method: "POST", json: { tool, args, agent } }),
    confirm: (id: string) => request<AiToolCard>(`/ai/actions/${encodeURIComponent(id)}/confirm`, { method: "POST" }),
    cancel: (id: string) => request<AiToolCard>(`/ai/actions/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
    usage: () => request<AiUsage>("/ai/usage"),
  },

  indicators: async () => list<Indicator>(await request<unknown>("/indicators")),
  instruments: async (q: string) => list<Instrument>(await request<unknown>(`/instruments${qs({ q })}`)),
  bars: async (p: { symbol: string; timeframe?: string; start?: string; end?: string }) => {
    const raw = await request<unknown>(`/bars${qs(p)}`);
    const synthetic = !!(raw && typeof raw === "object" && !Array.isArray(raw) && (raw as { synthetic?: boolean }).synthetic);
    const bars = Array.isArray(raw) ? (raw as Bar[]) : list<Bar>(raw).length ? list<Bar>(raw) : ((raw as { bars?: Bar[] })?.bars ?? []);
    return { bars, synthetic: synthetic || (Array.isArray(raw) && (raw as Array<Bar & { synthetic?: boolean }>)[0]?.synthetic === true) };
  },

  backtests: {
    create: (b: BacktestRequest) => request<{ id: string; status: string }>("/backtests", { method: "POST", json: b }),
    get: (id: string) => request<Backtest>(`/backtests/${encodeURIComponent(id)}`),
    list: async (strategy_id?: string) => list<Backtest>(await request<unknown>(`/backtests${qs({ strategy_id })}`)),
  },

  paper: {
    accounts: async () => list<PaperAccount>(await request<unknown>("/paper/accounts")),
    createAccount: (b: { name: string; virtual_capital: number }) => request<PaperAccount>("/paper/accounts", { method: "POST", json: b }),
    resetAccount: (id: string) => request<unknown>(`/paper/accounts/${encodeURIComponent(id)}/reset`, { method: "POST" }),
    deployments: async () => list<Deployment>(await request<unknown>("/paper/deployments")),
    deploy: (b: { account_id: string; strategy_id: string; symbol: string; timeframe: string }) =>
      request<Deployment>("/paper/deployments", { method: "POST", json: b }),
    stop: (id: string) => request<unknown>(`/paper/deployments/${encodeURIComponent(id)}/stop`, { method: "POST" }),
    step: (id: string) => request<unknown>(`/paper/deployments/${encodeURIComponent(id)}/step`, { method: "POST" }),
    orders: async (id: string) => list<PaperOrder>(await request<unknown>(`/paper/accounts/${encodeURIComponent(id)}/orders`)),
    positions: async (id: string) => list<PaperPosition>(await request<unknown>(`/paper/accounts/${encodeURIComponent(id)}/positions`)),
    pnl: (id: string) => request<PaperPnl>(`/paper/accounts/${encodeURIComponent(id)}/pnl`),
  },

  brokers: async () => list<BrokerManifest>(await request<unknown>("/brokers")),
  brokerAccounts: {
    list: async () => list<BrokerAccount>(await request<unknown>("/brokers/accounts")),
    link: (b: BrokerLinkRequest) => request<BrokerAccount>("/brokers/accounts", { method: "POST", json: b }),
    reauth: (id: string, b: { pin?: string; totp?: string } = {}) =>
      request<BrokerAccount>(`/brokers/accounts/${encodeURIComponent(id)}/reauth`, { method: "POST", json: b }),
    unlink: (id: string) => request<unknown>(`/brokers/accounts/${encodeURIComponent(id)}`, { method: "DELETE" }),
    funds: (id: string) => request<BrokerFunds>(`/brokers/accounts/${encodeURIComponent(id)}/funds`),
    positions: async (id: string) => list<BrokerPosition>(await request<unknown>(`/brokers/accounts/${encodeURIComponent(id)}/positions`)),
    holdings: async (id: string) => list<BrokerHolding>(await request<unknown>(`/brokers/accounts/${encodeURIComponent(id)}/holdings`)),
  },

  execution: {
    status: () => request<ExecutionStatus>("/execution/status"),
    accounts: async () => list<ExecAccount>(await request<unknown>("/execution/accounts")),
    createAccount: (b: { label: string; starting_cash?: number }) => request<ExecAccount>("/execution/accounts", { method: "POST", json: { kind: "sandbox", ...b } }),
    quote: (accountId: string, symbol: string) => request<{ symbol: string; ltp: number }>(`/execution/accounts/${encodeURIComponent(accountId)}/quote${qs({ symbol })}`),
    tick: (accountId: string, b: { symbol?: string; price?: number; steps?: number } = {}) =>
      request<{ prices: Record<string, number> }>(`/execution/accounts/${encodeURIComponent(accountId)}/tick`, { method: "POST", json: b }),
    reconcile: (accountId: string) => request<{ clean: boolean; unresolved: string[]; orphans: string[]; error: string | null }>(`/execution/accounts/${encodeURIComponent(accountId)}/reconcile`, { method: "POST" }),
    deployments: async () => list<LiveDeploymentInfo>(await request<unknown>("/execution/deployments")),
    createDeployment: (b: { account_id: string; strategy_id: string; symbol: string; algo_tag?: string; confirm: string; mfa_code: string }) =>
      request<LiveDeploymentInfo>("/execution/deployments", { method: "POST", json: { mode: "sandbox", ...b } }),
    arm: (id: string, b: { confirm: string; mfa_code: string }) => request<LiveDeploymentInfo>(`/execution/deployments/${encodeURIComponent(id)}/arm`, { method: "POST", json: b }),
    disarm: (id: string) => request<LiveDeploymentInfo>(`/execution/deployments/${encodeURIComponent(id)}/disarm`, { method: "POST", json: { reason: "Disarmed from the live page" } }),
    stop: (id: string) => request<LiveDeploymentInfo & { cancelled_orders: number }>(`/execution/deployments/${encodeURIComponent(id)}/stop`, { method: "POST", json: { reason: "Stopped from the live page" } }),
    placeOrder: (deploymentId: string, b: OrderTicket) => request<LiveOrder>(`/execution/deployments/${encodeURIComponent(deploymentId)}/orders`, { method: "POST", json: b }),
    orders: async (p: { deployment_id?: string; account_id?: string; state?: string } = {}) => list<LiveOrder>(await request<unknown>(`/execution/orders${qs(p)}`)),
    order: (id: string) => request<LiveOrder>(`/execution/orders/${encodeURIComponent(id)}`),
    cancel: (id: string) => request<LiveOrder>(`/execution/orders/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
    positions: async () => list<LivePosition>(await request<unknown>("/execution/positions")),
    executions: async () => list<ExecutionFill>(await request<unknown>("/execution/executions")),
    limits: () => request<LimitsView>("/execution/risk-limits"),
    setLimits: (b: Partial<Record<keyof RiskLimitsShape, number | string | null>> & { mfa_code?: string; reason?: string }) =>
      request<LimitsView>("/execution/risk-limits", { method: "PUT", json: b }),
    killSwitches: async (include_released = false) => list<KillSwitchInfo>(await request<unknown>(`/execution/kill-switches${qs({ include_released: include_released ? "true" : undefined })}`)),
    engageKill: (b: { scope: "deployment" | "strategy" | "account" | "user"; target_id?: string; reason: string }) =>
      request<KillSwitchInfo>("/execution/kill-switches", { method: "POST", json: b }),
    emergencyStop: (reason = "Emergency stop from the live page") => request<KillSwitchInfo>("/execution/emergency-stop", { method: "POST", json: { reason } }),
    releaseKill: (id: string, mfa_code: string) => request<KillSwitchInfo>(`/execution/kill-switches/${encodeURIComponent(id)}/release`, { method: "POST", json: { mfa_code, reason: "Released by owner" } }),
  },

  audit: {
    list: async (limit = 100) => list<AuditEntry>(await request<unknown>(`/audit${qs({ limit })}`)),
    verify: () => request<{ ok: boolean; length: number }>("/audit/verify"),
  },

  billing: {
    plans: () => request<{ plans: PlanInfo[]; features: Record<Feature, string>; tax: { rate_pct: number; sac: string; note: string } }>("/billing/plans"),
    states: () => request<{ code: string; name: string }[]>("/billing/states"),
    summary: () => request<BillingSummary>("/billing/summary"),
    profile: () => request<BillingProfile>("/billing/profile"),
    saveProfile: (b: Partial<BillingProfile>) => request<BillingProfile>("/billing/profile", { method: "PUT", json: b }),
    subscribe: (b: { plan_code: string; interval: Interval; trial?: boolean }) => request<BillingResult>("/billing/subscribe", { method: "POST", json: b }),
    preview: (b: { plan_code: string; interval: Interval }) => request<PlanChange>("/billing/preview", { method: "POST", json: b }),
    change: (b: { plan_code: string; interval: Interval }) => request<BillingResult>("/billing/change", { method: "POST", json: b }),
    cancel: (immediate = false) => request<BillingResult>("/billing/cancel", { method: "POST", json: { immediate } }),
    resume: () => request<BillingResult>("/billing/resume", { method: "POST" }),
    invoices: async () => list<Invoice>(await request<unknown>("/billing/invoices")),
    invoice: (id: string) => request<Invoice>(`/billing/invoices/${encodeURIComponent(id)}`),
    payInvoice: (id: string) => request<{ checkout: Checkout }>(`/billing/invoices/${encodeURIComponent(id)}/pay`, { method: "POST" }),
    confirm: (b: { invoice_id: string; razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) =>
      request<{ status: "paid" | "processing"; invoice?: Invoice; subscription?: Subscription; message?: string }>("/billing/payments/confirm", { method: "POST", json: b }),
    mockCheckout: (b: { order_id: string; method: "upi" | "card" | "netbanking"; outcome: "captured" | "failed" }) =>
      request<{ razorpay_order_id?: string; razorpay_payment_id?: string; razorpay_signature?: string; error?: { description: string; metadata: { order_id: string; payment_id: string } } }>(
        "/billing/mock/checkout", { method: "POST", json: b }),
  },

  admin: {
    users: async (p: { q?: string; status?: string; role?: string } = {}) => list<AdminUser>(await request<unknown>(`/admin/users${qs(p)}`)),
    user: (id: string) => request<AdminUserDetail>(`/admin/users/${encodeURIComponent(id)}`),
    suspend: (id: string, reason: string) => request<AdminUser>(`/admin/users/${encodeURIComponent(id)}/suspend`, { method: "POST", json: { reason } }),
    reactivate: (id: string, reason: string) => request<AdminUser>(`/admin/users/${encodeURIComponent(id)}/reactivate`, { method: "POST", json: { reason } }),
    setRole: (id: string, role: string, reason: string) => request<AdminUser>(`/admin/users/${encodeURIComponent(id)}/role`, { method: "POST", json: { role, reason } }),
    mfaReset: (id: string, reason: string) => request<AdminUser>(`/admin/users/${encodeURIComponent(id)}/mfa-reset`, { method: "POST", json: { reason } }),
    stats: () => request<AdminStats>("/admin/stats"),
    billingOverview: () => request<BillingOverview>("/admin/billing/overview"),
    subscriptions: async (p: { status?: string; plan?: string } = {}) => list<Subscription>(await request<unknown>(`/admin/billing/subscriptions${qs(p)}`)),
    cancelSubscription: (id: string, reason: string, immediate: boolean) =>
      request<BillingResult>(`/admin/billing/subscriptions/${encodeURIComponent(id)}/cancel`, { method: "POST", json: { reason, immediate } }),
    invoices: async (p: { status?: string; q?: string } = {}) => list<Invoice>(await request<unknown>(`/admin/billing/invoices${qs(p)}`)),
    refund: (invoiceId: string, reason: string, amount_minor?: number) =>
      request<Refund>(`/admin/billing/invoices/${encodeURIComponent(invoiceId)}/refund`, { method: "POST", json: { reason, amount_minor } }),
    refunds: async (status = "") => list<Refund>(await request<unknown>(`/admin/billing/refunds${qs({ status })}`)),
    decideRefund: (id: string, approve: boolean, reason: string) =>
      request<Refund>(`/admin/billing/refunds/${encodeURIComponent(id)}/${approve ? "approve" : "reject"}`, { method: "POST", json: { reason } }),
    runCycle: (reason: string) => request<{ result: Record<string, number>; ran_at: string }>("/admin/billing/run-cycle", { method: "POST", json: { reason } }),
    webhooks: async () => list<WebhookLog>(await request<unknown>("/admin/billing/webhooks")),
    config: () => request<AdminConfig>("/admin/config"),
    flags: () => request<FlagsResponse>("/admin/flags"),
    setFlag: (key: string, enabled: boolean, reason: string) => request<FlagsResponse>(`/admin/flags/${encodeURIComponent(key)}`, { method: "PUT", json: { enabled, reason } }),
    setSetting: (key: string, value: number, reason: string) => request<FlagsResponse>(`/admin/settings/${encodeURIComponent(key)}`, { method: "PUT", json: { value, reason } }),
    system: () => request<SystemStatus>("/admin/system"),
    security: () => request<SecuritySummary>("/admin/security"),
    audit: (p: { actor?: string; action?: string; entity?: string; org_id?: string; since?: string; until?: string; before_seq?: number; limit?: number } = {}) =>
      request<AuditSearch>(`/admin/audit${qs(p)}`),
    riskOverview: () => request<RiskOverview>("/admin/risk/overview"),
    setRiskLimits: (b: { scope: "platform" | "org"; org_id?: string; limits: Partial<Record<keyof RiskLimitsShape, number | string | null>>; reason: string }) =>
      request<{ scope: string; limits: Partial<RiskLimitsShape> }>("/admin/risk/limits", { method: "PUT", json: b }),
    engageKill: (b: { scope: KillSwitchInfo["scope"]; target_id?: string; reason: string }) => request<KillSwitchInfo>("/admin/risk/kill-switches", { method: "POST", json: b }),
    requestRelease: (id: string, reason: string) => request<KillSwitchInfo>(`/admin/risk/kill-switches/${encodeURIComponent(id)}/request-release`, { method: "POST", json: { reason } }),
    approveRelease: (id: string, reason: string) => request<KillSwitchInfo>(`/admin/risk/kill-switches/${encodeURIComponent(id)}/approve-release`, { method: "POST", json: { reason } }),
    rejectRelease: (id: string, reason: string) => request<KillSwitchInfo>(`/admin/risk/kill-switches/${encodeURIComponent(id)}/reject-release`, { method: "POST", json: { reason } }),
    verifyAudit: () => request<{ ok: boolean; length: number; broken_at?: number; head?: string; verified_at: string }>("/admin/audit/verify", { method: "POST" }),
  },
};

export function errMsg(e: unknown): string {
  if (e instanceof ApiUnreachableError) return "API unreachable — start the backend or check NEXT_PUBLIC_API_URL.";
  if (e instanceof Error) return e.message;
  return "Something went wrong";
}

/* ----------------------------- DSL helpers ------------------------ */
export function emptyDsl(name = "Untitled strategy"): StrategyDSL {
  return {
    schema_version: "1.0",
    name,
    timeframe: "15m",
    instruments: ["NSE:RELIANCE"],
    entry: {
      side: "long", logic: "AND",
      conditions: [{ left: { ind: "ema", params: { period: 9 } }, op: "crosses_above", right: { ind: "ema", params: { period: 21 } } }],
    },
    exit: {
      logic: "OR",
      conditions: [{ left: { ind: "ema", params: { period: 9 } }, op: "crosses_below", right: { ind: "ema", params: { period: 21 } } }],
    },
    risk: { stop_loss_pct: 1.0, target_pct: 2.0, trailing_sl_pct: null, partial_booking: [] },
    sizing: { mode: "pct_capital", value: 10 },
    session: { start: "09:20", end: "15:10", square_off: "15:15" },
  };
}
