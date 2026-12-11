"use client";
import { useState } from "react";
import { KeyRound, Link2, Lock, PlugZap, RefreshCw, ShieldCheck, Unplug } from "lucide-react";
import { api, ApiError, errMsg, type BrokerAccount, type BrokerManifest } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt, inr, num, signClass } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Field, Loading, PageHeader, Skeleton, Stat, Tabs } from "@/components/ui";

const nameOf = (b: BrokerManifest) => b.name || b.key || b.id || "Broker";
const capList = (b: BrokerManifest): string[] => {
  if (Array.isArray(b.capabilities)) return b.capabilities.map(String);
  if (b.capabilities && typeof b.capabilities === "object") {
    return Object.entries(b.capabilities).filter(([, v]) => v !== false && v !== null && v !== undefined)
      .map(([k, v]) => (Array.isArray(v) ? `${k}: ${v.join(", ")}` : typeof v === "boolean" ? k : `${k}: ${String(v)}`));
  }
  return [];
};

const STATUS: Record<string, { tone: "up" | "warn" | "down" | "neutral"; label: string }> = {
  linked: { tone: "up", label: "Connected" },
  session_expired: { tone: "warn", label: "Session expired" },
  auth_failed: { tone: "down", label: "Login failed" },
  unlinked: { tone: "neutral", label: "Unlinked" },
};

type Msg = { ok: boolean; t: string } | null;

function Notice({ msg }: { msg: Msg }) {
  if (!msg) return null;
  return <div role="status" className={`mb-4 rounded-xl border px-4 py-2 text-sm ${msg.ok ? "border-up/40 bg-up/10 text-up" : "border-down/40 bg-down/10 text-down"}`}>{msg.t}</div>;
}

/* ------------------------------------------------------------------ link form */
function LinkForm({ onLinked }: { onLinked: (a: BrokerAccount) => void }) {
  const [mode, setMode] = useState<"code" | "secret">("code");
  const [f, setF] = useState({ client_code: "", api_key: "", pin: "", totp: "", totp_secret: "", label: "", remember_login: false });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF((p) => ({ ...p, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setMsg(null);
    try {
      const a = await api.brokerAccounts.link({
        broker: "angelone", client_code: f.client_code.trim(), api_key: f.api_key.trim(), pin: f.pin,
        totp: mode === "code" ? f.totp.trim() : null, totp_secret: mode === "secret" ? f.totp_secret.trim() : null,
        remember_login: mode === "secret" && f.remember_login, label: f.label.trim() || null,
      });
      setF({ client_code: "", api_key: "", pin: "", totp: "", totp_secret: "", label: "", remember_login: false });
      onLinked(a);
    } catch (err) {
      setMsg({ ok: false, t: errMsg(err) });
      setF((p) => ({ ...p, pin: "", totp: "" }));
    } finally { setBusy(false); }
  };

  return (
    <form id="link" onSubmit={submit} className="space-y-4" autoComplete="off">
      <Notice msg={msg} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Client code" htmlFor="ao-cc" hint="Your Angel One client ID, e.g. A123456">
          <input id="ao-cc" className="input" required minLength={3} maxLength={32} pattern="[A-Za-z0-9]+" value={f.client_code} onChange={set("client_code")} />
        </Field>
        <Field label="SmartAPI key" htmlFor="ao-key" hint="From smartapi.angelone.in → My Apps (static-IP based key)">
          <input id="ao-key" className="input" type="password" required minLength={4} value={f.api_key} onChange={set("api_key")} />
        </Field>
        <Field label="PIN" htmlFor="ao-pin" hint="Your Angel One login PIN">
          <input id="ao-pin" className="input" type="password" inputMode="numeric" pattern="[0-9]{4,12}" required value={f.pin} onChange={set("pin")} />
        </Field>
        <Field label="Label (optional)" htmlFor="ao-label">
          <input id="ao-label" className="input" maxLength={120} value={f.label} onChange={set("label")} placeholder="Main account" />
        </Field>
      </div>
      <div className="space-y-3">
        <Tabs label="TOTP method" value={mode} onChange={setMode} items={[{ id: "code", label: "One-time TOTP code" }, { id: "secret", label: "TOTP secret" }]} />
        {mode === "code" ? (
          <Field label="Current TOTP code" htmlFor="ao-totp" hint="6 digits from your authenticator app. You'll re-enter PIN + code when the session ends at midnight IST.">
            <input id="ao-totp" className="input num max-w-[10rem]" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={f.totp} onChange={set("totp")} />
          </Field>
        ) : (
          <>
            <Field label="TOTP secret (base32)" htmlFor="ao-sec" hint="The key shown when you enabled TOTP on SmartAPI.">
              <input id="ao-sec" className="input" type="password" required minLength={16} value={f.totp_secret} onChange={set("totp_secret")} />
            </Field>
            <label className="flex items-start gap-2 text-sm text-muted">
              <input type="checkbox" className="mt-1" checked={f.remember_login} onChange={set("remember_login")} />
              <span>Remember PIN and TOTP secret (encrypted) so the session can be renewed automatically each trading day. Leave off to re-enter them yourself.</span>
            </label>
          </>
        )}
      </div>
      <p className="flex items-start gap-2 rounded-xl border border-line bg-raised/50 px-3 py-2 text-xs text-muted">
        <ShieldCheck size={14} className="mt-0.5 shrink-0 text-accent" />
        Credentials are encrypted at rest (AES-256-GCM) and never shown again. The link is read-only: TradingWave reads funds, positions, holdings and order history — it cannot place orders.
      </p>
      <button className="btn-primary" disabled={busy}><Link2 size={14} /> {busy ? "Linking…" : "Link Angel One account"}</button>
    </form>
  );
}

/* ------------------------------------------------------------------ linked account */
function ReauthForm({ acc, onDone }: { acc: BrokerAccount; onDone: (a: BrokerAccount | null, err?: string) => void }) {
  const [pin, setPin] = useState("");
  const [totp, setTotp] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (body: { pin?: string; totp?: string }) => {
    setBusy(true);
    try { onDone(await api.brokerAccounts.reauth(acc.id, body)); } catch (e) { onDone(null, errMsg(e)); } finally { setBusy(false); setPin(""); setTotp(""); }
  };
  if (acc.auto_reauth || acc.session_active) {
    return <button className="btn-ghost" disabled={busy} onClick={() => run({})}><KeyRound size={14} /> {busy ? "Renewing…" : "Renew session"}</button>;
  }
  return (
    <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); run({ pin, totp }); }} autoComplete="off">
      <Field label="PIN" htmlFor="re-pin"><input id="re-pin" className="input w-28" type="password" inputMode="numeric" pattern="[0-9]{4,12}" required value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
      <Field label="TOTP" htmlFor="re-totp"><input id="re-totp" className="input num w-28" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={totp} onChange={(e) => setTotp(e.target.value)} /></Field>
      <button className="btn-primary" disabled={busy}><KeyRound size={14} /> {busy ? "Signing in…" : "Re-authenticate"}</button>
    </form>
  );
}

function Portfolio({ acc, tick, onExpired }: { acc: BrokerAccount; tick: number; onExpired: () => void }) {
  const guard = async <T,>(p: Promise<T>) => {
    try { return await p; } catch (e) { if (e instanceof ApiError && e.status === 409) onExpired(); throw e; }
  };
  const funds = useAsync(() => guard(api.brokerAccounts.funds(acc.id)), [acc.id, tick]);
  const positions = useAsync(() => guard(api.brokerAccounts.positions(acc.id)), [acc.id, tick]);
  const holdings = useAsync(() => guard(api.brokerAccounts.holdings(acc.id)), [acc.id, tick]);

  return (
    <div className="space-y-6">
      {funds.loading ? <div className="grid gap-3 sm:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-20 rounded-2xl" />)}</div>
        : funds.error ? <ErrorBox message={funds.error} onRetry={funds.reload} />
        : funds.data && (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Stat label="Available margin" value={inr(funds.data.available, 2)} />
            <Stat label="Used margin" value={inr(funds.data.used_margin, 2)} />
            <Stat label="Cash" value={inr(funds.data.cash, 2)} />
            <Stat label="Collateral" value={inr(funds.data.collateral, 2)} />
          </div>
        )}
      <Card title="Open positions" action={<Badge>Read-only</Badge>}>
        {positions.loading ? <Loading /> : positions.error ? <ErrorBox message={positions.error} onRetry={positions.reload} />
          : !positions.data?.length ? <p className="text-sm text-muted">No open positions today.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-subtle"><th className="py-2">Symbol</th><th>Product</th><th className="!text-right">Net qty</th><th className="!text-right">Avg</th><th className="!text-right">LTP</th><th className="!text-right">P&amp;L</th></tr></thead>
                <tbody>
                  {positions.data.map((p) => (
                    <tr key={`${p.symbol}-${p.product}`} className="border-t border-line/60">
                      <td className="py-2 font-medium">{p.symbol}</td><td className="text-muted">{p.product}</td>
                      <td className={`num text-right ${signClass(p.net_qty)}`}>{p.net_qty}</td>
                      <td className="num text-right">{num(p.avg_price)}</td><td className="num text-right">{num(p.ltp)}</td>
                      <td className={`num text-right ${signClass(p.pnl)}`}>{inr(p.pnl, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Card>
      <Card title="Holdings" action={<Badge>Read-only</Badge>}>
        {holdings.loading ? <Loading /> : holdings.error ? <ErrorBox message={holdings.error} onRetry={holdings.reload} />
          : !holdings.data?.length ? <p className="text-sm text-muted">No demat holdings.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-subtle"><th className="py-2">Symbol</th><th className="!text-right">Qty</th><th className="!text-right">Avg</th><th className="!text-right">LTP</th><th className="!text-right">P&amp;L</th></tr></thead>
                <tbody>
                  {holdings.data.map((h) => (
                    <tr key={h.symbol} className="border-t border-line/60">
                      <td className="py-2 font-medium">{h.symbol}</td><td className="num text-right">{h.qty}</td>
                      <td className="num text-right">{num(h.avg_price)}</td><td className="num text-right">{num(h.ltp)}</td>
                      <td className={`num text-right ${signClass(h.pnl)}`}>{inr(h.pnl, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Card>
    </div>
  );
}

function LinkedAccount({ acc, onChange }: { acc: BrokerAccount; onChange: () => void }) {
  const [tick, setTick] = useState(0);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const st = STATUS[acc.status] ?? { tone: "neutral" as const, label: acc.status };

  const unlink = async () => {
    if (!window.confirm("Unlink this Angel One account? TradingWave will log out of the broker session and delete the stored credentials.")) return;
    setBusy(true);
    try { await api.brokerAccounts.unlink(acc.id); onChange(); } catch (e) { setMsg({ ok: false, t: errMsg(e) }); } finally { setBusy(false); }
  };

  return (
    <div className="space-y-6">
      <Notice msg={msg} />
      <div className="grid gap-4 md:grid-cols-[1fr_auto] md:items-start">
        <div className="flex items-center gap-3">
          <div className="grid h-11 w-11 place-items-center rounded-xl border border-line bg-raised text-sm font-semibold">AO</div>
          <div>
            <div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{acc.label || acc.broker_name}</span><Badge tone={st.tone}>{st.label}</Badge><Badge>Read-only</Badge></div>
            <div className="mt-0.5 text-xs text-subtle">Client <span className="num">{acc.client_code}</span> · Session {acc.session_active ? "valid until" : "ended"} {dt(acc.session_expires_at)} · Last login {dt(acc.last_auth_at)}{acc.auto_reauth ? " · auto-renew on" : ""}</div>
            {acc.last_error && acc.status !== "linked" && <div className="mt-1 text-xs text-down">{acc.last_error}</div>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {acc.session_active && <button className="btn-ghost" onClick={() => setTick((t) => t + 1)}><RefreshCw size={14} /> Refresh</button>}
          <button className="btn-danger" disabled={busy} onClick={unlink}><Unplug size={14} /> Unlink</button>
        </div>
      </div>
      {!acc.session_active ? (
        <div className="rounded-xl border border-warn/40 bg-warn/10 p-4">
          <p className="mb-3 text-sm text-warn">Angel One sessions end at midnight IST. Re-authenticate to read funds and positions.</p>
          <ReauthForm acc={acc} onDone={(a, err) => { if (err) setMsg({ ok: false, t: err }); else { setMsg({ ok: true, t: "Session renewed" }); onChange(); } }} />
        </div>
      ) : (
        <Portfolio acc={acc} tick={tick} onExpired={onChange} />
      )}
      <div className="flex flex-col gap-3 rounded-xl border border-line bg-raised/40 p-4 sm:flex-row sm:items-center">
        <Lock size={16} className="shrink-0 text-warn" />
        <p className="flex-1 text-xs text-muted">{acc.order_placement_reason ?? "Live trading is locked pending legal review."} Orders, modifications and cancellations are disabled for every account.</p>
        <button className="btn-ghost" disabled aria-disabled="true" title="Locked pending legal review"><Lock size={14} /> Place order — locked</button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ page */
export default function BrokersPage() {
  const manifests = useAsync(() => api.brokers());
  const accounts = useAsync(() => api.brokerAccounts.list());
  const angel = accounts.data?.find((a) => a.broker === "angelone") ?? null;

  return (
    <>
      <PageHeader eyebrow="Execution" title="Brokers" subtitle="Link a broker account read-only and review the adapter capabilities for supported Indian brokers." />
      <div className="glass mb-6 flex flex-col gap-4 p-5 md:flex-row md:items-center">
        <div className="grid h-11 w-11 shrink-0 place-items-center rounded-xl border border-warn/40 bg-warn/10 text-warn"><Lock size={20} /></div>
        <div className="flex-1">
          <h2 className="font-semibold">Live trading locked — pending legal review</h2>
          <p className="mt-1 text-sm text-muted">You can link an Angel One account to view funds, positions and holdings. Placing, modifying or cancelling orders stays disabled until legal and compliance review (SEBI retail algo framework, exchange algo registration, broker empanelment) is complete. Paper trading remains fully available.</p>
        </div>
        <Badge tone="warn"><ShieldCheck size={11} /> Compliance pending</Badge>
      </div>

      <Card title="Angel One (SmartAPI)" className="mb-8" action={<Badge tone="accent">Launch broker</Badge>}>
        {accounts.loading ? <Loading label="Loading linked accounts" />
          : accounts.error ? <ErrorBox message={accounts.error} onRetry={accounts.reload} />
          : angel ? <LinkedAccount key={angel.id + angel.status} acc={angel} onChange={accounts.reload} />
          : <LinkForm onLinked={() => accounts.reload()} />}
      </Card>

      <h2 className="label mb-3">Adapter capability manifests</h2>
      {manifests.loading ? <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-52 rounded-2xl" />)}</div>
        : manifests.error ? <ErrorBox message={manifests.error} onRetry={manifests.reload} />
        : !manifests.data?.length ? <Empty icon={<PlugZap size={18} />} title="No broker manifests returned" />
        : (
          <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {manifests.data.map((b) => {
              const caps = capList(b);
              const linkable = b.account_linking === true;
              return (
                <li key={nameOf(b)} className="panel flex flex-col p-5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-raised text-sm font-semibold">{nameOf(b).slice(0, 2).toUpperCase()}</div>
                      <div><div className="font-semibold">{nameOf(b)}</div><div className="text-xs text-subtle">{b.segments?.join(" · ") ?? "Indian broker"}</div></div>
                    </div>
                    <Badge tone={linkable ? "accent" : "warn"}>{linkable ? "Read-only link" : "Planned"}</Badge>
                  </div>
                  {caps.length > 0 && (
                    <ul className="mt-4 flex flex-wrap gap-1.5">{caps.slice(0, 10).map((c) => <li key={c} className="chip">{c}</li>)}</ul>
                  )}
                  {b.notes && <p className="mt-3 text-xs text-muted">{b.notes}</p>}
                  <div className="mt-auto space-y-2 pt-5">
                    {linkable ? (
                      <a href="#link" className="btn-ghost w-full" onClick={(e) => { if (angel) e.preventDefault(); }}>
                        {angel ? <><ShieldCheck size={14} /> Linked above</> : <><Link2 size={14} /> Link account (read-only)</>}
                      </a>
                    ) : (
                      <button className="btn-ghost w-full" disabled aria-disabled="true" title="Adapter not implemented yet">
                        <PlugZap size={14} /> Connect — not yet supported
                      </button>
                    )}
                    <div className="flex items-center justify-center gap-1.5 text-[11px] text-subtle"><Lock size={11} /> Order placement locked</div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
    </>
  );
}
