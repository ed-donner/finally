"use client";

import { useEffect, useRef } from "react";
import { AreaSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { chartOptions } from "./chartTheme";
import { toChartData } from "@/lib/chartData";
import { fmtPct, fmtPrice, signClass } from "@/lib/format";
import { dailyChangePercent } from "@/lib/portfolio";
import { usePriceState } from "@/lib/priceStore";

const EMPTY: never[] = [];

export default function MainChart({ ticker }: { ticker: string | null }) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<ISeriesApi<"Area"> | null>(null);
  const lastTime = useRef<number>(0);

  const points = usePriceState((s) => (ticker ? s.history[ticker] : undefined)) ?? EMPTY;
  const quote = usePriceState((s) => (ticker ? s.prices[ticker] : undefined));

  useEffect(() => {
    if (!container.current) return;
    const c = createChart(container.current, chartOptions);
    series.current = c.addSeries(AreaSeries, {
      lineColor: "#209dd7",
      lineWidth: 2,
      topColor: "rgba(32, 157, 215, 0.28)",
      bottomColor: "rgba(32, 157, 215, 0.0)",
      priceLineColor: "#ecad0a",
      priceLineStyle: 2,
      lastValueVisible: true,
    });
    chart.current = c;
    return () => {
      c.remove();
      chart.current = null;
      series.current = null;
    };
  }, []);

  // Reset when ticker changes.
  useEffect(() => {
    lastTime.current = 0;
    series.current?.setData([]);
  }, [ticker]);

  useEffect(() => {
    const s = series.current;
    if (!s) return;
    const data = toChartData(points);
    if (data.length === 0) return;
    const last = data[data.length - 1];
    if (lastTime.current === 0) {
      s.setData(data.map((d) => ({ time: d.time as UTCTimestamp, value: d.value })));
      chart.current?.timeScale().fitContent();
    } else if (last.time >= lastTime.current) {
      s.update({ time: last.time as UTCTimestamp, value: last.value });
    }
    lastTime.current = last.time;
  }, [points]);

  const day = dailyChangePercent(quote?.price, quote?.session_open);
  const isUp = (day ?? 0) >= 0;

  useEffect(() => {
    series.current?.applyOptions(
      isUp
        ? { lineColor: "#209dd7", topColor: "rgba(32, 157, 215, 0.28)", bottomColor: "rgba(32, 157, 215, 0)" }
        : { lineColor: "#ef4444", topColor: "rgba(239, 68, 68, 0.22)", bottomColor: "rgba(239, 68, 68, 0)" },
    );
  }, [isUp]);

  return (
    <section className="panel h-full" data-testid="main-chart" data-ticker={ticker ?? ""}>
      <div className="panel-title">
        <span className="flex items-center gap-3">
          <span>
            <span className="tag">◆</span> Chart
          </span>
          {ticker && (
            <>
              <span className="text-[13px] font-semibold tracking-normal text-mute-bright normal-case">{ticker}</span>
              <span className="text-[13px] tracking-normal text-mute-bright">{fmtPrice(quote?.price)}</span>
              <span className={`text-[11px] tracking-normal ${signClass(day)}`}>{fmtPct(day)}</span>
            </>
          )}
        </span>
        <span className="text-mute-dim">
          {quote?.session_open != null ? `OPEN ${fmtPrice(quote.session_open)}` : "SINCE PAGE LOAD"}
        </span>
      </div>
      <div className="relative flex-1 min-h-0">
        <div ref={container} className="absolute inset-0" />
        {(!ticker || points.length < 2) && (
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none font-mono text-[11px] text-mute-dim">
            {ticker ? `Collecting ${ticker} ticks…` : "Select a ticker from the watchlist"}
          </div>
        )}
      </div>
    </section>
  );
}
