"use client";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, Ban, ChevronDown, ChevronRight, CircleDot, Lock, OctagonX, Plus, Power, RefreshCw, Rocket, Shield, ShieldCheck, Square, Zap,
} from "lucide-react";
import {
  api, errMsg, type ExecAccount, type KillSwitchInfo, type LiveDeploymentInfo, type LiveOrder, type OrderState, type RiskLimitsShape,
} from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { cn, dt, inr, num, signClass } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Field, Loading, Modal, PageHeader, Stat, Tabs } from "@/components/ui";

const STATE_TONE: Record<OrderState, "neutral" | "accent" | "up" | "down" | "warn"> = {
  new: "warn", pending_risk: "warn", submitted: "warn", open: "accent", partially_filled: "accent", filled: "up",
  cancelled: "neutral", rejected: "down", expired: "neutral",
};
const label = (s: string) => s.replace(/_/g, " ");
const LIMIT_FIELDS: { key: keyof RiskLimitsShape; label: string; unit: string }[] = [
  { key: "max_order_value", label: "Max order value", unit: "₹" },
  { key: "max_order_qty", label: "Max order quantity", unit: "qty" },
  { key: "max_symbol_exposure", label: "Max exposure per symbol", unit: "₹" },
  { key: "max_strategy_exposure", label: "Max exposure per strategy", unit: "₹" },
  { key: "max_gross_exposure", label: "Max gross exposure", unit: "₹" },
  { key: "daily_loss_limit", label: "Daily loss limit", unit: "₹" },
  { key: "max_open_orders", label: "Max open orders", unit: "orders" },
  { key: "price_band_pct", label: "Price band (fat-finger)", unit: "%" },
  { key: "max_orders_per_second", label: "Orders per second", unit: "/s" },
];

export default function LivePage() {
  const status = useAsync(() => api.execution.status());
  const accounts = useAsync(() => api.execution.accounts());
  const deployments = useAsync(() => api.execution.deployments());
  const strategies = useAsync(() => api.strategies.list());
  const [orders, setOrders] = useState<LiveOrder[] | null>(null);
  const [ordersErr, setOrdersErr] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [stopOpen, setStopOpen] = useState(false);
  const [posKey, setPosKey] = useState(0);

  const loadOrders = useCallback(async () => {
    try { setOrders(await api.execution.orders()); setOrdersErr(null); } catch (e) { setOrdersErr(errMsg(e)); }
  }, []);
  const refreshAll = useCallback(() => { status.reload(); deployments.reload(); loadOrders(); setPosKey((k) => k + 1); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loadOrders]);
  useEffect(() => { loadOrders(); }, [loadOrders]);
  useEffect(() => {
    if (!status.data) return;
    const t = window.setInterval(() => { if (document.visibilityState === "visible") loadOrders(); }, 5000);
    return () => window.clearInterval(t);
  }, [status.data, loadOrders]);
  useEffect(() => {
    const armed = deployments.data?.find((d) => d.status === "armed") ?? deployments.data?.[0];
    if (!sel && armed) setSel(armed.id);
  }, [deployments.data, sel]);

  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key); setMsg(null);
    try { await fn(); setMsg({ ok: true, t: ok }); refreshAll(); accounts.reload(); }
    catch (e) { setMsg({ ok: false, t: errMsg(e) }); } finally { setBusy(null); }
  };
  const dep = deployments.data?.find((d) => d.id === sel) ?? null;
  const activeSwitches = status.data?.kill_switches ?? [];

  return (
    <>
      <PageHeader eyebrow="Execution" title="Live execution"
        subtitle="Order management, pre-trade risk and kill switch — running against the TradingWave sandbox broker. No order reaches a real broker."
        actions={<>
          <Badge tone="warn" className="!px-2.5 !py-1 !text-xs"><CircleDot size={12} /> Sandbox</Badge>
          <button className="btn-ghost" onClick={refreshAll} aria-label="Refresh"><RefreshCw size={14} /> Refresh</button>
        </>} />

      <EmergencyBar onStop={() => setStopOpen(true)} blocked={!!status.data?.blocked} disabled={!status.data} />
      {msg && <div role="status" className={cn("mb-4 rounded-xl border px-4 py-2 text-sm", msg.ok ? "border-up/40 bg-up/10 text-up" : "border-down/40 bg-down/10 text-down")}>{msg.t}</div>}

      <GateCard status={status} />

      {activeSwitches.length > 0 && <KillSwitchList switches={activeSwitches} onChanged={refreshAll} />}

      <div className="mt-6 grid gap-6 xl:grid-cols-[340px_1fr]">
        <div className="space-y-6">
          <AccountsCard accounts={accounts.data} loading={accounts.loading} error={accounts.error} reload={accounts.reload} />
          <Card title="Deployments">
            {deployments.loading ? <Loading /> : deployments.error ? <ErrorBox message={deployments.error} onRetry={deployments.reload} /> :
              !deployments.data?.length ? <p className="text-sm text-muted">No deployments yet. Arm one below.</p> : (
                <ul className="space-y-1.5" role="listbox" aria-label="Deployments">
                  {deployments.data.map((d) => (
                    <li key={d.id} role="option" aria-selected={d.id === sel}>
                      <button onClick={() => setSel(d.id)} className={cn("w-full rounded-lg border px-3 py-2.5 text-left transition", d.id === sel ? "border-accent/50 bg-accent/5" : "border-transparent hover:bg-raised")}>
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm font-medium">{d.name}</span>
                          <Badge tone={d.status === "armed" ? "up" : d.status === "stopped" ? "neutral" : "warn"}>{d.status}</Badge>
                        </div>
                        <div className="num mt-0.5 text-xs text-subtle">{d.symbol} · v{d.version_no} · {d.algo_tag}</div>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
          </Card>
          <NewDeployment accounts={accounts.data ?? []} strategies={strategies.data ?? []} strategiesLoading={strategies.loading}
            onCreated={(d) => { setSel(d.id); refreshAll(); setMsg({ ok: true, t: `Armed ${d.name} on ${d.symbol} (sandbox)` }); }} />
        </div>

        <div className="min-w-0 space-y-6">
          {!dep ? <Empty icon={<Zap size={18} />} title="Select or arm a deployment" hint="Orders go through the OMS state machine and every pre-trade risk check, then to the sandbox broker." /> : (
            <DeploymentPanel key={dep.id} dep={dep} busy={busy} act={act} onOrder={() => { loadOrders(); setPosKey((k) => k + 1); }} />
          )}
          <Blotter orders={orders} error={ordersErr} reload={loadOrders} depFilter={dep?.id ?? null} onChanged={() => { loadOrders(); setPosKey((k) => k + 1); }} />
          <PositionsCard key={posKey} />
          <LimitsCard />
          <SessionsCard status={status.data} />
        </div>
      </div>

      <EmergencyModal open={stopOpen} onClose={() => setStopOpen(false)} onDone={(t) => { setMsg({ ok: true, t }); refreshAll(); }} />
    </>
  );
}

/* ------------------------------------------------------------------ emergency stop */

function EmergencyBar({ onStop, blocked, disabled }: { onStop: () => void; blocked: boolean; disabled: boolean }) {
  return (
    <div className="mb-6 flex flex-col gap-4 rounded-2xl border border-down/40 bg-down/5 p-4 md:flex-row md:items-center">
      <div className="flex-1">
        <div className="flex items-center gap-2 font-semibold"><OctagonX size={18} className="text-down" /> Emergency stop</div>
        <p className="mt-1 text-sm text-muted">Cancels every working order and disarms every deployment you run, then blocks new orders until you release it with MFA.
          {blocked && <span className="ml-1 font-medium text-down">A kill switch is engaged now.</span>}</p>
      </div>
      <button onClick={onStop} disabled={disabled}
        className="inline-flex h-14 items-center justify-center gap-2 rounded-xl bg-down px-8 text-base font-bold uppercase tracking-wide text-white shadow-lg shadow-down/30 transition hover:brightness-110 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-down disabled:opacity-50">
        <Power size={20} /> Stop everything
      </button>
    </div>
  );
}

function EmergencyModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (t: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (open) setErr(null); }, [open]);
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      const r = await api.execution.emergencyStop();
      onDone(`Emergency stop engaged: ${r.report.cancelled_orders ?? 0} orders cancelled, ${r.report.disarmed_deployments ?? 0} deployments disarmed in ${r.report.elapsed_ms ?? 0} ms.`);
      onClose();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  return (
    <Modal open={open} onClose={onClose} title="Stop everything?" footer={<>
      <button className="btn-ghost" onClick={onClose}>Keep running</button>
      <button className="btn-danger" onClick={go} disabled={busy}><OctagonX size={14} /> {busy ? "Stopping…" : "Stop everything"}</button>
    </>}>
      <p className="text-sm text-muted">Every working order is cancelled and every deployment disarmed. New orders are blocked until you release the kill switch with a code from your authenticator app; each deployment then needs to be re-armed.</p>
      {err && <div className="mt-3"><ErrorBox message={err} /></div>}
    </Modal>
  );
}

/* ------------------------------------------------------------------ gates & kill switches */

type ExecStatus = Awaited<ReturnType<typeof api.execution.status>>;

function GateCard({ status }: { status: { data?: ExecStatus; error: string | null; loading: boolean } }) {
  return (
    <Card title={<span className="flex items-center gap-2"><Lock size={14} className="text-warn" /> Real-broker trading locked</span>}
      action={<Badge tone="warn">Regulatory gate open — pending legal review</Badge>}>
      <p className="text-sm text-muted">This build executes orders only against the sandbox broker. Sending orders to a real broker needs every gate below to pass; until then every real-broker request answers 403 and is written to the audit log.</p>
      {status.loading ? <Loading label="Checking gates" /> : status.error ? <p className="mt-3 text-xs text-subtle">Gate status needs the API.</p> : status.data && (
        <ul className="mt-4 grid gap-2 sm:grid-cols-2">
          {status.data.gates.map((g) => (
            <li key={g.gate} className="flex items-start gap-2 rounded-lg border border-line/60 px-3 py-2 text-xs">
              {g.ok ? <ShieldCheck size={14} className="mt-0.5 shrink-0 text-up" /> : <Ban size={14} className="mt-0.5 shrink-0 text-down" />}
              <span><span className="num font-medium text-fg">{g.gate}</span><br /><span className="text-muted">{g.detail}</span></span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function KillSwitchList({ switches, onChanged }: { switches: KillSwitchInfo[]; onChanged: () => void }) {
  const [release, setRelease] = useState<KillSwitchInfo | null>(null);
  const [code, setCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ownable = (k: KillSwitchInfo) => k.engaged_by_role === "user" && !["platform", "org"].includes(k.scope);
  return (
    <Card className="mt-6 border-down/40" title={<span className="flex items-center gap-2"><OctagonX size={14} className="text-down" /> Kill switches engaged</span>}>
      <ul className="divide-y divide-line/60">
        {switches.map((k) => (
          <li key={k.id} className="flex flex-wrap items-center gap-3 py-2.5 first:pt-0">
            <Badge tone="down">{k.scope}</Badge>
            <div className="min-w-0 flex-1 text-sm">
              <div className="truncate">{k.reason}</div>
              <div className="text-xs text-subtle">{k.engaged_by} · {dt(k.engaged_at)} · {k.report.cancelled_orders ?? 0} orders cancelled{k.status === "release_pending" ? " · release pending second admin" : ""}</div>
            </div>
            {ownable(k) ? <button className="btn-ghost h-8 px-2.5 text-xs" onClick={() => { setRelease(k); setCode(""); setErr(null); }}>Release…</button>
              : <span className="text-xs text-muted">Release needs {k.release_needs}</span>}
          </li>
        ))}
      </ul>
      <Modal open={!!release} onClose={() => setRelease(null)} title="Release kill switch">
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault(); setBusy(true); setErr(null);
          try { await api.execution.releaseKill(release!.id, code.trim()); setRelease(null); onChanged(); } catch (e2) { setErr(errMsg(e2)); } finally { setBusy(false); }
        }}>
          <p className="text-sm text-muted">New orders are allowed again after release. Deployments stay disarmed until you re-arm each one.</p>
          <Field label="Authenticator code" htmlFor="ks-code"><input id="ks-code" className="input num" inputMode="numeric" autoComplete="one-time-code" maxLength={8} required value={code} onChange={(e) => setCode(e.target.value)} /></Field>
          {err && <ErrorBox message={err} />}
          <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setRelease(null)}>Cancel</button><button className="btn-primary" disabled={busy || code.trim().length < 6}>Release</button></div>
        </form>
      </Modal>
    </Card>
  );
}

/* ------------------------------------------------------------------ accounts & new deployment */

function AccountsCard({ accounts, loading, error, reload }: { accounts?: ExecAccount[]; loading: boolean; error: string | null; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Card title="Sandbox accounts" action={<Badge tone="warn">No real money</Badge>}>
      {loading ? <Loading /> : error ? <ErrorBox message={error} onRetry={reload} /> : !accounts?.length ? <p className="mb-3 text-sm text-muted">Create a sandbox account to start.</p> : (
        <ul className="mb-3 space-y-1">{accounts.map((a) => (
          <li key={a.id} className="flex items-center justify-between rounded-lg px-1 py-1 text-sm"><span>{a.label}</span><span className="num text-xs text-subtle">{inr(a.starting_cash)}</span></li>
        ))}</ul>
      )}
      <button className="btn-ghost w-full" disabled={busy} onClick={async () => {
        setBusy(true); setErr(null);
        try { await api.execution.createAccount({ label: `Sandbox ${((accounts?.length ?? 0) + 1)}`, starting_cash: 1000000 }); reload(); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
      }}><Plus size={14} /> New sandbox account</button>
      {err && <p className="mt-2 text-xs text-down">{err}</p>}
    </Card>
  );
}

function NewDeployment({ accounts, strategies, strategiesLoading, onCreated }: {
  accounts: ExecAccount[]; strategies: { id: string; name: string; dsl?: { instruments?: string[] } }[]; strategiesLoading: boolean; onCreated: (d: LiveDeploymentInfo) => void;
}) {
  const [f, setF] = useState({ account_id: "", strategy_id: "", symbol: "", algo_tag: "", confirm: "", mfa_code: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!f.account_id && accounts[0]) setF((p) => ({ ...p, account_id: accounts[0].id })); }, [accounts, f.account_id]);
  useEffect(() => {
    const s = strategies.find((x) => x.id === f.strategy_id);
    if (s?.dsl?.instruments?.[0]) setF((p) => ({ ...p, symbol: s.dsl!.instruments![0] }));
  }, [f.strategy_id, strategies]);
  const expected = `ARM ${f.symbol.trim().toUpperCase() || "<SYMBOL>"}`;
  return (
    <Card title={<span className="flex items-center gap-2"><Rocket size={14} className="text-accent" /> Arm a deployment</span>}>
      <form className="space-y-3" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setErr(null);
        try {
          const d = await api.execution.createDeployment({ account_id: f.account_id, strategy_id: f.strategy_id, symbol: f.symbol.trim().toUpperCase(),
            algo_tag: f.algo_tag.trim() || undefined, confirm: f.confirm, mfa_code: f.mfa_code.trim() });
          setF((p) => ({ ...p, confirm: "", mfa_code: "" })); onCreated(d);
        } catch (e2) { setErr(errMsg(e2)); } finally { setBusy(false); }
      }}>
        <Field label="Sandbox account" htmlFor="nd-acc">
          <select id="nd-acc" className="input" required value={f.account_id} onChange={(e) => setF({ ...f, account_id: e.target.value })}>
            <option value="" disabled>{accounts.length ? "Select account" : "Create a sandbox account first"}</option>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
          </select>
        </Field>
        <Field label="Strategy" htmlFor="nd-s">
          <select id="nd-s" className="input" required value={f.strategy_id} onChange={(e) => setF({ ...f, strategy_id: e.target.value })}>
            <option value="" disabled>{strategiesLoading ? "Loading…" : "Select strategy"}</option>
            {strategies.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Symbol" htmlFor="nd-sym"><input id="nd-sym" className="input num" required placeholder="NSE:SBIN" value={f.symbol} onChange={(e) => setF({ ...f, symbol: e.target.value })} /></Field>
          <Field label="Algo tag" htmlFor="nd-tag" hint="Exchange algo ID once issued"><input id="nd-tag" className="input num" placeholder="TW-SANDBOX" value={f.algo_tag} onChange={(e) => setF({ ...f, algo_tag: e.target.value })} /></Field>
        </div>
        <Field label={`Type “${expected}” to confirm`} htmlFor="nd-confirm">
          <input id="nd-confirm" className={cn("input num", f.confirm && f.confirm !== expected && "border-down/60")} required autoComplete="off" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} />
        </Field>
        <Field label="Authenticator code (MFA step-up)" htmlFor="nd-mfa">
          <input id="nd-mfa" className="input num" required inputMode="numeric" autoComplete="one-time-code" maxLength={8} value={f.mfa_code} onChange={(e) => setF({ ...f, mfa_code: e.target.value })} />
        </Field>
        {err && <ErrorBox message={err} />}
        <button className="btn-primary w-full" disabled={busy || !f.account_id || !f.strategy_id || f.confirm !== expected || f.mfa_code.trim().length < 6}>
          <Shield size={14} /> {busy ? "Arming…" : "Arm in sandbox"}
        </button>
        <p className="text-[11px] text-subtle">Arming needs two-factor authentication on your account, the typed confirmation and a free deployment slot on your plan.</p>
      </form>
    </Card>
  );
}

/* ------------------------------------------------------------------ deployment panel: ticket + market */

function DeploymentPanel({ dep, busy, act, onOrder }: { dep: LiveDeploymentInfo; busy: string | null; act: (k: string, fn: () => Promise<unknown>, ok: string) => Promise<void>; onOrder: () => void }) {
  const [ltp, setLtp] = useState<number | null>(null);
  const [t, setT] = useState({ side: "BUY" as "BUY" | "SELL", qty: 1, order_type: "LIMIT" as "LIMIT" | "SL", limit_price: "", trigger_price: "", algo_tag: "" });
  const [res, setRes] = useState<{ ok: boolean; t: string } | null>(null);
  const [sending, setSending] = useState(false);
  const [rearm, setRearm] = useState(false);
  const [code, setCode] = useState("");
  const loadQuote = useCallback(async () => {
    try { const q = await api.execution.quote(dep.account_id, dep.symbol); setLtp(q.ltp); setT((p) => (p.limit_price ? p : { ...p, limit_price: q.ltp.toFixed(2) })); } catch { setLtp(null); }
  }, [dep.account_id, dep.symbol]);
  useEffect(() => { loadQuote(); }, [loadQuote]);
  const armed = dep.status === "armed";
  const send = async (e: React.FormEvent) => {
    e.preventDefault(); setSending(true); setRes(null);
    try {
      const o = await api.execution.placeOrder(dep.id, { side: t.side, qty: t.qty, order_type: t.order_type, limit_price: Number(t.limit_price),
        trigger_price: t.order_type === "SL" ? Number(t.trigger_price) : null, algo_tag: t.algo_tag.trim() || undefined });
      setRes(o.state === "rejected" ? { ok: false, t: `Rejected: ${label(o.reject_reason ?? "unknown")}` } : { ok: true, t: `Order ${label(o.state)} · ${o.client_order_id}` });
      onOrder();
    } catch (e2) { setRes({ ok: false, t: errMsg(e2) }); } finally { setSending(false); }
  };
  const tick = async (steps: number) => {
    try { await api.execution.tick(dep.account_id, { symbol: dep.symbol, steps }); await loadQuote(); onOrder(); } catch (e) { setRes({ ok: false, t: errMsg(e) }); }
  };
  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{dep.name} <span className="num text-xs font-normal text-muted">{dep.symbol}</span>
      <Badge tone={armed ? "up" : dep.status === "stopped" ? "neutral" : "warn"}>{dep.status}</Badge><Badge tone="warn">sandbox</Badge></span>}
      action={<div className="flex gap-1.5">
        {armed ? <button className="btn-ghost h-8 px-2.5 text-xs" disabled={busy === "disarm"} onClick={() => act("disarm", () => api.execution.disarm(dep.id), "Deployment disarmed")}>Disarm</button>
          : dep.status === "disarmed" ? <button className="btn-ghost h-8 px-2.5 text-xs" onClick={() => { setRearm(true); setCode(""); }}>Re-arm…</button> : null}
        <button className="btn-ghost h-8 px-2.5 text-xs" disabled={dep.status === "stopped"} onClick={() => act("kill", () => api.execution.engageKill({ scope: "deployment", target_id: dep.id, reason: "Deployment kill switch from the live page" }), "Deployment kill switch engaged")}><OctagonX size={12} /> Kill</button>
        <button className="btn-danger h-8 px-2.5 text-xs" disabled={dep.status === "stopped" || busy === "stop"} onClick={() => { if (window.confirm("Stop this deployment and cancel its working orders? It cannot be re-armed.")) act("stop", () => api.execution.stop(dep.id), "Deployment stopped"); }}><Square size={12} /> Stop</button>
      </div>}>
      {dep.status_reason && <p className="mb-3 text-xs text-muted">Status: {dep.status_reason}</p>}
      <div className="grid gap-6 lg:grid-cols-[1fr_220px]">
        <form className="grid gap-3 sm:grid-cols-3" onSubmit={send}>
          <div className="sm:col-span-3"><Tabs label="Side" value={t.side} onChange={(v) => setT({ ...t, side: v })} items={[{ id: "BUY", label: "Buy" }, { id: "SELL", label: "Sell" }]} /></div>
          <Field label="Quantity" htmlFor="ot-q"><input id="ot-q" type="number" min={1} className="input num" value={t.qty} onChange={(e) => setT({ ...t, qty: Number(e.target.value) })} /></Field>
          <Field label="Type" htmlFor="ot-t"><select id="ot-t" className="input" value={t.order_type} onChange={(e) => setT({ ...t, order_type: e.target.value as "LIMIT" | "SL" })}><option value="LIMIT">LIMIT</option><option value="SL">SL (stop-limit)</option></select></Field>
          <Field label="Limit price" htmlFor="ot-p"><input id="ot-p" type="number" step="0.05" min={0.05} className="input num" required value={t.limit_price} onChange={(e) => setT({ ...t, limit_price: e.target.value })} /></Field>
          {t.order_type === "SL" && <Field label="Trigger price" htmlFor="ot-tr"><input id="ot-tr" type="number" step="0.05" min={0.05} className="input num" required value={t.trigger_price} onChange={(e) => setT({ ...t, trigger_price: e.target.value })} /></Field>}
          <Field label="Algo tag (this order)" htmlFor="ot-tag" hint={`Default ${dep.algo_tag}`}><input id="ot-tag" className="input num" value={t.algo_tag} onChange={(e) => setT({ ...t, algo_tag: e.target.value })} placeholder={dep.algo_tag} /></Field>
          <div className="flex items-end sm:col-span-3">
            <button className={cn("w-full", t.side === "BUY" ? "btn-primary" : "btn-danger")} disabled={!armed || sending}>{sending ? "Sending…" : `${t.side === "BUY" ? "Buy" : "Sell"} ${t.qty} ${dep.symbol.split(":")[1] ?? ""}`}</button>
          </div>
          {!armed && <p className="text-xs text-warn sm:col-span-3">Arm the deployment to send orders.</p>}
          {res && <p className={cn("text-xs sm:col-span-3", res.ok ? "text-up" : "text-down")} role="status">{res.t}</p>}
          <p className="text-[11px] text-subtle sm:col-span-3">Market and stop-market orders are refused for algo orders; use LIMIT or SL. Every order passes the risk checks and the 10 orders/second throttle.</p>
        </form>
        <div className="rounded-xl border border-line/70 p-4">
          <div className="label">Sandbox last price</div>
          <div className="num mt-1 text-2xl font-semibold">{ltp === null ? "—" : num(ltp)}</div>
          <p className="mt-1 text-[11px] text-subtle">Synthetic price. Move the simulated market to fill resting orders.</p>
          <div className="mt-3 grid gap-1.5">
            <button className="btn-ghost h-8 text-xs" onClick={() => tick(1)}><Activity size={12} /> Market tick</button>
            <button className="btn-ghost h-8 text-xs" onClick={() => tick(10)}><Activity size={12} /> 10 ticks</button>
          </div>
        </div>
      </div>
      <Modal open={rearm} onClose={() => setRearm(false)} title={`Re-arm ${dep.name}`}>
        <form className="space-y-3" onSubmit={async (e) => { e.preventDefault(); await act("arm", () => api.execution.arm(dep.id, { confirm: `ARM ${dep.symbol}`, mfa_code: code.trim() }), "Deployment re-armed"); setRearm(false); }}>
          <p className="text-sm text-muted">Re-arming lets this deployment send orders to the sandbox broker again (confirmation <span className="num">ARM {dep.symbol}</span>).</p>
          <Field label="Authenticator code" htmlFor="ra-code"><input id="ra-code" className="input num" inputMode="numeric" maxLength={8} required value={code} onChange={(e) => setCode(e.target.value)} /></Field>
          <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setRearm(false)}>Cancel</button><button className="btn-primary" disabled={code.trim().length < 6}>Re-arm</button></div>
        </form>
      </Modal>
    </Card>
  );
}

/* ------------------------------------------------------------------ blotter with state timeline */

function Blotter({ orders, error, reload, depFilter, onChanged }: { orders: LiveOrder[] | null; error: string | null; reload: () => void; depFilter: string | null; onChanged: () => void }) {
  const [scope, setScope] = useState<"all" | "deployment" | "working">("all");
  const [open, setOpen] = useState<string | null>(null);
  const rows = useMemo(() => (orders ?? []).filter((o) =>
    scope === "deployment" ? o.deployment_id === depFilter : scope === "working" ? ["new", "pending_risk", "submitted", "open", "partially_filled"].includes(o.state) : true), [orders, scope, depFilter]);
  return (
    <Card title={<span className="flex flex-wrap items-center gap-3">Order blotter <Tabs label="Blotter filter" value={scope} onChange={setScope} items={[{ id: "all", label: "All" }, { id: "working", label: "Working" }, { id: "deployment", label: "This deployment" }]} /></span>}>
      {error && !orders ? <ErrorBox message={error} onRetry={reload} /> : orders === null ? <Loading /> : !rows.length ? <p className="text-sm text-muted">No orders yet.</p> : (
        <div className="-mx-5 max-h-[520px] overflow-auto">
          <table className="table-tw min-w-[860px]">
            <thead><tr><th className="w-6" /><th>Time</th><th>Symbol</th><th>Side</th><th className="!text-right">Qty</th><th className="!text-right">Filled</th><th className="!text-right">Limit</th><th className="!text-right">Avg</th><th>State</th><th>Algo tag</th><th className="!text-right">Actions</th></tr></thead>
            <tbody>
              {rows.map((o) => (
                <Fragment key={o.id}>
                  <tr className="num text-xs">
                    <td><button className="text-muted hover:text-fg" aria-expanded={open === o.id} aria-label="Show state timeline" onClick={() => setOpen(open === o.id ? null : o.id)}>{open === o.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</button></td>
                    <td>{dt(o.created_at)}</td><td className="font-sans">{o.symbol}</td>
                    <td><Badge tone={o.side === "BUY" ? "up" : "down"}>{o.side}</Badge></td>
                    <td className="text-right">{o.qty}</td><td className="text-right">{o.filled_qty}</td>
                    <td className="text-right">{num(o.limit_price)}</td><td className="text-right">{num(o.avg_fill_price)}</td>
                    <td className="font-sans"><Badge tone={STATE_TONE[o.state]}>{label(o.state)}</Badge>{o.reject_reason && <div className="mt-0.5 text-[10px] text-down">{label(o.reject_reason)}</div>}{o.needs_reconcile && <div className="mt-0.5 text-[10px] text-warn">reconciling</div>}</td>
                    <td>{o.algo_tag}</td>
                    <td className="text-right">{["submitted", "open", "partially_filled"].includes(o.state) && <button className="btn-ghost h-7 px-2 text-[11px]" onClick={async () => { await api.execution.cancel(o.id).catch(() => null); onChanged(); }}>Cancel</button>}</td>
                  </tr>
                  {open === o.id && <tr><td colSpan={11} className="!bg-raised/30"><Timeline orderId={o.id} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Timeline({ orderId }: { orderId: string }) {
  const d = useAsync(() => api.execution.order(orderId), [orderId]);
  if (d.loading) return <Loading label="Loading timeline" />;
  if (d.error || !d.data) return <ErrorBox message={d.error ?? "Unavailable"} />;
  const o = d.data;
  return (
    <div className="grid max-w-[calc(100vw-4rem)] gap-4 px-2 py-3 md:grid-cols-[minmax(0,1fr)_240px] xl:max-w-[900px]">
      <ol className="relative space-y-3 border-l border-line pl-5" aria-label="Order state timeline">
        {(o.events ?? []).map((e) => (
          <li key={e.seq} className="relative">
            <span className={cn("absolute -left-[25px] top-1 h-2.5 w-2.5 rounded-full border-2 border-bg", e.to === "rejected" ? "bg-down" : e.to === "filled" ? "bg-up" : "bg-accent")} aria-hidden />
            <div className="flex flex-wrap items-baseline gap-2 text-xs">
              <span className="font-medium text-fg">{label(e.kind)}</span>
              <span className="num text-muted">{e.from ? `${label(e.from)} → ` : ""}{label(e.to)}</span>
              <span className="num text-subtle">{dt(e.ts)}</span>
            </div>
            {Object.keys(e.detail ?? {}).length > 0 && <div className="num mt-0.5 break-all text-[11px] text-subtle">{Object.entries(e.detail).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · ")}</div>}
          </li>
        ))}
      </ol>
      <div className="min-w-0 space-y-1 break-all text-xs">
        <div><span className="text-muted">Client order id</span><br /><span className="num">{o.client_order_id}</span></div>
        <div><span className="text-muted">Broker order id</span><br /><span className="num">{o.broker_order_id ?? "—"}</span></div>
        <div><span className="text-muted">Executions</span></div>
        {(o.executions ?? []).length ? <ul className="num space-y-0.5">{o.executions!.map((x) => <li key={x.id}>{x.qty} @ {num(x.price)} · {dt(x.ts)}</li>)}</ul> : <p className="text-subtle">None</p>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ positions, limits, sessions */

function PositionsCard() {
  const p = useAsync(() => api.execution.positions());
  const totals = (p.data ?? []).reduce((a, x) => ({ u: a.u + (x.unrealized_pnl ?? 0), r: a.r + (x.realized_today ?? 0) }), { u: 0, r: 0 });
  return (
    <Card title="Positions (sandbox)">
      {p.loading ? <Loading /> : p.error ? <ErrorBox message={p.error} onRetry={p.reload} /> : !p.data?.length ? <p className="text-sm text-muted">No positions.</p> : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3"><Stat label="Unrealised P&L" value={inr(totals.u, 2)} tone={totals.u > 0 ? "up" : totals.u < 0 ? "down" : "neutral"} /><Stat label="Realised today" value={inr(totals.r, 2)} tone={totals.r > 0 ? "up" : totals.r < 0 ? "down" : "neutral"} /></div>
          <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[560px]">
            <thead><tr><th>Symbol</th><th className="!text-right">Net qty</th><th className="!text-right">Avg</th><th className="!text-right">LTP</th><th className="!text-right">Unrealised</th><th className="!text-right">Realised</th></tr></thead>
            <tbody>{p.data.map((x) => (
              <tr key={`${x.account_id}-${x.symbol}`} className="num text-xs"><td className="font-sans font-medium">{x.symbol}</td><td className="text-right">{x.net_qty}</td><td className="text-right">{num(x.avg_price)}</td><td className="text-right">{num(x.ltp)}</td>
                <td className={cn("text-right", signClass(x.unrealized_pnl))}>{num(x.unrealized_pnl)}</td><td className={cn("text-right", signClass(x.realized_pnl))}>{num(x.realized_pnl)}</td></tr>
            ))}</tbody>
          </table></div>
        </>
      )}
    </Card>
  );
}

function LimitsCard() {
  const v = useAsync(() => api.execution.limits());
  const [edit, setEdit] = useState(false);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [code, setCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const begin = () => {
    const u = v.data?.layers.user;
    setVals(Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, u && u[f.key] !== null && u[f.key] !== undefined ? String(u[f.key]) : ""])));
    setCode(""); setErr(null); setEdit(true);
  };
  return (
    <Card title="Risk limits" action={<button className="btn-ghost h-8 px-2.5 text-xs" onClick={begin} disabled={!v.data}>Edit my limits</button>}>
      {v.loading ? <Loading /> : v.error || !v.data ? <ErrorBox message={v.error ?? "Unavailable"} onRetry={v.reload} /> : (
        <>
          <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
            {LIMIT_FIELDS.map((f) => {
              const val = v.data!.effective[f.key];
              return <div key={f.key} className="flex items-baseline justify-between gap-2 border-b border-line/40 pb-1.5"><dt className="text-muted">{f.label}</dt><dd className="num">{val === null || val === undefined ? "—" : f.unit === "₹" ? inr(Number(val)) : `${val}${f.unit === "%" ? "%" : f.unit === "/s" ? "/s" : ""}`}</dd></div>;
            })}
          </dl>
          <p className="mt-3 text-[11px] text-subtle">{v.data.note} Market orders: {v.data.effective.allow_market_orders ? "allowed" : "refused (algo rules)"}.</p>
        </>
      )}
      <Modal open={edit} onClose={() => setEdit(false)} title="My risk limits" wide>
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault(); setErr(null);
          const body: Record<string, string | number | null> = {};
          LIMIT_FIELDS.forEach((f) => { if (vals[f.key]?.trim()) body[f.key] = Number(vals[f.key]); });
          try { await api.execution.setLimits({ ...body, mfa_code: code.trim() || undefined }); setEdit(false); v.reload(); } catch (e2) { setErr(errMsg(e2)); }
        }}>
          <div className="grid gap-3 sm:grid-cols-3">
            {LIMIT_FIELDS.map((f) => <Field key={f.key} label={`${f.label} (${f.unit})`} htmlFor={`lim-${f.key}`}><input id={`lim-${f.key}`} type="number" min={0} step="any" className="input num" placeholder="No personal limit" value={vals[f.key] ?? ""} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></Field>)}
          </div>
          <Field label="Authenticator code — needed only when loosening a limit" htmlFor="lim-code"><input id="lim-code" className="input num" inputMode="numeric" maxLength={8} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
          {err && <ErrorBox message={err} />}
          <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setEdit(false)}>Cancel</button><button className="btn-primary">Save limits</button></div>
        </form>
      </Modal>
    </Card>
  );
}

function SessionsCard({ status }: { status?: ExecStatus }) {
  return (
    <Card title="Market sessions (IST)">
      {!status ? <p className="text-sm text-muted">Session status needs the API.</p> : (
        <>
          <ul className="grid gap-2 sm:grid-cols-4">
            {status.sessions.map((s) => (
              <li key={s.exchange} className="rounded-lg border border-line/60 px-3 py-2 text-xs">
                <div className="flex items-center justify-between"><span className="font-medium">{s.exchange}</span><Badge tone={s.is_open ? "up" : "neutral"}>{s.is_open ? "open" : label(s.reason)}</Badge></div>
                {!s.is_open && s.opens_at && <div className="mt-1 text-subtle">Opens {dt(s.opens_at)}</div>}
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[11px] text-subtle">Sandbox: {status.sandbox_session}. Holidays: {status.holiday_calendar}. OPS cap {status.ops_limit_per_second} orders/s per exchange segment.</p>
        </>
      )}
    </Card>
  );
}
