"use client";
import { useEffect, useState } from "react";
import { errMsg } from "@/lib/api";
import { ErrorBox, Field, Modal } from "@/components/ui";

/** Every admin change asks why; the reason is stored in the audit log with the before/after state. */
export function ReasonDialog({ open, title, description, confirmLabel, danger, onClose, onConfirm, children }: {
  open: boolean; title: string; description?: React.ReactNode; confirmLabel: string; danger?: boolean;
  onClose: () => void; onConfirm: (reason: string) => Promise<unknown>; children?: React.ReactNode;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (open) { setReason(""); setErr(null); } }, [open]);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await onConfirm(reason.trim()); onClose(); } catch (e2) { setErr(errMsg(e2)); } finally { setBusy(false); }
  };
  return (
    <Modal open={open} onClose={onClose} title={title}>
      <form onSubmit={submit} className="space-y-4">
        {description && <div className="text-sm text-muted">{description}</div>}
        {children}
        <Field label="Reason (recorded in the audit log)" htmlFor="admin-reason">
          <textarea id="admin-reason" className="input min-h-[80px]" required minLength={5} maxLength={300} value={reason}
            onChange={(e) => setReason(e.target.value)} placeholder="e.g. Ticket TW-4821: customer verified identity on call" />
        </Field>
        {err && <ErrorBox message={err} />}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
          <button className={danger ? "btn-danger" : "btn-primary"} disabled={busy || reason.trim().length < 5}>{busy ? "Working…" : confirmLabel}</button>
        </div>
      </form>
    </Modal>
  );
}
