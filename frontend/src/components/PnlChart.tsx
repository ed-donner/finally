"use client";

import { useEffect, useRef } from "react";
import { BaselineSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import type { Snapshot } from "@/lib/types";
import { CHART_THEME } from "./PriceChart";

/** Converts snapshots to strictly ascending, unique whole-second points. */
export function snapshotsToPoints(snapshots: Snapshot[]): { time: UTCTimestamp; value: number }[] {
  const out: { time: UTCTimestamp; value: number }[] = [];
  for (const s of snapshots) {
    const ms = Date.parse(s.recorded_at);
    if (!Number.isFinite(ms)) continue;
    const time = Math.floor(ms / 1000) as UTCTimestamp;
    const last = out[out.length - 1];
    if (last && time <= last.time) {
      if (time === last.time) last.value = s.total_value;
      continue;
    }
    out.push({ time, value: s.total_value });
  }
  return out;
}

/** Total portfolio value over time, shaded above/below the $10k starting balance. */
export default function PnlChart({ snapshots, baseline = 10000 }: { snapshots: Snapshot[]; baseline?: number }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Baseline"> | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      ...CHART_THEME,
      timeScale: { ...CHART_THEME.timeScale, secondsVisible: false },
    });
    seriesRef.current = chart.addSeries(BaselineSeries, {
      baseValue: { type: "price", price: baseline },
      topLineColor: "#2ebd85",
      topFillColor1: "rgba(46, 189, 133, 0.25)",
      topFillColor2: "rgba(46, 189, 133, 0.02)",
      bottomLineColor: "#f6465d",
      bottomFillColor1: "rgba(246, 70, 93, 0.02)",
      bottomFillColor2: "rgba(246, 70, 93, 0.25)",
      lineWidth: 2,
    });
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, [baseline]);

  useEffect(() => {
    seriesRef.current?.setData(snapshotsToPoints(snapshots));
    chartRef.current?.timeScale().fitContent();
  }, [snapshots]);

  return <div ref={containerRef} className="h-full w-full" />;
}
