import type { Portfolio, Position, PriceMap } from "./types";

const round = (v: number, dp: number) => {
  const f = 10 ** dp;
  return Math.round(v * f) / f;
};

/**
 * Daily change % vs session open: (price - session_open) / session_open * 100.
 * Returns null when either value is unknown.
 */
export function dailyChangePercent(
  price: number | null | undefined,
  sessionOpen: number | null | undefined,
): number | null {
  if (price == null || sessionOpen == null || !Number.isFinite(price) || !sessionOpen) return null;
  return ((price - sessionOpen) / sessionOpen) * 100;
}

/** Revalue one position at the given price (falls back to avg_cost if unknown). */
export function valuePosition(
  p: Pick<Position, "ticker" | "quantity" | "avg_cost">,
  price: number | null | undefined,
): Omit<Position, "weight"> & { priced: boolean } {
  const priced = price != null && Number.isFinite(price);
  const current = priced ? (price as number) : p.avg_cost;
  const market_value = p.quantity * current;
  const cost = p.quantity * p.avg_cost;
  const unrealized_pnl = market_value - cost;
  const unrealized_pnl_percent = cost > 0 ? (unrealized_pnl / cost) * 100 : 0;
  return {
    ticker: p.ticker,
    quantity: p.quantity,
    avg_cost: p.avg_cost,
    current_price: priced ? (price as number) : null,
    market_value,
    unrealized_pnl,
    unrealized_pnl_percent,
    priced,
  };
}

/**
 * Recompute the portfolio from the last fetched snapshot plus live SSE prices:
 * total = cash + Σ quantity × live price. Positions without a live price keep
 * the server's current_price, or fall back to avg_cost.
 */
export function computeLivePortfolio(base: Portfolio, prices: PriceMap): Portfolio {
  const valued = base.positions.map((p) => {
    const live = prices[p.ticker]?.price;
    return valuePosition(p, live ?? p.current_price);
  });
  const positions_value = valued.reduce((s, p) => s + p.market_value, 0);
  const total_value = base.cash_balance + positions_value;
  const unrealized_pnl = valued.reduce((s, p) => s + p.unrealized_pnl, 0);
  const positions: Position[] = valued.map(({ priced, ...p }) => ({
    ...p,
    current_price: priced ? p.current_price : null,
    weight: total_value > 0 ? p.market_value / total_value : 0,
  }));
  return {
    cash_balance: base.cash_balance,
    positions_value: round(positions_value, 2),
    total_value: round(total_value, 2),
    unrealized_pnl: round(unrealized_pnl, 2),
    positions,
  };
}
