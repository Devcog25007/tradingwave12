"use client";
import { useEffect, useState } from "react";
import { Plus, RotateCcw, Rocket, Square, StepForward, Wallet } from "lucide-react";
import { api, errMsg, type Deployment, type PaperAccount, type PaperOrder, type PaperPnl, type PaperPosition } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt, inr, num, signClass } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Field, Loading, PageHeader, Stat, SyntheticBadge, Tabs } from "@/components/ui";
import { TIMEFRAMES } from "@/components/builder/model";

export default function PaperPage() {
  const accounts = useAsync(() => api.paper.accounts());
  const deployments = useAsync(() => api.paper.deployments());
  const strategies = useAsync(() => api.strategies.list());
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [newAcc, setNewAcc] = useState({ name: "", virtual_capital: 1000000 });
  const [dep, setDep] = useState({ strategy_id: "", symbol: "", timeframe: "15m" });
  const [detailKey, setDetailKey] = useState(0);

  useEffect(() => { if (!sel && accounts.data?.length) setSel(accounts.data[0].id); }, [accounts.data, sel]);
  useEffect(() => {
    const s = strategies.data?.find((x) => x.id === dep.strategy_id);
    if (s) setDep((p) => ({ ...p, symbol: s.dsl?.instruments?.[0] ?? p.symbol, timeframe: s.dsl?.timeframe ?? p.timeframe }));
  }, [dep.strategy_id, strategies.data]);

  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key); setMsg(null);
    try { await fn(); setMsg({ ok: true, t: ok }); deployments.reload(); accounts.reload(); setDetailKey((k) => k + 1); }
    catch (e) { setMsg({ ok: false, t: errMsg(e) }); } finally { setBusy(null); }
  };
  const account = accounts.data?.find((a) => a.id === sel) ?? null;
  const accDeps = (deployments.data ?? []).filter((d) => d.account_id === sel);
  const stratName = (id: string) => strategies.data?.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  return (
    <>
      <PageHeader eyebrow="Simulation" title="Paper trading" subtitle="Rehearse strategies with virtual capital. Fills are simulated bar-by-bar — no real orders are placed."
        actions={<SyntheticBadge />} />
      {msg && <div role="status" className={`mb-4 rounded-xl border px-4 py-2 text-sm ${msg.ok ? "border-up/40 bg-up/10 text-up" : "border-down/40 bg-down/10 text-down"}`}>{msg.t}</div>}

      <div className="grid gap-6 xl:grid-cols-[300px_1fr]">
        <div className="space-y-6">
          <Card title="Accounts">
            {accounts.loading ? <Loading /> : accounts.error ? <ErrorBox message={accounts.error} onRetry={accounts.reload} /> : !accounts.data?.length ? (
              <p className="mb-3 text-xs text-muted">No paper accounts yet. Create one below.</p>
            ) : (
              <ul className="mb-4 space-y-1" role="listbox" aria-label="Paper accounts">
                {accounts.data.map((a) => (
                  <li key={a.id} role="option" aria-selected={a.id === sel}>
                    <button onClick={() => setSel(a.id)} className={`flex w-full items-center justify-between rounded-lg border px-3 py-2.5 text-left transition ${a.id === sel ? "border-accent/50 bg-accent/5" : "border-transparent hover:bg-raised"}`}>
                      <span className="text-sm font-medium">{a.name}</span><span className="num text-xs text-subtle">{inr(a.virtual_capital)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <form className="space-y-2 border-t border-line/60 pt-4" onSubmit={(e) => { e.preventDefault(); act("create", async () => { const a = await api.paper.createAccount(newAcc); setSel(a.id); setNewAcc({ ...newAcc, name: "" }); }, "Paper account created"); }}>
              <div className="label !text-[10px]">New account</div>
              <label htmlFor="pa-name" className="sr-only">Account name</label>
              <input id="pa-name" required className="input h-9" placeholder="Account name" value={newAcc.name} onChange={(e) => setNewAcc({ ...newAcc, name: e.target.value })} />
              <label htmlFor="pa-cap" className="sr-only">Virtual capital</label>
              <input id="pa-cap" type="number" min={10000} step={10000} className="input num h-9" value={newAcc.virtual_capital} onChange={(e) => setNewAcc({ ...newAcc, virtual_capital: Number(e.target.value) })} />
              <button className="btn-ghost w-full" disabled={busy === "create"}><Plus size={14} /> Create account</button>
            </form>
          </Card>
        </div>

        <div className="min-w-0 space-y-6">
          {!account ? <Empty icon={<Wallet size={18} />} title="Select or create a paper account" /> : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-semibold">{account.name}</h2>
                <button className="btn-ghost" disabled={busy === "reset"} onClick={() => { if (window.confirm("Reset this account? Orders, positions and P&L will be cleared.")) act("reset", () => api.paper.resetAccount(account.id), "Account reset"); }}>
                  <RotateCcw size={14} /> Reset account
                </button>
              </div>
              <AccountDetail key={`${account.id}-${detailKey}`} account={account} />

              <Card title="Deploy a strategy">
                <form className="grid gap-3 md:grid-cols-[1.4fr_1fr_100px_auto] md:items-end" onSubmit={(e) => { e.preventDefault(); act("deploy", () => api.paper.deploy({ account_id: account.id, ...dep }), "Deployment started"); }}>
                  <Field label="Strategy" htmlFor="dp-s">
                    <select id="dp-s" required className="input" value={dep.strategy_id} onChange={(e) => setDep({ ...dep, strategy_id: e.target.value })}>
                      <option value="" disabled>{strategies.loading ? "Loading…" : strategies.error ? "Unavailable" : "Select strategy"}</option>
                      {strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                    </select>
                  </Field>
                  <Field label="Symbol" htmlFor="dp-sym"><input id="dp-sym" required className="input num" value={dep.symbol} onChange={(e) => setDep({ ...dep, symbol: e.target.value })} placeholder="NSE:RELIANCE" /></Field>
                  <Field label="Timeframe" htmlFor="dp-tf"><select id="dp-tf" className="input" value={dep.timeframe} onChange={(e) => setDep({ ...dep, timeframe: e.target.value })}>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select></Field>
                  <button className="btn-primary h-[38px]" disabled={busy === "deploy" || !dep.strategy_id}><Rocket size={14} /> Deploy</button>
                </form>
              </Card>

              <Card title="Deployments">
                {deployments.loading ? <Loading /> : deployments.error ? <ErrorBox message={deployments.error} onRetry={deployments.reload} /> : !accDeps.length ? <p className="text-sm text-muted">No deployments on this account.</p> : (
                  <div className="-mx-5 overflow-x-auto">
                    <table className="table-tw min-w-[640px]">
                      <thead><tr><th>Strategy</th><th>Symbol</th><th>TF</th><th>Status</th><th>Clock</th><th className="!text-right">Actions</th></tr></thead>
                      <tbody>
                        {accDeps.map((d: Deployment) => {
                          const running = !["stopped", "completed", "failed"].includes(d.status);
                          return (
                            <tr key={d.id}>
                              <td className="font-medium">{stratName(d.strategy_id)}</td><td className="num text-muted">{d.symbol}</td><td className="num">{d.timeframe}</td>
                              <td><Badge tone={running ? "accent" : "neutral"}>{d.status}</Badge></td>
                              <td className="num text-xs text-muted">{d.cursor ? dt(d.cursor) : "—"}</td>
                              <td className="text-right">
                                <div className="inline-flex gap-1.5">
                                  <button className="btn-ghost h-8 px-2.5 text-xs" disabled={!running || busy === `step-${d.id}`} onClick={() => act(`step-${d.id}`, () => api.paper.step(d.id), "Advanced one bar")}
                                    aria-label="Step: advance simulated clock one bar"><StepForward size={13} /> Step</button>
                                  <button className="btn-danger h-8 px-2.5 text-xs" disabled={!running || busy === `stop-${d.id}`} onClick={() => act(`stop-${d.id}`, () => api.paper.stop(d.id), "Deployment stopped")}><Square size={12} /> Stop</button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            </>
          )}
        </div>
      </div>
    </>
  );
}

function AccountDetail({ account }: { account: PaperAccount }) {
  const data = useAsync(async () => {
    const [pnl, positions, orders] = await Promise.all([api.paper.pnl(account.id), api.paper.positions(account.id), api.paper.orders(account.id)]);
    return { pnl, positions, orders } as { pnl: PaperPnl; positions: PaperPosition[]; orders: PaperOrder[] };
  }, [account.id]);
  const [tab, setTab] = useState<"positions" | "orders">("positions");
  if (data.loading) return <Loading label="Loading account" />;
  if (data.error) return <ErrorBox message={data.error} onRetry={data.reload} />;
  const { pnl, positions, orders } = data.data!;
  const total = pnl.total ?? (pnl.realized ?? 0) + (pnl.unrealized ?? 0);
  return (
    <>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Virtual capital" value={inr(account.virtual_capital)} />
        <Stat label="Equity" value={inr(pnl.equity ?? account.equity ?? account.virtual_capital + total)} />
        <Stat label="Realised P&L" value={inr(pnl.realized)} tone={pnl.realized > 0 ? "up" : pnl.realized < 0 ? "down" : "neutral"} />
        <Stat label="Unrealised P&L" value={inr(pnl.unrealized)} tone={pnl.unrealized > 0 ? "up" : pnl.unrealized < 0 ? "down" : "neutral"} />
      </div>
      <Card title={<Tabs label="Account book" value={tab} onChange={setTab} items={[{ id: "positions", label: `Positions (${positions.length})` }, { id: "orders", label: `Orders (${orders.length})` }]} />}>
        {tab === "positions" ? (!positions.length ? <p className="text-sm text-muted">No open positions.</p> : (
          <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[520px]">
            <thead><tr><th>Symbol</th><th className="!text-right">Qty</th><th className="!text-right">Avg</th><th className="!text-right">LTP</th><th className="!text-right">Unrealised</th></tr></thead>
            <tbody>{positions.map((p, i) => (
              <tr key={i} className="num"><td className="font-sans font-medium">{p.symbol}</td><td className="text-right">{p.qty}</td><td className="text-right">{num(p.avg_price)}</td><td className="text-right">{num(p.ltp)}</td>
                <td className={`text-right ${signClass(p.unrealized_pnl)}`}>{num(p.unrealized_pnl)}</td></tr>
            ))}</tbody></table></div>
        )) : (!orders.length ? <p className="text-sm text-muted">No orders yet. Use Step on a running deployment to advance the simulated clock.</p> : (
          <div className="-mx-5 max-h-96 overflow-auto"><table className="table-tw min-w-[560px]">
            <thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th className="!text-right">Qty</th><th className="!text-right">Price</th><th>Status</th></tr></thead>
            <tbody>{orders.slice().reverse().map((o) => (
              <tr key={o.id} className="num text-xs"><td>{dt(o.ts ?? o.created_at)}</td><td className="font-sans">{o.symbol}</td>
                <td><Badge tone={/buy|long/i.test(o.side) ? "up" : "down"}>{o.side}</Badge></td><td className="text-right">{o.qty}</td><td className="text-right">{num(o.price)}</td><td className="font-sans text-muted">{o.status}</td></tr>
            ))}</tbody></table></div>
        ))}
      </Card>
    </>
  );
}
