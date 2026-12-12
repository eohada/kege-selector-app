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
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const current = board.getStrokes().find((stroke) => stroke.widgetType === 'editable_table');
    board.applyRemoteStrokesUpdate([{
      ...current,
      data: {
        ...current.data,
        cells: [['Stale competing heading', 'Collaborator update'], ['Row 1', 'Value']],
        cellRevisions: { '0:1': { counter: 2, actor: 'peer-tab' } },
      },
    }]);
  });
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'editable_table');
    return [widget?.data.cells[0]?.[0], widget?.data.cells[0]?.[1]];
  })).toEqual(['Edited heading', 'Collaborator update']);
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const current = board.getStrokes().find((stroke) => stroke.widgetType === 'editable_table');
    board.applyRemoteStrokesUpdate([{
      ...current,
      data: {
        ...current.data,
        cells: [['Remote heading', 'Collaborator update'], ['Row 1', 'Value']],
        cellRevisions: { '0:0': { counter: 99, actor: 'peer-tab' } },
      },
    }]);
  });
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'editable_table');
    return widget?.data.cells[0]?.[0];
  })).toBe('Remote heading');

  await page.evaluate(() => window.BooCanvasOverlay.insertInteractiveWidget('number_line'));
  const numberLine = page.locator('.boo-widget-number_line');
  await numberLine.locator('.boo-nl-set-range').click();
  await numberLine.locator('.boo-nl-set-range').click();
  await numberLine.locator('.boo-nl-canvas').click({ position: { x: 36, y: 30 } });
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'number_line');
    return widget?.data.points.at(-1)?.val;
  })).toBe(0);

  await page.evaluate(() => window.BooCanvasOverlay.insertInteractiveWidget('coordinate_plane'));
  const plane = page.locator('.boo-widget-coordinate-plane');
  await expect(plane.getByRole('spinbutton', { name: 'x max' })).toBeVisible();
  await plane.getByRole('spinbutton', { name: 'x max' }).fill('12');
  await plane.getByRole('spinbutton', { name: 'x max' }).press('Tab');
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'coordinate_plane');
    return widget?.data.xRange[1];
  })).toBe(12);
  await plane.locator('.boo-education-math-canvas').click({ position: { x: 190, y: 120 } });
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'coordinate_plane');
    return widget?.data.points.length;
  })).toBe(1);

  await page.evaluate(() => window.BooCanvasOverlay.insertInteractiveWidget('trigonometry_circle'));
  const circle = page.locator('.boo-widget-trigonometry-circle');
  const angleSlider = circle.locator('input[type="range"]');
  await angleSlider.focus();
  await angleSlider.press('ArrowRight');
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'trigonometry_circle');
    return widget?.data.angleDegrees;
  })).toBe(46);
  await circle.getByRole('button', { name: 'Радианы' }).click();
  await expect.poll(() => page.evaluate(() => {
    const widget = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.widgetType === 'trigonometry_circle');
    return widget?.data.angleUnit;
  })).toBe('degree');

  await page.evaluate(() => window.BooCanvasOverlay.setTool('ruler'));
  const ruler = page.locator('.boo-widget-ruler');
  expect(await page.evaluate(() => window.BooCanvasOverlay.updateSelectedProperties({ rotation: 30 }))).toBe(true);
  await expect(ruler.getByRole('button', { name: 'Провести линию по направлению линейки' })).toBeVisible();
  await expect(ruler.locator('.boo-instrument-length')).toHaveText('20 см');
  await ruler.getByRole('button', { name: 'Удлинить линейку на 1 см' }).click();
  await expect(ruler.locator('.boo-instrument-length')).toHaveText('21 см');
  await ruler.getByRole('button', { name: 'Провести линию по направлению линейки' }).click();
  await expect.poll(() => page.evaluate(() =>
    window.BooCanvasOverlay.getStrokes().filter((stroke) => stroke.instrumentSource === 'ruler').length
  )).toBe(1);
  await expect.poll(() => page.evaluate(() => {
    const line = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.instrumentSource === 'ruler');
    return {
      rotated: Math.abs(line.points[1].y - line.points[0].y) > 1,
      lengthCm: line.measurementLengthCm,
    };
  })).toEqual({ rotated: true, lengthCm: 21 });

  await page.evaluate(() => window.BooCanvasOverlay.setTool('protractor'));
  const protractor = page.locator('.boo-widget-protractor');
  expect(await page.evaluate(() => window.BooCanvasOverlay.updateSelectedProperties({ rotation: 20 }))).toBe(true);
  const protractorSlider = protractor.locator('input[type="range"]');
  await protractorSlider.focus();
  await protractorSlider.press('ArrowRight');
  await protractor.getByRole('button', { name: 'Построить угол' }).click();
  await expect.poll(() => page.evaluate(() =>
    window.BooCanvasOverlay.getStrokes().filter((stroke) => stroke.instrumentSource === 'protractor').length
  )).toBe(2);
  await protractor.getByRole('button', { name: 'Измерить 2 линии' }).click();
  await expect(protractor.locator('.boo-instrument-status')).toContainText('Угол между направлениями');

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

