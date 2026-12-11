# TradingWave — Web (Next.js 15)

Frontend for TradingWave ("Trade Smarter. Automate Better."). App Router, React 19, TypeScript, Tailwind 3, framer-motion, dnd-kit, recharts, lightweight-charts.

## Scripts
| Script | What it does |
|---|---|
| `npm run dev` | Dev server on :3000 |
| `npm run build` | Production build (`output: standalone`, used by the Dockerfile) |
| `npm run build:pages` | Static export for GitHub Pages → `out/` with basePath `/tradingwave11`, trailing slashes, `.nojekyll` |
| `npm run lint` | ESLint (next/core-web-vitals + next/typescript) |
| `npm run typecheck` | `tsc --noEmit` |

## Config
`NEXT_PUBLIC_API_URL` (default `http://localhost:8000/api/v1`) — baked in at build time. See `.env.example`.
The GitHub Pages build talks to whatever API URL was set at build time; with no reachable API every app page shows an "API unavailable" banner (no fake data — only the landing hero visual is illustrative).

## Routes (all export-safe, client-side data fetching, query strings instead of dynamic segments)
- Public: `/`, `/login` (with MFA step), `/signup`
- App: `/app`, `/app/strategies`, `/app/strategies/edit?id=`, `/app/backtest?strategy=&id=`, `/app/paper`, `/app/brokers`, `/app/terminal`, `/app/waveai`, `/app/settings`
- Admin: `/admin`, `/admin/users`, `/admin/audit`

## Structure
- `lib/api.ts` — typed client for the shared API contract; JWT kept in memory + localStorage; 401 → sign-out event; network failure → API-down banner.
- `lib/auth.tsx`, `lib/theme.tsx` — auth guard/session and dark/light theme (CSS-variable tokens in `app/globals.css`).
- `components/builder/*` — Visual (dnd-kit), AI and Code (JSON + live validation) strategy builder tabs; all produce Strategy DSL v1.

## Docker
`docker build --build-arg NEXT_PUBLIC_API_URL=https://api.example.com/api/v1 -t tradingwave-web . && docker run -p 3000:3000 tradingwave-web`
