import { test, expect } from '@playwright/test';

/** Read the SSE stream for up to `ms` and return the raw text received. */
async function readStream(baseURL: string, ms: number, untilEvents: number): Promise<string> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  let text = '';
  try {
    const res = await fetch(new URL('/api/stream/prices', baseURL), {
      signal: controller.signal,
      headers: { Accept: 'text/event-stream' },
    });
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type') ?? '').toContain('text/event-stream');
    const reader = res.body!.getReader();
    const decoder = new TextDecoder();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      text += decoder.decode(value, { stream: true });
      if ((text.match(/^data: /gm) ?? []).length >= untilEvents) break;
    }
    controller.abort();
  } catch (e) {
    if ((e as Error).name !== 'AbortError') throw e;
  } finally {
    clearTimeout(timer);
  }
  return text;
}

test('SSE stream: retry first, then events with a map of tracked tickers', async ({ baseURL }) => {
  const text = await readStream(baseURL!, 10_000, 3);

  // First message is the retry directive
  expect(text.trimStart().startsWith('retry: 1000')).toBeTruthy();

  const events = text
    .split(/\n\n/)
    .map((block) => block.split('\n').filter((l) => l.startsWith('data: ')).map((l) => l.slice(6)).join('\n'))
    .filter(Boolean)
    .map((d) => JSON.parse(d));
  expect(events.length).toBeGreaterThanOrEqual(2);

  const first = events[0] as Record<string, any>;
  // Default tickers should be tracked (unless removed by a user — AAPL is re-added by other tests, so check a few)
  expect(Object.keys(first).length).toBeGreaterThan(0);
  for (const [key, u] of Object.entries(first)) {
    expect(u.ticker).toBe(key);
    expect(typeof u.price).toBe('number');
    expect(typeof u.previous_price).toBe('number');
    expect(typeof u.timestamp).toBe('number');
    expect(u.timestamp).toBeGreaterThan(1_600_000_000); // Unix seconds
    expect(u.timestamp).toBeLessThan(10_000_000_000);
    expect(typeof u.change).toBe('number');
    expect(typeof u.change_percent).toBe('number');
    expect(['up', 'down', 'flat']).toContain(u.direction);
    expect(typeof u.session_open).toBe('number');
    expect(typeof u.session_change_percent).toBe('number');
  }

  // Prices are moving: some ticker's price differs between first and last event
  const last = events[events.length - 1] as Record<string, any>;
  const moved = Object.keys(first).some((k) => last[k] && last[k].price !== first[k].price);
  expect(moved).toBeTruthy();
});
