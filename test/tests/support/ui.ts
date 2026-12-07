import { Page, Locator, expect } from '@playwright/test';
import { parseNumber } from './api';

/** All data-testid selectors used by the UI specs live here. */
export const sel = {
  headerTotal: (p: Page) => p.getByTestId('header-total-value'),
  headerCash: (p: Page) => p.getByTestId('header-cash'),
  connection: (p: Page) => p.getByTestId('connection-status'),

  watchlist: (p: Page) => p.getByTestId('watchlist'),
  watchRow: (p: Page, t: string) => p.getByTestId(`watchlist-row-${t}`),
  watchRows: (p: Page) => p.locator('[data-testid^="watchlist-row-"]'),
  watchPrice: (p: Page, t: string) => p.getByTestId(`watchlist-price-${t}`),
  watchChange: (p: Page, t: string) => p.getByTestId(`watchlist-change-${t}`),
  watchSparkline: (p: Page, t: string) => p.getByTestId(`watchlist-row-${t}`).getByTestId('sparkline'),
  watchRemove: (p: Page, t: string) => p.getByTestId(`watchlist-remove-${t}`),
  flashingPrices: (p: Page) => p.locator('[data-testid^="watchlist-price-"][class*="flash-"]'),
  watchAddInput: (p: Page) => p.getByTestId('watchlist-add-input'),
  watchAddButton: (p: Page) => p.getByTestId('watchlist-add-button'),
  watchError: (p: Page) => p.getByTestId('watchlist-error'),

  mainChart: (p: Page) => p.getByTestId('main-chart'),
  mainChartTicker: (p: Page) => p.getByTestId('main-chart-ticker'),

  tradeTicker: (p: Page) => p.getByTestId('trade-ticker'),
  tradeQty: (p: Page) => p.getByTestId('trade-quantity'),
  tradeBuy: (p: Page) => p.getByTestId('trade-buy'),
  tradeSell: (p: Page) => p.getByTestId('trade-sell'),
  tradeError: (p: Page) => p.getByTestId('trade-error'),

  positionsTable: (p: Page) => p.getByTestId('positions-table'),
  positionRow: (p: Page, t: string) => p.getByTestId(`position-row-${t}`),
  positionQty: (p: Page, t: string) => p.getByTestId(`position-qty-${t}`),

  heatmap: (p: Page) => p.getByTestId('heatmap'),
  heatTile: (p: Page, t: string) => p.getByTestId(`heatmap-tile-${t}`),
  pnlChart: (p: Page) => p.getByTestId('pnl-chart'),

  chatPanel: (p: Page) => p.getByTestId('chat-panel'),
  chatInput: (p: Page) => p.getByTestId('chat-input'),
  chatSend: (p: Page) => p.getByTestId('chat-send'),
  chatLoading: (p: Page) => p.getByTestId('chat-loading'),
  chatMessages: (p: Page) => p.getByTestId('chat-message'),
  chatActions: (p: Page) => p.getByTestId('chat-action'),
};

export async function readNumber(loc: Locator): Promise<number> {
  return parseNumber(await loc.textContent());
}

/** Wait until the header cash shows the given value (to the cent). */
export async function expectCash(page: Page, value: number) {
  await expect.poll(async () => readNumber(sel.headerCash(page))).toBeCloseTo(value, 2);
}

export async function placeTrade(page: Page, ticker: string, qty: number, side: 'buy' | 'sell') {
  await sel.tradeTicker(page).fill(ticker);
  await sel.tradeQty(page).fill(String(qty));
  const resp = page.waitForResponse((r) => r.url().includes('/api/portfolio/trade') && r.request().method() === 'POST');
  await (side === 'buy' ? sel.tradeBuy(page) : sel.tradeSell(page)).click();
  return resp;
}

/** Parse "rgb(r, g, b)" / "#rrggbb" into [r,g,b]. */
export function parseColor(c: string): [number, number, number] | null {
  c = c.trim();
  let m = c.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i);
  if (m) return [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16)];
  m = c.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/);
  if (m) return [+m[1], +m[2], +m[3]];
  return null;
}
