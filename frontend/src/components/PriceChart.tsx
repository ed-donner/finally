"use client";

import { useEffect, useRef } from "react";
import { AreaSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import type { PricePoint } from "@/lib/marketStream";

export const CHART_THEME = {
  layout: {
    background: { color: "#121821" },
    textColor: "#7f8b9b",
    fontSize: 11,
  },
  grid: {
    vertLines: { color: "#1b232e" },
    horzLines: { color: "#1b232e" },
  },
  rightPriceScale: { borderColor: "#242e3b" },
  timeScale: { borderColor: "#242e3b", timeVisible: true, secondsVisible: true },
  crosshair: {
    vertLine: { color: "#3a4656", labelBackgroundColor: "#19212c" },
    horzLine: { color: "#3a4656", labelBackgroundColor: "#19212c" },
  },
  autoSize: true,
} as const;

function toData(points: PricePoint[]) {
  return points.map((p) => ({ time: p.time as UTCTimestamp, value: p.value }));
}

/** Live area chart for one ticker, fed by the SSE history accumulated since page load. */
export default function PriceChart({ ticker, points }: { ticker: string | null; points: PricePoint[] }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Area"> | null>(null);
  const shownRef = useRef<{ ticker: string | null; lastTime: number; length: number }>({
    ticker: null,
    lastTime: 0,
    length: 0,
  });

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, CHART_THEME);
    seriesRef.current = chart.addSeries(AreaSeries, {
      lineColor: "#209dd7",
      topColor: "rgba(32, 157, 215, 0.28)",
      bottomColor: "rgba(32, 157, 215, 0.02)",
      lineWidth: 2,
      priceLineColor: "#ecad0a",
    });
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      shownRef.current = { ticker: null, lastTime: 0, length: 0 };
    };
  }, []);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    const shown = shownRef.current;
    const last = points[points.length - 1];
    if (shown.ticker !== ticker || !last || last.time < shown.lastTime) {
      series.setData(toData(points));
      chartRef.current?.timeScale().fitContent();
    } else if (last) {
      // Append (or replace the latest second) without resetting the visible range.
      series.update({ time: last.time as UTCTimestamp, value: last.value });
    }
    shownRef.current = { ticker, lastTime: last?.time ?? 0, length: points.length };
  }, [ticker, points]);

  return <div ref={containerRef} className="h-full w-full" />;
}
