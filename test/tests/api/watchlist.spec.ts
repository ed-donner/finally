import { test, expect } from '@playwright/test';
import { getPosition, getWatchlist } from '../support/api';

const EXTRA = 'PYPL';

test.describe('Watchlist API', () => {
  test('GET /api/watchlist has the contract shape', async ({ request }) => {
    const tickers = await getWatchlist(request);
    expect(tickers.length).toBeGreaterThan(0);
    for (const t of tickers) {
      expect(typeof t.ticker).toBe('string');
      expect(t.price === null || typeof t.price === 'number').toBeTruthy();
      expect(t.session_change_percent === null || typeof t.session_change_percent === 'number').toBeTruthy();
    }
  });

  test('add (normalized, idempotent), price arrives, then remove', async ({ request }) => {
    await request.delete(`/api/watchlist/${EXTRA}`);

    const add = await request.post('/api/watchlist', { data: { ticker: EXTRA.toLowerCase() } });
    expect(add.status(), await add.text()).toBe(200);
    expect(await add.json()).toEqual({ ticker: EXTRA });

    const again = await request.post('/api/watchlist', { data: { ticker: EXTRA } });
    expect(again.status()).toBe(200);
    const list = await getWatchlist(request);
    expect(list.filter((t) => t.ticker === EXTRA)).toHaveLength(1);

    await expect
      .poll(async () => (await getWatchlist(request)).find((t) => t.ticker === EXTRA)?.price ?? null, { timeout: 20_000 })
      .not.toBeNull();

    const del = await request.delete(`/api/watchlist/${EXTRA}`);
    expect(del.status()).toBe(204);
    expect((await getWatchlist(request)).map((t) => t.ticker)).not.toContain(EXTRA);

    const delAgain = await request.delete(`/api/watchlist/${EXTRA}`);
    expect(delAgain.status()).toBe(204);
  });

  test('unknown ticker is rejected with 400 "Unknown ticker"', async ({ request }) => {
    const res = await request.post('/api/watchlist', { data: { ticker: 'appl' } });
    expect(res.status()).toBe(400);
    expect((await res.json()).detail).toBe('Unknown ticker: APPL');
    expect((await getWatchlist(request)).map((t) => t.ticker)).not.toContain('APPL');
  });

  test('malformed add body returns 422', async ({ request }) => {
    const res = await request.post('/api/watchlist', { data: {} });
    expect(res.status()).toBe(422);
  });

  test('removing a held ticker from the watchlist keeps it priced', async ({ request }) => {
    const t = 'NFLX';
    await request.post('/api/watchlist', { data: { ticker: t } });
    await expect
      .poll(async () => (await getWatchlist(request)).find((x) => x.ticker === t)?.price ?? null, { timeout: 20_000 })
      .not.toBeNull();
    const buy = await request.post('/api/portfolio/trade', { data: { ticker: t, side: 'buy', quantity: 0.01 } });
    expect(buy.status(), await buy.text()).toBe(200);
    try {
      expect((await request.delete(`/api/watchlist/${t}`)).status()).toBe(204);
      // still tradable (has a live price) while held
      const sell = await request.post('/api/portfolio/trade', { data: { ticker: t, side: 'sell', quantity: 0.005 } });
      expect(sell.status(), await sell.text()).toBe(200);
      expect((await getPosition(request, t))?.current_price).toBeGreaterThan(0);
    } finally {
      await request.post('/api/watchlist', { data: { ticker: t } });
    }
  });
});
