"use client";
import Link from "next/link";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, Printer } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { d } from "@/lib/format";
import { intervalLabel, money, planName } from "@/lib/plans";
import { Badge, ErrorBox, Loading } from "@/components/ui";

const REGIME = { intra_state: "Intra-state supply (CGST + SGST)", inter_state: "Inter-state supply (IGST)", export_lut: "Export of services under LUT, without payment of IGST" };

function InvoiceView() {
  const id = useSearchParams().get("id") ?? "";
  const inv = useAsync(() => (id ? api.billing.invoice(id) : Promise.reject(new Error("No invoice selected"))), [id]);
  if (inv.loading) return <Loading label="Loading invoice" />;
  if (inv.error || !inv.data) return <ErrorBox message={inv.error ?? "Invoice not found"} onRetry={inv.reload} />;
  const i = inv.data;
  const c = i.customer, s = i.supplier;
  const title = i.status === "open" ? "Proforma invoice" : "Tax invoice";
  return (
    <>
      <div className="mb-4 flex items-center justify-between print:hidden">
        <Link href="/app/billing" className="btn-ghost"><ArrowLeft size={14} /> Billing</Link>
        <button className="btn-ghost" onClick={() => window.print()}><Printer size={14} /> Print or save PDF</button>
      </div>
      <article className="panel mx-auto max-w-3xl p-8 print:border-0 print:p-0">
        <header className="flex flex-col justify-between gap-6 border-b border-line pb-6 sm:flex-row">
          <div>
            <div className="label">{title}</div>
            <div className="num mt-1 text-xl font-semibold">{i.invoice_no ?? "Not yet issued"}</div>
            <div className="mt-1 text-xs text-muted">{i.paid_at ? `Issued ${d(i.paid_at)}` : `Raised ${d(i.created_at)}`}</div>
          </div>
          <div className="text-sm sm:text-right">
            <div className="font-semibold">{s.name}</div>
            <div className="max-w-xs text-xs text-muted">{s.address}</div>
            <div className="num mt-1 text-xs">GSTIN {s.gstin}</div>
            <div className="text-xs text-muted">{s.state} ({s.state_code})</div>
          </div>
        </header>
        <section className="grid gap-6 border-b border-line py-6 text-sm sm:grid-cols-2">
          <div>
            <div className="label mb-1">Billed to</div>
            <div className="font-medium">{c.legal_name}</div>
            {c.address && <div className="text-xs text-muted">{c.address}</div>}
            <div className="text-xs text-muted">{c.email}</div>
            {c.gstin && <div className="num mt-1 text-xs">GSTIN {c.gstin}</div>}
          </div>
          <dl className="grid grid-cols-[130px_1fr] gap-y-1 text-xs">
            <dt className="text-muted">Place of supply</dt><dd>{i.place_of_supply ? `${i.place_of_supply_state} (${i.place_of_supply})` : "Outside India"}</dd>
            <dt className="text-muted">Supply type</dt><dd>{REGIME[i.tax_regime]}</dd>
            <dt className="text-muted">SAC</dt><dd className="num">{i.sac_code}</dd>
            <dt className="text-muted">Plan</dt><dd>{planName(i.plan_code)} · {intervalLabel(i.interval)}</dd>
            {i.period_start && <><dt className="text-muted">Service period</dt><dd>{d(i.period_start)} – {d(i.period_end)}</dd></>}
            <dt className="text-muted">Status</dt><dd><Badge tone={i.status === "paid" ? "up" : i.status === "open" ? "warn" : "neutral"}>{i.status.replace("_", " ")}</Badge></dd>
          </dl>
        </section>
        <table className="table-tw mt-4">
          <thead><tr><th>Description</th><th>SAC</th><th className="!text-right">Amount ({i.currency})</th></tr></thead>
          <tbody>
            {i.lines.map((l, n) => <tr key={n}><td className="whitespace-normal">{l.description}</td><td className="num text-xs">{l.sac}</td><td className="num text-right">{money(l.amount_minor, i.currency, 2)}</td></tr>)}
          </tbody>
        </table>
        <dl className="ml-auto mt-4 grid max-w-xs grid-cols-[1fr_auto] gap-x-6 gap-y-1 text-sm">
          {i.credit_applied_minor > 0 && <><dt className="text-muted">Account credit</dt><dd className="num text-right">−{money(i.credit_applied_minor, i.currency, 2)}</dd></>}
          <dt className="text-muted">Taxable value</dt><dd className="num text-right">{money(i.taxable_minor, i.currency, 2)}</dd>
          {i.tax_regime === "intra_state" && <>
            <dt className="text-muted">CGST 9%</dt><dd className="num text-right">{money(i.cgst_minor, i.currency, 2)}</dd>
            <dt className="text-muted">SGST 9%</dt><dd className="num text-right">{money(i.sgst_minor, i.currency, 2)}</dd>
          </>}
          {i.tax_regime === "inter_state" && <><dt className="text-muted">IGST 18%</dt><dd className="num text-right">{money(i.igst_minor, i.currency, 2)}</dd></>}
          <dt className="border-t border-line pt-1 font-semibold">Total</dt><dd className="num border-t border-line pt-1 text-right font-semibold">{money(i.total_minor, i.currency, 2)}</dd>
          {i.refunded_minor > 0 && <><dt className="text-muted">Refunded</dt><dd className="num text-right">−{money(i.refunded_minor, i.currency, 2)}</dd></>}
        </dl>
        <footer className="mt-8 border-t border-line pt-4 text-[11px] leading-relaxed text-subtle">
          {i.payment_id && <p>Paid via {i.provider === "razorpay" ? "Razorpay" : i.provider} ({i.payment_method ?? "online"}), payment reference <span className="num">{i.payment_id}</span>.</p>}
          <p>Tax is not payable on reverse charge basis. This is a computer-generated invoice and does not require a signature.</p>
        </footer>
      </article>
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<Loading />}><InvoiceView /></Suspense>;
}
