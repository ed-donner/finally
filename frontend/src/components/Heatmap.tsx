"use client";

import { ResponsiveContainer, Treemap } from "recharts";
import { formatPercent } from "@/lib/format";
import { heatmapColor } from "@/lib/portfolio";
import type { Position } from "@/lib/types";

interface TileProps {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  depth?: number;
  name?: string;
  pnlPercent?: number;
  fill?: string;
}

function Tile({ x = 0, y = 0, width = 0, height = 0, depth, name, pnlPercent = 0, fill }: TileProps) {
  if (depth !== 1 || width <= 0 || height <= 0) return null;
  const showLabel = width > 38 && height > 22;
  const showPct = width > 46 && height > 38;
  return (
    <g data-testid={`heatmap-tile-${name}`} data-pnl-percent={pnlPercent.toFixed(2)} data-fill={fill}>
      <rect x={x} y={y} width={width} height={height} fill={fill} stroke="#121821" strokeWidth={2} />
      {showLabel && (
        <text x={x + 6} y={y + 16} fill="#f3f6f9" fontSize={12} fontWeight={600}>
          {name}
        </text>
      )}
      {showPct && (
        <text x={x + 6} y={y + 31} fill="#f3f6f9" fillOpacity={0.85} fontSize={11}>
          {formatPercent(pnlPercent)}
        </text>
      )}
    </g>
  );
}

/** Positions sized by market value (portfolio weight), colored by unrealized P&L %. */
export default function Heatmap({ positions }: { positions: Position[] }) {
  const data = positions
    .filter((p) => p.market_value > 0)
    .map((p) => ({
      name: p.ticker,
      value: p.market_value,
      pnlPercent: p.unrealized_pnl_percent,
      fill: heatmapColor(p.unrealized_pnl_percent),
    }));

  if (data.length === 0) {
    return (
      <div data-testid="heatmap-empty" className="flex h-full items-center justify-center px-6 text-center text-xs text-muted">
        No positions yet. Buy a ticker from the trade bar and it will appear here, sized by its share of your portfolio.
      </div>
    );
  }

  return (
    <div className="h-full w-full p-1">
      <ResponsiveContainer width="100%" height="100%">
        <Treemap data={data} dataKey="value" nameKey="name" isAnimationActive={false} content={<Tile />} />
      </ResponsiveContainer>
    </div>
  );
}
