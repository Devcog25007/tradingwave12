"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, errMsg } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { AuthShell } from "@/components/auth/AuthShell";
import { ErrorBox, Field } from "@/components/ui";

export default function SignupPage() {
  const router = useRouter();
  const { setSession } = useAuth();
  const [f, setF] = useState({ full_name: "", email: "", password: "" });
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const strong = f.password.length >= 10 && /[A-Z]/.test(f.password) && /[0-9]/.test(f.password);

  return (
    <AuthShell title="Create your account" subtitle="Backtest and paper trade free during early access."
      footer={<>Already have an account? <Link href="/login" className="text-accent hover:underline">Sign in</Link></>}>
      <form className="space-y-4" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setErr(null);
        try { const r = await api.auth.signup(f); setSession(r.access_token, r.user); router.replace("/app"); }
        catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
      }}>
        <Field label="Full name" htmlFor="name"><input id="name" required autoComplete="name" className="input h-11" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
        <Field label="Email" htmlFor="email"><input id="email" type="email" required autoComplete="email" className="input h-11" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        <Field label="Password" htmlFor="pw" hint="At least 10 characters with an uppercase letter and a number.">
          <input id="pw" type="password" required minLength={10} autoComplete="new-password" className="input h-11" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} aria-describedby="pw-strength" />
        </Field>
        <div id="pw-strength" className="flex gap-1" aria-live="polite">
          {[0, 1, 2].map((i) => <span key={i} className={`h-1 flex-1 rounded ${f.password.length > i * 4 + 2 ? (strong ? "bg-up" : "bg-warn") : "bg-line"}`} />)}
          <span className="sr-only">{strong ? "Strong password" : "Password not yet strong"}</span>
        </div>
        <label className="flex items-start gap-2 text-xs text-muted">
          <input type="checkbox" className="mt-0.5 accent-[rgb(var(--accent))]" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
          I understand TradingWave provides tools, not investment advice, and live trading requires SEBI/broker approval.
        </label>
        {err && <ErrorBox message={err} />}
        <button className="btn-primary h-11 w-full" disabled={busy || !agree}>{busy ? "Creating account…" : "Create account"}</button>
      </form>
    </AuthShell>
  );
}
