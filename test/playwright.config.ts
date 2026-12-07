import { defineConfig, devices } from '@playwright/test';

/**
 * E2E tests run from the host against the app container:
 *   LLM_MOCK=true docker compose up -d --build
 *   cd test && npm install && npx playwright test
 * Override the target with BASE_URL if needed.
 */
export default defineConfig({
  testDir: './tests',
  // All tests share one SQLite database (one user), so run serially to keep
  // cash/position deltas deterministic.
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: process.env.BASE_URL ?? 'http://localhost:8000',
    viewport: { width: 1600, height: 1000 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
    actionTimeout: 10_000,
    navigationTimeout: 15_000,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } } }],
});
