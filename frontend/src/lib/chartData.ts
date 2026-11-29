import type { PricePoint } from "./priceStore";

/**
 * Convert points to whole-second, strictly increasing chart data
 * (lightweight-charts rejects duplicate or decreasing times). Last value
 * within a second wins.
 */
export function toChartData(points: PricePoint[]): { time: number; value: number }[] {
  const out: { time: number; value: number }[] = [];
  for (const p of points) {
    const t = Math.floor(p.time);
    const last = out[out.length - 1];
    if (last && t < last.time) continue;
    if (last && t === last.time) last.value = p.value;
    else out.push({ time: t, value: p.value });
  }
  return out;
}

export function isoToSeconds(iso: string): number {
  return Math.floor(Date.parse(iso) / 1000);
}
