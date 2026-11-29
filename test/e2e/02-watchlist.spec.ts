import { expect, test } from '@playwright/test';
import { getWatchlist, openApp, removeIfWatched, tid } from './helpers';

const TICKER = 'DIS';

test.describe('Watchlist', () => {
  test.beforeEach(async ({ request }) => {
    await removeIfWatched(request, TICKER);
  });

  test('add a ticker, see it priced, then remove it', async ({ page, request }) => {
    await openApp(page);
    await expect(page.locator(tid(`watchlist-row-${TICKER}`))).toHaveCount(0);

    // lowercase input should be normalized
    await page.locator(tid('watchlist-add-input')).fill(TICKER.toLowerCase());
    await page.locator(tid('watchlist-add-button')).click();

    const row = page.locator(tid(`watchlist-row-${TICKER}`));
    await expect(row).toBeVisible();
    await expect(page.locator(tid(`watchlist-price-${TICKER}`))).toHaveText(/\d+\.\d{2}/, { timeout: 15_000 });
    expect((await getWatchlist(request)).map((t) => t.ticker)).toContain(TICKER);

    // survives reload
    await page.reload();
    await expect(page.locator(tid(`watchlist-row-${TICKER}`))).toBeVisible();

    await page.locator(tid(`watchlist-remove-${TICKER}`)).click();
    await expect(page.locator(tid(`watchlist-row-${TICKER}`))).toHaveCount(0);
    expect((await getWatchlist(request)).map((t) => t.ticker)).not.toContain(TICKER);

    await page.reload();
    await expect(page.locator(tid('watchlist-row-AAPL'))).toBeVisible();
    await expect(page.locator(tid(`watchlist-row-${TICKER}`))).toHaveCount(0);
  });
});
