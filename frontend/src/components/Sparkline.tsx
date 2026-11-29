import type { PricePoint } from "@/lib/priceStore";

interface Props {
  points: PricePoint[];
  width?: number;
  height?: number;
  color: string;
}

/** Map a price series to SVG polyline coordinates. Exported for tests. */
export function sparklinePath(points: PricePoint[], width: number, height: number, pad = 1.5): string {
  if (points.length < 2) return "";
  const values = points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = (width - pad * 2) / (points.length - 1);
  return points
    .map((p, i) => {
      const x = pad + i * step;
      const y = max === min ? height / 2 : pad + (1 - (p.value - min) / span) * (height - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

export default function Sparkline({ points, width = 72, height = 22, color }: Props) {
  // Keep sparklines short-horizon so they stay readable.
  const recent = points.length > 120 ? points.slice(-120) : points;
  const d = sparklinePath(recent, width, height);
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="block" aria-hidden>
      {d ? (
        <polyline points={d} fill="none" stroke={color} strokeWidth={1.25} strokeLinejoin="round" strokeLinecap="round" />
      ) : (
        <line x1={0} x2={width} y1={height / 2} y2={height / 2} stroke="#2a323d" strokeDasharray="2 3" />
      )}
    </svg>
  );
}
