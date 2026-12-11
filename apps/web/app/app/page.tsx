"use client";
import Link from "next/link";
import { ArrowRight, FlaskConical, Plus, Sparkles, Wallet, Workflow } from "lucide-react";
import { api, type Backtest, type PaperAccount, type PaperPnl } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAsync } from "@/lib/useAsync";
import { dt, inr, pct, signClass } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, PageHeader, Skeleton, Stat } from "@/components/ui";

export default function Dashboard() {
  const { user } = useAuth();
  const strategies = useAsync(() => api.strategies.list());
  const backtests = useAsync(() => api.backtests.list());
  const paper = useAsync(async () => {
    const accounts = await api.paper.accounts();
    const pnls = await Promise.all(accounts.map(async (a): Promise<[PaperAccount, PaperPnl | null]> => {
      try { return [a, await api.paper.pnl(a.id)]; } catch { return [a, null]; }
    }));
    return pnls;
  });

  const recent: Backtest[] = (backtests.data ?? []).slice().sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? ""))).slice(0, 6);
  const totalPaper = (paper.data ?? []).reduce((s, [, p]) => s + (p ? (p.total ?? (p.realized ?? 0) + (p.unrealized ?? 0)) : 0), 0);
  const capital = (paper.data ?? []).reduce((s, [a]) => s + (a.virtual_capital ?? 0), 0);
  const stratName = (id?: string) => strategies.data?.find((s) => s.id === id)?.name ?? "Strategy";
  const greeting = (() => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"; })();

  return (
    <>
      <PageHeader eyebrow="Dashboard" title={`${greeting}${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        subtitle="Your research desk at a glance — strategies, recent backtests and paper performance."
        actions={<>
          <Link href="/app/waveai" className="btn-ghost"><Sparkles size={15} /> Ask WaveAI</Link>
          <Link href="/app/strategies/edit" className="btn-primary"><Plus size={15} /> New strategy</Link>
        </>} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {strategies.loading ? <Skeleton className="h-[92px] rounded-2xl" /> : <Stat label="Strategies" value={strategies.error ? "—" : strategies.data?.length ?? 0} sub="in your library" />}
        {backtests.loading ? <Skeleton className="h-[92px] rounded-2xl" /> : <Stat label="Backtests run" value={backtests.error ? "—" : backtests.data?.length ?? 0} sub="all time" />}
        {paper.loading ? <Skeleton className="h-[92px] rounded-2xl" /> : <Stat label="Paper capital" value={paper.error ? "—" : inr(capital)} sub={`${paper.data?.length ?? 0} account(s)`} />}
        {paper.loading ? <Skeleton className="h-[92px] rounded-2xl" /> : <Stat label="Paper P&L" value={paper.error ? "—" : inr(totalPaper)} tone={totalPaper > 0 ? "up" : totalPaper < 0 ? "down" : "neutral"} sub="realised + unrealised" />}
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-[1.6fr_1fr]">
        <Card title="Recent backtests" action={<Link href="/app/backtest" className="text-xs text-accent hover:underline">Run backtest</Link>}>
          {backtests.loading ? <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-10" />)}</div>
            : backtests.error ? <ErrorBox message={backtests.error} onRetry={backtests.reload} />
            : recent.length === 0 ? <Empty icon={<FlaskConical size={18} />} title="No backtests yet" hint="Pick a strategy and run it against historical data." action={<Link href="/app/backtest" className="btn-primary">Run your first backtest</Link>} />
            : (
              <div className="-mx-5 overflow-x-auto">
                <table className="table-tw min-w-[560px]">
                  <thead><tr><th>Strategy</th><th>Symbol</th><th>Status</th><th className="!text-right">Net P&L</th><th className="!text-right">CAGR</th><th /></tr></thead>
                  <tbody>
                    {recent.map((b) => (
                      <tr key={b.id} className="hover:bg-raised/40">
                        <td className="font-medium">{stratName(b.strategy_id)}</td>
                        <td className="num text-muted">{b.symbol ?? "—"}</td>
                        <td><Badge tone={b.status === "failed" ? "down" : b.status === "completed" || b.status === "done" ? "up" : "neutral"}>{b.status}</Badge></td>
                        <td className={`num text-right ${signClass(b.metrics?.net_pnl)}`}>{inr(b.metrics?.net_pnl)}</td>
                        <td className="num text-right">{pct(b.metrics?.cagr)}</td>
                        <td className="text-right"><Link className="text-xs text-accent hover:underline" href={`/app/backtest?id=${encodeURIComponent(b.id)}`} aria-label={`Open backtest ${b.id}`}>Open</Link></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
        </Card>

        <div className="space-y-6">
          <Card title="Paper accounts" action={<Link href="/app/paper" className="text-xs text-accent hover:underline">Manage</Link>}>
            {paper.loading ? <Skeleton className="h-24" />
              : paper.error ? <ErrorBox message={paper.error} onRetry={paper.reload} />
              : !paper.data?.length ? <Empty icon={<Wallet size={18} />} title="No paper accounts" hint="Create a virtual account to rehearse strategies." action={<Link href="/app/paper" className="btn-ghost">Create account</Link>} />
              : (
                <ul className="divide-y divide-line/60">
                  {paper.data.map(([a, p]) => {
                    const t = p ? (p.total ?? (p.realized ?? 0) + (p.unrealized ?? 0)) : null;
                    return (
                      <li key={a.id} className="flex items-center justify-between py-2.5">
                        <div><div className="text-sm font-medium">{a.name}</div><div className="num text-xs text-subtle">{inr(a.virtual_capital)} virtual</div></div>
                        <div className={`num text-sm ${signClass(t)}`}>{t === null ? "—" : inr(t)}</div>
                      </li>
                    );
                  })}
                </ul>
              )}
          </Card>
          <Card title="Strategies" action={<Link href="/app/strategies" className="text-xs text-accent hover:underline">View all</Link>}>
            {strategies.loading ? <Skeleton className="h-24" />
              : strategies.error ? <ErrorBox message={strategies.error} onRetry={strategies.reload} />
              : !strategies.data?.length ? <Empty icon={<Workflow size={18} />} title="No strategies" action={<Link href="/app/strategies/edit" className="btn-ghost">Create strategy</Link>} />
              : (
                <ul className="space-y-1">
                  {strategies.data.slice(0, 5).map((s) => (
                    <li key={s.id}>
                      <Link href={`/app/strategies/edit?id=${encodeURIComponent(s.id)}`} className="flex items-center justify-between rounded-lg px-2 py-2 hover:bg-raised">
                        <span className="truncate text-sm">{s.name}</span>
                        <span className="flex items-center gap-2 text-xs text-subtle">v{s.latest_version} · {dt(s.updated_at)} <ArrowRight size={12} /></span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
          </Card>
        </div>
      </div>
    </>
  );
}
