/**
 * BooStudy Interactive Turtle Viewport (ЕГЭ №6).
 * High-performance HTML5 <canvas> renderer for grouped vector payloads
 * produced by app/sandbox/turtle_prelude.py ({bg, bbox, palette, lines, polygons, dots, texts, stats}).
 * Zero external dependencies, zero emojis, zero native dialogs.
 */
(function () {
  'use strict';

  const MAX_ZOOM = 20;
  const MIN_ZOOM = 0.05;

  function chooseGridStep(worldSpan) {
    const target = Math.max(worldSpan / 10, 1e-6);
    const pow = Math.pow(10, Math.floor(Math.log10(target)));
    const norm = target / pow;
    if (norm <= 1.5) return pow;
    if (norm <= 3.5) return 2 * pow;
    if (norm <= 7.5) return 5 * pow;
    return 10 * pow;
  }

  function formatCoord(val) {
    if (!Number.isFinite(val)) return '0';
    const abs = Math.abs(val);
    if (abs >= 100) return String(Math.round(val));
    if (abs >= 10) return (Math.round(val * 10) / 10).toString();
    return (Math.round(val * 100) / 100).toString();
  }

  function safeColor(palette, idx, fallback) {
    const raw = Array.isArray(palette) ? palette[idx] : null;
    if (typeof raw === 'string' && raw.trim()) return raw.trim();
    return fallback || '#0f172a';
  }

  function computeBounds(data) {
    const bb = Array.isArray(data.bbox) && data.bbox.length === 4 ? data.bbox : [-100, -100, 100, 100];
    let x0 = Number(bb[0]);
    let y0 = Number(bb[1]);
    let x1 = Number(bb[2]);
    let y1 = Number(bb[3]);
    if (!Number.isFinite(x0)) x0 = -100;
    if (!Number.isFinite(y0)) y0 = -100;
    if (!Number.isFinite(x1)) x1 = 100;
    if (!Number.isFinite(y1)) y1 = 100;
    if (x1 <= x0) { x0 -= 10; x1 += 10; }
    if (y1 <= y0) { y0 -= 10; y1 += 10; }
    return { x0, y0, x1, y1, w: x1 - x0, h: y1 - y0, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 };
  }

  function drawScene(ctx, width, height, data, view, showGrid, gridStepOverride) {
    const bg = (typeof data.bg === 'string' && data.bg.trim()) ? data.bg.trim() : '#ffffff';
    const palette = Array.isArray(data.palette) ? data.palette : [];
    const lines = Array.isArray(data.lines) ? data.lines : [];
    const polygons = Array.isArray(data.polygons) ? data.polygons : [];
    const dots = Array.isArray(data.dots) ? data.dots : [];
    const texts = Array.isArray(data.texts) ? data.texts : [];

    ctx.save();
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);

    const scale = view.scale;
    const tx = width / 2 - view.cx * scale;
    const ty = height / 2 + view.cy * scale; // +Y goes UP in turtle world

    const toSX = (wx) => tx + wx * scale;
    const toSY = (wy) => ty - wy * scale;

    // 1. Optional coordinate grid & axes (respects explicit ЕГЭ №6 scale k)
    if (showGrid && scale > 0) {
      const worldLeft = (0 - tx) / scale;
      const worldRight = (width - tx) / scale;
      const worldTop = (ty - 0) / scale;
      const worldBottom = (ty - height) / scale;
      const span = Math.max(worldRight - worldLeft, worldTop - worldBottom);
      const customK = Number(gridStepOverride);
      const step = (Number.isFinite(customK) && customK >= 1) ? customK : chooseGridStep(span);
      const labelStep = (step * scale < 28 && customK >= 1) ? step * Math.ceil(32 / Math.max(step * scale, 1)) : step;

      if (step * scale >= 4) {
        ctx.lineWidth = 1;
        ctx.strokeStyle = (Number.isFinite(customK) && customK >= 1)
          ? 'rgba(99, 102, 241, 0.24)'
          : 'rgba(148, 163, 184, 0.28)';
        ctx.beginPath();
        const gxStart = Math.floor(worldLeft / step) * step;
        for (let gx = gxStart; gx <= worldRight; gx += step) {
          const sx = Math.round(toSX(gx)) + 0.5;
          ctx.moveTo(sx, 0);
          ctx.lineTo(sx, height);
        }
        const gyStart = Math.floor(worldBottom / step) * step;
        for (let gy = gyStart; gy <= worldTop; gy += step) {
          const sy = Math.round(toSY(gy)) + 0.5;
          ctx.moveTo(0, sy);
          ctx.lineTo(width, sy);
        }
        ctx.stroke();
      }

      // Primary axes X=0, Y=0
      const ox = Math.round(toSX(0)) + 0.5;
      const oy = Math.round(toSY(0)) + 0.5;
      ctx.strokeStyle = 'rgba(30, 41, 59, 0.72)';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      if (ox >= 0 && ox <= width) { ctx.moveTo(ox, 0); ctx.lineTo(ox, height); }
      if (oy >= 0 && oy <= height) { ctx.moveTo(0, oy); ctx.lineTo(width, oy); }
      ctx.stroke();

      // Axis ticks labels
      ctx.fillStyle = 'rgba(51, 65, 85, 0.9)';
      ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      const labelY = Math.min(Math.max(oy + 4, 4), height - 14);
      const lxStart = Math.floor(worldLeft / labelStep) * labelStep;
      for (let gx = lxStart; gx <= worldRight; gx += labelStep) {
        if (Math.abs(gx) < labelStep * 1e-4) continue;
        const sx = toSX(gx);
        if (sx < 18 || sx > width - 18) continue;
        const txt = (Number.isFinite(customK) && customK > 1) ? formatCoord(gx / customK) : formatCoord(gx);
        ctx.fillText(txt, sx, labelY);
      }
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      const labelX = Math.min(Math.max(ox + 4, 4), width - 38);
      const lyStart = Math.floor(worldBottom / labelStep) * labelStep;
      for (let gy = lyStart; gy <= worldTop; gy += labelStep) {
        if (Math.abs(gy) < labelStep * 1e-4) continue;
        const sy = toSY(gy);
        if (sy < 12 || sy > height - 12) continue;
        const txt = (Number.isFinite(customK) && customK > 1) ? formatCoord(gy / customK) : formatCoord(gy);
        ctx.fillText(txt, labelX, sy);
      }
    }

    // 2. Filled polygons
    for (let i = 0; i < polygons.length; i++) {
      const poly = polygons[i];
      if (!poly || !Array.isArray(poly.pts) || poly.pts.length < 6) continue;
      ctx.fillStyle = safeColor(palette, poly.c, '#cbd5e1');
      ctx.beginPath();
      ctx.moveTo(toSX(poly.pts[0]), toSY(poly.pts[1]));
      for (let j = 2; j < poly.pts.length; j += 2) {
        ctx.lineTo(toSX(poly.pts[j]), toSY(poly.pts[j + 1]));
      }
      ctx.closePath();
      ctx.fill();
    }

    // 3. Lines (batched by color+width for speed)
    if (lines.length) {
      const groups = new Map();
      for (let i = 0; i < lines.length; i++) {
        const ln = lines[i];
        if (!ln || ln.length < 6) continue;
        const key = `${ln[5]}|${ln[4]}`;
        let arr = groups.get(key);
        if (!arr) { arr = { ci: ln[5], w: Number(ln[4]) || 1, segs: [] }; groups.set(key, arr); }
        arr.segs.push(ln[0], ln[1], ln[2], ln[3]);
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      groups.forEach((grp) => {
        ctx.strokeStyle = safeColor(palette, grp.ci, '#0f172a');
        ctx.lineWidth = Math.max(0.75, grp.w * Math.min(2.2, Math.max(0.65, scale * 0.25)));
        ctx.beginPath();
        const segs = grp.segs;
        for (let j = 0; j < segs.length; j += 4) {
          ctx.moveTo(toSX(segs[j]), toSY(segs[j + 1]));
          ctx.lineTo(toSX(segs[j + 2]), toSY(segs[j + 3]));
        }
        ctx.stroke();
      });
    }

    // 4. Dots (grouped by [radius, colorIndex, x0, y0, x1, y1, ...]) — 10,000+ dots in ~2ms
    for (let g = 0; g < dots.length; g++) {
      const grp = dots[g];
      if (!Array.isArray(grp) || grp.length < 4) continue;
      const worldRad = Math.max(0.5, Number(grp[0]) || 1.5);
      const ci = grp[1];
      ctx.fillStyle = safeColor(palette, ci, '#dc2626');
      const rPx = Math.max(1.25, Math.min(18, worldRad * Math.max(0.38, Math.min(1.8, scale * 0.45))));
      if (rPx <= 1.8) {
        const d = rPx * 2;
        for (let j = 2; j < grp.length; j += 2) {
          const sx = toSX(grp[j]);
          const sy = toSY(grp[j + 1]);
          if (sx < -d || sx > width + d || sy < -d || sy > height + d) continue;
          ctx.fillRect(sx - rPx, sy - rPx, d, d);
        }
      } else {
        ctx.beginPath();
        for (let j = 2; j < grp.length; j += 2) {
          const sx = toSX(grp[j]);
          const sy = toSY(grp[j + 1]);
          if (sx < -rPx || sx > width + rPx || sy < -rPx || sy > height + rPx) continue;
          ctx.moveTo(sx + rPx, sy);
          ctx.arc(sx, sy, rPx, 0, Math.PI * 2);
        }
        ctx.fill();
      }
    }

    // 5. Texts
    if (texts.length) {
      ctx.font = 'bold 12px ui-sans-serif, system-ui, sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'bottom';
      for (let i = 0; i < texts.length; i++) {
        const t = texts[i];
        if (!t || t.length < 4) continue;
        ctx.fillStyle = safeColor(palette, t[3], '#0f172a');
        ctx.fillText(String(t[2] || ''), toSX(t[0]), toSY(t[1]));
      }
    }

    ctx.restore();
  }

  function injectStylesOnce() {
    if (document.getElementById('boo-turtle-viewport-styles')) return;
    const style = document.createElement('style');
    style.id = 'boo-turtle-viewport-styles';
    style.textContent = `
      .boo-tv-root{margin-top:8px;border:1px solid #cbd5e1;border-radius:12px;background:#ffffff;overflow:hidden;box-shadow:0 4px 16px -6px rgba(15,23,42,.12);font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;color:#0f172a;display:flex;flex-direction:column}
      .boo-tv-root.is-fullscreen{position:fixed;inset:16px;z-index:99980;margin:0;box-shadow:0 25px 60px -12px rgba(15,23,42,.45);border-color:#6366f1}
      .boo-tv-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.55);backdrop-filter:blur(4px);z-index:99979}
      .boo-tv-toolbar{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;padding:6px 8px;background:#f8fafc;border-bottom:1px solid #e2e8f0;font-size:11px}
      .boo-tv-group{display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap}
      .boo-tv-btn{display:inline-flex;align-items:center;gap:4px;height:26px;padding:0 8px;border-radius:7px;border:1px solid #cbd5e1;background:#ffffff;color:#1e293b;font-size:11px;font-weight:700;cursor:pointer;line-height:1;transition:background .12s,border-color .12s,color .12s}
      .boo-tv-btn:hover{background:#f1f5f9;border-color:#94a3b8}
      .boo-tv-btn.is-active{background:#eef2ff;border-color:#6366f1;color:#4338ca}
      .boo-tv-btn-primary{background:#4f46e5;border-color:#4338ca;color:#ffffff}
      .boo-tv-btn-primary:hover{background:#4338ca;color:#ffffff}
      .boo-tv-badge{display:inline-flex;align-items:center;gap:4px;height:24px;padding:0 7px;border-radius:6px;background:#f1f5f9;color:#475569;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:10px;font-weight:700}
      .boo-tv-stage{position:relative;width:100%;height:260px;min-height:180px;background:#ffffff;cursor:grab;touch-action:none;user-select:none;overflow:hidden}
      .boo-tv-root.is-fullscreen .boo-tv-stage{flex:1;height:auto;min-height:320px}
      .boo-tv-stage.is-dragging{cursor:grabbing}
      .boo-tv-canvas{display:block;width:100%;height:100%}
      .boo-tv-footer{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:4px 10px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:10px;color:#475569;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
      .boo-tv-toast{color:#047857;font-weight:700}
    `;
    document.head.appendChild(style);
  }

  function makeBtn(label, iconClass, title, extraClass) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'boo-tv-btn' + (extraClass ? ' ' + extraClass : '');
    if (title) btn.title = title;
    if (iconClass) {
      const ico = document.createElement('i');
      ico.className = iconClass;
      ico.setAttribute('aria-hidden', 'true');
      btn.appendChild(ico);
    }
    if (label) {
      const sp = document.createElement('span');
      sp.textContent = label;
      btn.appendChild(sp);
    }
    return btn;
  }

  function detectScaleFromCode(sourceCode) {
    const src = String(sourceCode || '');
    const m = src.match(/(?:^|[\n;])\s*[skm]\s*=\s*(\d{1,3})\b/);
    if (m) {
      const val = parseInt(m[1], 10);
      if (Number.isFinite(val) && val >= 2 && val <= 500) return val;
    }
    return null;
  }

  let activeInstance = null;

  function mount(container, data, options) {
    if (!container || !data || typeof data !== 'object') return null;
    injectStylesOnce();

    const opts = options || {};
    const bounds = computeBounds(data);
    const stats = data.stats || {};
    let showGrid = opts.grid !== undefined ? Boolean(opts.grid) : (opts.showGrid !== undefined ? Boolean(opts.showGrid) : true);
    const autoK = detectScaleFromCode(opts.sourceCode);
    let gridStepK = (opts.gridStep && Number(opts.gridStep) >= 1) ? Number(opts.gridStep) : (autoK || 0);
    let isFullscreen = false;
    let backdropEl = null;
    let placeholder = null;
    let originalParent = null;
    let isApplyingRemote = false;
    let hasCustomView = false;
    let lastEmitAt = 0;
    let emitTimer = null;
    const onViewChange = typeof opts.onViewChange === 'function' ? opts.onViewChange : null;

    const root = document.createElement('div');
    root.className = 'boo-tv-root';
    root.setAttribute('data-boo-turtle-viewport', '1');

    // Toolbar
    const toolbar = document.createElement('div');
    toolbar.className = 'boo-tv-toolbar';

    const leftGroup = document.createElement('div');
    leftGroup.className = 'boo-tv-group';
    const zoomOutBtn = makeBtn('', 'ph-bold ph-minus', 'Уменьшить');
    const zoomLabel = document.createElement('span');
    zoomLabel.className = 'boo-tv-badge';
    zoomLabel.textContent = '100%';
    const zoomInBtn = makeBtn('', 'ph-bold ph-plus', 'Увеличить');
    const fitBtn = makeBtn('По размеру', 'ph-bold ph-corners-in', 'Вписать чертёж в окно');
    const gridBtn = makeBtn('Сетка', 'ph-bold ph-grid-four', 'Показать/скрыть сетку и оси', showGrid ? 'is-active' : '');

    // ЕГЭ №6 scale step k control + quick presets
    const kWrap = document.createElement('span');
    kWrap.style.cssText = 'display:inline-flex;align-items:center;gap:3px;padding-left:4px;border-left:1px solid #cbd5e1;margin-left:2px';
    const kLbl = document.createElement('span');
    kLbl.textContent = 'Шаг k:';
    kLbl.style.cssText = 'font-size:10.5px;font-weight:700;color:#475569';
    const kInput = document.createElement('input');
    kInput.type = 'number';
    kInput.min = '0';
    kInput.max = '500';
    kInput.step = '1';
    kInput.placeholder = 'авто';
    kInput.value = gridStepK >= 1 ? String(gridStepK) : '';
    kInput.title = autoK ? `Подсказка масштаба из кода: k = ${autoK}` : 'Шаг координатной сетки k (0 или пусто = авто)';
    kInput.style.cssText = 'width:48px;height:24px;padding:0 5px;border-radius:6px;border:1px solid #cbd5e1;font-size:11px;font-weight:700;font-family:ui-monospace,monospace;text-align:center;color:#0f172a;background:#ffffff';
    kInput.setAttribute('data-boo-tv-k', '1');
    kWrap.append(kLbl, kInput);
    [10, 20, 25, 30, 50].forEach((presetVal) => {
      const pb = makeBtn(String(presetVal), '', `Установить шаг k = ${presetVal}`, gridStepK === presetVal ? 'is-active' : '');
      pb.style.cssText = 'height:22px;padding:0 5px;font-size:10px';
      pb.dataset.kPreset = String(presetVal);
      pb.addEventListener('click', () => {
        setGridStepK(presetVal, { final: true });
      });
      kWrap.appendChild(pb);
    });
    leftGroup.append(zoomOutBtn, zoomLabel, zoomInBtn, fitBtn, gridBtn, kWrap);

    const rightGroup = document.createElement('div');
    rightGroup.className = 'boo-tv-group';
    const canInsertBoard = Boolean(window.BooCanvasOverlay && typeof window.BooCanvasOverlay.insertImageDataUrl === 'function');
    const toBoardBtn = makeBtn('На доску', 'ph-bold ph-frame-corners', 'Вставить чертёж на доску урока', 'boo-tv-btn-primary');
    toBoardBtn.dataset.action = 'send-to-board';
    if (!canInsertBoard && !opts.alwaysShowBoardBtn) {
      toBoardBtn.style.display = 'none';
    }
    const pngBtn = makeBtn('PNG', 'ph-bold ph-download-simple', 'Скачать изображение PNG');
    const fullBtn = makeBtn('', 'ph-bold ph-arrows-out', 'Во весь экран');
    rightGroup.append(toBoardBtn, pngBtn, fullBtn);
    toolbar.append(leftGroup, rightGroup);

    // Stage & Canvas
    const stage = document.createElement('div');
    stage.className = 'boo-tv-stage';
    const canvas = document.createElement('canvas');
    canvas.className = 'boo-tv-canvas';
    canvas.setAttribute('aria-label', 'Интерактивный холст Черепахи');
    stage.appendChild(canvas);

    // Footer
    const footer = document.createElement('div');
    footer.className = 'boo-tv-footer';
    const coordsEl = document.createElement('span');
    coordsEl.textContent = 'x: 0, y: 0';
    const statusEl = document.createElement('span');
    const statsParts = [];
    if (stats.dots) statsParts.push(`${stats.dots} точек`);
    if (stats.lines) statsParts.push(`${stats.lines} линий`);
    if (stats.polygons) statsParts.push(`${stats.polygons} заливок`);
    statusEl.textContent = statsParts.join(' · ') || 'Черепаха';
    footer.append(coordsEl, statusEl);

    root.append(toolbar, stage, footer);
    container.appendChild(root);

    const view = { cx: bounds.cx, cy: bounds.cy, scale: 1, fitScale: 1 };
    let rafId = 0;

    function fitView() {
      const rect = stage.getBoundingClientRect();
      const w = Math.max(rect.width || 400, 120);
      const h = Math.max(rect.height || 260, 120);
      const pad = 0.84;
      const sx = (w * pad) / Math.max(bounds.w, 1);
      const sy = (h * pad) / Math.max(bounds.h, 1);
      view.fitScale = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.min(sx, sy)));
      view.scale = view.fitScale;
      view.cx = bounds.cx;
      view.cy = bounds.cy;
    }

    function getViewState() {
      const zoom = Math.round((view.scale / Math.max(view.fitScale, 1e-6)) * 1000) / 1000;
      const panX = Math.round((view.cx - bounds.cx) * 100) / 100;
      const panY = Math.round((view.cy - bounds.cy) * 100) / 100;
      return {
        zoom: Number.isFinite(zoom) ? zoom : 1,
        panX: Number.isFinite(panX) ? panX : 0,
        panY: Number.isFinite(panY) ? panY : 0,
        showGrid: Boolean(showGrid),
        stepK: Number.isFinite(gridStepK) && gridStepK >= 1 ? Math.round(gridStepK) : 0,
      };
    }

    function emitViewChange(isFinal) {
      if (isApplyingRemote || !onViewChange) return;
      const now = Date.now();
      const dispatch = (finalFlag) => {
        lastEmitAt = Date.now();
        try {
          onViewChange({ ...getViewState(), final: Boolean(finalFlag) });
        } catch (_) {}
      };
      if (isFinal) {
        if (emitTimer) { clearTimeout(emitTimer); emitTimer = null; }
        dispatch(true);
        return;
      }
      const elapsed = now - lastEmitAt;
      if (elapsed >= 60) {
        if (emitTimer) { clearTimeout(emitTimer); emitTimer = null; }
        dispatch(false);
      } else if (!emitTimer) {
        emitTimer = window.setTimeout(() => {
          emitTimer = null;
          dispatch(false);
        }, Math.max(10, 60 - elapsed));
      }
    }

    function setGridStepK(val, optionsArg) {
      const isRemote = Boolean(optionsArg && optionsArg.remote);
      const n = Number(val);
      gridStepK = (Number.isFinite(n) && n >= 1) ? Math.min(500, Math.round(n)) : 0;
      kInput.value = gridStepK >= 1 ? String(gridStepK) : '';
      kWrap.querySelectorAll('[data-k-preset]').forEach((b) => {
        b.classList.toggle('is-active', Number(b.dataset.kPreset) === gridStepK);
      });
      if (gridStepK >= 1 && !showGrid) {
        showGrid = true;
        gridBtn.classList.add('is-active');
      }
      scheduleRender();
      if (!isRemote) emitViewChange(Boolean(optionsArg && optionsArg.final));
    }
    kInput.addEventListener('input', () => setGridStepK(kInput.value));
    kInput.addEventListener('change', () => setGridStepK(kInput.value, { final: true }));

    function render() {
      rafId = 0;
      const rect = stage.getBoundingClientRect();
      const cssW = Math.max(Math.round(rect.width || 400), 120);
      const cssH = Math.max(Math.round(rect.height || 260), 120);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const targetW = Math.round(cssW * dpr);
      const targetH = Math.round(cssH * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawScene(ctx, cssW, cssH, data, view, showGrid, gridStepK);
      const pct = Math.round((view.scale / Math.max(view.fitScale, 1e-6)) * 100);
      zoomLabel.textContent = `${pct}%`;
    }

    function scheduleRender() {
      if (!rafId) rafId = window.requestAnimationFrame(render);
    }

    function zoomBy(factor, anchorX, anchorY) {
      const rect = stage.getBoundingClientRect();
      const w = rect.width || 400;
      const h = rect.height || 260;
      const ax = anchorX !== undefined ? anchorX : w / 2;
      const ay = anchorY !== undefined ? anchorY : h / 2;
      const worldX = view.cx + (ax - w / 2) / view.scale;
      const worldY = view.cy - (ay - h / 2) / view.scale;
      const minAbs = Math.max(MIN_ZOOM, view.fitScale * 0.25);
      const maxAbs = Math.max(MAX_ZOOM, view.fitScale * MAX_ZOOM);
      view.scale = Math.max(minAbs, Math.min(maxAbs, view.scale * factor));
      view.cx = worldX - (ax - w / 2) / view.scale;
      view.cy = worldY + (ay - h / 2) / view.scale;
      scheduleRender();
    }

    function renderSnapshotDataUrl(useCurrentView) {
      const rect = stage.getBoundingClientRect();
      const baseW = Math.max(Math.round(rect.width || 640), 320);
      const baseH = Math.max(Math.round(rect.height || 360), 200);
      const outW = 1280;
      const outH = useCurrentView ? Math.max(520, Math.round(outW * (baseH / baseW))) : 840;
      const off = document.createElement('canvas');
      off.width = outW;
      off.height = outH;
      const octx = off.getContext('2d');
      if (useCurrentView) {
        const viewScale = view.scale * (outW / baseW);
        drawScene(octx, outW, outH, data, { cx: view.cx, cy: view.cy, scale: viewScale }, showGrid, gridStepK);
      } else {
        const pad = 0.86;
        const s = Math.min((outW * pad) / Math.max(bounds.w, 1), (outH * pad) / Math.max(bounds.h, 1));
        drawScene(octx, outW, outH, data, { cx: bounds.cx, cy: bounds.cy, scale: Math.max(MIN_ZOOM, s) }, showGrid, gridStepK);
      }
      return off.toDataURL('image/png');
    }

    function flashStatus(msg) {
      const prev = statusEl.textContent;
      statusEl.textContent = msg;
      statusEl.classList.add('boo-tv-toast');
      window.setTimeout(() => {
        statusEl.textContent = prev;
        statusEl.classList.remove('boo-tv-toast');
      }, 2200);
    }

    // Events
    zoomInBtn.addEventListener('click', () => { hasCustomView = true; zoomBy(1.35); emitViewChange(true); });
    zoomOutBtn.addEventListener('click', () => { hasCustomView = true; zoomBy(1 / 1.35); emitViewChange(true); });
    fitBtn.addEventListener('click', () => { hasCustomView = true; fitView(); scheduleRender(); emitViewChange(true); });
    gridBtn.addEventListener('click', () => {
      showGrid = !showGrid;
      gridBtn.classList.toggle('is-active', showGrid);
      scheduleRender();
      emitViewChange(true);
    });

    pngBtn.addEventListener('click', () => {
      const url = renderSnapshotDataUrl();
      const a = document.createElement('a');
      a.href = url;
      a.download = 'turtle_ege6.png';
      document.body.appendChild(a);
      a.click();
      a.remove();
      flashStatus('PNG скачан');
    });

    toBoardBtn.addEventListener('click', () => {
      const overlay = window.BooCanvasOverlay;
      if (overlay && typeof overlay.insertImageDataUrl === 'function') {
        const url = renderSnapshotDataUrl(true);
        overlay.insertImageDataUrl(url, 'turtle_ege6.png');
        flashStatus('Добавлено на доску');
      } else {
        flashStatus('Доска недоступна в этом режиме');
      }
    });

    function toggleFullscreen(forceState) {
      const next = typeof forceState === 'boolean' ? forceState : !isFullscreen;
      if (next === isFullscreen) return;
      isFullscreen = next;
      const ico = fullBtn.querySelector('i');
      if (isFullscreen) {
        originalParent = root.parentNode;
        placeholder = document.createComment('boo-tv-anchor');
        originalParent.insertBefore(placeholder, root);
        backdropEl = document.createElement('div');
        backdropEl.className = 'boo-tv-backdrop';
        backdropEl.addEventListener('click', () => toggleFullscreen(false));
        document.body.appendChild(backdropEl);
        document.body.appendChild(root);
        root.classList.add('is-fullscreen');
        if (ico) ico.className = 'ph-bold ph-arrows-in';
      } else {
        root.classList.remove('is-fullscreen');
        if (backdropEl) { backdropEl.remove(); backdropEl = null; }
        if (placeholder && placeholder.parentNode) {
          placeholder.parentNode.insertBefore(root, placeholder);
          placeholder.remove();
          placeholder = null;
        }
        if (ico) ico.className = 'ph-bold ph-arrows-out';
      }
      fitView();
      scheduleRender();
    }

    fullBtn.addEventListener('click', () => toggleFullscreen());
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isFullscreen) toggleFullscreen(false);
    });

    // Wheel zoom
    stage.addEventListener('wheel', (e) => {
      e.preventDefault();
      hasCustomView = true;
      const rect = stage.getBoundingClientRect();
      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      zoomBy(factor, e.clientX - rect.left, e.clientY - rect.top);
      emitViewChange(false);
    }, { passive: false });

    // Panning + world cursor coordinates
    let dragging = false;
    let lastX = 0;
    let lastY = 0;
    stage.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      stage.classList.add('is-dragging');
      try { stage.setPointerCapture(e.pointerId); } catch (_) {}
    });
    stage.addEventListener('pointermove', (e) => {
      const rect = stage.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const wx = view.cx + (mx - rect.width / 2) / view.scale;
      const wy = view.cy - (my - rect.height / 2) / view.scale;
      if (gridStepK > 1) {
        const gx = Math.round(wx / gridStepK);
        const gy = Math.round(wy / gridStepK);
        coordsEl.textContent = `(${gx}, ${gy}) · [${formatCoord(wx)}, ${formatCoord(wy)}]`;
      } else {
        coordsEl.textContent = `x: ${formatCoord(wx)}, y: ${formatCoord(wy)}`;
      }
      if (!dragging) return;
      hasCustomView = true;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      view.cx -= dx / view.scale;
      view.cy += dy / view.scale;
      scheduleRender();
      emitViewChange(false);
    });
    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      stage.classList.remove('is-dragging');
      try { stage.releasePointerCapture(e.pointerId); } catch (_) {}
      emitViewChange(true);
    };
    stage.addEventListener('pointerup', endDrag);
    stage.addEventListener('pointercancel', endDrag);

    function applyRemoteViewState(state) {
      if (!state || typeof state !== 'object') return;
      isApplyingRemote = true;
      hasCustomView = true;
      try {
        if (typeof state.showGrid === 'boolean') {
          showGrid = state.showGrid;
          gridBtn.classList.toggle('is-active', showGrid);
        }
        if (state.stepK !== undefined && state.stepK !== null) {
          setGridStepK(state.stepK, { remote: true });
        }
        if (Number.isFinite(Number(state.zoom)) && Number(state.zoom) > 0) {
          const z = Math.max(0.25, Math.min(MAX_ZOOM, Number(state.zoom)));
          const minAbs = Math.max(MIN_ZOOM, view.fitScale * 0.25);
          const maxAbs = Math.max(MAX_ZOOM, view.fitScale * MAX_ZOOM);
          view.scale = Math.max(minAbs, Math.min(maxAbs, view.fitScale * z));
        }
        if (Number.isFinite(Number(state.panX))) {
          view.cx = bounds.cx + Number(state.panX);
        }
        if (Number.isFinite(Number(state.panY))) {
          view.cy = bounds.cy + Number(state.panY);
        }
        render();
      } finally {
        isApplyingRemote = false;
      }
    }

    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(() => scheduleRender());
      ro.observe(stage);
    }

    fitView();
    render();
    // Re-fit once layout settles in newly toggled terminal panels (unless remote view already arrived)
    window.requestAnimationFrame(() => {
      if (!hasCustomView) {
        fitView();
        render();
      }
    });

    const instance = {
      root,
      canvas,
      fit: () => { hasCustomView = true; fitView(); render(); },
      setZoomFactor: (f) => { hasCustomView = true; zoomBy(f); render(); },
      getZoomPercent: () => Math.round((view.scale / Math.max(view.fitScale, 1e-6)) * 100),
      setGridStep: (k) => { setGridStepK(k); render(); },
      getGridStep: () => gridStepK,
      toggleGrid: () => gridBtn.click(),
      toggleFullscreen,
      toDataUrl: renderSnapshotDataUrl,
      getViewState,
      applyRemoteViewState,
    };
    activeInstance = instance;
    return instance;
  }

  window.BooTurtleViewport = {
    mount,
    detectScaleFromCode,
    getActive: () => activeInstance,
    setActive: (inst) => { activeInstance = inst || null; },
  };
})();
