"use client";
import { useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { Check, Moon, ShieldCheck, Sun } from "lucide-react";
import { api, errMsg } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useTheme } from "@/lib/theme";
import { Badge, Card, ErrorBox, PageHeader } from "@/components/ui";

export default function SettingsPage() {
  const { user, refresh } = useAuth();
  const { theme, setTheme } = useTheme();
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  return (
    <>
      <PageHeader eyebrow="Account" title="Settings" />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Profile">
          {user ? (
            <dl className="grid grid-cols-[120px_1fr] gap-y-3 text-sm">
              <dt className="text-muted">Name</dt><dd>{user.full_name || "—"}</dd>
              <dt className="text-muted">Email</dt><dd>{user.email}</dd>
              <dt className="text-muted">Role</dt><dd><Badge tone={user.role === "admin" ? "accent" : "neutral"}>{user.role}</Badge></dd>
              <dt className="text-muted">Organisation</dt><dd className="num text-xs">{user.org_id ?? "—"}</dd>
              <dt className="text-muted">User ID</dt><dd className="num text-xs">{user.id}</dd>
            </dl>
          ) : <p className="text-sm text-muted">Profile unavailable.</p>}
        </Card>

        <Card title="Appearance">
          <div role="radiogroup" aria-label="Theme" className="grid grid-cols-2 gap-3">
            {([["dark", "Dark", Moon], ["light", "Light", Sun]] as const).map(([v, l, I]) => (
              <button key={v} role="radio" aria-checked={theme === v} onClick={() => setTheme(v)}
                className={`flex items-center gap-3 rounded-xl border p-4 text-left transition ${theme === v ? "border-accent/60 bg-accent/5" : "border-line hover:bg-raised"}`}>
                <I size={18} className={theme === v ? "text-accent" : "text-muted"} />
                <span className="text-sm font-medium">{l}</span>
                {theme === v && <Check size={14} className="ml-auto text-accent" />}
              </button>
            ))}
          </div>
        </Card>

        <Card title="Two-factor authentication" className="lg:col-span-2"
          action={user?.mfa_enrolled || done ? <Badge tone="up"><ShieldCheck size={11} /> Enabled</Badge> : <Badge tone="warn">Not enabled</Badge>}>
          {user?.mfa_enrolled || done ? (
            <p className="text-sm text-muted">Your account is protected with an authenticator app. You&apos;ll be asked for a 6-digit code at sign-in.</p>
          ) : !setup ? (
            <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
              <p className="max-w-xl text-sm text-muted">Add a time-based one-time password (TOTP) from Google Authenticator, Authy, 1Password or similar. Strongly recommended before connecting a broker.</p>
              <button className="btn-primary" disabled={busy} onClick={async () => { setBusy(true); setErr(null); try { setSetup(await api.auth.mfaSetup()); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); } }}>
                <ShieldCheck size={15} /> {busy ? "Preparing…" : "Set up MFA"}
              </button>
            </div>
          ) : (
            <div className="grid gap-6 md:grid-cols-[auto_1fr]">
              <div className="rounded-2xl bg-white p-3 self-start">
                <QRCodeSVG value={setup.otpauth_uri} size={176} level="M" aria-label="QR code for authenticator app" />
              </div>
              <form className="space-y-4" onSubmit={async (e) => {
                e.preventDefault(); setBusy(true); setErr(null);
                try { await api.auth.mfaEnable(code); setDone(true); setSetup(null); await refresh(); } catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
              }}>
                <ol className="list-decimal space-y-1 pl-5 text-sm text-muted">
                  <li>Scan the QR code with your authenticator app.</li>
                  <li>Or enter this key manually: <code className="num break-all rounded bg-raised px-1.5 py-0.5 text-xs text-fg">{setup.secret}</code></li>
                  <li>Enter the 6-digit code it shows to confirm.</li>
                </ol>
                <label htmlFor="mfa-code" className="sr-only">Verification code</label>
                <input id="mfa-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" required className="input num h-11 max-w-[200px] text-center text-lg tracking-[0.4em]"
                  value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="000000" />
                <div className="flex gap-2">
                  <button className="btn-primary" disabled={busy || code.length !== 6}>{busy ? "Verifying…" : "Enable MFA"}</button>
                  <button type="button" className="btn-ghost" onClick={() => { setSetup(null); setCode(""); }}>Cancel</button>
                </div>
              </form>
            </div>
          )}
          {err && <div className="mt-4"><ErrorBox message={err} /></div>}
        </Card>
      </div>
    </>
  );
}
