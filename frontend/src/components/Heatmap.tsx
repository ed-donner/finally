"use client";

import { useEffect, useRef, useState } from "react";
import { fmtPct } from "@/lib/format";
import { pnlColor, squarify } from "@/lib/treemap";
import type { Position } from "@/lib/types";

interface Props {
  positions: Position[];
  onSelect?: (ticker: string) => void;
}

export default function Heatmap({ positions, onSelect }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    update();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const byTicker = new Map(positions.map((p) => [p.ticker, p]));
  const rects = squarify(
    positions.map((p) => ({ id: p.ticker, value: p.market_value })),
    0,
    0,
    size.w,
    size.h,
  );

  return (
    <section className="panel h-full" data-testid="heatmap">
      <div className="panel-title">
        <span>
          <span className="tag">◆</span> Allocation Heatmap
        </span>
        <span className="flex items-center gap-1 text-mute-dim">
          <span className="inline-block w-2 h-2" style={{ background: pnlColor(-5) }} />
          −5%
          <span className="inline-block w-2 h-2 ml-1" style={{ background: pnlColor(5) }} />
          +5%
        </span>
      </div>
      <div ref={ref} className="relative flex-1 min-h-0 m-1">
        {rects.map((r) => {
          const p = byTicker.get(r.id)!;
          const big = r.w > 64 && r.h > 34;
          return (
            <div
              key={r.id}
              data-testid={`heatmap-cell-${r.id}`}
              data-pnl={p.unrealized_pnl_percent.toFixed(2)}
              title={`${r.id} · ${(p.weight * 100).toFixed(1)}% · ${fmtPct(p.unrealized_pnl_percent)}`}
              onClick={() => onSelect?.(r.id)}
              className="absolute overflow-hidden cursor-pointer border border-ink-900 hover:brightness-125 transition-[filter,background-color] duration-300 flex flex-col items-center justify-center font-mono text-white"
              style={{ left: r.x, top: r.y, width: r.w, height: r.h, background: pnlColor(p.unrealized_pnl_percent) }}
            >
              <span className={big ? "text-[13px] font-bold" : "text-[10px] font-semibold"}>{r.id}</span>
              {big && <span className="text-[10px] opacity-85">{fmtPct(p.unrealized_pnl_percent)}</span>}
              {big && r.h > 54 && <span className="text-[9px] opacity-60">{(p.weight * 100).toFixed(1)}%</span>}
            </div>
          );
        })}
        {positions.length === 0 && (
          <div className="absolute inset-0 flex items-center justify-center font-mono text-[11px] text-mute-dim">
            No positions yet
          </div>
        )}
      </div>
    </section>
  );
}
