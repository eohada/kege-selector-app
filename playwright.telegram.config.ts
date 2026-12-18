import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e/telegram', workers: 1, timeout: 45_000,
  reporter: 'list', outputDir: process.env.PLAYWRIGHT_OUTPUT_DIR || '/tmp/telegram-journey-results',
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:19876', video: 'off',
    launchOptions: process.env.PLAYWRIGHT_CHROMIUM_PATH ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_PATH } : {},
    trace: 'retain-on-failure' },
  webServer: { command: `${process.env.TELEGRAM_QA_PYTHON || 'python3'} scripts/qa/serve_telegram_ecosystem.py`,
    url: 'http://127.0.0.1:19876/tg-app/', reuseExistingServer: false, timeout: 90_000 },
});
