  // 9. REAL WHITEBOARD CANVAS ENGINE (Viewport-Matching Vector Canvas Engine)
  // ----------------------------------------------------------------------
  let whiteboardCanvas = null;
  let whiteboardCtx = null;
  let isDrawing = false;
  let currentStrokeColor = '#0f172a';
  let currentLineWidth = 3;
  let whiteboardUndoStack = [];
  let whiteboardRedoStack = [];

  let whiteboardState = {
    strokes: [],
    currentStroke: null,
    panX: 0,
    panY: 0,
    scale: 1.0,
    isPanning: false
  };

  function initWhiteboardCanvas() {
    whiteboardCanvas = document.getElementById('whiteboard-canvas');
    const viewport = document.getElementById('whiteboard-canvas-viewport');
    if (!whiteboardCanvas || !viewport) return;

    whiteboardCanvas.width = viewport.clientWidth || 630;
    whiteboardCanvas.height = viewport.clientHeight || 380;

    whiteboardCtx = whiteboardCanvas.getContext('2d');
    if (whiteboardCtx) {
      whiteboardCtx.lineCap = 'round';
      whiteboardCtx.lineJoin = 'round';
    }

    if (whiteboardUndoStack.length === 0) {
      recordWhiteboardHistory();
    }

    renderWhiteboardCanvas();
  }

  function renderWhiteboardCanvas() {
    const canvas = document.getElementById('whiteboard-canvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    ctx.save();
    ctx.translate(whiteboardState.panX, whiteboardState.panY);
    ctx.scale(whiteboardState.scale || 1.0, whiteboardState.scale || 1.0);

    const allStrokes = whiteboardState.currentStroke
      ? [...(whiteboardState.strokes || []), whiteboardState.currentStroke]
      : (whiteboardState.strokes || []);

    allStrokes.forEach(stroke => {
      if (!stroke || !stroke.points || stroke.points.length === 0) return;

      ctx.beginPath();
      if (stroke.isEraser) {
        ctx.globalCompositeOperation = 'destination-out';
        ctx.lineWidth = stroke.size || 24;
      } else {
        ctx.globalCompositeOperation = 'source-over';
        ctx.strokeStyle = stroke.color || '#0f172a';
        ctx.lineWidth = stroke.size || 3;
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';

      ctx.moveTo(stroke.points[0].x, stroke.points[0].y);
      for (let i = 1; i < stroke.points.length; i++) {
        ctx.lineTo(stroke.points[i].x, stroke.points[i].y);
      }
      ctx.stroke();
    });

    ctx.restore();
  }

  function updateWhiteboardWorkspaceTransform() {
    const workspace = document.getElementById('whiteboard-workspace');
    if (workspace) {
      const scale = whiteboardState.scale || 1.0;
      workspace.style.transformOrigin = '0 0';
      workspace.style.willChange = 'transform';
      workspace.style.transition = 'none';
      workspace.style.transform = `translate3d(${whiteboardState.panX}px, ${whiteboardState.panY}px, 0px) scale(${scale})`;
    }
    renderWhiteboardCanvas();
  }

  function getWhiteboardWorldCoordinates(e) {
    const viewport = document.getElementById('whiteboard-canvas-viewport');
    if (!viewport) return { x: 0, y: 0 };
    const rect = viewport.getBoundingClientRect();
    const scale = whiteboardState.scale || 1.0;
    const worldX = (e.clientX - rect.left - whiteboardState.panX) / scale;
    const worldY = (e.clientY - rect.top - whiteboardState.panY) / scale;
    return { x: worldX, y: worldY };
  }

  let wbPanStartX = 0, wbPanStartY = 0;

  function startWhiteboardDrawOrPan(e) {
    const viewport = document.getElementById('whiteboard-canvas-viewport');
    if (!viewport) return;

    if (isGlobalSpacePressed || e.button === 1) {
      whiteboardState.isPanning = true;
      wbPanStartX = e.clientX - whiteboardState.panX;
      wbPanStartY = e.clientY - whiteboardState.panY;
      viewport.style.cursor = 'grabbing';
      return;
    }

    isDrawing = true;
    const world = getWhiteboardWorldCoordinates(e);

    whiteboardState.currentStroke = {
      id: `stroke-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
      points: [{ x: world.x, y: world.y }],
      color: currentStrokeColor,
      size: currentLineWidth,
      isEraser: currentStrokeColor === 'eraser'
    };

    renderWhiteboardCanvas();
  }

  function whiteboardMouseMoveHandler(e) {
    if (whiteboardState.isPanning) {
      whiteboardState.panX = e.clientX - wbPanStartX;
      whiteboardState.panY = e.clientY - wbPanStartY;
      updateWhiteboardWorkspaceTransform();
      return;
    }

    if (isDrawing && whiteboardState.currentStroke) {
      const world = getWhiteboardWorldCoordinates(e);
      whiteboardState.currentStroke.points.push({ x: world.x, y: world.y });
      renderWhiteboardCanvas();
    }
  }

  function stopWhiteboardDrawOrPan() {
    const viewport = document.getElementById('whiteboard-canvas-viewport');
    if (whiteboardState.isPanning) {
      whiteboardState.isPanning = false;
      if (viewport) viewport.style.cursor = isGlobalSpacePressed ? 'grab' : 'crosshair';
      recordWhiteboardHistory();
    }
    if (isDrawing && whiteboardState.currentStroke) {
      isDrawing = false;
      whiteboardState.strokes.push(whiteboardState.currentStroke);
      whiteboardState.currentStroke = null;
      recordWhiteboardHistory();
      renderWhiteboardCanvas();
    }
  }

  function recordWhiteboardHistory() {
    const snap = {
      strokes: JSON.parse(JSON.stringify(whiteboardState.strokes || [])),
      panX: whiteboardState.panX,
      panY: whiteboardState.panY,
      scale: whiteboardState.scale || 1.0
    };
    whiteboardUndoStack.push(snap);
    if (whiteboardUndoStack.length > 25) whiteboardUndoStack.shift();
    whiteboardRedoStack = [];
    updateWhiteboardUndoRedoButtons();
  }

  function undoWhiteboardAction() {
    if (whiteboardUndoStack.length <= 1) return;
    const currentSnap = whiteboardUndoStack.pop();
    whiteboardRedoStack.push(currentSnap);
    const prevSnap = whiteboardUndoStack[whiteboardUndoStack.length - 1];
    applyWhiteboardSnapshot(prevSnap);
    updateWhiteboardUndoRedoButtons();
  }

  function redoWhiteboardAction() {
    if (whiteboardRedoStack.length === 0) return;
    const nextSnap = whiteboardRedoStack.pop();
    whiteboardUndoStack.push(nextSnap);
    applyWhiteboardSnapshot(nextSnap);
    updateWhiteboardUndoRedoButtons();
  }

  function applyWhiteboardSnapshot(snap) {
    if (!snap) return;
    whiteboardState.strokes = JSON.parse(JSON.stringify(snap.strokes || []));
    whiteboardState.panX = snap.panX || 0;
    whiteboardState.panY = snap.panY || 0;
    whiteboardState.scale = snap.scale || 1.0;

    updateWhiteboardWorkspaceTransform();
    renderWhiteboardCanvas();
  }

  function updateWhiteboardUndoRedoButtons() {
    const undoBtn = document.getElementById('wb-undo-btn');
    const redoBtn = document.getElementById('wb-redo-btn');

    if (undoBtn) {
      if (whiteboardUndoStack.length > 1) {
        undoBtn.classList.remove('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        undoBtn.classList.add('cursor-pointer');
      } else {
        undoBtn.classList.add('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        undoBtn.classList.remove('cursor-pointer');
      }
    }

    if (redoBtn) {
      if (whiteboardRedoStack.length > 0) {
        redoBtn.classList.remove('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        redoBtn.classList.add('cursor-pointer');
      } else {
        redoBtn.classList.add('opacity-40', 'cursor-not-allowed', 'pointer-events-none');
        redoBtn.classList.remove('cursor-pointer');
      }
    }
  }

  function setCanvasColor(color, btn) {
    currentStrokeColor = color;
    const colorBtns = document.getElementById('canvas-window')?.querySelectorAll('.wb-color-btn');
    if (colorBtns) {
      colorBtns.forEach(b => {
        b.classList.remove('active', 'border-indigo-600');
        b.classList.add('border-transparent');
      });
    }
    if (btn) {
      btn.classList.add('active', 'border-indigo-600');
      btn.classList.remove('border-transparent');
    }
  }

  function setCanvasStrokeWidth(val) {
    currentLineWidth = parseInt(val, 10) || 3;
    const valSpan = document.getElementById('stroke-width-val');
    if (valSpan) valSpan.textContent = `${currentLineWidth}px`;
  }

  function clearWhiteboardCanvas() {
    whiteboardState.strokes = [];
    whiteboardState.currentStroke = null;
    renderWhiteboardCanvas();
    recordWhiteboardHistory();
  }



  // ----------------------------------------------------------------------
  // 10. INTERACTIVE SOURCE CONTROL ENGINE (Git Snapshots & Auto-Save)
  // ----------------------------------------------------------------------
  let sourceControlEngine = {
    snapshots: [],
    lastCodeState: {}
  };

  function initSourceControl() {
    if (virtualFS['main.py']) {
      sourceControlEngine.snapshots.push({
        id: 'snap-baseline',
        filename: 'main.py',
        timestamp: '12:00:00',
        label: 'Начальный код 27B',
        code: virtualFS['main.py']
      });
      sourceControlEngine.lastCodeState['main.py'] = virtualFS['main.py'];
    }
    renderSourceControlList();
    setInterval(autoSaveSourceSnapshot, 120000);
  }

  function autoSaveSourceSnapshot() {
    const currentCode = virtualFS[activeFileName] || '';
    const lastSaved = sourceControlEngine.lastCodeState[activeFileName];

    if (currentCode.trim() && currentCode !== lastSaved) {
      const now = new Date();
      const timeStr = now.toTimeString().slice(0, 8);
      const snapObj = {
        id: `snap - ${ Date.now() } `,
        filename: activeFileName,
        timestamp: timeStr,
        label: `${ timeStr } (Автосохранение)`,
        code: currentCode
      };
      sourceControlEngine.snapshots.unshift(snapObj);
      sourceControlEngine.lastCodeState[activeFileName] = currentCode;
      renderSourceControlList();
    }
  }

  function createManualSnapshot() {
    showGlassPrompt({
      title: `Снимок версии: ${ activeFileName } `,
      placeholder: 'Комментарий к снимку (например, Смена кольцевого буфера)',
      initialValue: `Версия ${ new Date().toTimeString().slice(0, 8) } `,
      onConfirm: (comment) => {
        const label = (comment && comment.trim()) ? comment.trim() : `Снимок ${ new Date().toTimeString().slice(0, 8) } `;
        const currentCode = virtualFS[activeFileName] || '';
        const now = new Date();
        const timeStr = now.toTimeString().slice(0, 8);
        const snapObj = {
          id: `snap - ${ Date.now() } `,
          filename: activeFileName,
          timestamp: timeStr,
          label: label,
          code: currentCode
        };
        sourceControlEngine.snapshots.unshift(snapObj);
        sourceControlEngine.lastCodeState[activeFileName] = currentCode;
        renderSourceControlList();
        showGlassAlert({
          title: 'Успешно сохранено',
          message: `Снимок "${label}" добавлен в историю Git!`
        });
      }
    });
  }

  function renderSourceControlList() {
    const container = document.getElementById('source-control-snapshot-list');
    if (!container) return;

    const fileSnapshots = sourceControlEngine.snapshots.filter(s => s.filename === activeFileName);

    if (fileSnapshots.length === 0) {
      container.innerHTML = `
    < div class="text-slate-400 text-[11px] italic p-3 text-center bg-slate-100/50 rounded-xl border border-slate-200/60" >
      Нет сохранённых снимков для ${ activeFileName }
        </div >
    `;
      return;
    }

    container.innerHTML = '';
    fileSnapshots.forEach(snap => {
      const snapDiv = document.createElement('div');
      snapDiv.className = 'bg-slate-50/80 hover:bg-white border border-slate-200/80 rounded-xl p-3 shadow-xs hover:shadow-md transition-all cursor-pointer space-y-1';
      const lineCount = (snap.code.match(/\n/g) || []).length + 1;
      snapDiv.innerHTML = `
    < div class="flex items-center justify-between" >
          <span class="text-slate-800 font-semibold text-xs">${snap.label}</span>
          <span class="bg-indigo-50 text-indigo-600 border border-indigo-100 px-2 py-0.5 rounded-md text-[10px] font-mono font-medium">${snap.timestamp}</span>
        </div >
    <div class="text-slate-400 text-xs flex items-center justify-between pt-0.5">
      <span>${lineCount} строк • ${snap.code.length} символов</span>
      <span class="text-indigo-600 hover:text-indigo-700 font-medium text-xs">Предпросмотр →</span>
    </div>
  `;
      snapDiv.onclick = () => previewSnapshot(snap);
      container.appendChild(snapDiv);
    });
  }

  function previewSnapshot(snap) {
    showGlassPreview({
      title: `Предпросмотр: ${ snap.label } (${ snap.filename })`,
      code: snap.code,
      onConfirm: () => {
        virtualFS[snap.filename] = snap.code;
        sourceControlEngine.lastCodeState[snap.filename] = snap.code;
        if (activeFileName === snap.filename) {
          const textarea = document.getElementById('code-editor-textarea');
          if (textarea) textarea.value = snap.code;
          updateCodeHighlight();
        }
        showGlassAlert({
          title: 'Восстановление завершено',
          message: `Код из снимка "${snap.label}" успешно загружен в ${ snap.filename } !`
        });
      }
    });
  }

  // ----------------------------------------------------------------------
  // 11. ИНИЦИАЛИЗАЦИЯ
  // ----------------------------------------------------------------------
  document.addEventListener('DOMContentLoaded', function() {
    initCodeEditor();
    bindTerminalInput();
    initNotesApp();
    initSourceControl();
    initReferenceCanvas();
    // Do NOT force-open #code-window on every F5 reload; OSWindowManager.restoreWindowVisibility()
    // is the single source of truth for whether #code-window starts open or closed in room_mode.

    const navStorageKey = 'boostudy_lesson_nav_collapsed';
    const navToggles = [document.getElementById('lesson-nav-toggle'), document.getElementById('board-nav-toggle')].filter(Boolean);
    if (navToggles.length) {
      const setLessonNavCollapsed = (collapsed) => {
        document.body.classList.toggle('is-lesson-nav-collapsed', collapsed);
        navToggles.forEach((button) => {
          button.setAttribute('aria-expanded', String(!collapsed));
          button.setAttribute('title', collapsed ? 'Показать навигацию' : 'Скрыть навигацию');
          button.setAttribute('aria-label', collapsed ? 'Показать меню' : 'Скрыть меню');
        });
      };

      setLessonNavCollapsed(window.localStorage.getItem(navStorageKey) === '1');
      navToggles.forEach((button) => button.addEventListener('click', (event) => {
        event.stopPropagation();
        const collapsed = !document.body.classList.contains('is-lesson-nav-collapsed');
        setLessonNavCollapsed(collapsed);
        window.localStorage.setItem(navStorageKey, collapsed ? '1' : '0');
      }));
    }
  });

  // Hotkeys (Ctrl+Enter run code, Ctrl+K BooAI, Ctrl+Z Undo, Ctrl+Y Redo)
  document.addEventListener('keydown', function(e) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      executeRunCode();
    } else if (!trainerOsConfig.homework_mode && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      toggleBooAICopilot();
    } else if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      if (window.lessonRoomKeyboard?.blocksBoardHotkeys(e.target) || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT') return;
      if (e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) {
          redoRefAction();
        } else {
          undoRefAction();
        }
      } else if (e.key.toLowerCase() === 'y') {
        e.preventDefault();
        redoRefAction();
      }
    }
  });

  // BooStudy Board v2: shared document layer with Lesson and Sandbox persistence adapters.
  (() => {
    const lessonId = Number(trainerOsConfig.lesson_id || 0);
    const sandboxWorkspaceId = Number(trainerOsConfig.sandbox_workspace_id || 0);
    const sandboxMode = Boolean(trainerOsConfig.sandbox_mode && sandboxWorkspaceId);
    const sandboxReadOnly = Boolean(trainerOsConfig.sandbox_readonly);
    const boardApi = sandboxMode
      ? (sandboxReadOnly ? '/sandbox/api/shared/workspaces/' : '/sandbox/api/workspaces/') + sandboxWorkspaceId + '/whiteboard'
      : '/lesson/' + lessonId + '/whiteboard';
    const clientId = `board-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    let boardUpdateSequence = 0;
    window.boostudyWhiteboardClientId = clientId;
    const state = {
      document: null,
      version: 0,
      serverOffset: 0,
      role: sandboxMode ? (trainerOsConfig.sandbox_is_staff ? 'teacher' : 'owner') : (trainerOsConfig.room_role || (trainerOsConfig.is_studio_teacher ? 'teacher' : 'student')),
      canEdit: !sandboxReadOnly,
      canPresent: false,
      tool: 'select',
      scale: 1,
      panX: 0,
      panY: 0,
      currentPageId: null,
      followPaused: false,
      selectedId: null,
      selectedIds: [],
      pendingShape: 'rect',
      brushes: {
        pen: { color: '#4f46e5', size: 4, opacity: 1 },
        highlighter: { color: '#f59e0b', size: 18, opacity: .35 },
        eraser: { color: '#4f46e5', size: 24, opacity: 1 }
      },
      history: [],
      historyIndex: -1,
      clipboardObject: null,
      clipboardObjects: [],
      outbox: [],
      inFlight: null,
      pendingBoardStrokeCommits: new Map(),
      boardStrokeCommitSequence: 0,
      boardStrokeCommitRetryTimer: null,
      lastBoardRevision: 0,
      httpBootstrapDone: false,
      lastLocalCameraGestureAt: 0,
      panCameraRaf: null,
      lastPanCameraSentAt: 0,
      socket: null,
      connected: false,
      drawing: null,
      dragging: null,
      resizing: null,
      panning: null,
      marquee: null,
      creating: null,
      liveStrokes: {},
      liveStrokeTimers: {},
      liveStrokeRaf: null,
      liveCanvasRenderRaf: null,
      remotePointerTimers: {},
      remoteLaserTimers: {},
      remotePointers: {},
      remoteLasers: {},
      remotePointerRaf: null,
      remoteCodeCursorTimers: {},
      remoteStudentViewports: {},
      showStudentViewportOutline: false,
      cameraCommitTimer: null,
      liveCameraSeq: 0,
      lastLiveCameraSeq: -1,
      pointerRaf: null,
      pointerLatest: null,
      lastPointerSentAt: 0,
      laserRaf: null,
      laserLatest: null,
      laserTimer: null,
      timer: { remaining: 25 * 60, running: false, handle: null }
    };
    window.whiteboardState = state;

    const $ = (selector) => document.querySelector(selector);
    const clone = (value) => JSON.parse(JSON.stringify(value));
    const uid = (prefix) => `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
    const serverNow = () => Date.now() + state.serverOffset;
    const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
    const viewport = () => $('#whiteboard-canvas-viewport');
    const workspace = () => $('#whiteboard-workspace');

    function pageById(pageId = state.currentPageId) {
      return state.document?.pages?.find((page) => page.id === pageId) || state.document?.pages?.[0];
    }

    function objectById(objectId = state.selectedId) {
      return pageById()?.objects?.find((item) => item.id === objectId) || null;
    }

    function selectedItems() {
      const page = pageById();
      if (!page) return [];
      const ids = state.selectedIds.length ? state.selectedIds : (state.selectedId ? [state.selectedId] : []);
      return ids.map((id) => page.objects.find((item) => item.id === id)).filter(Boolean);
    }

    function setSelection(ids, activeId = null) {
      const unique = [...new Set(ids)].filter(Boolean);
      state.selectedIds = unique;
      state.selectedId = activeId && unique.includes(activeId) ? activeId : (unique[0] || null);
    }

    function toggleSelection(id) {
      const ids = state.selectedIds.includes(id)
        ? state.selectedIds.filter((itemId) => itemId !== id)
        : [...state.selectedIds, id];
      setSelection(ids, id);
    }

    function objectBounds(item) {
      if (item.type !== 'stroke') return { x: Number(item.x) || 0, y: Number(item.y) || 0, width: Math.max(1, Number(item.width) || 1), height: Math.max(1, Number(item.height) || 1) };
      const points = item.data?.points || [];
      if (!points.length) return { x: Number(item.x) || 0, y: Number(item.y) || 0, width: 1, height: 1 };
      const xs = points.map((point) => point.x);
      const ys = points.map((point) => point.y);
      const x = Math.min(...xs);
      const y = Math.min(...ys);
      return { x, y, width: Math.max(1, Math.max(...xs) - x), height: Math.max(1, Math.max(...ys) - y) };
    }

    function unionBounds(items) {
      if (!items.length) return { x: 0, y: 0, width: 0, height: 0 };
      const bounds = items.map(objectBounds);
      const x = Math.min(...bounds.map((item) => item.x));
      const y = Math.min(...bounds.map((item) => item.y));
      const right = Math.max(...bounds.map((item) => item.x + item.width));
      const bottom = Math.max(...bounds.map((item) => item.y + item.height));
      return { x, y, width: Math.max(1, right - x), height: Math.max(1, bottom - y) };
    }

    function intersects(a, b) {
      return a.x <= b.x + b.width && a.x + a.width >= b.x && a.y <= b.y + b.height && a.y + a.height >= b.y;
    }

    function frameAt(point) {
      const frames = (pageById()?.objects || []).filter((item) => item.type === 'frame');
      return frames.reverse().find((frame) => intersects(objectBounds(frame), { x: point.x, y: point.y, width: 1, height: 1 })) || null;
    }

    function frameDescendants(ids) {
      const page = pageById();
      if (!page) return [];
      const result = [...ids];
      ids.map((id) => page.objects.find((item) => item.id === id)).filter((item) => item?.type === 'frame').forEach((frame) => {
        page.objects.forEach((item) => { if (item.data?.frame_id === frame.id && !result.includes(item.id)) result.push(item.id); });
      });
      return result;
    }

    function snap(value) {
      return state.document?.settings?.snap ? Math.round(value / 20) * 20 : Math.round(value);
    }

    function brushToolKey() {
      return ['pen', 'highlighter', 'eraser'].includes(state.tool) ? state.tool : 'pen';
    }

    function brushSettings() {
      const key = brushToolKey();
      state.brushes[key] ||= { color: '#4f46e5', size: 4, opacity: 1 };
      return state.brushes[key];
    }

    function renderBrushMenu() {
      const settings = brushSettings();
      const labels = { pen: 'Настройки пера', highlighter: 'Настройки маркера', eraser: 'Настройки ластика' };
      $('#board-brush-title').textContent = labels[brushToolKey()];
      $('#board-brush-size').value = settings.size;
      $('#board-brush-size-value').textContent = `${settings.size} px`;
      $('#board-brush-opacity').value = settings.opacity;
      $('#board-brush-opacity-value').textContent = `${Math.round(settings.opacity * 100)}%`;
      document.querySelectorAll('[data-brush-color]').forEach((button) => button.classList.toggle('is-active', button.dataset.brushColor === settings.color));
    }

    function applyClientOperation(document, operation) {
      const next = clone(document);
      const page = () => next.pages.find((item) => item.id === (operation.page_id || next.active_page_id));
      if (operation.type === 'document.replace') return clone(operation.document);
      if (operation.type === 'page.create') {
        next.pages.push({ id: operation.page_id || uid('page'), title: operation.title || 'Новая страница', order: next.pages.length, objects: [] });
        return next;
      }
      if (operation.type === 'page.duplicate') {
        const source = next.pages.find((item) => item.id === operation.source_page_id);
        if (!source) return next;
        const pageCopy = clone(source);
        const objectIdMap = operation.object_id_map || {};
        pageCopy.id = operation.page_id;
        pageCopy.title = operation.title || `${source.title || 'Страница'} — копия`;
        pageCopy.order = next.pages.length;
        (pageCopy.objects || []).forEach((item) => {
          const originalId = String(item.id || '');
          item.id = objectIdMap[originalId] || uid('object');
          if (item.data && objectIdMap[String(item.data.frame_id || '')]) {
            item.data.frame_id = objectIdMap[String(item.data.frame_id)];
          }
        });
        next.pages.push(pageCopy);
        return next;
      }
      if (operation.type === 'page.reorder') {
        const fromIndex = next.pages.findIndex((item) => item.id === operation.page_id);
        const targetIndex = Number(operation.target_index);
        if (fromIndex >= 0 && Number.isInteger(targetIndex) && targetIndex >= 0 && targetIndex < next.pages.length) {
          const [page] = next.pages.splice(fromIndex, 1);
          next.pages.splice(targetIndex, 0, page);
          next.pages.forEach((item, index) => { item.order = index; });
        }
        return next;
      }
      if (operation.type === 'page.rename') {
        const target = page();
        if (target) target.title = operation.title || 'Без названия';
        return next;
      }
      if (operation.type === 'page.activate') {
        next.active_page_id = operation.page_id;
        next.presentation.page_id = operation.page_id;
        return next;
      }
      if (operation.type === 'page.delete') {
        if (next.pages.length > 1) {
          next.pages = next.pages.filter((item) => item.id !== operation.page_id);
          next.pages.forEach((item, index) => { item.order = index; });
          if (next.active_page_id === operation.page_id) next.active_page_id = next.pages[0].id;
        }
        return next;
      }
      if (operation.type === 'page.import') {
        const importedPages = Array.isArray(operation.pages) ? clone(operation.pages) : [];
        next.pages.push(...importedPages);
        next.pages.forEach((item, index) => { item.order = index; });
        return next;
      }
      if (operation.type === 'settings.update') {
        Object.assign(next.settings, operation.settings || {});
        return next;
      }
      if (operation.type === 'presentation.update') {
        Object.assign(next.presentation, operation.presentation || {});
        return next;
      }
      if (operation.type === 'control.update') {
        next.presentation.control ||= {};
        Object.assign(next.presentation.control, operation.control || {});
        return next;
      }
      const target = page();
      if (!target) return next;
      target.objects ||= [];
      if (operation.type === 'object.create') target.objects.push(clone(operation.object));
      if (operation.type === 'object.batch') {
        const updates = Array.isArray(operation.updates) ? operation.updates : [];
        const deletes = Array.isArray(operation.deletes) ? operation.deletes : [];
        const creates = Array.isArray(operation.creates) ? operation.creates : [];
        updates.forEach((entry) => {
          const item = target.objects.find((candidate) => candidate.id === entry.object_id);
          if (item) Object.assign(item, clone(entry.patch || {}));
        });
        target.objects = target.objects.filter((item) => !deletes.includes(item.id));
        target.objects.push(...creates.map((item) => clone(item)));
        return next;
      }
      if (operation.type === 'object.update') {
        const item = target.objects.find((entry) => entry.id === operation.object_id);
        if (item) Object.assign(item, clone(operation.patch || {}));
      }
      if (operation.type === 'object.delete') target.objects = target.objects.filter((item) => item.id !== operation.object_id);
      if (operation.type === 'object.lock') {
        const item = target.objects.find((entry) => entry.id === operation.object_id);
        if (item) item.locked = operation.locked;
      }
      if (operation.type === 'object.duplicate') {
        const item = target.objects.find((entry) => entry.id === operation.object_id);
        if (item) target.objects.push({ ...clone(item), id: uid('object'), x: item.x + 24, y: item.y + 24, locked: false });
      }
      return next;
    }

    function setSaveState(type, label) {
      const node = $('#board-save-state');
      if (sandboxMode) {
        const status = document.getElementById('sandbox-save-state');
        const text = status?.querySelector('span');
        if (status) status.dataset.state = type;
        if (text) text.textContent = type === 'ready' ? 'Все изменения сохранены' : label;
      }
      if (!node) return;
      node.className = `board-save-state is-${type}`;
      node.innerHTML = `<span class="board-save-dot"></span>${label}`;
    }

    function setActivePage(pageId) {
      const prevPageId = state.currentPageId;
      state.currentPageId = pageId;
      if (state.document) state.document.active_page_id = pageId;
      renderPages();
      renderObjects();
      updatePageSelect();
      if (prevPageId && prevPageId !== pageId && typeof window.onLessonPageSwitch === 'function') {
        window.onLessonPageSwitch(prevPageId, pageId);
      }
    }

    function commitPageRename(page, title) {
      const normalizedTitle = String(title || '').trim().slice(0, 120);
      if (!normalizedTitle) { showReaction('Название страницы не может быть пустым'); return false; }
      if (normalizedTitle === page.title) return true;
      commit({ type: 'page.rename', page_id: page.id, title: normalizedTitle });
      return true;
    }

    function startPageRename(page, row) {
      if (!page || !row || (!state.canPresent && !state.canEdit) || row.querySelector('.board-page-edit')) return;
      const edit = document.createElement('form');
      edit.className = 'board-page-edit';
      edit.setAttribute('aria-label', `Редактирование страницы «${page.title}»`);
      const input = document.createElement('input');
      input.type = 'text';
      input.maxLength = 120;
      input.value = page.title || '';
      input.setAttribute('aria-label', 'Название страницы');
      const save = document.createElement('button');
      save.type = 'submit';
      save.setAttribute('aria-label', 'Сохранить название страницы');
      save.title = 'Сохранить';
      save.innerHTML = '<i class="ph-bold ph-check"></i>';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.setAttribute('aria-label', 'Отменить редактирование страницы');
      cancel.title = 'Отменить';
      cancel.innerHTML = '<i class="ph-bold ph-x"></i>';
      edit.append(input, save, cancel);
      row.replaceChildren(edit);
      const finish = (saveChanges) => {
        if (saveChanges && !commitPageRename(page, input.value)) { input.focus(); return; }
        renderPages();
      };
      edit.addEventListener('submit', (event) => { event.preventDefault(); finish(true); });
      cancel.addEventListener('click', () => finish(false));
      input.addEventListener('keydown', (event) => { if (event.key === 'Escape') { event.preventDefault(); finish(false); } });
      input.focus();
      input.select();
    }

    function deletePage(page) {
      if (!page || (!state.canPresent && !state.canEdit)) return;
      if ((state.document?.pages || []).length <= 1) { showReaction('Нельзя удалить последнюю страницу'); return; }
      showGlassConfirm({
        title: 'Удалить страницу?',
        message: `Удалить страницу «${page.title || 'Без названия'}»? Все объекты на ней тоже будут удалены.`,
        confirmText: 'Удалить',
        confirmDanger: true,
        onConfirm: () => {
          commit({ type: 'page.delete', page_id: page.id });
        }
      });
    }

    function duplicatePage(page) {
      if (!sandboxMode || !state.canEdit || !page) return;
      const pageId = uid('page');
      const objectIdMap = {};
      (page.objects || []).forEach((item) => { objectIdMap[String(item.id)] = uid('object'); });
      const title = `${page.title || 'Страница'} — копия`.slice(0, 120);
      commit({
        type: 'page.duplicate',
        source_page_id: page.id,
        page_id: pageId,
        object_id_map: objectIdMap,
        title,
      });
    }

    function movePage(page, targetIndex) {
      if (!sandboxMode || !state.canEdit || !page) return;
      commit({ type: 'page.reorder', page_id: page.id, target_index: targetIndex });
    }

    function renderPages() {
      const list = $('#board-pages-list');
      if (!list || !state.document) return;
      $('#board-add-page')?.classList.toggle('hidden', !state.canPresent && !state.canEdit);
      list.innerHTML = '';
      state.document.pages.forEach((page) => {
        const row = document.createElement('div');
        row.className = 'board-page-row';
        const button = document.createElement('button');
        button.type = 'button';
        button.className = `board-page-item${page.id === state.currentPageId ? ' is-active' : ''}`;
        const pageNavigationLocked = !state.canPresent && !studentCanNavigatePages();
        button.disabled = pageNavigationLocked;
        button.setAttribute('aria-disabled', String(pageNavigationLocked));
        if (pageNavigationLocked) button.title = 'Страницами управляет преподаватель';
        button.innerHTML = '<i class="ph-bold ph-file-text"></i>';
        const label = document.createElement('span');
        label.textContent = page.title;
        button.appendChild(label);
        button.addEventListener('click', () => {
          if (!state.canPresent && !studentCanNavigatePages()) return;
          if (state.canPresent || (sandboxMode && state.canEdit)) {
            commit({ type: 'page.activate', page_id: page.id });
            return;
          }
          if (sandboxMode) {
            setActivePage(page.id);
            return;
          }
          if (shouldFollowTeacherPage()) state.followPaused = true;
          setActivePage(page.id);
          sendPresenceUpdate();
          renderPresentationControls();
        });
        row.appendChild(button);
        if (state.canPresent || (sandboxMode && state.canEdit)) {
          const actions = document.createElement('div');
          actions.className = 'board-page-actions';
          if (sandboxMode) {
            const pageIndex = state.document.pages.indexOf(page);
            const menu = document.createElement('details');
            menu.className = 'sandbox-page-actions-menu';
            const summary = document.createElement('summary');
            summary.setAttribute('aria-label', `Действия со страницей «${page.title}»`);
            summary.title = 'Действия со страницей';
            summary.innerHTML = '<i class="ph-bold ph-dots-three-vertical" aria-hidden="true"></i>';
            const menuItems = document.createElement('div');
            menuItems.className = 'sandbox-page-actions-popover';
            menu.addEventListener('toggle', () => {
              if (!menu.open) {
                menuItems.style.left = '';
                menuItems.style.top = '';
                return;
              }
              if (!window.matchMedia('(max-width: 720px)').matches) return;
              const bounds = summary.getBoundingClientRect();
              const menuWidth = 176;
              const menuHeight = menuItems.offsetHeight || 204;
              const left = Math.min(Math.max(8, bounds.right - menuWidth), Math.max(8, window.innerWidth - menuWidth - 8));
              const top = Math.min(bounds.bottom + 5, Math.max(8, window.innerHeight - menuHeight - 8));
              menuItems.style.left = `${left}px`;
              menuItems.style.top = `${top}px`;
            });
            const addMenuAction = (label, icon, action, disabled = false, danger = false) => {
              const item = document.createElement('button');
              item.type = 'button';
              item.className = `sandbox-page-menu-action${danger ? ' is-danger' : ''}`;
              item.disabled = disabled;
              item.innerHTML = `<i class="ph-bold ${icon}" aria-hidden="true"></i><span>${label}</span>`;
              item.addEventListener('click', (event) => {
                event.stopPropagation();
                menu.open = false;
                action();
              });
              menuItems.appendChild(item);
            };
            addMenuAction('Переместить выше', 'ph-caret-up', () => movePage(page, pageIndex - 1), pageIndex <= 0);
            addMenuAction('Переместить ниже', 'ph-caret-down', () => movePage(page, pageIndex + 1), pageIndex >= state.document.pages.length - 1);
            addMenuAction('Дублировать', 'ph-copy', () => duplicatePage(page));
            addMenuAction('Переименовать', 'ph-pencil-simple', () => startPageRename(page, row));
            addMenuAction('Удалить', 'ph-trash', () => deletePage(page), state.document.pages.length <= 1, true);
            menu.append(summary, menuItems);
            actions.appendChild(menu);
            row.appendChild(actions);
            list.appendChild(row);
            return;
          }
          const renameButton = document.createElement('button');
          renameButton.type = 'button';
          renameButton.className = 'board-page-action';
          renameButton.setAttribute('aria-label', `Переименовать страницу «${page.title}»`);
          renameButton.title = 'Переименовать страницу';
          renameButton.innerHTML = '<i class="ph-bold ph-pencil-simple"></i>';
          renameButton.addEventListener('click', (event) => { event.stopPropagation(); startPageRename(page, row); });
          const deleteButton = document.createElement('button');
          deleteButton.type = 'button';
          deleteButton.className = 'board-page-action is-danger';
          deleteButton.setAttribute('aria-label', `Удалить страницу «${page.title}»`);
          deleteButton.title = state.document.pages.length <= 1 ? 'Нельзя удалить последнюю страницу' : 'Удалить страницу';
          deleteButton.disabled = state.document.pages.length <= 1;
          deleteButton.innerHTML = '<i class="ph-bold ph-trash"></i>';
          deleteButton.addEventListener('click', (event) => { event.stopPropagation(); deletePage(page); });
          actions.append(renameButton, deleteButton);
          row.appendChild(actions);
        }
        list.appendChild(row);
      });
    }

    function updatePageSelect() {
      const title = $('#board-page-current-title');
      const page = pageById();
      if (title && page) title.textContent = page.title;
    }

    function renderCanvas() {
      const canvas = $('#whiteboard-canvas');
      const page = pageById();
      if (!canvas || !page) return;
      const area = viewport();
      const ratio = window.devicePixelRatio || 1;
      const width = Math.max(1, area?.clientWidth || 1);
      const height = Math.max(1, area?.clientHeight || 1);
      if (canvas.width !== width * ratio || canvas.height !== height * ratio) {
        canvas.width = width * ratio;
        canvas.height = height * ratio;
      }
      const context = canvas.getContext('2d');
      if (!context) return;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      context.save();
      context.translate(state.panX, state.panY);
      context.scale(state.scale, state.scale);
      page.objects.filter((item) => item.type === 'stroke').forEach((stroke) => {
        const points = stroke.data?.points || [];
        if (!points.length) return;
        context.save();
        context.globalCompositeOperation = stroke.data.eraser ? 'destination-out' : 'source-over';
        context.strokeStyle = stroke.data.color || '#4f46e5';
        context.lineWidth = stroke.data.size || 4;
        context.globalAlpha = stroke.data.opacity ?? 1;
        context.lineCap = 'round';
        context.lineJoin = 'round';
        context.beginPath();
        context.moveTo(points[0].x, points[0].y);
        points.slice(1).forEach((point) => context.lineTo(point.x, point.y));
        context.stroke();
        context.restore();
      });
      context.restore();
      renderLiveStrokes();
    }

    function renderLiveStrokes() {
      const canvas = $('#board-live-canvas');
      const area = viewport();
      if (!canvas || !area) return;
      const ratio = window.devicePixelRatio || 1;
      const width = Math.max(1, area.clientWidth || 1);
      const height = Math.max(1, area.clientHeight || 1);
      if (canvas.width !== width * ratio || canvas.height !== height * ratio) {
        canvas.width = width * ratio;
        canvas.height = height * ratio;
      }
      const context = canvas.getContext('2d');
      if (!context) return;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      context.save();
      if (area.classList.contains('has-overlay')) {
        const centerX = width / 2;
        const centerY = height / 2;
        context.translate(centerX + state.panX, centerY + state.panY);
        context.scale(state.scale, state.scale);
        context.translate(-centerX, -centerY);
      } else {
        context.translate(state.panX, state.panY);
        context.scale(state.scale, state.scale);
      }
      Object.values(state.liveStrokes).forEach((stroke) => {
        if (stroke.page_id && state.currentPageId && stroke.page_id !== state.currentPageId) return;
        if (stroke.layer === 'teacher' && window.BooCanvasOverlay?.isTeacherLayerVisible?.() === false) return;
        const points = stroke.points || [];
        if (!points.length || stroke.eraser || stroke.tool === 'eraser' || stroke.tool === 'eraser_stroke') return;
        context.save();
        context.globalCompositeOperation = 'source-over';
        context.strokeStyle = stroke.color || '#4f46e5';
        context.globalAlpha = stroke.opacity ?? 1;
        context.lineWidth = stroke.size || 4;
        context.lineCap = 'round';
        context.lineJoin = 'round';
        const segmentRanges = window.BooStudyLiveStrokePreview.segmentRanges(points, stroke.breakBeforeIndexes);
        segmentRanges.forEach(([start, end]) => {
          if (end <= start) return;
          context.beginPath();
          context.moveTo(points[start].x, points[start].y);
          if (end - start === 1) {
            context.lineTo(points[start].x + .01, points[start].y + .01);
          } else {
            for (let index = start + 1; index < end; index += 1) {
              context.lineTo(points[index].x, points[index].y);
            }
          }
          context.stroke();
        });
        context.restore();
      });
      context.restore();
    }

    function scheduleLiveStrokesRender() {
      if (state.liveCanvasRenderRaf) return;
      state.liveCanvasRenderRaf = requestAnimationFrame(() => {
        state.liveCanvasRenderRaf = null;
        renderLiveStrokes();
      });
    }

    function makeObjectElement(item) {
      const element = document.createElement('div');
      const shapeClass = item.data?.shape ? ` is-shape-${item.data.shape}` : '';
      element.className = `board-object is-${item.type}${shapeClass}${item.locked ? ' is-locked' : ''}${state.selectedIds.includes(item.id) ? ' is-selected' : ''}`;
      element.dataset.objectId = item.id;
      const bounds = objectBounds(item);
      element.style.left = `${bounds.x}px`;
      element.style.top = `${bounds.y}px`;
      element.style.width = `${Math.max(24, bounds.width)}px`;
      element.style.height = `${Math.max(24, bounds.height)}px`;
      element.style.zIndex = item.z_index || 1;
      element.style.transform = `rotate(${item.rotation || 0}deg)`;

      if (item.type === 'stroke') {
        element.setAttribute('aria-label', 'Штрих');
      } else if (item.type === 'image') {
        const image = document.createElement('img');
        image.src = item.data?.url || '';
        image.alt = item.data?.name || 'Материал доски';
        image.draggable = false;
        image.style.pointerEvents = 'none';
        element.appendChild(image);
      } else if (item.type === 'file') {
        element.innerHTML = '<i class="ph-bold ph-file-pdf text-xl text-rose-500"></i>';
        const name = document.createElement('span');
        name.textContent = item.data?.name || 'Материал';
        element.appendChild(name);
      } else if (item.type === 'shape') {
        element.setAttribute('aria-label', 'Фигура');
      } else if (item.type === 'arrow') {
        const width = Math.max(24, Number(item.width) || 24);
        const height = Math.max(24, Number(item.height) || 24);
        const start = item.data?.start || { x: 0, y: height / 2 };
        const end = item.data?.end || { x: width, y: height / 2 };
        const angle = Math.atan2(end.y - start.y, end.x - start.x);
        const head = 10;
        const left = { x: end.x - head * Math.cos(angle - Math.PI / 6), y: end.y - head * Math.sin(angle - Math.PI / 6) };
        const right = { x: end.x - head * Math.cos(angle + Math.PI / 6), y: end.y - head * Math.sin(angle + Math.PI / 6) };
        element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-label="Стрелка"><line x1="${start.x}" y1="${start.y}" x2="${end.x}" y2="${end.y}"></line><polygon points="${end.x},${end.y} ${left.x},${left.y} ${right.x},${right.y}"></polygon></svg>`;
      } else {
        const content = document.createElement('div');
        content.className = 'board-object-content';
        content.textContent = item.data?.text || item.data?.label || (item.type === 'frame' ? 'Новый фрейм' : 'Новый объект');
        if (['text', 'sticky', 'comment', 'frame'].includes(item.type)) {
          content.contentEditable = 'false';
          content.spellcheck = true;
          const beginEditing = (event) => {
            event.preventDefault();
            event.stopPropagation();
            content.dataset.originalValue = content.textContent;
            content.contentEditable = 'true';
            content.focus();
            const selection = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(content);
            selection?.removeAllRanges();
            selection?.addRange(range);
          };
          content.addEventListener('pointerdown', (event) => {
            const now = performance.now();
            const previous = Number(content.dataset.lastPointerAt || 0);
            content.dataset.lastPointerAt = String(now);
            if (event.detail >= 2 || (previous && now - previous < 420)) beginEditing(event);
          });
          content.addEventListener('dblclick', beginEditing);
          content.addEventListener('blur', () => {
            const text = content.textContent.trim();
            const key = item.type === 'frame' ? 'label' : 'text';
            content.contentEditable = 'false';
            if (text !== (item.data?.[key] || '')) commit({ type: 'object.update', page_id: state.currentPageId, object_id: item.id, patch: { data: { ...item.data, [key]: text } } });
          });
          content.addEventListener('keydown', (event) => {
            if (event.key === 'Escape') {
              content.textContent = content.dataset.originalValue || content.textContent;
              content.blur();
            } else if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
              event.preventDefault();
              content.blur();
            }
          });
        }
        element.appendChild(content);
      }
      element.addEventListener('pointerdown', (event) => startObjectDrag(event, item));
      return element;
    }

    function renderSelectionOverlay() {
      const layer = $('#board-object-layer');
      if (!layer) return;
      let overlay = $('#board-selection-overlay');
      const selected = selectedItems();
      if (!selected.length) {
        overlay?.remove();
        updateInspector(null);
        return;
      }
      if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'board-selection-overlay';
        layer.appendChild(overlay);
      }
      const bounds = unionBounds(selected);
      overlay.style.cssText = `position:absolute;left:${bounds.x}px;top:${bounds.y}px;width:${bounds.width}px;height:${bounds.height}px;pointer-events:none;border:1px dashed #6366f1;z-index:1000;`;
      overlay.innerHTML = '';
      if (selected.length === 1 && !selected[0].locked) {
        const handle = document.createElement('span');
        handle.className = 'board-selection-handle board-selection-handle-se';
        handle.addEventListener('pointerdown', startResize);
        handle.style.cssText = 'position:absolute;right:-6px;bottom:-6px;width:12px;height:12px;border-radius:3px;background:#6366f1;border:2px solid #fff;cursor:nwse-resize;pointer-events:auto;';
        overlay.appendChild(handle);
      }
      layer.appendChild(overlay);
      updateInspector(selected[0]);
    }

    function renderObjects() {
      const layer = $('#board-object-layer');
      const page = pageById();
      if (!layer || !page) return;

      const currentIds = new Set((page.objects || []).map((o) => o.id));
      [...layer.children].forEach((child) => {
        if (child.id === 'board-selection-overlay') return;
        const id = child.dataset.objectId;
        if (!id || !currentIds.has(id)) {
          child.remove();
        }
      });

      (page.objects || []).forEach((item) => {
        let element = layer.querySelector(`.board-object[data-object-id="${item.id}"]`);
        if (!element) {
          element = makeObjectElement(item);
          if (element) layer.appendChild(element);
        } else {
          const bounds = objectBounds(item);
          element.style.left = `${bounds.x}px`;
          element.style.top = `${bounds.y}px`;
          element.style.width = `${Math.max(24, bounds.width)}px`;
          element.style.height = `${Math.max(24, bounds.height)}px`;
          element.style.zIndex = item.z_index || 1;
          element.style.transform = `rotate(${item.rotation || 0}deg)`;
          element.classList.toggle('is-locked', Boolean(item.locked));
          element.classList.toggle('is-selected', state.selectedIds.includes(item.id));
        }
      });

      renderSelectionOverlay();
      renderCanvas();
      $('#board-empty-state')?.classList.toggle('hidden', page.objects.length > 0);
    }

    function updateInspector(item) {
      const empty = $('#board-inspector-empty');
      const content = $('#board-inspector-content');
      const multi = $('#board-inspector-multi');
      if (!empty || !content) return;
      const selected = selectedItems();
      const isMulti = selected.length > 1;
      empty.classList.toggle('hidden', selected.length > 0);
      content.classList.toggle('hidden', selected.length === 0);
      content.classList.toggle('is-multi', isMulti);
      multi?.classList.toggle('hidden', !isMulti);
      if (isMulti) {
        $('#board-selected-count').textContent = String(selected.length);
        $('#board-frame-editor-note')?.classList.add('hidden');
        $('#board-frame-actions')?.classList.add('hidden');
        $('#board-delete-selected')?.classList.remove('hidden');
        $('#board-inspector-title-label').textContent = 'Название / содержимое';
        return;
      }
      if (!item) return;
      const titleKey = item.type === 'frame' ? 'label' : 'text';
      $('#board-inspector-title').value = item.data?.[titleKey] || '';
      $('#board-inspector-title').dataset.savedValue = $('#board-inspector-title').value;
      const isFrame = item.type === 'frame';
      $('#board-inspector-title-label').textContent = isFrame ? 'Название фрейма' : 'Название / содержимое';
      $('#board-inspector-title').setAttribute('aria-label', isFrame ? 'Название фрейма' : 'Содержимое объекта');
      $('#board-frame-editor-note')?.classList.toggle('hidden', !isFrame);
      const bounds = objectBounds(item);
      $('#board-inspector-x').value = Math.round(bounds.x);
      $('#board-inspector-y').value = Math.round(bounds.y);
      $('#board-inspector-width').value = Math.round(bounds.width);
      $('#board-inspector-height').value = Math.round(bounds.height);
      $('#board-lock-selected span').textContent = item.locked ? 'Разблокировать' : 'Заблокировать';
      $('#board-frame-actions')?.classList.toggle('hidden', !isFrame);
      $('#board-delete-selected')?.classList.toggle('hidden', isFrame);
      $('#board-delete-selected span').textContent = 'Удалить объект';
    }

    function renderTransform() {
      const node = workspace();
      if (node) node.style.transform = `translate3d(${state.panX}px, ${state.panY}px, 0) scale(${state.scale})`;
      $('#board-zoom-value').textContent = `${Math.round(state.scale * 100)}%`;
      renderCanvas();
      Object.entries(state.remotePointers).forEach(([userId, pointer]) => {
        const cursor = document.getElementById(`remote-pointer-${userId}`);
        if (cursor) {
          const screen = screenPoint(pointer);
          pointer.screenX = screen.x;
          pointer.screenY = screen.y;
          cursor.style.left = `${screen.x}px`;
          cursor.style.top = `${screen.y}px`;
        }
      });
      Object.entries(state.remoteLasers).forEach(([userId, pointer]) => {
        const laser = document.getElementById(`remote-laser-${userId}`);
        if (laser) {
          const screen = screenPoint(pointer);
          positionLaserElement(laser, screen);
        }
      });
      if (state.canPresent) {
        renderStudentViewportIndicators();
      } else if (state.role === 'student') {
        sendStudentViewport();
      }
    }

    function animateRemotePointers() {
      if (state.remotePointerRaf) return;
      const tick = () => {
        state.remotePointerRaf = null;
        let moving = false;
        Object.entries(state.remotePointers).forEach(([userId, pointer]) => {
          const cursor = document.getElementById(`remote-pointer-${userId}`);
          if (!cursor) return;
          const target = screenPoint(pointer);
          if (!Number.isFinite(pointer.screenX) || !Number.isFinite(pointer.screenY)) {
            pointer.screenX = target.x;
            pointer.screenY = target.y;
          }
          const dx = target.x - pointer.screenX;
          const dy = target.y - pointer.screenY;
          pointer.screenX += dx * 0.42;
          pointer.screenY += dy * 0.42;
          if (Math.abs(dx) > 0.3 || Math.abs(dy) > 0.3) moving = true;
          cursor.style.left = `${pointer.screenX}px`;
          cursor.style.top = `${pointer.screenY}px`;
        });
        if (moving) state.remotePointerRaf = requestAnimationFrame(tick);
      };
      state.remotePointerRaf = requestAnimationFrame(tick);
    }

    function showReaction(reaction, author = '') {
      const viewportNode = viewport();
      if (!viewportNode) return;
      viewportNode.querySelector('.board-reaction-toast')?.remove();
      const toast = document.createElement('div');
      toast.className = 'board-reaction-toast';
      toast.textContent = author ? `${author}: ${reaction || 'Поддерживаю'}` : (reaction || 'Поддерживаю');
      viewportNode.appendChild(toast);
      setTimeout(() => toast.remove(), 2200);
    }

    function controlState() {
      const base = {
        mode: 'hybrid',
        student_editing: true,
        board_locked: false,
        freeze_student: Boolean(state.freeze_student),
        teacher_controls_windows: true,
        teacher_controls_mode: false,
        teacher_controls_focus: false,
        teacher_controls_pages: false,
        teacher_controls_frames: false,
        code_sync: true,
        live_strokes: true,
        cursor_sync: true,
        auto_open_terminal_on_run: false,
        student_code_editing: false,
        canvas_sync: true,
        windows_sync: true,
        windows_mode: 'teacher',
        workspace_sync: true,
        window_positions_sync: true,
        windows_allowed: [
          'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
        ],
        allowed_page_ids: [],
        allowed_frame_ids: [],
        locked_page_ids: [],
        locked_frame_ids: [],
      };
      const ctrl = state.document?.presentation?.control;
      if (sandboxMode) {
        return {
          ...base,
          ...(ctrl || {}),
          student_editing: !sandboxReadOnly,
          board_locked: sandboxReadOnly,
          freeze_student: false,
          student_code_editing: !sandboxReadOnly,
          code_sync: false,
          windows_mode: 'independent',
          windows_sync: false,
          workspace_sync: false,
        };
      }
      if (!ctrl) return base;
      return {
        ...base,
        ...ctrl,
        freeze_student: Boolean(state.freeze_student || ctrl.freeze_student),
        student_editing: ctrl.student_editing !== undefined ? ctrl.student_editing : base.student_editing,
        canvas_sync: ctrl.canvas_sync !== undefined ? ctrl.canvas_sync : base.canvas_sync,
        windows_sync: ctrl.windows_sync !== undefined ? ctrl.windows_sync : base.windows_sync,
        windows_mode: ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : base.windows_mode),
        workspace_sync: ctrl.workspace_sync !== undefined ? ctrl.workspace_sync : base.workspace_sync,
        teacher_controls_focus: ctrl.teacher_controls_focus !== undefined ? Boolean(ctrl.teacher_controls_focus) : base.teacher_controls_focus,
        window_positions_sync: ctrl.window_positions_sync !== undefined ? ctrl.window_positions_sync : base.window_positions_sync,
        windows_allowed: Array.from(new Set([...(Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : base.windows_allowed), 'tracer-window'])),
      };
    }

    function studentCanNavigatePages() {
      if (state.role !== 'student') return true;
      const control = controlState();
      return control.mode !== 'guided' && !control.teacher_controls_pages;
    }

    function studentCanNavigateFrames() {
      if (state.role !== 'student') return true;
      const control = controlState();
      return control.mode !== 'guided' && !control.teacher_controls_frames;
    }

    function shouldFollowTeacherPage() {
      if (state.role !== 'student') return true;
      const control = controlState();
      const presentation = state.document?.presentation || {};
      return control.mode === 'guided'
        || control.teacher_controls_pages
        || presentation.mode === 'present'
        || presentation.follow;
    }

    let _lastReportedStudentCodeEditing = null;

    function closeCodePermissionPopover() {
      const pop = document.getElementById('boo-perm-popover');
      const badge = document.getElementById('code-window-permission-badge');
      if (pop) pop.classList.add('hidden');
      if (badge) badge.setAttribute('aria-expanded', 'false');
    }

    function setTeacherCodeMode(mode) {
      if (state.role !== 'teacher' || !state.canPresent) return;
      if (mode === 'private') {
        commitControl({ code_sync: false, student_code_editing: false });
        window.BooCodeEditor?.clearRemoteCursors?.();
      } else if (mode === 'readonly') {
        commitControl({ code_sync: true, student_code_editing: false });
      } else if (mode === 'collab') {
        commitControl({ code_sync: true, student_code_editing: true });
      }
      closeCodePermissionPopover();
    }

    function openCodePermissionPopover(badge) {
      const codeWin = document.getElementById('code-window');
      if (!codeWin || !badge) return;
      let pop = document.getElementById('boo-perm-popover');
      if (!pop) {
        pop = document.createElement('div');
        pop.id = 'boo-perm-popover';
        pop.className = 'boo-engine-popover boo-perm-popover hidden';
        pop.setAttribute('role', 'menu');
        pop.innerHTML = `
          <div class="boo-engine-popover-title">Доступ ученика к коду</div>
          <button type="button" class="boo-engine-option" data-perm-mode="private" role="menuitemradio">
            <span class="boo-engine-opt-name">Личный</span>
            <span class="boo-engine-opt-desc">Код виден только вам</span>
          </button>
          <button type="button" class="boo-engine-option" data-perm-mode="readonly" role="menuitemradio">
            <span class="boo-engine-opt-name">Только показ</span>
            <span class="boo-engine-opt-desc">Ученик видит код без правок</span>
          </button>
          <button type="button" class="boo-engine-option" data-perm-mode="collab" role="menuitemradio">
            <span class="boo-engine-opt-name">Совместный</span>
            <span class="boo-engine-opt-desc">Редактируете код вместе</span>
          </button>
        `;
        pop.addEventListener('click', (e) => {
          const opt = e.target.closest?.('[data-perm-mode]');
          if (opt) setTeacherCodeMode(opt.dataset.permMode);
        });
        codeWin.appendChild(pop);
        document.addEventListener('pointerdown', (e) => {
          if (pop.classList.contains('hidden')) return;
          if (e.target.closest?.('#boo-perm-popover, #code-window-permission-badge')) return;
          closeCodePermissionPopover();
        });
      }
      const ctrl = controlState();
      const activeMode = ctrl.code_sync === false
        ? 'private'
        : (ctrl.student_code_editing ? 'collab' : 'readonly');
      pop.querySelectorAll('[data-perm-mode]').forEach((btn) => {
        btn.classList.toggle('is-selected', btn.dataset.permMode === activeMode);
      });
      const willOpen = pop.classList.contains('hidden');
      if (willOpen) {
        const cwRect = codeWin.getBoundingClientRect();
        const bRect = badge.getBoundingClientRect();
        const left = Math.max(8, Math.min(cwRect.width - 256, bRect.left - cwRect.left - 40));
        pop.style.left = `${Math.round(left)}px`;
        pop.style.right = 'auto';
        pop.style.top = `${Math.round(bRect.bottom - cwRect.top + 6)}px`;
        pop.style.bottom = 'auto';
        pop.classList.remove('hidden');
        badge.setAttribute('aria-expanded', 'true');
      } else {
        closeCodePermissionPopover();
      }
    }

    function renderCodePermission() {
      const editor = $('#code-editor-textarea');
      const badge = document.getElementById('code-window-permission-badge');
      if (trainerOsConfig.homework_mode) {
        const hwWs = window.boostudyTaskWorkspace || trainerOsConfig.homework_workspace || {};
        const isHwReview = Boolean(trainerOsConfig.review_mode);
        if (isHwReview) {
          // В режиме проверки слоя кода переключает BooHwReviewStage2 (student read-only / teacher editable)
          if (badge) {
            badge.disabled = true;
            badge.removeAttribute('aria-pressed');
            badge.removeAttribute('aria-haspopup');
            badge.className = 'boo-access-chip no-drag is-readonly';
            badge.innerHTML = '<span>Проверка ДЗ</span>';
            badge.title = 'Режим проверки работы ученика';
            badge.onclick = null;
          }
          return;
        }
        const hwCanEdit = Boolean(hwWs.can_edit);
        const lockReason = String(hwWs.submission_meta?.lock_reason || '').trim();
        if (editor) {
          editor.readOnly = !hwCanEdit;
          if (hwCanEdit) {
            editor.removeAttribute('aria-readonly');
            editor.title = 'Редактор вашего решения';
          } else {
            editor.setAttribute('aria-readonly', 'true');
            editor.title = lockReason || 'Только просмотр';
          }
        }
        window.BooCodeEditor?.setReadOnly?.(!hwCanEdit);
        if (badge) {
          badge.disabled = true;
          badge.removeAttribute('aria-pressed');
          badge.removeAttribute('aria-haspopup');
          badge.onclick = null;
          if (hwCanEdit) {
            badge.className = 'boo-access-chip no-drag is-allowed';
            badge.innerHTML = '<span>Редактирование</span>';
            badge.title = 'Вы можете свободно редактировать и сохранять свой код';
          } else {
            const labelText = lockReason || 'Только просмотр';
            badge.className = 'boo-access-chip no-drag is-locked';
            badge.innerHTML = `<span>${escapeHtml(labelText)}</span>`;
            badge.title = labelText;
          }
        }
        return;
      }
      if (sandboxMode) {
        if (editor) {
          editor.readOnly = sandboxReadOnly;
          editor.setAttribute('aria-readonly', String(sandboxReadOnly));
          editor.title = sandboxReadOnly ? 'Режим просмотра: запуск и изменение кода недоступны' : 'Ваш код в личном пространстве';
        }
        window.BooCodeEditor?.setReadOnly?.(sandboxReadOnly);
        if (badge) {
          badge.disabled = true;
          badge.removeAttribute('aria-pressed');
          badge.className = `boo-access-chip no-drag ${sandboxReadOnly ? 'is-readonly' : 'is-personal'}`;
          badge.innerHTML = sandboxReadOnly ? '<span>Только показ</span>' : '<span>Личный</span>';
          badge.title = sandboxReadOnly ? 'Ученик видит код, но не может редактировать' : 'Код доступен и виден только вам';
          badge.onclick = null;
        }
        return;
      }
      if (state.role === 'teacher') {
        if (editor) {
          editor.readOnly = false;
          editor.removeAttribute('aria-readonly');
          editor.title = 'Редактор Python кода';
        }
        window.BooCodeEditor?.setReadOnly?.(false);
        if (badge) {
          const control = controlState();
          const codeSynced = control.code_sync !== false;
          const studentAllowed = Boolean(control.student_code_editing);
          const isFrozen = Boolean(control.freeze_student);
          const modeKey = !codeSynced ? 'private' : ((isFrozen || !studentAllowed) ? 'readonly' : 'collab');
          badge.disabled = false;
          badge.setAttribute('aria-haspopup', 'menu');
          badge.setAttribute('aria-expanded', 'false');
          badge.className = `boo-access-chip no-drag is-interactive ${modeKey === 'private' ? 'is-locked' : (modeKey === 'collab' ? 'is-allowed' : 'is-readonly')}`;
          const label = modeKey === 'private' ? 'Личный' : (modeKey === 'collab' ? 'Совместный' : 'Только показ');
          badge.innerHTML = `<span>${label}</span><i class="ph-bold ph-caret-down boo-chip-caret" aria-hidden="true"></i>`;
          badge.title = modeKey === 'private'
            ? 'Код виден только вам. Нажмите, чтобы изменить режим'
            : (modeKey === 'collab' ? 'Вы и ученик редактируете код вместе. Нажмите, чтобы изменить режим' : 'Ученик видит код, но не может редактировать. Нажмите, чтобы изменить режим');
          badge.onclick = (e) => {
            e.stopPropagation();
            if (state.role !== 'teacher' || !state.canPresent) return;
            openCodePermissionPopover(badge);
          };
          if (modeKey === 'private') {
            window.BooCodeEditor?.clearRemoteCursors?.();
          }
        }
        if (window.BooStudyPocketOS?.updateCodePermissionBadge) {
          window.BooStudyPocketOS.updateCodePermissionBadge();
        }
        return;
      }
      const control = controlState();
      const isFrozen = Boolean(control.freeze_student);
      const codeSynced = control.code_sync !== false;
      const readOnly = isFrozen || !codeSynced || !control.student_code_editing;
      const runButton = document.querySelector('#editor-tabs-bar button[aria-label="Запустить код"]');
      if (runButton) {
        runButton.disabled = isFrozen;
        runButton.title = isFrozen ? 'Режим демонстрации: запуск заблокирован' : 'Запустить код (Ctrl+Enter)';
      }
      if (editor) {
        editor.readOnly = readOnly;
        editor.setAttribute('aria-readonly', String(readOnly));
        editor.title = isFrozen ? 'Преподаватель включил режим демонстрации (ввод заблокирован)' : (readOnly ? 'Код синхронизируется преподавателем (только чтение)' : 'Можно редактировать код');
      }
      window.BooCodeEditor?.setReadOnly?.(readOnly);
      if (badge) {
        badge.disabled = true;
        badge.removeAttribute('aria-pressed');
        badge.removeAttribute('aria-haspopup');
        if (!codeSynced) {
          badge.className = 'boo-access-chip no-drag is-locked';
          badge.innerHTML = '<span>Личный</span>';
          badge.title = 'Преподаватель работает в личном режиме';
          window.BooCodeEditor?.clearRemoteCursors?.();
        } else if (isFrozen || readOnly) {
          badge.className = 'boo-access-chip no-drag is-readonly';
          badge.innerHTML = '<span>Только показ</span>';
          badge.title = 'Ученик видит код, но не может редактировать';
        } else {
          badge.className = 'boo-access-chip no-drag is-allowed';
          badge.innerHTML = '<span>Совместный</span>';
          badge.title = 'Вы и ученик редактируете код вместе';
        }
      }
      if (window.BooStudyPocketOS?.updateCodePermissionBadge) {
        window.BooStudyPocketOS.updateCodePermissionBadge();
      }
      if (_lastReportedStudentCodeEditing !== null && _lastReportedStudentCodeEditing !== control.student_code_editing) {
        showReaction(control.student_code_editing ? 'Преподаватель разрешил редактирование кода' : 'Редактирование кода заблокировано преподавателем');
      }
      _lastReportedStudentCodeEditing = Boolean(control.student_code_editing);
    }

    function studentCanEditPage(pageId = state.currentPageId) {
      if (sandboxMode) return !sandboxReadOnly;
      if (state.role !== 'student') return state.role === 'teacher';
      const control = controlState();
      if (control.board_locked || control.student_editing === false || control.freeze_student) return false;
      if ((control.locked_page_ids || []).includes(pageId)) return false;
      return !(control.allowed_page_ids || []).length || control.allowed_page_ids.includes(pageId);
    }

    function renderPermissionUi() {
      if (sandboxMode) state.canEdit = !sandboxReadOnly;
      else if (state.role === 'teacher') state.canEdit = true;
      else state.canEdit = studentCanEditPage();
      window.BooCanvasOverlay?.setReadOnly?.(!state.canEdit);
      document.querySelectorAll('[data-board-tool]').forEach((button) => {
        const tool = button.dataset.boardTool;
        const blocked = !state.canEdit && !['select', 'pan'].includes(tool);
        button.disabled = blocked;
        button.classList.toggle('is-disabled', blocked);
        if (blocked) button.setAttribute('aria-disabled', 'true');
        else button.removeAttribute('aria-disabled');
      });
      ['board-undo-btn', 'board-redo-btn', 'board-grid-toggle', 'board-snap-toggle',
        'board-import-memo-btn', 'board-import-material-btn', 'board-upload-btn'].forEach((id) => {
        const button = document.getElementById(id);
        if (!button) return;
        if (!button.dataset.editTitle) button.dataset.editTitle = button.title || '';
        button.disabled = !state.canEdit;
        button.setAttribute('aria-disabled', String(!state.canEdit));
        button.title = state.canEdit ? button.dataset.editTitle : 'Доска доступна только для просмотра';
      });
      if (!state.canEdit && !['select', 'pan'].includes(state.tool)) updateTool('select');
      $('#board-permission-label').textContent = state.canEdit ? (state.role === 'teacher' ? 'Преподаватель управляет доской' : 'Редактирование разрешено') : 'Только просмотр';
      if (trainerOsConfig.room_mode) {
        document.querySelectorAll('#board-dock [id^="dock-icon-"]').forEach((icon) => {
          const windowId = icon.id.slice('dock-icon-'.length);
          const locked = !canUserInteractWindow(windowId);
          if (!icon.dataset.originalTitle) icon.dataset.originalTitle = icon.title || icon.getAttribute('aria-label') || '';
          icon.classList.toggle('is-lesson-locked', locked);
          icon.setAttribute('aria-disabled', String(locked));
          icon.title = locked ? 'Окном управляет другой участник урока' : icon.dataset.originalTitle;
        });
      }
    }

    function renderControlMenu() {
      const control = controlState();
      const wrap = $('#board-control-wrap');
      if (wrap) wrap.classList.toggle('hidden', !state.canPresent);
      const lockBoard = $('#board-control-lock-board');
      const studentEditing = $('#board-control-student-editing');
      const lockPage = $('#board-control-lock-page');
      const mode = $('#board-control-mode');
      const windows = $('#board-control-windows');
      const modeSwitch = $('#board-control-mode-switch');
      const pages = $('#board-control-pages');
      const frames = $('#board-control-frames');
      const codeSync = $('#board-control-code-sync');
      const studentCodeEditing = $('#board-control-student-code-editing');
      const liveStrokes = $('#board-control-live-strokes');
      const cursors = $('#board-control-cursors');
      const autoTerminal = $('#board-control-auto-terminal');
      if (mode) mode.value = control.mode || 'hybrid';
      if (lockBoard) lockBoard.checked = Boolean(control.board_locked);
      if (studentEditing) studentEditing.checked = Boolean(control.student_editing);
      if (lockPage) lockPage.checked = (control.locked_page_ids || []).includes(state.currentPageId);
      if (windows) windows.checked = Boolean(control.teacher_controls_windows);
      if (modeSwitch) modeSwitch.checked = Boolean(control.teacher_controls_mode);
      if (pages) pages.checked = Boolean(control.teacher_controls_pages);
      if (frames) frames.checked = Boolean(control.teacher_controls_frames);
      if (codeSync) codeSync.checked = control.code_sync !== false;
      if (studentCodeEditing) studentCodeEditing.checked = control.student_code_editing === true;
      if (liveStrokes) liveStrokes.checked = control.live_strokes !== false;
      if (cursors) cursors.checked = control.cursor_sync !== false;
      if (autoTerminal) autoTerminal.checked = Boolean(control.auto_open_terminal_on_run);
      $('#board-control-btn')?.classList.toggle('is-active', Boolean(control.board_locked || control.student_editing || control.mode === 'guided'));
    }

    function commitControl(controlPatch) {
      if (!state.canPresent) return;
      if (controlPatch.freeze_student !== undefined) {
        state.freeze_student = Boolean(controlPatch.freeze_student);
        sendRoomUi({ kind: controlPatch.freeze_student ? 'freeze_student' : 'free_mode' });
        renderCodePermission();
      }
      commit({ type: 'control.update', control: { ...controlState(), ...controlPatch } });
    }

    function renderPresentationControls() {
      const presentation = state.document?.presentation || {};
      const present = $('#board-present-btn');
      const follow = $('#board-follow-btn');
      if (present) {
        present.classList.toggle('hidden', !state.canPresent);
        present.querySelector('span').textContent = presentation.mode === 'present' ? 'Завершить показ' : 'Показать ученикам';
        present.setAttribute('aria-pressed', String(presentation.mode === 'present'));
      }
      const viewportBtn = $('#board-student-viewport-btn');
      if (viewportBtn) {
        viewportBtn.classList.toggle('hidden', !state.canPresent);
        viewportBtn.classList.toggle('is-active', Boolean(state.showStudentViewportOutline));
        viewportBtn.setAttribute('aria-pressed', String(Boolean(state.showStudentViewportOutline)));
      }
      if (follow) {
        follow.classList.toggle('hidden', state.canPresent);
        const following = !state.canPresent && shouldFollowTeacherPage() && !state.followPaused;
        follow.classList.toggle('is-active', following);
        follow.setAttribute('aria-pressed', String(following));
      }
      const banner = $('#board-presentation-banner');
      const label = $('#board-presentation-label');
      const rejoin = $('#board-rejoin-follow');
      const exit = $('#board-exit-present');
      const showing = presentation.mode === 'present';
      banner?.classList.toggle('hidden', !showing);
      label && (label.textContent = state.canPresent ? 'Вы показываете урок' : (state.followPaused ? 'Следование приостановлено' : (shouldFollowTeacherPage() ? 'Следую за преподавателем' : 'Свободная навигация')));
      rejoin?.classList.toggle('hidden', state.canPresent || !state.followPaused);
      exit?.classList.toggle('hidden', !state.canPresent);
      renderControlMenu();
      renderPermissionUi();
      renderCodePermission();
      if (!state.canPresent && shouldFollowTeacherPage() && !state.followPaused && presentation.camera) {
        state.panX = Number(presentation.camera.pan_x) || 0;
        state.panY = Number(presentation.camera.pan_y) || 0;
        state.scale = Math.min(2.5, Math.max(.35, Number(presentation.camera.scale) || 1));
        renderTransform();
      }
    }

    function screenPoint(point) {
      return {
        x: Number(point?.x || 0) * state.scale + state.panX,
        y: Number(point?.y || 0) * state.scale + state.panY,
      };
    }

    function renderRemotePointer(payload) {
      if (trainerOsConfig.room_mode) return; // Disable permanent remote cursor overlays in lesson room
      const pointer = payload?.pointer;
      const layer = $('#board-cursor-layer');
      if (!layer || !pointer) return;
      const screen = screenPoint(pointer);
      const id = `remote-pointer-${payload.user_id}`;
      let cursor = document.getElementById(id);
      if (!cursor) {
        cursor = document.createElement('div');
        cursor.id = id;
        cursor.className = 'board-remote-pointer';
        layer.appendChild(cursor);
      }
      cursor.dataset.label = payload.name || 'Участник';
      cursor.style.setProperty('--pointer-color', payload.color || '#4f46e5');
      const previous = state.remotePointers[payload.user_id];
      state.remotePointers[payload.user_id] = {
        x: Number(pointer.x) || 0,
        y: Number(pointer.y) || 0,
        screenX: Number.isFinite(previous?.screenX) ? previous.screenX : screen.x,
        screenY: Number.isFinite(previous?.screenY) ? previous.screenY : screen.y,
      };
      cursor.style.left = `${state.remotePointers[payload.user_id].screenX}px`;
      cursor.style.top = `${state.remotePointers[payload.user_id].screenY}px`;
      animateRemotePointers();
      clearTimeout(state.remotePointerTimers[payload.user_id]);
      state.remotePointerTimers[payload.user_id] = setTimeout(() => {
        delete state.remotePointers[payload.user_id];
        cursor.remove();
      }, 1200);
    }

    function getLaserLayer() {
      let layer = document.getElementById('lesson-os-top-laser-layer');
      if (!layer) {
        const arena = document.getElementById('trainer-arena-view');
        if (arena) {
          layer = document.createElement('div');
          layer.id = 'lesson-os-top-laser-layer';
          layer.className = 'lesson-os-top-laser-layer';
          arena.appendChild(layer);
        } else {
          layer = $('#board-cursor-layer');
        }
      }
      return layer;
    }

    function positionLaserElement(laser, screen) {
      const topLayer = document.getElementById('lesson-os-top-laser-layer');
      if (topLayer && laser.parentElement === topLayer) {
        const arenaRect = topLayer.getBoundingClientRect();
        const vpRect = viewport()?.getBoundingClientRect() || arenaRect;
        laser.style.left = `${(vpRect.left - arenaRect.left) + screen.x}px`;
        laser.style.top = `${(vpRect.top - arenaRect.top) + screen.y}px`;
      } else {
        laser.style.left = `${screen.x}px`;
        laser.style.top = `${screen.y}px`;
      }
    }

    function renderRemoteLaser(payload) {
      if (trainerOsConfig.room_mode) return; // Handled directly by BooCanvasOverlay in lesson room
      const pointer = payload?.pointer;
      const layer = getLaserLayer();
      if (!layer || !pointer) return;
      const screen = screenPoint(pointer);
      const id = `remote-laser-${payload.user_id}`;
      let laser = document.getElementById(id);
      if (!laser) {
        laser = document.createElement('div');
        laser.id = id;
        laser.className = 'board-remote-laser';
        layer.appendChild(laser);
      }
      const color = payload.color || '#8b5cf6';
      const size = Number(payload.width || payload.size) || 16;
      laser.style.background = color;
      laser.style.boxShadow = `0 0 16px ${color}, 0 0 32px ${color}`;
      laser.style.width = `${size}px`;
      laser.style.height = `${size}px`;
      state.remoteLasers[payload.user_id] = { x: Number(pointer.x) || 0, y: Number(pointer.y) || 0 };
      positionLaserElement(laser, screen);
      laser.style.opacity = '1';
      clearTimeout(state.remoteLaserTimers[payload.user_id]);
      state.remoteLaserTimers[payload.user_id] = setTimeout(() => {
        delete state.remoteLasers[payload.user_id];
        laser.style.opacity = '0';
        setTimeout(() => laser.remove(), 180);
      }, 850);
    }

    // ----------------------------------------------------------------------
    // STUDENT VIEWPORT OUTLINE (Контур видимости ученика на доске)
    // ----------------------------------------------------------------------
    let studentViewportTimer = null;
    let lastStudentViewportSentAt = 0;
    const studentViewportClientId = window.crypto?.randomUUID?.() || `desktop-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const studentViewportClientStartedAt = Date.now();
    let studentViewportSequence = 0;
    const remoteStudentViewportSequences = new Map();

    try {
      const savedVp = localStorage.getItem(`boostudy_show_student_viewport_${lessonId}`);
      state.showStudentViewportOutline = savedVp === null ? true : savedVp === 'true';
    } catch (_) {
      state.showStudentViewportOutline = true;
    }

    function sendStudentViewport(immediate = false) {
      if (state.role !== 'student' || !state.socket) return;
      if (window.BooStudyPocketOS && window.BooStudyPocketOS.active) {
        window.BooStudyPocketOS.reportMobileViewport(immediate);
        return;
      }
      const doSend = () => {
        studentViewportTimer = null;
        lastStudentViewportSentAt = performance.now();
        const vp = viewport();
        if (!vp) return;
        const isPocketMobile = Boolean(window.BooStudyPocketOS?.active);
        const isBoardMode = $('#trainer-arena-view')?.classList.contains('room-board-mode');
        const mode = isPocketMobile ? (window.BooStudyPocketOS.currentFocus || 'board') : (isBoardMode ? 'board' : 'code');

        let worldX, worldY, worldW, worldH;
        if (window.BooCanvasOverlay?.getViewportWorldBounds) {
          const bounds = window.BooCanvasOverlay.getViewportWorldBounds();
          worldX = bounds.worldX;
          worldY = bounds.worldY;
          worldW = bounds.worldW;
          worldH = bounds.worldH;
        } else {
          const currentScale = state.scale || 1.0;
          worldX = (0 - vp.clientWidth / 2 - state.panX) / currentScale + vp.clientWidth / 2;
          worldY = (0 - vp.clientHeight / 2 - state.panY) / currentScale + vp.clientHeight / 2;
          worldW = vp.clientWidth / currentScale;
          worldH = vp.clientHeight / currentScale;
        }

        const isMobileDevice = navigator.userAgentData?.mobile === true || /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent);
        const hasTouchInput = navigator.maxTouchPoints > 0 || window.matchMedia?.('(pointer: coarse)').matches;

        emitRealtime('whiteboard_viewport', {
          lesson_id: lessonId,
          page_id: state.currentPageId,
          mode: mode,
          interface_mode: isPocketMobile ? 'pocket' : 'desktop',
          device_type: isMobileDevice ? 'mobile' : 'desktop',
          input_type: hasTouchInput ? 'touch' : 'pointer',
          is_mobile: isMobileDevice,
          device: isPocketMobile ? 'pocket_os' : (isMobileDevice ? 'mobile_browser' : 'desktop_browser'),
          client_id: studentViewportClientId,
          client_started_at: studentViewportClientStartedAt,
          sequence: ++studentViewportSequence,
          world_x: worldX,
          world_y: worldY,
          world_w: worldW,
          world_h: worldH,
        });
      };

      if (immediate) {
        if (studentViewportTimer) clearTimeout(studentViewportTimer);
        studentViewportTimer = null;
        doSend();
      } else if (studentViewportTimer === null) {
        const wait = Math.max(0, 100 - (performance.now() - lastStudentViewportSentAt));
        studentViewportTimer = setTimeout(doSend, wait);
      }
    }

    function toggleStudentViewportOutline(forceState) {
      if (typeof forceState === 'boolean') {
        state.showStudentViewportOutline = forceState;
      } else {
        state.showStudentViewportOutline = !state.showStudentViewportOutline;
      }
      try {
        localStorage.setItem(`boostudy_show_student_viewport_${lessonId}`, String(state.showStudentViewportOutline));
      } catch (_) {}

      const active = Boolean(state.showStudentViewportOutline);

      // Top system bar button
      const topBtn = document.getElementById('lesson-os-student-viewport-toggle');
      if (topBtn) {
        topBtn.classList.toggle('is-active', active);
        topBtn.setAttribute('aria-pressed', String(active));
      }

      // Control popover checkbox
      const controlChk = document.getElementById('control-show-student-viewport');
      if (controlChk) {
        controlChk.checked = active;
      }

      // Zoom island button
      const zoomBtn = document.getElementById('boo-tb-student-viewport-btn');
      if (zoomBtn) {
        zoomBtn.classList.toggle('is-active', active);
        zoomBtn.setAttribute('aria-pressed', String(active));
      }

      // More tools menu item
      const moreItem = document.querySelector('.boo-canvas-more-menu [data-tool-id="student_viewport"]');
      if (moreItem) {
        moreItem.classList.toggle('active', active);
        const kbd = moreItem.querySelector('.boo-more-kbd');
        if (kbd) {
          kbd.textContent = active ? 'ВКЛ' : 'ВЫКЛ';
          kbd.style.color = active ? '#4f46e5' : '';
          kbd.style.borderColor = active ? '#c7d2fe' : '';
          kbd.style.backgroundColor = active ? '#eef2ff' : '';
        }
      }

      // Legacy command bar button
      const btn = document.getElementById('board-student-viewport-btn');
      if (btn) {
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', String(active));
      }

      renderStudentViewportIndicators();
      return state.showStudentViewportOutline;
    }
    window.toggleStudentViewportOutline = toggleStudentViewportOutline;
    window.isStudentViewportActive = () => Boolean(state.showStudentViewportOutline);

    function handleRemoteStudentViewport(payload) {
      if (!payload || Number(payload.lesson_id) !== Number(lessonId)) return;
      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      const isTeacher = state.role === 'teacher' || state.canPresent || trainerOsConfig.is_studio_teacher;
      if (!isTeacher) return;

      const userId = String(payload.user_id || 'student');
      const clientId = String(payload.client_id || 'legacy');
      const sequence = Number(payload.sequence) || 0;
      const startedAt = Number(payload.client_started_at) || 0;
      const previous = remoteStudentViewportSequences.get(userId);
      if (previous && clientId === previous.clientId && sequence > 0 && sequence <= previous.sequence) return;
      if (previous && clientId === 'legacy' && previous.clientId !== 'legacy') return;
      if (previous && clientId !== previous.clientId && startedAt > 0 && previous.startedAt > startedAt) return;
      if (sequence > 0) remoteStudentViewportSequences.set(userId, { clientId, sequence, startedAt });
      state.remoteStudentViewports[userId] = payload;
      renderStudentViewportIndicators();
    }

    const studentViewportMotion = new Map();
    let studentViewportMotionRaf = null;
    let studentViewportMotionLastAt = 0;

    function startStudentViewportMotionLoop() {
      if (studentViewportMotionRaf) return;
      studentViewportMotionLastAt = performance.now();
      const step = (now) => {
        const dt = Math.min(0.05, Math.max(0.001, (now - studentViewportMotionLastAt) / 1000));
        studentViewportMotionLastAt = now;
        const alpha = 1 - Math.exp(-20 * dt);
        let anyActive = false;
        studentViewportMotion.forEach((m, userId) => {
          const box = document.getElementById(`student-viewport-${userId}`);
          if (!box || !box.isConnected) {
            studentViewportMotion.delete(userId);
            return;
          }
          const dx = m.tx - m.cx;
          const dy = m.ty - m.cy;
          const dw = m.tw - m.cw;
          const dh = m.th - m.ch;
          const done = Math.abs(dx) < 0.35 && Math.abs(dy) < 0.35 && Math.abs(dw) < 0.35 && Math.abs(dh) < 0.35;
          if (done) {
            m.cx = m.tx; m.cy = m.ty; m.cw = m.tw; m.ch = m.th;
          } else {
            m.cx += dx * alpha; m.cy += dy * alpha; m.cw += dw * alpha; m.ch += dh * alpha;
            anyActive = true;
          }
          box.style.left = '0px';
          box.style.top = '0px';
          box.style.transform = `translate3d(${m.cx.toFixed(1)}px, ${m.cy.toFixed(1)}px, 0)`;
          box.style.width = `${m.cw.toFixed(1)}px`;
          box.style.height = `${m.ch.toFixed(1)}px`;
        });
        if (anyActive) {
          studentViewportMotionRaf = requestAnimationFrame(step);
        } else {
          studentViewportMotionRaf = null;
        }
      };
      studentViewportMotionRaf = requestAnimationFrame(step);
    }

    function renderStudentViewportIndicators() {
      const container = document.getElementById('board-viewport-indicators');
      if (!container) return;
      const isTeacher = state.role === 'teacher' || state.canPresent || trainerOsConfig.is_studio_teacher;
      if (!isTeacher || !state.showStudentViewportOutline) {
        container.innerHTML = '';
        container.classList.add('hidden');
        studentViewportMotion.clear();
        return;
      }
      container.classList.remove('hidden');

      const activePageId = window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId || 'page_1';
      const entries = Object.entries(state.remoteStudentViewports || {});
      if (entries.length === 0) {
        container.innerHTML = '';
        studentViewportMotion.clear();
        return;
      }

      entries.forEach(([userId, data]) => {
        const studentPage = data?.page_id ? String(data.page_id).replace(/-/g, '_') : null;
        const teacherPage = activePageId ? String(activePageId).replace(/-/g, '_') : null;
        if (!data || (studentPage && teacherPage && studentPage !== teacherPage) || !data.viewport) {
          document.getElementById(`student-viewport-${userId}`)?.remove();
          studentViewportMotion.delete(userId);
          return;
        }
        const world_x = Number(data.viewport.world_x);
        const world_y = Number(data.viewport.world_y);
        const world_w = Number(data.viewport.world_w);
        const world_h = Number(data.viewport.world_h);
        if (![world_x, world_y, world_w, world_h].every(Number.isFinite) || world_w <= 0 || world_h <= 0) {
          document.getElementById(`student-viewport-${userId}`)?.remove();
          studentViewportMotion.delete(userId);
          return;
        }
        let screenX, screenY, screenW, screenH;
        if (window.BooCanvasOverlay?.worldRectToScreen) {
          const s = window.BooCanvasOverlay.worldRectToScreen(world_x, world_y, world_w, world_h);
          screenX = s.screenX;
          screenY = s.screenY;
          screenW = s.screenW;
          screenH = s.screenH;
        } else {
          screenX = world_x * state.scale + state.panX;
          screenY = world_y * state.scale + state.panY;
          screenW = world_w * state.scale;
          screenH = world_h * state.scale;
        }
        if (![screenX, screenY, screenW, screenH].every(Number.isFinite) || screenW <= 0 || screenH <= 0) {
          document.getElementById(`student-viewport-${userId}`)?.remove();
          studentViewportMotion.delete(userId);
          return;
        }

        const elId = `student-viewport-${userId}`;
        let box = document.getElementById(elId);
        if (!box) {
          box = document.createElement('div');
          box.id = elId;
          box.className = 'board-student-viewport-box';
          container.appendChild(box);
          studentViewportMotion.delete(userId);
        }

        const color = data.color || '#4f46e5';
        const isCodeMode = data.mode === 'code';
        const isTaskMode = data.mode === 'task';
        const isMobile = data.interface_mode
          ? data.interface_mode === 'pocket'
          : data.device === 'pocket_os';
        box.classList.toggle('is-code-mode', isCodeMode);
        box.classList.toggle('is-task-mode', isTaskMode);
        box.classList.toggle('is-mobile-contour', isMobile);
        box.style.borderColor = color;
        box.style.backgroundColor = `${color}0D`;

        const existingMotion = studentViewportMotion.get(userId);
        if (!existingMotion || existingMotion.pageId !== (studentPage || teacherPage)) {
          // Instant placement on first appearance or page switch (no fly-across-screen).
          studentViewportMotion.set(userId, {
            pageId: studentPage || teacherPage,
            cx: screenX, cy: screenY, cw: screenW, ch: screenH,
            tx: screenX, ty: screenY, tw: screenW, th: screenH,
          });
          box.style.left = '0px';
          box.style.top = '0px';
          box.style.transform = `translate3d(${screenX.toFixed(1)}px, ${screenY.toFixed(1)}px, 0)`;
          box.style.width = `${screenW.toFixed(1)}px`;
          box.style.height = `${screenH.toFixed(1)}px`;
        } else {
          existingMotion.tx = screenX;
          existingMotion.ty = screenY;
          existingMotion.tw = screenW;
          existingMotion.th = screenH;
          startStudentViewportMotionLoop();
        }

        let badge = box.querySelector('.board-student-viewport-badge');
        if (!badge) {
          badge = document.createElement('div');
          badge.className = 'board-student-viewport-badge';
          box.appendChild(badge);
        }

        badge.style.backgroundColor = '#ffffff';
        badge.style.borderColor = color;
        badge.style.color = color;

        const name = escapeHtml(data.name || 'Ученик');
        const mobileBadge = isMobile
          ? `<span class="pocket-contour-tag"><i class="ph-bold ph-device-mobile"></i> Pocket</span>`
          : '';
        let modeBadge = '';
        if (isCodeMode) {
          const isTermOpen = Boolean(data.terminal_open);
          modeBadge = isTermOpen
            ? `<span class="board-student-viewport-status-tag is-term-open" data-terminal-status="open"><i class="ph-bold ph-terminal-window"></i> Код · Консоль открыта</span>`
            : `<span class="board-student-viewport-status-tag is-term-closed" data-terminal-status="closed"><i class="ph-bold ph-code"></i> Код · Консоль закрыта</span>`;
        } else if (isTaskMode) {
          modeBadge = `<span class="board-student-viewport-status-tag is-task-mode"><i class="ph-bold ph-check-square-offset"></i> В задании</span>`;
        } else {
          modeBadge = `<span class="board-student-viewport-status-tag is-board-mode"><i class="ph-bold ph-chalkboard-simple"></i> На доске</span>`;
        }

        badge.innerHTML = `
          <div class="board-student-viewport-badge-row">
            <i class="ph-bold ${isMobile ? 'ph-device-mobile' : 'ph-eye'}"></i>
            <span>${name}</span>
            ${mobileBadge}
            ${modeBadge}
          </div>
          <div class="board-student-viewport-actions">
            <button type="button" class="board-student-viewport-jump-btn board-student-action-btn" title="Переместить камеру к контуру ученика" onclick="window.focusOnStudentViewport?.('${userId}')">
              <i class="ph-bold ph-crosshair"></i><span>К контуру</span>
            </button>
            <button type="button" class="board-student-action-btn is-primary" title="Показать текущую область ученику" onclick="window.teacherShowHere?.('${userId}')">
              <i class="ph-bold ph-broadcast"></i><span>Показать здесь</span>
            </button>
            <div class="board-student-suggest-dropdown">
              <button type="button" class="board-student-action-btn board-student-suggest-trigger" onclick="event.stopPropagation(); this.nextElementSibling.classList.toggle('hidden')">
                <i class="ph-bold ph-lightbulb"></i><span>Фокус ▾</span>
              </button>
              <div class="board-student-suggest-menu hidden" onclick="event.stopPropagation()">
                <button type="button" onclick="window.sendFocusSuggestion?.('board', '${userId}'); this.parentElement.classList.add('hidden');">Доска</button>
                <button type="button" onclick="window.sendFocusSuggestion?.('code', '${userId}'); this.parentElement.classList.add('hidden');">Код</button>
                <button type="button" onclick="window.sendFocusSuggestion?.('task', '${userId}'); this.parentElement.classList.add('hidden');">Задание</button>
              </div>
            </div>
          </div>
        `;
      });
    }

    function focusOnStudentViewport(userId) {
      const data = userId ? state.remoteStudentViewports?.[userId] : Object.values(state.remoteStudentViewports || {})[0];
      if (!data || !data.viewport) return false;
      const activePageId = window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId || 'page_1';
      if (data.page_id && String(data.page_id).replace(/-/g, '_') !== String(activePageId).replace(/-/g, '_')) return false;
      const vp = viewport();
      if (!vp) return false;

      const { world_x, world_y, world_w, world_h } = data.viewport;
      const centerX = world_x + world_w / 2;
      const centerY = world_y + world_h / 2;

      if (window.BooCanvasOverlay?.getViewportWorldBounds && window.BooCanvasOverlay?.setCamera) {
        const bounds = window.BooCanvasOverlay.getViewportWorldBounds();
        const curScale = bounds.viewScale || 1.0;
        const targetOffsetX = -(centerX - bounds.width / 2) * curScale;
        const targetOffsetY = -(centerY - bounds.height / 2) * curScale;
        window.BooCanvasOverlay.setCamera(targetOffsetX, targetOffsetY, curScale, false);
      } else {
        state.panX = vp.clientWidth / 2 - centerX * state.scale;
        state.panY = vp.clientHeight / 2 - centerY * state.scale;
        renderTransform();
      }
      return true;
    }
    window.focusOnStudentViewport = focusOnStudentViewport;

    function teacherShowHere(targetUserId) {
      const isTeacher = state.role === 'teacher' || state.canPresent || trainerOsConfig.is_studio_teacher;
      if (!state.socket || !isTeacher) return;

      let worldX = 0, worldY = 0, worldW = 600, worldH = 600;
      if (window.BooCanvasOverlay?.getViewportWorldBounds) {
        const bounds = window.BooCanvasOverlay.getViewportWorldBounds();
        const curPid = window.BooCanvasOverlay.getActivePageId?.() || state.currentPageId || 'page_1';
        const allStrokes = (window.BooCanvasOverlay.getStrokes?.() || []).filter(s => !s.page_id || s.page_id === curPid);
        const selIds = new Set(window.BooCanvasOverlay.getSelectedIds?.() || []);

        let targetStrokes = [];
        if (selIds.size > 0) {
          targetStrokes = allStrokes.filter(s => selIds.has(s.id));
        } else if (allStrokes.length > 0) {
          // Focus on strokes that fall inside the teacher's visible viewport
          targetStrokes = allStrokes.filter(s => {
            if (!s.points || s.points.length === 0) return false;
            return s.points.some(p => p.x >= bounds.worldX && p.x <= bounds.worldX + bounds.worldW &&
                                      p.y >= bounds.worldY && p.y <= bounds.worldY + bounds.worldH);
          });
        }

        if (targetStrokes.length > 0) {
          let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
          targetStrokes.forEach(s => {
            (s.points || []).forEach(p => {
              if (p.x < minX) minX = p.x;
              if (p.x > maxX) maxX = p.x;
              if (p.y < minY) minY = p.y;
              if (p.y > maxY) maxY = p.y;
            });
          });
          if (Number.isFinite(minX) && Number.isFinite(maxX)) {
            const pad = 40;
            worldX = Math.round(minX - pad);
            worldY = Math.round(minY - pad);
            worldW = Math.max(120, Math.round(maxX - minX + pad * 2));
            worldH = Math.max(120, Math.round(maxY - minY + pad * 2));
          } else {
            worldX = bounds.worldX + bounds.worldW * 0.2;
            worldY = bounds.worldY + bounds.worldH * 0.15;
            worldW = bounds.worldW * 0.6;
            worldH = bounds.worldH * 0.7;
          }
        } else {
          // Central focal area of teacher's screen
          const centerX = bounds.worldX + bounds.worldW / 2;
          const centerY = bounds.worldY + bounds.worldH / 2;
          const focalW = Math.min(bounds.worldW, 600);
          const focalH = Math.min(bounds.worldH, 700);
          worldX = Math.round(centerX - focalW / 2);
          worldY = Math.round(centerY - focalH / 2);
          worldW = Math.round(focalW);
          worldH = Math.round(focalH);
        }
      } else {
        const currentScale = state.scale || 1.0;
        const vp = viewport();
        worldX = (0 - state.panX) / currentScale;
        worldY = (0 - state.panY) / currentScale;
        worldW = (vp?.clientWidth || 800) / currentScale;
        worldH = (vp?.clientHeight || 600) / currentScale;
      }

      const payload = {
        lesson_id: lessonId,
        page_id: state.currentPageId || 'page_1',
        world_x: worldX,
        world_y: worldY,
        world_w: worldW,
        world_h: worldH,
      };
      if (targetUserId) {
        payload.target_user_id = targetUserId;
      }

      emitRealtime('whiteboard_show_here', payload);

      const btn = document.getElementById('btn-teacher-show-here');
      if (btn) {
        const originalHtml = btn.innerHTML;
        btn.innerHTML = '<i class="ph-bold ph-check text-emerald-400"></i><span class="text-emerald-400">Отправлено</span>';
        setTimeout(() => { btn.innerHTML = originalHtml; }, 1800);
      }
    }
    window.teacherShowHere = teacherShowHere;

    window._pendingFocusSuggestions = window._pendingFocusSuggestions || new Map();

    function sendFocusSuggestion(targetFocus, targetUserId) {
      if (!['board', 'code', 'task'].includes(targetFocus)) return;
      const ctrl = controlState();
      const isForced = Boolean(ctrl.teacher_controls_focus);
      const cmdId = 'cmd_' + Date.now() + '_' + Math.random().toString(36).substring(2, 7);
      const payload = {
        kind: isForced ? 'set_focus' : 'focus_suggestion',
        target_focus: targetFocus,
        command_id: cmdId,
        created_at: Date.now(),
      };
      if (targetUserId) {
        payload.target_user_id = targetUserId;
      }
      sendRoomUi(payload);

      // In suggest mode, set up limited bounded retry (up to 2 retries, 1500ms intervals) until ACK
      if (!isForced) {
        let attempts = 1;
        const retryTimer = setInterval(() => {
          if (!window._pendingFocusSuggestions?.has(cmdId)) {
            clearInterval(retryTimer);
            return;
          }
          if (attempts >= 3) {
            clearInterval(retryTimer);
            window._pendingFocusSuggestions?.delete(cmdId);
            return;
          }
          attempts++;
          sendRoomUi({ ...payload, retry_attempt: attempts });
        }, 1500);
        window._pendingFocusSuggestions.set(cmdId, retryTimer);
      }

      const names = { board: 'доску', code: 'редактор кода', task: 'задание' };
      if (typeof showSystemNotice === 'function') {
        const actionText = isForced ? `Ученик переключён на ${names[targetFocus] || targetFocus}` : `Ученику предложено открыть ${names[targetFocus] || targetFocus}`;
        showSystemNotice(actionText);
      }
    }
    window.sendFocusSuggestion = sendFocusSuggestion;

    function canStudentMode() {
      if (state.role !== 'student') return true;
      const control = controlState();
      return control.mode !== 'guided' && !control.teacher_controls_mode;
    }

    function canStudentWindow(windowId) {
      if (trainerOsConfig.homework_mode) return true;
      if (state.role !== 'student') return true;
      const control = controlState();
      if (control.windows_sync === false || control.windows_mode === 'independent') return true;
      const allowed = Array.isArray(control.windows_allowed) ? control.windows_allowed : [
        'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
      ];
      return allowed.includes(windowId);
    }

    function sendRoomUi(payload) {
      if (!state.socket || !payload?.kind) return;
      const control = controlState();
      const isTeacher = Boolean(trainerOsConfig.is_studio_teacher || state.role === 'teacher' || trainerOsConfig.room_role === 'teacher' || state.canPresent);
      const winMode = control.windows_mode || (control.windows_sync === false ? 'independent' : 'teacher');
      const isCodeKind = ['run', 'run_start', 'terminal_output', 'terminal_tab', 'terminal_scroll', 'terminal_selection', 'turtle_viewport_state'].includes(payload.kind);
      const isTerminalPresence = ['terminal_scroll', 'terminal_selection'].includes(payload.kind);
      const isSharedSelection = payload.kind === 'text_selection';
      const isWindowKind = ['window', 'window_layout', 'window_order'].includes(payload.kind);
      const isWorkspaceKind = payload.kind === 'workspace';
      const isTracerKind = typeof payload.kind === 'string' && payload.kind.startsWith('tracer_');
      const isOrbitKind = typeof payload.kind === 'string' && payload.kind.startsWith('orbit_');
      const isTeacherMasterKind = ['teacher_stamp', 'teacher_hint', 'teacher_answer_vis', 'task_switch', 'focus_board', 'freeze_student', 'free_mode', 'focus_suggestion', 'set_focus', 'terminal_close', 'notes_preview_request', 'window_presence_request'].includes(payload.kind);

      if (payload.kind === 'focus_suggestion_ack') {
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }
      if (isOrbitKind) {
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }
      if (isTeacherMasterKind) {
        if (!isTeacher) return;
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }
      if (isTracerKind) {
        if (!isTeacher && control.freeze_student) return;
        const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, page_id: payload.page_id || currentPid, ...payload });
        return;
      }

      if (payload.window_id && isPrivateWindow(payload.window_id)) return;

      if (isTerminalPresence) {
        if (!isTeacher && control.freeze_student) return;
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }
      if (isSharedSelection) {
        if (!isTeacher && control.freeze_student) return;
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }

      if (isWorkspaceKind) {
        if (control.workspace_sync === false && !isTeacher) return;
        state.socket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
        return;
      }

      if (isWindowKind) {
        if (winMode === 'independent') return;
        if (winMode === 'teacher' && !isTeacher) return;
        if (winMode === 'student' && isTeacher) return;
      }

      if (!isTeacher && !state.canPresent) {
        if (isCodeKind && control.student_code_editing !== true) return;
        if (!isCodeKind && !isWindowKind && payload.window_id !== 'tracer-window') return;
      }
      const allowedWindows = Array.isArray(control.windows_allowed) ? control.windows_allowed : [
        'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
      ];
      if (payload.kind === 'window') {
        if (payload.window_id !== 'tracer-window' && !allowedWindows.includes(payload.window_id)) return;
      }
      if (payload.kind === 'window_layout' || payload.kind === 'window_order') {
        if (payload.window_id !== 'tracer-window' && control.window_positions_sync === false) return;
        if (payload.window_id !== 'tracer-window' && !allowedWindows.includes(payload.window_id)) return;
      }
      if (payload.kind === 'mode' && !_teacherControlEnabled(control, 'teacher_controls_mode')) return;
      // A program run and its result are shared even when manual window control is teacher-only.
      if (payload.kind === 'terminal_tab' && control.terminal_sync === false) return;
      const isTransientWindow = payload.kind === 'window_layout' && (payload.transient === true || payload.phase === 'move' || payload.phase === 'resize');
      const targetSocket = (isTransientWindow && state.socket.volatile) ? state.socket.volatile : state.socket;
      targetSocket.emit('lesson_room_ui', { lesson_id: lessonId, ...payload });
    }

    let notesRemoteSelection = null;
    let notesLastSelectionKey = '';
    let notesSelectionTimer = null;
    let notesSelectionSentAt = 0;
    let notesSelectionSeq = 0;
    const notesSelectionClientId = window.crypto?.randomUUID?.() || `notes-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

    function clearNotesRemoteHighlight() {
      document.getElementById('notes-remote-highlight-overlay')?.classList.add('hidden');
    }

    function renderNotesRemoteHighlight(field, selection) {
      const overlay = document.getElementById('notes-remote-highlight-overlay');
      const content = document.getElementById('notes-remote-highlight-content');
      if (!overlay || !content || !selection?.quote) { clearNotesRemoteHighlight(); return; }
      const text = field.value;
      const quote = selection.quote;
      let start = Number(selection.start);
      let end = Number(selection.end);
      if (!Number.isInteger(start) || !Number.isInteger(end) || text.slice(start, end) !== quote) {
        start = -1;
        let offset = -1;
        while ((offset = text.indexOf(quote, offset + 1)) !== -1) {
          if (selection.prefix && !text.slice(Math.max(0, offset - selection.prefix.length), offset).endsWith(selection.prefix)) continue;
          if (selection.suffix && !text.slice(offset + quote.length).startsWith(selection.suffix)) continue;
          start = offset;
          break;
        }
        end = start < 0 ? -1 : start + quote.length;
      }
      if (start < 0 || end <= start) { clearNotesRemoteHighlight(); return; }
      const mark = document.createElement('mark');
      mark.textContent = quote;
      content.replaceChildren(document.createTextNode(text.slice(0, start)), mark, document.createTextNode(text.slice(end)));
      overlay.classList.remove('hidden');
      overlay.scrollTop = field.scrollTop;
      if (!field.dataset.remoteHighlightBound) {
        field.dataset.remoteHighlightBound = 'true';
        field.addEventListener('scroll', () => { overlay.scrollTop = field.scrollTop; });
      }
    }
    function applyNotesRemoteSelection(payload) {
      if (payload.clear) {
        if (!notesRemoteSelection || !payload.sender_id || String(payload.sender_id) === String(notesRemoteSelection.sender_id)) {
          notesRemoteSelection = null;
          clearNotesRemoteHighlight();
        }
        return;
      }
      notesRemoteSelection = payload;
      const field = document.getElementById('notes-textarea');
      if (!field) return;
      renderNotesRemoteHighlight(field, payload);
    }

    function publishNotesSelection() {
      const field = document.getElementById('notes-textarea');
      if (!field) return;
      const start = field.selectionStart;
      const end = field.selectionEnd;
      const quote = field.value.slice(start, end);
      if (start === end || !quote.trim() || quote.length > 2000) {
        if (notesLastSelectionKey) {
          notesLastSelectionKey = '';
          sendRoomUi({ kind: 'text_selection', surface: 'notes', clear: true, client_id: notesSelectionClientId, seq: ++notesSelectionSeq });
        }
        return;
      }
      const key = `${start}:${quote}`;
      if (key === notesLastSelectionKey) return;
      notesLastSelectionKey = key;
      sendRoomUi({
        kind: 'text_selection', surface: 'notes', client_id: notesSelectionClientId,
        seq: ++notesSelectionSeq, start, end, quote,
        prefix: field.value.slice(Math.max(0, start - 64), start),
        suffix: field.value.slice(end, end + 64),
      });
    }

    function queueNotesSelection() {
      if (notesSelectionTimer) return;
      const wait = Math.max(0, 36 - (performance.now() - notesSelectionSentAt));
      notesSelectionTimer = setTimeout(() => {
        notesSelectionTimer = null;
        publishNotesSelection();
        notesSelectionSentAt = performance.now();
      }, wait);
    }

    const notesField = document.getElementById('notes-textarea');
    let notesSelectionDragging = false;
    notesField?.addEventListener('select', queueNotesSelection);
    notesField?.addEventListener('selectionchange', queueNotesSelection);
    notesField?.addEventListener('pointerdown', event => {
      notesSelectionDragging = event.button === 0 && event.isPrimary !== false;
    }, { passive: true });
    document.addEventListener('pointermove', () => {
      if (notesSelectionDragging) queueNotesSelection();
    }, { passive: true });
    document.addEventListener('pointerup', () => {
      if (!notesSelectionDragging) return;
      notesSelectionDragging = false;
      queueNotesSelection();
    }, { passive: true });
    document.addEventListener('pointercancel', () => { notesSelectionDragging = false; }, { passive: true });
    window.addEventListener('blur', () => { notesSelectionDragging = false; });
    notesField?.addEventListener('keyup', queueNotesSelection);
    notesField?.addEventListener('input', () => {
      queueNotesSelection();
      if (notesRemoteSelection) renderNotesRemoteHighlight(notesField, notesRemoteSelection);
    });
    notesField?.addEventListener('blur', () => {
      if (!notesLastSelectionKey) return;
      notesLastSelectionKey = '';
      sendRoomUi({ kind: 'text_selection', surface: 'notes', clear: true, client_id: notesSelectionClientId, seq: ++notesSelectionSeq });
    });
    window.addEventListener('boostudy:text-selection', event => {
      if (event.detail?.surface === 'notes') applyNotesRemoteSelection(event.detail);
    });

    function syncCurrentRoomUi(control = controlState()) {
      if (state.role !== 'teacher' || !state.socket) return;
      if (_teacherControlEnabled(control, 'teacher_controls_mode')) {
        const activeMode = [...document.querySelectorAll('.room-mode-button.is-active[data-room-mode]')]
          .find((button) => button.offsetParent !== null)?.dataset.roomMode;
        if (activeMode) sendRoomUi({ kind: 'mode', mode: activeMode });
      }
      if (control.windows_sync !== false) {
        const allowed = Array.isArray(control.windows_allowed) ? control.windows_allowed : [
          'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
        ];
        allowed.forEach((windowId) => {
          const windowNode = document.getElementById(windowId);
          const isOpen = Boolean(windowNode)
            && !windowNode.classList.contains('hidden')
            && windowNode.dataset.isMinimized !== 'true'
            && getComputedStyle(windowNode).display !== 'none';
          sendRoomUi({ kind: 'window', window_id: windowId, action: isOpen ? 'open' : 'minimize' });
        });
      }
    }

    function _teacherControlEnabled(control, key) {
      if (control.mode === 'guided') return true;
      if (control.mode === 'free') return false;
      return control[key] === true;
    }

    function setVfsSaveStatus(status, label) {
      const el = document.getElementById('editor-vfs-save-status');
      if (!el) return;
      if (status === 'saved') {
        el.className = 'flex items-center gap-1 font-semibold text-emerald-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-check-circle text-emerald-500"></i><span class="vfs-status-label">' + (label || 'Сохранено') + '</span>';
      } else if (status === 'synced') {
        el.className = 'flex items-center gap-1 font-semibold text-sky-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-cloud-check text-sky-500"></i><span class="vfs-status-label">' + (label || 'Синхронизировано') + '</span>';
      } else if (status === 'saving') {
        el.className = 'flex items-center gap-1 font-semibold text-indigo-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-spinner animate-spin text-indigo-500"></i><span class="vfs-status-label">' + (label || 'Сохранение...') + '</span>';
      } else if (status === 'pending') {
        el.className = 'flex items-center gap-1 font-semibold text-amber-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-clock text-amber-500"></i><span class="vfs-status-label">' + (label || 'Ожидает') + '</span>';
      } else if (status === 'offline') {
        el.className = 'flex items-center gap-1 font-semibold text-orange-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-cloud-slash text-orange-500"></i><span class="vfs-status-label">' + (label || 'Офлайн (локально)') + '</span>';
      } else if (status === 'conflict') {
        el.className = 'flex items-center gap-1 font-semibold text-rose-600 transition-colors';
        el.innerHTML = '<i class="ph-bold ph-warning-circle text-rose-500"></i><span class="vfs-status-label">' + (label || 'Конфликт') + '</span>';
      } else if (status === 'degraded') {
        el.className = 'flex items-center gap-1 font-semibold text-amber-700 transition-colors bg-amber-50 px-2 py-0.5 rounded-full border border-amber-200';
        el.innerHTML = '<i class="ph-bold ph-warning text-amber-600"></i><span class="vfs-status-label">' + (label || 'Автономный режим (деградация сети)') + '</span>';
      }

      const hwDot = document.getElementById('hw-code-save-dot');
      const hwText = document.getElementById('hw-code-save-text');
      if (hwDot && hwText) {
        if (status === 'saved' || status === 'synced') {
          hwDot.className = 'w-2 h-2 rounded-full bg-emerald-500 inline-block';
          hwText.textContent = label || 'Сохранено';
        } else if (status === 'saving') {
          hwDot.className = 'w-2 h-2 rounded-full bg-indigo-500 animate-pulse inline-block';
          hwText.textContent = label || 'Сохранение...';
        } else if (status === 'pending') {
          hwDot.className = 'w-2 h-2 rounded-full bg-amber-500 inline-block';
          hwText.textContent = label || 'Ожидает';
        } else {
          hwDot.className = 'w-2 h-2 rounded-full bg-rose-500 inline-block';
          hwText.textContent = label || 'Офлайн';
        }
      }
    }

    const dismissedCodeDraftBanners = new Set();
    function codeDraftKey(pageId, fileName = activeFileName) {
      return `lesson_${lessonId}_${pageId}_draft_${fileName || 'main.py'}`;
    }

    function findLegacyCodeBackup() {
      if (!trainerOsConfig.room_mode || !lessonId) return null;
      const uid = trainerOsConfig.user_id || state?.user_id || 'anon';
      for (const key of [`boostudy_vfs_backup_${lessonId}_${uid}`, `boostudy_vfs_backup_${lessonId}`]) {
        try {
          const raw = localStorage.getItem(key);
          if (!raw) continue;
          const backup = JSON.parse(raw);
          if (backup?.files && Object.values(backup.files).some(value => typeof value === 'string')) {
            return { key, code: typeof backup.files['main.py'] === 'string' ? backup.files['main.py'] : '' };
          }
        } catch (_) {}
      }
      return null;
    }

    const dismissedLegacyCodeBackups = new Set();
    function showLegacyCodeBackup() {
      if (document.getElementById('lesson-code-draft-banner')) return;
      const backup = findLegacyCodeBackup();
      if (!backup || dismissedLegacyCodeBackups.has(backup.key)) return;
      let banner = document.getElementById('lesson-code-legacy-banner');
      if (!banner) {
        banner = document.createElement('div');
        banner.id = 'lesson-code-legacy-banner';
        banner.className = 'lesson-code-draft-banner';
        banner.innerHTML = '<div><strong>Найдена старая копия кода</strong><span>Её страница неизвестна. Откройте копию и сохраните нужные строки вручную.</span></div><button type="button" data-action="open">Открыть</button><button type="button" data-action="dismiss" aria-label="Скрыть уведомление">✕</button>';
        document.body.appendChild(banner);
      }
      banner.querySelector('[data-action="open"]').onclick = () => openCodeDraftRecovery(null, 'main.py', backup.key);
      banner.querySelector('[data-action="dismiss"]').onclick = () => { dismissedLegacyCodeBackups.add(backup.key); banner.remove(); };
    }

    function openCodeDraftRecovery(pageId, fileName = activeFileName, legacyKey = null) {
      const key = legacyKey || codeDraftKey(pageId, fileName);
      let draft;
      try {
        const raw = localStorage.getItem(key);
        draft = legacyKey ? (JSON.parse(raw)?.files?.[fileName] || '') : raw;
      } catch (_) { return; }
      if (typeof draft !== 'string') return;
      let dialog = document.getElementById('lesson-code-draft-dialog');
      if (!dialog) {
        dialog = document.createElement('dialog');
        dialog.id = 'lesson-code-draft-dialog';
        dialog.className = 'lesson-code-draft-dialog';
        dialog.innerHTML = '<h2>Локальный черновик Python</h2><p>Серверная версия отличается. Сравните тексты и перенесите нужные строки вручную. Этот черновик хранится только в данном браузере.</p><textarea readonly aria-label="Текст локального черновика"></textarea><div class="lesson-code-draft-dialog-actions"><button type="button" data-action="copy">Скопировать</button><button type="button" data-action="download">Скачать .py</button><button type="button" data-action="download-all" hidden>Скачать всю копию</button><button type="button" data-action="discard">Удалить черновик</button><button type="button" data-action="close">Закрыть</button></div><p class="lesson-code-draft-message" role="status"></p>';
        document.body.appendChild(dialog);
        dialog.querySelector('[data-action="close"]').addEventListener('click', () => dialog.close());
        dialog.querySelector('[data-action="copy"]').addEventListener('click', async () => {
          const textarea = dialog.querySelector('textarea');
          try {
            await navigator.clipboard.writeText(textarea.value);
            dialog.querySelector('.lesson-code-draft-message').textContent = 'Черновик скопирован';
          } catch (_) {
            textarea.focus();
            textarea.select();
            dialog.querySelector('.lesson-code-draft-message').textContent = 'Выделите текст и скопируйте вручную';
          }
        });
        dialog.querySelector('[data-action="download"]').addEventListener('click', () => {
          const blob = new Blob([dialog.querySelector('textarea').value], { type: 'text/x-python;charset=utf-8' });
          const link = document.createElement('a');
          link.href = URL.createObjectURL(blob);
          link.download = `main_${String(dialog.dataset.pageId || 'page').replace(/[^a-zA-Z0-9_-]/g, '_')}_draft.py`;
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        });
        dialog.querySelector('[data-action="download-all"]').addEventListener('click', () => {
          const raw = localStorage.getItem(dialog.dataset.draftKey);
          if (!raw) return;
          const blob = new Blob([raw], { type: 'application/json;charset=utf-8' });
          const link = document.createElement('a');
          link.href = URL.createObjectURL(blob);
          link.download = `lesson_${lessonId}_legacy_backup.json`;
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        });
        dialog.querySelector('[data-action="discard"]').addEventListener('click', async () => {
          const warning = dialog.dataset.legacyKey === 'true'
            ? 'Удалить всю старую локальную копию, включая другие файлы? Сначала сохраните нужные данные.'
            : 'Удалить локальный черновик? Убедитесь, что нужные строки перенесены в редактор.';
          const ok = (window.BooLive && typeof window.BooLive.confirmDialog === 'function')
            ? await window.BooLive.confirmDialog({ title: 'Удаление черновика', message: warning, confirmText: 'Удалить', danger: true })
            : true;
          if (!ok) return;
          try { localStorage.removeItem(dialog.dataset.draftKey); } catch (_) { return; }
          if (dialog.dataset.legacyKey === 'true') {
            document.getElementById('lesson-code-legacy-banner')?.remove();
          } else {
            const currentPageId = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
            if (dialog.dataset.pageId === currentPageId) {
              showCodeDraftRecovery(currentPageId, dialog.dataset.fileName);
              setVfsSaveStatus('synced', 'Серверная версия');
            }
          }
          dialog.close();
        });
      }
      dialog.querySelector('h2').textContent = legacyKey ? 'Старая локальная копия Python' : 'Локальный черновик Python';
      dialog.querySelector('p').textContent = legacyKey
        ? 'Эта копия не привязана к странице урока. Перенесите нужные строки вручную. Если в ней были другие файлы, сохраните всю копию перед удалением.'
        : 'Серверная версия отличается. Сравните тексты и перенесите нужные строки вручную. Этот черновик хранится только в данном браузере.';
      dialog.dataset.pageId = legacyKey ? 'legacy' : pageId;
      dialog.dataset.fileName = fileName;
      dialog.dataset.draftKey = key;
      dialog.dataset.legacyKey = legacyKey ? 'true' : 'false';
      dialog.querySelector('[data-action="download-all"]').hidden = !legacyKey;
      dialog.querySelector('textarea').value = draft;
      dialog.querySelector('.lesson-code-draft-message').textContent = '';
      if (!dialog.open) dialog.showModal();
    }

    function showCodeDraftRecovery(pageId, fileName = activeFileName) {
      if (!trainerOsConfig.room_mode || !pageId) return false;
      const key = codeDraftKey(pageId, fileName);
      let draft;
      try { draft = localStorage.getItem(key); } catch (_) { return false; }
      const status = document.getElementById('editor-vfs-save-status');
      if (draft === null) {
        document.getElementById('lesson-code-draft-banner')?.remove();
        if (status) { status.removeAttribute('role'); status.removeAttribute('tabindex'); status.onclick = null; status.onkeydown = null; status.style.cursor = ''; }
        showLegacyCodeBackup();
        return false;
      }
      document.getElementById('lesson-code-legacy-banner')?.remove();
      setVfsSaveStatus('conflict', 'Черновик: открыть');
      if (status) {
        status.setAttribute('role', 'button');
        status.setAttribute('tabindex', '0');
        status.title = 'Открыть локальный черновик кода';
        status.style.cursor = 'pointer';
        status.onclick = () => openCodeDraftRecovery(pageId, fileName);
        status.onkeydown = (event) => {
          if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openCodeDraftRecovery(pageId, fileName); }
        };
      }
      if (!dismissedCodeDraftBanners.has(key)) {
        let banner = document.getElementById('lesson-code-draft-banner');
        if (!banner) {
          banner = document.createElement('div');
          banner.id = 'lesson-code-draft-banner';
          banner.className = 'lesson-code-draft-banner';
          banner.innerHTML = '<div><strong>Черновик кода сохранён</strong><span>Есть конфликт с серверной версией. Откройте черновик, чтобы сохранить ваши строки.</span></div><button type="button" data-action="open">Открыть</button><button type="button" data-action="dismiss" aria-label="Скрыть уведомление">✕</button>';
          document.body.appendChild(banner);
        }
        banner.querySelector('[data-action="open"]').onclick = () => openCodeDraftRecovery(pageId, fileName);
        banner.querySelector('[data-action="dismiss"]').onclick = () => { dismissedCodeDraftBanners.add(key); banner.remove(); };
      }
      return true;
    }

    function getVfsStashKey(lid = lessonId, pageId = null) {
      const uid = (trainerOsConfig && trainerOsConfig.user_id) ? trainerOsConfig.user_id : (state && state.user_id ? state.user_id : 'anon');
      if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) {
        const hwWs = trainerOsConfig.homework_workspace || {};
        return 'boostudy_vfs_backup_hw_' + (hwWs.submission_id || '0') + '_' + (hwWs.assignment_task_id || '0') + '_' + uid;
      }
      const scope = trainerOsConfig.room_mode
        ? '_' + String(pageId || window.BooCanvasOverlay?.getActivePageId?.() || window.activeLessonPageId || trainerOsConfig.sandbox_initial_page_id || 'page_1')
        : '';
      return 'boostudy_vfs_backup_' + lid + '_' + uid + scope;
    }

    function pruneOldVfsBackups() {
      const maxAge = 24 * 60 * 60 * 1000;
      const now = Date.now();
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const key = localStorage.key(i);
        if (key && key.startsWith('boostudy_vfs_backup_')) {
          try {
            const val = JSON.parse(localStorage.getItem(key));
            if (val && val.ts && (now - Number(val.ts)) > maxAge) {
              localStorage.removeItem(key);
            }
          } catch (_) {
            localStorage.removeItem(key);
          }
        }
      }
    }

    function saveVfsEmergencyBackup() {
      const isHw = Boolean(trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode));
      if (!isHw && (!trainerOsConfig.room_mode || !lessonId)) return;
      const uid = (trainerOsConfig && trainerOsConfig.user_id) ? trainerOsConfig.user_id : (state && state.user_id ? state.user_id : 'anon');
      const backupPageId = isHw ? null : (window.BooCanvasOverlay?.getActivePageId?.() || window.activeLessonPageId || trainerOsConfig.sandbox_initial_page_id || 'page_1');
      const backup = {
        lesson_id: isHw ? null : lessonId,
        submission_id: isHw ? (trainerOsConfig.homework_workspace && trainerOsConfig.homework_workspace.submission_id) : null,
        assignment_task_id: isHw ? (trainerOsConfig.homework_workspace && trainerOsConfig.homework_workspace.assignment_task_id) : null,
        user_id: uid,
        page_id: backupPageId,
        files: virtualFS,
        open_tabs: openTabs,
        active_file: activeFileName,
        revision: currentRevision,
        ts: Date.now()
      };
      const key = getVfsStashKey(lessonId, backupPageId);
      try {
        localStorage.setItem(key, JSON.stringify(backup));
      } catch (e) {
        pruneOldVfsBackups();
        try {
          localStorage.setItem(key, JSON.stringify(backup));
        } catch (_) {}
      }
    }

    function clearVfsEmergencyBackup(lid = lessonId, pageId = null) {
      try {
        localStorage.removeItem(getVfsStashKey(lid, pageId));
      } catch (_) {}
    }

    function handleCodeConflict(payload) {
      setVfsSaveStatus('conflict', 'Конфликт');
      console.warn('[BooStudy OS] Code conflict detected on server:', payload);
      try {
        const conflictedFile = (payload && payload.file_name) || activeFileName || 'main.py';
        const currentContent = virtualFS[conflictedFile] || '';
        const dotIdx = conflictedFile.lastIndexOf('.');
        const baseName = dotIdx !== -1 ? conflictedFile.substring(0, dotIdx) : conflictedFile;
        const ext = dotIdx !== -1 ? conflictedFile.substring(dotIdx) : '';
        let conflictName = `${baseName}.conflict_copy${ext}`;
        let counter = 1;
        while (virtualFS[conflictName] !== undefined && counter < 50) {
          conflictName = `${baseName}.conflict_copy_${counter}${ext}`;
          counter++;
        }
        virtualFS[conflictName] = currentContent;
        if (!openTabs.includes(conflictName)) {
          openTabs.push(conflictName);
        }
        renderEditorTabs();
        renderExplorerFileList();
        renderSourceControlList();

        let banner = document.getElementById('lesson-os-conflict-banner');
        if (!banner) {
          banner = document.createElement('div');
          banner.id = 'lesson-os-conflict-banner';
          document.body.appendChild(banner);
        }
        banner.className = 'fixed bottom-4 right-4 z-50 px-4 py-3 rounded-xl shadow-2xl flex items-center gap-3 backdrop-blur-md text-sm transition-all duration-300';
        banner.style.cssText = 'background:#881337;color:#ffffff;border:1px solid #fb7185;';
        banner.innerHTML = `
          <i class="ph-bold ph-warning text-lg" style="color:#fcd34d;"></i>
          <div>
            <div class="font-bold" style="color:#ffffff;">Конфликт версий</div>
            <div class="text-xs" style="color:#ffe4e6;">Серверная версия новее. Ваши изменения сохранены в <code style="background:rgba(0,0,0,0.28);color:#fde68a;padding:1px 4px;border-radius:4px;">${escapeHtml(conflictName)}</code></div>
          </div>
          <button type="button" class="ml-2 font-bold" style="color:rgba(255,255,255,0.85);" onclick="this.parentElement.remove()">✕</button>
        `;
        setTimeout(() => { try { banner.remove(); } catch(_) {} }, 10000);
      } catch (e) {
        console.error('[BooStudy OS] Error creating conflict backup file:', e);
      }
    }

    let codeSyncTimer = null;
    let codePersistTimer = null;
    let httpCodePersistInFlight = false;
    let httpCodePersistQueued = false;
    function canonicalizeLF(text) {
      if (typeof text !== 'string') return '';
      return text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    }

    const myClientId = 'cli_' + Math.random().toString(36).substring(2, 9) + '_' + Date.now().toString(36);
    let inflightCodeOp = null;
    let queuedCodeEdits = [];
    let pendingCodeOps = [];
    const deferredCodeResyncPages = new Set();
    let lastCodeOpRetryId = null;
    let lastCodeOpRetryAt = 0;
    const offlineCodeBaseByPage = {};
    const durableCodeRevisionByPage = {};
    const previousFileCode = {};
    if (typeof virtualFS === 'object' && virtualFS) {
      Object.keys(virtualFS).forEach((fname) => {
        previousFileCode[fname] = canonicalizeLF(String(virtualFS[fname] || ''));
        virtualFS[fname] = previousFileCode[fname];
      });
    }

    function diffSnapshot(before, after) {
      before = canonicalizeLF(before || '');
      after = canonicalizeLF(after || '');
      if (before === after) return [0, 0, ''];
      let prefixLen = 0;
      const limit = Math.min(before.length, after.length);
      while (prefixLen < limit && before[prefixLen] === after[prefixLen]) {
        prefixLen++;
      }
      let suffixLen = 0;
      while (
        before.length - 1 - suffixLen >= prefixLen &&
        after.length - 1 - suffixLen >= prefixLen &&
        before[before.length - 1 - suffixLen] === after[after.length - 1 - suffixLen]
      ) {
        suffixLen++;
      }
      const start = prefixLen;
      const end = Math.max(prefixLen, before.length - suffixLen);
      const inserted = after.slice(prefixLen, after.length - suffixLen);
      return [start, end, inserted];
    }

    function otTransformPosition(pos, op, isTieBreaker = false) {
      const s = Number(op.start || 0);
      const e = Number(op.end !== undefined ? op.end : s);
      const ins = canonicalizeLF(String(op.inserted || ''));
      const insLen = ins.length;
      const delta = insLen - Math.max(0, e - s);
      if (pos < s) return pos;
      if (pos > e) return Math.max(0, pos + delta);
      if (pos === s) return isTieBreaker ? s + insLen : s;
      return s + insLen;
    }

    function otTransformOp(opToTransform, concurrentOp, isTieBreaker = false) {
      const s1 = Number(opToTransform.start || 0);
      const e1 = Number(opToTransform.end !== undefined ? opToTransform.end : s1);
      const ins1 = canonicalizeLF(String(opToTransform.inserted || ''));

      const s2 = Number(concurrentOp.start || 0);
      const e2 = Number(concurrentOp.end !== undefined ? concurrentOp.end : s2);
      const ins2 = canonicalizeLF(String(concurrentOp.inserted || ''));
      const ins2Len = ins2.length;
      const del2Len = Math.max(0, e2 - s2);
      const delta2 = ins2Len - del2Len;

      // Case 1: op1 is entirely before op2
      if (e1 < s2) {
        return { start: s1, end: e1, inserted: ins1 };
      }
      if (e1 === s2) {
        if (s1 === e1 && s2 === e2) {
          if (isTieBreaker) {
            return { start: s1 + ins2Len, end: e1 + ins2Len, inserted: ins1 };
          }
          return { start: s1, end: e1, inserted: ins1 };
        }
        return { start: s1, end: e1, inserted: ins1 };
      }

      // Case 2: op1 is entirely after op2
      if (s1 > e2) {
        return { start: Math.max(0, s1 + delta2), end: Math.max(0, e1 + delta2), inserted: ins1 };
      }
      if (s1 === e2) {
        return { start: Math.max(0, s1 + delta2), end: Math.max(0, e1 + delta2), inserted: ins1 };
      }

      // Case 3: Exactly identical range
      if (s1 === s2 && e1 === e2) {
        if (isTieBreaker) {
          return { start: s1 + ins2Len, end: s1 + ins2Len, inserted: ins1 };
        }
        return { start: s1, end: s1, inserted: ins1 };
      }

      if (s1 === s2 && e1 < e2 && !isTieBreaker) {
        return { start: s1, end: s1, inserted: ins1 };
      }
      if (s1 === s2 && e1 > e2 && !isTieBreaker) {
        return { start: s1, end: e1 + delta2, inserted: ins1 + ins2 };
      }
      if (s2 < s1 && e1 <= e2) {
        return { start: s2, end: s2, inserted: '' };
      }

      // Case 4: op1 is an insertion strictly inside op2's deletion range
      if (s1 === e1 && s2 < s1 && s1 < e2) {
        return { start: s2, end: s2, inserted: '' };
      }

      // Case 5: Overlapping / boundary ranges
      let newS;
      if (s1 < s2) {
        newS = s1;
      } else if (s1 <= e2) {
        newS = s2 + ins2Len;
      } else {
        newS = Math.max(0, s1 + delta2);
      }

      let newE;
      if (e1 < s2) {
        newE = e1;
      } else if (s1 < s2 && s2 <= e1 && e1 < e2) {
        newE = s2;
      } else if (e1 <= e2) {
        newE = s2 + ins2Len;
      } else {
        newE = Math.max(0, e1 + delta2);
      }

      return {
        start: Math.min(newS, newE),
        end: Math.max(newS, newE),
        inserted: ins1
      };
    }

    window.pageCodeStore = window.pageCodeStore || {};
    let lastSwitchedLessonPageId = trainerOsConfig.room_mode ? initialRoomPageId : null;
    if (trainerOsConfig.room_mode) window.activeLessonPageId = initialRoomPageId;
    let awaitingPageCodeSnapshot = trainerOsConfig.room_mode ? initialRoomPageId : null;

    window.onLessonPageSwitch = function(prevPageId, newPageId) {
      if (!newPageId || lastSwitchedLessonPageId === newPageId) return;
      const fromPage = prevPageId || lastSwitchedLessonPageId;
      if (trainerOsConfig.room_mode && fromPage) {
        const output = document.getElementById('terminal-console-output');
        const viewport = document.getElementById('terminal-tab-output');
        terminalPageOutputs.set(fromPage, {
          html: output?.innerHTML || '',
          runId: activeTerminalRunId,
          scrollTop: viewport?.scrollTop || 0,
        });
        const next = terminalPageOutputs.get(newPageId);
        setTerminalRunContext(next?.runId || '', newPageId);
        if (output) output.innerHTML = next?.html || '<div class="text-slate-500">На этой странице ещё не запускали программу.</div>';
        if (viewport) viewport.scrollTop = next?.scrollTop || 0;
      }
      const sandboxPreviousEditor = trainerOsConfig.sandbox_mode ? getSandboxFileState() : null;
      const sandboxPreviousNotes = trainerOsConfig.sandbox_mode ? String($('#notes-textarea')?.value || '') : null;
      lastSwitchedLessonPageId = newPageId;
      awaitingPageCodeSnapshot = newPageId;
      window.activeLessonPageId = newPageId;
      if (typeof state !== 'undefined' && state) {
        state.currentPageId = newPageId;
        if (state.document) state.document.active_page_id = newPageId;
      }
      if (window.BooCanvasOverlay && typeof window.BooCanvasOverlay.switchPage === 'function' && window.BooCanvasOverlay.getActivePageId?.() !== newPageId) {
        window.BooCanvasOverlay.switchPage(newPageId, true);
      }
      console.info(`[Lesson OS] Page switch: ${fromPage} -> ${newPageId}`);

      const editor = $('#code-editor-textarea');
      const currentCode = trainerOsConfig.sandbox_mode
        ? String(virtualFS['main.py'] || '')
        : (editor ? editor.value : (virtualFS['main.py'] || ''));

      // 1. Save current editor code and pending OT ops for previous page
      window.pagePendingOps = window.pagePendingOps || {};
      if (fromPage) {
        window.pageCodeStore[fromPage] = currentCode;
        window.pagePendingOps[fromPage] = {
          awaitingPersistenceRevision: window.pagePendingOps[fromPage]?.awaitingPersistenceRevision ?? null,
          inflightCodeOp: inflightCodeOp,
          queuedCodeEdits: queuedCodeEdits || [],
          revision: currentRevision,
          locallyEdited: localCodeEditedSinceLoad,
          restoredBackup: restoredVfsEmergencyBackup,
        };
        if (trainerOsConfig.sandbox_mode) {
          window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-flush', {
            detail: {
              pageId: fromPage,
              code: currentCode,
              state: { editor: sandboxPreviousEditor, notes: sandboxPreviousNotes },
            },
          }));
        }
        // Do NOT call full-file flushPendingCodeSync on page switch (causes HTTP 403 on students and 409 conflict cascades)
        if (window.lessonWindowManager?.savePageWindows) {
          window.lessonWindowManager.savePageWindows(fromPage);
        }
      }

      // 2. Restore or reset pending code ops and revision for new page
      window.pageRevisionStore = window.pageRevisionStore || {};
      if (fromPage && currentRevision > 0) {
        window.pageRevisionStore[fromPage] = Math.max(Number(window.pageRevisionStore[fromPage] || 0), Number(currentRevision || 0));
      }
      const pageOps = window.pagePendingOps[newPageId];
      if (pageOps) {
        inflightCodeOp = pageOps.inflightCodeOp || null;
        queuedCodeEdits = pageOps.queuedCodeEdits || [];
        pendingCodeOps = [...(inflightCodeOp ? [inflightCodeOp] : []), ...queuedCodeEdits];
        localCodeEditedSinceLoad = Boolean(pageOps.locallyEdited);
        restoredVfsEmergencyBackup = Boolean(pageOps.restoredBackup);
        if (pageOps.revision !== undefined) {
          currentRevision = Math.max(Number(pageOps.revision || 0), Number(window.pageRevisionStore[newPageId] || 0));
        }
      } else {
        inflightCodeOp = null;
        queuedCodeEdits = [];
        pendingCodeOps = [];
        currentRevision = Number(window.pageRevisionStore[newPageId] || 0);
        localCodeEditedSinceLoad = false;
        restoredVfsEmergencyBackup = false;
      }
      state.remoteCodeCursors = {};
      const chipLayer = $('#code-remote-cursors');
      if (chipLayer) chipLayer.innerHTML = '';
      const stage = $('#code-remote-cursor-stage');
      if (stage) stage.innerHTML = '';

      // Clear tracer line highlight so highlights don't bleed across whiteboard pages
      window.BooTracer?.clearActiveLineHighlight?.();

      // 3. Restore layout and visibility for PAGE_SCOPED_WINDOWS on new page
      if (window.lessonWindowManager?.restorePageWindows) {
        window.lessonWindowManager.restorePageWindows(newPageId);
      }

      // 4. Restore cached code or empty buffer
      const cached = window.pageCodeStore[newPageId];
      const targetCode = (cached !== undefined) ? cached : '';
      if (trainerOsConfig.sandbox_mode) {
        virtualFS = { 'main.py': targetCode };
        openTabs = ['main.py'];
        activeFileName = 'main.py';
        window.activeFileName = activeFileName;
        renderEditorTabs();
        renderExplorerFileList();
      } else {
        virtualFS['main.py'] = targetCode;
      }
      previousFileCode['main.py'] = targetCode;
      if (editor) editor.value = targetCode;
      updateCodeHighlight();
      updateStatusBarCursorPos();
      if (trainerOsConfig.sandbox_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-switch', { detail: { pageId: newPageId } }));
      }
      showCodeDraftRecovery(newPageId);

      // 5. Join new page code room on backend for authoritative snapshot
      if (state.socket && state.socket.connected && lessonId) {
        state.socket.emit('lesson_code_join', {
          lesson_id: lessonId,
          page_id: newPageId,
          user_id: trainerOsConfig.user_id || trainerOsConfig.viewer_id,
          name: trainerOsConfig.user_name || 'Участник',
          color: state.userColor || '#4f46e5'
        });
      }
      if (lessonId) {
        fetch(`/lesson/${encodeURIComponent(lessonId)}/studio/os-code?page_id=${encodeURIComponent(newPageId)}`, { credentials: 'same-origin' })
          .then(r => r.ok ? r.json() : null)
          .then(data => {
            if (!data) return;
            const serverRev = Number(data.revision || 0);
            window.pageRevisionStore = window.pageRevisionStore || {};
            if (serverRev > 0) {
              window.pageRevisionStore[newPageId] = Math.max(Number(window.pageRevisionStore[newPageId] || 0), serverRev);
            }
            const currentActive = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
            if (currentActive !== newPageId) return;
            if (serverRev > 0) {
              currentRevision = Math.max(currentRevision, serverRev);
            }
            const code = String(data.code || '');
            if (!localCodeEditedSinceLoad && (window.pageCodeStore[newPageId] === undefined || (serverRev > 0 && serverRev >= currentRevision))) {
              window.pageCodeStore[newPageId] = code;
              const targetFile = data.active_file || data.file_name || 'main.py';
              if (data.files && typeof data.files === 'object' && Object.keys(data.files).length > 0) {
                virtualFS = { ...data.files };
              } else {
                virtualFS[targetFile] = code;
              }
              previousFileCode[targetFile] = code;
              if (editor && activeFileName === targetFile) editor.value = code;
              updateCodeHighlight();
              updateStatusBarCursorPos();
              setVfsSaveStatus('saved', 'Сохранено');
            }
          }).catch(() => {});
      }
    };

    window.applySandboxPageCode = function(pageId, code) {
      const normalized = String(code || '');
      window.pageCodeStore = window.pageCodeStore || {};
      window.pageCodeStore[pageId] = normalized;
      if ((window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId) !== pageId) return;
      virtualFS['main.py'] = normalized;
      previousFileCode['main.py'] = normalized;
      const editor = $('#code-editor-textarea');
      if (editor) editor.value = normalized;
      updateCodeHighlight();
      updateStatusBarCursorPos();
    };

    window.addEventListener('boostudy:page-changed', (e) => {
      const { prevPageId, pageId } = e.detail || {};
      if (pageId && typeof window.onLessonPageSwitch === 'function') {
        window.onLessonPageSwitch(prevPageId, pageId);
      }
    });

    function applyRemotePatch(payload) {
      if (!payload || controlState().code_sync === false) return;
      const currentPid = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      if (payload.page_id && payload.page_id !== currentPid) {
        if (typeof payload.code_after === 'string') {
          window.pageCodeStore = window.pageCodeStore || {};
          window.pageCodeStore[payload.page_id] = canonicalizeLF(payload.code_after);
        }
        return;
      }
      if (payload.client_id === myClientId || String(payload.user_id) === String(trainerOsConfig.user_id)) {
        return;
      }
      const fileName = String(payload.file_name || 'main.py');
      let remoteOp = {
        start: Number(payload.start || 0),
        end: Number(payload.end !== undefined ? payload.end : payload.start || 0),
        inserted: canonicalizeLF(String(payload.inserted || ''))
      };

      // Use the same client-ID tie order as the server for concurrent edits.
      // The remote op needs the opposite tie direction of our local op.
      const localWinsTie = Boolean(myClientId && payload.client_id && myClientId > String(payload.client_id));
      const remoteWinsTie = !localWinsTie;

      // Transform remote op through in-flight op, and transform in-flight op through remote op
      if (inflightCodeOp && inflightCodeOp.file_name === fileName) {
        const origRemote = { ...remoteOp };
        remoteOp = otTransformOp(remoteOp, inflightCodeOp, remoteWinsTie);
        inflightCodeOp = { ...inflightCodeOp, ...otTransformOp(inflightCodeOp, origRemote, localWinsTie) };
      }

      // Transform remote op through queued ops, and transform queued ops through remote op
      for (let i = 0; i < queuedCodeEdits.length; i++) {
        if (queuedCodeEdits[i].file_name === fileName) {
          const origRemote = { ...remoteOp };
          remoteOp = otTransformOp(remoteOp, queuedCodeEdits[i], remoteWinsTie);
          queuedCodeEdits[i] = { ...queuedCodeEdits[i], ...otTransformOp(queuedCodeEdits[i], origRemote, localWinsTie) };
        }
      }
      pendingCodeOps = [...(inflightCodeOp ? [inflightCodeOp] : []), ...queuedCodeEdits];

      const editor = $('#code-editor-textarea');
      const isCurrent = (fileName === activeFileName);
      const hasPending = Boolean(inflightCodeOp || queuedCodeEdits.length > 0);
      let newVal;
      if (!hasPending && typeof payload.code_after === 'string') {
        newVal = canonicalizeLF(payload.code_after);
      } else {
        const oldVal = canonicalizeLF(isCurrent && editor ? editor.value : String(virtualFS[fileName] || ''));
        const s = Math.min(remoteOp.start, oldVal.length);
        const e = Math.min(Math.max(s, remoteOp.end), oldVal.length);
        newVal = oldVal.slice(0, s) + remoteOp.inserted + oldVal.slice(e);
      }

      virtualFS[fileName] = newVal;
      previousFileCode[fileName] = newVal;
      window.pageCodeStore = window.pageCodeStore || {};
      window.pageCodeStore[payload.page_id || currentPid] = newVal;
      if (payload.revision) {
        currentRevision = Math.max(currentRevision, Number(payload.revision));
      }
      setVfsSaveStatus('synced', 'Синхронизировано');

      if (isCurrent && editor) {
        const selStart = editor.selectionStart;
        const selEnd = editor.selectionEnd;
        const newSelStart = otTransformPosition(selStart, remoteOp);
        const newSelEnd = otTransformPosition(selEnd, remoteOp);
        editor.value = newVal;
        try {
          editor.setSelectionRange(newSelStart, newSelEnd);
        } catch (_) {}
        updateCodeHighlight();
        updateStatusBarCursorPos();
      }

      if (payload.cursor) {
        renderRemoteCodeCursor({
          user_id: payload.user_id,
          page_id: payload.page_id || currentPid,
          file_name: fileName,
          cursor: payload.cursor
        });
      }
    }

    function queueCodeSync(code = virtualFS[activeFileName] || '', fileName = activeFileName) {
      code = canonicalizeLF(code);
      const isTeacherUser = Boolean(trainerOsConfig.is_studio_teacher || state.role === 'teacher');
      const isHwMode = Boolean(trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode));
      const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      window.pageCodeStore = window.pageCodeStore || {};
      window.pageCodeStore[activePid] = trainerOsConfig.sandbox_mode
        ? String(virtualFS['main.py'] || '')
        : String(code || '');
      if (trainerOsConfig.sandbox_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-input', { detail: { field: 'code', value: String(code || ''), pageId: activePid } }));
        dispatchSandboxFileState();
      }

      if ((trainerOsConfig.room_mode && lessonId) || isHwMode) {
        saveVfsEmergencyBackup();
      }

      setVfsSaveStatus('pending', 'Ожидает');

      if (isHwMode && trainerOsConfig.homework_workspace && trainerOsConfig.homework_workspace.can_edit) {
        // In Homework OS, code debouncing and syncing is managed exclusively by homework-os-room.js to prevent races
        return;
      } else if (trainerOsConfig.room_mode && (!state.socket || !state.socket.connected) && isTeacherUser) {
        // Fallback HTTP autosave ONLY when socket is disconnected/offline (serialized to prevent self-409)
        const runHttpCodePersist = () => {
          if (httpCodePersistInFlight) {
            httpCodePersistQueued = true;
            return;
          }
          httpCodePersistInFlight = true;
          httpCodePersistQueued = false;
          setVfsSaveStatus('saving', 'Сохранение...');
          const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
          const snapPid = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
          const snapFile = activeFileName || fileName || 'main.py';
          const snapCode = String(virtualFS[snapFile] ?? code ?? '');
          fetch(`/lesson/${encodeURIComponent(lessonId)}/studio/os-code`, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
            body: JSON.stringify({
              code: snapCode,
              file_name: snapFile,
              files: { ...virtualFS },
              open_tabs: [...openTabs],
              active_file: snapFile,
              page_id: snapPid,
              base_revision: currentRevision,
              csrf_token: csrfToken
            }),
          }).then(async (res) => {
            if (res.ok) {
              const data = await res.json().catch(() => ({}));
              if (data.revision) {
                const rev = Number(data.revision);
                currentRevision = Math.max(currentRevision, rev);
                window.pageRevisionStore = window.pageRevisionStore || {};
                window.pageRevisionStore[snapPid] = Math.max(Number(window.pageRevisionStore[snapPid] || 0), rev);
              }
              clearVfsEmergencyBackup(lessonId, snapPid);
              setVfsSaveStatus('saved', 'Сохранено');
            } else if (res.status === 409) {
              const conflictData = await res.json().catch(() => ({}));
              if (conflictData && conflictData.current_revision) {
                const srvRev = Number(conflictData.current_revision);
                currentRevision = Math.max(currentRevision, srvRev);
                window.pageRevisionStore = window.pageRevisionStore || {};
                window.pageRevisionStore[snapPid] = Math.max(Number(window.pageRevisionStore[snapPid] || 0), srvRev);
              }
              handleCodeConflict(conflictData);
            } else {
              setVfsSaveStatus('offline', 'Офлайн (локально)');
            }
          }).catch(() => {
            setVfsSaveStatus('offline', 'Офлайн (локально)');
          }).finally(() => {
            httpCodePersistInFlight = false;
            if (httpCodePersistQueued) {
              httpCodePersistQueued = false;
              runHttpCodePersist();
            }
          });
        };
        clearTimeout(codePersistTimer);
        codePersistTimer = setTimeout(runHttpCodePersist, 1200);
        return;
      }
      if (trainerOsConfig.room_mode && (!state.socket || !state.socket.connected)) {
        if (!Object.prototype.hasOwnProperty.call(offlineCodeBaseByPage, activePid)) {
          offlineCodeBaseByPage[activePid] = canonicalizeLF(previousFileCode[fileName] || '');
        }
        setVfsSaveStatus('offline', 'Офлайн (локально)');
        return;
      }
      if (!state.socket || controlState().code_sync === false || (!isTeacherUser && controlState().student_code_editing !== true)) return;
      const currentCodeStr = canonicalizeLF(String(code || ''));
      const previousVal = canonicalizeLF(previousFileCode[fileName] !== undefined
        ? previousFileCode[fileName]
        : (virtualFS && virtualFS[fileName] !== undefined ? String(virtualFS[fileName] || '') : ''));
      previousFileCode[fileName] = currentCodeStr;
      if (previousVal === currentCodeStr) return;
      const [start, end, inserted] = diffSnapshot(previousVal, currentCodeStr);
      if (start === end && inserted === '') return;

      const opId = 'op_' + Date.now() + '_' + Math.random().toString(36).substring(2, 7);
      const editor = $('#code-editor-textarea');
      let cursor = null;
      if (editor && fileName === activeFileName) {
        cursor = { start: editor.selectionStart, end: editor.selectionEnd };
      }
      const op = {
        lesson_id: lessonId,
        page_id: activePid,
        file_name: fileName,
        op_id: opId,
        client_id: myClientId,
        base_revision: currentRevision,
        start: start,
        end: end,
        inserted: canonicalizeLF(inserted),
        cursor: cursor
      };

      if (!inflightCodeOp) {
        inflightCodeOp = op;
        pendingCodeOps = [op, ...queuedCodeEdits];
        setVfsSaveStatus('saving', 'Синхронизация...');
        state.socket?.emit('lesson_code_patch', op);
      } else {
        queuedCodeEdits.push(op);
        pendingCodeOps = [inflightCodeOp, ...queuedCodeEdits];
        setVfsSaveStatus('pending', 'Ожидает...');
      }
    }

    function flushPendingCodeSync(explicitPageId) {
      if (!trainerOsConfig.room_mode || !lessonId) return;
      // In room mode, OT via Socket.IO handles all real-time sync; suppress full-file HTTP POST when socket is connected
      if (state.socket && state.socket.connected) return;
      const isTeacherUser = Boolean(trainerOsConfig.is_studio_teacher || state.role === 'teacher');
      // In room mode, students must NEVER issue full-file HTTP saves (backend RBAC strictly limits write endpoints)
      if (!isTeacherUser) return;
      clearTimeout(codePersistTimer);
      saveVfsEmergencyBackup();
      const activePid = explicitPageId || window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const codeForPage = explicitPageId && window.pageCodeStore && window.pageCodeStore[explicitPageId] !== undefined
        ? String(window.pageCodeStore[explicitPageId] || '')
        : String(virtualFS[activeFileName] || '');
      const filesForPage = { ...virtualFS, [activeFileName]: codeForPage };
      const payloadObj = {
        code: codeForPage,
        file_name: activeFileName,
        files: filesForPage,
        open_tabs: openTabs,
        active_file: activeFileName,
        page_id: activePid,
        base_revision: currentRevision,
        csrf_token: csrfToken
      };
      const payloadStr = JSON.stringify(payloadObj);
      const byteLength = new Blob([payloadStr]).size;
      const canUseKeepalive = byteLength <= 60000;
      const url = `/lesson/${encodeURIComponent(lessonId)}/studio/os-code`;
      try {
        fetch(url, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken
          },
          body: payloadStr,
          keepalive: canUseKeepalive
        }).then(async (res) => {
          if (res && res.ok) {
            const data = await res.json().catch(() => ({}));
            if (data && data.revision) {
              const rev = Number(data.revision);
              currentRevision = Math.max(currentRevision, rev);
              window.pageRevisionStore = window.pageRevisionStore || {};
              window.pageRevisionStore[activePid] = Math.max(Number(window.pageRevisionStore[activePid] || 0), rev);
            }
            clearVfsEmergencyBackup(lessonId, activePid);
          }
        }).catch(() => {});
      } catch (e) {}
    }

    window.addEventListener('beforeunload', flushPendingCodeSync);
    window.addEventListener('pagehide', flushPendingCodeSync);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') flushPendingCodeSync();
    });

    function applyRemoteCode(payload) {
      window.applyRemoteCode = applyRemoteCode;
      if (!payload || controlState().code_sync === false) return;
      const currentPid = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      if (payload.page_id && payload.page_id !== currentPid) {
        if (payload.code !== undefined) {
          window.pageCodeStore = window.pageCodeStore || {};
          window.pageCodeStore[payload.page_id] = canonicalizeLF(String(payload.code || ''));
        }
        return;
      }
      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      const incomingRev = Number(payload.revision || payload.version || 0);
      const isPageSwitchSnapshot = Boolean(payload.page_id && payload.page_id === awaitingPageCodeSnapshot);
      const isHigherRev = incomingRev > currentRevision;
      if (currentRevision > 0 && incomingRev > currentRevision + 1) {
        console.warn(`[OS] Detected revision gap (current=${currentRevision}, incoming=${incomingRev}). Requesting resync.`);
        if (state.socket) {
          state.socket.emit('lesson_code_resync', { lesson_id: lessonId, page_id: currentPid, current_revision: currentRevision });
        }
      }
      if (payload.revision || payload.version) {
        currentRevision = isPageSwitchSnapshot ? incomingRev : Math.max(currentRevision, incomingRev);
      }
      if (isPageSwitchSnapshot) awaitingPageCodeSnapshot = null;
      setVfsSaveStatus('synced', 'Синхронизировано');

      const fileName = String(payload.file_name || 'main.py');
      const code = canonicalizeLF(String(payload.code || ''));
      const editor = $('#code-editor-textarea');

      // A snapshot can race with an in-flight keystroke. Rebase only after all
      // queued operations are acknowledged, otherwise the first keystroke is sent twice.
      const snapshotConfirmedInflight = Boolean(inflightCodeOp && Array.isArray(payload.history)
        && payload.history.some(item => (typeof item === 'string' ? item : item?.op_id) === inflightCodeOp.op_id));
      if (snapshotConfirmedInflight) {
        inflightCodeOp = null;
      }

      window.pageCodeStore = window.pageCodeStore || {};
      const targetPageId = payload.page_id || currentPid;
      const currentLocal = canonicalizeLF(editor && fileName === activeFileName ? editor.value : String(virtualFS[fileName] || ''));
      if (fileName === activeFileName && (inflightCodeOp || queuedCodeEdits.length > 0)) {
        window.pageCodeStore[targetPageId] = currentLocal;
        const oldestKnownRevision = Number(payload.history?.[0]?.revision || 0);
        if (inflightCodeOp && oldestKnownRevision
            && Number(inflightCodeOp.base_revision || 0) < oldestKnownRevision - 1) {
          try { localStorage.setItem(codeDraftKey(targetPageId, fileName), currentLocal); } catch (_) {}
          showCodeDraftRecovery(targetPageId, fileName);
          return;
        }
        deferredCodeResyncPages.add(targetPageId);
        if (!inflightCodeOp) {
          const nextOp = queuedCodeEdits.shift();
          nextOp.base_revision = currentRevision;
          inflightCodeOp = nextOp;
          state.socket?.emit('lesson_code_patch', nextOp);
        } else {
          const createdAt = Number(/^op_(?:rebase_)?(\d+)_/.exec(inflightCodeOp.op_id)?.[1] || 0);
          if (createdAt && Date.now() - createdAt > 1500
              && (lastCodeOpRetryId !== inflightCodeOp.op_id || Date.now() - lastCodeOpRetryAt > 1500)) {
            lastCodeOpRetryId = inflightCodeOp.op_id;
            lastCodeOpRetryAt = Date.now();
            state.socket?.emit('lesson_code_patch', inflightCodeOp);
          }
        }
        pendingCodeOps = [inflightCodeOp, ...queuedCodeEdits];
        setVfsSaveStatus('pending', 'Ожидает подтверждения...');
        return;
      }
      if (snapshotConfirmedInflight) {
        restoredVfsEmergencyBackup = false;
        localCodeEditedSinceLoad = false;
      }
      if (isHigherRev || isPageSwitchSnapshot || window.pageCodeStore[targetPageId] === undefined) {
        window.pageCodeStore[targetPageId] = code;
      }

      const canEdit = state.role === 'teacher' || controlState().student_code_editing === true;
      const hasUnconfirmedEdits = Boolean(inflightCodeOp || queuedCodeEdits.length > 0 || restoredVfsEmergencyBackup || localCodeEditedSinceLoad);

      // Reconnection & conflict guard: if client has unconfirmed local changes that diverge from server snapshot
      if (hasUnconfirmedEdits && currentLocal !== code && fileName === activeFileName) {
        const draftKey = `lesson_${lessonId}_${targetPageId}_draft_${fileName}`;
        try {
          localStorage.setItem(draftKey, currentLocal);
          virtualFS[`${fileName}.draft.py`] = currentLocal;
        } catch (_) {}

        if (canEdit && inflightCodeOp?.op_id?.startsWith('op_rebase_')) {
          setVfsSaveStatus('pending', 'Ожидает восстановления...');
          return;
        }
        if (canEdit) {
          const offlineBase = offlineCodeBaseByPage[targetPageId];
          if (offlineBase !== undefined && !inflightCodeOp && queuedCodeEdits.length === 0) {
            const [localStart, localEnd, localInserted] = diffSnapshot(offlineBase, currentLocal);
            const [remoteStart, remoteEnd, remoteInserted] = diffSnapshot(offlineBase, code);
            const overlapping = (localStart < remoteEnd && remoteStart < localEnd)
              || (localStart === localEnd && localStart > remoteStart && localStart < remoteEnd)
              || (remoteStart === remoteEnd && remoteStart > localStart && remoteStart < localEnd);
            if (overlapping) {
              showCodeDraftRecovery(targetPageId, fileName);
              return;
            }
            const localOp = { start: localStart, end: localEnd, inserted: localInserted };
            const remoteOp = { start: remoteStart, end: remoteEnd, inserted: remoteInserted };
            const rebased = offlineBase === code ? localOp : otTransformOp(localOp, remoteOp, true);
            const mergedCode = code.slice(0, rebased.start) + rebased.inserted + code.slice(rebased.end);
            if (mergedCode !== code) {
              const rebasedOp = {
                lesson_id: lessonId, page_id: targetPageId, file_name: fileName,
                op_id: 'op_rebase_' + Date.now() + '_' + Math.random().toString(36).substring(2, 7),
                client_id: myClientId, base_revision: currentRevision,
                start: rebased.start, end: rebased.end, inserted: canonicalizeLF(rebased.inserted),
                cursor: editor ? { start: editor.selectionStart, end: editor.selectionEnd } : null
              };
              inflightCodeOp = rebasedOp;
              queuedCodeEdits = [];
              pendingCodeOps = [rebasedOp];
              previousFileCode[fileName] = mergedCode;
              virtualFS[fileName] = mergedCode;
              window.pageCodeStore[targetPageId] = mergedCode;
              if (editor) editor.value = mergedCode;
              updateCodeHighlight();
              updateStatusBarCursorPos();
              setVfsSaveStatus('saving', 'Восстановление правок...');
              state.socket?.emit('lesson_code_patch', rebasedOp);
              return;
            }
            delete offlineCodeBaseByPage[targetPageId];
            localCodeEditedSinceLoad = false;
            virtualFS[fileName] = code;
            previousFileCode[fileName] = code;
            if (editor) editor.value = code;
            updateCodeHighlight();
            updateStatusBarCursorPos();
            setVfsSaveStatus('synced', 'Синхронизировано');
            return;
          }
          const [rStart, rEnd, rInserted] = diffSnapshot(code, currentLocal);
          if (rStart !== rEnd || rInserted !== '') {
            const rebasedOp = {
              lesson_id: lessonId,
              page_id: targetPageId,
              file_name: fileName,
              op_id: 'op_rebase_' + Date.now() + '_' + Math.random().toString(36).substring(2, 7),
              client_id: myClientId,
              base_revision: currentRevision,
              start: rStart,
              end: rEnd,
              inserted: canonicalizeLF(rInserted),
              cursor: editor ? { start: editor.selectionStart, end: editor.selectionEnd } : null
            };
            inflightCodeOp = rebasedOp;
            queuedCodeEdits = [];
            pendingCodeOps = [rebasedOp];
            previousFileCode[fileName] = currentLocal;
            virtualFS[fileName] = currentLocal;
            setVfsSaveStatus('saving', 'Восстановление правок...');
            state.socket?.emit('lesson_code_patch', rebasedOp);
            if (payload.files && typeof payload.files === 'object') {
              for (const [k, v] of Object.entries(payload.files)) {
                if (k !== fileName) virtualFS[k] = canonicalizeLF(String(v || ''));
              }
            }
            return;
          }
        }
      }

      // If no local divergence or user cannot edit, reset queues to server authoritative state
      inflightCodeOp = null;
      queuedCodeEdits = [];
      pendingCodeOps = [];
      restoredVfsEmergencyBackup = false;
      localCodeEditedSinceLoad = false;

      window.deletedFileNames = window.deletedFileNames || new Set();
      if (Array.isArray(payload.deleted_files)) {
        for (const df of payload.deleted_files) {
          window.deletedFileNames.add(df);
          delete virtualFS[df];
        }
      }
      if (payload.files && typeof payload.files === 'object') {
        for (const existingKey of Object.keys(virtualFS)) {
          if (existingKey !== 'main.py' && (!(existingKey in payload.files) || window.deletedFileNames.has(existingKey))) {
            delete virtualFS[existingKey];
          }
        }
        for (const [k, v] of Object.entries(payload.files)) {
          if (!window.deletedFileNames.has(k)) {
            virtualFS[k] = v;
          }
        }
      }
      if (Array.isArray(payload.open_tabs) && payload.open_tabs.length) {
        openTabs = payload.open_tabs.filter(t => virtualFS[t] !== undefined && !window.deletedFileNames.has(t));
        if (!openTabs.length) openTabs = ['main.py'];
        renderEditorTabs();
        renderExplorerFileList();
      }
      if (!window.deletedFileNames.has(fileName)) {
        virtualFS[fileName] = code;
        previousFileCode[fileName] = code;
        if (!openTabs.includes(fileName) && virtualFS[fileName] !== undefined) {
          openTabs.push(fileName);
          renderEditorTabs();
          renderExplorerFileList();
        }
      }
      const followsTeacherFile = state.role !== 'teacher'
        && controlState().student_code_editing !== true
        && fileName !== activeFileName;
      if (followsTeacherFile) {
        activeFileName = fileName;
        renderEditorTabs();
        renderExplorerFileList();
        renderSourceControlList();
      }
      if (fileName === activeFileName && editor) {
        if (editor.value !== code && (isHigherRev || isPageSwitchSnapshot || !editor.value)) {
          const isFocused = document.activeElement === editor;
          if (!isFocused || (state.role === 'student' && !controlState().student_code_editing)) {
            editor.value = code;
          } else {
            // Smart Caret Preservation algorithm
            const oldVal = editor.value;
            const newVal = code;
            const start = editor.selectionStart;
            const end = editor.selectionEnd;

            let prefixLen = 0;
            const minLen = Math.min(oldVal.length, newVal.length);
            while (prefixLen < minLen && oldVal[prefixLen] === newVal[prefixLen]) {
              prefixLen++;
            }

            let suffixLen = 0;
            while (
              suffixLen < (minLen - prefixLen) &&
              oldVal[oldVal.length - 1 - suffixLen] === newVal[newVal.length - 1 - suffixLen]
            ) {
              suffixLen++;
            }

            const delta = newVal.length - oldVal.length;
            let newStart = start;
            let newEnd = end;

            if (start <= prefixLen) {
              newStart = start;
            } else if (start >= oldVal.length - suffixLen) {
              newStart = Math.max(0, start + delta);
            } else {
              newStart = Math.max(prefixLen, Math.min(newVal.length - suffixLen, start + delta));
            }

            if (end <= prefixLen) {
              newEnd = end;
            } else if (end >= oldVal.length - suffixLen) {
              newEnd = Math.max(0, end + delta);
            } else {
              newEnd = Math.max(prefixLen, Math.min(newVal.length - suffixLen, end + delta));
            }

            editor.value = newVal;
            try {
              editor.setSelectionRange(
                Math.max(0, Math.min(newStart, newVal.length)),
                Math.max(0, Math.min(newEnd, newVal.length))
              );
            } catch (_) {}
          }
        }
        updateCodeHighlight();
        updateStatusBarCursorPos();
        if (state.remoteCodeCursors) {
          Object.values(state.remoteCodeCursors).forEach((curPayload) => {
            if (curPayload && curPayload.file_name === activeFileName) {
              renderRemoteCodeCursor(curPayload);
            }
          });
        }
      }
      // An authoritative snapshot can confirm that a saved local draft is already
      // on the server (including after an ACK arrived while another page was open).
      try {
        const draftKey = codeDraftKey(targetPageId, fileName);
        if (localStorage.getItem(draftKey) === code) localStorage.removeItem(draftKey);
      } catch (_) {}
      showCodeDraftRecovery(targetPageId, fileName);
    }
    window.applyRemoteCode = applyRemoteCode;

    function handleRemoteVfsCreate(payload) {
      if (!payload || !payload.file_name) return;
      if (window.deletedFileNames) {
        window.deletedFileNames.delete(payload.file_name);
      }
      if (payload.revision) currentRevision = Math.max(currentRevision, Number(payload.revision));
      setVfsSaveStatus('synced', 'Синхронизировано');

      if (String(payload.user_id) === String(trainerOsConfig.user_id)) {
        if (virtualFS[payload.file_name] === undefined) {
          virtualFS[payload.file_name] = payload.code || '';
        }
        if (!openTabs.includes(payload.file_name)) {
          openTabs.push(payload.file_name);
        }
        renderEditorTabs();
        renderExplorerFileList();
        return;
      }

      virtualFS[payload.file_name] = payload.code || '';
      if (payload.files && typeof payload.files === 'object') {
        Object.assign(virtualFS, payload.files);
      }
      if (Array.isArray(payload.open_tabs)) {
        openTabs = [...payload.open_tabs];
      } else if (!openTabs.includes(payload.file_name)) {
        openTabs.push(payload.file_name);
      }
      renderEditorTabs();
      renderExplorerFileList();
      if (typeof renderSourceControlList === 'function') renderSourceControlList();
    }

    function handleRemoteVfsRename(payload) {
      if (!payload || !payload.old_name || !payload.new_name) return;
      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      if (payload.revision) currentRevision = Math.max(currentRevision, Number(payload.revision));
      setVfsSaveStatus('synced', 'Синхронизировано');

      const fileContent = (payload.files && payload.files[payload.new_name] !== undefined)
        ? payload.files[payload.new_name]
        : (virtualFS[payload.old_name] !== undefined ? virtualFS[payload.old_name] : (payload.code || ''));

      if (payload.files && typeof payload.files === 'object') {
        Object.assign(virtualFS, payload.files);
      }
      virtualFS[payload.new_name] = fileContent;
      delete virtualFS[payload.old_name];

      if (typeof previousFileCode === 'object' && previousFileCode) {
        previousFileCode[payload.new_name] = fileContent;
        delete previousFileCode[payload.old_name];
      }

      if (Array.isArray(payload.open_tabs)) {
        openTabs = [...payload.open_tabs];
      } else {
        const idx = openTabs.indexOf(payload.old_name);
        if (idx !== -1) openTabs[idx] = payload.new_name;
      }
      if (activeFileName === payload.old_name) {
        activeFileName = payload.new_name;
        const editor = $('#code-editor-textarea');
        if (editor) editor.value = virtualFS[payload.new_name] || '';
        updateCodeHighlight();
        updateStatusBarCursorPos();
      }
      renderEditorTabs();
      renderExplorerFileList();
      if (typeof renderSourceControlList === 'function') renderSourceControlList();
    }

    function handleRemoteVfsDelete(payload) {
      if (!payload || !payload.file_name) return;
      window.deletedFileNames = window.deletedFileNames || new Set();
      window.deletedFileNames.add(payload.file_name);
      if (Array.isArray(payload.deleted_files)) {
        for (const df of payload.deleted_files) {
          window.deletedFileNames.add(df);
          delete virtualFS[df];
          purgeFileFromLocalStorage(df);
        }
      }
      delete virtualFS[payload.file_name];
      purgeFileFromLocalStorage(payload.file_name);
      if (sourceControlEngine && sourceControlEngine.lastCodeState) {
        delete sourceControlEngine.lastCodeState[payload.file_name];
      }
      if (typeof previousFileCode === 'object' && previousFileCode) {
        delete previousFileCode[payload.file_name];
      }
      if (Array.isArray(payload.open_tabs)) {
        openTabs = payload.open_tabs.filter(t => t !== payload.file_name && virtualFS[t] !== undefined && !window.deletedFileNames.has(t));
      } else {
        openTabs = openTabs.filter(t => t !== payload.file_name && virtualFS[t] !== undefined && !window.deletedFileNames.has(t));
      }
      if (!openTabs.length) {
        if (virtualFS['main.py'] === undefined) virtualFS['main.py'] = '';
        openTabs = ['main.py'];
      }
      if (activeFileName === payload.file_name || !openTabs.includes(activeFileName)) {
        activeFileName = openTabs[0];
        window.activeFileName = activeFileName;
        const editor = $('#code-editor-textarea');
        if (editor) editor.value = virtualFS[activeFileName] || '';
        updateCodeHighlight();
        updateStatusBarCursorPos();
      }
      renderEditorTabs();
      renderExplorerFileList();
      if (typeof renderSourceControlList === 'function') renderSourceControlList();

      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      if (payload.revision) currentRevision = Math.max(currentRevision, Number(payload.revision));
      setVfsSaveStatus('synced', 'Синхронизировано');
    }

    function handleRemoteVfsTabSwitch(payload) {
      if (!payload || !payload.file_name) return;
      window.deletedFileNames = window.deletedFileNames || new Set();
      if (window.deletedFileNames.has(payload.file_name)) return;
      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      if (payload.revision) currentRevision = Math.max(currentRevision, Number(payload.revision));
      if (!openTabs.includes(payload.file_name)) openTabs.push(payload.file_name);
      activeFileName = payload.file_name;
      window.activeFileName = activeFileName;
      const editor = $('#code-editor-textarea');
      if (editor) editor.value = virtualFS[activeFileName] || '';
      renderEditorTabs();
      renderExplorerFileList();
      updateCodeHighlight();
      updateStatusBarCursorPos();
    }

    state.remoteCodeCursors = state.remoteCodeCursors || {};

    function getCursorAndSelectionCoords(code, start, end, textarea) {
      if (!textarea) return { caretPos: null, selectionRects: [] };
      let measure = document.getElementById('code-editor-measure');
      if (!measure) {
        measure = document.createElement('div');
        measure.id = 'code-editor-measure';
        measure.style.cssText = 'position:absolute;visibility:hidden;top:-99999px;left:-99999px;pointer-events:none;white-space:pre-wrap;word-break:break-word;box-sizing:border-box;margin:0;';
        document.body.appendChild(measure);
      }
      const style = window.getComputedStyle(textarea);
      measure.style.fontFamily = style.fontFamily;
      measure.style.fontSize = style.fontSize;
      measure.style.fontWeight = style.fontWeight;
      measure.style.lineHeight = style.lineHeight;
      measure.style.letterSpacing = style.letterSpacing;
      measure.style.paddingTop = style.paddingTop;
      measure.style.paddingBottom = style.paddingBottom;
      measure.style.paddingLeft = style.paddingLeft;
      measure.style.paddingRight = style.paddingRight;
      measure.style.width = `${textarea.clientWidth}px`;

      const len = code.length;
      const s = Math.max(0, Math.min(len, Math.min(start, end)));
      const e = Math.max(0, Math.min(len, Math.max(start, end)));

      measure.textContent = '';
      const beforeText = code.slice(0, s);
      const selText = code.slice(s, e);
      const afterText = code.slice(e);

      measure.appendChild(document.createTextNode(beforeText));

      let caretSpan = null;
      let selSpan = null;

      if (s === e) {
        caretSpan = document.createElement('span');
        caretSpan.textContent = '\u200b';
        measure.appendChild(caretSpan);
      } else {
        selSpan = document.createElement('span');
        selSpan.textContent = selText;
        measure.appendChild(selSpan);

        caretSpan = document.createElement('span');
        caretSpan.textContent = '\u200b';
        measure.appendChild(caretSpan);
      }
      measure.appendChild(document.createTextNode(afterText || '\u200b'));

      const measureRect = measure.getBoundingClientRect();
      let caretPos = null;
      if (caretSpan) {
        const cRect = caretSpan.getBoundingClientRect();
        caretPos = {
          x: cRect.left - measureRect.left,
          y: cRect.top - measureRect.top,
          height: cRect.height || parseFloat(style.lineHeight) || 19.5,
        };
      }

      const selectionRects = [];
      if (selSpan && s !== e) {
        const rects = selSpan.getClientRects();
        for (let i = 0; i < rects.length; i++) {
          const r = rects[i];
          if (r.width > 0 && r.height > 0) {
            selectionRects.push({
              x: r.left - measureRect.left,
              y: r.top - measureRect.top,
              width: r.width,
              height: r.height,
            });
          }
        }
      }
      return { caretPos, selectionRects };
    }

    function renderRemoteCodeCursor(payload) {
      if (!payload || Number(payload.lesson_id) !== Number(lessonId) || controlState().cursor_sync === false) return;
      const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      if (payload.page_id && payload.page_id !== currentPid) return;
      if (String(payload.user_id) === String(trainerOsConfig.user_id)) return;
      const chipLayer = $('#code-remote-cursors');
      const stage = $('#code-remote-cursor-stage');
      const textarea = document.getElementById('code-editor-textarea');

      const userId = String(payload.user_id || 'participant');
      const start = Number(payload.cursor?.start ?? payload.start ?? 0);
      const isHidden = Boolean(payload.hidden) || start < 0;

      // Если пользователь прекратил ввод/выделение или окно потеряло фокус — немедленно удаляем курсор
      if (isHidden) {
        document.getElementById(`code-remote-cursor-chip-${userId}`)?.remove();
        document.getElementById(`remote-code-user-${userId}`)?.remove();
        delete state.remoteCodeCursors[userId];
        clearTimeout(state.remoteCodeCursorTimers[userId]);
        delete state.remoteCodeCursorTimers[userId];
        return;
      }
      if (!chipLayer) return;

      const fileName = String(payload.file_name || 'main.py');
      const code = String(virtualFS[fileName] || '');
      const end = Number(payload.cursor?.end ?? payload.end ?? start);
      const offset = Math.max(0, Math.min(code.length, start));
      const line = code.slice(0, offset).split('\n').length;
      const color = payload.color || '#4f46e5';
      const name = payload.name || 'Участник';

      state.remoteCodeCursors[userId] = payload;

      // 1. Top-right indicator chip
      const chipId = `code-remote-cursor-chip-${userId}`;
      let chip = document.getElementById(chipId);
      if (!chip) {
        chip = document.createElement('div');
        chip.id = chipId;
        chip.className = 'code-remote-cursor flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10px] font-bold shadow-xs';
        chipLayer.appendChild(chip);
      }
      chip.style.setProperty('--cursor-color', color);
      const dot = `<span class="inline-block w-2 h-2 rounded-full shrink-0" style="background:${color}; box-shadow: 0 0 6px ${color}"></span>`;
      chip.innerHTML = `${dot}<span>${escapeHtml(name)} · ${fileName === activeFileName ? `стр. ${line}` : escapeHtml(fileName)}</span>`;

      // 2. In-editor Caret & Selection layer
      if (stage && textarea && fileName === activeFileName) {
        let userGroup = document.getElementById(`remote-code-user-${userId}`);
        if (!userGroup) {
          userGroup = document.createElement('div');
          userGroup.id = `remote-code-user-${userId}`;
          userGroup.style.setProperty('--cursor-color', color);
          stage.appendChild(userGroup);
        }
        userGroup.style.opacity = '1';
        userGroup.innerHTML = '';

        const { caretPos, selectionRects } = getCursorAndSelectionCoords(code, start, end, textarea);

        // Render selection rectangles
        selectionRects.forEach((r) => {
          const selBox = document.createElement('div');
          selBox.className = 'code-remote-selection-box';
          selBox.style.left = `${r.x}px`;
          selBox.style.top = `${r.y}px`;
          selBox.style.width = `${r.width}px`;
          selBox.style.height = `${r.height}px`;
          userGroup.appendChild(selBox);
        });

        // The color-matched participant chip stays in the editor corner; keep code under the caret readable.
        if (caretPos) {
          const caretEl = document.createElement('div');
          caretEl.className = 'code-remote-caret';
          caretEl.style.left = `${caretPos.x}px`;
          caretEl.style.top = `${caretPos.y}px`;
          caretEl.style.height = `${caretPos.height}px`;

          userGroup.appendChild(caretEl);
        }
      } else if (stage) {
        const userGroup = document.getElementById(`remote-code-user-${userId}`);
        if (userGroup) userGroup.remove();
      }

      clearTimeout(state.remoteCodeCursorTimers[userId]);
      state.remoteCodeCursorTimers[userId] = setTimeout(() => {
        chip?.remove();
        const userGroup = document.getElementById(`remote-code-user-${userId}`);
        if (userGroup) userGroup.remove();
        delete state.remoteCodeCursors[userId];
        delete state.remoteCodeCursorTimers[userId];
      }, 60000);
    }

    function renderStudentTeacherHint(payload) {
      let container = document.getElementById('lesson-os-student-hint-toast');
      if (!container) {
        container = document.createElement('div');
        container.id = 'lesson-os-student-hint-toast';
        container.className = 'fixed top-14 left-1/2 -translate-x-1/2 z-[999999] w-[460px] max-w-[92vw] transition-all duration-300 pointer-events-auto';
        document.body.appendChild(container);
      }
      const tier = payload.tier || 1;
      const tierLabel = tier === 1 ? 'Намёк' : (tier === 2 ? 'Шаг плана' : 'Подсказка');
      container.innerHTML = `
        <div class="bg-amber-50 border-2 border-amber-300 shadow-[0_12px_28px_rgba(245,158,11,0.22),0_4px_0_#F59E0B] rounded-2xl p-4 flex flex-col gap-2.5">
          <div class="flex items-center justify-between pb-2 border-b border-amber-200">
            <div class="flex items-center gap-2">
              <div class="w-7 h-7 rounded-lg bg-amber-200 text-amber-900 flex items-center justify-center font-black">
                <i class="ph-bold ph-lightbulb"></i>
              </div>
              <div>
                <span class="text-xs font-black text-amber-900 uppercase tracking-wider">${tierLabel} от преподавателя</span>
              </div>
            </div>
            <button type="button" onclick="this.closest('#lesson-os-student-hint-toast')?.remove()" class="w-6 h-6 rounded-lg text-amber-700 hover:bg-amber-200/60 flex items-center justify-center cursor-pointer font-black">
              <i class="ph-bold ph-x"></i>
            </button>
          </div>
          <div class="text-xs text-amber-950 font-medium leading-relaxed max-h-48 overflow-y-auto whitespace-pre-wrap">
            ${escapeHtml(payload.hint || '')}
          </div>
        </div>
      `;

      try {
        const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(587.33, audioCtx.currentTime);
        osc.frequency.exponentialRampToValueAtTime(880.00, audioCtx.currentTime + 0.15);
        gain.gain.setValueAtTime(0.2, audioCtx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.45);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start();
        osc.stop(audioCtx.currentTime + 0.5);
      } catch (_) {}
    }

    const completedTerminalRunIds = new Set();
    function applyRoomUi(payload) {
      if (!payload || !payload.kind) return;
      const ctrl = controlState();
      const isTeacher = Boolean(trainerOsConfig.is_studio_teacher || state.role === 'teacher' || trainerOsConfig.room_role === 'teacher' || state.canPresent);
      const winMode = ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : 'teacher');

      const isCodeKind = ['run', 'run_start', 'terminal_output', 'terminal_tab', 'terminal_scroll', 'terminal_selection', 'turtle_viewport_state'].includes(payload.kind);
      const isSharedSelection = payload.kind === 'text_selection';
      const isWindowKind = ['window', 'window_layout', 'window_order'].includes(payload.kind);
      const isTracerKind = typeof payload.kind === 'string' && payload.kind.startsWith('tracer_');
      const isOrbitKind = typeof payload.kind === 'string' && payload.kind.startsWith('orbit_');

      if (isOrbitKind) {
        if (payload.kind === 'orbit_beacon') {
          window.BooOrbitWheel?.renderRemoteBeacon?.(payload);
        } else if (payload.kind.startsWith('orbit_stamp')) {
          window.BooOrbitWheel?.handleRemoteStamp?.(payload);
          if (payload.kind === 'orbit_stamp_remove') {
            document.querySelector(`.boo-orbit-stamp-item[data-stamp-id="${payload.id}"]`)?.remove();
            if (window.BooCanvasOverlay?.deleteStroke) {
              window.BooCanvasOverlay.deleteStroke(payload.id);
            }
          }
        } else if (payload.kind.startsWith('orbit_sticky')) {
          window.BooOrbitWheel?.handleRemoteSticky?.(payload);
        } else if (payload.kind === 'orbit_timer_sync') {
          window.BooOrbitWheel?.handleRemoteTimer?.(payload);
        } else if (payload.kind === 'orbit_calc_sync') {
          window.BooOrbitWheel?.handleRemoteCalc?.(payload);
        } else if (payload.kind === 'orbit_cheat_sync') {
          window.BooOrbitWheel?.handleRemoteCheat?.(payload);
        } else if (payload.kind === 'orbit_laser' || payload.kind === 'orbit_laser_stop') {
          window.BooOrbitWheel?.handleRemoteLaser?.(payload);
        }
        return;
      }

      if (payload.kind === 'teacher_hint') {
        renderStudentTeacherHint(payload);
        return;
      }
      if (payload.kind === 'teacher_stamp') {
        const canvasViewport = document.getElementById('whiteboard-canvas-viewport') || document.querySelector('.boo-canvas-overlay');
        if (canvasViewport && window.BooCanvasOverlay?.insertStamp) {
          window.BooCanvasOverlay.insertStamp(payload.label, payload.type, payload.icon, payload.x, payload.y);
        }
        return;
      }
      if (payload.kind === 'teacher_answer_vis') {
        if (window.lessonTasksController?.setAnswerVisibility) {
          window.lessonTasksController.setAnswerVisibility(payload.task_id, payload.visible, payload.answer);
        }
        return;
      }
      if (payload.kind === 'focus_board') {
        ['notes-window', 'files-window', 'theory-window', 'terminal-window'].forEach((id) => {
          minimizeToDock?.(id, { remote: true });
        });
        if (typeof switchRoomWorkMode === 'function') {
          switchRoomWorkMode('board', { remote: true });
        }
        document.getElementById('whiteboard-canvas-viewport')?.focus();
        showReaction('Преподаватель переключил внимание на доску');
        return;
      }
      if (payload.kind === 'freeze_student' || (payload.kind === 'freeze' && payload.is_frozen)) {
        state.freeze_student = true;
        renderCodePermission();
        renderPermissionUi();
        showReaction('Преподаватель включил режим демонстрации (ввод заблокирован)');
        return;
      }
      if (payload.kind === 'free_mode' || (payload.kind === 'freeze' && !payload.is_frozen)) {
        state.freeze_student = false;
        renderCodePermission();
        renderPermissionUi();
        showReaction('Свободный режим: вам доступно взаимодействие с уроком');
        return;
      }
      if (payload.kind === 'task_switch') {
        if (payload.task_id && window.lessonTasksController?.selectTask) {
          window.lessonTasksController.selectTask(payload.task_id);
        }
        return;
      }

      if (payload.kind === 'focus_suggestion_ack' && payload.command_id) {
        const timer = window._pendingFocusSuggestions?.get(payload.command_id);
        if (timer) {
          clearInterval(timer);
          window._pendingFocusSuggestions.delete(payload.command_id);
        }
        return;
      }
      if ((payload.kind === 'focus_suggestion' || payload.kind === 'set_focus') && payload.target_focus && state.role === 'student') {
        if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
        if (payload.target_user_id && String(payload.target_user_id) !== String(trainerOsConfig.user_id)) return;
        const target = String(payload.target_focus);
        const targetLabels = { board: 'доске', code: 'редактору кода', task: 'заданию' };
        const applyTargetFocus = () => {
          if (target === 'board') {
            ['notes-window', 'files-window', 'theory-window', 'terminal-window'].forEach((id) => minimizeToDock?.(id, { remote: true }));
            if (typeof switchRoomWorkMode === 'function') switchRoomWorkMode('board', { remote: true });
            document.getElementById('whiteboard-canvas-viewport')?.focus();
          } else if (target === 'code') {
            openWindow('code-window', { remote: true });
          } else if (target === 'task') {
            openWindow('task-window', { remote: true });
          }
        };
        if (payload.kind === 'set_focus') {
          applyTargetFocus();
          showReaction(`Преподаватель переключил фокус к ${targetLabels[target] || target}`);
        } else {
          if (payload.command_id) {
            state.socket?.emit('lesson_room_ui', {
              lesson_id: lessonId,
              kind: 'focus_suggestion_ack',
              command_id: payload.command_id,
            });
          }
          showReaction(`Преподаватель предлагает перейти к ${targetLabels[target] || target}`);
          const toastId = 'boo-focus-suggestion-banner';
          document.getElementById(toastId)?.remove();
          const banner = document.createElement('div');
          banner.id = toastId;
          banner.style.cssText = 'position:fixed;bottom:78px;right:20px;z-index:1300;background:#ffffff;border:1px solid #c7d2fe;border-radius:14px;padding:10px 14px;box-shadow:0 12px 30px rgba(30,41,59,.18);display:flex;align-items:center;gap:10px;font-size:13px;color:#1e293b;';
          const text = document.createElement('span');
          text.textContent = `Перейти к ${targetLabels[target] || target}?`;
          const goBtn = document.createElement('button');
          goBtn.type = 'button';
          goBtn.textContent = 'Открыть';
          goBtn.style.cssText = 'background:#4f46e5;color:#fff;border:none;border-radius:8px;padding:5px 10px;font-weight:700;cursor:pointer;font-size:12px;';
          goBtn.addEventListener('click', () => {
            applyTargetFocus();
            banner.remove();
          });
          const closeBtn = document.createElement('button');
          closeBtn.type = 'button';
          closeBtn.textContent = '×';
          closeBtn.style.cssText = 'background:transparent;border:none;color:#64748b;font-size:16px;cursor:pointer;padding:0 4px;';
          closeBtn.addEventListener('click', () => banner.remove());
          banner.append(text, goBtn, closeBtn);
          document.body.appendChild(banner);
          setTimeout(() => banner.remove(), 12000);
        }
        return;
      }
      if (payload.kind === 'terminal_close') {
        window.dispatchEvent(new CustomEvent('boostudy:terminal-close', { detail: payload }));
        return;
      }
      if (isSharedSelection) {
        if (!payload.clear) {
          const windowId = payload.surface === 'theory' ? 'theory-window' : 'notes-window';
          if (state.role !== 'student' || canStudentWindow(windowId)) openWindow(windowId, { remote: true });
        }
        window.dispatchEvent(new CustomEvent('boostudy:text-selection', { detail: payload }));
        return;
      }

      if (isWindowKind) {
        if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
        if (winMode === 'independent') return;
        if (winMode === 'teacher' && isTeacher) return;
        if (winMode === 'student' && !isTeacher) return;
        if (payload.window_id && isPrivateWindow(payload.window_id)) return;
      }

      if (isTeacher && !isCodeKind && !isWindowKind && !isTracerKind && !isSharedSelection) return;

      const allowedWindows = Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : [
        'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
      ];
      if (payload.kind === 'mode') {
        if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
        if (canStudentMode() === false) switchRoomWorkMode(payload.mode, { remote: true });
      }
      if (payload.kind === 'terminal_tab' && ctrl.terminal_sync !== false) {
        switchTerminalTab(payload.tab, { remote: true });
      }
      if (payload.kind === 'terminal_scroll' || payload.kind === 'terminal_selection') {
        applyTerminalPresence(payload);
      }
      if (payload.kind === 'window_presence_request' && state.role === 'student') {
        window.dispatchEvent(new Event('boostudy:request-window-presence'));
      }
      if (payload.kind === 'window' && (payload.window_id === 'tracer-window' || allowedWindows.includes(payload.window_id))) {
        const winId = payload.window_id;
        const incomingTs = Number(payload.updated_at) || 0;
        if (incomingTs && windowManager && windowManager._lastWindowActionTimestamps?.[winId] && incomingTs < windowManager._lastWindowActionTimestamps[winId]) {
          return;
        }
        if (windowManager) {
          if (!windowManager._lastWindowActionTimestamps) windowManager._lastWindowActionTimestamps = {};
          if (incomingTs) windowManager._lastWindowActionTimestamps[winId] = incomingTs;
        }
        if (payload.action === 'open') openWindow(payload.window_id, { remote: true });
        else minimizeToDock(payload.window_id, { remote: true });
      }
      if (payload.kind === 'window_order' && (payload.window_id === 'tracer-window' || (ctrl.window_positions_sync !== false && allowedWindows.includes(payload.window_id)))) {
        const winId = payload.window_id;
        const incomingTs = Number(payload.updated_at) || 0;
        if (incomingTs && windowManager?._lastWindowOrderTimestamps?.[winId] && incomingTs < windowManager._lastWindowOrderTimestamps[winId]) {
          return;
        }
        if (windowManager) {
          if (!windowManager._lastWindowOrderTimestamps) windowManager._lastWindowOrderTimestamps = {};
          if (incomingTs) windowManager._lastWindowOrderTimestamps[winId] = incomingTs;
        }
        const win = document.getElementById(winId);
        if (win && windowManager && !isPrivateWindow(winId)) {
          windowManager.bringToFront(win, { remote: true, broadcast: false });
        }
      }
      if (payload.kind === 'window_layout' && (payload.window_id === 'tracer-window' || (ctrl.window_positions_sync !== false && allowedWindows.includes(payload.window_id)))) {
        if (windowManager?.activeDraggingWindowId === payload.window_id) return;
        const win = document.getElementById(payload.window_id);
        if (win && (payload.width || payload.left !== undefined || payload.rx !== undefined || payload.rw !== undefined || payload.is_maximized !== undefined)) {
          const phase = payload.phase || (payload.transient ? 'move' : 'commit');
          const parent = win.parentElement || document.body;
          const parentWidth = parent.clientWidth || window.innerWidth;
          const parentHeight = parent.clientHeight || window.innerHeight;
          const hasNorm = (k) => payload[k] !== undefined && Number.isFinite(Number(payload[k])) && Number(payload[k]) >= 0 && Number(payload[k]) <= 1;
          const resolvedLeft = hasNorm('rx') ? Math.round(Number(payload.rx) * parentWidth) : payload.left;
          const resolvedTop = hasNorm('ry') ? Math.round(Number(payload.ry) * parentHeight) : payload.top;
          const resolvedWidth = hasNorm('rw') ? Math.round(Number(payload.rw) * parentWidth) : payload.width;
          const resolvedHeight = hasNorm('rh') ? Math.round(Number(payload.rh) * parentHeight) : payload.height;
          const resolvedPayload = {
            ...payload,
            left: resolvedLeft,
            top: resolvedTop,
            width: resolvedWidth,
            height: resolvedHeight,
          };

          if (phase === 'move' || phase === 'resize') {
            if (window.remoteWindowMotionRenderer) {
              window.remoteWindowMotionRenderer.handlePacket(resolvedPayload);
            }
            return;
          }

          // Guard against stale out-of-order commit packets
          const winId = payload.window_id;
          const incomingTs = Number(payload.updated_at) || 0;
          if (incomingTs && windowManager?._lastWindowCommitTimestamps?.[winId] && incomingTs < windowManager._lastWindowCommitTimestamps[winId]) {
            return;
          }
          if (windowManager) {
            if (!windowManager._lastWindowCommitTimestamps) windowManager._lastWindowCommitTimestamps = {};
            if (incomingTs) windowManager._lastWindowCommitTimestamps[winId] = incomingTs;
          }

          win.classList.remove(
            'left-16', 'right-8', 'bottom-24', 'left-[610px]', 'top-8', 'top-12', 'top-16', 'top-20',
            'left-1/3', 'left-1/4', 'left-1/2', '-translate-x-1/2', '-translate-y-1/2', 'left-[52vw]', 'top-24'
          );
          win.style.position = 'absolute';
          win.style.transition = 'none';

          if (payload.is_maximized) {
            const top = windowManager ? windowManager.getRoomWindowTopLimit(parent) : 10;
            win.dataset.isMaximized = 'true';
            if (window.remoteWindowMotionRenderer) {
              window.remoteWindowMotionRenderer.finish(winId, 10, top, payload.drag_id || 'legacy');
            }
            win.style.setProperty('left', '10px', 'important');
            win.style.setProperty('top', `${top}px`, 'important');
            win.style.setProperty('width', `${Math.max(280, parentWidth - 20)}px`, 'important');
            win.style.setProperty('height', `${Math.max(180, parentHeight - top - 92)}px`, 'important');
            win.style.setProperty('right', 'auto', 'important');
            win.style.setProperty('bottom', 'auto', 'important');
            win.style.setProperty('max-height', 'none', 'important');
            if (windowManager) windowManager.saveWindowLayout(win, { broadcast: false });
          } else {
            win.dataset.isMaximized = 'false';
            let targetWidth = resolvedWidth ? Math.min(Number(resolvedWidth) || win.offsetWidth, Math.max(280, parentWidth - 20)) : win.offsetWidth;
            let targetLeft = resolvedLeft !== undefined ? Number(resolvedLeft) : (win.offsetLeft || 10);
            targetLeft = Math.max(10, Math.min(parentWidth - targetWidth - 10, targetLeft));

            const topLimit = windowManager ? windowManager.getRoomWindowTopLimit(parent, win, targetLeft) : 10;
            let targetHeight = resolvedHeight ? Math.min(Number(resolvedHeight) || win.offsetHeight, Math.max(180, parentHeight - topLimit - 30)) : win.offsetHeight;
            let targetTop = resolvedTop !== undefined ? Number(resolvedTop) : (win.offsetTop || topLimit);
            if (windowManager) {
              targetTop = windowManager.clampRoomWindowTop(win, parent, targetTop, targetLeft);
            } else {
              targetTop = Math.max(topLimit, Math.min(parentHeight - targetHeight - 10, targetTop));
            }

            // Clamp BEFORE calling finish() so there is no raw-then-clamped visual jump on commit.
            if (window.remoteWindowMotionRenderer) {
              window.remoteWindowMotionRenderer.finish(winId, targetLeft, targetTop, payload.drag_id || 'legacy', targetWidth, targetHeight);
            }
            win.style.setProperty('width', `${targetWidth}px`, 'important');
            win.style.setProperty('height', `${targetHeight}px`, 'important');
            win.style.setProperty('left', `${targetLeft}px`, 'important');
            win.style.setProperty('right', 'auto', 'important');
            win.style.setProperty('top', `${targetTop}px`, 'important');
            win.style.setProperty('bottom', 'auto', 'important');

            if (windowManager) {
              windowManager.ensureRoomWindowAccessible(win);
              windowManager.saveWindowLayout(win, { broadcast: false });
            }
            if (typeof syncCodeEditorScroll === 'function') syncCodeEditorScroll();
          }
        }
      }
      if (payload.kind === 'run_start') {
        if (payload.run_id && completedTerminalRunIds.has(String(payload.run_id))) return;
        const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
        if (payload.page_id && String(payload.page_id).replace(/-/g, '_') !== String(activePid).replace(/-/g, '_')) return;
        setTerminalRunContext(payload.run_id, activePid);
        if (!window.BooStudyPocketOS?.active) {
          switchRoomWorkMode('code', { remote: true });
          window.toggleIdeTerminal?.(true, { remote: true });
          openWindow('terminal-window', { remote: true });
        }
        setExecutionStatus('running');
        const terminalExitStatus = document.getElementById('terminal-exit-status');
        if (terminalExitStatus) terminalExitStatus.textContent = 'Выполняется';
        const termConsole = document.getElementById('terminal-console-output');
        if (termConsole) {
          termConsole.innerHTML = `
            <div class="text-amber-400 font-bold flex items-center gap-2">
              <span class="w-2 h-2 rounded-full bg-amber-400 animate-ping"></span>
              >>> Executing ${payload.file_name || activeFileName} in Python 3.12 environment...
            </div>
          `;
        }
        window.dispatchEvent(new CustomEvent('boostudy:terminal-run-start', { detail: payload }));
      }
      if (payload.kind === 'terminal_drawer_state') {
        if (!window.BooStudyPocketOS?.active) {
          window.applyRemoteIdeTerminalState?.(payload);
        }
        return;
      }
      if (payload.kind === 'turtle_viewport_state') {
        const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
        if (payload.page_id && String(payload.page_id).replace(/-/g, '_') !== String(activePid).replace(/-/g, '_')) return;
        window.BooTurtleViewport?.getActive?.()?.applyRemoteViewState?.(payload);
        return;
      }
      if (payload.kind === 'terminal_output') {
        const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
        if (payload.page_id && String(payload.page_id).replace(/-/g, '_') !== String(activePid).replace(/-/g, '_')) return;
        setTerminalRunContext(payload.run_id, activePid);
        if (payload.run_id) {
          completedTerminalRunIds.add(String(payload.run_id));
          if (completedTerminalRunIds.size > 100) completedTerminalRunIds.delete(completedTerminalRunIds.values().next().value);
        }
        if (!window.BooStudyPocketOS?.active) {
          switchRoomWorkMode('code', { remote: true });
          window.toggleIdeTerminal?.(true, { remote: true });
          openWindow('terminal-window', { remote: true });
        }
        setExecutionStatus('ready');
        const exitCode = payload.exit_code ?? 0;
        const terminalExitStatus = document.getElementById('terminal-exit-status');
        if (terminalExitStatus) terminalExitStatus.textContent = `Код выхода: ${exitCode}`;
        const hasTurtleData = Boolean(payload.turtle_data && typeof payload.turtle_data === 'object');
        const turtleSvg = typeof payload.turtle_svg === 'string' ? payload.turtle_svg : '';
        const turtleB64 = payload.turtle_image_b64 || payload.turtle_png || '';
        const turtleMime = payload.turtle_image_mime || payload.turtle_mime || 'image/png';
        const outputText = payload.output !== undefined && payload.output !== null && String(payload.output) !== ''
          ? String(payload.output)
          : (payload.is_error ? String(payload.stderr || '') : String(payload.stdout || ''));
        const termConsole = document.getElementById('terminal-console-output');
        if (termConsole) {
          const colorClass = payload.is_error ? 'text-rose-400' : 'text-emerald-400';
          const prefix = payload.is_error ? '[Python Error]: ' : '';
          const engineLabel = payload.engine === 'server-python'
            ? (payload.python_version ? `Python ${payload.python_version}` : 'Python 3.12')
            : (payload.engine === 'skulpt' ? 'Skulpt' : 'Python');
          const durationStr = payload.duration || (Number.isFinite(Number(payload.time_ms)) ? (Number(payload.time_ms) / 1000).toFixed(2) : '0.00');
          const imageHtml = (!hasTurtleData && turtleB64)
            ? `<img class="mt-3 max-w-full rounded-lg bg-white" alt="Результат Turtle" src="data:${escapeHtml(turtleMime)};base64,${turtleB64}">`
            : (!hasTurtleData && turtleSvg
              ? `<img class="mt-3 max-w-full rounded-lg bg-white" alt="Результат Turtle" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(turtleSvg)}">`
              : '');
          const bodyHtml = outputText
            ? `<div data-terminal-output-body class="${colorClass} font-bold text-xs whitespace-pre-wrap">${prefix}${escapeHtml(outputText)}</div>`
            : (!hasTurtleData && !turtleB64 && !turtleSvg
              ? `<div data-terminal-output-body class="${colorClass} font-bold text-xs whitespace-pre-wrap">${prefix}(Программа завершилась без вывода print)</div>`
              : '');
          termConsole.innerHTML = `
            <div class="text-slate-500">>>> ${escapeHtml(engineLabel)} · ${escapeHtml(payload.file_name || 'main.py')}</div>
            ${bodyHtml}
            ${payload.output_truncated ? '<div class="text-amber-400 text-xs">Вывод сокращён (превышен лимит 200 КБ)</div>' : ''}
            <div data-boo-turtle-slot></div>
            ${imageHtml}
            <div class="text-slate-400 text-[10px] pt-1">${escapeHtml(engineLabel)} · ${escapeHtml(String(durationStr))} с · Код выхода: ${escapeHtml(String(exitCode))}</div>
          `;
          if (hasTurtleData && window.BooTurtleViewport?.mount) {
            const slot = termConsole.querySelector('[data-boo-turtle-slot]');
            if (slot) {
              const canEmitView = state.role === 'teacher' || Boolean(ctrl.student_code_editing && !ctrl.freeze_student);
              window.BooTurtleViewport.mount(slot, payload.turtle_data, {
                gridStep: Number(payload.step_k) >= 1 ? Number(payload.step_k) : undefined,
                onViewChange: canEmitView ? (viewState) => {
                  window.boostudyLessonControl?.sendUi?.({
                    kind: 'turtle_viewport_state',
                    page_id: activePid,
                    file_name: payload.file_name || 'main.py',
                    ...viewState,
                  });
                } : undefined,
              });
            }
          } else {
            window.BooTurtleViewport?.setActive?.(null);
          }
        }
        window.dispatchEvent(new CustomEvent('boostudy:terminal-output', { detail: payload }));
      }
      if (typeof payload.kind === 'string' && payload.kind.startsWith('tracer_')) {
        window.BooTracer?.applyRemoteState?.(payload);
      }
      if (payload.kind === 'run' && ctrl.auto_open_terminal_on_run === true) {
        if (!window.BooStudyPocketOS?.active) {
          switchRoomWorkMode('code', { remote: true });
          openWindow('terminal-window', { remote: true });
        }
      }
    }

    let lastCodeCursorSentAt = 0;
    let pendingCodeCursorTimer = null;
    function sendCodeCursor(start, end, fileName = activeFileName, options = {}) {
      if (!state.socket || controlState().cursor_sync === false) return;
      const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
      const isHidden = Boolean(options.hidden) || Number(start) < 0;
      const safeStart = isHidden ? -1 : (Number(start) || 0);
      const safeEnd = isHidden ? -1 : (Number(end) || Number(start) || 0);
      const payload = {
        lesson_id: lessonId,
        page_id: activePid,
        file_name: fileName,
        anchor: safeStart,
        head: safeEnd,
        start: safeStart,
        end: safeEnd,
        final: Boolean(options.final || options.immediate),
        hidden: isHidden,
      };
      if (isHidden || options.immediate) {
        clearTimeout(pendingCodeCursorTimer);
        lastCodeCursorSentAt = performance.now();
        state.socket.emit('lesson_code_cursor', payload);
        return;
      }
      const now = performance.now();
      if (now - lastCodeCursorSentAt < 12) {
        clearTimeout(pendingCodeCursorTimer);
        pendingCodeCursorTimer = setTimeout(() => {
          lastCodeCursorSentAt = performance.now();
          state.socket?.emit('lesson_code_cursor', payload);
        }, 12);
        return;
      }
      clearTimeout(pendingCodeCursorTimer);
      lastCodeCursorSentAt = now;
      state.socket.emit('lesson_code_cursor', payload);
    }

    function renderDocument() {
      if (!state.document) return;
      if (!state.document.pages.some((page) => page.id === state.currentPageId)) {
        state.currentPageId = state.document.active_page_id || state.document.pages[0]?.id || null;
        setSelection([]);
      }
      renderPages();
      updatePageSelect();
      renderObjects();
      renderTransform();
      $('#board-grid-toggle')?.classList.toggle('is-active', Boolean(state.document.settings.grid));
      $('#board-grid-toggle')?.setAttribute('aria-pressed', String(Boolean(state.document.settings.grid)));
      $('#board-snap-toggle')?.classList.toggle('is-active', Boolean(state.document.settings.snap));
      $('#board-snap-toggle')?.setAttribute('aria-pressed', String(Boolean(state.document.settings.snap)));
      viewport()?.classList.toggle('is-grid-off', !state.document.settings.grid);
      $('#board-presentation-banner')?.classList.toggle('hidden', state.document.presentation.mode !== 'present');
      renderPresentationControls();
      renderTimer();
      renderTransferControls();
    }

    function setHistory(document, reset = false) {
      if (reset) {
        state.history = [clone(document)];
        state.historyIndex = 0;
        return;
      }
      state.history = state.history.slice(0, state.historyIndex + 1);
      state.history.push(clone(document));
      if (state.history.length > 40) state.history.shift();
      state.historyIndex = state.history.length - 1;
    }

    function queueOperation(operation) {
      state.outbox.push({ ...operation, operation_id: operation.operation_id || uid('op') });
      flushOutbox();
    }

    async function flushOutbox() {
      if (!state.outbox.length || state.inFlight) return;
      const operation = state.outbox[0];
      state.inFlight = operation;
      setSaveState('saving', 'Сохраняем');
      if (state.connected && state.socket) {
        state.socket.emit('whiteboard_operation', { lesson_id: lessonId, client_id: clientId, base_version: state.version, operation });
        return;
      }
      try {
        const response = await fetch(`${boardApi}/operations`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() }, body: JSON.stringify({ lesson_id: lessonId, client_id: clientId, base_version: state.version, operations: [operation] }) });
        const payload = await response.json();
        if (!response.ok) throw Object.assign(new Error(payload.error || 'Не удалось сохранить'), { payload });
        acknowledgeOperation(payload.version);
      } catch (error) {
        if (error.payload?.document) applySnapshot(error.payload.document, error.payload.version, { preserveOutbox: true });
        else if (error.payload) {
          if (state.inFlight) state.outbox = state.outbox.filter((operation) => operation.operation_id !== state.inFlight.operation_id);
          state.inFlight = null;
          setSaveState('offline', error.message || 'Операция отклонена');
          flushOutbox();
        } else {
          state.inFlight = null;
          setSaveState('offline', 'Нужно повторить');
        }
      }
    }

    function acknowledgeOperation(version) {
      const acknowledgedOperation = state.inFlight;
      if (state.outbox[0]?.operation_id === state.inFlight?.operation_id) state.outbox.shift();
      state.version = Math.max(state.version, Number(version || 0));
      state.inFlight = null;
      setSaveState('ready', 'Синхронизировано');
      if (sandboxMode) {
        window.dispatchEvent(new CustomEvent('boostudy:sandbox-whiteboard-saved', {
          detail: { workspaceId: sandboxWorkspaceId, version: state.version, pageId: state.currentPageId },
        }));
      }
      if (acknowledgedOperation?.type === 'control.update') syncCurrentRoomUi(state.document?.presentation?.control);
      if (state.refreshPending && !state.outbox.length) {
        state.refreshPending = false;
        window.setTimeout(() => loadBoard(), 0);
        return;
      }
      flushOutbox();
    }

    function scheduleBoardStrokeCommitRetry() {
      if (state.boardStrokeCommitRetryTimer) {
        clearTimeout(state.boardStrokeCommitRetryTimer);
        state.boardStrokeCommitRetryTimer = null;
      }
      if (!state.pendingBoardStrokeCommits.size) return;
      const firstPending = state.pendingBoardStrokeCommits.values().next().value;
      const nextAttemptAt = firstPending?.nextAttemptAt || 0;
      state.boardStrokeCommitRetryTimer = window.setTimeout(() => {
        state.boardStrokeCommitRetryTimer = null;
        flushPendingBoardStrokeCommits();
      }, Math.max(100, nextAttemptAt - Date.now()));
    }

    function flushPendingBoardStrokeCommits(force = false) {
      if (!state.socket || !state.connected) return;
      if (!state.pendingBoardStrokeCommits.size) {
        scheduleBoardStrokeCommitRetry();
        return;
      }
      const now = Date.now();
      const MAX_IN_FLIGHT = 5;
      const readyBatch = [];
      let inFlightCount = 0;
      for (const [clientStrokeId, item] of state.pendingBoardStrokeCommits.entries()) {
        if (item.inFlight && !force && item.nextAttemptAt > now) {
          inFlightCount += 1;
          continue;
        }
        if (!force && item.nextAttemptAt > now) {
          continue;
        }
        if (inFlightCount + readyBatch.length >= MAX_IN_FLIGHT) {
          break;
        }
        readyBatch.push([clientStrokeId, item]);
      }
      if (readyBatch.length === 1) {
        const [clientStrokeId, item] = readyBatch[0];
        if (!item.opId) {
          item.opId = `stroke_op_${clientId}_${Date.now()}_${++state.boardStrokeCommitSequence}`;
        }
        state.socket.emit('board_stroke', {
          lesson_id: lessonId,
          client_id: clientId,
          client_stroke_id: clientStrokeId,
          op_id: item.opId,
          stroke: item.stroke,
        });
        item.inFlight = true;
        item.attempts += 1;
        item.nextAttemptAt = now + Math.min(30000, 1000 * (2 ** Math.min(item.attempts - 1, 5)));
      } else if (readyBatch.length > 1) {
        const items = readyBatch.map(([clientStrokeId, item]) => {
          if (!item.opId) {
            item.opId = `stroke_op_${clientId}_${Date.now()}_${++state.boardStrokeCommitSequence}`;
          }
          item.inFlight = true;
          item.attempts += 1;
          item.nextAttemptAt = now + Math.min(30000, 1000 * (2 ** Math.min(item.attempts - 1, 5)));
          return {
            client_stroke_id: clientStrokeId,
            op_id: item.opId,
            stroke: item.stroke,
          };
        });
        state.socket.emit('board_strokes_batch', {
          lesson_id: lessonId,
          client_id: clientId,
          items,
        });
      }
      scheduleBoardStrokeCommitRetry();
    }

    function acknowledgeBoardStrokeCommit(payload) {
      if (payload && Number.isFinite(Number(payload.revision)) && Number(payload.revision) > (state.lastBoardRevision || 0)) {
        state.lastBoardRevision = Number(payload.revision);
      }
      if (payload?.versions) {
        window.BooCanvasOverlay?.applyObjectVersionsAck?.(payload.versions);
      }
      const clientStrokeId = String(payload?.client_stroke_id || '');
      const strokeId = String(payload?.stroke_id || '');
      const orderIndex = payload?.board_order_index;
      if (strokeId && Number.isSafeInteger(orderIndex) && orderIndex >= 0) {
        window.BooCanvasOverlay?.applyCommittedStrokeOrder?.(
          strokeId,
          payload?.page_id,
          orderIndex,
        );
      }
      if (clientStrokeId && state.pendingBoardStrokeCommits.delete(clientStrokeId)) {
        flushPendingBoardStrokeCommits(false);
        return;
      }
      if (payload?.op_id) {
        for (const [key, item] of state.pendingBoardStrokeCommits.entries()) {
          if (item?.opId === payload.op_id) {
            state.pendingBoardStrokeCommits.delete(key);
            flushPendingBoardStrokeCommits(false);
            return;
          }
        }
      }
    }

    function cancelPendingBoardStrokeCommits(strokeIds) {
      const deletedIds = new Set((Array.isArray(strokeIds) ? strokeIds : [])
        .map((strokeId) => String(strokeId || '')).filter(Boolean));
      if (!deletedIds.size || !state.pendingBoardStrokeCommits.size) return;
      state.pendingBoardStrokeCommits.forEach((item, clientStrokeId) => {
        const strokeId = String(item?.stroke?.id || clientStrokeId);
        if (deletedIds.has(clientStrokeId) || deletedIds.has(strokeId)) {
          state.pendingBoardStrokeCommits.delete(clientStrokeId);
        }
      });
      scheduleBoardStrokeCommitRetry();
    }

    function commit(operation, options = {}) {
      if (!state.document || (!state.canEdit && !['presentation.update', 'control.update'].includes(operation.type))) return;
      if (operation.type === 'control.update' && !state.canPresent) return;
      try {
        const previousPageId = state.currentPageId;
        const next = options.alreadyApplied ? state.document : applyClientOperation(state.document, operation);
        state.document = next;
        if (operation.type === 'page.activate') {
          state.currentPageId = operation.page_id;
          setSelection([]);
          if (sandboxMode && previousPageId && previousPageId !== operation.page_id) {
            window.onLessonPageSwitch?.(previousPageId, operation.page_id);
          }
        }
        if (sandboxMode && operation.type === 'page.delete' && !next.pages.some((page) => page.id === state.currentPageId)) {
          state.currentPageId = next.active_page_id || next.pages[0]?.id || null;
          if (previousPageId && state.currentPageId) window.onLessonPageSwitch?.(previousPageId, state.currentPageId);
        }
        if (options.history !== false) setHistory(next);
        renderDocument();
        if (operation.type === 'page.activate' || operation.type === 'presentation.update' || operation.type === 'control.update') sendPresenceUpdate();
        queueOperation(operation);
      } catch (error) {
        setSaveState('offline', error.message || 'Операция отменена');
      }
    }

    function applySnapshot(document, version = state.version, options = {}) {
      const pending = options.preserveOutbox ? [...state.outbox] : [];
      state.document = clone(document);
      state.version = Number(version || 0);
      if (sandboxMode) {
        state.role = trainerOsConfig.sandbox_is_staff ? 'teacher' : 'owner';
        state.canEdit = !sandboxReadOnly;
        state.canPresent = false;
      }
      if (Number.isFinite(Number(options.serverNow))) state.serverOffset = Number(options.serverNow) - Date.now();
      const pageExists = state.document.pages?.some((p) => p.id === state.currentPageId);
      if (!pageExists) {
        state.currentPageId = state.document.active_page_id;
      }
      state.followPaused = false;
      setSelection([]);
      state.outbox = [];
      state.inFlight = null;
      pending.forEach((operation) => {
        try { state.document = applyClientOperation(state.document, operation); }
        catch (_) { /* сервер повторно сообщит об ошибке конкретной операции */ }
      });
      state.outbox = pending;
      setHistory(state.document, true);
      renderDocument();
      renderPermissionUi();
      renderCodePermission();
      setSaveState('ready', pending.length ? 'Повторяем изменения' : 'Синхронизировано');
      if (pending.length) flushOutbox();
    }

    function worldPoint(event) {
      const rect = viewport().getBoundingClientRect();
      return { x: (event.clientX - rect.left - state.panX) / state.scale, y: (event.clientY - rect.top - state.panY) / state.scale };
    }

    function capturePointer(target, event) {
      if (!target?.setPointerCapture || event.pointerId == null) return;
      try { target.setPointerCapture(event.pointerId); } catch (_) { /* указатель мог завершиться до захвата */ }
    }

    function createObjectAt(event, geometry = null) {
      const point = worldPoint(event);
      const frame = frameAt(point);
      const base = { id: uid('object'), x: snap(geometry?.x ?? point.x), y: snap(geometry?.y ?? point.y), width: Math.max(24, snap(geometry?.width ?? 220)), height: Math.max(24, snap(geometry?.height ?? 120)), rotation: 0, z_index: Date.now(), locked: false, data: {} };
      const definitions = {
        text: { type: 'text', width: 260, height: 80, data: { text: 'Новый текст' } },
        sticky: { type: 'sticky', data: { text: 'Новая заметка' } },
        comment: { type: 'comment', width: 240, height: 100, data: { text: 'Комментарий для обсуждения' } },
        shape: { type: 'shape', data: { shape: state.pendingShape || 'rect' } }
      };
      const definition = definitions[state.tool];
      if (!definition) return;
      if (frame) definition.data = { ...definition.data, frame_id: frame.id };
      commit({ type: 'object.create', page_id: state.currentPageId, object: { ...base, ...definition } });
      setSelection([base.id], base.id);
      renderObjects();
      updateTool('select');
    }

    function createDraggedObject(type, start, end) {
      const x = snap(Math.min(start.x, end.x));
      const y = snap(Math.min(start.y, end.y));
      const width = Math.max(24, snap(Math.abs(end.x - start.x)));
      const height = Math.max(24, snap(Math.abs(end.y - start.y)));
      if (type === 'arrow') {
        const frame = frameAt({ x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 });
        const object = { id: uid('object'), type: 'arrow', x, y, width, height, rotation: 0, z_index: Date.now(), locked: false, data: { start: { x: start.x - x, y: start.y - y }, end: { x: end.x - x, y: end.y - y }, ...(frame ? { frame_id: frame.id } : {}) } };
        commit({ type: 'object.create', page_id: state.currentPageId, object });
        setSelection([object.id], object.id);
      } else if (type === 'shape') {
        const frame = frameAt({ x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 });
        const object = { id: uid('object'), type: 'shape', x, y, width, height, rotation: 0, z_index: Date.now(), locked: false, data: { shape: state.pendingShape || 'rect', ...(frame ? { frame_id: frame.id } : {}) } };
        commit({ type: 'object.create', page_id: state.currentPageId, object });
        setSelection([object.id], object.id);
      } else if (type === 'frame') {
        const object = { id: uid('object'), type: 'frame', x, y, width, height, rotation: 0, z_index: Math.max(1, Date.now() - 100000), locked: false, data: { label: 'Новый фрейм', color: '#818cf8' } };
        commit({ type: 'object.create', page_id: state.currentPageId, object });
        setSelection([object.id], object.id);
      }
      renderObjects();
      updateTool('select');
    }

    function startCreation(event) {
      if (!['arrow', 'frame', 'shape'].includes(state.tool) || !state.canEdit || event.button !== 0) return;
      const point = worldPoint(event);
      state.creating = { type: state.tool, start: point, current: point };
      capturePointer(viewport(), event);
      renderCreationPreview();
    }

    function renderCreationPreview() {
      const viewportNode = viewport();
      if (!viewportNode || !state.creating) return;
      let preview = $('#board-creation-preview');
      if (!preview) {
        preview = document.createElement('div');
        preview.id = 'board-creation-preview';
        viewportNode.appendChild(preview);
      }
      const start = state.creating.start;
      const current = state.creating.current;
      const x = Math.min(start.x, current.x);
      const y = Math.min(start.y, current.y);
      const width = Math.max(24, Math.abs(current.x - start.x));
      const height = Math.max(24, Math.abs(current.y - start.y));
      preview.style.cssText = `left:${x * state.scale + state.panX}px;top:${y * state.scale + state.panY}px;width:${width * state.scale}px;height:${height * state.scale}px;`;
      preview.className = `board-creation-preview is-${state.creating.type}`;
      if (state.creating.type === 'arrow') {
        const sx = (start.x - x) * state.scale;
        const sy = (start.y - y) * state.scale;
        const ex = (current.x - x) * state.scale;
        const ey = (current.y - y) * state.scale;
        const angle = Math.atan2(ey - sy, ex - sx);
        const head = 9;
        const left = { x: ex - head * Math.cos(angle - Math.PI / 6), y: ey - head * Math.sin(angle - Math.PI / 6) };
        const right = { x: ex - head * Math.cos(angle + Math.PI / 6), y: ey - head * Math.sin(angle + Math.PI / 6) };
        preview.innerHTML = `<svg viewBox="0 0 ${Math.max(24, width * state.scale)} ${Math.max(24, height * state.scale)}" preserveAspectRatio="none"><line x1="${sx}" y1="${sy}" x2="${ex}" y2="${ey}"></line><polygon points="${ex},${ey} ${left.x},${left.y} ${right.x},${right.y}"></polygon></svg>`;
      } else if (state.creating.type === 'shape') {
        preview.classList.add(`is-shape-${state.pendingShape || 'rect'}`);
        preview.innerHTML = '';
      } else {
        preview.innerHTML = '<span>Фрейм</span>';
      }
    }

    function stopCreation() {
      if (!state.creating) return;
      const creation = state.creating;
      state.creating = null;
      $('#board-creation-preview')?.remove();
      const isClick = Math.max(Math.abs(creation.current.x - creation.start.x), Math.abs(creation.current.y - creation.start.y)) < 8;
      const end = creation.type === 'shape' && isClick
        ? { x: creation.start.x + 220, y: creation.start.y + 120 }
        : creation.current;
      createDraggedObject(creation.type, creation.start, end);
    }

    function startObjectDrag(event, item) {
      if (state.tool !== 'select' || event.button !== 0 || isGlobalSpacePressed) return;
      if (state.dragging) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.shiftKey) toggleSelection(item.id);
      else if (!state.selectedIds.includes(item.id)) setSelection([item.id], item.id);
      const selectedSet = new Set(state.selectedIds);
      document.querySelectorAll('#board-object-layer .board-object').forEach((element) => element.classList.toggle('is-selected', selectedSet.has(element.dataset.objectId)));
      renderSelectionOverlay();
      if (item.locked || !state.canEdit) return;
      const point = worldPoint(event);
      const ids = frameDescendants(state.selectedIds.length ? state.selectedIds : [item.id]);
      state.dragging = { startX: point.x, startY: point.y, moved: false, items: ids.map((id) => {
        const selected = objectById(id);
        return selected ? { id, x: selected.x || 0, y: selected.y || 0, points: selected.type === 'stroke' ? clone(selected.data?.points || []) : null } : null;
      }).filter(Boolean) };
      capturePointer(viewport(), event);
      window.addEventListener('pointermove', dragObject);
      window.addEventListener('pointerup', stopObjectDrag, { once: true });
    }

    function dragObject(event) {
      if (!state.dragging) return;
      const point = worldPoint(event);
      const dx = point.x - state.dragging.startX;
      const dy = point.y - state.dragging.startY;
      if (Math.abs(dx) > .5 || Math.abs(dy) > .5) state.dragging.moved = true;
      let hasStroke = false;
      state.dragging.items.forEach((entry) => {
        const item = objectById(entry.id);
        if (!item || item.locked) return;
        if (item.type === 'stroke') {
          item.data.points = entry.points.map((strokePoint) => ({ x: strokePoint.x + dx, y: strokePoint.y + dy }));
          hasStroke = true;
        } else {
          item.x = snap(entry.x + dx);
          item.y = snap(entry.y + dy);
          const el = document.querySelector(`.board-object[data-object-id="${item.id}"]`);
          if (el) {
            el.style.left = `${item.x}px`;
            el.style.top = `${item.y}px`;
          }
        }
      });
      renderSelectionOverlay();
      if (hasStroke) renderCanvas();

      // Realtime live stream to observers during drag
      const now = performance.now();
      if (state.socket && (now - (state.lastObjectDragEmitAt || 0) > 28)) {
        state.lastObjectDragEmitAt = now;
        const liveItems = state.dragging.items.map((entry) => {
          const item = objectById(entry.id);
          if (!item || item.locked) return null;
          return {
            id: item.id,
            x: item.x,
            y: item.y,
            points: item.type === 'stroke' ? item.data?.points : null,
          };
        }).filter(Boolean);
        if (liveItems.length) {
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'object_drag',
            objects: liveItems,
            page_id: state.currentPageId,
          });
        }
      }
    }

    function stopObjectDrag() {
      if (!state.dragging) return;
      const dragging = state.dragging;
      const updates = dragging.items.map((entry) => {
        const item = objectById(entry.id);
        if (!item || item.locked) return null;
        return item.type === 'stroke'
          ? { object_id: item.id, patch: { data: { ...item.data, points: clone(item.data.points) } } }
          : { object_id: item.id, patch: { x: item.x, y: item.y } };
      }).filter(Boolean);
      window.removeEventListener('pointermove', dragObject);
      state.dragging = null;
      if (!dragging.moved) return;
      if (updates.length) commit({ type: 'object.batch', page_id: state.currentPageId, updates }, { alreadyApplied: true });
    }

    function startResize(event) {
      event.preventDefault();
      event.stopPropagation();
      const item = objectById();
      if (!item || item.locked || !state.canEdit) return;
      const point = worldPoint(event);
      state.resizing = { itemId: item.id, startX: point.x, startY: point.y, width: item.width || objectBounds(item).width, height: item.height || objectBounds(item).height, bounds: objectBounds(item), points: item.type === 'stroke' ? clone(item.data?.points || []) : null };
      capturePointer(event.currentTarget, event);
      window.addEventListener('pointermove', resizeObject);
      window.addEventListener('pointerup', stopResize, { once: true });
    }

    function resizeObject(event) {
      const item = objectById(state.resizing?.itemId);
      if (!item || !state.resizing) return;
      const point = worldPoint(event);
      const width = Math.max(40, snap(state.resizing.width + point.x - state.resizing.startX));
      const height = Math.max(32, snap(state.resizing.height + point.y - state.resizing.startY));
      if (item.type === 'stroke' && state.resizing.points.length) {
        const bounds = state.resizing.bounds;
        const scaleX = width / Math.max(1, state.resizing.width);
        const scaleY = height / Math.max(1, state.resizing.height);
        item.data.points = state.resizing.points.map((strokePoint) => ({ x: bounds.x + (strokePoint.x - bounds.x) * scaleX, y: bounds.y + (strokePoint.y - bounds.y) * scaleY }));
        renderCanvas();
      } else {
        item.width = width;
        item.height = height;
        if (item.type === 'arrow') {
          item.data.start = { x: 0, y: item.height / 2 };
          item.data.end = { x: item.width, y: item.height / 2 };
        }
        const el = document.querySelector(`.board-object[data-object-id="${item.id}"]`);
        if (el) {
          el.style.width = `${Math.max(24, width)}px`;
          el.style.height = `${Math.max(24, height)}px`;
        }
      }
      renderSelectionOverlay();

      // Realtime live stream to observers during resize
      const now = performance.now();
      if (state.socket && (now - (state.lastObjectResizeEmitAt || 0) > 28)) {
        state.lastObjectResizeEmitAt = now;
        state.socket.emit('board_action', {
          lesson_id: lessonId,
          action: 'object_resize',
          object_id: item.id,
          width: item.width,
          height: item.height,
          page_id: state.currentPageId,
        });
      }
    }

    function stopResize() {
      const item = objectById(state.resizing?.itemId);
      if (item && state.resizing) {
        if (state.socket) {
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'object_resize',
            object_id: item.id,
            width: item.width,
            height: item.height,
            page_id: state.currentPageId,
          });
        }
        const patch = item.type === 'stroke' ? { data: { ...item.data, points: clone(item.data.points) } } : { width: item.width, height: item.height, ...(item.type === 'arrow' ? { data: clone(item.data) } : {}) };
        commit({ type: 'object.update', page_id: state.currentPageId, object_id: item.id, patch }, { alreadyApplied: true });
      }
      state.resizing = null;
      window.removeEventListener('pointermove', resizeObject);
    }

    function renderSelectionMarquee() {
      const marquee = $('#board-selection-marquee');
      const area = viewport();
      if (!marquee || !area || !state.marquee) return;
      const start = state.marquee.start;
      const current = state.marquee.current;
      const left = Math.min(start.x, current.x) * state.scale + state.panX;
      const top = Math.min(start.y, current.y) * state.scale + state.panY;
      const width = Math.abs(current.x - start.x) * state.scale;
      const height = Math.abs(current.y - start.y) * state.scale;
      marquee.classList.remove('hidden');
      marquee.style.left = `${left}px`;
      marquee.style.top = `${top}px`;
      marquee.style.width = `${width}px`;
      marquee.style.height = `${height}px`;
    }

    function startSelectionMarquee(event) {
      if (event.button !== 0) return;
      const point = worldPoint(event);
      state.marquee = { start: point, current: point, additive: event.shiftKey, moved: false };
      capturePointer(viewport(), event);
      renderSelectionMarquee();
    }

    function moveSelectionMarquee(event) {
      if (!state.marquee) return;
      const point = worldPoint(event);
      state.marquee.current = point;
      state.marquee.moved = state.marquee.moved || Math.abs(point.x - state.marquee.start.x) > 4 || Math.abs(point.y - state.marquee.start.y) > 4;
      renderSelectionMarquee();
    }

    function stopSelectionMarquee() {
      if (!state.marquee) return;
      const current = state.marquee;
      const bounds = { x: Math.min(current.start.x, current.current.x), y: Math.min(current.start.y, current.current.y), width: Math.abs(current.current.x - current.start.x), height: Math.abs(current.current.y - current.start.y) };
      const page = pageById();
      const matching = current.moved ? (page?.objects || []).filter((item) => intersects(objectBounds(item), bounds)).map((item) => item.id) : [];
      setSelection(current.additive ? [...state.selectedIds, ...matching] : matching, matching[0] || null);
      state.marquee = null;
      $('#board-selection-marquee')?.classList.add('hidden');
      renderObjects();
    }

    function showLocalLaser(point) {
      const layer = getLaserLayer();
      if (!layer) return;
      const screen = screenPoint(point);
      let laser = $('#board-local-laser');
      if (!laser) {
        laser = document.createElement('div');
        laser.id = 'board-local-laser';
        laser.className = 'board-local-laser';
        layer.appendChild(laser);
      }
      positionLaserElement(laser, screen);
      clearTimeout(state.laserTimer);
      state.laserTimer = setTimeout(() => laser.remove(), 700);
    }

    function stopRemoteCameraAnimation() {
      if (state.remoteCameraRaf) {
        cancelAnimationFrame(state.remoteCameraRaf);
        state.remoteCameraRaf = null;
      }
      state.remoteCameraTarget = null;
      state.remoteCameraEase = null;
    }
    window.stopRemoteCameraAnimation = stopRemoteCameraAnimation;

    function startRemoteCameraLerp(targetX, targetY, targetScale, durationMs = 0) {
      if (durationMs > 0) {
        if (state.remoteCameraRaf) {
          cancelAnimationFrame(state.remoteCameraRaf);
          state.remoteCameraRaf = null;
        }
        state.remoteCameraTarget = null;
        const startX = Number(state.panX) || 0;
        const startY = Number(state.panY) || 0;
        const startScale = Number(state.scale) || 1;
        state.remoteCameraEase = {
          startAt: performance.now(),
          duration: durationMs,
          sx: startX, sy: startY, ss: startScale,
          tx: targetX, ty: targetY, ts: targetScale,
        };
      } else {
        state.remoteCameraEase = null;
        state.remoteCameraTarget = { x: targetX, y: targetY, s: targetScale };
      }
      if (state.remoteCameraRaf) return;
      state.remoteCameraLastAt = performance.now();
      const tick = (now) => {
        if (state.remoteCameraEase) {
          const e = state.remoteCameraEase;
          const t = Math.min(1, Math.max(0, (now - e.startAt) / e.duration));
          const k = 1 - Math.pow(1 - t, 3); // cubic ease-out
          const x = e.sx + (e.tx - e.sx) * k;
          const y = e.sy + (e.ty - e.sy) * k;
          const s = e.ss + (e.ts - e.ss) * k;
          state.panX = x; state.panY = y; state.scale = s;
          renderTransform();
          window.BooCanvasOverlay?.setCamera?.(x, y, s, false);
          if (t >= 1) {
            state.remoteCameraEase = null;
            state.remoteCameraRaf = null;
            sendStudentViewport(true);
            return;
          }
          state.remoteCameraRaf = requestAnimationFrame(tick);
          return;
        }
        const target = state.remoteCameraTarget;
        if (!target) {
          state.remoteCameraRaf = null;
          return;
        }
        const dt = Math.min(0.05, Math.max(0.001, (now - state.remoteCameraLastAt) / 1000));
        state.remoteCameraLastAt = now;
        const dx = target.x - (Number(state.panX) || 0);
        const dy = target.y - (Number(state.panY) || 0);
        const ds = target.s - (Number(state.scale) || 1);
        const done = Math.abs(dx) < 0.35 && Math.abs(dy) < 0.35 && Math.abs(ds) < 0.001;
        if (done) {
          state.panX = target.x; state.panY = target.y; state.scale = target.s;
          state.remoteCameraTarget = null;
          state.remoteCameraRaf = null;
          renderTransform();
          window.BooCanvasOverlay?.setCamera?.(target.x, target.y, target.s, false);
          return;
        }
        const alpha = 1 - Math.exp(-18 * dt);
        const nx = (Number(state.panX) || 0) + dx * alpha;
        const ny = (Number(state.panY) || 0) + dy * alpha;
        const ns = (Number(state.scale) || 1) + ds * alpha;
        state.panX = nx; state.panY = ny; state.scale = ns;
        renderTransform();
        window.BooCanvasOverlay?.setCamera?.(nx, ny, ns, false);
        state.remoteCameraRaf = requestAnimationFrame(tick);
      };
      state.remoteCameraRaf = requestAnimationFrame(tick);
    }

    function startBoardPan(event) {
      if (event.button !== 0 && event.button !== 1) return;
      event.preventDefault();
      stopRemoteCameraAnimation();
      state.lastLocalCameraGestureAt = performance.now();
      if (!state.canPresent && shouldFollowTeacherPage()) {
        state.followPaused = true;
        sendPresenceUpdate();
        renderPresentationControls();
      }
      state.panning = { startX: event.clientX, startY: event.clientY, panX: state.panX, panY: state.panY };
      viewport().style.cursor = 'grabbing';
      capturePointer(viewport(), event);
    }

    function schedulePanLiveCamera() {
      if (!state.canPresent || controlState().canvas_sync === false) return;
      if (state.panCameraRaf) return;
      state.panCameraRaf = requestAnimationFrame(() => {
        state.panCameraRaf = null;
        const now = performance.now();
        if (state.lastPanCameraSentAt && now - state.lastPanCameraSentAt < 33) {
          clearTimeout(state.trailingCameraTimer);
          state.trailingCameraTimer = setTimeout(() => {
            state.trailingCameraTimer = null;
            state.lastPanCameraSentAt = performance.now();
            sendLiveCamera();
          }, Math.max(4, 33 - (now - state.lastPanCameraSentAt)));
          return;
        }
        state.lastPanCameraSentAt = now;
        sendLiveCamera();
      });
    }

    function moveBoardPan(event) {
      if (!state.panning) return;
      state.lastLocalCameraGestureAt = performance.now();
      state.panX = state.panning.panX + event.clientX - state.panning.startX;
      state.panY = state.panning.panY + event.clientY - state.panning.startY;
      renderTransform();
      schedulePanLiveCamera();
    }

    function stopBoardPan() {
      if (!state.panning) return;
      state.panning = null;
      state.lastLocalCameraGestureAt = performance.now();
      if (state.panCameraRaf) {
        cancelAnimationFrame(state.panCameraRaf);
        state.panCameraRaf = null;
      }
      viewport().style.cursor = '';
      if (typeof window.BooCanvasOverlay?.saveCameraState === 'function') {
        window.BooCanvasOverlay.saveCameraState();
      }
      if (state.canPresent && controlState().canvas_sync !== false) {
        sendLiveCamera();
        commit({ type: 'presentation.update', presentation: { camera: { pan_x: state.panX, pan_y: state.panY, scale: state.scale } } });
      } else if (state.role === 'student') {
        sendStudentViewport(true);
      }
    }

    function sendLiveCamera(options = {}) {
      if (!state.socket || !state.canPresent || controlState().canvas_sync === false) return;
      state.liveCameraSeq = (state.liveCameraSeq || 0) + 1;
      const force = Boolean(options && options.force);
      emitRealtime('whiteboard_live_camera', {
        lesson_id: lessonId,
        client_id: state.clientId || clientId,
        page_id: state.currentPageId,
        frame_id: state.document.presentation.frame_id || null,
        seq: state.liveCameraSeq,
        force,
        camera: { pan_x: state.panX, pan_y: state.panY, scale: state.scale },
      }, force);
    }
    window.booForceSyncLiveCamera = () => {
      if (!state.canPresent || controlState().canvas_sync === false) return;
      const cam = window.BooCanvasOverlay?.getCameraState?.();
      if (cam && Number.isFinite(Number(cam.panX)) && Number.isFinite(Number(cam.panY))) {
        state.panX = Number(cam.panX);
        state.panY = Number(cam.panY);
        if (Number.isFinite(Number(cam.zoom))) state.scale = Number(cam.zoom);
      }
      sendLiveCamera({ force: true });
    };

    function sendPresenceUpdate() {
      if (!state.socket) return;
      state.socket.emit('whiteboard_presence_update', {
        lesson_id: lessonId,
        page_id: state.currentPageId,
        follow: shouldFollowTeacherPage() && !state.followPaused,
      });
    }

    function scheduleCameraCommit() {
      if (!state.canPresent || controlState().canvas_sync === false) return;
      clearTimeout(state.cameraCommitTimer);
      state.cameraCommitTimer = setTimeout(() => {
        state.cameraCommitTimer = null;
        commit({ type: 'presentation.update', presentation: { camera: { pan_x: state.panX, pan_y: state.panY, scale: state.scale } } });
      }, 180);
    }

    function sendLiveLaser(point, visible = true) {
      if (!state.socket || !state.canPresent) return;
      state.laserLatest = { point, visible };
      if (state.laserRaf) return;
      state.laserRaf = requestAnimationFrame(() => {
        state.laserRaf = null;
        const latest = state.laserLatest;
        if (!latest || !state.socket) return;
        emitRealtime('whiteboard_live_laser', { lesson_id: lessonId, page_id: state.currentPageId, pointer: latest.point, visible: latest.visible });
      });
    }

    function emitRealtime(eventName, payload, reliable = false) {
      if (!state.socket) return;
      const socket = !reliable && state.socket.volatile ? state.socket.volatile : state.socket;
      socket.emit(eventName, payload);
    }

    function sendLiveStroke(phase, points = []) {
      if (!state.socket || !state.drawing) return;
      const drawing = state.drawing;
      emitRealtime('whiteboard_live_stroke', {
        lesson_id: lessonId,
        stroke_id: drawing.strokeId,
        page_id: state.currentPageId,
        frame_id: drawing.frameId || null,
        phase,
        seq: drawing.seq,
        points: Array.isArray(points) ? points : [],
        style: { color: drawing.color, size: drawing.size, opacity: drawing.opacity, eraser: drawing.eraser },
      }, phase !== 'move');
    }

    function flushLiveStroke() {
      const drawing = state.drawing;
      if (!drawing) return;
      if (state.liveStrokeRaf) {
        cancelAnimationFrame(state.liveStrokeRaf);
        state.liveStrokeRaf = null;
      }
      const points = drawing.pendingPoints.splice(0);
      if (points.length) {
        drawing.seq += 1;
        sendLiveStroke('move', points);
      }
    }

    function flushLiveStrokeFrame() {
      state.liveStrokeRaf = null;
      const drawing = state.drawing;
      if (!drawing) return;
      const now = performance.now();
      if (now - (drawing.lastSentAt || 0) < 16) {
        state.liveStrokeRaf = requestAnimationFrame(flushLiveStrokeFrame);
        return;
      }
      const points = drawing.pendingPoints.splice(0);
      if (!points.length) return;
      drawing.lastSentAt = now;
      drawing.seq += 1;
      sendLiveStroke('move', points);
    }

    function queueLiveStrokePoint(point) {
      if (!state.drawing) return;
      state.drawing.pendingPoints.push(point);
      if (!state.liveStrokeRaf) state.liveStrokeRaf = requestAnimationFrame(flushLiveStrokeFrame);
    }

    function receiveLiveStroke(payload) {
      if (!payload?.stroke_id || Number(payload.lesson_id) !== Number(lessonId)) return;
      if (payload.page_id && state.currentPageId && payload.page_id !== state.currentPageId) {
        state.currentPageId = payload.page_id;
      }
      const id = payload.stroke_id;
      if (payload.phase === 'cancel') {
        delete state.liveStrokes[id];
        clearTimeout(state.liveStrokeTimers[id]);
        scheduleLiveStrokesRender();
        return;
      }
      if (controlState().live_strokes === false && state.role !== 'teacher') return;
      if (payload.phase === 'start' || !state.liveStrokes[id]) {
        state.liveStrokes[id] = {
          points: [],
          breakBeforeIndexes: [],
          page_id: payload.page_id || payload.stroke?.page_id || state.currentPageId || 'page_1',
          layer: payload.layer || payload.stroke?.layer || 'student',
          type: ['shape', 'connector'].includes(String(payload.style?.type || '')) ? String(payload.style.type) : 'stroke',
          shape: String(payload.style?.shape || ''),
          color: payload.style?.color || '#4f46e5',
          size: Number(payload.style?.size) || 4,
          opacity: Number(payload.style?.opacity ?? 1),
          eraser: Boolean(payload.style?.eraser),
          lastSeq: -1,
        };
      }
      const stroke = state.liveStrokes[id];
      const packetResult = window.BooStudyLiveStrokePreview.applyPacket(stroke, payload);
      if (!packetResult.accepted) return;
      if (payload.phase === 'end') {
        clearTimeout(state.liveStrokeTimers[id]);
        state.liveStrokeTimers[id] = setTimeout(() => {
          delete state.liveStrokes[id];
          scheduleLiveStrokesRender();
        }, 900);
      }
      scheduleLiveStrokesRender();
    }

    function clearLiveStrokePreview(strokeId) {
      const id = String(strokeId || '');
      if (!id || !state.liveStrokes?.[id]) return;
      delete state.liveStrokes[id];
      clearTimeout(state.liveStrokeTimers[id]);
      delete state.liveStrokeTimers[id];
      scheduleLiveStrokesRender();
    }

    function startDrawing(event) {
      if (!['pen', 'highlighter', 'eraser'].includes(state.tool) || !state.canEdit || event.button !== 0) return;
      const point = worldPoint(event);
      const settings = brushSettings();
      state.drawing = { strokeId: uid('live-stroke'), seq: 0, frameId: frameAt(point)?.id || null, points: [point], pendingPoints: [], lastSentAt: 0, color: settings.color, size: settings.size, opacity: settings.opacity, eraser: state.tool === 'eraser' };
      capturePointer(viewport(), event);
      sendLiveStroke('start', [point]);
      renderCanvasPreview();
    }

    function drawMove(event) {
      if (state.drawing) {
        const samples = typeof event.getCoalescedEvents === 'function' ? event.getCoalescedEvents() : [event];
        samples.forEach((sample) => {
          const point = worldPoint(sample);
          state.drawing.points.push(point);
          queueLiveStrokePoint(point);
        });
        renderCanvasPreview();
      }
      if (state.tool === 'laser') {
        const laserPoint = worldPoint(event);
        showLocalLaser(laserPoint);
        sendLiveLaser(laserPoint);
      }
      const point = worldPoint(event);
      state.pointerLatest = point;
      if (state.socket && !trainerOsConfig.room_mode && controlState().cursor_sync !== false && !state.pointerRaf) {
        state.pointerRaf = requestAnimationFrame(() => {
          state.pointerRaf = null;
          const now = performance.now();
          if (state.socket && state.pointerLatest && now - state.lastPointerSentAt >= 16) {
            state.lastPointerSentAt = now;
            emitRealtime('whiteboard_pointer', { lesson_id: lessonId, page_id: state.currentPageId, pointer: state.pointerLatest });
          }
        });
      }
      const status = $('#board-pointer-position');
      if (status) status.textContent = `X ${Math.round(point.x)} · Y ${Math.round(point.y)}`;
    }

    function renderCanvasPreview() {
      renderCanvas();
      const canvas = $('#whiteboard-canvas');
      if (!canvas || !state.drawing) return;
      const context = canvas.getContext('2d');
      const ratio = window.devicePixelRatio || 1;
      context.save();
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.translate(state.panX, state.panY);
      context.scale(state.scale, state.scale);
      context.globalCompositeOperation = state.drawing.eraser ? 'destination-out' : 'source-over';
      context.strokeStyle = state.drawing.color;
      context.globalAlpha = state.drawing.opacity;
      context.lineWidth = state.drawing.size;
      context.lineCap = 'round';
      context.beginPath();
      context.moveTo(state.drawing.points[0].x, state.drawing.points[0].y);
      state.drawing.points.slice(1).forEach((point) => context.lineTo(point.x, point.y));
      context.stroke();
      context.restore();
    }

    function stopDrawing() {
      if (!state.drawing) return;
      const drawing = state.drawing;
      const firstPoint = drawing.points?.[0];
      const frame = firstPoint ? frameAt(firstPoint) : null;
      flushLiveStroke();
      drawing.seq += 1;
      sendLiveStroke('end', []);
      const stroke = { id: uid('stroke'), type: 'stroke', x: 0, y: 0, width: 2400, height: 1600, rotation: 0, z_index: 2, locked: false, data: { ...clone(drawing), ...(frame ? { frame_id: frame.id } : {}) } };
      delete stroke.data.strokeId;
      delete stroke.data.seq;
      delete stroke.data.frameId;
      state.drawing = null;
      commit({ type: 'object.create', page_id: state.currentPageId, object: stroke });
    }

    function cancelDrawing() {
      if (!state.drawing) return;
      if (state.liveStrokeRaf) cancelAnimationFrame(state.liveStrokeRaf);
      state.liveStrokeRaf = null;
      sendLiveStroke('cancel');
      state.drawing = null;
      renderCanvas();
    }

    let activeBoardPopoverTrigger = null;

    function positionBoardToolPopover(popover, trigger) {
      const rail = $('#board-tool-rail');
      if (!popover || !trigger || !rail) return;
      activeBoardPopoverTrigger = trigger;
      const railRect = rail.getBoundingClientRect();
      const triggerRect = trigger.getBoundingClientRect();
      const margin = 8;
      const compact = window.matchMedia('(max-width: 1199px)').matches;
      const viewportHeight = Math.min(window.innerHeight, window.visualViewport?.height || window.innerHeight);
      const systemBarBottom = $('.lesson-os-system-bar')?.getBoundingClientRect().bottom || 0;
      const safeTop = Math.max(margin, systemBarBottom + margin);
      popover.style.position = compact ? 'fixed' : 'absolute';
      popover.style.right = 'auto';
      popover.style.bottom = 'auto';
      popover.style.maxWidth = `calc(100vw - ${margin * 2}px)`;
      popover.style.maxHeight = `${Math.max(120, viewportHeight - safeTop - margin)}px`;
      popover.style.overflowX = 'hidden';
      popover.style.overflowY = 'auto';
      popover.style.top = '0px';
      popover.style.left = '0px';
      const width = popover.getBoundingClientRect().width;
      const height = popover.getBoundingClientRect().height;
      const left = Math.max(margin, Math.min(triggerRect.left, window.innerWidth - width - margin));
      let top = railRect.bottom + margin;
      if (top + height > viewportHeight - margin) {
        top = Math.max(safeTop, Math.min(railRect.top - height - margin, viewportHeight - height - margin));
      }
      popover.style.left = compact ? `${left}px` : `${left - railRect.left}px`;
      popover.style.top = compact ? `${top}px` : `${top - railRect.top}px`;
    }

    let boardToolPopoverPositionFrame = null;
    function repositionOpenBoardToolPopover() {
      if (boardToolPopoverPositionFrame !== null) return;
      boardToolPopoverPositionFrame = requestAnimationFrame(() => {
        boardToolPopoverPositionFrame = null;
        if (!activeBoardPopoverTrigger?.isConnected) return;
        const popover = ['#board-shape-menu', '#board-brush-menu']
          .map((selector) => $(selector))
          .find((menu) => menu && !menu.classList.contains('hidden'));
        if (popover) positionBoardToolPopover(popover, activeBoardPopoverTrigger);
      });
    }

    function updateTool(tool) {
      state.tool = tool;
      document.querySelectorAll('[data-board-tool]').forEach((button) => {
        const active = button.dataset.boardTool === tool && (!button.dataset.boardShapePreset || button.dataset.boardShapePreset === state.pendingShape);
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-pressed', String(active));
      });
      const labels = { select: 'Выбор', pan: 'Рука', pen: 'Перо', highlighter: 'Маркер', eraser: 'Ластик', text: 'Текст', sticky: 'Стикер', shape: 'Фигура', arrow: 'Стрелка', frame: 'Фрейм', comment: 'Комментарий', laser: 'Лазер' };
      $('#board-active-tool').textContent = labels[tool] || tool;
      viewport()?.classList.toggle('is-pan-mode', tool === 'pan');
      $('#board-object-layer')?.classList.toggle('is-input-transparent', tool !== 'select');
      $('#board-shape-menu')?.classList.toggle('hidden', tool !== 'shape');
      document.querySelectorAll('#board-tool-rail [data-board-tool="shape"]:not([data-board-shape-preset])')
        .forEach((button) => button.setAttribute('aria-expanded', String(tool === 'shape' && !$('#board-shape-menu')?.classList.contains('hidden'))));
      const drawingTool = ['pen', 'highlighter', 'eraser'].includes(tool);
      $('#board-brush-menu')?.classList.toggle('hidden', !drawingTool);
      if (drawingTool) {
        renderBrushMenu();
        const trigger = document.querySelector(`#board-tool-rail > [data-board-tool="${tool}"]`) || $('#board-more-tools-toggle');
        positionBoardToolPopover($('#board-brush-menu'), trigger);
      }
    }

    function bindBoardTooltips() {
      const tooltip = $('#board-tooltip');
      if (!tooltip) return;
      const targets = document.querySelectorAll('#board-nav-toggle, #board-command-bar button, #board-tool-rail button, #board-pages-panel button, #board-inspector button, #board-statusbar button, #board-dock [role="button"]');
      const hide = () => {
        tooltip.classList.remove('is-visible');
        tooltip.setAttribute('aria-hidden', 'true');
      };
      const show = (target) => {
        if (target.disabled) return;
        const text = target.getAttribute('title') || target.getAttribute('aria-label') || target.textContent.trim();
        if (!text) return;
        tooltip.textContent = text;
        tooltip.classList.add('is-visible');
        tooltip.setAttribute('aria-hidden', 'false');
        const rect = target.getBoundingClientRect();
        const margin = 8;
        const left = Math.min(Math.max(margin, rect.left + (rect.width - tooltip.offsetWidth) / 2), window.innerWidth - tooltip.offsetWidth - margin);
        const above = rect.top >= tooltip.offsetHeight + 16;
        tooltip.style.left = `${left}px`;
        tooltip.style.top = `${above ? rect.top - tooltip.offsetHeight - 8 : rect.bottom + 8}px`;
      };
      targets.forEach((target) => {
        if (target.dataset.tooltipBound) return;
        target.dataset.tooltipBound = 'true';
        target.addEventListener('pointerenter', () => show(target));
        target.addEventListener('pointerleave', hide);
        target.addEventListener('focus', () => show(target));
        target.addEventListener('blur', hide);
        target.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') event.preventDefault();
          if (event.repeat) return;
          if (event.key === ' ' && lessonRoomKeyboard?.isBoardActive()) return;
          if (event.key === 'Enter' || event.key === ' ') target.click();
        });
      });
      window.addEventListener('resize', hide, { passive: true });
    }

    function applyServerOperation(operation, version) {
      if (operation.client_id === clientId) return;
      if (operation.type === 'page.activate' && !shouldFollowTeacherPage()) {
        state.version = Math.max(state.version, Number(version || 0));
        return;
      }
      try { state.document = applyClientOperation(state.document, operation); } catch (error) { setSaveState('offline', error.message); return; }
      if (operation.type === 'page.activate') {
        const prevPageId = state.currentPageId;
        if (!state.canPresent && shouldFollowTeacherPage()) state.followPaused = false;
        state.currentPageId = operation.page_id;
        setSelection([]);
        if (prevPageId && prevPageId !== operation.page_id && typeof window.onLessonPageSwitch === 'function') {
          window.onLessonPageSwitch(prevPageId, operation.page_id);
        }
      }
      if (operation.type === 'presentation.update') {
        state.followPaused = false;
        if (!state.canPresent && operation.presentation?.page_id) {
          state.currentPageId = operation.presentation.page_id;
          state.document.active_page_id = operation.presentation.page_id;
          setSelection([]);
        }
      }
      if (operation.type === 'control.update') {
        window.dispatchEvent(new CustomEvent('boostudy:control-updated', { detail: operation.control }));
      }
      state.version = Math.max(state.version, Number(version || 0));
      renderDocument();
    }

    function mountLessonCanvasOverlay() {
      if ((!trainerOsConfig.room_mode && !trainerOsConfig.sandbox_mode) || trainerOsConfig.homework_mode) return;
      const board = document.getElementById('whiteboard-canvas-viewport');
      if (!board) return;
      if (!window.BooCanvasOverlay || typeof window.BooCanvasOverlay.openIn !== 'function') {
        setTimeout(mountLessonCanvasOverlay, 60);
        return;
      }
      board.classList.add('has-overlay');
      const legacyLiveCanvas = document.getElementById('board-live-canvas');
      if (legacyLiveCanvas) {
        legacyLiveCanvas.style.display = 'block';
        legacyLiveCanvas.style.pointerEvents = 'none';
      }
      const legacyCanvas = document.getElementById('whiteboard-canvas');
      if (legacyCanvas) legacyCanvas.style.display = 'none';
      const cursorLayer = document.getElementById('board-cursor-layer');
      if (cursorLayer) cursorLayer.style.display = 'none';

      let initialTaskId = trainerOsConfig.lesson_id;
      let initialContextType = 'lesson';
      let initialContextId = trainerOsConfig.lesson_id;
      try {
        const rawTasks = typeof trainerOsConfig.classwork_tasks === 'string'
          ? JSON.parse(trainerOsConfig.classwork_tasks || '[]')
          : trainerOsConfig.classwork_tasks;
        const tasks = Array.isArray(rawTasks) ? rawTasks : [];
        if (tasks.length > 0 && tasks[0]) {
          initialTaskId = tasks[0].task_id || tasks[0].lesson_task_id || trainerOsConfig.lesson_id;
          initialContextType = 'lesson_task';
          initialContextId = tasks[0].lesson_task_id || trainerOsConfig.lesson_id;
        }
      } catch (_) {}
      if (trainerOsConfig.sandbox_mode && trainerOsConfig.sandbox_workspace_id) {
        window.BooCanvasOverlay.setContext?.(null, 'sandbox_workspace', Number(trainerOsConfig.sandbox_workspace_id));
      } else if (initialTaskId) {
        window.BooCanvasOverlay.setContext(Number(initialTaskId), initialContextType, initialContextId ? Number(initialContextId) : null);
      }
      window.BooCanvasOverlay.openIn(board);
      if (trainerOsConfig.sandbox_mode) {
        window.BooCanvasOverlay.load?.();
        const flushSandboxCanvas = () => {
          try { window.BooCanvasOverlay?.save?.(); } catch (_) {}
        };
        window.addEventListener('pagehide', flushSandboxCanvas);
        window.addEventListener('beforeunload', flushSandboxCanvas);
        document.querySelector('a[href*="/sandbox"]')?.addEventListener('click', flushSandboxCanvas, true);
      }
      requestAnimationFrame(() => {
        window.dispatchEvent(new Event('resize'));
      });
    }

    function connectCanvasOverlaySync() {
      if (!window.BooCanvasOverlay?.setRealtimeSync) {
        setTimeout(connectCanvasOverlaySync, 150);
        return;
      }
      mountLessonCanvasOverlay();
      window.BooCanvasOverlay.setUserId?.(trainerOsConfig.user_id || trainerOsConfig.viewer_id);
      const handleLaser = (pointer, visible, meta = {}) => {
        if (!state.socket || !state.connected) return;
        const activePid = window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId || 'page_1';
        state.currentPageId = activePid;
        const now = performance.now();
        if (visible && !meta?.isStart && state.lastLaserSentAt && (now - state.lastLaserSentAt < 25)) {
          return;
        }
        state.lastLaserSentAt = now;
        state.socket.emit('whiteboard_live_laser', {
          lesson_id: lessonId,
          client_id: clientId,
          page_id: activePid,
          pointer: pointer,
          visible: visible !== false,
          color: meta?.color,
          width: meta?.width,
          is_start: Boolean(meta?.isStart),
          is_hover: Boolean(meta?.isHover),
        });
        return;
      };

      function handleCanvasLiveStroke(phase, data, force = false) {
        const stroke = data?.stroke || (data?.points ? data : null);
        const strokeId = data?.stroke_id || stroke?.id;
        if (!strokeId) return;
        if (phase === 'start' || phase === 'move') {
          state.activeLiveStrokeForReconnect = { id: String(strokeId), stroke: clone(stroke) };
        } else if (state.activeLiveStrokeForReconnect?.id === String(strokeId)) {
          state.activeLiveStrokeForReconnect = null;
        }
        if ((phase === 'end' || phase === 'cancel')) {
          state.liveStrokeReconnectPending = false;
        } else if (phase === 'start' && state.liveStrokeReconnectPending
          && state.socket?.connected && state.connected) {
          state.liveStrokeReconnectPending = false;
        }
        if (!state.socket || !state.connected) return;
        if (controlState().live_strokes === false && state.role !== 'teacher') return;
        if (phase === 'move' && state.liveStrokeReconnectPending) {
          state.liveStrokeReconnectPending = false;
          handleCanvasLiveStroke('start', stroke, true);
          return;
        }

        if (!(state.liveStrokePendingFrames instanceof Map)) state.liveStrokePendingFrames = new Map();
        if (!(state.liveStrokeFlushTimers instanceof Map)) state.liveStrokeFlushTimers = new Map();
        const clearPendingFrame = () => {
          clearTimeout(state.liveStrokeFlushTimers.get(strokeId));
          state.liveStrokeFlushTimers.delete(strokeId);
          state.liveStrokePendingFrames.delete(strokeId);
        };
        if (phase === 'end' || phase === 'cancel') {
          const pendingData = state.liveStrokePendingFrames.get(strokeId);
          clearPendingFrame();
          if (phase === 'end' && pendingData) handleCanvasLiveStroke('move', pendingData, true);
        }

        const hasCumulativePoints = Array.isArray(stroke?.points);
        const allPoints = hasCumulativePoints ? stroke.points : (Array.isArray(data?.points) ? data.points : []);
        const isGeometryPreview = stroke?.type === 'shape' || stroke?.type === 'connector';
        const maxLivePoints = 8192;
        const liveStrokeThrottleMs = 33;
        const boundedPointCount = Math.min(allPoints.length, maxLivePoints);
        if (!(state.liveStrokeSentPointCounts instanceof Map)) state.liveStrokeSentPointCounts = new Map();
        const sentPointCount = phase === 'start' ? 0 : Number(state.liveStrokeSentPointCounts.get(strokeId) || 0);
        const bufferedCount = hasCumulativePoints ? Math.max(0, boundedPointCount - sentPointCount) : allPoints.length;
        const now = performance.now();
        const elapsedSinceLastFrame = now - Number(state.lastLiveStrokeSentAt || 0);
        // Flush every ~33 ms OR immediately when >= 8 new points accumulated.
        if (phase === 'move' && !force && bufferedCount < 8 && state.lastLiveStrokeSentAt && elapsedSinceLastFrame < liveStrokeThrottleMs) {
          state.liveStrokePendingFrames.set(strokeId, data);
          if (!state.liveStrokeFlushTimers.has(strokeId)) {
            const timer = setTimeout(() => {
              state.liveStrokeFlushTimers.delete(strokeId);
              const pendingData = state.liveStrokePendingFrames.get(strokeId);
              state.liveStrokePendingFrames.delete(strokeId);
              if (pendingData) handleCanvasLiveStroke('move', pendingData);
            }, Math.max(0, liveStrokeThrottleMs - elapsedSinceLastFrame));
            state.liveStrokeFlushTimers.set(strokeId, timer);
          }
          return;
        }
        const points = hasCumulativePoints
          ? (isGeometryPreview
            ? allPoints.slice(phase === 'start' ? 0 : Math.max(0, boundedPointCount - 1), boundedPointCount)
            : allPoints.slice(sentPointCount, Math.min(boundedPointCount, sentPointCount + 128)))
          : allPoints.slice(0, 128);
        if (phase === 'move' && points.length === 0) return;
        state.lastLiveStrokeSentAt = now;
        state.strokeLiveSeq = (state.strokeLiveSeq || 0) + 1;
        const style = {
          color: stroke?.color || '#4f46e5',
          size: Number(stroke?.size || stroke?.width) || 4,
          opacity: Number(stroke?.opacity ?? 1),
          eraser: Boolean(stroke?.eraser) || stroke?.tool === 'eraser' || stroke?.tool === 'eraser_stroke',
        };
        if (stroke?.type === 'shape' || stroke?.type === 'connector') {
          style.type = stroke.type;
          if (typeof stroke.shape === 'string') style.shape = stroke.shape;
        }
        const pageId = stroke?.page_id || window.BooCanvasOverlay?.getCurrentPageId?.() || state.currentPageId || 'page_1';
        // On phase==='end', send only lightweight tail_points (<=16) instead of duplicating the full 350 KB stroke.points array.
        const liveSocket = phase === 'move' && state.socket.volatile ? state.socket.volatile : state.socket;
        if (phase === 'end') {
          const tailPoints = points.slice(-16).map((p) => ({ x: Number(p.x), y: Number(p.y) }));
          liveSocket.emit('whiteboard_live_stroke', {
            lesson_id: lessonId,
            client_id: clientId,
            page_id: pageId,
            stroke_id: strokeId,
            phase: 'end',
            seq: state.strokeLiveSeq,
            tail_points: tailPoints,
            style,
          });
        } else {
          liveSocket.emit('whiteboard_live_stroke', {
            lesson_id: lessonId,
            client_id: clientId,
            page_id: pageId,
            stroke_id: strokeId,
            phase,
            seq: state.strokeLiveSeq,
            start_index: isGeometryPreview ? 0 : sentPointCount,
            points,
            style,
          });
        }
        if (phase === 'end' || phase === 'cancel') {
          state.liveStrokeSentPointCounts.delete(strokeId);
        } else if (hasCumulativePoints) {
          state.liveStrokeSentPointCounts.set(strokeId, isGeometryPreview ? 1 : sentPointCount + points.length);
        }
      }

      state.resumeActiveLiveStroke = () => {
        const stroke = state.activeLiveStrokeForReconnect?.stroke;
        if (stroke) handleCanvasLiveStroke('start', stroke, true);
      };

      window.BooCanvasOverlay.setRealtimeSync({
        onLaserMove: handleLaser,
        onLaserLive: handleLaser,
        onStrokePreviewLocal: (phase, stroke) => {
          if (phase === 'end' || phase === 'cancel') {
            const strokeId = String(stroke?.id || stroke?.stroke_id || '');
            if (strokeId && state.liveStrokes[strokeId]) {
              delete state.liveStrokes[strokeId];
              clearTimeout(state.liveStrokeTimers[strokeId]);
              delete state.liveStrokeTimers[strokeId];
              scheduleLiveStrokesRender();
            }
          }
          // Render the active local stroke directly on BooCanvasOverlay's base canvas
          // during pointerdown/pointermove so it is always visible at any zoom/page
          // with exact brush fidelity (remote live strokes still use #board-live-canvas).
          return false;
        },
        onStrokeLive: handleCanvasLiveStroke,
        onStrokeCommit: (stroke) => {
          if (!stroke || typeof stroke !== 'object') return;
          const strokeId = String(stroke.id || uid('stroke-commit'));
          const baseClientStrokeId = String(stroke.client_stroke_id || strokeId);
          let clientStrokeId = baseClientStrokeId;
          while (state.pendingBoardStrokeCommits.has(clientStrokeId)) {
            state.boardStrokeCommitSequence += 1;
            clientStrokeId = `${baseClientStrokeId}:revision:${state.boardStrokeCommitSequence}`;
          }
          state.pendingBoardStrokeCommits.set(clientStrokeId, {
            stroke: { ...stroke, id: strokeId },
            opId: `stroke_op_${clientId}_${Date.now()}_${++state.boardStrokeCommitSequence}`,
            inFlight: false,
            attempts: 0,
            nextAttemptAt: 0,
          });
          flushPendingBoardStrokeCommits();
        },
        onObjectLock: (pageId, ids, dragId) => {
          if (!state.socket || !state.connected || !Array.isArray(ids) || !ids.length) return;
          state.socket.emit('board_object_lock', {
            lesson_id: lessonId,
            page_id: pageId,
            ids,
            drag_id: dragId,
          });
        },
        onObjectUnlock: (pageId, ids, dragId) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_object_unlock', {
            lesson_id: lessonId,
            page_id: pageId,
            ids,
            drag_id: dragId,
          });
        },
        onObjectTransform: (transformPayload) => {
          if (!state.socket || !state.connected || !transformPayload) return;
          emitRealtime('board_object_transform', {
            lesson_id: lessonId,
            ...transformPayload,
          }, false);
        },
        onStrokesUpdate: (strokes, meta = {}) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'update',
            client_instance_id: clientId,
            client_sequence: ++boardUpdateSequence,
            op_id: meta.op_id || null,
            drag_id: meta.drag_id || null,
            strokes: strokes,
          });
        },
        onStrokesOrderChange: (pageId, strokeIds, selectedStrokeIds) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'reorder',
            page_id: pageId,
            stroke_ids: strokeIds,
            selected_stroke_ids: selectedStrokeIds,
          });
        },
        onStrokesDelete: (strokeIds) => {
          if (!state.socket || !state.connected) return;
          cancelPendingBoardStrokeCommits(strokeIds);
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'delete',
            stroke_ids: strokeIds,
          });
        },
        onBoardClear: () => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'clear',
          });
        },
        onPageCreate: (page) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'page_create',
            page: page,
          });
        },
        onPageDelete: (pageId) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'page_delete',
            page_id: pageId,
          });
        },
        onPageSwitch: (pageId) => {
          state.currentPageId = pageId;
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'page_switch',
            page_id: pageId,
          });
        },
        onPageBackground: (pageId, background) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'page_bg',
            page_id: pageId,
            background: background,
          });
        },
        onPageRename: (pageId, title) => {
          if (!state.socket || !state.connected) return;
          state.socket.emit('board_action', {
            lesson_id: lessonId,
            action: 'page_rename',
            page_id: pageId,
            title: title,
          });
        },
        onCameraChange: (panX, panY, scale, broadcast = true) => {
          state.panX = panX;
          state.panY = panY;
          state.scale = scale;
          renderTransform();
          if (state.canPresent || state.role === 'teacher' || trainerOsConfig.is_studio_teacher) {
            renderStudentViewportIndicators();
          }
          if (broadcast === false) return;
          // Local user camera gesture: pause incoming follow smoothly for student
          if (state.role !== 'teacher' && !state.canPresent) {
            state.lastLocalCameraGestureAt = performance.now();
            state.followPaused = true;
            sendStudentViewport();
            return;
          }
          if (!state.socket || !state.connected) return;
          if (controlState().canvas_sync === false) return;
          clearTimeout(state.trailingCameraTimer);
          const now = performance.now();
          const emitCamera = () => {
            state.lastLiveCameraSentAt = performance.now();
            state.liveCameraSeq = (state.liveCameraSeq || 0) + 1;
            emitRealtime('whiteboard_live_camera', {
              lesson_id: lessonId,
              client_id: clientId,
              page_id: state.currentPageId,
              camera: { pan_x: panX, pan_y: panY, scale: scale },
              seq: state.liveCameraSeq,
            }, false);
          };
          if (!state.lastLiveCameraSentAt || (now - state.lastLiveCameraSentAt >= 33)) {
            emitCamera();
          } else {
            state.trailingCameraTimer = setTimeout(emitCamera, Math.max(4, 33 - (now - state.lastLiveCameraSentAt)));
          }
        },
      });
      window.BooCanvasOverlay.setPendingCommitsProvider?.(() => {
        const list = [];
        state.pendingBoardStrokeCommits.forEach((item) => {
          if (item && item.stroke && item.stroke.id) list.push(item.stroke);
        });
        return list;
      });
      window.BooCanvasOverlay.setReadOnly(!state.canEdit);
      // Do not overwrite BooCanvasOverlay camera with default (0, 0, 1) on startup/reconnect!
      if (typeof window.BooCanvasOverlay.getCamera === 'function') {
        const curCam = window.BooCanvasOverlay.getCamera();
        if (curCam && Number.isFinite(curCam.scale) && curCam.scale > 0) {
          state.panX = Number.isFinite(curCam.offsetX) ? curCam.offsetX : 0;
          state.panY = Number.isFinite(curCam.offsetY) ? curCam.offsetY : 0;
          state.scale = curCam.scale;
        }
      }
    }

    function setupSocket() {
      if (sandboxMode) return;
      if (typeof window.io !== 'function') return;
      if (state.socket) return;
      try {
        state.socket = window.io('/lesson', {
          path: '/socket.io',
          transports: ['polling', 'websocket'],
          upgrade: true,
          reconnection: true,
          reconnectionDelay: 500,
          reconnectionDelayMax: 2000,
          reconnectionAttempts: Infinity,
          timeout: 10000,
        });
        window.boostudyLessonSocket = state.socket;

        // Creator/admin-only network impairment simulator (defaults to 'off' on every reload, never persisted).
        if (trainerOsConfig.is_admin_or_creator && !window.BooNetSim) {
          const NETSIM_PRESETS = {
            off: { key: 'off', label: 'Выкл', rtt: 0, jitter: 0, drop: 0, reorder: 0 },
            normal: { key: 'normal', label: 'Обычный ученик', rtt: 90, jitter: 25, drop: 0, reorder: 0 },
            wifi: { key: 'wifi', label: 'Слабый Wi-Fi', rtt: 180, jitter: 55, drop: 3, reorder: 2 },
            '3g': { key: '3g', label: 'Жёсткий 3G', rtt: 320, jitter: 90, drop: 8, reorder: 5 },
          };
          const SIM_EVENTS = new Set([
            'whiteboard_live_camera',
            'whiteboard_viewport',
            'whiteboard_live_stroke',
            'board_object_transform',
            'board_action',
            'board_stroke',
            'board_strokes_batch',
            'lesson_room_ui',
          ]);
          const VOLATILE_EVENTS = new Set([
            'whiteboard_live_camera',
            'whiteboard_viewport',
            'board_object_transform',
          ]);
          let currentProfile = NETSIM_PRESETS.off;
          const renderBadge = () => {
            const existing = document.getElementById('boo-netsim-badge');
            if (currentProfile.key === 'off') {
              existing?.remove();
              return;
            }
            let badge = existing;
            if (!badge) {
              badge = document.createElement('div');
              badge.id = 'boo-netsim-badge';
              badge.style.cssText = 'position:fixed;bottom:14px;left:14px;z-index:1350;pointer-events:auto;display:flex;align-items:center;gap:8px;padding:6px 10px;border-radius:999px;background:#fef3c7;border:1px solid #f59e0b;color:#92400e;font-size:11px;font-weight:700;box-shadow:0 8px 20px rgba(146,64,14,.18);';
              const text = document.createElement('span');
              text.className = 'boo-netsim-badge-text';
              const closeBtn = document.createElement('button');
              closeBtn.type = 'button';
              closeBtn.textContent = '×';
              closeBtn.title = 'Выключить симулятор сети';
              closeBtn.style.cssText = 'background:transparent;border:none;color:#92400e;font-size:14px;line-height:1;cursor:pointer;padding:0 2px;font-weight:800;';
              closeBtn.addEventListener('click', () => window.BooNetSim.setPreset('off'));
              badge.append(text, closeBtn);
              document.body.appendChild(badge);
            }
            const label = badge.querySelector('.boo-netsim-badge-text');
            if (label) {
              label.textContent = `NetSim: ${currentProfile.rtt}±${currentProfile.jitter}ms · ${currentProfile.drop}% drop`;
            }
          };
          const computeDelay = (p, isVolatile) => {
            const half = p.rtt / 2;
            const jit = (Math.random() * 2 - 1) * p.jitter;
            let delay = Math.max(0, Math.round(half + jit));
            if (!isVolatile && p.reorder > 0 && Math.random() * 100 < p.reorder) {
              delay += 60 + Math.round(Math.random() * 120);
            }
            return delay;
          };
          const isVolatilePacket = (ev, args) => {
            if (VOLATILE_EVENTS.has(ev)) return true;
            const payload = args && args[0];
            if (ev === 'whiteboard_live_stroke' && payload && payload.phase === 'move') return true;
            if (ev === 'lesson_room_ui' && payload && (payload.phase === 'move' || payload.phase === 'resize' || payload.transient === true)) return true;
            return false;
          };
          const wrapDispatch = (fn, ctx, ev, args, isVolatile) => {
            const p = currentProfile;
            if (p.key === 'off' || !SIM_EVENTS.has(ev)) {
              return fn.apply(ctx, args);
            }
            if (isVolatile && p.drop > 0 && Math.random() * 100 < p.drop) {
              return undefined;
            }
            const delay = computeDelay(p, isVolatile);
            if (delay <= 0) return fn.apply(ctx, args);
            setTimeout(() => { fn.apply(ctx, args); }, delay);
            return undefined;
          };
          const origEmit = state.socket.emit.bind(state.socket);
          const origOn = state.socket.on.bind(state.socket);
          state.socket.emit = (ev, ...args) => {
            return wrapDispatch(origEmit, state.socket, ev, [ev, ...args], isVolatilePacket(ev, args));
          };
          state.socket.on = (ev, listener) => {
            if (typeof listener !== 'function' || !SIM_EVENTS.has(ev)) {
              return origOn(ev, listener);
            }
            return origOn(ev, (...args) => {
              wrapDispatch(listener, state.socket, ev, args, isVolatilePacket(ev, args));
            });
          };
          window.BooNetSim = {
            presets: NETSIM_PRESETS,
            getProfile: () => ({ ...currentProfile }),
            setPreset: (key) => {
              currentProfile = NETSIM_PRESETS[key] || NETSIM_PRESETS.off;
              renderBadge();
              window.dispatchEvent(new CustomEvent('boostudy:netsim-changed', { detail: { ...currentProfile } }));
              return { ...currentProfile };
            },
            computeDelay,
          };
        }
        const presenceWindows = ['code-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'task-window', 'files-window', 'video-window'];
        const presenceLabels = { 'code-window': 'Код', 'terminal-window': 'Терминал', 'tracer-window': 'Трассировка', 'notes-window': 'Заметки', 'theory-window': 'Теория', 'task-window': 'Задание', 'files-window': 'Файлы', 'video-window': 'Звонок' };
        const presenceIcons = { 'code-window': 'ph-code', 'terminal-window': 'ph-terminal-window', 'tracer-window': 'ph-git-branch', 'notes-window': 'ph-note-pencil', 'theory-window': 'ph-book-open-text', 'task-window': 'ph-check-square-offset', 'files-window': 'ph-folder-open', 'video-window': 'ph-video-camera' };
        const studentWindowStates = new Map();
        const renderStudentWindowPresence = () => {
          const list = document.getElementById('student-window-presence-list');
          const preview = document.getElementById('student-window-presence-preview');
          const summary = document.getElementById('student-window-presence-summary');
          if (!list || !preview || !summary) return;
          list.replaceChildren();
          preview.replaceChildren();
          const students = [...studentWindowStates.values()];
          if (!students.length) { summary.textContent = 'Ожидаем подключение'; return; }
          const openCount = students.reduce((count, student) => count + student.windows.filter(item => item.status === 'open').length, 0);
          summary.textContent = students.length === 1 ? `${students[0].name} · ${openCount} открыто` : `${students.length} ученика · ${openCount} открыто`;
          const renderIcon = (item) => {
            const icon = document.createElement('span');
            icon.className = `lesson-window-presence-icon is-${item.status}`;
            icon.title = `${presenceLabels[item.id] || item.id}: ${item.status === 'open' ? 'открыто' : item.status === 'minimized' ? 'свёрнуто' : 'закрыто'}`;
            icon.setAttribute('aria-label', icon.title);
            const glyph = document.createElement('i');
            glyph.className = `ph-bold ${presenceIcons[item.id] || 'ph-square'}`;
            glyph.setAttribute('aria-hidden', 'true');
            icon.appendChild(glyph);
            return icon;
          };
          students[0].windows.filter(item => item.status !== 'closed').slice(0, 4).forEach(item => preview.appendChild(renderIcon(item)));
          students.forEach(student => {
            const group = document.createElement('section');
            group.className = 'lesson-window-presence-student';
            const name = document.createElement('strong');
            name.textContent = student.name;
            const grid = document.createElement('div');
            grid.className = 'lesson-window-presence-grid';
            student.windows.forEach(item => {
              const cell = document.createElement('div');
              cell.className = 'lesson-window-presence-cell';
              cell.appendChild(renderIcon(item));
              const label = document.createElement('span');
              label.textContent = presenceLabels[item.id] || item.id;
              cell.appendChild(label);
              grid.appendChild(cell);
            });
            group.append(name, grid);
            list.appendChild(group);
          });
        };
        document.getElementById('student-window-presence-toggle')?.addEventListener('click', (event) => {
          const list = document.getElementById('student-window-presence-list');
          const open = list?.classList.toggle('hidden') === false;
          event.currentTarget.setAttribute('aria-expanded', String(open));
        });
        let presenceTimer = null;
        const publishWindowPresence = () => {
          if (state.role !== 'student' || !state.socket?.connected) return;
          const pageId = String(window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId || 'page_1');
          const windows = presenceWindows.map((id) => {
            const node = document.getElementById(id);
            const status = !node || node.classList.contains('hidden') || getComputedStyle(node).display === 'none'
              ? 'closed' : node.dataset.isMinimized === 'true' ? 'minimized' : 'open';
            return { id, status, page_id: pageId };
          });
          state.socket.emit('lesson_room_ui', { lesson_id: lessonId, kind: 'window_presence', windows });
        };
        if (state.role === 'student') {
          const observer = new MutationObserver(() => {
            clearTimeout(presenceTimer);
            presenceTimer = setTimeout(publishWindowPresence, 130);
          });
          presenceWindows.forEach((id) => {
            const node = document.getElementById(id);
            if (node) observer.observe(node, { attributes: true, attributeFilter: ['class', 'style', 'data-is-minimized'] });
          });
          window.addEventListener('boostudy:lesson-page-changed', publishWindowPresence);
          window.addEventListener('boostudy:request-window-presence', publishWindowPresence);
        }
        state.socket.on('lesson_window_presence', (payload) => {
          if (state.role !== 'teacher' || Number(payload?.lesson_id) !== Number(lessonId)) return;
          if (!Array.isArray(payload.windows)) return;
          studentWindowStates.set(String(payload.user_id), { name: payload.name || 'Ученик', windows: payload.windows });
          renderStudentWindowPresence();
        });
        let joinedLessonSocketId = null;
        const joinLessonRooms = () => {
          if (!state.socket?.connected || !state.socket.id || joinedLessonSocketId === state.socket.id) return;
          joinedLessonSocketId = state.socket.id;
          state.connected = true;
          setSaveState('ready', 'Синхронизировано');
          if (typeof virtualFS === 'object' && virtualFS) {
            Object.keys(virtualFS).forEach((fname) => {
              if (previousFileCode[fname] === undefined) {
                previousFileCode[fname] = String(virtualFS[fname] || '');
              }
            });
          }
          try {
            renderCodePermission();
            renderPermissionUi();
          } catch (e) {
            console.warn('[OS] Non-fatal UI permission render warning during connect:', e);
          }
          const sendWhiteboardJoin = () => {
            const activePid = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId || 'page_1';
            state.socket.emit('join_lesson', { lesson_id: lessonId, skip_board_snapshot: true });
            state.socket.emit('whiteboard_join', {
              lesson_id: lessonId,
              client_id: clientId,
              page_id: activePid,
              follow: shouldFollowTeacherPage() && !state.followPaused,
              last_board_revision: state.lastBoardRevision || 0,
              skip_whiteboard_snapshot: Boolean(state.httpBootstrapDone),
            });
            state.socket.emit('lesson_code_join', {
              lesson_id: lessonId,
              page_id: activePid,
              file_name: activeFileName,
              code: virtualFS[activeFileName] || '',
              files: virtualFS,
              open_tabs: openTabs,
              base_revision: currentRevision,
            });
            flushOutbox();
            connectCanvasOverlaySync();
            if (state.role === 'student') sendStudentViewport(true);
            if (state.role === 'student') setTimeout(publishWindowPresence, 200);
            if (state.role === 'teacher') setTimeout(() => sendRoomUi({ kind: 'window_presence_request' }), 200);
          };
          if (!state.httpBootstrapDone && initialBoardLoadPromise) {
            Promise.race([
              initialBoardLoadPromise,
              new Promise((resolve) => setTimeout(resolve, 4000)),
            ]).finally(() => {
              if (state.socket?.connected) sendWhiteboardJoin();
            });
          } else {
            sendWhiteboardJoin();
          }
        };
        state.socket.on('connect', () => {
          state.connected = true;
          joinLessonRooms();
          state.resumeActiveLiveStroke?.();
          flushPendingBoardStrokeCommits(true);
        });
        state.socket.on('reconnect', () => {
          // Handled idempotently by connect event without duplicate emissions
          state.connected = true;
          setSaveState('ready', 'Синхронизировано');
        });
        state.socket.on('disconnect', () => {
          state.liveStrokeReconnectPending = Boolean(state.activeLiveStrokeForReconnect?.stroke);
          joinedLessonSocketId = null;
          state.connected = false;
          setSaveState('offline', 'Ожидаем сеть');
          setVfsSaveStatus('offline', 'Офлайн (локально)');
        });
        if (state.socket.connected) {
          joinLessonRooms();
          flushPendingBoardStrokeCommits();
        }
        state.socket.on('whiteboard_snapshot', (payload) => { if (payload.document) applySnapshot(payload.document, payload.version, { serverNow: payload.server_now, preserveOutbox: Boolean(state.outbox.length || state.inFlight) }); });
        state.socket.on('whiteboard_ack', (payload) => acknowledgeOperation(payload.version));
        state.socket.on('board_ack', acknowledgeBoardStrokeCommit);
        state.socket.on('whiteboard_operations', (payload) => {
          (payload.operations || []).forEach((operation) => applyServerOperation({ ...operation, client_id: payload.client_id }, payload.version));
        });
        state.socket.on('whiteboard_conflict', (payload) => {
          if (payload.document) applySnapshot(payload.document, payload.version, { preserveOutbox: true });
          else { state.inFlight = null; setSaveState('offline', 'Доска обновлена'); }
        });
        state.socket.on('whiteboard_error', (payload) => {
          showReaction(payload?.message || 'Операция отклонена');
          if (payload?.operation_id && state.inFlight?.operation_id === payload.operation_id) {
            state.outbox = state.outbox.filter((operation) => operation.operation_id !== state.inFlight.operation_id);
            state.inFlight = null;
            flushOutbox();
          }
        });
        state.socket.on('whiteboard_control', (payload) => {
          if (Number(payload.lesson_id) !== Number(lessonId) || !state.document || !payload.presentation) return;
          const prevCanvasSync = controlState().canvas_sync !== false;
          state.document.presentation = { ...state.document.presentation, ...payload.presentation };
          const nextCtrl = controlState();
          if (!prevCanvasSync && nextCtrl.canvas_sync !== false) {
            state.followPaused = false;
          }
          if (state.role === 'student') {
            state.canEdit = !nextCtrl.freeze_student && !nextCtrl.board_locked && nextCtrl.student_editing !== false;
            window.BooCanvasOverlay?.setReadOnly?.(!state.canEdit);
          }
          renderDocument();
          renderCodePermission();
          if (typeof renderPermissionUi === 'function') renderPermissionUi();
          window.dispatchEvent(new CustomEvent('boostudy:control-updated'));
        });
        state.socket.on('lesson_presence', (payload) => {
          if (Number(payload.lesson_id) !== Number(lessonId)) return;
          if (state.role === 'student' && payload.presence?.some((person) => person.role === 'teacher')) {
            setTimeout(publishWindowPresence, 150);
          }
          if (state.role === 'teacher') {
            const hasStudent = payload.presence?.some((person) => person.role === 'student');
            const windowList = document.getElementById('student-window-presence-list');
            if (Array.isArray(payload.presence)) {
              const online = new Set(payload.presence.filter(person => person.role === 'student').map(person => String(person.user_id)));
              for (const userId of studentWindowStates.keys()) {
                if (!online.has(userId)) studentWindowStates.delete(userId);
              }
              renderStudentWindowPresence();
            }
            if (!hasStudent && windowList) windowList.textContent = 'Ученик не в сети';
            if (hasStudent && Date.now() - (state.lastWindowPresenceRequestAt || 0) > 2000) {
              state.lastWindowPresenceRequestAt = Date.now();
              sendRoomUi({ kind: 'window_presence_request' });
            }
          }
          if (state.remoteCodeCursors && Array.isArray(payload.presence)) {
            const activeUserIds = new Set(payload.presence.map((p) => String(p.user_id)));
            Object.keys(state.remoteCodeCursors).forEach((uId) => {
              if (!activeUserIds.has(uId)) {
                document.getElementById(`code-remote-cursor-chip-${uId}`)?.remove();
                document.getElementById(`remote-code-user-${uId}`)?.remove();
                delete state.remoteCodeCursors[uId];
                if (state.remoteCodeCursorTimers?.[uId]) {
                  clearTimeout(state.remoteCodeCursorTimers[uId]);
                  delete state.remoteCodeCursorTimers[uId];
                }
              }
            });
          }
          const count = payload.presence?.length || 1;
          $('#board-online-count').innerHTML = `<span class="board-online-dot"></span>${count} ${count === 1 ? 'участник' : 'участника'}`;
          const headerCount = document.getElementById('lesson-os-participants');
          if (headerCount) headerCount.textContent = `${count} ${count === 1 ? 'участник' : count < 5 ? 'участника' : 'участников'}`;
          const list = document.getElementById('lesson-os-presence-list');
          if (list) {
            list.replaceChildren();
            for (const person of payload.presence || []) {
              const row = document.createElement('div');
              row.className = 'lesson-os-presence-person';

              const headerRow = document.createElement('div');
              headerRow.className = 'lesson-os-presence-header';
              const name = document.createElement('strong');
              name.textContent = person.name || 'Участник';
              headerRow.appendChild(name);

              if (person.school_class) {
                const badge = document.createElement('span');
                badge.className = 'lesson-os-class-badge';
                badge.textContent = `${person.school_class} класс`;
                headerRow.appendChild(badge);
              }

              const role = document.createElement('span');
              role.textContent = person.role === 'teacher' ? 'Преподаватель' : person.role === 'student' ? 'Ученик' : 'Участник';

              row.append(headerRow, role);

              if (state.role === 'teacher' && person.role === 'student') {
                const jumpBtn = document.createElement('button');
                jumpBtn.type = 'button';
                jumpBtn.className = 'lesson-os-presence-jump-btn';
                jumpBtn.innerHTML = '<i class="ph-bold ph-crosshair"></i> К контуру';
                jumpBtn.addEventListener('click', (event) => {
                  event.stopPropagation();
                  if (focusOnStudentViewport(String(person.user_id))) {
                    list.classList.add('hidden');
                    document.getElementById('lesson-os-presence-toggle')?.setAttribute('aria-expanded', 'false');
                    return;
                  }
                  jumpBtn.textContent = 'Контур недоступен';
                  window.setTimeout(() => { jumpBtn.innerHTML = '<i class="ph-bold ph-crosshair"></i> К контуру'; }, 2000);
                });
                row.appendChild(jumpBtn);
              }

              if (state.role === 'teacher' && person.role !== 'teacher' && person.sid) {
                const kickBtn = document.createElement('button');
                kickBtn.type = 'button';
                kickBtn.className = 'lesson-os-kick-btn';
                kickBtn.innerHTML = '<i class="ph-bold ph-user-minus"></i> Кикнуть';
                kickBtn.addEventListener('click', (e) => {
                  e.stopPropagation();
                  showGlassConfirm({
                    title: 'Исключить участника',
                    message: `Исключить участника «${person.name || 'Ученик'}» из урока? Доступ к комнате и звонку будет немедленно прекращён.`,
                    confirmText: 'Исключить',
                    confirmDanger: true,
                    onConfirm: () => {
                      window.kickLessonParticipant(person.user_id);
                    }
                  });
                });
                row.appendChild(kickBtn);
              }

              list.append(row);
            }

            const isTeacherViewer = Boolean(state.role === 'teacher' || trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher' || state.canPresent);
            if (isTeacherViewer && Array.isArray(payload.banned) && payload.banned.length > 0) {
              const bannedDivider = document.createElement('div');
              bannedDivider.className = 'lesson-os-presence-section-title';
              bannedDivider.style.cssText = 'padding: 8px 12px 4px; font-size: 11px; font-weight: 700; text-transform: uppercase; color: #94a3b8; border-top: 1px solid rgba(226, 232, 240, 0.8); margin-top: 6px; letter-spacing: 0.05em;';
              bannedDivider.textContent = 'Исключённые участники';
              list.append(bannedDivider);

              for (const bannedUser of payload.banned) {
                const bRow = document.createElement('div');
                bRow.className = 'lesson-os-presence-person lesson-os-presence-banned-person';
                bRow.dataset.userId = String(bannedUser.user_id);

                const bHeaderRow = document.createElement('div');
                bHeaderRow.className = 'lesson-os-presence-header';
                const bName = document.createElement('strong');
                bName.textContent = bannedUser.name || `User #${bannedUser.user_id}`;
                bHeaderRow.appendChild(bName);

                const bRole = document.createElement('span');
                bRole.className = 'text-xs text-rose-500 font-medium';
                bRole.textContent = 'Исключён';

                bRow.append(bHeaderRow, bRole);

                const unbanBtn = document.createElement('button');
                unbanBtn.type = 'button';
                unbanBtn.className = 'lesson-os-unban-btn';
                unbanBtn.innerHTML = '<i class="ph-bold ph-arrow-counter-clockwise"></i> Разрешить вернуться';
                unbanBtn.addEventListener('click', (e) => {
                  e.stopPropagation();
                  showGlassConfirm({
                    title: 'Разрешить вернуться на урок',
                    message: `Снять блокировку с участника «${bannedUser.name || 'Ученик'}»? Он сможет снова войти в урок.`,
                    confirmText: 'Разрешить доступ',
                    confirmDanger: false,
                    onConfirm: async () => {
                      unbanBtn.disabled = true;
                      unbanBtn.textContent = 'Разблокировка…';
                      await window.unbanLessonParticipant(bannedUser.user_id);
                      if (state.socket) {
                        state.socket.emit('unban_participant', {
                          lesson_id: lessonId,
                          user_id: Number(bannedUser.user_id)
                        });
                      }
                    }
                  });
                });
                bRow.appendChild(unbanBtn);
                list.append(bRow);
              }
            }
          }
          window.kickLessonParticipant = async function(userId) {
            const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
            try {
              const resp = await fetch(`/lesson/${lessonId}/kick`, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                  'Content-Type': 'application/json',
                  ...(csrf ? { 'X-CSRFToken': csrf } : {})
                },
                body: JSON.stringify({ user_id: Number(userId) })
              });
              const data = await resp.json().catch(() => ({}));
              if (state.socket) {
                state.socket.emit('kick_participant', {
                  lesson_id: lessonId,
                  user_id: Number(userId)
                });
              }
              return { ok: resp.ok, status: resp.status, data };
            } catch (err) {
              return { ok: false, error: err };
            }
          };

          window.unbanLessonParticipant = async function(userId) {
            const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
            try {
              const resp = await fetch(`/lesson/${lessonId}/unban`, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                  'Content-Type': 'application/json',
                  ...(csrf ? { 'X-CSRFToken': csrf } : {})
                },
                body: JSON.stringify({ user_id: Number(userId) })
              });
              const data = await resp.json().catch(() => ({}));
              return { ok: resp.ok, status: resp.status, data };
            } catch (err) {
              return { ok: false, error: err };
            }
          };
          if (state.canPresent) {
            const currentMembers = new Set((payload.presence || []).map(m => String(m.user_id)));
            Object.keys(state.remoteStudentViewports || {}).forEach(uid => {
              if (!currentMembers.has(uid)) {
                delete state.remoteStudentViewports[uid];
                document.getElementById(`student-viewport-${uid}`)?.remove();
              }
            });
            renderStudentViewportIndicators();
          }
        });
        state.socket.on('lesson_message_new', (payload) => {
          if (Number(payload.lesson_id) === Number(lessonId)) window.lessonOsChat?.receive(payload.message);
        });
        state.socket.on('board_stroke', (payload) => {
          if (Number(payload.lesson_id) === Number(lessonId) && payload.stroke) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.applyRemoteStrokeCommit?.(payload.stroke);
            if (document.getElementById('board-live-canvas')) clearLiveStrokePreview(payload.stroke.id);
          }
        });
        state.socket.on('board_object_lock', (payload) => {
          if (Number(payload?.lesson_id) !== Number(lessonId)) return;
          window.BooCanvasOverlay?.applyRemoteObjectLock?.(payload);
        });
        state.socket.on('board_object_unlock', (payload) => {
          if (Number(payload?.lesson_id) !== Number(lessonId)) return;
          window.BooCanvasOverlay?.applyRemoteObjectUnlock?.(payload);
        });
        state.socket.on('board_object_lock_denied', (payload) => {
          if (Number(payload?.lesson_id) !== Number(lessonId)) return;
          window.BooCanvasOverlay?.applyRemoteObjectLockDenied?.(payload);
        });
        state.socket.on('board_object_transform', (payload) => {
          if (Number(payload?.lesson_id) !== Number(lessonId)) return;
          window.BooCanvasOverlay?.applyRemoteObjectTransform?.(payload);
        });
        state.socket.on('board_delta_sync', (payload) => {
          if (Number(payload?.lesson_id) !== Number(lessonId)) return;
          window.BooCanvasOverlay?.applyBoardDeltaSync?.(payload);
          if (Number.isFinite(Number(payload.current_revision)) && Number(payload.current_revision) > (state.lastBoardRevision || 0)) {
            state.lastBoardRevision = Number(payload.current_revision);
          }
        });
        state.socket.on('board_action', (payload) => {
          if (Number(payload.lesson_id) !== Number(lessonId)) return;
          if (payload.action === 'update' && payload.strokes) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.applyRemoteStrokesUpdate?.(payload.strokes, { versions: payload.versions });
          } else if (payload.action === 'reorder' && payload.page_id && payload.stroke_ids) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.applyRemoteStrokesOrder?.(payload.page_id, payload.stroke_ids);
          } else if (payload.action === 'delete') {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            const ids = payload.stroke_ids || payload.strokes || [];
            window.BooCanvasOverlay?.applyRemoteStrokesDelete?.(ids);
          } else if (payload.action === 'clear') {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.applyRemoteBoardClear?.();
          } else if (payload.action === 'page_create' && payload.page) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.remoteAddPage?.(payload.page);
          } else if (payload.action === 'page_delete' && payload.page_id) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.remoteDeletePage?.(payload.page_id);
          } else if (payload.action === 'page_switch' && payload.page_id) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            const prevPageId = state.currentPageId;
            state.currentPageId = payload.page_id;
            window.BooCanvasOverlay?.remoteSwitchPage?.(payload.page_id);
            if (prevPageId && prevPageId !== payload.page_id && typeof window.onLessonPageSwitch === 'function') {
              window.onLessonPageSwitch(prevPageId, payload.page_id);
            }
          } else if (payload.action === 'page_bg' && payload.page_id) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.remoteSetPageBackground?.(payload.page_id, payload.background);
          } else if (payload.action === 'page_rename' && payload.page_id) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.remoteRenamePage?.(payload.page_id, payload.title);
          }
        });
        state.socket.on('board_snapshot', (payload) => {
          if (Number(payload.lesson_id) === Number(lessonId) && (payload.strokes || payload.pages)) {
            if (Number.isFinite(Number(payload.server_revision)) && Number(payload.server_revision) > (state.lastBoardRevision || 0)) {
              state.lastBoardRevision = Number(payload.server_revision);
            }
            window.BooCanvasOverlay?.setAllStrokes?.(payload.strokes, payload.pages, payload.active_page_id);
          }
        });
        state.socket.on('whiteboard_pointer', (payload) => { if (!trainerOsConfig.room_mode && Number(payload.lesson_id) === Number(lessonId) && (!payload.page_id || payload.page_id === state.currentPageId)) renderRemotePointer(payload); });
        state.socket.on('whiteboard_live_stroke', (payload) => {
          // Always render remote live strokes inside BooCanvasOverlay's unified world-space
          // transform so live drawing matches the final committed stroke pixel-for-pixel
          // (no wrong scale/position before mouseup, no dashed gaps from dual canvas desync).
          const useLiveCanvas = false;
          const overlay = window.BooCanvasOverlay;
          overlay?.applyRemoteStrokeLive?.(payload, { skipRedraw: useLiveCanvas, localClientId: clientId });
          const strokeId = String(payload?.stroke_id || payload?.stroke?.id || '');
          const pageId = String(payload?.page_id || payload?.stroke?.page_id || overlay?.getActivePageId?.() || 'page_1');
          const isTeacherLayer = payload?.layer === 'teacher' || payload?.stroke?.layer === 'teacher';
          if (payload?.phase === 'end' && payload?.stroke && strokeId && !isTeacherLayer) {
            const pages = overlay?.getPages?.();
            const alreadyCommitted = Array.isArray(pages) && pages.some((page) =>
              page.id === pageId && Array.isArray(page.strokes) && page.strokes.some((stroke) => stroke.id === strokeId)
            );
            if (!alreadyCommitted) overlay?.applyRemoteStrokeCommit?.({ ...payload.stroke, id: strokeId, page_id: pageId });
            if (useLiveCanvas) clearLiveStrokePreview(strokeId);
          }
        });
        state.socket.on('whiteboard_live_laser', (payload) => {
          if (Number(payload.lesson_id) === Number(lessonId)) {
            const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state.currentPageId;
            if (!payload.page_id || payload.page_id === currentPid) {
              if (!trainerOsConfig.room_mode && payload.visible !== false) renderRemoteLaser(payload);
              window.BooCanvasOverlay?.applyRemoteLaser?.(payload.pointer, payload.visible !== false, {
                color: payload.color,
                width: payload.width,
                isStart: payload.is_start,
                isHover: payload.is_hover,
              });
            }
          }
        });
        state.socket.on('lesson_room_ui_state', applyRoomUi);
        state.socket.on('lesson_room_ui', applyRoomUi);
        state.socket.on('lesson_code_snapshot', applyRemoteCode);
        state.socket.on('lesson_code_update', applyRemoteCode);
        state.socket.on('lesson_code_patch', applyRemotePatch);
        state.socket.on('lesson_code_ack', (payload) => {
          if (!payload) return;
          const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
          const ackPid = payload.page_id || currentPid;
          const isCurrent = (ackPid === currentPid);

          if (isCurrent) {
            if (payload.op_id && inflightCodeOp && inflightCodeOp.op_id === payload.op_id) {
              inflightCodeOp = null;
              if (payload.op_id.startsWith('op_rebase_')) {
                delete offlineCodeBaseByPage[ackPid];
                try { localStorage.removeItem(codeDraftKey(ackPid, payload.file_name || activeFileName)); } catch (_) {}
                showCodeDraftRecovery(ackPid, payload.file_name || activeFileName);
              }
            }
            if (payload.op_id) {
              pendingCodeOps = pendingCodeOps.filter((op) => op.op_id !== payload.op_id);
            }
            if (!inflightCodeOp && queuedCodeEdits.length === 0) {
              restoredVfsEmergencyBackup = false;
              localCodeEditedSinceLoad = false;
            }
            if (payload.revision) {
              currentRevision = Math.max(currentRevision, Number(payload.revision));
            }
            if (payload.status === 'degraded') {
              setVfsSaveStatus('degraded', 'Автономный режим (деградация сети)');
            } else {
              setVfsSaveStatus('synced', 'Синхронизировано');
            }

            // If next buffered edit exists, send as the new in-flight operation
            if (!inflightCodeOp && queuedCodeEdits.length > 0) {
              const nextOp = queuedCodeEdits.shift();
              nextOp.base_revision = currentRevision;
              inflightCodeOp = nextOp;
              pendingCodeOps = [nextOp, ...queuedCodeEdits];
              setVfsSaveStatus('saving', 'Синхронизация...');
              state.socket?.emit('lesson_code_patch', nextOp);
            } else if (!inflightCodeOp && deferredCodeResyncPages.delete(ackPid)) {
              state.socket?.emit('lesson_code_resync', {
                lesson_id: lessonId, page_id: ackPid, current_revision: currentRevision
              });
            }
          } else {
            // Background page ACK: update pagePendingOps
            window.pagePendingOps = window.pagePendingOps || {};
            const bg = window.pagePendingOps[ackPid];
            if (bg) {
              const acknowledgedOwnOp = Boolean(payload.op_id && bg.inflightCodeOp && bg.inflightCodeOp.op_id === payload.op_id);
              if (acknowledgedOwnOp) {
                bg.inflightCodeOp = null;
                if (payload.op_id.startsWith('op_rebase_')) {
                  delete offlineCodeBaseByPage[ackPid];
                  try { localStorage.removeItem(codeDraftKey(ackPid, payload.file_name || 'main.py')); } catch (_) {}
                }
              }
              if (payload.revision) {
                bg.revision = Math.max(bg.revision || 0, Number(payload.revision));
              }
              if (!bg.inflightCodeOp && bg.queuedCodeEdits && bg.queuedCodeEdits.length > 0) {
                const nextOp = bg.queuedCodeEdits.shift();
                nextOp.base_revision = bg.revision || 0;
                bg.inflightCodeOp = nextOp;
                state.socket?.emit('lesson_code_patch', nextOp);
              } else if (!bg.inflightCodeOp) {
                bg.locallyEdited = false;
                bg.restoredBackup = false;
                if (acknowledgedOwnOp) {
                  bg.awaitingPersistenceRevision = bg.revision || 0;
                  if ((durableCodeRevisionByPage[ackPid] || 0) >= bg.awaitingPersistenceRevision) {
                    clearVfsEmergencyBackup(lessonId, ackPid);
                    bg.awaitingPersistenceRevision = null;
                  }
                }
              }
            }
          }
        });
        state.socket.on('lesson_code_rejected', (payload) => {
          if (!payload) return;
          const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
          const rejPid = payload.page_id || currentPid;
          const isCurrent = (rejPid === currentPid);

          if (isCurrent) {
            console.warn('[BooStudy OS] Lesson code patch rejected by server:', payload);
            if (payload.revision) {
              currentRevision = Math.max(currentRevision, Number(payload.revision));
            }
            if (payload.op_id && inflightCodeOp && inflightCodeOp.op_id === payload.op_id) {
              inflightCodeOp = null;
            }
            pendingCodeOps = [...(inflightCodeOp ? [inflightCodeOp] : []), ...queuedCodeEdits];
            const editor = $('#code-editor-textarea');
            if (editor && editor.value) {
              try {
                const draftKey = codeDraftKey(rejPid, activeFileName || 'main.py');
                localStorage.setItem(draftKey, editor.value);
                virtualFS[`${activeFileName || 'main.py'}.draft.py`] = editor.value;
              } catch (_) {}
            }
            showCodeDraftRecovery(rejPid);
          } else {
            window.pagePendingOps = window.pagePendingOps || {};
            const bg = window.pagePendingOps[rejPid];
            if (bg) {
              if (payload.revision) {
                bg.revision = Math.max(bg.revision || 0, Number(payload.revision));
              }
              if (payload.op_id && bg.inflightCodeOp && bg.inflightCodeOp.op_id === payload.op_id) {
                bg.inflightCodeOp = null;
              }
            }
          }
        });
        state.socket.on('lesson_sync_degraded', (payload) => {
          console.warn('[OS] Distributed sync degraded:', payload);
          setVfsSaveStatus('degraded', 'Деградация сети: совместное редактирование ограничено');
        });
        state.socket.on('lesson_sync_restored', (payload) => {
          console.info('[OS] Distributed sync restored:', payload);
          setVfsSaveStatus('synced', 'Синхронизация восстановлена');
          if (state.socket) {
            const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
            state.socket.emit('lesson_code_resync', { lesson_id: lessonId, page_id: currentPid, current_revision: currentRevision });
          }
        });
        state.socket.on('lesson_sync_pong', (payload) => {
          window.__lessonLastSyncPongAt = Date.now();
          const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
          if (payload && payload.page_id === currentPid && payload.revision && Number(payload.revision) > currentRevision) {
            const key = `${currentPid}:${payload.revision}`;
            if (state.lastPongResync?.key === key && Date.now() - state.lastPongResync.at < 5000) return;
            state.lastPongResync = { key, at: Date.now() };
            console.warn('[OS] Pong detected higher server revision:', payload.revision);
            state.socket.emit('lesson_code_resync', { lesson_id: lessonId, page_id: currentPid, current_revision: currentRevision });
          }
        });

        if (!window._lessonHeartbeatSetup) {
          window._lessonHeartbeatSetup = true;
          window.__lessonLastSyncPongAt = Date.now();
          window.__lessonLastWatchdogReconnectAt = 0;
          setInterval(() => {
            if (state.socket && state.socket.connected) {
              const nowMs = Date.now();
              const silentMs = nowMs - (window.__lessonLastSyncPongAt || nowMs);
              if (silentMs > 28000 && nowMs - (window.__lessonLastWatchdogReconnectAt || 0) > 20000) {
                window.__lessonLastWatchdogReconnectAt = nowMs;
                window.__lessonLastSyncPongAt = nowMs;
                console.warn('[OS] Sync watchdog detected silent socket (ms=' + silentMs + '), forcing reconnect + resync');
                try {
                  state.socket.disconnect();
                  state.socket.connect();
                } catch (err) {
                  console.warn('[OS] Watchdog reconnect error:', err);
                }
                return;
              }
              const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
              state.socket.emit('presence_heartbeat', { lesson_id: lessonId });
              state.socket.emit('lesson_sync_ping', { lesson_id: lessonId, page_id: currentPid, code_revision: currentRevision });
            } else {
              window.__lessonLastSyncPongAt = Date.now();
            }
          }, 12000);
          window.addEventListener('focus', () => {
            if (state.socket && state.socket.connected) {
              const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
              state.socket.emit('presence_heartbeat', { lesson_id: lessonId });
              state.socket.emit('lesson_sync_ping', { lesson_id: lessonId, page_id: currentPid, code_revision: currentRevision });
            }
          });
        }
        state.socket.on('lesson_code_persisted', (payload) => {
          const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || state?.currentPageId || 'page_1';
          if (payload?.page_id && payload.durable === true) {
            const pid = payload.page_id;
            durableCodeRevisionByPage[pid] = Math.max(durableCodeRevisionByPage[pid] || 0, Number(payload.revision || 0));
            const bg = window.pagePendingOps?.[pid];
            if (pid !== currentPid && bg?.awaitingPersistenceRevision != null && durableCodeRevisionByPage[pid] >= bg.awaitingPersistenceRevision) {
              clearVfsEmergencyBackup(lessonId, pid);
              bg.awaitingPersistenceRevision = null;
            }
          }
          if (trainerOsConfig.room_mode && (!payload?.page_id || payload.page_id !== currentPid)) return;
          if (payload && payload.page_id && payload.page_id !== currentPid) return;
          if (showCodeDraftRecovery(currentPid, payload?.file_name || activeFileName)) return;
          if (payload && payload.revision) {
            currentRevision = Math.max(currentRevision, Number(payload.revision));
          }
          clearVfsEmergencyBackup();
          setVfsSaveStatus('saved', 'Сохранено');
        });
        state.socket.on('lesson_code_conflict', handleCodeConflict);
        state.socket.on('lesson_vfs_file_create', handleRemoteVfsCreate);
        state.socket.on('lesson_vfs_file_rename', handleRemoteVfsRename);
        state.socket.on('lesson_vfs_file_delete', handleRemoteVfsDelete);
        state.socket.on('lesson_vfs_tab_switch', handleRemoteVfsTabSwitch);
        state.socket.on('lesson_code_cursor', (payload) => {
          // Legacy pink #code-remote-cursors chip disabled — CM6 renders clean caret,
          // selection & single white .boo-remote-presence-badge in top-right corner.
          const oldChips = document.getElementById('code-remote-cursors');
          if (oldChips) oldChips.innerHTML = '';
          window.BooCodeEditor?.applyRemoteCursor?.(payload);
        });
        state.socket.on('lesson_code_cursor_clear', (payload) => {
          window.BooCodeEditor?.clearRemoteCursors?.(payload?.user_id);
        });
        state.socket.on('lesson_code_line_ping', (payload) => {
          window.BooCodeEditor?.applyLinePing?.(payload);
        });
        state.socket.on('whiteboard_viewport', handleRemoteStudentViewport);
        state.socket.on('whiteboard_show_here', (payload) => {
          if (state.role !== 'student' || Number(payload?.lesson_id) !== Number(lessonId)) return;
          if (payload.target_user_id && String(payload.target_user_id) !== String(trainerOsConfig.user_id)) return;
          const worldX = Number(payload.world_x);
          const worldY = Number(payload.world_y);
          const worldW = Number(payload.world_w);
          const worldH = Number(payload.world_h);
          if (![worldX, worldY, worldW, worldH].every(Number.isFinite) || worldW <= 0 || worldH <= 0) return;
          const canvas = window.BooCanvasOverlay;
          if (!canvas?.getViewportWorldBounds || !canvas.setCamera) return;
          const pageId = String(payload.page_id || '');
          if (pageId && pageId !== state.currentPageId) {
            if (!canvas.getPages?.().some((page) => String(page.id) === pageId)) return;
            stopRemoteCameraAnimation();
            const previousPageId = state.currentPageId;
            state.currentPageId = pageId;
            canvas.remoteSwitchPage?.(pageId);
            if (previousPageId && typeof window.onLessonPageSwitch === 'function') {
              window.onLessonPageSwitch(previousPageId, pageId);
            }
          }
          const bounds = canvas.getViewportWorldBounds();
          const scale = Math.min(4.0, Math.max(0.2, Math.min(bounds.width / worldW, bounds.height / worldH) * 0.9));
          const centerX = worldX + worldW / 2;
          const centerY = worldY + worldH / 2;
          // Explicit one-shot teacher "Show here" smoothly glides (~260ms ease-out) even if follow was paused or canvas_sync is off.
          state.followPaused = false;
          state.lastLocalCameraGestureAt = 0;
          startRemoteCameraLerp(-(centerX - bounds.width / 2) * scale, -(centerY - bounds.height / 2) * scale, scale, 260);
        });
        state.socket.on('lesson_kicked', (payload) => {
          const cfg = (typeof trainerOsConfig !== 'undefined' && trainerOsConfig) ? trainerOsConfig : null;
          const currentUserId = cfg ? (cfg.user_id || cfg.viewer_id) : null;
          const isTeacher = Boolean(cfg?.is_studio_teacher || cfg?.room_role === 'teacher' || state?.role === 'teacher');
          if (isTeacher) return;
          if (!payload || !payload.user_id || !currentUserId) return;
          if (String(payload.user_id) !== String(currentUserId)) return;
          try {
            window.lessonLivekit?.hangup?.();
          } catch (_) {}
          try {
            window.livekitSession?.disconnect?.();
          } catch (_) {}
          state.socket.disconnect();
          if (document.getElementById('lesson-os-kicked-modal')) return;
          const modal = document.createElement('div');
          modal.id = 'lesson-os-kicked-modal';
          modal.style.cssText = 'position: fixed; inset: 0; z-index: 9999999; display: flex; align-items: center; justify-content: center; background: rgba(15, 23, 42, 0.75); backdrop-filter: blur(8px); padding: 1rem;';
          modal.innerHTML = `
            <div style="background: white; border-radius: 1.5rem; box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25); max-width: 24rem; width: 100%; padding: 2rem; text-align: center; border: 1px solid rgba(226, 232, 240, 0.8);">
              <div style="width: 3.5rem; height: 3.5rem; margin: 0 auto 1rem; border-radius: 9999px; background: #fee2e2; color: #dc2626; display: flex; align-items: center; justify-content: center; font-size: 1.75rem;">
                <i class="ph-bold ph-door"></i>
              </div>
              <h3 style="font-size: 1.25rem; font-weight: 800; color: #0f172a; margin-bottom: 0.5rem; font-family: inherit;">Участие завершено</h3>
              <p style="font-size: 0.875rem; color: #64748b; margin-bottom: 1.5rem; line-height: 1.4;">${(payload && payload.message) || 'Преподаватель завершил ваше участие в этом уроке.'}</p>
              <button type="button" id="btn-kicked-ok" style="width: 100%; padding: 0.75rem 1rem; background: #4f46e5; border: none; color: white; border-radius: 0.75rem; font-weight: 700; font-size: 0.875rem; cursor: pointer; box-shadow: 0 4px 6px -1px rgba(79, 70, 229, 0.2);">
                Перейти в расписание
              </button>
            </div>
          `;
          document.body.appendChild(modal);
          const redirectUrl = (payload && payload.redirect_url) || '/schedule';
          document.getElementById('btn-kicked-ok')?.addEventListener('click', () => {
            window.location.href = redirectUrl;
          });
          setTimeout(() => {
            window.location.href = redirectUrl;
          }, 10000);
        });
        state.socket.on('whiteboard_live_camera', (payload) => {
          if (Number(payload.lesson_id) !== Number(lessonId)) return;
          if (payload.client_id && payload.client_id === clientId) return;
          // Teacher / presenter camera is never hijacked by incoming live camera packets.
          if (state.role === 'teacher' || state.canPresent || trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher') return;
          if (controlState().canvas_sync === false) return;
          const seq = Number(payload.seq || 0);
          const senderClientId = payload.client_id || payload.sender_id || null;
          const forceFollow = Boolean(payload.force);
          if (!forceFollow) {
            if (senderClientId && senderClientId !== state.lastLiveCameraClientId) {
              state.lastLiveCameraClientId = senderClientId;
              state.lastLiveCameraSeq = 0;
            } else if (seq < (state.lastLiveCameraSeq || 0) - 5) {
              state.lastLiveCameraSeq = 0;
            }
            if (seq > 0 && seq <= (state.lastLiveCameraSeq || 0)) return;
          } else {
            // Re-engaging "Перемещение по холсту": clear local pause/gesture locks & accept camera immediately
            state.followPaused = false;
            state.lastLocalCameraGestureAt = 0;
            if (senderClientId) state.lastLiveCameraClientId = senderClientId;
          }
          if (seq > 0) state.lastLiveCameraSeq = seq;
          // Auto-resume follow after brief local glance (<= 1.2s) whenever teacher keeps canvas_sync ON
          // so random wheel/resize/scroll events can NEVER permanently kill follow mode.
          const sinceGesture = state.lastLocalCameraGestureAt
            ? (performance.now() - state.lastLocalCameraGestureAt)
            : Infinity;
          const gestureActive = !forceFollow && (
            Boolean(state.panning)
            || sinceGesture < 1200
          );
          if (gestureActive) return;
          if (state.followPaused && controlState().canvas_sync !== false) {
            state.followPaused = false;
          }
          if (state.followPaused) return;
          const pageChanged = payload.page_id && payload.page_id !== state.currentPageId;
          if (pageChanged) {
            stopRemoteCameraAnimation();
            state.currentPageId = payload.page_id;
            if (state.document) {
              if (!state.document.pages.some((p) => p.id === payload.page_id)) {
                state.document.pages.push({ id: payload.page_id, title: 'Стол', order: state.document.pages.length, objects: [] });
              }
              state.document.active_page_id = payload.page_id;
            }
            setSelection([]);
            window.BooCanvasOverlay?.remoteSwitchPage?.(payload.page_id);
          }
          const cam = payload.camera || {};
          const panX = Number(cam.pan_x !== undefined ? cam.pan_x : cam.offsetX) || 0;
          const panY = Number(cam.pan_y !== undefined ? cam.pan_y : cam.offsetY) || 0;
          const scale = Math.min(4.0, Math.max(0.2, Number(cam.scale) || 1));
          if (pageChanged || forceFollow) {
            state.panX = panX;
            state.panY = panY;
            state.scale = scale;
            window.BooCanvasOverlay?.setCamera?.(panX, panY, scale, false);
            if (forceFollow) {
              try { scheduleViewportSync?.(); } catch (_) {}
            }
          } else {
            startRemoteCameraLerp(panX, panY, scale, 0);
          }
        });
        state.socket.on('whiteboard_reaction', (payload) => { if (Number(payload.lesson_id) === Number(lessonId)) showReaction(payload.reaction, payload.name); });
        state.socket.on('lesson_studio_updated', (payload) => window.dispatchEvent(new CustomEvent('boostudy:studio-updated', { detail: payload })));
        state.socket.on('lesson_student_notes_updated', (payload) => window.dispatchEvent(new CustomEvent('boostudy:student-notes-updated', { detail: payload })));
        state.socket.on('lesson_student_notes_preview', (payload) => window.dispatchEvent(new CustomEvent('boostudy:student-notes-preview', { detail: payload })));
        state.socket.on('lesson_notes_preview_request', (payload) => window.dispatchEvent(new CustomEvent('boostudy:notes-preview-request', { detail: payload })));
        state.socket.on('connect', () => window.dispatchEvent(new Event('boostudy:notes-reconnect')));
        state.socket.on('lesson_material_added', (payload) => window.dispatchEvent(new CustomEvent('boostudy:lesson-material-added', { detail: payload })));
        state.socket.on('lesson_private_note_updated', (payload) => window.dispatchEvent(new CustomEvent('boostudy:private-note-updated', { detail: payload })));
        state.socket.on('lesson_tasks_updated', (payload) => window.dispatchEvent(new CustomEvent('boostudy:tasks-updated', { detail: payload })));
      } catch (error) {
        setSaveState('offline', 'Локальный режим');
      }
    }

    let initialBoardLoadPromise = null;
    async function loadBoard() {
      const fetchPromise = (async () => {
        try {
          const url = (!sandboxMode && lessonId > 0) ? `${boardApi}?bootstrap=1` : boardApi;
          const response = await fetch(url);
          if (!response.ok) throw new Error('Доска недоступна');
          const payload = await response.json();
          state.role = payload.permissions?.role || 'student';
          state.canEdit = payload.permissions?.can_edit !== false;
          state.canPresent = Boolean(payload.permissions?.can_present);
          const srvRev = Number(payload.server_revision || payload.version || 0);
          if (Number.isFinite(srvRev) && srvRev > (state.lastBoardRevision || 0)) {
            state.lastBoardRevision = srvRev;
          }
          if (payload.document) {
            applySnapshot(payload.document, payload.version, { serverNow: payload.server_now });
          }
          if (payload.overlay && Array.isArray(payload.overlay.pages) && payload.overlay.pages.length > 0) {
            state.httpBootstrapDone = true;
            window.BooCanvasOverlay?.setAllStrokes?.(
              payload.overlay.strokes || [],
              payload.overlay.pages,
              payload.overlay.active_page_id
            );
          } else if (payload.document && !sandboxMode && srvRev > 0) {
            state.httpBootstrapDone = true;
          }
          window.dispatchEvent(new CustomEvent('boostudy:control-updated'));
          renderCodePermission();
        } catch (error) {
          setSaveState('offline', 'Не удалось загрузить');
        }
      })();
      if (!initialBoardLoadPromise) initialBoardLoadPromise = fetchPromise;
      return fetchPromise;
    }

    window.refreshSandboxBoardSnapshot = () => {
      if (!sandboxMode) return Promise.resolve();
      if (state.outbox.length || state.inFlight) {
        state.refreshPending = true;
        return Promise.resolve();
      }
      return loadBoard();
    };

    async function uploadAsset(file) {
      const form = new FormData();
      form.append('file', file);
      setSaveState('saving', 'Загружаем материал');
      const response = await fetch(`${boardApi}/assets`, { method: 'POST', headers: { 'X-CSRFToken': csrfToken() }, body: form });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || 'Не удалось загрузить материал');
      const asset = payload.asset;
      const isImage = asset.mime_type.startsWith('image/');
      const object = { id: uid('object'), type: isImage ? 'image' : 'file', x: 180, y: 140, width: isImage ? 420 : 280, height: isImage ? 280 : 96, rotation: 0, z_index: Date.now(), locked: false, data: asset };
      commit({ type: 'object.create', page_id: state.currentPageId, object });
      setSelection([object.id], object.id);
      renderObjects();
      updateTool('select');
    }

    function setTransferStatus(message = '', type = '') {
      const node = $('#board-transfer-status');
      if (!node) return;
      node.textContent = message;
      node.className = `board-transfer-status${type ? ` is-${type}` : ''}`;
    }

    function downloadBlob(blob, filename) {
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    async function exportBoardFormat(format) {
      const selected = objectById();
      const requestedScope = $('#board-transfer-scope')?.value || 'all';
      const isFrame = requestedScope === 'frame' && selected?.type === 'frame';
      const scope = isFrame ? 'frame' : requestedScope === 'frame' ? 'page' : requestedScope;
      const params = new URLSearchParams({ format, scope });
      if (state.currentPageId) params.set('page_id', state.currentPageId);
      if (isFrame) params.set('frame_id', selected.id);
      setTransferStatus('Готовим файл…');
      try {
        const response = await fetch(`${boardApi}/export?${params.toString()}`);
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(payload.error || 'Не удалось скачать памятку');
        }
        const blob = await response.blob();
        const names = { boostudy: 'boostudy-memo.boostudy.json', excalidraw: 'boostudy-memo.excalidraw', svg: 'boostudy-memo.svg', pdf: 'boostudy-memo.pdf' };
        downloadBlob(blob, names[format] || 'boostudy-memo');
        setTransferStatus('Файл скачан', 'success');
      } catch (error) {
        setTransferStatus(error.message, 'error');
      }
    }

    async function importBoardFile(file) {
      if (!file || (sandboxMode ? !state.canEdit : state.role !== 'teacher')) return;
      const form = new FormData();
      form.append('file', file);
      if (trainerOsConfig.room_mode) form.append('room_mode', '1');
      if (sandboxMode) form.append('base_version', String(state.version));
      setTransferStatus('Импортируем памятку…');
      const button = $('#board-transfer-btn');
      button?.setAttribute('aria-busy', 'true');
      try {
        const response = await fetch(`${boardApi}/import`, {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken(), 'X-Client-ID': clientId },
          body: form,
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.success === false) throw new Error(payload.error || 'Не удалось импортировать файл');
        const before = clone(state.document);
        state.document = clone(payload.document);
        state.version = Number(payload.version || state.version);
        state.currentPageId = payload.imported_page_ids?.[0] || state.document.active_page_id;
        setSelection([]);
        state.history = [before, clone(state.document)];
        state.historyIndex = 1;
        renderDocument();
        window.dispatchEvent(new CustomEvent('boostudy:sandbox-whiteboard-saved', {
          detail: { workspaceId: sandboxWorkspaceId, version: state.version, pageId: state.currentPageId },
        }));
        const warning = Array.isArray(payload.warnings) && payload.warnings.length ? ` · ${payload.warnings.length} предупрежд.` : '';
        setTransferStatus(`Добавлено страниц: ${payload.imported_page_ids?.length || 0}${warning}`, payload.warnings?.length ? '' : 'success');
      } catch (error) {
        setTransferStatus(error.message, 'error');
      } finally {
        button?.removeAttribute('aria-busy');
      }
    }

    function renderTransferControls() {
      const importButtons = [$('#board-import-memo-btn'), $('#board-import-material-btn')];
      importButtons.forEach((button) => {
        if (!button) return;
        const disabled = sandboxMode ? !state.canEdit : state.role !== 'teacher';
        button.disabled = disabled;
        button.title = disabled ? (sandboxMode ? 'Нет прав на изменение пространства' : 'Импорт доступен только преподавателю') : '';
        button.setAttribute('aria-disabled', String(disabled));
      });
      const scope = $('#board-transfer-scope');
      const frameOption = scope?.querySelector('option[value="frame"]');
      const hasFrame = objectById()?.type === 'frame';
      if (frameOption) frameOption.disabled = !hasFrame;
      if (scope?.value === 'frame' && !hasFrame) scope.value = 'page';
    }

    function formatTimer(seconds) {
      const value = Math.max(0, Math.round(seconds || 0));
      return `${String(Math.floor(value / 60)).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`;
    }

    function timerRemaining(timer) {
      if (!timer) return 0;
      if (!timer.running || !timer.started_at) return Math.max(0, Number(timer.remaining_seconds) || 0);
      return Math.max(0, (Number(timer.remaining_seconds) || 0) - (serverNow() - Number(timer.started_at)) / 1000);
    }

    function renderTimer() {
      const timer = state.document?.presentation?.timer;
      if (!timer) return;
      const remaining = timerRemaining(timer);
      const value = $('#board-timer-value');
      const button = $('#board-timer-btn');
      if (value) value.textContent = formatTimer(remaining);
      button?.classList.toggle('is-active', Boolean(timer.running));
      const start = $('#board-timer-start');
      if (start) start.textContent = timer.running ? 'Пауза' : 'Запустить';
      if (timer.running && !state.timer.handle) {
        state.timer.handle = setInterval(() => {
          renderTimer();
          if (timerRemaining(state.document?.presentation?.timer) <= 0 && state.canPresent) {
            commit({ type: 'presentation.update', presentation: { timer: { ...state.document.presentation.timer, running: false, remaining_seconds: 0, started_at: null } } });
          }
        }, 500);
      } else if (!timer.running && state.timer.handle) {
        clearInterval(state.timer.handle);
        state.timer.handle = null;
      }
    }

    function commitTimer(timer) {
      if (state.canPresent) commit({ type: 'presentation.update', presentation: { timer } });
      else showReaction('Таймер запускает преподаватель');
    }

    function toggleTimer() {
      if (!state.canPresent || !state.document?.presentation?.timer) return;
      const current = state.document.presentation.timer;
      const remaining = timerRemaining(current);
      if (current.running) {
        commitTimer({ ...current, running: false, remaining_seconds: remaining, started_at: null, paused_at: serverNow() });
      } else {
        commitTimer({ ...current, running: remaining > 0, remaining_seconds: remaining || current.duration_seconds, started_at: serverNow(), paused_at: null });
      }
    }

    function setTimerDuration(seconds) {
      const duration = Math.min(180 * 60, Math.max(60, Number(seconds) || 25 * 60));
      commitTimer({ duration_seconds: duration, remaining_seconds: duration, running: false, started_at: null, paused_at: null });
    }

    function resetTimer() {
      if (!state.canPresent || !state.document?.presentation?.timer) return;
      const timer = state.document.presentation.timer;
      commitTimer({ ...timer, remaining_seconds: timer.duration_seconds, running: false, started_at: null, paused_at: null });
    }

    function undo() {
      if (!state.canEdit) return;
      if (trainerOsConfig.room_mode && window.BooCanvasOverlay) {
        window.BooCanvasOverlay.undo();
        return;
      }
      if (trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode) return;
      if (state.historyIndex <= 0 || !state.document) return;
      state.historyIndex -= 1;
      const document = clone(state.history[state.historyIndex]);
      state.document = document;
      renderDocument();
      queueOperation({ type: 'document.replace', document });
    }

    function redo() {
      if (!state.canEdit) return;
      if (trainerOsConfig.room_mode && window.BooCanvasOverlay) {
        window.BooCanvasOverlay.redo();
        return;
      }
      if (trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode) return;
      if (state.historyIndex >= state.history.length - 1 || !state.document) return;
      state.historyIndex += 1;
      const document = clone(state.history[state.historyIndex]);
      state.document = document;
      renderDocument();
      queueOperation({ type: 'document.replace', document });
    }

    function copySelectedObject() {
      const items = selectedItems();
      if (!items.length) return;
      state.clipboardObjects = clone(items);
      state.clipboardObject = state.clipboardObjects[0];
      setSaveState('ready', `${items.length} ${items.length === 1 ? 'объект скопирован' : 'объекта скопировано'}`);
    }

    function pasteObject(offset = 32) {
      if (trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode) return;
      const source = state.clipboardObjects?.length ? state.clipboardObjects : (state.clipboardObject ? [state.clipboardObject] : []);
      if (!source.length || !state.canEdit) return;
      const ids = new Map(source.map((item) => [item.id, uid('object')]));
      const creates = source.map((item) => ({ ...clone(item), id: ids.get(item.id), x: snap(Number(item.x || 0) + offset), y: snap(Number(item.y || 0) + offset), locked: false, data: { ...item.data, ...(item.data?.frame_id ? { frame_id: ids.get(item.data.frame_id) || null } : {}) } }));
      commit({ type: 'object.batch', page_id: state.currentPageId, creates });
      setSelection(creates.map((item) => item.id), creates[0]?.id || null);
      renderObjects();
    }

    function duplicateSelectedObject() {
      if (trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode) return;
      copySelectedObject();
      pasteObject();
    }

    function deleteSelectedObjects() {
      if (trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode) return;
      const selected = selectedItems();
      const deletable = selected.filter((item) => {
        if (item.locked) return false;
        if (state.role !== 'teacher' && (item.layer === 'teacher' || item.data?.layer === 'teacher')) return false;
        return true;
      });
      if (!deletable.length) { showReaction('Выбранные объекты заблокированы'); return; }
      const deletes = deletable.map((item) => item.id);
      const updates = [];
      selected.filter((item) => item.type === 'frame' && !item.locked).forEach((frame) => {
        (pageById()?.objects || []).filter((item) => item.data?.frame_id === frame.id && !deletes.includes(item.id)).forEach((child) => {
          const data = { ...child.data };
          delete data.frame_id;
          updates.push({ object_id: child.id, patch: { data } });
        });
      });
      commit({ type: 'object.batch', page_id: state.currentPageId, updates, deletes });
      setSelection([]);
      renderObjects();
    }

    function moveSelectedBy(dx, dy) {
      const ids = frameDescendants(state.selectedIds);
      const updates = ids.map((id) => objectById(id)).filter((item) => item && !item.locked).map((item) => {
        if (item.type === 'stroke') {
          return { object_id: item.id, patch: { data: { ...item.data, points: (item.data?.points || []).map((point) => ({ x: point.x + dx, y: point.y + dy })) } } };
        }
        return { object_id: item.id, patch: { x: (Number(item.x) || 0) + dx, y: (Number(item.y) || 0) + dy } };
      });
      if (updates.length) commit({ type: 'object.batch', page_id: state.currentPageId, updates });
    }

    function focusFrame(frame) {
      const area = viewport();
      if (!area || !frame) return;
      if (!state.canPresent && !studentCanNavigateFrames()) return;
      const width = Math.max(1, frame.width || 1);
      const height = Math.max(1, frame.height || 1);
      const scale = Math.min(2.5, Math.max(.35, Math.min((area.clientWidth - 80) / width, (area.clientHeight - 80) / height)));
      state.scale = scale;
      state.panX = (area.clientWidth - width * scale) / 2 - (frame.x || 0) * scale;
      state.panY = (area.clientHeight - height * scale) / 2 - (frame.y || 0) * scale;
      renderTransform();
      if (state.canPresent && (state.document?.presentation?.mode === 'present' || controlState().teacher_controls_frames || controlState().mode === 'guided')) commit({ type: 'presentation.update', presentation: { page_id: state.currentPageId, frame_id: frame.id, camera: { pan_x: state.panX, pan_y: state.panY, scale: state.scale } } });
    }

    function escapeSvg(value) {
      return String(value ?? '').replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' }[character]));
    }

    function exportFrameSvg(scope = null) {
      const frame = scope || objectById();
      const page = pageById();
      if (!frame || (!scope && frame.type !== 'frame') || !page) return;
      const width = Math.max(120, Number(frame.width) || 120);
      const height = Math.max(80, Number(frame.height) || 80);
      const frameX = Number(frame.x) || 0;
      const frameY = Number(frame.y) || 0;
      const children = frame.exportAll ? page.objects : page.objects.filter((item) => item.id !== frame.id && item.data?.frame_id === frame.id);
      const parts = [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`,
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        `<rect x="1" y="1" width="${Math.max(0, width - 2)}" height="${Math.max(0, height - 2)}" rx="14" fill="#eef2ff" fill-opacity=".55" stroke="#818cf8" stroke-width="2" stroke-dasharray="8 6"/>`,
        `<text x="16" y="26" fill="#4338ca" font-family="Arial, sans-serif" font-size="16" font-weight="700">${escapeSvg(frame.data?.label || 'Фрейм')}</text>`
      ];
      children.forEach((item) => {
        const x = (Number(item.x) || 0) - frameX;
        const y = (Number(item.y) || 0) - frameY;
        const itemWidth = Math.max(24, Number(item.width) || 24);
        const itemHeight = Math.max(24, Number(item.height) || 24);
        const rotation = Number(item.rotation) || 0;
        const transform = rotation ? ` transform="rotate(${rotation} ${x + itemWidth / 2} ${y + itemHeight / 2})"` : '';
        if (item.type === 'shape') {
          const fill = '#eef2ff';
          if (item.data?.shape === 'ellipse') parts.push(`<ellipse cx="${x + itemWidth / 2}" cy="${y + itemHeight / 2}" rx="${itemWidth / 2}" ry="${itemHeight / 2}" fill="${fill}" stroke="#4f46e5" stroke-width="3"${transform}/>`);
          else if (item.data?.shape === 'diamond') parts.push(`<polygon points="${x + itemWidth / 2},${y} ${x + itemWidth},${y + itemHeight / 2} ${x + itemWidth / 2},${y + itemHeight} ${x},${y + itemHeight / 2}" fill="${fill}" stroke="#4f46e5" stroke-width="3"${transform}/>`);
          else if (item.data?.shape === 'triangle') parts.push(`<polygon points="${x + itemWidth / 2},${y} ${x + itemWidth},${y + itemHeight} ${x},${y + itemHeight}" fill="${fill}" stroke="#4f46e5" stroke-width="3"${transform}/>`);
          else parts.push(`<rect x="${x}" y="${y}" width="${itemWidth}" height="${itemHeight}" rx="${item.data?.shape === 'rounded' ? 14 : 5}" fill="${fill}" stroke="#4f46e5" stroke-width="3"${transform}/>`);
        } else if (item.type === 'arrow') {
          const start = item.data?.start || { x: 0, y: itemHeight / 2 };
          const end = item.data?.end || { x: itemWidth, y: itemHeight / 2 };
          const angle = Math.atan2(end.y - start.y, end.x - start.x);
          const head = 10;
          const left = { x: end.x - head * Math.cos(angle - Math.PI / 6), y: end.y - head * Math.sin(angle - Math.PI / 6) };
          const right = { x: end.x - head * Math.cos(angle + Math.PI / 6), y: end.y - head * Math.sin(angle + Math.PI / 6) };
          parts.push(`<g transform="translate(${x} ${y})${rotation ? ` rotate(${rotation} ${itemWidth / 2} ${itemHeight / 2})` : ''}"><line x1="${start.x}" y1="${start.y}" x2="${end.x}" y2="${end.y}" stroke="#4f46e5" stroke-width="3" stroke-linecap="round"/><polygon points="${end.x},${end.y} ${left.x},${left.y} ${right.x},${right.y}" fill="#4f46e5"/></g>`);
        } else if (item.type === 'stroke') {
          const points = (item.data?.points || []).map((point) => `${point.x - frameX},${point.y - frameY}`).join(' ');
          if (points) parts.push(`<polyline points="${escapeSvg(points)}" fill="none" stroke="${escapeSvg(item.data?.color || '#4f46e5')}" stroke-width="${Number(item.data?.size) || 4}" stroke-linecap="round" stroke-linejoin="round" opacity="${Number(item.data?.opacity ?? 1)}"/>`);
        } else if (item.type === 'image' && item.data?.url) {
          parts.push(`<image href="${escapeSvg(item.data.url)}" x="${x}" y="${y}" width="${itemWidth}" height="${itemHeight}" preserveAspectRatio="xMidYMid meet"${transform}/>`);
        } else {
          const text = item.data?.text || item.data?.label || item.data?.name || 'Объект';
          parts.push(`<rect x="${x}" y="${y}" width="${itemWidth}" height="${itemHeight}" rx="10" fill="#f8fafc" stroke="#94a3b8"${transform}/><text x="${x + 12}" y="${y + 24}" fill="#334155" font-family="Arial, sans-serif" font-size="14">${escapeSvg(text)}</text>`);
        }
      });
      parts.push('</svg>');
      const blob = new Blob([parts.join('')], { type: 'image/svg+xml;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${String(frame.data?.label || 'boostudy-frame').trim().replace(/[^\p{L}\p{N}_-]+/gu, '-').replace(/^-+|-+$/g, '') || 'boostudy-frame'}.svg`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      showReaction(scope?.exportAll ? 'Холст скачан в SVG' : 'Фрейм скачан в SVG');
    }

    function exportBoardSvg() {
      const page = pageById();
      if (!page) return;
      const bounds = unionBounds(page.objects);
      const padding = 48;
      const width = Math.max(1200, Math.ceil(bounds.width + padding * 2));
      const height = Math.max(800, Math.ceil(bounds.height + padding * 2));
      exportFrameSvg({ id: 'board-export', type: 'frame', x: bounds.x - padding, y: bounds.y - padding, width, height, exportAll: true, data: { label: page.title || 'Холст' } });
    }

    function bindInspector() {
      [['board-inspector-x', 'x'], ['board-inspector-y', 'y'], ['board-inspector-width', 'width'], ['board-inspector-height', 'height']].forEach(([id, key]) => {
        $(`#${id}`)?.addEventListener('change', (event) => {
          const item = objectById();
          if (!item) return;
          const value = Math.max(key === 'width' || key === 'height' ? 24 : 0, Number(event.target.value) || 0);
          commit({ type: 'object.update', page_id: state.currentPageId, object_id: item.id, patch: { [key]: value } });
        });
      });
      const persistInspectorTitle = (event) => {
        const item = objectById();
        if (item && event.target.value !== event.target.dataset.savedValue) {
          const key = item.type === 'frame' ? 'label' : 'text';
          event.target.dataset.savedValue = event.target.value;
          commit({ type: 'object.update', page_id: state.currentPageId, object_id: item.id, patch: { data: { ...item.data, [key]: event.target.value } } });
        }
      };
      $('#board-inspector-title')?.addEventListener('change', persistInspectorTitle);
      $('#board-inspector-title')?.addEventListener('blur', persistInspectorTitle);
      $('#board-lock-selected')?.addEventListener('click', () => {
        const item = objectById();
        if (item) commit({ type: 'object.lock', page_id: state.currentPageId, object_id: item.id, locked: !item.locked });
      });
      $('#board-focus-frame')?.addEventListener('click', () => {
        const item = objectById();
        if (item?.type) focusFrame(item);
      });
      $('#board-detach-frame')?.addEventListener('click', () => {
        const frame = objectById();
        if (!frame || frame.type !== 'frame') return;
        const updates = (pageById()?.objects || []).filter((item) => item.data?.frame_id === frame.id).map((item) => {
          const data = { ...item.data };
          delete data.frame_id;
          return { object_id: item.id, patch: { data } };
        });
        if (updates.length) commit({ type: 'object.batch', page_id: state.currentPageId, updates });
      });
      $('#board-export-frame')?.addEventListener('click', exportFrameSvg);
      $('#board-delete-frame')?.addEventListener('click', () => {
        const frame = objectById();
        if (frame?.type === 'frame') deleteSelectedObjects();
      });
      $('#board-copy-selected')?.addEventListener('click', copySelectedObject);
      $('#board-duplicate-selected')?.addEventListener('click', duplicateSelectedObject);
      $('#board-delete-selected')?.addEventListener('click', deleteSelectedObjects);
      $('#board-close-inspector')?.addEventListener('click', () => { setSelection([]); renderObjects(); });
    }

    function closeBoardMoreTools(restoreFocus = false) {
      const focusWasInMenu = Boolean(document.activeElement?.closest('#board-more-tools-menu'));
      $('#board-more-tools')?.classList.remove('is-open');
      $('#board-more-tools-toggle')?.setAttribute('aria-expanded', 'false');
      if (restoreFocus || focusWasInMenu) $('#board-more-tools-toggle')?.focus();
    }

    function bindBoardEvents() {
      document.querySelectorAll('[data-board-tool]').forEach((button) => button.addEventListener('click', () => {
        if (button.dataset.boardShapePreset) {
          state.pendingShape = button.dataset.boardShapePreset;
          updateTool('shape');
          $('#board-shape-menu')?.classList.add('hidden');
          closeBoardMoreTools();
          return;
        }
        if (button.dataset.boardTool === 'shape') {
          const wasHidden = $('#board-shape-menu')?.classList.contains('hidden');
          updateTool('shape');
          const menu = $('#board-shape-menu');
          menu?.classList.toggle('hidden', !wasHidden);
          button.setAttribute('aria-expanded', String(Boolean(wasHidden)));
          if (wasHidden) {
            const trigger = button.closest('#board-more-tools-menu') ? $('#board-more-tools-toggle') : button;
            positionBoardToolPopover(menu, trigger);
            menu?.querySelector('button')?.focus();
          } else {
            activeBoardPopoverTrigger = null;
          }
          closeBoardMoreTools();
          return;
        }
        if (['pen', 'highlighter', 'eraser'].includes(button.dataset.boardTool)) {
          const wasOpen = state.tool === button.dataset.boardTool && !$('#board-brush-menu')?.classList.contains('hidden');
          updateTool(button.dataset.boardTool);
          if (wasOpen) {
            $('#board-brush-menu')?.classList.add('hidden');
            activeBoardPopoverTrigger = null;
          }
          closeBoardMoreTools();
          return;
        }
        updateTool(button.dataset.boardTool);
        closeBoardMoreTools();
      }));
      $('#board-more-tools-toggle')?.addEventListener('click', () => {
        const menu = $('#board-more-tools');
        const isOpen = menu?.classList.toggle('is-open') || false;
        $('#board-more-tools-toggle')?.setAttribute('aria-expanded', String(isOpen));
        if (isOpen) menu?.querySelector('button:not(:disabled)')?.focus();
      });
      $('#board-more-tools-menu')?.addEventListener('keydown', (event) => {
        const items = Array.from(event.currentTarget.querySelectorAll('button:not(:disabled)'));
        const currentIndex = items.indexOf(document.activeElement);
        let nextIndex = currentIndex;
        if (event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % items.length;
        else if (event.key === 'ArrowUp') nextIndex = (currentIndex - 1 + items.length) % items.length;
        else if (event.key === 'Home') nextIndex = 0;
        else if (event.key === 'End') nextIndex = items.length - 1;
        else if (event.key === 'Escape') {
          event.preventDefault();
          closeBoardMoreTools(true);
          return;
        } else return;
        event.preventDefault();
        items[nextIndex]?.focus();
      });
      document.addEventListener('pointerdown', (event) => {
        if (!event.target.closest('#board-more-tools')) closeBoardMoreTools();
      });
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeBoardMoreTools();
      });
      document.querySelectorAll('[data-shape-value]').forEach((button) => button.addEventListener('click', () => {
        state.pendingShape = button.dataset.shapeValue || 'rect';
        updateTool('shape');
        $('#board-shape-menu')?.classList.add('hidden');
        document.querySelectorAll('#board-tool-rail [data-board-tool="shape"]:not([data-board-shape-preset])')
          .forEach((trigger) => trigger.setAttribute('aria-expanded', 'false'));
        activeBoardPopoverTrigger?.focus();
        activeBoardPopoverTrigger = null;
      }));
      $('#board-shape-menu')?.addEventListener('keydown', (event) => {
        const items = Array.from(event.currentTarget.querySelectorAll('button:not(:disabled)'));
        const currentIndex = items.indexOf(document.activeElement);
        let nextIndex = currentIndex;
        if (event.key === 'ArrowDown') nextIndex = (currentIndex + 1 + items.length) % items.length;
        else if (event.key === 'ArrowUp') nextIndex = (currentIndex - 1 + items.length) % items.length;
        else if (event.key === 'Home') nextIndex = 0;
        else if (event.key === 'End') nextIndex = items.length - 1;
        else return;
        event.preventDefault();
        items[nextIndex]?.focus();
      });
      $('#board-add-page')?.addEventListener('click', () => commit({
        type: 'page.create',
        title: 'Новая страница',
        ...(sandboxMode ? { page_id: uid('page') } : {}),
      }));
      $('#board-undo-btn')?.addEventListener('click', undo);
      $('#board-redo-btn')?.addEventListener('click', redo);
      $('#board-grid-toggle')?.addEventListener('click', () => { const enabled = !state.document.settings.grid; commit({ type: 'settings.update', settings: { grid: enabled } }); showReaction(enabled ? 'Сетка включена' : 'Сетка выключена'); });
      $('#board-snap-toggle')?.addEventListener('click', () => { const enabled = !state.document.settings.snap; commit({ type: 'settings.update', settings: { snap: enabled } }); showReaction(enabled ? 'Привязка включена' : 'Привязка выключена'); });
      $('#board-zoom-in')?.addEventListener('click', () => { if (!state.canPresent && shouldFollowTeacherPage()) { state.followPaused = true; sendPresenceUpdate(); renderPresentationControls(); } state.scale = Math.min(2.5, state.scale + .1); renderTransform(); sendLiveCamera(); scheduleCameraCommit(); });
      $('#board-zoom-out')?.addEventListener('click', () => { if (!state.canPresent && shouldFollowTeacherPage()) { state.followPaused = true; sendPresenceUpdate(); renderPresentationControls(); } state.scale = Math.max(.35, state.scale - .1); renderTransform(); sendLiveCamera(); scheduleCameraCommit(); });
      $('#board-zoom-reset')?.addEventListener('click', () => { if (!state.canPresent && shouldFollowTeacherPage()) { state.followPaused = true; sendPresenceUpdate(); renderPresentationControls(); } state.scale = 1; state.panX = 0; state.panY = 0; renderTransform(); sendLiveCamera(); scheduleCameraCommit(); });
      document.querySelectorAll('[data-brush-color]').forEach((button) => button.addEventListener('click', () => { brushSettings().color = button.dataset.brushColor; renderBrushMenu(); }));
      $('#board-brush-size')?.addEventListener('input', (event) => { brushSettings().size = Number(event.target.value) || 4; renderBrushMenu(); });
      $('#board-brush-opacity')?.addEventListener('input', (event) => { brushSettings().opacity = Number(event.target.value) || 1; renderBrushMenu(); });
      $('#board-upload-btn')?.addEventListener('click', () => $('#board-file-input')?.click());
      $('#board-file-input')?.addEventListener('change', async (event) => { const file = event.target.files?.[0]; if (!file) return; try { await uploadAsset(file); } catch (error) { setSaveState('offline', error.message); } event.target.value = ''; });
      $('#board-export-board-btn')?.addEventListener('click', exportBoardSvg);
      $('#board-control-btn')?.addEventListener('click', () => {
        const menu = $('#board-control-menu');
        const open = menu?.classList.toggle('hidden') === false;
        $('#board-control-btn')?.setAttribute('aria-expanded', String(open));
      });
      $('#board-control-lock-board')?.addEventListener('change', (event) => commitControl({ board_locked: event.target.checked }));
      $('#board-control-student-editing')?.addEventListener('change', (event) => commitControl({ student_editing: event.target.checked }));
      $('#board-control-mode')?.addEventListener('change', (event) => commitControl({ mode: event.target.value }));
      $('#board-control-windows')?.addEventListener('change', (event) => commitControl({ teacher_controls_windows: event.target.checked }));
      $('#board-control-mode-switch')?.addEventListener('change', (event) => commitControl({ teacher_controls_mode: event.target.checked }));
      $('#board-control-pages')?.addEventListener('change', (event) => commitControl({ teacher_controls_pages: event.target.checked }));
      $('#board-control-frames')?.addEventListener('change', (event) => commitControl({ teacher_controls_frames: event.target.checked }));
      $('#board-control-code-sync')?.addEventListener('change', (event) => commitControl({ code_sync: event.target.checked }));
      $('#board-control-student-code-editing')?.addEventListener('change', (event) => commitControl({ student_code_editing: event.target.checked }));
      $('#board-control-live-strokes')?.addEventListener('change', (event) => commitControl({ live_strokes: event.target.checked }));
      $('#board-control-cursors')?.addEventListener('change', (event) => commitControl({ cursor_sync: event.target.checked }));
      $('#board-control-auto-terminal')?.addEventListener('change', (event) => commitControl({ auto_open_terminal_on_run: event.target.checked }));
      $('#board-control-lock-page')?.addEventListener('change', (event) => {
        const locked = new Set(controlState().locked_page_ids || []);
        event.target.checked ? locked.add(state.currentPageId) : locked.delete(state.currentPageId);
        commitControl({ locked_page_ids: [...locked] });
      });
      $('#board-control-response-page')?.addEventListener('click', () => {
        const responsePage = state.document?.pages?.find((page) => page.title === 'Ответ ученика');
        if (!responsePage || !state.canPresent) return;
        commitControl({ board_locked: false, student_editing: true, allowed_page_ids: [responsePage.id], allowed_frame_ids: [], locked_page_ids: (controlState().locked_page_ids || []).filter((id) => id !== responsePage.id) });
        commit({ type: 'page.activate', page_id: responsePage.id });
        $('#board-control-menu')?.classList.add('hidden');
      });
      $('#board-control-response-frame')?.addEventListener('click', () => {
        const frame = objectById();
        if (!frame || frame.type !== 'frame' || !state.canPresent) { showReaction('Сначала выберите фрейм'); return; }
        commitControl({ board_locked: false, student_editing: true, allowed_page_ids: [state.currentPageId], allowed_frame_ids: [frame.id], locked_page_ids: (controlState().locked_page_ids || []).filter((id) => id !== state.currentPageId), locked_frame_ids: (controlState().locked_frame_ids || []).filter((id) => id !== frame.id) });
        commit({ type: 'presentation.update', presentation: { page_id: state.currentPageId, frame_id: frame.id, mode: 'present', follow: true } });
        $('#board-control-menu')?.classList.add('hidden');
      });
      $('#board-present-btn')?.addEventListener('click', () => {
        if (!state.canPresent) return;
        const mode = state.document.presentation.mode === 'present' ? 'edit' : 'present';
        commit({ type: 'presentation.update', presentation: { mode, page_id: state.currentPageId, frame_id: objectById()?.type === 'frame' ? objectById().id : state.document.presentation.frame_id, follow: mode === 'present', camera: { pan_x: state.panX, pan_y: state.panY, scale: state.scale } } });
      });
      $('#board-exit-present')?.addEventListener('click', () => commit({ type: 'presentation.update', presentation: { mode: 'edit', follow: false } }));
      $('#board-rejoin-follow')?.addEventListener('click', () => { state.followPaused = false; sendPresenceUpdate(); renderPresentationControls(); });
      $('#board-follow-btn')?.addEventListener('click', () => {
        const follow = !state.document.presentation.follow;
        if (!state.canPresent) { state.document.presentation.follow = follow; state.followPaused = !follow; sendPresenceUpdate(); renderPresentationControls(); }
      });
      $('#board-reaction-btn')?.addEventListener('click', () => {
        const menu = $('#board-reaction-menu');
        const open = menu?.classList.toggle('hidden') === false;
        $('#board-reaction-btn')?.setAttribute('aria-expanded', String(open));
      });
      document.querySelectorAll('[data-board-reaction]').forEach((button) => button.addEventListener('click', () => {
        const reaction = button.dataset.boardReaction || 'Поддерживаю';
        showReaction(reaction);
        state.socket?.emit('whiteboard_reaction', { lesson_id: lessonId, reaction });
        $('#board-reaction-menu')?.classList.add('hidden');
        $('#board-reaction-btn')?.setAttribute('aria-expanded', 'false');
      }));
      $('#board-transfer-btn')?.addEventListener('click', () => {
        const menu = $('#board-transfer-menu');
        const open = menu?.classList.toggle('hidden') === false;
        $('#board-transfer-btn')?.setAttribute('aria-expanded', String(open));
        if (open) renderTransferControls();
      });
      $('#board-import-memo-btn')?.addEventListener('click', () => {
        if (sandboxMode ? !state.canEdit : state.role !== 'teacher') return;
        const input = $('#board-import-file-input');
        if (!input) return;
        input.accept = '.boostudy.json,.json,.excalidraw,application/json';
        input.click();
      });
      $('#board-import-material-btn')?.addEventListener('click', () => {
        if (sandboxMode ? !state.canEdit : state.role !== 'teacher') return;
        const input = $('#board-import-file-input');
        if (!input) return;
        input.accept = '.pdf,.svg,application/pdf,image/svg+xml';
        input.click();
      });
      $('#board-import-file-input')?.addEventListener('change', async (event) => {
        const file = event.target.files?.[0];
        if (file) await importBoardFile(file);
        event.target.value = '';
      });
      document.querySelectorAll('[data-board-export-format]').forEach((button) => button.addEventListener('click', () => {
        exportBoardFormat(button.dataset.boardExportFormat || 'boostudy');
      }));
      $('#board-timer-btn')?.addEventListener('click', () => {
        if (!state.canPresent) { showReaction('Таймер запускает преподаватель'); return; }
        const menu = $('#board-timer-menu');
        const open = menu?.classList.toggle('hidden') === false;
        $('#board-timer-btn')?.setAttribute('aria-expanded', String(open));
      });
      document.querySelectorAll('[data-timer-seconds]').forEach((button) => button.addEventListener('click', () => {
        setTimerDuration(Number(button.dataset.timerSeconds));
      }));
      $('#board-timer-custom')?.addEventListener('change', (event) => setTimerDuration(Number(event.target.value) * 60));
      $('#board-timer-start')?.addEventListener('click', () => { toggleTimer(); });
      $('#board-timer-reset')?.addEventListener('click', resetTimer);
      const area = viewport();
      area?.addEventListener('pointerdown', (event) => {
        if (trainerOsConfig.room_mode || trainerOsConfig.homework_mode) return;
        if (event.target.closest('.boo-canvas-toolbar, .boo-canvas-shapes-menu, .boo-canvas-brush-menu, .boo-canvas-laser-menu, .boo-canvas-eraser-menu, .boo-canvas-more-menu, .boo-canvas-props-popover, .boo-canvas-clear-confirm, .boo-canvas-bg-selector, .boo-catalog-modal, .boo-export-modal, .boo-math-modal, .tb-btn, .tb-props-btn, .boo-canvas-overlay, #board-tool-rail, #board-command-bar, .board-dock, .glass-os-window, button, input, textarea, select')) return;
        if (state.tool === 'pan' || isGlobalSpacePressed || event.button === 1) { startBoardPan(event); return; }
        if (state.tool === 'select') { startSelectionMarquee(event); return; }
        if (['arrow', 'frame', 'shape'].includes(state.tool)) { startCreation(event); return; }
        if (['text', 'sticky', 'comment'].includes(state.tool)) { createObjectAt(event); return; }
        if (state.tool === 'laser') { const point = worldPoint(event); showLocalLaser(point); sendLiveLaser(point); return; }
        startDrawing(event);
      });
      area?.addEventListener('pointermove', (event) => {
        if (trainerOsConfig.room_mode || trainerOsConfig.homework_mode) return;
        moveBoardPan(event);
        moveSelectionMarquee(event);
        if (state.creating) { state.creating.current = worldPoint(event); renderCreationPreview(); }
        drawMove(event);
      });
      area?.addEventListener('pointerup', () => {
        if (trainerOsConfig.room_mode || trainerOsConfig.homework_mode) return;
        stopBoardPan(); stopSelectionMarquee(); stopCreation(); stopDrawing();
      });
      area?.addEventListener('pointercancel', () => {
        if (trainerOsConfig.room_mode || trainerOsConfig.homework_mode) return;
        stopBoardPan(); stopSelectionMarquee(); stopCreation(); cancelDrawing();
      });
      area?.addEventListener('wheel', (event) => {
        if (trainerOsConfig.room_mode || trainerOsConfig.homework_mode) return;
        event.preventDefault();
        const factor = event.deltaY < 0 ? 1.08 : .92;
        const nextScale = Math.min(2.5, Math.max(.35, state.scale * factor));
        const rect = area.getBoundingClientRect();
        const cursorX = event.clientX - rect.left;
        const cursorY = event.clientY - rect.top;
        state.panX = cursorX - ((cursorX - state.panX) / state.scale) * nextScale;
        state.panY = cursorY - ((cursorY - state.panY) / state.scale) * nextScale;
        state.scale = nextScale;
        renderTransform();
        if (!state.canPresent && shouldFollowTeacherPage()) { state.followPaused = true; sendPresenceUpdate(); renderPresentationControls(); }
        sendLiveCamera();
        scheduleCameraCommit();
      }, { passive: false });
      window.addEventListener('resize', () => {
        renderCanvas();
        if (state.canPresent) renderStudentViewportIndicators();
        else if (state.role === 'student') sendStudentViewport();
      });
      window.addEventListener('resize', repositionOpenBoardToolPopover, { passive: true });
      window.visualViewport?.addEventListener('resize', repositionOpenBoardToolPopover, { passive: true });
      window.visualViewport?.addEventListener('scroll', repositionOpenBoardToolPopover, { passive: true });
      window.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
          const toolPopoverOpen = ['#board-shape-menu', '#board-brush-menu']
            .some((selector) => !$(selector)?.classList.contains('hidden'));
          $('#board-reaction-menu')?.classList.add('hidden');
          $('#board-timer-menu')?.classList.add('hidden');
          $('#board-control-menu')?.classList.add('hidden');
          $('#board-transfer-menu')?.classList.add('hidden');
          $('#board-shape-menu')?.classList.add('hidden');
          $('#board-brush-menu')?.classList.add('hidden');
          document.querySelectorAll('#board-tool-rail [data-board-tool="shape"]:not([data-board-shape-preset])')
            .forEach((button) => button.setAttribute('aria-expanded', 'false'));
          if (toolPopoverOpen) {
            event.preventDefault();
            activeBoardPopoverTrigger?.focus();
            activeBoardPopoverTrigger = null;
          }
          if (state.selectedIds.length) { setSelection([]); renderObjects(); }
          return;
        }
        if (trainerOsConfig.room_mode) return;
        if (event.target.closest('input,textarea,select,[contenteditable="true"],.glass-os-window')) return;
        const isBoardReadOnly = trainerOsConfig.homework_mode && !trainerOsConfig.homework_workspace?.can_edit && !trainerOsConfig.review_mode;
        if (!event.ctrlKey && !event.metaKey && !event.altKey) {
          const shortcutTools = isBoardReadOnly ? { h: 'pan' } : { v: 'select', h: 'pan', p: 'pen', m: 'highlighter', e: 'eraser', t: 'text', s: 'sticky', a: 'arrow', f: 'frame' };
          const nextTool = shortcutTools[event.key.toLowerCase()];
          if (nextTool) { event.preventDefault(); updateTool(nextTool); return; }
        }
        if (isBoardReadOnly && ((event.ctrlKey || event.metaKey) && ['z', 'y', 'v', 'd', 'x'].includes(event.key.toLowerCase()))) {
          event.preventDefault(); event.stopImmediatePropagation(); return;
        }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); event.stopImmediatePropagation(); event.shiftKey ? redo() : undo(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') { event.preventDefault(); event.stopImmediatePropagation(); redo(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'c') { event.preventDefault(); event.stopImmediatePropagation(); copySelectedObject(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v') { event.preventDefault(); event.stopImmediatePropagation(); pasteObject(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'd') { event.preventDefault(); event.stopImmediatePropagation(); duplicateSelectedObject(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'x') { event.preventDefault(); event.stopImmediatePropagation(); copySelectedObject(); deleteSelectedObjects(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') { event.preventDefault(); event.stopImmediatePropagation(); setSelection((pageById()?.objects || []).map((item) => item.id)); renderObjects(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); event.stopImmediatePropagation(); showReaction('Доска сохраняется автоматически'); }
        if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'e') { event.preventDefault(); event.stopImmediatePropagation(); exportFrameSvg(); }
        if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key) && state.selectedIds.length) {
          event.preventDefault();
          const step = event.shiftKey ? 10 : 1;
          const dx = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
          const dy = event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0;
          moveSelectedBy(dx, dy);
        }
        if (event.key === '+' || event.key === '=') { event.preventDefault(); state.scale = Math.min(4.0, state.scale + .1); renderTransform(); }
        if (event.key === '-') { event.preventDefault(); state.scale = Math.max(0.2, state.scale - .1); renderTransform(); }
        if (event.key === '0') { event.preventDefault(); state.scale = 1; state.panX = 0; state.panY = 0; renderTransform(); }
        if ((event.key === 'Delete' || event.key === 'Backspace') && state.selectedIds.length) { event.preventDefault(); if (!isBoardReadOnly) deleteSelectedObjects(); }
        if (state.selectedId && (event.key === '[' || event.key === ']')) { const item = objectById(); if (item) commit({ type: 'object.update', page_id: state.currentPageId, object_id: item.id, patch: { rotation: (item.rotation || 0) + (event.key === ']' ? 15 : -15) } }); }
      }, true);
      document.addEventListener('pointerdown', (event) => {
        if (!event.target.closest('.board-command-popover-wrap, #board-shape-menu, #board-brush-menu, [data-board-tool="shape"], [data-board-tool="pen"], [data-board-tool="highlighter"], [data-board-tool="eraser"]')) {
          $('#board-reaction-menu')?.classList.add('hidden');
          $('#board-timer-menu')?.classList.add('hidden');
          $('#board-control-menu')?.classList.add('hidden');
          $('#board-transfer-menu')?.classList.add('hidden');
          $('#board-shape-menu')?.classList.add('hidden');
          $('#board-brush-menu')?.classList.add('hidden');
          document.querySelectorAll('#board-tool-rail [data-board-tool="shape"]:not([data-board-shape-preset])')
            .forEach((button) => button.setAttribute('aria-expanded', 'false'));
          activeBoardPopoverTrigger = null;
        }
      });
      bindInspector();
      bindBoardTooltips();
    }

    function mountBoardV2() {
      if (!state.document) return;
      renderDocument();
      updateTool(state.tool);
    }

    function initTeacherControlPopover() {
      const toggle = document.getElementById('lesson-os-control-toggle');
      const popover = document.getElementById('lesson-os-control-popover');
      if (!toggle || !popover) return;

      toggle.addEventListener('click', (e) => {
        e.stopPropagation();
        const isOpen = !popover.classList.contains('hidden');
        popover.classList.toggle('hidden', isOpen);
        toggle.setAttribute('aria-expanded', String(!isOpen));
      });

      document.addEventListener('pointerdown', (e) => {
        if (!e.target.closest('#lesson-os-control-wrap')) {
          popover.classList.add('hidden');
          toggle.setAttribute('aria-expanded', 'false');
        }
      });

      const syncCanvasInput = document.getElementById('control-sync-canvas');
      const syncWindowPosInput = document.getElementById('control-sync-window-positions');
      const studentWhiteboardInput = document.getElementById('control-student-whiteboard-edit');
      const studentCodeEditInput = document.getElementById('control-student-code-edit');
      const studentFreezeInput = document.getElementById('control-student-freeze');
      const teacherControlsFocusInput = document.getElementById('control-teacher-controls-focus');
      const winCheckboxes = popover.querySelectorAll('.control-win-checkbox');

      function updateUiFromState() {
        const ctrl = controlState();
        if (syncCanvasInput) syncCanvasInput.checked = ctrl.canvas_sync !== false;
        if (syncWindowPosInput) syncWindowPosInput.checked = ctrl.window_positions_sync !== false;
        if (studentWhiteboardInput) studentWhiteboardInput.checked = ctrl.student_editing !== false;
        if (studentCodeEditInput) studentCodeEditInput.checked = ctrl.student_code_editing === true;
        if (studentFreezeInput) studentFreezeInput.checked = ctrl.freeze_student === true;
        if (teacherControlsFocusInput) teacherControlsFocusInput.checked = ctrl.teacher_controls_focus === true;

        const currentMode = ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : 'teacher');
        popover.querySelectorAll('.win-mode-btn').forEach((btn) => {
          const active = btn.dataset.mode === currentMode;
          btn.classList.toggle('is-active', active);
        });
        const descs = {
          teacher: 'Преподаватель управляет окнами, ученик видит их перемещение.',
          both: 'Оба участника могут открывать, закрывать и двигать окна с синхронизацией.',
          student: 'Ученик управляет окнами, преподаватель видит их перемещение.',
          independent: 'Свои окна: синхронизация отключена, каждый настраивает окна независимо.',
        };
        const modeDesc = document.getElementById('control-windows-mode-desc');
        if (modeDesc) modeDesc.textContent = descs[currentMode] || descs.teacher;

        const allowed = Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : [
          'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
        ];
        winCheckboxes.forEach((cb) => {
          cb.checked = allowed.includes(cb.dataset.windowId);
        });

        const badge = document.getElementById('lesson-os-control-badge');
        if (badge) {
          const isFollowing = (ctrl.canvas_sync !== false) || (currentMode !== 'independent');
          badge.classList.toggle('is-active', isFollowing);
          badge.textContent = isFollowing ? 'Следование: ВКЛ' : 'Следование: ВЫКЛ';
        }
      }

      function pushControlUpdate(newMode = null) {
        const allowed = [];
        winCheckboxes.forEach((cb) => {
          if (cb.checked) allowed.push(cb.dataset.windowId);
        });
        const ctrl = controlState();
        const mode = newMode || ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : 'teacher');
        const studentCodeEnabled = studentCodeEditInput ? studentCodeEditInput.checked : false;
        const updated = {
          canvas_sync: syncCanvasInput ? syncCanvasInput.checked : true,
          windows_mode: mode,
          windows_sync: mode !== 'independent',
          student_editing: studentWhiteboardInput ? studentWhiteboardInput.checked : true,
          window_positions_sync: syncWindowPosInput ? syncWindowPosInput.checked : true,
          student_code_editing: studentCodeEnabled,
          // Keep code_sync consistent with the 3-mode chip in #code-window header.
          code_sync: studentCodeEnabled ? true : (ctrl.code_sync !== false),
          teacher_controls_focus: teacherControlsFocusInput ? teacherControlsFocusInput.checked : false,
          windows_allowed: Array.from(new Set([...allowed, 'tracer-window'])),
        };
        const wasCanvasSyncOff = ctrl.canvas_sync === false;
        commit({ type: 'control.update', control: updated });
        updateUiFromState();
        syncCurrentRoomUi(controlState());
        if (wasCanvasSyncOff && updated.canvas_sync === true) {
          setTimeout(() => { window.booForceSyncLiveCamera?.(); }, 80);
          setTimeout(() => { window.booForceSyncLiveCamera?.(); }, 260);
        }
      }

      popover.querySelectorAll('.win-mode-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          pushControlUpdate(btn.dataset.mode);
        });
      });
      [syncCanvasInput, syncWindowPosInput, studentWhiteboardInput, studentCodeEditInput, teacherControlsFocusInput].forEach((input) => {
        input?.addEventListener('change', () => pushControlUpdate());
      });
      studentFreezeInput?.addEventListener('change', (event) => commitControl({ freeze_student: event.target.checked }));
      winCheckboxes.forEach((cb) => cb.addEventListener('change', () => pushControlUpdate()));

      // Ensure student viewport toggle button & checkbox match initial state
      if (typeof window.toggleStudentViewportOutline === 'function') {
        window.toggleStudentViewportOutline(Boolean(state.showStudentViewportOutline));
      }

      // Creator/admin-only network simulator UI wiring (always defaults to 'off' on reload)
      const netsimWrap = document.getElementById('control-netsim-presets');
      if (netsimWrap && trainerOsConfig.is_admin_or_creator) {
        const statusEl = document.getElementById('control-netsim-status');
        const refreshNetSimUi = (profileKey) => {
          const p = window.BooNetSim?.getProfile?.() || { key: 'off', label: 'Выкл', rtt: 0, jitter: 0, drop: 0, reorder: 0 };
          netsimWrap.querySelectorAll('.netsim-btn').forEach((btn) => {
            const active = btn.dataset.netsimPreset === (profileKey || p.key);
            btn.classList.toggle('is-active', active);
            btn.style.background = active ? '#eef2ff' : '#f8fafc';
            btn.style.borderColor = active ? '#6366f1' : '#cbd5e1';
            btn.style.color = active ? '#4338ca' : '#334155';
          });
          if (statusEl) {
            statusEl.textContent = p.key === 'off'
              ? 'Выкл · сбрасывается после обновления страницы'
              : `${p.label}: ${p.rtt}±${p.jitter}ms · ${p.drop}% drop · ${p.reorder}% reorder`;
          }
        };
        netsimWrap.addEventListener('click', (e) => {
          const btn = e.target.closest?.('[data-netsim-preset]');
          if (!btn) return;
          const presetKey = btn.dataset.netsimPreset;
          window.BooNetSim?.setPreset?.(presetKey);
          refreshNetSimUi(presetKey);
        });
        window.addEventListener('boostudy:netsim-changed', () => refreshNetSimUi());
        refreshNetSimUi('off');
      }

      // Creator/admin-only FPS HUD toggle (always defaults OFF on reload)
      const perfHudToggle = document.getElementById('control-perf-hud-toggle');
      if (perfHudToggle && trainerOsConfig.is_admin_or_creator) {
        perfHudToggle.checked = false;
        window.BooPerfHud?.setEnabled?.(false);
        perfHudToggle.addEventListener('change', (e) => {
          window.BooPerfHud?.setEnabled?.(Boolean(e.target.checked));
        });
      }

      updateUiFromState();
      window.addEventListener('boostudy:control-updated', updateUiFromState);
    }

    let boardV2Initialized = false;

    function initBoardV2() {
      if (boardV2Initialized) return;
      if ((!lessonId && !sandboxMode) || !$('#canvas-window')) return;
      boardV2Initialized = true;
      window.boostudyLessonControl = {
        canStudentWindow: (windowId) => canStudentWindow(windowId),
        canStudentMode: () => canStudentMode(),
        canEditCode: () => (state.role === 'teacher' || (!controlState().freeze_student && controlState().student_code_editing === true)),
        sendUi: (payload) => sendRoomUi(payload),
        queueCodeSync: (code, fileName) => queueCodeSync(code, fileName),
        sendCodeCursor: (start, end, fileName, options) => sendCodeCursor(start, end, fileName, options),
        refreshRemoteCodeCursors: () => {
          if (state.remoteCodeCursors) {
            Object.values(state.remoteCodeCursors).forEach((cur) => {
              if (typeof renderRemoteCodeCursor === 'function') renderRemoteCodeCursor(cur);
            });
          }
        },
        createVfsFile: (fileName, code) => {
          if (sandboxMode) dispatchSandboxFileState();
          else if (state.socket) state.socket.emit('lesson_vfs_file_create', { lesson_id: lessonId, file_name: fileName, code: code });
        },
        renameVfsFile: (oldName, newName, code) => {
          if (sandboxMode) dispatchSandboxFileState();
          else if (state.socket) state.socket.emit('lesson_vfs_file_rename', { lesson_id: lessonId, old_name: oldName, new_name: newName, code: code });
        },
        deleteVfsFile: (fileName) => {
          if (sandboxMode) dispatchSandboxFileState();
          else if (state.socket) state.socket.emit('lesson_vfs_file_delete', { lesson_id: lessonId, file_name: fileName });
        },
        switchVfsTab: (fileName) => {
          if (sandboxMode) dispatchSandboxFileState();
          else if (state.socket) state.socket.emit('lesson_vfs_tab_switch', { lesson_id: lessonId, file_name: fileName });
        },
        getControl: () => controlState(),
        showReaction: (message) => showReaction(message),
        commitControl: (patch) => commitControl(patch),
      };
      window.controlState = controlState;
      window.commitControl = commitControl;
      window.state = state;
      window.boostudyWhiteboard = {
        state: state,
        activatePage: (pageId) => {
          if (!pageId) return;
          if (!state.document?.pages.some((page) => page.id === pageId)) return;
          if (state.canPresent || (sandboxMode && state.canEdit)) {
            commit({ type: 'page.activate', page_id: pageId });
          } else if (sandboxMode) {
            setActivePage(pageId);
          } else {
            setSelection([]);
            renderDocument();
          }
        },
        createPage: (title) => {
          if (state.canPresent || (sandboxMode && state.canEdit)) {
            const newId = uid('page');
            commit({ type: 'page.create', title: title || 'Новая страница', page_id: newId });
            return newId;
          }
          return null;
        },
        renamePage: (pageId, title) => {
          const p = state.document?.pages?.find(x => x.id === pageId);
          if (p && (state.canPresent || (sandboxMode && state.canEdit))) commitPageRename(p, title);
        },
        deletePage: (pageId) => {
          const p = state.document?.pages?.find(x => x.id === pageId);
          if (p && (state.canPresent || (sandboxMode && state.canEdit))) commit({ type: 'page.delete', page_id: pageId });
        },
        getPages: () => (state.document?.pages || []),
        getActivePageId: () => state.currentPageId,
        toggleStudentViewportOutline: () => toggleStudentViewportOutline(),
        focusOnStudentViewport: (userId) => focusOnStudentViewport(userId),
        sendStudentViewport: (immediate) => sendStudentViewport(immediate),
        renderStudentViewportIndicators: () => renderStudentViewportIndicators(),
      };
      bindBoardEvents();
      loadBoard();
      mountLessonCanvasOverlay();
      if (!sandboxMode) {
        connectCanvasOverlaySync();
      }
      if (trainerOsConfig.is_studio_teacher) {
        try {
          initTeacherControlPopover();
        } catch (e) {
          console.warn('[trainer] Failed to init teacher control popover:', e);
        }
      }
      if (!sandboxMode) {
        if (typeof window.io === 'function') {
          setupSocket();
        } else {
          const socketScript = document.createElement('script');
          socketScript.src = (window.trainerOsConfig?.socket_io_url || '/static/js/socket.io.min.js') + '?v=20261010-live-sync';
          socketScript.onload = setupSocket;
          document.head.appendChild(socketScript);
        }
      }
      const originalSwitch = window.switchRoomWorkMode;
      if (typeof originalSwitch === 'function' && !originalSwitch.__boardV2Wrapped) {
        const wrappedSwitch = function(mode, options = {}) { originalSwitch(mode, options); if (mode === 'board') setTimeout(mountBoardV2, 0); };
        wrappedSwitch.__boardV2Wrapped = true;
        window.switchRoomWorkMode = wrappedSwitch;
      }
    }

    const startBoardV2 = () => {
      if (sandboxMode) state.version = Number(trainerOsConfig.sandbox_document_version || 0);
      initBoardV2();
      if (trainerOsConfig.room_mode && !window.boostudyLessonControl) setTimeout(initBoardV2, 0);
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startBoardV2, { once: true });
    else startBoardV2();
  })();
