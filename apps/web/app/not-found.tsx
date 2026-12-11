import Link from "next/link";
export default function NotFound() {
  return (
    <main id="main" className="grid min-h-screen place-items-center px-6 text-center">
      <div>
        <div className="num text-6xl font-semibold text-accent">404</div>
        <p className="mt-3 text-muted">This page drifted off the chart.</p>
        <Link href="/" className="btn-primary mt-6">Back to TradingWave</Link>
      </div>
    </main>
  );
}
