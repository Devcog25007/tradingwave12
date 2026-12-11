"use client";
import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import { api, errMsg, type AuthOk } from "@/lib/api";
import { ErrorBox } from "@/components/ui";

export function MfaStep({ mfaToken, onDone, onCancel }: { mfaToken: string; onDone: (r: AuthOk) => void; onCancel: () => void }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <form className="space-y-4" onSubmit={async (e) => {
      e.preventDefault(); setBusy(true); setErr(null);
      try { onDone(await api.auth.mfaVerify({ mfa_token: mfaToken, code })); } catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
    }}>
      <div className="flex items-center gap-3 rounded-xl border border-line bg-raised/50 p-3 text-sm">
        <ShieldCheck size={18} className="text-accent" /> Enter the 6-digit code from your authenticator app.
      </div>
      <label htmlFor="mfa" className="sr-only">Authentication code</label>
      <input id="mfa" autoFocus inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required
        value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
        className="input num h-12 text-center text-xl tracking-[0.5em]" placeholder="••••••" />
      {err && <ErrorBox message={err} />}
      <button className="btn-primary h-11 w-full" disabled={busy || code.length !== 6}>{busy ? "Verifying…" : "Verify and continue"}</button>
      <button type="button" className="btn w-full text-muted hover:text-fg" onClick={onCancel}>Use a different account</button>
    </form>
  );
}
