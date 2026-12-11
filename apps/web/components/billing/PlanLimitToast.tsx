"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpRight, Gauge, X } from "lucide-react";
import type { PlanLimitDetail } from "@/lib/api";
import { planName } from "@/lib/plans";

/** Global upsell state: any API call that hits a plan limit (HTTP 402) raises this card with the upgrade path. */
export function PlanLimitToast() {
  const [d, setD] = useState<PlanLimitDetail | null>(null);
  useEffect(() => {
    const on = (e: Event) => setD((e as CustomEvent<PlanLimitDetail>).detail);
    window.addEventListener("tw:plan-limit", on);
    return () => window.removeEventListener("tw:plan-limit", on);
  }, []);
  if (!d) return null;
  return (
    <div role="status" aria-live="polite" className="fixed bottom-5 right-5 z-50 w-[min(420px,calc(100vw-2.5rem))] rounded-2xl border border-accent/40 bg-surface p-4 shadow-glass">
      <div className="flex items-start gap-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-accent/10 text-accent"><Gauge size={17} /></div>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold">Plan limit reached</div>
          <p className="mt-1 text-xs leading-relaxed text-muted">{d.message}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {d.upgrade_to && (
              <Link href={`/app/billing?plan=${d.upgrade_to}`} onClick={() => setD(null)} className="btn-primary h-8 px-3 text-xs">
                Upgrade to {planName(d.upgrade_to)} <ArrowUpRight size={13} />
              </Link>
            )}
            <Link href="/app/billing" onClick={() => setD(null)} className="btn-ghost h-8 px-3 text-xs">See usage</Link>
          </div>
        </div>
        <button className="btn-ghost h-7 w-7 !p-0" aria-label="Dismiss" onClick={() => setD(null)}><X size={13} /></button>
      </div>
    </div>
  );
}
