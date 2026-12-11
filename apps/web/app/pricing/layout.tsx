import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Pricing",
  description: "TradingWave plans for Indian algorithmic traders: Free, Pro, Elite and Institutional. Prices in INR plus 18% GST, with a 14-day free trial on Pro and Elite.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
