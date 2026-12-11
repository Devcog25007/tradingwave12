"use client";
import { useState } from "react";
import { PlayCircle, Undo2 } from "lucide-react";
import { api, type Invoice, type Refund, type Subscription } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { d, dt } from "@/lib/format";
import { PLANS, money, planName } from "@/lib/plans";
import { Badge, Card, Empty, ErrorBox, Field, Loading, PageHeader, Skeleton, Stat, Tabs } from "@/components/ui";
import { ReasonDialog } from "@/components/admin/ReasonDialog";

type Tab = "subscriptions" | "invoices" | "refunds" | "webhooks";
const SUB_TONE: Record<string, "up" | "accent" | "down" | "warn" | "neutral"> = { active: "up", trialing: "accent", past_due: "down", pending: "warn", cancelled: "neutral" };
const REFUND_TONE: Record<Refund["status"], "up" | "warn" | "down" | "neutral"> = { processed: "up", processing: "warn", pending_approval: "warn", failed: "down", rejected: "neutral" };

export default function AdminBilling() {
  const ov = useAsync(() => api.admin.billingOverview());
  const [tab, setTab] = useState<Tab>("subscriptions");
  const [cycle, setCycle] = useState(false);
  const [cycleResult, setCycleResult] = useState<string | null>(null);
  const o = ov.data;
  const mixTotal = o ? Object.values(o.plan_mix).reduce((a, b) => a + b, 0) || 1 : 1;
  return (
    <>
      <PageHeader eyebrow="Admin" title="Subscriptions & billing" subtitle="Amounts in INR before GST unless marked. MRR counts paying subscriptions only (trials excluded; yearly plans divided by 12)."
        actions={<button className="btn-ghost" onClick={() => setCycle(true)}><PlayCircle size={15} /> Run billing cycle</button>} />
      {cycleResult && <div role="status" className="mb-4 rounded-xl border border-up/40 bg-up/10 px-4 py-2 text-sm">{cycleResult}</div>}
      {ov.error ? <ErrorBox message={ov.error} onRetry={ov.reload} /> : !o ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[92px] rounded-2xl" />)}</div>
      ) : (<>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="MRR" value={money(o.mrr_minor)} sub={`ARR ${money(o.arr_minor)}${o.mrr_by_currency.USD ? ` · USD ${money(o.mrr_by_currency.USD, "USD")}` : ""}`} />
          <Stat label="Paying" value={o.paying_subscriptions} sub={`${o.status_counts.trialing ?? 0} trialing · ${o.past_due} past due`} />
          <Stat label="Collected, 30 days" value={money(o.last_30_days.collected_minor)} sub={`Taxable ${money(o.last_30_days.taxable_minor)} · GST ${money(o.last_30_days.gst_minor)}`} />
          <Stat label="Refunded, 30 days" value={money(o.last_30_days.refunded_minor)} sub={`${o.refunds_awaiting_approval} awaiting approval · outstanding ${money(o.outstanding_minor)}`} />
        </div>
        <Card className="mt-4" title="Plan mix" action={<span className="text-xs text-subtle">{o.organisations.toLocaleString("en-IN")} workspaces · provider {o.provider.name} ({o.provider.mode})</span>}>
          <div className="flex h-3 overflow-hidden rounded-full bg-raised" aria-hidden>
            {PLANS.map((p, i) => <div key={p.code} style={{ width: `${(100 * (o.plan_mix[p.code] ?? 0)) / mixTotal}%` }} className={["bg-subtle/50", "bg-accent", "bg-accent2", "bg-warn"][i]} />)}
          </div>
          <ul className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm">
            {PLANS.map((p, i) => <li key={p.code} className="flex items-center gap-2"><span className={`h-2 w-2 rounded-full ${["bg-subtle/50", "bg-accent", "bg-accent2", "bg-warn"][i]}`} />{p.name}<span className="num text-muted">{o.plan_mix[p.code] ?? 0}</span></li>)}
          </ul>
          {Object.keys(o.last_30_days.churned).length > 0 && <p className="mt-3 text-xs text-muted">Ended in 30 days: {Object.entries(o.last_30_days.churned).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ")}</p>}
        </Card>
      </>)}
      <div className="mt-6">
        <Tabs label="Billing records" value={tab} onChange={setTab} items={[{ id: "subscriptions", label: "Subscriptions" }, { id: "invoices", label: "Invoices" }, { id: "refunds", label: "Refunds" }, { id: "webhooks", label: "Webhooks" }]} />
        <div className="mt-4">
          {tab === "subscriptions" && <Subscriptions onChange={ov.reload} />}
          {tab === "invoices" && <Invoices onChange={ov.reload} />}
          {tab === "refunds" && <Refunds onChange={ov.reload} />}
          {tab === "webhooks" && <Webhooks />}
        </div>
      </div>
      <ReasonDialog open={cycle} title="Run the billing cycle now?" confirmLabel="Run cycle" onClose={() => setCycle(false)}
        description="Issues renewal and trial-conversion invoices, charges AutoPay mandates, moves unpaid subscriptions past their grace period to Free and expires abandoned checkouts. Safe to run more than once."
        onConfirm={async (r) => { const out = await api.admin.runCycle(r); setCycleResult(`Cycle ran at ${dt(out.ran_at)}: ${Object.entries(out.result).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(", ") || "nothing due"}.`); ov.reload(); }} />
    </>
  );
}

function Subscriptions({ onChange }: { onChange: () => void }) {
  const [status, setStatus] = useState("");
  const rows = useAsync(() => api.admin.subscriptions({ status }), [status]);
  const [target, setTarget] = useState<Subscription | null>(null);
  const [immediate, setImmediate] = useState(false);
  return (
    <Card>
      <div className="mb-3 flex justify-end">
        <label className="sr-only" htmlFor="ss">Status</label>
        <select id="ss" className="input h-9 w-44" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option>{["active", "trialing", "past_due", "pending", "cancelled"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
        </select>
      </div>
      {rows.loading ? <Loading /> : rows.error ? <ErrorBox message={rows.error} /> : !rows.data?.length ? <Empty title="No subscriptions" /> : (
        <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[860px]">
          <thead><tr><th>Workspace</th><th>Owner</th><th>Plan</th><th>Status</th><th>Period end</th><th>AutoPay</th><th /></tr></thead>
          <tbody>{rows.data.map((s) => (
            <tr key={s.id}>
              <td className="font-medium">{s.org_name}</td><td className="text-xs text-muted">{s.owner_email}</td>
              <td>{planName(s.plan_code)} <span className="text-xs text-subtle">{s.interval}ly</span>{s.pending_plan_code && <span className="text-xs text-warn"> → {planName(s.pending_plan_code)}</span>}</td>
              <td><Badge tone={SUB_TONE[s.status] ?? "neutral"}>{s.status.replace("_", " ")}</Badge>{s.cancel_at_period_end && <span className="ml-1 text-[11px] text-warn">ends</span>}</td>
              <td className="text-xs text-muted">{d(s.current_period_end ?? s.ended_at)}</td>
              <td className="text-xs">{s.autopay ? "Yes" : "No"}</td>
              <td className="text-right">{["active", "trialing", "past_due"].includes(s.status) && <button className="btn-ghost h-7 px-2 text-xs" onClick={() => { setImmediate(false); setTarget(s); }}>Cancel</button>}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      <ReasonDialog open={!!target} title={`Cancel ${target?.org_name ?? ""}'s subscription?`} danger confirmLabel="Cancel subscription" onClose={() => setTarget(null)}
        onConfirm={async (r) => { await api.admin.cancelSubscription(target!.id, r, immediate); rows.reload(); onChange(); }}>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={immediate} onChange={(e) => setImmediate(e.target.checked)} /> End now instead of at period end (no automatic refund)</label>
      </ReasonDialog>
    </Card>
  );
}

function Invoices({ onChange }: { onChange: () => void }) {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const rows = useAsync(() => api.admin.invoices({ q, status }), [q, status]);
  const [target, setTarget] = useState<Invoice | null>(null);
  const [amount, setAmount] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  return (
    <Card>
      <div className="mb-3 flex flex-wrap gap-2">
        <label className="sr-only" htmlFor="iq">Search invoices</label>
        <input id="iq" className="input h-9 max-w-xs" placeholder="Invoice no., order or payment id" value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="sr-only" htmlFor="is">Status</label>
        <select id="is" className="input h-9 w-44" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option>{["paid", "open", "partially_refunded", "refunded"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
        </select>
      </div>
      {msg && <div role="status" className="mb-3 rounded-xl border border-line bg-raised/60 px-3 py-2 text-sm">{msg}</div>}
      {rows.loading ? <Loading /> : rows.error ? <ErrorBox message={rows.error} /> : !rows.data?.length ? <Empty title="No invoices" /> : (
        <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[900px]">
          <thead><tr><th>Invoice</th><th>Workspace</th><th>Plan</th><th className="!text-right">Taxable</th><th className="!text-right">GST</th><th className="!text-right">Total</th><th>Status</th><th>Date</th><th /></tr></thead>
          <tbody>{rows.data.map((i) => (
            <tr key={i.id}>
              <td className="num text-xs">{i.invoice_no ?? "—"}</td><td className="text-xs">{i.org_name}</td>
              <td className="text-xs">{planName(i.plan_code)} · {i.kind.replace("_", " ")}</td>
              <td className="num text-right text-xs">{money(i.taxable_minor, i.currency, 2)}</td>
              <td className="num text-right text-xs">{money(i.tax_minor, i.currency, 2)}</td>
              <td className="num text-right">{money(i.total_minor, i.currency, 2)}</td>
              <td><Badge tone={i.status === "paid" ? "up" : i.status === "open" ? "warn" : "neutral"}>{i.status.replace("_", " ")}</Badge></td>
              <td className="text-xs text-muted">{d(i.paid_at ?? i.created_at)}</td>
              <td className="text-right">{(i.refundable_minor ?? 0) > 0 && <button className="btn-ghost h-7 px-2 text-xs" onClick={() => { setAmount(""); setTarget(i); }}><Undo2 size={12} /> Refund</button>}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      <ReasonDialog open={!!target} title={`Refund ${target?.invoice_no ?? ""}`} confirmLabel="Request refund" onClose={() => setTarget(null)}
        description={target && <>Refundable: <strong className="num">{money(target.refundable_minor ?? 0, target.currency, 2)}</strong>. Refunds above the dual-control threshold wait for a second admin. A credit note is issued when the refund is processed.</>}
        onConfirm={async (r) => {
          const minor = amount ? Math.round(Number(amount) * 100) : undefined;
          const out = await api.admin.refund(target!.id, r, minor);
          setMsg(out.status === "pending_approval" ? `Refund of ${money(out.amount_minor, out.currency, 2)} is waiting for a second admin's approval.` : `Refund ${out.status}${out.credit_note_no ? `, credit note ${out.credit_note_no}` : ""}.`);
          rows.reload(); onChange();
        }}>
        <Field label={`Amount in ${target?.currency ?? "INR"} (leave empty for the full refundable amount)`} htmlFor="ramt">
          <input id="ramt" className="input num" inputMode="decimal" placeholder="e.g. 1178.82" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^0-9.]/g, ""))} />
        </Field>
      </ReasonDialog>
    </Card>
  );
}

function Refunds({ onChange }: { onChange: () => void }) {
  const rows = useAsync(() => api.admin.refunds());
  const [decide, setDecide] = useState<{ r: Refund; approve: boolean } | null>(null);
  return (
    <Card>
      {rows.loading ? <Loading /> : rows.error ? <ErrorBox message={rows.error} /> : !rows.data?.length ? <Empty title="No refunds yet" /> : (
        <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[900px]">
          <thead><tr><th>Invoice</th><th className="!text-right">Amount</th><th>Reason</th><th>Status</th><th>Requested by</th><th>Approved by</th><th>Credit note</th><th /></tr></thead>
          <tbody>{rows.data.map((r) => (
            <tr key={r.id}>
              <td className="num text-xs">{r.invoice_no}</td><td className="num text-right">{money(r.amount_minor, r.currency, 2)}</td>
              <td className="max-w-[220px] truncate text-xs text-muted" title={r.reason}>{r.reason}</td>
              <td><Badge tone={REFUND_TONE[r.status]}>{r.status.replace("_", " ")}</Badge></td>
              <td className="text-xs">{r.requested_by}</td><td className="text-xs">{r.approved_by ?? "—"}</td>
              <td className="num text-xs">{r.credit_note_no ?? "—"}</td>
              <td className="text-right">{r.status === "pending_approval" && <span className="inline-flex gap-1">
                <button className="btn-primary h-7 px-2 text-xs" onClick={() => setDecide({ r, approve: true })}>Approve</button>
                <button className="btn-ghost h-7 px-2 text-xs" onClick={() => setDecide({ r, approve: false })}>Reject</button></span>}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      <ReasonDialog open={!!decide} title={decide?.approve ? "Approve refund" : "Reject refund"} danger={!decide?.approve} confirmLabel={decide?.approve ? "Approve and refund" : "Reject"}
        onClose={() => setDecide(null)} description={decide && <>{money(decide.r.amount_minor, decide.r.currency, 2)} on {decide.r.invoice_no}, requested by {decide.r.requested_by}. The requester can&apos;t approve their own refund.</>}
        onConfirm={async (reason) => { await api.admin.decideRefund(decide!.r.id, decide!.approve, reason); rows.reload(); onChange(); }} />
    </Card>
  );
}

function Webhooks() {
  const rows = useAsync(() => api.admin.webhooks());
  return (
    <Card>
      {rows.loading ? <Loading /> : rows.error ? <ErrorBox message={rows.error} /> : !rows.data?.length ? <Empty title="No webhook events received" hint="Razorpay events appear here after their signature is verified." /> : (
        <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[760px]">
          <thead><tr><th>Received</th><th>Event</th><th>Event id</th><th>Result</th><th>Detail</th></tr></thead>
          <tbody>{rows.data.map((w) => (
            <tr key={w.id}><td className="text-xs text-muted">{dt(w.received_at)}</td><td className="num text-xs">{w.event_type}</td><td className="num text-xs text-subtle">{w.event_id}</td>
              <td><Badge tone={w.status === "processed" ? "up" : w.status === "failed" ? "down" : "neutral"}>{w.status}</Badge></td><td className="text-xs text-muted">{w.detail}</td></tr>
          ))}</tbody>
        </table></div>
      )}
    </Card>
  );
}
