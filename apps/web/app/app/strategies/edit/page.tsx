"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { ArrowLeft, Blocks, Code2, FlaskConical, History, Save, Sparkles, X } from "lucide-react";
import { api, emptyDsl, errMsg, type Indicator, type Strategy, type StrategyDSL, type StrategyVersion, type ValidateResult } from "@/lib/api";
import { dt } from "@/lib/format";
import { VisualBuilder } from "@/components/builder/VisualBuilder";
import { AiTab } from "@/components/builder/AiTab";
import { CodeTab } from "@/components/builder/CodeTab";
import { ValidationPanel } from "@/components/builder/ValidationPanel";
import { fromDsl, toDsl, TIMEFRAMES, type BuilderModel } from "@/components/builder/model";
import { InstrumentSearch, instrumentKey } from "@/components/InstrumentSearch";
import { ErrorBox, Loading, Tabs } from "@/components/ui";

type Tab = "visual" | "ai" | "code";

function Editor() {
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get("id");
  const [strategy, setStrategy] = useState<Strategy | null>(null);
  const [model, setModel] = useState<BuilderModel>(() => fromDsl(emptyDsl()));
  const [folder, setFolder] = useState("");
  const [tags, setTags] = useState("");
  const [tab, setTab] = useState<Tab>("visual");
  const [codeKey, setCodeKey] = useState(0);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!id);
  const [indicators, setIndicators] = useState<Indicator[]>([]);
  const [indErr, setIndErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [validation, setValidation] = useState<ValidateResult | null>(null);
  const [vLoading, setVLoading] = useState(false);
  const [vErr, setVErr] = useState<string | null>(null);
  const [versions, setVersions] = useState<StrategyVersion[] | null>(null);
  const [showVersions, setShowVersions] = useState(false);

  useEffect(() => { api.indicators().then(setIndicators).catch((e) => setIndErr(errMsg(e))); }, []);

  const fromWaveAI = params.get("from") === "waveai";
  useEffect(() => {
    if (!id) {
      setStrategy(null); setLoading(false);
      if (fromWaveAI) {
        // An unsaved WaveAI draft handed over by "Open in builder": load it once, then forget it.
        try {
          const raw = sessionStorage.getItem("tw.waveai.draft");
          sessionStorage.removeItem("tw.waveai.draft");
          if (raw) { const d = JSON.parse(raw) as StrategyDSL; setModel(fromDsl({ ...emptyDsl(d.name), ...d })); setTags("waveai"); setCodeKey((k) => k + 1); }
        } catch { /* storage blocked or bad JSON: start from the empty template */ }
      }
      return;
    }
    setLoading(true); setLoadErr(null);
    api.strategies.get(id).then((s) => {
      setStrategy(s); setModel(fromDsl({ ...emptyDsl(s.name), ...s.dsl, name: s.dsl?.name ?? s.name }));
      setFolder(s.folder ?? ""); setTags((s.tags ?? []).join(", ")); setCodeKey((k) => k + 1);
    }).catch((e) => setLoadErr(errMsg(e))).finally(() => setLoading(false));
  }, [id, fromWaveAI]);

  const dsl = toDsl(model);
  const dslStr = JSON.stringify(dsl);

  // Debounced live validation of the visual model
  useEffect(() => {
    if (tab !== "visual") return;
    setVLoading(true);
    const t = setTimeout(async () => {
      try { setValidation(await api.strategies.validate(JSON.parse(dslStr))); setVErr(null); } catch (e) { setVErr(errMsg(e)); } finally { setVLoading(false); }
    }, 600);
    return () => clearTimeout(t);
  }, [dslStr, tab]);

  const applyDsl = useCallback((d: StrategyDSL) => { setModel(fromDsl({ ...emptyDsl(), ...d })); setCodeKey((k) => k + 1); setTab("visual"); }, []);

  const save = async () => {
    setSaving(true); setSaveMsg(null);
    const body = { name: model.name || "Untitled strategy", folder: folder.trim() || null, tags: tags.split(",").map((t) => t.trim()).filter(Boolean), dsl: toDsl(model) };
    try {
      if (strategy) {
        const s = await api.strategies.update(strategy.id, body); setStrategy(s);
        setSaveMsg({ ok: true, text: `Saved as version ${s.latest_version}` }); setVersions(null);
      } else {
        const s = await api.strategies.create(body); setStrategy(s);
        setSaveMsg({ ok: true, text: "Strategy created" });
        router.replace(`/app/strategies/edit?id=${encodeURIComponent(s.id)}`);
      }
    } catch (e) { setSaveMsg({ ok: false, text: errMsg(e) }); } finally { setSaving(false); }
  };

  const openVersions = async () => {
    setShowVersions(!showVersions);
    if (!versions && strategy) { try { setVersions(await api.strategies.versions(strategy.id)); } catch (e) { setSaveMsg({ ok: false, text: errMsg(e) }); setVersions([]); } }
  };

  if (loading) return <Loading label="Loading strategy" />;
  if (loadErr) return <div className="space-y-4"><Link href="/app/strategies" className="btn-ghost"><ArrowLeft size={14} /> Strategies</Link><ErrorBox message={loadErr} /></div>;

  return (
    <div>
      <div className="mb-5 flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
        <div className="min-w-0 flex-1">
          <Link href="/app/strategies" className="mb-2 inline-flex items-center gap-1 text-xs text-muted hover:text-fg"><ArrowLeft size={12} /> Strategies</Link>
          <label htmlFor="sname" className="sr-only">Strategy name</label>
          <input id="sname" value={model.name} onChange={(e) => setModel({ ...model, name: e.target.value })}
            className="w-full rounded-lg bg-transparent text-2xl font-semibold tracking-tight focus:bg-raised/40 focus:outline-none md:text-[26px]" />
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
            {strategy ? <span className="chip">v{strategy.latest_version} · saved {dt(strategy.updated_at)}</span> : <span className="chip">Unsaved draft</span>}
            <label className="flex items-center gap-1 text-subtle">Folder
              <input className="input h-7 w-32 px-2 py-0 text-xs" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="e.g. Intraday" /></label>
            <label className="flex items-center gap-1 text-subtle">Tags
              <input className="input h-7 w-40 px-2 py-0 text-xs" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="momentum, nifty" /></label>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {strategy && <button className="btn-ghost" onClick={openVersions} aria-expanded={showVersions}><History size={15} /> Versions</button>}
          {strategy && <Link href={`/app/backtest?strategy=${encodeURIComponent(strategy.id)}`} className="btn-ghost"><FlaskConical size={15} /> Backtest</Link>}
          <button className="btn-primary" onClick={save} disabled={saving}><Save size={15} />{saving ? "Saving…" : strategy ? "Save version" : "Create strategy"}</button>
        </div>
      </div>

      {saveMsg && <div role="status" className={`mb-4 rounded-xl border px-4 py-2 text-sm ${saveMsg.ok ? "border-up/40 bg-up/10 text-up" : "border-down/40 bg-down/10 text-down"}`}>{saveMsg.text}</div>}

      {showVersions && (
        <div className="panel mb-5 p-4">
          <div className="mb-2 flex items-center justify-between"><h2 className="text-sm font-semibold">Version history</h2><button aria-label="Close versions" onClick={() => setShowVersions(false)}><X size={14} /></button></div>
          {!versions ? <Loading /> : versions.length === 0 ? <p className="text-xs text-muted">No versions recorded.</p> : (
            <ul className="divide-y divide-line/60 text-sm">
              {versions.slice().sort((a, b) => b.version - a.version).map((v) => (
                <li key={v.version} className="flex items-center justify-between py-2">
                  <span><span className="num font-medium">v{v.version}</span> <span className="text-xs text-subtle">{dt(v.created_at)}</span></span>
                  <button className="text-xs text-accent hover:underline" onClick={() => { applyDsl(v.dsl); setShowVersions(false); }}>Load into editor</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Meta strip */}
      <div className="panel mb-5 flex flex-wrap items-center gap-4 p-3">
        <label className="flex items-center gap-2 text-xs text-subtle">Timeframe
          <select className="input h-8 w-20 px-2 py-0 text-xs" value={model.timeframe} onChange={(e) => setModel({ ...model, timeframe: e.target.value })}>
            {Array.from(new Set([...TIMEFRAMES, model.timeframe])).map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
          <span className="text-xs text-subtle">Instruments</span>
          {model.instruments.map((i) => (
            <span key={i} className="chip num !text-xs text-fg">{i}
              <button aria-label={`Remove ${i}`} className="text-subtle hover:text-down" onClick={() => setModel({ ...model, instruments: model.instruments.filter((x) => x !== i) })}><X size={11} /></button>
            </span>
          ))}
          <InstrumentSearch className="w-56" placeholder="Add instrument…" onSelect={(i) => { const k = instrumentKey(i); if (!model.instruments.includes(k)) setModel({ ...model, instruments: [...model.instruments, k] }); }} />
        </div>
      </div>

      <div className="mb-5">
        <Tabs label="Builder mode" value={tab} onChange={setTab} items={[
          { id: "visual", label: <span className="flex items-center gap-1.5"><Blocks size={14} /> Visual</span> },
          { id: "ai", label: <span className="flex items-center gap-1.5"><Sparkles size={14} /> AI</span> },
          { id: "code", label: <span className="flex items-center gap-1.5"><Code2 size={14} /> Code</span> },
        ]} />
      </div>

      <div role="tabpanel" aria-label={`${tab} builder`}>
        {tab === "visual" && (
          <div className="space-y-5">
            <VisualBuilder model={model} onChange={setModel} indicators={indicators} indicatorsError={indErr} />
            <ValidationPanel result={validation} loading={vLoading} error={vErr} />
          </div>
        )}
        {tab === "ai" && <AiTab onApply={applyDsl} />}
        {tab === "code" && <CodeTab key={codeKey} dsl={dsl} onApply={applyDsl} />}
      </div>
    </div>
  );
}

export default function Page() {
  return <Suspense fallback={<Loading label="Loading builder" />}><Editor /></Suspense>;
}
