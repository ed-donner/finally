import { appendPoint } from "@/lib/priceStore";
import { toChartData } from "@/lib/chartData";
import { pnlColor, squarify } from "@/lib/treemap";
import { snapshotsToData } from "@/components/PnlChart";
import { sparklinePath } from "@/components/Sparkline";

describe("squarify", () => {
  it("fills the area exactly and preserves proportions", () => {
    const rects = squarify(
      [
        { id: "A", value: 6 },
        { id: "B", value: 6 },
        { id: "C", value: 4 },
        { id: "D", value: 3 },
        { id: "E", value: 2 },
        { id: "F", value: 2 },
        { id: "G", value: 1 },
      ],
      0,
      0,
      600,
      400,
    );
    expect(rects).toHaveLength(7);
    const area = rects.reduce((s, r) => s + r.w * r.h, 0);
    expect(area).toBeCloseTo(240000);
    const a = rects.find((r) => r.id === "A")!;
    expect((a.w * a.h) / 240000).toBeCloseTo(6 / 24);
    for (const r of rects) {
      expect(r.x).toBeGreaterThanOrEqual(-1e-6);
      expect(r.y).toBeGreaterThanOrEqual(-1e-6);
      expect(r.x + r.w).toBeLessThanOrEqual(600 + 1e-6);
      expect(r.y + r.h).toBeLessThanOrEqual(400 + 1e-6);
    }
  });
  it("drops zero values and handles empty input", () => {
    expect(squarify([], 0, 0, 100, 100)).toEqual([]);
    expect(squarify([{ id: "A", value: 0 }], 0, 0, 100, 100)).toEqual([]);
    const one = squarify([{ id: "A", value: 5 }], 0, 0, 100, 50);
    expect(one[0]).toMatchObject({ x: 0, y: 0, w: 100, h: 50 });
  });
});

describe("pnlColor", () => {
  const rgb = (s: string) => s.match(/\d+/g)!.map(Number);
  it("is green for profit and red for loss", () => {
    const [r1, g1] = rgb(pnlColor(3));
    expect(g1).toBeGreaterThan(r1);
    const [r2, g2] = rgb(pnlColor(-3));
    expect(r2).toBeGreaterThan(g2);
  });
  it("scales intensity with magnitude", () => {
    expect(rgb(pnlColor(4))[1]).toBeGreaterThan(rgb(pnlColor(1))[1]);
    expect(rgb(pnlColor(-4))[0]).toBeGreaterThan(rgb(pnlColor(-1))[0]);
  });
});

describe("chart data helpers", () => {
  it("toChartData floors and dedupes timestamps", () => {
    const d = toChartData([
      { time: 10.1, value: 1 },
      { time: 10.6, value: 2 },
      { time: 11.2, value: 3 },
    ]);
    expect(d).toEqual([
      { time: 10, value: 2 },
      { time: 11, value: 3 },
    ]);
  });
  it("appendPoint ignores stale points and caps length", () => {
    let s = appendPoint([], { time: 1, value: 1 }, 3);
    s = appendPoint(s, { time: 0.5, value: 9 }, 3);
    expect(s).toHaveLength(1);
    s = appendPoint(s, { time: 2, value: 2 }, 3);
    s = appendPoint(s, { time: 3, value: 3 }, 3);
    s = appendPoint(s, { time: 4, value: 4 }, 3);
    expect(s.map((p) => p.time)).toEqual([2, 3, 4]);
  });
  it("snapshotsToData converts ISO timestamps", () => {
    const d = snapshotsToData([
      { total_value: 10000, recorded_at: "2026-11-27T14:00:00.000Z" },
      { total_value: 10010, recorded_at: "2026-11-27T14:00:30.000Z" },
    ]);
    expect(d).toHaveLength(2);
    expect(d[1].time - d[0].time).toBe(30);
  });
  it("sparklinePath needs ≥2 points", () => {
    expect(sparklinePath([{ time: 1, value: 1 }], 72, 22)).toBe("");
    expect(sparklinePath([{ time: 1, value: 1 }, { time: 2, value: 2 }], 72, 22).split(" ")).toHaveLength(2);
  });
});
