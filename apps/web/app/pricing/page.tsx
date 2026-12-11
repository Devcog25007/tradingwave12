"use client";
import Link from "next/link";
import { ArrowRight, Receipt, RefreshCcw, ShieldCheck, Smartphone } from "lucide-react";
import { SiteFooter, SiteHeader } from "@/components/marketing/SiteChrome";
import { PricingPlans } from "@/components/marketing/PricingPlans";
import { FEATURE_LABELS, FEATURE_ORDER, PLANS, limitText } from "@/lib/plans";

const faqs = [
  ["How is GST charged?", "Prices are shown before tax. Indian customers pay 18% GST: CGST and SGST when you are billed in Karnataka, IGST everywhere else. Add your GSTIN in Billing details and it appears on every tax invoice so you can claim input tax credit. Customers outside India are billed in US dollars without GST."],
  ["What happens when the trial ends?", "Pro and Elite include one 14-day trial per workspace, with no card needed. When it ends we raise an invoice; pay it within the 3-day grace period to continue, or the workspace moves to Free. Nothing you built is deleted."],
  ["Can I change plans later?", "Yes. Upgrades apply as soon as the payment succeeds and you are only charged for the rest of the current period, with credit for unused time. Downgrades take effect at the next renewal."],
  ["How do renewals work?", "Authorise UPI AutoPay or a card e-mandate at checkout and renewals are collected automatically under RBI's e-mandate rules. Without a mandate, we send an invoice to pay each period."],
  ["What if I go over a limit?", "Existing strategies, deployments and linked accounts keep working. New ones are blocked until you are back under the limit or upgrade. Daily limits reset at midnight IST."],
  ["Does any plan include live trading?", "Not yet. Live order placement is disabled for every plan until the SEBI retail algo framework review and broker approvals are complete. Broker accounts link read-only."],
];

export default function PricingPage() {
  return (
    <>
      <SiteHeader />
      <main id="main">
        <section className="relative overflow-hidden border-b border-line/60">
          <div className="grid-bg absolute inset-0 [mask-image:radial-gradient(70%_60%_at_50%_20%,black,transparent)]" aria-hidden />
          <div className="relative mx-auto max-w-7xl px-5 pb-16 pt-14 md:px-8 md:pt-20">
            <div className="mx-auto max-w-2xl text-center">
              <div className="label">Pricing</div>
              <h1 className="mt-3 text-4xl font-semibold tracking-tight md:text-5xl">Pay for the research you run.</h1>
              <p className="mt-4 text-muted">Start free, upgrade when your backtests and paper deployments outgrow it. Every plan includes Indian charge models, the strategy validator and the full audit trail.</p>
            </div>
            <div className="mt-10"><PricingPlans /></div>
            <div className="mt-8 grid gap-3 text-sm text-muted sm:grid-cols-2 lg:grid-cols-4">
              {[[Receipt, "GST tax invoice with your GSTIN"], [Smartphone, "UPI AutoPay, cards and netbanking"], [RefreshCcw, "Prorated upgrades, cancel any time"], [ShieldCheck, "Payments processed by Razorpay"]].map(([I, t]) => {
                const Icon = I as typeof Receipt;
                return <div key={t as string} className="flex items-center gap-2 rounded-xl border border-line/60 px-3 py-2.5"><Icon size={15} className="text-accent" />{t as string}</div>;
              })}
            </div>
          </div>
        </section>

        <section className="mx-auto max-w-7xl px-5 py-16 md:px-8" aria-labelledby="compare-h">
          <h2 id="compare-h" className="text-2xl font-semibold tracking-tight">Compare limits</h2>
          <p className="mt-1 text-sm text-muted">Limits apply per workspace. Daily limits reset at midnight IST.</p>
          <div className="panel mt-6 overflow-x-auto">
            <table className="table-tw min-w-[640px]">
              <thead><tr><th>Included</th>{PLANS.map((p) => <th key={p.code} className="!text-right">{p.name}</th>)}</tr></thead>
              <tbody>
                {FEATURE_ORDER.map((f) => (
                  <tr key={f}><td>{FEATURE_LABELS[f]}</td>{PLANS.map((p) => <td key={p.code} className="num text-right">{limitText(p.limits[f])}</td>)}</tr>
                ))}
                <tr><td>Free trial</td>{PLANS.map((p) => <td key={p.code} className="text-right text-muted">{p.trial_days ? `${p.trial_days} days` : "—"}</td>)}</tr>
                <tr><td>Support</td>{["Help centre", "Email, 2 business days", "Priority, 4 business hours", "Dedicated manager"].map((x) => <td key={x} className="text-right text-muted">{x}</td>)}</tr>
              </tbody>
            </table>
          </div>
        </section>

        <section className="border-t border-line/60" aria-labelledby="faq-h">
          <div className="mx-auto grid max-w-7xl gap-10 px-5 py-16 md:grid-cols-[1fr_2fr] md:px-8">
            <div>
              <h2 id="faq-h" className="text-2xl font-semibold tracking-tight">Billing questions</h2>
              <p className="mt-2 text-sm text-muted">Something else? Write to <a className="text-accent hover:underline" href="mailto:billing@tradingwave.in">billing@tradingwave.in</a> or call <a className="num text-accent hover:underline" href="tel:+919019088160">+91 90190 88160</a>.</p>
              <Link href="/signup" className="btn-primary mt-6">Create a free account <ArrowRight size={14} /></Link>
            </div>
            <dl className="divide-y divide-line/60">
              {faqs.map(([q, a]) => (
                <div key={q} className="py-4 first:pt-0">
                  <dt className="font-medium">{q}</dt>
                  <dd className="mt-1.5 text-sm leading-relaxed text-muted">{a}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>
      </main>
      <SiteFooter />
    </>
  );
}
