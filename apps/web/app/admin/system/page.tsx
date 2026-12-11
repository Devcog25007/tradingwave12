"use client";
import { useEffect } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt } from "@/lib/format";
import { Card, ErrorBox, Loading, PageHeader, Stat, StatusDot } from "@/components/ui";

const label = { ok: "Operational", degraded: "Degraded", down: "Down", not_configured: "Not configured" } as Record<string, string>;
const kv = (o: Record<string, number>) => Object.entries(o).length ? Object.entries(o).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ") : "none";

function uptime(s: number | null) {
  if (s === null) return "—";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

export default function AdminSystem() {
  const sys = useAsync(() => api.admin.system());
  const reload = sys.reload;
  useEffect(() => { const t = setInterval(reload, 30_000); return () => clearInterval(t); }, [reload]);
  const s = sys.data;
  return (
    <>
      <PageHeader eyebrow="Admin" title="System health" subtitle={s ? `Checked ${dt(s.checked_at)} · refreshes every 30 seconds` : undefined}
        actions={<button className="btn-ghost" onClick={sys.reload} disabled={sys.loading}><RefreshCw size={14} className={sys.loading ? "animate-spin" : ""} /> Refresh</button>} />
      {!s && sys.loading ? <Loading /> : sys.error || !s ? <ErrorBox message={sys.error ?? "Unavailable"} onRetry={sys.reload} /> : (<>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="API version" value={s.version} sub={`${s.env} · up ${uptime(s.uptime_seconds)}`} />
          <Stat label="Backtests queued / running" value={s.jobs.backtests.queued} sub={`p95 ${s.jobs.backtests.p95_runtime_seconds !== null ? `${s.jobs.backtests.p95_runtime_seconds.toFixed(2)} s` : "—"} (24h)`} />
          <Stat label="Paper deployments running" value={s.jobs.paper_deployments.running ?? 0} sub={`stopped ${s.jobs.paper_deployments.stopped ?? 0}`} />
          <Stat label="Audit events" value={s.jobs.audit.events.toLocaleString("en-IN")} sub={`last ${dt(s.jobs.audit.last_event_at)}`} />
        </div>
        <Card className="mt-4" title="Services">
          <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {s.services.map((x) => (
              <li key={x.id} className="flex items-start gap-3 rounded-xl border border-line/70 p-3">
                <span className="mt-1.5"><StatusDot status={x.status} /></span>
                <div className="min-w-0"><div className="text-sm font-medium">{x.name} <span className="text-xs font-normal text-muted">· {label[x.status] ?? x.status}</span></div>
                  <div className="text-xs text-muted">{x.detail ?? (x.latency_ms !== undefined ? `${x.latency_ms} ms` : "")}</div></div>
              </li>
            ))}
          </ul>
        </Card>
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <Card title="Backtest jobs">
            <dl className="grid grid-cols-[140px_1fr] gap-y-2 text-sm">
              <dt className="text-muted">All time</dt><dd className="num text-xs">{kv(s.jobs.backtests.by_status)}</dd>
              <dt className="text-muted">Last 24 hours</dt><dd className="num text-xs">{kv(s.jobs.backtests.last_24h)}</dd>
            </dl>
          </Card>
          <Card title="Other queues">
            <dl className="grid grid-cols-[180px_1fr] gap-y-2 text-sm">
              <dt className="text-muted">WaveAI confirmations</dt><dd className="num text-xs">{s.jobs.ai.pending_confirmations} pending · {s.jobs.ai.requests_today} requests today</dd>
              <dt className="text-muted">Broker sessions</dt><dd className="num text-xs">{kv(s.jobs.broker_sessions)}</dd>
              <dt className="text-muted">Billing webhooks (24h)</dt><dd className="num text-xs">{kv(s.jobs.billing.webhooks_24h)}</dd>
              <dt className="text-muted">Billing</dt><dd className="num text-xs">{s.jobs.billing.open_invoices} open invoices · {s.jobs.billing.past_due} past due</dd>
            </dl>
          </Card>
        </div>
      </>)}
    </>
  );
}
