"use client";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Copy, Folder, FlaskConical, Pencil, Plus, Search, Tag, Trash2, Workflow } from "lucide-react";
import { api, errMsg, type Strategy } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { cn, dt } from "@/lib/format";
import { Badge, Empty, ErrorBox, PageHeader, Skeleton } from "@/components/ui";

export default function StrategiesPage() {
  const { data, error, loading, reload, setData } = useAsync(() => api.strategies.list());
  const [q, setQ] = useState("");
  const [folder, setFolder] = useState<string | null>(null);
  const [tag, setTag] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const folders = useMemo(() => Array.from(new Set((data ?? []).map((s) => s.folder || "Unfiled"))).sort(), [data]);
  const tags = useMemo(() => Array.from(new Set((data ?? []).flatMap((s) => s.tags ?? []))).sort(), [data]);
  const rows = useMemo(() => (data ?? []).filter((s) =>
    (!folder || (s.folder || "Unfiled") === folder) && (!tag || s.tags?.includes(tag)) &&
    (!q || s.name.toLowerCase().includes(q.toLowerCase()))), [data, folder, tag, q]);

  const duplicate = async (s: Strategy) => {
    setBusy(s.id); setActionErr(null);
    try { const n = await api.strategies.duplicate(s.id); setData([n, ...(data ?? [])]); } catch (e) { setActionErr(errMsg(e)); } finally { setBusy(null); }
  };
  const remove = async (s: Strategy) => {
    if (!window.confirm(`Delete “${s.name}”? This cannot be undone.`)) return;
    setBusy(s.id); setActionErr(null);
    try { await api.strategies.remove(s.id); setData((data ?? []).filter((x) => x.id !== s.id)); } catch (e) { setActionErr(errMsg(e)); } finally { setBusy(null); }
  };

  return (
    <>
      <PageHeader eyebrow="Library" title="Strategies" subtitle="Every strategy is a versioned DSL document. Edit visually, with AI, or in code."
        actions={<Link href="/app/strategies/edit" className="btn-primary"><Plus size={15} /> New strategy</Link>} />

      <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
        <aside className="space-y-6" aria-label="Filters">
          <div>
            <div className="label mb-2 flex items-center gap-1.5"><Folder size={12} /> Folders</div>
            <ul className="space-y-0.5">
              <li><FilterBtn active={!folder} onClick={() => setFolder(null)}>All strategies <span className="num ml-auto text-xs text-subtle">{data?.length ?? 0}</span></FilterBtn></li>
              {folders.map((f) => (
                <li key={f}><FilterBtn active={folder === f} onClick={() => setFolder(folder === f ? null : f)}>{f}
                  <span className="num ml-auto text-xs text-subtle">{(data ?? []).filter((s) => (s.folder || "Unfiled") === f).length}</span></FilterBtn></li>
              ))}
            </ul>
          </div>
          {tags.length > 0 && (
            <div>
              <div className="label mb-2 flex items-center gap-1.5"><Tag size={12} /> Tags</div>
              <div className="flex flex-wrap gap-1.5">
                {tags.map((t) => (
                  <button key={t} onClick={() => setTag(tag === t ? null : t)} aria-pressed={tag === t}
                    className={cn("chip transition", tag === t && "border-accent/60 bg-accent/10 text-accent")}>#{t}</button>
                ))}
              </div>
            </div>
          )}
        </aside>

        <div className="min-w-0">
          <div className="relative mb-4">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-subtle" />
            <label htmlFor="sq" className="sr-only">Search strategies</label>
            <input id="sq" className="input h-10 pl-9" placeholder="Search strategies…" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          {actionErr && <div className="mb-4"><ErrorBox message={actionErr} /></div>}
          {loading ? <div className="grid gap-3 md:grid-cols-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-36 rounded-2xl" />)}</div>
            : error ? <ErrorBox message={error} onRetry={reload} />
            : rows.length === 0 ? (
              <Empty icon={<Workflow size={18} />} title={data?.length ? "No strategies match these filters" : "Your library is empty"}
                hint={data?.length ? "Clear the folder, tag or search filter." : "Start from a blank canvas or describe your idea to WaveAI."}
                action={<Link href="/app/strategies/edit" className="btn-primary"><Plus size={15} /> New strategy</Link>} />
            ) : (
              <ul className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
                {rows.map((s) => (
                  <li key={s.id} className="panel group flex flex-col p-5 transition hover:border-accent/40">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <Link href={`/app/strategies/edit?id=${encodeURIComponent(s.id)}`} className="block truncate font-semibold tracking-tight hover:text-accent">{s.name}</Link>
                        <div className="mt-1 flex items-center gap-2 text-xs text-subtle"><Folder size={11} /> {s.folder || "Unfiled"} · v{s.latest_version}</div>
                      </div>
                      <Badge tone="accent">{s.dsl?.entry?.side ?? "long"}</Badge>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-1.5 text-xs">
                      <span className="chip num">{s.dsl?.timeframe ?? "—"}</span>
                      {(s.dsl?.instruments ?? []).slice(0, 2).map((i) => <span key={i} className="chip num">{i}</span>)}
                      {(s.tags ?? []).map((t) => <span key={t} className="chip">#{t}</span>)}
                    </div>
                    <div className="mt-auto flex items-center justify-between pt-5">
                      <span className="text-xs text-subtle">Updated {dt(s.updated_at)}</span>
                      <div className="flex gap-1">
                        <IconBtn label={`Backtest ${s.name}`} href={`/app/backtest?strategy=${encodeURIComponent(s.id)}`}><FlaskConical size={14} /></IconBtn>
                        <IconBtn label={`Edit ${s.name}`} href={`/app/strategies/edit?id=${encodeURIComponent(s.id)}`}><Pencil size={14} /></IconBtn>
                        <IconBtn label={`Duplicate ${s.name}`} onClick={() => duplicate(s)} disabled={busy === s.id}><Copy size={14} /></IconBtn>
                        <IconBtn label={`Delete ${s.name}`} onClick={() => remove(s)} disabled={busy === s.id} danger><Trash2 size={14} /></IconBtn>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
        </div>
      </div>
    </>
  );
}

function FilterBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button onClick={onClick} aria-pressed={active} className={cn("flex w-full items-center rounded-lg px-2.5 py-1.5 text-left text-sm transition", active ? "bg-raised text-fg" : "text-muted hover:bg-raised/60 hover:text-fg")}>{children}</button>;
}

function IconBtn({ label, onClick, href, disabled, danger, children }: { label: string; onClick?: () => void; href?: string; disabled?: boolean; danger?: boolean; children: React.ReactNode }) {
  const cls = cn("grid h-8 w-8 place-items-center rounded-lg border border-transparent text-muted transition hover:border-line hover:bg-raised", danger ? "hover:text-down" : "hover:text-fg", disabled && "opacity-40");
  if (href) return <Link href={href} className={cls} aria-label={label} title={label}>{children}</Link>;
  return <button className={cls} onClick={onClick} disabled={disabled} aria-label={label} title={label}>{children}</button>;
}
