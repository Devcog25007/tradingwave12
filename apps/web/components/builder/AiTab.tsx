"use client";
import { useState } from "react";
import { AlertTriangle, Sparkles, Wand2 } from "lucide-react";
import { api, errMsg, type AiDraft, type StrategyDSL } from "@/lib/api";
import { ErrorBox } from "@/components/ui";
import { EngineBadge } from "@/components/ProviderChain";

const examples = [
  "Buy RELIANCE on 15m when EMA 9 crosses above EMA 21, exit on cross below, 1% stop loss, 2% target",
  "Short NIFTY futures on 5m when RSI 14 goes above 70, stop loss 0.5%, square off at 15:15",
  "Buy INFY daily when close is above SMA 200 and RSI 14 below 40, trailing stop 2%",
];

export function AiTab({ onApply }: { onApply: (dsl: StrategyDSL) => void }) {
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [draft, setDraft] = useState<AiDraft | null>(null);

  const run = async () => {
    if (!prompt.trim()) return;
    setBusy(true); setErr(null);
    try { setDraft(await api.ai.draft(prompt)); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <section className="panel p-5">
        <h3 className="flex items-center gap-2 text-sm font-semibold"><Sparkles size={15} className="text-accent" /> Describe your strategy</h3>
        <p className="mt-1 text-xs text-muted">WaveAI drafts rules from plain English. You review everything before it is saved. Not investment advice.</p>
        <label htmlFor="ai-prompt" className="sr-only">Strategy description</label>
        <textarea id="ai-prompt" rows={6} className="input mt-4 resize-y leading-relaxed" placeholder="e.g. Buy TCS on 15 minute candles when…"
          value={prompt} onChange={(e) => setPrompt(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) run(); }} />
        <div className="mt-3 flex flex-wrap gap-1.5">
          {examples.map((x) => <button key={x} className="chip max-w-full truncate text-left hover:border-accent/50 hover:text-fg" onClick={() => setPrompt(x)} title={x}>{x.slice(0, 48)}…</button>)}
        </div>
        <div className="mt-4 flex items-center gap-3">
          <button className="btn-primary" onClick={run} disabled={busy || !prompt.trim()}><Wand2 size={15} />{busy ? "Drafting…" : "Draft strategy"}</button>
          <span className="text-[11px] text-subtle">⌘/Ctrl + Enter</span>
        </div>
        {err && <div className="mt-4"><ErrorBox message={err} /></div>}
      </section>
      <section className="panel p-5">
        <h3 className="text-sm font-semibold">Draft preview</h3>
        {!draft ? <p className="mt-3 text-sm text-subtle">Your drafted rules will appear here.</p> : (
          <div className="mt-3 space-y-4">
            <EngineBadge engine={draft.engine} provider={draft.provider} model={draft.model} />
            <p className="whitespace-pre-wrap text-sm leading-relaxed">{draft.preview}</p>
            {draft.needs_input?.length > 0 && (
              <div className="rounded-xl border border-warn/40 bg-warn/10 p-3">
                <div className="flex items-center gap-2 text-xs font-semibold text-warn"><AlertTriangle size={13} /> WaveAI needs more detail</div>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">{draft.needs_input.map((n) => <li key={n}>{n}</li>)}</ul>
              </div>
            )}
            <details className="rounded-xl border border-line">
              <summary className="cursor-pointer px-3 py-2 text-xs text-muted">View DSL JSON</summary>
              <pre className="num max-h-64 overflow-auto border-t border-line p-3 text-[11px] leading-relaxed">{JSON.stringify(draft.dsl, null, 2)}</pre>
            </details>
            <button className="btn-primary" onClick={() => onApply(draft.dsl)}>Use this draft in the builder</button>
          </div>
        )}
      </section>
    </div>
  );
}
