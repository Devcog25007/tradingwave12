"use client";
import { useEffect, useState } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { API_URL, api, onApiStatus } from "@/lib/api";

/** Shows a clear banner when the backend cannot be reached. Never fakes data. */
export function ApiBanner() {
  const [down, setDown] = useState(false);
  const [checking, setChecking] = useState(false);
  useEffect(() => onApiStatus(setDown), []);
  useEffect(() => { api.health().catch(() => {}); }, []);
  if (!down) return null;
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 border-b border-warn/30 bg-warn/10 px-4 py-2 text-sm text-fg">
      <AlertTriangle size={16} className="text-warn" aria-hidden />
      <span><strong className="font-semibold">API unavailable.</strong> Can&apos;t reach <code className="num text-xs">{API_URL}</code>. Data below is not shown until the service is back.</span>
      <button className="btn-ghost ml-auto h-7 px-2 text-xs" disabled={checking}
        onClick={async () => { setChecking(true); try { await api.health(); } catch { /* still down */ } setChecking(false); }}>
        <RefreshCw size={12} className={checking ? "animate-spin" : ""} /> Retry
      </button>
    </div>
  );
}
