"use client";
import { useEffect, useRef } from "react";
import { AlertCircle, Inbox, Loader2, X } from "lucide-react";
import { cn } from "@/lib/format";

export function Card({ className, children, title, action, ...rest }: Omit<React.HTMLAttributes<HTMLElement>, "title"> & { title?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className={cn("panel p-5", className)} {...rest}>
      {(title || action) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-sm font-semibold tracking-tight">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, subtitle, actions, eyebrow }: { title: string; subtitle?: React.ReactNode; actions?: React.ReactNode; eyebrow?: string }) {
  return (
    <div className="mb-6 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
      <div>
        {eyebrow && <div className="label mb-1.5">{eyebrow}</div>}
        <h1 className="text-2xl font-semibold tracking-tight md:text-[28px]">{title}</h1>
        {subtitle && <p className="mt-1.5 max-w-2xl text-sm text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "up" | "down" | "neutral" }) {
  return (
    <div className="panel relative overflow-hidden p-4">
      <div className="label">{label}</div>
      <div className={cn("num mt-2 text-xl font-semibold md:text-2xl", tone === "up" && "text-up", tone === "down" && "text-down")}>{value}</div>
      {sub && <div className="mt-1 text-xs text-muted">{sub}</div>}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("relative overflow-hidden rounded-md bg-raised", className)} aria-hidden>
    <div className="absolute inset-0 -translate-x-full animate-shimmer bg-gradient-to-r from-transparent via-fg/5 to-transparent" />
  </div>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return <div role="status" className="flex items-center gap-2 py-6 text-sm text-muted"><Loader2 size={16} className="animate-spin" />{label}…</div>;
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-xl border border-down/30 bg-down/5 p-4 text-sm">
      <AlertCircle size={16} className="mt-0.5 shrink-0 text-down" />
      <div className="flex-1">{message}</div>
      {onRetry && <button className="btn-ghost h-7 px-2 text-xs" onClick={onRetry}>Retry</button>}
    </div>
  );
}

export function Empty({ title, hint, action, icon }: { title: string; hint?: string; action?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line px-6 py-10 text-center">
      <div className="mb-3 grid h-10 w-10 place-items-center rounded-full bg-raised text-muted">{icon ?? <Inbox size={18} />}</div>
      <div className="text-sm font-medium">{title}</div>
      {hint && <p className="mt-1 max-w-sm text-xs text-muted">{hint}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Badge({ children, tone = "neutral", className }: { children: React.ReactNode; tone?: "neutral" | "accent" | "up" | "down" | "warn"; className?: string }) {
  const t = { neutral: "border-line text-muted", accent: "border-accent/40 text-accent bg-accent/10", up: "border-up/40 text-up bg-up/10", down: "border-down/40 text-down bg-down/10", warn: "border-warn/40 text-warn bg-warn/10" }[tone];
  return <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium", t, className)}>{children}</span>;
}

export function Field({ label, htmlFor, hint, children }: { label: string; htmlFor?: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={htmlFor} className="block text-xs font-medium text-muted">{label}</label>
      {children}
      {hint && <p className="text-[11px] text-subtle">{hint}</p>}
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items, label }: { value: T; onChange: (v: T) => void; items: { id: T; label: React.ReactNode }[]; label: string }) {
  return (
    <div role="tablist" aria-label={label} className="inline-flex rounded-xl border border-line bg-surface p-1"
      onKeyDown={(e) => {
        const i = items.findIndex((x) => x.id === value);
        if (e.key === "ArrowRight") onChange(items[(i + 1) % items.length].id);
        if (e.key === "ArrowLeft") onChange(items[(i - 1 + items.length) % items.length].id);
      }}>
      {items.map((it) => (
        <button key={it.id} role="tab" aria-selected={value === it.id} tabIndex={value === it.id ? 0 : -1}
          onClick={() => onChange(it.id)}
          className={cn("rounded-lg px-3 py-1.5 text-sm transition", value === it.id ? "bg-raised font-medium text-fg shadow-sm" : "text-muted hover:text-fg")}>
          {it.label}
        </button>
      ))}
    </div>
  );
}

export function SyntheticBadge() {
  return <Badge tone="warn">Synthetic data</Badge>;
}

export function Modal({ open, onClose, title, children, footer, wide }: { open: boolean; onClose: () => void; title: string; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, select, textarea, button:not([data-close])")?.focus();
    return () => { window.removeEventListener("keydown", onKey); prev?.focus(); };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-bg/75 backdrop-blur-sm" onClick={onClose} />
      <div ref={ref} className={cn("panel relative max-h-[90vh] w-full overflow-y-auto p-6 shadow-glass", wide ? "max-w-3xl" : "max-w-md")}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 className="text-base font-semibold tracking-tight">{title}</h2>
          <button data-close className="btn-ghost h-7 w-7 !p-0" aria-label="Close" onClick={onClose}><X size={14} /></button>
        </div>
        {children}
        {footer && <div className="mt-6 flex flex-wrap justify-end gap-2">{footer}</div>}
      </div>
    </div>
  );
}

export function Meter({ label, used, limit, hint }: { label: string; used: number; limit: number | null; hint?: string }) {
  const pctUsed = limit === null ? 0 : limit === 0 ? 100 : Math.min(100, Math.round((used / limit) * 100));
  const tone = limit !== null && used >= limit ? "bg-down" : pctUsed >= 80 ? "bg-warn" : "bg-accent";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span className="text-muted">{label}</span>
        <span className="num text-xs"><span className="font-semibold text-fg">{used.toLocaleString("en-IN")}</span>
          <span className="text-subtle"> / {limit === null ? "Unlimited" : limit.toLocaleString("en-IN")}</span></span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-raised" role="progressbar" aria-label={label}
        aria-valuemin={0} aria-valuemax={limit ?? undefined} aria-valuenow={used}>
        <div className={cn("h-full rounded-full transition-[width]", limit === null ? "bg-accent/40" : tone)} style={{ width: `${limit === null ? 8 : pctUsed}%` }} />
      </div>
      {hint && <p className="mt-1 text-[11px] text-subtle">{hint}</p>}
    </div>
  );
}

export function StatusDot({ status }: { status: "ok" | "degraded" | "down" | "not_configured" | string }) {
  const c = status === "ok" ? "bg-up" : status === "degraded" ? "bg-warn" : status === "down" ? "bg-down" : "bg-subtle";
  return <span className={cn("inline-block h-2 w-2 shrink-0 rounded-full", c)} aria-hidden />;
}
