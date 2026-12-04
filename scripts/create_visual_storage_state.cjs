const { chromium } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');

const baseURL = process.env.BOOSTUDY_E2E_BASE_URL || 'http://127.0.0.1:5000';
const username = process.env.BOOSTUDY_VISUAL_USERNAME;
const password = process.env.BOOSTUDY_VISUAL_PASSWORD;
const outputPath = path.resolve(process.env.BOOSTUDY_VISUAL_STORAGE_STATE || 'artifacts/visual/storage-state.json');

function validateBaseURL(raw) {
  const url = new URL(raw);
  if (url.username || url.password || url.search || url.hash) throw new Error('Invalid visual test base URL');
  const hostname = url.hostname.toLowerCase().replace(/^\[|\]$/g, '');
  const loopback = hostname === 'localhost' || (net.isIP(hostname) === 4 && hostname.startsWith('127.')) || hostname === '::1';
  if (loopback && url.protocol === 'http:') return url;
  const allowedHosts = new Set((process.env.BOOSTUDY_E2E_ALLOWED_HOSTS || '').split(',').map((item) => item.trim().toLowerCase()).filter(Boolean));
  if (url.protocol !== 'https:' || !allowedHosts.has(hostname) || (url.port && url.port !== '443')) {
    throw new Error('Visual test host must be loopback HTTP or an allowlisted HTTPS host');
  }
  return url;
}

if (!username || !password) throw new Error('Set visual test credentials through the environment.');
const safeBaseURL = validateBaseURL(baseURL);

(async () => {
  const parent = path.dirname(outputPath);
  fs.mkdirSync(parent, { recursive: true, mode: 0o700 });
  fs.chmodSync(parent, 0o700);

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
    const fd = fs.openSync(outputPath, 'wx', 0o600);
    try {
      fs.writeFileSync(fd, state, { encoding: 'utf8' });
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.chmodSync(outputPath, 0o600);
    console.log(`Visual storage state saved to ${outputPath}`);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(`Visual storage state creation failed (${error && error.name ? error.name : 'Error'})`);
  process.exitCode = 1;
});
