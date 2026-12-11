"use client";
import { useState } from "react";
import { Lock, OctagonX, ShieldAlert } from "lucide-react";
import { api, type KillSwitchInfo, type RiskLimitsShape } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { useAuth } from "@/lib/auth";
import { cn, dt, inr } from "@/lib/format";
import { Badge, Card, ErrorBox, Field, Loading, PageHeader, Stat } from "@/components/ui";
import { ReasonDialog } from "@/components/admin/ReasonDialog";

const FIELDS: { key: keyof RiskLimitsShape; label: string; unit: string }[] = [
  { key: "max_order_value", label: "Max order value", unit: "₹" },
  { key: "max_order_qty", label: "Max order quantity", unit: "qty" },
  { key: "max_symbol_exposure", label: "Max exposure per symbol", unit: "₹" },
  { key: "max_strategy_exposure", label: "Max exposure per strategy", unit: "₹" },
  { key: "max_gross_exposure", label: "Max gross exposure", unit: "₹" },
  { key: "daily_loss_limit", label: "Daily loss limit", unit: "₹" },
  { key: "max_open_orders", label: "Max open orders", unit: "orders" },
  { key: "price_band_pct", label: "Price band", unit: "%" },
  { key: "max_orders_per_second", label: "Orders per second (≤ 10)", unit: "/s" },
];
const SCOPES: KillSwitchInfo["scope"][] = ["platform", "org", "user", "account", "strategy", "deployment"];
const show = (f: { unit: string }, v: unknown) => (v === null || v === undefined || v === "" ? "—" : f.unit === "₹" ? inr(Number(v)) : `${v}${f.unit === "%" ? "%" : f.unit === "/s" ? "/s" : ""}`);

export default function AdminRisk() {
  const { user } = useAuth();
  const ov = useAsync(() => api.admin.riskOverview());
  const [engage, setEngage] = useState(false);
  const [scope, setScope] = useState<KillSwitchInfo["scope"]>("platform");
  const [target, setTarget] = useState("");
  const [limitsOpen, setLimitsOpen] = useState<null | { scope: "platform" | "org" }>(null);
  const [orgId, setOrgId] = useState("");
  const [vals, setVals] = useState<Record<string, string>>({});
  const [decision, setDecision] = useState<null | { ks: KillSwitchInfo; kind: "request" | "approve" | "reject" }>(null);

  const openLimits = (s: "platform" | "org", current?: Partial<RiskLimitsShape>, org = "") => {
    setVals(Object.fromEntries(FIELDS.map((f) => [f.key, current?.[f.key] !== undefined && current?.[f.key] !== null ? String(current[f.key]) : ""])));
    setOrgId(org); setLimitsOpen({ scope: s });
  };

  return (
    <>
      <PageHeader eyebrow="Admin" title="Risk & kill switch"
        subtitle="Platform and organisation risk ceilings, kill switches at every scope, and maker-checker release. Execution runs against the sandbox broker only."
        actions={<button className="btn-danger" onClick={() => { setScope("platform"); setTarget(""); setEngage(true); }}><OctagonX size={14} /> Engage kill switch</button>} />
      <div className="mb-6 flex flex-wrap items-center gap-2 rounded-xl border border-warn/40 bg-warn/10 px-4 py-2 text-sm">
        <Lock size={14} className="text-warn" /> Real-broker trading is locked: regulatory gate open, all compliance items pending legal review. Kill switches and limits below govern the sandbox OMS.
      </div>
      {ov.loading ? <Loading /> : ov.error || !ov.data ? <ErrorBox message={ov.error ?? "Unavailable"} onRetry={ov.reload} /> : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Armed deployments" value={ov.data.armed_deployments} sub={`${ov.data.sandbox_accounts} sandbox accounts`} />
            <Stat label="Working orders" value={ov.data.working_orders} sub={`${ov.data.unreconciled_orders} reconciling`} tone={ov.data.unreconciled_orders ? "down" : "neutral"} />
            <Stat label="Active kill switches" value={ov.data.active_kill_switches} sub={`${ov.data.pending_releases} awaiting second admin`} tone={ov.data.active_kill_switches ? "down" : "neutral"} />
            <Stat label="Orders, 24 h" value={Object.values(ov.data.orders_24h).reduce((a, b) => a + b, 0)} sub={`${ov.data.orders_24h.rejected ?? 0} rejected`} />
          </div>

          <Card className="mt-6" title={<span className="flex items-center gap-2"><OctagonX size={14} className="text-down" /> Kill switches</span>}>
            {!ov.data.kill_switches.length ? <p className="text-sm text-muted">No kill switch has been engaged.</p> : (
              <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[820px]">
                <thead><tr><th>Scope</th><th>Reason</th><th>Engaged</th><th>Report</th><th>Status</th><th className="!text-right">Release (maker-checker)</th></tr></thead>
                <tbody>{ov.data.kill_switches.map((k) => {
                  const mine = k.release_requested_by === user?.email;
                  return (
                    <tr key={k.id} className="text-xs">
                      <td><Badge tone={k.scope === "platform" ? "down" : "warn"}>{k.scope}</Badge>{k.target_id && <div className="num mt-0.5 text-[10px] text-subtle">{k.target_id.slice(0, 8)}</div>}</td>
                      <td className="max-w-[260px]">{k.reason}</td>
                      <td>{k.engaged_by}<div className="text-subtle">{k.engaged_by_role} · {dt(k.engaged_at)}</div></td>
                      <td className="num">{k.report.cancelled_orders ?? 0} cancelled · {k.report.disarmed_deployments ?? 0} disarmed · {k.report.elapsed_ms ?? 0} ms</td>
                      <td><Badge tone={k.status === "released" ? "neutral" : k.status === "release_pending" ? "warn" : "down"}>{k.status.replace("_", " ")}</Badge>
                        {k.release_requested_by && k.status === "release_pending" && <div className="mt-0.5 text-[10px] text-subtle">requested by {k.release_requested_by}</div>}
                        {k.released_by && <div className="mt-0.5 text-[10px] text-subtle">released by {k.released_by}</div>}</td>
                      <td className="text-right">
                        {k.status === "active" && <button className="btn-ghost h-7 px-2 text-[11px]" onClick={() => setDecision({ ks: k, kind: "request" })}>Request release</button>}
                        {k.status === "release_pending" && (mine ? <span className="text-[11px] text-muted">Needs a different admin</span> : <div className="inline-flex gap-1">
                          <button className="btn-primary h-7 px-2 text-[11px]" onClick={() => setDecision({ ks: k, kind: "approve" })}>Approve</button>
                          <button className="btn-ghost h-7 px-2 text-[11px]" onClick={() => setDecision({ ks: k, kind: "reject" })}>Keep engaged</button></div>)}
                      </td>
                    </tr>
                  );
                })}</tbody>
              </table></div>
            )}
          </Card>

          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            <Card title={<span className="flex items-center gap-2"><ShieldAlert size={14} className="text-accent" /> Platform risk limits</span>}
              action={<button className="btn-ghost h-8 px-2.5 text-xs" onClick={() => openLimits("platform", ov.data!.platform_limits)}>Change</button>}>
              <dl className="space-y-1.5 text-sm">{FIELDS.map((f) => (
                <div key={f.key} className="flex justify-between gap-3 border-b border-line/40 pb-1"><dt className="text-muted">{f.label}</dt><dd className="num">{show(f, ov.data!.platform_limits[f.key])}</dd></div>
              ))}</dl>
              <p className="mt-3 text-[11px] text-subtle">{ov.data.platform_limits_source === "default" ? "Proposed defaults (client to confirm)." : `Set by ${ov.data.platform_limits_updated_by}.`} Every user and organisation limit is merged under these ceilings; the most restrictive value applies.</p>
            </Card>
            <Card title="Organisation limits" action={<button className="btn-ghost h-8 px-2.5 text-xs" onClick={() => openLimits("org")}>Set for an organisation</button>}>
              {!ov.data.org_limits.length ? <p className="text-sm text-muted">No organisation-specific limits.</p> : (
                <ul className="space-y-3">{ov.data.org_limits.map((o) => (
                  <li key={o.org_id} className="rounded-lg border border-line/60 p-3 text-xs">
                    <div className="flex items-center justify-between"><span className="font-medium text-sm">{o.org_name ?? o.org_id}</span>
                      <button className="btn-ghost h-7 px-2 text-[11px]" onClick={() => openLimits("org", o.limits, o.org_id)}>Edit</button></div>
                    <div className="num mt-1 text-muted">{Object.entries(o.limits).map(([k, v]) => `${k}=${v}`).join(" · ") || "—"}</div>
                    <div className="mt-0.5 text-subtle">{o.updated_by} · {dt(o.updated_at)}</div>
                  </li>
                ))}</ul>
              )}
              <div className="mt-4">
                <div className="label mb-2">Rejections, last 24 h</div>
                {!Object.keys(ov.data.rejects_24h).length ? <p className="text-xs text-muted">None.</p> :
                  <ul className="flex flex-wrap gap-1.5">{Object.entries(ov.data.rejects_24h).map(([k, v]) => <li key={k}><Badge tone="down">{k.replace(/_/g, " ")} · {v}</Badge></li>)}</ul>}
              </div>
            </Card>
          </div>
        </>
      )}

      <ReasonDialog open={engage} danger title="Engage kill switch" confirmLabel="Engage" onClose={() => setEngage(false)}
        description="Cancels every working order in scope, disarms deployments in scope and blocks new orders. Releasing it later needs two different admins."
        onConfirm={async (r) => { await api.admin.engageKill({ scope, target_id: scope === "platform" ? undefined : target.trim(), reason: r }); ov.reload(); }}>
        <Field label="Scope" htmlFor="ks-scope">
          <select id="ks-scope" className="input" value={scope} onChange={(e) => setScope(e.target.value as KillSwitchInfo["scope"])}>
            {SCOPES.map((s) => <option key={s} value={s}>{s === "platform" ? "platform — halt all trading" : s}</option>)}
          </select>
        </Field>
        {scope !== "platform" && <Field label={`${scope} id`} htmlFor="ks-target"><input id="ks-target" className="input num" required value={target} onChange={(e) => setTarget(e.target.value)} placeholder="UUID" /></Field>}
      </ReasonDialog>

      <ReasonDialog open={!!limitsOpen} title={limitsOpen?.scope === "platform" ? "Platform risk limits" : "Organisation risk limits"} confirmLabel="Save limits"
        onClose={() => setLimitsOpen(null)} description="Blank fields have no limit at this layer. Values are ceilings: lower layers can only tighten them."
        onConfirm={async (r) => {
          const limits: Record<string, number> = {};
          FIELDS.forEach((f) => { if (vals[f.key]?.trim()) limits[f.key] = Number(vals[f.key]); });
          await api.admin.setRiskLimits({ scope: limitsOpen!.scope, org_id: limitsOpen!.scope === "org" ? orgId.trim() : undefined, limits, reason: r });
          ov.reload();
        }}>
        {limitsOpen?.scope === "org" && <Field label="Organisation id" htmlFor="rl-org"><input id="rl-org" className="input num" required value={orgId} onChange={(e) => setOrgId(e.target.value)} /></Field>}
        <div className="grid gap-2 sm:grid-cols-2">
          {FIELDS.map((f) => <Field key={f.key} label={`${f.label} (${f.unit})`} htmlFor={`rl-${f.key}`}><input id={`rl-${f.key}`} type="number" step="any" min={0} className={cn("input num")} value={vals[f.key] ?? ""} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></Field>)}
        </div>
      </ReasonDialog>

      <ReasonDialog open={!!decision} danger={decision?.kind === "approve"}
        title={decision?.kind === "request" ? "Request release (maker)" : decision?.kind === "approve" ? "Approve release (checker)" : "Keep kill switch engaged"}
        confirmLabel={decision?.kind === "request" ? "Request release" : decision?.kind === "approve" ? "Approve release" : "Keep engaged"}
        description={decision ? `${decision.ks.scope} kill switch: ${decision.ks.reason}` : undefined}
        onClose={() => setDecision(null)}
        onConfirm={async (r) => {
          const d = decision!;
          if (d.kind === "request") await api.admin.requestRelease(d.ks.id, r);
          else if (d.kind === "approve") await api.admin.approveRelease(d.ks.id, r);
          else await api.admin.rejectRelease(d.ks.id, r);
          ov.reload();
        }} />
    </>
  );
}
