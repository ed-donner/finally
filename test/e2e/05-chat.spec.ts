import { expect, test } from '@playwright/test';
import { actionsFor, heldQty, openApp, sendChat, tid } from './helpers';

test.describe('AI chat (LLM_MOCK=true)', () => {
  test('"add PYPL and buy 5 PYPL" executes both actions and opens a position', async ({ page, request }) => {
    const qtyBefore = await heldQty(request, 'PYPL');
    await openApp(page);
    await expect(page.locator(tid('chat-panel'))).toBeVisible();

    const reply = await sendChat(page, 'add PYPL and buy 5 PYPL', 'Mock response: processing 2 action(s).');
    await expect(page.locator(tid('chat-loading'))).toHaveCount(0);

    const actions = await actionsFor(page, reply, 2);
    for (const a of actions) await expect(a).toHaveAttribute('data-status', 'executed');
    await expect(actions[0]).toContainText('PYPL');
    await expect(actions[1]).toContainText('PYPL');

    await expect(page.locator(tid('watchlist-row-PYPL'))).toBeVisible();
    await expect(page.locator(tid('position-row-PYPL'))).toBeVisible();
    expect(await heldQty(request, 'PYPL')).toBeCloseTo(qtyBefore + 5, 4);

    // user message is shown too
    await expect(
      page.locator(`${tid('chat-message')}[data-role="user"]`).filter({ hasText: 'add PYPL and buy 5 PYPL' }).last(),
    ).toBeVisible();
  });

  test('"sell 1000 AAPL" shows a failed action inline', async ({ page }) => {
    await openApp(page);
    const reply = await sendChat(page, 'sell 1000 AAPL', 'Mock response: processing 1 action(s).');
    const [action] = await actionsFor(page, reply, 1);
    await expect(action).toHaveAttribute('data-status', 'failed');
    await expect(action).toContainText(/insufficient shares/i);
  });

  test('a message with no actions gets the default mock reply, and history survives reload', async ({ page }) => {
    await openApp(page);
    const text = `hello there ${Date.now()}`;
    const reply = await sendChat(page, text, "Mock response: I'm FinAlly, your AI trading assistant.");
    await expect(reply.locator(tid('chat-action'))).toHaveCount(0);

    await page.reload();
    await expect(page.locator(`${tid('chat-message')}[data-role="user"]`).filter({ hasText: text })).toBeVisible();
    await expect(
      page.locator(`${tid('chat-message')}[data-role="assistant"]`).filter({ hasText: "I'm FinAlly" }).last(),
    ).toBeVisible();
  });
});
