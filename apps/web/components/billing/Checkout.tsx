"use client";
import { useEffect, useState } from "react";
import { CreditCard, Landmark, Loader2, ShieldCheck, Smartphone } from "lucide-react";
import { api, errMsg, type Checkout } from "@/lib/api";
import { money } from "@/lib/plans";
import { cn } from "@/lib/format";
import { ErrorBox, Modal } from "@/components/ui";

type Result = { ok: true } | { ok: false; message: string };

interface RazorpayOptions {
  key: string; order_id: string; amount: number; currency: string; name: string; description: string;
  prefill: Record<string, string>; theme: { color: string }; recurring?: boolean;
  handler: (r: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) => void;
  modal: { ondismiss: () => void };
}
declare global {
  interface Window { Razorpay?: new (o: RazorpayOptions) => { open: () => void; on: (ev: string, fn: (r: { error: { description: string } }) => void) => void } }
}

function loadRazorpay(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "https://checkout.razorpay.com/v1/checkout.js";
    s.onload = () => resolve();
    s.onerror = () => reject(new Error("Could not load Razorpay Checkout. Check your connection and try again."));
    document.body.appendChild(s);
  });
}

async function confirm(c: Checkout, r: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }): Promise<Result> {
  const out = await api.billing.confirm({ invoice_id: c.invoice_id, ...r });
  return out.status === "paid" ? { ok: true } : { ok: false, message: out.message ?? "Payment is processing." };
}

/** Opens Razorpay Checkout, or the offline test checkout when the API runs the mock provider. */
export function CheckoutDialog({ checkout, onClose, onDone }: { checkout: Checkout | null; onClose: () => void; onDone: (r: Result) => void }) {
  const [method, setMethod] = useState<"upi" | "card" | "netbanking">("upi");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const isMock = checkout?.provider === "mock";

  useEffect(() => {
    if (!checkout || isMock) return;
    let cancelled = false;
    (async () => {
      try {
        await loadRazorpay();
        if (cancelled || !window.Razorpay || !checkout.key_id) return;
        const rzp = new window.Razorpay({
          key: checkout.key_id, order_id: checkout.order_id, amount: checkout.amount_minor, currency: checkout.currency,
          name: checkout.name, description: checkout.description, prefill: checkout.prefill, theme: { color: "#0d9488" },
          handler: async (r) => { try { onDone(await confirm(checkout, r)); } catch (e) { onDone({ ok: false, message: errMsg(e) }); } },
          modal: { ondismiss: onClose },
        });
        rzp.on("payment.failed", (r) => onDone({ ok: false, message: r.error.description }));
        rzp.open();
      } catch (e) { setErr(errMsg(e)); }
    })();
    return () => { cancelled = true; };
  }, [checkout, isMock, onClose, onDone]);

  if (!checkout) return null;
  if (!isMock) {
    return err ? <Modal open title="Checkout" onClose={onClose}><ErrorBox message={err} /></Modal> : null;
  }

  const pay = async (outcome: "captured" | "failed") => {
    setBusy(true); setErr(null);
    try {
      const sim = await api.billing.mockCheckout({ order_id: checkout.order_id, method, outcome });
      if (sim.error) { onDone({ ok: false, message: sim.error.description }); return; }
      onDone(await confirm(checkout, sim as { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }));
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const methods = [
    { id: "upi" as const, label: "UPI AutoPay", icon: Smartphone, hint: "Mandate for renewals" },
    { id: "card" as const, label: "Card", icon: CreditCard, hint: "RBI e-mandate" },
    { id: "netbanking" as const, label: "Netbanking", icon: Landmark, hint: "Pay each renewal" },
  ];
  return (
    <Modal open title="Complete payment" onClose={onClose}
      footer={<>
        <button className="btn-ghost" disabled={busy} onClick={() => pay("failed")}>Simulate decline</button>
        <button className="btn-primary" disabled={busy} onClick={() => pay("captured")}>
          {busy ? <Loader2 size={15} className="animate-spin" /> : <ShieldCheck size={15} />} Pay {money(checkout.amount_minor, checkout.currency)}
        </button>
      </>}>
      <div className="rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-fg">
        Test checkout: the API has no Razorpay keys configured, so no money moves. Production uses Razorpay Checkout.
      </div>
      <div className="mt-4 text-sm">
        <div className="text-muted">{checkout.description}</div>
        <div className="num mt-1 text-2xl font-semibold">{money(checkout.amount_minor, checkout.currency)}</div>
        <div className="text-xs text-subtle">{checkout.currency === "INR" ? "Includes 18% GST" : "No GST (export of services)"}</div>
      </div>
      <fieldset className="mt-5">
        <legend className="label mb-2">Payment method</legend>
        <div className="grid grid-cols-3 gap-2">
          {methods.map((m) => (
            <button key={m.id} type="button" aria-pressed={method === m.id} onClick={() => setMethod(m.id)}
              className={cn("rounded-xl border p-3 text-left transition", method === m.id ? "border-accent/60 bg-accent/5" : "border-line hover:bg-raised")}>
              <m.icon size={16} className={method === m.id ? "text-accent" : "text-muted"} />
              <div className="mt-2 text-xs font-medium">{m.label}</div>
              <div className="text-[10px] text-subtle">{m.hint}</div>
            </button>
          ))}
        </div>
      </fieldset>
      {err && <div className="mt-4"><ErrorBox message={err} /></div>}
    </Modal>
  );
}
