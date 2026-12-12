import { expect, test } from '@playwright/test';
import path from 'node:path';

test('undo history stays with its actor and preserves a collaborator update', async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
  await page.setContent('<!doctype html><html><head></head><body style="margin:0"><div id="target" style="width:100vw;height:100vh"></div></body></html>');

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.setUserId('teacher-A');
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const teacherShape = await page.evaluate(() => window.BooCanvasOverlay.insertShape('rectangle', {
    x: 120, y: 120, width: 180, height: 100,
  }));
  expect(await page.evaluate(() => window.BooCanvasOverlay.updateSelectedProperties({ color: '#e11d48' }))).toBe(true);

  const studentShape = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setUserId('student-B');
    return board.insertShape('circle', { x: 420, y: 220, width: 100, height: 100 });
  });
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  await expect.poll(() => page.evaluate((ids) => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    return {
      studentShapeExists: strokes.some((stroke) => stroke.id === ids.student),
      teacherColor: strokes.find((stroke) => stroke.id === ids.teacher)?.color,
    };
  }, { student: studentShape.id, teacher: teacherShape.id })).toEqual({ studentShapeExists: false, teacherColor: '#e11d48' });

  await page.evaluate((id) => {
    const board = window.BooCanvasOverlay;
    board.setUserId('teacher-A');
    const current = board.getStrokes().find((stroke) => stroke.id === id);
    board.applyRemoteStrokesUpdate([{ ...current, color: '#059669' }]);
    board.undo();
  }, teacherShape.id);
  await expect.poll(() => page.evaluate((id) => (
    window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === id)?.color
  ), teacherShape.id)).toBe('#059669');
});

test('group keyboard commands group and ungroup selected objects', async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
  await page.setContent('<!doctype html><html><head></head><body style="margin:0"><div id="target" style="width:100vw;height:100vh"></div></body></html>');
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.setUserId('teacher-A');
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    await new Promise((resolve) => setTimeout(resolve, 50));
    board.insertShape('rectangle', { x: 120, y: 120, width: 180, height: 100 });
    board.insertShape('circle', { x: 420, y: 220, width: 100, height: 100 });
  });

  await page.keyboard.press('Control+a');
  await page.keyboard.press('Control+g');
  await expect.poll(() => page.evaluate(() => {
    const groupIds = window.BooCanvasOverlay.getStrokes().map((stroke) => stroke.groupId);
    return groupIds.length === 2 && Boolean(groupIds[0]) && groupIds[0] === groupIds[1];
  })).toBe(true);
  await page.keyboard.press('Control+Shift+g');
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getStrokes().every((stroke) => !stroke.groupId))).toBe(true);
});
