const { chromium } = require('@playwright/test');
const path = require('node:path');
const { validateBaseURL, writePrivateStorageState } = require('./visual_storage_state_policy.cjs');

const baseURL = process.env.BOOSTUDY_E2E_BASE_URL || 'http://127.0.0.1:5000';
const username = process.env.BOOSTUDY_VISUAL_USERNAME;
const password = process.env.BOOSTUDY_VISUAL_PASSWORD;
const outputPath = path.resolve(process.env.BOOSTUDY_VISUAL_STORAGE_STATE || 'artifacts/visual/storage-state.json');

if (!username || !password) throw new Error('Set visual test credentials through the environment.');
const safeBaseURL = validateBaseURL(baseURL, process.env.BOOSTUDY_E2E_ALLOWED_HOSTS || '');

(async () => {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.goto(new URL('/login?next=%2Fdashboard', safeBaseURL).toString(), { waitUntil: 'domcontentloaded' });
    if (new URL(page.url()).origin !== safeBaseURL.origin) throw new Error('Login page navigated outside the configured origin');

    const usernameField = page.locator('input[name="username"], input[name="email"]').first();
    await usernameField.fill(username);
    await page.locator('input[name="password"]').fill(password);
    await page.locator('button[type="submit"], input[type="submit"]').first().click();
    await page.waitForURL(/\/dashboard(?:\?|$)/, { timeout: 20_000 });
    if (new URL(page.url()).origin !== safeBaseURL.origin) throw new Error('Login redirected outside the configured origin');

    const state = JSON.stringify(await context.storageState(), null, 2);
    const savedPath = writePrivateStorageState(outputPath, state);
    console.log(`Visual storage state saved to ${savedPath}`);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(`Visual storage state creation failed (${error && error.name ? error.name : 'Error'})`);
  process.exitCode = 1;
});
