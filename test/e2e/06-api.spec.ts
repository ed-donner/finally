import { expect, test } from '@playwright/test';
import { apiTrade, ensureWatched, getPortfolio, getWatchlist, heldQty, removeIfWatched } from './helpers';

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/;

async function expect400(res: import('@playwright/test').APIResponse, detail?: RegExp | string) {
  expect(res.status(), await res.text()).toBe(400);
  const body = await res.json();
  expect(typeof body.detail).toBe('string');
  if (detail instanceof RegExp) expect(body.detail).toMatch(detail);
  else if (detail) expect(body.detail).toBe(detail);
}

test.describe('API contract (PLAN §8)', () => {
  test('GET /api/health', async ({ request }) => {
    const res = await request.get('/api/health');
    expect(res.status()).toBe(200);
    expect(await res.json()).toEqual({ status: 'ok' });
  });

  test('GET /api/portfolio shape', async ({ request }) => {
    await apiTrade(request, 'AAPL', 'buy', 1);
    const p = await getPortfolio(request);
    for (const k of ['cash_balance', 'positions_value', 'total_value', 'unrealized_pnl']) {
      expect(typeof (p as any)[k], k).toBe('number');
    }
    expect(Array.isArray(p.positions)).toBe(true);
    expect(p.total_value).toBeCloseTo(p.cash_balance + p.positions_value, 1);
    const pos = p.positions.find((x) => x.ticker === 'AAPL')!;
    expect(pos).toBeTruthy();
    for (const k of ['quantity', 'avg_cost', 'current_price', 'market_value', 'unrealized_pnl', 'unrealized_pnl_percent', 'weight']) {
      expect(typeof (pos as any)[k], k).toBe('number');
    }
    expect(pos.weight).toBeCloseTo(pos.market_value / p.total_value, 2);
    expect(pos.market_value).toBeCloseTo(pos.quantity * pos.current_price!, 1);
  });

  test('POST /api/portfolio/trade buy/sell shape and math', async ({ request }) => {
    const before = await getPortfolio(request);
    const buy = await apiTrade(request, 'amzn', 'buy', 1.23456);
    expect(buy.trade).toMatchObject({ ticker: 'AMZN', side: 'buy', quantity: 1.2346 });
    expect(typeof buy.trade.id).toBe('string');
    expect(typeof buy.trade.price).toBe('number');
    expect(buy.trade.executed_at).toMatch(ISO);
    expect(buy.portfolio.cash_balance).toBeCloseTo(before.cash_balance - 1.2346 * buy.trade.price, 1);
    // cash is rounded to 2dp
    expect(Math.round(buy.portfolio.cash_balance * 100) / 100).toBe(buy.portfolio.cash_balance);

    const sell = await apiTrade(request, 'AMZN', 'sell', 1.2346);
    expect(sell.trade).toMatchObject({ ticker: 'AMZN', side: 'sell', quantity: 1.2346 });
    expect(sell.portfolio.positions.find((p: any) => p.ticker === 'AMZN')?.quantity ?? 0).toBeCloseTo(
      before.positions.find((p) => p.ticker === 'AMZN')?.quantity ?? 0,
      4,
    );
  });

  test('trade validation errors return 400 with detail', async ({ request }) => {
    const post = (data: any) => request.post('/api/portfolio/trade', { data });
    await expect400(await post({ ticker: 'AAPL', side: 'buy', quantity: 0 }));
    await expect400(await post({ ticker: 'AAPL', side: 'buy', quantity: -5 }));
    await expect400(await post({ ticker: 'AAPL', side: 'buy', quantity: 0.00001 }));
    await expect400(
      await post({ ticker: 'zzzzq', side: 'buy', quantity: 1 }),
      'No price available for ZZZZQ. Add it to the watchlist first.',
    );
    await expect400(await post({ ticker: 'AAPL', side: 'buy', quantity: 10_000_000 }), /^Insufficient cash: need \$[\d,]+\.\d{2}, have \$[\d,]+\.\d{2}$/);
    const held = await heldQty(request, 'TSLA');
    await expect400(await post({ ticker: 'TSLA', side: 'sell', quantity: held + 1000 }), /^Insufficient shares/);
  });

  test('average cost math on repeated buys', async ({ request }) => {
    const t = 'META';
    const held = await heldQty(request, t);
    if (held > 0) await apiTrade(request, t, 'sell', held);
    const a = await apiTrade(request, t, 'buy', 2);
    const b = await apiTrade(request, t, 'buy', 3);
    const pos = b.portfolio.positions.find((p: any) => p.ticker === t);
    const expected = (2 * a.trade.price + 3 * b.trade.price) / 5;
    expect(pos.quantity).toBeCloseTo(5, 4);
    expect(pos.avg_cost).toBeCloseTo(expected, 3);
    const s = await apiTrade(request, t, 'sell', 5);
    expect(s.portfolio.positions.find((p: any) => p.ticker === t)).toBeUndefined();
  });

  test('GET /api/portfolio/history shape and snapshot after trade', async ({ request }) => {
    const h1 = (await (await request.get('/api/portfolio/history')).json()).snapshots;
    expect(h1.length).toBeGreaterThanOrEqual(1);
    expect(h1.length).toBeLessThanOrEqual(500);
    for (const s of h1.slice(-5)) {
      expect(typeof s.total_value).toBe('number');
      expect(s.recorded_at).toMatch(ISO);
    }
    // oldest first
    expect(h1[0].recorded_at <= h1[h1.length - 1].recorded_at).toBe(true);
    await apiTrade(request, 'V', 'buy', 1);
    const h2 = (await (await request.get('/api/portfolio/history')).json()).snapshots;
    if (h1.length < 500) expect(h2.length).toBeGreaterThan(h1.length);
    expect(h2[h2.length - 1].recorded_at >= h1[h1.length - 1].recorded_at).toBe(true);
  });

  test('watchlist GET/POST/DELETE contract', async ({ request }) => {
    const list = await getWatchlist(request);
    expect(list.length).toBeGreaterThanOrEqual(1);
    const aapl = list.find((t) => t.ticker === 'AAPL');
    expect(aapl).toBeTruthy();
    for (const k of ['price', 'previous_price', 'session_open', 'direction', 'added_at']) expect(aapl, k).toHaveProperty(k);
    expect(['up', 'down', 'flat']).toContain(aapl.direction);
    // ordered by added_at
    const added = list.map((t) => t.added_at);
    expect([...added].sort()).toEqual(added);

    const T = 'IBM';
    await removeIfWatched(request, T);
    const add = await request.post('/api/watchlist', { data: { ticker: 'ibm' } });
    expect(add.status()).toBe(200);
    const entry = await add.json();
    expect(entry.ticker).toBe(T);
    expect(entry).toHaveProperty('price');
    expect(entry).toHaveProperty('added_at');

    // duplicate add is a no-op
    const dup = await request.post('/api/watchlist', { data: { ticker: T } });
    expect(dup.status()).toBe(200);
    expect((await getWatchlist(request)).filter((t) => t.ticker === T)).toHaveLength(1);

    // invalid symbols
    await expect400(await request.post('/api/watchlist', { data: { ticker: 'TOOLONGX' } }));
    await expect400(await request.post('/api/watchlist', { data: { ticker: 'AB1' } }));
    await expect400(await request.post('/api/watchlist', { data: { ticker: '' } }));

    const del = await request.delete(`/api/watchlist/${T}`);
    expect(del.status()).toBe(204);
    const missing = await request.delete(`/api/watchlist/${T}`);
    expect(missing.status()).toBe(404);
    expect(typeof (await missing.json()).detail).toBe('string');
  });

  test('watchlist is capped at 20 entries', async ({ request }) => {
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    const added: string[] = [];
    try {
      let n = (await getWatchlist(request)).length;
      for (let i = 0; n < 20 && i < 26; i++) {
        const t = `QX${letters[i]}`;
        const res = await request.post('/api/watchlist', { data: { ticker: t } });
        expect(res.status(), await res.text()).toBe(200);
        added.push(t);
        n = (await getWatchlist(request)).length;
      }
      expect(n).toBe(20);
      await expect400(await request.post('/api/watchlist', { data: { ticker: 'QXFULL' } }));
    } finally {
      for (const t of added) await request.delete(`/api/watchlist/${t}`);
    }
  });

  test('a held ticker removed from the watchlist stays tracked and priced', async ({ request, page }) => {
    const T = 'ORCL';
    await ensureWatched(request, T);
    await apiTrade(request, T, 'buy', 1);
    try {
      expect((await request.delete(`/api/watchlist/${T}`)).status()).toBe(204);
      expect((await getWatchlist(request)).map((t) => t.ticker)).not.toContain(T);

      // still priced in portfolio and still present in the SSE stream
      const pos = (await getPortfolio(request)).positions.find((p) => p.ticker === T)!;
      expect(pos.current_price).not.toBeNull();
      await page.goto('/api/health');
      const tickers: string[] = await page.evaluate(
        () =>
          new Promise((resolve, reject) => {
            const es = new EventSource('/api/stream/prices');
            const timer = setTimeout(() => (es.close(), reject(new Error('no SSE event'))), 10_000);
            es.onmessage = (e) => {
              clearTimeout(timer);
              es.close();
              resolve(Object.keys(JSON.parse(e.data)));
            };
          }),
      );
      expect(tickers).toContain(T);

      // a trade still fills at a cached price
      await apiTrade(request, T, 'sell', 1);
    } finally {
      const held = await heldQty(request, T);
      if (held > 0) await apiTrade(request, T, 'sell', held);
    }
  });

  test('SSE stream payload shape', async ({ page }) => {
    await page.goto('/api/health');
    const payload: any = await page.evaluate(
      () =>
        new Promise((resolve, reject) => {
          const es = new EventSource('/api/stream/prices');
          const timer = setTimeout(() => (es.close(), reject(new Error('no SSE event'))), 10_000);
          es.onmessage = (e) => {
            clearTimeout(timer);
            es.close();
            resolve(JSON.parse(e.data));
          };
        }),
    );
    expect(payload).toHaveProperty('AAPL');
    const a = payload.AAPL;
    expect(a.ticker).toBe('AAPL');
    for (const k of ['price', 'previous_price', 'session_open', 'timestamp', 'change', 'change_percent']) {
      expect(typeof a[k], k).toBe('number');
    }
    expect(['up', 'down', 'flat']).toContain(a.direction);
    expect(a.timestamp).toBeGreaterThan(1_600_000_000); // unix seconds
    expect(a.timestamp).toBeLessThan(10_000_000_000);
  });

  test('POST /api/chat mock rules and GET /api/chat/history', async ({ request }) => {
    const chat = (message: string) => request.post('/api/chat', { data: { message } });

    const r1 = await chat('hi');
    expect(r1.status()).toBe(200);
    expect(await r1.json()).toEqual({ message: "Mock response: I'm FinAlly, your AI trading assistant.", actions: [] });

    // watchlist changes run before trades even if written after
    await removeIfWatched(request, 'SHOP');
    const r2 = await (await chat('buy 1 SHOP then add SHOP')).json();
    expect(r2.message).toBe('Mock response: processing 2 action(s).');
    expect(r2.actions).toHaveLength(2);
    expect(r2.actions[0]).toMatchObject({ type: 'watchlist', ticker: 'SHOP', action: 'add', status: 'executed', error: null });
    expect(r2.actions[1]).toMatchObject({ type: 'trade', ticker: 'SHOP', side: 'buy', quantity: 1, status: 'executed', error: null });
    expect(typeof r2.actions[1].price).toBe('number');

    // independent failure: failing trade does not block the next one
    const r3 = await (await chat('sell 99999 SHOP and sell 1 SHOP')).json();
    expect(r3.message).toBe('Mock response: processing 2 action(s).');
    expect(r3.actions[0]).toMatchObject({ type: 'trade', side: 'sell', quantity: 99999, status: 'failed', price: null });
    expect(typeof r3.actions[0].error).toBe('string');
    expect(r3.actions[1]).toMatchObject({ type: 'trade', side: 'sell', quantity: 1, status: 'executed', error: null });

    const r4 = await (await chat('remove SHOP')).json();
    expect(r4.actions[0]).toMatchObject({ type: 'watchlist', ticker: 'SHOP', action: 'remove', status: 'executed' });

    const hist = await request.get('/api/chat/history');
    expect(hist.status()).toBe(200);
    const { messages } = await hist.json();
    expect(messages.length).toBeLessThanOrEqual(50);
    const last = messages[messages.length - 1];
    expect(last).toMatchObject({ role: 'assistant', content: 'Mock response: processing 1 action(s).' });
    expect(Array.isArray(last.actions)).toBe(true);
    expect(last.created_at).toMatch(ISO);
    expect(typeof last.id).toBe('string');
    const prev = messages[messages.length - 2];
    expect(prev).toMatchObject({ role: 'user', content: 'remove SHOP', actions: null });
  });
});
