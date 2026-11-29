import { expect, test } from '@playwright/test';
import { apiTrade, getPortfolio, heldQty, openApp, readMoney, tid } from './helpers';

async function tradeViaUI(page: import('@playwright/test').Page, ticker: string, qty: number, side: 'buy' | 'sell') {
  await page.locator(tid('trade-ticker')).fill(ticker);
  await page.locator(tid('trade-quantity')).fill(String(qty));
  await page.locator(tid(side === 'buy' ? 'trade-buy' : 'trade-sell')).click();
}

test.describe('Trading', () => {
  test('buy shares: cash decreases and the position appears', async ({ page, request }) => {
    const ticker = 'AAPL';
    const before = await getPortfolio(request);
    const qtyBefore = before.positions.find((p) => p.ticker === ticker)?.quantity ?? 0;

    await openApp(page);
    const cash = page.locator(tid('header-cash'));
    await expect.poll(() => readMoney(cash)).toBeCloseTo(before.cash_balance, 1);

    await tradeViaUI(page, ticker, 2, 'buy');

    await expect.poll(() => readMoney(cash)).toBeLessThan(before.cash_balance - 1);
    await expect(page.locator(tid(`position-row-${ticker}`))).toBeVisible();
    await expect(page.locator(tid(`position-row-${ticker}`))).toContainText(ticker);
    await expect(page.locator(tid('trade-error'))).toHaveCount(0);

    const after = await getPortfolio(request);
    expect(after.positions.find((p) => p.ticker === ticker)?.quantity).toBeCloseTo(qtyBefore + 2, 4);
    expect(after.cash_balance).toBeLessThan(before.cash_balance);
    // UI cash agrees with the backend
    await expect.poll(() => readMoney(cash)).toBeCloseTo(after.cash_balance, 1);
  });

  test('sell shares: cash increases and the position quantity drops', async ({ page, request }) => {
    const ticker = 'GOOGL';
    await apiTrade(request, ticker, 'buy', 3);
    const before = await getPortfolio(request);
    const qtyBefore = before.positions.find((p) => p.ticker === ticker)!.quantity;

    await openApp(page);
    const cash = page.locator(tid('header-cash'));
    await expect.poll(() => readMoney(cash)).toBeCloseTo(before.cash_balance, 1);
    await expect(page.locator(tid(`position-row-${ticker}`))).toBeVisible();

    await tradeViaUI(page, ticker, 1, 'sell');

    await expect.poll(() => readMoney(cash)).toBeGreaterThan(before.cash_balance + 1);
    await expect(page.locator(tid(`position-row-${ticker}`))).toBeVisible();
    expect(await heldQty(request, ticker)).toBeCloseTo(qtyBefore - 1, 4);
  });

  test('selling the entire position removes it from the table', async ({ page, request }) => {
    const ticker = 'MSFT';
    await apiTrade(request, ticker, 'buy', 1);
    const qty = await heldQty(request, ticker);
    const cashBefore = (await getPortfolio(request)).cash_balance;

    await openApp(page);
    await expect(page.locator(tid(`position-row-${ticker}`))).toBeVisible();

    await tradeViaUI(page, ticker, qty, 'sell');

    await expect(page.locator(tid(`position-row-${ticker}`))).toHaveCount(0);
    await expect.poll(() => readMoney(page.locator(tid('header-cash')))).toBeGreaterThan(cashBefore);
    expect(await heldQty(request, ticker)).toBe(0);
    // still on the watchlist, so still shown there
    await expect(page.locator(tid(`watchlist-row-${ticker}`))).toBeVisible();
  });

  test('a rejected trade shows the error detail inline', async ({ page, request }) => {
    const ticker = 'JPM';
    const held = await heldQty(request, ticker);
    const cashBefore = (await getPortfolio(request)).cash_balance;

    await openApp(page);
    await tradeViaUI(page, ticker, held + 100000, 'sell');

    const err = page.locator(tid('trade-error'));
    await expect(err).toBeVisible();
    await expect(err).toContainText(/insufficient shares/i);
    expect((await getPortfolio(request)).cash_balance).toBeCloseTo(cashBefore, 2);
  });
});
