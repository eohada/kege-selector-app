import { expect, test } from '@playwright/test';
import path from 'node:path';

const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);

test('safe math parser evaluates school expressions and rejects executable syntax within caps', async ({ page }) => {
  await page.setContent('<!doctype html><html><body></body></html>');
  await page.addScriptTag({ path: asset('static/canvas-overlay/safe-math-expression.js') });

  const result = await page.evaluate(() => {
    const parser = (window as any).BooSafeMathExpression;
    (window as any).__mathParserPwned = false;
    const math = parser.parseMathExpression('2x + sqrt(4)');
    const bool = parser.parseBooleanExpression('A -> B');
    let executableRejected = false;
    let tokenCountRejected = false;
    let deepInputRejected = false;
    let astDepthRejected = false;
    let longInputRejected = false;
    try {
      parser.parseMathExpression('1);window.__mathParserPwned=true;(');
    } catch {
      executableRejected = true;
    }
    try {
      parser.parseMathExpression('x+'.repeat(64) + 'x');
    } catch {
      tokenCountRejected = true;
    }
    try {
      parser.parseMathExpression('('.repeat(20) + 'x' + ')'.repeat(20));
    } catch {
      deepInputRejected = true;
    }
    try {
      parser.parseMathExpression('x+'.repeat(16) + 'x');
    } catch {
      astDepthRejected = true;
    }
    try {
      parser.parseBooleanExpression('A'.repeat(257));
    } catch {
      longInputRejected = true;
    }
    return {
      validMath: parser.evaluateMathExpression(math, { x: 3 }),
      validImplication: parser.evaluateBooleanExpression(bool.ast, { A: true, B: false }),
      executableRejected,
      tokenCountRejected,
      deepInputRejected,
      astDepthRejected,
      longInputRejected,
      pwned: (window as any).__mathParserPwned,
    };
  });

  expect(result.validMath).toBe(8);
  expect(result.validImplication).toBe(false);
  expect(result.executableRejected).toBe(true);
  expect(result.tokenCountRejected).toBe(true);
  expect(result.deepInputRejected).toBe(true);
  expect(result.astDepthRejected).toBe(true);
  expect(result.longInputRejected).toBe(true);
  expect(result.pwned).toBe(false);
});

test('education widgets keep stored expressions inert and preserve graph edits and ranges', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 });
  await page.setContent('<!doctype html><html><head><style>body{margin:0}#target{position:absolute;left:40px;top:40px;width:900px;height:680px}</style></head><body><div id="target"></div></body></html>');
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/safe-math-expression.js') });
  await page.addScriptTag({ content: 'window.katex = { renderToString() { throw new Error(\"invalid test formula\"); } };' });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });

  await page.evaluate(() => {
    const board = (window as any).BooCanvasOverlay;
    board.setContext(9001, 'lesson', 101);
    board.setAllStrokes([
      {
        id: 'graph-safe-math',
        type: 'widget',
        widgetType: 'function_graph',
        page_id: 'page_1',
        points: [{ x: 60, y: 80 }, { x: 420, y: 330 }],
        data: { expr: '1);window.__graphPwned=true;(', xRange: [-6, 6], yRange: [-6, 6] },
      },
      {
        id: 'table-safe-math',
        type: 'widget',
        widgetType: 'truth_table',
        page_id: 'page_1',
        points: [{ x: 480, y: 80 }, { x: 840, y: 330 }],
        data: { formula: '<img id=\"table-pwn\" src=x onerror=\"window.__tablePwned=true\">' },
      },
      {
        id: 'latex-safe-render',
        type: 'math',
        page_id: 'page_1',
        points: [{ x: 60, y: 400 }, { x: 280, y: 460 }],
        latex: '</span><img id=\"latex-pwn\" src=x onerror=\"window.__latexPwned=true\">',
      },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setReadOnly(false);
    board.openIn(document.getElementById('target'));
  });

  const graphExpression = page.locator('.boo-widget-function-graph .boo-fg-expr');
  await expect(graphExpression).toHaveValue('1);window.__graphPwned=true;(');
  await expect(page.locator('.boo-widget-function-graph .boo-fg-status')).toContainText('разрешённые математические операции');
  await expect(page.locator('#table-pwn, #latex-pwn')).toHaveCount(0);
  expect(await page.evaluate(() => ({
    graph: (window as any).__graphPwned || false,
    table: (window as any).__tablePwned || false,
    latex: (window as any).__latexPwned || false,
  }))).toEqual({ graph: false, table: false, latex: false });

  await graphExpression.fill('sin(x) + 2');
  await page.locator('.boo-widget-function-graph .boo-fg-add').click();
  const secondFunction = page.locator('.boo-widget-function-graph .boo-fg-function-row input[type="text"]');
  await secondFunction.fill('1 / x');
  await page.locator('.boo-widget-function-graph .boo-fg-function-row input[type="color"]').fill('#e11d48');
  await expect(page.locator('.boo-widget-function-graph .boo-fg-status')).toHaveText('');
  await expect.poll(() => page.evaluate(() => {
    const graph = (window as any).BooCanvasOverlay.getStrokes().find((stroke: any) => stroke.id === 'graph-safe-math');
    return graph.data.functions;
  })).toEqual([
    { expr: 'sin(x) + 2', color: '#6366f1' },
    { expr: '1 / x', color: '#e11d48' },
  ]);
  const xMin = page.locator('.boo-widget-function-graph .boo-fg-x-min');
  await xMin.fill('-12');
  await xMin.press('Tab');
  const yMax = page.locator('.boo-widget-function-graph .boo-fg-y-max');
  await yMax.fill('12');
  await yMax.press('Tab');
  await expect.poll(() => page.evaluate(() => {
    const graph = (window as any).BooCanvasOverlay.getStrokes().find((stroke: any) => stroke.id === 'graph-safe-math');
    return { expr: graph.data.expr, xRange: graph.data.xRange, yRange: graph.data.yRange, functions: graph.data.functions };
  })).toEqual({
    expr: 'sin(x) + 2', xRange: [-12, 6], yRange: [-6, 12],
    functions: [
      { expr: 'sin(x) + 2', color: '#6366f1' },
      { expr: '1 / x', color: '#e11d48' },
    ],
  });

  await page.evaluate(() => {
    const board = (window as any).BooCanvasOverlay;
    const snapshot = JSON.parse(JSON.stringify(board.getStrokes()));
    const pages = JSON.parse(JSON.stringify(board.getPages()));
    board.setAllStrokes(snapshot, pages, 'page_1');
  });
  await expect(page.locator('.boo-widget-function-graph .boo-fg-expr')).toHaveValue('sin(x) + 2');
  await expect(page.locator('.boo-widget-function-graph .boo-fg-function-row input[type="text"]')).toHaveValue('1 / x');
  await expect(page.locator('.boo-widget-function-graph .boo-fg-x-min')).toHaveValue('-12');
  await expect(page.locator('.boo-widget-function-graph .boo-fg-y-max')).toHaveValue('12');

  const truthInput = page.locator('.boo-widget-truth-table .boo-tt-formula-input');
  await truthInput.fill('A -> B');
  await expect(page.locator('.boo-widget-truth-table .boo-tt-f-cell')).toHaveText(['1', '1', '0', '1']);
});
