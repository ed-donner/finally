import { test, expect } from '@playwright/test';
import { ensureCash, ensureTrackedWithPrice, getPosition } from '../support/api';

// These specs require the app to run with LLM_MOCK=true.

test.describe('Chat API (LLM_MOCK=true)', () => {
  test('non-trading message gets the mock reply with no actions', async ({ request }) => {
    const res = await request.post('/api/chat', { data: { message: 'Hello there' } });
    expect(res.status()).toBe(200);
    const body = await res.json();
    expect(body.message).toBe('This is a mock response from FinAlly.');
    expect(body.actions.trades ?? []).toEqual([]);
    expect(body.actions.watchlist_changes ?? []).toEqual([]);
  });

  test('"buy" executes 1 AAPL and "sell" sells it back', async ({ request }) => {
    await ensureTrackedWithPrice(request, 'AAPL');
    await ensureCash(request, 1000);
    const before = (await getPosition(request, 'AAPL'))?.quantity ?? 0;

    const res = await request.post('/api/chat', { data: { message: 'Please BUY something' } });
    expect(res.status()).toBe(200);
    const body = await res.json();
    expect(body.message).toBe('Buying 1 share of AAPL.');
    expect(body.actions.trades).toHaveLength(1);
    expect(body.actions.trades[0]).toMatchObject({ ticker: 'AAPL', side: 'buy', quantity: 1, status: 'executed' });
    expect(typeof body.actions.trades[0].price).toBe('number');
    expect(Array.isArray(body.actions.watchlist_changes)).toBeTruthy();
    expect((await getPosition(request, 'AAPL'))?.quantity).toBeCloseTo(before + 1, 6);

    const sell = await (await request.post('/api/chat', { data: { message: 'now sell' } })).json();
    expect(sell.message).toBe('Selling 1 share of AAPL.');
    expect(sell.actions.trades[0]).toMatchObject({ ticker: 'AAPL', side: 'sell', quantity: 1, status: 'executed' });
    expect((await getPosition(request, 'AAPL'))?.quantity ?? 0).toBeCloseTo(before, 6);
  });

  test('failed AI trade still returns 200 with status "failed"', async ({ request }) => {
    await ensureTrackedWithPrice(request, 'AAPL');
    // Close any AAPL position so a mock "sell" must fail
    const pos = await getPosition(request, 'AAPL');
    if (pos) await request.post('/api/portfolio/trade', { data: { ticker: 'AAPL', side: 'sell', quantity: pos.quantity } });

    const res = await request.post('/api/chat', { data: { message: 'sell' } });
    expect(res.status()).toBe(200);
    const body = await res.json();
    expect(body.actions.trades[0]).toMatchObject({ ticker: 'AAPL', side: 'sell', status: 'failed' });
    expect(typeof body.actions.trades[0].error).toBe('string');
  });

  test('GET /api/chat/history returns recent messages oldest first', async ({ request }) => {
    const marker = `history check ${Date.now()}`;
    await request.post('/api/chat', { data: { message: marker } });
    const res = await request.get('/api/chat/history');
    expect(res.status()).toBe(200);
    const { messages } = await res.json();
    expect(messages.length).toBeLessThanOrEqual(50);
    const n = messages.length;
    expect(messages[n - 2]).toMatchObject({ role: 'user', content: marker, actions: null });
    expect(messages[n - 1]).toMatchObject({ role: 'assistant', content: 'This is a mock response from FinAlly.' });
    expect(messages[n - 1].actions).toMatchObject({ trades: [], watchlist_changes: [] });
    for (const m of messages) expect(m.created_at).toMatch(/^\d{4}-\d{2}-\d{2}T/);
  });

  test('malformed chat body returns 422', async ({ request }) => {
    const res = await request.post('/api/chat', { data: { msg: 'oops' } });
    expect(res.status()).toBe(422);
  });
});
