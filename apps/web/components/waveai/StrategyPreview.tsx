"use client";
import { useState } from "react";
import { motion } from "framer-motion";
import { Blocks, Braces, CircleCheck, FlaskConical, Loader2, TriangleAlert } from "lucide-react";
import type { AiStrategyDraft, Condition, Operand } from "@/lib/api";
import { cn } from "@/lib/format";
import { EngineBadge } from "@/components/ProviderChain";

const OPS: Record<string, string> = { ">": ">", "<": "<", ">=": "≥", "<=": "≤", crosses_above: "crosses above", crosses_below: "crosses below" };

function operand(o: Operand): string {
  if ("value" in o) return String(o.value);
  if ("price" in o) return o.price.charAt(0).toUpperCase() + o.price.slice(1);
  const params = Object.values(o.params ?? {}).join(", ");
  return `${o.ind.toUpperCase()}${params ? `(${params})` : ""}${o.output && o.output !== o.ind ? `.${o.output}` : ""}`;
}

function Rules({ title, logic, conditions }: { title: string; logic: string; conditions: Condition[] }) {
  return (
    <div>
      <div className="label !text-[10px]">{title}{conditions.length > 1 ? ` · ${logic}` : ""}</div>
      {conditions.length === 0 ? <p className="mt-1 text-xs text-subtle">None (risk exits only)</p> : (
        <ul className="mt-1.5 space-y-1">
          {conditions.map((c, i) => (
            <li key={i} className="num flex flex-wrap items-center gap-1.5 text-[12px]">
              <span className="rounded-md border border-line/70 bg-bg/50 px-1.5 py-0.5">{operand(c.left)}</span>
              <span className="text-accent">{OPS[c.op] ?? c.op}</span>
              <span className="rounded-md border border-line/70 bg-bg/50 px-1.5 py-0.5">{operand(c.right)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Inline preview of a WaveAI strategy draft. Only a validated draft can be opened or backtested. */
export function StrategyPreview({ draft, savedId, busy, onOpen, onBacktest, canWrite }: {
  draft: AiStrategyDraft; savedId?: string | null; busy?: boolean; canWrite: boolean;
  onOpen: () => void; onBacktest: () => void;
}) {
  const [showJson, setShowJson] = useState(false);
  const d = draft.dsl;
  const risk = d.risk ?? { stop_loss_pct: null, target_pct: null, trailing_sl_pct: null, partial_booking: [] };
  const sizing = d.sizing ? (d.sizing.mode === "pct_capital" ? `${d.sizing.value}% of capital` : `${d.sizing.value} ${String(d.sizing.mode).replace(/_/g, " ")}`) : "—";
  const ready = draft.valid;
  return (
    <motion.section initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, ease: "easeOut" }}
      aria-label="Strategy preview"
      className={cn("relative overflow-hidden rounded-2xl border bg-surface", ready ? "border-accent/40" : "border-warn/40")}>
      <div aria-hidden className={cn("absolute inset-x-0 top-0 h-px bg-gradient-to-r", ready ? "from-transparent via-accent to-transparent" : "from-transparent via-warn to-transparent")} />
      <header className="flex flex-wrap items-start gap-3 border-b border-line/60 px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="label !text-[10px]">Strategy draft</div>
          <h3 className="mt-0.5 truncate text-sm font-semibold">{d.name || "Untitled draft"}</h3>
        </div>
        <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium",
          ready ? "border-up/40 bg-up/10 text-up" : "border-warn/40 bg-warn/10 text-warn")}>
          {ready ? <CircleCheck size={12} aria-hidden /> : <TriangleAlert size={12} aria-hidden />}
          {ready ? "Validated" : "Needs input"}
        </span>
      </header>
      <div className="space-y-3 px-4 py-3">
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {(d.instruments ?? []).map((s) => <span key={s} className="chip num !text-[11px] text-fg">{s}</span>)}
          <span className="chip num !text-[11px]">{d.timeframe}</span>
          <span className={cn("chip !text-[11px]", d.entry?.side === "short" ? "border-down/40 text-down" : "border-up/40 text-up")}>{d.entry?.side ?? "long"}</span>
          {d.session && <span className="chip !text-[11px]">intraday · square-off {d.session.square_off}</span>}
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Rules title="Entry" logic={d.entry?.logic ?? "AND"} conditions={d.entry?.conditions ?? []} />
          <Rules title="Exit" logic={d.exit?.logic ?? "OR"} conditions={d.exit?.conditions ?? []} />
        </div>
        <dl className="grid grid-cols-2 gap-2 rounded-xl border border-line/60 bg-raised/30 p-2.5 text-[11.5px] sm:grid-cols-4">
          {[["Stop loss", risk.stop_loss_pct], ["Target", risk.target_pct], ["Trailing SL", risk.trailing_sl_pct]].map(([k, v]) => (
            <div key={k as string}><dt className="text-subtle">{k}</dt><dd className="num font-medium">{v == null ? "—" : `${v}%`}</dd></div>
          ))}
          <div><dt className="text-subtle">Sizing</dt><dd className="num font-medium">{sizing}</dd></div>
        </dl>
        {draft.preview && ready && <p className="text-xs leading-relaxed text-muted">{draft.preview}</p>}
        {draft.needs_input?.length > 0 && (
          <div className="rounded-xl border border-warn/40 bg-warn/[0.07] p-2.5 text-xs">
            <div className="font-semibold text-warn">To finish this strategy, tell me:</div>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">{draft.needs_input.map((n) => <li key={n}>{n}</li>)}</ul>
          </div>
        )}
        {draft.assumptions?.length > 0 && (
          <details className="text-xs text-muted">
            <summary className="cursor-pointer select-none">Defaults applied ({draft.assumptions.length})</summary>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">{draft.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          </details>
        )}
        {showJson && <pre className="num max-h-64 overflow-auto rounded-xl border border-line/60 bg-bg/70 p-2.5 text-[10.5px]">{JSON.stringify(d, null, 2)}</pre>}
      </div>
      <footer className="flex flex-wrap items-center gap-2 border-t border-line/60 bg-raised/20 px-4 py-2.5">
        <EngineBadge engine={draft.engine} provider={draft.provider} model={draft.model} />
        <button type="button" className="btn-ghost h-8 px-2.5 text-xs" onClick={() => setShowJson(!showJson)} aria-pressed={showJson}><Braces size={13} /> DSL</button>
        <div className="ml-auto flex flex-wrap gap-2">
          <button type="button" className="btn-ghost h-8 px-3 text-xs" onClick={onOpen} disabled={!ready}
            title={ready ? undefined : "Answer the open questions first"}><Blocks size={13} /> Open in builder</button>
          {canWrite && (
            <button type="button" className="btn-primary h-8 px-3 text-xs" onClick={onBacktest} disabled={!ready || busy}
              title={savedId ? "Propose a backtest (you confirm it)" : "Save the draft, then propose a backtest (you confirm each)"}>
              {busy ? <Loader2 size={13} className="animate-spin" /> : <FlaskConical size={13} />} Backtest
            </button>
          )}
        </div>
      </footer>
    </motion.section>
  );
}
