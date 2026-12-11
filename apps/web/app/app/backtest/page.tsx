"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { Check, Copy, FlaskConical, Hash, Play } from "lucide-react";
import { api, errMsg, type Backtest, type BacktestRequest, type ChargesModel } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { d, dt, inr, num, pct, signClass } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Field, Loading, PageHeader, Stat, SyntheticBadge } from "@/components/ui";
import { DrawdownChart, EquityChart } from "@/components/charts/SeriesCharts";
import { TIMEFRAMES } from "@/components/builder/model";

const iso = (x: Date) => x.toISOString().slice(0, 10);
const DONE = ["completed", "done", "succeeded", "success", "finished"];
const charges: { v: ChargesModel; l: string }[] = [
  { v: "india_equity_intraday", l: "NSE equity — intraday" },
  { v: "india_equity_delivery", l: "NSE equity — delivery" },
  { v: "india_fno_futures", l: "NSE F&O — futures" },
];

function BacktestInner() {
  const params = useSearchParams();
  const router = useRouter();
  const strategies = useAsync(() => api.strategies.list());
  const today = new Date();
  const [f, setF] = useState<BacktestRequest>({
    strategy_id: params.get("strategy") ?? "", symbol: "", timeframe: "1d",
    start: iso(new Date(today.getFullYear() - 2, today.getMonth(), today.getDate())), end: iso(today),
    capital: 500000, slippage_bps: 5, charges_model: "india_equity_intraday",
  });
  const [runId, setRunId] = useState<string | null>(params.get("id"));
  const [bt, setBt] = useState<Backtest | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const history = useAsync(() => api.backtests.list(f.strategy_id || undefined), [f.strategy_id]);
  const poll = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Prefill symbol/timeframe from the selected strategy
  useEffect(() => {
    const s = strategies.data?.find((x) => x.id === f.strategy_id);
    if (s) setF((p) => ({ ...p, symbol: p.symbol || s.dsl?.instruments?.[0] || "", timeframe: s.dsl?.timeframe || p.timeframe }));
  }, [f.strategy_id, strategies.data]);

  // Load + poll a run
  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const r = await api.backtests.get(runId);
        if (cancelled) return;
        setBt(r); setErr(null);
        if (!DONE.includes(r.status) && r.status !== "failed") poll.current = setTimeout(tick, 1200);
        else history.reload();
      } catch (e) { if (!cancelled) setErr(errMsg(e)); }
    };
    tick();
    return () => { cancelled = true; if (poll.current) clearTimeout(poll.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setSubmitting(true); setErr(null); setBt(null);
    try {
      const r = await api.backtests.create(f);
      setRunId(r.id);
      router.replace(`/app/backtest?strategy=${encodeURIComponent(f.strategy_id)}&id=${encodeURIComponent(r.id)}`);
    } catch (x) { setErr(errMsg(x)); } finally { setSubmitting(false); }
  };

  const m = bt?.metrics;
  const done = bt && DONE.includes(bt.status);

  return (
    <>
      <PageHeader eyebrow="Research" title="Backtest" subtitle="Deterministic simulation with Indian statutory charges and slippage. Past performance does not indicate future results." />
      <div className="grid gap-6 xl:grid-cols-[340px_1fr]">
        <div className="space-y-6">
          <Card title="Run configuration">
            {strategies.error && <div className="mb-3"><ErrorBox message={strategies.error} onRetry={strategies.reload} /></div>}
            {!strategies.loading && !strategies.error && !strategies.data?.length ? (
              <Empty title="No strategies yet" hint="Create a strategy before running a backtest." action={<Link href="/app/strategies/edit" className="btn-primary">Create strategy</Link>} />
            ) : (
              <form onSubmit={submit} className="space-y-3.5">
                <Field label="Strategy" htmlFor="bt-s">
                  <select id="bt-s" required className="input" value={f.strategy_id} onChange={(e) => setF({ ...f, strategy_id: e.target.value, symbol: "" })}>
                    <option value="" disabled>{strategies.loading ? "Loading…" : "Select a strategy"}</option>
                    {strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                </Field>
                <div className="grid grid-cols-[1fr_88px] gap-2">
                  <Field label="Symbol" htmlFor="bt-sym"><input id="bt-sym" required className="input num" value={f.symbol} onChange={(e) => setF({ ...f, symbol: e.target.value })} placeholder="NSE:RELIANCE" /></Field>
                  <Field label="Timeframe" htmlFor="bt-tf">
                    <select id="bt-tf" className="input" value={f.timeframe} onChange={(e) => setF({ ...f, timeframe: e.target.value })}>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select>
                  </Field>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Field label="Start" htmlFor="bt-start"><input id="bt-start" type="date" required className="input num" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
                  <Field label="End" htmlFor="bt-end"><input id="bt-end" type="date" required className="input num" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Field label="Capital (₹)" htmlFor="bt-cap"><input id="bt-cap" type="number" min={1000} step={1000} required className="input num" value={f.capital} onChange={(e) => setF({ ...f, capital: Number(e.target.value) })} /></Field>
                  <Field label="Slippage (bps)" htmlFor="bt-slip"><input id="bt-slip" type="number" min={0} step={0.5} className="input num" value={f.slippage_bps} onChange={(e) => setF({ ...f, slippage_bps: Number(e.target.value) })} /></Field>
                </div>
                <Field label="Charges model" htmlFor="bt-ch">
                  <select id="bt-ch" className="input" value={f.charges_model} onChange={(e) => setF({ ...f, charges_model: e.target.value as ChargesModel })}>{charges.map((c) => <option key={c.v} value={c.v}>{c.l}</option>)}</select>
                </Field>
                <button className="btn-primary h-10 w-full" disabled={submitting || !f.strategy_id}><Play size={15} />{submitting ? "Submitting…" : "Run backtest"}</button>
              </form>
            )}
          </Card>
          <Card title="Run history">
            {history.loading ? <Loading /> : history.error ? <ErrorBox message={history.error} onRetry={history.reload} /> : !history.data?.length ? <p className="text-xs text-muted">No runs yet{f.strategy_id ? " for this strategy" : ""}.</p> : (
              <ul className="-mx-2 max-h-80 space-y-0.5 overflow-auto">
                {history.data.slice().reverse().map((h) => (
                  <li key={h.id}>
                    <button onClick={() => { setRunId(h.id); router.replace(`/app/backtest?strategy=${encodeURIComponent(h.strategy_id ?? f.strategy_id)}&id=${encodeURIComponent(h.id)}`); }}
                      aria-current={h.id === runId}
                      className={`flex w-full items-center justify-between rounded-lg px-2 py-2 text-left text-xs hover:bg-raised ${h.id === runId ? "bg-raised" : ""}`}>
                      <span className="num">{h.symbol ?? h.id.slice(0, 8)} <span className="text-subtle">{h.created_at ? d(h.created_at) : ""}</span></span>
                      <span className={`num ${signClass(h.metrics?.net_pnl)}`}>{h.metrics ? inr(h.metrics.net_pnl) : h.status}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div className="min-w-0 space-y-6">
          {err && <ErrorBox message={err} />}
          {!runId && !err && <Empty icon={<FlaskConical size={18} />} title="Configure and run a backtest" hint="Results, equity curve, drawdown and the full trade ledger appear here." />}
          {runId && !bt && !err && <Loading label="Fetching run" />}
          {bt && !done && bt.status !== "failed" && (
            <div className="panel flex items-center gap-3 p-5" role="status"><span className="h-2 w-2 animate-pulse rounded-full bg-accent" /> Backtest {bt.status}… this updates automatically.</div>
          )}
          {bt?.status === "failed" && <ErrorBox message={`Backtest failed${bt.error ? `: ${bt.error}` : "."}`} />}
          {done && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="up">Completed</Badge>
                {bt.symbol && <span className="chip num">{bt.symbol} · {bt.timeframe}</span>}
                {(bt.synthetic ?? true) && <SyntheticBadge />}
                {bt.result_hash && <HashChip hash={bt.result_hash} />}
              </div>
              {m ? (
                <div className="grid grid-cols-2 gap-3 md:grid-cols-3 2xl:grid-cols-5">
                  <Stat label="Net P&L" value={inr(m.net_pnl)} tone={m.net_pnl >= 0 ? "up" : "down"} />
                  <Stat label="CAGR" value={pct(m.cagr)} tone={m.cagr >= 0 ? "up" : "down"} />
                  <Stat label="Max drawdown" value={pct(-Math.abs(m.max_drawdown))} tone="down" />
                  <Stat label="Sharpe" value={num(m.sharpe)} />
                  <Stat label="Sortino" value={num(m.sortino)} />
                  <Stat label="Win rate" value={pct(m.win_rate, 1)} />
                  <Stat label="Profit factor" value={num(m.profit_factor)} />
                  <Stat label="Expectancy" value={inr(m.expectancy, 2)} tone={m.expectancy >= 0 ? "up" : "down"} />
                  <Stat label="Trades" value={m.trades} />
                  <Stat label="Total charges" value={inr(m.total_charges)} sub="STT, GST, stamp, exchange" />
                </div>
              ) : <ErrorBox message="This run returned no metrics." />}
              <Card title="Equity curve">{bt.equity_curve?.length ? <EquityChart data={bt.equity_curve} /> : <p className="text-sm text-muted">No equity data.</p>}</Card>
              <Card title="Drawdown">{bt.drawdown?.length ? <DrawdownChart data={bt.drawdown} /> : <p className="text-sm text-muted">No drawdown data.</p>}</Card>
              <TradesTable bt={bt} />
              <p className="text-[11px] text-subtle">Simulated results on {bt.synthetic === false ? "historical" : "synthetic, deterministically generated"} data. Not investment advice.</p>
            </>
          )}
        </div>
      </div>
    </>
  );
}

function HashChip({ hash }: { hash: string }) {
  const [ok, setOk] = useState(false);
  return (
    <button className="chip num hover:text-fg" title="Copy result hash" aria-label="Copy result hash"
      onClick={async () => { try { await navigator.clipboard.writeText(hash); setOk(true); setTimeout(() => setOk(false), 1500); } catch { /* ignore */ } }}>
      <Hash size={11} /> {hash.slice(0, 12)}… {ok ? <Check size={11} className="text-up" /> : <Copy size={11} />}
    </button>
  );
}

function TradesTable({ bt }: { bt: Backtest }) {
  const trades = bt.trades ?? [];
  const [page, setPage] = useState(0);
  const per = 25;
  const pages = Math.max(1, Math.ceil(trades.length / per));
  const rows = trades.slice(page * per, page * per + per);
  return (
    <Card title={`Trades (${trades.length})`} action={pages > 1 && (
      <div className="flex items-center gap-2 text-xs">
        <button className="btn-ghost h-7 px-2" disabled={page === 0} onClick={() => setPage(page - 1)}>Prev</button>
        <span className="num text-muted">{page + 1}/{pages}</span>
        <button className="btn-ghost h-7 px-2" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    )}>
      {!trades.length ? <p className="text-sm text-muted">No trades were generated for this run.</p> : (
        <div className="-mx-5 overflow-x-auto">
          <table className="table-tw min-w-[820px]">
            <thead><tr><th>Entry</th><th>Exit</th><th>Side</th><th className="!text-right">Qty</th><th className="!text-right">Entry ₹</th><th className="!text-right">Exit ₹</th><th className="!text-right">Charges</th><th className="!text-right">P&L</th><th>Reason</th></tr></thead>
            <tbody>
              {rows.map((t, i) => (
                <tr key={i} className="num text-xs hover:bg-raised/40">
                  <td>{dt(t.entry_ts)}</td><td>{dt(t.exit_ts)}</td>
                  <td><Badge tone={t.side === "long" || t.side === "buy" ? "up" : "down"}>{t.side}</Badge></td>
                  <td className="text-right">{t.qty}</td><td className="text-right">{num(t.entry)}</td><td className="text-right">{num(t.exit)}</td>
                  <td className="text-right text-muted">{num(t.charges)}</td>
                  <td className={`text-right font-medium ${signClass(t.pnl)}`}>{num(t.pnl)}</td>
                  <td className="font-sans text-muted">{t.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export default function Page() {
  return <Suspense fallback={<Loading />}><BacktestInner /></Suspense>;
}
