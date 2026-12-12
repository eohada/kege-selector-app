import { expect, test } from '@playwright/test';
import path from 'node:path';

test('frames provide explicit membership, navigation, move, duplicate, delete and history semantics', async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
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

  const frame = await page.evaluate(() => window.BooCanvasOverlay.insertFrame({
    x: 100, y: 120, width: 640, height: 420, frameTitle: 'Теория',
  }));
  const independent = await page.evaluate(() => window.BooCanvasOverlay.insertTextObject('Самостоятельная заметка', { x: 420, y: 300 }));
  const child = await page.evaluate(() => window.BooCanvasOverlay.insertTextObject('Закон сохранения', { x: 280, y: 270 }));
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toContain(child.id);
  const header = await page.evaluate((point) => window.BooCanvasOverlay.worldToScreen(point.x + 14, point.y + 12), frame.points[0]);
  await page.keyboard.down('Shift');
  await page.mouse.click(header.x, header.y);
  await page.keyboard.up('Shift');
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toContain(child.id);
  await page.getByRole('button', { name: 'Добавить выделенные объекты во фрейм' }).click();
  await expect.poll(() => page.evaluate((id) => (
    window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === id)?.frameId
  ), child.id)).toBe(frame.id);
  expect(await page.evaluate((id) => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === id)?.frameId, independent.id)).toBeUndefined();

  const emptyPoint = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(980, 760));
  await page.mouse.click(emptyPoint.x, emptyPoint.y);
  const headerAfterClear = await page.evaluate((point) => window.BooCanvasOverlay.worldToScreen(point.x + 14, point.y + 12), frame.points[0]);
  await page.mouse.move(headerAfterClear.x, headerAfterClear.y);
  await page.mouse.down();
  await page.mouse.move(headerAfterClear.x + 70, headerAfterClear.y + 45, { steps: 3 });
  await page.mouse.up();
  await expect.poll(() => page.evaluate((ids) => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    return ids.map((id) => strokes.find((stroke) => stroke.id === id)?.points?.[0]?.x);
  }, [frame.id, child.id, independent.id])).toEqual([170, 350, 420]);

  const currentFrame = await page.evaluate((id) => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === id), frame.id);
  const selectedHeader = await page.evaluate((point) => window.BooCanvasOverlay.worldToScreen(point.x + 14, point.y + 12), currentFrame.points[0]);
  await page.mouse.click(selectedHeader.x, selectedHeader.y);
  await page.getByRole('button', { name: 'Удалить (Del)' }).click();
  await expect.poll(() => page.evaluate((id) => {
    const stroke = window.BooCanvasOverlay.getStrokes().find((item) => item.id === id);
    return { exists: Boolean(stroke), frameId: stroke?.frameId };
  }, child.id)).toEqual({ exists: true, frameId: undefined });
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  await expect.poll(() => page.evaluate((ids) => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    const restoredFrame = strokes.find((stroke) => stroke.role === 'frame');
    const restoredChild = strokes.find((stroke) => stroke.id === ids.child);
    return Boolean(restoredFrame && restoredChild?.frameId === restoredFrame.id);
  }, { frame: frame.id, child: child.id })).toBe(true);

  const restoredFrame = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.role === 'frame'));
  const restoredHeader = await page.evaluate((point) => window.BooCanvasOverlay.worldToScreen(point.x + 14, point.y + 12), restoredFrame.points[0]);
  await page.mouse.click(restoredHeader.x, restoredHeader.y);
  await page.getByRole('button', { name: 'Дублировать (Ctrl+D)' }).click();
  await expect.poll(() => page.evaluate((frameId) => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    const frames = strokes.filter((stroke) => stroke.role === 'frame');
    const members = strokes.filter((stroke) => stroke.frameId);
    return { frames: frames.length, members: members.length, linkedToCopies: members.every((member) => frames.some((item) => item.id === member.frameId)) };
  }, frame.id)).toEqual({ frames: 2, members: 2, linkedToCopies: true });
  expect(await page.evaluate((id) => window.BooCanvasOverlay.navigateToFrame(id), restoredFrame.id)).toBe(true);
  expect(await page.evaluate(() => window.BooCanvasOverlay.getCamera().scale)).toBeGreaterThan(1);
});
