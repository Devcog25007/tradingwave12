"use client";
import Link from "next/link";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowUpRight, CalendarClock, Check, FileText, Loader2, Receipt, RotateCcw, ShieldCheck, Sparkles } from "lucide-react";
import { api, errMsg, type BillingProfile, type BillingSummary, type Checkout, type Interval, type Invoice, type PlanChange, type PlanInfo } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { d } from "@/lib/format";
import { FEATURE_ORDER, PLANS, intervalLabel, limitText, money, perMonth, planName, price } from "@/lib/plans";
import { Badge, Card, Empty, ErrorBox, Field, Loading, Meter, Modal, PageHeader, Skeleton, Tabs } from "@/components/ui";
import { CheckoutDialog } from "@/components/billing/Checkout";
import { cn } from "@/lib/format";

const STATUS: Record<string, { label: string; tone: "up" | "warn" | "down" | "accent" | "neutral" }> = {
  active: { label: "Active", tone: "up" }, trialing: { label: "Free trial", tone: "accent" }, past_due: { label: "Payment due", tone: "down" },
  pending: { label: "Awaiting payment", tone: "warn" }, cancelled: { label: "Cancelled", tone: "neutral" },
};
const INV_STATUS: Record<Invoice["status"], { label: string; tone: "up" | "warn" | "down" | "neutral" }> = {
  paid: { label: "Paid", tone: "up" }, open: { label: "Due", tone: "warn" }, void: { label: "Void", tone: "neutral" },
  refunded: { label: "Refunded", tone: "neutral" }, partially_refunded: { label: "Part refunded", tone: "neutral" },
};
const KIND: Record<Invoice["kind"], string> = { signup: "New subscription", trial_conversion: "Trial conversion", renewal: "Renewal", proration: "Plan change" };

function daysLeft(iso: string | null) {
  if (!iso) return null;
  return Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000));
}

function BillingPage() {
  const params = useSearchParams();
  const summary = useAsync(() => api.billing.summary());
  const invoices = useAsync(() => api.billing.invoices());
  const [interval, setInterval] = useState<Interval>((params.get("interval") as Interval) === "year" ? "year" : "month");
  const [target, setTarget] = useState<PlanInfo | null>(null);
  const [checkout, setCheckout] = useState<Checkout | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const reload = useCallback(() => { summary.reload(); invoices.reload(); }, [summary, invoices]);
  const s = summary.data;
  const currency = s?.profile?.currency ?? s?.subscription?.currency ?? "INR";

  useEffect(() => {
    const want = params.get("plan");
    if (want && s && !target) {
      const p = PLANS.find((x) => x.code === want);
      if (p && p.code !== "free" && p.code !== s.plan && s.can_manage) setTarget(p);
    }
  }, [params, s, target]);

  const onPaid = useCallback((r: { ok: true } | { ok: false; message: string }) => {
    setCheckout(null);
    setNotice(r.ok ? { ok: true, text: "Payment received. Your plan is updated and the tax invoice is below." } : { ok: false, text: r.message });
    reload();
  }, [reload]);
  const closeCheckout = useCallback(() => { setCheckout(null); reload(); }, [reload]);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true); setActionErr(null);
    try { await fn(); setNotice({ ok: true, text: ok }); reload(); } catch (e) { setActionErr(errMsg(e)); } finally { setBusy(false); }
  };

  if (summary.loading && !s) return <><PageHeader eyebrow="Account" title="Plan & billing" /><div className="grid gap-4 lg:grid-cols-2"><Skeleton className="h-56 rounded-2xl" /><Skeleton className="h-56 rounded-2xl" /></div></>;
  if (summary.error || !s) return <><PageHeader eyebrow="Account" title="Plan & billing" /><ErrorBox message={summary.error ?? "Billing unavailable"} onRetry={summary.reload} /></>;

  const sub = s.subscription;
  const currentPlan = PLANS.find((p) => p.code === s.plan);
  const trialDays = daysLeft(sub?.trial_end ?? null);

  return (
    <>
      <PageHeader eyebrow="Account" title="Plan & billing" subtitle="Your plan, what you have used today, and GST invoices for your organisation."
        actions={<Link href="/pricing" className="btn-ghost">Compare plans <ArrowUpRight size={14} /></Link>} />

      {notice && (
        <div role="status" className={cn("mb-4 flex items-start gap-3 rounded-xl border px-4 py-3 text-sm", notice.ok ? "border-up/40 bg-up/10" : "border-down/40 bg-down/10")}>
          {notice.ok ? <Check size={16} className="mt-0.5 text-up" /> : <AlertTriangle size={16} className="mt-0.5 text-down" />}
          <span className="flex-1">{notice.text}</span>
          <button className="text-xs text-muted hover:text-fg" onClick={() => setNotice(null)}>Dismiss</button>
        </div>
      )}
      {actionErr && <div className="mb-4"><ErrorBox message={actionErr} /></div>}

      {sub?.status === "past_due" && s.open_invoice && (
        <div role="alert" className="mb-4 flex flex-col gap-3 rounded-xl border border-down/40 bg-down/10 px-4 py-3 text-sm md:flex-row md:items-center">
          <AlertTriangle size={16} className="shrink-0 text-down" />
          <span className="flex-1">
            {money(s.open_invoice.total_minor, s.open_invoice.currency)} is due for your {planName(sub.plan_code)} plan
            {sub.grace_until && <> — your plan stays active until <strong>{d(sub.grace_until)}</strong>, then moves to Free</>}.
            {s.open_invoice.last_payment_error && <span className="block text-xs text-muted">Last attempt: {s.open_invoice.last_payment_error}</span>}
          </span>
          {s.can_manage && <button className="btn-primary" disabled={busy} onClick={() => act(async () => setCheckout((await api.billing.payInvoice(s.open_invoice!.id)).checkout), "Checkout opened.")}>Pay now</button>}
        </div>
      )}
      {sub?.cancel_at_period_end && (
        <div className="mb-4 flex flex-col gap-3 rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm md:flex-row md:items-center">
          <CalendarClock size={16} className="shrink-0 text-warn" />
          <span className="flex-1">Your {planName(sub.plan_code)} plan ends on <strong>{d(sub.current_period_end)}</strong>. Nothing is deleted; anything above the Free limits stays but can&apos;t be added to.</span>
          {s.can_manage && <button className="btn-ghost" disabled={busy} onClick={() => act(() => api.billing.resume(), "Cancellation withdrawn. Your plan renews as usual.")}><RotateCcw size={14} /> Keep my plan</button>}
        </div>
      )}
      {sub?.pending_plan_code && (
        <div className="mb-4 flex flex-col gap-3 rounded-xl border border-line bg-raised/60 px-4 py-3 text-sm md:flex-row md:items-center">
          <CalendarClock size={16} className="shrink-0 text-muted" />
          <span className="flex-1">Moving to {planName(sub.pending_plan_code)} ({intervalLabel(sub.pending_interval ?? sub.interval).toLowerCase()}) on {d(sub.current_period_end)}.</span>
          {s.can_manage && <button className="btn-ghost" disabled={busy} onClick={() => act(() => api.billing.resume(), "Scheduled change undone.")}>Undo</button>}
        </div>
      )}
      {!s.checkout_enabled && <div className="mb-4 rounded-xl border border-line bg-raised/60 px-4 py-3 text-sm text-muted">Plan purchases are paused for maintenance. Your current plan and renewals are unaffected.</div>}

      <div className="grid gap-4 lg:grid-cols-[1fr_1.2fr]">
        <Card title="Current plan" action={sub ? <Badge tone={STATUS[sub.status]?.tone ?? "neutral"}>{STATUS[sub.status]?.label ?? sub.status}</Badge> : <Badge>Free</Badge>}>
          <div className="flex items-baseline gap-3">
            <div className="text-2xl font-semibold tracking-tight">{s.plan_name}</div>
            {sub && currentPlan && sub.status !== "trialing" && <div className="num text-sm text-muted">{money(price(currentPlan, sub.interval, sub.currency), sub.currency)} / {sub.interval} + GST</div>}
          </div>
          <p className="mt-1 text-sm text-muted">{currentPlan?.tagline}</p>
          <dl className="mt-5 grid grid-cols-[140px_1fr] gap-y-2.5 text-sm">
            {sub?.status === "trialing" ? (<>
              <dt className="text-muted">Trial ends</dt><dd>{d(sub.trial_end)} <span className="text-xs text-subtle">({trialDays} day{trialDays === 1 ? "" : "s"} left)</span></dd>
              <dt className="text-muted">After the trial</dt><dd className="text-muted">We issue an invoice; pay it to continue, or the plan moves to Free.</dd>
            </>) : sub ? (<>
              <dt className="text-muted">Billing</dt><dd>{intervalLabel(sub.interval)} · {sub.currency}</dd>
              <dt className="text-muted">{sub.cancel_at_period_end ? "Ends" : "Renews"}</dt><dd>{d(sub.current_period_end)}</dd>
              <dt className="text-muted">Renewal payment</dt><dd>{sub.autopay ? <span className="inline-flex items-center gap-1"><ShieldCheck size={13} className="text-up" /> AutoPay mandate on file</span> : <span className="text-muted">Invoice to pay at renewal</span>}</dd>
              {sub.credit_minor > 0 && <><dt className="text-muted">Account credit</dt><dd className="num">{money(sub.credit_minor, sub.currency)}</dd></>}
            </>) : (<>
              <dt className="text-muted">Price</dt><dd>Free, no card needed</dd>
              <dt className="text-muted">Upgrade</dt><dd className="text-muted">Pro and Elite include a 14-day free trial.</dd>
            </>)}
          </dl>
          {sub && s.can_manage && !sub.cancel_at_period_end && sub.status !== "past_due" && (
            <button className="btn-danger mt-6 h-8 px-3 text-xs" onClick={() => setConfirmCancel(true)}>{sub.status === "trialing" ? "End trial" : "Cancel plan"}</button>
          )}
        </Card>

        <Card title="Usage" action={<span className="text-[11px] text-subtle">Daily counts reset at midnight IST</span>}>
          <div className="space-y-4">
            {FEATURE_ORDER.map((f) => {
              const u = s.usage.find((x) => x.feature === f);
              return u ? <Meter key={f} label={u.label} used={u.used} limit={u.limit}
                hint={u.over_limit ? "Above your plan's limit: existing items keep working, new ones are blocked." : undefined} /> : null;
            })}
          </div>
        </Card>
      </div>

      <section className="mt-8" aria-labelledby="plans-h">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div><h2 id="plans-h" className="text-lg font-semibold tracking-tight">Plans</h2><p className="text-sm text-muted">Prices exclude GST. Yearly billing costs ten months.</p></div>
          <Tabs label="Billing interval" value={interval} onChange={setInterval} items={[{ id: "month", label: "Monthly" }, { id: "year", label: "Yearly" }]} />
        </div>
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          {PLANS.map((p) => {
            const isCurrent = p.code === s.plan && (!sub || sub.interval === interval || p.code === "free");
            const amount = price(p, interval, currency);
            let cta = "Choose";
            const upgrade = !sub ? p.code !== "free" : p.rank > (currentPlan?.rank ?? 0) || (p.code === sub.plan_code && interval === "year" && sub.interval === "month");
            if (p.contact_sales) cta = "Talk to sales";
            else if (p.code === "free") cta = sub ? "Move to Free" : "Current plan";
            else if (!sub) cta = p.trial_days && !s.profile?.trial_used ? `Start ${p.trial_days}-day trial` : "Subscribe";
            else cta = p.rank > (currentPlan?.rank ?? 0) || (p.code === sub.plan_code && interval === "year") ? "Upgrade" : "Switch";
            return (
              <div key={p.code} className={cn("panel flex flex-col p-5", isCurrent && "border-accent/60 ring-1 ring-accent/30")}>
                <div className="flex items-center justify-between">
                  <div className="font-semibold">{p.name}</div>
                  {isCurrent && <Badge tone="accent">Current</Badge>}
                </div>
                <div className="mt-3 flex items-baseline gap-1">
                  <span className="num text-2xl font-semibold">{money(interval === "year" ? perMonth(amount) : amount, currency)}</span>
                  <span className="text-xs text-muted">/ month</span>
                </div>
                <div className="text-[11px] text-subtle">{p.code === "free" ? "Always free" : interval === "year" ? `${money(amount, currency)} billed yearly + GST` : "Billed monthly + GST"}</div>
                <ul className="mt-4 flex-1 space-y-1.5 text-xs text-muted">
                  {FEATURE_ORDER.map((f) => <li key={f} className="flex justify-between gap-2"><span>{s.usage.find((u) => u.feature === f)?.label ?? f}</span><span className="num text-fg">{limitText(p.limits[f])}</span></li>)}
                </ul>
                {p.contact_sales ? (
                  <a href="mailto:sales@tradingwave.in?subject=TradingWave%20Institutional" className="btn-ghost mt-5">{cta}</a>
                ) : (
                  <button className={cn("mt-5", isCurrent || !upgrade ? "btn-ghost" : "btn-primary")} disabled={!s.can_manage || !s.checkout_enabled || isCurrent || (p.code === "free" && !sub)}
                    onClick={() => p.code === "free" ? setConfirmCancel(true) : setTarget(p)}>
                    {isCurrent ? "Current plan" : cta}
                  </button>
                )}
              </div>
            );
          })}
        </div>
        {!s.can_manage && <p className="mt-3 text-xs text-muted">Only the organisation owner can change the plan.</p>}
      </section>

      <div className="mt-8 grid gap-4 lg:grid-cols-[1fr_1.4fr]">
        <ProfileCard canManage={s.can_manage} onSaved={() => { setNotice({ ok: true, text: "Billing details saved." }); summary.reload(); }} />
        <Card title="Invoices" action={<Receipt size={15} className="text-subtle" />}>
          {invoices.loading ? <Loading /> : invoices.error ? <ErrorBox message={invoices.error} onRetry={invoices.reload} /> : !invoices.data?.length ? (
            <Empty title="No invoices yet" hint="Tax invoices appear here once you pay for a plan." icon={<FileText size={18} />} />
          ) : (
            <div className="-mx-5 overflow-x-auto">
              <table className="table-tw min-w-[620px]">
                <thead><tr><th>Invoice</th><th>Date</th><th>For</th><th className="!text-right">Amount</th><th>Status</th><th /></tr></thead>
                <tbody>{invoices.data.map((i) => (
                  <tr key={i.id}>
                    <td className="num text-xs">{i.invoice_no ?? "Pending"}</td>
                    <td className="text-xs text-muted">{d(i.paid_at ?? i.created_at)}</td>
                    <td className="text-xs">{planName(i.plan_code)} · {KIND[i.kind]}</td>
                    <td className="num text-right">{money(i.total_minor, i.currency)}</td>
                    <td><Badge tone={INV_STATUS[i.status].tone}>{INV_STATUS[i.status].label}</Badge></td>
                    <td className="text-right">
                      {i.status === "open" && s.can_manage
                        ? <button className="btn-primary h-7 px-2 text-xs" onClick={() => act(async () => setCheckout((await api.billing.payInvoice(i.id)).checkout), "Checkout opened.")}>Pay</button>
                        : <Link className="btn-ghost h-7 px-2 text-xs" href={`/app/billing/invoice?id=${i.id}`}>View</Link>}
                    </td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <ChangeDialog plan={target} interval={interval} summary={s} onClose={() => setTarget(null)}
        onCheckout={(c) => { setTarget(null); setCheckout(c); }}
        onDone={(text) => { setTarget(null); setNotice({ ok: true, text }); reload(); }} />
      <CheckoutDialog checkout={checkout} onClose={closeCheckout} onDone={onPaid} />
      <Modal open={confirmCancel} onClose={() => setConfirmCancel(false)} title={sub?.status === "trialing" ? "End your trial?" : "Cancel your plan?"}
        footer={<>
          <button className="btn-ghost" onClick={() => setConfirmCancel(false)}>Keep plan</button>
          <button className="btn-danger" disabled={busy} onClick={() => { setConfirmCancel(false); act(() => api.billing.cancel(false), sub?.status === "trialing" ? "Trial ended. You're on Free." : "Cancellation scheduled for the end of this billing period."); }}>
            {sub?.status === "trialing" ? "End trial" : "Cancel at period end"}
          </button>
        </>}>
        <p className="text-sm text-muted">
          {sub?.status === "trialing" ? "You move to Free now." : <>You keep {planName(sub?.plan_code)} until {d(sub?.current_period_end)}, then move to Free. We don&apos;t refund the current period.</>}
          {" "}Strategies, backtests and paper accounts are never deleted; above the Free limits you can&apos;t add more.
        </p>
      </Modal>
    </>
  );
}

function ChangeDialog({ plan, interval, summary, onClose, onCheckout, onDone }: {
  plan: PlanInfo | null; interval: Interval; summary: BillingSummary; onClose: () => void; onCheckout: (c: Checkout) => void; onDone: (t: string) => void;
}) {
  const sub = summary.subscription;
  const [preview, setPreview] = useState<PlanChange | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const currency = summary.profile?.currency ?? "INR";
  const canTrial = !!plan?.trial_days && !summary.profile?.trial_used && !sub;
  const needsState = currency === "INR" && !summary.profile?.state_code;

  useEffect(() => {
    setPreview(null); setErr(null);
    if (!plan || !sub) return;
    api.billing.preview({ plan_code: plan.code, interval }).then(setPreview).catch((e) => setErr(errMsg(e)));
  }, [plan, interval, sub]);

  if (!plan) return null;
  const amount = price(plan, interval, currency);
  const run = async (fn: () => Promise<{ checkout: Checkout | null }>, done: string) => {
    setBusy(true); setErr(null);
    try { const r = await fn(); if (r.checkout) onCheckout(r.checkout); else onDone(done); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  return (
    <Modal open title={sub ? `Change to ${plan.name}` : `${plan.name} plan`} onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Not now</button>
        {!sub && canTrial && <button className="btn-ghost" disabled={busy} onClick={() => run(() => api.billing.subscribe({ plan_code: plan.code, interval, trial: true }), `Your ${plan.trial_days}-day ${plan.name} trial has started.`)}><Sparkles size={14} /> Start free trial</button>}
        {!sub && <button className="btn-primary" disabled={busy || needsState} onClick={() => run(() => api.billing.subscribe({ plan_code: plan.code, interval }), "Subscribed.")}>{busy ? <Loader2 size={14} className="animate-spin" /> : null} Pay {money(Math.round(amount * (currency === "INR" ? 1.18 : 1)), currency)}</button>}
        {sub && preview && <button className="btn-primary" disabled={busy || (preview.type === "upgrade" && needsState)} onClick={() => run(() => api.billing.change({ plan_code: plan.code, interval }),
          preview.type === "downgrade" ? `You'll move to ${plan.name} on ${d(preview.effective_at)}.` : `You're now on ${plan.name}.`)}>
          {preview.type === "upgrade" ? `Pay ${money(preview.total_minor, preview.currency, 2)}` : "Confirm change"}</button>}
      </>}>
      {!sub ? (
        <div className="space-y-3 text-sm">
          <p className="text-muted">{plan.tagline}.</p>
          <div className="rounded-xl border border-line p-3">
            <div className="flex justify-between"><span>{plan.name} · {intervalLabel(interval).toLowerCase()}</span><span className="num">{money(amount, currency)}</span></div>
            {currency === "INR" ? <div className="flex justify-between text-muted"><span>GST 18%</span><span className="num">{money(Math.round(amount * 0.18), currency)}</span></div>
              : <div className="flex justify-between text-muted"><span>GST (export of services)</span><span className="num">{money(0, currency)}</span></div>}
          </div>
          {canTrial && <p className="text-xs text-muted">Or try it free for {plan.trial_days} days. No card needed; at the end of the trial we send an invoice and you choose whether to pay.</p>}
          {needsState && <p className="text-xs text-warn">Add your billing state in Billing details first: GST depends on the place of supply.</p>}
        </div>
      ) : !preview && !err ? <Loading label="Working out the change" /> : preview ? (
        <div className="space-y-3 text-sm">
          {preview.type === "upgrade" && (<>
            <p className="text-muted">You switch to {plan.name} as soon as this payment succeeds. Unused time on your current plan is credited.</p>
            <div className="space-y-1 rounded-xl border border-line p-3">
              <div className="flex justify-between"><span>{plan.name} ({intervalLabel(interval).toLowerCase()}){preview.prorated_fraction !== undefined && interval === sub?.interval ? `, ${(preview.prorated_fraction * 100).toFixed(1)}% of period` : ""}</span><span className="num">{money(preview.charge_minor, preview.currency, 2)}</span></div>
              <div className="flex justify-between text-muted"><span>Credit for unused time</span><span className="num">−{money(preview.credit_minor, preview.currency, 2)}</span></div>
              {!!preview.carried_credit_minor && <div className="flex justify-between text-muted"><span>Carried to next invoice</span><span className="num">{money(preview.carried_credit_minor, preview.currency, 2)}</span></div>}
              <div className="flex justify-between text-muted"><span>GST</span><span className="num">{money(preview.tax_minor, preview.currency, 2)}</span></div>
              <div className="flex justify-between border-t border-line pt-1 font-semibold"><span>Due now</span><span className="num">{money(preview.total_minor, preview.currency, 2)}</span></div>
            </div>
            {preview.new_period_end && <p className="text-xs text-subtle">Next renewal: {d(preview.new_period_end)}</p>}
          </>)}
          {preview.type === "downgrade" && <p className="text-muted">You keep your current plan until {d(preview.effective_at)} and move to {plan.name} at renewal. Nothing is charged now and nothing is deleted.</p>}
          {preview.type === "trial_switch" && <p className="text-muted">Your trial continues on {plan.name} until {d(preview.new_period_end)}. Nothing is charged now.</p>}
        </div>
      ) : null}
      {err && <div className="mt-4"><ErrorBox message={err} /></div>}
    </Modal>
  );
}

function ProfileCard({ canManage, onSaved }: { canManage: boolean; onSaved: () => void }) {
  const profile = useAsync(() => api.billing.profile());
  const states = useAsync(() => api.billing.states());
  const [form, setForm] = useState<Partial<BillingProfile>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (profile.data) setForm(profile.data); }, [profile.data]);
  const set = (k: keyof BillingProfile) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm((f) => ({ ...f, [k]: e.target.value || null }));
  const india = (form.country_code ?? "IN") === "IN";
  const stateName = useMemo(() => states.data?.find((x) => x.code === form.state_code)?.name, [states.data, form.state_code]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const body: Partial<BillingProfile> = { legal_name: form.legal_name, email: form.email, phone: form.phone || null, gstin: form.gstin || null,
        address: form.address || null, country_code: form.country_code ?? "IN", state_code: india ? form.state_code || null : null };
      setForm(await api.billing.saveProfile(body)); onSaved();
    } catch (e2) { setErr(errMsg(e2)); } finally { setBusy(false); }
  };

  return (
    <Card title="Billing details">
      {profile.loading ? <Loading /> : profile.error ? <ErrorBox message={profile.error} onRetry={profile.reload} /> : (
        <form className="space-y-3" onSubmit={save}>
          <Field label="Legal name (on invoice)" htmlFor="bp-name"><input id="bp-name" className="input" required minLength={2} value={form.legal_name ?? ""} onChange={set("legal_name")} disabled={!canManage} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Billing email" htmlFor="bp-email"><input id="bp-email" type="email" className="input" required value={form.email ?? ""} onChange={set("email")} disabled={!canManage} /></Field>
            <Field label="Mobile" htmlFor="bp-phone" hint="For UPI AutoPay"><input id="bp-phone" className="input" placeholder="+91 98450 12345" value={form.phone ?? ""} onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value.replace(/[\s-]/g, "") || null }))} disabled={!canManage} /></Field>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Country" htmlFor="bp-country">
              <select id="bp-country" className="input" value={form.country_code ?? "IN"} onChange={set("country_code")} disabled={!canManage}>
                <option value="IN">India</option><option value="SG">Singapore</option><option value="AE">United Arab Emirates</option>
                <option value="GB">United Kingdom</option><option value="US">United States</option>
              </select>
            </Field>
            {india && (
              <Field label="State (place of supply)" htmlFor="bp-state">
                <select id="bp-state" className="input" value={form.state_code ?? ""} onChange={set("state_code")} disabled={!canManage || !!form.gstin}>
                  <option value="">Select state</option>
                  {states.data?.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
                </select>
              </Field>
            )}
          </div>
          {india && <Field label="GSTIN (optional, for input tax credit)" htmlFor="bp-gstin" hint={form.gstin && stateName ? `Place of supply: ${stateName}` : "15 characters, e.g. 29ABCDE1234F1Z5"}>
            <input id="bp-gstin" className="input num uppercase" maxLength={15} value={form.gstin ?? ""} onChange={(e) => setForm((f) => ({ ...f, gstin: e.target.value.toUpperCase() || null }))} disabled={!canManage} /></Field>}
          <Field label="Billing address" htmlFor="bp-address"><input id="bp-address" className="input" value={form.address ?? ""} onChange={set("address")} disabled={!canManage} /></Field>
          {err && <ErrorBox message={err} />}
          {canManage && <div className="flex justify-end"><button className="btn-primary" disabled={busy}>{busy ? "Saving…" : "Save details"}</button></div>}
        </form>
      )}
    </Card>
  );
}

export default function Page() {
  return <Suspense fallback={<Loading />}><BillingPage /></Suspense>;
}
