import { expect, test } from '@playwright/test';
import path from 'node:path';

test('editable education tables and static Python snippets persist as safe canvas objects', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.setContent('<!doctype html><html><head></head><body style="margin:0"><div id="target" style="width:100vw;height:100vh"></div></body></html>');

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  await page.evaluate(() => {
    window.BooCanvasOverlay.insertInteractiveWidget('editable_table', {
      cells: [['Topic', '<img src=x onerror=alert(1)>'], ['Row 1', 'Value']],
    });
  });
  const table = page.locator('.boo-widget-editable-table');
  await expect(table).toBeVisible();
  await expect(table.locator('img')).toHaveCount(0);
  await expect(table.locator('.boo-editable-table-cell').nth(1)).toHaveText('<img src=x onerror=alert(1)>');
  await table.getByRole('button', { name: '+ Строка' }).click();
  await table.getByRole('button', { name: '+ Столбец' }).click();
  await expect(table.locator('tr')).toHaveCount(3);
  await expect(table.locator('tr').first().locator('th,td')).toHaveCount(3);
  await table.locator('.boo-editable-table-cell').first().fill('Edited heading');

  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'editable_table');
    return widget?.data.cells[0]?.[0];
  })).toBe('Edited heading');

  await page.evaluate(() => window.BooCanvasOverlay.insertInteractiveWidget('number_line'));
  const numberLine = page.locator('.boo-widget-number_line');
  await numberLine.locator('.boo-nl-set-range').click();
  await numberLine.locator('.boo-nl-set-range').click();
  await numberLine.locator('.boo-nl-canvas').click({ position: { x: 36, y: 30 } });
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'number_line');
    return widget?.data.points.at(-1)?.val;
  })).toBe(0);

  await page.evaluate(() => {
    window.BooCanvasOverlay.insertInteractiveWidget('python_code', {
      code: 'print(\"<img src=x onerror=alert(1)>\")\n',
    });
  });
  const codeWidget = page.locator('.boo-widget-python-code');
  await expect(codeWidget).toBeVisible();
  await expect(codeWidget.locator('img')).toHaveCount(0);
  const editor = codeWidget.locator('.boo-python-code-editor');
  await editor.fill('def greeting(name):\n    return \"Hello, \" + name');
  await expect(codeWidget.locator('.boo-python-token-keyword').first()).toHaveText('def');
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'python_code');
    return widget?.data.code;
  })).toBe('def greeting(name):\n    return \"Hello, \" + name');

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1366, height: 768 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(viewport);
    await expect.poll(() => page.evaluate(() =>
      document.documentElement.scrollWidth <= document.documentElement.clientWidth
    )).toBe(true);
    await expect.poll(() => page.locator('.boo-editable-table-toolbar').evaluate((element) =>
      element.scrollWidth <= element.clientWidth + 1
    )).toBe(true);
  }
});

