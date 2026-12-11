"use client";
import Link from "next/link";
import { useState } from "react";
import { motion } from "framer-motion";
import { Ban, Check, ChevronDown, CircleCheck, Clock, Eye, Loader2, Lock, PenLine, ShieldAlert, TriangleAlert, X } from "lucide-react";
import type { AiToolCard } from "@/lib/api";
import { cn } from "@/lib/format";

/** Where a confirmed write's result lives in the app. */
export function resultHref(ref: string | null): { href: string; label: string } | null {
  if (!ref) return null;
  const [kind, id] = ref.split(":");
  if (!id) return null;
  if (kind === "strategy") return { href: `/app/strategies/edit?id=${encodeURIComponent(id)}`, label: "Open in builder" };
  if (kind === "backtest") return { href: `/app/backtest?id=${encodeURIComponent(id)}`, label: "View backtest" };
  if (kind === "paper_deployment") return { href: "/app/paper", label: "View in Paper" };
  return null;
}

const tone: Record<AiToolCard["status"], string> = {
  executed: "border-line/70 bg-raised/30",
  proposed: "border-accent/50 bg-gradient-to-br from-accent/[0.08] to-accent2/[0.06] shadow-glow",
  confirmed: "border-up/40 bg-up/[0.06]",
  cancelled: "border-line/70 bg-raised/20 opacity-80",
  expired: "border-line/70 bg-raised/20 opacity-80",
  denied: "border-down/40 bg-down/[0.06]",
  failed: "border-warn/40 bg-warn/[0.06]",
};

function StatusIcon({ s }: { s: AiToolCard["status"] }) {
  const c = "shrink-0";
  switch (s) {
    case "executed": return <Eye size={13} className={cn(c, "text-subtle")} aria-hidden />;
    case "proposed": return <PenLine size={13} className={cn(c, "text-accent")} aria-hidden />;
    case "confirmed": return <CircleCheck size={13} className={cn(c, "text-up")} aria-hidden />;
    case "denied": return <ShieldAlert size={13} className={cn(c, "text-down")} aria-hidden />;
    case "failed": return <TriangleAlert size={13} className={cn(c, "text-warn")} aria-hidden />;
    case "expired": return <Clock size={13} className={cn(c, "text-subtle")} aria-hidden />;
    default: return <Ban size={13} className={cn(c, "text-subtle")} aria-hidden />;
  }
}

const word: Record<AiToolCard["status"], string> = {
  executed: "Read", proposed: "Needs your confirmation", confirmed: "Done", cancelled: "Cancelled",
  expired: "Expired", denied: "Blocked by policy", failed: "Couldn't run",
};

/** One tool call. Read calls are compact and expandable; write proposals carry Confirm / Cancel. */
export function ToolCallCard({ card, onConfirm, onCancel, readOnly }: {
  card: AiToolCard; onConfirm?: (c: AiToolCard) => Promise<void>; onCancel?: (c: AiToolCard) => Promise<void>; readOnly?: boolean;
}) {
  const [busy, setBusy] = useState<"confirm" | "cancel" | null>(null);
  const [open, setOpen] = useState(false);
  const isWrite = card.access === "write";
  const link = card.status === "confirmed" ? resultHref(card.result_ref) : null;
  const act = async (kind: "confirm" | "cancel") => {
    const fn = kind === "confirm" ? onConfirm : onCancel;
    if (!fn) return;
    setBusy(kind);
    try { await fn(card); } finally { setBusy(null); }
  };

  if (!isWrite && card.status === "executed") {
    return (
      <div className={cn("rounded-xl border text-xs", tone.executed)}>
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
          className="flex w-full items-center gap-2 px-3 py-2 text-left text-muted transition hover:text-fg">
          <StatusIcon s="executed" />
          <span className="font-medium text-fg/90">{card.label}</span>
          <span className="chip !py-0 !text-[10px]">read</span>
          <ChevronDown size={13} className={cn("ml-auto transition", open && "rotate-180")} aria-hidden />
        </button>
        {open && card.result && (
          <pre className="num max-h-56 overflow-auto border-t border-line/60 px-3 py-2 text-[10.5px] leading-relaxed text-muted">
            {JSON.stringify(card.result, null, 2).slice(0, 6000)}
          </pre>
        )}
      </div>
    );
  }

  return (
    <motion.div layout initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}
      className={cn("rounded-xl border px-3.5 py-3 text-xs", tone[card.status])} role={card.status === "proposed" ? "group" : undefined}
      aria-label={card.status === "proposed" ? `Proposed action: ${card.label}` : undefined}>
      <div className="flex flex-wrap items-center gap-2">
        <StatusIcon s={card.status} />
        <span className="text-[13px] font-semibold text-fg">{card.label}</span>
        <span className={cn("chip !py-0 !text-[10px]", isWrite && "border-accent/40 text-accent")}>{isWrite ? "write" : card.access}</span>
        <span className={cn("ml-auto text-[11px] font-medium",
          card.status === "proposed" ? "text-accent" : card.status === "confirmed" ? "text-up" : card.status === "denied" ? "text-down" : card.status === "failed" ? "text-warn" : "text-subtle")}>
          {word[card.status]}
        </span>
      </div>
      {card.summary && card.status !== "denied" && <p className="mt-1.5 text-[12.5px] leading-relaxed text-fg/90">{card.summary}</p>}
      {card.error && <p className={cn("mt-1.5 leading-relaxed", card.status === "denied" ? "text-down" : "text-warn")}>{card.error}</p>}
      {card.status === "denied" && (
        <p className="mt-1.5 flex items-center gap-1.5 text-muted"><Lock size={11} aria-hidden /> Enforced on the server: WaveAI has no tool for orders, live deployment or risk limits.</p>
      )}
      {card.status === "proposed" && !readOnly && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button type="button" className="btn-primary h-8 px-3 text-xs" disabled={!!busy} onClick={() => act("confirm")}>
            {busy === "confirm" ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Confirm
          </button>
          <button type="button" className="btn-ghost h-8 px-3 text-xs" disabled={!!busy} onClick={() => act("cancel")}>
            {busy === "cancel" ? <Loader2 size={13} className="animate-spin" /> : <X size={13} />} Cancel
          </button>
          {card.expires_at && <span className="text-[11px] text-subtle">Expires {new Date(card.expires_at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}</span>}
        </div>
      )}
      {link && <Link href={link.href} className="mt-2.5 inline-flex items-center gap-1 text-[12px] font-medium text-accent hover:underline">{link.label} →</Link>}
    </motion.div>
  );
}
