/** @type {import('next').NextConfig} */
const isPages = process.env.PAGES === "1";
const base = process.env.PAGES_BASE_PATH || "/tradingwave11";

const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  eslint: { ignoreDuringBuilds: false },
  env: { NEXT_PUBLIC_BASE_PATH: isPages ? base : "" },
  ...(isPages
    ? {
        output: "export",
        basePath: base,
        assetPrefix: base,
        trailingSlash: true,
        images: { unoptimized: true },
      }
    : { output: "standalone" }),
};

export default nextConfig;
