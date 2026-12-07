import { test, expect } from '@playwright/test';
import { sel } from '../support/ui';

const T = 'PYPL';

test('add and remove a ticker from the watchlist', async ({ page, request }) => {
  await request.delete(`/api/watchlist/${T}`);
  await page.goto('/');
  await expect(sel.watchRow(page, 'AAPL')).toBeVisible();
  await expect(sel.watchRow(page, T)).toHaveCount(0);

  await sel.watchAddInput(page).fill(T.toLowerCase());
  await sel.watchAddButton(page).click();
  const row = sel.watchRow(page, T);
  await expect(row).toBeVisible();
  // Price arrives (initially "—")
  await expect(sel.watchPrice(page, T)).toHaveText(/\d/, { timeout: 15_000 });

  // Persisted on the backend
  const wl = (await (await request.get('/api/watchlist')).json()).tickers.map((x: any) => x.ticker);
  expect(wl).toContain(T);

  await row.hover(); // remove button is revealed on hover
  await sel.watchRemove(page, T).click();
  await expect(sel.watchRow(page, T)).toHaveCount(0);
  const wl2 = (await (await request.get('/api/watchlist')).json()).tickers.map((x: any) => x.ticker);
  expect(wl2).not.toContain(T);

  // Survives reload
  await page.reload();
  await expect(sel.watchRow(page, 'AAPL')).toBeVisible();
  await expect(sel.watchRow(page, T)).toHaveCount(0);
});

test('adding an unknown ticker shows an error', async ({ page }) => {
  await page.goto('/');
  await sel.watchAddInput(page).fill('APPL');
  await sel.watchAddButton(page).click();
  await expect(sel.watchError(page)).toContainText(/unknown ticker/i);
  await expect(sel.watchRow(page, 'APPL')).toHaveCount(0);
});
