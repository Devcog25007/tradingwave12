import Link from "next/link";

export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <defs>
        <linearGradient id="twg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="rgb(var(--accent))" />
          <stop offset="1" stopColor="rgb(var(--accent-2))" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="30" height="30" rx="9" fill="none" stroke="url(#twg)" strokeWidth="1.5" />
      <path d="M6 19 C 9 19, 10 11, 13 11 S 17 22, 20 22 S 24 13, 26 12" fill="none" stroke="url(#twg)" strokeWidth="2.2" strokeLinecap="round" />
      <circle cx="26" cy="12" r="1.8" fill="rgb(var(--accent))" />
    </svg>
  );
}

export function Logo({ href = "/" }: { href?: string }) {
  return (
    <Link href={href} className="group inline-flex items-center gap-2.5" aria-label="TradingWave home">
      <LogoMark />
      <span className="text-[15px] font-semibold tracking-tight">
        Trading<span className="text-accent">Wave</span>
      </span>
    </Link>
  );
}
