import { APIRequestContext, Locator, Page, expect } from '@playwright/test';

export const DEFAULT_TICKERS = ['AAPL', 'GOOGL', 'MSFT', 'AMZN', 'TSLA', 'NVDA', 'META', 'JPM', 'V', 'NFLX'];

export const tid = (id: string) => `[data-testid="${id}"]`;

/** Parse "$10,000.00", "-$1,234.5", "10000" etc. into a number (NaN if none). */
export function parseMoney(text: string | null | undefined): number {
  if (!text) return NaN;
  const m = text.replace(/,/g, '').match(/-?\$?\s*-?\d+(?:\.\d+)?/);
  if (!m) return NaN;
  const neg = /-/.test(m[0]);
  const num = parseFloat(m[0].replace(/[^0-9.]/g, ''));
  return neg ? -num : num;
}

export async function readMoney(loc: Locator): Promise<number> {
  return parseMoney(await loc.innerText());
}

export interface Position {
  ticker: string;
  quantity: number;
  avg_cost: number;
  current_price: number | null;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_percent: number;
  weight: number;
}

export interface Portfolio {
  cash_balance: number;
  positions_value: number;
  total_value: number;
  unrealized_pnl: number;
  positions: Position[];
}

export async function getPortfolio(request: APIRequestContext): Promise<Portfolio> {
  const res = await request.get('/api/portfolio');
  expect(res.status()).toBe(200);
  return res.json();
}

export async function getWatchlist(request: APIRequestContext): Promise<any[]> {
  const res = await request.get('/api/watchlist');
  expect(res.status()).toBe(200);
  return (await res.json()).tickers;
}

export async function heldQty(request: APIRequestContext, ticker: string): Promise<number> {
  const p = await getPortfolio(request);
  return p.positions.find((x) => x.ticker === ticker)?.quantity ?? 0;
}

export async function apiTrade(request: APIRequestContext, ticker: string, side: 'buy' | 'sell', quantity: number) {
  const res = await request.post('/api/portfolio/trade', { data: { ticker, side, quantity } });
  expect(res.status(), `trade ${side} ${quantity} ${ticker}: ${await res.text()}`).toBe(200);
  return res.json();
}

/** Ensure a ticker is on the watchlist and has a price in the cache. */
export async function ensureWatched(request: APIRequestContext, ticker: string) {
  const res = await request.post('/api/watchlist', { data: { ticker } });
  expect(res.status(), await res.text()).toBe(200);
  await expect
    .poll(async () => (await getWatchlist(request)).find((t) => t.ticker === ticker)?.price ?? null, {
      timeout: 15_000,
    })
    .not.toBeNull();
}

export async function removeIfWatched(request: APIRequestContext, ticker: string) {
  const list = await getWatchlist(request);
  if (list.some((t) => t.ticker === ticker)) {
    const res = await request.delete(`/api/watchlist/${ticker}`);
    expect(res.status()).toBe(204);
  }
}

/** Load the app and wait for the SSE connection to be up. */
export async function openApp(page: Page) {
  await page.goto('/');
  await expect(page.locator(tid('connection-status'))).toHaveAttribute('data-status', 'connected', {
    timeout: 20_000,
  });
}

/**
 * Chat actions belonging to an assistant message. The contract doesn't pin down whether
 * `chat-action` elements are nested inside `chat-message`, so fall back to the last N
 * actions on the page when none are nested.
 */
export async function actionsFor(page: Page, message: Locator, expectedCount: number): Promise<Locator[]> {
  const nested = message.locator(tid('chat-action'));
  if ((await nested.count()) > 0) {
    await expect(nested).toHaveCount(expectedCount);
    return nested.all();
  }
  const all = page.locator(tid('chat-action'));
  await expect.poll(() => all.count()).toBeGreaterThanOrEqual(expectedCount);
  const n = await all.count();
  const out: Locator[] = [];
  for (let i = n - expectedCount; i < n; i++) out.push(all.nth(i));
  return out;
}

/** Send a chat message via the UI and return the assistant message that answers it. */
export async function sendChat(page: Page, text: string, expectedReply: string): Promise<Locator> {
  const assistant = page.locator(`${tid('chat-message')}[data-role="assistant"]`);
  const before = await assistant.count();
  await page.locator(tid('chat-input')).fill(text);
  await page.locator(tid('chat-send')).click();
  await expect.poll(() => assistant.count(), { timeout: 20_000 }).toBeGreaterThan(before);
  const reply = assistant.last();
  await expect(reply).toContainText(expectedReply);
  return reply;
}
