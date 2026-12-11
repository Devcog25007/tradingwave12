"use client";
import Link from "next/link";
import { useState } from "react";
import { Check } from "lucide-react";
import type { Currency, Interval } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { FEATURE_LABELS, FEATURE_ORDER, PLANS, limitText, money, perMonth, price, withGst } from "@/lib/plans";
import { cn } from "@/lib/format";
import { Tabs } from "@/components/ui";

export function PricingPlans({ compact = false }: { compact?: boolean }) {
  const [interval, setInterval] = useState<Interval>("month");
  const [currency, setCurrency] = useState<Currency>("INR");
  const { status } = useAuth();
  const authed = status === "authed" || status === "offline";

  const href = (code: string) => (authed ? `/app/billing?plan=${code}&interval=${interval}` : `/signup?plan=${code}`);

  return (
    <div>
      <div className="flex flex-wrap items-center justify-center gap-3">
        <Tabs label="Billing interval" value={interval} onChange={setInterval}
          items={[{ id: "month", label: "Monthly" }, { id: "year", label: <>Yearly <span className="text-[10px] text-accent">2 months free</span></> }]} />
        {!compact && <Tabs label="Currency" value={currency} onChange={setCurrency} items={[{ id: "INR", label: "₹ INR" }, { id: "USD", label: "$ USD" }]} />}
      </div>
      <div className="mt-10 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {PLANS.map((p) => {
          const amount = price(p, interval, currency);
          const monthly = interval === "year" ? perMonth(amount) : amount;
          const hot = p.code === "pro";
          return (
            <div key={p.code} className={cn("relative flex flex-col rounded-2xl border bg-surface p-6", hot ? "border-accent/60 shadow-glow" : "border-line")}>
              {hot && <span className="absolute -top-2.5 left-6 rounded-full bg-accent px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-bg">Most popular</span>}
              <div className="text-sm font-semibold">{p.name}</div>
              <p className="mt-1 min-h-[40px] text-sm text-muted">{p.tagline}</p>
              <div className="mt-4 flex items-baseline gap-1.5">
                <span className="num text-3xl font-semibold tracking-tight">{money(monthly, currency)}</span>
                <span className="text-sm text-muted">/ month</span>
              </div>
              <div className="mt-1 min-h-[32px] text-xs text-subtle">
                {p.code === "free" ? "No card needed" : <>
                  {interval === "year" ? `${money(amount, currency)} billed yearly` : "Billed monthly"}
                  {currency === "INR" ? <> · {money(withGst(amount), "INR", 2)} incl. 18% GST</> : " · no GST outside India"}
                </>}
              </div>
              <ul className="mt-5 space-y-2 border-t border-line/60 pt-5 text-sm">
                {FEATURE_ORDER.map((f) => (
                  <li key={f} className="flex items-baseline justify-between gap-3">
                    <span className="text-muted">{FEATURE_LABELS[f]}</span><span className="num font-medium">{limitText(p.limits[f])}</span>
                  </li>
                ))}
              </ul>
              {!compact && (
                <ul className="mt-5 flex-1 space-y-2 text-sm">
                  {p.highlights.map((h) => <li key={h} className="flex gap-2"><Check size={14} className="mt-0.5 shrink-0 text-accent" />{h}</li>)}
                </ul>
              )}
              {compact && <div className="flex-1" />}
              {p.contact_sales ? (
                <a href="mailto:sales@tradingwave.in?subject=TradingWave%20Institutional" className="btn-ghost mt-6">Talk to sales</a>
              ) : (
                <Link href={href(p.code)} className={cn(hot ? "btn-primary" : "btn-ghost", "mt-6")}>
                  {p.code === "free" ? "Start free" : p.trial_days ? `Try ${p.name} free for ${p.trial_days} days` : `Choose ${p.name}`}
                </Link>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
