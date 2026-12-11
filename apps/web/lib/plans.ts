import catalogue from "./plans.json";
import type { Currency, Feature, Interval, PlanInfo } from "./api";

/** Published plan catalogue (prices in minor units, excluding GST). Kept identical to the API by a backend test. */
export const PLANS = catalogue.plans as PlanInfo[];
export const FEATURE_LABELS = catalogue.features as Record<Feature, string>;
export const GST_RATE = catalogue.gst_rate_pct / 100;
export const FEATURE_ORDER: Feature[] = ["strategies", "backtests_per_day", "paper_deployments", "ai_requests_per_day", "broker_accounts", "live_deployments"];

export const planName = (code: string | null | undefined) => PLANS.find((p) => p.code === code)?.name ?? code ?? "—";

export function money(minor: number | null | undefined, currency: Currency | string = "INR", digits?: number) {
  if (minor === null || minor === undefined || Number.isNaN(minor)) return "—";
  const v = minor / 100;
  const d = digits ?? (Number.isInteger(v) ? 0 : 2);
  return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
    style: "currency", currency, minimumFractionDigits: d, maximumFractionDigits: d,
  }).format(v);
}

export function price(plan: PlanInfo, interval: Interval, currency: Currency) {
  return plan.prices[currency]?.[interval] ?? 0;
}

/** Monthly-equivalent price for a yearly plan, rounded to the rupee/dollar. */
export const perMonth = (yearMinor: number) => Math.round(yearMinor / 12 / 100) * 100;

export const withGst = (minor: number) => Math.round(minor * (1 + GST_RATE));

export const limitText = (v: number | null | undefined) => (v === null || v === undefined ? "Unlimited" : v.toLocaleString("en-IN"));

export const intervalLabel = (i: Interval) => (i === "month" ? "Monthly" : "Yearly");
