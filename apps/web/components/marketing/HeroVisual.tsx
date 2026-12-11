"use client";
import { motion } from "framer-motion";
import { useMemo } from "react";

/* Illustrative-only hero visual. Deterministic pseudo-random walk — NOT market data. */
function prng(seed: number) {
  let s = seed >>> 0;
  return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
}

const drawVariants = { hidden: { pathLength: 0 }, show: { pathLength: 1 } };

const W = 640, H = 360, N = 46;

export function HeroVisual() {
  const { candles, equity, area, last } = useMemo(() => {
    const r = prng(20260);
    let p = 100;
    const cs: { o: number; h: number; l: number; c: number }[] = [];
    for (let i = 0; i < N; i++) {
      const drift = 0.35 + Math.sin(i / 6) * 0.6;
      const o = p;
      const c = o + (r() - 0.45) * 4 + drift * 0.6;
      const h = Math.max(o, c) + r() * 2.2;
      const l = Math.min(o, c) - r() * 2.2;
      cs.push({ o, h, l, c });
      p = c;
    }
    const min = Math.min(...cs.map((x) => x.l)), max = Math.max(...cs.map((x) => x.h));
    const y = (v: number) => 30 + (1 - (v - min) / (max - min)) * (H - 120);
    const step = (W - 40) / N;
    const candles = cs.map((x, i) => ({ x: 24 + i * step, w: step * 0.56, o: y(x.o), c: y(x.c), h: y(x.h), l: y(x.l), up: x.c >= x.o }));
    // equity curve: smoothed cumulative, rising
    let e = 0; const eq: [number, number][] = [];
    for (let i = 0; i < N; i++) { e += (r() - 0.3) * 1.4 + 0.25; eq.push([24 + i * step + step * 0.28, e]); }
    const emin = Math.min(...eq.map((q) => q[1])), emax = Math.max(...eq.map((q) => q[1]));
    const ey = (v: number) => H - 26 - ((v - emin) / (emax - emin)) * 120;
    const pts = eq.map(([x, v]) => [x, ey(v)] as [number, number]);
    const d = pts.map((pt, i) => {
      if (i === 0) return `M${pt[0]},${pt[1]}`;
      const prev = pts[i - 1];
      const cx = (prev[0] + pt[0]) / 2;
      return `C${cx},${prev[1]} ${cx},${pt[1]} ${pt[0]},${pt[1]}`;
    }).join(" ");
    const area = `${d} L${pts[pts.length - 1][0]},${H - 10} L${pts[0][0]},${H - 10} Z`;
    return { candles, equity: d, area, last: pts[pts.length - 1] };
  }, []);

  return (
    <div className="relative">
      <div className="absolute -inset-8 -z-10 rounded-[40px] bg-[radial-gradient(60%_60%_at_60%_40%,rgb(var(--accent)/0.20),transparent_70%)] blur-2xl" aria-hidden />
      <div className="glass overflow-hidden">
        <div className="flex items-center justify-between border-b border-line/60 px-4 py-2.5">
          <div className="flex items-center gap-2 text-xs">
            <span className="num font-medium">NSE:NIFTY-FUT</span>
            <span className="chip">15m</span>
            <span className="chip">EMA 9 × 21</span>
          </div>
          <span className="text-[10px] uppercase tracking-[0.18em] text-subtle">Illustrative</span>
        </div>
        <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img" aria-label="Illustrative candlestick chart with a rising strategy equity curve">
          <defs>
            <linearGradient id="hvEq" x1="0" x2="1">
              <stop offset="0" stopColor="rgb(var(--accent-2))" />
              <stop offset="1" stopColor="rgb(var(--accent))" />
            </linearGradient>
            <linearGradient id="hvArea" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="rgb(var(--accent))" stopOpacity="0.28" />
              <stop offset="1" stopColor="rgb(var(--accent))" stopOpacity="0" />
            </linearGradient>
          </defs>
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <line key={i} x1="0" x2={W} y1={30 + i * 58} y2={30 + i * 58} stroke="rgb(var(--grid) / 0.08)" strokeDasharray="2 6" />
          ))}
          {candles.map((k, i) => (
            <motion.g key={i} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 + i * 0.018, duration: 0.35 }}>
              <line x1={k.x + k.w / 2} x2={k.x + k.w / 2} y1={k.h} y2={k.l} stroke={k.up ? "rgb(var(--up) / 0.7)" : "rgb(var(--down) / 0.7)"} strokeWidth="1" />
              <rect x={k.x} width={k.w} y={Math.min(k.o, k.c)} height={Math.max(1.5, Math.abs(k.c - k.o))} rx="1.2"
                fill={k.up ? "rgb(var(--up) / 0.85)" : "rgb(var(--down) / 0.85)"} />
            </motion.g>
          ))}
          <motion.path d={area} fill="url(#hvArea)" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 1.6, duration: 0.8 }} />
          <motion.path d={equity} fill="none" stroke="url(#hvEq)" strokeWidth="2.4" strokeLinecap="round"
            variants={drawVariants} initial="hidden" animate="show" transition={{ delay: 0.6, duration: 1.8, ease: [0.22, 1, 0.36, 1] }} />
          <motion.circle cx={last[0]} cy={last[1]} r="4" fill="rgb(var(--accent))" initial={{ scale: 0 }} animate={{ scale: [0, 1.4, 1] }} transition={{ delay: 2.3, duration: 0.5 }} />
          <motion.circle cx={last[0]} cy={last[1]} r="4" fill="none" stroke="rgb(var(--accent))" initial={{ opacity: 0.8, scale: 1 }}
            animate={{ opacity: 0, scale: 3.2 }} transition={{ delay: 2.6, duration: 1.8, repeat: Infinity }} style={{ transformOrigin: `${last[0]}px ${last[1]}px` }} />
        </svg>
        <div className="grid grid-cols-3 divide-x divide-line/60 border-t border-line/60 text-center">
          {[["Backtest", "deterministic"], ["Charges", "STT · GST · stamp"], ["Paper", "bar-by-bar"]].map(([k, v]) => (
            <div key={k} className="px-2 py-2.5">
              <div className="label !text-[10px]">{k}</div>
              <div className="mt-0.5 text-xs text-muted">{v}</div>
            </div>
          ))}
        </div>
      </div>
      <motion.div initial={{ opacity: 0, x: 20 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 2.2 }}
        className="glass absolute -right-3 top-16 hidden px-3 py-2 sm:block md:-right-8">
        <div className="label !text-[10px]">Signal</div>
        <div className="num text-sm font-medium text-up">EMA9 ↗ EMA21</div>
      </motion.div>
      <motion.div initial={{ opacity: 0, x: -20 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 2.5 }}
        className="glass absolute -left-3 bottom-20 hidden px-3 py-2 sm:block md:-left-8">
        <div className="label !text-[10px]">Risk</div>
        <div className="num text-sm font-medium">SL 1.0% · TGT 2.0%</div>
      </motion.div>
    </div>
  );
}
