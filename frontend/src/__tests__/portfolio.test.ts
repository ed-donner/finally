import { computeLivePortfolio, dailyChangePercent, valuePosition } from "@/lib/portfolio";
import type { Portfolio, PriceUpdate } from "@/lib/types";

const pu = (ticker: string, price: number, session_open = price): PriceUpdate => ({
  ticker,
  price,
  previous_price: price,
  session_open,
  timestamp: 1,
  change: 0,
  change_percent: 0,
  direction: "flat",
});

const base: Portfolio = {
  cash_balance: 8000,
  positions_value: 2000,
  total_value: 10000,
  unrealized_pnl: 0,
  positions: [
    { ticker: "AAPL", quantity: 10, avg_cost: 100, current_price: 100, market_value: 1000, unrealized_pnl: 0, unrealized_pnl_percent: 0, weight: 0.1 },
    { ticker: "TSLA", quantity: 5, avg_cost: 200, current_price: 200, market_value: 1000, unrealized_pnl: 0, unrealized_pnl_percent: 0, weight: 0.1 },
  ],
};

describe("dailyChangePercent", () => {
  it("computes change vs session open", () => {
    expect(dailyChangePercent(110, 100)).toBeCloseTo(10);
    expect(dailyChangePercent(95, 100)).toBeCloseTo(-5);
  });
  it("returns null for unknown values", () => {
    expect(dailyChangePercent(null, 100)).toBeNull();
    expect(dailyChangePercent(100, null)).toBeNull();
    expect(dailyChangePercent(100, 0)).toBeNull();
  });
});

describe("valuePosition", () => {
  it("falls back to avg_cost when price is unknown", () => {
    const v = valuePosition({ ticker: "X", quantity: 2, avg_cost: 50 }, null);
    expect(v.market_value).toBe(100);
    expect(v.unrealized_pnl).toBe(0);
    expect(v.current_price).toBeNull();
  });
  it("computes loss", () => {
    const v = valuePosition({ ticker: "X", quantity: 4, avg_cost: 50 }, 40);
    expect(v.unrealized_pnl).toBe(-40);
    expect(v.unrealized_pnl_percent).toBeCloseTo(-20);
  });
});

describe("computeLivePortfolio", () => {
  it("revalues total = cash + Σ qty × live price", () => {
    const live = computeLivePortfolio(base, { AAPL: pu("AAPL", 110), TSLA: pu("TSLA", 190) });
    expect(live.positions_value).toBeCloseTo(1100 + 950);
    expect(live.total_value).toBeCloseTo(8000 + 2050);
    expect(live.unrealized_pnl).toBeCloseTo(100 - 50);
    const aapl = live.positions.find((p) => p.ticker === "AAPL")!;
    expect(aapl.unrealized_pnl_percent).toBeCloseTo(10);
    expect(aapl.weight).toBeCloseTo(1100 / 10050);
  });
  it("keeps server price when no live tick exists", () => {
    const live = computeLivePortfolio(base, { AAPL: pu("AAPL", 120) });
    expect(live.positions.find((p) => p.ticker === "TSLA")!.current_price).toBe(200);
    expect(live.total_value).toBeCloseTo(8000 + 1200 + 1000);
  });
  it("weights sum with cash to 1", () => {
    const live = computeLivePortfolio(base, {});
    const w = live.positions.reduce((s, p) => s + p.weight, 0);
    expect(w + live.cash_balance / live.total_value).toBeCloseTo(1);
  });
  it("handles empty portfolio", () => {
    const live = computeLivePortfolio({ ...base, positions: [] }, {});
    expect(live.total_value).toBe(8000);
    expect(live.positions).toEqual([]);
  });
});
