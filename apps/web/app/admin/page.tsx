"use client";
import Link from "next/link";
import { Activity, CreditCard, OctagonAlert, ScrollText, SlidersHorizontal, Users, Wrench } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { money } from "@/lib/plans";
import { Card, ErrorBox, PageHeader, Skeleton, Stat, StatusDot } from "@/components/ui";

const sections = [
  { href: "/admin/users", icon: Users, t: "Users", d: "Search, suspend, roles, MFA resets" },
  { href: "/admin/billing", icon: CreditCard, t: "Subscriptions & billing", d: "MRR, plan mix, invoices, refunds" },
  { href: "/admin/config", icon: Wrench, t: "Brokers & APIs", d: "Adapters, gateway identity, payment and AI providers" },
  { href: "/admin/flags", icon: SlidersHorizontal, t: "Flags & settings", d: "Feature switches, grace period, refund control" },
  { href: "/admin/risk", icon: OctagonAlert, t: "Risk & kill switch", d: "Risk ceilings, kill switches, maker-checker release" },
  { href: "/admin/system", icon: Activity, t: "System health", d: "Services, queues and job counters" },
  { href: "/admin/audit", icon: ScrollText, t: "Security & audit", d: "Sign-in activity, audit search, chain verification" },
];

export default function AdminOverview() {
  const stats = useAsync(() => api.admin.stats());
  const bill = useAsync(() => api.admin.billingOverview());
  const sys = useAsync(() => api.admin.system());
  const n = (k: string) => Number(stats.data?.[k] ?? 0).toLocaleString("en-IN");
  return (
    <>
      <PageHeader eyebrow="Admin" title="Platform overview" subtitle="Live counters across users, revenue and services. Every admin action is written to the audit chain." />
      {stats.error ? <ErrorBox message={stats.error} onRetry={stats.reload} /> : stats.loading || bill.loading ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{[0, 1, 2, 3, 4, 5, 6, 7].map((i) => <Skeleton key={i} className="h-[92px] rounded-2xl" />)}</div>
      ) : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Users" value={n("users")} sub={`${n("mfa_enrolled_users")} with MFA · ${n("users_suspended")} suspended`} />
          <Stat label="MRR" value={bill.data ? money(bill.data.mrr_minor) : "—"} sub={bill.data ? `ARR ${money(bill.data.arr_minor)}` : bill.error ?? undefined} />
          <Stat label="Paying workspaces" value={bill.data?.paying_subscriptions ?? "—"} sub={bill.data ? `${bill.data.status_counts.trialing ?? 0} on trial · ${bill.data.past_due} past due` : undefined} />
          <Stat label="Collected, 30 days" value={bill.data ? money(bill.data.last_30_days.collected_minor) : "—"} sub={bill.data ? `GST ${money(bill.data.last_30_days.gst_minor)}` : undefined} />
          <Stat label="Strategies" value={n("strategies")} />
          <Stat label="Backtests" value={n("backtests")} sub={`${n("backtests_failed")} failed`} />
          <Stat label="Paper deployments running" value={n("paper_deployments_running")} sub={`${n("paper_accounts")} paper accounts`} />
          <Stat label="Audit events" value={n("audit_events")} sub="Live trading: locked" />
        </div>
      )}
      {sys.data && (
        <Card className="mt-6" title="Services" action={<Link href="/admin/system" className="text-xs text-accent hover:underline">Details</Link>}>
          <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
            {sys.data.services.map((s) => <li key={s.id} className="flex items-center gap-2"><StatusDot status={s.status} />{s.name}</li>)}
          </ul>
        </Card>
      )}
      <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {sections.map((s) => (
          <Card key={s.href} className="transition hover:border-accent/50">
            <Link href={s.href} className="flex items-center gap-3">
              <s.icon className="text-accent" size={18} />
              <div><div className="font-medium">{s.t}</div><div className="text-xs text-muted">{s.d}</div></div>
            </Link>
          </Card>
        ))}
      </div>
    </>
  );
}
