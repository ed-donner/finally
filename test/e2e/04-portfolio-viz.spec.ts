import { expect, test } from '@playwright/test';
import { apiTrade, getPortfolio, openApp, tid } from './helpers';

function parseRgb(css: string): [number, number, number] | null {
  const m = css.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

test.describe('Portfolio visualization', () => {
  test('heatmap renders a cell per position, colored by P&L sign', async ({ page, request }) => {
    const ticker = 'NVDA';
    await apiTrade(request, ticker, 'buy', 1);

    await openApp(page);
    const heatmap = page.locator(tid('heatmap'));
    await expect(heatmap).toBeVisible();

    const portfolio = await getPortfolio(request);
    for (const p of portfolio.positions) {
      await expect(page.locator(tid(`heatmap-cell-${p.ticker}`)), p.ticker).toBeVisible();
    }

    const cell = page.locator(tid(`heatmap-cell-${ticker}`));
    const box = await cell.boundingBox();
    expect(box && box.width > 0 && box.height > 0).toBeTruthy();

    // Wait until the price has moved away from cost, then check the color matches the sign.
    // The UI recomputes P&L from SSE while the API is a point-in-time read, so poll for agreement.
    await expect
      .poll(
        async () => {
          const pos = (await getPortfolio(request)).positions.find((p) => p.ticker === ticker)!;
          const bg = await cell.evaluate((el) => {
            // color may be on the cell or on its first painted child
            const own = getComputedStyle(el).backgroundColor;
            if (own && !/rgba\(0, 0, 0, 0\)|transparent/.test(own)) return own;
            const child = el.querySelector('*') as HTMLElement | null;
            return child ? getComputedStyle(child).backgroundColor : own;
          });
          const rgb = parseRgb(bg);
          if (!rgb || Math.abs(pos.unrealized_pnl_percent) < 0.05) return 'pending';
          const [r, g] = rgb;
          if (pos.unrealized_pnl_percent > 0) return g > r ? 'ok' : `expected green, got ${bg} (pnl ${pos.unrealized_pnl_percent}%)`;
          return r > g ? 'ok' : `expected red, got ${bg} (pnl ${pos.unrealized_pnl_percent}%)`;
        },
        { timeout: 30_000, intervals: [500] },
      )
      .toBe('ok');
  });

  test('P&L chart renders with snapshot data points', async ({ page, request }) => {
    // a trade records a snapshot, so there are at least two points (seed + this one)
    await apiTrade(request, 'AAPL', 'buy', 0.5);
    const res = await request.get('/api/portfolio/history');
    expect(res.status()).toBe(200);
    const { snapshots } = await res.json();
    expect(snapshots.length).toBeGreaterThanOrEqual(2);

    await openApp(page);
    const chart = page.locator(tid('pnl-chart'));
    await expect(chart).toBeVisible();
    await expect
      .poll(async () => Number(await chart.getAttribute('data-points')))
      .toBeGreaterThanOrEqual(snapshots.length);
    const canvas = chart.locator('canvas').first();
    await expect(canvas).toBeVisible();
    const box = await canvas.boundingBox();
    expect(box!.width).toBeGreaterThan(50);
    expect(box!.height).toBeGreaterThan(30);
  });
});
