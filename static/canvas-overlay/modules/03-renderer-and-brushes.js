// --- Stage 1 Performance Engine Helpers (v3.9.0) ---

function invalidateStrokeBbox(stroke) {
  if (!stroke || typeof stroke !== 'object') return;
  try { strokeBboxCache.delete(stroke); } catch (_) {}
  if (stroke._bounds) delete stroke._bounds;
}

function invalidateAllStrokeBboxes() {
  strokeBboxCache = new WeakMap();
  if (Array.isArray(strokes)) {
    for (let i = 0; i < strokes.length; i++) {
      if (strokes[i] && strokes[i]._bounds) delete strokes[i]._bounds;
    }
  }
}

function getStrokeWorldBbox(s) {
  if (!s || !Array.isArray(s.points) || s.points.length === 0 || s.space) return null;
  const ptsLen = s.points.length;
  const rot = Number(s.rotation || 0);
  const sWidth = Number(s.width || s.size || (s.type === 'highlighter' ? 18 : 3));
  const cached = strokeBboxCache.get(s);
  if (
    cached
    && cached.pointsLen === ptsLen
    && cached.width === sWidth
    && cached.rotation === rot
    && cached.type === s.type
  ) {
    return cached;
  }

  let bMinX = Infinity, bMinY = Infinity, bMaxX = -Infinity, bMaxY = -Infinity;
  for (let i = 0; i < ptsLen; i++) {
    const px = s.points[i].x;
    const py = s.points[i].y;
    if (px < bMinX) bMinX = px;
    if (px > bMaxX) bMaxX = px;
    if (py < bMinY) bMinY = py;
    if (py > bMaxY) bMaxY = py;
  }
  if (!Number.isFinite(bMinX) || !Number.isFinite(bMinY)) return null;

  if (s.type === 'text') {
    const textLen = s.text ? String(s.text).length : 5;
    const fSize = Number(s.fontSize) || 20;
    bMaxX += Math.max(300, textLen * (fSize * 0.7));
    bMaxY += Math.max(40, fSize * 2.5);
  } else if (s.type === 'math') {
    const mLen = s.latex ? String(s.latex).length : 6;
    const fSize = Number(s.fontSize) || 20;
    bMaxX += Math.max(200, mLen * (fSize * 0.65));
    bMaxY += Math.max(40, fSize * 2.2);
  }

  let strokeMargin;
  if (s.type === 'highlighter') {
    strokeMargin = Math.max(24, Math.max(14, (Number(s.width) || 6) * 3.5));
  } else if (s.type === 'image') {
    strokeMargin = 8;
  } else if (s.brush === 'neon') {
    strokeMargin = Math.max(32, sWidth * 3.2);
  } else {
    strokeMargin = Math.max(24, sWidth * 2);
  }

  let minX = bMinX - strokeMargin;
  let minY = bMinY - strokeMargin;
  let maxX = bMaxX + strokeMargin;
  let maxY = bMaxY + strokeMargin;

  // Expand AABB to conservatively enclose rotated stroke/object
  if (rot !== 0 && Number.isFinite(rot)) {
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const hw = (maxX - minX) / 2;
    const hh = (maxY - minY) / 2;
    const rad = (rot * Math.PI) / 180;
    const ac = Math.abs(Math.cos(rad));
    const as = Math.abs(Math.sin(rad));
    const rhw = hw * ac + hh * as;
    const rhh = hw * as + hh * ac;
    minX = cx - rhw;
    minY = cy - rhh;
    maxX = cx + rhw;
    maxY = cy + rhh;
  }

  const bbox = { minX, minY, maxX, maxY, pointsLen: ptsLen, width: sWidth, rotation: rot, type: s.type };
  strokeBboxCache.set(s, bbox);
  return bbox;
}

function ensureStaticLayerCanvas() {
  if (!canvas || typeof document === 'undefined') return null;
  if (!staticLayerCanvas) {
    staticLayerCanvas = document.createElement('canvas');
    staticLayerCtx = staticLayerCanvas.getContext('2d');
  }
  if (staticLayerCanvas.width !== canvas.width || staticLayerCanvas.height !== canvas.height) {
    staticLayerCanvas.width = canvas.width;
    staticLayerCanvas.height = canvas.height;
    staticLayerDirty = true;
  }
  return staticLayerCtx;
}

function disposeStaticLayer() {
  if (staticLayerRebuildTimer !== null) {
    clearTimeout(staticLayerRebuildTimer);
    staticLayerRebuildTimer = null;
  }
  staticLayerGestureActive = false;
  staticLayerDirty = true;
  if (typeof staticLayerBakedIds !== 'undefined') staticLayerBakedIds.clear();
  if (staticLayerCanvas) {
    staticLayerCanvas.width = 0;
    staticLayerCanvas.height = 0;
    staticLayerCanvas = null;
    staticLayerCtx = null;
  }
}

function markStaticLayerDirty(cancelGesture = true) {
  staticLayerDirty = true;
  if (cancelGesture) {
    staticLayerGestureActive = false;
    if (staticLayerRebuildTimer !== null) {
      clearTimeout(staticLayerRebuildTimer);
      staticLayerRebuildTimer = null;
    }
  }
}

function beginStaticLayerCameraGesture(delayMs = 90) {
  if (!Array.isArray(strokes) || strokes.length <= 80) {
    markStaticLayerDirty(false);
    return false;
  }
  if (!staticLayerCanvas || staticLayerCanvas.width !== canvas?.width || staticLayerCanvas.height !== canvas?.height) {
    markStaticLayerDirty(false);
    return false;
  }
  staticLayerGestureActive = true;
  if (staticLayerRebuildTimer !== null) clearTimeout(staticLayerRebuildTimer);
  staticLayerRebuildTimer = setTimeout(() => {
    staticLayerRebuildTimer = null;
    staticLayerGestureActive = false;
    staticLayerDirty = true;
    scheduleRedraw();
  }, delayMs);
  return true;
}

function getActiveDynamicExcludedIds() {
  const excluded = new Set();
  if (typeof currentStroke !== 'undefined' && currentStroke && currentStroke.id && typeof currentStrokeInBaseCanvas !== 'undefined' && currentStrokeInBaseCanvas) {
    excluded.add(String(currentStroke.id));
  }
  if (typeof isPointerDown !== 'undefined' && isPointerDown && ['move', 'resize', 'rotate'].includes(interactionMode)) {
    selectedIds.forEach((id) => excluded.add(String(id)));
  }
  if (typeof remoteObjectMotionMap !== 'undefined' && remoteObjectMotionMap.size > 0) {
    remoteObjectMotionMap.forEach((_target, id) => excluded.add(String(id)));
  }
  return excluded;
}

function buildStaticBakedExclusionKey(excludedSet) {
  if (!excludedSet || excludedSet.size === 0) return '';
  // Only ids that were actually baked into staticLayerCanvas force a rebuild when excluded.
  // A brand-new currentStroke on pointerdown is never in staticLayerBakedIds, so cache stays HOT (0 ms)!
  const bakedConflicts = [];
  excludedSet.forEach((id) => {
    if (staticLayerBakedIds.has(id)) bakedConflicts.push(id);
  });
  if (bakedConflicts.length === 0) return '';
  bakedConflicts.sort();
  return bakedConflicts.join('\x1f');
}

function stampStrokeIntoStaticLayer(stroke) {
  if (!stroke || !stroke.id || !staticLayerCtx || !staticLayerCanvas || staticLayerDirty) return false;
  if (staticLayerGestureActive) return false;
  if (stroke.layer === 'teacher' && !showTeacherLayer) return false;
  if (stroke.type === 'note' || stroke.type === 'widget' || stroke.type === 'math' || stroke.type === 'stamp') return false;
  const cWidth = canvas ? canvas.width / Math.max(dpr, 1) : 0;
  const cHeight = canvas ? canvas.height / Math.max(dpr, 1) : 0;
  if (
    staticLayerCamera.width !== cWidth
    || staticLayerCamera.height !== cHeight
    || staticLayerCamera.dpr !== dpr
    || staticLayerCamera.pageId !== currentPageId
    || staticLayerCamera.showTeacherLayer !== showTeacherLayer
    || Math.abs(staticLayerCamera.scale - viewScale) >= 1e-6
    || Math.abs(staticLayerCamera.offsetX - viewOffsetX) >= 1e-3
    || Math.abs(staticLayerCamera.offsetY - viewOffsetY) >= 1e-3
  ) {
    return false;
  }
  const activeRect = getActiveTaskContentRect();
  staticLayerCtx.save();
  staticLayerCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  staticLayerCtx.lineCap = 'round';
  staticLayerCtx.lineJoin = 'round';
  staticLayerCtx.miterLimit = 2;
  drawStaticStrokeItem(staticLayerCtx, stroke, activeRect);
  staticLayerCtx.restore();
  staticLayerBakedIds.add(String(stroke.id));
  if (lastCullingStats) {
    lastCullingStats.rendered = (lastCullingStats.rendered || 0) + 1;
    lastCullingStats.total = strokes.length;
  }
  return true;
}

function buildExcludedKey(excludedSet) {
  if (!excludedSet || excludedSet.size === 0) return '';
  return Array.from(excludedSet).sort().join('\x1f');
}

function drawStaticStrokeItem(targetCtx, s, activeRect) {
  const prevCtx = ctx;
  ctx = targetCtx;
  try {
    if (s.layer === 'teacher') {
      ctx.save();
      ctx.shadowColor = '#f59e0b';
      ctx.shadowBlur = 14;
      drawStroke(s, activeRect);
      ctx.restore();
    } else {
      drawStroke(s, activeRect);
    }
  } finally {
    ctx = prevCtx;
  }
}

function ensurePerfHudElement() {
  if (perfHudEl && perfHudEl.isConnected) return perfHudEl;
  if (typeof document === 'undefined') return null;
  const existing = document.getElementById('boo-perf-hud-chip');
  if (existing) {
    perfHudEl = existing;
    return perfHudEl;
  }
  const el = document.createElement('div');
  el.id = 'boo-perf-hud-chip';
  el.setAttribute('aria-live', 'off');
  el.style.cssText = [
    'position:fixed',
    'right:14px',
    'bottom:58px',
    'z-index:1260',
    'pointer-events:none',
    'font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace',
    'font-size:11px',
    'font-weight:600',
    'line-height:1.25',
    'color:#0f172a',
    'background:rgba(255,255,255,0.9)',
    'backdrop-filter:blur(8px)',
    'border:1px solid rgba(99,102,241,0.32)',
    'border-radius:10px',
    'padding:5px 9px',
    'box-shadow:0 4px 14px rgba(15,23,42,0.08)',
    'display:none',
    'white-space:nowrap',
  ].join(';');
  document.body.appendChild(el);
  perfHudEl = el;
  return perfHudEl;
}

function setPerfHudEnabled(enabled) {
  const isAdmin = Boolean(typeof window !== 'undefined' && window.trainerOsConfig?.is_admin_or_creator);
  perfHudEnabled = Boolean(enabled) && isAdmin;
  if (perfHudEnabled) {
    const el = ensurePerfHudElement();
    if (el) el.style.display = 'block';
    perfLastTickAt = performance.now();
    perfFrameSamples = [];
    perfFrameIntervalSamples = [];
    updatePerfHud(perfLastFrameMs, strokes.length, lastCullingStats?.rendered ?? 0, lastCacheStatus, true);
  } else if (perfHudEl) {
    perfHudEl.style.display = 'none';
  }
}

function updatePerfHud(frameMs, totalObj, visibleObj, cacheStatus, force = false) {
  if (!perfHudEnabled) return;
  const now = performance.now();
  if (perfLastTickAt > 0) {
    const dt = now - perfLastTickAt;
    if (dt > 1 && dt < 250) {
      perfFrameIntervalSamples.push(dt);
      if (perfFrameIntervalSamples.length > 24) perfFrameIntervalSamples.shift();
      const avgDt = perfFrameIntervalSamples.reduce((a, b) => a + b, 0) / perfFrameIntervalSamples.length;
      perfFps = Math.min(240, Math.max(1, Math.round(1000 / Math.max(avgDt, 1))));
    }
  }
  perfLastTickAt = now;
  perfLastFrameMs = frameMs;
  perfFrameSamples.push(frameMs);
  if (perfFrameSamples.length > 24) perfFrameSamples.shift();
  if (!force && now - perfLastHudUpdateAt < 80) return;
  perfLastHudUpdateAt = now;
  const el = ensurePerfHudElement();
  if (!el) return;
  const avgFrame = perfFrameSamples.length
    ? (perfFrameSamples.reduce((a, b) => a + b, 0) / perfFrameSamples.length)
    : frameMs;
  el.textContent = `${perfFps || '—'} FPS · кадр ${avgFrame.toFixed(1)} мс · объектов ${totalObj} (видимо ${visibleObj}) · cache ${cacheStatus}`;
  el.style.display = 'block';
}

if (typeof window !== 'undefined') {
  window.BooPerfHud = {
    setEnabled: setPerfHudEnabled,
    isEnabled: () => perfHudEnabled,
    getStats: () => ({
      fps: perfFps,
      lastFrameMs: Number(perfLastFrameMs.toFixed(2)),
      cacheStatus: lastCacheStatus,
      cacheHits: staticLayerCacheHits,
      cacheMisses: staticLayerCacheMisses,
      culling: lastCullingStats,
    }),
  };
}

function redraw() {
  if (!ctx) return;
  const _frameStart = performance.now();
  syncCanvasBackgroundTransform();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;

  const activeRect = getActiveTaskContentRect();
  const cWidth = canvas.width / Math.max(dpr, 1);
  const cHeight = canvas.height / Math.max(dpr, 1);

  // 1. Two-layer offscreen static cache + lazy AABB viewport culling
  const vp = typeof getViewportWorldBounds === 'function' ? getViewportWorldBounds() : null;
  const vpPad = Math.max(50, 50 / Math.max(viewScale, 0.1));
  const vpMinX = vp ? vp.worldX - vpPad : -Infinity;
  const vpMinY = vp ? vp.worldY - vpPad : -Infinity;
  const vpMaxX = vp ? vp.worldX + vp.worldW + vpPad : Infinity;
  const vpMaxY = vp ? vp.worldY + vp.worldH + vpPad : Infinity;

  const cullingActive = (window.BooCanvasOverlay?.__debugCullingEnabled !== false);
  const excludedIds = getActiveDynamicExcludedIds();
  const excludedKey = buildStaticBakedExclusionKey(excludedIds);
  const sCtx = ensureStaticLayerCanvas();

  const canMatrixReuse = Boolean(
    sCtx
    && staticLayerGestureActive
    && strokes.length > 80
    && staticLayerCamera.width === cWidth
    && staticLayerCamera.height === cHeight
    && staticLayerCamera.dpr === dpr
    && staticLayerCamera.pageId === currentPageId
    && staticLayerCamera.showTeacherLayer === showTeacherLayer
    && excludedKey === ''
    && staticLayerCamera.scale > 0
  );

  const exactCacheValid = Boolean(
    sCtx
    && !staticLayerDirty
    && staticLayerCamera.width === cWidth
    && staticLayerCamera.height === cHeight
    && staticLayerCamera.dpr === dpr
    && staticLayerCamera.pageId === currentPageId
    && staticLayerCamera.showTeacherLayer === showTeacherLayer
    && excludedKey === ''
    && Math.abs(staticLayerCamera.scale - viewScale) < 1e-6
    && Math.abs(staticLayerCamera.offsetX - viewOffsetX) < 1e-3
    && Math.abs(staticLayerCamera.offsetY - viewOffsetY) < 1e-3
  );

  let renderedCount = lastCullingStats?.rendered ?? 0;
  let culledCount = lastCullingStats?.culled ?? 0;
  let cacheStatus = 'MISS';

  if (exactCacheValid) {
    // Ultra-fast 1:1 blit (< 0.5 ms)
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(staticLayerCanvas, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    staticLayerCacheHits++;
    cacheStatus = 'HIT';
  } else if (canMatrixReuse) {
    // Instant GPU matrix transform reuse during continuous pan/zoom on dense pages
    const s0 = staticLayerCamera.scale;
    const ox0 = staticLayerCamera.offsetX;
    const oy0 = staticLayerCamera.offsetY;
    const ratio = viewScale / s0;
    const tx = (cWidth / 2 + viewOffsetX) - ratio * (cWidth / 2 + ox0);
    const ty = (cHeight / 2 + viewOffsetY) - ratio * (cHeight / 2 + oy0);
    ctx.setTransform(dpr * ratio, 0, 0, dpr * ratio, dpr * tx, dpr * ty);
    ctx.drawImage(staticLayerCanvas, 0, 0, cWidth, cHeight);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    staticLayerCacheHits++;
    cacheStatus = 'HIT';
  } else if (sCtx) {
    // Rebuild offscreen static layer once with viewport culling
    sCtx.setTransform(1, 0, 0, 1, 0, 0);
    sCtx.clearRect(0, 0, staticLayerCanvas.width, staticLayerCanvas.height);
    sCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    sCtx.lineCap = 'round';
    sCtx.lineJoin = 'round';
    sCtx.miterLimit = 2;

    renderedCount = 0;
    culledCount = 0;
    staticLayerBakedIds.clear();
    for (let i = 0; i < strokes.length; i++) {
      const s = strokes[i];
      if (!s) continue;
      if (s.layer === 'teacher' && !showTeacherLayer) continue;
      if (s.type === 'note' || s.type === 'widget' || s.type === 'math' || s.type === 'stamp') continue;
      if (excludedIds.size > 0 && excludedIds.has(String(s.id))) continue;

      if (cullingActive && vp) {
        const bbox = getStrokeWorldBbox(s);
        if (bbox && (bbox.maxX < vpMinX || bbox.minX > vpMaxX || bbox.maxY < vpMinY || bbox.minY > vpMaxY)) {
          culledCount++;
          continue;
        }
      }

      renderedCount++;
      if (s.id) staticLayerBakedIds.add(String(s.id));
      drawStaticStrokeItem(sCtx, s, activeRect);
    }

    staticLayerDirty = false;
    staticLayerCamera = {
      scale: viewScale,
      offsetX: viewOffsetX,
      offsetY: viewOffsetY,
      width: cWidth,
      height: cHeight,
      dpr,
      pageId: currentPageId,
      showTeacherLayer,
      excludedKey,
    };

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(staticLayerCanvas, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    staticLayerCacheMisses++;
    cacheStatus = 'MISS';
  }

  lastCacheStatus = cacheStatus;

  // 1.5 Draw dynamic excluded objects on top (never double-rendered in staticLayerCanvas!)
  if (excludedIds.size > 0) {
    for (let i = 0; i < strokes.length; i++) {
      const s = strokes[i];
      if (!s || !excludedIds.has(String(s.id))) continue;
      if (s.layer === 'teacher' && !showTeacherLayer) continue;
      if (s.type === 'note' || s.type === 'widget' || s.type === 'math' || s.type === 'stamp') continue;
      if (s.layer === 'teacher') {
        ctx.save();
        ctx.shadowColor = '#f59e0b';
        ctx.shadowBlur = 14;
        drawStroke(s, activeRect);
        ctx.restore();
      } else {
        drawStroke(s, activeRect);
      }
    }
  }

  lastCullingStats = {
    total: strokes.length,
    rendered: renderedCount,
    culled: culledCount,
    cullingActive,
    cacheStatus,
  };

  if (remoteLiveStrokes.size > 0) {
    remoteLiveStrokes.forEach((s) => {
      if (remoteLiveStrokeDedicatedPreview.has(s)) return;
      if (s.layer === 'teacher' && !showTeacherLayer) return;
      if (s.page_id && s.page_id !== currentPageId) return;
      if (strokes.some((existing) => existing.id === s.id)) return;
      if (s.type === 'note' || s.type === 'widget' || s.type === 'math' || s.type === 'stamp') return;
      drawStroke(s, activeRect);
    });
  }

  // 2. Draw smart alignment guides
  if (activeGuides.length > 0) {
    ctx.save();
    ctx.strokeStyle = '#6366f1';
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    activeGuides.forEach((g) => {
      ctx.beginPath();
      if (g.type === 'v') {
        ctx.moveTo(g.pos, 0);
        ctx.lineTo(g.pos, canvas.height / dpr);
      } else {
        ctx.moveTo(0, g.pos);
        ctx.lineTo(canvas.width / dpr, g.pos);
      }
      ctx.stroke();
    });
    ctx.restore();
  }

  // 2.5 Draw remote object soft-lock badges ("Двигает <Имя>")
  pruneExpiredRemoteObjectLocks();
  if (remoteObjectLocks.size > 0) {
    const myUid = getCurrentUserId();
    ctx.save();
    remoteObjectLocks.forEach((lockInfo, objId) => {
      if (!lockInfo) return;
      if (myUid !== null && myUid !== undefined && String(lockInfo.userId) === String(myUid)) return;
      const lockedStroke = strokes.find((s) => String(s?.id || '') === String(objId));
      if (!lockedStroke) return;
      const b = typeof getStrokeScreenBounds === 'function' ? getStrokeScreenBounds(lockedStroke) : null;
      if (!b) return;
      const pad = 4;
      const rx = b.x - pad;
      const ry = b.y - pad;
      const rw = Math.max(20, b.w + pad * 2);
      const rh = Math.max(20, b.h + pad * 2);
      ctx.strokeStyle = '#f59e0b';
      ctx.lineWidth = 2;
      ctx.setLineDash([5, 4]);
      ctx.strokeRect(rx, ry, rw, rh);
      ctx.setLineDash([]);
      const label = `Двигает ${String(lockInfo.name || 'Участник').slice(0, 24)}`;
      ctx.font = '600 11px Inter, system-ui, -apple-system, sans-serif';
      const tw = ctx.measureText(label).width;
      const px = Math.max(4, rx);
      const py = Math.max(4, ry - 22);
      ctx.fillStyle = '#fef3c7';
      ctx.strokeStyle = '#f59e0b';
      ctx.lineWidth = 1;
      ctx.beginPath();
      if (typeof ctx.roundRect === 'function') {
        ctx.roundRect(px, py, tw + 12, 18, 6);
      } else {
        ctx.rect(px, py, tw + 12, 18);
      }
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#92400e';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, px + 6, py + 9.5);
    });
    ctx.restore();
  }

  // 4. Synchronize DOM sticky notes and interactive widgets
  syncDomWidgets(activeRect);
  updateMinimap();
  window.renderStudentViewportIndicators?.();

  const _frameMs = performance.now() - _frameStart;
  perfLastFrameMs = _frameMs;
  if (perfHudEnabled) {
    updatePerfHud(_frameMs, strokes.length, renderedCount, cacheStatus);
  }
}

let redrawScheduled = false;
function scheduleRedraw() {
  if (redrawScheduled) return;
  redrawScheduled = true;
  requestAnimationFrame(() => {
    redrawScheduled = false;
    redraw();
  });
}

function requestRedraw() {
  scheduleRedraw();
}

function drawStroke(s, activeRect) {
  if (!s.points || s.points.length < 1) return;
  const screenPoints = s.points.map((p) => pointToScreen(p, s, activeRect));

  ctx.save();

  // Line Styles: Solid, Dashed, Dotted
  if (s.style === 'dashed') ctx.setLineDash([8, 6]);
  else if (s.style === 'dotted') ctx.setLineDash([2, 4]);
  else ctx.setLineDash([]);

  // Eraser Stroke
  if (s.eraser) {
    ctx.globalCompositeOperation = 'destination-out';
    ctx.strokeStyle = 'rgba(0,0,0,1)';
    ctx.fillStyle = 'rgba(0,0,0,1)';
    ctx.lineWidth = (s.width || eraserSize || 24) * viewScale;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    if (screenPoints.length === 1) {
      ctx.arc(screenPoints[0].x, screenPoints[0].y, ((s.width || eraserSize || 24) * viewScale) / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      screenPoints.forEach((point, index) => {
        if (index === 0) ctx.moveTo(point.x, point.y);
        else ctx.lineTo(point.x, point.y);
      });
      ctx.stroke();
    }
    ctx.restore();
    return;
  }

  // Highlighter
  if (s.type === 'highlighter') {
    ctx.globalCompositeOperation = 'multiply';
    ctx.globalAlpha = s.opacity || 0.38;
    ctx.strokeStyle = s.color || highlighterColor;
    ctx.lineWidth = Math.max(14, (s.width || 6) * 3.5) * viewScale;
    ctx.beginPath();
    screenPoints.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point.x, point.y);
      else ctx.lineTo(point.x, point.y);
    });
    ctx.stroke();
    ctx.restore();
    return;
  }

  ctx.globalCompositeOperation = 'source-over';
  ctx.strokeStyle = s.color || '#000';
  ctx.lineWidth = (s.width || s.size || 3) * viewScale;

  // Text Object
  if (s.type === 'text') {
    ctx.fillStyle = s.color || '#000';
    const fSize = Math.max(12, Number(s.fontSize) || 20) * viewScale;
    ctx.font = `600 ${fSize}px system-ui, sans-serif`;
    ctx.textBaseline = 'top';
    ctx.fillText(String(s.text || ''), screenPoints[0].x, screenPoints[0].y);
    ctx.restore();
    return;
  }

  // Math Formula on Canvas
  if (s.type === 'math') {
    ctx.fillStyle = s.color || '#0f172a';
    const fSize = Math.max(14, Number(s.fontSize) || 20) * viewScale;
    ctx.font = `italic ${fSize}px "KaTeX_Main", "Times New Roman", serif`;
    ctx.textBaseline = 'top';
    ctx.fillText(String(s.latex || ''), screenPoints[0].x, screenPoints[0].y);
    ctx.restore();
    return;
  }

  // Image Object
  if (s.type === 'image') {
    const [start, end] = screenPoints;
    if (start && end) {
      const x = Math.min(start.x, end.x);
      const y = Math.min(start.y, end.y);
      const w = Math.abs(end.x - start.x);
      const h = Math.abs(end.y - start.y);
      let cached = imageCache.get(s.src);
      if (!cached) {
        cached = new Image();
        cached.src = s.src;
        cached.onload = () => {
          markStaticLayerDirty();
          scheduleRedraw();
        };
        imageCache.set(s.src, cached);
      }
      if (cached instanceof HTMLImageElement && cached.complete && cached.naturalWidth > 0) {
        try {
          ctx.drawImage(cached, x, y, w, h);
        } catch (_) {}
      }
    }
    ctx.restore();
    return;
  }

  // Connectors, Lines & Arrows
  if (s.type === 'connector' || ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(s.shape)) {
    const [start, end] = screenPoints;
    if (start && end) {
      ctx.beginPath();
      if (s.shape === 'curved-arrow') {
        const midX = (start.x + end.x) / 2;
        const midY = Math.min(start.y, end.y) - 30 * viewScale;
        ctx.moveTo(start.x, start.y);
        ctx.quadraticCurveTo(midX, midY, end.x, end.y);
      } else {
        ctx.moveTo(start.x, start.y);
        ctx.lineTo(end.x, end.y);
      }
      ctx.stroke();

      // Arrow head at end point (only for arrows, not plain lines)
      if (s.shape !== 'line') {
        const angle = Math.atan2(end.y - start.y, end.x - start.x);
        const headLen = Math.max(10 * viewScale, (s.width || 3) * 3 * viewScale);
        ctx.beginPath();
        ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - headLen * Math.cos(angle - Math.PI / 6), end.y - headLen * Math.sin(angle - Math.PI / 6));
        ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - headLen * Math.cos(angle + Math.PI / 6), end.y - headLen * Math.sin(angle + Math.PI / 6));
        ctx.stroke();

        // Double arrow head at start point
        if (s.shape === 'double-arrow') {
          ctx.beginPath();
          ctx.moveTo(start.x, start.y);
          ctx.lineTo(start.x + headLen * Math.cos(angle - Math.PI / 6), start.y + headLen * Math.sin(angle - Math.PI / 6));
          ctx.moveTo(start.x, start.y);
          ctx.lineTo(start.x + headLen * Math.cos(angle + Math.PI / 6), start.y + headLen * Math.sin(angle + Math.PI / 6));
          ctx.stroke();
        }
      }
    }
    ctx.restore();
    return;
  }

  // 2D & 3D Shapes
  if (s.type === 'shape') {
    const [start, end] = screenPoints;
    if (!start || !end) {
      ctx.restore();
      return;
    }
    const x = Math.min(start.x, end.x);
    const y = Math.min(start.y, end.y);
    const w = Math.abs(end.x - start.x);
    const h = Math.abs(end.y - start.y);

    ctx.beginPath();

    if (s.shape === 'rectangle' || s.shape === 'process') {
      ctx.rect(x, y, w, h);
    } else if (s.shape === 'square') {
      const sDim = Math.min(w, h);
      ctx.rect(x, y, sDim, sDim);
    } else if (s.shape === 'rounded-rect' || s.shape === 'terminal') {
      const r = Math.min(16 * viewScale, w / 2, h / 2);
      if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
      else ctx.rect(x, y, w, h);
    } else if (s.shape === 'circle') {
      const rad = Math.min(w, h) / 2;
      ctx.arc(x + rad, y + rad, Math.max(0.5, rad), 0, Math.PI * 2);
    } else if (s.shape === 'ellipse') {
      ctx.ellipse(x + w / 2, y + h / 2, Math.max(0.5, w / 2), Math.max(0.5, h / 2), 0, 0, Math.PI * 2);
    } else if (s.shape === 'semicircle') {
      ctx.ellipse(x + w / 2, y + h, Math.max(0.5, w / 2), Math.max(0.5, h), 0, Math.PI, Math.PI * 2);
      ctx.closePath();
    } else if (s.shape === 'sector') {
      ctx.moveTo(x + w / 2, y + h / 2);
      ctx.arc(x + w / 2, y + h / 2, Math.min(w, h) / 2, -Math.PI / 4, Math.PI * 1.15);
      ctx.closePath();
    } else if (s.shape === 'triangle') {
      ctx.moveTo(x + w / 2, y);
      ctx.lineTo(x + w, y + h);
      ctx.lineTo(x, y + h);
      ctx.closePath();
    } else if (s.shape === 'right-triangle') {
      ctx.moveTo(x, y);
      ctx.lineTo(x, y + h);
      ctx.lineTo(x + w, y + h);
      ctx.closePath();
    } else if (s.shape === 'equilateral-triangle') {
      const side = Math.min(w, h);
      const triH = (Math.sqrt(3) / 2) * side;
      const triY = y + (h - triH) / 2;
      ctx.moveTo(x + w / 2, triY);
      ctx.lineTo(x + w / 2 + side / 2, triY + triH);
      ctx.lineTo(x + w / 2 - side / 2, triY + triH);
      ctx.closePath();
    } else if (s.shape === 'rhombus' || s.shape === 'decision') {
      ctx.moveTo(x + w / 2, y);
      ctx.lineTo(x + w, y + h / 2);
      ctx.lineTo(x + w / 2, y + h);
      ctx.lineTo(x, y + h / 2);
      ctx.closePath();
    } else if (s.shape === 'parallelogram' || s.shape === 'io') {
      const skew = w * 0.22;
      ctx.moveTo(x + skew, y);
      ctx.lineTo(x + w, y);
      ctx.lineTo(x + w - skew, y + h);
      ctx.lineTo(x, y + h);
      ctx.closePath();
    } else if (s.shape === 'trapezoid') {
      ctx.moveTo(x + w * 0.25, y);
      ctx.lineTo(x + w * 0.75, y);
      ctx.lineTo(x + w, y + h);
      ctx.lineTo(x, y + h);
      ctx.closePath();
    } else if (s.shape === 'polygon') {
      const cx = x + w / 2, cy = y + h / 2;
      const rx = w / 2, ry = h / 2;
      for (let i = 0; i < 6; i++) {
        const a = (i * Math.PI) / 3 - Math.PI / 6;
        const px = cx + rx * Math.cos(a);
        const py = cy + ry * Math.sin(a);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
    } else if (s.shape === 'star') {
      drawStar(ctx, x + w / 2, y + h / 2, 5, w / 2, w / 4);
    } else if (s.shape === 'cloud') {
      drawCloud(ctx, x, y, w, h);
    } else if (s.shape === 'callout') {
      drawCallout(ctx, x, y, w, h);
    } else if (s.shape === 'brackets') {
      drawBrackets(ctx, start, end, s);
    } else if (s.shape === 'cube') {
      drawCube(ctx, x, y, w, h);
    } else if (s.shape === 'cylinder') {
      drawCylinder(ctx, x, y, w, h);
    } else if (s.shape === 'cone') {
      drawCone(ctx, x, y, w, h);
    } else if (s.shape === 'pyramid') {
      drawPyramid(ctx, x, y, w, h);
    } else if (s.shape === 'line') {
      ctx.moveTo(start.x, start.y);
      ctx.lineTo(end.x, end.y);
    }

    if (s.fill && s.fill !== 'none' && !['line', 'brackets', 'cube', 'cylinder', 'cone', 'pyramid'].includes(s.shape)) {
      ctx.fillStyle = s.fillColor || s.color || penColor;
      ctx.globalAlpha = s.fill === 'semi' ? 0.25 : 0.88;
      ctx.fill();
      ctx.globalAlpha = s.opacity || 1;
    }

    ctx.stroke();
    ctx.restore();
    return;
  }

  // Freehand Stroke with Specialized Brush Physics & Rendering
  const bType = s.brush || (s.style === 'sketch' ? 'pencil' : 'ballpoint');
  if (bType === 'fountain_pen') {
    drawFountainPenStroke(ctx, screenPoints, s, viewScale);
  } else if (bType === 'pencil') {
    drawPencilStroke(ctx, screenPoints, s, viewScale);
  } else if (bType === 'brush' || bType === 'watercolor') {
    drawWatercolorBrushStroke(ctx, screenPoints, s, viewScale);
  } else if (bType === 'felt_tip') {
    drawFeltTipStroke(ctx, screenPoints, s, viewScale);
  } else if (bType === 'neon') {
    drawNeonStroke(ctx, screenPoints, s, viewScale);
  } else if (bType === 'airbrush') {
    drawAirbrushStroke(ctx, screenPoints, s, viewScale, activeRect);
  } else if (bType === 'dashed_pen' || s.style === 'dashed') {
    drawDashedPenStroke(ctx, screenPoints, s, viewScale);
  } else {
    drawBallpointStroke(ctx, screenPoints, s, viewScale);
  }
  ctx.restore();
}

// --- Specialized Brush Rendering Engines ---

function getBrushDefaultWidth(brushType, currentTool) {
  if (currentTool === 'eraser_stroke' || currentTool === 'eraser' || currentTool === 'eraser_object') return eraserSize;
  if (brushType === 'highlighter' || currentTool === 'highlighter') return Math.max(16, penSize * 3.5);
  if (brushType === 'airbrush') return Math.max(16, penSize * 3.5);
  if (brushType === 'brush' || brushType === 'watercolor') return Math.max(7, penSize * 2.2);
  if (brushType === 'felt_tip') return Math.max(5, penSize * 1.5);
  if (brushType === 'fountain_pen') return Math.max(4, penSize * 1.3);
  if (brushType === 'neon') return Math.max(4, penSize * 1.2);
  if (brushType === 'pencil') return Math.max(1.8, penSize * 0.85);
  if (brushType === 'ballpoint' || brushType === 'pen') return Math.max(1.5, penSize * 0.9);
  if (brushType === 'dashed_pen') return Math.max(2, penSize);
  return penSize;
}

function getBrushDefaultOpacity(brushType, currentTool) {
  if (brushType === 'highlighter' || currentTool === 'highlighter') return 0.38;
  if (brushType === 'airbrush') return 0.75;
  if (brushType === 'brush' || brushType === 'watercolor') return 0.65;
  if (brushType === 'pencil') return 0.72;
  if (brushType === 'felt_tip') return 0.85;
  return penOpacity || 1;
}

function drawFountainPenStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const baseW = Math.max(2, (s.width || 4) * scale);
  const color = s.color || '#0f172a';
  c.fillStyle = color;
  c.globalAlpha = s.opacity || 0.95;

  if (points.length === 1) {
    c.beginPath();
    c.arc(points[0].x, points[0].y, baseW * 0.4, 0, Math.PI * 2);
    c.fill();
    return;
  }

  const angle = Math.PI / 4; // 45 degree calligraphy chisel cut
  const cosA = Math.cos(angle);
  const sinA = Math.sin(angle);

  for (let i = 0; i < points.length - 1; i++) {
    const p1 = points[i];
    const p2 = points[i + 1];
    const moveAngle = Math.atan2(p2.y - p1.y, p2.x - p1.x);
    const factor = Math.max(0.2, Math.abs(Math.sin(moveAngle - angle)));
    const w = baseW * factor;
    const ox = (w / 2) * cosA;
    const oy = (w / 2) * sinA;

    c.beginPath();
    c.moveTo(p1.x - ox, p1.y - oy);
    c.lineTo(p1.x + ox, p1.y + oy);
    c.lineTo(p2.x + ox, p2.y + oy);
    c.lineTo(p2.x - ox, p2.y - oy);
    c.closePath();
    c.fill();

    c.beginPath();
    c.arc(p2.x, p2.y, w * 0.35, 0, Math.PI * 2);
    c.fill();
  }
}

function strokeHasVariablePressure(points) {
  if (!Array.isArray(points) || points.length < 2) return false;
  let minP = Infinity;
  let maxP = -Infinity;
  let seen = 0;
  for (let i = 0; i < points.length; i++) {
    const raw = points[i]?.p;
    if (typeof raw !== 'number' || !Number.isFinite(raw)) continue;
    const p = raw < 0.15 ? 0.15 : (raw > 1 ? 1 : raw);
    if (p < minP) minP = p;
    if (p > maxP) maxP = p;
    seen++;
    if (seen >= 2 && (maxP - minP) > 0.02) return true;
  }
  return false;
}

function drawVariableWidthQuadratic(c, points, baseW) {
  let prevMidX = points[0].x;
  let prevMidY = points[0].y;
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1];
    const curr = points[i];
    const midX = (prev.x + curr.x) / 2;
    const midY = (prev.y + curr.y) / 2;
    const rawP = (typeof curr.p === 'number' && Number.isFinite(curr.p)) ? curr.p : 0.5;
    const clampedP = rawP < 0.15 ? 0.15 : (rawP > 1 ? 1 : rawP);
    // Modulate stroke width softly (~±35% around baseW)
    c.lineWidth = Math.max(0.75, baseW * (0.65 + clampedP * 0.7));
    c.beginPath();
    c.moveTo(prevMidX, prevMidY);
    c.quadraticCurveTo(prev.x, prev.y, midX, midY);
    c.stroke();
    prevMidX = midX;
    prevMidY = midY;
  }
  const last = points[points.length - 1];
  const lastP = (typeof last.p === 'number' && Number.isFinite(last.p)) ? last.p : 0.5;
  const clampedLast = lastP < 0.15 ? 0.15 : (lastP > 1 ? 1 : lastP);
  c.lineWidth = Math.max(0.75, baseW * (0.65 + clampedLast * 0.7));
  c.beginPath();
  c.moveTo(prevMidX, prevMidY);
  c.lineTo(last.x, last.y);
  c.stroke();
}

function drawBallpointStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const baseW = Math.max(1, (s.width || 2) * scale);
  c.strokeStyle = s.color || '#0f172a';
  c.fillStyle = s.color || '#0f172a';
  c.lineWidth = baseW;
  c.lineCap = 'round';
  c.lineJoin = 'round';
  c.globalAlpha = s.opacity || 0.95;

  if (points.length === 1) {
    c.beginPath();
    c.arc(points[0].x, points[0].y, baseW / 2, 0, Math.PI * 2);
    c.fill();
    return;
  }
  if (strokeHasVariablePressure(points)) {
    drawVariableWidthQuadratic(c, points, baseW);
    return;
  }
  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else {
      const prev = points[i - 1];
      c.quadraticCurveTo(prev.x, prev.y, (prev.x + p.x) / 2, (prev.y + p.y) / 2);
    }
  });
  c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
  c.stroke();
}

function drawPencilStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const w = Math.max(1.2, (s.width || 2) * scale);
  const color = s.color || '#334155';
  c.strokeStyle = color;
  c.fillStyle = color;
  c.lineCap = 'round';
  c.lineJoin = 'round';

  if (points.length === 1) {
    c.globalAlpha = (s.opacity || 0.72);
    c.beginPath();
    c.arc(points[0].x, points[0].y, w * 0.6, 0, Math.PI * 2);
    c.fill();
    return;
  }

  // 1. Organic graphite line with slight texture jitter
  c.globalAlpha = (s.opacity || 0.72) * 0.75;
  c.lineWidth = w;
  c.beginPath();
  points.forEach((p, i) => {
    const jx = Math.sin(i * 12.9898 + p.x * 0.05) * 0.35 * scale;
    const jy = Math.cos(i * 78.233 + p.y * 0.05) * 0.35 * scale;
    if (i === 0) c.moveTo(p.x + jx, p.y + jy);
    else c.lineTo(p.x + jx, p.y + jy);
  });
  c.stroke();

  // 2. Paper grain graphite speckles along the stroke path
  c.globalAlpha = 0.25;
  for (let i = 0; i < points.length - 1; i += 2) {
    const p1 = points[i];
    const p2 = points[i + 1];
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const dist = Math.hypot(dx, dy);
    const steps = Math.max(1, Math.floor(dist / (4 * scale)));
    for (let sIdx = 0; sIdx <= steps; sIdx++) {
      const t = sIdx / steps;
      const seed = Math.sin((i + t) * 91.3 + p1.x * 0.5) * 10000;
      const rnd1 = (seed - Math.floor(seed)) - 0.5;
      const rnd2 = ((seed * 1.5) - Math.floor(seed * 1.5)) - 0.5;
      const gx = p1.x + dx * t + rnd1 * w * 1.5;
      const gy = p1.y + dy * t + rnd2 * w * 1.5;
      const grainR = Math.max(0.4, (w * 0.3) * (0.6 + Math.abs(rnd1)));
      c.beginPath();
      c.arc(gx, gy, grainR, 0, Math.PI * 2);
      c.fill();
    }
  }
}

function drawWatercolorBrushStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const baseW = Math.max(6, (s.width || 8) * scale);
  const color = s.color || '#4338ca';
  c.lineCap = 'round';
  c.lineJoin = 'round';

  if (points.length === 1) {
    c.fillStyle = color;
    c.globalAlpha = s.opacity || 0.6;
    c.beginPath();
    c.arc(points[0].x, points[0].y, baseW / 2, 0, Math.PI * 2);
    c.fill();
    return;
  }

  const bristleOffsets = [-0.3, 0, 0.3];
  const bristleAlphas = [0.22, 0.35, 0.22];

  bristleOffsets.forEach((bOff, bIdx) => {
    c.strokeStyle = color;
    c.globalAlpha = (s.opacity || 0.6) * bristleAlphas[bIdx];
    c.lineWidth = baseW * (0.65 + (bIdx === 1 ? 0.35 : 0));
    c.beginPath();
    points.forEach((p, i) => {
      let bx = p.x;
      let by = p.y;
      if (i < points.length - 1) {
        const next = points[i + 1];
        const nx = -(next.y - p.y);
        const ny = next.x - p.x;
        const nlen = Math.hypot(nx, ny) || 1;
        bx += (nx / nlen) * bOff * baseW * 0.4;
        by += (ny / nlen) * bOff * baseW * 0.4;
      }
      if (i === 0) c.moveTo(bx, by);
      else {
        const prev = points[i - 1];
        const midX = (prev.x + bx) / 2;
        const midY = (prev.y + by) / 2;
        c.quadraticCurveTo(prev.x, prev.y, midX, midY);
      }
    });
    c.stroke();
  });
}

function drawFeltTipStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const w = Math.max(3, (s.width || 5) * scale);
  c.strokeStyle = s.color || '#e11d48';
  c.fillStyle = s.color || '#e11d48';
  c.lineWidth = w;
  c.lineCap = 'round';
  c.lineJoin = 'round';
  c.globalAlpha = s.opacity || 0.85;

  if (points.length === 1) {
    c.beginPath();
    c.arc(points[0].x, points[0].y, w / 2, 0, Math.PI * 2);
    c.fill();
    return;
  }
  if (strokeHasVariablePressure(points)) {
    drawVariableWidthQuadratic(c, points, w);
    return;
  }
  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else {
      const prev = points[i - 1];
      c.quadraticCurveTo(prev.x, prev.y, (prev.x + p.x) / 2, (prev.y + p.y) / 2);
    }
  });
  c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
  c.stroke();
}

function drawNeonStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  const baseW = Math.max(3, (s.width || 4) * scale);
  const color = s.color || '#06b6d4';
  c.lineCap = 'round';
  c.lineJoin = 'round';

  if (points.length === 1) {
    c.save();
    c.fillStyle = color;
    c.shadowColor = color;
    c.shadowBlur = 12 * scale;
    c.beginPath();
    c.arc(points[0].x, points[0].y, baseW, 0, Math.PI * 2);
    c.fill();
    c.restore();
    return;
  }

  // 1. Outer Glow Aura
  c.save();
  c.strokeStyle = color;
  c.shadowColor = color;
  c.shadowBlur = 12 * scale;
  c.lineWidth = baseW * 2.4;
  c.globalAlpha = 0.65;
  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else {
      const prev = points[i - 1];
      c.quadraticCurveTo(prev.x, prev.y, (prev.x + p.x) / 2, (prev.y + p.y) / 2);
    }
  });
  c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
  c.stroke();
  c.restore();

  // 2. Middle Body
  c.strokeStyle = color;
  c.lineWidth = baseW;
  c.globalAlpha = 0.9;
  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else {
      const prev = points[i - 1];
      c.quadraticCurveTo(prev.x, prev.y, (prev.x + p.x) / 2, (prev.y + p.y) / 2);
    }
  });
  c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
  c.stroke();

  // 3. Inner Bright Core
  c.strokeStyle = '#ffffff';
  c.lineWidth = Math.max(1.5, baseW * 0.35);
  c.globalAlpha = 0.95;
  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else {
      const prev = points[i - 1];
      c.quadraticCurveTo(prev.x, prev.y, (prev.x + p.x) / 2, (prev.y + p.y) / 2);
    }
  });
  c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
  c.stroke();
}

function renderAirbrushToCache(s) {
  if (!s || !s.points || s.points.length < 1) return;
  const sprayRadius = Math.max(10, (s.width || 18) * 1.5);
  const color = s.color || '#8b5cf6';
  const density = typeof s.density === 'number' ? s.density : (airbrushDensity || 0.75);

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  s.points.forEach((p) => {
    minX = Math.min(minX, p.x);
    minY = Math.min(minY, p.y);
    maxX = Math.max(maxX, p.x);
    maxY = Math.max(maxY, p.y);
  });

  const pad = Math.ceil(sprayRadius + 20);
  const w = Math.min(4096, Math.max(30, Math.ceil(maxX - minX + pad * 2)));
  const h = Math.min(4096, Math.max(30, Math.ceil(maxY - minY + pad * 2)));

  const offCanvas = document.createElement('canvas');
  offCanvas.width = w;
  offCanvas.height = h;
  const oc = offCanvas.getContext('2d');
  if (!oc) return;

  const ox = minX - pad;
  const oy = minY - pad;

  // Dabs in local offscreen coordinates
  const localPoints = s.points.map((p) => ({ x: p.x - ox, y: p.y - oy, p: p.p || 0.5 }));
  const dabs = [];
  if (localPoints.length === 1) {
    dabs.push({ x: localPoints[0].x, y: localPoints[0].y, p: localPoints[0].p });
  } else {
    const stepDist = Math.max(6, sprayRadius * 0.32);
    let accumulated = 0;
    dabs.push({ x: localPoints[0].x, y: localPoints[0].y, p: localPoints[0].p });

    for (let i = 1; i < localPoints.length; i++) {
      const prev = localPoints[i - 1];
      const curr = localPoints[i];
      const dx = curr.x - prev.x;
      const dy = curr.y - prev.y;
      const segLen = Math.hypot(dx, dy);
      if (segLen <= 0.001) continue;

      let curDist = stepDist - accumulated;
      while (curDist <= segLen) {
        const t = curDist / segLen;
        dabs.push({
          x: prev.x + dx * t,
          y: prev.y + dy * t,
          p: prev.p + (curr.p - prev.p) * t,
        });
        curDist += stepDist;
      }
      accumulated = segLen - (curDist - stepDist);
    }
  }

  const particlesPerDab = Math.max(10, Math.round(20 * density * Math.min(2.2, sprayRadius / 15)));
  const outerParticles = [];
  const coreParticles = [];

  for (let k = 0; k < dabs.length; k++) {
    const dab = dabs[k];
    const r = sprayRadius * (0.75 + dab.p * 0.45);

    for (let d = 0; d < particlesPerDab; d++) {
      const h1 = Math.sin(k * 127.1 + d * 311.7) * 43758.5453;
      const rnd1 = h1 - Math.floor(h1);

      const h2 = Math.cos(k * 269.5 + d * 183.3) * 43758.5453;
      const rnd2 = h2 - Math.floor(h2);

      const rndAng = rnd1 * Math.PI * 2;
      const rndR = Math.pow(rnd2, 0.72) * r;
      const dotX = dab.x + Math.cos(rndAng) * rndR;
      const dotY = dab.y + Math.sin(rndAng) * rndR;

      const distNorm = rndR / r;
      const dotSize = Math.max(0.65, (0.95 + rnd1 * 1.5) * (0.55 + (1 - distNorm) * 0.65));

      if (distNorm > 0.55) {
        outerParticles.push({ x: dotX, y: dotY, r: dotSize });
      } else {
        coreParticles.push({ x: dotX, y: dotY, r: dotSize });
      }
    }
  }

  oc.fillStyle = color;

  // Outer mist
  if (outerParticles.length > 0) {
    oc.globalAlpha = Math.min(0.85, (s.opacity || 0.65) * 0.35 * (0.5 + density * 0.5));
    oc.beginPath();
    for (let i = 0; i < outerParticles.length; i++) {
      const pt = outerParticles[i];
      oc.moveTo(pt.x + pt.r, pt.y);
      oc.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
    }
    oc.fill();
  }

  // Dense core
  if (coreParticles.length > 0) {
    oc.globalAlpha = Math.min(0.95, (s.opacity || 0.65) * 0.82 * (0.55 + density * 0.45));
    oc.beginPath();
    for (let i = 0; i < coreParticles.length; i++) {
      const pt = coreParticles[i];
      oc.moveTo(pt.x + pt.r, pt.y);
      oc.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
    }
    oc.fill();
  }

  s._cacheCanvas = offCanvas;
  s._cacheOrigin = { x: ox, y: oy, w: w, h: h };
}

function drawAirbrushStroke(c, points, s, scale, activeRect) {
  if (!s || !s.points || s.points.length < 1) return;

  if (!(s._cacheCanvas instanceof HTMLCanvasElement)) {
    renderAirbrushToCache(s);
  }

  if ((s._cacheCanvas instanceof HTMLCanvasElement) && s._cacheOrigin) {
    try {
      const sp = pointToScreen({ x: s._cacheOrigin.x, y: s._cacheOrigin.y }, s, activeRect);
      const sw = s._cacheOrigin.w * scale;
      const sh = s._cacheOrigin.h * scale;
      c.drawImage(s._cacheCanvas, sp.x, sp.y, sw, sh);
    } catch (err) {
      console.warn('drawAirbrushStroke drawImage error:', err);
    }
  }
}

function drawDashedPenStroke(c, points, s, scale) {
  if (!points || points.length < 1) return;
  c.strokeStyle = s.color || '#0f172a';
  c.lineWidth = Math.max(1.5, (s.width || 2) * scale);
  c.lineCap = 'butt';
  c.lineJoin = 'miter';
  c.globalAlpha = s.opacity || 1;
  c.setLineDash([8 * scale, 5 * scale]);

  c.beginPath();
  points.forEach((p, i) => {
    if (i === 0) c.moveTo(p.x, p.y);
    else c.lineTo(p.x, p.y);
  });
  c.stroke();
  c.setLineDash([]);
}

// --- 3D Shape Drawing Helpers ---

function drawCube(c, x, y, w, h) {
  const d = Math.min(w, h) * 0.3;
  // Front face
  c.rect(x, y + d, w - d, h - d);
  // Top face
  c.moveTo(x, y + d);
  c.lineTo(x + d, y);
  c.lineTo(x + w, y);
  c.lineTo(x + w - d, y + d);
  // Right face
  c.lineTo(x + w - d, y + h);
  c.lineTo(x + w, y + h - d);
  c.lineTo(x + w, y);
}

function drawCylinder(c, x, y, w, h) {
  const ry = h * 0.15;
  // Top ellipse
  c.ellipse(x + w / 2, y + ry, w / 2, ry, 0, 0, Math.PI * 2);
  // Sides
  c.moveTo(x, y + ry);
  c.lineTo(x, y + h - ry);
  c.moveTo(x + w, y + ry);
  c.lineTo(x + w, y + h - ry);
  // Bottom ellipse half
  c.ellipse(x + w / 2, y + h - ry, w / 2, ry, 0, 0, Math.PI);
}

function drawCone(c, x, y, w, h) {
  const ry = h * 0.15;
  // Apex to bottom base
  c.moveTo(x + w / 2, y);
  c.lineTo(x, y + h - ry);
  c.moveTo(x + w / 2, y);
  c.lineTo(x + w, y + h - ry);
  // Base ellipse
  c.ellipse(x + w / 2, y + h - ry, w / 2, ry, 0, 0, Math.PI);
}

function drawPyramid(c, x, y, w, h) {
  // Apex
  const apexX = x + w / 2;
  const apexY = y;
  // Base points
  c.moveTo(apexX, apexY);
  c.lineTo(x, y + h);
  c.lineTo(x + w * 0.8, y + h);
  c.lineTo(apexX, apexY);
  c.lineTo(x + w, y + h * 0.85);
  c.lineTo(x + w * 0.8, y + h);
}

function drawStar(c, cx, cy, spikes, outerRadius, innerRadius) {
  let rot = (Math.PI / 2) * 3;
  let x = cx;
  let y = cy;
  const step = Math.PI / spikes;

  c.moveTo(cx, cy - outerRadius);
  for (let i = 0; i < spikes; i++) {
    x = cx + Math.cos(rot) * outerRadius;
    y = cy + Math.sin(rot) * outerRadius;
    c.lineTo(x, y);
    rot += step;
    x = cx + Math.cos(rot) * innerRadius;
    y = cy + Math.sin(rot) * innerRadius;
    c.lineTo(x, y);
    rot += step;
  }
  c.lineTo(cx, cy - outerRadius);
  c.closePath();
}

function drawCloud(c, x, y, w, h) {
  const r = Math.min(w, h) * 0.22;
  c.moveTo(x + r, y + h - r);
  c.arc(x + r, y + h - r, r, Math.PI * 0.5, Math.PI * 1.5);
  c.arc(x + w * 0.35, y + r * 1.1, r * 1.15, Math.PI * 0.9, Math.PI * 1.9);
  c.arc(x + w * 0.68, y + r * 1.05, r * 1.25, Math.PI * 1.2, Math.PI * 0.1);
  c.arc(x + w - r, y + h - r, r, Math.PI * 1.5, Math.PI * 0.5);
  c.closePath();
}

function drawCallout(c, x, y, w, h) {
  const bubbleH = h * 0.76;
  const r = Math.min(12, w * 0.1, bubbleH * 0.25);
  c.moveTo(x + r, y);
  c.lineTo(x + w - r, y);
  c.arcTo(x + w, y, x + w, y + r, r);
  c.lineTo(x + w, y + bubbleH - r);
  c.arcTo(x + w, y + bubbleH, x + w - r, y + bubbleH, r);
  c.lineTo(x + w * 0.45, y + bubbleH);
  c.lineTo(x + w * 0.22, y + h);
  c.lineTo(x + w * 0.28, y + bubbleH);
  c.lineTo(x + r, y + bubbleH);
  c.arcTo(x, y + bubbleH, x, y + bubbleH - r, r);
  c.lineTo(x, y + r);
  c.arcTo(x, y, x + r, y, r);
  c.closePath();
}

function drawBrackets(c, start, end, s) {
  if (!start) return;
  const pEnd = end || { x: start.x + 40, y: start.y + 120 };
  const x = Math.min(start.x, pEnd.x);
  const y = Math.min(start.y, pEnd.y);
  const w = Math.max(12, Math.abs(pEnd.x - start.x));
  const h = Math.max(12, Math.abs(pEnd.y - start.y));

  // Horizontal if width noticeably exceeds height, otherwise vertical
  const isHorizontal = w > h * 1.15;
  const flipH = !!(s && s.flipH);
  const flipV = !!(s && s.flipV);

  if (isHorizontal) {
    // Horizontal curly brace: top brace (⏞) or bottom brace (⏟)
    let pointUp = start.y <= pEnd.y;
    if (flipV) pointUp = !pointUp;

    const midX = x + w / 2;
    const cornerR = Math.min(18, w * 0.15, h * 0.4);
    const peakW = Math.min(24, w * 0.2);

    if (pointUp) {
      // Peak at top (y), endpoints at bottom (y + h)
      const peakY = y;
      const baseY = y + h;
      const armY = y + h * 0.5;

      c.moveTo(x, baseY);
      c.bezierCurveTo(x + cornerR, baseY, x + cornerR, armY, midX - peakW, armY);
      c.bezierCurveTo(midX - peakW * 0.4, armY, midX - 3, peakY, midX, peakY);
      c.bezierCurveTo(midX + 3, peakY, midX + peakW * 0.4, armY, midX + peakW, armY);
      c.bezierCurveTo(x + w - cornerR, armY, x + w - cornerR, baseY, x + w, baseY);
    } else {
      // Peak at bottom (y + h), endpoints at top (y)
      const peakY = y + h;
      const baseY = y;
      const armY = y + h * 0.5;

      c.moveTo(x, baseY);
      c.bezierCurveTo(x + cornerR, baseY, x + cornerR, armY, midX - peakW, armY);
      c.bezierCurveTo(midX - peakW * 0.4, armY, midX - 3, peakY, midX, peakY);
      c.bezierCurveTo(midX + 3, peakY, midX + peakW * 0.4, armY, midX + peakW, armY);
      c.bezierCurveTo(x + w - cornerR, armY, x + w - cornerR, baseY, x + w, baseY);
    }
  } else {
    // Vertical curly brace: left brace ({) or right brace (})
    let pointLeft = start.x <= pEnd.x;
    if (flipH) pointLeft = !pointLeft;

    const midY = y + h / 2;
    const cornerR = Math.min(18, h * 0.15, w * 0.4);
    const peakH = Math.min(24, h * 0.2);

    if (pointLeft) {
      // Left brace {: peak points left (x), endpoints at right (x + w)
      const peakX = x;
      const baseX = x + w;
      const armX = x + w * 0.5;

      c.moveTo(baseX, y);
      c.bezierCurveTo(baseX, y + cornerR, armX, y + cornerR, armX, midY - peakH);
      c.bezierCurveTo(armX, midY - peakH * 0.4, peakX, midY - 3, peakX, midY);
      c.bezierCurveTo(peakX, midY + 3, armX, midY + peakH * 0.4, armX, midY + peakH);
      c.bezierCurveTo(armX, y + h - cornerR, baseX, y + h - cornerR, baseX, y + h);
    } else {
      // Right brace }: peak points right (x + w), endpoints at left (x)
      const peakX = x + w;
      const baseX = x;
      const armX = x + w * 0.5;

      c.moveTo(baseX, y);
      c.bezierCurveTo(baseX, y + cornerR, armX, y + cornerR, armX, midY - peakH);
      c.bezierCurveTo(armX, midY - peakH * 0.4, peakX, midY - 3, peakX, midY);
      c.bezierCurveTo(peakX, midY + 3, armX, midY + peakH * 0.4, armX, midY + peakH);
      c.bezierCurveTo(armX, y + h - cornerR, baseX, y + h - cornerR, baseX, y + h);
    }
  }
}

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// --- DOM Widgets Syncing ---

function syncDomWidgets(activeRect) {
  if (!objectLayer) return;
  const curActiveRect = activeRect || getActiveTaskContentRect();

  const domStrokes = strokes.filter((s) => s.type === 'note' || s.type === 'widget' || s.type === 'math' || s.type === 'stamp');
  const existingIds = new Set(domStrokes.map((s) => s.id));

  Array.from(objectLayer.querySelectorAll('.boo-canvas-sticky-note, .boo-canvas-widget, .boo-canvas-math-card, .boo-canvas-stamp-item')).forEach((el) => {
    if (!existingIds.has(el.dataset.objId)) {
      el.remove();
    }
  });

  domStrokes.forEach((item) => {
    const strokeIndex = strokes.findIndex((s) => s.id === item.id);
    let el = objectLayer.querySelector(`[data-obj-id="${item.id}"]`);
    if (!el) {
      if (item.type === 'note') {
        el = createNoteDom(item);
      } else if (item.type === 'math') {
        el = createMathDom(item);
      } else if (item.type === 'stamp') {
        el = createStampDom(item);
      } else {
        el = createWidgetDom(item);
      }
      objectLayer.appendChild(el);
    } else if (item.type === 'math') {
      updateMathCardContent(el, item);
    }

    if (item.layer === 'teacher' && !showTeacherLayer) {
      el.style.display = 'none';
      return;
    } else {
      el.style.display = '';
    }

    // Update position and dimensions
    const p1 = pointToScreen(item.points[0], item, curActiveRect);

    if (item.type === 'stamp') {
      const stampScale = (item.stampScale || 1.0) * viewScale;
      el.style.left = `${p1.x}px`;
      el.style.top = `${p1.y}px`;
      el.style.transformOrigin = 'top left';
      el.style.transform = `${item.rotation ? `rotate(${item.rotation}deg) ` : ''}scale(${stampScale})`;
      el.style.zIndex = `${Math.max(2, strokeIndex + 2)}`;
      el.classList.toggle('is-selected', selectedIds.has(item.id));
      return;
    }

    if (item.type === 'note') {
      const noteW = item.width || 190;
      const noteH = item.height || 130;
      el.style.left = `${p1.x}px`;
      el.style.top = `${p1.y}px`;
      el.style.width = `${noteW}px`;
      el.style.height = `${noteH}px`;
      el.style.fontSize = '14px';
      el.style.zIndex = `${Math.max(2, strokeIndex + 2)}`;
      el.style.transformOrigin = 'top left';
      el.style.transform = `${item.rotation ? `rotate(${item.rotation}deg) ` : ''}scale(${viewScale})`;
      el.classList.toggle('is-selected', selectedIds.has(item.id));
      if (typeof el._onResize === 'function') {
        el._onResize(noteW, noteH);
      }
      return;
    }

    if (item.type === 'math') {
      el.style.left = `${p1.x}px`;
      el.style.top = `${p1.y}px`;
      el.style.zIndex = `${Math.max(2, strokeIndex + 2)}`;
      el.style.transformOrigin = 'top left';
      el.style.transform = `${item.rotation ? `rotate(${item.rotation}deg) ` : ''}scale(${viewScale})`;
      el.classList.toggle('is-selected', selectedIds.has(item.id));
      let layoutBounds = item.layoutBounds;
      if (layoutBounds === null) {
        el.style.width = '';
        el.style.height = '';
        const cardW = Math.max(60, el.offsetWidth || 120);
        const cardH = Math.max(36, el.offsetHeight || 44);
        layoutBounds = {
          width: cardW / Math.max(viewScale, 0.1),
          height: cardH / Math.max(viewScale, 0.1),
        };
        item.layoutBounds = layoutBounds;
        item.points[1] = {
          x: item.points[0].x + layoutBounds.width,
          y: item.points[0].y + layoutBounds.height,
        };
      } else if (!layoutBounds && item.points[1]) {
        layoutBounds = {
          width: Math.max(60, Math.abs(item.points[1].x - item.points[0].x)),
          height: Math.max(36, Math.abs(item.points[1].y - item.points[0].y)),
        };
      }
      if (layoutBounds) {
        el.style.width = `${layoutBounds.width}px`;
        el.style.height = `${layoutBounds.height}px`;
      }
      return;
    }

    // DOM Widget (graph, interactive block)
    const pt1 = item.points[0];
    const pt2 = item.points[1] || { x: pt1.x + 240, y: pt1.y + 160 };
    const worldW = Math.max(140, Math.abs(pt2.x - pt1.x));
    const worldH = Math.max(90, Math.abs(pt2.y - pt1.y));

    el.style.left = `${p1.x}px`;
    el.style.top = `${p1.y}px`;
    el.style.width = `${worldW}px`;
    el.style.height = `${worldH}px`;
    el.style.zIndex = `${Math.max(2, strokeIndex + 2)}`;
    el.style.transformOrigin = 'top left';
    el.style.transform = `${item.rotation ? `rotate(${item.rotation}deg) ` : ''}scale(${viewScale})`;
    el.classList.toggle('is-selected', selectedIds.has(item.id));
    if (typeof el._onResize === 'function') {
      el._onResize(worldW, worldH);
    }
  });
}

function createStampDom(stamp) {
  const el = document.createElement('div');
  el.className = `boo-canvas-stamp-item boo-orbit-badge-stamp boo-master-stamp-${stamp.stampType || 'excellent'}`;
  el.dataset.objId = stamp.id;
  const rawIcon = String(stamp.icon || '').trim();
  const iconClass = rawIcon.startsWith('ph-') ? rawIcon : 'ph-star';
  el.innerHTML = `
    <i class="ph-bold ${iconClass}"></i>
    <span>${escapeHtml(stamp.label || '')}</span>
    <button type="button" class="boo-stamp-close" aria-label="Удалить"><i class="ph-bold ph-x"></i></button>
  `;

  const closeBtn = el.querySelector('.boo-stamp-close');
  closeBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (isReadOnly) return;
    deleteSingleStroke(stamp.id);
  });

  el.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.boo-stamp-close')) return;
    if (isReadOnly) return;
    if (tool !== 'select' && tool !== 'eraser_stroke') {
      setTool('select');
    }
    if (tool === 'select') {
      e.stopPropagation();
      if (!selectedIds.has(stamp.id)) {
        if (!e.shiftKey) selectedIds.clear();
        selectedIds.add(stamp.id);
        updateSelectionBox();
      }
      startMoveSelection(e);
    }
  });

  return el;
}

function createMathDom(item) {
  const el = document.createElement('div');
  el.className = 'boo-canvas-math-card';
  el.dataset.objId = item.id;
  updateMathCardContent(el, item);

  el.addEventListener('dblclick', (e) => {
    e.stopPropagation();
    if (isReadOnly) return;
    openMathModal(item);
  });

  el.addEventListener('pointerdown', (e) => {
    if (isReadOnly) return;
    if (e.target.closest('.boo-math-edit-btn')) return;
    if (tool === 'laser') {
      onPointerDown(e);
      return;
    }
    if (tool === 'eraser_object') {
      e.stopPropagation();
      deleteSingleStroke(item.id);
      return;
    }
    if (tool !== 'select' && tool !== 'eraser_stroke') {
      setTool('select');
    }
    if (tool === 'select') {
      e.stopPropagation();
      if (!selectedIds.has(item.id)) {
        if (!e.shiftKey) selectedIds.clear();
        selectedIds.add(item.id);
        updateSelectionBox();
      }
      startMoveSelection(e);
    }
  });

  return el;
}

function updateMathCardContent(el, item) {
  let rendered = item.latex || '';
  if (window.katex && typeof window.katex.renderToString === 'function') {
    try {
      rendered = window.katex.renderToString(item.latex || '', { displayMode: true, throwOnError: false });
    } catch (err) {
      rendered = `<span style="font-style: italic; color: #ef4444;">${item.latex}</span>`;
    }
  } else {
    rendered = `<span style="font-style: italic; font-family: serif; font-size: 16px;">${item.latex || ''}</span>`;
    ensureKaTeXLoaded(() => updateMathCardContent(el, item));
  }
  el.innerHTML = `
    <div class="boo-math-content">${rendered}</div>
    <button type="button" class="boo-math-edit-btn" title="Редактировать формулу (LaTeX)">
      <i class="ph-bold ph-pencil-simple"></i>
    </button>
  `;
  const btn = el.querySelector('.boo-math-edit-btn');
  if (btn) {
    if (isReadOnly) {
      btn.style.display = 'none';
    }
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (isReadOnly) return;
      openMathModal(item);
    });
  }
}

function createNoteDom(note) {
  const el = document.createElement('div');
  el.className = `boo-canvas-sticky-note note-${note.colorTheme || 'yellow'}`;
  el.dataset.objId = note.id;

  const ta = document.createElement('textarea');
  ta.placeholder = isReadOnly ? '' : 'Введите текст заметки...';
  ta.value = note.text || '';
  ta.readOnly = isReadOnly;
  let noteSyncTimer = null;
  const syncNoteText = () => {
    if (noteSyncTimer) clearTimeout(noteSyncTimer);
    noteSyncTimer = null;
    realtimeSyncAdapter?.onStrokeCommit?.(note);
  };
  if (isReadOnly) {
    ta.style.cursor = 'default';
  }
  ta.addEventListener('input', (ev) => {
    if (isReadOnly) return;
    note.text = ev.target.value;
    dirty = true;
    saveLocal();
    scheduleSave();
    if (noteSyncTimer) clearTimeout(noteSyncTimer);
    noteSyncTimer = setTimeout(syncNoteText, 250);
  });
  ta.addEventListener('focus', () => {
    el.classList.add('is-editing');
    if (tool !== 'select') setTool('select');
    selectedIds.clear();
    selectedIds.add(note.id);
    updateSelectionBox();
  });
  ta.addEventListener('blur', () => {
    el.classList.remove('is-editing');
    if (noteSyncTimer) syncNoteText();
  });

  el.addEventListener('pointerdown', (ev) => {
    if (isReadOnly) return;
    if (tool === 'laser') {
      onPointerDown(ev);
      return;
    }
    if (ev.target.tagName === 'TEXTAREA' && el.classList.contains('is-editing')) return;
    if (tool === 'select' || tool === 'eraser_object') {
      ev.stopPropagation();
      if (tool === 'eraser_object') {
        deleteSingleStroke(note.id);
        return;
      }
      if (ev.shiftKey) {
        if (selectedIds.has(note.id)) selectedIds.delete(note.id);
        else selectedIds.add(note.id);
      } else {
        selectedIds.clear();
        selectedIds.add(note.id);
      }
      updateSelectionBox();
      startMoveSelection(ev);
    }
  });

  el.appendChild(ta);
  return el;
}

const WIDGET_METAS = {
  flashcard: { title: 'Флеш-карточка', icon: 'ph-cards' },
  spoiler: { title: 'Скрытый блок', icon: 'ph-eye-slash' },
  checklist: { title: 'Чек-лист задачи', icon: 'ph-check-square' },
  counter: { title: 'Счётчик', icon: 'ph-plus-minus' },
  timer: { title: 'Таймер / Секундомер', icon: 'ph-timer' },
  dice: { title: 'Кубик / ГСЧ', icon: 'ph-cube' },
  truth_table: { title: 'Таблица истинности', icon: 'ph-table' },
  logic_gates: { title: 'Логический элемент', icon: 'ph-cpu' },
  binary_calc: { title: 'Системы счисления', icon: 'ph-binary' },
  function_graph: { title: 'График функции', icon: 'ph-chart-line' },
  fano_tree: { title: 'Дерево Фано', icon: 'ph-tree-structure' },
  turtle: { title: 'Исполнитель Черепаха', icon: 'ph-navigation-arrow' },
  number_line: { title: 'Числовая прямая', icon: 'ph-arrows-horizontal' },
  graph: { title: 'Граф / Узлы и рёбра', icon: 'ph-circles-three' },
  pdf: { title: 'PDF-материал', icon: 'ph-file-pdf' },
  file: { title: 'Вложение', icon: 'ph-file' },
};

function createWidgetDom(item) {
  const el = document.createElement('div');
  const wType = item.widgetType || 'generic';
  el.className = `boo-canvas-widget boo-widget-${wType} boo-widget-${wType.replace(/_/g, '-')}`;
  el.dataset.objId = item.id;
  if (!item.data) item.data = getInitialWidgetData(item.widgetType);

  const meta = WIDGET_METAS[item.widgetType] || { title: item.widgetType || 'Интерактив', icon: 'ph-squares-four' };

  // 1. Drag Handle Header
  const header = document.createElement('div');
  header.className = 'boo-widget-drag-handle';
  header.innerHTML = `
    <span class="boo-drag-title"><i class="ph-bold ${meta.icon}"></i> ${meta.title}</span>
    <div class="boo-drag-actions">
      <button type="button" class="boo-widget-btn-mini boo-btn-del" title="Удалить виджет">&times;</button>
    </div>
  `;
  header.addEventListener('pointerdown', (e) => {
    if (isReadOnly) return;
    if (tool === 'laser') {
      onPointerDown(e);
      return;
    }
    e.stopPropagation();
    if (tool !== 'select') setTool('select');
    if (e.shiftKey) {
      if (selectedIds.has(item.id)) selectedIds.delete(item.id);
      else selectedIds.add(item.id);
    } else {
      if (!selectedIds.has(item.id)) {
        selectedIds.clear();
        selectedIds.add(item.id);
      }
    }
    updateSelectionBox();
    startMoveSelection(e);
  });
  header.querySelector('.boo-btn-del').addEventListener('click', (e) => {
    e.stopPropagation();
    if (isReadOnly) return;
    deleteSingleStroke(item.id);
  });
  el.appendChild(header);

  // 2. Body Container
  const body = document.createElement('div');
  body.className = 'boo-widget-body';
  body.addEventListener('pointerdown', (e) => {
    if (tool === 'laser') {
      onPointerDown(e);
      return;
    }
    e.stopPropagation();
    if (['A', 'IFRAME', 'INPUT', 'BUTTON', 'TEXTAREA', 'SELECT', 'CANVAS'].includes(e.target.tagName)) return;
    if (tool === 'select') {
      if (!selectedIds.has(item.id)) {
        selectedIds.clear();
        selectedIds.add(item.id);
        updateSelectionBox();
      }
    }
  });
  body.addEventListener('keydown', (e) => e.stopPropagation());
  body.addEventListener('keyup', (e) => e.stopPropagation());
  el.appendChild(body);

  const saveWidget = () => {
    dirty = true;
    saveLocal();
    scheduleSave();
  };

  // 3. Concrete Widget Renderers
  if (item.widgetType === 'pdf' || item.widgetType === 'file') {
    body.classList.add('boo-widget-attachment-body');
    const name = document.createElement('strong');
    name.className = 'boo-widget-attachment-name';
    name.textContent = item.data.name || 'Вложение';
    body.appendChild(name);

    const link = document.createElement('a');
    link.className = 'boo-widget-attachment-link';
    link.href = item.data.url;
    if (item.widgetType === 'pdf') {
      link.download = item.data.name || 'material.pdf';
    } else {
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
    link.textContent = item.widgetType === 'pdf' ? 'Скачать PDF' : 'Открыть файл';
    body.appendChild(link);
    const hint = document.createElement('small');
    hint.className = 'boo-widget-attachment-help';
    hint.textContent = 'Материал доступен участникам урока';
    body.appendChild(hint);
  } else if (item.widgetType === 'truth_table') {
    const formulaVal = item.data.formula || '(A and B) or not C';
    body.innerHTML = `
      <div class="boo-tt-input-row">
        <input type="text" class="boo-tt-formula-input" value="${formulaVal}" placeholder="(A and B) or not C">
      </div>
      <div style="display: flex; gap: 3px; flex-wrap: wrap; margin-bottom: 4px;">
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A and B" style="padding: 2px 4px; font-size: 9px;">AND</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A or B" style="padding: 2px 4px; font-size: 9px;">OR</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="not A" style="padding: 2px 4px; font-size: 9px;">NOT</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A xor B" style="padding: 2px 4px; font-size: 9px;">XOR</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A -> B" style="padding: 2px 4px; font-size: 9px;">A → B</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="(A and B) or not C" style="padding: 2px 4px; font-size: 9px;">(A∧B)∨¬C</button>
      </div>
      <div class="boo-tt-table-wrap">
        <table class="boo-tt-table">
          <thead></thead>
          <tbody></tbody>
        </table>
      </div>
    `;

    const input = body.querySelector('.boo-tt-formula-input');
    const thead = body.querySelector('thead');
    const tbody = body.querySelector('tbody');

    function evalBool(formula, varVals) {
      let expr = formula.toLowerCase();
      expr = expr.replace(/->/g, ' <= ')
                 .replace(/<->/g, ' === ')
                 .replace(/\bxor\b|\^/gi, ' !== ')
                 .replace(/\band\b|&/gi, ' && ')
                 .replace(/\bor\b|\|/gi, ' || ')
                 .replace(/\bnot\b|!/gi, ' ! ');
      Object.keys(varVals).forEach((k) => {
        expr = expr.replace(new RegExp(`\\b${k.toLowerCase()}\\b`, 'g'), varVals[k] ? 'true' : 'false');
      });
      try {
        return Boolean(Function(`"use strict"; return (${expr})`)());
      } catch (_) {
        return false;
      }
    }

    function renderTruthTable() {
      const formStr = input.value.trim() || 'A and B';
      item.data.formula = formStr;
      const matches = formStr.match(/\b[A-Za-z]\b/g) || [];
      const reserved = new Set(['and', 'or', 'not', 'xor', 'x', 'y', 'z', 'f', 't']);
      const vars = Array.from(new Set(matches.map((m) => m.toUpperCase()))).filter((v) => !reserved.has(v.toLowerCase())).sort();
      const activeVars = vars.length > 0 ? vars.slice(0, 4) : ['A', 'B'];

      thead.innerHTML = `<tr>${activeVars.map((v) => `<th>${v}</th>`).join('')}<th>F</th></tr>`;

      const rowCount = Math.pow(2, activeVars.length);
      let rowsHtml = '';
      for (let r = 0; r < rowCount; r++) {
        const varVals = {};
        let rowCells = '';
        for (let col = 0; col < activeVars.length; col++) {
          const bit = (r >> (activeVars.length - 1 - col)) & 1;
          varVals[activeVars[col]] = bit;
          rowCells += `<td>${bit}</td>`;
        }
        const computed = evalBool(formStr, varVals) ? 1 : 0;
        const overrideVal = item.data.overrides?.[r];
        const finalVal = overrideVal !== undefined ? overrideVal : computed;
        rowsHtml += `<tr>${rowCells}<td class="val-${finalVal} boo-tt-f-cell" data-row="${r}" title="Нажмите для переключения">${finalVal}</td></tr>`;
      }
      tbody.innerHTML = rowsHtml;

      tbody.querySelectorAll('.boo-tt-f-cell').forEach((cell) => {
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          const rIdx = Number(cell.dataset.row);
          if (!item.data.overrides) item.data.overrides = {};
          const curVal = cell.textContent.trim() === '1' ? 1 : 0;
          item.data.overrides[rIdx] = curVal ? 0 : 1;
          renderTruthTable();
          saveWidget();
        });
      });
    }

    input.addEventListener('input', () => {
      delete item.data.overrides;
      renderTruthTable();
      saveWidget();
    });

    body.querySelectorAll('.boo-tt-preset').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        input.value = btn.dataset.f;
        delete item.data.overrides;
        renderTruthTable();
        saveWidget();
      });
    });

    renderTruthTable();
  } else if (item.widgetType === 'function_graph') {
    const exprVal = item.data.expr || 'x^2 - 4';
    body.innerHTML = `
      <div style="display: flex; align-items: center; gap: 4px; margin-bottom: 4px;">
        <span style="font-weight: 700; font-size: 11px; color: #6366f1;">y =</span>
        <input type="text" class="boo-fg-expr" value="${exprVal}" style="flex: 1; font-size: 11px; padding: 2px 6px; border: 1px solid #cbd5e1; border-radius: 6px; font-family: ui-monospace, monospace;">
      </div>
      <div style="display: flex; gap: 3px; flex-wrap: wrap; margin-bottom: 4px;">
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="x^2 - 4" style="padding: 1px 4px; font-size: 9px;">x²-4</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="sin(x)" style="padding: 1px 4px; font-size: 9px;">sin(x)</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="2*x - 1" style="padding: 1px 4px; font-size: 9px;">2x-1</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="abs(x) - 2" style="padding: 1px 4px; font-size: 9px;">|x|-2</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="x^3 - 3*x" style="padding: 1px 4px; font-size: 9px;">x³-3x</button>
      </div>
      <canvas class="boo-func-canvas"></canvas>
    `;

    const exprInput = body.querySelector('.boo-fg-expr');
    const canvasEl = body.querySelector('.boo-func-canvas');

    function evalMath(expr, xVal) {
      let s = expr.toLowerCase()
        .replace(/\^/g, '**')
        .replace(/\bsin\b/g, 'Math.sin')
        .replace(/\bcos\b/g, 'Math.cos')
        .replace(/\btan\b/g, 'Math.tan')
        .replace(/\babs\b/g, 'Math.abs')
        .replace(/\bsqrt\b/g, 'Math.sqrt')
        .replace(/\bpi\b/g, 'Math.PI')
        .replace(/(\d)x/g, '$1*x')
        .replace(/x/g, `(${xVal})`);
      try {
        return Number(Function(`"use strict"; return (${s})`)());
      } catch (_) {
        return NaN;
      }
    }

    function drawGraph() {
      const dprVal = window.devicePixelRatio || 1;
      const cw = canvasEl.clientWidth || 240;
      const ch = Math.max(80, canvasEl.clientHeight || 120);
      canvasEl.width = Math.floor(cw * dprVal);
      canvasEl.height = Math.floor(ch * dprVal);
      const gctx = canvasEl.getContext('2d');
      gctx.scale(dprVal, dprVal);
      gctx.clearRect(0, 0, cw, ch);

      const xMin = -6, xMax = 6, yMin = -6, yMax = 6;
      const toScreenX = (x) => ((x - xMin) / (xMax - xMin)) * cw;
      const toScreenY = (y) => ch - ((y - yMin) / (yMax - yMin)) * ch;

      // Grid
      gctx.strokeStyle = '#f1f5f9';
      gctx.lineWidth = 1;
      for (let gx = -6; gx <= 6; gx += 2) {
        gctx.beginPath();
        gctx.moveTo(toScreenX(gx), 0);
        gctx.lineTo(toScreenX(gx), ch);
        gctx.stroke();
      }
      for (let gy = -6; gy <= 6; gy += 2) {
        gctx.beginPath();
        gctx.moveTo(0, toScreenY(gy));
        gctx.lineTo(cw, toScreenY(gy));
        gctx.stroke();
      }

      // Axes
      gctx.strokeStyle = '#94a3b8';
      gctx.lineWidth = 1.5;
      gctx.beginPath();
      gctx.moveTo(0, toScreenY(0));
      gctx.lineTo(cw, toScreenY(0));
      gctx.moveTo(toScreenX(0), 0);
      gctx.lineTo(toScreenX(0), ch);
      gctx.stroke();

      // Labels
      gctx.fillStyle = '#64748b';
      gctx.font = '9px system-ui';
      gctx.fillText('x', cw - 10, toScreenY(0) - 3);
      gctx.fillText('y', toScreenX(0) + 3, 10);

      // Curve
      gctx.strokeStyle = '#6366f1';
      gctx.lineWidth = 2.5;
      gctx.beginPath();
      let first = true;
      for (let px = 0; px <= cw; px += 2) {
        const xVal = xMin + (px / cw) * (xMax - xMin);
        const yVal = evalMath(exprInput.value, xVal);
        if (!Number.isFinite(yVal) || isNaN(yVal)) {
          first = true;
          continue;
        }
        const py = toScreenY(yVal);
        if (py < -50 || py > ch + 50) {
          first = true;
          continue;
        }
        if (first) {
          gctx.moveTo(px, py);
          first = false;
        } else {
          gctx.lineTo(px, py);
        }
      }
      gctx.stroke();
    }

    exprInput.addEventListener('input', () => {
      item.data.expr = exprInput.value;
      drawGraph();
      saveWidget();
    });

    body.querySelectorAll('.boo-fg-p').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        exprInput.value = btn.dataset.e;
        item.data.expr = btn.dataset.e;
        drawGraph();
        saveWidget();
      });
    });

    el._onResize = () => drawGraph();
    setTimeout(drawGraph, 50);
  } else if (item.widgetType === 'checklist') {
    const items = item.data.items || [{ text: 'Проверить ОДЗ', done: true }, { text: 'Решить уравнение', done: false }];
    item.data.items = items;

    function renderChecklist() {
      body.innerHTML = '';
      const listWrap = document.createElement('div');
      listWrap.style.display = 'flex';
      listWrap.style.flexDirection = 'column';
      listWrap.style.gap = '3px';

      items.forEach((ci, idx) => {
        const row = document.createElement('div');
        row.className = `boo-check-item ${ci.done ? 'done' : ''}`;
        row.innerHTML = `
          <input type="checkbox" ${ci.done ? 'checked' : ''}>
          <input type="text" class="boo-check-text" value="${ci.text || ''}" placeholder="Пункт чек-листа...">
          <button type="button" class="boo-check-del">&times;</button>
        `;
        row.querySelector('input[type="checkbox"]').addEventListener('change', (e) => {
          ci.done = e.target.checked;
          row.classList.toggle('done', ci.done);
          saveWidget();
        });
        const textInput = row.querySelector('.boo-check-text');
        textInput.addEventListener('input', (e) => {
          ci.text = e.target.value;
          saveWidget();
        });
        row.querySelector('.boo-check-del').addEventListener('click', (e) => {
          e.stopPropagation();
          items.splice(idx, 1);
          renderChecklist();
          saveWidget();
        });
        listWrap.appendChild(row);
      });
      body.appendChild(listWrap);

      const addBtn = document.createElement('button');
      addBtn.type = 'button';
      addBtn.className = 'boo-check-add';
      addBtn.textContent = '+ Добавить пункт';
      addBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        items.push({ text: '', done: false });
        renderChecklist();
        saveWidget();
        const lastInput = body.querySelector('.boo-check-item:last-child .boo-check-text');
        if (lastInput) lastInput.focus();
      });
      body.appendChild(addBtn);
    }
    renderChecklist();
  } else if (item.widgetType === 'flashcard') {
    header.querySelector('.boo-drag-actions').insertAdjacentHTML('afterbegin', `
      <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fc-flip-btn" style="padding: 2px 6px; font-size: 10px; margin-right: 4px;">
        <i class="ph-bold ph-arrows-clockwise"></i> Перевернуть
      </button>
    `);

    body.innerHTML = `
      <div class="boo-flashcard-inner">
        <div class="boo-flashcard-front">
          <span style="font-size: 10px; font-weight: 700; color: #64748b; margin-bottom: 4px;">Вопрос (лицевая сторона):</span>
          <textarea class="boo-fc-ta boo-fc-front-ta" placeholder="Введите вопрос...">${item.data.front || ''}</textarea>
        </div>
        <div class="boo-flashcard-back">
          <span style="font-size: 10px; font-weight: 700; color: #4338ca; margin-bottom: 4px;">Ответ (оборотная сторона):</span>
          <textarea class="boo-fc-ta boo-fc-back-ta" placeholder="Введите ответ...">${item.data.back || ''}</textarea>
        </div>
      </div>
    `;

    const flipBtn = header.querySelector('.boo-fc-flip-btn');
    flipBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      el.classList.toggle('is-flipped');
    });

    const frontTa = body.querySelector('.boo-fc-front-ta');
    frontTa.addEventListener('input', (e) => {
      item.data.front = e.target.value;
      saveWidget();
    });

    const backTa = body.querySelector('.boo-fc-back-ta');
    backTa.addEventListener('input', (e) => {
      item.data.back = e.target.value;
      saveWidget();
    });
  } else if (item.widgetType === 'spoiler') {
    let isEdit = false;
    const eyeBtn = document.createElement('button');
    eyeBtn.type = 'button';
    eyeBtn.className = 'boo-widget-btn-mini';
    eyeBtn.innerHTML = '<i class="ph-bold ph-eye"></i>';
    eyeBtn.title = 'Показать / скрыть';
    header.querySelector('.boo-drag-actions').prepend(eyeBtn);

    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'boo-widget-btn-mini';
    editBtn.innerHTML = '<i class="ph-bold ph-pencil"></i>';
    editBtn.title = 'Редактировать текст';
    header.querySelector('.boo-drag-actions').insertBefore(editBtn, eyeBtn.nextSibling);

    function renderSpoiler() {
      if (isEdit) {
        body.innerHTML = `<textarea class="boo-spoiler-ta" placeholder="Введите скрытый текст...">${item.data.text || ''}</textarea>`;
        const ta = body.querySelector('.boo-spoiler-ta');
        ta.addEventListener('input', (e) => {
          item.data.text = e.target.value;
          saveWidget();
        });
      } else {
        body.innerHTML = `
          <div class="boo-spoiler-hidden ${item.data.revealed ? 'revealed' : ''}">
            ${item.data.text || 'Ответ скрыт (нажмите для просмотра)'}
          </div>
          <div class="boo-spoiler-hint">Нажмите на блок или глаз, чтобы открыть</div>
        `;
        body.querySelector('.boo-spoiler-hidden').addEventListener('click', () => {
          item.data.revealed = !item.data.revealed;
          renderSpoiler();
        });
      }
    }

    eyeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.revealed = !item.data.revealed;
      renderSpoiler();
    });

    editBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      isEdit = !isEdit;
      editBtn.style.color = isEdit ? '#6366f1' : '';
      renderSpoiler();
    });

    renderSpoiler();
  } else if (item.widgetType === 'counter') {
    body.innerHTML = `
      <input type="text" class="boo-counter-title" value="${item.data.title || 'Счётчик'}" placeholder="Название...">
      <div class="boo-counter-row">
        <button type="button" class="boo-counter-btn" data-d="-5">-5</button>
        <button type="button" class="boo-counter-btn" data-d="-1">-1</button>
        <input type="number" class="boo-counter-input" value="${item.data.count || 0}">
        <button type="button" class="boo-counter-btn" data-d="1">+1</button>
        <button type="button" class="boo-counter-btn" data-d="5">+5</button>
        <button type="button" class="boo-counter-btn boo-counter-rst" title="Сбросить">0</button>
      </div>
    `;

    const titleInput = body.querySelector('.boo-counter-title');
    const numInput = body.querySelector('.boo-counter-input');

    titleInput.addEventListener('input', (e) => {
      item.data.title = e.target.value;
      saveWidget();
    });

    numInput.addEventListener('input', (e) => {
      item.data.count = Number(e.target.value) || 0;
      saveWidget();
    });

    body.querySelectorAll('.boo-counter-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (btn.classList.contains('boo-counter-rst')) {
          item.data.count = 0;
        } else {
          const delta = Number(btn.dataset.d) || 0;
          item.data.count = (item.data.count || 0) + delta;
        }
        numInput.value = item.data.count;
        saveWidget();
      });
    });
  } else if (item.widgetType === 'timer') {
    let sec = item.data.seconds !== undefined ? item.data.seconds : 300;
    let isRunning = false;
    let timerInterval = null;
    let mode = item.data.mode || 'timer'; // 'timer' or 'stopwatch'

    body.innerHTML = `
      <div style="display: flex; gap: 4px; justify-content: center; margin-bottom: 4px;">
        <button type="button" class="boo-confirm-btn ${mode === 'timer' ? 'boo-confirm-danger' : 'boo-confirm-cancel'} btn-mode-tm">Таймер</button>
        <button type="button" class="boo-confirm-btn ${mode === 'stopwatch' ? 'boo-confirm-danger' : 'boo-confirm-cancel'} btn-mode-sw">Секундомер</button>
      </div>
      <div class="boo-timer-display">
        <input type="number" class="boo-timer-input boo-timer-min" min="0" max="99" value="${Math.floor(sec / 60)}">
        <span>:</span>
        <input type="number" class="boo-timer-input boo-timer-sec" min="0" max="59" value="${String(sec % 60).padStart(2, '0')}">
      </div>
      <div class="boo-timer-controls">
        <button type="button" class="boo-timer-btn boo-timer-run">Старт</button>
        <button type="button" class="boo-timer-btn boo-timer-reset">Сброс</button>
      </div>
    `;

    const minInp = body.querySelector('.boo-timer-min');
    const secInp = body.querySelector('.boo-timer-sec');
    const runBtn = body.querySelector('.boo-timer-run');
    const resetBtn = body.querySelector('.boo-timer-reset');

    function updateTimerInputs() {
      minInp.value = Math.floor(sec / 60);
      secInp.value = String(sec % 60).padStart(2, '0');
      item.data.seconds = sec;
    }

    minInp.addEventListener('change', () => {
      sec = Math.max(0, Number(minInp.value) * 60 + Number(secInp.value));
      updateTimerInputs();
      saveWidget();
    });

    secInp.addEventListener('change', () => {
      sec = Math.max(0, Number(minInp.value) * 60 + Number(secInp.value));
      updateTimerInputs();
      saveWidget();
    });

    runBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (isRunning) {
        clearInterval(timerInterval);
        isRunning = false;
        runBtn.textContent = 'Старт';
      } else {
        isRunning = true;
        runBtn.textContent = 'Пауза';
        timerInterval = setInterval(() => {
          if (mode === 'timer') {
            if (sec > 0) {
              sec--;
              updateTimerInputs();
            } else {
              clearInterval(timerInterval);
              isRunning = false;
              runBtn.textContent = 'Старт';
              body.querySelector('.boo-timer-display').style.color = '#ef4444';
              setTimeout(() => { body.querySelector('.boo-timer-display').style.color = ''; }, 3000);
            }
          } else {
            sec++;
            updateTimerInputs();
          }
        }, 1000);
      }
    });

    resetBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (timerInterval) clearInterval(timerInterval);
      isRunning = false;
      runBtn.textContent = 'Старт';
      sec = mode === 'timer' ? 300 : 0;
      updateTimerInputs();
      saveWidget();
    });

    body.querySelector('.btn-mode-tm').addEventListener('click', (e) => {
      e.stopPropagation();
      mode = 'timer';
      item.data.mode = 'timer';
      sec = 300;
      updateTimerInputs();
      body.querySelector('.btn-mode-tm').className = 'boo-confirm-btn boo-confirm-danger btn-mode-tm';
      body.querySelector('.btn-mode-sw').className = 'boo-confirm-btn boo-confirm-cancel btn-mode-sw';
    });

    body.querySelector('.btn-mode-sw').addEventListener('click', (e) => {
      e.stopPropagation();
      mode = 'stopwatch';
      item.data.mode = 'stopwatch';
      sec = 0;
      updateTimerInputs();
      body.querySelector('.btn-mode-tm').className = 'boo-confirm-btn boo-confirm-cancel btn-mode-tm';
      body.querySelector('.btn-mode-sw').className = 'boo-confirm-btn boo-confirm-danger btn-mode-sw';
    });
  } else if (item.widgetType === 'dice') {
    let sides = item.data.sides || 6;
    let val = item.data.value || 6;
    let history = item.data.history || [];

    body.innerHTML = `
      <div style="display: flex; gap: 4px; justify-content: center; margin-bottom: 4px;">
        <button type="button" class="boo-confirm-btn ${sides === 6 ? 'boo-confirm-danger' : 'boo-confirm-cancel'} boo-d-s" data-s="6">d6</button>
        <button type="button" class="boo-confirm-btn ${sides === 12 ? 'boo-confirm-danger' : 'boo-confirm-cancel'} boo-d-s" data-s="12">d12</button>
        <button type="button" class="boo-confirm-btn ${sides === 20 ? 'boo-confirm-danger' : 'boo-confirm-cancel'} boo-d-s" data-s="20">d20</button>
        <button type="button" class="boo-confirm-btn ${sides === 100 ? 'boo-confirm-danger' : 'boo-confirm-cancel'} boo-d-s" data-s="100">100</button>
      </div>
      <div class="boo-dice-cube">${val}</div>
      <div style="text-align: center;">
        <button type="button" class="boo-dice-btn">Бросить кубик</button>
      </div>
      <div class="boo-dice-hist" style="font-size: 10px; color: #94a3b8; text-align: center; margin-top: 4px;">
        ${history.length ? 'История: ' + history.slice(-4).join(', ') : 'Нажмите, чтобы бросить'}
      </div>
    `;

    const cubeEl = body.querySelector('.boo-dice-cube');
    const histEl = body.querySelector('.boo-dice-hist');

    body.querySelector('.boo-dice-btn').addEventListener('click', (e) => {
      e.stopPropagation();
      cubeEl.style.transform = 'rotate(360deg) scale(1.2)';
      setTimeout(() => {
        val = Math.floor(Math.random() * sides) + 1;
        cubeEl.textContent = val;
        cubeEl.style.transform = 'none';
        history.push(val);
        item.data.value = val;
        item.data.history = history;
        histEl.textContent = 'История: ' + history.slice(-4).join(', ');
        saveWidget();
      }, 200);
    });

    body.querySelectorAll('.boo-d-s').forEach((b) => {
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        sides = Number(b.dataset.s);
        item.data.sides = sides;
        body.querySelectorAll('.boo-d-s').forEach((btn) => btn.className = 'boo-confirm-btn boo-confirm-cancel boo-d-s');
        b.className = 'boo-confirm-btn boo-confirm-danger boo-d-s';
        saveWidget();
      });
    });
  } else if (item.widgetType === 'logic_gates') {
    let gate = item.data.gate || 'AND';
    let in1 = item.data.in1 !== undefined ? item.data.in1 : 1;
    let in2 = item.data.in2 !== undefined ? item.data.in2 : 0;

    body.innerHTML = `
      <div style="display: flex; justify-content: center; margin-bottom: 6px;">
        <select class="boo-gate-sel" style="font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 6px; border: 1px solid #cbd5e1; outline: none;">
          <option value="AND" ${gate === 'AND' ? 'selected' : ''}>И (AND)</option>
          <option value="OR" ${gate === 'OR' ? 'selected' : ''}>ИЛИ (OR)</option>
          <option value="NOT" ${gate === 'NOT' ? 'selected' : ''}>НЕ (NOT)</option>
          <option value="XOR" ${gate === 'XOR' ? 'selected' : ''}>XOR</option>
          <option value="NAND" ${gate === 'NAND' ? 'selected' : ''}>И-НЕ (NAND)</option>
          <option value="NOR" ${gate === 'NOR' ? 'selected' : ''}>ИЛИ-НЕ (NOR)</option>
        </select>
      </div>
      <div class="boo-gate-row">
        <button type="button" class="boo-gate-in ${in1 ? 'on' : ''}" id="btn-in1">A: ${in1}</button>
        <button type="button" class="boo-gate-in ${in2 ? 'on' : ''}" id="btn-in2">B: ${in2}</button>
        <span class="boo-gate-badge">${gate}</span>
        <span>=</span>
        <span class="boo-gate-out" id="lbl-out">0</span>
      </div>
    `;

    const gateSel = body.querySelector('.boo-gate-sel');
    const btnIn1 = body.querySelector('#btn-in1');
    const btnIn2 = body.querySelector('#btn-in2');
    const lblOut = body.querySelector('#lbl-out');

    function updateGate() {
      let out = 0;
      if (gate === 'AND') out = (in1 && in2) ? 1 : 0;
      else if (gate === 'OR') out = (in1 || in2) ? 1 : 0;
      else if (gate === 'NOT') out = (!in1) ? 1 : 0;
      else if (gate === 'XOR') out = (in1 !== in2) ? 1 : 0;
      else if (gate === 'NAND') out = (!(in1 && in2)) ? 1 : 0;
      else if (gate === 'NOR') out = (!(in1 || in2)) ? 1 : 0;

      btnIn2.style.display = gate === 'NOT' ? 'none' : '';
      lblOut.textContent = out;
      lblOut.className = 'boo-gate-out ' + (out ? 'on' : '');
      item.data.gate = gate;
      item.data.in1 = in1;
      item.data.in2 = in2;
      saveWidget();
    }

    gateSel.addEventListener('change', () => {
      gate = gateSel.value;
      body.querySelector('.boo-gate-badge').textContent = gate;
      updateGate();
    });

    btnIn1.addEventListener('click', (e) => {
      e.stopPropagation();
      in1 = in1 ? 0 : 1;
      btnIn1.textContent = `A: ${in1}`;
      btnIn1.className = 'boo-gate-in ' + (in1 ? 'on' : '');
      updateGate();
    });

    btnIn2.addEventListener('click', (e) => {
      e.stopPropagation();
      in2 = in2 ? 0 : 1;
      btnIn2.textContent = `B: ${in2}`;
      btnIn2.className = 'boo-gate-in ' + (in2 ? 'on' : '');
      updateGate();
    });

    updateGate();
  } else if (item.widgetType === 'binary_calc') {
    let val = item.data.value || 25;

    body.innerHTML = `
      <div class="boo-bin-bits"></div>
      <div class="boo-bin-row"><span>DEC:</span> <input type="number" class="boo-bin-input boo-b-dec" value="${val}"></div>
      <div class="boo-bin-row"><span>BIN:</span> <input type="text" class="boo-bin-input boo-b-bin" value="${(val >>> 0).toString(2).padStart(8, '0')}"></div>
      <div class="boo-bin-row"><span>HEX:</span> <input type="text" class="boo-bin-input boo-b-hex" value="${val.toString(16).toUpperCase()}"></div>
      <div class="boo-bin-row"><span>OCT:</span> <input type="text" class="boo-bin-input boo-b-oct" value="${val.toString(8)}"></div>
    `;

    const bitsWrap = body.querySelector('.boo-bin-bits');
    const decInp = body.querySelector('.boo-b-dec');
    const binInp = body.querySelector('.boo-b-bin');
    const hexInp = body.querySelector('.boo-b-hex');
    const octInp = body.querySelector('.boo-b-oct');

    function updateCalcUI() {
      val = Math.max(0, Math.min(255, val));
      decInp.value = val;
      binInp.value = (val >>> 0).toString(2).padStart(8, '0');
      hexInp.value = val.toString(16).toUpperCase();
      octInp.value = val.toString(8);

      bitsWrap.innerHTML = '';
      for (let b = 7; b >= 0; b--) {
        const bitVal = (val >> b) & 1;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'boo-bit-btn' + (bitVal ? ' active' : '');
        btn.textContent = bitVal;
        btn.title = `Бит ${b} (${Math.pow(2, b)})`;
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          val = val ^ (1 << b);
          item.data.value = val;
          updateCalcUI();
          saveWidget();
        });
        bitsWrap.appendChild(btn);
      }
    }

    decInp.addEventListener('input', () => {
      val = Number(decInp.value) || 0;
      item.data.value = val;
      updateCalcUI();
      saveWidget();
    });

    binInp.addEventListener('input', () => {
      val = parseInt(binInp.value, 2) || 0;
      item.data.value = val;
      updateCalcUI();
      saveWidget();
    });

    hexInp.addEventListener('input', () => {
      val = parseInt(hexInp.value, 16) || 0;
      item.data.value = val;
      updateCalcUI();
      saveWidget();
    });

    octInp.addEventListener('input', () => {
      val = parseInt(octInp.value, 8) || 0;
      item.data.value = val;
      updateCalcUI();
      saveWidget();
    });

    updateCalcUI();
  } else if (item.widgetType === 'fano_tree') {
    const codes = item.data.codes || { A: '00', B: '01', C: '10', D: '11' };
    item.data.codes = codes;

    function renderFano() {
      body.innerHTML = `
        <table class="boo-fano-table">
          <thead><tr><th style="width: 40px;">Символ</th><th>Код</th><th style="width: 24px;"></th></tr></thead>
          <tbody></tbody>
        </table>
        <button type="button" class="boo-check-add" id="btn-fano-add">+ Добавить символ</button>
        <div class="boo-fano-badge" id="lbl-fano-status"></div>
      `;

      const tbody = body.querySelector('tbody');
      Object.entries(codes).forEach(([sym, code]) => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td><input type="text" class="boo-fano-input boo-fano-sym" value="${sym}" maxlength="2"></td>
          <td><input type="text" class="boo-fano-input boo-fano-code" value="${code}"></td>
          <td><button type="button" class="boo-check-del">&times;</button></td>
        `;
        tr.querySelector('.boo-fano-sym').addEventListener('input', (e) => {
          const newSym = e.target.value.trim().toUpperCase();
          if (newSym && newSym !== sym) {
            codes[newSym] = code;
            delete codes[sym];
            saveWidget();
            validateFano();
          }
        });
        tr.querySelector('.boo-fano-code').addEventListener('input', (e) => {
          codes[sym] = e.target.value.trim();
          saveWidget();
          validateFano();
        });
        tr.querySelector('.boo-check-del').addEventListener('click', (e) => {
          e.stopPropagation();
          delete codes[sym];
          renderFano();
          saveWidget();
        });
        tbody.appendChild(tr);
      });

      body.querySelector('#btn-fano-add').addEventListener('click', (e) => {
        e.stopPropagation();
        const nextSym = String.fromCharCode(65 + Object.keys(codes).length);
        codes[nextSym] = '0';
        renderFano();
        saveWidget();
      });

      validateFano();
    }

    function validateFano() {
      const badge = body.querySelector('#lbl-fano-status');
      if (!badge) return;
      const entries = Object.entries(codes);
      let violation = null;

      for (let i = 0; i < entries.length; i++) {
        for (let j = 0; j < entries.length; j++) {
          if (i !== j) {
            const [sym1, c1] = entries[i];
            const [sym2, c2] = entries[j];
            if (c1 && c2 && c2.startsWith(c1)) {
              violation = `'${c1}' (${sym1}) префикс для '${c2}' (${sym2})`;
              break;
            }
          }
        }
        if (violation) break;
      }

      if (violation) {
        badge.className = 'boo-fano-badge invalid';
        badge.textContent = `⚠️ Нарушение: ${violation}`;
      } else {
        badge.className = 'boo-fano-badge valid';
        badge.textContent = `✓ Условие Фано выполняется`;
      }
    }

    renderFano();
  } else if (item.widgetType === 'turtle') {
    const codeVal = item.data.code || 'repeat 4 [ fd 40 rt 90 ]';
    body.innerHTML = `
      <div style="display: flex; gap: 3px; margin-bottom: 4px;">
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-t-p" data-c="repeat 4 [ fd 40 rt 90 ]" style="padding: 2px 4px; font-size: 9px;">Квадрат</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-t-p" data-c="repeat 3 [ fd 50 rt 120 ]" style="padding: 2px 4px; font-size: 9px;">Треугольник</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-t-p" data-c="repeat 5 [ fd 45 rt 144 ]" style="padding: 2px 4px; font-size: 9px;">Звезда</button>
      </div>
      <textarea class="boo-turtle-ta">${codeVal}</textarea>
      <div style="display: flex; gap: 4px; margin: 4px 0;">
        <button type="button" class="boo-confirm-btn boo-confirm-danger boo-t-run" style="padding: 3px 8px; font-size: 10px;">▶ Запустить</button>
        <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-t-clear" style="padding: 3px 8px; font-size: 10px;">Очистить</button>
      </div>
      <canvas class="boo-turtle-canvas"></canvas>
    `;

    const ta = body.querySelector('.boo-turtle-ta');
    const canvasEl = body.querySelector('.boo-turtle-canvas');

    function runTurtle() {
      const dprVal = window.devicePixelRatio || 1;
      const cw = canvasEl.clientWidth || 240;
      const ch = Math.max(80, canvasEl.clientHeight || 110);
      canvasEl.width = Math.floor(cw * dprVal);
      canvasEl.height = Math.floor(ch * dprVal);
      const tctx = canvasEl.getContext('2d');
      tctx.scale(dprVal, dprVal);
      tctx.clearRect(0, 0, cw, ch);

      let curX = cw / 2;
      let curY = ch / 2;
      let angle = -90; // pointing up

      tctx.strokeStyle = '#6366f1';
      tctx.lineWidth = 2;
      tctx.beginPath();
      tctx.moveTo(curX, curY);

      let script = ta.value;
      item.data.code = script;

      // Simple parser for repeat N [ commands ]
      script = script.replace(/repeat\s+(\d+)\s*\[([^\]]+)\]/gi, (_, n, block) => {
        return Array(Number(n)).fill(block).join(' ');
      });

      const tokens = script.trim().split(/\s+/);
      for (let i = 0; i < tokens.length; i++) {
        const cmd = tokens[i].toLowerCase();
        const arg = Number(tokens[i + 1]) || 0;
        if (cmd === 'fd') {
          const rad = (angle * Math.PI) / 180;
          curX += arg * Math.cos(rad);
          curY += arg * Math.sin(rad);
          tctx.lineTo(curX, curY);
          i++;
        } else if (cmd === 'bk') {
          const rad = (angle * Math.PI) / 180;
          curX -= arg * Math.cos(rad);
          curY -= arg * Math.sin(rad);
          tctx.lineTo(curX, curY);
          i++;
        } else if (cmd === 'rt') {
          angle += arg;
          i++;
        } else if (cmd === 'lt') {
          angle -= arg;
          i++;
        }
      }
      tctx.stroke();

      // Draw small turtle head
      tctx.fillStyle = '#10b981';
      tctx.beginPath();
      tctx.arc(curX, curY, 4, 0, Math.PI * 2);
      tctx.fill();
    }

    body.querySelector('.boo-t-run').addEventListener('click', (e) => {
      e.stopPropagation();
      runTurtle();
      saveWidget();
    });

    body.querySelector('.boo-t-clear').addEventListener('click', (e) => {
      e.stopPropagation();
      const tctx = canvasEl.getContext('2d');
      tctx.clearRect(0, 0, canvasEl.width, canvasEl.height);
    });

    body.querySelectorAll('.boo-t-p').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        ta.value = btn.dataset.c;
        runTurtle();
        saveWidget();
      });
    });

    ta.addEventListener('input', () => {
      item.data.code = ta.value;
      saveWidget();
    });

    el._onResize = () => runTurtle();
    setTimeout(runTurtle, 50);
  } else if (item.widgetType === 'number_line') {
    if (item.data.min === undefined) item.data.min = -5;
    if (item.data.max === undefined) item.data.max = 5;
    if (!item.data.points) item.data.points = [{ val: -2, solid: true, label: 'x₁' }, { val: 3, solid: false, label: 'x₂' }];
    if (!item.data.interval) item.data.interval = [-2, 3];

    body.innerHTML = `
      <div class="boo-nl-canvas-wrap">
        <canvas class="boo-nl-canvas" style="width: 100%; height: 100%;"></canvas>
      </div>
      <div class="boo-nl-ctrls">
        <button type="button" class="boo-nl-btn boo-nl-add-pt">+ Точка</button>
        <button type="button" class="boo-nl-btn boo-nl-toggle-type">Закраш./Выкол.</button>
        <button type="button" class="boo-nl-btn boo-nl-set-range">[-5; 5]</button>
        <button type="button" class="boo-nl-btn boo-nl-preset1">x ≥ 2</button>
        <button type="button" class="boo-nl-btn boo-nl-preset2">[-2; 3)</button>
        <button type="button" class="boo-nl-btn boo-nl-preset3">[0; 5]</button>
      </div>
    `;

    const cvs = body.querySelector('.boo-nl-canvas');
    let isDraggingPt = null;

    function renderNL() {
      const rect = cvs.parentElement.getBoundingClientRect();
      cvs.width = Math.max(260, rect.width) * (window.devicePixelRatio || 1);
      cvs.height = Math.max(90, rect.height) * (window.devicePixelRatio || 1);
      const nctx = cvs.getContext('2d');
      nctx.setTransform(window.devicePixelRatio || 1, 0, 0, window.devicePixelRatio || 1, 0, 0);
      const w = rect.width || 300;
      const h = rect.height || 100;
      nctx.clearRect(0, 0, w, h);

      const pad = 36;
      const lineY = h / 2 + 10;
      const minVal = Number(item.data.min) || -5;
      const maxVal = Number(item.data.max) || 5;
      const range = Math.max(1, maxVal - minVal);

      function valToX(v) {
        return pad + ((v - minVal) / range) * (w - pad * 2);
      }

      // Draw intervals / hatching
      if (item.data.interval && item.data.interval.length === 2) {
        const x1 = Math.max(pad, valToX(item.data.interval[0]));
        const x2 = Math.min(w - pad, valToX(item.data.interval[1]));
        nctx.save();
        nctx.fillStyle = 'rgba(99, 102, 241, 0.15)';
        nctx.fillRect(x1, lineY - 24, x2 - x1, 24);
        nctx.strokeStyle = 'rgba(99, 102, 241, 0.5)';
        nctx.lineWidth = 1.5;
        for (let hx = x1; hx <= x2; hx += 8) {
          nctx.beginPath();
          nctx.moveTo(hx, lineY);
          nctx.lineTo(Math.min(x2, hx + 12), lineY - 24);
          nctx.stroke();
        }
        nctx.restore();
      }

      // Main axis line with arrow
      nctx.beginPath();
      nctx.strokeStyle = '#0f172a';
      nctx.lineWidth = 2.5;
      nctx.moveTo(pad - 10, lineY);
      nctx.lineTo(w - pad + 18, lineY);
      nctx.stroke();

      // Arrow tip
      nctx.beginPath();
      nctx.fillStyle = '#0f172a';
      nctx.moveTo(w - pad + 24, lineY);
      nctx.lineTo(w - pad + 12, lineY - 6);
      nctx.lineTo(w - pad + 12, lineY + 6);
      nctx.closePath();
      nctx.fill();

      // Axis label X
      nctx.font = 'italic bold 13px sans-serif';
      nctx.fillText('x', w - pad + 18, lineY - 10);

      // Tick marks & numbers
      const step = range <= 12 ? 1 : (range <= 24 ? 2 : 5);
      nctx.font = '10px sans-serif';
      nctx.textAlign = 'center';
      nctx.fillStyle = '#64748b';
      for (let v = Math.ceil(minVal); v <= maxVal; v += step) {
        const tx = valToX(v);
        nctx.beginPath();
        nctx.moveTo(tx, lineY - 4);
        nctx.lineTo(tx, lineY + 4);
        nctx.strokeStyle = '#94a3b8';
        nctx.lineWidth = 1;
        nctx.stroke();
        nctx.fillText(String(v), tx, lineY + 18);
      }

      // Draw points
      item.data.points.forEach((pt) => {
        const px = valToX(pt.val);
        nctx.beginPath();
        nctx.arc(px, lineY, 6, 0, Math.PI * 2);
        if (pt.solid) {
          nctx.fillStyle = '#4f46e5';
          nctx.fill();
          nctx.strokeStyle = '#312e81';
          nctx.lineWidth = 2;
          nctx.stroke();
        } else {
          nctx.fillStyle = '#ffffff';
          nctx.fill();
          nctx.strokeStyle = '#4f46e5';
          nctx.lineWidth = 2.5;
          nctx.stroke();
        }
        nctx.fillStyle = '#1e1b4b';
        nctx.font = 'bold 11px sans-serif';
        nctx.fillText(`${pt.label || 'x'}=${Math.round(pt.val * 10) / 10}`, px, lineY - 12);
      });
    }

    cvs.addEventListener('pointerdown', (e) => {
      const rect = cvs.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const pad = 36;
      const range = Math.max(1, (Number(item.data.max) || 5) - (Number(item.data.min) || -5));
      const clickedVal = (Number(item.data.min) || -5) + ((mx - pad) / (rect.width - pad * 2)) * range;

      const ptIdx = item.data.points.findIndex((pt) => {
        const px = pad + ((pt.val - (Number(item.data.min) || -5)) / range) * (rect.width - pad * 2);
        return Math.abs(px - mx) < 14;
      });

      if (ptIdx !== -1) {
        isDraggingPt = ptIdx;
        cvs.setPointerCapture(e.pointerId);
      } else {
        const newPt = { val: Math.round(clickedVal * 2) / 2, solid: true, label: `x${item.data.points.length + 1}` };
        item.data.points.push(newPt);
        isDraggingPt = item.data.points.length - 1;
        renderNL();
        saveWidget();
      }
      e.stopPropagation();
    });

    cvs.addEventListener('pointermove', (e) => {
      if (isDraggingPt === null) return;
      const rect = cvs.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const pad = 36;
      const minVal = Number(item.data.min) || -5;
      const maxVal = Number(item.data.max) || 5;
      const range = Math.max(1, maxVal - minVal);
      let val = minVal + ((mx - pad) / (rect.width - pad * 2)) * range;
      val = Math.max(minVal, Math.min(maxVal, Math.round(val * 2) / 2));
      item.data.points[isDraggingPt].val = val;
      renderNL();
      e.stopPropagation();
    });

    cvs.addEventListener('pointerup', () => {
      if (isDraggingPt !== null) {
        isDraggingPt = null;
        saveWidget();
      }
    });

    body.querySelector('.boo-nl-add-pt').addEventListener('click', (e) => {
      e.stopPropagation();
      const val = Math.round((Math.random() * 6 - 3) * 2) / 2;
      item.data.points.push({ val, solid: true, label: `x${item.data.points.length + 1}` });
      renderNL();
      saveWidget();
    });

    body.querySelector('.boo-nl-toggle-type').addEventListener('click', (e) => {
      e.stopPropagation();
      if (item.data.points.length > 0) {
        const last = item.data.points[item.data.points.length - 1];
        last.solid = !last.solid;
        renderNL();
        saveWidget();
      }
    });

    body.querySelector('.boo-nl-set-range').addEventListener('click', (e) => {
      e.stopPropagation();
      const curMin = Number(item.data.min) || -5;
      if (curMin === -5) { item.data.min = -10; item.data.max = 10; }
      else if (curMin === -10) { item.data.min = 0; item.data.max = 10; }
      else { item.data.min = -5; item.data.max = 5; }
      e.currentTarget.textContent = `[${item.data.min}; ${item.data.max}]`;
      renderNL();
      saveWidget();
    });

    body.querySelector('.boo-nl-preset1').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.min = -5; item.data.max = 10;
      item.data.points = [{ val: 2, solid: true, label: 'x₁' }];
      item.data.interval = [2, 10];
      renderNL();
      saveWidget();
    });

    body.querySelector('.boo-nl-preset2').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.min = -5; item.data.max = 5;
      item.data.points = [{ val: -2, solid: true, label: 'x₁' }, { val: 3, solid: false, label: 'x₂' }];
      item.data.interval = [-2, 3];
      renderNL();
      saveWidget();
    });

    body.querySelector('.boo-nl-preset3').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.min = -4; item.data.max = 6;
      item.data.points = [{ val: 0, solid: true, label: 'A' }, { val: 5, solid: true, label: 'B' }];
      item.data.interval = [0, 5];
      renderNL();
      saveWidget();
    });

    el._onResize = () => renderNL();
    setTimeout(renderNL, 60);
  } else if (item.widgetType === 'graph') {
    if (!item.data.nodes) {
      item.data.nodes = [
        { id: 'A', x: 60, y: 50 },
        { id: 'B', x: 200, y: 50 },
        { id: 'C', x: 130, y: 130 },
        { id: 'D', x: 250, y: 130 }
      ];
    }
    if (!item.data.edges) {
      item.data.edges = [
        { from: 'A', to: 'B', weight: '7' },
        { from: 'B', to: 'C', weight: '3' },
        { from: 'A', to: 'C', weight: '4' },
        { from: 'B', to: 'D', weight: '9' }
      ];
    }
    if (item.data.directed === undefined) item.data.directed = false;

    body.innerHTML = `
      <div class="boo-graph-canvas-wrap">
        <canvas class="boo-graph-canvas" style="width: 100%; height: 100%;"></canvas>
      </div>
      <div class="boo-graph-ctrls">
        <button type="button" class="boo-graph-btn boo-g-add-node">+ Вершина</button>
        <button type="button" class="boo-graph-btn boo-g-toggle-dir">${item.data.directed ? 'Ориентированный →' : 'Неориентированный —'}</button>
        <button type="button" class="boo-graph-btn boo-g-preset-k4">Полный K₄</button>
        <button type="button" class="boo-graph-btn boo-g-preset-tree">Дерево</button>
        <button type="button" class="boo-graph-btn boo-g-preset-cycle">Цикл C₅</button>
        <button type="button" class="boo-graph-btn boo-g-clear">Очистить</button>
      </div>
    `;

    const gcvs = body.querySelector('.boo-graph-canvas');
    let dragNodeId = null;
    let selectedNodeId = null;

    function renderGraph() {
      const rect = gcvs.parentElement.getBoundingClientRect();
      gcvs.width = Math.max(260, rect.width) * (window.devicePixelRatio || 1);
      gcvs.height = Math.max(160, rect.height) * (window.devicePixelRatio || 1);
      const gctx = gcvs.getContext('2d');
      gctx.setTransform(window.devicePixelRatio || 1, 0, 0, window.devicePixelRatio || 1, 0, 0);
      const w = rect.width || 300;
      const h = rect.height || 180;
      gctx.clearRect(0, 0, w, h);

      const nodeMap = new Map();
      item.data.nodes.forEach((n) => nodeMap.set(n.id, n));

      // Draw edges
      item.data.edges.forEach((ed) => {
        const n1 = nodeMap.get(ed.from);
        const n2 = nodeMap.get(ed.to);
        if (!n1 || !n2) return;

        gctx.beginPath();
        gctx.strokeStyle = '#475569';
        gctx.lineWidth = 2;
        gctx.moveTo(n1.x, n1.y);
        gctx.lineTo(n2.x, n2.y);
        gctx.stroke();

        // Directed arrow
        if (item.data.directed) {
          const angle = Math.atan2(n2.y - n1.y, n2.x - n1.x);
          const r = 16;
          const ax = n2.x - Math.cos(angle) * r;
          const ay = n2.y - Math.sin(angle) * r;
          gctx.beginPath();
          gctx.fillStyle = '#475569';
          gctx.moveTo(ax, ay);
          gctx.lineTo(ax - Math.cos(angle - 0.4) * 10, ay - Math.sin(angle - 0.4) * 10);
          gctx.lineTo(ax - Math.cos(angle + 0.4) * 10, ay - Math.sin(angle + 0.4) * 10);
          gctx.closePath();
          gctx.fill();
        }

        // Edge weight
        if (ed.weight) {
          const mx = (n1.x + n2.x) / 2;
          const my = (n1.y + n2.y) / 2;
          gctx.fillStyle = '#ffffff';
          gctx.beginPath();
          gctx.arc(mx, my, 9, 0, Math.PI * 2);
          gctx.fill();
          gctx.strokeStyle = '#cbd5e1';
          gctx.lineWidth = 1;
          gctx.stroke();

          gctx.fillStyle = '#6366f1';
          gctx.font = 'bold 10px sans-serif';
          gctx.textAlign = 'center';
          gctx.textBaseline = 'middle';
          gctx.fillText(String(ed.weight), mx, my);
        }
      });

      // Draw nodes
      item.data.nodes.forEach((n) => {
        const isSel = selectedNodeId === n.id;
        gctx.beginPath();
        gctx.arc(n.x, n.y, 16, 0, Math.PI * 2);
        gctx.fillStyle = isSel ? '#ede9fe' : '#ffffff';
        gctx.fill();
        gctx.strokeStyle = isSel ? '#6366f1' : '#334155';
        gctx.lineWidth = isSel ? 3 : 2;
        gctx.stroke();

        gctx.fillStyle = '#0f172a';
        gctx.font = 'bold 12px sans-serif';
        gctx.textAlign = 'center';
        gctx.textBaseline = 'middle';
        gctx.fillText(n.id, n.x, n.y);
      });
    }

    gcvs.addEventListener('pointerdown', (e) => {
      const rect = gcvs.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;

      const hitNode = item.data.nodes.find((n) => Math.hypot(n.x - mx, n.y - my) <= 18);
      if (hitNode) {
        if (selectedNodeId && selectedNodeId !== hitNode.id) {
          const existing = item.data.edges.find((ed) => (ed.from === selectedNodeId && ed.to === hitNode.id) || (!item.data.directed && ed.from === hitNode.id && ed.to === selectedNodeId));
          if (!existing) {
            const weight = String(Math.floor(Math.random() * 9) + 1);
            item.data.edges.push({ from: selectedNodeId, to: hitNode.id, weight });
          }
          selectedNodeId = null;
        } else {
          selectedNodeId = hitNode.id;
          dragNodeId = hitNode.id;
          gcvs.setPointerCapture(e.pointerId);
        }
      } else {
        selectedNodeId = null;
      }
      renderGraph();
      e.stopPropagation();
    });

    gcvs.addEventListener('pointermove', (e) => {
      if (!dragNodeId) return;
      const rect = gcvs.getBoundingClientRect();
      const mx = Math.max(20, Math.min(rect.width - 20, e.clientX - rect.left));
      const my = Math.max(20, Math.min(rect.height - 20, e.clientY - rect.top));
      const node = item.data.nodes.find((n) => n.id === dragNodeId);
      if (node) {
        node.x = mx;
        node.y = my;
        renderGraph();
      }
      e.stopPropagation();
    });

    gcvs.addEventListener('pointerup', () => {
      if (dragNodeId) {
        dragNodeId = null;
        saveWidget();
      }
    });

    body.querySelector('.boo-g-add-node').addEventListener('click', (e) => {
      e.stopPropagation();
      const rect = gcvs.getBoundingClientRect();
      const id = String.fromCharCode(65 + (item.data.nodes.length % 26)) + (item.data.nodes.length >= 26 ? Math.floor(item.data.nodes.length / 26) : '');
      const x = Math.floor(Math.random() * (rect.width - 60)) + 30;
      const y = Math.floor(Math.random() * (rect.height - 60)) + 30;
      item.data.nodes.push({ id, x, y });
      renderGraph();
      saveWidget();
    });

    body.querySelector('.boo-g-toggle-dir').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.directed = !item.data.directed;
      e.currentTarget.textContent = item.data.directed ? 'Ориентированный →' : 'Неориентированный —';
      renderGraph();
      saveWidget();
    });

    body.querySelector('.boo-g-preset-k4').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.nodes = [
        { id: 'A', x: 70, y: 40 }, { id: 'B', x: 230, y: 40 },
        { id: 'C', x: 70, y: 140 }, { id: 'D', x: 230, y: 140 }
      ];
      item.data.edges = [
        { from: 'A', to: 'B', weight: '2' }, { from: 'B', to: 'D', weight: '4' },
        { from: 'D', to: 'C', weight: '6' }, { from: 'C', to: 'A', weight: '3' },
        { from: 'A', to: 'D', weight: '5' }, { from: 'B', to: 'C', weight: '7' }
      ];
      renderGraph();
      saveWidget();
    });

    body.querySelector('.boo-g-preset-tree').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.nodes = [
        { id: 'Root', x: 150, y: 35 },
        { id: 'L', x: 80, y: 95 }, { id: 'R', x: 220, y: 95 },
        { id: 'L1', x: 50, y: 145 }, { id: 'L2', x: 110, y: 145 }
      ];
      item.data.edges = [
        { from: 'Root', to: 'L', weight: '1' }, { from: 'Root', to: 'R', weight: '2' },
        { from: 'L', to: 'L1', weight: '3' }, { from: 'L', to: 'L2', weight: '4' }
      ];
      renderGraph();
      saveWidget();
    });

    body.querySelector('.boo-g-preset-cycle').addEventListener('click', (e) => {
      e.stopPropagation();
      const r = 60, cx = 150, cy = 90;
      item.data.nodes = ['A', 'B', 'C', 'D', 'E'].map((id, i) => {
        const ang = (i * 2 * Math.PI) / 5 - Math.PI / 2;
        return { id, x: Math.round(cx + r * Math.cos(ang)), y: Math.round(cy + r * Math.sin(ang)) };
      });
      item.data.edges = [
        { from: 'A', to: 'B', weight: '1' }, { from: 'B', to: 'C', weight: '2' },
        { from: 'C', to: 'D', weight: '3' }, { from: 'D', to: 'E', weight: '4' },
        { from: 'E', to: 'A', weight: '5' }
      ];
      renderGraph();
      saveWidget();
    });

    body.querySelector('.boo-g-clear').addEventListener('click', (e) => {
      e.stopPropagation();
      item.data.nodes = [];
      item.data.edges = [];
      renderGraph();
      saveWidget();
    });

    el._onResize = () => renderGraph();
    setTimeout(renderGraph, 60);
  } else {
    body.innerHTML = `
      <div style="font-size: 12px; font-weight: 600; color: #475569; padding: 10px;">
        Модуль ${item.widgetType} активен.
      </div>
    `;
  }

  return el;
}

// --- Selection Box & Marquee Logic ---

