import type { Condition, Indicator, Operand, StrategyDSL } from "@/lib/api";

export type Cond = Condition & { __id: string };
export type Side = "entry" | "exit";
export interface BuilderModel extends Omit<StrategyDSL, "entry" | "exit"> {
  entry: Omit<StrategyDSL["entry"], "conditions"> & { conditions: Cond[] };
  exit: Omit<StrategyDSL["exit"], "conditions"> & { conditions: Cond[] };
}

let seq = 0;
export const uid = () => `c${Date.now().toString(36)}${(seq++).toString(36)}`;

export function fromDsl(d: StrategyDSL): BuilderModel {
  const safe = (g: { conditions?: Condition[] } | undefined) => (g?.conditions ?? []).map((c) => ({ ...c, __id: uid() }));
  return {
    ...d,
    instruments: d.instruments ?? [],
    entry: { side: d.entry?.side ?? "long", logic: d.entry?.logic ?? "AND", conditions: safe(d.entry) },
    exit: { logic: d.exit?.logic ?? "OR", conditions: safe(d.exit) },
    risk: Object.assign({ stop_loss_pct: null, target_pct: null, trailing_sl_pct: null, partial_booking: [] }, d.risk ?? {}),
    sizing: d.sizing ?? { mode: "pct_capital", value: 10 },
    session: d.session ?? { start: "09:20", end: "15:10", square_off: "15:15" },
  };
}

export function toDsl(m: BuilderModel): StrategyDSL {
  const strip = (cs: Cond[]): Condition[] => cs.map(({ __id: _drop, ...c }) => { void _drop; return c; });
  return { ...m, schema_version: "1.0", entry: { ...m.entry, conditions: strip(m.entry.conditions) }, exit: { ...m.exit, conditions: strip(m.exit.conditions) } };
}

export function defaultParams(ind: Indicator | undefined): Record<string, number | string> {
  const p: Record<string, number | string> = {};
  ind?.params.forEach((x) => { p[x.name] = x.default; });
  return p;
}

export interface Template { key: string; label: string; hint: string; make: () => Condition }
export const templates: Template[] = [
  { key: "cross", label: "Indicator crossover", hint: "EMA 9 crosses above EMA 21",
    make: () => ({ left: { ind: "ema", params: { period: 9 } }, op: "crosses_above", right: { ind: "ema", params: { period: 21 } } }) },
  { key: "threshold", label: "Oscillator threshold", hint: "RSI 14 below 30",
    make: () => ({ left: { ind: "rsi", params: { period: 14 } }, op: "<", right: { value: 30 } }) },
  { key: "price-ind", label: "Price vs indicator", hint: "Close above SMA 50",
    make: () => ({ left: { price: "close" }, op: ">", right: { ind: "sma", params: { period: 50 } } }) },
  { key: "price-val", label: "Price vs level", hint: "Close above a fixed level",
    make: () => ({ left: { price: "close" }, op: ">", right: { value: 100 } }) },
];

export const OPS: { v: Condition["op"]; l: string }[] = [
  { v: "crosses_above", l: "crosses above" }, { v: "crosses_below", l: "crosses below" },
  { v: ">", l: ">" }, { v: "<", l: "<" }, { v: ">=", l: "≥" }, { v: "<=", l: "≤" },
];

export function operandLabel(o: Operand): string {
  if ("ind" in o) return `${o.ind.toUpperCase()}(${Object.values(o.params ?? {}).join(",")})${o.output ? "." + o.output : ""}`;
  if ("price" in o) return o.price;
  return String(o.value);
}

export const TIMEFRAMES = ["1m", "3m", "5m", "15m", "30m", "1h", "1d"];
