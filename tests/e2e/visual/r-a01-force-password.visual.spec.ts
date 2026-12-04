import fs from 'node:fs';
import { expect, test } from '@playwright/test';
import { runGeometryAudit } from './geometry-audit';

const username = process.env.BOOSTUDY_R_A01_VISUAL_USERNAME || '';
const password = process.env.BOOSTUDY_R_A01_VISUAL_PASSWORD || '';
const viewports = [
  { name: 'desktop-1440', width: 1440, height: 900 },
  { name: 'laptop-1366', width: 1366, height: 768 },
  { name: 'tablet-1024', width: 1024, height: 768 },
  { name: 'mobile-390', width: 390, height: 844 },
];

test.describe('R-A01 forced password change page', () => {
  test.skip(!username || !password, 'Set local visual-test credentials through process environment.');

  test('fits supported viewports and exposes both password controls', async ({ page }) => {
    await page.goto('/login', { waitUntil: 'networkidle' });
    await page.locator('input[name="username"]').fill(username);
    await page.locator('input[name="password"]').fill(password);
    await page.getByRole('button', { name: /Войти/ }).click();
    await expect(page).toHaveURL(/\/force-password-change$/);

    for (const viewport of viewports) {
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.reload({ waitUntil: 'networkidle' });
      await expect(page.getByLabel('Новый пароль')).toBeVisible();
      await expect(page.getByLabel('Повторите пароль')).toBeVisible();

      const report = await runGeometryAudit(page, '/force-password-change');
      expect(report.findings.filter((finding) => finding.severity === 'FAIL')).toHaveLength(0);

      fs.mkdirSync('artifacts/visual/r-a01-force-password', { recursive: true });
      await page.screenshot({
        path: `artifacts/visual/r-a01-force-password/${viewport.name}.png`,
        fullPage: true,
      });
    }
  });
});
