"use client";
import { useState } from "react";
import { Lock } from "lucide-react";
import { api, type FeatureFlag, type PlatformSetting } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt } from "@/lib/format";
import { Badge, Card, ErrorBox, Field, Loading, PageHeader } from "@/components/ui";
import { ReasonDialog } from "@/components/admin/ReasonDialog";
import { cn } from "@/lib/format";

export default function AdminFlags() {
  const data = useAsync(() => api.admin.flags());
  const [flag, setFlag] = useState<FeatureFlag | null>(null);
  const [setting, setSetting] = useState<PlatformSetting | null>(null);
  const [value, setValue] = useState("");
  return (
    <>
      <PageHeader eyebrow="Admin" title="Flags & settings" subtitle="Changes apply within 30 seconds on every API instance and are recorded in the audit log with the reason." />
      {data.loading ? <Loading /> : data.error || !data.data ? <ErrorBox message={data.error ?? "Unavailable"} onRetry={data.reload} /> : (
        <div className="grid gap-4 lg:grid-cols-[1.4fr_1fr]">
          <Card title="Feature flags">
            <ul className="divide-y divide-line/60">
              {data.data.flags.map((f) => (
                <li key={f.key} className="flex items-start gap-4 py-3 first:pt-0">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2 text-sm font-medium">{f.label}<span className="num text-[11px] font-normal text-subtle">{f.key}</span>{f.locked && <Badge tone="warn"><Lock size={10} /> Locked</Badge>}</div>
                    <p className="mt-0.5 text-xs text-muted">{f.locked ? f.locked_reason : f.description}</p>
                    {f.updated_by && <p className="mt-0.5 text-[11px] text-subtle">Changed by {f.updated_by}, {dt(f.updated_at)}</p>}
                  </div>
                  <button role="switch" aria-checked={f.enabled} aria-label={f.label} disabled={f.locked} onClick={() => setFlag(f)}
                    className={cn("relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-60",
                      f.enabled ? "border-accent bg-accent" : "border-line bg-raised")}>
                    <span className={cn("absolute top-0.5 h-4 w-4 rounded-full bg-bg shadow transition-all", f.enabled ? "left-[22px]" : "left-0.5")} />
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Platform settings">
            <ul className="space-y-4">
              {data.data.settings.map((s) => (
                <li key={s.key}>
                  <div className="text-sm font-medium">{s.label}</div>
                  <p className="text-xs text-muted">{s.description}</p>
                  <div className="mt-2 flex items-center gap-2">
                    <span className="num text-lg font-semibold">{s.value.toLocaleString("en-IN")}</span><span className="text-xs text-muted">{s.unit}</span>
                    <button className="btn-ghost ml-auto h-7 px-2 text-xs" onClick={() => { setValue(String(s.value)); setSetting(s); }}>Change</button>
                  </div>
                  <p className="text-[11px] text-subtle">Default {s.default.toLocaleString("en-IN")} · allowed {s.min.toLocaleString("en-IN")}–{s.max.toLocaleString("en-IN")}{s.updated_by ? ` · changed by ${s.updated_by}` : ""}</p>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      )}
      <ReasonDialog open={!!flag} title={`${flag?.enabled ? "Turn off" : "Turn on"} ${flag?.label ?? ""}?`} danger={!!flag?.enabled} confirmLabel={flag?.enabled ? "Turn off" : "Turn on"}
        onClose={() => setFlag(null)} description={flag?.description} onConfirm={async (r) => { data.setData(await api.admin.setFlag(flag!.key, !flag!.enabled, r)); }} />
      <ReasonDialog open={!!setting} title={`Change ${setting?.label ?? ""}`} confirmLabel="Save" onClose={() => setSetting(null)}
        onConfirm={async (r) => { data.setData(await api.admin.setSetting(setting!.key, Number(value), r)); }}>
        <Field label={`New value (${setting?.unit ?? ""})`} htmlFor="setting-value">
          <input id="setting-value" className="input num" type="number" min={setting?.min} max={setting?.max} value={value} onChange={(e) => setValue(e.target.value)} />
        </Field>
      </ReasonDialog>
    </>
  );
}
