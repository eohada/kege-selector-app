import { expect, test } from '@playwright/test';

const lessonId = process.env.BOOSTUDY_E2E_R_A051_LESSON_ID;
const storageState = process.env.BOOSTUDY_E2E_R_A051_STORAGE_STATE;

test.describe('R-A05.1 lesson-room keyboard routing', () => {
  test.skip(
    !lessonId || !storageState,
    'Set BOOSTUDY_E2E_R_A051_LESSON_ID and BOOSTUDY_E2E_R_A051_STORAGE_STATE for an isolated, authenticated QA lesson.',
  );
  test.use({ storageState: storageState || undefined });

  test('keeps canvas shortcuts and dock activation in the intended context', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop-chromium', 'Keyboard interaction regression runs on desktop Chromium.');

    await page.goto(`/lesson/${lessonId}/room`, { waitUntil: 'domcontentloaded' });
    const room = page.locator('#lesson-theory-os');
    await expect(room).toHaveAttribute('data-role', 'teacher', { timeout: 15_000 });
    await expect.poll(() => page.evaluate(() => Boolean((window as any).lessonRoomKeyboard))).toBe(true);

    const pen = page.locator('#boo-tb-pen');
    await expect(pen).toBeVisible();
    await pen.focus();
    await page.keyboard.press('Space');
    await expect(page.locator('.boo-canvas-brush-menu')).toBeHidden();

    const dock = page.locator('#dock-icon-code-window').first();
    await expect(dock).toBeVisible();
    await dock.evaluate((node) => {
      (window as any).__a051DockClicks = 0;
      node.addEventListener('click', () => ((window as any).__a051DockClicks += 1), true);
    });
    await dock.focus();
    await page.keyboard.down('Space');
    await page.waitForTimeout(900);
    await page.keyboard.up('Space');
    await expect.poll(() => page.evaluate(() => (window as any).__a051DockClicks)).toBe(1);

    const editor = page.locator('#code-editor-textarea');
    if (!(await editor.isVisible())) await dock.click();
    await expect(editor).toBeVisible();
    const originalCode = await editor.inputValue();
    const undoCalls = await page.evaluate(() => {
      const overlay = (window as any).BooCanvasOverlay;
      (window as any).__a051UndoOriginal = overlay.undo;
      (window as any).__a051UndoCalls = 0;
      overlay.undo = () => { (window as any).__a051UndoCalls += 1; };
      return true;
    });
    expect(undoCalls).toBe(true);

    try {
      await editor.fill('alpha');
      await editor.focus();
      await expect(editor).toHaveValue('alpha');
      await page.evaluate(() => (window as any).BooCanvasOverlay.setTool('select'));
      const viewport = page.locator('#whiteboard-canvas-viewport');
      const box = await viewport.boundingBox();
      if (!box) throw new Error('Whiteboard viewport is not visible.');
      await page.mouse.click(box.x + box.width * 0.9, box.y + box.height * 0.4);
      await expect.poll(() => page.evaluate(() => (window as any).lessonRoomKeyboard.getContext())).toBe('board');
      await expect.poll(() => page.evaluate(() => document.activeElement?.id)).toBe('code-editor-textarea');
      await page.keyboard.press('Control+z');
      await expect(editor).toHaveValue('alpha');
      await expect.poll(() => page.evaluate(() => (window as any).__a051UndoCalls)).toBe(1);

      await editor.click();
      await expect.poll(() => page.evaluate(() => (window as any).lessonRoomKeyboard.getContext())).toBe('code');
      await page.keyboard.press('Control+z');
      await expect.poll(() => page.evaluate(() => (window as any).__a051UndoCalls)).toBe(1);
    } finally {
      await editor.fill(originalCode);
      await page.evaluate(() => {
        const overlay = (window as any).BooCanvasOverlay;
        if ((window as any).__a051UndoOriginal) overlay.undo = (window as any).__a051UndoOriginal;
      });
    }
  });
});
