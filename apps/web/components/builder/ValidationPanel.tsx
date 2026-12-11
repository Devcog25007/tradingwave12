"use client";
import { CheckCircle2, AlertTriangle, Loader2 } from "lucide-react";
import type { ValidateResult } from "@/lib/api";

export function ValidationPanel({ result, loading, error }: { result: ValidateResult | null; loading: boolean; error: string | null }) {
  return (
    <section aria-live="polite" className="panel p-4">
      <div className="mb-2 flex items-center gap-2 text-sm font-semibold">
        {loading ? <Loader2 size={15} className="animate-spin text-muted" /> : result?.valid ? <CheckCircle2 size={15} className="text-up" /> : <AlertTriangle size={15} className="text-warn" />}
        {loading ? "Validating…" : error ? "Validation unavailable" : result ? (result.valid ? "Valid strategy" : "Needs attention") : "Not validated yet"}
      </div>
      {error && <p className="text-xs text-down">{error}</p>}
      {result && !result.valid && result.errors?.length > 0 && (
        <ul className="mb-3 list-disc space-y-1 pl-5 text-xs text-down">
          {result.errors.map((e, i) => <li key={i}>{typeof e === "string" ? e : e.msg ?? JSON.stringify(e)}</li>)}
        </ul>
      )}
      {result?.preview && (
        <div>
          <div className="label mb-1 !text-[10px]">Plain-English preview</div>
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-muted">{result.preview}</p>
        </div>
      )}
    </section>
  );
}
