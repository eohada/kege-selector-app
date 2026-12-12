import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const adaptiveScript = readFileSync(resolve('static/canvas-overlay/adaptive-workspace.js'), 'utf8');
const adaptiveStyles = readFileSync(resolve('static/canvas-overlay/adaptive-workspace.css'), 'utf8');

async function mountAdaptiveWorkspace(page: Page) {
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.removeItem('boo_canvas_adaptive_workspace_v1'));
  await page.setContent(`<!doctype html><html><head><style>body{margin:0}#board-workspace-shell{position:relative;width:100vw;height:100vh}#whiteboard-canvas-viewport{position:absolute;inset:0}#whiteboard-canvas{width:100%;height:100%}</style></head><body><main id="board-workspace-shell"><div id="whiteboard-canvas-viewport"><canvas id="whiteboard-canvas"></canvas></div></main></body></html>`);
  await page.addStyleTag({ content: adaptiveStyles });
  await page.evaluate(() => {
    window.__adaptiveState = { tool: 'pen', camera: { offsetX: 0, offsetY: 0, scale: 1 } };
    window.BooCanvasOverlay = {
      getTool: () => window.__adaptiveState.tool,
      setTool: (tool) => { window.__adaptiveState.tool = tool; window.dispatchEvent(new CustomEvent('boo-canvas:tool-change')); },
      getPages: () => [], getFrames: () => [], getStrokes: () => [], getSelectedIds: () => [], getActivePageId: () => 'page_1',
      getCamera: () => window.__adaptiveState.camera,
      getViewportWorldBounds: () => ({ width: 900, height: 700, worldX: 0, worldY: 0, worldW: 900, worldH: 700, viewScale: 1 }),
      setCamera: () => {}, zoomIn: () => {}, zoomOut: () => {}, undo: () => {}, redo: () => {}, deleteSelected: () => {},
      isReadOnly: () => false, getObjectSchema: () => ({ properties: {} }), updateSelectedProperties: () => true,
      insertFrame: () => {}, getSnapMode: () => 'none', setSnapMode: () => {}, insertImageFile: () => {},
    };
  });
  await page.addScriptTag({ content: adaptiveScript });
}

test('adaptive profiles curate families and persist family order and visibility', async ({ page }) => {
  await mountAdaptiveWorkspace(page);
  const rail = page.locator('[data-region="families"]');
  await expect(rail.locator('[data-family-group]')).toHaveCount(10);
  const railBox = await rail.boundingBox();
  const viewport = page.viewportSize() || { width: 1440, height: 1000 };
  expect(railBox).not.toBeNull();
  expect(railBox.x).toBeGreaterThanOrEqual(0);
  expect(railBox.x + railBox.width).toBeLessThanOrEqual(viewport.width);

  await page.locator('[data-action="profile"]').click();
  await page.locator('[data-profile="math"]').click();
  await expect(rail.locator('[data-family-group="math"]')).toBeVisible();
  await expect(rail.locator('[data-family-group="images"]')).toHaveCount(0);
  await page.locator('[data-family-expand="math"]').click();
  await expect(page.locator('[data-region="family-menu"]')).toBeVisible();
  await page.locator('[data-region="family-menu"] [data-tool="ruler"]').click();
  expect(await page.evaluate(() => window.__adaptiveState.tool)).toBe('ruler');
  await page.locator('[data-family-activate="math"]').click();
  expect(await page.evaluate(() => window.__adaptiveState.tool)).toBe('ruler');

  await page.locator('[data-action="settings"]').click();
  const familyDialog = page.locator('[data-region="settings"]');
  const before = await rail.locator('[data-family-group]').evaluateAll((items) => items.map((item) => item.dataset.familyGroup));
  await familyDialog.locator('[data-family-move="math"][data-direction="-1"]').click();
  await familyDialog.locator('[data-family-id="organization"]').uncheck();
  const reordered = await rail.locator('[data-family-group]').evaluateAll((items) => items.map((item) => item.dataset.familyGroup));
  expect(reordered.indexOf('math')).toBe(before.indexOf('math') - 1);
  await expect(rail.locator('[data-family-group="organization"]')).toHaveCount(0);

  await page.evaluate(() => {
    window.BooAdaptiveWorkspace.destroy();
    document.getElementById('board-workspace-shell').innerHTML = '<div id="whiteboard-canvas-viewport"><canvas id="whiteboard-canvas"></canvas></div>';
  });
  await page.addScriptTag({ content: adaptiveScript });
  await expect(page.locator('[data-profile-label]')).toHaveText('Математика');
  await expect(rail.locator('[data-family-group="organization"]')).toHaveCount(0);
  const afterRemount = await rail.locator('[data-family-group]').evaluateAll((items) => items.map((item) => item.dataset.familyGroup));
  expect(afterRemount.indexOf('math')).toBe(reordered.indexOf('math'));
});

test('radial menu opens at the pointer and selects a tool by pointer direction and release', async ({ page }) => {
  await mountAdaptiveWorkspace(page);
  const viewport = page.viewportSize() || { width: 1440, height: 1000 };
  const anchor = { x: Math.round(viewport.width * 0.52), y: Math.round(viewport.height * 0.4) };
  await page.mouse.move(anchor.x, anchor.y);
  await page.keyboard.press('Control+Shift+K');
  const radial = page.locator('[data-region="radial"]');
  await expect(radial).toBeVisible();
  await expect(radial.locator('[data-tool]')).toHaveCount(8);
  const position = await radial.evaluate((element) => ({
    x: Number(element.dataset.centerX), y: Number(element.dataset.centerY),
    radius: parseFloat(element.querySelector('.bca-radial-items').style.getPropertyValue('--bca-radial-radius')),
  }));
  expect(position.x).toBeCloseTo(anchor.x, 0);
  expect(position.y).toBeCloseTo(anchor.y, 0);

  await page.mouse.down();
  await page.mouse.move(anchor.x, anchor.y - position.radius, { steps: 4 });
  await expect(radial.locator('[data-tool="select"]')).toHaveClass(/is-pointer-active/);
  await page.mouse.up();
  await expect(radial).toBeHidden();
  expect(await page.evaluate(() => window.__adaptiveState.tool)).toBe('select');
});

test('frame navigator lists named regions and navigates to the selected frame', async ({ page }) => {
  await mountAdaptiveWorkspace(page);
  await page.evaluate(() => {
    window.__adaptiveState.navigatedFrameId = '';
    window.BooCanvasOverlay.getFrames = () => [{ id: 'frame-theory', title: 'Теория', pageId: 'page_1' }];
    window.BooCanvasOverlay.getPages = () => [{ id: 'page_1', title: 'Страница 1' }];
    window.BooCanvasOverlay.navigateToFrame = (id) => { window.__adaptiveState.navigatedFrameId = id; return true; };
  });

  await page.locator('[data-family-expand="organization"]').click();
  await page.locator('[data-region="family-menu"] [data-tool="frame-navigator"]').click();
  const navigator = page.getByRole('dialog', { name: 'Навигация по фреймам' });
  await expect(navigator.getByRole('button', { name: 'Теория' })).toBeVisible();
  await navigator.getByRole('button', { name: 'Теория' }).click();
  expect(await page.evaluate(() => window.__adaptiveState.navigatedFrameId)).toBe('frame-theory');
});

test('focus canvas and theme changes preserve the active tool and board content', async ({ page }) => {
  await mountAdaptiveWorkspace(page);
  await page.evaluate(() => {
    window.__adaptiveState.tool = 'pencil';
    window.__adaptiveState.strokes = [{ id: 'existing-stroke' }];
    window.BooCanvasOverlay.getTool = () => window.__adaptiveState.tool;
    window.BooCanvasOverlay.getStrokes = () => window.__adaptiveState.strokes;
  });

  await page.keyboard.press('Control+Shift+f');
  await expect(page.locator('body')).toHaveClass(/bca-focus-canvas/);
  await expect(page.locator('.bca-focus-exit')).toBeVisible();
  expect(await page.evaluate(() => ({
    tool: window.BooCanvasOverlay.getTool(),
    strokes: window.BooCanvasOverlay.getStrokes().map((stroke) => stroke.id),
  }))).toEqual({ tool: 'pencil', strokes: ['existing-stroke'] });

  await page.keyboard.press('Control+Shift+f');
  await expect(page.locator('body')).not.toHaveClass(/bca-focus-canvas/);
  await page.locator('[data-action="theme"]').click();
  await expect(page.locator('.bca-layer')).toHaveAttribute('data-theme', 'dark');
  await expect(page.locator('body')).toHaveAttribute('data-bca-theme', 'dark');
  await page.locator('[data-action="theme"]').click();
  await expect(page.locator('.bca-layer')).toHaveAttribute('data-theme', 'light');
});
