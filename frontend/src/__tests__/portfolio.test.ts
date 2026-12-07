import { heatmapColor, livePositions, portfolioTotals } from "@/lib/portfolio";
import type { Portfolio, PriceUpdate } from "@/lib/types";

const portfolio: Portfolio = {
  cash_balance: 8095,
  total_value: 10000,
  unrealized_pnl: 0,
  positions: [
    { ticker: "AAPL", quantity: 10, avg_cost: 190.5, current_price: 190.5, market_value: 1905, unrealized_pnl: 0, unrealized_pnl_percent: 0 },
    { ticker: "TSLA", quantity: 2, avg_cost: 250, current_price: 250, market_value: 500, unrealized_pnl: 0, unrealized_pnl_percent: 0 },
  ],
};

const tick = (ticker: string, price: number): PriceUpdate => ({
  ticker, price, previous_price: price, timestamp: 1, change: 0, change_percent: 0, direction: "flat",
});

describe("livePositions / portfolioTotals", () => {
  it("re-prices positions with streamed prices", () => {
    const [aapl, tsla] = livePositions(portfolio.positions, { AAPL: tick("AAPL", 193.05) });
    expect(aapl.current_price).toBe(193.05);
    expect(aapl.market_value).toBeCloseTo(1930.5);
    expect(aapl.unrealized_pnl).toBeCloseTo(25.5);
    expect(aapl.unrealized_pnl_percent).toBeCloseTo(1.3386, 3);
    // No streamed price: keep the server's current price
    expect(tsla.current_price).toBe(250);
    expect(tsla.unrealized_pnl).toBe(0);
  });

  it("totals cash plus live market value", () => {
    const positions = livePositions(portfolio.positions, { AAPL: tick("AAPL", 193.05), TSLA: tick("TSLA", 240) });
    const totals = portfolioTotals(portfolio, positions);
    expect(totals.cash).toBe(8095);
    expect(totals.positionsValue).toBeCloseTo(1930.5 + 480);
    expect(totals.totalValue).toBeCloseTo(8095 + 1930.5 + 480);
    expect(totals.unrealizedPnl).toBeCloseTo(25.5 - 20);
  });

  it("is all cash when there are no positions", () => {
    const totals = portfolioTotals({ ...portfolio, cash_balance: 10000, positions: [] }, []);
    expect(totals.totalValue).toBe(10000);
    expect(totals.unrealizedPnl).toBe(0);
  });
});

describe("heatmapColor", () => {
  it("is gray at 0%", () => {
    expect(heatmapColor(0)).toBe("rgb(72, 80, 94)");
  });
  it("is full green at +5% and clamps above", () => {
    expect(heatmapColor(5)).toBe("rgb(46, 189, 133)");
    expect(heatmapColor(42)).toBe("rgb(46, 189, 133)");
  });
  it("is full red at -5% and clamps below", () => {
    expect(heatmapColor(-5)).toBe("rgb(246, 70, 93)");
    expect(heatmapColor(-80)).toBe("rgb(246, 70, 93)");
  });
  it("interpolates halfway", () => {
    expect(heatmapColor(2.5)).toBe("rgb(59, 135, 114)");
    expect(heatmapColor(-2.5)).toBe("rgb(159, 75, 94)");
  });
  it("treats non-finite input as 0%", () => {
    expect(heatmapColor(Number.NaN)).toBe("rgb(72, 80, 94)");
  });
});
