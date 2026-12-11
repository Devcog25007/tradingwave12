"use client";
import { useEffect, useId, useRef, useState } from "react";
import { Search } from "lucide-react";
import { api, errMsg, type Instrument } from "@/lib/api";

export const instrumentKey = (i: Instrument) => (i.symbol.includes(":") ? i.symbol : `${i.exchange}:${i.symbol}`);

/** Accessible combobox over GET /instruments?q= */
export function InstrumentSearch({ onSelect, placeholder = "Search NSE / BSE / MCX…", label = "Search instruments", className = "" }:
  { onSelect: (i: Instrument) => void; placeholder?: string; label?: string; className?: string }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Instrument[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const id = useId();
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!q.trim()) { setItems([]); setErr(null); return; }
    setLoading(true);
    const t = setTimeout(async () => {
      try { setItems((await api.instruments(q.trim())).slice(0, 12)); setErr(null); setActive(0); } catch (e) { setErr(errMsg(e)); setItems([]); } finally { setLoading(false); }
    }, 250);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const h = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);

  const pick = (i: Instrument) => { onSelect(i); setQ(""); setOpen(false); };

  return (
    <div ref={box} className={`relative ${className}`}>
      <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-subtle" />
      <label htmlFor={`${id}-in`} className="sr-only">{label}</label>
      <input id={`${id}-in`} role="combobox" aria-expanded={open && (items.length > 0 || !!err)} aria-controls={`${id}-list`} aria-autocomplete="list"
        aria-activedescendant={open && items[active] ? `${id}-o${active}` : undefined}
        className="input h-9 pl-8 text-sm" placeholder={placeholder} value={q}
        onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          else if (e.key === "Enter" && items[active]) { e.preventDefault(); pick(items[active]); }
          else if (e.key === "Escape") setOpen(false);
        }} />
      {open && q.trim() && (
        <ul id={`${id}-list`} role="listbox" className="absolute z-40 mt-1 max-h-72 w-full min-w-[260px] overflow-auto rounded-xl border border-line bg-surface p-1 shadow-glass">
          {loading && <li className="px-3 py-2 text-xs text-muted">Searching…</li>}
          {err && <li className="px-3 py-2 text-xs text-down">{err}</li>}
          {!loading && !err && items.length === 0 && <li className="px-3 py-2 text-xs text-muted">No instruments found</li>}
          {items.map((i, idx) => (
            <li key={`${i.exchange}:${i.symbol}`} id={`${id}-o${idx}`} role="option" aria-selected={idx === active}
              onMouseDown={(e) => { e.preventDefault(); pick(i); }} onMouseEnter={() => setActive(idx)}
              className={`flex cursor-pointer items-center justify-between rounded-lg px-3 py-2 text-sm ${idx === active ? "bg-raised" : ""}`}>
              <span className="num font-medium">{i.symbol}</span>
              <span className="text-[11px] text-subtle">{i.exchange} · {i.segment}{i.lot_size > 1 ? ` · lot ${i.lot_size}` : ""}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
