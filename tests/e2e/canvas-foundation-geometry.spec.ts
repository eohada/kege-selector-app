import { expect, test } from '@playwright/test';
import path from 'node:path';

test('canvas coordinate transforms and rotated image geometry stay aligned', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 800 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; height: 1800px; }
      #target { position: absolute; left: 100px; top: 500px; width: 600px; height: 400px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });

  const transforms = await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    await new Promise((resolve) => setTimeout(resolve, 50));

    board.setCamera(33, -17, 1.25);
    const world = { x: 301.25, y: 189.75 };
    const client = board.worldToScreen(world.x, world.y);
    const roundTrip = board.screenToWorld(client.x, client.y);
    const viewport = board.worldToViewport(world.x, world.y);
    const rect = document.getElementById('target').getBoundingClientRect();
    return { world, client, roundTrip, viewport, rect: { left: rect.left, top: rect.top } };
  });

  expect(transforms.roundTrip.x).toBeCloseTo(transforms.world.x, 8);
  expect(transforms.roundTrip.y).toBeCloseTo(transforms.world.y, 8);
  expect(transforms.client.x - transforms.rect.left).toBeCloseTo(transforms.viewport.x, 8);
  expect(transforms.client.y - transforms.rect.top).toBeCloseTo(transforms.viewport.y, 8);

  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setCamera(0, 0, 1);
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#e11d48"/></svg>';
    const src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    const angle = Math.PI / 6;
    const cosine = Math.cos(angle);
    const sine = Math.sin(angle);
    const rotateCorner = (x: number, y: number) => ({
      x: 300 + x * cosine - y * sine,
      y: 200 + x * sine + y * cosine,
    });
    board.setAllStrokes([{
      id: 'rotated-photo',
      page_id: 'page_1',
      type: 'image',
      src,
      rotation: 30,
      points: [rotateCorner(-100, -50), rotateCorner(100, 50)],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
  });

  const canvas = page.locator('.boo-canvas-overlay canvas').first();
  await page.waitForFunction(() => {
    const canvasElement = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    if (!canvasElement) return false;
    const context = canvasElement.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    return Boolean(context && context.getImageData(Math.round(300 * ratio), Math.round(150 * ratio), 1, 1).data[3] > 0);
  });
  const alpha = await canvas.evaluate((element) => {
    const context = (element as HTMLCanvasElement).getContext('2d');
    if (!context) throw new Error('Canvas context unavailable');
    const ratio = window.devicePixelRatio || 1;
    return {
      inside: context.getImageData(Math.round(300 * ratio), Math.round(150 * ratio), 1, 1).data[3],
      outside: context.getImageData(Math.round(195 * ratio), Math.round(110 * ratio), 1, 1).data[3],
    };
  });
  expect(alpha.inside).toBeGreaterThan(0);
  expect(alpha.outside).toBe(0);

  await page.evaluate(() => window.scrollTo(0, 200));
  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 195, target.y + 110);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toEqual([]);
  await page.mouse.click(target.x + 300, target.y + 150);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toEqual(['rotated-photo']);

  await page.mouse.move(target.x + 300, target.y + 200);
  await page.mouse.down();
  await page.mouse.move(target.x + 1100, target.y + 200, { steps: 8 });
  await page.mouse.up();
  await page.evaluate(() => window.BooCanvasOverlay.setCamera(-800, 0, 1));
  await page.waitForFunction(() => {
    const canvasElement = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvasElement?.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    return Boolean(context && context.getImageData(Math.round(300 * ratio), Math.round(200 * ratio), 1, 1).data[3] > 0);
  });
  await page.evaluate(() => window.BooCanvasOverlay.setCamera(-3200, 0, 4));
  await page.waitForFunction(() => {
    const canvasElement = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvasElement?.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    return Boolean(context && context.getImageData(Math.round(300 * ratio), Math.round(200 * ratio), 1, 1).data[3] > 0);
  });
});

test('WB-13 live drawing previews on pages 2+ in both directions before pointerup', async ({ browser }) => {
  const teacher = await browser.newPage({ viewport: { width: 1100, height: 760 } });
  const student = await browser.newPage({ viewport: { width: 920, height: 700 } });
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  const html = `<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 80px; top: 50px; width: 700px; height: 520px; }
  </style></head><body><div id="target"></div></body></html>`;

  async function mount(client: typeof teacher, userId: number) {
    await client.setContent(html);
    await client.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
    await client.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
    await client.evaluate((uid) => {
      const board = window.BooCanvasOverlay;
      board.setContext(878, 'lesson', uid);
      board.setAllStrokes([], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
      if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
      board.setReadOnly(false);
      board.setTool('pen');
    }, userId);
  }

  async function installRelay(sender: typeof teacher, receiver: typeof teacher) {
    await sender.exposeFunction('__relayCanvasEvent', async (kind: string, value: any) => {
      await receiver.evaluate(({ eventKind, eventValue }) => {
        const board = window.BooCanvasOverlay;
        if (eventKind === 'live') {
          const { phase, payload } = eventValue;
          const stroke = payload.stroke || (payload.id ? payload : null);
          board.applyRemoteStrokeLive({
            ...payload,
            phase,
            stroke_id: payload.stroke_id || stroke?.id,
            page_id: payload.page_id || stroke?.page_id,
            stroke,
          });
        } else if (eventKind === 'commit') {
          board.applyRemoteStrokeCommit(eventValue);
        } else if (eventKind === 'page_create') {
          board.remoteAddPage(eventValue);
        } else if (eventKind === 'page_switch') {
          board.remoteSwitchPage(eventValue);
        }
      }, { eventKind: kind, eventValue: value });
    });
  }

  async function drawAndCheckLive(writer: typeof teacher, observer: typeof teacher) {
    const target = await writer.locator('#target').boundingBox();
    if (!target) throw new Error('Canvas target is not visible');
    const x1 = target.x + 120;
    const x2 = target.x + 320;
    const y = target.y + 180;
    await writer.mouse.move(x1, y);
    await writer.mouse.down();
    await writer.mouse.move(x2, y, { steps: 6 });

    const hasVisiblePixel = async (client: typeof teacher) => client.evaluate(() => {
      const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
      const context = canvas?.getContext('2d');
      if (!context) return false;
      const ratio = window.devicePixelRatio || 1;
      return context.getImageData(Math.round(220 * ratio), Math.round(180 * ratio), 1, 1).data[3] > 0;
    });
    await expect.poll(() => hasVisiblePixel(writer)).toBe(true);
    await expect.poll(() => hasVisiblePixel(observer)).toBe(true);
    await writer.mouse.up();
  }

  try {
    await mount(teacher, 101);
    await mount(student, 202);
    await installRelay(teacher, student);
    await installRelay(student, teacher);
    await teacher.evaluate(() => {
      window.BooCanvasOverlay.setRealtimeSync({
        onStrokeLive: (phase, payload) => (window as any).__relayCanvasEvent('live', { phase, payload }),
        onStrokeCommit: (stroke) => (window as any).__relayCanvasEvent('commit', stroke),
        onPageCreate: (page) => (window as any).__relayCanvasEvent('page_create', page),
        onPageSwitch: (pageId) => (window as any).__relayCanvasEvent('page_switch', pageId),
      });
    });
    await student.evaluate(() => {
      window.BooCanvasOverlay.setRealtimeSync({
        onStrokeLive: (phase, payload) => (window as any).__relayCanvasEvent('live', { phase, payload }),
        onStrokeCommit: (stroke) => (window as any).__relayCanvasEvent('commit', stroke),
        onPageCreate: (page) => (window as any).__relayCanvasEvent('page_create', page),
        onPageSwitch: (pageId) => (window as any).__relayCanvasEvent('page_switch', pageId),
      });
    });

    for (let pageNumber = 2; pageNumber <= 4; pageNumber += 1) {
      await teacher.locator('.boo-canvas-pages-bar .boo-page-btn').first().click();
      await expect(teacher.locator('.boo-page-tab')).toHaveCount(pageNumber);
      await expect(student.locator('.boo-page-tab')).toHaveCount(pageNumber);
      const teacherPageId = await teacher.evaluate(() => window.BooCanvasOverlay.getActivePageId());
      await expect.poll(() => student.evaluate(() => window.BooCanvasOverlay.getActivePageId())).toBe(teacherPageId);

      const writer = pageNumber === 3 ? student : teacher;
      const observer = pageNumber === 3 ? teacher : student;
      await drawAndCheckLive(writer, observer);
    }
  } finally {
    await teacher.close();
    await student.close();
  }
});

test('student viewport bounds project through the teacher viewport and camera', async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 80px; top: 60px; width: 360px; height: 640px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  const projection = await page.evaluate(async () => {
    const target = document.getElementById('target');
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(target)) throw new Error('Canvas failed to open');
    board.setCamera(24, -36, 1.6);
    const student = board.getViewportWorldBounds();
    target.style.width = '1080px';
    target.style.height = '700px';
    window.dispatchEvent(new Event('resize'));
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    board.setCamera(-90, 43, 0.75);
    const actual = board.worldRectToViewport(student.worldX, student.worldY, student.worldW, student.worldH);
    const teacher = board.getViewportWorldBounds();
    return {
      actual,
      expected: {
        screenX: teacher.width / 2 + (student.worldX - teacher.width / 2) * 0.75 - 90,
        screenY: teacher.height / 2 + (student.worldY - teacher.height / 2) * 0.75 + 43,
        screenW: student.worldW * 0.75,
        screenH: student.worldH * 0.75,
      },
    };
  });

  expect(projection.actual.screenX).toBeCloseTo(projection.expected.screenX, 5);
  expect(projection.actual.screenY).toBeCloseTo(projection.expected.screenY, 5);
  expect(projection.actual.screenW).toBeCloseTo(projection.expected.screenW, 5);
  expect(projection.actual.screenH).toBeCloseTo(projection.expected.screenH, 5);
});

test('a transient image load failure is retried and the photo becomes visible', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#e11d48"/></svg>';
  const src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  await page.evaluate((imageSrc) => {
    const NativeImage = window.Image;
    const srcDescriptor = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
    let failedFirstLoad = false;
    (window as any).__imageLoadAttempts = 0;
    (window as any).Image = function () {
      const image = new NativeImage();
      Object.defineProperty(image, 'src', {
        configurable: true,
        get: () => srcDescriptor?.get?.call(image),
        set: (value) => {
          if (String(value) === imageSrc) {
            (window as any).__imageLoadAttempts += 1;
            if (!failedFirstLoad) {
              failedFirstLoad = true;
              srcDescriptor?.set?.call(image, 'data:image/png;base64,not-an-image');
              return;
            }
          }
          srcDescriptor?.set?.call(image, String(value));
        },
      });
      return image;
    };
  }, src);
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate((imageSrc) => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setCamera(0, 0, 1);
    board.setAllStrokes([{
      id: 'transient-photo',
      page_id: 'page_1',
      type: 'image',
      src: imageSrc,
      points: [{ x: 100, y: 100 }, { x: 200, y: 200 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
  }, src);

  await page.waitForFunction(() => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvas?.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    return Boolean(context
      && (window as any).__imageLoadAttempts >= 2
      && context.getImageData(Math.round(150 * ratio), Math.round(150 * ratio), 1, 1).data[3] > 0);
  }, { timeout: 5000 });
});

test('repeated image failures emit throttled diagnostics without exposing image URLs', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.route('https://qa-canvas.test/fails.png', (route) => route.fulfill({ status: 503, body: 'unavailable' }));
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const diagnostics: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'warning' && message.text().includes('Canvas image failed repeatedly')) {
      diagnostics.push(message.text());
    }
  });
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setAllStrokes([{
      id: 'diagnostic-photo', page_id: 'page_1', type: 'image',
      src: 'https://qa-canvas.test/fails.png',
      points: [{ x: 100, y: 100 }, { x: 240, y: 220 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
  });

  await expect.poll(() => diagnostics.length, { timeout: 9000 }).toBe(1);
  expect(diagnostics[0]).not.toContain('qa-canvas.test');
});

test('canvas strokes, shapes, and notes remain visible at maximum zoom', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([
      {
        id: 'zoom-stroke',
        page_id: 'page_1',
        type: 'stroke',
        color: '#e11d48',
        width: 8,
        points: [{ x: 290, y: 250 }, { x: 310, y: 250 }],
      },
      {
        id: 'zoom-shape',
        page_id: 'page_1',
        type: 'shape',
        shape: 'rectangle',
        color: '#1d4ed8',
        width: 5,
        points: [{ x: 260, y: 210 }, { x: 340, y: 290 }],
      },
      {
        id: 'zoom-note',
        page_id: 'page_1',
        type: 'note',
        points: [{ x: 315, y: 265 }],
        width: 100,
        height: 70,
        text: 'Zoom test',
      },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setCamera(0, 0, 4);
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const visibleState = await page.evaluate(() => {
    const point = window.BooCanvasOverlay.worldToViewport(300, 250);
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const alpha = canvas?.getContext('2d')?.getImageData(
      Math.round(point.x * (window.devicePixelRatio || 1)),
      Math.round(point.y * (window.devicePixelRatio || 1)),
      1,
      1,
    ).data[3] || 0;
    const note = document.querySelector('[data-obj-id="zoom-note"]') as HTMLElement | null;
    const transform = note ? new DOMMatrixReadOnly(getComputedStyle(note).transform) : null;
    return { alpha, noteDisplay: note ? getComputedStyle(note).display : 'missing', noteScale: transform?.a || 0 };
  });
  expect(visibleState.alpha).toBeGreaterThan(0);
  expect(visibleState.noteDisplay).not.toBe('none');
  expect(visibleState.noteScale).toBeCloseTo(4);
});

test('airbrush preview grows while the pointer is still down', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setCamera(0, 0, 1);
    board.setTool('airbrush');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  const start = { x: target.x + 180, y: target.y + 250 };
  const end = { x: start.x + 180, y: start.y };
  expect(await page.evaluate(() => window.BooCanvasOverlay.getTool())).toBe('airbrush');
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(end.x, end.y, { steps: 12 });
  const liveStroke = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().map((stroke) => ({
    brush: stroke.brush,
    pointCount: stroke.points?.length || 0,
    cachePointCount: stroke._airbrushCacheState?.pointCount || 0,
  })));
  expect(liveStroke.at(-1)?.brush).toBe('airbrush');
  expect(liveStroke.at(-1)?.pointCount).toBeGreaterThan(1);
  expect(liveStroke.at(-1)?.cachePointCount).toBe(liveStroke.at(-1)?.pointCount);

  await expect.poll(() => page.evaluate(({ x, y }) => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return 0;
    const ratio = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const sampleX = Math.round((x - rect.left) * ratio);
    const sampleY = Math.round((y - rect.top) * ratio);
    const radius = Math.round(30 * ratio);
    const left = Math.max(0, sampleX - radius);
    const top = Math.max(0, sampleY - radius);
    const width = Math.min(canvas.width - left, radius * 2);
    const height = Math.min(canvas.height - top, radius * 2);
    const pixels = context.getImageData(left, top, width, height).data;
    let visiblePixels = 0;
    for (let i = 3; i < pixels.length; i += 4) if (pixels[i] > 0) visiblePixels += 1;
    return visiblePixels;
  }, end)).toBeGreaterThan(0);

  await page.mouse.up();
});

test('switching pages cancels an unfinished local stroke on its source page', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('pen');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.move(target.x + 180, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 220, target.y + 250, { steps: 2 });
  await page.evaluate(() => window.BooCanvasOverlay.switchPage('page_2'));
  await page.mouse.up();

  const pageState = await page.evaluate(() => ({
    activePageId: window.BooCanvasOverlay.getActivePageId(),
    pages: window.BooCanvasOverlay.getPages().map((boardPage) => ({
      id: boardPage.id,
      strokeCount: boardPage.strokes?.length || 0,
    })),
  }));
  expect(pageState.activePageId).toBe('page_2');
  expect(pageState.pages.find((boardPage) => boardPage.id === 'page_1')?.strokeCount).toBe(0);
});

test('partially erased strokes keep their erased area attached while moving', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setCamera(0, 0, 1);
    board.setAllStrokes([{
      id: 'target-stroke',
      page_id: 'page_1',
      type: 'stroke',
      brush: 'ballpoint',
      color: '#e11d48',
      width: 10,
      points: [{ x: 180, y: 250 }, { x: 420, y: 250 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('eraser_stroke');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 300, target.y + 250);

  const eraseState = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().map((stroke) => ({
    id: stroke.id,
    targetId: stroke.target_id,
  })));
  expect(eraseState.some((stroke) => stroke.targetId === 'target-stroke')).toBe(true);
  const pixelAlpha = (x: number) => page.evaluate((pointX) => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return 0;
    const ratio = window.devicePixelRatio || 1;
    return context.getImageData(Math.round(pointX * ratio), Math.round(250 * ratio), 1, 1).data[3];
  }, x);
  await expect.poll(() => pixelAlpha(300)).toBe(0);
  expect(await pixelAlpha(250)).toBeGreaterThan(0);

  await page.evaluate(() => window.BooCanvasOverlay.setTool('select'));
  await page.mouse.move(target.x + 250, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 350, target.y + 250, { steps: 4 });
  await page.mouse.up();

  await expect.poll(() => pixelAlpha(250)).toBe(0);
  expect(await pixelAlpha(350)).toBeGreaterThan(0);
  await expect.poll(() => pixelAlpha(400)).toBe(0);

  await page.evaluate(() => window.BooCanvasOverlay.undo());
  expect(await pixelAlpha(250)).toBeGreaterThan(0);
  expect(await pixelAlpha(300)).toBe(0);
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  await expect.poll(() => pixelAlpha(300)).toBeGreaterThan(0);
  await page.evaluate(() => window.BooCanvasOverlay.redo());
  await expect.poll(() => pixelAlpha(300)).toBe(0);
});

test('remote object leases show the editor and block local transforms', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([{
      id: 'leased-stroke',
      page_id: 'page_1',
      type: 'stroke',
      color: '#e11d48',
      width: 10,
      points: [{ x: 180, y: 250 }, { x: 420, y: 250 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
    board.setRealtimeSync({ onObjectInteractionStart: () => { throw new Error('Locked object requested a lease'); } });
    board.applyRemoteObjectLock({
      lesson_id: 1,
      action: 'acquired',
      token: 'remote-token',
      user_id: 29,
      name: 'Преподаватель',
      page_id: 'page_1',
      object_ids: ['leased-stroke'],
      expires_at: Date.now() + 15000,
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 300, target.y + 250);
  await expect(page.locator('.boo-canvas-selection-box')).toHaveAttribute('title', 'Преподаватель сейчас редактирует объект');
  await page.mouse.move(target.x + 300, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 380, target.y + 250, { steps: 4 });
  await page.mouse.up();
  const points = await page.evaluate(() => window.BooCanvasOverlay.getStrokes()[0].points);
  expect(points[0]).toEqual({ x: 180, y: 250 });
});

test('a denied pending object lease rolls back the local transform without syncing it', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([{
      id: 'pending-stroke',
      page_id: 'page_1',
      type: 'stroke',
      color: '#e11d48',
      width: 10,
      points: [{ x: 180, y: 250 }, { x: 420, y: 250 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
    window.__leaseRequests = [];
    window.__syncedStrokes = [];
    board.setRealtimeSync({
      onObjectInteractionStart: (interaction) => { window.__leaseRequests.push(interaction); return true; },
      onObjectInteractionCancel: () => {},
      onObjectInteractionDenied: (message) => { window.__leaseDeniedMessage = message; },
      onStrokesUpdate: (strokes) => { window.__syncedStrokes.push(...strokes); },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 300, target.y + 250);
  await page.mouse.move(target.x + 300, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 380, target.y + 250, { steps: 4 });
  await page.mouse.up();

  const token = await page.evaluate(() => window.__leaseRequests[0]?.token);
  expect(token).toBeTruthy();
  expect(await page.evaluate(() => window.__syncedStrokes.length)).toBe(0);
  await page.evaluate((interactionToken) => window.BooCanvasOverlay.applyRemoteObjectLock({
    lesson_id: 1,
    action: 'denied',
    token: interactionToken,
    page_id: 'page_1',
    object_ids: ['pending-stroke'],
    message: 'Объект уже редактируется другим участником',
  }), token);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getStrokes()[0].points[0].x)).toBe(180);
  expect(await page.evaluate(() => window.__syncedStrokes.length)).toBe(0);
});

test('a granted object lease tags transform updates and is released after final sync', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([{
      id: 'granted-stroke',
      page_id: 'page_1',
      type: 'stroke',
      color: '#e11d48',
      width: 10,
      points: [{ x: 180, y: 250 }, { x: 420, y: 250 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
    window.__leaseRequests = [];
    window.__syncedStrokes = [];
    window.__leaseEnds = [];
    board.setRealtimeSync({
      onObjectInteractionStart: (interaction) => {
        window.__leaseRequests.push(interaction);
        window.setTimeout(() => board.applyRemoteObjectLock({
          lesson_id: 1,
          action: 'acquired',
          token: interaction.token,
          user_id: 7,
          name: 'Локальный участник',
          page_id: interaction.page_id,
          object_ids: interaction.object_ids,
          expires_at: Date.now() + 15000,
        }), 0);
        return true;
      },
      onObjectInteractionEnd: (interaction) => {
        window.__leaseEnds.push(interaction);
        board.applyRemoteObjectLock({
          lesson_id: 1,
          action: 'released',
          token: interaction.token,
          user_id: 7,
          page_id: interaction.page_id,
          object_ids: interaction.object_ids,
        });
      },
      onStrokesUpdate: (strokes) => { window.__syncedStrokes.push(...strokes); },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 300, target.y + 250);
  await page.mouse.move(target.x + 300, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 370, target.y + 250, { steps: 4 });
  const interaction = await page.evaluate(() => window.__leaseRequests.at(-1));
  expect(interaction?.token).toBeTruthy();
  await expect.poll(() => page.evaluate(() => window.__syncedStrokes.length)).toBeGreaterThan(0);
  expect(await page.evaluate((token) => window.__syncedStrokes.every((stroke) => (
    stroke._interaction_id === token
  )), interaction.token)).toBe(true);
  await page.mouse.up();
  await expect.poll(() => page.evaluate(() => window.__leaseEnds.length)).toBeGreaterThan(0);
  expect(await page.evaluate((token) => window.__leaseEnds.at(-1).token === token
    && window.__leaseEnds.at(-1).cancelled === false, interaction.token)).toBe(true);
});

test('a remote confirmed update cancels a stale pending transform and is preserved', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
  </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([{
      id: 'conflict-stroke',
      page_id: 'page_1',
      type: 'stroke',
      color: '#e11d48',
      width: 10,
      points: [{ x: 180, y: 250 }, { x: 420, y: 250 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
    window.__leaseRequests = [];
    window.__syncedStrokes = [];
    board.setRealtimeSync({
      onObjectInteractionStart: (interaction) => { window.__leaseRequests.push(interaction); return true; },
      onObjectInteractionCancel: () => {},
      onStrokesUpdate: (strokes) => { window.__syncedStrokes.push(...strokes); },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 300, target.y + 250);
  const token = await page.evaluate(() => window.__leaseRequests.at(-1)?.token);
  await page.mouse.move(target.x + 300, target.y + 250);
  await page.mouse.down();
  await page.mouse.move(target.x + 380, target.y + 250, { steps: 4 });
  await page.evaluate(() => window.BooCanvasOverlay.applyRemoteStrokesUpdate([{
    id: 'conflict-stroke',
    page_id: 'page_1',
    points: [{ x: 520, y: 260 }, { x: 760, y: 260 }],
  }]));
  await page.mouse.up();

  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getStrokes()[0].points[0].x)).toBe(520);
  expect(token).toBeTruthy();
  expect(await page.evaluate(() => window.__syncedStrokes.length)).toBe(0);
});

test('partial erasure follows a resized object', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setCamera(0, 0, 1);
    board.setAllStrokes([{
      id: 'target-stroke',
      page_id: 'page_1',
      type: 'stroke',
      brush: 'ballpoint',
      color: '#e11d48',
      width: 10,
      points: [{ x: 200, y: 200 }, { x: 400, y: 400 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('eraser_stroke');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 250, target.y + 250);
  const pixelAlpha = (x: number, y: number) => page.evaluate(({ x: pointX, y: pointY }) => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return 0;
    const ratio = window.devicePixelRatio || 1;
    return context.getImageData(Math.round(pointX * ratio), Math.round(pointY * ratio), 1, 1).data[3];
  }, { x, y });
  await expect.poll(() => pixelAlpha(250, 250)).toBe(0);

  await page.evaluate(() => window.BooCanvasOverlay.setTool('select'));
  await page.mouse.click(target.x + 220, target.y + 220);
  const resizeHandle = await page.locator('.boo-canvas-selection-box .handle-br').boundingBox();
  if (!resizeHandle) throw new Error('Resize handle is not visible');
  await page.mouse.move(resizeHandle.x + resizeHandle.width / 2, resizeHandle.y + resizeHandle.height / 2);
  await page.mouse.down();
  await page.mouse.move(resizeHandle.x + resizeHandle.width / 2 + 100, resizeHandle.y + resizeHandle.height / 2 + 100, { steps: 4 });
  await page.mouse.up();

  expect(await pixelAlpha(250, 250)).toBeGreaterThan(0);
  await expect.poll(() => pixelAlpha(275, 275)).toBe(0);
});

test('partial erasure follows a rotated object', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(async () => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setCamera(0, 0, 1);
    board.setAllStrokes([{
      id: 'target-stroke',
      page_id: 'page_1',
      type: 'stroke',
      brush: 'ballpoint',
      color: '#e11d48',
      width: 10,
      points: [{ x: 200, y: 200 }, { x: 400, y: 400 }],
    }], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('eraser_stroke');
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.mouse.click(target.x + 250, target.y + 250);
  const pixelAlpha = (x: number, y: number) => page.evaluate(({ x: pointX, y: pointY }) => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement | null;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return 0;
    const ratio = window.devicePixelRatio || 1;
    return context.getImageData(Math.round(pointX * ratio), Math.round(pointY * ratio), 1, 1).data[3];
  }, { x, y });

  await page.evaluate(() => window.BooCanvasOverlay.setTool('select'));
  await page.mouse.click(target.x + 220, target.y + 220);
  const selectionBox = await page.locator('.boo-canvas-selection-box').boundingBox();
  const rotateHandle = await page.locator('.boo-canvas-selection-box .handle-rot').boundingBox();
  if (!selectionBox || !rotateHandle) throw new Error('Rotation handle is not visible');
  const centerX = selectionBox.x + selectionBox.width / 2;
  const centerY = selectionBox.y + selectionBox.height / 2;
  const startX = rotateHandle.x + rotateHandle.width / 2;
  const startY = rotateHandle.y + rotateHandle.height / 2;
  const radius = Math.hypot(startX - centerX, startY - centerY);
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(centerX + radius, centerY, { steps: 8 });
  await page.mouse.up();

  await expect.poll(() => pixelAlpha(350, 250)).toBe(0);
  expect(await pixelAlpha(330, 270)).toBeGreaterThan(0);
});

test('the object eraser removes multiple strokes through its toolbar mode and supports undo', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.setContent(`<!doctype html>
    <html><head><style>
      body { margin: 0; }
      #target { position: absolute; left: 100px; top: 50px; width: 600px; height: 500px; }
    </style></head><body><div id="target"></div></body></html>`);

  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    if (!board.openIn(document.getElementById('target'))) throw new Error('Canvas failed to open');
    board.setReadOnly(false);
    board.setAllStrokes([
      {
        id: 'object-erase-one', page_id: 'page_1', type: 'stroke', brush: 'ballpoint',
        color: '#e11d48', width: 10, layer: 'student', userId: 1,
        points: [{ x: 180, y: 200 }, { x: 420, y: 200 }],
      },
      {
        id: 'object-erase-two', page_id: 'page_1', type: 'stroke', brush: 'ballpoint',
        color: '#2563eb', width: 10, layer: 'student', userId: 1,
        points: [{ x: 180, y: 300 }, { x: 420, y: 300 }],
      },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
  });

  const target = await page.locator('#target').boundingBox();
  if (!target) throw new Error('Canvas target is not visible');
  await page.locator('#boo-tb-eraser-disclosure').click();
  await page.locator('.boo-eraser-mode-btn[data-mode="eraser_object"]').click();
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getTool())).toBe('eraser_object');

  await page.mouse.click(target.x + 420, target.y + 200);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getStrokes().some((stroke) => stroke.id === 'object-erase-one'))).toBe(false);
  await page.mouse.click(target.x + 420, target.y + 300);
  await expect.poll(() => page.evaluate(() => window.BooCanvasOverlay.getStrokes().some((stroke) => stroke.id === 'object-erase-two'))).toBe(false);

  await page.evaluate(() => window.BooCanvasOverlay.undo());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().some((stroke) => stroke.points?.[0]?.y === 300))).toBe(true);
  await page.evaluate(() => window.BooCanvasOverlay.redo());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().some((stroke) => stroke.points?.[0]?.y === 300))).toBe(false);
});

test('smart connectors follow normalized object anchors and detach on target deletion', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 760 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 40px; top: 40px; width: 900px; height: 650px; }
  </style></head><body><div id="target"></div></body></html>`);
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.openIn(document.getElementById('target'));
    board.setReadOnly(false);
    board.setAllStrokes([
      { id: 'connector-left', page_id: 'page_1', type: 'shape', shape: 'rectangle', userId: 1, points: [{ x: 100, y: 100 }, { x: 200, y: 200 }] },
      { id: 'connector-right', page_id: 'page_1', type: 'shape', shape: 'rectangle', userId: 1, points: [{ x: 300, y: 100 }, { x: 400, y: 200 }] },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('connector');
  });

  const endpoints = await page.evaluate(() => ({
    start: window.BooCanvasOverlay.worldToScreen(198, 150),
    end: window.BooCanvasOverlay.worldToScreen(302, 150),
  }));
  await page.mouse.move(endpoints.start.x, endpoints.start.y);
  await page.mouse.down();
  await page.mouse.move(endpoints.end.x, endpoints.end.y, { steps: 6 });
  await page.mouse.up();

  const attached = await page.evaluate(() => {
    const connector = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.type === 'connector');
    return connector ? { start: connector.connectorAnchors?.start, end: connector.connectorAnchors?.end } : null;
  });
  expect(attached?.start?.objectId).toBe('connector-left');
  expect(attached?.start?.u).toBe(1);
  expect(attached?.end?.objectId).toBe('connector-right');
  expect(attached?.end?.u).toBe(0);

  await page.evaluate(() => window.BooCanvasOverlay.setTool('select'));
  const sourceCenter = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(150, 150));
  await page.mouse.move(sourceCenter.x, sourceCenter.y);
  await page.mouse.down();
  await page.mouse.move(sourceCenter.x + 50, sourceCenter.y, { steps: 5 });
  await page.mouse.up();
  const movedEndpointX = await page.evaluate(() => (
    window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.type === 'connector')?.points?.[0]?.x
  ));
  expect(movedEndpointX).toBeCloseTo(250, 0);

  const resizedEndpointX = await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    const target = board.getStrokes().find((stroke) => stroke.id === 'connector-left');
    if (!target?.points?.[1]) return null;
    target.points[1].x = 350;
    target.points[1].y = 240;
    board.setCamera(0, 0, 1);
    return board.getStrokes().find((stroke) => stroke.type === 'connector')?.points?.[0]?.x;
  });
  expect(resizedEndpointX).toBeCloseTo(350, 0);

  await page.evaluate(() => window.BooCanvasOverlay.deleteStroke('connector-left'));
  const detached = await page.evaluate(() => {
    const connector = window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.type === 'connector');
    return connector ? { anchors: connector.connectorAnchors, point: connector.points?.[0] } : null;
  });
  expect(detached?.anchors?.start).toBeUndefined();
  expect(detached?.anchors?.end?.objectId).toBe('connector-right');
  expect(detached?.point?.x).toBeCloseTo(350, 0);
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  const restoredTargetId = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.points?.[0]?.x === 150 && stroke.points?.[0]?.y === 100)?.id);
  expect(restoredTargetId).toBeTruthy();
  await page.evaluate(() => window.BooCanvasOverlay.undo());
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.type === 'connector')?.connectorAnchors?.start?.objectId)).toBe(restoredTargetId);
  await page.evaluate(() => window.BooCanvasOverlay.redo());
  await page.evaluate(() => window.BooCanvasOverlay.redo());
  expect(await page.evaluate((id) => window.BooCanvasOverlay.getStrokes().some((stroke) => stroke.id === id), restoredTargetId)).toBe(false);
  expect(await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.type === 'connector')?.connectorAnchors?.start)).toBeUndefined();
});

test('group selection moves every member and duplicates into a fresh group', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 760 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 40px; top: 40px; width: 900px; height: 650px; }
  </style></head><body><div id="target"></div></body></html>`);
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.openIn(document.getElementById('target'));
    board.setReadOnly(false);
    board.setAllStrokes([
      { id: 'group-one', page_id: 'page_1', type: 'shape', shape: 'rectangle', userId: 1, points: [{ x: 100, y: 100 }, { x: 160, y: 160 }] },
      { id: 'group-two', page_id: 'page_1', type: 'shape', shape: 'rectangle', userId: 1, points: [{ x: 250, y: 100 }, { x: 310, y: 160 }] },
    ], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('select');
  });

  const first = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(130, 130));
  const second = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(280, 130));
  await page.mouse.click(first.x, first.y);
  expect(await page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toContain('group-one');
  await page.keyboard.down('Shift');
  await page.mouse.click(second.x, second.y);
  await page.keyboard.up('Shift');
  expect(await page.evaluate(() => window.BooCanvasOverlay.getSelectedIds())).toHaveLength(2);
  expect(await page.evaluate(() => window.BooCanvasOverlay.groupSelected())).toBe(true);
  const originalGroupId = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().find((stroke) => stroke.id === 'group-one')?.groupId);
  expect(originalGroupId).toBeTruthy();

  await page.mouse.click(650, 400);
  await page.mouse.click(first.x, first.y);
  expect(new Set(await page.evaluate(() => window.BooCanvasOverlay.getSelectedIds()))).toEqual(new Set(['group-one', 'group-two']));

  await page.mouse.move(first.x, first.y);
  await page.mouse.down();
  await page.mouse.move(first.x + 40, first.y + 25, { steps: 5 });
  await page.mouse.up();
  const moved = await page.evaluate(() => window.BooCanvasOverlay.getStrokes()
    .filter((stroke) => ['group-one', 'group-two'].includes(stroke.id))
    .map((stroke) => ({ id: stroke.id, x: stroke.points?.[0]?.x, y: stroke.points?.[0]?.y })));
  expect(moved.find((stroke) => stroke.id === 'group-one')?.x).toBeCloseTo(140, 0);
  expect(moved.find((stroke) => stroke.id === 'group-two')?.x).toBeCloseTo(290, 0);
  expect(moved.find((stroke) => stroke.id === 'group-one')?.y).toBeCloseTo(125, 0);
  expect(moved.find((stroke) => stroke.id === 'group-two')?.y).toBeCloseTo(125, 0);

  await page.evaluate(() => window.BooCanvasOverlay.duplicateSelected());
  const groups = await page.evaluate(() => window.BooCanvasOverlay.getStrokes()
    .filter((stroke) => stroke.groupId)
    .reduce((acc, stroke) => {
      acc[stroke.groupId] = (acc[stroke.groupId] || 0) + 1;
      return acc;
    }, {} as Record<string, number>));
  expect(Object.keys(groups)).toHaveLength(2);
  expect(Object.values(groups)).toEqual([2, 2]);
  expect(Object.keys(groups)).toContain(originalGroupId);
  expect(Object.keys(groups).some((groupId) => groupId !== originalGroupId)).toBe(true);
});

test('pen pressure changes pencil width and mouse input falls back to steady pressure', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 760 });
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; }
    #target { position: absolute; left: 40px; top: 40px; width: 900px; height: 650px; }
  </style></head><body><div id="target"></div></body></html>`);
  const asset = (relativePath: string) => path.resolve(process.cwd(), relativePath);
  await page.addStyleTag({ path: asset('static/canvas-overlay/canvas-overlay.css') });
  await page.addScriptTag({ path: asset('static/canvas-overlay/canvas-overlay.js') });
  await page.evaluate(() => {
    const board = window.BooCanvasOverlay;
    board.setContext(1, 'lesson', 1);
    board.openIn(document.getElementById('target'));
    board.setReadOnly(false);
    board.setAllStrokes([], [{ id: 'page_1', title: 'Страница 1', background: 'dots' }], 'page_1');
    board.setTool('pencil');
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement;
    canvas.setPointerCapture = () => {};
    canvas.releasePointerCapture = () => {};
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Canvas context unavailable');
    const nativeStroke = context.stroke.bind(context);
    (window as any).__pressureStrokeWidths = [];
    context.stroke = function (...args: any[]) {
      (window as any).__pressureStrokeWidths.push(this.lineWidth);
      return nativeStroke(...args);
    };
  });

  const points = await page.evaluate(() => [
    window.BooCanvasOverlay.worldToScreen(120, 300),
    window.BooCanvasOverlay.worldToScreen(170, 300),
    window.BooCanvasOverlay.worldToScreen(240, 300),
    window.BooCanvasOverlay.worldToScreen(290, 300),
  ]);
  await page.evaluate((coords) => {
    const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement;
    const dispatch = (type: 'pointerdown' | 'pointermove' | 'pointerup', point: { x: number; y: number }, pressure: number) => {
      const event = new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        pointerId: 44,
        pointerType: 'pen',
        isPrimary: true,
        button: 0,
        buttons: type === 'pointerup' ? 0 : 1,
        pressure,
        clientX: point.x,
        clientY: point.y,
      });
      (type === 'pointerdown' ? canvas : window).dispatchEvent(event);
    };
    dispatch('pointerdown', coords[0], 0.12);
    dispatch('pointermove', coords[1], 0.12);
    dispatch('pointermove', coords[2], 0.9);
    dispatch('pointermove', coords[3], 0.9);
    dispatch('pointerup', coords[3], 0.9);
  }, points);

  const pressureData = await page.evaluate(() => {
    const stroke = window.BooCanvasOverlay.getStrokes()[0];
    return {
      pressure: stroke.points.map((point) => point.p),
      liveWidths: (window as any).__pressureStrokeWidths.slice(),
    };
  });
  expect(pressureData.pressure[0]).toBeCloseTo(0.12, 2);
  expect(pressureData.pressure[2]).toBeCloseTo(0.9, 2);
  expect(Math.max(...pressureData.liveWidths)).toBeGreaterThan(Math.min(...pressureData.liveWidths) * 2);
  const committedWidths = await page.evaluate(() => {
    const widths = (window as any).__pressureStrokeWidths as number[];
    widths.length = 0;
    window.BooCanvasOverlay.setCamera(0, 0, 1);
    return widths.slice();
  });
  expect(Math.max(...committedWidths)).toBeGreaterThan(2.5);

  for (const tool of ['pen', 'brush']) {
    const toolPressure = await page.evaluate(({ brushTool, y }) => {
      const board = window.BooCanvasOverlay;
      board.setTool(brushTool);
      const canvas = document.querySelector('.boo-canvas-overlay canvas') as HTMLCanvasElement;
      const widths = (window as any).__pressureStrokeWidths as number[];
      widths.length = 0;
      const coords = [120, 170, 240, 290].map((x) => board.worldToScreen(x, y));
      const dispatch = (type: 'pointerdown' | 'pointermove' | 'pointerup', point: { x: number; y: number }, pressure: number) => {
        const event = new PointerEvent(type, {
          bubbles: true,
          cancelable: true,
          pointerId: 55,
          pointerType: 'pen',
          isPrimary: true,
          button: 0,
          buttons: type === 'pointerup' ? 0 : 1,
          pressure,
          clientX: point.x,
          clientY: point.y,
        });
        (type === 'pointerdown' ? canvas : window).dispatchEvent(event);
      };
      dispatch('pointerdown', coords[0], 0.12);
      dispatch('pointermove', coords[1], 0.12);
      dispatch('pointermove', coords[2], 0.9);
      dispatch('pointermove', coords[3], 0.9);
      const liveWidths = widths.slice();
      dispatch('pointerup', coords[3], 0.9);
      widths.length = 0;
      board.setCamera(0, 0, 1);
      return {
        liveWidths,
        committedWidths: widths.slice(),
        pressure: board.getStrokes().at(-1)?.points?.map((point) => point.p),
      };
    }, { brushTool: tool, y: tool === 'pen' ? 360 : 430 });
    expect(toolPressure.pressure?.[0]).toBeCloseTo(0.12, 2);
    expect(toolPressure.pressure?.[2]).toBeCloseTo(0.9, 2);
    expect(Math.max(...toolPressure.liveWidths)).toBeGreaterThan(Math.min(...toolPressure.liveWidths) * 1.5);
    expect(Math.max(...toolPressure.committedWidths)).toBeGreaterThan(Math.min(...toolPressure.committedWidths) * 1.5);
  }

  const fallbackStart = await page.evaluate(() => window.BooCanvasOverlay.worldToScreen(120, 400));
  await page.mouse.move(fallbackStart.x, fallbackStart.y);
  await page.mouse.down();
  await page.mouse.move(fallbackStart.x + 100, fallbackStart.y, { steps: 4 });
  await page.mouse.up();
  const mousePressures = await page.evaluate(() => window.BooCanvasOverlay.getStrokes().at(-1)?.points.map((point) => point.p) || []);
  expect(mousePressures.every((pressure) => pressure === 0.5)).toBe(true);
});

declare global {
  interface Window {
    BooCanvasOverlay: {
      setContext: (taskId: number, contextType: string, contextId: number) => void;
      openIn: (target: HTMLElement | null) => boolean;
      setCamera: (x: number, y: number, scale: number) => void;
      worldToScreen: (x: number, y: number) => { x: number; y: number };
      worldToViewport: (x: number, y: number) => { x: number; y: number };
      screenToWorld: (x: number, y: number) => { x: number; y: number };
      setAllStrokes: (strokes: unknown[], pages: unknown[], activePageId: string) => void;
      setTool: (tool: string) => void;
      setReadOnly: (readOnly: boolean) => void;
      getTool: () => string;
      getStrokes: () => Array<{
        id: string;
        type?: string;
        groupId?: string;
        connectorAnchors?: {
          start?: { objectId: string; u: number; v: number };
          end?: { objectId: string; u: number; v: number };
        };
        target_id?: string;
        brush?: string;
        points?: Array<{ x: number; y: number; p?: number }>;
        _airbrushCacheState?: { pointCount: number };
      }>;
      getPages: () => Array<{ id: string; strokes?: unknown[] }>;
      getActivePageId: () => string;
      switchPage: (pageId: string) => void;
      undo: () => void;
      redo: () => void;
      getSelectedIds: () => string[];
      groupSelected: () => boolean;
      duplicateSelected: () => boolean;
      deleteStroke: (id: string) => void;
    };
  }
}
