"use client";
import { Lock } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "@/components/ui";

function Rows({ rows }: { rows: [string, React.ReactNode][] }) {
  return <dl className="grid grid-cols-[180px_1fr] gap-y-2 text-sm">{rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="min-w-0 break-words">{v}</dd></div>)}</dl>;
}

export default function AdminConfig() {
  const cfg = useAsync(() => api.admin.config());
  const c = cfg.data;
  return (
    <>
      <PageHeader eyebrow="Admin" title="Brokers & APIs" subtitle="Read-only view of deployment configuration. Keys, tokens and passwords are never shown; change them in the deployment's secret store." />
      {cfg.loading ? <Loading /> : cfg.error || !c ? <ErrorBox message={cfg.error ?? "Unavailable"} onRetry={cfg.reload} /> : (
        <div className="space-y-4">
          <section className="flex items-start gap-4 rounded-2xl border border-warn/40 bg-warn/10 p-5" aria-label="Live trading lock">
            <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-warn/40 text-warn"><Lock size={18} /></div>
            <div className="flex-1">
              <div className="flex flex-wrap items-center gap-2"><h2 className="font-semibold">Live order placement</h2><Badge tone="warn">Locked · read-only</Badge></div>
              <p className="mt-1 text-sm text-muted">{c.live_trading.reason}</p>
              <p className="num mt-2 text-xs text-subtle">LIVE_TRADING_ENABLED={String(c.live_trading.env_value)} · environment {c.environment}</p>
            </div>
          </section>

          <Card title="Broker adapters">
            <div className="-mx-5 overflow-x-auto"><table className="table-tw min-w-[820px]">
              <thead><tr><th>Broker</th><th>Status</th><th>Account linking</th><th>Linked accounts</th><th>Order rate limit</th><th>Static IP</th><th>Live</th></tr></thead>
              <tbody>{c.brokers.map((b) => {
                const caps = (b.capabilities ?? {}) as Record<string, unknown>;
                const counts = Object.entries(b.accounts);
                return (
                  <tr key={b.id}>
                    <td className="font-medium">{b.name}<div className="num text-[11px] text-subtle">adapter {b.adapter_version}</div></td>
                    <td><Badge tone={b.status === "planned" ? "neutral" : "accent"}>{String(b.status ?? "—")}</Badge></td>
                    <td className="text-xs">{b.account_linking ? "Read-only" : "Not available"}</td>
                    <td className="text-xs">{counts.length ? counts.map(([k, v]) => `${k} ${v}`).join(" · ") : "—"}</td>
                    <td className="num text-xs">{caps.order_rate_limit_per_sec ? `${caps.order_rate_limit_per_sec}/s` : "—"}</td>
                    <td className="text-xs">{caps.static_ip_required ? "Required" : "—"}</td>
                    <td><Badge tone="warn">Locked</Badge></td>
                  </tr>
                );
              })}</tbody>
            </table></div>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Broker gateway identity">
              <Rows rows={[
                ["Public egress IP", <span key="ip" className="num">{c.broker_gateway.client_public_ip} {c.broker_gateway.static_ip_registered ? <Badge tone="up">registered</Badge> : <Badge tone="warn">not a static IP</Badge>}</span>],
                ["Local IP", <span key="l" className="num">{c.broker_gateway.client_local_ip}</span>],
                ["MAC address", <span key="m" className="num">{c.broker_gateway.mac_address}</span>],
                ["HTTP timeout", `${c.broker_gateway.http_timeout_seconds} s`],
                ["Credential key id", <span key="k" className="num">{c.broker_gateway.credential_key_id}</span>],
              ]} />
            </Card>
            <Card title="Payments">
              <Rows rows={[
                ["Provider", <span key="p">{c.payments.provider} <Badge tone={c.payments.mode === "live" ? "up" : "warn"}>{c.payments.mode}</Badge></span>],
                ["Key id", <span key="k" className="num">{c.payments.key_id ?? "—"}</span>],
                ["Webhook secret", c.payments.webhook_secret_configured ? "Configured" : "Missing"],
                ["Supplier GSTIN", <span key="g" className="num">{c.payments.supplier_gstin}</span>],
                ["Invoice prefix", <span key="i" className="num">{c.payments.invoice_prefix}</span>],
                ...Object.entries(c.payments.details).map(([k, v]) => [k.replace(/_/g, " "), v] as [string, React.ReactNode]),
              ]} />
            </Card>
            <Card title="WaveAI providers" action={<span className="text-xs text-subtle">{c.ai_providers.configured} configured</span>}>
              <ul className="space-y-2 text-sm">
                {c.ai_providers.chain.map((p) => (
                  <li key={p.id} className="flex items-center justify-between gap-3">
                    <span><span className="num text-xs text-subtle">{p.rank}.</span> {p.label} <span className="num text-xs text-muted">{p.model}</span></span>
                    <Badge tone={p.state === "ready" ? "up" : p.state === "cooldown" ? "warn" : "neutral"}>{p.state.replace("_", " ")}</Badge>
                  </li>
                ))}
                <li className="flex items-center justify-between gap-3 text-muted"><span>Rule-based fallback</span><Badge tone="up">always on</Badge></li>
              </ul>
            </Card>
            <Card title="API">
              <Rows rows={[
                ["Prefix", <span key="p" className="num">{c.api.prefix}</span>],
                ["CORS origins", <span key="c" className="num text-xs">{c.api.cors_origins.join(", ")}</span>],
                ["Rate limits", `${c.api.rate_limit_per_minute}/min, sign-in ${c.api.auth_rate_limit_per_minute}/min`],
                ["Access token TTL", `${c.api.jwt_ttl_minutes} min`],
                ["Redis", c.api.redis],
                ["Admin MFA required", c.api.admin_require_mfa ? "Yes" : "No"],
              ]} />
            </Card>
          </div>
        </div>
      )}
    </>
  );
}
