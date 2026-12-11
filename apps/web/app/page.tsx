"use client";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  ArrowRight, Blocks, Bot, BrainCircuit, CandlestickChart, FlaskConical, Gauge, LineChart, Lock, PlugZap,
  Rocket, ScanSearch, ShieldCheck, SlidersHorizontal, Sparkles, TerminalSquare, Wallet,
} from "lucide-react";
import { HeroVisual } from "@/components/marketing/HeroVisual";
import { SiteFooter, SiteHeader } from "@/components/marketing/SiteChrome";
import { PricingPlans } from "@/components/marketing/PricingPlans";

const fade = { initial: { opacity: 0, y: 14 }, whileInView: { opacity: 1, y: 0 }, viewport: { once: true, margin: "-60px" }, transition: { duration: 0.5, ease: [0.22, 1, 0.36, 1] } } as const;

const flow = [
  { k: "Create", icon: Blocks, t: "Visual blocks, plain English or JSON DSL — one strategy model." },
  { k: "Backtest", icon: FlaskConical, t: "Deterministic engine with Indian charges, slippage and sessions." },
  { k: "Analyze", icon: LineChart, t: "CAGR, Sharpe, Sortino, drawdown, expectancy, trade ledger." },
  { k: "Paper trade", icon: Wallet, t: "Virtual capital, bar-by-bar fills, positions and P&L." },
  { k: "Connect broker", icon: PlugZap, t: "Zerodha, Upstox, Angel One, Dhan, Fyers adapters." },
  { k: "Deploy", icon: Rocket, t: "Exchange-tagged algos with pre-trade risk checks." },
  { k: "Monitor", icon: Gauge, t: "Live OMS, kill switch, alerts and an immutable audit trail." },
  { k: "Optimize", icon: SlidersHorizontal, t: "Iterate parameters, compare versions, re-validate." },
];

const modules = [
  { icon: Blocks, t: "Visual Strategy Builder", d: "Drag condition blocks, nest AND/OR groups, set stop-loss, target, trailing and partial booking — compiles to a versioned DSL." },
  { icon: Sparkles, t: "AI Strategy Drafting", d: "Describe an idea in plain English. WaveAI drafts rules, flags what's missing, and never places a trade on its own." },
  { icon: FlaskConical, t: "Backtesting Engine", d: "Reproducible runs with a result hash, STT/GST/stamp-duty models for intraday, delivery and F&O." },
  { icon: Wallet, t: "Paper Trading", d: "Rehearse deployments with virtual capital before a single rupee is at risk." },
  { icon: CandlestickChart, t: "Trading Terminal", d: "Watchlists and candlestick charts across NSE, BSE and MCX instruments." },
  { icon: ShieldCheck, t: "Risk & Audit", d: "Hash-chained audit log, MFA, role-based access and per-strategy risk limits." },
];

const markets = [
  { n: "NSE Equity", s: "live-ready", india: true }, { n: "NSE F&O", s: "live-ready", india: true }, { n: "BSE", s: "live-ready", india: true },
  { n: "MCX Commodities", s: "live-ready", india: true }, { n: "Currency derivatives", s: "permitted ETCD", india: true },
  { n: "US equities", s: "coming", india: false }, { n: "EU & Asia", s: "coming", india: false }, { n: "Crypto / FX", s: "per jurisdiction", india: false },
];


export default function Landing() {
  return (
    <>
      <SiteHeader />
      <main id="main">
        {/* HERO */}
        <section className="relative overflow-hidden">
          <div className="grid-bg absolute inset-0 [mask-image:radial-gradient(70%_60%_at_50%_30%,black,transparent)]" aria-hidden />
          <div className="relative mx-auto grid max-w-7xl items-center gap-14 px-5 pb-20 pt-14 md:px-8 lg:grid-cols-[1.05fr_1fr] lg:pb-28 lg:pt-24">
            <div>
              <motion.div {...fade} className="inline-flex items-center gap-2 rounded-full border border-line bg-surface/60 px-3 py-1 text-xs text-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-accent" /> India-first algorithmic trading · NSE · BSE · MCX
              </motion.div>
              <motion.h1 {...fade} transition={{ ...fade.transition, delay: 0.05 }}
                className="mt-6 text-[40px] font-semibold leading-[1.04] tracking-[-0.035em] sm:text-5xl lg:text-[64px]">
                Trade smarter.<br />
                <span className="bg-gradient-to-r from-accent to-accent2 bg-clip-text text-transparent">Automate better.</span>
              </motion.h1>
              <motion.p {...fade} transition={{ ...fade.transition, delay: 0.1 }} className="mt-6 max-w-xl text-base leading-relaxed text-muted md:text-lg">
                Build rules-based strategies visually, in plain English or in code. Backtest them with real Indian charges, rehearse in paper trading,
                and graduate to broker execution when regulation allows.
              </motion.p>
              <motion.div {...fade} transition={{ ...fade.transition, delay: 0.15 }} className="mt-8 flex flex-wrap gap-3">
                <Link href="/signup" className="btn-primary h-11 px-5">Start building <ArrowRight size={16} /></Link>
                <Link href="/#flow" className="btn-ghost h-11 px-5">See the workflow</Link>
              </motion.div>
              <motion.dl {...fade} transition={{ ...fade.transition, delay: 0.2 }} className="mt-12 grid max-w-lg grid-cols-3 gap-6 border-t border-line/60 pt-6">
                {[["8", "stage pipeline"], ["5", "Indian brokers mapped"], ["100%", "reproducible backtests"]].map(([v, l]) => (
                  <div key={l}><dt className="sr-only">{l}</dt><dd className="num text-2xl font-semibold">{v}</dd><div className="mt-1 text-xs text-muted">{l}</div></div>
                ))}
              </motion.dl>
            </div>
            <motion.div initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}>
              <HeroVisual />
            </motion.div>
          </div>
        </section>

        {/* FLOW */}
        <section id="flow" className="scroll-mt-20 border-t border-line/60 py-20 md:py-28">
          <div className="mx-auto max-w-7xl px-5 md:px-8">
            <motion.div {...fade} className="max-w-2xl">
              <div className="label">The pipeline</div>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">From idea to execution, one disciplined path.</h2>
              <p className="mt-4 text-muted">Every strategy moves through the same gates. Nothing reaches a broker without being backtested and rehearsed first.</p>
            </motion.div>
            <ol className="relative mt-14 grid gap-px overflow-hidden rounded-2xl border border-line/70 bg-line/70 sm:grid-cols-2 lg:grid-cols-4">
              {flow.map((s, i) => (
                <motion.li key={s.k} {...fade} transition={{ ...fade.transition, delay: i * 0.04 }} className="group relative bg-surface p-6 transition hover:bg-raised">
                  <div className="flex items-center justify-between">
                    <span className="num text-xs text-subtle">{String(i + 1).padStart(2, "0")}</span>
                    <s.icon size={18} className="text-accent" aria-hidden />
                  </div>
                  <h3 className="mt-8 text-sm font-semibold uppercase tracking-[0.12em]">{s.k}</h3>
                  <p className="mt-2 text-sm text-muted">{s.t}</p>
                  {i >= 4 && i <= 5 && <span className="mt-3 inline-flex items-center gap-1 text-[11px] text-warn"><Lock size={11} /> Regulatory gate</span>}
                </motion.li>
              ))}
            </ol>
          </div>
        </section>

        {/* MODULES */}
        <section id="modules" className="scroll-mt-20 border-t border-line/60 py-20 md:py-28">
          <div className="mx-auto max-w-7xl px-5 md:px-8">
            <motion.div {...fade} className="flex flex-col justify-between gap-6 md:flex-row md:items-end">
              <div className="max-w-2xl">
                <div className="label">Modules</div>
                <h2 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">An institutional stack, sized for one trader.</h2>
              </div>
              <Link href="/signup" className="btn-ghost self-start md:self-auto">Explore the app <ArrowRight size={14} /></Link>
            </motion.div>
            <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {modules.map((m, i) => (
                <motion.article key={m.t} {...fade} transition={{ ...fade.transition, delay: i * 0.05 }} className="panel group p-6 transition hover:border-accent/50">
                  <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-raised text-accent"><m.icon size={18} /></div>
                  <h3 className="mt-5 font-semibold tracking-tight">{m.t}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{m.d}</p>
                </motion.article>
              ))}
            </div>
            <div className="mt-4 grid gap-4 md:grid-cols-3">
              {[[BrainCircuit, "WaveAI", "Explains metrics and drafts rules. Not investment advice."], [TerminalSquare, "Strategy DSL v1", "Versioned JSON — diffable, portable, auditable."], [ScanSearch, "Indicator library", "EMA, SMA, RSI, MACD, Bollinger, ATR, VWAP, Supertrend and more."]].map(([I, t, d]) => {
                const Icon = I as typeof Bot;
                return (
                  <div key={t as string} className="flex items-start gap-3 rounded-2xl border border-line/60 p-5">
                    <Icon size={18} className="mt-0.5 text-accent2" />
                    <div><div className="text-sm font-medium">{t as string}</div><div className="mt-1 text-sm text-muted">{d as string}</div></div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* MARKETS */}
        <section id="markets" className="scroll-mt-20 border-t border-line/60 py-20 md:py-28">
          <div className="mx-auto grid max-w-7xl gap-12 px-5 md:px-8 lg:grid-cols-[1fr_1.3fr]">
            <motion.div {...fade}>
              <div className="label">Markets</div>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">India first. The world next.</h2>
              <p className="mt-4 text-muted">Jurisdiction, currency, trading calendar, charges and eligibility are data-driven — new markets are added per jurisdiction after legal review.</p>
            </motion.div>
            <motion.ul {...fade} className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {markets.map((m) => (
                <li key={m.n} className={`flex items-center justify-between rounded-xl border px-4 py-3 ${m.india ? "border-line bg-surface" : "border-dashed border-line/70 text-muted"}`}>
                  <span className="text-sm font-medium">{m.n}</span>
                  <span className={`text-[11px] uppercase tracking-wider ${m.india ? "text-accent" : "text-subtle"}`}>{m.india ? "India" : m.s}</span>
                </li>
              ))}
            </motion.ul>
          </div>
        </section>

        {/* PRICING */}
        <section id="pricing" className="scroll-mt-20 border-t border-line/60 py-20 md:py-28">
          <div className="mx-auto max-w-7xl px-5 md:px-8">
            <motion.div {...fade} className="mx-auto max-w-2xl text-center">
              <div className="label">Pricing</div>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">Start free. Upgrade when you outgrow it.</h2>
              <p className="mt-4 text-muted">Prices in rupees before 18% GST. Pro and Elite include a 14-day free trial.</p>
            </motion.div>
            <div className="mt-10"><PricingPlans compact /></div>
            <div className="mt-6 text-center"><Link href="/pricing" className="btn-ghost">Full pricing and billing FAQ <ArrowRight size={14} /></Link></div>
          </div>
        </section>

        {/* COMPLIANCE */}
        <section id="compliance" className="scroll-mt-20 border-t border-line/60 py-20">
          <div className="mx-auto max-w-7xl px-5 md:px-8">
            <motion.div {...fade} className="glass flex flex-col gap-6 p-6 md:flex-row md:items-center md:p-8">
              <div className="grid h-12 w-12 shrink-0 place-items-center rounded-xl border border-warn/40 bg-warn/10 text-warn"><ShieldCheck size={22} /></div>
              <div className="flex-1">
                <h2 className="text-lg font-semibold">Live trading is subject to SEBI regulations and broker approval.</h2>
                <p className="mt-1.5 text-sm text-muted">
                  Broker connections and live deployment remain disabled until legal and compliance review under the SEBI retail algo framework, exchange procedures,
                  RBI/FEMA, FIU-IND and DPDP is complete. Backtests and paper trading are simulations and do not guarantee future results. WaveAI output is not investment advice.
                </p>
              </div>
              <Link href="/signup" className="btn-ghost shrink-0">Get early access</Link>
            </motion.div>
          </div>
        </section>
      </main>
      <SiteFooter />
    </>
  );
}
