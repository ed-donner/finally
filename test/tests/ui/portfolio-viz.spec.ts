import { test, expect } from '@playwright/test';
import { sel, parseColor } from '../support/ui';
import { ensureCash, ensureTrackedWithPrice } from '../support/api';

// PLAN §10: clamp to ±5%, interpolate red (−5%) → gray (0%) → green (+5%).
// Endpoint colours are the frontend's theme values.
const GRAY = [72, 80, 94];
const GREEN = [46, 189, 133];
const RED = [246, 70, 93];
function expectedHeatColor(pct: number): number[] {
  const t = Math.min(Math.abs(pct), 5) / 5;
  const end = pct >= 0 ? GREEN : RED;
  return GRAY.map((g, i) => Math.round(g + (end[i] - g) * t));
}

test('heatmap tiles are colored by P&L and the P&L chart has data', async ({ page, request }) => {
  for (const t of ['AAPL', 'NVDA']) {
    await ensureTrackedWithPrice(request, t);
  }
  await ensureCash(request, 1500);
  for (const t of ['AAPL', 'NVDA']) {
    const r = await request.post('/api/portfolio/trade', { data: { ticker: t, side: 'buy', quantity: 1 } });
    expect(r.status(), await r.text()).toBe(200);
  }

  await page.goto('/');
  await expect(sel.heatmap(page)).toBeVisible();

  for (const t of ['AAPL', 'NVDA']) {
    const tile = sel.heatTile(page, t);
    await expect(tile).toBeVisible();
    // Colour must follow the scale: red (−5%) → gray (0%) → green (+5%)
    const info = await tile.evaluate((el) => {
      const shape = el.matches('rect, path') ? el : el.querySelector('rect, path') ?? el;
      const cs = getComputedStyle(shape as Element);
      const fill = (shape as Element).getAttribute('fill') || cs.fill || cs.backgroundColor;
      const pct = el.getAttribute('data-pnl-percent');
      return { fill, pct };
    });
    const rgb = parseColor(info.fill);
    expect(rgb, `tile ${t} fill "${info.fill}"`).not.toBeNull();
    const pct = info.pct === null ? NaN : parseFloat(info.pct);
    expect(Number.isFinite(pct), `tile ${t} has data-pnl-percent`).toBeTruthy();
    const expected = expectedHeatColor(pct);
    for (let i = 0; i < 3; i++) {
      expect(Math.abs(rgb![i] - expected[i]), `${t} pnl ${pct}%: fill ${info.fill} vs expected rgb(${expected})`).toBeLessThanOrEqual(3);
    }
  }

  // P&L chart renders with data (snapshots exist: API asserts this; here the canvas draws)
  const hist = await (await request.get('/api/portfolio/history')).json();
  expect(hist.snapshots.length).toBeGreaterThan(0);
  await expect(sel.pnlChart(page)).toBeVisible();
  await expect(sel.pnlChart(page).locator('canvas').first()).toBeVisible();
});
