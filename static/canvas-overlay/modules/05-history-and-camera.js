function undo() {
  if (isReadOnly) return;
  if (boardUndoHistory.length) {
    const action = boardUndoHistory.pop();
    if (applyBoardHistoryMutation(action, 'undo')) {
      boardRedoHistory.push(action);
    } else {
      boardHistorySnapshotBytes -= action.bytes || 0;
    }
    return;
  }
  if (!strokes.length) return;

  const myId = getCurrentUserId();
  let idx = -1;
  for (let i = strokes.length - 1; i >= 0; i--) {
    const s = strokes[i];
    if (myId && s.userId && String(s.userId) !== String(myId)) {
      continue;
    }
    if (isReviewMode || isTeacherDraftMode) {
      if (s.layer === 'teacher') { idx = i; break; }
    } else {
      if (s.layer !== 'teacher') { idx = i; break; }
    }
  }
  if (idx === -1) return;

  const [popped] = strokes.splice(idx, 1);
  redoStack.push(popped);
  if (popped?.id) rememberDeletedStrokeIds([popped.id]);
  selectedIds.clear();
  dirty = true;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  saveLocal();
  scheduleSave();
  if (popped && popped.id && (popped.layer !== 'teacher' || isReviewMode || isTeacherDraftMode)) {
    realtimeSyncAdapter?.onStrokesDelete?.([popped.id]);
  }
}

function redo() {
  if (isReadOnly) return;
  if (boardRedoHistory.length) {
    const action = boardRedoHistory.pop();
    if (applyBoardHistoryMutation(action, 'redo')) {
      boardUndoHistory.push(action);
    } else {
      boardHistorySnapshotBytes -= action.bytes || 0;
    }
    return;
  }
  if (!redoStack.length) return;

  const myId = getCurrentUserId();
  let idx = -1;
  for (let i = redoStack.length - 1; i >= 0; i--) {
    const s = redoStack[i];
    if (myId && s.userId && String(s.userId) !== String(myId)) {
      continue;
    }
    if (isReviewMode || isTeacherDraftMode) {
      if (s.layer === 'teacher') { idx = i; break; }
    } else {
      if (s.layer !== 'teacher') { idx = i; break; }
    }
  }
  if (idx === -1) return;

  const [undone] = redoStack.splice(idx, 1);
  // Deleted IDs are tombstoned by the room server; redo is a new creation.
  const restored = { ...undone, id: generateId(undone.type || 'strk') };
  strokes.push(restored);
  dirty = true;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  saveLocal();
  scheduleSave();
  if (restored) {
    realtimeSyncAdapter?.onStrokeCommit?.(restored);
  }
}

function executeClearAll() {
  if (isReadOnly) return;
  const isTeacherUser = isReviewMode || isTeacherDraftMode || (typeof window !== 'undefined' && window.trainerOsConfig?.role === 'teacher');
  if (typeof window !== 'undefined' && window.trainerOsConfig?.room_mode && !isTeacherUser) {
    return;
  }
  recordBoardHistoryMutation(strokes, []);
  rememberDeletedStrokeIds(strokes.map((stroke) => stroke.id));
  strokes.length = 0;
  redoStack = [];
  selectedIds.clear();
  dirty = true;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  updateSelectionBox();
  saveLocal();
  scheduleSave();
  updateSaveStatus('unsaved');
  realtimeSyncAdapter?.onBoardClear?.(currentPageId);
}

// --- Persistence Engine ---

function usesRoomPersistence() {
  return (contextType === 'lesson' || contextType === 'lesson_task') &&
    !Boolean(window.trainerOsConfig?.homework_mode);
}

function isSandboxWorkspaceContext() {
  return contextType === 'sandbox_workspace' && Number(contextId) > 0;
}

function setSandboxHeaderSaveState(state) {
  if (!isSandboxWorkspaceContext()) return;
  const pill = document.getElementById('sandbox-save-state');
  if (!pill) return;
  const label = pill.querySelector('span');
  const icon = pill.querySelector('i');
  if (state === 'saving') {
    if (label) label.textContent = 'Сохранение…';
    if (icon) icon.className = 'ph-bold ph-spinner animate-spin';
  } else if (state === 'error') {
    if (label) label.textContent = 'Ошибка сохранения';
    if (icon) icon.className = 'ph-bold ph-warning-circle text-rose-600';
  } else {
    if (label) label.textContent = 'Все изменения сохранены';
    if (icon) icon.className = 'ph-bold ph-cloud-check';
  }
}

function scheduleSave() {
  if (usesRoomPersistence()) return;
  if (saveTimer) clearTimeout(saveTimer);
  updateSaveStatus('unsaved');
  if (isSandboxWorkspaceContext()) {
    setSandboxHeaderSaveState('saving');
    saveTimer = setTimeout(() => saveToServer(), 800);
    return;
  }
  saveTimer = setTimeout(() => saveToServer(), 3000);
}

function captureSandboxPreview() {
  const firstPage = Array.isArray(pages) && pages.length ? pages[0] : null;
  const firstStrokes = firstPage ? (firstPage.strokes || []) : (strokes || []);
  if (!firstStrokes.length) {
    return { empty: true, dataUrl: null };
  }
  if (!canvas || !canvas.width || !canvas.height) {
    return { empty: false, dataUrl: null };
  }
  if (firstPage && currentPageId !== firstPage.id) {
    // Do not overwrite page 1 thumbnail with a different page's pixels.
    return { empty: false, dataUrl: null };
  }
  try {
    const targetW = 480;
    const targetH = 270;
    const off = document.createElement('canvas');
    off.width = targetW;
    off.height = targetH;
    const octx = off.getContext('2d');
    if (!octx) return { empty: false, dataUrl: null };
    octx.fillStyle = '#ffffff';
    octx.fillRect(0, 0, targetW, targetH);

    const srcW = canvas.width;
    const srcH = canvas.height;
    const scale = Math.min(targetW / srcW, targetH / srcH);
    const dw = srcW * scale;
    const dh = srcH * scale;
    const dx = (targetW - dw) / 2;
    const dy = (targetH - dh) / 2;
    octx.drawImage(canvas, 0, 0, srcW, srcH, dx, dy, dw, dh);

    const maxChars = 72000;
    let dataUrl = off.toDataURL('image/webp', 0.72);
    if (!dataUrl || !dataUrl.startsWith('data:image/webp')) {
      dataUrl = off.toDataURL('image/jpeg', 0.75);
    }
    if (dataUrl.length > maxChars) {
      dataUrl = off.toDataURL('image/webp', 0.5);
      if (!dataUrl.startsWith('data:image/webp') || dataUrl.length > maxChars) {
        dataUrl = off.toDataURL('image/jpeg', 0.55);
      }
    }
    if (dataUrl.length > maxChars) {
      return { empty: false, dataUrl: null };
    }
    return { empty: false, dataUrl };
  } catch (_) {
    return { empty: false, dataUrl: null };
  }
}

function insertImageFromUrl(src, name = 'image') {
  if (!src || isReadOnly) return false;
  const img = new Image();
  img.crossOrigin = 'anonymous';
  img.onload = () => {
    const vw = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
    const vh = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
    const maxW = Math.min(460, vw * 0.55);
    const maxH = Math.min(360, vh * 0.55);
    let w = img.naturalWidth || 320;
    let h = img.naturalHeight || 220;
    const scale = Math.min(1, maxW / w, maxH / h);
    w = Math.max(80, w * scale);
    h = Math.max(60, h * scale);
    const center = screenToWorld(vw / 2, vh / 2);
    const stroke = {
      id: generateId('img'),
      type: 'image',
      src,
      name: String(name || 'image').slice(0, 120),
      points: [
        { x: center.x - w / 2, y: center.y - h / 2 },
        { x: center.x + w / 2, y: center.y + h / 2 },
      ],
      createdAt: Date.now(),
      authorId: getCurrentUserId(),
      pageId: currentPageId,
    };
    pushUndoSnapshot();
    strokes.push(stroke);
    syncPageStrokes();
    imageCache.set(src, img);
    dirty = true;
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    redraw();
    scheduleSave();
  };
  img.src = src;
  return true;
}

async function saveToServer() {
  if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; }
  if (usesRoomPersistence()) return true;
  const isSandbox = isSandboxWorkspaceContext();
  if (!isSandbox && !taskId) return false;
  if (pendingSavePromise) await waitPendingSave();
  if (!dirty && (isSandbox || strokes.length === 0)) return true;

  updateSaveStatus('saving');
  if (isSandbox) setSandboxHeaderSaveState('saving');

  const cleanStrokesForSave = (arr) => (arr || []).map((s) => {
    const copy = { ...s };
    delete copy._cacheCanvas;
    delete copy._cacheOrigin;
    return copy;
  });

  const saveUrl = isSandbox ? `/sandbox/api/workspaces/${Number(contextId)}/canvas` : '/api/canvas/save';
  const body = {
    task_id: taskId,
    context_type: contextType,
    context_id: contextId,
    strokes: {
      version: 2,
      pages: pages.map((p) => ({ ...p, strokes: cleanStrokesForSave(p.strokes) })),
      currentPageId,
      strokes: cleanStrokesForSave(strokes), // legacy compatibility
    },
  };
  if (isSandbox) {
    const preview = captureSandboxPreview();
    body.preview_data_url = preview.dataUrl;
    if (preview.empty) body.preview_empty = true;
  }
  const serializedBody = JSON.stringify(body);
  const useKeepalive = isSandbox && serializedBody.length <= 58000;

  pendingSavePromise = (async () => {
    try {
      const response = await fetch(saveUrl, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: useKeepalive,
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken(),
          'X-Requested-With': 'XMLHttpRequest',
        },
        body: serializedBody,
      });
      if (!response.ok) throw new Error('Не удалось сохранить холст');
      dirty = false;
      updateSaveStatus('saved');
      if (isSandbox) setSandboxHeaderSaveState('saved');
      if (!isSandbox && strokes && strokes.length > 0 && typeof window.triggerAchievement === 'function') {
        window.triggerAchievement('canvas_save');
      }
      loadState.lastAt = 0;
      loadState.lastData = null;
      if (!isSandbox) saveLocal();
      updateBadge();
      return true;
    } catch (e) {
      console.warn('Canvas save failed:', e);
      updateSaveStatus('unsaved');
      if (isSandbox) setSandboxHeaderSaveState('error');
      return false;
    } finally {
      pendingSavePromise = null;
    }
  })();
  return await pendingSavePromise;
}

async function waitPendingSave() {
  if (pendingSavePromise) {
    try { await pendingSavePromise; } catch (_) {}
  }
}

async function fetchCanvasState(force = false) {
  const key = contextKey();
  if (!key) return null;

  const now = Date.now();
  if (loadState.promise && loadState.key === key) return loadState.promise;
  if (!force && loadState.key === key && loadState.lastData && now - loadState.lastAt < LOAD_CACHE_TTL_MS) {
    return loadState.lastData;
  }

  const params = new URLSearchParams({ task_id: taskId, context_type: contextType });
  if (contextId) params.set('context_id', contextId);

  const isSandbox = isSandboxWorkspaceContext();
  const loadUrl = isSandbox
    ? `/sandbox/api/workspaces/${Number(contextId)}/canvas`
    : ('/api/canvas/load?' + params.toString());

  loadState.key = key;
  loadState.promise = fetch(loadUrl, {
    credentials: 'same-origin',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
    .then((res) => res.json())
    .then((data) => {
      loadState.lastAt = Date.now();
      loadState.lastData = data;
      return data;
    })
    .finally(() => {
      loadState.promise = null;
    });

  return loadState.promise;
}

function scheduleExistingDrawingCheck() {
  if (checkTimer) clearTimeout(checkTimer);
  checkTimer = setTimeout(() => {
    checkTimer = null;
    checkExistingDrawing();
  }, LOAD_DEBOUNCE_MS);
}

async function loadFromServer() {
  const isLessonRoom = (contextType === 'lesson' || contextType === 'lesson_task') && !Boolean(window.trainerOsConfig?.homework_mode);
  if (isLessonRoom) return;

  if (!isSandboxWorkspaceContext() && !taskId) {
    pages = [{ id: 'page_1', title: 'Страница 1', background: 'dots', strokes: [] }];
    currentPageId = 'page_1';
    syncPageStrokes();
    redraw();
    updateSelectionBox();
    return;
  }

  const localData = loadLocal();
  if (localData) {
    unpackLoadedData(localData);
    redraw();
    updateSelectionBox();
    updateBadge();
  }

  await waitPendingSave();
  try {
    const data = await fetchCanvasState(false);
    if (data.success && data.strokes) {
      const parsed = typeof data.strokes === 'string' ? JSON.parse(data.strokes) : data.strokes;
      unpackLoadedData(parsed);
    }
  } catch (_) {}

  redoStack = [];
  selectedIds.clear();
  dirty = false;
  saveLocal();
  renderPageTabs();
  applyCanvasBackground(getActivePage().background || 'dots');
  redraw();
  updateSelectionBox();
  updateBadge();
  updateReviewLayerUI();
}

function unpackLoadedData(parsed) {
  const cleanStrokes = (list) => {
    if (!Array.isArray(list)) return;
    list.forEach((s) => {
      if (s && s._cacheCanvas && !(s._cacheCanvas instanceof HTMLCanvasElement)) {
        delete s._cacheCanvas;
        delete s._cacheOrigin;
      }
    });
  };

  if (parsed && parsed.version === 2 && Array.isArray(parsed.pages)) {
    pages = parsed.pages;
    currentPageId = parsed.currentPageId || pages[0].id;
    pages.forEach((p) => cleanStrokes(p.strokes));
    syncPageStrokes();
  } else if (Array.isArray(parsed)) {
    // Legacy flat strokes array
    strokes = parsed.map((s) => ({ ...s, id: s.id || generateId(s.type) }));
    cleanStrokes(strokes);
    pages = [{ id: 'page_1', title: 'Страница 1', background: 'dots', strokes }];
    currentPageId = 'page_1';
  }
}

function updateBadge() {
  if (fabBadge) {
    fabBadge.style.display = strokes.length > 0 ? '' : 'none';
  }
}

// --- Zoom & Pan Logic ---

function zoomBy(factor) {
  const origin = canvasOrigin();
  const w = canvas.width / Math.max(dpr, 1);
  const h = canvas.height / Math.max(dpr, 1);
  zoomAtPoint(origin.left + w / 2, origin.top + h / 2, factor, { immediate: true });
}

function zoomAtPoint(clientX, clientY, factor, options = {}) {
  const origin = canvasOrigin();
  const width = canvas.width / Math.max(dpr, 1);
  const height = canvas.height / Math.max(dpr, 1);
  const mouseX = clientX - origin.left;
  const mouseY = clientY - origin.top;

  const prevScale = viewScale;
  const nextScale = Math.max(0.2, Math.min(4.0, viewScale * factor));
  if (Math.abs(nextScale - prevScale) < 0.001) return;

  const worldX = (mouseX - width / 2 - viewOffsetX) / prevScale + width / 2;
  const worldY = (mouseY - height / 2 - viewOffsetY) / prevScale + height / 2;

  const nextOffsetX = mouseX - width / 2 - (worldX - width / 2) * nextScale;
  const nextOffsetY = mouseY - height / 2 - (worldY - height / 2) * nextScale;
  if (typeof commitCameraState === 'function') {
    commitCameraState({ zoom: nextScale, panX: nextOffsetX, panY: nextOffsetY, source: 'zoom', persist: true, immediate: Boolean(options?.immediate), broadcast: false });
  } else {
    viewScale = nextScale;
    viewOffsetX = nextOffsetX;
    viewOffsetY = nextOffsetY;
    if (typeof savePageCamera === 'function') savePageCamera(currentPageId, { immediate: Boolean(options?.immediate) });
    updateZoomBadge();
  }
  if (typeof beginStaticLayerCameraGesture === 'function') beginStaticLayerCameraGesture(90);
  scheduleRedraw();
  updateSelectionBox();
  realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
}

function resetZoom() {
  if (typeof commitCameraState === 'function') {
    commitCameraState({ zoom: 1, panX: 0, panY: 0, source: 'reset', persist: true, immediate: true, broadcast: false });
  } else {
    viewScale = 1;
    viewOffsetX = 0;
    viewOffsetY = 0;
    savePageCamera(currentPageId, { immediate: true });
    updateZoomBadge();
  }
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  scheduleRedraw();
  updateSelectionBox();
  realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
}

function updateZoomBadge() {
  const zoomLabel = document.getElementById('boo-tb-zoom-label');
  if (zoomLabel) zoomLabel.textContent = `${Math.round(viewScale * 100)}%`;
}

let wheelPersistFlushTimer = null;
function _scheduleWheelCameraFlush() {
  if (wheelPersistFlushTimer !== null) clearTimeout(wheelPersistFlushTimer);
  wheelPersistFlushTimer = setTimeout(() => {
    wheelPersistFlushTimer = null;
    if (typeof savePageCamera === 'function') savePageCamera(currentPageId, { immediate: true });
  }, 180);
}

function onWheel(e) {
  if (!isOpen) return;
  window.stopRemoteCameraAnimation?.();
  if (e.shiftKey) {
    e.preventDefault();
    if (typeof commitCameraState === 'function') {
      commitCameraState({ zoom: viewScale, panX: viewOffsetX - e.deltaY, panY: viewOffsetY, source: 'wheel_shift', persist: true, immediate: false, broadcast: false });
    } else {
      viewOffsetX -= e.deltaY;
      if (typeof savePageCamera === 'function') savePageCamera(currentPageId);
    }
    _scheduleWheelCameraFlush();
    if (typeof beginStaticLayerCameraGesture === 'function') beginStaticLayerCameraGesture(90);
    scheduleRedraw();
    updateSelectionBox();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
    return;
  }
  // Trackpad two-finger horizontal pan (non-pinch wheel with horizontal delta)
  if (!e.ctrlKey && !e.metaKey && Math.abs(e.deltaX) > 0 && Math.abs(e.deltaY) < 60) {
    e.preventDefault();
    if (typeof commitCameraState === 'function') {
      commitCameraState({ zoom: viewScale, panX: viewOffsetX - e.deltaX, panY: viewOffsetY - e.deltaY, source: 'trackpad', persist: true, immediate: false, broadcast: false });
    } else {
      viewOffsetX -= e.deltaX;
      viewOffsetY -= e.deltaY;
      if (typeof savePageCamera === 'function') savePageCamera(currentPageId);
    }
    _scheduleWheelCameraFlush();
    if (typeof beginStaticLayerCameraGesture === 'function') beginStaticLayerCameraGesture(90);
    scheduleRedraw();
    updateSelectionBox();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
    return;
  }
  e.preventDefault();
  const zoomFactor = e.deltaY < 0 ? 1.10 : 1 / 1.10;
  zoomAtPoint(e.clientX, e.clientY, zoomFactor);
  _scheduleWheelCameraFlush();
}

function canvasOrigin() {
  if (!overlay) return { left: 0, top: 0 };
  const rect = overlay.getBoundingClientRect();
  return { left: rect.left + window.scrollX, top: rect.top + window.scrollY };
}

function resizeCanvas() {
  if (!canvas) return;
  if (embeddedTarget && !embeddedTarget.isConnected) embeddedTarget = null;
  if (embeddedTarget) {
    const width = Math.max(1, embeddedTarget.clientWidth);
    const height = Math.max(1, embeddedTarget.clientHeight);
    dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    if (laserCanvas) {
      if (laserCanvas.parentElement && laserCanvas.parentElement.id === 'lesson-os-top-laser-layer') {
        const lParent = laserCanvas.parentElement;
        laserCanvas.width = Math.floor(lParent.clientWidth * dpr);
        laserCanvas.height = Math.floor(lParent.clientHeight * dpr);
        laserCanvas.style.width = `${lParent.clientWidth}px`;
        laserCanvas.style.height = `${lParent.clientHeight}px`;
      } else {
        laserCanvas.width = canvas.width;
        laserCanvas.height = canvas.height;
        laserCanvas.style.width = canvas.style.width;
        laserCanvas.style.height = canvas.style.height;
      }
    }
    overlay.style.width = `${width}px`;
    overlay.style.height = `${height}px`;
    redraw();
    updateSelectionBox();
    drawLaserTop();
    return;
  }
  const doc = document.documentElement;
  const body = document.body;
  const width = Math.max(
    doc ? doc.scrollWidth : 0, doc ? doc.clientWidth : 0,
    body ? body.scrollWidth : 0, body ? body.clientWidth : 0,
    window.innerWidth || 0
  );
  const height = Math.max(
    doc ? doc.scrollHeight : 0, doc ? doc.clientHeight : 0,
    body ? body.scrollHeight : 0, body ? body.clientHeight : 0,
    window.innerHeight || 0
  );
  dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  if (laserCanvas) {
    laserCanvas.width = canvas.width;
    laserCanvas.height = canvas.height;
    laserCanvas.style.width = canvas.style.width;
    laserCanvas.style.height = canvas.style.height;
  }
  if (overlay) {
    overlay.style.width = `${width}px`;
    overlay.style.height = `${height}px`;
  }
  redraw();
  updateSelectionBox();
  drawLaserTop();
}

function pointForEvent(e, space) {
  const origin = canvasOrigin();
  const width = canvas.width / Math.max(dpr, 1);
  const height = canvas.height / Math.max(dpr, 1);
  const pageX = e.pageX !== undefined ? e.pageX : e.clientX + window.scrollX;
  const pageY = e.pageY !== undefined ? e.pageY : e.clientY + window.scrollY;
  const displayedX = pageX - origin.left;
  const displayedY = pageY - origin.top;
  if (!space) {
    const x = (displayedX - width / 2 - viewOffsetX) / viewScale + width / 2;
    const y = (displayedY - height / 2 - viewOffsetY) / viewScale + height / 2;
    return { x, y };
  }
  const x = origin.left + (displayedX - width / 2 - viewOffsetX) / viewScale + width / 2;
  const y = origin.top + (displayedY - height / 2 - viewOffsetY) / viewScale + height / 2;
  const rx = (x - space.left) / Math.max(space.width, 1);
  const ry = (y - space.top) / Math.max(space.height, 1);
  return { x, y, rx, ry };
}

function resolvePointForRender(p, stroke, activeRect) {
  if (!p) return { x: 0, y: 0 };
  const hasRelative = Boolean(stroke && stroke.space) && Number.isFinite(Number(p.rx)) && Number.isFinite(Number(p.ry));
  if (hasRelative) {
    if (activeRect && (!stroke.space.task_id || Number(stroke.space.task_id) === Number(activeRect.task_id))) {
      return {
        x: activeRect.left + Number(p.rx) * activeRect.width,
        y: activeRect.top + Number(p.ry) * activeRect.height,
      };
    }
    return {
      x: Number(stroke.space.left || 0) + Number(p.rx) * Number(stroke.space.width || 1),
      y: Number(stroke.space.top || 0) + Number(p.ry) * Number(stroke.space.height || 1),
    };
  }
  return {
    x: Number.isFinite(Number(p.x)) ? Number(p.x) : 0,
    y: Number.isFinite(Number(p.y)) ? Number(p.y) : 0,
  };
}

function pointToScreen(worldPoint, stroke, activeRect) {
  const origin = canvasOrigin();
  const width = canvas.width / Math.max(dpr, 1);
  const height = canvas.height / Math.max(dpr, 1);
  const mapped = resolvePointForRender(worldPoint, stroke, activeRect);
  const localX = (stroke && stroke.space) ? (mapped.x - origin.left) : mapped.x;
  const localY = (stroke && stroke.space) ? (mapped.y - origin.top) : mapped.y;
  return {
    x: width / 2 + (localX - width / 2) * viewScale + viewOffsetX,
    y: height / 2 + (localY - height / 2) * viewScale + viewOffsetY,
  };
}

function getActiveTaskContentRect() {
  if (embeddedTarget) {
    const rect = embeddedTarget.getBoundingClientRect();
    return {
      left: rect.left + window.scrollX,
      top: rect.top + window.scrollY,
      width: Math.max(rect.width, 1),
      height: Math.max(rect.height, 1),
      task_id: document.querySelector('.tw-shell')?.dataset.assignmentTaskId || taskId,
    };
  }
  let el = null;
  const workspaceShell = document.querySelector('.tw-shell');
  if (workspaceShell && workspaceShell.dataset) {
    el = document.querySelector('.tw-task-panel .tw-task-content');
    if (el && el.getBoundingClientRect) {
      const rect = el.getBoundingClientRect();
      return {
        left: rect.left + window.scrollX,
        top: rect.top + window.scrollY,
        width: Math.max(rect.width, 1),
        height: Math.max(rect.height, 1),
        task_id: workspaceShell.dataset.assignmentTaskId || taskId,
      };
    }
  }
  const cardId = document.body?.dataset?.canvasTaskCardId;
  if (cardId) {
    const card = document.getElementById(cardId);
    if (card) el = card.querySelector('.exec-unlocked > .task-content, .task-content-grade');
  }
  if (!el) el = document.querySelector('.task-card.task-panel-active .exec-unlocked > .task-content');
  if (!el) el = document.querySelector('.task-card-grade.task-panel-active .task-content-grade');
  if (!el) el = document.querySelector('.task-card .task-content, .task-card-grade .task-content-grade');
  if (!el) el = document.querySelector('.tw-task-content');
  if (!el || !el.getBoundingClientRect) return null;
  const rect = el.getBoundingClientRect();
  return {
    left: rect.left + window.scrollX,
    top: rect.top + window.scrollY,
    width: Math.max(rect.width, 1),
    height: Math.max(rect.height, 1),
    task_id: taskId || null,
  };
}

// --- Keyboard Shortcuts & Tool Selection ---

function setTool(t) {
  if (isReadOnly && !['select', 'pan'].includes(t)) {
    t = 'select';
  }
  if (textEditor && t !== 'text') finishTextEntry(true);
  if (ALL_SHAPE_IDS.includes(t)) {
    tool = 'shape';
    currentShape = t;
    updateShapeIcon();
  } else {
    tool = t;
  }
  if (overlay) overlay.dataset.tool = tool;
  if (objectLayer) {
    objectLayer.style.pointerEvents = (tool === 'laser') ? 'none' : '';
  }
  const brushIds = ['pen', 'ballpoint', 'fountain_pen', 'pencil', 'brush', 'felt_tip', 'highlighter', 'neon', 'airbrush', 'dashed_pen'];
  if (brushIds.includes(t)) {
    currentBrush = t;
    updateBrushIcon();
  }
  if (tool !== 'select') {
    selectedIds.clear();
    updateSelectionBox();
  }
  if (tool !== 'laser') {
    toggleLaserMenu(false);
    laserTrail = [];
    if (laserCtx && laserCanvas) {
      laserCtx.setTransform(1, 0, 0, 1, 0, 0);
      laserCtx.clearRect(0, 0, laserCanvas.width, laserCanvas.height);
      laserCleared = true;
    }
  }
  const buttons = {
    select: 'boo-tb-select',
    pan: 'boo-tb-pan',
    pen: 'boo-tb-pen',
    shape: 'boo-tb-shape',
    eraser_stroke: 'boo-tb-eraser',
    eraser_object: 'boo-tb-eraser',
  };
  Object.entries(buttons).forEach(([name, id]) => {
    const button = document.getElementById(id);
    if (!button) return;
    const isShapeTool = (id === 'boo-tb-shape') && (tool === 'shape' || ALL_SHAPE_IDS.includes(t));
    const isEraserTool = (id === 'boo-tb-eraser') && (tool === 'eraser_stroke' || tool === 'eraser_object');
    const active = (name === tool) || (id === 'boo-tb-pen' && brushIds.includes(tool)) || isShapeTool || isEraserTool;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  if (brushMenu) {
    brushMenu.querySelectorAll('.tb-brush-opt').forEach((b) => {
      b.classList.toggle('active', b.dataset.brush === (currentBrush || tool));
    });
  }
  if (shapesMenu) {
    shapesMenu.querySelectorAll('.tb-shape-opt').forEach((b) => {
      b.classList.toggle('active', b.dataset.shape === currentShape);
    });
  }
  const moreToolIds = ['connector', 'note', 'text', 'laser', 'eyedropper'];
  const moreBtn = document.getElementById('boo-tb-more');
  if (moreBtn) {
    moreBtn.classList.toggle('active', moreToolIds.includes(tool));
  }
  updateMoreMenuUi();
  updateEraserUi();
  updateCursor();
}

function updateCursor() {
  if (!canvas) return;
  if (spaceKeyHeld || middlePanActive || tool === 'pan') {
    canvas.style.cursor = isPointerDown ? 'grabbing' : 'grab';
  } else if (tool === 'select') {
    canvas.style.cursor = 'default';
  } else if (tool === 'lasso') {
    canvas.style.cursor = 'crosshair';
  } else if (tool === 'eraser_stroke' || tool === 'eraser_object') {
    canvas.style.cursor = 'cell';
  } else if (tool === 'text') {
    canvas.style.cursor = 'text';
  } else if (tool === 'laser') {
    canvas.style.cursor = isPointerDown ? 'none' : 'crosshair';
  } else if (tool === 'eyedropper') {
    canvas.style.cursor = 'copy';
  } else {
    canvas.style.cursor = 'crosshair';
  }
}

function onKeyDown(e) {
  if (!isOpen) return;

  if (e.code === 'Space' && !e.repeat && !isTypingInInput(e.target)) {
    spaceKeyHeld = true;
    updateCursor();
    e.preventDefault();
    return;
  }

  if (e.key === 'Escape') {
    if (textEditor) { finishTextEntry(false); e.preventDefault(); return; }
    if (selectedIds.size > 0) { selectedIds.clear(); updateSelectionBox(); e.preventDefault(); return; }
    closeCatalogModal();
    closeExportModal();
    closeMathModal();
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    toggleBgSelectorPopover(false);
    if (!embeddedTarget) close();
    return;
  }

  const isCtrl = e.ctrlKey || e.metaKey;
  const code = e.code;
  const key = (e.key || '').toLowerCase();

  // 1. Ctrl / Meta Key Combinations (support Russian and English keyboard layouts)
  if (isCtrl) {
    if (isTypingInInput(e.target)) return;

    // Ctrl+Z: Undo (excluding shift)
    if ((code === 'KeyZ' || key === 'z' || key === 'я') && !e.shiftKey) {
      if (!isReadOnly) undo();
      e.preventDefault();
      return;
    }

    // Ctrl+Y or Ctrl+Shift+Z: Redo
    if (code === 'KeyY' || key === 'y' || key === 'н' || ((code === 'KeyZ' || key === 'z' || key === 'я') && e.shiftKey)) {
      if (!isReadOnly) redo();
      e.preventDefault();
      return;
    }

    // Ctrl+C: Copy
    if (code === 'KeyC' || key === 'c' || key === 'с') {
      if (selectedIds.size > 0) {
        copySelected();
        e.preventDefault();
        return;
      }
    }

    // Ctrl+X: Cut
    if (code === 'KeyX' || key === 'x' || key === 'ч') {
      if (selectedIds.size > 0) {
        if (!isReadOnly) cutSelected();
        e.preventDefault();
        return;
      }
    }

    // Ctrl+V: Paste
    if (code === 'KeyV' || key === 'v' || key === 'м') {
      if (isReadOnly) { e.preventDefault(); return; }
      // Do not preventDefault here! Allow browser to dispatch native 'paste' event,
      // so onPaste(e) can inspect e.clipboardData for screenshots, images, external text,
      // and internal canvas objects.
      return;
    }

    // Ctrl+D: Duplicate
    if (code === 'KeyD' || key === 'd' || key === 'в') {
      if (selectedIds.size > 0) {
        if (!isReadOnly) duplicateSelected();
        e.preventDefault();
        return;
      }
    }

    // Ctrl+A: Select All
    if (code === 'KeyA' || key === 'a' || key === 'ф') {
      if (strokes.length > 0) {
        selectedIds = new Set(strokes.map((s) => s.id));
        setTool('select');
        updateSelectionBox();
        e.preventDefault();
        return;
      }
    }

    // Do NOT fall through to single-letter tool selection while holding Ctrl!
    return;
  }

  // 2. Delete / Backspace
  if ((code === 'Delete' || code === 'Backspace' || key === 'delete' || key === 'backspace') && !isTypingInInput(e.target)) {
    if (selectedIds.size > 0) {
      if (!isReadOnly) deleteSelected();
      e.preventDefault();
      return;
    }
  }

  if (isTypingInInput(e.target)) return;

  if (isReadOnly) {
    if (code === 'KeyV' || key === 'v' || key === 'м') { setTool('select'); e.preventDefault(); }
    else if (code === 'KeyH' || key === 'h' || key === 'р') { setTool('pan'); e.preventDefault(); }
    else if (code === 'KeyL' || key === 'l' || key === 'д') {
      if (isReviewMode || hasTeacherLayer()) toggleTeacherLayer();
      e.preventDefault();
    }
    return;
  }

  // 3. Single-Key Tool Selection (support both physical code and Latin/Cyrillic characters)
  if (code === 'KeyV' || key === 'v' || key === 'м') { setTool('select'); e.preventDefault(); }
  else if (code === 'KeyH' || key === 'h' || key === 'р') { setTool('pan'); e.preventDefault(); }
  else if (code === 'KeyP' || key === 'p' || key === 'з' || code === 'KeyB' || key === 'b' || key === 'и') { setTool('pen'); e.preventDefault(); }
  else if (code === 'KeyM' || key === 'm' || key === 'ь') { setTool('highlighter'); e.preventDefault(); }
  else if (code === 'KeyR' || key === 'r' || key === 'к') { setTool(currentShape); e.preventDefault(); }
  else if (code === 'KeyS' || key === 's' || key === 'ы') { setTool('note'); e.preventDefault(); }
  else if (code === 'KeyT' || key === 't' || key === 'е') { setTool('text'); e.preventDefault(); }
  else if (code === 'KeyI' || key === 'i' || key === 'ш') { hiddenFileInput?.click(); e.preventDefault(); }
  else if (code === 'KeyE' || key === 'e' || key === 'у') {
    if (tool === 'eraser_stroke') {
      toggleEraserMenu();
    } else {
      setTool('eraser_stroke');
    }
    e.preventDefault();
  }
  else if (code === 'KeyL' || key === 'l' || key === 'д') {
    if (isReviewMode || hasTeacherLayer()) {
      toggleTeacherLayer();
    } else {
      setTool('laser');
    }
    e.preventDefault();
  }
  else if (code === 'BracketLeft' || key === '[' || key === 'х') {
    if (tool === 'eraser_stroke' || tool === 'eraser_object') {
      setEraserSize(Math.max(6, eraserSize - 4));
    } else {
      setPenSize(Math.max(1, penSize - 2));
    }
    e.preventDefault();
  }
  else if (code === 'BracketRight' || key === ']' || key === 'ъ') {
    if (tool === 'eraser_stroke' || tool === 'eraser_object') {
      setEraserSize(Math.min(100, eraserSize + 4));
    } else {
      setPenSize(Math.min(28, penSize + 2));
    }
    e.preventDefault();
  }
  else if (code === 'Digit0' || key === '0') { resetZoom(); e.preventDefault(); }
  else if (key === '+' || key === '=' || code === 'Equal') { zoomBy(1.2); e.preventDefault(); }
  else if (key === '-' || code === 'Minus') { zoomBy(1 / 1.2); e.preventDefault(); }
}

function onKeyUp(e) {
  if (e.code === 'Space') {
    spaceKeyHeld = false;
    updateCursor();
  }
}

function onGlobalPointerDown(e) {
  if (!isOpen && !embeddedTarget) return;
  if (e.target.closest('.boo-canvas-shapes-menu, .boo-canvas-brush-menu, .boo-canvas-laser-menu, .boo-canvas-eraser-menu, .boo-canvas-more-menu, .boo-canvas-props-popover, .boo-canvas-clear-confirm, .boo-canvas-toolbar, .boo-canvas-bg-selector, .boo-catalog-modal, .boo-export-modal, .boo-math-modal')) {
    return;
  }
  toggleBrushMenu(false);
  toggleShapesMenu(false);
  toggleLaserMenu(false);
  toggleEraserMenu(false);
  toggleMoreMenu(false);
  togglePropPopover(false);
  toggleClearConfirm(false);
}

function onPaste(e) {
  if (!isOpen || isReadOnly || isTypingInInput(e.target)) return;

  if (e.clipboardData) {
    if (e.clipboardData.items) {
      for (let i = 0; i < e.clipboardData.items.length; i++) {
        const item = e.clipboardData.items[i];
        if (item && item.type && item.type.indexOf('image') !== -1) {
          const file = item.getAsFile();
          if (file) {
            const clientX = lastPointerPos ? lastPointerPos.clientX : undefined;
            const clientY = lastPointerPos ? lastPointerPos.clientY : undefined;
            compressAndInsertImage(file, clientX, clientY);
            e.preventDefault();
            return;
          }
        }
      }
    }
    if (e.clipboardData.files && e.clipboardData.files.length > 0) {
      for (let i = 0; i < e.clipboardData.files.length; i++) {
        const file = e.clipboardData.files[i];
        if (file && file.type && file.type.startsWith('image/')) {
          const clientX = lastPointerPos ? lastPointerPos.clientX : undefined;
          const clientY = lastPointerPos ? lastPointerPos.clientY : undefined;
          compressAndInsertImage(file, clientX, clientY);
          e.preventDefault();
          return;
        }
      }
    }

    // Check text in clipboardData
    try {
      const text = e.clipboardData.getData('text/plain');
      if (text && text.trim().length > 0) {
        let isCanvasJson = false;
        try {
          const parsed = JSON.parse(text);
          if (parsed && parsed.source === 'boostudy_canvas' && Array.isArray(parsed.objects)) {
            clipboardObjects = parsed.objects;
            isCanvasJson = true;
          }
        } catch (_) {}

        if (!isCanvasJson) {
          const clientX = lastPointerPos ? lastPointerPos.clientX : undefined;
          const clientY = lastPointerPos ? lastPointerPos.clientY : undefined;
          insertNote('yellow', clientX, clientY, text.trim());
          e.preventDefault();
          return;
        }
      }
    } catch (_) {}
  }

  if (clipboardObjects && clipboardObjects.length > 0) {
    pasteClipboardObjects();
    e.preventDefault();
  }
}

function isTypingInInput(target) {
  const roomKeyboard = window.lessonRoomKeyboard;
  if (roomKeyboard?.isRoomMode?.()) {
    if (!roomKeyboard.isBoardActive() || roomKeyboard.treatsTargetAsText?.(target)) return true;
    return false;
  }
  if (!target) return false;
  const tag = target.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable) return true;
  if (target.closest && target.closest('input, textarea, [contenteditable="true"], .monaco-editor, .cm-editor, .terminal-container, .terminal-input, #terminal-window, #code-window, #notes-window, .glass-os-window:not(#canvas-window)')) {
    return true;
  }
  return false;
}

// --- Toolbar Drag ---

function onToolbarDragStart(e) {
  if (embeddedTarget) return;
  if (e.target.closest('.tb-btn, .tb-props-btn, input, button')) return;
  tbDragging = true;
  toolbar.classList.add('dragging');
  tbDragStart = { x: e.clientX, y: e.clientY, left: toolbar.offsetLeft, top: toolbar.offsetTop };
  toolbar.setPointerCapture(e.pointerId);

  const onMove = (ev) => {
    if (!tbDragging) return;
    const dx = ev.clientX - tbDragStart.x;
    const dy = ev.clientY - tbDragStart.y;
    toolbar.style.left = (tbDragStart.left + dx) + 'px';
    toolbar.style.top = (tbDragStart.top + dy) + 'px';
    toolbar.style.transform = 'none';
    if (shapesMenu) shapesMenu.style.left = `${toolbar.offsetLeft + toolbar.offsetWidth + 8}px`;
    if (propPopover) propPopover.style.left = `${toolbar.offsetLeft + toolbar.offsetWidth + 8}px`;
    if (clearConfirm) clearConfirm.style.left = `${toolbar.offsetLeft + toolbar.offsetWidth + 8}px`;
  };
  const onUp = () => {
    tbDragging = false;
    toolbar.classList.remove('dragging');
    toolbar.removeEventListener('pointermove', onMove);
    toolbar.removeEventListener('pointerup', onUp);
  };
  toolbar.addEventListener('pointermove', onMove);
  toolbar.addEventListener('pointerup', onUp);
  e.preventDefault();
}

