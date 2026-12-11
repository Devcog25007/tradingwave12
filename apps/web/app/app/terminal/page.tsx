"use client";
import { useEffect, useState } from "react";
import { Star, X } from "lucide-react";
import { api, errMsg, type Bar } from "@/lib/api";
import { cn, num, signClass } from "@/lib/format";
import { CandleChart } from "@/components/charts/CandleChart";
import { InstrumentSearch, instrumentKey } from "@/components/InstrumentSearch";
import { ErrorBox, Loading, PageHeader, SyntheticBadge } from "@/components/ui";

const DEFAULT_WATCH = ["NSE:RELIANCE", "NSE:TCS", "NSE:HDFCBANK", "NSE:INFY", "NSE:NIFTY"];
const TFS = ["5m", "15m", "1h", "1d"];
const WKEY = "tw.watchlist";
const daysFor = (tf: string) => (tf === "1d" ? 365 : tf === "1h" ? 60 : tf === "15m" ? 20 : 7);

export default function TerminalPage() {
  const [watch, setWatch] = useState<string[]>(DEFAULT_WATCH);
  const [sym, setSym] = useState(DEFAULT_WATCH[0]);
  const [tf, setTf] = useState("1d");
  const [bars, setBars] = useState<Bar[]>([]);
  const [synthetic, setSynthetic] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => { try { const w = JSON.parse(localStorage.getItem(WKEY) || "null"); if (Array.isArray(w) && w.length) { setWatch(w); setSym(w[0]); } } catch { /* ignore */ } }, []);
  const saveWatch = (w: string[]) => { setWatch(w); try { localStorage.setItem(WKEY, JSON.stringify(w)); } catch { /* ignore */ } };

  useEffect(() => {
    let off = false;
    setLoading(true); setErr(null);
    const end = new Date(); const start = new Date(end.getTime() - daysFor(tf) * 864e5);
    api.bars({ symbol: sym, timeframe: tf, start: start.toISOString().slice(0, 10), end: end.toISOString().slice(0, 10) })
      .then((r) => { if (!off) { setBars(r.bars); setSynthetic(r.synthetic); } })
      .catch((e) => { if (!off) { setErr(errMsg(e)); setBars([]); } })
      .finally(() => { if (!off) setLoading(false); });
    return () => { off = true; };
  }, [sym, tf]);

  const last = bars[bars.length - 1], prev = bars[bars.length - 2];
  const chg = last && prev ? last.c - prev.c : null;
  const chgPct = chg !== null && prev ? (chg / prev.c) * 100 : null;

  return (
    <>
      <PageHeader eyebrow="Markets" title="Terminal" subtitle="Charts and watchlist. Market data is synthetic until a licensed vendor feed is connected." />
      <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
        <aside className="panel p-3" aria-label="Watchlist">
          <div className="mb-2 flex items-center gap-1.5 px-1 text-sm font-semibold"><Star size={14} className="text-accent" /> Watchlist</div>
          <InstrumentSearch className="mb-2" placeholder="Add symbol…" onSelect={(i) => { const k = instrumentKey(i); if (!watch.includes(k)) saveWatch([...watch, k]); setSym(k); }} />
          <ul className="space-y-0.5">
            {watch.map((w) => (
              <li key={w} className="group flex items-center">
                <button onClick={() => setSym(w)} aria-current={w === sym} className={cn("num flex-1 rounded-lg px-2.5 py-2 text-left text-sm", w === sym ? "bg-raised text-fg" : "text-muted hover:bg-raised/60")}>{w}</button>
                <button aria-label={`Remove ${w} from watchlist`} onClick={() => saveWatch(watch.filter((x) => x !== w))} className="p-1.5 text-subtle opacity-0 transition hover:text-down focus:opacity-100 group-hover:opacity-100"><X size={12} /></button>
              </li>
            ))}
          </ul>
        </aside>
        <section className="panel min-w-0 p-4">
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <h2 className="num text-lg font-semibold">{sym}</h2>
            {last && <span className="num text-lg">{num(last.c)}</span>}
            {chg !== null && <span className={`num text-sm ${signClass(chg)}`}>{chg >= 0 ? "+" : ""}{num(chg)} ({num(chgPct)}%)</span>}
            {synthetic && <SyntheticBadge />}
            <div className="ml-auto inline-flex rounded-lg border border-line p-0.5" role="radiogroup" aria-label="Timeframe">
              {TFS.map((t) => <button key={t} role="radio" aria-checked={tf === t} onClick={() => setTf(t)} className={cn("num rounded-md px-2.5 py-1 text-xs", tf === t ? "bg-accent/15 text-accent" : "text-muted")}>{t}</button>)}
            </div>
          </div>
          {loading ? <Loading label="Loading bars" /> : err ? <ErrorBox message={err} /> : bars.length === 0 ? <p className="py-16 text-center text-sm text-muted">No bars returned for {sym} on {tf}.</p> : <CandleChart bars={bars} />}
          {last && (
            <dl className="num mt-3 grid grid-cols-2 gap-3 border-t border-line/60 pt-3 text-xs sm:grid-cols-5">
              {[["Open", last.o], ["High", last.h], ["Low", last.l], ["Close", last.c], ["Volume", last.v]].map(([k, v]) => (
                <div key={k as string}><dt className="label !text-[10px]">{k as string}</dt><dd className="mt-0.5">{k === "Volume" ? Number(v).toLocaleString("en-IN") : num(v as number)}</dd></div>
              ))}
            </dl>
          )}
        </section>
      </div>
    </>
  );
}
