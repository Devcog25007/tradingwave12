"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Activity, Bot, Building2, CandlestickChart, ChevronsLeft, CreditCard, FlaskConical, LayoutDashboard, LogOut, Menu,
  OctagonAlert, PlugZap, ScrollText, Settings, Shield, SlidersHorizontal, Users, Wallet, Workflow, Wrench, X, Zap,
} from "lucide-react";
import { Logo, LogoMark } from "./Logo";
import { ThemeToggle } from "./ThemeToggle";
import { ApiBanner } from "./ApiBanner";
import { useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import { cn } from "@/lib/format";
import { Loading } from "./ui";
import { PlanLimitToast } from "./billing/PlanLimitToast";

const appNav = [
  { group: "Workspace", items: [
    { href: "/app", label: "Dashboard", icon: LayoutDashboard, exact: true },
    { href: "/app/strategies", label: "Strategies", icon: Workflow },
    { href: "/app/backtest", label: "Backtest", icon: FlaskConical },
    { href: "/app/paper", label: "Paper trading", icon: Wallet },
    { href: "/app/live", label: "Live execution", icon: Zap },
  ] },
  { group: "Markets", items: [
    { href: "/app/terminal", label: "Terminal", icon: CandlestickChart },
    { href: "/app/brokers", label: "Brokers", icon: PlugZap },
    { href: "/app/waveai", label: "WaveAI", icon: Bot },
  ] },
  { group: "Account", items: [
    { href: "/app/billing", label: "Plan & billing", icon: CreditCard },
    { href: "/app/settings", label: "Settings", icon: Settings },
  ] },
];
const adminNav = [
  { group: "Administration", items: [
    { href: "/admin", label: "Overview", icon: Building2, exact: true },
    { href: "/admin/users", label: "Users", icon: Users },
    { href: "/admin/billing", label: "Subscriptions & billing", icon: CreditCard },
  ] },
  { group: "Platform", items: [
    { href: "/admin/config", label: "Brokers & APIs", icon: Wrench },
    { href: "/admin/flags", label: "Flags & settings", icon: SlidersHorizontal },
    { href: "/admin/risk", label: "Risk & kill switch", icon: OctagonAlert },
    { href: "/admin/system", label: "System health", icon: Activity },
    { href: "/admin/audit", label: "Security & audit", icon: ScrollText },
  ] },
  { group: "Return", items: [{ href: "/app", label: "Back to app", icon: LayoutDashboard, exact: true }] },
];

export function AppShell({ children, admin = false }: { children: React.ReactNode; admin?: boolean }) {
  const { user, status, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname() || "/";
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [plan, setPlan] = useState<{ code: string; name: string; tight: boolean } | null>(null);
  useEffect(() => {
    if (admin || status !== "authed") return;
    api.billing.summary().then((b) => setPlan({ code: b.plan, name: b.plan_name, tight: b.usage.some((u) => u.limit !== null && u.used >= u.limit) })).catch(() => setPlan(null));
  }, [admin, status, pathname]);

  useEffect(() => {
    if (status === "anon") router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [status, router, pathname]);
  useEffect(() => { setMobileOpen(false); }, [pathname]);

  if (status === "loading" || status === "anon") {
    return <div className="grid min-h-screen place-items-center"><Loading label={status === "anon" ? "Redirecting to sign in" : "Loading workspace"} /></div>;
  }
  const nav = admin ? adminNav : user?.role === "admin" ? [...appNav, { group: "Admin", items: [{ href: "/admin", label: "Admin console", icon: Shield, exact: false }] }] : appNav;
  const isActive = (href: string, exact?: boolean) => (exact ? pathname.replace(/\/$/, "") === href : pathname === href || pathname.startsWith(href + "/"));

  const NavList = ({ compact }: { compact: boolean }) => (
    <nav aria-label={admin ? "Admin" : "Application"} className="flex-1 space-y-6 overflow-y-auto px-3 py-4">
      {nav.map((g) => (
        <div key={g.group}>
          {!compact && <div className="label mb-2 px-2 !text-[10px]">{g.group}</div>}
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = isActive(it.href, it.exact);
              return (
                <li key={it.href}>
                  <Link href={it.href} aria-current={active ? "page" : undefined} title={compact ? it.label : undefined}
                    className={cn("group relative flex items-center gap-3 rounded-lg px-2.5 py-2 text-sm transition",
                      active ? "bg-raised text-fg" : "text-muted hover:bg-raised/60 hover:text-fg", compact && "justify-center")}>
                    {active && <span className="absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-accent" aria-hidden />}
                    <it.icon size={16} className={active ? "text-accent" : ""} aria-hidden />
                    {!compact && <span>{it.label}</span>}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );

  const UserBlock = ({ compact }: { compact: boolean }) => (
    <div className={cn("border-t border-line/60 p-3", compact && "flex flex-col items-center gap-2")}>
      {!compact && user && (
        <div className="mb-2 flex items-center gap-2.5 px-1">
          <div className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-accent/30 to-accent2/30 text-xs font-semibold">
            {(user.full_name || user.email).slice(0, 1).toUpperCase()}
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-medium">{user.full_name || "Trader"}</div>
            <div className="truncate text-xs text-subtle">{user.email}</div>
          </div>
        </div>
      )}
      {!compact && plan && (
        <Link href="/app/billing" className="mb-2 flex items-center justify-between rounded-lg border border-line/70 px-2.5 py-1.5 text-xs transition hover:border-accent/50">
          <span className="text-muted">{plan.name} plan</span>
          {plan.code === "free" || plan.tight ? <span className="font-medium text-accent">Upgrade</span> : <span className="text-subtle">Manage</span>}
        </Link>
      )}
      <button onClick={() => { logout(); router.replace("/login"); }} className={cn("btn w-full justify-start text-muted hover:bg-raised hover:text-fg", compact && "justify-center")} aria-label="Sign out">
        <LogOut size={15} />{!compact && "Sign out"}
      </button>
    </div>
  );

  return (
    <div className="flex min-h-screen">
      {/* Desktop sidebar */}
      <aside className={cn("sticky top-0 hidden h-screen shrink-0 flex-col border-r border-line/60 bg-surface/60 backdrop-blur-xl transition-[width] lg:flex", collapsed ? "w-[68px]" : "w-60")}>
        <div className={cn("flex h-16 items-center border-b border-line/60 px-4", collapsed ? "justify-center" : "justify-between")}>
          {collapsed ? <Link href="/app" aria-label="Dashboard"><LogoMark /></Link> : <Logo href="/app" />}
          {!collapsed && admin && <span className="chip !text-[10px]">ADMIN</span>}
        </div>
        <NavList compact={collapsed} />
        <button onClick={() => setCollapsed(!collapsed)} className="mx-3 mb-2 btn justify-center text-subtle hover:text-fg" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
          <ChevronsLeft size={15} className={cn("transition", collapsed && "rotate-180")} />
        </button>
        <UserBlock compact={collapsed} />
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <div className="absolute inset-0 bg-bg/70 backdrop-blur-sm" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-72 flex-col border-r border-line bg-surface">
            <div className="flex h-16 items-center justify-between border-b border-line/60 px-4">
              <Logo href="/app" />
              <button className="btn-ghost h-9 w-9 !p-0" onClick={() => setMobileOpen(false)} aria-label="Close navigation"><X size={16} /></button>
            </div>
            <NavList compact={false} />
            <UserBlock compact={false} />
          </aside>
        </div>
      )}

      <PlanLimitToast />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-line/60 bg-bg/70 px-4 backdrop-blur-xl md:px-6">
          <button className="btn-ghost h-9 w-9 !p-0 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open navigation"><Menu size={16} /></button>
          <div className="flex items-center gap-2 text-xs text-muted">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1">
              <span className={cn("h-1.5 w-1.5 rounded-full", status === "offline" ? "bg-warn" : "bg-up")} aria-hidden />
              {status === "offline" ? "Offline" : "Paper & sandbox mode"}
            </span>
            <span className="hidden items-center gap-1.5 rounded-full border border-warn/40 px-2.5 py-1 text-warn sm:inline-flex">Live trading locked</span>
          </div>
          <div className="ml-auto flex items-center gap-2"><ThemeToggle /></div>
        </header>
        <ApiBanner />
        {admin && user?.role === "admin" && !user.session_mfa && (
          <div role="status" className="flex flex-wrap items-center gap-2 border-b border-warn/30 bg-warn/10 px-4 py-2 text-sm">
            <Shield size={15} className="text-warn" aria-hidden />
            <span><strong className="font-semibold">Read-only session.</strong> Admin changes need a session verified with MFA.{" "}
              {user.mfa_enrolled ? "Sign out and sign in again with your authenticator code." : <>Enable MFA in <Link className="text-accent hover:underline" href="/app/settings">Settings</Link>, then sign in again.</>}</span>
          </div>
        )}
        <main id="main" className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-6 md:py-8">
          {admin && user?.role !== "admin" ? (
            <div className="panel p-8 text-center">
              <Shield className="mx-auto text-warn" />
              <h1 className="mt-3 text-lg font-semibold">Admins only</h1>
              <p className="mt-1 text-sm text-muted">Your account doesn&apos;t have the admin role.</p>
              <Link href="/app" className="btn-ghost mt-4">Back to app</Link>
            </div>
          ) : children}
        </main>
      </div>
    </div>
  );
}
