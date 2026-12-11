"use client";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  ArrowUp, Bot, ChartColumn, ChartPie, CodeXml, Cpu, FlaskConical, Info, Lock, MessageSquarePlus, ShieldAlert,
  ShieldCheck, Square, Telescope, User, WandSparkles, type LucideIcon,
} from "lucide-react";
import {
  ApiUnreachableError, api, errMsg, onApiStatus,
  type AiAgent, type AiStatus, type AiToolCard, type AiTurn, type AiUsage,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/format";
import { ErrorBox, Skeleton } from "@/components/ui";
import { Markdown } from "@/components/waveai/Markdown";
import { StrategyPreview } from "@/components/waveai/StrategyPreview";
import { ToolCallCard } from "@/components/waveai/ToolCallCard";

const ICONS: Record<string, LucideIcon> = {
  strategy: WandSparkles, backtest: FlaskConical, research: Telescope, analytics: ChartColumn,
  risk: ShieldAlert, portfolio: ChartPie, developer: CodeXml,
};
const DRAFT_KEY = "tw.waveai.draft";

type UserMsg = { id: string; role: "user"; text: string };
type AiMsg = {
  id: string; role: "ai"; agent: string; text: string; streaming: boolean; tools: AiToolCard[]; turn?: AiTurn;
  error?: string; actionError?: string; savedStrategyId?: string; wantsBacktest?: boolean; busy?: boolean;
};
type Msg = UserMsg | AiMsg;

const uid = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function ModePill({ status }: { status: AiStatus | null }) {
  if (!status) return <Skeleton className="h-6 w-36 rounded-full" />;
  const llm = status.mode === "llm";
  return (
    <span title={status.note ?? undefined} className={cn("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium",
      llm ? "border-accent/40 bg-accent/10 text-accent" : "border-warn/40 bg-warn/10 text-warn")}>
      <Cpu size={12} aria-hidden />
      {llm ? `AI: ${status.active_provider ?? "provider"}${status.active_model ? ` · ${status.active_model}` : ""}` : <>Rule-based mode<span className="hidden sm:inline"> · no AI key configured</span></>}
    </span>
  );
}

function AgentButton({ a, active, onClick, compact }: { a: AiAgent; active: boolean; onClick: () => void; compact?: boolean }) {
  const Icon = ICONS[a.id] ?? Bot;
  const reduce = useReducedMotion();
  return (
    <button type="button" onClick={onClick} aria-pressed={active}
      className={cn("group relative flex items-center gap-3 rounded-xl text-left transition",
        compact ? "shrink-0 px-3 py-2" : "w-full px-3 py-2.5", active ? "text-fg" : "text-muted hover:bg-raised/60 hover:text-fg")}>
      {active && (
        <motion.span layoutId={compact ? "agent-active-m" : "agent-active"} transition={reduce ? { duration: 0 } : { type: "spring", stiffness: 420, damping: 34 }}
          className="absolute inset-0 rounded-xl border border-accent/40 bg-gradient-to-r from-accent/[0.14] to-accent2/[0.08]" aria-hidden />
      )}
      <span className={cn("relative grid h-8 w-8 shrink-0 place-items-center rounded-lg border transition",
        active ? "border-accent/40 bg-accent/15 text-accent" : "border-line bg-surface text-subtle group-hover:text-accent")}>
        <Icon size={15} aria-hidden />
      </span>
      <span className="relative min-w-0">
        <span className="block truncate text-[13px] font-medium">{a.name}</span>
        {!compact && <span className="block truncate text-[11px] text-subtle">{a.tagline}</span>}
      </span>
    </button>
  );
}

function Guardrails({ status, usage }: { status: AiStatus | null; usage: AiUsage | null }) {
  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-line/70 bg-surface p-3 text-[11.5px]">
        <div className="mb-2 flex items-center gap-1.5 font-semibold"><ShieldCheck size={13} className="text-accent" aria-hidden /> Permissions</div>
        <ul className="space-y-1.5 text-muted">
          <li className="flex gap-2"><span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-up" aria-hidden />Reads your strategies, backtests, paper accounts, indicators and market data</li>
          <li className="flex gap-2"><span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" aria-hidden />Saves drafts, runs backtests and paper deployments only after you confirm</li>
          <li className="flex gap-2"><Lock size={11} className="mt-0.5 shrink-0 text-down" aria-hidden />Can&apos;t place orders, deploy live or change risk limits</li>
        </ul>
      </div>
      {status && status.mode === "rule-based" && (
        <div className="rounded-xl border border-warn/40 bg-warn/[0.07] p-3 text-[11.5px] leading-relaxed text-muted">
          <div className="mb-1 font-semibold text-warn">Rule-based mode</div>{status.note}
        </div>
      )}
      {usage && (
        <div className="rounded-xl border border-line/70 bg-surface p-3 text-[11.5px]">
          <div className="mb-1.5 flex items-center justify-between font-semibold"><span>Today&apos;s usage</span>
            <span className="num text-subtle">{usage.user.today.requests}/{usage.limits.requests_per_user_per_day}</span></div>
          <div className="h-1.5 overflow-hidden rounded-full bg-raised" role="progressbar" aria-label="Daily WaveAI requests used"
            aria-valuemin={0} aria-valuemax={usage.limits.requests_per_user_per_day} aria-valuenow={usage.user.today.requests}>
            <div className="h-full rounded-full bg-gradient-to-r from-accent to-accent2"
              style={{ width: `${Math.min(100, (usage.user.today.requests / Math.max(1, usage.limits.requests_per_user_per_day)) * 100)}%` }} />
          </div>
          <div className="num mt-1.5 text-subtle">{(usage.user.today.prompt_tokens + usage.user.today.completion_tokens).toLocaleString("en-IN")} tokens · {usage.user.today.tool_calls} tool calls</div>
        </div>
      )}
    </div>
  );
}

function Typing() {
  return (
    <span className="inline-flex items-center gap-1 py-1" role="status" aria-label="WaveAI is working">
      {[0, 1, 2].map((i) => (
        <motion.span key={i} className="h-1.5 w-1.5 rounded-full bg-accent" animate={{ opacity: [0.25, 1, 0.25], y: [0, -2, 0] }}
          transition={{ duration: 0.9, repeat: Infinity, delay: i * 0.15 }} />
      ))}
    </span>
  );
}

function Workspace() {
  const params = useSearchParams();
  const router = useRouter();
  const { user } = useAuth();
  const reduce = useReducedMotion();
  const canWrite = (user?.role ?? "viewer") !== "viewer";

  const [agents, setAgents] = useState<AiAgent[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [usage, setUsage] = useState<AiUsage | null>(null);
  const [apiDown, setApiDown] = useState(false);
  const [agentId, setAgentId] = useState<string>(params.get("agent") || "strategy");
  const [threads, setThreads] = useState<Record<string, Msg[]>>({});
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const context = useMemo(() => {
    const c: Record<string, string> = {};
    for (const [q, k] of [["strategy", "strategy_id"], ["backtest", "backtest_id"], ["account", "account_id"]] as const) {
      const v = params.get(q);
      if (v) c[k] = v;
    }
    return c;
  }, [params]);

  const load = useCallback(async () => {
    setLoadErr(null);
    try {
      const [a, s] = await Promise.all([api.ai.agents(), api.ai.status()]);
      setAgents(a); setStatus(s);
      api.ai.usage().then(setUsage).catch(() => setUsage(null));
    } catch (e) { setLoadErr(errMsg(e)); if (e instanceof ApiUnreachableError) setApiDown(true); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => onApiStatus(setApiDown), []);
  useEffect(() => { if (agents && !agents.some((a) => a.id === agentId)) setAgentId(agents[0]?.id ?? "strategy"); }, [agents, agentId]);

  const agent = agents?.find((a) => a.id === agentId) ?? null;
  const msgs = useMemo(() => threads[agentId] ?? [], [threads, agentId]);
  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: reduce ? "auto" : "smooth" });
  }, [msgs, reduce]);

  const patch = useCallback((aid: string, id: string, fn: (m: AiMsg) => AiMsg) => {
    setThreads((t) => ({ ...t, [aid]: (t[aid] ?? []).map((m) => (m.id === id && m.role === "ai" ? fn(m) : m)) }));
  }, []);

  const send = async (text: string) => {
    const msg = text.trim();
    if (!msg || busy || !agent) return;
    const aid = agent.id;
    const history = (threads[aid] ?? []).filter((m) => !(m.role === "ai" && (m.error || m.streaming))).slice(-8)
      .map((m) => ({ role: m.role === "user" ? ("user" as const) : ("assistant" as const), content: m.text }));
    const aiId = uid();
    setThreads((t) => ({ ...t, [aid]: [...(t[aid] ?? []), { id: uid(), role: "user", text: msg },
      { id: aiId, role: "ai", agent: aid, text: "", streaming: true, tools: [] }] }));
    setInput(""); setBusy(true);
    const ctl = new AbortController(); abort.current = ctl;
    try {
      await api.ai.chatStream({ agent: aid, message: msg, history, context }, async (e) => {
        if (e.event === "tool") patch(aid, aiId, (m) => ({ ...m, tools: [...m.tools, e.data] }));
        else if (e.event === "delta") {
          patch(aid, aiId, (m) => ({ ...m, text: m.text + e.data.text }));
          if (!reduce) await sleep(14);
        } else if (e.event === "done") {
          patch(aid, aiId, (m) => ({ ...m, text: e.data.reply, tools: e.data.tool_calls, turn: e.data, streaming: false }));
        }
      }, ctl.signal);
    } catch (e) {
      const aborted = (e as Error)?.name === "AbortError";
      patch(aid, aiId, (m) => ({ ...m, streaming: false, error: aborted ? undefined : errMsg(e), text: aborted ? m.text || "Stopped." : m.text }));
    } finally {
      setBusy(false); abort.current = null;
      api.ai.usage().then(setUsage).catch(() => {});
      inputRef.current?.focus();
    }
  };

  const proposeBacktest = async (aid: string, m: AiMsg, strategyId: string) => {
    patch(aid, m.id, (x) => ({ ...x, busy: true, actionError: undefined }));
    try {
      const card = await api.ai.propose("start_backtest", { strategy_id: strategyId }, aid);
      patch(aid, m.id, (x) => ({ ...x, tools: [...x.tools, card], wantsBacktest: false, busy: false }));
    } catch (e) { patch(aid, m.id, (x) => ({ ...x, busy: false, actionError: errMsg(e) })); }
  };

  const confirm = async (aid: string, m: AiMsg, card: AiToolCard) => {
    patch(aid, m.id, (x) => ({ ...x, actionError: undefined }));
    try {
      const done = await api.ai.confirm(card.id);
      let saved: string | undefined;
      if (done.tool === "create_draft_strategy") saved = (done.result as { strategy?: { id?: string } } | null)?.strategy?.id;
      patch(aid, m.id, (x) => ({ ...x, tools: x.tools.map((c) => (c.id === card.id ? done : c)), savedStrategyId: saved ?? x.savedStrategyId }));
      if (saved && m.wantsBacktest) await proposeBacktest(aid, { ...m, savedStrategyId: saved }, saved);
      api.ai.usage().then(setUsage).catch(() => {});
    } catch (e) { patch(aid, m.id, (x) => ({ ...x, actionError: errMsg(e) })); }
  };

  const cancel = async (aid: string, m: AiMsg, card: AiToolCard) => {
    try {
      const done = await api.ai.cancel(card.id);
      patch(aid, m.id, (x) => ({ ...x, tools: x.tools.map((c) => (c.id === card.id ? done : c)), wantsBacktest: false }));
    } catch (e) { patch(aid, m.id, (x) => ({ ...x, actionError: errMsg(e) })); }
  };

  const backtest = async (aid: string, m: AiMsg) => {
    const dsl = m.turn?.strategy?.dsl;
    if (!dsl) return;
    if (m.savedStrategyId) return proposeBacktest(aid, m, m.savedStrategyId);
    const pendingSave = m.tools.find((c) => c.tool === "create_draft_strategy" && c.status === "proposed");
    if (pendingSave) { patch(aid, m.id, (x) => ({ ...x, wantsBacktest: true })); return; }
    patch(aid, m.id, (x) => ({ ...x, busy: true, actionError: undefined }));
    try {
      const card = await api.ai.propose("create_draft_strategy", { dsl, name: dsl.name }, aid);
      patch(aid, m.id, (x) => ({ ...x, tools: [...x.tools, card], wantsBacktest: true, busy: false }));
    } catch (e) { patch(aid, m.id, (x) => ({ ...x, busy: false, actionError: errMsg(e) })); }
  };

  const openInBuilder = (m: AiMsg) => {
    if (m.savedStrategyId) { router.push(`/app/strategies/edit?id=${encodeURIComponent(m.savedStrategyId)}`); return; }
    const dsl = m.turn?.strategy?.dsl;
    if (!dsl) return;
    try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(dsl)); } catch { /* storage blocked: builder opens empty */ }
    router.push("/app/strategies/edit?from=waveai");
  };

  const disabled = apiDown || !agent || busy;

  return (
    <>
    <div className="flex h-[calc(100dvh-7rem)] flex-col gap-3 md:h-[calc(100dvh-8rem)] md:gap-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 md:items-end md:gap-3">
        <div>
          <div className="label mb-1 hidden md:block">Assistant</div>
          <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight md:text-[28px]">
            <span className="bg-gradient-to-r from-accent to-accent2 bg-clip-text text-transparent">WaveAI</span>
            <span className="text-fg">workspace</span>
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!loadErr && <ModePill status={status} />}
          <span className="inline-flex items-center gap-1.5 rounded-full border border-down/30 px-2.5 py-1 text-[11px] text-down"><Lock size={11} aria-hidden /> No order<span className="-ml-1 hidden sm:inline">access</span></span>
        </div>
      </div>

      {/* Mobile agent picker */}
      <div className="-mx-1 flex gap-1 overflow-x-auto px-1 pb-0.5 lg:hidden" role="group" aria-label="Choose an agent">
        {agents ? agents.map((a) => <AgentButton key={a.id} a={a} compact active={a.id === agentId} onClick={() => setAgentId(a.id)} />)
          : !loadErr && Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-11 w-36 shrink-0 rounded-xl" />)}
      </div>

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[264px_1fr]">
        {/* Desktop sidebar */}
        <aside className="hidden min-h-0 flex-col gap-4 overflow-y-auto lg:flex" aria-label="Agents and guardrails">
          {!loadErr && <div className="rounded-2xl border border-line/70 bg-surface/80 p-2" role="group" aria-label="Choose an agent">
            {agents ? agents.map((a) => <AgentButton key={a.id} a={a} active={a.id === agentId} onClick={() => setAgentId(a.id)} />)
              : Array.from({ length: 7 }).map((_, i) => <Skeleton key={i} className="mb-1 h-12 w-full rounded-xl" />)}
          </div>}
          <Guardrails status={status} usage={usage} />
        </aside>

        {/* Chat */}
        <section className="relative flex min-h-0 flex-col overflow-hidden rounded-2xl border border-line/70 bg-surface" aria-label="WaveAI conversation">
          <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-40 bg-gradient-to-b from-accent/[0.06] via-accent2/[0.03] to-transparent" />
          <header className="relative flex items-center gap-3 border-b border-line/60 px-4 py-3">
            {agent ? (
              <>
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-accent/25 to-accent2/25 text-accent">
                  {(() => { const Icon = ICONS[agent.id] ?? Bot; return <Icon size={17} aria-hidden />; })()}
                </span>
                <div className="min-w-0 flex-1">
                  <h2 className="truncate text-sm font-semibold">{agent.name}</h2>
                  <p className="truncate text-xs text-muted">{agent.description}</p>
                </div>
                <button type="button" className="btn-ghost h-8 shrink-0 px-2.5 text-xs" disabled={busy || msgs.length === 0}
                  onClick={() => setThreads((t) => ({ ...t, [agentId]: [] }))}><MessageSquarePlus size={13} /> <span className="hidden sm:inline">New chat</span></button>
              </>
            ) : <Skeleton className="h-9 w-64" />}
          </header>

          <div ref={scroller} className="relative min-h-0 flex-1 overflow-y-auto px-3 py-5 sm:px-5" aria-live="polite" aria-busy={busy}>
            {loadErr ? (
              <div className="mx-auto max-w-lg py-8">
                <ErrorBox message={apiDown ? "WaveAI needs the TradingWave API, which isn't reachable right now. Nothing is shown until it's back." : loadErr} onRetry={load} />
              </div>
            ) : msgs.length === 0 ? (
              <motion.div key={agentId} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="mx-auto max-w-xl py-6 text-center sm:py-10">
                <div className="relative mx-auto grid h-14 w-14 place-items-center">
                  <motion.span aria-hidden className="absolute inset-0 rounded-2xl bg-gradient-to-br from-accent/30 to-accent2/30 blur-md"
                    animate={reduce ? undefined : { opacity: [0.5, 0.9, 0.5] }} transition={{ duration: 3, repeat: Infinity }} />
                  <span className="relative grid h-14 w-14 place-items-center rounded-2xl border border-accent/30 bg-surface text-accent">
                    {(() => { const Icon = (agent && ICONS[agent.id]) || Bot; return <Icon size={24} aria-hidden />; })()}
                  </span>
                </div>
                <h3 className="mt-4 text-lg font-semibold">{agent ? agent.name : "Loading agents"}</h3>
                <p className="mx-auto mt-1 max-w-md text-sm text-muted">{agent?.description}</p>
                <div className="mt-6 grid gap-2">
                  {agent?.starters.map((s, i) => (
                    <motion.button key={s} type="button" disabled={disabled} onClick={() => send(s)}
                      initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: reduce ? 0 : 0.05 * i }}
                      className="rounded-xl border border-line bg-surface/80 px-4 py-3 text-left text-sm text-muted transition hover:border-accent/50 hover:text-fg disabled:opacity-50">
                      {s}
                    </motion.button>
                  ))}
                </div>
              </motion.div>
            ) : (
              <div className="mx-auto max-w-3xl space-y-6">
                <AnimatePresence initial={false}>
                  {msgs.map((m) => m.role === "user" ? (
                    <motion.div key={m.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="flex justify-end gap-3">
                      <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-gradient-to-br from-accent/[0.16] to-accent2/[0.12] px-4 py-2.5 text-sm leading-relaxed sm:max-w-[75%]">
                        <span className="sr-only">You said: </span><p className="whitespace-pre-wrap break-words">{m.text}</p>
                      </div>
                      <span className="hidden h-8 w-8 shrink-0 place-items-center rounded-full bg-raised text-muted sm:grid" aria-hidden><User size={14} /></span>
                    </motion.div>
                  ) : (
                    <motion.div key={m.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="flex gap-3">
                      <span className="hidden h-8 w-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-accent/30 to-accent2/30 text-accent sm:grid" aria-hidden><Bot size={14} /></span>
                      <div className="min-w-0 flex-1 space-y-3">
                        <span className="sr-only">WaveAI: </span>
                        {m.tools.filter((c) => c.status === "executed" && c.access === "read").length > 0 && (
                          <div className="flex flex-col gap-1.5">
                            {m.tools.filter((c) => c.status === "executed" && c.access === "read").map((c) => <ToolCallCard key={c.id} card={c} />)}
                          </div>
                        )}
                        {m.error ? <ErrorBox message={m.error} /> : (
                          <div className={cn("rounded-2xl rounded-tl-md border px-4 py-3", m.turn?.refused ? "border-warn/40 bg-warn/[0.06]" : "border-line/70 bg-raised/30")}>
                            {m.turn?.refused && <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-warn"><ShieldAlert size={12} aria-hidden /> Outside what WaveAI can do</div>}
                            {m.text ? <Markdown text={m.text} /> : <Typing />}
                            {m.streaming && m.text && <span aria-hidden className="ml-0.5 inline-block h-3.5 w-1.5 translate-y-0.5 animate-pulse rounded-sm bg-accent" />}
                          </div>
                        )}
                        {m.turn?.strategy && (
                          <StrategyPreview draft={m.turn.strategy} savedId={m.savedStrategyId} busy={m.busy} canWrite={canWrite}
                            onOpen={() => openInBuilder(m)} onBacktest={() => backtest(m.agent, m)} />
                        )}
                        {m.tools.filter((c) => !(c.status === "executed" && c.access === "read")).map((c) => (
                          <ToolCallCard key={c.id} card={c} readOnly={!canWrite}
                            onConfirm={(card) => confirm(m.agent, m, card)} onCancel={(card) => cancel(m.agent, m, card)} />
                        ))}
                        {m.wantsBacktest && <p className="text-xs text-accent">Confirm saving the draft and I&apos;ll propose the backtest next.</p>}
                        {m.actionError && <ErrorBox message={m.actionError} />}
                        {m.turn && !m.streaming && (
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-subtle">
                            <span className="inline-flex items-center gap-1"><Cpu size={11} aria-hidden />
                              {m.turn.engine === "policy" ? "Policy guardrail" : m.turn.llm_used ? `${m.turn.provider ?? "LLM"}${m.turn.model ? ` · ${m.turn.model}` : ""}` : "Rule-based"}</span>
                            {m.turn.policy.output_violations > 0 && <span className="text-warn">· filtered {m.turn.policy.output_violations} sentence(s)</span>}
                            {m.turn.note && <span className="inline-flex items-center gap-1" title={m.turn.note}><Info size={11} aria-hidden /> {m.turn.note.length > 90 ? `${m.turn.note.slice(0, 90)}…` : m.turn.note}</span>}
                          </div>
                        )}
                      </div>
                    </motion.div>
                  ))}
                </AnimatePresence>
              </div>
            )}
          </div>

          {/* Composer */}
          <div className="relative border-t border-line/60 bg-surface/90 p-3 backdrop-blur">
            <form className="mx-auto flex max-w-3xl items-end gap-2" onSubmit={(e) => { e.preventDefault(); send(input); }}>
              <label htmlFor="wa-in" className="sr-only">Message {agent?.name ?? "WaveAI"}</label>
              <textarea id="wa-in" ref={inputRef} rows={1} value={input} disabled={apiDown || !agent}
                placeholder={apiDown ? "API unavailable" : agent ? `Ask ${agent.name}…` : "Loading…"}
                className="input max-h-40 min-h-[44px] flex-1 resize-none rounded-xl py-2.5"
                onChange={(e) => { setInput(e.target.value); e.currentTarget.style.height = "auto"; e.currentTarget.style.height = `${Math.min(160, e.currentTarget.scrollHeight)}px`; }}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }} />
              {busy ? (
                <button type="button" className="btn-ghost h-11 w-11 !p-0" onClick={() => abort.current?.abort()} aria-label="Stop"><Square size={14} /></button>
              ) : (
                <button className="btn-primary h-11 w-11 !p-0" disabled={disabled || !input.trim()} aria-label="Send"><ArrowUp size={17} /></button>
              )}
            </form>
            <details className="mx-auto mt-2 max-w-3xl text-[11px] text-subtle">
              <summary className="cursor-pointer select-none"><strong className="font-semibold text-muted">Not investment advice.</strong><span className="hidden sm:inline"> WaveAI doesn&apos;t recommend securities, predict prices or promise returns. Simulated results don&apos;t indicate future performance.</span></summary>
              <p className="mt-1.5 leading-relaxed">{status?.disclaimer}</p>
            </details>
          </div>
        </section>
      </div>

    </div>
    {/* Mobile guardrails: below the fold so the conversation keeps the screen */}
    <div className="mt-4 lg:hidden"><details className="rounded-xl border border-line/70 bg-surface p-3 text-xs">
      <summary className="cursor-pointer select-none font-medium">Permissions, mode & usage</summary>
      <div className="mt-3"><Guardrails status={status} usage={usage} /></div>
    </details></div>
    </>
  );
}

export default function WaveAIPage() {
  return <Suspense fallback={<Skeleton className="h-[60vh] w-full rounded-2xl" />}><Workspace /></Suspense>;
}
