"use client";
import { useEffect, useState } from "react";
import { Cpu } from "lucide-react";
import { api, type AiProviders } from "@/lib/api";

const tone: Record<string, string> = {
  ready: "bg-up/15 text-up border-up/30",
  cooldown: "bg-warn/15 text-warn border-warn/30",
  no_key: "bg-line/40 text-subtle border-line",
  terms_blocked: "bg-line/40 text-subtle border-line",
};
const word: Record<string, string> = { ready: "Ready", cooldown: "Quota cooldown", no_key: "No key", terms_blocked: "No-training terms not attested" };

/** WaveAI LLM failover chain: providers in priority order, the active one highlighted. */
export function ProviderChain({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<AiProviders | null>(null);
  useEffect(() => { api.ai.providers().then(setData).catch(() => setData(null)); }, [refreshKey]);
  if (!data) return null;
  return (
    <div className="mb-4 rounded-xl border border-line px-4 py-3 text-xs">
      <div className="mb-2 flex items-center gap-2 font-semibold"><Cpu size={13} className="text-accent" /> AI engine chain
        <span className="font-normal text-subtle">· switches to the next provider when one runs out of free quota</span></div>
      <ol className="flex flex-wrap items-center gap-1.5">
        {data.chain.map((p) => (
          <li key={p.id} title={p.last_error ? `Last error: ${p.last_error}` : p.model}
            className={`rounded-full border px-2.5 py-1 ${tone[p.state]} ${data.active === p.id ? "ring-1 ring-accent" : ""}`}>
            {p.rank}. {p.label} <span className="opacity-70">· {p.state === "cooldown" ? `${word.cooldown} ${Math.ceil(p.cooldown_seconds_left / 60)}m` : word[p.state]}</span>
          </li>
        ))}
        <li className={`rounded-full border border-line px-2.5 py-1 text-muted ${data.active === "rule-based" ? "ring-1 ring-accent" : ""}`}>
          {data.chain.length + 1}. Rule-based parser <span className="opacity-70">· always on</span>
        </li>
      </ol>
    </div>
  );
}

export function EngineBadge({ engine, provider, model }: { engine?: string; provider?: string | null; model?: string | null }) {
  if (!engine) return null;
  const llm = engine.startsWith("llm:");
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-line px-2 py-0.5 text-[11px] text-muted">
      <Cpu size={11} /> {llm ? `${provider ?? engine.slice(4)}${model ? ` · ${model}` : ""}` : "Rule-based parser"}
    </span>
  );
}
