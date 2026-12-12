import { expect, test } from '@playwright/test';
import path from 'node:path';

const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);

async function mountCanvas(page: import('@playwright/test').Page) {
  await page.setViewportSize({ width: 1100, height: 760 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 80px; top: 50px; width: 800px; height: 600px; }
  </style></head><body><div id="target"></div></body></html>`);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-pro-tools.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.setAllStrokes([
      {
        id: 'photo-link-test', page_id: 'page_1', type: 'image',
        src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120"><rect width="200" height="120" fill="#dbeafe"/></svg>')}`,
        points: [{ x: 180, y: 140 }, { x: 380, y: 260 }], rotation: 0, crop: { x: 0, y: 0, width: 1, height: 1 },
      },
      { id: 'photo-text-note', page_id: 'page_1', type: 'text', text: 'Связанная подпись', fontSize: 22, color: '#102030', points: [{ x: 230, y: 175 }] },
      { id: 'photo-pencil-mark', page_id: 'page_1', type: 'stroke', width: 4, color: '#dc2626', points: [{ x: 310, y: 215 }, { x: 335, y: 225 }, { x: 350, y: 240 }] },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setReadOnly(false);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setTool('select');
    await new Promise((resolve) => setTimeout(resolve, 40));
  });
}

async function clickWorld(page: import('@playwright/test').Page, x: number, y: number, modifiers: Array<'Alt' | 'Control' | 'ControlOrMeta' | 'Meta' | 'Shift'> = []) {
  const point = await page.evaluate(({ worldX, worldY }) => window.BooCanvasOverlay.worldToScreen(worldX, worldY), { worldX: x, worldY: y });
  await page.mouse.click(point.x, point.y, { modifiers });
}

async function selectPhotoAndAnnotations(page: import('@playwright/test').Page) {
  const start = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(150, 110));
  const end = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(400, 280));
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(end.x, end.y, { steps: 4 });
  await page.mouse.up();
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds().length)).toBe(3);
}

test('photo annotations attach explicitly, follow transformations, detach, undo, and serialize without image blobs', async ({ page }) => {
  await mountCanvas(page);

  const initial = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const photo = board.getStrokes().find((stroke) => stroke.id === 'photo-link-test');
    return {
      imageAttachment: board.getStrokes().find((stroke) => stroke.id === 'photo-text-note')?.imageAttachment || null,
      photo: photo?.points.map((point) => ({ x: point.x, y: point.y })),
    };
  });
  expect(initial.imageAttachment).toBeNull();

  await selectPhotoAndAnnotations(page);
  await expect(page.locator('.boo-canvas-pro-trigger')).toBeVisible();
  await page.evaluate(() => {
    const updates: Array<Array<Record<string, unknown>>> = [];
    window.__imageAnnotationUpdates = updates;
    window.BooCanvasOverlay.setRealtimeSync({ onStrokesUpdate: (strokes: Array<Record<string, unknown>>) => updates.push(strokes) });
  });
  await page.locator('.boo-canvas-pro-trigger').click();
  await page.getByRole('tab', { name: 'Объекты' }).click();
  await page.getByRole('button', { name: 'Привязать к фото' }).click();
  await page.locator('.boo-canvas-pro-close').click();

  const attached = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    return board.getStrokes().filter((stroke) => stroke.id === 'photo-text-note' || stroke.id === 'photo-pencil-mark')
      .map((stroke) => ({ id: stroke.id, imageAttachment: stroke.imageAttachment }));
  });
  expect(attached).toHaveLength(2);
  attached.forEach((item) => {
    expect(item.imageAttachment.imageId).toBe('photo-link-test');
    expect(item.imageAttachment.points.length).toBeGreaterThan(0);
  });
  expect(await page.evaluate(() => JSON.parse(JSON.stringify(window.BooCanvasOverlay.getStrokes())).find((stroke) => stroke.id === 'photo-text-note').imageAttachment.imageId)).toBe('photo-link-test');
  const attachmentUpdate = await page.evaluate(() => window.BooCanvasOverlay.attachSelectedAnnotationsToImage('photo-link-test'));
  expect(attachmentUpdate).toBe(false); // The UI-created relation is already attached.

  await page.keyboard.press('Escape');
  const photoHandle = await page.evaluate(() => {
    const photo = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-link-test');
    return { x: photo.points[0].x + (photo.points[1].x - photo.points[0].x) * 0.08, y: photo.points[0].y + (photo.points[1].y - photo.points[0].y) * 0.08 };
  });
  await clickWorld(page, photoHandle.x, photoHandle.y);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toEqual(['photo-link-test']);
  const beforeMove = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const photo = board.getStrokes().find((stroke) => stroke.id === 'photo-link-test');
    const text = board.getStrokes().find((stroke) => stroke.id === 'photo-text-note');
    return { photo: photo.points.map((point) => ({ x: point.x, y: point.y })), text: { ...text.points[0] }, link: JSON.stringify(text.imageAttachment) };
  });
  const start = await page.evaluate(({ x, y }) => window.BooCanvasOverlay.worldToScreen(x, y), photoHandle);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 45, start.y + 32, { steps: 4 });
  await page.mouse.up();
  const afterMove = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const photo = board.getStrokes().find((stroke) => stroke.id === 'photo-link-test');
    const text = board.getStrokes().find((stroke) => stroke.id === 'photo-text-note');
    return { photo: photo.points.map((point) => ({ x: point.x, y: point.y })), text: { ...text.points[0] }, link: JSON.stringify(text.imageAttachment) };
  });
  expect(afterMove.photo[0].x - beforeMove.photo[0].x).toBeCloseTo(45, 0);
  expect(afterMove.photo[0].y - beforeMove.photo[0].y).toBeCloseTo(32, 0);
  expect(afterMove.text.x - beforeMove.text.x).toBeCloseTo(45, 0);
  expect(afterMove.text.y - beforeMove.text.y).toBeCloseTo(32, 0);
  expect(afterMove.link).toBe(beforeMove.link);

  const attachmentBeforeTransform = await page.evaluate(() => JSON.stringify(window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment));
  expect(await page.evaluate(() => window.BooCanvasOverlay.updateSelectedProperties({ rotation: 28 }))).toBe(true);
  expect(await page.evaluate(() => window.BooCanvasOverlay.updateSelectedProperties({ crop: { x: 0.1, y: 0.05, width: 0.8, height: 0.9 } }))).toBe(true);
  const attachmentAfterTransform = await page.evaluate(() => JSON.stringify(window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment));
  expect(attachmentAfterTransform).toBe(attachmentBeforeTransform);

  const resizeHandle = await page.locator('.boo-canvas-selection-box .handle-br').boundingBox();
  expect(resizeHandle).not.toBeNull();
  if (!resizeHandle) throw new Error('Resize handle was not rendered');
  await page.mouse.move(resizeHandle.x + resizeHandle.width / 2, resizeHandle.y + resizeHandle.height / 2);
  await page.mouse.down();
  await page.mouse.move(resizeHandle.x + resizeHandle.width / 2 + 34, resizeHandle.y + resizeHandle.height / 2 + 24, { steps: 4 });
  await page.mouse.up();
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment.points[0].u)).toBeCloseTo(JSON.parse(attachmentBeforeTransform).points[0].u, 8);

  await page.evaluate(() => window.BooCanvasOverlay.detachSelectedAnnotationsFromImages());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment || null)).toBeNull();
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment?.imageId)).toBe('photo-link-test');
  await page.evaluate(() => window.BooCanvasOverlay.redo());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-text-note').imageAttachment || null)).toBeNull();

  const updatePayloads = await page.evaluate(() => window.__imageAnnotationUpdates);
  expect(updatePayloads.flat().some((stroke) => stroke.id === 'photo-text-note' && stroke.imageAttachment?.imageId === 'photo-link-test')).toBe(true);
  expect(updatePayloads.flat().every((stroke) => !('src' in stroke))).toBe(true);
});

test('duplicating an image with its attached drawing keeps a fresh photo reference; annotation-only copy detaches', async ({ page }) => {
  await mountCanvas(page);
  await selectPhotoAndAnnotations(page);
  const attached = await page.evaluate(() => window.BooCanvasOverlay.attachSelectedAnnotationsToImage('photo-link-test'));
  expect(attached).toBe(true);

  await page.evaluate(() => window.BooCanvasOverlay.duplicateSelected());
  const duplicated = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const selected = new Set(board.getSelectedIds());
    return board.getStrokes().filter((stroke) => selected.has(stroke.id)).map((stroke) => ({ id: stroke.id, type: stroke.type, imageId: stroke.imageAttachment?.imageId || null }));
  });
  const duplicatePhoto = duplicated.find((stroke) => stroke.type === 'image');
  const duplicateAnnotations = duplicated.filter((stroke) => stroke.type !== 'image');
  expect(duplicatePhoto).toBeTruthy();
  expect(duplicatePhoto?.id).not.toBe('photo-link-test');
  expect(duplicateAnnotations.length).toBe(2);
  duplicateAnnotations.forEach((stroke) => expect(stroke.imageId).toBe(duplicatePhoto?.id));

  await page.evaluate(() => window.BooCanvasOverlay.undo());
  expect(await page.evaluate((ids) => window.BooCanvasOverlay.getStrokes().some((stroke) => ids.includes(stroke.id)), duplicated.map((stroke) => stroke.id))).toBe(false);

  await page.evaluate(() => window.BooCanvasOverlay.setTool('select'));
  const linkedText = await page.evaluate(() => {
    const stroke = window.BooCanvasOverlay.getStrokes().find((item) => item.id === 'photo-text-note');
    return { x: stroke.points[0].x, y: stroke.points[0].y };
  });
  await clickWorld(page, linkedText.x, linkedText.y);
  await page.evaluate(() => window.BooCanvasOverlay.duplicateSelected());
  const annotationCopy = await page.evaluate(() => {
    const selected = new Set(window.BooCanvasOverlay.getSelectedIds());
    return window.BooCanvasOverlay.getStrokes().find((stroke) => selected.has(stroke.id));
  });
  expect(annotationCopy.type).toBe('text');
  expect(annotationCopy.imageAttachment || null).toBeNull();

  await page.keyboard.press('Escape');
  const photoHandle = await page.evaluate(() => {
    const photo = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'photo-link-test');
    return { x: photo.points[0].x + (photo.points[1].x - photo.points[0].x) * 0.08, y: photo.points[0].y + (photo.points[1].y - photo.points[0].y) * 0.08 };
  });
  await clickWorld(page, photoHandle.x, photoHandle.y);
  await page.evaluate(() => window.BooCanvasOverlay.deleteSelected());
  const afterDelete = await page.evaluate(() => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    return {
      hasPhoto: strokes.some((stroke) => stroke.id === 'photo-link-test'),
      links: strokes.filter((stroke) => ['photo-text-note', 'photo-pencil-mark'].includes(stroke.id)).map((stroke) => stroke.imageAttachment || null),
    };
  });
  expect(afterDelete.hasPhoto).toBe(false);
  expect(afterDelete.links).toEqual([null, null]);
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  const afterUndoDelete = await page.evaluate(() => {
    const strokes = window.BooCanvasOverlay.getStrokes();
    const photo = strokes.find((stroke) => stroke.type === 'image');
    const annotations = strokes.filter((stroke) => ['photo-text-note', 'photo-pencil-mark'].includes(stroke.id));
    return { photoId: photo?.id, attachedIds: annotations.map((stroke) => stroke.imageAttachment?.imageId || null) };
  });
  expect(afterUndoDelete.photoId).toBeTruthy();
  expect(afterUndoDelete.photoId).not.toBe('photo-link-test');
  expect(afterUndoDelete.attachedIds).toEqual([afterUndoDelete.photoId, afterUndoDelete.photoId]);
});
