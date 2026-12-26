// --- Open / Close Lifecycle ---

async function _booCanvasOpen() {
  if (isOpen || !hasValidContext()) return;
  isOpen = true;
  if (typeof window.triggerAchievement === 'function') window.triggerAchievement('canvas_open');
  overlay.classList.add('active');
  resizeCanvas();
  toolbar.style.display = '';
  if (zoomIsland) zoomIsland.style.display = '';
  if (pagesBar) pagesBar.style.display = '';
  if (minimapEl) minimapEl.style.display = '';
  if (saveStatus) saveStatus.style.display = '';
  fab.style.display = 'none';
  window.dispatchEvent(new CustomEvent('boo-canvas:statechange', { detail: { open: true, embedded: Boolean(embeddedTarget) } }));
  await loadFromServer();
}

function _booCanvasClose() {
  if (!isOpen) return;
  if (embeddedTarget || document.getElementById('canvas-window')) return;
  if (textEditor) finishTextEntry(true);
  if (dirty) saveToServer();
  isOpen = false;
  overlay.classList.remove('active');
  toolbar.style.display = 'none';
  if (zoomIsland) zoomIsland.style.display = 'none';
  if (pagesBar) pagesBar.style.display = 'none';
  if (minimapEl) minimapEl.style.display = 'none';
  if (saveStatus) saveStatus.style.display = 'none';
  toggleShapesMenu(false);
  togglePropPopover(false);
  toggleClearConfirm(false);
  toggleBgSelectorPopover(false);
  toggleEraserMenu(false);
  toggleMoreMenu(false);
  closeCatalogModal();
  closeExportModal();
  closeMathModal();
  fab.style.display = embeddedTarget ? 'none' : '';
  isPointerDown = false;
  if (currentStroke) realtimeSyncAdapter?.onStrokePreviewLocal?.('cancel', currentStroke);
  currentStroke = null;
  currentStrokeInBaseCanvas = false;
  selectedIds.clear();
  updateSelectionBox();
  if (typeof disposeStaticLayer === 'function') disposeStaticLayer();
  syncFabVisibility();
  window.dispatchEvent(new CustomEvent('boo-canvas:statechange', { detail: { open: false, embedded: Boolean(embeddedTarget) } }));
}

function toggle() {
  if (!hasValidContext()) return;
  if (isOpen) _booCanvasClose(); else _booCanvasOpen();
}

function openIn(target) {
  if (!target || typeof target.appendChild !== 'function' || !hasValidContext()) return false;
  init();
  if (embeddedTarget && embeddedTarget !== target) {
    embeddedTarget.classList.remove('boo-canvas-embedded-host');
  }
  embeddedTarget = target;
  embeddedTarget.classList.add('boo-canvas-embedded-host');
  embeddedTarget.appendChild(overlay);
  const topLaserLayer = document.getElementById('lesson-os-top-laser-layer');
  if (topLaserLayer && laserCanvas && laserCanvas.parentElement !== topLaserLayer) {
    topLaserLayer.appendChild(laserCanvas);
    laserCanvas.style.position = 'absolute';
    laserCanvas.style.inset = '0';
    laserCanvas.style.width = '100%';
    laserCanvas.style.height = '100%';
    laserCanvas.style.pointerEvents = 'none';
    laserCanvas.style.zIndex = '999999';
  }
  embeddedTarget.appendChild(toolbar);
  if (zoomIsland) embeddedTarget.appendChild(zoomIsland);
  // Page navigation belongs to the room chrome, above movable lesson windows.
  if (pagesBar) (document.querySelector('.room-lesson-os') || embeddedTarget).appendChild(pagesBar);
  if (minimapEl) embeddedTarget.appendChild(minimapEl);
  if (saveStatus) embeddedTarget.appendChild(saveStatus);

  overlay.classList.add('is-embedded');
  toolbar.classList.add('is-embedded');
  zoomIsland?.classList.add('is-embedded');
  pagesBar?.classList.add('is-embedded');
  minimapEl?.classList.add('is-embedded');
  saveStatus?.classList.add('is-embedded');

  resizeCanvas();
  if (!isOpen) _booCanvasOpen();
  return true;
}

function setContext(tid, ctype, cid) {
  const normalizedTaskId = Number.isFinite(Number(tid)) && Number(tid) > 0 ? Number(tid) : null;
  const normalizedContextId = Number.isFinite(Number(cid)) && Number(cid) > 0 ? Number(cid) : null;
  const changed = normalizedTaskId !== taskId || ctype !== contextType || normalizedContextId !== contextId;
  taskId = normalizedTaskId;
  contextType = ctype || 'submission';
  contextId = normalizedContextId;
  if (saveStatus) saveStatus.style.display = usesRoomPersistence() ? 'none' : '';
  syncFabVisibility();
  if (!hasValidContext() && isOpen) {
    if (!embeddedTarget && !document.getElementById('canvas-window')) {
      _booCanvasClose();
      strokes = [];
      redoStack = [];
      redraw();
      updateSelectionBox();
      updateBadge();
      return;
    }
  }
  const isLessonRoom = (contextType === 'lesson' || contextType === 'lesson_task' || (contextType === 'sandbox_workspace' && Boolean(window.trainerOsConfig?.sandbox_mode))) && !Boolean(window.trainerOsConfig?.homework_mode);
  if (!isLessonRoom) {
    if (changed) loadFromServer();
  }
}

function hasValidContext() {
  if (contextType === 'lesson' || contextType === 'lesson_task' || (contextType === 'sandbox_workspace' && Number(contextId) > 0) || embeddedTarget || document.getElementById('canvas-window')) {
    return Boolean(Number.isFinite(contextId) && contextId > 0) || Boolean(Number.isFinite(taskId) && taskId > 0) || Boolean(embeddedTarget) || Boolean(document.getElementById('canvas-window'));
  }
  return Number.isFinite(taskId) && taskId > 0;
}

function syncFabVisibility() {
  if (!fab) return;
  fab.style.display = hasValidContext() && !embeddedTarget ? '' : 'none';
}

async function checkExistingDrawing() {
  if (!taskId) { updateBadge(); return; }
  await waitPendingSave();
  try {
    const data = await fetchCanvasState(false);
    if (data.success && data.exists) {
      const parsed = typeof data.strokes === 'string' ? JSON.parse(data.strokes) : data.strokes;
      unpackLoadedData(parsed);
    } else {
      const localData = loadLocal();
      if (localData) unpackLoadedData(localData);
    }
    saveLocal();
    updateBadge();
  } catch (_) {}
}

function setPenSize(s) {
  penSize = Math.max(1, Math.min(28, s));
  if (selectedIds.size > 0) {
    commitSelectedMutation((currentSelection) => {
      currentSelection.forEach((stroke) => {
        if (stroke.type === 'text' || stroke.type === 'math') {
          stroke.fontSize = Math.max(12, Math.min(96, s * 4));
        } else {
          stroke.width = s;
        }
      });
      return currentSelection;
    });
  }
  const sizeText = document.getElementById('boo-props-size-text');
  if (sizeText) sizeText.textContent = `${penSize}px`;
  const slider = document.getElementById('boo-props-slider');
  if (slider) slider.value = String(penSize);
  if (propPopover) {
    propPopover.querySelectorAll('.boo-props-size-btn').forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.size) === penSize);
    });
  }
  const badge = toolbar?.querySelector('.tb-props-size-badge');
  if (badge) badge.textContent = String(penSize);
  const brushSizeText = document.getElementById('boo-brush-size-text');
  if (brushSizeText) brushSizeText.textContent = `${penSize}px`;
  const brushSlider = document.getElementById('boo-brush-slider');
  if (brushSlider) brushSlider.value = String(penSize);
  if (brushMenu) {
    brushMenu.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.size) === penSize);
    });
  }
  const shapeSizeText = document.getElementById('boo-shape-size-text');
  if (shapeSizeText) shapeSizeText.textContent = `${penSize}px`;
  if (shapesMenu) {
    shapesMenu.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.size) === penSize);
    });
  }
}

function setPenColor(c) {
  penColor = c;
  highlighterColor = c;
  if (tool === 'laser') laserColor = c;
  if (selectedIds.size > 0) {
    commitSelectedMutation((currentSelection) => {
      currentSelection.forEach((stroke) => {
        if (stroke.type === 'note') stroke.colorTheme = c;
        else stroke.color = c;
      });
      return currentSelection;
    });
  } else {
    if (['eraser_stroke', 'eraser_object', 'pan'].includes(tool)) {
      setTool('pen');
    }
  }
  const swatch = toolbar?.querySelector('.tb-props-swatch');
  if (swatch) swatch.style.backgroundColor = c;
  if (propPopover) {
    propPopover.querySelectorAll('.boo-props-color-swatch').forEach((s) => {
      s.classList.toggle('active', s.dataset.color?.toLowerCase() === c.toLowerCase());
    });
    const nativeInput = propPopover.querySelector('.boo-props-color-native-input');
    if (nativeInput) nativeInput.value = c;
  }
  if (brushMenu) {
    brushMenu.querySelectorAll('.boo-brush-color-swatch').forEach((s) => {
      s.classList.toggle('active', s.dataset.color?.toLowerCase() === c.toLowerCase());
    });
    const brushNativeInput = brushMenu.querySelector('.boo-brush-native-color');
    if (brushNativeInput) brushNativeInput.value = c;
  }
  if (shapesMenu) {
    shapesMenu.querySelectorAll('.boo-brush-color-swatch').forEach((s) => {
      s.classList.toggle('active', s.dataset.color?.toLowerCase() === c.toLowerCase());
    });
    const shapeNativeInput = shapesMenu.querySelector('.boo-brush-native-color');
    if (shapeNativeInput) shapeNativeInput.value = c;
  }
}

function setAirbrushDensity(d) {
  airbrushDensity = Math.max(0.15, Math.min(1.0, d));
  if (selectedIds.size > 0) {
    commitSelectedMutation((currentSelection) => {
      const airbrushes = currentSelection.filter((stroke) => stroke.brush === 'airbrush');
      airbrushes.forEach((stroke) => { stroke.density = airbrushDensity; });
      return airbrushes;
    });
  }
  const txt = document.getElementById('boo-airbrush-density-text');
  if (txt) txt.textContent = `${Math.round(airbrushDensity * 100)}%`;
  const slider = document.getElementById('boo-airbrush-density-slider');
  if (slider) slider.value = String(Math.round(airbrushDensity * 100));
  if (brushMenu) {
    brushMenu.querySelectorAll('[data-density]').forEach((btn) => {
      btn.classList.toggle('active', Math.abs(Number(btn.dataset.density) - airbrushDensity) < 0.05);
    });
  }
}

function setShapeFill(f) {
  shapeFill = f;
  if (selectedIds.size > 0) {
    commitSelectedMutation((currentSelection) => {
      const shapes = currentSelection.filter((stroke) => stroke.type === 'shape');
      shapes.forEach((stroke) => {
        stroke.fill = f;
        stroke.fillColor = stroke.fillColor || penColor;
      });
      return shapes;
    });
  }
  if (shapesMenu) {
    shapesMenu.querySelectorAll('.boo-shapes-fill-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.fill === f);
    });
  }
}

function updateShapeIcon() {
  const shapeBtn = document.getElementById('boo-tb-shape');
  if (!shapeBtn) return;
  const icons = {
    rectangle: 'ph-rectangle',
    square: 'ph-square',
    'rounded-rect': 'ph-square',
    circle: 'ph-circle',
    ellipse: 'ph-circle',
    semicircle: 'ph-circle-half',
    sector: 'ph-chart-pie-slice',
    triangle: 'ph-triangle',
    'right-triangle': 'ph-polygon',
    'equilateral-triangle': 'ph-triangle',
    rhombus: 'ph-diamond',
    parallelogram: 'ph-parallelogram',
    trapezoid: 'ph-trapezoid',
    polygon: 'ph-hexagon',
    star: 'ph-star',
    cloud: 'ph-cloud',
    callout: 'ph-chat-circle-dots',
    brackets: 'ph-brackets-curly',
    cube: 'ph-cube',
    cylinder: 'ph-cylinder',
    cone: 'ph-funnel',
    pyramid: 'ph-triangle',
    line: 'ph-line-segment',
    arrow: 'ph-arrow-up-right',
    'double-arrow': 'ph-arrows-horizontal',
    'curved-arrow': 'ph-arrow-bend-right-up',
    process: 'ph-square',
    decision: 'ph-diamond',
    io: 'ph-parallelogram',
    terminal: 'ph-pill',
  };
  const iconName = icons[currentShape] || 'ph-rectangle';
  shapeBtn.innerHTML = `<i class="ph-bold ${iconName}"></i>`;
}

function updateBrushIcon() {
  const penBtn = document.getElementById('boo-tb-pen');
  if (!penBtn) return;
  const icons = {
    pen: 'ph-pencil-simple-line',
    ballpoint: 'ph-pencil-simple-line',
    fountain_pen: 'ph-pen-nib',
    pencil: 'ph-pencil',
    brush: 'ph-paint-brush',
    felt_tip: 'ph-pen',
    highlighter: 'ph-highlighter',
    neon: 'ph-sparkle',
    airbrush: 'ph-spray-bottle',
    dashed_pen: 'ph-line-dashed',
  };
  const ic = icons[currentBrush] || 'ph-pencil-simple-line';
  penBtn.innerHTML = `<i class="ph-bold ${ic}"></i>`;
}

function positionFlyoutNextTo(flyoutEl, anchorBtn) {
  if (!flyoutEl || !toolbar) return;
  const anchor = anchorBtn || toolbar;
  const rect = anchor.getBoundingClientRect();
  const tbRect = toolbar.getBoundingClientRect();
  flyoutEl.style.position = 'fixed';

  const flyoutW = flyoutEl.offsetWidth || 290;
  let left = Math.round(tbRect.right + 8);
  if (left + flyoutW > window.innerWidth - 8) {
    left = Math.max(8, Math.round(tbRect.left - flyoutW - 8));
  }
  flyoutEl.style.left = `${left}px`;
  flyoutEl.style.display = 'flex';

  const flyoutH = flyoutEl.offsetHeight || 260;
  const screenH = window.innerHeight;
  const isLessonShapeMenu = flyoutEl === shapesMenu && !!document.querySelector('.room-lesson-os');
  const topInset = isLessonShapeMenu ? 64 : 12;
  const bottomInset = isLessonShapeMenu ? 84 : 12;
  let top = rect.top;
  if (top + flyoutH > screenH - bottomInset) {
    top = Math.max(topInset, screenH - flyoutH - bottomInset);
  }
  if (top < topInset) top = topInset;
  flyoutEl.style.top = `${Math.round(top)}px`;
}

function toggleBrushMenu(show) {
  if (!brushMenu || !toolbar) return;
  const isCurrentlyActive = brushMenu.classList.contains('active') && brushMenu.style.display !== 'none';
  const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
  if (isReadOnly && next) return;
  if (next) {
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    const penBtn = document.getElementById('boo-tb-pen');
    brushMenu.querySelectorAll('.tb-brush-opt').forEach((opt) => {
      opt.classList.toggle('active', opt.dataset.brush === (currentBrush || 'pen'));
    });
    brushMenu.querySelectorAll('.boo-brush-color-swatch').forEach((sw) => {
      sw.classList.toggle('active', sw.dataset.color?.toLowerCase() === penColor.toLowerCase());
    });
    const brushNativeInput = brushMenu.querySelector('.boo-brush-native-color');
    if (brushNativeInput) brushNativeInput.value = penColor;
    brushMenu.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.size) === penSize);
    });
    const brushSizeText = document.getElementById('boo-brush-size-text');
    if (brushSizeText) brushSizeText.textContent = `${penSize}px`;
    const brushSlider = document.getElementById('boo-brush-slider');
    if (brushSlider) brushSlider.value = String(penSize);
    const densitySec = document.getElementById('boo-airbrush-density-section');
    if (densitySec) {
      densitySec.style.display = (currentBrush === 'airbrush' || tool === 'airbrush') ? 'flex' : 'none';
    }
    const densityText = document.getElementById('boo-airbrush-density-text');
    if (densityText) densityText.textContent = `${Math.round(airbrushDensity * 100)}%`;
    const densitySlider = document.getElementById('boo-airbrush-density-slider');
    if (densitySlider) densitySlider.value = String(Math.round(airbrushDensity * 100));
    if (brushMenu) {
      brushMenu.querySelectorAll('[data-density]').forEach((btn) => {
        btn.classList.toggle('active', Math.abs(Number(btn.dataset.density) - airbrushDensity) < 0.05);
      });
    }
    brushMenu.style.display = 'flex';
    brushMenu.classList.add('active');
    positionFlyoutNextTo(brushMenu, penBtn);
  } else {
    brushMenu.style.display = 'none';
    brushMenu.classList.remove('active');
  }
}

function toggleShapesMenu(show) {
  if (!shapesMenu || !toolbar) return;
  const isCurrentlyActive = shapesMenu.classList.contains('active') && shapesMenu.style.display !== 'none';
  const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    const shapeBtn = document.getElementById('boo-tb-shape');
    shapesMenu.querySelectorAll('.tb-shape-opt').forEach((opt) => {
      opt.classList.toggle('active', opt.dataset.shape === currentShape);
    });
    shapesMenu.querySelectorAll('.boo-brush-color-swatch').forEach((sw) => {
      sw.classList.toggle('active', sw.dataset.color?.toLowerCase() === penColor.toLowerCase());
    });
    const shapeNativeInput = shapesMenu.querySelector('.boo-brush-native-color');
    if (shapeNativeInput) shapeNativeInput.value = penColor;
    shapesMenu.querySelectorAll('.boo-shapes-fill-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.fill === shapeFill);
    });
    shapesMenu.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.size) === penSize);
    });
    const shapeSizeText = document.getElementById('boo-shape-size-text');
    if (shapeSizeText) shapeSizeText.textContent = `${penSize}px`;
    shapesMenu.style.display = 'flex';
    shapesMenu.classList.add('active');
    positionFlyoutNextTo(shapesMenu, shapeBtn);
  } else {
    shapesMenu.style.display = 'none';
    shapesMenu.classList.remove('active');
  }
}

function toggleLaserMenu(show) {
  if (!laserMenu || !toolbar) return;
  const isCurrentlyActive = laserMenu.classList.contains('active') && laserMenu.style.display !== 'none';
  const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    updateLaserUi();
    const laserBtn = document.getElementById('boo-tb-laser');
    laserMenu.style.display = 'flex';
    laserMenu.classList.add('active');
    positionFlyoutNextTo(laserMenu, laserBtn);
  } else {
    laserMenu.style.display = 'none';
    laserMenu.classList.remove('active');
  }
}

function togglePropPopover(show) {
  if (!propPopover || !toolbar) return;
  const next = typeof show === 'boolean' ? show : (propPopover.style.display === 'none' || !propPopover.classList.contains('active'));
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    toggleClearConfirm(false);
    const propsBtn = document.getElementById('boo-tb-props');
    propPopover.classList.add('active');
    positionFlyoutNextTo(propPopover, propsBtn);
  } else {
    propPopover.style.display = 'none';
    propPopover.classList.remove('active');
  }
}

function toggleClearConfirm(show) {
  if (!clearConfirm || !toolbar) return;
  const next = typeof show === 'boolean' ? show : (clearConfirm.style.display === 'none' || !clearConfirm.classList.contains('active'));
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    const clearBtn = document.getElementById('boo-tb-clear');
    clearConfirm.classList.add('active');
    positionFlyoutNextTo(clearConfirm, clearBtn);
  } else {
    clearConfirm.style.display = 'none';
    clearConfirm.classList.remove('active');
  }
}

function mkBtn(icon, title, handler) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'tb-btn';
  btn.title = title;
  btn.setAttribute('aria-label', title);
  btn.innerHTML = `<i class="ph-bold ${icon}"></i>`;
  btn.addEventListener('pointerdown', (e) => e.stopPropagation());
  btn.addEventListener('mousedown', (e) => e.stopPropagation());
  btn.addEventListener('pointerup', (e) => e.stopPropagation());
  btn.addEventListener('mouseup', (e) => e.stopPropagation());
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    handler();
  });
  return btn;
}

function mkSep() {
  const d = document.createElement('div');
  d.className = 'tb-separator';
  return d;
}

function createSaveStatus() {
  saveStatus = document.createElement('div');
  saveStatus.className = 'boo-canvas-save-status';
  saveStatus.title = 'Нажмите, чтобы сохранить изменения';
  saveStatus.innerHTML = '<span class="status-dot"></span><span class="status-text">Сохранено</span>';
  saveStatus.addEventListener('pointerdown', (e) => e.stopPropagation());
  saveStatus.addEventListener('click', (e) => {
    e.stopPropagation();
    saveToServer();
  });
  document.body.appendChild(saveStatus);
}

function updateSaveStatus(state) {
  if (!saveStatus) return;
  const textEl = saveStatus.querySelector('.status-text');
  if (state === 'saving') {
    saveStatus.className = 'boo-canvas-save-status saving' + (embeddedTarget ? ' is-embedded' : '');
    if (textEl) textEl.textContent = 'Сохранение...';
  } else if (state === 'unsaved') {
    saveStatus.className = 'boo-canvas-save-status unsaved' + (embeddedTarget ? ' is-embedded' : '');
    if (textEl) textEl.textContent = 'Не сохранено';
  } else {
    saveStatus.className = 'boo-canvas-save-status' + (embeddedTarget ? ' is-embedded' : '');
    if (textEl) textEl.textContent = 'Сохранено';
  }
}

function createClearConfirm() {
  clearConfirm = document.createElement('div');
  clearConfirm.className = 'boo-canvas-clear-confirm';
  clearConfirm.innerHTML = `
    <p>Очистить страницу?</p>
    <div class="boo-confirm-actions">
      <button type="button" class="boo-confirm-btn boo-confirm-danger">Очистить</button>
      <button type="button" class="boo-confirm-btn boo-confirm-cancel">Отмена</button>
    </div>
  `;
  clearConfirm.querySelector('.boo-confirm-danger').addEventListener('click', (e) => {
    e.stopPropagation();
    toggleClearConfirm(false);
    executeClearAll();
  });
  clearConfirm.querySelector('.boo-confirm-cancel').addEventListener('click', (e) => {
    e.stopPropagation();
    toggleClearConfirm(false);
  });
  document.body.appendChild(clearConfirm);
}

// Auto-init
function autoDetectContext() {
  const body = document.body;
  const tid = body.dataset.canvasTaskId;
  const ctype = body.dataset.canvasContextType;
  const cid = body.dataset.canvasContextId;
  if (tid) {
    setContext(Number(tid), ctype || 'submission', cid ? Number(cid) : null);
  }
}

window.initCanvasOverlay = function () {
  init();
  autoDetectContext();
};

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => { window.initCanvasOverlay(); });
} else {
  window.initCanvasOverlay();
}

function applyRemoteStrokeLive(payload, options = {}) {
  if (!payload) return;
  // Drop echoes of our own live stroke packets
  const localUid = Number(window.trainerOsConfig?.user_id || 0);
  if (localUid > 0 && Number(payload.user_id || payload.sender_id || 0) === localUid) {
    if (options.localClientId && payload.client_id && payload.client_id === options.localClientId) return;
    if (!options.localClientId) return;
  }
  if ((payload.stroke?.layer === 'teacher' || payload.layer === 'teacher') && !showTeacherLayer) return;
  const strokeId = payload.stroke_id || payload.stroke?.id;
  if (!strokeId) return;
  if (locallyDeletedStrokeIds.has(String(strokeId))) {
    remoteLiveStrokes.delete(strokeId);
    return;
  }
  const pageId = payload.page_id || payload.stroke?.page_id || currentPageId;

  // If stroke is already committed locally on this page, do not resurrect as live stroke
  let targetPage = pages.find((p) => p.id === pageId);
  if (targetPage && targetPage.strokes.some((s) => s.id === strokeId)) {
    remoteLiveStrokes.delete(strokeId);
    return;
  }

  if (payload.phase === 'cancel') {
    remoteLiveStrokes.delete(strokeId);
  } else if (payload.phase === 'end') {
    if (payload.stroke) {
      payload.stroke.page_id = pageId;
      remoteLiveStrokes.set(strokeId, payload.stroke);
    }
    // Fail-safe auto-commit: if board_stroke was delayed or dropped over network,
    // never let the drawn stroke vanish from the screen!
    setTimeout(() => {
      if (remoteLiveStrokes.has(strokeId)) {
        const fallbackStroke = remoteLiveStrokes.get(strokeId);
        remoteLiveStrokes.delete(strokeId);
        let curPg = pages.find((p) => p.id === pageId);
        if (fallbackStroke && curPg && !curPg.strokes.some((s) => s.id === strokeId)) {
          curPg.strokes.push(fallbackStroke);
          if (currentPageId === pageId) strokes = curPg.strokes;
        }
        redraw();
      }
    }, 4000);
  } else if (payload.stroke && Array.isArray(payload.stroke.points) && payload.stroke.points.length > 0) {
    payload.stroke.page_id = pageId;
    remoteLiveStrokes.set(strokeId, payload.stroke);
  } else {
    let existing = remoteLiveStrokes.get(strokeId);
    const isEraser = Boolean(payload.style?.eraser || payload.stroke?.eraser
      || payload.stroke?.tool === 'eraser' || payload.stroke?.tool === 'eraser_stroke');
    const liveType = ['shape', 'connector'].includes(String(payload.style?.type || ''))
      ? String(payload.style.type)
      : 'stroke';
    if (!existing) {
      existing = {
        id: strokeId,
        page_id: pageId,
        type: liveType,
        shape: String(payload.style?.shape || ''),
        tool: isEraser ? 'eraser_stroke' : 'pen',
        eraser: isEraser,
        points: [],
        color: payload.style?.color || '#4f46e5',
        size: Number(payload.style?.size) || 4,
        width: Number(payload.style?.size) || 4,
        opacity: Number(payload.style?.opacity ?? 1),
      };
      remoteLiveStrokes.set(strokeId, existing);
    }
    if (isEraser) {
      existing.eraser = true;
      existing.tool = 'eraser_stroke';
    }
    if (Array.isArray(payload.points) && payload.points.length > 0) {
      if (['shape', 'connector'].includes(String(existing.type || ''))) {
        const incoming = payload.points.filter((point) => Number.isFinite(Number(point?.x)) && Number.isFinite(Number(point?.y)));
        if (incoming.length) {
          const start = existing.points?.[0] || incoming[0];
          const end = incoming[incoming.length - 1];
          existing.points = Math.abs(Number(start.x) - Number(end.x)) < 0.001
            && Math.abs(Number(start.y) - Number(end.y)) < 0.001
            ? [start]
            : [start, end];
        }
      } else {
        // Order-safe point assembly via start_index to prevent out-of-order branches/spikes
        // on slow networks, plus micro-jitter filtering (< 0.75px in world space).
        const hasStartIdx = Number.isFinite(Number(payload.start_index)) && Number(payload.start_index) >= 0;
        if (hasStartIdx) {
          const baseIdx = Math.floor(Number(payload.start_index));
          if (!existing._indexedPts) {
            existing._indexedPts = new Map();
            (existing.points || []).forEach((ep, idx) => {
              if (Number.isFinite(Number(ep?.x)) && Number.isFinite(Number(ep?.y))) {
                existing._indexedPts.set(idx, { x: Number(ep.x), y: Number(ep.y), p: ep.p });
              }
            });
          }
          payload.points.forEach((pt, i) => {
            if (!Number.isFinite(Number(pt?.x)) || !Number.isFinite(Number(pt?.y))) return;
            const k = baseIdx + i;
            if (!existing._indexedPts.has(k)) {
              existing._indexedPts.set(k, { x: Number(pt.x), y: Number(pt.y), p: pt.p });
            }
          });
          const keys = Array.from(existing._indexedPts.keys()).sort((a, b) => a - b);
          const rebuilt = [];
          for (const k of keys) {
            const pt = existing._indexedPts.get(k);
            const prev = rebuilt[rebuilt.length - 1];
            if (!prev || Math.hypot(pt.x - prev.x, pt.y - prev.y) >= 0.75) {
              rebuilt.push(pt);
            }
          }
          existing.points = rebuilt;
        } else {
          payload.points.forEach((pt) => {
            if (!Number.isFinite(Number(pt?.x)) || !Number.isFinite(Number(pt?.y))) return;
            const lastPt = existing.points[existing.points.length - 1];
            if (!lastPt || Math.hypot(Number(pt.x) - lastPt.x, Number(pt.y) - lastPt.y) >= 0.75) {
              existing.points.push({ x: Number(pt.x), y: Number(pt.y), p: pt.p });
            }
          });
        }
      }
    }
    if (Array.isArray(payload.tail_points) && payload.tail_points.length > 0) {
      payload.tail_points.forEach((pt) => {
        const lastPt = existing.points[existing.points.length - 1];
        if (!lastPt || Math.abs(lastPt.x - pt.x) > 0.001 || Math.abs(lastPt.y - pt.y) > 0.001) {
          existing.points.push(pt);
        }
      });
    }
  }
  const trackedPreview = remoteLiveStrokes.get(strokeId);
  if (trackedPreview && options.skipRedraw) remoteLiveStrokeDedicatedPreview.add(trackedPreview);
  else if (trackedPreview) remoteLiveStrokeDedicatedPreview.delete(trackedPreview);
  if (!options.skipRedraw) scheduleRedraw();
}

function scheduleRemoteLiveStrokeDrain() {
  if (remoteLiveStrokeDrainRaf) return;
  remoteLiveStrokeDrainLastAt = performance.now();
  const step = (now) => {
    const dt = Math.min(0.05, Math.max(0.001, (now - remoteLiveStrokeDrainLastAt) / 1000));
    remoteLiveStrokeDrainLastAt = now;
    let active = false;
    let drew = false;
    remoteLiveStrokePendingQueues.forEach((q, sid) => {
      const target = remoteLiveStrokes.get(sid);
      if (!target || !q || !q.points.length) {
        remoteLiveStrokePendingQueues.delete(sid);
        return;
      }
      // Smooth adaptive catch-up: reveal proportionally to backlog & frame dt so high-ping bursts glide smoothly.
      const count = Math.max(1, Math.min(q.points.length, Math.ceil(q.points.length * Math.min(1, dt * 18))));
      const batch = q.points.splice(0, count);
      batch.forEach((pt) => {
        const lastPt = target.points[target.points.length - 1];
        if (!lastPt || Math.abs(lastPt.x - pt.x) > 0.001 || Math.abs(lastPt.y - pt.y) > 0.001) {
          target.points.push(pt);
        }
      });
      if (!remoteLiveStrokeDedicatedPreview.has(target) && (!target.page_id || target.page_id === currentPageId)) {
        drew = true;
      }
      if (q.points.length > 0) active = true;
      else remoteLiveStrokePendingQueues.delete(sid);
    });
    if (drew) redraw();
    if (active) {
      remoteLiveStrokeDrainRaf = requestAnimationFrame(step);
    } else {
      remoteLiveStrokeDrainRaf = null;
    }
  };
  remoteLiveStrokeDrainRaf = requestAnimationFrame(step);
}

function getBoardOrderIndex(stroke) {
  const value = stroke?.board_order_index;
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function sortPageStrokesByBoardOrder(page) {
  if (!page || !Array.isArray(page.strokes)) return;
  page.strokes = page.strokes
    .map((stroke, index) => ({ stroke, index, order: getBoardOrderIndex(stroke) }))
    .sort((left, right) => {
      if (left.order === null && right.order !== null) return 1;
      if (left.order !== null && right.order === null) return -1;
      if (left.order !== null && right.order !== null && left.order !== right.order) {
        return left.order - right.order;
      }
      return left.index - right.index;
    })
    .map(({ stroke }) => stroke);
}

function initializePageBoardOrder(page) {
  if (!page || !Array.isArray(page.strokes)) return;
  const usedIndexes = new Set(
    page.strokes.map(getBoardOrderIndex).filter((index) => index !== null),
  );
  let nextIndex = 0;
  page.strokes.forEach((stroke) => {
    if (getBoardOrderIndex(stroke) !== null) return;
    while (usedIndexes.has(nextIndex)) nextIndex += 1;
    stroke.board_order_index = nextIndex;
    usedIndexes.add(nextIndex);
  });
  sortPageStrokesByBoardOrder(page);
}

function setPageBoardOrderIndexes(page) {
  if (!page || !Array.isArray(page.strokes)) return;
  page.strokes.forEach((stroke, index) => {
    if (stroke && typeof stroke === 'object') stroke.board_order_index = index;
  });
}

function applyRemoteStrokeCommit(remoteStroke) {
  if (!remoteStroke || !remoteStroke.id) return;
  if (locallyDeletedStrokeIds.has(String(remoteStroke.id))) return;
  remoteLiveStrokes.delete(remoteStroke.id);
  const targetPageId = remoteStroke.page_id || currentPageId;
  let targetPage = pages.find((p) => p.id === targetPageId);
  if (!targetPage) {
    targetPage = { id: targetPageId, title: `Страница ${pages.length + 1}`, background: 'dots', strokes: [] };
    pages.push(targetPage);
    renderPageTabs();
  }
  const idx = targetPage.strokes.findIndex((s) => s.id === remoteStroke.id);
  if (idx >= 0) {
    const existing = targetPage.strokes[idx];
    // Keep newer committed properties, preserving existing src if remote is empty
    targetPage.strokes[idx] = {
      ...existing,
      ...remoteStroke,
      userId: remoteStroke.userId || remoteStroke.user_id || existing.userId,
      points: (remoteStroke.points && remoteStroke.points.length > 0) ? remoteStroke.points : existing.points,
      src: remoteStroke.src || existing.src,
    };
  } else {
    remoteStroke.userId = remoteStroke.userId || remoteStroke.user_id;
    targetPage.strokes.push(remoteStroke);
  }
  sortPageStrokesByBoardOrder(targetPage);
  if (currentPageId === targetPageId) {
    strokes = targetPage.strokes;
    if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    scheduleRedraw();
  }
}

function applyCommittedStrokeOrder(strokeId, pageId, orderIndex) {
  const normalizedId = String(strokeId || '');
  const normalizedPageId = String(pageId || '');
  if (!normalizedId || !normalizedPageId || !Number.isSafeInteger(orderIndex) || orderIndex < 0) return;
  const page = pages.find((item) => String(item.id || '') === normalizedPageId);
  const stroke = page?.strokes?.find((item) => String(item.id || '') === normalizedId);
  if (!stroke) return;
  stroke.board_order_index = orderIndex;
  sortPageStrokesByBoardOrder(page);
  if (page.id === currentPageId) {
    strokes = page.strokes;
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    scheduleRedraw();
  }
}

function applyRemoteStrokesUpdate(updatedStrokes, meta = null) {
  if (!Array.isArray(updatedStrokes)) return;
  const preservingActiveSelectionTransform = isPointerDown
    && ['move', 'resize', 'rotate'].includes(interactionMode);
  const incomingVersions = (meta && meta.versions && typeof meta.versions === 'object') ? meta.versions : {};
  let shouldRedraw = false;
  updatedStrokes.forEach((s) => {
    if (!s || !s.id) return;
    const sid = String(s.id);
    if (locallyDeletedStrokeIds.has(sid)) return;
    if (preservingActiveSelectionTransform && selectedIds.has(s.id)) return;
    remoteObjectMotionMap.delete(sid);
    const incomingVer = Number(s.obj_version !== undefined ? s.obj_version : incomingVersions[sid]);
    const localVer = Number(objectVersions.get(sid) || 0);
    if (Number.isFinite(incomingVer) && incomingVer > 0 && localVer > 0 && incomingVer < localVer) {
      return; // Ignore stale out-of-order update older than locally applied version.
    }
    if (Number.isFinite(incomingVer) && incomingVer > 0) {
      objectVersions.set(sid, incomingVer);
    }
    let found = false;
    pages.forEach((pg) => {
      const idx = pg.strokes.findIndex((item) => item.id === s.id);
      if (idx >= 0) {
        found = true;
        const existingSrc = pg.strokes[idx].src;
        const existingPageId = pg.strokes[idx].page_id;
        pg.strokes[idx] = { ...pg.strokes[idx], ...s };
        if (!s.src && existingSrc) pg.strokes[idx].src = existingSrc;
        if (!s.page_id && existingPageId) pg.strokes[idx].page_id = existingPageId;
        sortPageStrokesByBoardOrder(pg);
        if (pg.id === currentPageId) shouldRedraw = true;
      }
    });
    if (!found) {
      // If stroke wasn't found (update arrived before initial commit), store it so it isn't lost
      const targetPid = s.page_id || currentPageId;
      let pg = pages.find((p) => p.id === targetPid);
      if (!pg) {
        pg = { id: targetPid, title: `Страница ${pages.length + 1}`, background: 'dots', strokes: [] };
        pages.push(pg);
      }
      pg.strokes.push(s);
      sortPageStrokesByBoardOrder(pg);
      if (targetPid === currentPageId) shouldRedraw = true;
    }
  });
  if (shouldRedraw) {
    strokes = getActivePage().strokes;
    if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    scheduleRedraw();
    updateSelectionBox();
  }
}

function applyObjectVersionsAck(versions) {
  if (!versions || typeof versions !== 'object') return;
  Object.entries(versions).forEach(([sid, ver]) => {
    const num = Number(ver);
    if (sid && Number.isFinite(num) && num > 0) {
      objectVersions.set(String(sid), Math.max(objectVersions.get(String(sid)) || 0, num));
    }
  });
}

function applyRemoteObjectLock(payload) {
  if (!payload || !Array.isArray(payload.ids)) return;
  const myUid = getCurrentUserId();
  if (myUid !== null && myUid !== undefined && String(payload.user_id) === String(myUid)) return;
  const expiresAt = Number(payload.expires_at) || (Date.now() + 2500);
  const info = {
    userId: payload.user_id,
    name: String(payload.name || 'Участник').slice(0, 60),
    dragId: String(payload.drag_id || ''),
    expiresAt,
  };
  payload.ids.forEach((rawId) => {
    const id = String(rawId || '');
    if (id) remoteObjectLocks.set(id, info);
  });
  redraw();
}

function applyRemoteObjectUnlock(payload) {
  if (!payload || !Array.isArray(payload.ids)) return;
  let changed = false;
  payload.ids.forEach((rawId) => {
    const id = String(rawId || '');
    const cur = remoteObjectLocks.get(id);
    if (!cur) return;
    if (payload.user_id === undefined || String(cur.userId) === String(payload.user_id)) {
      remoteObjectLocks.delete(id);
      changed = true;
    }
  });
  if (changed) redraw();
}

function applyRemoteObjectLockDenied(payload) {
  if (!payload || !Array.isArray(payload.denied) || !payload.denied.length) return;
  const deniedIds = new Set();
  let firstOwnerName = null;
  payload.denied.forEach((item) => {
    const id = String(item?.id || '');
    if (!id) return;
    deniedIds.add(id);
    if (item.user_id !== undefined && item.name) {
      firstOwnerName = firstOwnerName || String(item.name);
      remoteObjectLocks.set(id, {
        userId: item.user_id,
        name: String(item.name).slice(0, 60),
        dragId: '',
        expiresAt: Number(item.expires_at) || (Date.now() + 2500),
      });
    }
  });
  // Abort local drag on denied objects and restore their pre-drag snapshot.
  const draggingDenied = activeDragId && (!payload.drag_id || payload.drag_id === activeDragId)
    && Array.from(deniedIds).some((id) => selectedIds.has(id));
  if (draggingDenied) {
    deniedIds.forEach((id) => {
      const s = strokes.find((item) => String(item.id) === id);
      if (!s) return;
      if (moveSnapshot?.has(id)) {
        s.points = JSON.parse(JSON.stringify(moveSnapshot.get(id)));
      } else if (resizeSnapshot?.has(id)) {
        const snap = resizeSnapshot.get(id);
        s.points = JSON.parse(JSON.stringify(snap.points));
        if (s.type === 'note') { s.width = snap.width; s.height = snap.height; }
        if (s.type === 'text') s.fontSize = snap.fontSize;
        if (s.type === 'stamp') s.stampScale = snap.stampScale;
      } else if (rotateSnapshot?.has(id)) {
        const snap = rotateSnapshot.get(id);
        s.points = JSON.parse(JSON.stringify(snap.points));
        s.rotation = snap.rotation;
      }
      selectedIds.delete(id);
    });
    if (selectedIds.size === 0) {
      if (transformEmitTimer !== null) { clearTimeout(transformEmitTimer); transformEmitTimer = null; }
      if (transformEmitRaf !== null) { cancelAnimationFrame(transformEmitRaf); transformEmitRaf = null; }
      pendingTransformEmit = false;
      interactionMode = null;
      moveSnapshot = null;
      resizeSnapshot = null;
      rotateSnapshot = null;
      resizeHandle = null;
      activeTransformOrigin.clear();
      activeDragId = null;
      activeDragSeq = 0;
    }
    updateSelectionBox();
  }
  if (firstOwnerName) {
    window.boostudyLessonControl?.showReaction?.(`Объект сейчас двигает ${firstOwnerName}`);
  }
  redraw();
}

function _applyStrokeBoxGeometry(stroke, nextX, nextY, nextW, nextH, nextRot) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  stroke.points.forEach((p) => {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  });
  const curW = Math.max(1, maxX - minX);
  const curH = Math.max(1, maxY - minY);
  const scaleX = (stroke.type === 'note' || stroke.type === 'stamp' || stroke.points.length < 2) ? 1 : (nextW / curW);
  const scaleY = (stroke.type === 'note' || stroke.type === 'stamp' || stroke.points.length < 2) ? 1 : (nextH / curH);
  stroke.points = stroke.points.map((p) => {
    const nx = nextX + (p.x - minX) * scaleX;
    const ny = nextY + (p.y - minY) * scaleY;
    const np = { ...p, x: nx, y: ny };
    if (stroke.space) {
      np.rx = (nx - stroke.space.left) / Math.max(stroke.space.width, 1);
      np.ry = (ny - stroke.space.top) / Math.max(stroke.space.height, 1);
    }
    return np;
  });
  if (stroke.type === 'note' && Number.isFinite(nextW) && Number.isFinite(nextH)) {
    stroke.width = Math.max(60, nextW * Math.max(viewScale, 0.1));
    stroke.height = Math.max(40, nextH * Math.max(viewScale, 0.1));
  }
  if (Number.isFinite(nextRot)) {
    stroke.rotation = nextRot;
  }
}

function scheduleRemoteObjectMotionStep() {
  if (remoteObjectMotionRaf) return;
  remoteObjectMotionLastAt = performance.now();
  const step = (now) => {
    const dt = Math.min(0.05, Math.max(0.001, (now - remoteObjectMotionLastAt) / 1000));
    remoteObjectMotionLastAt = now;
    const alpha = 1 - Math.exp(-22 * dt);
    let anyActive = false;
    let shouldRedraw = false;
    const preservingActive = isPointerDown && ['move', 'resize', 'rotate'].includes(interactionMode);
    remoteObjectMotionMap.forEach((target, id) => {
      if (preservingActive && selectedIds.has(id)) {
        remoteObjectMotionMap.delete(id);
        return;
      }
      const pg = pages.find((p) => p.id === target.pageId) || getActivePage();
      const stroke = pg?.strokes?.find((s) => String(s.id) === id);
      if (!stroke || !Array.isArray(stroke.points) || !stroke.points.length) {
        remoteObjectMotionMap.delete(id);
        return;
      }
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      stroke.points.forEach((p) => {
        if (p.x < minX) minX = p.x;
        if (p.y < minY) minY = p.y;
        if (p.x > maxX) maxX = p.x;
        if (p.y > maxY) maxY = p.y;
      });
      const curW = Math.max(1, maxX - minX);
      const curH = Math.max(1, maxY - minY);
      const curRot = Number(stroke.rotation || 0);
      const dx = target.targetX - minX;
      const dy = target.targetY - minY;
      const dw = target.hasSize ? (target.targetW - curW) : 0;
      const dh = target.hasSize ? (target.targetH - curH) : 0;
      const drot = Number.isFinite(target.targetRot) ? (target.targetRot - curRot) : 0;
      const done = Math.abs(dx) < 0.35 && Math.abs(dy) < 0.35 && Math.abs(dw) < 0.35 && Math.abs(dh) < 0.35 && Math.abs(drot) < 0.2;
      if (done) {
        _applyStrokeBoxGeometry(stroke, target.targetX, target.targetY, target.hasSize ? target.targetW : curW, target.hasSize ? target.targetH : curH, target.targetRot);
        remoteObjectMotionMap.delete(id);
        if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(stroke);
        if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
      } else {
        _applyStrokeBoxGeometry(
          stroke,
          minX + dx * alpha,
          minY + dy * alpha,
          curW + dw * alpha,
          curH + dh * alpha,
          Number.isFinite(target.targetRot) ? (curRot + drot * alpha) : curRot,
        );
        if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(stroke);
        anyActive = true;
      }
      if (pg.id === currentPageId) shouldRedraw = true;
    });
    if (shouldRedraw) {
      strokes = getActivePage().strokes;
      scheduleRedraw();
      syncDomWidgets();
      updateSelectionBox();
    }
    if (anyActive) {
      remoteObjectMotionRaf = requestAnimationFrame(step);
    } else {
      remoteObjectMotionRaf = null;
    }
  };
  remoteObjectMotionRaf = requestAnimationFrame(step);
}

function applyRemoteObjectTransform(payload) {
  if (!payload || !Array.isArray(payload.items)) return;
  const myUid = getCurrentUserId();
  if (myUid !== null && myUid !== undefined && String(payload.user_id) === String(myUid)) return;
  const targetPageId = payload.page_id || currentPageId;
  const pg = pages.find((p) => p.id === targetPageId) || getActivePage();
  if (!pg || !Array.isArray(pg.strokes)) return;
  const preservingActive = isPointerDown && ['move', 'resize', 'rotate'].includes(interactionMode);
  const expiresAt = Date.now() + 2500;
  let queued = false;
  payload.items.forEach((item) => {
    if (!item || !item.id) return;
    const id = String(item.id);
    if (locallyDeletedStrokeIds.has(id)) return;
    if (preservingActive && selectedIds.has(id)) return;
    const stroke = pg.strokes.find((s) => String(s.id) === id);
    if (!stroke || !Array.isArray(stroke.points) || !stroke.points.length) return;
    const existingLock = remoteObjectLocks.get(id);
    if (existingLock && String(existingLock.userId) === String(payload.user_id)) {
      existingLock.expiresAt = expiresAt;
    }
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    stroke.points.forEach((p) => {
      if (p.x < minX) minX = p.x;
      if (p.y < minY) minY = p.y;
      if (p.x > maxX) maxX = p.x;
      if (p.y > maxY) maxY = p.y;
    });
    const nextX = Number.isFinite(Number(item.x)) ? Number(item.x) : minX;
    const nextY = Number.isFinite(Number(item.y)) ? Number(item.y) : minY;
    const hasSize = Number.isFinite(Number(item.w)) && Number(item.w) > 0 && Number.isFinite(Number(item.h)) && Number(item.h) > 0;
    remoteObjectMotionMap.set(id, {
      pageId: pg.id,
      targetX: nextX,
      targetY: nextY,
      targetW: hasSize ? Number(item.w) : Math.max(1, maxX - minX),
      targetH: hasSize ? Number(item.h) : Math.max(1, maxY - minY),
      hasSize,
      targetRot: Number.isFinite(Number(item.rot)) ? Number(item.rot) : Number(stroke.rotation || 0),
    });
    queued = true;
  });
  if (queued) scheduleRemoteObjectMotionStep();
}

function setPendingCommitsProvider(fn) {
  pendingCommitsProvider = typeof fn === 'function' ? fn : null;
}

function applyBoardDeltaSync(payload) {
  if (!payload || !Array.isArray(payload.ops)) return;
  payload.ops.forEach((entry) => {
    if (!entry || !entry.op) return;
    const data = entry.data || {};
    if (entry.op === 'add' && data.stroke) {
      applyRemoteStrokeCommit(data.stroke);
    } else if (entry.op === 'update' && Array.isArray(data.strokes)) {
      applyRemoteStrokesUpdate(data.strokes);
    } else if (entry.op === 'delete' && Array.isArray(data.stroke_ids)) {
      applyRemoteStrokesDelete(data.stroke_ids);
    } else if (entry.op === 'clear') {
      applyRemoteBoardClear();
    } else if (entry.op === 'reorder' && data.page_id && Array.isArray(data.stroke_ids)) {
      applyRemoteStrokesOrder(data.page_id, data.stroke_ids);
    } else if (entry.op === 'page_create' && data.page) {
      remoteAddPage(data.page);
    } else if (entry.op === 'page_delete' && data.page_id) {
      remoteDeletePage(data.page_id);
    } else if (entry.op === 'page_bg' && data.page_id) {
      remoteSetPageBackground(data.page_id, data.background);
    } else if (entry.op === 'page_rename' && data.page_id) {
      remoteRenamePage(data.page_id, data.title);
    } else if (entry.op === 'page_switch' && data.page_id) {
      remoteSwitchPage(data.page_id);
    }
  });
}

function applyRemoteStrokesOrder(pageId, orderedStrokeIds) {
  if (!Array.isArray(orderedStrokeIds)) return;
  const targetPageId = String(pageId || currentPageId);
  const targetPage = pages.find((page) => String(page.id || '') === targetPageId);
  if (!targetPage || !Array.isArray(targetPage.strokes)) return;
  const strokesById = new Map(targetPage.strokes.map((stroke) => [String(stroke.id || ''), stroke]));
  const orderedIds = [...new Set(orderedStrokeIds.map((id) => String(id || '')).filter((id) => strokesById.has(id)))];
  const orderedIdSet = new Set(orderedIds);
  const nextStrokes = [
    ...orderedIds.map((id) => strokesById.get(id)),
    ...targetPage.strokes.filter((stroke) => !orderedIdSet.has(String(stroke.id || ''))),
  ];
  nextStrokes.forEach((stroke, index) => {
    if (stroke && typeof stroke === 'object') stroke.board_order_index = index;
  });
  if (nextStrokes.every((stroke, index) => stroke === targetPage.strokes[index])) return;
  targetPage.strokes = nextStrokes;
  if (targetPage.id === currentPageId) {
    strokes = targetPage.strokes;
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    scheduleRedraw();
    updateSelectionBox();
  }
}

function pruneDeletedSelectionIds() {
  const availableIds = new Set(pages.flatMap((page) => page.strokes || [])
    .map((stroke) => stroke?.id)
    .filter(Boolean));
  let changed = false;
  selectedIds.forEach((id) => {
    if (!availableIds.has(id)) {
      selectedIds.delete(id);
      changed = true;
    }
  });
  if (changed) updateSelectionBox();
}

function applyRemoteStrokesDelete(strokeIds) {
  const ids = (Array.isArray(strokeIds) ? strokeIds : [strokeIds]).map((id) => String(id || '')).filter(Boolean);
  rememberDeletedStrokeIds(ids);
  const idSet = new Set(ids);
  let shouldRedraw = false;
  pages.forEach((pg) => {
    const prevLen = pg.strokes.length;
    pg.strokes = pg.strokes.filter((s) => !idSet.has(String(s.id || '')));
    if (pg.id === currentPageId && pg.strokes.length !== prevLen) {
      shouldRedraw = true;
    }
  });
  pruneDeletedSelectionIds();
  if (shouldRedraw) {
    strokes = getActivePage().strokes;
    if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    scheduleRedraw();
    updateSelectionBox();
  }
}

function applyRemoteBoardClear(targetPageId) {
  const pId = targetPageId || currentPageId;
  const pg = pages.find((p) => p.id === pId);
  if (pg) {
    rememberDeletedStrokeIds((pg.strokes || []).map((stroke) => stroke.id));
    pg.strokes = [];
  }
  pruneDeletedSelectionIds();
  if (currentPageId === pId) {
    strokes = [];
    remoteLiveStrokes.clear();
    if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    redraw();
    syncDomWidgets();
  }
}

function applyRemoteLaser(worldPoint, visible = true, options = {}) {
  const opts = (typeof visible === 'object' && visible !== null) ? visible : (options || {});
  const isVisible = (typeof visible === 'boolean') ? visible : (opts.visible !== false);
  if (!isVisible || !worldPoint) {
    return;
  }
  if (opts.color) remoteLaserColor = opts.color;
  if (opts.width || opts.size) remoteLaserWidth = Number(opts.width || opts.size);
  const screenPt = pointToScreen ? pointToScreen(worldPoint) : {
    x: Number(worldPoint.x) * viewScale + viewOffsetX,
    y: Number(worldPoint.y) * viewScale + viewOffsetY,
  };
  const screenX = screenPt.x;
  const screenY = screenPt.y;
  const wx = Number(worldPoint.x);
  const wy = Number(worldPoint.y);
  const now = Date.now();

  if (opts.isStart || laserTrail.length === 0) {
    laserTrail.push({
      x: screenX,
      y: screenY,
      wx,
      wy,
      t: now,
      isStart: true,
    });
  } else {
    const lastPt = laserTrail[laserTrail.length - 1];
    const dx = screenX - lastPt.x;
    const dy = screenY - lastPt.y;
    const dwx = wx - (lastPt.wx !== undefined ? lastPt.wx : wx);
    const dwy = wy - (lastPt.wy !== undefined ? lastPt.wy : wy);
    const dist = Math.sqrt(dx * dx + dy * dy);
    // Sub-point interpolation: fills network gaps with silky smooth trajectory
    if (dist > 6) {
      const steps = Math.min(6, Math.max(1, Math.floor(dist / 6)));
      for (let s = 1; s <= steps; s++) {
        const ratio = s / steps;
        laserTrail.push({
          x: lastPt.x + dx * ratio,
          y: lastPt.y + dy * ratio,
          wx: (lastPt.wx !== undefined ? lastPt.wx : wx) + dwx * ratio,
          wy: (lastPt.wy !== undefined ? lastPt.wy : wy) + dwy * ratio,
          t: lastPt.t + (now - lastPt.t) * ratio,
          isStart: false,
        });
      }
    } else {
      laserTrail.push({
        x: screenX,
        y: screenY,
        wx,
        wy,
        t: now,
        isStart: false,
      });
    }
  }
  startLaserLoop();
}

function setAllStrokes(strokesList, pagesList, activePageId) {
  remoteLiveStrokes.clear();
  if (Array.isArray(pagesList) && pagesList.length > 0) {
    pagesList.forEach((remotePg) => {
      if (!remotePg || !remotePg.id) return;
      let localPg = pages.find((p) => p.id === remotePg.id);
      if (!localPg) {
        localPg = {
          id: remotePg.id,
          title: remotePg.title || `Страница ${pages.length + 1}`,
          background: remotePg.background || 'dots',
          strokes: []
        };
        pages.push(localPg);
      } else {
        if (remotePg.title) localPg.title = remotePg.title;
        if (remotePg.background) localPg.background = remotePg.background;
      }
    });
  }

  const list = Array.isArray(strokesList) ? strokesList : [];
  const pageMap = new Map();
  list.forEach((s) => {
    if (!s) return;
    const pid = s.page_id || 'page_1';
    s.page_id = pid;
    if (!pageMap.has(pid)) pageMap.set(pid, []);
    pageMap.get(pid).push(s);
  });

  // Authoritative snapshot synchronization: all pages receive exact server strokes,
  // preserving local cached heavy data like base64 image src, active local stroke,
  // AND any unacknowledged strokes waiting in pendingBoardStrokeCommits (zero data loss on reconnect).
  let pendingList = [];
  try {
    if (pendingCommitsProvider) {
      pendingList = pendingCommitsProvider() || [];
    } else if (typeof window !== 'undefined' && window.whiteboardState?.pendingBoardStrokeCommits instanceof Map) {
      window.whiteboardState.pendingBoardStrokeCommits.forEach((item) => {
        if (item && item.stroke && item.stroke.id) pendingList.push(item.stroke);
      });
    }
  } catch (_) {}
  const pendingByPage = new Map();
  pendingList.forEach((ps) => {
    if (!ps || !ps.id) return;
    if (locallyDeletedStrokeIds.has(String(ps.id))) return;
    const pid = ps.page_id || currentPageId || 'page_1';
    if (!pendingByPage.has(pid)) pendingByPage.set(pid, []);
    pendingByPage.get(pid).push(ps);
  });

  pages.forEach((page) => {
    const pStrokes = [...(pageMap.get(page.id) || [])];
    const pendingForPage = pendingByPage.get(page.id) || [];
    if (pendingForPage.length > 0) {
      const serverIds = new Set(pStrokes.map((stroke) => String(stroke?.id || '')));
      pendingForPage.forEach((pendingStroke) => {
        const pid = String(pendingStroke.id || '');
        if (pid && !serverIds.has(pid)) {
          pStrokes.push(pendingStroke);
          serverIds.add(pid);
        }
      });
    }
    const activeLocalStroke = currentStrokeInBaseCanvas
      && currentStroke
      && (currentStroke.page_id || currentPageId) === page.id
      ? currentStroke
      : null;
    if (activeLocalStroke) {
      // A reconnect snapshot replaces committed strokes, but the local pointer still owns
      // this uncommitted base-canvas stroke until pointerup or pointercancel.
      const activeIndex = pStrokes.findIndex((stroke) => stroke?.id === activeLocalStroke.id);
      if (activeIndex >= 0) pStrokes[activeIndex] = activeLocalStroke;
      else pStrokes.push(activeLocalStroke);
    }
    const localStrokesMap = new Map();
    (page.strokes || []).forEach((item) => {
      if (item && item.id) localStrokesMap.set(item.id, item);
    });
    page.strokes = pStrokes.map((s) => {
      if (!s || !s.id) return s;
      const ver = Number(s.obj_version || 0);
      if (ver > 0) objectVersions.set(String(s.id), Math.max(objectVersions.get(String(s.id)) || 0, ver));
      const local = localStrokesMap.get(s.id);
      if (local && local.src && !s.src) {
        return { ...s, src: local.src };
      }
      return s;
    });
    initializePageBoardOrder(page);
  });
  pruneDeletedSelectionIds();

  const previousPageId = currentPageId;
  if (typeof loadPersistedCameraState === 'function') {
    loadPersistedCameraState(!hasRestoredInitialCameraFromStorage);
  }
  const isTeacherOrSandbox = Boolean(
    typeof window !== 'undefined' && (
      window.trainerOsConfig?.sandbox_mode
      || window.trainerOsConfig?.is_studio_teacher
      || window.trainerOsConfig?.room_role === 'teacher'
      || window.isTeacher
    )
  );
  let targetActivePageId = activePageId;
  if (
    !hasRestoredInitialCameraFromStorage
    && isTeacherOrSandbox
    && persistedActivePageId
    && pages.some((p) => p.id === persistedActivePageId)
  ) {
    targetActivePageId = persistedActivePageId;
  }
  if (
    !hasRestoredInitialCameraFromStorage
    && targetActivePageId
    && targetActivePageId !== currentPageId
    && pages.some((p) => p.id === targetActivePageId)
  ) {
    currentPageId = targetActivePageId;
  }

  applyCanvasBackground(getActivePage()?.background || 'dots', true);
  syncPageStrokes();

  // Never overwrite active page or camera after initial restore on delayed/repeated snapshots.
  const shouldApplyStoredCamera = !hasRestoredInitialCameraFromStorage;
  hasRestoredInitialCameraFromStorage = true;
  if (shouldApplyStoredCamera && typeof restorePageCamera === 'function') {
    restorePageCamera(currentPageId);
  }

  // First-time blank-viewport safety net: if no saved camera exists for this page and strokes exist
  // completely outside the default (0, 0, 100%) viewport, gently frame the latest cluster at >= 0.75 zoom.
  const hasSavedCam = (typeof hasPersistedCameraForPage === 'function') && hasPersistedCameraForPage(currentPageId);
  if (!hasSavedCam && !hasUserCameraState && Array.isArray(strokes) && strokes.length > 0 && typeof getPageContentWorldBounds === 'function' && typeof fitContentToScreen === 'function') {
    const content = getPageContentWorldBounds(strokes);
    const vp = (typeof getViewportWorldBounds === 'function') ? getViewportWorldBounds() : null;
    if (content && vp) {
      const visible = !(content.maxX < vp.worldX || content.minX > vp.worldX + vp.worldW || content.maxY < vp.worldY || content.minY > vp.worldY + vp.worldH);
      if (!visible) {
        fitContentToScreen({ comfortable: true, minZoom: 0.75, maxZoom: 1.0, persist: false, broadcast: false });
      }
    }
  }

  if (typeof updateZoomBadge === 'function') updateZoomBadge();
  realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale, false);

  renderPageTabs();
  if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  if (previousPageId && previousPageId !== currentPageId) {
    window.dispatchEvent(new CustomEvent('boostudy:page-changed', { detail: { prevPageId: previousPageId, pageId: currentPageId } }));
  }
}

function remoteAddPage(pageData) {
  if (!pageData || !pageData.id) return;
  const existing = pages.find((p) => p.id === pageData.id);
  if (!existing) {
    pages.push({
      id: pageData.id,
      title: pageData.title || `Страница ${pages.length + 1}`,
      background: pageData.background || 'dots',
      strokes: []
    });
    renderPageTabs();
  }
}

function remoteDeletePage(pageId) {
  if (!pageId || pages.length <= 1) return;
  const idx = pages.findIndex((p) => p.id === pageId);
  if (idx >= 0) {
    rememberDeletedStrokeIds((pages[idx].strokes || []).map((stroke) => stroke.id));
    pages.splice(idx, 1);
    pageCameraById.delete(pageId);
    if (currentPageId === pageId) {
      switchPage(pages[0].id, true);
    } else {
      renderPageTabs();
    }
  }
}

function remoteSwitchPage(pageId) {
  if (pageId) {
    switchPage(pageId, true);
  }
}

function remoteSetPageBackground(pageId, bgType) {
  const p = pages.find((x) => x.id === pageId);
  if (p) {
    p.background = bgType || 'dots';
    if (currentPageId === pageId) {
      applyCanvasBackground(p.background, true);
    }
  }
}

function remoteRenamePage(pageId, title) {
  const p = pages.find((x) => x.id === pageId);
  if (p && title) {
    p.title = title;
    renderPageTabs();
  }
}

function setReadOnly(ro) {
  isReadOnly = Boolean(ro);
  renderPageTabs();
  if (overlay) overlay.classList.toggle('is-read-only', isReadOnly);
  if (toolbar) toolbar.classList.toggle('is-read-only', isReadOnly);
  document.body.classList.toggle('canvas-read-only', isReadOnly);
  if (isReadOnly) {
    if (tool !== 'select' && tool !== 'pan') setTool('select');
    closeMathModal();
    closeCatalogModal();
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    selectedIds.clear();
    updateSelectionBox();
  }
  syncDomWidgets();
}

function toggleTeacherLayer(force) {
  if (typeof force === 'boolean') showTeacherLayer = force;
  else showTeacherLayer = !showTeacherLayer;
  const btn = document.getElementById('boo-tb-review-layer');
  if (btn) {
    btn.classList.toggle('is-off', !showTeacherLayer);
    btn.innerHTML = showTeacherLayer ? '<i class="ph-bold ph-eye"></i>' : '<i class="ph-bold ph-eye-slash"></i>';
    btn.title = showTeacherLayer ? 'Скрыть пометки проверки' : 'Показать пометки проверки';
  }
  document.querySelectorAll('.boo-review-layer-toggle').forEach((el) => {
    el.classList.toggle('is-layer-hidden', !showTeacherLayer);
    const icon = el.querySelector('i');
    if (icon) icon.className = showTeacherLayer ? 'ph-bold ph-eye text-amber-600' : 'ph-bold ph-eye-slash text-slate-400';
    const label = el.querySelector('span');
    if (label) label.textContent = showTeacherLayer ? 'Пометки учителя' : 'Пометки скрыты';
  });
  redraw();
  return showTeacherLayer;
}

function setReviewMode(rm) {
  isReviewMode = Boolean(rm);
  if (isReviewMode) {
    setReadOnly(false);
    strokes.forEach((s) => {
      if (!s.layer) s.layer = 'student';
    });
    if (!penColor || penColor === '#1e293b' || penColor === '#000000') {
      setPenColor('#ef4444');
    }
  }
  updateReviewLayerUI();
}

function hasTeacherLayer() {
  return strokes.some((s) => s.layer === 'teacher');
}

function updateReviewLayerUI() {
  const show = isReviewMode || hasTeacherLayer();
  document.querySelectorAll('.boo-review-layer-toggle').forEach((el) => {
    el.style.display = show ? '' : 'none';
  });
  const tbBtn = document.getElementById('boo-tb-review-layer');
  if (tbBtn) tbBtn.style.display = show ? '' : 'none';
}

function toggleTeacherDraftMode(force) {
  if (typeof force === 'boolean') isTeacherDraftMode = force;
  else isTeacherDraftMode = !isTeacherDraftMode;

  let banner = document.getElementById('boo-teacher-draft-banner');
  if (isTeacherDraftMode) {
    if (!banner && overlay) {
      banner = document.createElement('div');
      banner.id = 'boo-teacher-draft-banner';
      banner.className = 'boo-teacher-draft-banner';
      banner.innerHTML = '<i class="ph-bold ph-eye-slash"></i> <span>Скрытый черновик активен · Ученик не видит пометки</span>';
      overlay.appendChild(banner);
    }
  } else {
    if (banner) banner.remove();
  }
  redraw();
  return isTeacherDraftMode;
}

function insertStamp(label, stampType, icon, clientX, clientY) {
  if (isReadOnly) return;
  const origin = canvasOrigin();
  const cx = (clientX !== undefined && clientX > 0) ? clientX : (origin.left + canvas.width / (2 * Math.max(dpr, 1)));
  const cy = (clientY !== undefined && clientY > 0) ? clientY : (origin.top + canvas.height / (2 * Math.max(dpr, 1)));
  const space = embeddedTarget ? null : getActiveTaskContentRect();
  const centerEv = { clientX: cx, clientY: cy, pageX: cx + window.scrollX, pageY: cy + window.scrollY };
  const pCenter = pointForEvent(centerEv, space);
  const p1 = { x: pCenter.x, y: pCenter.y };

  const stampObj = {
    id: generateId('stamp'),
    page_id: currentPageId,
    type: 'stamp',
    label: label || 'Отлично!',
    stampType: stampType || 'excellent',
    icon: icon || 'ph-star',
    layer: isTeacherDraftMode ? 'teacher' : 'student',
    userId: getCurrentUserId(),
    stampScale: 1.0,
    points: [p1, { x: p1.x + 160 / Math.max(viewScale, 0.1), y: p1.y + 42 / Math.max(viewScale, 0.1) }],
    space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
  };

  redoStack = [];
  strokes.push(stampObj);
  recordBoardHistoryMutation([], [stampObj]);
  selectedIds.clear();
  selectedIds.add(stampObj.id);
  setTool('select');
  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  scheduleSave();
  realtimeSyncAdapter?.onStrokeCommit?.(stampObj);
  return stampObj;
}

function insertNote(colorTheme = 'yellow', clientX, clientY, text = '') {
  if (typeof colorTheme === 'object' && colorTheme !== null) {
    const opts = colorTheme;
    text = opts.text || '';
    clientX = opts.x !== undefined ? opts.x : (opts.clientX !== undefined ? opts.clientX : undefined);
    clientY = opts.y !== undefined ? opts.y : (opts.clientY !== undefined ? opts.clientY : undefined);
    colorTheme = opts.colorTheme || opts.color || 'yellow';
  }
  if (isReadOnly) return null;
  const origin = canvasOrigin();
  const cx = (clientX !== undefined && clientX > 0) ? clientX : (origin.left + canvas.width / (2 * Math.max(dpr, 1)));
  const cy = (clientY !== undefined && clientY > 0) ? clientY : (origin.top + canvas.height / (2 * Math.max(dpr, 1)));
  const space = embeddedTarget ? null : getActiveTaskContentRect();
  const centerEv = { clientX: cx, clientY: cy, pageX: cx + window.scrollX, pageY: cy + window.scrollY };
  const pCenter = pointForEvent(centerEv, space);
  const p1 = { x: pCenter.x, y: pCenter.y };

  const newNote = {
    id: generateId('note'),
    page_id: currentPageId,
    type: 'note',
    layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
    userId: getCurrentUserId(),
    text: text || '',
    colorTheme: colorTheme || 'yellow',
    width: 190,
    height: 130,
    points: [p1, { x: p1.x + 190 / Math.max(viewScale, 0.1), y: p1.y + 130 / Math.max(viewScale, 0.1) }],
    space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
  };

  redoStack = [];
  strokes.push(newNote);
  recordBoardHistoryMutation([], [newNote]);
  selectedIds.clear();
  selectedIds.add(newNote.id);
  setTool('select');
  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  scheduleSave();
  realtimeSyncAdapter?.onStrokeCommit?.(newNote);

  setTimeout(() => {
    const ta = objectLayer?.querySelector(`[data-obj-id="${newNote.id}"] textarea`);
    if (ta) ta.focus();
  }, 50);
  return newNote;
}

function setRealtimeSync(adapter) {
  realtimeSyncAdapter = adapter;
}

function screenToWorld(clientX, clientY) {
  const origin = canvasOrigin();
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
  const pageX = (clientX !== undefined && clientX > 0) ? clientX + window.scrollX : origin.left + width / 2;
  const pageY = (clientY !== undefined && clientY > 0) ? clientY + window.scrollY : origin.top + height / 2;
  const displayedX = pageX - origin.left;
  const displayedY = pageY - origin.top;
  const x = (displayedX - width / 2 - viewOffsetX) / viewScale + width / 2;
  const y = (displayedY - height / 2 - viewOffsetY) / viewScale + height / 2;
  return { x, y };
}

function worldToScreen(worldX, worldY) {
  const origin = canvasOrigin();
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
  const screenX = width / 2 + (worldX - width / 2) * viewScale + viewOffsetX + origin.left - window.scrollX;
  const screenY = height / 2 + (worldY - height / 2) * viewScale + viewOffsetY + origin.top - window.scrollY;
  return { x: screenX, y: screenY };
}

function getViewportWorldBounds() {
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
  const worldX = (0 - width / 2 - viewOffsetX) / viewScale + width / 2;
  const worldY = (0 - height / 2 - viewOffsetY) / viewScale + height / 2;
  const worldW = width / viewScale;
  const worldH = height / viewScale;
  return {
    worldX,
    worldY,
    worldW,
    worldH,
    viewScale,
    viewOffsetX,
    viewOffsetY,
    width,
    height,
  };
}

function worldRectToScreen(worldX, worldY, worldW, worldH) {
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
  const screenX = width / 2 + (worldX - width / 2) * viewScale + viewOffsetX;
  const screenY = height / 2 + (worldY - height / 2) * viewScale + viewOffsetY;
  const screenW = worldW * viewScale;
  const screenH = worldH * viewScale;
  return {
    screenX,
    screenY,
    screenW,
    screenH,
  };
}

