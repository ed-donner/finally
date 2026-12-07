import { test, expect, Page } from '@playwright/test';
import { sel, readNumber } from '../support/ui';
import { ensureCash, ensureTrackedWithPrice, getPosition } from '../support/api';

// Requires LLM_MOCK=true.

/** Load the page and wait for the chat history to be fetched and rendered. */
async function gotoWithChatHistory(page: Page) {
  const history = page.waitForResponse((r) => r.url().includes('/api/chat/history'));
  await page.goto('/');
  await history;
  await expect(sel.chatPanel(page)).toBeVisible();
  await page.waitForTimeout(300); // allow React to render restored messages
}
test('AI chat (mocked): buy executes inline and position appears', async ({ page, request }) => {
  await ensureTrackedWithPrice(request, 'AAPL');
  await ensureCash(request, 1000);
  const before = (await getPosition(request, 'AAPL'))?.quantity ?? 0;

  await gotoWithChatHistory(page);
  const assistantCount = await page.locator('[data-testid="chat-message"][data-role="assistant"]').count();

  await sel.chatInput(page).fill('Please buy some Apple');
  await sel.chatSend(page).click();

  await expect(page.locator('[data-testid="chat-message"][data-role="user"]').last()).toContainText('Please buy some Apple');
  const reply = page.locator('[data-testid="chat-message"][data-role="assistant"]');
  await expect(reply).toHaveCount(assistantCount + 1);
  await expect(reply.last()).toContainText('Buying 1 share of AAPL.');
  await expect(sel.chatLoading(page)).toBeHidden();

  const action = reply.last().getByTestId('chat-action').first();
  await expect(action).toBeVisible();
  await expect(action).toHaveAttribute('data-status', 'executed');
  await expect(action).toContainText('AAPL');

  // Position updated in the UI and backend
  const row = sel.positionRow(page, 'AAPL');
  await expect(row).toBeVisible();
  await expect.poll(async () => readNumber(sel.positionQty(page, 'AAPL'))).toBeCloseTo(before + 1, 4);
  expect((await getPosition(request, 'AAPL'))?.quantity).toBeCloseTo(before + 1, 6);

  // History restored after reload
  await page.reload();
  await expect(page.locator('[data-testid="chat-message"][data-role="assistant"]').last()).toContainText('Buying 1 share of AAPL.');
});

test('AI chat (mocked): failed trade is shown inline', async ({ page, request }) => {
  await ensureTrackedWithPrice(request, 'AAPL');
  const pos = await getPosition(request, 'AAPL');
  if (pos) await request.post('/api/portfolio/trade', { data: { ticker: 'AAPL', side: 'sell', quantity: pos.quantity } });

  await gotoWithChatHistory(page);
  const replies = page.locator('[data-testid="chat-message"][data-role="assistant"]');
  const n = await replies.count();
  await sel.chatInput(page).fill('sell');
  await sel.chatSend(page).click();
  await expect(replies).toHaveCount(n + 1);
  const reply = replies.last();
  await expect(reply).toContainText('Selling 1 share of AAPL.');
  await expect(reply.getByTestId('chat-action').first()).toHaveAttribute('data-status', 'failed');
});
