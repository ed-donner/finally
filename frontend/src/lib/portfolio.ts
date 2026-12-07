import type { Portfolio, Position, PriceMap } from "./types";

/** Re-prices positions with the latest streamed prices so P&L and totals move live. */
export function livePositions(positions: Position[], prices: PriceMap): Position[] {
  return positions.map((p) => {
    const current = prices[p.ticker]?.price ?? p.current_price;
    const marketValue = p.quantity * current;
    const cost = p.quantity * p.avg_cost;
    const pnl = marketValue - cost;
    return {
      ...p,
      current_price: current,
      market_value: marketValue,
      unrealized_pnl: pnl,
      unrealized_pnl_percent: cost > 0 ? (pnl / cost) * 100 : 0,
    };
  });
}

export interface PortfolioTotals {
  cash: number;
  positionsValue: number;
  totalValue: number;
  unrealizedPnl: number;
}

export function portfolioTotals(portfolio: Portfolio, positions: Position[]): PortfolioTotals {
  const positionsValue = positions.reduce((sum, p) => sum + p.market_value, 0);
  const unrealizedPnl = positions.reduce((sum, p) => sum + p.unrealized_pnl, 0);
  return {
    cash: portfolio.cash_balance,
    positionsValue,
    totalValue: portfolio.cash_balance + positionsValue,
    unrealizedPnl,
  };
}

export const UP_RGB: [number, number, number] = [46, 189, 133]; // #2ebd85
export const DOWN_RGB: [number, number, number] = [246, 70, 93]; // #f6465d
export const NEUTRAL_RGB: [number, number, number] = [72, 80, 94]; // #48505e

/** Heatmap tile color: P&L % clamped to ±5, red (−5%) → gray (0%) → green (+5%). */
export function heatmapColor(pnlPercent: number): string {
  const pct = Number.isFinite(pnlPercent) ? Math.max(-5, Math.min(5, pnlPercent)) : 0;
  const t = Math.abs(pct) / 5;
  const target = pct >= 0 ? UP_RGB : DOWN_RGB;
  const [r, g, b] = NEUTRAL_RGB.map((n, i) => Math.round(n + (target[i] - n) * t));
  return `rgb(${r}, ${g}, ${b})`;
}
