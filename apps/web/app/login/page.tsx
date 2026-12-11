"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, errMsg, type AuthOk } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { AuthShell } from "@/components/auth/AuthShell";
import { MfaStep } from "@/components/auth/MfaStep";
import { ErrorBox, Field } from "@/components/ui";

export default function LoginPage() {
  const router = useRouter();
  const { setSession } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [mfaToken, setMfaToken] = useState<string | null>(null);

  const finish = (r: AuthOk) => {
    setSession(r.access_token, r.user);
    let next = "/app";
    try { const n = new URLSearchParams(window.location.search).get("next"); if (n && n.startsWith("/") && !n.startsWith("//")) next = n; } catch { /* ignore */ }
    router.replace(next);
  };

  return (
    <AuthShell title={mfaToken ? "Two-factor verification" : "Welcome back"} subtitle={mfaToken ? undefined : "Sign in to your TradingWave workspace."}
      footer={!mfaToken && <>New to TradingWave? <Link href="/signup" className="text-accent hover:underline">Create an account</Link></>}>
      {mfaToken ? (
        <MfaStep mfaToken={mfaToken} onDone={finish} onCancel={() => { setMfaToken(null); setPassword(""); }} />
      ) : (
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault(); setBusy(true); setErr(null);
          try {
            const r = await api.auth.login({ email, password });
            if ("mfa_required" in r && r.mfa_required) setMfaToken(r.mfa_token);
            else finish(r as AuthOk);
          } catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
        }}>
          <Field label="Email" htmlFor="email"><input id="email" type="email" autoComplete="email" required className="input h-11" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Field label="Password" htmlFor="password"><input id="password" type="password" autoComplete="current-password" required className="input h-11" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
          {err && <ErrorBox message={err} />}
          <button className="btn-primary h-11 w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
      )}
    </AuthShell>
  );
}
