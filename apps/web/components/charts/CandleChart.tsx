"use client";
import { useEffect, useRef } from "react";
import { CandlestickSeries, ColorType, createChart, HistogramSeries, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import type { Bar } from "@/lib/api";
import { useChartColors } from "./colors";

const toTs = (t: string | number): UTCTimestamp => {
  if (typeof t === "number") return (t > 1e12 ? Math.floor(t / 1000) : t) as UTCTimestamp;
  return Math.floor(new Date(t).getTime() / 1000) as UTCTimestamp;
};

export function CandleChart({ bars, height = 440 }: { bars: Bar[]; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const c = useChartColors();

  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, {
      height,
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: c.muted, fontFamily: "var(--font-geist-mono), monospace", fontSize: 11 },
      grid: { vertLines: { color: c.line }, horzLines: { color: c.line } },
      rightPriceScale: { borderColor: c.line },
      timeScale: { borderColor: c.line, timeVisible: true },
      crosshair: { mode: 1 },
    });
    chartRef.current = chart;
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: c.up, downColor: c.down, borderUpColor: c.up, borderDownColor: c.down, wickUpColor: c.up, wickDownColor: c.down,
    });
    const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    const seen = new Set<number>();
    const sorted = [...bars].map((b) => ({ ...b, t: toTs(b.ts) })).sort((a, b) => a.t - b.t).filter((b) => (seen.has(b.t) ? false : (seen.add(b.t), true)));
    candles.setData(sorted.map((b) => ({ time: b.t, open: b.o, high: b.h, low: b.l, close: b.c })));
    vol.setData(sorted.map((b) => ({ time: b.t, value: b.v, color: b.c >= b.o ? c.accentSoft : c.downSoft })));
    chart.timeScale().fitContent();
    return () => { chart.remove(); chartRef.current = null; };
  }, [bars, height, c]);

  return <div ref={ref} style={{ height }} className="w-full" role="img" aria-label="Candlestick price chart" />;
}
