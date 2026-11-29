"use client";

import { useEffect, useRef } from "react";
import { BaselineSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { chartOptions } from "./chartTheme";
import { isoToSeconds } from "@/lib/chartData";
import type { Snapshot } from "@/lib/types";

/** Snapshots → strictly increasing chart points (last value per second wins). */
export function snapshotsToData(snapshots: Snapshot[]): { time: number; value: number }[] {
  const out: { time: number; value: number }[] = [];
  for (const s of snapshots) {
    const t = isoToSeconds(s.recorded_at);
    if (!Number.isFinite(t)) continue;
    const last = out[out.length - 1];
    if (last && t < last.time) continue;
    if (last && t === last.time) last.value = s.total_value;
    else out.push({ time: t, value: s.total_value });
  }
  return out;
}

export default function PnlChart({ snapshots }: { snapshots: Snapshot[] }) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<ISeriesApi<"Baseline"> | null>(null);

  useEffect(() => {
    if (!container.current) return;
    const c = createChart(container.current, {
      ...chartOptions,
      timeScale: { ...chartOptions.timeScale, secondsVisible: false },
    });
    series.current = c.addSeries(BaselineSeries, {
      baseValue: { type: "price", price: 10000 },
      topLineColor: "#22c55e",
      topFillColor1: "rgba(34, 197, 94, 0.25)",
      topFillColor2: "rgba(34, 197, 94, 0.02)",
      bottomLineColor: "#ef4444",
      bottomFillColor1: "rgba(239, 68, 68, 0.02)",
      bottomFillColor2: "rgba(239, 68, 68, 0.25)",
      lineWidth: 2,
    });
    chart.current = c;
    return () => {
      c.remove();
      chart.current = null;
      series.current = null;
    };
  }, []);

  useEffect(() => {
    const data = snapshotsToData(snapshots);
    if (!series.current) return;
    if (data.length > 0) series.current.applyOptions({ baseValue: { type: "price", price: data[0].value } });
    series.current.setData(data.map((d) => ({ time: d.time as UTCTimestamp, value: d.value })));
    chart.current?.timeScale().fitContent();
  }, [snapshots]);

  const first = snapshots[0]?.total_value;
  const last = snapshots[snapshots.length - 1]?.total_value;
  const delta = first != null && last != null ? last - first : null;

  return (
    <section className="panel h-full" data-testid="pnl-chart" data-points={snapshots.length}>
      <div className="panel-title">
        <span>
          <span className="tag">◆</span> Portfolio Value
        </span>
        <span className={delta == null ? "" : delta >= 0 ? "text-up" : "text-down"}>
          {delta == null ? "" : `${delta >= 0 ? "+" : "-"}$${Math.abs(delta).toFixed(2)}`}
          <span className="text-mute-dim"> · {snapshots.length} pts</span>
        </span>
      </div>
      <div className="relative flex-1 min-h-0">
        <div ref={container} className="absolute inset-0" />
      </div>
    </section>
  );
}
