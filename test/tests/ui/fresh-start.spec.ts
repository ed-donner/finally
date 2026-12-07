import { test, expect } from '@playwright/test';
import { sel, readNumber } from '../support/ui';
import { getPortfolio } from '../support/api';

const DEFAULTS = ['AAPL', 'GOOGL', 'MSFT', 'AMZN', 'TSLA', 'NVDA', 'META', 'JPM', 'V', 'NFLX'];

test('fresh start: default watchlist, cash shown, prices streaming', async ({ page, request }) => {
  await page.goto('/');

  // Default tickers in the watchlist (other tests re-add any they remove)
  for (const t of DEFAULTS) await expect(sel.watchRow(page, t)).toBeVisible();

  // Header cash matches the backend (exactly $10,000.00 on a fresh database)
  const portfolio = await getPortfolio(request);
  await expect.poll(async () => readNumber(sel.headerCash(page))).toBeCloseTo(portfolio.cash_balance, 2);
  if (portfolio.positions.length === 0 && portfolio.cash_balance === 10000) {
    await expect(sel.headerCash(page)).toContainText('10,000');
  }
  await expect(sel.headerTotal(page)).toContainText('$');

  // Connected via SSE
  await expect(sel.connection(page)).toHaveAttribute('data-status', 'connected');

  // Prices arrive and change over time
  const priceEl = sel.watchPrice(page, 'AAPL');
  await expect(priceEl).toHaveText(/\d/);
  const changed = async () => {
    const vals = await Promise.all(DEFAULTS.map((t) => sel.watchPrice(page, t).textContent()));
    return vals.join('|');
  };
  const first = await changed();
  await expect.poll(changed, { timeout: 10_000 }).not.toBe(first);

  // Sparklines fill in
  await expect(sel.watchSparkline(page, 'AAPL')).toBeVisible();
  // Daily change % shown
  await expect(sel.watchChange(page, 'AAPL')).toHaveText(/%/);
});

test('price changes trigger a flash class', async ({ page }) => {
  await page.goto('/');
  const rows = sel.watchRows(page);
  await expect(rows.first()).toBeVisible();
  // Some watchlist price element should get a flash class within a few ticks
  await expect
    .poll(async () => sel.flashingPrices(page).count(), { timeout: 10_000, intervals: [100] })
    .toBeGreaterThan(0);
});

test('clicking a ticker selects it in the main chart', async ({ page }) => {
  await page.goto('/');
  await sel.watchRow(page, 'MSFT').click();
  await expect(sel.mainChartTicker(page)).toHaveText('MSFT');
  await expect(sel.mainChart(page).locator('canvas').first()).toBeVisible();
  await sel.watchRow(page, 'TSLA').click();
  await expect(sel.mainChartTicker(page)).toHaveText('TSLA');
});
