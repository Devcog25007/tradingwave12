"use client";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useChartColors } from "./colors";
import { d, inr, num } from "@/lib/format";

const tickDate = (v: string) => d(v);

export function EquityChart({ data, height = 280 }: { data: { ts: string; equity: number }[]; height?: number }) {
  const c = useChartColors();
  return (
    <div style={{ height }} role="img" aria-label="Equity curve">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id="eqFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={c.accent} stopOpacity={0.35} />
              <stop offset="100%" stopColor={c.accent} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={c.line} strokeDasharray="2 4" vertical={false} />
          <XAxis dataKey="ts" tickFormatter={tickDate} stroke={c.muted} fontSize={11} tickLine={false} axisLine={false} minTickGap={40} />
          <YAxis stroke={c.muted} fontSize={11} tickLine={false} axisLine={false} width={72} tickFormatter={(v) => num(v, 0)} domain={["auto", "auto"]} />
          <Tooltip contentStyle={{ background: c.bg, border: `1px solid ${c.line}`, borderRadius: 10, fontSize: 12 }} labelFormatter={(l) => d(String(l))}
            formatter={(v: number) => [inr(v), "Equity"]} />
          <Area type="monotone" dataKey="equity" stroke={c.accent} strokeWidth={1.8} fill="url(#eqFill)" isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

export function DrawdownChart({ data, height = 160 }: { data: { ts: string; dd: number }[]; height?: number }) {
  const c = useChartColors();
  // Normalise to negative percent
  const rows = data.map((p) => { const v = Math.abs(p.dd) <= 1.5 ? p.dd * 100 : p.dd; return { ts: p.ts, dd: -Math.abs(v) }; });
  return (
    <div style={{ height }} role="img" aria-label="Drawdown">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={c.line} strokeDasharray="2 4" vertical={false} />
          <XAxis dataKey="ts" tickFormatter={tickDate} stroke={c.muted} fontSize={11} tickLine={false} axisLine={false} minTickGap={40} />
          <YAxis stroke={c.muted} fontSize={11} tickLine={false} axisLine={false} width={72} tickFormatter={(v) => `${num(v, 1)}%`} />
          <Tooltip contentStyle={{ background: c.bg, border: `1px solid ${c.line}`, borderRadius: 10, fontSize: 12 }} labelFormatter={(l) => d(String(l))}
            formatter={(v: number) => [`${num(v, 2)}%`, "Drawdown"]} />
          <Area type="monotone" dataKey="dd" stroke={c.down} strokeWidth={1.4} fill={c.downSoft} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
