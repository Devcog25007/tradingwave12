"use client";
import { useEffect, useState } from "react";
import { KeyRound, Search, ShieldOff, UserCheck, UserCog } from "lucide-react";
import { api, type AdminUser, type AdminUserDetail } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { dt } from "@/lib/format";
import { planName } from "@/lib/plans";
import { Badge, Card, Empty, ErrorBox, Field, Loading, Meter, Modal, PageHeader } from "@/components/ui";
import { ReasonDialog } from "@/components/admin/ReasonDialog";
import { useAuth } from "@/lib/auth";

const ROLES = [["owner", "Owner"], ["trader", "Trader"], ["developer", "Developer"], ["viewer", "Viewer"], ["admin", "Platform admin"]] as const;
type Action = "suspend" | "reactivate" | "role" | "mfa" | null;

export default function AdminUsers() {
  const { user: me } = useAuth();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const users = useAsync(() => api.admin.users({ q: query, status, role }), [query, status, role]);
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => { const t = setTimeout(() => setQuery(q.trim()), 300); return () => clearTimeout(t); }, [q]);

  return (
    <>
      <PageHeader eyebrow="Admin" title="Users" subtitle={users.data ? `${users.data.length} account${users.data.length === 1 ? "" : "s"} shown` : undefined} />
      <Card>
        <div className="mb-4 flex flex-wrap gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-subtle" />
            <label htmlFor="uq" className="sr-only">Search users</label>
            <input id="uq" className="input h-9 pl-8" placeholder="Name, email or organisation" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <label className="sr-only" htmlFor="us">Status</label>
          <select id="us" className="input h-9 w-36" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option><option value="active">Active</option><option value="suspended">Suspended</option>
          </select>
          <label className="sr-only" htmlFor="ur">Role</label>
          <select id="ur" className="input h-9 w-40" value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="">All roles</option>{ROLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        {users.loading ? <Loading /> : users.error ? <ErrorBox message={users.error} onRetry={users.reload} /> : !users.data?.length ? <Empty title="No users match" /> : (
          <div className="-mx-5 overflow-x-auto">
            <table className="table-tw min-w-[860px]">
              <thead><tr><th>Name</th><th>Email</th><th>Organisation</th><th>Role</th><th>Plan</th><th>MFA</th><th>Status</th><th>Last sign-in</th></tr></thead>
              <tbody>{users.data.map((u) => (
                <tr key={u.id} className="cursor-pointer hover:bg-raised/50" onClick={() => setSelected(u.id)}>
                  <td className="font-medium"><button className="text-left hover:text-accent" onClick={() => setSelected(u.id)}>{u.full_name || "—"}</button></td>
                  <td className="text-muted">{u.email}</td>
                  <td className="text-xs text-muted">{u.org_name}</td>
                  <td><Badge tone={u.is_platform_admin ? "accent" : "neutral"}>{u.is_platform_admin ? "admin" : u.org_role}</Badge></td>
                  <td className="text-xs">{planName(u.plan)}</td>
                  <td>{u.mfa_enrolled ? <Badge tone="up">On</Badge> : <Badge tone="warn">Off</Badge>}</td>
                  <td>{u.is_active ? <Badge tone="up">Active</Badge> : <Badge tone="down">Suspended</Badge>}</td>
                  <td className="text-xs text-muted">{dt(u.last_login_at)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {selected && <UserDrawer id={selected} isSelf={selected === me?.id} onClose={() => setSelected(null)} onChanged={users.reload} />}
    </>
  );
}

function UserDrawer({ id, isSelf, onClose, onChanged }: { id: string; isSelf: boolean; onClose: () => void; onChanged: () => void }) {
  const detail = useAsync(() => api.admin.user(id), [id]);
  const [action, setAction] = useState<Action>(null);
  const [newRole, setNewRole] = useState("trader");
  const u: AdminUserDetail | undefined = detail.data;
  const done = () => { detail.reload(); onChanged(); };
  const run = (fn: (reason: string) => Promise<AdminUser>) => async (reason: string) => { await fn(reason); done(); };

  return (
    <Modal open wide title={u ? u.full_name || u.email : "User"} onClose={onClose}>
      {detail.loading && !u ? <Loading /> : detail.error ? <ErrorBox message={detail.error} onRetry={detail.reload} /> : u && (
        <div className="space-y-5">
          <div className="flex flex-wrap gap-2">
            {u.is_active ? <Badge tone="up">Active</Badge> : <Badge tone="down">Suspended</Badge>}
            <Badge tone={u.is_platform_admin ? "accent" : "neutral"}>{u.is_platform_admin ? "Platform admin" : u.org_role}</Badge>
            {u.mfa_enrolled ? <Badge tone="up">MFA on</Badge> : <Badge tone="warn">MFA off</Badge>}
            <Badge>{planName(u.plan)}</Badge>
          </div>
          <dl className="grid grid-cols-[150px_1fr] gap-y-1.5 text-sm">
            <dt className="text-muted">Email</dt><dd>{u.email}</dd>
            <dt className="text-muted">Organisation</dt><dd>{u.org_name} <span className="text-xs text-subtle">({u.org_type}, {u.country_code})</span></dd>
            <dt className="text-muted">Subscription</dt><dd>{u.subscription ? `${planName(u.subscription.plan_code)} · ${u.subscription.status} · renews ${dt(u.subscription.current_period_end)}` : "Free (no subscription)"}</dd>
            <dt className="text-muted">Broker links</dt><dd>{u.broker_accounts.length ? u.broker_accounts.map((b) => `${b.broker} ${b.client_code} (${b.status})`).join(", ") : "None"}</dd>
            <dt className="text-muted">Joined</dt><dd>{dt(u.created_at)}</dd>
            <dt className="text-muted">Last sign-in</dt><dd>{dt(u.last_login_at)}</dd>
          </dl>
          <div className="grid gap-3 sm:grid-cols-2">
            {u.usage.map((x) => <Meter key={x.feature} label={x.label} used={x.used} limit={x.limit} />)}
          </div>
          {isSelf ? <p className="text-xs text-muted">You can&apos;t suspend, demote or reset MFA on your own account.</p> : (
            <div className="flex flex-wrap gap-2 border-t border-line pt-4">
              {u.is_active
                ? <button className="btn-danger" onClick={() => setAction("suspend")}><ShieldOff size={14} /> Suspend</button>
                : <button className="btn-ghost" onClick={() => setAction("reactivate")}><UserCheck size={14} /> Reactivate</button>}
              <button className="btn-ghost" onClick={() => { setNewRole(u.is_platform_admin ? "owner" : u.org_role === "owner" ? "trader" : "owner"); setAction("role"); }}><UserCog size={14} /> Change role</button>
              <button className="btn-ghost" disabled={!u.mfa_enrolled} onClick={() => setAction("mfa")}><KeyRound size={14} /> Reset MFA</button>
            </div>
          )}
          <div>
            <div className="label mb-2">Recent activity</div>
            <ul className="max-h-56 space-y-1 overflow-y-auto text-xs">
              {u.recent_events.map((e) => <li key={String(e.id)} className="flex gap-3"><span className="num w-36 shrink-0 text-subtle">{dt(e.ts)}</span><span className="num">{e.action}</span></li>)}
            </ul>
          </div>
        </div>
      )}
      {u && <>
        <ReasonDialog open={action === "suspend"} title={`Suspend ${u.email}?`} danger confirmLabel="Suspend account" onClose={() => setAction(null)}
          description="They are signed out at their next request and can't sign in. Data, subscriptions and broker links are kept."
          onConfirm={run((r) => api.admin.suspend(u.id, r))} />
        <ReasonDialog open={action === "reactivate"} title={`Reactivate ${u.email}?`} confirmLabel="Reactivate" onClose={() => setAction(null)}
          onConfirm={run((r) => api.admin.reactivate(u.id, r))} />
        <ReasonDialog open={action === "mfa"} title={`Reset MFA for ${u.email}?`} danger confirmLabel="Reset MFA" onClose={() => setAction(null)}
          description="Removes their authenticator. Only do this after verifying identity through a separate channel; they should enrol again at next sign-in."
          onConfirm={run((r) => api.admin.mfaReset(u.id, r))} />
        <ReasonDialog open={action === "role"} title="Change role" confirmLabel="Change role" onClose={() => setAction(null)}
          description={<>Current: <strong>{u.is_platform_admin ? "Platform admin" : u.org_role}</strong>. Platform admins need MFA enabled.</>}
          onConfirm={run((r) => api.admin.setRole(u.id, newRole, r))}>
          <Field label="New role" htmlFor="new-role">
            <select id="new-role" className="input" value={newRole} onChange={(e) => setNewRole(e.target.value)}>
              {ROLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </Field>
        </ReasonDialog>
      </>}
    </Modal>
  );
}
