"use client";
import type { Indicator, Operand, PriceField } from "@/lib/api";
import { defaultParams } from "./model";

export function OperandPicker({ value, onChange, indicators, label }: { value: Operand; onChange: (o: Operand) => void; indicators: Indicator[]; label: string }) {
  const kind = "ind" in value ? "ind" : "price" in value ? "price" : "value";
  const ind = "ind" in value ? indicators.find((i) => i.name === value.ind) : undefined;
  const indOptions = "ind" in value && !ind ? [...indicators, { name: value.ind, label: value.ind.toUpperCase(), params: [], outputs: [] }] : indicators;

  return (
    <fieldset className="min-w-0 flex-1 space-y-2 rounded-xl border border-line/70 bg-bg/40 p-2.5">
      <legend className="sr-only">{label}</legend>
      <div className="grid grid-cols-[96px_minmax(88px,1fr)] gap-1.5">
        <select aria-label={`${label} type`} className="input h-8 px-2 py-1 text-xs" value={kind}
          onChange={(e) => {
            const k = e.target.value;
            if (k === "ind") { const first = indicators[0]; onChange({ ind: first?.name ?? "ema", params: first ? defaultParams(first) : { period: 14 } }); }
            else if (k === "price") onChange({ price: "close" });
            else onChange({ value: 0 });
          }}>
          <option value="ind">Indicator</option><option value="price">Price</option><option value="value">Value</option>
        </select>
        {"ind" in value && (
          <select aria-label={`${label} indicator`} className="input h-8 min-w-0 px-2 py-1 text-xs" value={value.ind}
            onChange={(e) => { const n = indOptions.find((i) => i.name === e.target.value); onChange({ ind: e.target.value, params: defaultParams(n as Indicator) }); }}>
            {indOptions.map((i) => <option key={i.name} value={i.name}>{i.label || i.name}</option>)}
          </select>
        )}
        {"price" in value && (
          <select aria-label={`${label} price field`} className="input h-8 min-w-0 px-2 py-1 text-xs" value={value.price} onChange={(e) => onChange({ price: e.target.value as PriceField })}>
            {["close", "open", "high", "low"].map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        )}
        {"value" in value && (
          <input aria-label={`${label} value`} type="number" step="any" className="input num h-8 min-w-0 px-2 py-1 text-xs" value={value.value}
            onChange={(e) => onChange({ value: e.target.value === "" ? 0 : Number(e.target.value) })} />
        )}
      </div>
      {"ind" in value && (ind?.params.length || Object.keys(value.params ?? {}).length || (ind?.outputs.length ?? 0) > 1) ? (
        <div className="flex flex-wrap gap-1.5">
          {(ind?.params ?? Object.keys(value.params ?? {}).map((k) => ({ name: k, type: "number", default: value.params[k] }))).map((p) => (
            <label key={p.name} className="flex items-center gap-1 rounded-md border border-line/70 bg-surface px-1.5 text-[11px] text-subtle">
              {p.name}
              <input type={p.type === "string" ? "text" : "number"} step="any" aria-label={`${label} ${p.name}`}
                className="num w-14 bg-transparent py-1 text-xs text-fg focus:outline-none"
                value={value.params?.[p.name] ?? p.default}
                onChange={(e) => onChange({ ...value, params: { ...value.params, [p.name]: p.type === "string" ? e.target.value : e.target.value === "" ? "" : Number(e.target.value) } })} />
            </label>
          ))}
          {ind && ind.outputs.length > 1 && (
            <select aria-label={`${label} output`} className="rounded-md border border-line/70 bg-surface px-1.5 py-1 text-[11px]" value={value.output ?? ""}
              onChange={(e) => onChange({ ...value, output: e.target.value || undefined })}>
              <option value="">{ind.outputs[0]} (default)</option>
              {ind.outputs.slice(1).map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          )}
        </div>
      ) : null}
    </fieldset>
  );
}
