import { test, expect } from '@playwright/test';
import { closePosition, ensureCash, ensureTrackedWithPrice, getPortfolio, getPosition, trade } from '../support/api';

const TICKER = 'JPM';

test.describe('Portfolio API', () => {
  test.beforeEach(async ({ request }) => {
    await ensureTrackedWithPrice(request, TICKER);
    await closePosition(request, TICKER);
  });

  test('GET /api/portfolio has the contract shape', async ({ request }) => {
    const p = await getPortfolio(request);
    expect(typeof p.cash_balance).toBe('number');
    expect(typeof p.total_value).toBe('number');
    expect(typeof p.unrealized_pnl).toBe('number');
    expect(Array.isArray(p.positions)).toBeTruthy();
    const positionsValue = p.positions.reduce((s, x) => s + x.market_value, 0);
    expect(p.total_value).toBeCloseTo(p.cash_balance + positionsValue, 0);
    for (const pos of p.positions) {
      for (const k of ['quantity', 'avg_cost', 'current_price', 'market_value', 'unrealized_pnl', 'unrealized_pnl_percent']) {
        expect(typeof (pos as any)[k], `${pos.ticker}.${k}`).toBe('number');
      }
      expect(typeof pos.ticker).toBe('string');
    }
  });

  test('buy then sell: cash, position and trade shapes', async ({ request }) => {
    await ensureCash(request, 2000);
    const before = await getPortfolio(request);

    const buyRes = await trade(request, TICKER, 'buy', 2);
    expect(buyRes.status(), await buyRes.text()).toBe(200);
    const buy = await buyRes.json();
    expect(buy.trade).toMatchObject({ ticker: TICKER, side: 'buy', quantity: 2 });
    expect(typeof buy.trade.price).toBe('number');
    expect(buy.trade.executed_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/);
    expect(buy.portfolio.cash_balance).toBeCloseTo(before.cash_balance - 2 * buy.trade.price, 2);
    const pos = buy.portfolio.positions.find((x: any) => x.ticker === TICKER);
    expect(pos).toBeTruthy();
    expect(pos.quantity).toBeCloseTo(2, 6);
    expect(pos.avg_cost).toBeCloseTo(buy.trade.price, 4);

    // Partial sell keeps the position
    const sellRes = await trade(request, TICKER, 'sell', 0.5);
    expect(sellRes.status(), await sellRes.text()).toBe(200);
    const sell = await sellRes.json();
    expect(sell.trade).toMatchObject({ ticker: TICKER, side: 'sell', quantity: 0.5 });
    expect(sell.portfolio.cash_balance).toBeCloseTo(buy.portfolio.cash_balance + 0.5 * sell.trade.price, 2);
    const pos2 = sell.portfolio.positions.find((x: any) => x.ticker === TICKER);
    expect(pos2.quantity).toBeCloseTo(1.5, 6);
    expect(pos2.avg_cost).toBeCloseTo(buy.trade.price, 4); // avg cost unchanged by sells

    // Selling the rest deletes the position row
    const allRes = await trade(request, TICKER, 'sell', 1.5);
    expect(allRes.status(), await allRes.text()).toBe(200);
    const all = await allRes.json();
    expect(all.portfolio.positions.find((x: any) => x.ticker === TICKER)).toBeUndefined();
  });

  test('average cost is weighted across buys', async ({ request }) => {
    await ensureCash(request, 2000);
    const a = await (await trade(request, TICKER, 'buy', 1)).json();
    const b = await (await trade(request, TICKER, 'buy', 3)).json();
    const expected = (a.trade.price * 1 + b.trade.price * 3) / 4;
    const pos = await getPosition(request, TICKER);
    expect(pos!.quantity).toBeCloseTo(4, 6);
    expect(pos!.avg_cost).toBeCloseTo(expected, 4);
  });

  test('quantity is rounded to 4 decimal places', async ({ request }) => {
    await ensureCash(request, 500);
    const res = await trade(request, TICKER, 'buy', 0.123456);
    expect(res.status(), await res.text()).toBe(200);
    const body = await res.json();
    expect(body.trade.quantity).toBeCloseTo(0.1235, 6);
  });

  test('ticker is normalized to uppercase', async ({ request }) => {
    await ensureCash(request, 500);
    const res = await trade(request, TICKER.toLowerCase(), 'buy', 0.01);
    expect(res.status(), await res.text()).toBe(200);
    expect((await res.json()).trade.ticker).toBe(TICKER);
  });

  test('rejects zero and negative quantity with 400', async ({ request }) => {
    for (const q of [0, -1]) {
      const res = await trade(request, TICKER, 'buy', q);
      expect(res.status(), `quantity=${q}: ${await res.text()}`).toBe(400);
      expect(typeof (await res.json()).detail).toBe('string');
    }
  });

  test('rejects insufficient cash with 400 and leaves cash unchanged', async ({ request }) => {
    const before = await getPortfolio(request);
    const res = await trade(request, TICKER, 'buy', 1_000_000);
    expect(res.status()).toBe(400);
    expect((await res.json()).detail).toMatch(/cash/i);
    const after = await getPortfolio(request);
    expect(after.cash_balance).toBeCloseTo(before.cash_balance, 6);
  });

  test('rejects selling more shares than held with 400', async ({ request }) => {
    const res = await trade(request, TICKER, 'sell', 1);
    expect(res.status()).toBe(400);
    expect((await res.json()).detail).toMatch(/shares|position|quantity/i);
  });

  test('rejects trading an untracked ticker with 400 and does not auto-watch it', async ({ request }) => {
    // KO is a well-known ticker unlikely to be watched; make sure it isn't
    const t = 'KO';
    const held = await getPosition(request, t);
    test.skip(!!held, 'KO is held, so it is tracked');
    await request.delete(`/api/watchlist/${t}`);
    const res = await trade(request, t, 'buy', 1);
    expect(res.status()).toBe(400);
    const wl = (await (await request.get('/api/watchlist')).json()).tickers.map((x: any) => x.ticker);
    expect(wl).not.toContain(t);
  });

  test('rejects an unknown ticker with 400', async ({ request }) => {
    const res = await trade(request, 'ZZZZQ', 'buy', 1);
    expect(res.status()).toBe(400);
  });

  test('malformed trade body returns 422', async ({ request }) => {
    const res1 = await request.post('/api/portfolio/trade', { data: { ticker: TICKER, side: 'hold', quantity: 1 } });
    expect(res1.status()).toBe(422);
    const res2 = await request.post('/api/portfolio/trade', { data: { ticker: TICKER } });
    expect(res2.status()).toBe(422);
  });

  test('GET /api/portfolio/history returns snapshots oldest first, at most 500', async ({ request }) => {
    const res = await request.get('/api/portfolio/history');
    expect(res.status()).toBe(200);
    const { snapshots } = await res.json();
    expect(Array.isArray(snapshots)).toBeTruthy();
    expect(snapshots.length).toBeLessThanOrEqual(500);
    // A snapshot is recorded every 30s (including at startup or shortly after)
    expect(snapshots.length).toBeGreaterThan(0);
    for (const s of snapshots) {
      expect(typeof s.total_value).toBe('number');
      expect(s.recorded_at).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    }
    const times = snapshots.map((s: any) => Date.parse(s.recorded_at));
    expect([...times].sort((a, b) => a - b)).toEqual(times);
  });
});
