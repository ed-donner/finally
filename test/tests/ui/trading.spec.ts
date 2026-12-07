import { test, expect } from '@playwright/test';
import { sel, placeTrade, expectCash, readNumber } from '../support/ui';
import { closePosition, ensureCash, ensureTrackedWithPrice, getPortfolio, getPosition } from '../support/api';

const T = 'MSFT';

test.describe('Trading via the trade bar', () => {
  test.beforeEach(async ({ request }) => {
    await ensureTrackedWithPrice(request, T);
    await closePosition(request, T);
    await ensureCash(request, 3000);
  });

  test('buy shares: cash decreases, position appears', async ({ page, request }) => {
    await page.goto('/');
    const before = await getPortfolio(request);
    await expectCash(page, before.cash_balance);

    const resp = await placeTrade(page, T, 3, 'buy');
    expect(resp.status()).toBe(200);
    const { trade } = await resp.json();

    await expectCash(page, before.cash_balance - 3 * trade.price);
    const row = sel.positionRow(page, T);
    await expect(row).toBeVisible();
    expect(await readNumber(sel.positionQty(page, T))).toBeCloseTo(3, 4);
    await expect(sel.heatTile(page, T)).toBeVisible();
  });

  test('sell shares: cash increases, position updates then disappears', async ({ page, request }) => {
    await request.post('/api/portfolio/trade', { data: { ticker: T, side: 'buy', quantity: 4 } });
    await page.goto('/');
    const row = sel.positionRow(page, T);
    await expect(row).toBeVisible();
    const before = await getPortfolio(request);
    await expectCash(page, before.cash_balance);

    const r1 = await placeTrade(page, T, 1, 'sell');
    expect(r1.status()).toBe(200);
    const p1 = (await r1.json()).trade.price;
    await expectCash(page, before.cash_balance + p1);
    await expect.poll(async () => readNumber(sel.positionQty(page, T))).toBeCloseTo(3, 4);

    const r2 = await placeTrade(page, T, 3, 'sell');
    expect(r2.status()).toBe(200);
    const p2 = (await r2.json()).trade.price;
    await expectCash(page, before.cash_balance + p1 + 3 * p2);
    await expect(sel.positionRow(page, T)).toHaveCount(0);
    expect(await getPosition(request, T)).toBeUndefined();
  });

  test('a rejected trade shows an error and changes nothing', async ({ page, request }) => {
    await page.goto('/');
    const before = await getPortfolio(request);
    const resp = await placeTrade(page, T, 5, 'sell'); // no MSFT held
    expect(resp.status()).toBe(400);
    await expect(sel.tradeError(page)).toBeVisible();
    await expect(sel.tradeError(page)).toHaveText(/insufficient|shares|not enough/i);
    await expectCash(page, before.cash_balance);
  });
});
