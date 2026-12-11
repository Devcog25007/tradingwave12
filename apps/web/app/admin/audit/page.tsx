"use client";
import { Fragment, useState } from "react";
import { ChevronDown, ChevronRight, Search, ShieldCheck, ShieldX } from "lucide-react";
import { api, errMsg, type AuditEntry } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt } from "@/lib/format";
import { Card, Empty, ErrorBox, Field, Loading, PageHeader, Stat } from "@/components/ui";

type Filters = { actor: string; action: string; entity: string; org_id: string; since: string; until: string };
const EMPTY: Filters = { actor: "", action: "", entity: "", org_id: "", since: "", until: "" };
const PRESETS = [["All", ""], ["Admin", "admin."], ["Sign-in", "auth."], ["Billing", "billing."], ["Brokers", "broker."], ["WaveAI", "ai."], ["Live gate", "live."]];

const toIso = (v: string, end = false) => (v ? new Date(`${v}T${end ? "23:59:59" : "00:00:00"}+05:30`).toISOString() : undefined);

export default function AdminAudit() {
  const sec = useAsync(() => api.admin.security());
  const [draft, setDraft] = useState<Filters>(EMPTY);
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const params = (f: Filters, before?: number) => ({ actor: f.actor || undefined, action: f.action || undefined, entity: f.entity || undefined,
    org_id: f.org_id || undefined, since: toIso(f.since), until: toIso(f.until, true), before_seq: before, limit: 100 });
  const log = useAsync(async () => { const r = await api.admin.audit(params(filters)); setRows(r.items); setNext(r.next_before_seq); return r; }, [filters]);
  const [verify, setVerify] = useState<{ ok: boolean; length: number; broken_at?: number; verified_at: string } | null>(null);
  const [vErr, setVErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof Filters) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft((d) => ({ ...d, [k]: e.target.value }));
  const s = sec.data;

  return (
    <>
      <PageHeader eyebrow="Admin" title="Security & audit" subtitle="Append-only, hash-chained record of every security, billing, trading and admin event."
        actions={<button className="btn-primary" disabled={busy} onClick={async () => { setBusy(true); setVErr(null); try { setVerify(await api.admin.verifyAudit()); } catch (e) { setVErr(errMsg(e)); } finally { setBusy(false); } }}>
          <ShieldCheck size={15} /> {busy ? "Verifying…" : "Verify chain"}
        </button>} />
      {verify && (
        <div role="status" className={`mb-4 flex items-center gap-3 rounded-xl border px-4 py-3 text-sm ${verify.ok ? "border-up/40 bg-up/10" : "border-down/40 bg-down/10"}`}>
          {verify.ok ? <ShieldCheck size={16} className="text-up" /> : <ShieldX size={16} className="text-down" />}
          {verify.ok ? <>Chain intact: <span className="num">{verify.length.toLocaleString("en-IN")}</span> entries verified at {dt(verify.verified_at)}.</>
            : <>Integrity check failed at entry <span className="num">#{verify.broken_at}</span> after {verify.length} valid entries. Treat as a security incident.</>}
        </div>
      )}
      {vErr && <div className="mb-4"><ErrorBox message={vErr} /></div>}

      {sec.error ? <ErrorBox message={sec.error} onRetry={sec.reload} /> : s && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Sign-ins, 24h" value={s.logins} sub={`${s.failed_logins} failed · ${s.mfa_failures} MFA failures`} tone={s.failed_logins > 20 ? "down" : undefined} />
          <Stat label="MFA adoption" value={`${s.users.total ? Math.round((100 * s.users.mfa_enrolled) / s.users.total) : 0}%`} sub={`${s.users.mfa_enrolled} of ${s.users.total} users`} />
          <Stat label="Admins" value={s.users.admins} sub={s.users.admins_without_mfa ? `${s.users.admins_without_mfa} without MFA` : "All with MFA"} tone={s.users.admins_without_mfa ? "down" : undefined} />
          <Stat label="Admin actions, 24h" value={s.admin_actions} sub={`${s.denied_ai_tools} denied AI tools · ${s.live_gate_hits} live-gate hits · ${s.users.suspended} suspended`} />
        </div>
      )}
      {s && (s.top_failed_emails.length > 0 || s.top_failed_ips.length > 0) && (
        <Card className="mt-4" title="Failed sign-ins, last 24 hours">
          <div className="grid gap-4 text-sm md:grid-cols-2">
            <ul className="space-y-1">{s.top_failed_emails.map((x) => <li key={x.email} className="flex justify-between"><span className="truncate">{x.email}</span><span className="num text-muted">{x.count}</span></li>)}</ul>
            <ul className="space-y-1">{s.top_failed_ips.map((x) => <li key={x.ip} className="flex justify-between"><span className="num">{x.ip}</span><span className="num text-muted">{x.count}</span></li>)}</ul>
          </div>
        </Card>
      )}

      <Card className="mt-4" title="Search the audit log">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); setFilters(draft); }}>
          <div className="flex flex-wrap gap-1.5">
            {PRESETS.map(([l, v]) => <button key={l} type="button" onClick={() => { const f = { ...draft, action: v }; setDraft(f); setFilters(f); }}
              className={`chip ${draft.action === v ? "border-accent/60 text-accent" : ""}`}>{l}</button>)}
          </div>
          <div className="grid gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Field label="Actor email" htmlFor="f-actor"><input id="f-actor" className="input h-9" value={draft.actor} onChange={set("actor")} placeholder="name@domain" /></Field>
            <Field label="Action prefix" htmlFor="f-action"><input id="f-action" className="input num h-9" value={draft.action} onChange={set("action")} placeholder="billing.refund" /></Field>
            <Field label="Entity" htmlFor="f-entity"><input id="f-entity" className="input h-9" value={draft.entity} onChange={set("entity")} placeholder="invoice" /></Field>
            <Field label="Organisation id" htmlFor="f-org"><input id="f-org" className="input num h-9" value={draft.org_id} onChange={set("org_id")} /></Field>
            <Field label="From (IST)" htmlFor="f-since"><input id="f-since" type="date" className="input h-9" value={draft.since} onChange={set("since")} /></Field>
            <Field label="To (IST)" htmlFor="f-until"><input id="f-until" type="date" className="input h-9" value={draft.until} onChange={set("until")} /></Field>
          </div>
          <div className="flex gap-2">
            <button className="btn-primary h-9"><Search size={14} /> Search</button>
            <button type="button" className="btn-ghost h-9" onClick={() => { setDraft(EMPTY); setFilters(EMPTY); }}>Clear</button>
          </div>
        </form>
        <div className="mt-4">
          {log.loading && !rows.length ? <Loading /> : log.error ? <ErrorBox message={log.error} onRetry={log.reload} /> : !rows.length ? <Empty title="No matching events" /> : (
            <div className="-mx-5 overflow-x-auto">
              <table className="table-tw min-w-[860px]">
                <thead><tr><th /><th>#</th><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>IP</th><th>Hash</th></tr></thead>
                <tbody>{rows.map((a) => {
                  const k = String(a.id);
                  return (<Fragment key={k}>
                    <tr className="cursor-pointer text-xs hover:bg-raised/50" onClick={() => setOpen(open === k ? null : k)}>
                      <td>{open === k ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</td>
                      <td className="num text-subtle">{k}</td>
                      <td className="num whitespace-nowrap text-muted">{dt(a.ts)}</td>
                      <td>{String(a.actor ?? "—")}</td>
                      <td className="num font-medium">{a.action}</td>
                      <td className="text-muted">{String(a.target ?? "—")}</td>
                      <td className="num text-subtle">{String(a.ip ?? "—")}</td>
                      <td className="num text-subtle" title={a.hash}>{a.hash ? `${a.hash.slice(0, 12)}…` : "—"}</td>
                    </tr>
                    {open === k && <tr><td colSpan={8} className="!whitespace-pre-wrap bg-raised/40"><pre className="num max-h-64 overflow-auto text-[11px] leading-relaxed">{JSON.stringify(a.data, null, 2)}</pre></td></tr>}
                  </Fragment>);
                })}</tbody>
              </table>
            </div>
          )}
          {next && <div className="mt-3 text-center"><button className="btn-ghost" onClick={async () => { const r = await api.admin.audit(params(filters, next)); setRows((x) => [...x, ...r.items]); setNext(r.next_before_seq); }}>Load older</button></div>}
        </div>
      </Card>
    </>
  );
}
