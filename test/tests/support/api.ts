import { APIRequestContext, expect } from '@playwright/test';

export type Position = {
  ticker: string;
  quantity: number;
  avg_cost: number;
  current_price: number;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_percent: number;
};

export type Portfolio = {
  cash_balance: number;
  total_value: number;
  unrealized_pnl: number;
  positions: Position[];
};

export type WatchlistItem = { ticker: string; price: number | null; session_change_percent: number | null };

export async function getPortfolio(request: APIRequestContext): Promise<Portfolio> {
  const res = await request.get('/api/portfolio');
  expect(res.status()).toBe(200);
  return res.json();
}

export async function getPosition(request: APIRequestContext, ticker: string): Promise<Position | undefined> {
  const p = await getPortfolio(request);
  return p.positions.find((x) => x.ticker === ticker);
}

export async function getWatchlist(request: APIRequestContext): Promise<WatchlistItem[]> {
  const res = await request.get('/api/watchlist');
  expect(res.status()).toBe(200);
  return (await res.json()).tickers;
}

export async function addToWatchlist(request: APIRequestContext, ticker: string) {
  const res = await request.post('/api/watchlist', { data: { ticker } });
  expect(res.status(), await res.text()).toBe(200);
}

export async function removeFromWatchlist(request: APIRequestContext, ticker: string) {
  const res = await request.delete(`/api/watchlist/${ticker}`);
  expect(res.status()).toBe(204);
}

export async function trade(request: APIRequestContext, ticker: string, side: 'buy' | 'sell', quantity: number) {
  return request.post('/api/portfolio/trade', { data: { ticker, side, quantity } });
}

/** Ensure the ticker is watched and has a live price; returns that price. */
export async function ensureTrackedWithPrice(request: APIRequestContext, ticker: string): Promise<number> {
  await addToWatchlist(request, ticker);
  let price: number | null = null;
  await expect
    .poll(
      async () => {
        const item = (await getWatchlist(request)).find((t) => t.ticker === ticker);
        price = item?.price ?? null;
        return price;
      },
      { timeout: 20_000, message: `${ticker} never got a live price` },
    )
    .not.toBeNull();
  return price as unknown as number;
}

/** Sell any existing position in ticker so tests start from zero shares. */
export async function closePosition(request: APIRequestContext, ticker: string) {
  const pos = await getPosition(request, ticker);
  if (pos && pos.quantity > 0) {
    const res = await trade(request, ticker, 'sell', pos.quantity);
    expect(res.status(), await res.text()).toBe(200);
  }
}

/** Ensure there is at least `amount` cash, by selling positions if necessary (largest first). */
export async function ensureCash(request: APIRequestContext, amount: number) {
  let p = await getPortfolio(request);
  const sorted = [...p.positions].sort((a, b) => b.market_value - a.market_value);
  for (const pos of sorted) {
    if (p.cash_balance >= amount) break;
    const res = await trade(request, pos.ticker, 'sell', pos.quantity);
    expect(res.status(), await res.text()).toBe(200);
    p = await getPortfolio(request);
  }
  expect(p.cash_balance, `need at least $${amount} cash for this test`).toBeGreaterThanOrEqual(amount);
}

/** Parse a currency/number string like "$10,000.00" or "-1.23%" into a number. */
export function parseNumber(text: string | null): number {
  if (!text) return NaN;
  const cleaned = text.replace(/[^0-9.\-−]/g, '').replace('−', '-');
  return parseFloat(cleaned);
}
