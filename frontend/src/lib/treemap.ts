export interface TreemapItem {
  id: string;
  value: number;
}

export interface TreemapRect {
  id: string;
  value: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Worst aspect ratio of a row laid along a side of length `side`. */
function worst(row: number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  if (sum <= 0 || side <= 0) return Infinity;
  const max = Math.max(...row);
  const min = Math.min(...row);
  const s2 = side * side;
  const sum2 = sum * sum;
  return Math.max((s2 * max) / sum2, sum2 / (s2 * min));
}

/**
 * Squarified treemap (Bruls, Huizing & van Wijk). Returns rectangles in the
 * same coordinate space as (x, y, width, height). Items with non-positive
 * values are dropped. Output is sorted by value descending.
 */
export function squarify(items: TreemapItem[], x: number, y: number, width: number, height: number): TreemapRect[] {
  const data = items.filter((i) => i.value > 0).sort((a, b) => b.value - a.value);
  const total = data.reduce((s, i) => s + i.value, 0);
  if (data.length === 0 || width <= 0 || height <= 0 || total <= 0) return [];

  // Scale values to areas.
  const scale = (width * height) / total;
  const areas = data.map((d) => d.value * scale);
  const out: TreemapRect[] = [];

  let rx = x;
  let ry = y;
  let rw = width;
  let rh = height;
  let i = 0;

  while (i < areas.length) {
    const side = Math.min(rw, rh);
    const row: number[] = [areas[i]];
    let j = i + 1;
    while (j < areas.length && worst([...row, areas[j]], side) <= worst(row, side)) {
      row.push(areas[j]);
      j++;
    }
    const rowSum = row.reduce((a, b) => a + b, 0);
    if (rw >= rh) {
      // Lay row vertically along the left edge.
      const colW = rowSum / rh;
      let cy = ry;
      row.forEach((a, k) => {
        const h = a / colW;
        out.push({ id: data[i + k].id, value: data[i + k].value, x: rx, y: cy, w: colW, h });
        cy += h;
      });
      rx += colW;
      rw -= colW;
    } else {
      // Lay row horizontally along the top edge.
      const rowH = rowSum / rw;
      let cx = rx;
      row.forEach((a, k) => {
        const w = a / rowH;
        out.push({ id: data[i + k].id, value: data[i + k].value, x: cx, y: ry, w, h: rowH });
        cx += w;
      });
      ry += rowH;
      rh -= rowH;
    }
    i = j;
  }
  return out;
}

/**
 * Heatmap cell color from unrealized P&L %. Green for profit, red for loss,
 * intensity scaled by magnitude (saturating at ±`cap`%).
 */
export function pnlColor(pnlPercent: number, cap = 5): string {
  const t = Math.min(Math.abs(pnlPercent) / cap, 1);
  if (Math.abs(pnlPercent) < 0.005) return "rgb(42, 50, 61)"; // neutral slate
  // Blend from a dark base toward a saturated green/red.
  const base = [30, 36, 44];
  const target = pnlPercent > 0 ? [22, 163, 74] : [220, 38, 38];
  const k = 0.15 + 0.85 * t;
  const c = base.map((b, idx) => Math.round(b + (target[idx] - b) * k));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}
