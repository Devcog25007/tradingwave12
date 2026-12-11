"use client";
import { useEffect, useRef, useState } from "react";
import { api, errMsg, type StrategyDSL, type ValidateResult } from "@/lib/api";
import { ValidationPanel } from "./ValidationPanel";

/** JSON editor with line numbers and debounced live validation against POST /strategies/validate. */
export function CodeTab({ dsl, onApply }: { dsl: StrategyDSL; onApply: (d: StrategyDSL) => void }) {
  const [text, setText] = useState(() => JSON.stringify(dsl, null, 2));
  const [parseErr, setParseErr] = useState<string | null>(null);
  const [result, setResult] = useState<ValidateResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [vErr, setVErr] = useState<string | null>(null);
  const gutter = useRef<HTMLDivElement>(null);
  const escaped = useRef(false);
  const lines = text.split("\n").length;

  useEffect(() => {
    let parsed: unknown;
    try { parsed = JSON.parse(text); setParseErr(null); } catch (e) { setParseErr((e as Error).message); setResult(null); return; }
    setLoading(true);
    const t = setTimeout(async () => {
      try { setResult(await api.strategies.validate(parsed)); setVErr(null); } catch (e) { setVErr(errMsg(e)); } finally { setLoading(false); }
    }, 500);
    return () => clearTimeout(t);
  }, [text]);

  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
      <div className="panel overflow-hidden">
        <div className="flex items-center justify-between border-b border-line/60 px-4 py-2 text-xs text-muted">
          <span className="num">strategy.dsl.json · schema v1.0</span>
          <div className="flex gap-2">
            <button className="hover:text-fg" onClick={() => { try { setText(JSON.stringify(JSON.parse(text), null, 2)); } catch { /* invalid */ } }}>Format</button>
            <button className="text-accent hover:underline disabled:opacity-40" disabled={!!parseErr} onClick={() => onApply(JSON.parse(text))}>Apply to builder</button>
          </div>
        </div>
        <div className="relative flex h-[560px]">
          <div ref={gutter} aria-hidden className="num select-none overflow-hidden border-r border-line/60 bg-raised/30 px-3 py-3 text-right text-[12px] leading-[20px] text-subtle">
            {Array.from({ length: lines }, (_, i) => <div key={i}>{i + 1}</div>)}
          </div>
          <label htmlFor="dsl-code" className="sr-only">Strategy DSL JSON</label>
          <textarea id="dsl-code" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)}
            onScroll={(e) => { if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop; }}
            onKeyDown={(e) => {
              if (e.key === "Escape") { escaped.current = true; return; }
              if (e.key === "Tab" && escaped.current) { escaped.current = false; return; }
              escaped.current = false;
              if (e.key === "Tab" && !e.shiftKey) {
                e.preventDefault(); const el = e.currentTarget; const s = el.selectionStart;
                const v = text.slice(0, s) + "  " + text.slice(el.selectionEnd); setText(v);
                requestAnimationFrame(() => { el.selectionStart = el.selectionEnd = s + 2; });
              }
            }}
            className="num flex-1 resize-none whitespace-pre bg-transparent p-3 text-[12px] leading-[20px] text-fg focus:outline-none" />
        </div>
        <p className="border-t border-line/60 px-4 py-2 text-[11px] text-subtle">Tab inserts spaces. Press Esc then Tab to move focus out of the editor.</p>
      </div>
      <div className="space-y-4">
        {parseErr ? <section className="panel p-4 text-xs text-down" role="alert"><div className="mb-1 text-sm font-semibold">JSON syntax error</div>{parseErr}</section>
          : <ValidationPanel result={result} loading={loading} error={vErr} />}
      </div>
    </div>
  );
}
