"use client";
import Link from "next/link";
import { useState } from "react";
import { Menu, X } from "lucide-react";
import { Logo } from "@/components/Logo";
import { ThemeToggle } from "@/components/ThemeToggle";
import { useAuth } from "@/lib/auth";

const nav = [
  { href: "/#flow", label: "Platform" },
  { href: "/#modules", label: "Modules" },
  { href: "/#markets", label: "Markets" },
  { href: "/pricing", label: "Pricing" },
  { href: "/#compliance", label: "Compliance" },
];

export function SiteHeader() {
  const [open, setOpen] = useState(false);
  const { status } = useAuth();
  const authed = status === "authed" || status === "offline";
  return (
    <header className="sticky top-0 z-40 border-b border-line/50 bg-bg/70 backdrop-blur-xl">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-5 md:px-8">
        <Logo />
        <nav aria-label="Primary" className="hidden items-center gap-7 text-sm text-muted md:flex">
          {nav.map((n) => <Link key={n.href} href={n.href} className="transition hover:text-fg">{n.label}</Link>)}
        </nav>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          {authed ? (
            <Link href="/app" className="btn-primary hidden sm:inline-flex">Open app</Link>
          ) : (
            <>
              <Link href="/login" className="btn hidden text-muted hover:text-fg sm:inline-flex">Sign in</Link>
              <Link href="/signup" className="btn-primary hidden sm:inline-flex">Start free</Link>
            </>
          )}
          <button className="btn-ghost h-9 w-9 !p-0 md:hidden" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? <X size={16} /> : <Menu size={16} />}
          </button>
        </div>
      </div>
      {open && (
        <nav aria-label="Mobile" className="border-t border-line/60 px-5 py-4 md:hidden">
          <ul className="space-y-1">
            {nav.map((n) => <li key={n.href}><Link onClick={() => setOpen(false)} href={n.href} className="block rounded-lg px-2 py-2 text-sm hover:bg-raised">{n.label}</Link></li>)}
            <li className="flex gap-2 pt-2">
              <Link href="/login" className="btn-ghost flex-1">Sign in</Link>
              <Link href="/signup" className="btn-primary flex-1">Start free</Link>
            </li>
          </ul>
        </nav>
      )}
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="border-t border-line/60">
      <div className="mx-auto grid max-w-7xl gap-10 px-5 py-14 md:grid-cols-[1.4fr_1fr_1fr_1fr] md:px-8">
        <div>
          <Logo />
          <p className="mt-4 max-w-xs text-sm text-muted">Trade Smarter. Automate Better. Built in India for systematic traders.</p>
          <a href="tel:+919019088160" className="num mt-4 inline-block text-sm text-fg hover:text-accent">+91 901 908 8160</a>
        </div>
        {[
          ["Platform", [["Strategy Builder", "/#modules"], ["Backtesting", "/#modules"], ["Paper Trading", "/#modules"], ["WaveAI", "/#modules"]]],
          ["Company", [["Pricing", "/pricing"], ["Compliance", "/#compliance"], ["Markets", "/#markets"]]],
          ["Account", [["Sign in", "/login"], ["Create account", "/signup"], ["Open app", "/app"]]],
        ].map(([h, links]) => (
          <div key={h as string}>
            <div className="label mb-3">{h as string}</div>
            <ul className="space-y-2 text-sm text-muted">
              {(links as string[][]).map(([l, href]) => <li key={l}><Link href={href} className="hover:text-fg">{l}</Link></li>)}
            </ul>
          </div>
        ))}
      </div>
      <div className="border-t border-line/60">
        <div className="mx-auto flex max-w-7xl flex-col gap-2 px-5 py-6 text-xs text-subtle md:flex-row md:justify-between md:px-8">
          <p>© {new Date().getFullYear()} TradingWave. All rights reserved. Not investment advice. Trading in securities and derivatives involves risk of loss.</p>
          <p>Live trading is subject to SEBI regulations and broker approval.</p>
        </div>
      </div>
    </footer>
  );
}
