import { expect, test } from '@playwright/test';
import { DEFAULT_TICKERS, getPortfolio, openApp, readMoney, tid } from './helpers';

test.describe('Fresh start', () => {
  test('shows default watchlist, $10k cash, live prices and a green connection dot', async ({ page, request }) => {
    await openApp(page);

    // 10 default tickers
    await expect(page.locator(tid('watchlist'))).toBeVisible();
    for (const t of DEFAULT_TICKERS) {
      await expect(page.locator(tid(`watchlist-row-${t}`))).toBeVisible();
    }

    // Cash: $10,000 on a fresh DB; otherwise must match the API (state from earlier runs).
    const portfolio = await getPortfolio(request);
    const cash = page.locator(tid('header-cash'));
    await expect(cash).toBeVisible();
    if (portfolio.positions.length === 0 && portfolio.cash_balance === 10000) {
      await expect(cash).toContainText(/10,000(\.00)?/);
      await expect(page.locator(tid('header-total-value'))).toContainText(/10,000(\.00)?/);
    } else {
      test.info().annotations.push({ type: 'note', description: 'DB not fresh; checked cash against API' });
      await expect.poll(() => readMoney(cash)).toBeCloseTo(portfolio.cash_balance, 1);
    }
    await expect(page.locator(tid('header-total-value'))).toBeVisible();

    // Prices stream: every default ticker gets a price, and prices change over time.
    for (const t of DEFAULT_TICKERS) {
      await expect(page.locator(tid(`watchlist-price-${t}`))).toHaveText(/\d+\.\d{2}/, { timeout: 15_000 });
    }
    const snapshot = async () =>
      Promise.all(DEFAULT_TICKERS.map((t) => page.locator(tid(`watchlist-price-${t}`)).innerText()));
    const first = await snapshot();
    await expect
      .poll(async () => (await snapshot()).filter((p, i) => p !== first[i]).length, { timeout: 15_000 })
      .toBeGreaterThan(0);

    await expect(page.locator(tid('connection-status'))).toHaveAttribute('data-status', 'connected');

    // Core panels are present
    for (const id of ['main-chart', 'positions-table', 'pnl-chart', 'chat-panel', 'trade-ticker', 'trade-quantity']) {
      await expect(page.locator(tid(id)), id).toBeVisible();
    }

    // Clicking a watchlist ticker selects it in the main chart
    await page.locator(tid('watchlist-row-TSLA')).click();
    await expect(page.locator(tid('main-chart'))).toHaveAttribute('data-ticker', 'TSLA');
    await page.locator(tid('watchlist-row-NVDA')).click();
    await expect(page.locator(tid('main-chart'))).toHaveAttribute('data-ticker', 'NVDA');
  });
});
