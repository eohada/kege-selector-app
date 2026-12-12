/**
 * BooStudy Whiteboard OS — полнофункциональная интерактивная доска для уроков и домашних заданий.
 *
 * Возможности:
 * - Все типы выделения: одиночное, множественное, прямоугольное (Marquee), произвольное (Lasso).
 * - Трансформация: перемещение, масштабирование (8 handles), свободный поворот (rotation handle), отражение (flip).
 * - Рисование: карандаш, перо, кисть, маркер-хайлайтер, стирание штрихов / объектов, лазерная указка с затуханием, пипетка.
 * - Стилизация: сплошные, пунктирные, штриховые линии, сглаживание, сила нажатия, скетч-стиль с вибрацией, автовыпрямление и автоопределение фигур.
 * - Библиотека фигур 2D и 3D: прямоугольники, эллипсы, треугольники, ромб, трапеция, многоугольник, звезда, облако, скобки, куб, цилиндр, конус, пирамида, выноски, блок-схемы, графы, умные соединители.
 * - Геометрические инструменты: интерактивная линейка (см/мм), транспортир (0-180°), циркуль, координатные оси и сетка, точки с координатами.
 * - Текст и формулы: типографика, Markdown, редактор LaTeX с формулами (KaTeX) и быстрой палитрой математических символов.
 * - Информатика и STEM: таблицы истинности, симулятор логических схем (AND/OR/NOT/XOR), двоичный калькулятор и перевод систем счисления, графы (Дейкстра, BFS, DFS), деревья Фано, Черепаха, построение графиков функций y=f(x), числовые прямые.
 * - Интерактивные карточки: стикеры Miro, флеш-карточки (3D flip), спойлеры со скрытым ответом, чек-листы, счётчики, таймеры, кубик/ГСЧ.
 * - Медиа: вставка картинок (Ctrl+V, Drag & Drop, URL), поворот, прозрачность, снимок области холста, экспорт в PNG/SVG/PDF/JSON.
 * - Холст: многостраничность, сетки (в точку, клетка, линейка, миллиметровка, координатная), интерактивная миникарта, полноэкранный режим.
 * - Каталог инструментов (Ctrl+K) с категоризацией и поиском.
 */
(function () {
  'use strict';

  // Do not initialize whiteboard overlay in embedded answer window
  if (typeof window !== 'undefined') {
    if (window.location.search.includes('embedded=answer') ||
        document.body?.classList.contains('tw-embedded-answer') ||
        document.documentElement?.classList.contains('tw-embedded-answer')) {
      return;
    }
  }

  // --- Palettes & Constants ---
  const COLOR_PRESETS = [
    '#0f172a', '#6366f1', '#3b82f6', '#06b6d4',
    '#10b981', '#84cc16', '#f59e0b', '#ef4444',
    '#ec4899', '#8b5cf6', '#64748b', '#ffffff'
  ];

  const HIGHLIGHTER_COLORS = [
    '#fef08a', '#bbf7d0', '#bfdbfe', '#fbcfe8', '#fed7aa', '#ddd6fe'
  ];
  const LOCAL_TABLE_REPLICA_ID = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);

  const NOTE_THEMES = [
    { id: 'yellow', color: '#fef08a', name: 'Жёлтый' },
    { id: 'purple', color: '#ede9fe', name: 'Фиолетовый' },
    { id: 'blue', color: '#dbeafe', name: 'Синий' },
    { id: 'green', color: '#dcfce7', name: 'Зелёный' },
    { id: 'pink', color: '#fce7f3', name: 'Розовый' },
    { id: 'orange', color: '#ffedd5', name: 'Оранжевый' }
  ];

  const SIZE_PRESETS = [
    { size: 2, label: '2px', dot: 3, name: 'Тонкая' },
    { size: 4, label: '4px', dot: 5, name: 'Средняя' },
    { size: 8, label: '8px', dot: 8, name: 'Маркер' },
    { size: 14, label: '14px', dot: 12, name: 'Жирная' }
  ];

  const LASER_COLOR_PRESETS = [
    { color: '#ef4444', name: 'Неоновый красный' },
    { color: '#10b981', name: 'Изумрудный луч' },
    { color: '#06b6d4', name: 'Неоновый циан' },
    { color: '#3b82f6', name: 'Электрический синий' },
    { color: '#a855f7', name: 'Неоновый фиолетовый' },
    { color: '#ec4899', name: 'Яркий розовый' },
    { color: '#f59e0b', name: 'Янтарно-золотой' },
    { color: '#ffffff', name: 'Белоснежный луч' },
    { color: '#84cc16', name: 'Лаймовый луч' }
  ];

  const LASER_SIZE_PRESETS = [
    { width: 4, label: 'Тонкий', name: '4px' },
    { width: 7, label: 'Средний', name: '7px' },
    { width: 12, label: 'Толстый', name: '12px' }
  ];

  // --- Global State ---
  let isOpen = false;
  let taskId = null;
  let contextType = 'submission';
  let contextId = null;

  // Multi-page System
  let pages = [
    { id: 'page_1', title: 'Страница 1', background: 'dots', strokes: [] }
  ];
  let currentPageId = 'page_1';
  let strokes = []; // Pointer to active page strokes
  let redoStack = [];
  let boardUndoHistory = [];
  let boardRedoHistory = [];
  let selectedIds = new Set();
  let clipboardObjects = [];
  const imageCache = new Map();
  const imageRetryState = new Map();
  const IMAGE_RETRY_DIAGNOSTIC_FAILURES = 3;
  const IMAGE_RETRY_DIAGNOSTIC_INTERVAL_MS = 60_000;
  let lastImageRetryDiagnosticAt = 0;
  let recentColors = ['#0f172a', '#6366f1', '#10b981', '#f59e0b'];

  function getCanvasImage(src) {
    if (!src) return null;
    let image = imageCache.get(src);
    const retry = imageRetryState.get(src);
    if (retry) {
      if (Date.now() < retry.retryAt) return null;
      imageCache.delete(src);
      image = null;
    }
    if (image) return image.complete && image.naturalWidth === 0 ? null : image;

    image = new Image();
    image.onload = () => {
      Promise.resolve()
        .then(() => (typeof image.decode === 'function' ? image.decode() : undefined))
        .then(() => {
          if (imageCache.get(src) !== image) return;
          imageRetryState.delete(src);
          redraw();
        })
        .catch(() => markCanvasImageFailure(src, image));
    };
    image.onerror = () => markCanvasImageFailure(src, image);
    imageCache.set(src, image);
    image.src = src;
    return image;
  }

  function markCanvasImageFailure(src, image) {
    if (imageCache.get(src) !== image) return;
    const previous = imageRetryState.get(src);
    const failures = (previous?.failures || 0) + 1;
    const delay = Math.min(30000, 1000 * (2 ** (failures - 1)));
    const retry = { failures, retryAt: Date.now() + delay };
    imageRetryState.set(src, retry);
    const now = Date.now();
    if (failures >= IMAGE_RETRY_DIAGNOSTIC_FAILURES
      && now - lastImageRetryDiagnosticAt >= IMAGE_RETRY_DIAGNOSTIC_INTERVAL_MS) {
      lastImageRetryDiagnosticAt = now;
      console.warn('Canvas image failed repeatedly; automatic retry scheduled.', {
        consecutiveFailures: failures,
        retryDelayMs: delay,
      });
    }
    window.setTimeout(() => {
      if (imageCache.get(src) !== image || imageRetryState.get(src) !== retry) return;
      imageCache.delete(src);
      redraw();
    }, delay);
  }

  // Active Tool & Properties
  // Tools: 'select', 'lasso', 'pan', 'pen', 'pencil', 'brush', 'highlighter',
  //        'eraser_stroke', 'eraser_object', 'laser', 'eyedropper',
  //        'shape', 'connector', 'note', 'text', 'math', 'ruler', 'protractor'
  let tool = 'pen';
  let currentShape = 'rectangle';
  let penColor = '#6366f1';
  let highlighterColor = '#fef08a';
  let penSize = 3;
  let penOpacity = 1;
  let strokeStyle = 'solid'; // 'solid', 'dashed', 'dotted', 'sketch'
  let isStrictShape = false;
  let fillColor = null; // null or hex
  let shapeFill = 'none'; // 'none' | 'semi' | 'solid'
  let airbrushDensity = 0.75; // 0.25 | 0.5 | 0.75 | 1.0

  const ALL_SHAPE_IDS = [
    'rectangle', 'square', 'rounded-rect', 'circle', 'ellipse', 'semicircle', 'sector',
    'triangle', 'right-triangle', 'equilateral-triangle', 'rhombus', 'parallelogram', 'trapezoid', 'polygon', 'star',
    'cloud', 'callout', 'brackets', 'cube', 'cylinder', 'cone', 'pyramid',
    'line', 'arrow', 'double-arrow', 'curved-arrow',
    'process', 'decision', 'io', 'terminal'
  ];

  // Viewport Transform
  let viewScale = 1;
  let lastSelectionEventKey = null;
  let viewOffsetX = 0;
  let viewOffsetY = 0;
  let snapMode = 'none';
  let moveStartScreenBounds = null;
  const SNAP_GRID_WORLD_STEP = 20;
  const OBJECT_SNAP_TOLERANCE_PX = 8;
  let dpr = 1;
  let lastCullingStats = null;

  // Laser Pointer State
  let laserTrail = [];
  const remoteLaserTrails = new Map();
  let laserAnimFrame = null;
  let laserCanvas = null;
  let laserCtx = null;
  let laserCleared = true;
  let laserColor = '#ef4444';
  try {
    const savedLColor = localStorage.getItem('boo_whiteboard_laser_color');
    if (savedLColor) laserColor = savedLColor;
  } catch (_) {}
  let laserWidth = 7;
  try {
    const savedLWidth = parseInt(localStorage.getItem('boo_whiteboard_laser_width') || '7', 10);
    if (savedLWidth) laserWidth = savedLWidth;
  } catch (_) {}
  let laserMenu = null;
  let lastPointerPos = null;
  let roomCursorSpotlight = false;
  let lastRoomCursorWorld = null;
  let roomCursorHeartbeat = null;
  let spotlightButton = null;
  const remoteRoomCursors = new Map();
  const ROOM_CURSOR_TRANSIENT_MS = 2400;
  const ROOM_CURSOR_SPOTLIGHT_MS = 6000;
  let currentBrush = 'pen'; // 'pen' | 'pencil' | 'brush' | 'highlighter'
  let currentEraserMode = 'eraser_stroke';

  // Realtime Sync Adapter & Remote State
  let realtimeSyncAdapter = null;
  const remoteLiveStrokes = new Map();
  const remoteLiveStrokeDedicatedPreview = new WeakSet();
  const locallyDeletedStrokeIds = new Set();
  const LOCAL_DELETE_TOMBSTONE_LIMIT = 10000;
  let isReadOnly = false;
  let isReviewMode = false;
  let showTeacherLayer = true;
  let isTeacherDraftMode = false;
  let currentUserId = null;

  function isRoomCursorPilotEnabled() {
    return Boolean(window.trainerOsConfig?.room_mode && window.trainerOsConfig?.canvas_pro_pilot_enabled);
  }

  function rememberDeletedStrokeIds(strokeIds) {
    (Array.isArray(strokeIds) ? strokeIds : [strokeIds]).forEach((value) => {
      const id = String(value || '');
      if (!id) return;
      locallyDeletedStrokeIds.delete(id);
      locallyDeletedStrokeIds.add(id);
      remoteLiveStrokes.delete(id);
    });
    while (locallyDeletedStrokeIds.size > LOCAL_DELETE_TOMBSTONE_LIMIT) {
      locallyDeletedStrokeIds.delete(locallyDeletedStrokeIds.values().next().value);
    }
  }

  function getCurrentUserId() {
    return currentUserId || (typeof window !== 'undefined' ? (window.trainerOsConfig?.user_id || window.trainerOsConfig?.viewer_id || null) : null);
  }

  // DOM Elements
  let overlay = null;
  let canvas = null;
  let ctx = null;
  let objectLayer = null;
  let selectionBox = null;
  let marqueeBox = null;
  let contextBar = null;
  let toolbar = null;
  let brushMenu = null;
  let shapesMenu = null;
  let propPopover = null;
  let zoomIsland = null;
  let pagesBar = null;
  let minimapEl = null;
  let minimapCanvas = null;
  let minimapCtx = null;
  let catalogModal = null;
  let exportModal = null;
  let mathModal = null;
  let bgSelectorPopover = null;
  let saveStatus = null;
  let clearConfirm = null;
  let fab = null;
  let fabBadge = null;
  let embeddedTarget = null;
  let hiddenFileInput = null;
  let textEditor = null;

  // Eraser Menu & Sizing
  let eraserSize = 24;
  try {
    const savedEraser = localStorage.getItem('boo_whiteboard_eraser_size');
    if (savedEraser) eraserSize = Math.max(6, Math.min(100, parseInt(savedEraser, 10) || 24));
  } catch (e) {}
  let eraserMenu = null;
  let moreMenu = null;


  // Interaction State
  let isPointerDown = false;
  let interactionMode = null; // 'draw' | 'pan' | 'move' | 'resize' | 'rotate' | 'marquee' | 'lasso'
  let currentStroke = null;
  let currentStrokeInBaseCanvas = false;
  let lassoPoints = [];
  let panStart = null;
  let lastCameraSyncTime = 0;
  let spaceKeyHeld = false;
  let middlePanActive = false;
  let dragStartPos = { x: 0, y: 0 };
  let lastSelectionSyncTime = 0;
  let selectionSyncTimer = null;
  let selectionSyncPending = false;
  let resizeHandle = null;
  let resizeStartBounds = null;
  let resizeSnapshot = null;
  let moveSnapshot = null;
  let moveFrameMemberIds = new Set();
  let moveEraserMaskIds = new Set();
  let moveLockedIds = new Set();
  let rotateSnapshot = null;
  let selectionHistoryBefore = null;
  const remoteObjectLocks = new Map();
  let activeObjectInteraction = null;
  let rotateStartAngle = 0;
  let rotateCenter = { x: 0, y: 0 };
  let marqueeStart = { x: 0, y: 0 };

  // Alignment Guides
  let activeGuides = []; // array of { type: 'h'|'v', pos: number }

  // Toolbar drag state
  let tbDragging = false;
  let tbDragStart = { x: 0, y: 0, left: 0, top: 0 };

  // Persistence State
  let dirty = false;
  let saveTimer = null;
  let pendingSavePromise = null;
  const LOAD_CACHE_TTL_MS = 15000;
  const LOAD_DEBOUNCE_MS = 250;
  let loadState = { key: null, lastAt: 0, lastData: null, promise: null };
  let checkTimer = null;

  function generateId(prefix = 'obj') {
    return `${prefix}_${Math.random().toString(36).slice(2, 9)}_${Date.now().toString(36)}`;
  }

  function getActivePage() {
    let p = pages.find((pg) => pg.id === currentPageId);
    if (!p) {
      if (currentPageId) {
        p = { id: currentPageId, title: `Страница ${pages.length + 1}`, background: 'dots', strokes: [] };
        pages.push(p);
      } else {
        p = pages[0] || { id: 'page_1', title: 'Страница 1', background: 'dots', strokes: [] };
        currentPageId = p.id;
      }
    }
    return p;
  }

  function syncPageStrokes() {
    const page = getActivePage();
    strokes = page.strokes;
  }

  function storageKey() {
    if (!taskId && !contextId) return null;
    return `boo.canvas.${contextType || 'submission'}.${contextId || 'none'}.${taskId || 'general'}`;
  }

  function contextKey() {
    if (!taskId && !contextId) return null;
    return `${contextType || 'submission'}:${contextId || 'none'}:${taskId || 'general'}`;
  }

  function saveLocal() {
    const key = storageKey();
    if (!key) return;
    try {
      const payload = {
        version: 2,
        pages,
        currentPageId,
        strokes, // legacy compatibility
      };
      // Strip large data URL images to protect localStorage quota
      const json = JSON.stringify(payload, (k, v) => {
        if (k === '_bounds' || k === '_cacheCanvas' || k === '_cacheOrigin' || k === '_airbrushCacheState') return undefined;
        if (k === 'src' && typeof v === 'string' && v.startsWith('data:image/') && v.length > 500) {
          return '';
        }
        return v;
      });
      try {
        localStorage.setItem(key, json);
      } catch (err) {
        if (err && (err.name === 'QuotaExceededError' || err.code === 22)) {
          // Prune older canvas cache keys
          try {
            const keysToRemove = [];
            for (let i = 0; i < localStorage.length; i++) {
              const k = localStorage.key(i);
              if (k && (k.startsWith('canvas_') || k.startsWith('boostudy_canvas_')) && k !== key) {
                keysToRemove.push(k);
              }
            }
            keysToRemove.forEach((k) => localStorage.removeItem(k));
            localStorage.setItem(key, json);
          } catch (_) {}
        }
      }
    } catch (_) {}
  }

  function loadLocal() {
    const key = storageKey();
    if (!key) return null;
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return parsed;
    } catch (_) {
      return null;
    }
  }

  function csrfToken() {
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? m.getAttribute('content') : '';
  }

  // --- Initialization & DOM Setup ---

  function init() {
    if (overlay && document.body.contains(overlay)) return;

    if (overlay && !document.body.contains(overlay)) {
      try {
        overlay?.remove();
        toolbar?.remove();
        brushMenu?.remove();
        shapesMenu?.remove();
        laserMenu?.remove();
        propPopover?.remove();
        zoomIsland?.remove();
        pagesBar?.remove();
        minimapEl?.remove();
        catalogModal?.remove();
        exportModal?.remove();
        mathModal?.remove();
        bgSelectorPopover?.remove();
        saveStatus?.remove();
        clearConfirm?.remove();
        fab?.remove();
        hiddenFileInput?.remove();
        eraserMenu?.remove();
        moreMenu?.remove();
        laserCanvas?.remove();
      } catch (e) {}
      overlay = null;
      canvas = null;
      ctx = null;
      laserCanvas = null;
      laserCtx = null;
      laserMenu = null;
      eraserMenu = null;
      moreMenu = null;
    }

    createFileInput();
    createFab();
    createOverlay();
    createToolbar();
    createBrushMenu();
    createShapesMenu();
    createLaserMenu();
    createEraserMenu();
    createMoreMenu();
    createPropPopover();
    createZoomIsland();
    createPagesBar();
    createMinimap();
    createCatalogModal();
    createExportModal();
    createMathModal();
    createBgSelectorPopover();
    createSaveStatus();
    createClearConfirm();

    window.removeEventListener('resize', resizeCanvas);
    document.removeEventListener('keydown', onKeyDown);
    document.removeEventListener('keyup', onKeyUp);
    document.removeEventListener('paste', onPaste);
    document.removeEventListener('pointerdown', onGlobalPointerDown);

    window.addEventListener('resize', resizeCanvas);
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('keyup', onKeyUp);
    document.addEventListener('paste', onPaste);
    document.addEventListener('pointerdown', onGlobalPointerDown);

    startLaserLoop();
    ensureKaTeXLoaded();
  }

  function createFileInput() {
    hiddenFileInput = document.createElement('input');
    hiddenFileInput.type = 'file';
    hiddenFileInput.accept = 'image/*,application/pdf';
    hiddenFileInput.style.display = 'none';
    hiddenFileInput.addEventListener('change', (e) => {
      if (isReadOnly) { e.target.value = ''; return; }
      if (e.target.files && e.target.files[0]) {
        const file = e.target.files[0];
        if (file.type.startsWith('image/')) {
          compressAndInsertImage(file);
        } else if (file.type === 'application/pdf') {
          insertPdfPlaceholder(file);
        }
        e.target.value = '';
      }
    });
    document.body.appendChild(hiddenFileInput);
  }

  function createFab() {
    fab = document.createElement('button');
    fab.className = 'boo-canvas-fab';
    fab.type = 'button';
    fab.title = 'BooStudy Whiteboard OS';
    fab.innerHTML = '<i class="ph-bold ph-chalkboard-teacher"></i>';
    fabBadge = document.createElement('div');
    fabBadge.className = 'fab-badge';
    fabBadge.style.display = 'none';
    fab.appendChild(fabBadge);
    fab.addEventListener('click', toggle);
    document.body.appendChild(fab);
    syncFabVisibility();
  }

  function createOverlay() {
    overlay = document.createElement('div');
    overlay.className = 'boo-canvas-overlay boo-bg-dots';
    if (isReadOnly) overlay.classList.add('is-read-only');
    overlay.dataset.tool = tool;

    canvas = document.createElement('canvas');
    canvas.setAttribute('aria-label', 'Область интерактивной доски BooStudy.');
    canvas.tabIndex = 0;
    overlay.appendChild(canvas);

    // Interactive DOM Object Layer
    objectLayer = document.createElement('div');
    objectLayer.className = 'boo-canvas-object-layer';
    overlay.appendChild(objectLayer);

    // Selection Bounding Box
    selectionBox = document.createElement('div');
    selectionBox.className = 'boo-canvas-selection-box';
    selectionBox.style.display = 'none';

    // 8 Resize Handles + Rotation Handle
    const handles = ['tl', 'tc', 'tr', 'mr', 'br', 'bc', 'bl', 'ml'];
    handles.forEach((h) => {
      const handleEl = document.createElement('div');
      handleEl.className = `boo-canvas-handle handle-${h}`;
      handleEl.dataset.handle = h;
      handleEl.addEventListener('pointerdown', (e) => onHandlePointerDown(e, h));
      selectionBox.appendChild(handleEl);
    });

    const rotHandle = document.createElement('div');
    rotHandle.className = 'boo-canvas-handle handle-rot';
    rotHandle.title = 'Повернуть объект';
    rotHandle.addEventListener('pointerdown', onRotatePointerDown);
    selectionBox.appendChild(rotHandle);

    overlay.appendChild(selectionBox);

    // Marquee Selection Box
    marqueeBox = document.createElement('div');
    marqueeBox.className = 'boo-canvas-marquee';
    marqueeBox.style.display = 'none';
    overlay.appendChild(marqueeBox);

    // Topmost Canvas for Laser Pointer (ALWAYS on top of all elements)
    laserCanvas = document.createElement('canvas');
    laserCanvas.className = 'boo-canvas-laser-top';
    laserCanvas.setAttribute('aria-hidden', 'true');
    laserCanvas.style.pointerEvents = 'none';
    laserCanvas.style.position = 'absolute';
    laserCanvas.style.top = '0';
    laserCanvas.style.left = '0';
    laserCanvas.style.width = '100%';
    laserCanvas.style.height = '100%';
    laserCanvas.style.zIndex = '2147483647';
    overlay.appendChild(laserCanvas);
    laserCtx = laserCanvas.getContext('2d');

    // Floating Context Bar
    createContextBar();

    document.body.appendChild(overlay);
    ctx = canvas.getContext('2d');

    // Canvas & Pointer Interaction Events
    canvas.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerCancel);
    canvas.addEventListener('pointerleave', () => {
      if (tool === 'laser' && isPointerDown) {
        realtimeSyncAdapter?.onLaserMove?.(null, false);
      }
    });
    canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    canvas.addEventListener('dblclick', (e) => {
      if (isReadOnly) return;
      const { x: screenX, y: screenY } = clientToViewport(e.clientX, e.clientY);
      const hit = hitTest(screenX, screenY);
      if (hit) {
        if (hit.type === 'text') {
          const p = hit.points[0];
          const activeRect = getActiveTaskContentRect();
          const sp = pointToScreen(p, hit, activeRect);
          beginTextEntry({ clientX: sp.x, clientY: sp.y }, hit.space, p, hit);
        } else if (hit.type === 'math') {
          openMathModal(hit);
        }
      }
    });

    overlay.addEventListener('wheel', onWheel, { passive: false });

    // Drag & Drop
    overlay.addEventListener('dragover', (e) => {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    });
    overlay.addEventListener('drop', (e) => {
      e.preventDefault();
      if (isReadOnly) return;
      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        compressAndInsertImage(e.dataTransfer.files[0], e.clientX, e.clientY);
      }
    });
  }

  // --- Left Dock Toolbar ---

  function createToolbar() {
    const savedToolPreferences = loadToolFamilyPreferences();
    if (savedToolPreferences.brush) {
      currentBrush = savedToolPreferences.brush;
      if (tool === 'pen') tool = savedToolPreferences.brush;
    }
    if (savedToolPreferences.shape) currentShape = savedToolPreferences.shape;
    if (savedToolPreferences.eraser) currentEraserMode = savedToolPreferences.eraser;

    toolbar = document.createElement('div');
    toolbar.className = 'boo-canvas-toolbar tw-canvas-toolbar-polished';
    toolbar.addEventListener('pointerdown', (e) => {
      e.stopPropagation();
      onToolbarDragStart(e);
    });
    toolbar.addEventListener('mousedown', (e) => e.stopPropagation());
    toolbar.addEventListener('pointerup', (e) => e.stopPropagation());
    toolbar.addEventListener('mouseup', (e) => e.stopPropagation());

    // 1. Select (V) / Lasso toggle
    const selectBtn = mkBtn('ph-cursor', 'Выделение (V) / Двойной клик: Лассо', () => {
      if (tool === 'select') setTool('lasso');
      else setTool('select');
    });
    selectBtn.id = 'boo-tb-select';
    toolbar.appendChild(selectBtn);

    // 2. Hand / Pan (H)
    const panBtn = mkBtn('ph-hand', 'Рука / Перемещение (H)', () => setTool('pan'));
    panBtn.id = 'boo-tb-pan';
    toolbar.appendChild(panBtn);

    const roomMode = isRoomCursorPilotEnabled();
    spotlightButton = mkBtn('ph-crosshair', 'Фокус курсора (Spotlight)', () => setCursorSpotlight(!roomCursorSpotlight));
    spotlightButton.id = 'boo-tb-spotlight';
    spotlightButton.setAttribute('aria-pressed', 'false');
    spotlightButton.style.display = roomMode ? '' : 'none';
    toolbar.appendChild(spotlightButton);

    const appendToolFamily = (mainButton, disclosureId, disclosureLabel, onOpen) => {
      const familyControl = document.createElement('div');
      familyControl.className = 'tb-family-control';
      familyControl.appendChild(mainButton);

      const disclosure = mkBtn('ph-caret-down', disclosureLabel, onOpen);
      disclosure.id = disclosureId;
      disclosure.classList.add('tb-family-disclosure');
      disclosure.setAttribute('aria-haspopup', 'true');
      disclosure.setAttribute('aria-expanded', 'false');
      familyControl.appendChild(disclosure);
      toolbar.appendChild(familyControl);
    };

    // 2b. Review Layer Toggle (L)
    const reviewLayerBtn = mkBtn('ph-eye', 'Пометки проверки (L) — скрыть / показать слой учителя', () => {
      toggleTeacherLayer();
    });
    reviewLayerBtn.id = 'boo-tb-review-layer';
    reviewLayerBtn.classList.add('tb-review-layer-btn');
    reviewLayerBtn.style.display = 'none';
    toolbar.appendChild(reviewLayerBtn);

    // 3. Pen / Brush Flyout (P)
    const penBtn = mkBtn('ph-pencil-simple-line', 'Кисть (P) — использовать последнюю выбранную', () => {
      setTool(currentBrush || 'ballpoint');
    });
    penBtn.id = 'boo-tb-pen';
    penBtn.classList.add('active');
    appendToolFamily(penBtn, 'boo-tb-pen-disclosure', 'Другие кисти и параметры пера', () => toggleBrushMenu());

    // 4. Color & Thickness Quick Button (opens detailed props popover)
    const propsBtn = document.createElement('button');
    propsBtn.type = 'button';
    propsBtn.className = 'tb-props-btn';
    propsBtn.id = 'boo-tb-props';
    propsBtn.title = 'Параметры кисти, цвет и размер';
    propsBtn.setAttribute('aria-label', propsBtn.title);
    propsBtn.innerHTML = `
      <span class="tb-props-swatch" style="background-color: ${penColor}"></span>
      <span class="tb-props-size-badge">${penSize}</span>
    `;
    propsBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
    propsBtn.addEventListener('mousedown', (e) => e.stopPropagation());
    propsBtn.addEventListener('pointerup', (e) => e.stopPropagation());
    propsBtn.addEventListener('mouseup', (e) => e.stopPropagation());
    propsBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      togglePropPopover();
    });
    toolbar.appendChild(propsBtn);

    // 5. Shapes Flyout (R)
    const shapeBtn = mkBtn('ph-rectangle', 'Фигура (R) — использовать последнюю выбранную', () => {
      setTool(currentShape || 'rectangle');
    });
    shapeBtn.id = 'boo-tb-shape';
    appendToolFamily(shapeBtn, 'boo-tb-shape-disclosure', 'Другие фигуры и параметры', () => toggleShapesMenu());

    // 6. Eraser (E) with thickness menu
    const eraserBtn = mkBtn('ph-eraser', `Ластик (E) — ${eraserSize}px`, () => {
      setTool(currentEraserMode);
    });
    eraserBtn.id = 'boo-tb-eraser';
    appendToolFamily(eraserBtn, 'boo-tb-eraser-disclosure', 'Режимы и параметры ластика', () => toggleEraserMenu());

    // 7. More Tools Flyout (...)
    const moreBtn = mkBtn('ph-dots-three-outline-vertical', 'Ещё инструменты', () => {
      toggleMoreMenu();
    });
    moreBtn.id = 'boo-tb-more';
    moreBtn.classList.add('tb-btn-has-menu');
    toolbar.appendChild(moreBtn);

    toolbar.appendChild(mkSep());

    // 17. Undo & Redo
    const undoBtn = mkBtn('ph-arrow-counter-clockwise', 'Отменить (Ctrl+Z)', undo);
    undoBtn.id = 'boo-tb-undo';
    toolbar.appendChild(undoBtn);

    const redoBtn = mkBtn('ph-arrow-clockwise', 'Вернуть (Ctrl+Y)', redo);
    redoBtn.id = 'boo-tb-redo';
    toolbar.appendChild(redoBtn);

    // 18. Export
    const exportBtn = mkBtn('ph-export', 'Экспорт доски (PNG/SVG/PDF/JSON)', () => openExportModal());
    exportBtn.id = 'boo-tb-export';
    toolbar.appendChild(exportBtn);

    // 19. Clear All
    const clearBtn = mkBtn('ph-trash', 'Очистить страницу', () => {
      if (!strokes.length) return;
      toggleClearConfirm();
    });
    clearBtn.id = 'boo-tb-clear';
    toolbar.appendChild(clearBtn);

    // 20. Close (Overlay mode)
    const closeBtn = mkBtn('ph-x', 'Закрыть холст (Esc)', close);
    closeBtn.className += ' tb-close-btn';
    toolbar.appendChild(closeBtn);

    document.body.appendChild(toolbar);
    if (isReadOnly) toolbar.classList.add('is-read-only');
    toolbar.style.display = 'none';
    setTool(tool);
    updateShapeIcon();
  }

  function loadToolFamilyPreferences() {
    try {
      const saved = JSON.parse(localStorage.getItem('boo_whiteboard_tool_families_v1') || '{}');
      const brushIds = ['pen', 'ballpoint', 'fountain_pen', 'pencil', 'brush', 'felt_tip', 'highlighter', 'neon', 'airbrush', 'dashed_pen'];
      return {
        brush: brushIds.includes(saved.brush) ? saved.brush : null,
        shape: ALL_SHAPE_IDS.includes(saved.shape) ? saved.shape : null,
        eraser: ['eraser_stroke', 'eraser_object'].includes(saved.eraser) ? saved.eraser : null,
      };
    } catch (e) {
      return {};
    }
  }

  function saveToolFamilyPreferences() {
    try {
      localStorage.setItem('boo_whiteboard_tool_families_v1', JSON.stringify({
        brush: currentBrush,
        shape: currentShape,
        eraser: currentEraserMode,
      }));
    } catch (e) {
      // Preferences are optional when browser storage is unavailable.
    }
  }

  // --- Extended Shapes Flyout Menu ---

  function createShapesMenu() {
    shapesMenu = document.createElement('div');
    shapesMenu.className = 'boo-canvas-shapes-menu';
    shapesMenu.style.display = 'none';

    // 1. Stroke Color Section
    const colorSec = document.createElement('div');
    colorSec.className = 'boo-shapes-menu-section';
    colorSec.innerHTML = `
      <div class="boo-shapes-menu-label">
        <span>Цвет контура</span>
      </div>
    `;
    const colorGrid = document.createElement('div');
    colorGrid.className = 'boo-brush-color-grid';
    COLOR_PRESETS.forEach((c) => {
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'boo-brush-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
      sw.dataset.color = c;
      sw.style.backgroundColor = c;
      sw.title = c;
      sw.setAttribute('aria-label', `Цвет контура ${c}`);
      sw.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenColor(c);
      });
      colorGrid.appendChild(sw);
    });
    const customLabel = document.createElement('label');
    customLabel.className = 'boo-brush-custom-color';
    customLabel.title = 'Свой цвет';
    customLabel.innerHTML = `
      <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
      <input type="color" class="boo-brush-native-color" value="${penColor}">
    `;
    const nativeColorInput = customLabel.querySelector('input');
    nativeColorInput.addEventListener('input', (e) => setPenColor(e.target.value));
    colorGrid.appendChild(customLabel);
    colorSec.appendChild(colorGrid);
    shapesMenu.appendChild(colorSec);

    // 2. Fill Style Section
    const fillSec = document.createElement('div');
    fillSec.className = 'boo-shapes-menu-section';
    fillSec.innerHTML = `
      <div class="boo-shapes-menu-label">
        <span>Заливка фигуры</span>
      </div>
      <div class="boo-shapes-fill-group">
        <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'none' ? 'active' : ''}" data-fill="none">
          <i class="ph-bold ph-square" style="font-size: 13px;"></i>
          <span>Контур</span>
        </button>
        <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'semi' ? 'active' : ''}" data-fill="semi">
          <i class="ph-bold ph-square-half" style="font-size: 13px;"></i>
          <span>25% фон</span>
        </button>
        <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'solid' ? 'active' : ''}" data-fill="solid">
          <i class="ph-bold ph-square" style="font-size: 13px; opacity: 0.9;"></i>
          <span>Сплошная</span>
        </button>
      </div>
    `;
    fillSec.querySelectorAll('.boo-shapes-fill-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        setShapeFill(btn.dataset.fill);
      });
    });
    shapesMenu.appendChild(fillSec);

    // 3. Stroke Width Section
    const strokeWidthSec = document.createElement('div');
    strokeWidthSec.className = 'boo-shapes-menu-section';
    strokeWidthSec.innerHTML = `
      <div class="boo-shapes-menu-label">
        <span>Толщина контура</span>
        <span class="boo-brush-size-val" id="boo-shape-size-text">${penSize}px</span>
      </div>
      <div class="boo-brush-size-presets">
        <button type="button" class="boo-brush-size-btn ${penSize === 1 ? 'active' : ''}" data-size="1">1px</button>
        <button type="button" class="boo-brush-size-btn ${penSize === 2 ? 'active' : ''}" data-size="2">2px</button>
        <button type="button" class="boo-brush-size-btn ${penSize === 4 ? 'active' : ''}" data-size="4">4px</button>
        <button type="button" class="boo-brush-size-btn ${penSize === 8 ? 'active' : ''}" data-size="8">8px</button>
      </div>
    `;
    strokeWidthSec.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenSize(Number(btn.dataset.size));
        const txt = document.getElementById('boo-shape-size-text');
        if (txt) txt.textContent = `${penSize}px`;
      });
    });
    shapesMenu.appendChild(strokeWidthSec);

    // 4. Shape Categories
    const categories = [
      {
        title: 'Основные 2D',
        shapes: [
          { id: 'rectangle', icon: 'ph-rectangle', title: 'Прямоугольник (R)' },
          { id: 'square', icon: 'ph-square', title: 'Квадрат (строгий 1:1)' },
          { id: 'rounded-rect', icon: 'ph-square', title: 'Скруглённый прямоугольник' },
          { id: 'circle', icon: 'ph-circle', title: 'Круг (строгий 1:1)' },
          { id: 'ellipse', icon: 'ph-circle', title: 'Эллипс (O)' },
          { id: 'semicircle', icon: 'ph-circle-half', title: 'Полукруг' },
        ]
      },
      {
        title: 'Геометрия и многоугольники',
        shapes: [
          { id: 'triangle', icon: 'ph-triangle', title: 'Треугольник' },
          { id: 'right-triangle', icon: 'ph-polygon', title: 'Прямоугольный треугольник' },
          { id: 'equilateral-triangle', icon: 'ph-triangle', title: 'Равносторонний треугольник' },
          { id: 'rhombus', icon: 'ph-diamond', title: 'Ромб' },
          { id: 'parallelogram', icon: 'ph-parallelogram', title: 'Параллелограмм' },
          { id: 'trapezoid', icon: 'ph-trapezoid', title: 'Трапеция' },
          { id: 'polygon', icon: 'ph-hexagon', title: 'Правильный 6-угольник' },
          { id: 'star', icon: 'ph-star', title: '5-конечная звезда' },
        ]
      },
      {
        title: 'Специальные и аннотации',
        shapes: [
          { id: 'callout', icon: 'ph-chat-circle-dots', title: 'Выноска с текстом' },
          { id: 'brackets', icon: 'ph-brackets-curly', title: 'Фигурные скобки' },
        ]
      },
      {
        title: '3D Фигуры',
        shapes: [
          { id: 'cube', icon: 'ph-cube', title: '3D Куб' },
          { id: 'cylinder', icon: 'ph-cylinder', title: '3D Цилиндр' },
          { id: 'cone', icon: 'ph-funnel', title: '3D Конус' },
          { id: 'pyramid', icon: 'ph-triangle', title: '3D Пирамида' },
        ]
      },
      {
        title: 'Линии и связи',
        shapes: [
          { id: 'line', icon: 'ph-line-segment', title: 'Прямая линия (L)' },
          { id: 'arrow', icon: 'ph-arrow-up-right', title: 'Стрелка' },
          { id: 'double-arrow', icon: 'ph-arrows-horizontal', title: 'Двусторонняя стрелка' },
          { id: 'curved-arrow', icon: 'ph-arrow-bend-right-up', title: 'Изогнутая стрелка' },
        ]
      },
      {
        title: 'Блок-схемы',
        shapes: [
          { id: 'process', icon: 'ph-square', title: 'Процесс (прямоугольник)' },
          { id: 'decision', icon: 'ph-diamond', title: 'Условие (ромб)' },
          { id: 'io', icon: 'ph-parallelogram', title: 'Ввод / Вывод' },
          { id: 'terminal', icon: 'ph-pill', title: 'Начало / Конец' },
        ]
      }
    ];

    categories.forEach((cat) => {
      const catHead = document.createElement('div');
      catHead.className = 'boo-shapes-menu-label';
      catHead.style.marginTop = '4px';
      catHead.textContent = cat.title;
      shapesMenu.appendChild(catHead);

      const grid = document.createElement('div');
      grid.className = 'boo-shapes-grid';

      cat.shapes.forEach((s) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'tb-shape-opt' + (currentShape === s.id ? ' active' : '');
        btn.dataset.shape = s.id;
        btn.title = s.title;
        btn.setAttribute('aria-label', s.title);
        btn.innerHTML = `<i class="ph-bold ${s.icon}"></i>`;
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          currentShape = s.id;
          const isConn = ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(s.id);
          if (getLiveSelectedStrokes().length > 0) {
            commitSelectedMutation((currentSelection) => {
              currentSelection.forEach((stroke) => {
                stroke.type = isConn ? 'connector' : 'shape';
                stroke.shape = s.id;
                stroke.fill = shapeFill;
                stroke.fillColor = penColor;
              });
              return currentSelection;
            });
          } else {
            setTool('shape');
          }
          toggleShapesMenu(false);
          updateShapeIcon();
        });
        grid.appendChild(btn);
      });
      shapesMenu.appendChild(grid);
    });

    document.body.appendChild(shapesMenu);
  }

  // --- Extended Brush Flyout Menu ---

  function createBrushMenu() {
    brushMenu = document.createElement('div');
    brushMenu.className = 'boo-canvas-brush-menu';
    brushMenu.style.display = 'none';

    // 1. Color Palette Section
    const colorSec = document.createElement('div');
    colorSec.className = 'boo-brush-menu-section';
    colorSec.innerHTML = `
      <div class="boo-brush-menu-label">
        <span>Цвет линии</span>
      </div>
    `;
    const colorGrid = document.createElement('div');
    colorGrid.className = 'boo-brush-color-grid';
    COLOR_PRESETS.forEach((c) => {
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'boo-brush-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
      sw.dataset.color = c;
      sw.style.backgroundColor = c;
      sw.title = c;
      sw.setAttribute('aria-label', `Выбрать цвет ${c}`);
      sw.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenColor(c);
      });
      colorGrid.appendChild(sw);
    });
    const customLabel = document.createElement('label');
    customLabel.className = 'boo-brush-custom-color';
    customLabel.title = 'Свой цвет';
    customLabel.innerHTML = `
      <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
      <input type="color" class="boo-brush-native-color" value="${penColor}">
    `;
    const nativeColorInput = customLabel.querySelector('input');
    nativeColorInput.addEventListener('input', (e) => {
      setPenColor(e.target.value);
    });
    colorGrid.appendChild(customLabel);
    colorSec.appendChild(colorGrid);
    brushMenu.appendChild(colorSec);

    // 2. Thickness / Size Section
    const sizeSec = document.createElement('div');
    sizeSec.className = 'boo-brush-menu-section';
    sizeSec.innerHTML = `
      <div class="boo-brush-menu-label">
        <span>Толщина</span>
        <span class="boo-brush-size-val" id="boo-brush-size-text">${penSize}px</span>
      </div>
    `;
    const sizePresets = document.createElement('div');
    sizePresets.className = 'boo-brush-size-presets';
    SIZE_PRESETS.forEach((p) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'boo-brush-size-btn' + (penSize === p.size ? ' active' : '');
      b.dataset.size = p.size;
      b.title = `${p.name} (${p.label})`;
      b.setAttribute('aria-label', `${p.name} (${p.label})`);
      b.innerHTML = `<span class="size-dot" style="width: ${p.dot}px; height: ${p.dot}px;"></span><span>${p.label}</span>`;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenSize(p.size);
      });
      sizePresets.appendChild(b);
    });
    sizeSec.appendChild(sizePresets);

    const slider = document.createElement('input');
    slider.type = 'range';
    slider.className = 'boo-brush-slider';
    slider.id = 'boo-brush-slider';
    slider.min = '1';
    slider.max = '28';
    slider.value = String(penSize);
    slider.addEventListener('input', (e) => {
      setPenSize(Number(e.target.value));
    });
    sizeSec.appendChild(slider);
    brushMenu.appendChild(sizeSec);

    // 3. Airbrush Density Section
    const airbrushDensitySec = document.createElement('div');
    airbrushDensitySec.className = 'boo-brush-menu-section';
    airbrushDensitySec.id = 'boo-airbrush-density-section';
    airbrushDensitySec.style.display = (currentBrush === 'airbrush' || tool === 'airbrush') ? 'flex' : 'none';
    airbrushDensitySec.innerHTML = `
      <div class="boo-brush-menu-label">
        <span>Плотность распыления</span>
        <span class="boo-brush-size-val" id="boo-airbrush-density-text">${Math.round(airbrushDensity * 100)}%</span>
      </div>
      <div class="boo-brush-size-presets">
        <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.25 ? 'active' : ''}" data-density="0.25">25%</button>
        <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.5 ? 'active' : ''}" data-density="0.5">50%</button>
        <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.75 ? 'active' : ''}" data-density="0.75">75%</button>
        <button type="button" class="boo-brush-density-btn ${airbrushDensity === 1 ? 'active' : ''}" data-density="1">100%</button>
      </div>
      <input type="range" class="boo-brush-slider" id="boo-airbrush-density-slider" min="15" max="100" value="${Math.round(airbrushDensity * 100)}">
    `;
    airbrushDensitySec.querySelectorAll('.boo-brush-density-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        setAirbrushDensity(Number(btn.dataset.density));
      });
    });
    const densitySlider = airbrushDensitySec.querySelector('#boo-airbrush-density-slider');
    densitySlider.addEventListener('input', (e) => {
      setAirbrushDensity(Number(e.target.value) / 100);
    });
    brushMenu.appendChild(airbrushDensitySec);

    // 4. Brush Engine Selection
    const brushesLabel = document.createElement('div');
    brushesLabel.className = 'boo-brush-menu-label';
    brushesLabel.style.padding = '4px 2px 0 2px';
    brushesLabel.innerHTML = `<span>Тип кисти / пера</span>`;
    brushMenu.appendChild(brushesLabel);

    const brushes = [
      { id: 'fountain_pen', icon: 'ph-pen-nib', title: 'Каллиграфическое перо', desc: 'Скошенное перо, динамическая толщина' },
      { id: 'ballpoint', icon: 'ph-pencil-simple-line', title: 'Шариковая ручка', desc: 'Чёткая гладкая линия для записей' },
      { id: 'pencil', icon: 'ph-pencil', title: 'Графитный карандаш', desc: 'Текстура графита и бумажного зерна' },
      { id: 'brush', icon: 'ph-paint-brush', title: 'Художественная кисть', desc: 'Мягкий акварельный мазок щетиной' },
      { id: 'felt_tip', icon: 'ph-pen', title: 'Фломастер (скетч)', desc: 'Сочный цвет для скетчноутинга' },
      { id: 'highlighter', icon: 'ph-highlighter', title: 'Текстовыделитель', desc: 'Полупрозрачный маркер multiply' },
      { id: 'neon', icon: 'ph-sparkle', title: 'Неоновое перо (Glow)', desc: 'Светящийся люминесцентный ореол' },
      { id: 'airbrush', icon: 'ph-spray-bottle', title: 'Аэрограф (спрей)', desc: 'Мягкое распыление микро-точек' },
      { id: 'dashed_pen', icon: 'ph-line-dashed', title: 'Технический пунктир', desc: 'Прерывистая чертёжная линия' },
    ];

    brushes.forEach((b) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'tb-brush-opt' + ((tool === b.id || currentBrush === b.id) ? ' active' : '');
      btn.dataset.brush = b.id;
      btn.innerHTML = `
        <i class="ph-bold ${b.icon}"></i>
        <div class="tb-brush-text">
          <span class="tb-brush-title">${b.title}</span>
          <span class="tb-brush-desc">${b.desc}</span>
        </div>
      `;
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        currentBrush = b.id;
        brushMenu.querySelectorAll('.tb-brush-opt').forEach((opt) => opt.classList.remove('active'));
        btn.classList.add('active');
        if (airbrushDensitySec) {
          airbrushDensitySec.style.display = b.id === 'airbrush' ? 'flex' : 'none';
        }
        const nextTool = b.id === 'highlighter' ? 'highlighter' : b.id;
        if (getLiveSelectedStrokes().length > 0) {
          commitSelectedMutation((currentSelection) => {
            currentSelection.forEach((stroke) => {
              if (b.id === 'highlighter') {
                stroke.type = 'highlighter';
                stroke.brush = 'highlighter';
                stroke.opacity = 0.38;
                stroke.color = stroke.color || highlighterColor;
                stroke.width = Math.max(16, penSize * 3.5);
              } else {
                stroke.type = 'stroke';
                stroke.brush = b.id;
                stroke.width = getBrushDefaultWidth(b.id, nextTool);
                stroke.opacity = getBrushDefaultOpacity(b.id, nextTool);
                if (b.id === 'dashed_pen') stroke.style = 'dashed';
                else if (stroke.style === 'dashed') stroke.style = 'solid';
              }
            });
            return currentSelection;
          });
        }
        setTool(nextTool);
        toggleBrushMenu(false);
        updateBrushIcon();
      });
      brushMenu.appendChild(btn);
    });

    document.body.appendChild(brushMenu);
  }

  // --- Extended Laser Pointer Flyout Menu ---

  function createLaserMenu() {
    laserMenu = document.createElement('div');
    laserMenu.className = 'boo-canvas-laser-menu';
    laserMenu.style.display = 'none';

    // 1. Color Palette Section
    const colorSec = document.createElement('div');
    colorSec.className = 'boo-laser-menu-section';
    colorSec.innerHTML = `
      <div class="boo-laser-menu-label">
        <span>Цвет лазера</span>
      </div>
    `;
    const colorGrid = document.createElement('div');
    colorGrid.className = 'boo-laser-color-grid';
    LASER_COLOR_PRESETS.forEach((preset) => {
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'boo-laser-color-swatch' + (laserColor.toLowerCase() === preset.color.toLowerCase() ? ' active' : '');
      sw.dataset.color = preset.color;
      sw.style.backgroundColor = preset.color;
      sw.title = preset.name;
      sw.setAttribute('aria-label', preset.name);
      sw.addEventListener('click', (e) => {
        e.stopPropagation();
        setLaserColor(preset.color);
      });
      colorGrid.appendChild(sw);
    });

    // Native Color Picker
    const customLabel = document.createElement('label');
    customLabel.className = 'boo-laser-custom-color';
    customLabel.title = 'Свой цвет лазера';
    customLabel.innerHTML = `
      <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
      <input type="color" class="boo-laser-native-color" value="${laserColor}">
    `;
    const nativeColorInput = customLabel.querySelector('input');
    nativeColorInput.addEventListener('input', (e) => {
      setLaserColor(e.target.value);
    });
    colorGrid.appendChild(customLabel);
    colorSec.appendChild(colorGrid);
    laserMenu.appendChild(colorSec);

    // 2. Thickness / Size Section
    const sizeSec = document.createElement('div');
    sizeSec.className = 'boo-laser-menu-section';
    sizeSec.innerHTML = `
      <div class="boo-laser-menu-label">
        <span>Толщина луча</span>
        <span class="boo-laser-size-val" id="boo-laser-size-text">${laserWidth}px</span>
      </div>
    `;
    const sizePresets = document.createElement('div');
    sizePresets.className = 'boo-laser-size-presets';
    LASER_SIZE_PRESETS.forEach((p) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'boo-laser-size-btn' + (laserWidth === p.width ? ' active' : '');
      b.dataset.width = p.width;
      b.title = `${p.label} (${p.name})`;
      b.textContent = p.label;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        setLaserWidth(p.width);
      });
      sizePresets.appendChild(b);
    });
    sizeSec.appendChild(sizePresets);

    const slider = document.createElement('input');
    slider.type = 'range';
    slider.className = 'boo-brush-slider';
    slider.id = 'boo-laser-slider';
    slider.min = '3';
    slider.max = '20';
    slider.value = String(laserWidth);
    slider.addEventListener('input', (e) => {
      setLaserWidth(Number(e.target.value));
    });
    sizeSec.appendChild(slider);
    laserMenu.appendChild(sizeSec);

    document.body.appendChild(laserMenu);
  }

  function setLaserColor(c) {
    if (!c) return;
    laserColor = c;
    try {
      localStorage.setItem('boo_whiteboard_laser_color', c);
    } catch (_) {}
    updateLaserUi();
  }

  function setLaserWidth(w) {
    if (!w || isNaN(w)) return;
    laserWidth = Math.max(2, Math.min(30, Number(w)));
    try {
      localStorage.setItem('boo_whiteboard_laser_width', String(laserWidth));
    } catch (_) {}
    updateLaserUi();
  }

  function updateLaserUi() {
    const ind = toolbar?.querySelector('.tb-laser-indicator');
    if (ind) {
      ind.style.backgroundColor = laserColor;
      ind.style.boxShadow = `0 0 6px ${laserColor}`;
    }
    if (!laserMenu) return;
    laserMenu.querySelectorAll('.boo-laser-color-swatch').forEach((sw) => {
      sw.classList.toggle('active', sw.dataset.color?.toLowerCase() === laserColor.toLowerCase());
    });
    const nativeInp = laserMenu.querySelector('.boo-laser-native-color');
    if (nativeInp) nativeInp.value = laserColor;
    laserMenu.querySelectorAll('.boo-laser-size-btn').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.width) === laserWidth);
    });
    const sizeText = document.getElementById('boo-laser-size-text');
    if (sizeText) sizeText.textContent = `${laserWidth}px`;
    const slider = document.getElementById('boo-laser-slider');
    if (slider) slider.value = String(laserWidth);
  }

  // --- Contextual Floating Action Bar ---

  function createContextBar() {
    contextBar = document.createElement('div');
    contextBar.className = 'boo-canvas-context-bar';
    contextBar.style.display = 'none';
    overlay.appendChild(contextBar);
  }

  const BOARD_HISTORY_MAX_ACTIONS = 50;
  const BOARD_HISTORY_MAX_BYTES = 16 * 1024 * 1024;
  let boardHistorySnapshotBytes = 0;

  function cloneBoardHistoryStroke(stroke) {
    const snapshot = JSON.parse(JSON.stringify(stroke));
    delete snapshot._bounds;
    delete snapshot._cacheCanvas;
    delete snapshot._cacheOrigin;
    delete snapshot._airbrushCacheState;
    return snapshot;
  }

  function currentHistoryActorId() {
    return String(getCurrentUserId() || 'local');
  }

  function historyStrokeMatches(current, expected) {
    if (!expected) return !current;
    if (!current) return false;
    return JSON.stringify(cloneBoardHistoryStroke(current)) === JSON.stringify(cloneBoardHistoryStroke(expected));
  }

  function carryAirbrushPreviewCache(previousStroke, nextStroke) {
    const state = previousStroke?._airbrushCacheState;
    if (!state || !(previousStroke._cacheCanvas instanceof HTMLCanvasElement)
      || previousStroke.brush !== 'airbrush' || nextStroke?.brush !== 'airbrush'
      || !Array.isArray(nextStroke.points) || nextStroke.points.length < state.pointCount
      || nextStroke.points[0]?.x !== state.firstPoint.x
      || nextStroke.points[0]?.y !== state.firstPoint.y
      || nextStroke.points[state.pointCount - 1]?.x !== state.lastPoint.x
      || nextStroke.points[state.pointCount - 1]?.y !== state.lastPoint.y) {
      return;
    }

    nextStroke._cacheCanvas = previousStroke._cacheCanvas;
    nextStroke._cacheOrigin = previousStroke._cacheOrigin;
    nextStroke._airbrushCacheState = state;
  }

  function clearBoardRedoHistory() {
    const actorId = currentHistoryActorId();
    boardRedoHistory = boardRedoHistory.filter((action) => {
      if (String(action?.actorId || actorId) !== actorId) return true;
      boardHistorySnapshotBytes -= action.bytes || 0;
      return false;
    });
    redoStack = [];
  }

  function pushBoardUndoHistoryAction(action) {
    if (!action || (action.bytes || 0) > BOARD_HISTORY_MAX_BYTES) return false;
    clearBoardRedoHistory();
    while (boardUndoHistory.length && (boardUndoHistory.length >= BOARD_HISTORY_MAX_ACTIONS
      || boardHistorySnapshotBytes + action.bytes > BOARD_HISTORY_MAX_BYTES)) {
      const discarded = boardUndoHistory.shift();
      boardHistorySnapshotBytes -= discarded.bytes || 0;
    }
    boardUndoHistory.push(action);
    boardHistorySnapshotBytes += action.bytes || 0;
    return true;
  }

  function recordBoardHistoryMutation(beforeStrokes, afterStrokes) {
    const beforeById = new Map((beforeStrokes || []).filter(Boolean).map((stroke) => [String(stroke.id), stroke]));
    const afterById = new Map((afterStrokes || []).filter(Boolean).map((stroke) => [String(stroke.id), stroke]));
    const ids = new Set([...beforeById.keys(), ...afterById.keys()]);
    const changes = [];
    ids.forEach((id) => {
      const before = beforeById.get(id) || null;
      const after = afterById.get(id) || null;
      if (before && after && JSON.stringify(before) === JSON.stringify(after)) return;
      const beforeSnapshot = before ? cloneBoardHistoryStroke(before) : null;
      const afterSnapshot = after ? cloneBoardHistoryStroke(after) : null;
      if (beforeSnapshot?.type === 'image' && afterSnapshot?.type === 'image'
        && beforeSnapshot.src && beforeSnapshot.src === afterSnapshot.src) {
        delete afterSnapshot.src;
      }
      changes.push({ originalId: id, currentId: id, before: beforeSnapshot, after: afterSnapshot });
    });
    if (!changes.length) return false;

    const bytes = JSON.stringify(changes).length * 2;
    return pushBoardUndoHistoryAction({ actorId: currentHistoryActorId(), changes, bytes });
  }

  function discardRejectedStrokeHistoryChange(strokeId, mutation) {
    const targetId = String(strokeId || '');
    if (!targetId) return;
    [boardUndoHistory, boardRedoHistory].forEach((history) => {
      for (let index = history.length - 1; index >= 0; index -= 1) {
        const action = history[index];
        if (!Array.isArray(action?.changes)) continue;
        const previousBytes = Number(action.bytes || 0);
        const nextChanges = action.changes.filter((change) => (
          String(change.currentId || change.originalId || '') !== targetId
          || (mutation === 'create' ? (change.before !== null || change.after === null)
            : (change.before === null || change.after !== null))
        ));
        if (nextChanges.length === action.changes.length) continue;
        if (!nextChanges.length) {
          history.splice(index, 1);
          boardHistorySnapshotBytes -= previousBytes;
          continue;
        }
        action.changes = nextChanges;
        action.bytes = JSON.stringify(nextChanges).length * 2;
        boardHistorySnapshotBytes += action.bytes - previousBytes;
      }
    });
    boardHistorySnapshotBytes = Math.max(0, boardHistorySnapshotBytes);
  }

  function transformGeometryKey(stroke) {
    return JSON.stringify({
      points: stroke?.points || [],
      rotation: stroke?.rotation || 0,
      fontSize: stroke?.fontSize || 20,
      width: stroke?.width || 190,
      height: stroke?.height || 130,
      stampScale: stroke?.stampScale || 1,
    });
  }

  function reconcileRejectedInteractionHistory(interaction) {
    const originals = new Map((interaction?.before || []).map((stroke) => [String(stroke.id), stroke]));
    const confirmed = interaction?.confirmed instanceof Map ? interaction.confirmed : new Map();
    const ids = new Set((interaction?.finalUpdated || []).map((stroke) => String(stroke.id)));
    if (!ids.size) return;
    [boardUndoHistory, boardRedoHistory].forEach((history) => {
      for (let index = history.length - 1; index >= 0; index -= 1) {
        const action = history[index];
        if (!Array.isArray(action?.changes)) continue;
        const hasInteractionChange = action.changes.some((change) => ids.has(String(change.currentId || change.originalId || '')));
        if (!hasInteractionChange) continue;
        const previousBytes = Number(action.bytes || 0);
        const nextChanges = action.changes.flatMap((change) => {
          const id = String(change.currentId || change.originalId || '');
          if (!ids.has(id)) return [change];
          const before = originals.get(id) || change.before;
          const settled = confirmed.get(id) || before;
          if (!before || !settled || transformGeometryKey(before) === transformGeometryKey(settled)) return [];
          return [{ ...change, before: cloneBoardHistoryStroke(before), after: cloneBoardHistoryStroke(settled) }];
        });
        if (!nextChanges.length) {
          history.splice(index, 1);
          boardHistorySnapshotBytes -= previousBytes;
        } else {
          action.changes = nextChanges;
          action.bytes = JSON.stringify(nextChanges).length * 2;
          boardHistorySnapshotBytes += action.bytes - previousBytes;
        }
        break;
      }
    });
    boardHistorySnapshotBytes = Math.max(0, boardHistorySnapshotBytes);
  }

  function recordBoardOrderMutation(pageId, beforeOrder, afterOrder, selectedStrokeIds) {
    const previousOrder = (beforeOrder || []).map((id) => String(id || '')).filter(Boolean);
    const nextOrder = (afterOrder || []).map((id) => String(id || '')).filter(Boolean);
    if (!pageId || JSON.stringify(previousOrder) === JSON.stringify(nextOrder)) return false;
    const action = {
      kind: 'order',
      actorId: currentHistoryActorId(),
      pageId: String(pageId),
      beforeOrder: previousOrder,
      afterOrder: nextOrder,
      selectedIds: (selectedStrokeIds || []).map((id) => String(id || '')).filter(Boolean),
    };
    action.bytes = JSON.stringify(action).length * 2;
    return pushBoardUndoHistoryAction(action);
  }

  function findBoardHistoryStroke(id) {
    for (const page of pages) {
      const pageStrokes = Array.isArray(page.strokes) ? page.strokes : [];
      const index = pageStrokes.findIndex((stroke) => String(stroke.id || '') === String(id));
      if (index >= 0) return { page, pageStrokes, index, stroke: pageStrokes[index] };
    }
    return null;
  }

  function remapBoardHistoryStrokeId(previousId, nextId, currentAction = null) {
    const previousKey = String(previousId || '');
    const nextKey = String(nextId || '');
    if (!previousKey || !nextKey || previousKey === nextKey) return;
    const remapConnectorReference = (stroke) => {
      if (String(stroke?.id || '') === previousKey) stroke.id = nextKey;
      if (stroke?.type === 'connector' && stroke.connectorAnchors) {
        ['start', 'end'].forEach((end) => {
          const attachment = stroke.connectorAnchors[end];
          if (String(attachment?.objectId || '') === previousKey) attachment.objectId = nextKey;
        });
      }
      if (String(stroke?.frameId || '') === previousKey) stroke.frameId = nextKey;
      if (String(stroke?.imageAttachment?.imageId || '') === previousKey) {
        stroke.imageAttachment.imageId = nextKey;
      }
    };
    pages.forEach((page) => (page.strokes || []).forEach(remapConnectorReference));
    const remapAttachment = remapConnectorReference;
    [boardUndoHistory, boardRedoHistory].forEach((history) => {
      history.forEach((action) => {
        if (action.kind === 'order') {
          action.beforeOrder = action.beforeOrder.map((id) => id === previousKey ? nextKey : id);
          action.afterOrder = action.afterOrder.map((id) => id === previousKey ? nextKey : id);
          action.selectedIds = action.selectedIds.map((id) => id === previousKey ? nextKey : id);
          return;
        }
        action.changes.forEach((change) => {
          const currentId = String(change.currentId || change.originalId || '');
          if (currentId === previousKey) change.currentId = nextKey;
          remapConnectorReference(change.before);
          remapConnectorReference(change.after);
        });
      });
    });
    (currentAction?.changes || []).forEach((change) => {
      remapAttachment(change.before);
      remapAttachment(change.after);
    });
  }

  function applyBoardOrderHistoryMutation(action, direction) {
    const targetPage = pages.find((page) => String(page.id || '') === String(action.pageId || ''));
    if (!targetPage || !Array.isArray(targetPage.strokes)) return false;
    const expectedOrder = direction === 'undo' ? action.afterOrder : action.beforeOrder;
    const desiredOrder = direction === 'undo' ? action.beforeOrder : action.afterOrder;
    const strokesById = new Map(targetPage.strokes.map((stroke) => [String(stroke.id || ''), stroke]));
    const trackedIds = new Set([...(action.beforeOrder || []), ...(action.afterOrder || [])].map(String));
    const presentTrackedIds = new Set(Array.from(trackedIds).filter((id) => strokesById.has(id)));
    const currentTrackedOrder = targetPage.strokes.map((stroke) => String(stroke.id || '')).filter((id) => presentTrackedIds.has(id));
    const expectedTrackedOrder = (expectedOrder || []).map(String).filter((id) => presentTrackedIds.has(id));
    if (JSON.stringify(currentTrackedOrder) !== JSON.stringify(expectedTrackedOrder)) return false;
    const desiredTrackedOrder = (desiredOrder || []).map(String).filter((id) => presentTrackedIds.has(id));
    let orderIndex = 0;
    const nextStrokes = targetPage.strokes.map((stroke) => (
      presentTrackedIds.has(String(stroke.id || ''))
        ? strokesById.get(desiredTrackedOrder[orderIndex++])
        : stroke
    ));
    if (nextStrokes.every((stroke, index) => stroke === targetPage.strokes[index])) return false;

    targetPage.strokes = nextStrokes;
    setPageBoardOrderIndexes(targetPage);
    if (targetPage.id === currentPageId) strokes = targetPage.strokes;
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: 'order', objectIds: action.selectedIds || [], pageId: targetPage.id });
    realtimeSyncAdapter?.onStrokesOrderChange?.(
      targetPage.id,
      nextStrokes.map((stroke) => String(stroke.id || '')),
      action.selectedIds || [],
    );
    return true;
  }

  function applyBoardHistoryMutation(action, direction) {
    if (action?.kind === 'order') return applyBoardOrderHistoryMutation(action, direction);
    const expectedKey = direction === 'undo' ? 'after' : 'before';
    const targetKey = direction === 'undo' ? 'before' : 'after';
    const updates = [];
    const creates = [];
    const deletes = [];
    const restoredIdRemaps = [];
    let changed = false;

    action.changes.forEach((change) => {
      const currentId = String(change.currentId || change.originalId);
      const location = findBoardHistoryStroke(currentId);
      if (!historyStrokeMatches(location?.stroke || null, change[expectedKey])) return;
      const target = change[targetKey];
      if (!target) {
        if (!location) return;
        location.pageStrokes.splice(location.index, 1);
        if (location.page.id === currentPageId) strokes = location.pageStrokes;
        selectedIds.delete(currentId);
        deletes.push(location.stroke);
        changed = true;
        return;
      }

      const restored = cloneBoardHistoryStroke(target);
      const retainedImageSrc = location?.stroke?.src || change.before?.src || change.after?.src;
      if (restored.type === 'image' && !restored.src && retainedImageSrc) restored.src = retainedImageSrc;
      const targetPageId = String(restored.page_id || currentPageId);
      restored.page_id = targetPageId;
      if (location) {
        restored.id = currentId;
        if (location.page.id !== targetPageId) {
          location.pageStrokes.splice(location.index, 1);
          const targetPage = pages.find((page) => page.id === targetPageId);
          if (!targetPage) return;
          if (!Array.isArray(targetPage.strokes)) targetPage.strokes = [];
          targetPage.strokes.push(restored);
          if (location.page.id === currentPageId) strokes = location.pageStrokes;
          if (targetPage.id === currentPageId) strokes = targetPage.strokes;
          deletes.push(location.stroke);
          creates.push(restored);
        } else {
          location.pageStrokes.splice(location.index, 1, restored);
          if (location.page.id === currentPageId) strokes = location.pageStrokes;
          updates.push(restored);
        }
      } else {
        const targetPage = pages.find((page) => page.id === targetPageId);
        if (!targetPage) return;
        if (!Array.isArray(targetPage.strokes)) targetPage.strokes = [];
        restored.id = generateId(restored.type || 'obj');
        change.currentId = restored.id;
        restoredIdRemaps.push([currentId, restored.id]);
        targetPage.strokes.push(restored);
        if (targetPage.id === currentPageId) strokes = targetPage.strokes;
        creates.push(restored);
      }
      changed = true;
    });

    restoredIdRemaps.forEach(([previousId, nextId]) => remapBoardHistoryStrokeId(previousId, nextId, action));

    if (!changed) return false;
    dirty = true;
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    saveLocal();
    scheduleSave({ reason: `history-${direction}`, objectIds: action.changes.map((change) => change.currentId || change.originalId) });

    const canSync = (stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode;
    rememberDeletedStrokeIds(deletes.map((stroke) => stroke.id));
    const syncableDeletes = deletes.filter(canSync).map((stroke) => stroke.id);
    if (syncableDeletes.length) realtimeSyncAdapter?.onStrokesDelete?.(syncableDeletes);
    updates.filter(canSync).forEach((stroke) => {
      if (stroke.type === 'image' && stroke.src) {
        const { src, ...rest } = stroke;
        realtimeSyncAdapter?.onStrokesUpdate?.([rest]);
      } else {
        realtimeSyncAdapter?.onStrokesUpdate?.([stroke]);
      }
    });
    creates.filter(canSync).forEach((stroke) => realtimeSyncAdapter?.onStrokeCommit?.(stroke));
    return true;
  }

  function getLiveSelectedStrokes(includeLocked = false) {
    expandSelectedGroups();
    const selected = [];
    Array.from(selectedIds).forEach((id) => {
      const stroke = strokes.find((item) => item.id === id);
      if (stroke && stroke.locked && canUnlockStroke(stroke)) {
        if (includeLocked) selected.push(stroke);
      } else if (stroke && canSelectStroke(stroke)) selected.push(stroke);
      else selectedIds.delete(id);
    });
    return selected;
  }

  function groupMemberIds(stroke) {
    if (!stroke?.groupId) return [String(stroke?.id || '')].filter(Boolean);
    return strokes.filter((candidate) => (
      String(candidate.groupId || '') === String(stroke.groupId)
      && String(candidate.page_id || currentPageId) === String(stroke.page_id || currentPageId)
      && canSelectStroke(candidate)
    )).map((candidate) => String(candidate.id));
  }

  function expandSelectedGroups() {
    if (!selectedIds.size) return;
    const selectedGroupIds = new Set();
    selectedIds.forEach((id) => {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      if (stroke?.groupId) selectedGroupIds.add(String(stroke.groupId));
    });
    if (!selectedGroupIds.size) return;
    strokes.forEach((stroke) => {
      if (selectedGroupIds.has(String(stroke.groupId || ''))
        && String(stroke.page_id || currentPageId) === String(currentPageId)
        && canSelectStroke(stroke)) selectedIds.add(String(stroke.id));
    });
  }

  function dispatchCanvasEvent(name, detail) {
    window.dispatchEvent(new CustomEvent(`boo-canvas:${name}`, { detail }));
  }

  function notifyDocumentChange(reason, objectIds = [], pageId = currentPageId) {
    dispatchCanvasEvent('document-change', {
      pageId: String(pageId || currentPageId || ''),
      objectIds: Array.from(new Set((objectIds || []).map((id) => String(id || '')).filter(Boolean))),
      reason: String(reason || 'mutation'),
    });
  }

  function notifySelectionChange() {
    const selectedIdsList = Array.from(selectedIds).map((id) => String(id || '')).filter(Boolean);
    const signature = JSON.stringify([currentPageId, selectedIdsList]);
    if (signature === lastSelectionEventKey) return;
    lastSelectionEventKey = signature;
    dispatchCanvasEvent('selection-change', {
      pageId: String(currentPageId || ''),
      selectedIds: selectedIdsList,
    });
  }

  function notifyCameraChange(source = 'interaction') {
    dispatchCanvasEvent('camera-change', {
      pageId: String(currentPageId || ''),
      offsetX: viewOffsetX,
      offsetY: viewOffsetY,
      scale: viewScale,
      source,
    });
  }

  function commitSelectedMutation(mutate, includeAssociatedEraserMasks = false, changeReason = 'selection-mutation') {
    const selectedObjects = getLiveSelectedStrokes();
    if (!selectedObjects.length) {
      updateSelectionBox();
      return [];
    }
    const blockedMessage = getObjectInteractionBlockMessage(selectedObjects.map((stroke) => stroke.id));
    if (blockedMessage) {
      showObjectInteractionMessage(blockedMessage);
      return [];
    }

    const selectedObjectIds = new Set(selectedObjects.map((stroke) => String(stroke.id)));
    const associatedMasks = includeAssociatedEraserMasks
      ? strokes.filter((stroke) => isEraserMask(stroke) && selectedObjectIds.has(String(stroke.target_id || '')))
      : [];
    const currentSelection = [...selectedObjects, ...associatedMasks];

    const beforeSnapshots = currentSelection.map(cloneBoardHistoryStroke);
    const updated = mutate(currentSelection) || currentSelection;
    updated.forEach(updateImageAttachmentFromPoints);
    const currentStrokes = new Set(strokes);
    const committed = updated.filter((stroke) => currentStrokes.has(stroke));
    if (!committed.length) {
      updateSelectionBox();
      return [];
    }
    committed.forEach(invalidateStrokeBounds);
    const committedIds = new Set(committed.map((stroke) => String(stroke.id)));
    recordBoardHistoryMutation(beforeSnapshots.filter((stroke) => committedIds.has(String(stroke.id))), committed);

    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: changeReason, objectIds: committed.map((stroke) => stroke.id) });

    const syncable = committed.filter((stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
    const syncStrokes = syncable.map((stroke) => {
      if (stroke.type === 'image' && stroke.src) {
        const { src, ...rest } = stroke;
        return rest;
      }
      return stroke;
    });
    if (syncStrokes.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncStrokes);
    return committed;
  }

  function updateContextBar() {
    if (!contextBar) return;
    if (selectedIds.size === 0) {
      contextBar.style.display = 'none';
      return;
    }

    const box = getSelectionScreenBox();
    if (!box) {
      contextBar.style.display = 'none';
      return;
    }

    const selectedStrokes = getLiveSelectedStrokes(true);
    if (!selectedStrokes.length) {
      contextBar.style.display = 'none';
      return;
    }
    const hasNote = selectedStrokes.some((s) => s.type === 'note');
    const firstStroke = selectedStrokes[0];

    contextBar.innerHTML = '';

    if (selectedStrokes.every((stroke) => stroke.locked)) {
      contextBar.appendChild(mkCtxBtn('ph-lock-simple-open', 'Разблокировать', () => setSelectedLocked(false)));
      contextBar.style.display = 'flex';
      const barW = contextBar.offsetWidth || 120;
      const barLeft = Math.max(10, Math.min(window.innerWidth - barW - 10, box.x + box.width / 2 - barW / 2));
      let barTop = box.y - 72;
      if (barTop < 10) barTop = box.y + box.height + 12;
      contextBar.style.left = `${barLeft}px`;
      contextBar.style.top = `${barTop}px`;
      return;
    }

    if (hasNote) {
      // Color themes for Sticky Notes
      NOTE_THEMES.forEach((theme) => {
        const sw = document.createElement('button');
        sw.type = 'button';
        sw.className = 'ctx-swatch' + (firstStroke?.colorTheme === theme.id ? ' active' : '');
        sw.style.backgroundColor = theme.color;
        sw.title = theme.name;
        sw.addEventListener('click', (e) => {
          e.stopPropagation();
          commitSelectedMutation((currentSelection) => {
            const notes = currentSelection.filter((stroke) => stroke.type === 'note');
            notes.forEach((stroke) => { stroke.colorTheme = theme.id; });
            return notes;
          });
        });
        contextBar.appendChild(sw);
      });
    } else {
      // Color swatches for strokes / shapes / text
      const colors = ['#0f172a', '#6366f1', '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#ffffff'];
      colors.forEach((c) => {
        const sw = document.createElement('button');
        sw.type = 'button';
        sw.className = 'ctx-swatch' + (firstStroke?.color === c ? ' active' : '');
        sw.style.backgroundColor = c;
        sw.title = c;
        sw.addEventListener('click', (e) => {
          e.stopPropagation();
          commitSelectedMutation((currentSelection) => {
            currentSelection.forEach((stroke) => { stroke.color = c; });
            return currentSelection;
          });
        });
        contextBar.appendChild(sw);
      });

      contextBar.appendChild(mkCtxSep());

      // Line style: Solid / Dashed / Dotted
      if (firstStroke?.type !== 'stamp') {
        const dashBtn = mkCtxBtn('ph-line-dashed', 'Стиль линии: сплошная / пунктир', () => {
          commitSelectedMutation((currentSelection) => {
            const currentStyle = currentSelection[0]?.style;
            const nextStyle = currentStyle === 'dashed' ? 'dotted' : (currentStyle === 'dotted' ? 'solid' : 'dashed');
            currentSelection.forEach((stroke) => { stroke.style = nextStyle; });
            return currentSelection;
          });
        });
        contextBar.appendChild(dashBtn);
      }

      // Thickness / Scale adjustments
      const minusBtn = mkCtxBtn('ph-minus', 'Уменьшить размер', () => {
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((s) => {
          if (s.type === 'stamp') {
            s.stampScale = Math.max(0.4, Number((((s.stampScale || 1.0) * 0.85)).toFixed(2)));
            if (s.points && s.points.length >= 2) {
              const cx = (s.points[0].x + s.points[1].x) / 2;
              const cy = (s.points[0].y + s.points[1].y) / 2;
              const f = 0.85;
              s.points = s.points.map(p => ({
                x: cx + (p.x - cx) * f,
                y: cy + (p.y - cy) * f,
                rx: p.rx,
                ry: p.ry
              }));
            }
          } else if (s.type === 'note') {
            s.width = Math.max(120, (s.width || 190) - 20);
            s.height = Math.max(80, (s.height || 130) - 14);
          } else if (s.type === 'text') s.fontSize = Math.max(10, (s.fontSize || 18) - 2);
          else s.width = Math.max(1, (s.width || 3) - 1);
          });
          return currentSelection;
        });
      });
      contextBar.appendChild(minusBtn);

      const sizeBadge = document.createElement('span');
      sizeBadge.className = 'ctx-size-badge';
      let curSize = penSize;
      if (firstStroke?.type === 'text') {
        curSize = firstStroke.fontSize || 18;
      } else if (firstStroke?.type === 'stamp') {
        curSize = `${Math.round((firstStroke.stampScale || 1.0) * 100)}%`;
      } else if (firstStroke?.type === 'note') {
        curSize = `${firstStroke.width || 190}×${firstStroke.height || 130}`;
      } else {
        curSize = firstStroke?.width || penSize;
      }
      sizeBadge.textContent = `${curSize}`;
      contextBar.appendChild(sizeBadge);

      const plusBtn = mkCtxBtn('ph-plus', 'Увеличить размер', () => {
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((s) => {
          if (s.type === 'stamp') {
            s.stampScale = Math.min(3.0, Number((((s.stampScale || 1.0) * 1.18)).toFixed(2)));
            if (s.points && s.points.length >= 2) {
              const cx = (s.points[0].x + s.points[1].x) / 2;
              const cy = (s.points[0].y + s.points[1].y) / 2;
              const f = 1.18;
              s.points = s.points.map(p => ({
                x: cx + (p.x - cx) * f,
                y: cy + (p.y - cy) * f,
                rx: p.rx,
                ry: p.ry
              }));
            }
          } else if (s.type === 'note') {
            s.width = Math.min(600, (s.width || 190) + 20);
            s.height = Math.min(450, (s.height || 130) + 14);
          } else if (s.type === 'text') s.fontSize = Math.min(64, (s.fontSize || 18) + 2);
          else s.width = Math.min(32, (s.width || 3) + 1);
          });
          return currentSelection;
        });
      });
      contextBar.appendChild(plusBtn);

      contextBar.appendChild(mkCtxSep());

      if (firstStroke?.type !== 'stamp') {
        // Flip Horizontal & Vertical
        const flipHBtn = mkCtxBtn('ph-arrows-horizontal', 'Отразить по горизонтали', () => flipSelected('h'));
        contextBar.appendChild(flipHBtn);

        const flipVBtn = mkCtxBtn('ph-arrows-vertical', 'Отразить по вертикали', () => flipSelected('v'));
        contextBar.appendChild(flipVBtn);
      }

      // Lock / Unlock
      const lockBtn = mkCtxBtn(firstStroke?.locked ? 'ph-lock-simple' : 'ph-lock-simple-open', firstStroke?.locked ? 'Разблокировать' : 'Заблокировать', () => {
        setSelectedLocked(!Boolean(firstStroke?.locked));
      });
      contextBar.appendChild(lockBtn);

      // Group / Ungroup
      if (selectedStrokes.length > 1) {
        const groupIds = new Set(selectedStrokes.map((stroke) => String(stroke.groupId || '')).filter(Boolean));
        const alreadyGrouped = groupIds.size === 1 && selectedStrokes.every((stroke) => String(stroke.groupId || '') === Array.from(groupIds)[0]);
        const grpBtn = alreadyGrouped
          ? mkCtxBtn('ph-frame-corners', 'Разгруппировать (Ctrl+Shift+G)', ungroupSelected)
          : mkCtxBtn('ph-selection-plus', 'Сгруппировать (Ctrl+G)', groupSelected);
        contextBar.appendChild(grpBtn);
      }
    }

    const selectedFrames = selectedStrokes.filter((stroke) => stroke.role === 'frame');
    if (selectedFrames.length === 1) {
      const frame = selectedFrames[0];
      contextBar.appendChild(mkCtxBtn('ph-arrows-out', 'Показать фрейм целиком', () => navigateToFrame(frame.id)));
      if (selectedStrokes.some((stroke) => stroke.id !== frame.id && stroke.role !== 'frame')) {
        contextBar.appendChild(mkCtxBtn('ph-frame-corners', 'Добавить выделенные объекты во фрейм', () => {
          attachSelectedObjectsToFrame(frame.id);
        }));
      }
    } else if (selectedStrokes.some((stroke) => stroke.role !== 'frame' && stroke.frameId)) {
      contextBar.appendChild(mkCtxBtn('ph-frame-corners', 'Убрать выделенные объекты из фрейма', detachSelectedObjectsFromFrames));
    }

    if (firstStroke?.type === 'math') {
      const editMathBtn = mkCtxBtn('ph-pencil-simple', 'Редактировать формулу (LaTeX)', () => {
        const currentMath = getLiveSelectedStrokes().find((stroke) => stroke.type === 'math');
        if (currentMath) openMathModal(currentMath);
        else updateSelectionBox();
      });
      contextBar.appendChild(editMathBtn);
    } else if (firstStroke?.type === 'text') {
      const editTxtBtn = mkCtxBtn('ph-pencil-simple', 'Редактировать текст', () => {
        const currentText = getLiveSelectedStrokes().find((stroke) => stroke.type === 'text');
        const p = currentText?.points?.[0];
        if (!currentText || !p) {
          updateSelectionBox();
          return;
        }
        const activeRect = getActiveTaskContentRect();
        const sp = pointToScreen(p, currentText, activeRect);
        beginTextEntry({ clientX: sp.x, clientY: sp.y }, currentText.space, p, currentText);
      });
      contextBar.appendChild(editTxtBtn);
    }

    contextBar.appendChild(mkCtxSep());

    // Duplicate
    const dupBtn = mkCtxBtn('ph-copy', 'Дублировать (Ctrl+D)', duplicateSelected);
    contextBar.appendChild(dupBtn);

    // Layer ordering
    const frontBtn = mkCtxBtn('ph-arrow-fat-up', 'На передний план', bringToFront);
    contextBar.appendChild(frontBtn);

    const bottomBtn = mkCtxBtn('ph-arrow-fat-down', 'На задний план', sendToBack);
    contextBar.appendChild(bottomBtn);

    contextBar.appendChild(mkCtxSep());

    // Delete
    const delBtn = mkCtxBtn('ph-trash', 'Удалить (Del)', deleteSelected);
    delBtn.classList.add('is-danger');
    contextBar.appendChild(delBtn);

    // Position context bar above or below selection box
    contextBar.style.display = 'flex';
    const barW = contextBar.offsetWidth || 260;
    const barLeft = Math.max(10, Math.min(window.innerWidth - barW - 10, box.x + box.width / 2 - barW / 2));
    let barTop = box.y - 72;
    if (barTop < 10) barTop = box.y + box.height + 12;
    contextBar.style.left = `${barLeft}px`;
    contextBar.style.top = `${barTop}px`;
  }

  function mkCtxBtn(icon, title, onClick) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ctx-btn';
    btn.title = title;
    btn.setAttribute('aria-label', title);
    btn.innerHTML = `<i class="ph-bold ${icon}"></i>`;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      onClick();
    });
    return btn;
  }

  function mkCtxSep() {
    const s = document.createElement('div');
    s.className = 'ctx-separator';
    return s;
  }

  // --- Properties Popover ---

  function createPropPopover() {
    propPopover = document.createElement('div');
    propPopover.className = 'boo-canvas-props-popover';

    const head = document.createElement('div');
    head.className = 'boo-props-head';
    head.innerHTML = `
      <span class="boo-props-title">Параметры рисования</span>
      <button type="button" class="boo-props-close-btn" aria-label="Закрыть">&times;</button>
    `;
    head.querySelector('.boo-props-close-btn').addEventListener('click', (e) => {
      e.stopPropagation();
      togglePropPopover(false);
    });
    propPopover.appendChild(head);

    // Brush / Tool Type Section
    const brushSection = document.createElement('div');
    brushSection.className = 'boo-props-section';
    brushSection.innerHTML = `
      <div class="boo-props-label"><span>Тип инструмента / кисти</span></div>
      <div class="boo-brush-type-grid">
        <button type="button" class="boo-brush-type-btn ${tool === 'pen' ? 'active' : ''}" data-tool="pen" title="Перо">
          <i class="ph-bold ph-pencil-simple" style="font-size: 15px;"></i>
          <span>Перо</span>
        </button>
        <button type="button" class="boo-brush-type-btn ${tool === 'pencil' ? 'active' : ''}" data-tool="pencil" title="Карандаш">
          <i class="ph-bold ph-pencil" style="font-size: 15px;"></i>
          <span>Карандаш</span>
        </button>
        <button type="button" class="boo-brush-type-btn ${tool === 'brush' ? 'active' : ''}" data-tool="brush" title="Кисть">
          <i class="ph-bold ph-paint-brush" style="font-size: 15px;"></i>
          <span>Кисть</span>
        </button>
        <button type="button" class="boo-brush-type-btn ${tool === 'highlighter' ? 'active' : ''}" data-tool="highlighter" title="Маркер">
          <i class="ph-bold ph-highlighter" style="font-size: 15px;"></i>
          <span>Маркер</span>
        </button>
      </div>
    `;
    brushSection.querySelectorAll('.boo-brush-type-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const targetTool = btn.dataset.tool;
        brushSection.querySelectorAll('.boo-brush-type-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        if (getLiveSelectedStrokes().length > 0) {
          commitSelectedMutation((currentSelection) => {
            currentSelection.forEach((stroke) => {
              stroke.brush = targetTool;
              if (targetTool === 'pencil') {
                stroke.type = 'stroke';
                stroke.width = 1.5;
                stroke.style = 'solid';
                stroke.opacity = 1;
              } else if (targetTool === 'brush') {
                stroke.type = 'stroke';
                stroke.width = Math.max(6, penSize * 2);
                stroke.style = 'sketch';
                stroke.opacity = 1;
              } else if (targetTool === 'highlighter') {
                stroke.type = 'highlighter';
                stroke.opacity = 0.38;
                stroke.width = Math.max(14, penSize * 3);
              } else {
                stroke.type = 'stroke';
                stroke.width = penSize;
                stroke.style = strokeStyle;
                stroke.opacity = 1;
              }
            });
            return currentSelection;
          });
        } else {
          setTool(targetTool);
        }
      });
    });
    propPopover.appendChild(brushSection);

    // Thickness Section
    const sizeSection = document.createElement('div');
    sizeSection.className = 'boo-props-section';
    sizeSection.innerHTML = `
      <div class="boo-props-label">
        <span>Толщина</span>
        <span class="boo-props-size-val" id="boo-props-size-text">${penSize}px</span>
      </div>
    `;

    const sizePresets = document.createElement('div');
    sizePresets.className = 'boo-props-size-presets';
    SIZE_PRESETS.forEach((p) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'boo-props-size-btn' + (penSize === p.size ? ' active' : '');
      b.dataset.size = p.size;
      b.title = `${p.name} (${p.label})`;
      b.innerHTML = `<span class="size-dot" style="width: ${p.dot}px; height: ${p.dot}px;"></span><span class="size-txt">${p.label}</span>`;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenSize(p.size);
      });
      sizePresets.appendChild(b);
    });
    sizeSection.appendChild(sizePresets);

    const slider = document.createElement('input');
    slider.type = 'range';
    slider.className = 'boo-props-slider';
    slider.id = 'boo-props-slider';
    slider.min = '1';
    slider.max = '28';
    slider.value = String(penSize);
    slider.addEventListener('input', (e) => setPenSize(Number(e.target.value)));
    sizeSection.appendChild(slider);
    propPopover.appendChild(sizeSection);

    // Color Section
    const colorSection = document.createElement('div');
    colorSection.className = 'boo-props-section';
    colorSection.innerHTML = `<div class="boo-props-label"><span>Цвет</span></div>`;

    const colorGrid = document.createElement('div');
    colorGrid.className = 'boo-props-color-grid';
    COLOR_PRESETS.forEach((c) => {
      const s = document.createElement('button');
      s.type = 'button';
      s.className = 'boo-props-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
      s.dataset.color = c;
      s.style.backgroundColor = c;
      s.title = c;
      s.addEventListener('click', (e) => {
        e.stopPropagation();
        setPenColor(c);
      });
      colorGrid.appendChild(s);
    });

    const customBtn = document.createElement('label');
    customBtn.className = 'boo-props-custom-color';
    customBtn.title = 'Свой цвет';
    customBtn.innerHTML = `
      <i class="ph-bold ph-plus"></i>
      <input type="color" class="boo-props-color-native-input" value="${penColor}">
    `;
    const nativeColorInput = customBtn.querySelector('input');
    nativeColorInput.addEventListener('input', (e) => setPenColor(e.target.value));
    colorGrid.appendChild(customBtn);
    colorSection.appendChild(colorGrid);
    propPopover.appendChild(colorSection);

    // Style & Smoothing Section
    const styleSection = document.createElement('div');
    styleSection.className = 'boo-props-section';
    styleSection.innerHTML = `
      <div class="boo-props-label"><span>Стиль штриха</span></div>
      <div style="display: flex; gap: 4px;">
        <button type="button" class="boo-confirm-btn ${strokeStyle === 'solid' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-solid">Сплошная</button>
        <button type="button" class="boo-confirm-btn ${strokeStyle === 'dashed' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-dashed">Штрих</button>
        <button type="button" class="boo-confirm-btn ${strokeStyle === 'sketch' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-sketch">Скетч</button>
      </div>
    `;
    function updateStyleBtns(newStyle) {
      strokeStyle = newStyle;
      styleSection.querySelector('#btn-style-solid').className = `boo-confirm-btn ${newStyle === 'solid' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
      styleSection.querySelector('#btn-style-dashed').className = `boo-confirm-btn ${newStyle === 'dashed' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
      styleSection.querySelector('#btn-style-sketch').className = `boo-confirm-btn ${newStyle === 'sketch' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
      if (getLiveSelectedStrokes().length > 0) {
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((stroke) => { stroke.style = newStyle; });
          return currentSelection;
        });
      }
    }
    styleSection.querySelector('#btn-style-solid').addEventListener('click', () => updateStyleBtns('solid'));
    styleSection.querySelector('#btn-style-dashed').addEventListener('click', () => updateStyleBtns('dashed'));
    styleSection.querySelector('#btn-style-sketch').addEventListener('click', () => updateStyleBtns('sketch'));
    propPopover.appendChild(styleSection);

    document.body.appendChild(propPopover);
  }

  // --- Multi-Page Navigation Bar (Bottom Center) ---

  function createPagesBar() {
    pagesBar = document.createElement('div');
    pagesBar.className = 'boo-canvas-pages-bar';
    if (document.getElementById('board-dock')) {
      pagesBar.classList.add('has-board-dock');
      document.body.classList.add('has-board-dock');
    }

    renderPageTabs();
    document.body.appendChild(pagesBar);
  }

  function renderPageTabs() {
    if (!pagesBar) return;
    pagesBar.innerHTML = '';
    const tabsList = document.createElement('div');
    tabsList.className = 'boo-pages-tabs';
    pagesBar.appendChild(tabsList);

    pages.forEach((pg, index) => {
      const tab = document.createElement('button');
      tab.type = 'button';
      tab.className = 'boo-page-tab' + (pg.id === currentPageId ? ' active' : '');
      const label = document.createElement('span');
      label.textContent = pg.title || ('Стр ' + (index + 1));
      tab.appendChild(label);
      tab.addEventListener('click', (e) => {
        e.stopPropagation();
        switchPage(pg.id);
      });
      tabsList.appendChild(tab);
    });
    requestAnimationFrame(() => {
      const activeTab = tabsList.querySelector('.boo-page-tab.active');
      if (tabsList.isConnected && activeTab) {
        tabsList.scrollLeft = activeTab.offsetLeft - tabsList.offsetLeft - (tabsList.clientWidth - activeTab.offsetWidth) / 2;
      }
    });

    // Add page button
    const addBtn = document.createElement('button');
    addBtn.type = 'button';
    addBtn.className = 'boo-page-btn';
    addBtn.disabled = isReadOnly;
    addBtn.title = isReadOnly ? 'Создание страниц доступно после разрешения преподавателя' : 'Добавить новую страницу';
    addBtn.innerHTML = '<i class="ph-bold ph-plus"></i>';
    addBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      addNewPage();
    });
    pagesBar.appendChild(addBtn);

    // Background switcher button
    const bgBtn = document.createElement('button');
    bgBtn.type = 'button';
    bgBtn.className = 'boo-page-btn';
    bgBtn.disabled = isReadOnly;
    bgBtn.title = isReadOnly ? 'Изменение фона доступно после разрешения преподавателя' : 'Фон холста (точки, клетка, линейка, координатная)';
    bgBtn.innerHTML = '<i class="ph-bold ph-grid-four"></i>';
    bgBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      toggleBgSelectorPopover();
    });
    pagesBar.appendChild(bgBtn);
  }

  function switchPage(pageId, skipSync = false) {
    if (!pageId) return;
    const prevPageId = currentPageId;
    if (activeObjectInteraction?.status === 'pending') {
      denyObjectInteraction(activeObjectInteraction, 'Переключение страницы отменило изменение объекта');
    }
    if (isPointerDown) {
      onPointerCancel({ target: canvas, preventDefault() {} });
    }
    let target = pages.find((p) => p.id === pageId);
    if (!target) {
      target = { id: pageId, title: `Страница ${pages.length + 1}`, background: getActivePage()?.background || 'dots', strokes: [] };
      pages.push(target);
    }
    currentPageId = pageId;
    remoteLiveStrokes.clear();
    syncPageStrokes();
    selectedIds.clear();
    applyCanvasBackground(target.background || 'dots', true);
    renderPageTabs();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    updateMinimap();
    if (!skipSync) {
      realtimeSyncAdapter?.onPageSwitch?.(pageId);
    }
    window.dispatchEvent(new CustomEvent('boostudy:page-changed', { detail: { prevPageId, pageId } }));
    dispatchCanvasEvent('page-change', { prevPageId, pageId });
    if (window.onLessonPageSwitch && prevPageId && prevPageId !== pageId) {
      window.onLessonPageSwitch(prevPageId, pageId);
    }
  }

  function addNewPage(customTitle, customId, skipSync = false) {
    if (isReadOnly) return null;
    const newId = customId || generateId('page');
    const existing = pages.find((p) => p.id === newId);
    if (existing) {
      switchPage(newId, skipSync);
      return newId;
    }
    const newPage = {
      id: newId,
      title: customTitle || `Страница ${pages.length + 1}`,
      background: getActivePage().background || 'dots',
      strokes: []
    };
    pages.push(newPage);
    switchPage(newId, skipSync);
    dirty = true;
    saveLocal();
    scheduleSave();
    if (!skipSync) realtimeSyncAdapter?.onPageCreate?.(newPage);
    return newId;
  }

  function deletePage(pageId, skipSync = false) {
    if (isReadOnly) return;
    if (!pageId || pages.length <= 1) return;
    const idx = pages.findIndex((p) => p.id === pageId);
    if (idx >= 0) {
      pages.splice(idx, 1);
      if (currentPageId === pageId) {
        switchPage(pages[0].id, skipSync);
      } else {
        renderPageTabs();
      }
      dirty = true;
      saveLocal();
      scheduleSave();
      if (!skipSync) realtimeSyncAdapter?.onPageDelete?.(pageId);
    }
  }

  function applyCanvasBackground(bgType, skipSync = false) {
    if ((isReadOnly && !skipSync) || !overlay) return;
    overlay.className = `boo-canvas-overlay boo-bg-${bgType || 'dots'}` + (embeddedTarget ? ' is-embedded' : '') + (isOpen ? ' active' : '') + (isReadOnly ? ' is-read-only' : '');
    const curPage = getActivePage();
    curPage.background = bgType;
    if (!skipSync) realtimeSyncAdapter?.onPageBackground?.(curPage.id, bgType);
  }

  function createBgSelectorPopover() {
    bgSelectorPopover = document.createElement('div');
    bgSelectorPopover.className = 'boo-bg-selector-popover';

    const bgOptions = [
      { id: 'dots', icon: 'ph-circle-notch', name: 'В точку' },
      { id: 'grid', icon: 'ph-grid-four', name: 'В клетку' },
      { id: 'ruled', icon: 'ph-rows', name: 'В линейку' },
      { id: 'millimeter', icon: 'ph-checkerboard', name: 'Миллиметровка' },
      { id: 'coord', icon: 'ph-crosshair', name: 'Координатная' },
      { id: 'plain', icon: 'ph-square', name: 'Чистый белый' }
    ];

    bgOptions.forEach((opt) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'boo-bg-opt';
      b.innerHTML = `<i class="ph-bold ${opt.icon}"></i> <span>${opt.name}</span>`;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        applyCanvasBackground(opt.id);
        toggleBgSelectorPopover(false);
        dirty = true;
        saveLocal();
        scheduleSave();
      });
      bgSelectorPopover.appendChild(b);
    });

    document.body.appendChild(bgSelectorPopover);
  }

  function toggleBgSelectorPopover(show) {
    if (!bgSelectorPopover) return;
    const next = typeof show === 'boolean' ? show : (bgSelectorPopover.style.display === 'none' || !bgSelectorPopover.classList.contains('active'));
    if (next) {
      if (pagesBar) {
        bgSelectorPopover.style.left = `${pagesBar.offsetLeft + pagesBar.offsetWidth / 2}px`;
        bgSelectorPopover.style.bottom = `${window.innerHeight - pagesBar.offsetTop + 8}px`;
      }
      bgSelectorPopover.style.display = 'grid';
      bgSelectorPopover.classList.add('active');
    } else {
      bgSelectorPopover.style.display = 'none';
      bgSelectorPopover.classList.remove('active');
    }
  }

  // --- Interactive Minimap (Bottom Right) ---

  function createMinimap() {
    minimapEl = document.createElement('div');
    minimapEl.className = 'boo-canvas-minimap';

    minimapCanvas = document.createElement('canvas');
    minimapCanvas.width = 140;
    minimapCanvas.height = 90;
    minimapCtx = minimapCanvas.getContext('2d');
    minimapEl.appendChild(minimapCanvas);

    const vpBox = document.createElement('div');
    vpBox.className = 'boo-minimap-viewport';
    vpBox.id = 'boo-minimap-vp';
    minimapEl.appendChild(vpBox);

    minimapEl.addEventListener('click', (e) => {
      e.stopPropagation();
      fitContentToScreen();
    });

    document.body.appendChild(minimapEl);
  }

  function updateMinimap() {
    if (!minimapCtx || !minimapCanvas) return;
    minimapCtx.clearRect(0, 0, minimapCanvas.width, minimapCanvas.height);

    // Draw small representations of strokes
    minimapCtx.fillStyle = '#6366f1';
    const mw = minimapCanvas.width;
    const mh = minimapCanvas.height;

    strokes.forEach((s) => {
      if (s.eraser || s.tool === 'eraser' || s.tool === 'eraser_stroke') return;
      if (!s.points || s.points.length === 0) return;
      const p = s.points[0];
      const mx = ((p.x % 2000) / 2000) * mw;
      const my = ((p.y % 1200) / 1200) * mh;
      minimapCtx.fillRect(mx, my, 4, 4);
    });

    const vp = document.getElementById('boo-minimap-vp');
    if (vp) {
      vp.style.left = '20px';
      vp.style.top = '15px';
      vp.style.width = '70px';
      vp.style.height = '50px';
    }
  }

  // --- Zoom Island (Bottom Left) ---

  function createZoomIsland() {
    zoomIsland = document.createElement('div');
    zoomIsland.className = 'boo-canvas-zoom-island';

    const zoomOut = document.createElement('button');
    zoomOut.type = 'button';
    zoomOut.className = 'tb-zoom-btn';
    zoomOut.title = 'Уменьшить масштаб (-)';
    zoomOut.innerHTML = '<i class="ph-bold ph-minus"></i>';
    zoomOut.addEventListener('click', (e) => {
      e.stopPropagation();
      zoomBy(1 / 1.2);
    });

    const zoomBadge = document.createElement('button');
    zoomBadge.type = 'button';
    zoomBadge.className = 'tb-zoom-badge';
    zoomBadge.id = 'boo-tb-zoom-label';
    zoomBadge.title = 'Сбросить масштаб (100%)';
    zoomBadge.textContent = '100%';
    zoomBadge.addEventListener('click', (e) => {
      e.stopPropagation();
      resetZoom();
    });

    const zoomIn = document.createElement('button');
    zoomIn.type = 'button';
    zoomIn.className = 'tb-zoom-btn';
    zoomIn.title = 'Увеличить масштаб (+)';
    zoomIn.innerHTML = '<i class="ph-bold ph-plus"></i>';
    zoomIn.addEventListener('click', (e) => {
      e.stopPropagation();
      zoomBy(1.2);
    });

    const fitBtn = document.createElement('button');
    fitBtn.type = 'button';
    fitBtn.className = 'tb-zoom-btn';
    fitBtn.title = 'Подогнать под экран';
    fitBtn.innerHTML = '<i class="ph-bold ph-corners-out"></i>';
    fitBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      fitContentToScreen();
    });

    const studentViewportBtn = document.createElement('button');
    studentViewportBtn.type = 'button';
    studentViewportBtn.className = 'tb-zoom-btn';
    studentViewportBtn.id = 'boo-tb-student-viewport-btn';
    studentViewportBtn.title = 'Контур экрана ученика (показать/скрыть)';
    studentViewportBtn.innerHTML = '<i class="ph-bold ph-bounding-box"></i>';
    const activeVp = typeof window.isStudentViewportActive === 'function' ? window.isStudentViewportActive() : true;
    if (activeVp) studentViewportBtn.classList.add('is-active');
    studentViewportBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      window.toggleStudentViewportOutline?.();
    });

    zoomIsland.append(zoomOut, zoomBadge, zoomIn, fitBtn, studentViewportBtn);
    document.body.appendChild(zoomIsland);
  }

  function fitContentToScreen() {
    if (!strokes.length) {
      resetZoom();
      return;
    }
    viewScale = 1;
    viewOffsetX = 0;
    viewOffsetY = 0;
    updateZoomBadge();
    redraw();
    updateSelectionBox();
    notifyCameraChange('fit');
  }

  // --- Tool Catalog Modal (Ctrl+K) ---

  function createCatalogModal() {
    catalogModal = document.createElement('div');
    catalogModal.className = 'boo-canvas-catalog-overlay';
    catalogModal.style.display = 'none';

    const modal = document.createElement('div');
    modal.className = 'boo-canvas-catalog-modal';
    modal.innerHTML = `
      <div class="boo-catalog-header">
        <div class="boo-catalog-title"><i class="ph-bold ph-squares-four"></i> Каталог инструментов BooStudy Whiteboard</div>
        <div class="boo-catalog-search">
          <i class="ph-bold ph-magnifying-glass"></i>
          <input type="text" id="boo-catalog-filter" placeholder="Поиск инструментов (Ctrl+K)...">
        </div>
        <button type="button" class="boo-catalog-close" id="boo-catalog-close-btn">&times;</button>
      </div>
      <div class="boo-catalog-tabs">
        <button type="button" class="boo-cat-tab active" data-tab="all">Все</button>
        <button type="button" class="boo-cat-tab" data-tab="math">Математика</button>
        <button type="button" class="boo-cat-tab" data-tab="cs">Информатика</button>
        <button type="button" class="boo-cat-tab" data-tab="shapes">Фигуры 2D/3D</button>
        <button type="button" class="boo-cat-tab" data-tab="widgets">Интерактив</button>
      </div>
      <div class="boo-catalog-body" id="boo-catalog-grid"></div>
    `;

    modal.querySelector('#boo-catalog-close-btn').addEventListener('click', () => closeCatalogModal());
    modal.querySelectorAll('.boo-cat-tab').forEach((tabBtn) => {
      tabBtn.addEventListener('click', () => {
        modal.querySelectorAll('.boo-cat-tab').forEach((t) => t.classList.remove('active'));
        tabBtn.classList.add('active');
        populateCatalogGrid(tabBtn.dataset.tab, modal.querySelector('#boo-catalog-filter').value);
      });
    });

    modal.querySelector('#boo-catalog-filter').addEventListener('input', (e) => {
      const activeTab = modal.querySelector('.boo-cat-tab.active')?.dataset.tab || 'all';
      populateCatalogGrid(activeTab, e.target.value);
    });

    catalogModal.appendChild(modal);
    document.body.appendChild(catalogModal);

    populateCatalogGrid('all');
  }

  const CATALOG_ITEMS = [
    // Math
    { id: 'math', cat: 'math', icon: 'ph-function', name: 'Редактор формул LaTeX', desc: 'Визуальный ввод дробей, степеней, интегралов и матриц' },
    { id: 'function_graph', cat: 'math', icon: 'ph-chart-line', name: 'График функции y=f(x)', desc: 'Интерактивное построение функций на декартовой плоскости' },
    { id: 'number_line', cat: 'math', icon: 'ph-arrows-horizontal', name: 'Числовая прямая', desc: 'Интервалы, неравенства и координатные отметки' },

    // CS & Informatics
    { id: 'truth_table', cat: 'cs', icon: 'ph-table', name: 'Таблица истинности', desc: 'Автоматический расчёт логических выражений' },
    { id: 'logic_gates', cat: 'cs', icon: 'ph-cpu', name: 'Логические схемы AND/OR/NOT', desc: 'Симулятор логических элементов с живыми проводами' },
    { id: 'binary_calc', cat: 'cs', icon: 'ph-binary', name: 'Двоичный калькулятор', desc: 'Перевод систем счисления (2, 8, 10, 16) и побитовые операции' },
    { id: 'fano_tree', cat: 'cs', icon: 'ph-tree-structure', name: 'Дерево Фано', desc: 'Построение кодовых деревьев и проверка условия префиксности' },
    { id: 'graph', cat: 'cs', icon: 'ph-graph', name: 'Граф и алгоритм Дейкстры', desc: 'Вершины, рёбра, матрица смежности и поиск путей' },
    { id: 'turtle', cat: 'cs', icon: 'ph-navigation-arrow', name: 'Исполнитель Черепаха', desc: 'Пошаговое выполнение алгоритмов движения' },

    // Interactive & Widgets
    { id: 'flashcard', cat: 'widgets', icon: 'ph-cards', name: 'Флеш-карточка', desc: 'Переворачиваемая двусторонняя обучающая карточка' },
    { id: 'spoiler', cat: 'widgets', icon: 'ph-eye-slash', name: 'Спойлер со скрытым ответом', desc: 'Блок с размытием, открывающийся по клику' },
    { id: 'checklist', cat: 'widgets', icon: 'ph-check-square', name: 'Чек-лист', desc: 'Интерактивный список с галочками' },
    { id: 'counter', cat: 'widgets', icon: 'ph-plus-minus', name: 'Интерактивный счётчик', desc: 'Табло с кнопками увеличения и уменьшения' },
    { id: 'timer', cat: 'widgets', icon: 'ph-timer', name: 'Таймер и секундомер', desc: 'Обратный отсчёт времени для самостоятельной работы' },
    { id: 'dice', cat: 'widgets', icon: 'ph-cube', name: 'Виртуальный кубик / ГСЧ', desc: 'Случайное число от 1 до 6 для игровых механик' },

    // Shapes
    { id: 'cube', cat: 'shapes', icon: 'ph-cube', name: '3D Куб', desc: 'Проекция куба со скрытыми штриховыми линиями' },
    { id: 'cylinder', cat: 'shapes', icon: 'ph-cylinder', name: '3D Цилиндр', desc: 'Геометрический цилиндр с верхним и нижним основанием' },
    { id: 'cone', cat: 'shapes', icon: 'ph-funnel', name: '3D Конус', desc: 'Конус с вершиной и основанием' },
    { id: 'pyramid', cat: 'shapes', icon: 'ph-triangle', name: '3D Пирамида', desc: 'Пирамида с рёбрами и высотой' },
    { id: 'process', cat: 'shapes', icon: 'ph-square', name: 'Блок процесса', desc: 'Прямоугольный блок алгоритма' },
    { id: 'decision', cat: 'shapes', icon: 'ph-diamond', name: 'Блок условия', desc: 'Ромб ветвления блок-схемы' },
  ];

  function populateCatalogGrid(filterCat = 'all', searchQuery = '') {
    const grid = document.getElementById('boo-catalog-grid');
    if (!grid) return;
    grid.innerHTML = '';

    const query = searchQuery.trim().toLowerCase();
    const filtered = CATALOG_ITEMS.filter((item) => {
      const matchCat = filterCat === 'all' || item.cat === filterCat;
      const matchText = !query || item.name.toLowerCase().includes(query) || item.desc.toLowerCase().includes(query);
      return matchCat && matchText;
    });

    filtered.forEach((item) => {
      const card = document.createElement('div');
      card.className = 'boo-tool-card';
      card.innerHTML = `
        <i class="ph-bold ${item.icon}"></i>
        <strong>${item.name}</strong>
        <p>${item.desc}</p>
      `;
      card.addEventListener('click', () => {
        closeCatalogModal();
        activateCatalogItem(item.id);
      });
      grid.appendChild(card);
    });
  }

  function activateCatalogItem(itemId) {
    if (['cube', 'cylinder', 'cone', 'pyramid', 'process', 'decision'].includes(itemId)) {
      currentShape = itemId;
      setTool('shape');
    } else if (itemId === 'math') {
      openMathModal();
    } else {
      // Create widget at canvas center
      insertInteractiveWidget(itemId);
    }
  }

  function openCatalogModal() {
    if (isReadOnly) return;
    if (catalogModal) {
      catalogModal.style.display = 'flex';
      catalogModal.classList.add('active');
    }
  }

  function closeCatalogModal() {
    if (catalogModal) {
      catalogModal.style.display = 'none';
      catalogModal.classList.remove('active');
    }
  }

  // --- Interactive Widgets Insertion & Logic ---

  function insertInteractiveWidget(type, initialData = {}) {
    if (isReadOnly || !Object.prototype.hasOwnProperty.call(WIDGET_METAS, String(type || ''))) return null;
    const space = getActiveTaskContentRect();
    const origin = canvasDocumentOrigin();
    const responsiveWidth = Math.max(280, Math.min(420, window.innerWidth - 40));
    const widgetSize = {
      editable_table: { width: 360, height: 260 },
      python_code: { width: 360, height: 260 },
      function_graph: { width: 420, height: 360 },
      coordinate_plane: { width: 380, height: 300 },
      trigonometry_circle: { width: 360, height: 280 },
      ruler: { width: responsiveWidth, height: 190 },
      protractor: { width: Math.min(380, responsiveWidth), height: 360 },
    }[type] || { width: 240, height: 160 };
    const centerEv = { pageX: origin.left + window.innerWidth / 2, pageY: origin.top + window.innerHeight / 2 };
    const center = pointForEvent(centerEv, space);
    const p1 = {
      x: center.x - widgetSize.width / (2 * viewScale),
      y: center.y - widgetSize.height / (2 * viewScale),
    };

    const widget = {
      id: generateId('wdg_' + type),
      page_id: currentPageId,
      type: 'widget',
      widgetType: type,
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      points: [p1, { x: p1.x + widgetSize.width / viewScale, y: p1.y + widgetSize.height / viewScale }],
      data: {
        ...getInitialWidgetData(type),
        ...(type === 'python_code' && typeof initialData?.code === 'string'
          ? { code: initialData.code.slice(0, 5000) }
          : {}),
        ...(type === 'editable_table' && Array.isArray(initialData?.cells)
          ? {
            cells: initialData.cells.slice(0, 24).map((row) =>
              (Array.isArray(row) ? row : []).slice(0, 8).map((value) => String(value ?? '').slice(0, 200))
            ),
          }
          : {}),
      },
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
    };

    strokes.push(widget);
    const activePage = getActivePage();
    if (activePage) activePage.strokes = strokes;
    recordBoardHistoryMutation([], [widget]);
    selectedIds.clear();
    selectedIds.add(widget.id);
    setTool('select');
    redoStack = [];
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    scheduleSave();
    realtimeSyncAdapter?.onStrokeCommit?.(widget);
    return JSON.parse(JSON.stringify(widget));
  }

  function getInitialWidgetData(type) {
    if (type === 'flashcard') return { front: 'Формула корней квадратного уравнения', back: 'x = (-b ± √D) / (2a)\nD = b² - 4ac', flipped: false };
    if (type === 'spoiler') return { text: 'Правильный ответ: 42 (нажмите, чтобы скрыть)', revealed: false };
    if (type === 'checklist') return { items: [{ text: 'Проверить ОДЗ', done: true }, { text: 'Найти корни производной', done: false }, { text: 'Записать ответ', done: false }] };
    if (type === 'counter') return { count: 0 };
    if (type === 'timer') return { seconds: 300, running: false };
    if (type === 'dice') return { value: 6 };
    if (type === 'truth_table') return { formula: '(A and B) or not C', vars: ['A', 'B', 'C'] };
    if (type === 'editable_table') return {
      cells: [['Заголовок 1', 'Заголовок 2'], ['', ''], ['', '']],
      headerRow: true,
      alignment: 'left',
      tableStyle: 'grid',
      cellWidth: 132,
      rowHeight: 36,
      cellRevisions: {},
      tableStructureRevision: { counter: 0, actor: '' },
    };
    if (type === 'python_code') return { code: 'def average(values):\n    return sum(values) / len(values)' };
    if (type === 'ruler') return { lengthCm: 20, unit: 'cm' };
    if (type === 'protractor') return { angleDegrees: 45 };
    if (type === 'logic_gates') return { in1: 1, in2: 0, gate: 'AND' };
    if (type === 'binary_calc') return { value: 25 };
    if (type === 'function_graph') return { expr: 'x*x - 4', xRange: [-6, 6], yRange: [-6, 6] };
    if (type === 'number_line') return { from: -5, to: 5, interval: [1, 4] };
    if (type === 'fano_tree') return { codes: { A: '00', B: '01', C: '1' } };
    if (type === 'coordinate_plane') return { gridStep: 1, xRange: [-5, 5], yRange: [-5, 5] };
    if (type === 'trigonometry_circle') return { unitCircle: true, angleUnit: 'radian' };
    return {};
  }

  // --- Eraser Menu & Thickness Control ---

  function createEraserMenu() {
    eraserMenu = document.createElement('div');
    eraserMenu.className = 'boo-canvas-eraser-menu';
    eraserMenu.style.display = 'none';

    // 1. Mode Selector (Strokes / Objects)
    const modeSec = document.createElement('div');
    modeSec.className = 'boo-eraser-menu-section';
    modeSec.innerHTML = `
      <div class="boo-eraser-menu-label">
        <span>Режим ластика</span>
      </div>
      <div class="boo-eraser-mode-group">
        <button type="button" class="boo-eraser-mode-btn" data-mode="eraser_stroke" title="Стирать нарисованные линии как обычной стёркой">
          <i class="ph-bold ph-eraser"></i>
          <span>Штрихи</span>
        </button>
        <button type="button" class="boo-eraser-mode-btn" data-mode="eraser_object" title="Удалять целый объект (фигуру, стикер, линию) в 1 клик">
          <i class="ph-bold ph-trash"></i>
          <span>Объекты</span>
        </button>
      </div>
    `;
    modeSec.querySelectorAll('.boo-eraser-mode-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        setTool(btn.dataset.mode);
        updateEraserUi();
      });
    });
    eraserMenu.appendChild(modeSec);

    // 2. Thickness / Size Section
    const sizeSec = document.createElement('div');
    sizeSec.className = 'boo-eraser-menu-section';
    sizeSec.innerHTML = `
      <div class="boo-eraser-menu-label">
        <span>Толщина ластика</span>
        <span class="boo-eraser-size-val" id="boo-eraser-size-text">${eraserSize}px</span>
      </div>
      <div class="boo-eraser-size-presets">
        <button type="button" class="boo-eraser-size-btn" data-size="12" title="Тонкий (12px)">
          <span class="boo-eraser-dot" style="width: 8px; height: 8px;"></span>
          <span>12</span>
        </button>
        <button type="button" class="boo-eraser-size-btn" data-size="24" title="Стандартный (24px)">
          <span class="boo-eraser-dot" style="width: 14px; height: 14px;"></span>
          <span>24</span>
        </button>
        <button type="button" class="boo-eraser-size-btn" data-size="48" title="Широкий (48px)">
          <span class="boo-eraser-dot" style="width: 22px; height: 22px;"></span>
          <span>48</span>
        </button>
        <button type="button" class="boo-eraser-size-btn" data-size="80" title="Очень широкий (80px)">
          <span class="boo-eraser-dot" style="width: 30px; height: 30px;"></span>
          <span>80</span>
        </button>
      </div>
      <div class="boo-eraser-slider-row">
        <input type="range" class="boo-eraser-slider" id="boo-eraser-slider" min="6" max="100" step="2" value="${eraserSize}">
      </div>
      <div class="boo-eraser-preview-wrap">
        <div class="boo-eraser-preview-dot" id="boo-eraser-preview-dot"></div>
      </div>
    `;

    sizeSec.querySelectorAll('.boo-eraser-size-btn').forEach((b) => {
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        setEraserSize(Number(b.dataset.size));
      });
    });

    const slider = sizeSec.querySelector('#boo-eraser-slider');
    slider.addEventListener('input', (e) => {
      setEraserSize(Number(e.target.value));
    });

    eraserMenu.appendChild(sizeSec);
    document.body.appendChild(eraserMenu);
  }

  function setEraserSize(size) {
    eraserSize = Math.max(6, Math.min(100, Math.round(size)));
    try {
      localStorage.setItem('boo_whiteboard_eraser_size', String(eraserSize));
    } catch (e) {}
    updateEraserUi();
  }

  function updateEraserUi() {
    const txt = document.getElementById('boo-eraser-size-text');
    if (txt) txt.textContent = `${eraserSize}px`;

    const slider = document.getElementById('boo-eraser-slider');
    if (slider) slider.value = String(eraserSize);

    if (eraserMenu) {
      eraserMenu.querySelectorAll('.boo-eraser-size-btn').forEach((b) => {
        b.classList.toggle('active', Number(b.dataset.size) === eraserSize);
      });
      eraserMenu.querySelectorAll('.boo-eraser-mode-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.mode === (tool === 'eraser_object' ? 'eraser_object' : 'eraser_stroke'));
      });
      const dot = document.getElementById('boo-eraser-preview-dot');
      if (dot) {
        const visualSize = Math.max(6, Math.min(48, eraserSize));
        dot.style.width = `${visualSize}px`;
        dot.style.height = `${visualSize}px`;
      }
    }

    const eraserBtn = document.getElementById('boo-tb-eraser');
    if (eraserBtn) {
      eraserBtn.title = `Ластик (E) — ${eraserSize}px`;
    }
  }

  function toggleEraserMenu(show) {
    if (!eraserMenu || !toolbar) return;
    const isCurrentlyActive = eraserMenu.classList.contains('active') && eraserMenu.style.display !== 'none';
    const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
    if (isReadOnly && next) return;
    if (next) {
      toggleBrushMenu(false);
      toggleShapesMenu(false);
      toggleLaserMenu(false);
      toggleMoreMenu(false);
      togglePropPopover(false);
      toggleClearConfirm(false);
      updateEraserUi();
      const eraserBtn = document.getElementById('boo-tb-eraser-disclosure');
      eraserMenu.style.display = 'flex';
      eraserMenu.classList.add('active');
      positionFlyoutNextTo(eraserMenu, eraserBtn);
      eraserBtn?.setAttribute('aria-expanded', 'true');
    } else {
      eraserMenu.style.display = 'none';
      eraserMenu.classList.remove('active');
      document.getElementById('boo-tb-eraser-disclosure')?.setAttribute('aria-expanded', 'false');
    }
  }

  // --- Expandable "More Tools" Flyout Panel ---

  function createMoreMenu() {
    moreMenu = document.createElement('div');
    moreMenu.className = 'boo-canvas-more-menu';
    moreMenu.style.display = 'none';

    const header = document.createElement('div');
    header.className = 'boo-more-menu-header';
    header.innerHTML = `<span>Дополнительные инструменты</span>`;
    moreMenu.appendChild(header);

    const list = document.createElement('div');
    list.className = 'boo-more-menu-list';

    const items = [
      {
        id: 'connector',
        group: 'Организация',
        icon: 'ph-arrow-up-right',
        title: 'Стрелка / Соединитель',
        badge: 'A',
        action: () => { setTool('connector'); toggleMoreMenu(false); },
      },
      {
        id: 'note',
        group: 'Организация',
        icon: 'ph-notepad',
        title: 'Стикер / Заметка',
        badge: 'S',
        action: () => { setTool('note'); toggleMoreMenu(false); },
      },
      {
        id: 'text',
        group: 'Текст и формулы',
        icon: 'ph-text-t',
        title: 'Текст',
        badge: 'T',
        action: () => { setTool('text'); toggleMoreMenu(false); },
      },
      {
        id: 'math',
        group: 'Текст и формулы',
        icon: 'ph-function',
        title: 'Формула LaTeX / Математика',
        badge: 'F',
        action: () => { openMathModal(); toggleMoreMenu(false); },
      },
      {
        id: 'laser',
        group: 'Внимание',
        icon: 'ph-sparkle',
        title: 'Лазерная указка',
        badge: 'L',
        action: () => {
          if (tool !== 'laser') setTool('laser');
          toggleLaserMenu();
          toggleMoreMenu(false);
        },
      },
      {
        id: 'eyedropper',
        group: 'Внимание',
        icon: 'ph-eyedropper',
        title: 'Пипетка цвета',
        badge: '',
        action: () => { setTool('eyedropper'); toggleMoreMenu(false); },
      },
      {
        id: 'image',
        group: 'Материалы',
        icon: 'ph-image',
        title: 'Вставить изображение',
        badge: 'I',
        action: () => { hiddenFileInput?.click(); toggleMoreMenu(false); },
      },
      {
        id: 'student_viewport',
        group: 'Участники',
        icon: 'ph-bounding-box',
        title: 'Контур экрана ученика',
        badge: (typeof window.isStudentViewportActive === 'function' ? (window.isStudentViewportActive() ? 'ВКЛ' : 'ВЫКЛ') : 'ВКЛ'),
        action: () => {
          window.toggleStudentViewportOutline?.();
          updateMoreMenuUi();
          toggleMoreMenu(false);
        },
      },
    ];

    let activeGroupName = '';
    let activeGroup = null;
    items.forEach((it) => {
      if (it.group !== activeGroupName) {
        activeGroupName = it.group;
        activeGroup = document.createElement('div');
        activeGroup.className = 'boo-more-tool-group';
        activeGroup.setAttribute('role', 'group');
        activeGroup.setAttribute('aria-label', activeGroupName);

        const groupTitle = document.createElement('div');
        groupTitle.className = 'boo-more-group-title';
        groupTitle.setAttribute('aria-hidden', 'true');
        groupTitle.textContent = activeGroupName;
        activeGroup.appendChild(groupTitle);
        list.appendChild(activeGroup);
      }

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'boo-more-item-btn';
      btn.dataset.toolId = it.id;
      btn.setAttribute('aria-label', it.title);
      btn.innerHTML = `
        <i class="ph-bold ${it.icon}"></i>
        <span class="boo-more-item-label">${it.title}</span>
        ${it.badge ? `<kbd class="boo-more-kbd">${it.badge}</kbd>` : ''}
      `;
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        it.action();
      });
      activeGroup.appendChild(btn);
    });

    const sep = document.createElement('div');
    sep.className = 'boo-more-menu-sep';
    list.appendChild(sep);

    // Catalog placeholder (Clock icon, unclickable / disabled)
    const clockBtn = document.createElement('button');
    clockBtn.type = 'button';
    clockBtn.className = 'boo-more-item-btn is-placeholder';
    clockBtn.disabled = true;
    clockBtn.title = 'Каталог инструментов (скоро)';
    clockBtn.innerHTML = `
      <i class="ph-bold ph-clock"></i>
      <span class="boo-more-item-label">Каталог инструментов</span>
      <span class="boo-more-soon-badge">скоро</span>
    `;
    list.appendChild(clockBtn);

    moreMenu.appendChild(list);
    document.body.appendChild(moreMenu);
  }

  function toggleMoreMenu(show) {
    if (!moreMenu || !toolbar) return;
    const isCurrentlyActive = moreMenu.classList.contains('active') && moreMenu.style.display !== 'none';
    const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
    if (isReadOnly && next) return;
    if (next) {
      toggleBrushMenu(false);
      toggleShapesMenu(false);
      toggleLaserMenu(false);
      toggleEraserMenu(false);
      togglePropPopover(false);
      toggleClearConfirm(false);
      updateMoreMenuUi();
      const moreBtn = document.getElementById('boo-tb-more');
      moreMenu.style.display = 'flex';
      moreMenu.classList.add('active');
      positionFlyoutNextTo(moreMenu, moreBtn);
    } else {
      moreMenu.style.display = 'none';
      moreMenu.classList.remove('active');
    }
  }

  function updateMoreMenuUi() {
    if (!moreMenu) return;
    const moreToolIds = ['connector', 'note', 'text', 'laser', 'eyedropper'];
    moreMenu.querySelectorAll('.boo-more-item-btn').forEach((btn) => {
      const tId = btn.dataset.toolId;
      if (!tId) return;
      if (tId === 'student_viewport') {
        const active = typeof window.isStudentViewportActive === 'function' ? window.isStudentViewportActive() : true;
        btn.classList.toggle('active', active);
        const kbd = btn.querySelector('.boo-more-kbd');
        if (kbd) {
          kbd.textContent = active ? 'ВКЛ' : 'ВЫКЛ';
          kbd.style.color = active ? '#4f46e5' : '';
          kbd.style.borderColor = active ? '#c7d2fe' : '';
          kbd.style.backgroundColor = active ? '#eef2ff' : '';
        }
      } else {
        btn.classList.toggle('active', tool === tId);
      }
    });
    const moreBtn = document.getElementById('boo-tb-more');
    if (moreBtn) {
      moreBtn.classList.toggle('active', moreToolIds.includes(tool));
    }
  }

  // --- LaTeX Formula Editor Modal ---

  function createMathModal() {
    mathModal = document.createElement('div');
    mathModal.className = 'boo-canvas-catalog-overlay boo-canvas-math-modal';
    mathModal.style.display = 'none';

    const modal = document.createElement('div');
    modal.className = 'boo-canvas-catalog-modal';
    modal.style.maxWidth = '540px';
    modal.innerHTML = `
      <div class="boo-catalog-header">
        <div class="boo-catalog-title"><i class="ph-bold ph-function"></i> Редактор математических формул (LaTeX)</div>
        <button type="button" class="boo-catalog-close" id="boo-math-close-btn">&times;</button>
      </div>
      <div style="padding: 16px 20px; display: flex; flex-direction: column; gap: 12px;">
        <div style="display: flex; gap: 5px; flex-wrap: wrap;">
          <button type="button" class="boo-cat-tab" data-snippet="\\frac{a}{b}">a/b (Дробь)</button>
          <button type="button" class="boo-cat-tab" data-snippet="x^{2}">x² (Степень)</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\sqrt{x}">√x (Корень)</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\sum_{i=1}^{n}">∑</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\lim_{x \\to \\infty}">lim</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\int_{a}^{b}">∫</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\land">∧ (И)</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\lor">∨ (ИЛИ)</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\neg">¬ (НЕ)</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\in">∈</button>
          <button type="button" class="boo-cat-tab" data-snippet="\\cup">∪</button>
        </div>
        <textarea id="boo-math-latex-input" maxlength="4000" style="width: 100%; height: 90px; padding: 10px; font-family: ui-monospace, monospace; font-size: 13px; border: 1px solid #cbd5e1; border-radius: 10px; outline: none;" placeholder="Введите формулу в формате LaTeX, например: x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}">x = \\frac{-b \\pm \\sqrt{D}}{2a}</textarea>
        <div id="boo-math-preview-render" style="min-height: 44px; padding: 10px; background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 10px; display: flex; align-items: center; justify-content: center; font-size: 16px;"></div>
        <div id="boo-math-input-status" class="boo-education-expression-status" role="status" aria-live="polite"></div>
        <div style="display: flex; justify-content: flex-end; gap: 8px;">
          <button type="button" class="boo-confirm-btn boo-confirm-cancel" id="boo-math-cancel-btn">Отмена</button>
          <button type="button" class="boo-confirm-btn boo-confirm-danger" id="boo-math-insert-btn">Вставить на доску</button>
        </div>
      </div>
    `;

    modal.querySelector('#boo-math-close-btn').addEventListener('click', () => closeMathModal());
    modal.querySelector('#boo-math-cancel-btn').addEventListener('click', () => closeMathModal());

    const input = modal.querySelector('#boo-math-latex-input');
    const preview = modal.querySelector('#boo-math-preview-render');
    const status = modal.querySelector('#boo-math-input-status');

    modal.querySelectorAll('[data-snippet]').forEach((b) => {
      b.addEventListener('click', () => {
        input.value += b.dataset.snippet;
        updateMathPreview();
      });
    });

    input.addEventListener('input', () => updateMathPreview());

    const insertBtn = modal.querySelector('#boo-math-insert-btn');
    insertBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      e.preventDefault();
      const latex = input.value.trim();
      if (!latex) {
        status.textContent = 'Введите формулу.';
        return;
      }
      if (latex.length > 4000) {
        status.textContent = 'Формула превышает лимит в 4000 символов.';
        return;
      }
      if (insertMathFormula(latex, editingMathObj?.id)) closeMathModal();
    });

    input.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        insertBtn.click();
      }
    });

    mathModal.appendChild(modal);
    document.body.appendChild(mathModal);

    function updateMathPreview() {
      const val = input.value.trim();
      status.textContent = val.length > 4000 ? 'Формула превышает лимит в 4000 символов.' : '';
      if (val.length > 4000) {
        preview.textContent = status.textContent;
        return;
      }
      if (window.katex && typeof window.katex.renderToString === 'function') {
        try {
          preview.innerHTML = window.katex.renderToString(val, { displayMode: true, throwOnError: false, trust: false, maxExpand: 1000, maxSize: 20 });
        } catch (e) {
          preview.textContent = val;
        }
      } else {
        preview.textContent = `$${val}$`;
        ensureKaTeXLoaded(updateMathPreview);
      }
    }
  }

  let editingMathObj = null;
  let katexLoadingPromise = null;

  function ensureKaTeXLoaded(callback) {
    if (window.katex && typeof window.katex.renderToString === 'function') {
      if (typeof callback === 'function') callback();
      return;
    }
    if (!katexLoadingPromise) {
      katexLoadingPromise = new Promise((resolve) => {
        if (!document.querySelector('link[href*="katex"]')) {
          const link = document.createElement('link');
          link.rel = 'stylesheet';
          link.href = '/static/katex/katex/katex.css';
          document.head.appendChild(link);
        }
        if (!window.katex) {
          const script = document.createElement('script');
          script.src = '/static/katex/katex/katex.js';
          script.onload = () => {
            resolve(true);
            syncDomWidgets();
          };
          script.onerror = () => resolve(false);
          document.head.appendChild(script);
        } else {
          resolve(true);
        }
      });
    }
    if (typeof callback === 'function') {
      katexLoadingPromise.then(() => {
        if (window.katex) callback();
      });
    }
  }

  function openMathModal(mathObj) {
    if (isReadOnly) return;
    editingMathObj = mathObj || null;
    const input = mathModal?.querySelector('#boo-math-latex-input');
    const insertBtn = mathModal?.querySelector('#boo-math-insert-btn');
    if (input) {
      input.value = mathObj ? (mathObj.latex || '') : 'x = \\frac{-b \\pm \\sqrt{D}}{2a}';
    }
    if (insertBtn) {
      insertBtn.textContent = mathObj ? 'Сохранить изменения' : 'Вставить на доску';
    }
    const preview = mathModal?.querySelector('#boo-math-preview-render');
    const status = mathModal?.querySelector('#boo-math-input-status');
    if (preview && input) {
      const updatePreview = () => {
        const val = input.value.trim();
        if (val.length > 4000) {
          preview.textContent = 'Формула превышает лимит в 4000 символов.';
          if (status) status.textContent = 'Формула превышает лимит в 4000 символов.';
          return;
        }
        if (status) status.textContent = '';
        if (window.katex && typeof window.katex.renderToString === 'function') {
          try {
            preview.innerHTML = window.katex.renderToString(val, { displayMode: true, throwOnError: false, trust: false, maxExpand: 1000, maxSize: 20 });
          } catch (_) { preview.textContent = val; }
        } else {
          preview.textContent = `$${val}$`;
          ensureKaTeXLoaded(updatePreview);
        }
      };
      updatePreview();
    }
    if (mathModal) {
      mathModal.style.display = 'flex';
      mathModal.classList.add('active');
    }
    setTimeout(() => {
      input?.focus();
      input?.select();
    }, 50);
  }

  function closeMathModal() {
    editingMathObj = null;
    if (mathModal) {
      mathModal.style.display = 'none';
      mathModal.classList.remove('active');
    }
  }

  function insertMathFormula(latex, existingId) {
    if (isReadOnly) return;
    latex = String(latex || '').trim();
    if (!latex || latex.length > 4000) return false;
    if (existingId) {
      const existing = strokes.find((s) => s.id === existingId);
      if (existing) {
        const before = cloneBoardHistoryStroke(existing);
        existing.latex = latex;
        existing.layoutBounds = null;
        redoStack = [];
        dirty = true;
        saveLocal();
        redraw();
        syncDomWidgets();
        updateSelectionBox();
        recordBoardHistoryMutation([before], [existing]);
        scheduleSave();
        realtimeSyncAdapter?.onStrokeCommit?.(existing);
        return true;
      }
    }

    const space = getActiveTaskContentRect();
    const origin = canvasDocumentOrigin();
    const width = canvas ? (canvas.width / Math.max(dpr, 1)) : (embeddedTarget ? embeddedTarget.clientWidth : window.innerWidth);
    const height = canvas ? (canvas.height / Math.max(dpr, 1)) : (embeddedTarget ? embeddedTarget.clientHeight : window.innerHeight);

    const centerEv = {
      pageX: origin.left + width / 2,
      pageY: origin.top + height / 2,
      clientX: origin.left - window.scrollX + width / 2,
      clientY: origin.top - window.scrollY + height / 2,
    };
    const p1 = pointForEvent(centerEv, space);
    const mathW = 200 / Math.max(viewScale, 0.1);
    const mathH = 60 / Math.max(viewScale, 0.1);
    const startX = p1.x - mathW / 2;
    const startY = p1.y - mathH / 2;
    const pt1 = {
      x: startX,
      y: startY,
    };
    if (space) {
      pt1.rx = (startX - space.left) / Math.max(space.width, 1);
      pt1.ry = (startY - space.top) / Math.max(space.height, 1);
    }
    const pt2 = {
      x: startX + mathW,
      y: startY + mathH,
    };
    if (space) {
      pt2.rx = (startX + mathW - space.left) / Math.max(space.width, 1);
      pt2.ry = (startY + mathH - space.top) / Math.max(space.height, 1);
    }

    const mathObj = {
      id: generateId('math'),
      page_id: currentPageId,
      type: 'math',
      layoutBounds: null,
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      latex,
      fontSize: 22,
      color: '#0f172a',
      points: [pt1, pt2],
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
    };

    redoStack = [];
    strokes.push(mathObj);
    const curPage = getActivePage();
    if (curPage) {
      curPage.strokes = strokes;
    }
    selectedIds.clear();
    selectedIds.add(mathObj.id);
    setTool('select');
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    recordBoardHistoryMutation([], [mathObj]);
    scheduleSave();
    realtimeSyncAdapter?.onStrokeCommit?.(mathObj);
    return true;
  }

  // --- Export Modal (PNG, SVG, PDF, JSON) ---

  function createExportModal() {
    exportModal = document.createElement('div');
    exportModal.className = 'boo-canvas-catalog-overlay';
    exportModal.style.display = 'none';

    const modal = document.createElement('div');
    modal.className = 'boo-canvas-export-modal';
    modal.innerHTML = `
      <div style="display: flex; align-items: center; justify-content: space-between;">
        <strong style="font-size: 15px; color: #0f172a;"><i class="ph-bold ph-export"></i> Экспорт доски BooStudy</strong>
        <button type="button" class="boo-catalog-close" id="boo-export-close-btn">&times;</button>
      </div>
      <p style="font-size: 12px; color: #64748b; margin: 0;">Выберите формат для сохранения конспекта или решения:</p>
      <div class="boo-export-options">
        <button type="button" class="boo-export-btn" id="boo-exp-png"><i class="ph-bold ph-file-png"></i> <span>Изображение PNG</span></button>
        <button type="button" class="boo-export-btn" id="boo-exp-svg"><i class="ph-bold ph-file-svg"></i> <span>Векторный SVG</span></button>
        <button type="button" class="boo-export-btn" id="boo-exp-pdf"><i class="ph-bold ph-file-pdf"></i> <span>Документ PDF</span></button>
        <button type="button" class="boo-export-btn" id="boo-exp-json"><i class="ph-bold ph-file-code"></i> <span>Файл проекта BooStudy (.json)</span></button>
      </div>
    `;

    modal.querySelector('#boo-export-close-btn').addEventListener('click', () => closeExportModal());
    modal.querySelector('#boo-exp-png').addEventListener('click', () => { exportPNG(); closeExportModal(); });
    modal.querySelector('#boo-exp-svg').addEventListener('click', () => { exportSVG(); closeExportModal(); });
    modal.querySelector('#boo-exp-pdf').addEventListener('click', () => { exportPDF(); closeExportModal(); });
    modal.querySelector('#boo-exp-json').addEventListener('click', () => { exportJSON(); closeExportModal(); });

    exportModal.appendChild(modal);
    document.body.appendChild(exportModal);
  }

  function openExportModal() {
    if (exportModal) {
      exportModal.style.display = 'flex';
      exportModal.classList.add('active');
    }
  }

  function closeExportModal() {
    if (exportModal) {
      exportModal.style.display = 'none';
      exportModal.classList.remove('active');
    }
  }

  function exportPNG() {
    if (!canvas) return;
    const link = document.createElement('a');
    link.download = `boostudy_whiteboard_${Date.now()}.png`;
    link.href = canvas.toDataURL('image/png');
    link.click();
  }

  function exportSVG() {
    let svgContent = `<svg xmlns="http://www.w3.org/2000/svg" width="${canvas.width}" height="${canvas.height}">\n`;
    svgContent += `<rect width="100%" height="100%" fill="#ffffff" />\n`;
    strokes.forEach((s) => {
      if (s.points && s.points.length > 1) {
        const d = s.points.map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
        svgContent += `<path d="${d}" stroke="${s.color || '#000'}" stroke-width="${s.width || 3}" fill="none" stroke-linecap="round" />\n`;
      }
    });
    svgContent += `</svg>`;
    const blob = new Blob([svgContent], { type: 'image/svg+xml' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.download = `boostudy_whiteboard_${Date.now()}.svg`;
    link.href = url;
    link.click();
    URL.revokeObjectURL(url);
  }

  function exportPDF() {
    window.print();
  }

  function exportJSON() {
    const data = {
      version: 2,
      pages,
      currentPageId,
      strokes,
      createdAt: new Date().toISOString(),
    };
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.download = `boostudy_board_${Date.now()}.json`;
    link.href = url;
    link.click();
    URL.revokeObjectURL(url);
  }

  // --- Laser Pointer Animation Loop & Rendering (ALWAYS Topmost) ---

  function drawLaserTop() {
    if (!laserCtx || !laserCanvas) return;

    if (embeddedTarget) {
      const arena = embeddedTarget.closest('#trainer-arena-view');
      if (arena && laserCanvas.parentElement !== arena) {
        arena.appendChild(laserCanvas);
        laserCanvas.style.position = 'absolute';
        laserCanvas.style.zIndex = '999999';
        laserCanvas.style.pointerEvents = 'none';
      }
      if (arena) {
        const metrics = getCanvasViewportMetrics();
        const aRect = arena.getBoundingClientRect();
        laserCanvas.style.left = `${metrics.clientLeft - aRect.left}px`;
        laserCanvas.style.top = `${metrics.clientTop - aRect.top}px`;
      }
    }

    if (canvas && (laserCanvas.width !== canvas.width || laserCanvas.height !== canvas.height)) {
      laserCanvas.width = canvas.width;
      laserCanvas.height = canvas.height;
      laserCanvas.style.width = canvas.style.width;
      laserCanvas.style.height = canvas.style.height;
    }

    const hasTrail = laserTrail.length > 0 || remoteLaserTrails.size > 0;

    if (!hasTrail) {
      if (!laserCleared) {
        laserCtx.setTransform(1, 0, 0, 1, 0, 0);
        laserCtx.clearRect(0, 0, laserCanvas.width, laserCanvas.height);
        laserCleared = true;
      }
      return;
    }

    laserCleared = false;
    laserCtx.setTransform(1, 0, 0, 1, 0, 0);
    laserCtx.clearRect(0, 0, laserCanvas.width, laserCanvas.height);

    laserCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    laserCtx.lineCap = 'round';
    laserCtx.lineJoin = 'round';

    let offsetX = 0;
    let offsetY = 0;
    if (laserCanvas.parentElement && laserCanvas.parentElement.id === 'lesson-os-top-laser-layer') {
      const topRect = laserCanvas.parentElement.getBoundingClientRect();
      const metrics = getCanvasViewportMetrics();
      offsetX = metrics.clientLeft - topRect.left;
      offsetY = metrics.clientTop - topRect.top;
    }

    const now = Date.now();
    const lColor = laserColor || '#ef4444';
    const baseWidth = Math.max(3, laserWidth || 6);

    if (laserTrail.length > 1) {
      // Project all points in laserTrail to current screen space for rendering
      // This guarantees the laser trail stays firmly pinned to world coordinates during pan/zoom!
      const projectedTrail = laserTrail.map((p) => {
        if (p.wx !== undefined && p.wy !== undefined && typeof pointToScreen === 'function') {
          const s = pointToScreen({ x: p.wx, y: p.wy });
          return { x: s.x, y: s.y, t: p.t, isStart: p.isStart, wx: p.wx, wy: p.wy };
        }
        return p;
      });

      // Group points into continuous segments by isStart
      const segments = [];
      let currentSeg = [];
      for (let i = 0; i < projectedTrail.length; i++) {
        const pt = projectedTrail[i];
        if (pt.isStart && currentSeg.length > 0) {
          segments.push(currentSeg);
          currentSeg = [];
        }
        currentSeg.push(pt);
      }
      if (currentSeg.length > 0) segments.push(currentSeg);

      // Pre-chunk segments into batches of ~8 points with 1 overlapping point
      // to eliminate per-point stroke() calls while preserving smooth opacity fade
      const segmentBatches = segments.map((seg) => {
        if (seg.length < 2) return [];
        const chunkSize = 8;
        const chunks = [];
        for (let i = 0; i < seg.length; i += (chunkSize - 1)) {
          const chunk = seg.slice(i, i + chunkSize);
          if (chunk.length >= 2) {
            const avgAge = chunk.reduce((sum, p) => sum + (now - p.t), 0) / chunk.length;
            if (avgAge < 1200) {
              const alpha = Math.max(0.04, 1 - avgAge / 1200);
              chunks.push({ points: chunk, alpha });
            }
          }
          if (i + chunkSize >= seg.length) break;
        }
        return chunks;
      });

      // Pass 1: Outer smooth glowing neon bloom (Centripetal Catmull-Rom spline)
      laserCtx.save();
      laserCtx.shadowColor = lColor;
      laserCtx.shadowBlur = Math.min(8, Math.round(baseWidth * 1.1));
      segmentBatches.forEach((chunks) => {
        chunks.forEach(({ points, alpha }) => {
          laserCtx.beginPath();
          laserCtx.strokeStyle = hexToRgba(lColor, alpha * 0.78);
          laserCtx.lineWidth = Math.max(2.5, baseWidth * 1.55 * alpha);
          drawSmoothSpline(laserCtx, points, offsetX, offsetY);
          laserCtx.stroke();
        });
      });
      laserCtx.restore();

      // Pass 2: Inner white-hot smooth core
      laserCtx.save();
      laserCtx.shadowColor = '#ffffff';
      laserCtx.shadowBlur = 2;
      segmentBatches.forEach((chunks) => {
        chunks.forEach(({ points, alpha }) => {
          laserCtx.beginPath();
          laserCtx.strokeStyle = `rgba(255, 255, 255, ${alpha * 0.95})`;
          laserCtx.lineWidth = Math.max(1.2, baseWidth * 0.45 * alpha);
          drawSmoothSpline(laserCtx, points, offsetX, offsetY);
          laserCtx.stroke();
        });
      });
      laserCtx.restore();
    }

    // Pass 3: Glowing laser head dot at current dragging tip
    if (laserTrail.length > 0) {
      const lastRaw = laserTrail[laserTrail.length - 1];
      const tip = (lastRaw.wx !== undefined && lastRaw.wy !== undefined && typeof pointToScreen === 'function')
        ? pointToScreen({ x: lastRaw.wx, y: lastRaw.wy })
        : lastRaw;
      laserCtx.save();
      laserCtx.beginPath();
      laserCtx.arc(tip.x + offsetX, tip.y + offsetY, baseWidth * 0.95, 0, Math.PI * 2);
      laserCtx.fillStyle = '#ffffff';
      laserCtx.shadowColor = lColor;
      laserCtx.shadowBlur = Math.min(10, Math.round(baseWidth * 1.3));
      laserCtx.fill();
      laserCtx.restore();
    }

    remoteLaserTrails.forEach((entry) => {
      if (entry.pageId === currentPageId) {
        drawRemoteLaserTrajectory(entry, now, offsetX, offsetY);
      }
    });
  }

  function drawRemoteLaserTrajectory(entry, now, offsetX, offsetY) {
    const points = entry.points || [];
    if (!points.length) return;
    const color = entry.color || '#ef4444';
    const width = Math.max(3, Number(entry.width) || 6);
    const projected = points.map((point) => {
      if (point.wx !== undefined && point.wy !== undefined && typeof pointToScreen === 'function') {
        const screenPoint = pointToScreen({ x: point.wx, y: point.wy });
        return { ...point, x: screenPoint.x, y: screenPoint.y };
      }
      return point;
    });
    const segments = [];
    let segment = [];
    projected.forEach((point) => {
      if (point.isStart && segment.length) {
        segments.push(segment);
        segment = [];
      }
      segment.push(point);
    });
    if (segment.length) segments.push(segment);
    segments.forEach((path) => {
      if (path.length < 2) return;
      const age = Math.max(0, now - path[path.length - 1].t);
      const alpha = Math.max(0.04, 1 - age / 1200);
      if (age >= 1200) return;
      laserCtx.save();
      laserCtx.lineCap = 'round';
      laserCtx.lineJoin = 'round';
      laserCtx.shadowColor = color;
      laserCtx.shadowBlur = Math.min(8, Math.round(width * 1.1));
      laserCtx.beginPath();
      laserCtx.strokeStyle = hexToRgba(color, alpha * 0.78);
      laserCtx.lineWidth = Math.max(2.5, width * 1.55 * alpha);
      drawSmoothSpline(laserCtx, path, offsetX, offsetY);
      laserCtx.stroke();
      laserCtx.shadowColor = '#ffffff';
      laserCtx.shadowBlur = 2;
      laserCtx.beginPath();
      laserCtx.strokeStyle = `rgba(255, 255, 255, ${alpha * 0.95})`;
      laserCtx.lineWidth = Math.max(1.2, width * 0.45 * alpha);
      drawSmoothSpline(laserCtx, path, offsetX, offsetY);
      laserCtx.stroke();
      const rawTip = path[path.length - 1];
      laserCtx.beginPath();
      laserCtx.arc(rawTip.x + offsetX, rawTip.y + offsetY, width * 0.95, 0, Math.PI * 2);
      laserCtx.fillStyle = '#ffffff';
      laserCtx.shadowColor = color;
      laserCtx.shadowBlur = Math.min(10, Math.round(width * 1.3));
      laserCtx.fill();
      laserCtx.restore();
    });
  }

  // Mathematically exact Centripetal Catmull-Rom Spline (alpha = 0.5)
  // Guarantees zero cusps, zero loops, and zero self-intersections on acute corners!
  function drawSmoothSpline(c, pts, offX = 0, offY = 0) {
    if (!pts || pts.length < 2) return;
    if (pts.length === 2) {
      c.moveTo(pts[0].x + offX, pts[0].y + offY);
      c.lineTo(pts[1].x + offX, pts[1].y + offY);
      return;
    }

    c.moveTo(pts[0].x + offX, pts[0].y + offY);
    const alpha = 0.5; // Centripetal parameter

    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = i > 0 ? pts[i - 1] : { x: 2 * pts[0].x - pts[1].x, y: 2 * pts[0].y - pts[1].y };
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = (i + 2 < pts.length) ? pts[i + 2] : { x: 2 * pts[pts.length - 1].x - pts[pts.length - 2].x, y: 2 * pts[pts.length - 1].y - pts[pts.length - 2].y };

      const d01 = Math.max(0.0001, Math.pow(Math.hypot(p1.x - p0.x, p1.y - p0.y), alpha));
      const d12 = Math.max(0.0001, Math.pow(Math.hypot(p2.x - p1.x, p2.y - p1.y), alpha));
      const d23 = Math.max(0.0001, Math.pow(Math.hypot(p3.x - p2.x, p3.y - p2.y), alpha));

      const d01_d12 = d01 + d12;
      const d12_d23 = d12 + d23;

      const c1x = (p1.x * (2 * d01 * d01 + 3 * d01 * d12 + d12 * d12) + p2.x * (d01 * d01) - p0.x * (d12 * d12)) / (3 * d01 * d01_d12);
      const c1y = (p1.y * (2 * d01 * d01 + 3 * d01 * d12 + d12 * d12) + p2.y * (d01 * d01) - p0.y * (d12 * d12)) / (3 * d01 * d01_d12);

      const c2x = (p2.x * (2 * d23 * d23 + 3 * d23 * d12 + d12 * d12) + p1.x * (d23 * d23) - p3.x * (d12 * d12)) / (3 * d23 * d12_d23);
      const c2y = (p2.y * (2 * d23 * d23 + 3 * d23 * d12 + d12 * d12) + p1.y * (d23 * d23) - p3.y * (d12 * d12)) / (3 * d23 * d12_d23);

      c.bezierCurveTo(c1x + offX, c1y + offY, c2x + offX, c2y + offY, p2.x + offX, p2.y + offY);
    }
  }

  function startLaserLoop() {
    if (laserAnimFrame) return;
    function loop() {
      const now = Date.now();
      laserTrail = laserTrail.filter((point) => now - point.t < 1200);
      remoteLaserTrails.forEach((entry, key) => {
        entry.points = entry.points.filter((point) => now - point.t < 1200);
        if (!entry.points.length) remoteLaserTrails.delete(key);
      });
      if (laserTrail.length > 0 || remoteLaserTrails.size > 0) {
        drawLaserTop();
      } else if (!laserCleared) {
        drawLaserTop();
      }
      laserAnimFrame = requestAnimationFrame(loop);
    }
    laserAnimFrame = requestAnimationFrame(loop);
  }

  // --- Rendering Engine ---

  function hexToRgba(hex, alpha = 1) {
    if (!hex || typeof hex !== 'string') return `rgba(239, 68, 68, ${alpha})`;
    if (!hex.startsWith('#')) return hex;
    const h = hex.replace('#', '');
    const r = parseInt(h.length === 3 ? h[0] + h[0] : h.substring(0, 2), 16) || 0;
    const g = parseInt(h.length === 3 ? h[1] + h[1] : h.substring(2, 4), 16) || 0;
    const b = parseInt(h.length === 3 ? h[2] + h[2] : h.substring(4, 6), 16) || 0;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  let lastBgTransformKey = '';
  function syncCanvasBackgroundTransform() {
    if (!overlay) return;
    const curPage = getActivePage();
    const bgType = curPage.background || 'dots';
    if (bgType === 'plain') {
      if (lastBgTransformKey !== 'plain') {
        overlay.style.backgroundPosition = '';
        overlay.style.backgroundSize = '';
        lastBgTransformKey = 'plain';
      }
      return;
    }
    const baseSize = (bgType === 'ruled') ? 28 : (bgType === 'millimeter' || bgType === 'coord' ? 40 : 24);
    const curSize = baseSize * viewScale;
    const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
    const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
    const originX = width / 2 - (width / 2) * viewScale + viewOffsetX;
    const originY = height / 2 - (height / 2) * viewScale + viewOffsetY;
    const posX = ((originX % curSize) + curSize) % curSize;
    const posY = ((originY % curSize) + curSize) % curSize;
    const key = `${bgType}_${posX.toFixed(1)}_${posY.toFixed(1)}_${curSize.toFixed(1)}`;
    if (key === lastBgTransformKey) return;
    lastBgTransformKey = key;
    overlay.style.backgroundPosition = `${posX}px ${posY}px`;
    overlay.style.backgroundSize = (bgType === 'ruled') ? `100% ${curSize}px` : `${curSize}px ${curSize}px`;
  }



  function redraw() {
    if (!ctx) return;
    syncCanvasBackgroundTransform();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    const activeRect = getActiveTaskContentRect();
    materializeImageAttachments(activeRect);

    // 1. Draw strokes & shapes on canvas with robust spatial viewport culling
    const vp = typeof getViewportWorldBounds === 'function' ? getViewportWorldBounds() : null;
    const vpPad = Math.max(120, 200 / Math.max(viewScale, 0.1));
    const vpMinX = vp ? vp.worldX - vpPad : -Infinity;
    const vpMinY = vp ? vp.worldY - vpPad : -Infinity;
    const vpMaxX = vp ? vp.worldX + vp.worldW + vpPad : Infinity;
    const vpMaxY = vp ? vp.worldY + vp.worldH + vpPad : Infinity;

    let renderedCount = 0;
    let culledCount = 0;
    const cullingActive = (window.BooCanvasOverlay?.__debugCullingEnabled !== false);
    const eraserMasksByTargetId = new Map();
    strokes.forEach((stroke) => {
      const targetId = String(stroke.target_id || '');
      if (!isEraserMask(stroke) || !targetId) return;
      if (!eraserMasksByTargetId.has(targetId)) eraserMasksByTargetId.set(targetId, []);
      eraserMasksByTargetId.get(targetId).push(stroke);
    });

    strokes.forEach((s) => {
      if (isEraserMask(s) && s.target_id) return;
      if (s.layer === 'teacher' && !showTeacherLayer) return;
      if (s.type === 'note' || s.type === 'widget' || s.type === 'math' || s.type === 'stamp') return;

      if (cullingActive && vp && s.points && s.points.length > 0 && !s.space) {
        if (!s._bounds) {
          let bMinX = Infinity, bMinY = Infinity, bMaxX = -Infinity, bMaxY = -Infinity;
          if (s.type === 'image' && s.points.length >= 2) {
            const rect = getRotatedRectGeometry(s.points[0], s.points[1], s.rotation);
            const cosine = Math.abs(Math.cos(rect.rotation));
            const sine = Math.abs(Math.sin(rect.rotation));
            const width = rect.width * cosine + rect.height * sine;
            const height = rect.width * sine + rect.height * cosine;
            bMinX = rect.centerX - width / 2;
            bMaxX = rect.centerX + width / 2;
            bMinY = rect.centerY - height / 2;
            bMaxY = rect.centerY + height / 2;
          } else {
            for (let i = 0; i < s.points.length; i++) {
              const px = s.points[i].x, py = s.points[i].y;
              if (px < bMinX) bMinX = px;
              if (px > bMaxX) bMaxX = px;
              if (py < bMinY) bMinY = py;
              if (py > bMaxY) bMaxY = py;
            }
          }
          if (s.type === 'text') {
            const textLen = (s.text ? String(s.text).length : 5);
            const fSize = Number(s.fontSize) || 20;
            bMaxX += Math.max(300, textLen * (fSize * 0.7));
            bMaxY += Math.max(40, fSize * 2.5);
          }
          const strokeMargin = Math.max(24, ((Number(s.width) || Number(s.size) || 3) * 2));
          s._bounds = [bMinX - strokeMargin, bMinY - strokeMargin, bMaxX + strokeMargin, bMaxY + strokeMargin];
        }
        if (s._bounds[2] < vpMinX || s._bounds[0] > vpMaxX || s._bounds[3] < vpMinY || s._bounds[1] > vpMaxY) {
          culledCount++;
          return; // Skip rendering offscreen stroke to sustain 60 FPS
        }
      }

      renderedCount++;
      const eraserMasks = eraserMasksByTargetId.get(String(s.id || '')) || [];
      if (eraserMasks.length) {
        drawStrokeWithEraserMasks(s, activeRect, eraserMasks);
      } else if (s.layer === 'teacher') {
        ctx.save();
        ctx.shadowColor = '#f59e0b';
        ctx.shadowBlur = 14;
        drawStroke(s, activeRect);
        ctx.restore();
      } else {
        drawStroke(s, activeRect);
      }
    });

    drawImageAttachmentRelations(activeRect);

    lastCullingStats = {
      total: strokes.length,
      rendered: renderedCount,
      culled: culledCount,
      cullingActive,
    };

    if (remoteLiveStrokes.size > 0) {
      remoteLiveStrokes.forEach((s) => {
        if (remoteLiveStrokeDedicatedPreview.has(s)) return;
        if (s.layer === 'teacher' && !showTeacherLayer) return;
        if (s.page_id && s.page_id !== currentPageId) return;
        if (strokes.some((existing) => existing.id === s.id)) return;
        if (isEraserMask(s) && s.target_id) return;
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

    // 4. Synchronize DOM sticky notes and interactive widgets
    syncDomWidgets(activeRect);
    updateMinimap();
    window.renderStudentViewportIndicators?.();
    updateRemoteRoomCursorPositions();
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

  function drawImageAnnotation(ctx, annotationText, width, height) {
    const text = typeof annotationText === 'string' ? annotationText.slice(0, 240).trim() : '';
    if (!text || !Number.isFinite(width) || !Number.isFinite(height) || width < 24 || height < 20) return;

    const padding = Math.max(2, Math.min(8, width * 0.02, height * 0.05));
    const availableWidth = Math.max(1, width - padding * 2);
    const textWidth = Math.max(1, availableWidth - padding * 2);
    const fontSize = Math.max(8, Math.min(16, height * 0.14, width * 0.055));
    const lineHeight = fontSize * 1.25;
    const maxLines = Math.max(1, Math.min(6, Math.floor((height - padding * 2) / lineHeight)));
    ctx.save();
    ctx.font = `500 ${fontSize}px system-ui, sans-serif`;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';

    const lines = [];
    let line = '';
    let truncated = false;
    const words = text.split(/\s+/);
    for (let wordIndex = 0; wordIndex < words.length; wordIndex += 1) {
      let word = words[wordIndex];
      const candidate = line ? `${line} ${word}` : word;
      if (ctx.measureText(candidate).width <= textWidth) {
        line = candidate;
        continue;
      }
      if (line) {
        lines.push(line);
        line = '';
        if (lines.length >= maxLines) {
          truncated = true;
          break;
        }
      }
      while (word && ctx.measureText(word).width > textWidth) {
        let chunk = '';
        let consumed = 0;
        for (const character of word) {
          if (chunk && ctx.measureText(chunk + character).width > textWidth) break;
          chunk += character;
          consumed += character.length;
        }
        if (!chunk) break;
        lines.push(chunk);
        word = word.slice(consumed);
        if (lines.length >= maxLines) {
          truncated = Boolean(word) || wordIndex < words.length - 1;
          break;
        }
      }
      if (truncated) break;
      line = word;
    }
    if (line && lines.length < maxLines) lines.push(line);
    else if (line) truncated = true;
    if (!lines.length) {
      ctx.restore();
      return;
    }
    if (truncated) {
      let lastLine = lines[lines.length - 1].replace(/\s+$/, '');
      while (lastLine && ctx.measureText(`${lastLine}…`).width > textWidth) {
        lastLine = lastLine.slice(0, -1);
      }
      lines[lines.length - 1] = `${lastLine}…`;
    }

    const boxHeight = lines.length * lineHeight + padding * 2;
    const boxX = -width / 2 + padding;
    const boxY = height / 2 - padding - boxHeight;
    ctx.fillStyle = 'rgba(15, 23, 42, 0.82)';
    ctx.fillRect(boxX, boxY, width - padding * 2, boxHeight);
    ctx.fillStyle = '#ffffff';
    lines.forEach((value, index) => {
      ctx.fillText(value, boxX + padding, boxY + padding + index * lineHeight, textWidth);
    });
    ctx.restore();
  }

  function drawStroke(s, activeRect) {
    if (!s.points || s.points.length < 1) return;
    const screenPoints = s.type === 'connector'
      ? getConnectorScreenPoints(s, activeRect)
      : s.points.map((p) => ({ ...pointToScreen(p, s, activeRect), p: p.p, t: p.t }));

    ctx.save();

    // Line Styles: Solid, Dashed, Dotted
    if (s.style === 'dashed') ctx.setLineDash([8, 6]);
    else if (s.style === 'dotted') ctx.setLineDash([2, 4]);
    else ctx.setLineDash([]);

    // Eraser Stroke
    if (isEraserMask(s)) {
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
      const imageRect = getRotatedImageScreenRect(s, activeRect);
      if (imageRect) {
        ctx.translate(imageRect.centerX, imageRect.centerY);
        ctx.rotate(imageRect.rotation);
        ctx.globalAlpha = Number.isFinite(s.opacity) ? Math.min(1, Math.max(0, s.opacity)) : 1;
        const cached = getCanvasImage(s.src);
        if (cached instanceof HTMLImageElement && cached.complete && cached.naturalWidth > 0) {
          try {
            const crop = getSafeImageCrop(s.crop);
            const sourceX = crop.x * cached.naturalWidth;
            const sourceY = crop.y * cached.naturalHeight;
            const sourceWidth = crop.width * cached.naturalWidth;
            const sourceHeight = crop.height * cached.naturalHeight;
            ctx.drawImage(cached, sourceX, sourceY, sourceWidth, sourceHeight,
              -imageRect.width / 2, -imageRect.height / 2, imageRect.width, imageRect.height);
          } catch (_) {}
        }
        drawImageAnnotation(ctx, s.annotationText, imageRect.width, imageRect.height);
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

      if (s.role === 'frame') {
        const headerHeight = Math.min(h, Math.max(18 * viewScale, 26 * viewScale));
        ctx.save();
        ctx.globalAlpha = Number.isFinite(s.opacity) ? Math.min(1, Math.max(0, s.opacity)) : 1;
        ctx.fillStyle = '#e0e7ff';
        ctx.fillRect(x, y, w, headerHeight);
        ctx.fillStyle = s.color || '#3730a3';
        ctx.font = `600 ${Math.max(10, 14 * viewScale)}px system-ui, sans-serif`;
        ctx.textBaseline = 'middle';
        ctx.fillText(String(s.frameTitle || 'Фрейм'), x + 7 * viewScale, y + headerHeight / 2, Math.max(0, w - 14 * viewScale));
        ctx.restore();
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

  function drawStrokeWithEraserMasks(stroke, activeRect, masks) {
    const objectBounds = getStrokeScreenBounds(stroke, activeRect);
    const maskBounds = masks.map((mask) => getStrokeScreenBounds(mask, activeRect)).filter(Boolean);
    if (!objectBounds || !maskBounds.length) {
      drawStroke(stroke, activeRect);
      return;
    }

    const bounds = [objectBounds, ...maskBounds];
    const margin = 8;
    const viewportWidth = canvas.width / dpr;
    const viewportHeight = canvas.height / dpr;
    const left = Math.max(0, Math.floor(Math.min(...bounds.map((rect) => rect.x)) - margin));
    const top = Math.max(0, Math.floor(Math.min(...bounds.map((rect) => rect.y)) - margin));
    const right = Math.min(viewportWidth, Math.ceil(Math.max(...bounds.map((rect) => rect.x + rect.width)) + margin));
    const bottom = Math.min(viewportHeight, Math.ceil(Math.max(...bounds.map((rect) => rect.y + rect.height)) + margin));
    const width = right - left;
    const height = bottom - top;
    if (width <= 0 || height <= 0) return;

    const isolatedCanvas = document.createElement('canvas');
    isolatedCanvas.width = Math.max(1, Math.ceil(width * dpr));
    isolatedCanvas.height = Math.max(1, Math.ceil(height * dpr));
    const isolatedContext = isolatedCanvas.getContext('2d');
    if (!isolatedContext) return;

    const mainContext = ctx;
    try {
      ctx = isolatedContext;
      ctx.setTransform(dpr, 0, 0, dpr, -left * dpr, -top * dpr);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (stroke.layer === 'teacher') {
        ctx.save();
        ctx.shadowColor = '#f59e0b';
        ctx.shadowBlur = 14;
        drawStroke(stroke, activeRect);
        ctx.restore();
      } else {
        drawStroke(stroke, activeRect);
      }
      masks.forEach((mask) => drawStroke(mask, activeRect));
    } finally {
      ctx = mainContext;
    }
    mainContext.drawImage(isolatedCanvas, left, top, width, height);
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

  function getPointerPressure(event) {
    const pointerType = String(event?.pointerType || 'mouse');
    if (pointerType !== 'pen' && pointerType !== 'touch') return 0.5;
    const pressure = Number(event?.pressure);
    if (!Number.isFinite(pressure) || pressure <= 0) return 0.5;
    return Math.max(0.05, Math.min(1, pressure));
  }

  function pointPressure(point) {
    const pressure = Number(point?.p);
    return Number.isFinite(pressure) && pressure > 0 ? Math.max(0.05, Math.min(1, pressure)) : 0.5;
  }

  function pressureWidthScale(pressure) {
    return 0.35 + pointPressure({ p: pressure }) * 1.3;
  }

  function drawPressureSensitivePolyline(c, points, baseWidth, minimumWidth = 0.75) {
    if (!points?.length) return;
    const savedFillStyle = c.fillStyle;
    c.fillStyle = c.strokeStyle;
    if (points.length === 1) {
      const width = Math.max(minimumWidth, baseWidth * pressureWidthScale(pointPressure(points[0])));
      c.beginPath();
      c.arc(points[0].x, points[0].y, width / 2, 0, Math.PI * 2);
      c.fill();
      c.fillStyle = savedFillStyle;
      return;
    }

    const segmentWidth = (index) => {
      const pressure = (pointPressure(points[index - 1]) + pointPressure(points[index])) / 2;
      return Math.max(minimumWidth, baseWidth * pressureWidthScale(pressure));
    };
    const widthKey = (index) => Math.max(minimumWidth, Math.round(segmentWidth(index) * 2) / 2);
    const initialWidthKey = widthKey(1);
    let uniformWidth = true;
    for (let index = 2; index < points.length; index += 1) {
      if (widthKey(index) !== initialWidthKey) {
        uniformWidth = false;
        break;
      }
    }
    if (uniformWidth) {
      c.lineWidth = initialWidthKey;
      c.beginPath();
      points.forEach((point, index) => {
        if (index === 0) c.moveTo(point.x, point.y);
        else {
          const previous = points[index - 1];
          c.quadraticCurveTo(previous.x, previous.y, (previous.x + point.x) / 2, (previous.y + point.y) / 2);
        }
      });
      c.lineTo(points[points.length - 1].x, points[points.length - 1].y);
      c.stroke();
      c.fillStyle = savedFillStyle;
      return;
    }

    const widthBuckets = new Map();
    for (let index = 1; index < points.length; index += 1) {
      const start = points[index - 1];
      const end = points[index];
      const bucketWidth = widthKey(index);
      if (!widthBuckets.has(bucketWidth)) widthBuckets.set(bucketWidth, []);
      widthBuckets.get(bucketWidth).push({ start, end });
    }
    widthBuckets.forEach((segments, lineWidth) => {
      c.lineWidth = lineWidth;
      c.beginPath();
      segments.forEach(({ start, end }) => {
        c.moveTo(start.x, start.y);
        c.lineTo(end.x, end.y);
      });
      c.stroke();
    });
    c.fillStyle = savedFillStyle;
  }

  function drawFountainPenStroke(c, points, s, scale) {
    if (!points || points.length < 1) return;
    const baseW = Math.max(2, (s.width || 4) * scale);
    const color = s.color || '#0f172a';
    c.fillStyle = color;
    c.globalAlpha = s.opacity || 0.95;

    if (points.length === 1) {
      c.beginPath();
      c.arc(points[0].x, points[0].y, baseW * pressureWidthScale(pointPressure(points[0])) * 0.4, 0, Math.PI * 2);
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
      const pressure = (pointPressure(p1) + pointPressure(p2)) / 2;
      const w = baseW * factor * pressureWidthScale(pressure);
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

  function drawBallpointStroke(c, points, s, scale) {
    if (!points || points.length < 1) return;
    c.strokeStyle = s.color || '#0f172a';
    const baseWidth = Math.max(1, (s.width || 2) * scale);
    c.lineCap = 'round';
    c.lineJoin = 'round';
    c.globalAlpha = s.opacity || 0.95;

    drawPressureSensitivePolyline(c, points, baseWidth, 0.65);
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
      c.arc(points[0].x, points[0].y, w * pressureWidthScale(pointPressure(points[0])) * 0.6, 0, Math.PI * 2);
      c.fill();
      return;
    }

    // 1. Organic graphite line with slight texture jitter
    c.globalAlpha = (s.opacity || 0.72) * 0.75;
    const jitteredPoints = points.map((p, i) => {
      const jx = Math.sin(i * 12.9898 + p.x * 0.05) * 0.35 * scale;
      const jy = Math.cos(i * 78.233 + p.y * 0.05) * 0.35 * scale;
      return { ...p, x: p.x + jx, y: p.y + jy };
    });
    drawPressureSensitivePolyline(c, jitteredPoints, w, 0.7);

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
        const pressure = pointPressure({ p: pointPressure(p1) + (pointPressure(p2) - pointPressure(p1)) * t });
        const grainR = Math.max(0.4, (w * pressureWidthScale(pressure) * 0.3) * (0.6 + Math.abs(rnd1)));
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
      c.arc(points[0].x, points[0].y, baseW * pressureWidthScale(pointPressure(points[0])) / 2, 0, Math.PI * 2);
      c.fill();
      return;
    }

    const bristleOffsets = [-0.3, 0, 0.3];
    const bristleAlphas = [0.22, 0.35, 0.22];

    bristleOffsets.forEach((bOff, bIdx) => {
      c.strokeStyle = color;
      c.globalAlpha = (s.opacity || 0.6) * bristleAlphas[bIdx];
      const shiftedPoints = points.map((p, i) => {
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
        return { ...p, x: bx, y: by };
      });
      drawPressureSensitivePolyline(c, shiftedPoints, baseW * (0.65 + (bIdx === 1 ? 0.35 : 0)), 1.2);
    });
  }

  function drawFeltTipStroke(c, points, s, scale) {
    if (!points || points.length < 1) return;
    const w = Math.max(3, (s.width || 5) * scale);
    c.strokeStyle = s.color || '#e11d48';
    c.lineCap = 'round';
    c.lineJoin = 'round';
    c.globalAlpha = s.opacity || 0.85;

    drawPressureSensitivePolyline(c, points, w, 1);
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
      c.arc(points[0].x, points[0].y, baseW * pressureWidthScale(pointPressure(points[0])), 0, Math.PI * 2);
      c.fill();
      c.restore();
      return;
    }

    // 1. Outer Glow Aura
    c.save();
    c.strokeStyle = color;
    c.shadowColor = color;
    c.shadowBlur = 12 * scale;
    c.globalAlpha = 0.65;
      drawPressureSensitivePolyline(c, points, baseW * 2.4, 2);
    c.restore();

    // 2. Middle Body
    c.strokeStyle = color;
    c.globalAlpha = 0.9;
    drawPressureSensitivePolyline(c, points, baseW, 1.5);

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
    const opacity = s.opacity || 0.65;
    const stepDist = Math.max(6, sprayRadius * 0.32);
    const cacheKey = `${sprayRadius}|${color}|${density}|${opacity}`;

    let cacheState = s._airbrushCacheState;
    const cacheCanvasIsValid = s._cacheCanvas instanceof HTMLCanvasElement
      && s._cacheOrigin
      && cacheState?.key === cacheKey
      && cacheState.pointCount <= s.points.length
      && cacheState.firstPoint?.x === s.points[0].x
      && cacheState.firstPoint?.y === s.points[0].y
      && cacheState.lastPoint?.x === s.points[cacheState.pointCount - 1]?.x
      && cacheState.lastPoint?.y === s.points[cacheState.pointCount - 1]?.y;

    const canExtendCache = cacheCanvasIsValid && cacheState.pointCount < s.points.length;
    if (cacheCanvasIsValid && !canExtendCache) return;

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
    const ox = minX - pad;
    const oy = minY - pad;

    const canReuseCanvas = canExtendCache
      && ox >= s._cacheOrigin.x
      && oy >= s._cacheOrigin.y
      && ox + w <= s._cacheOrigin.x + s._cacheOrigin.w
      && oy + h <= s._cacheOrigin.y + s._cacheOrigin.h;
    let offCanvas = canReuseCanvas ? s._cacheCanvas : document.createElement('canvas');
    let oc = offCanvas.getContext('2d');
    if (!oc) return;

    if (!canReuseCanvas) {
      const previousCanvas = canExtendCache ? s._cacheCanvas : null;
      const previousOrigin = canExtendCache ? s._cacheOrigin : null;
      offCanvas = document.createElement('canvas');
      offCanvas.width = w;
      offCanvas.height = h;
      oc = offCanvas.getContext('2d');
      if (!oc) return;
      if (previousCanvas && previousOrigin) {
        oc.drawImage(previousCanvas, previousOrigin.x - ox, previousOrigin.y - oy);
      }
    }

    const firstPoint = canExtendCache ? cacheState.pointCount : 1;
    const dabs = [];
    let accumulated = canExtendCache ? cacheState.accumulated : 0;
    let nextDabIndex = canExtendCache ? cacheState.dabCount : 0;
    if (!canExtendCache) {
      const point = s.points[0];
      dabs.push({ x: point.x, y: point.y, p: point.p || 0.5, index: nextDabIndex++ });
    }

    for (let i = firstPoint; i < s.points.length; i++) {
      const prev = s.points[i - 1];
      const curr = s.points[i];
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
          p: (prev.p || 0.5) + ((curr.p || 0.5) - (prev.p || 0.5)) * t,
          index: nextDabIndex++,
        });
        curDist += stepDist;
      }
      accumulated = segLen - (curDist - stepDist);
    }

    const particlesPerDab = Math.max(10, Math.round(20 * density * Math.min(2.2, sprayRadius / 15)));
    const outerParticles = [];
    const coreParticles = [];

    for (const dab of dabs) {
      const k = dab.index;
      const r = sprayRadius * (0.75 + dab.p * 0.45);
      const dabX = dab.x - ox;
      const dabY = dab.y - oy;

      for (let d = 0; d < particlesPerDab; d++) {
        const h1 = Math.sin(k * 127.1 + d * 311.7) * 43758.5453;
        const rnd1 = h1 - Math.floor(h1);

        const h2 = Math.cos(k * 269.5 + d * 183.3) * 43758.5453;
        const rnd2 = h2 - Math.floor(h2);

        const rndAng = rnd1 * Math.PI * 2;
        const rndR = Math.pow(rnd2, 0.72) * r;
        const dotX = dabX + Math.cos(rndAng) * rndR;
        const dotY = dabY + Math.sin(rndAng) * rndR;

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
      oc.globalAlpha = Math.min(0.85, opacity * 0.35 * (0.5 + density * 0.5));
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
      oc.globalAlpha = Math.min(0.95, opacity * 0.82 * (0.55 + density * 0.45));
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
    s._airbrushCacheState = {
      key: cacheKey,
      pointCount: s.points.length,
      dabCount: nextDabIndex,
      accumulated,
      firstPoint: { x: s.points[0].x, y: s.points[0].y },
      lastPoint: { x: s.points[s.points.length - 1].x, y: s.points[s.points.length - 1].y },
    };
  }

  function drawAirbrushStroke(c, points, s, scale, activeRect) {
    if (!s || !s.points || s.points.length < 1) return;

    renderAirbrushToCache(s);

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
    const baseWidth = Math.max(1.5, (s.width || 2) * scale);
    c.lineCap = 'butt';
    c.lineJoin = 'miter';
    c.globalAlpha = s.opacity || 1;
    c.setLineDash([8 * scale, 5 * scale]);

    drawPressureSensitivePolyline(c, points, baseWidth, 0.8);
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
    const latex = String(item.latex || '');
    const content = document.createElement('div');
    content.className = 'boo-math-content';
    if (latex.length > 4000) {
      content.textContent = 'Формула превышает лимит отображения (4000 символов).';
    } else if (window.katex && typeof window.katex.renderToString === 'function') {
      try {
        content.innerHTML = window.katex.renderToString(latex, { displayMode: true, throwOnError: false, trust: false, maxExpand: 1000, maxSize: 20 });
      } catch (_) {
        content.textContent = latex;
      }
    } else {
      content.textContent = latex;
      ensureKaTeXLoaded(() => updateMathCardContent(el, item));
    }

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'boo-math-edit-btn';
    btn.title = 'Редактировать формулу (LaTeX)';
    btn.setAttribute('aria-label', btn.title);
    btn.innerHTML = '<i class="ph-bold ph-pencil-simple"></i>';
    if (isReadOnly) btn.style.display = 'none';
    btn.addEventListener('click', (event) => {
      event.stopPropagation();
      if (isReadOnly) return;
      openMathModal(item);
    });
    el.replaceChildren(content, btn);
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
    editable_table: { title: 'Учебная таблица', icon: 'ph-table' },
    python_code: { title: 'Фрагмент Python', icon: 'ph-code' },
    logic_gates: { title: 'Логический элемент', icon: 'ph-cpu' },
    binary_calc: { title: 'Системы счисления', icon: 'ph-binary' },
    function_graph: { title: 'График функции', icon: 'ph-chart-line' },
    fano_tree: { title: 'Дерево Фано', icon: 'ph-tree-structure' },
    turtle: { title: 'Исполнитель Черепаха', icon: 'ph-navigation-arrow' },
    number_line: { title: 'Числовая прямая', icon: 'ph-arrows-horizontal' },
    coordinate_plane: { title: 'Координатная плоскость', icon: 'ph-grid-four' },
    trigonometry_circle: { title: 'Тригонометрическая окружность', icon: 'ph-circle' },
    ruler: { title: 'Линейка', icon: 'ph-ruler' },
    protractor: { title: 'Транспортир', icon: 'ph-angle' },
    graph: { title: 'Граф / Узлы и рёбра', icon: 'ph-circles-three' },
    pdf: { title: 'PDF-материал', icon: 'ph-file-pdf' },
    file: { title: 'Вложение', icon: 'ph-file' },
  };

  function drawEducationalWidgetCanvas(canvas, widgetType, data = {}) {
    const context = canvas?.getContext?.('2d');
    if (!context) return;
    const width = 480;
    const height = 320;
    const centerX = width / 2;
    const centerY = height / 2;
    canvas.width = width;
    canvas.height = height;
    context.clearRect(0, 0, width, height);
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, width, height);
    context.lineCap = 'round';
    context.lineJoin = 'round';

    if (widgetType === 'coordinate_plane') {
      const normalizeAxisRange = (range) => {
        let min = Number(range?.[0]);
        let max = Number(range?.[1]);
        if (!Number.isFinite(min) || !Number.isFinite(max)) return [-5, 5];
        if (min > max) [min, max] = [max, min];
        min = Math.max(-50, Math.min(49.5, min));
        max = Math.min(50, Math.max(min + 0.5, max));
        return [min, max];
      };
      const xRange = normalizeAxisRange(data.xRange);
      const yRange = normalizeAxisRange(data.yRange);
      const [xMin, xMax] = xRange;
      const [yMin, yMax] = yRange;
      const step = Math.max(0.25, Math.min(10, Number(data.gridStep) || 1));
      const pad = 32;
      const plotWidth = width - pad * 2;
      const plotHeight = height - pad * 2;
      const toX = (value) => pad + ((value - xMin) / (xMax - xMin)) * plotWidth;
      const toY = (value) => height - pad - ((value - yMin) / (yMax - yMin)) * plotHeight;
      context.strokeStyle = '#e5eaf2';
      context.lineWidth = 1;
      context.beginPath();
      const xSteps = Math.min(100, Math.floor((xMax - xMin) / step));
      const ySteps = Math.min(100, Math.floor((yMax - yMin) / step));
      for (let index = 0; index <= xSteps; index += 1) {
        const x = toX(xMin + index * step);
        context.moveTo(x, pad);
        context.lineTo(x, height - pad);
      }
      for (let index = 0; index <= ySteps; index += 1) {
        const y = toY(yMin + index * step);
        context.moveTo(pad, y);
        context.lineTo(width - pad, y);
      }
      context.stroke();

      context.strokeStyle = '#334155';
      context.fillStyle = '#334155';
      context.lineWidth = 2;
      context.beginPath();
      if (xMin <= 0 && xMax >= 0) { context.moveTo(toX(0), pad); context.lineTo(toX(0), height - pad); }
      if (yMin <= 0 && yMax >= 0) { context.moveTo(pad, toY(0)); context.lineTo(width - pad, toY(0)); }
      context.stroke();
      context.font = '11px system-ui, sans-serif';
      context.textAlign = 'center';
      context.textBaseline = 'top';
      if (yMin <= 0 && yMax >= 0) {
        for (let index = 0; index <= xSteps; index += 1) {
          const value = xMin + index * step;
          if (Math.abs(value) < 1e-8) continue;
          context.fillText(String(Number(value.toFixed(2))), toX(value), toY(0) + 5);
        }
      }
      context.textAlign = 'left';
      context.textBaseline = 'middle';
      if (xMin <= 0 && xMax >= 0) {
        for (let index = 0; index <= ySteps; index += 1) {
          const value = yMin + index * step;
          if (Math.abs(value) < 1e-8) continue;
          context.fillText(String(Number(value.toFixed(2))), toX(0) + 5, toY(value));
        }
      }
      context.font = 'bold 12px system-ui, sans-serif';
      context.fillText('x', width - pad + 5, yMin <= 0 && yMax >= 0 ? toY(0) - 7 : height - pad + 12);
      context.fillText('y', xMin <= 0 && xMax >= 0 ? toX(0) + 7 : pad + 7, pad - 14);

      (Array.isArray(data.points) ? data.points.slice(0, 40) : []).forEach((point, index) => {
        const x = Number(point?.x);
        const y = Number(point?.y);
        if (!Number.isFinite(x) || !Number.isFinite(y) || x < xMin || x > xMax || y < yMin || y > yMax) return;
        context.beginPath();
        context.fillStyle = '#5b35f5';
        context.arc(toX(x), toY(y), 5, 0, Math.PI * 2);
        context.fill();
        context.font = 'bold 12px system-ui, sans-serif';
        context.fillText(String(point.label || 'P' + (index + 1)) + '(' + Number(x.toFixed(2)) + ', ' + Number(y.toFixed(2)) + ')', toX(x) + 7, toY(y) - 9);
      });
      return;
    }

    if (widgetType === 'trigonometry_circle') {
      const radius = Math.min(92, centerX - 68, centerY - 32);
      context.strokeStyle = '#cbd5e1';
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(36, centerY); context.lineTo(width - 36, centerY);
      context.moveTo(centerX, 24); context.lineTo(centerX, height - 24);
      context.stroke();
      context.strokeStyle = '#4f46e5';
      context.lineWidth = 2;
      context.beginPath();
      context.arc(centerX, centerY, radius, 0, Math.PI * 2);
      context.stroke();
      context.fillStyle = '#334155';
      context.font = '12px system-ui, sans-serif';
      context.textAlign = 'center';
      context.textBaseline = 'middle';
      const angles = [
        [0, '0'], [30, 'π/6'], [60, 'π/3'], [90, 'π/2'], [120, '2π/3'], [150, '5π/6'],
        [180, 'π'], [210, '7π/6'], [240, '4π/3'], [270, '3π/2'], [300, '5π/3'], [330, '11π/6'],
      ];
      angles.forEach(([degrees, label]) => {
        const radians = degrees * Math.PI / 180;
        const pointX = centerX + Math.cos(radians) * radius;
        const pointY = centerY - Math.sin(radians) * radius;
        context.strokeStyle = '#d5d9e8';
        context.lineWidth = 1.25;
        context.beginPath();
        context.moveTo(centerX, centerY);
        context.lineTo(pointX, pointY);
        context.stroke();
        const labelRadius = radius + 19;
        context.fillStyle = '#334155';
        context.fillText(label, centerX + Math.cos(radians) * labelRadius, centerY - Math.sin(radians) * labelRadius);
      });
      const angleDegrees = Number.isFinite(Number(data.angleDegrees)) ? Math.max(0, Math.min(360, Number(data.angleDegrees))) : 45;
      const angleRadians = angleDegrees * Math.PI / 180;
      const pointX = centerX + Math.cos(angleRadians) * radius;
      const pointY = centerY - Math.sin(angleRadians) * radius;
      context.strokeStyle = '#d946ef';
      context.lineWidth = 3;
      context.beginPath();
      context.moveTo(centerX, centerY);
      context.lineTo(pointX, pointY);
      context.stroke();
      context.setLineDash([4, 4]);
      context.strokeStyle = '#0ea5e9';
      context.lineWidth = 1.75;
      context.beginPath();
      context.moveTo(pointX, pointY);
      context.lineTo(pointX, centerY);
      context.moveTo(pointX, pointY);
      context.lineTo(centerX, pointY);
      context.stroke();
      context.setLineDash([]);
      context.fillStyle = '#d946ef';
      context.beginPath();
      context.arc(pointX, pointY, 5, 0, Math.PI * 2);
      context.fill();
      context.fillStyle = '#334155';
      context.font = 'bold 12px system-ui, sans-serif';
      context.textAlign = 'center';
      const angleUnit = data.angleUnit === 'radian' ? 'radian' : 'degree';
      const angleText = angleUnit === 'radian'
        ? angleDegrees + '° / ' + (angleRadians / Math.PI).toFixed(2) + 'π rad'
        : angleDegrees + '° / ' + angleRadians.toFixed(2) + ' rad';
      context.fillText('θ = ' + angleText + ' · sin = ' + Math.sin(angleRadians).toFixed(2) + ' · cos = ' + Math.cos(angleRadians).toFixed(2), centerX, height - 13);
    }
  }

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

    let widgetSyncTimer = null;
    const saveWidget = () => {
      if (isReadOnly) return;
      dirty = true;
      saveLocal();
      scheduleSave();
      if (widgetSyncTimer) clearTimeout(widgetSyncTimer);
      widgetSyncTimer = setTimeout(() => {
        if (strokes.includes(item)) realtimeSyncAdapter?.onStrokeCommit?.(item);
      }, 180);
    };
    const insertInstrumentLine = (start, end, source, measurement = {}) => {
      if (isReadOnly || !start || !end || ![start.x, start.y, end.x, end.y].every(Number.isFinite)) return null;
      const space = embeddedTarget ? null : getActiveTaskContentRect();
      const normalizePoint = (point) => ({
        x: point.x,
        y: point.y,
        ...(space ? {
          rx: (point.x - space.left) / Math.max(space.width, 1),
          ry: (point.y - space.top) / Math.max(space.height, 1),
        } : {}),
      });
      return insertCanvasObject({
        id: generateId('con'),
        page_id: currentPageId,
        type: 'connector',
        layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
        userId: getCurrentUserId(),
        shape: 'line',
        color: penColor,
        fill: 'none',
        fillColor: penColor,
        width: Math.max(1, Math.min(32, Number(penSize) || 3)),
        opacity: 1,
        style: 'solid',
        ...(source ? { instrumentSource: source } : {}),
        ...(Number.isFinite(Number(measurement.lengthCm)) ? {
          measurementLengthCm: Number(measurement.lengthCm),
          measurementUnit: measurement.unit === 'mm' ? 'mm' : 'cm',
        } : {}),
        space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
        points: [normalizePoint(start), normalizePoint(end)],
      });
    };

    // 3. Concrete Widget Renderers
    if (item.widgetType === 'coordinate_plane' || item.widgetType === 'trigonometry_circle') {
      body.classList.add('boo-education-math-widget');
      const controls = document.createElement('div');
      controls.className = 'boo-education-math-controls';
      const educationCanvas = document.createElement('canvas');
      educationCanvas.className = 'boo-education-math-canvas';
      educationCanvas.setAttribute('aria-label', meta.title);
      educationCanvas.setAttribute('role', 'img');
      body.append(controls, educationCanvas);

      const renderEducationCanvas = () => drawEducationalWidgetCanvas(educationCanvas, item.widgetType, item.data);
      const makeMathInput = (labelText, value, min, max, step, onChange) => {
        const label = document.createElement('label');
        label.className = 'boo-education-math-input';
        const caption = document.createElement('span');
        caption.textContent = labelText;
        const input = document.createElement('input');
        input.type = 'number';
        input.min = String(min);
        input.max = String(max);
        input.step = String(step);
        input.value = String(value);
        input.setAttribute('aria-label', labelText);
        input.addEventListener('change', () => onChange(Number(input.value), input));
        label.append(caption, input);
        controls.appendChild(label);
        return input;
      };

      if (item.widgetType === 'coordinate_plane') {
        item.data.xRange = Array.isArray(item.data.xRange) && item.data.xRange.length === 2 ? item.data.xRange : [-5, 5];
        item.data.yRange = Array.isArray(item.data.yRange) && item.data.yRange.length === 2 ? item.data.yRange : [-5, 5];
        item.data.gridStep = Math.max(0.25, Math.min(10, Number(item.data.gridStep) || 1));
        if (!Array.isArray(item.data.points)) item.data.points = [];
        const normalizeRange = (range) => {
          let min = Number(range[0]);
          let max = Number(range[1]);
          if (!Number.isFinite(min) || !Number.isFinite(max)) return [-5, 5];
          if (min > max) [min, max] = [max, min];
          min = Math.max(-50, Math.min(49.5, min));
          max = Math.min(50, Math.max(min + 0.5, max));
          return [min, max];
        };
        item.data.xRange = normalizeRange(item.data.xRange);
        item.data.yRange = normalizeRange(item.data.yRange);
        ['x', 'y'].forEach((axis) => {
          const range = item.data[axis + 'Range'];
          makeMathInput(axis + ' min', range[0], -50, 49.5, 0.5, (value, input) => {
            if (!Number.isFinite(value) || value >= item.data[axis + 'Range'][1]) {
              input.value = String(item.data[axis + 'Range'][0]);
              return;
            }
            item.data[axis + 'Range'][0] = Math.max(-50, Math.min(49.5, value));
            renderEducationCanvas();
            saveWidget();
          });
          makeMathInput(axis + ' max', range[1], -49.5, 50, 0.5, (value, input) => {
            if (!Number.isFinite(value) || value <= item.data[axis + 'Range'][0]) {
              input.value = String(item.data[axis + 'Range'][1]);
              return;
            }
            item.data[axis + 'Range'][1] = Math.max(-49.5, Math.min(50, value));
            renderEducationCanvas();
            saveWidget();
          });
        });
        makeMathInput('Шаг сетки', item.data.gridStep, 0.25, 10, 0.25, (value, input) => {
          if (!Number.isFinite(value) || value <= 0 || value > 10) {
            input.value = String(item.data.gridStep);
            return;
          }
          item.data.gridStep = value;
          renderEducationCanvas();
          saveWidget();
        });
        const hint = document.createElement('span');
        hint.className = 'boo-education-math-hint';
        hint.textContent = 'Щёлкните по плоскости, чтобы поставить точку';
        controls.appendChild(hint);
        educationCanvas.addEventListener('pointerdown', (event) => {
          if (isReadOnly || item.data.points.length >= 40) return;
          const rect = educationCanvas.getBoundingClientRect();
          const xRange = item.data.xRange;
          const yRange = item.data.yRange;
          const xFraction = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
          const yFraction = Math.max(0, Math.min(1, (event.clientY - rect.top) / Math.max(1, rect.height)));
          const x = xRange[0] + xFraction * (xRange[1] - xRange[0]);
          const y = yRange[1] - yFraction * (yRange[1] - yRange[0]);
          const gridStep = item.data.gridStep;
          item.data.points.push({
            x: Math.round(x / gridStep) * gridStep,
            y: Math.round(y / gridStep) * gridStep,
            label: 'P' + (item.data.points.length + 1),
          });
          renderEducationCanvas();
          saveWidget();
          event.stopPropagation();
        });
        const clearButton = document.createElement('button');
        clearButton.type = 'button';
        clearButton.className = 'boo-education-math-action';
        clearButton.textContent = 'Очистить точки';
        clearButton.addEventListener('click', (event) => {
          event.stopPropagation();
          if (isReadOnly) return;
          item.data.points = [];
          renderEducationCanvas();
          saveWidget();
        });
        controls.appendChild(clearButton);
      } else {
        item.data.angleDegrees = Number.isFinite(Number(item.data.angleDegrees))
          ? Math.max(0, Math.min(360, Number(item.data.angleDegrees))) : 45;
        item.data.angleUnit = item.data.angleUnit === 'degree' ? 'degree' : 'radian';
        const angleLabel = document.createElement('label');
        angleLabel.className = 'boo-education-angle-control';
        const angleValue = document.createElement('output');
        angleValue.textContent = item.data.angleDegrees + '°';
        const angleInput = document.createElement('input');
        angleInput.type = 'range';
        angleInput.min = '0';
        angleInput.max = '360';
        angleInput.step = '1';
        angleInput.value = String(item.data.angleDegrees);
        angleInput.setAttribute('aria-label', 'Выбранный угол');
        angleInput.addEventListener('input', () => {
          item.data.angleDegrees = Number(angleInput.value);
          angleValue.textContent = item.data.angleDegrees + '°';
          renderEducationCanvas();
          saveWidget();
        });
        angleLabel.append(angleValue, angleInput);
        const unitButton = document.createElement('button');
        unitButton.type = 'button';
        unitButton.className = 'boo-education-math-action';
        unitButton.addEventListener('click', (event) => {
          event.stopPropagation();
          if (isReadOnly) return;
          item.data.angleUnit = item.data.angleUnit === 'radian' ? 'degree' : 'radian';
          unitButton.textContent = item.data.angleUnit === 'radian' ? 'Радианы' : 'Градусы';
          renderEducationCanvas();
          saveWidget();
        });
        unitButton.textContent = item.data.angleUnit === 'radian' ? 'Радианы' : 'Градусы';
        controls.append(angleLabel, unitButton);
      }

      el._onResize = renderEducationCanvas;
      setTimeout(renderEducationCanvas, 60);
    } else if (item.widgetType === 'ruler') {
      body.classList.add('boo-measuring-instrument', 'boo-ruler-widget');
      item.data.lengthCm = Math.max(10, Math.min(30, Number(item.data.lengthCm) || 20));
      item.data.unit = item.data.unit === 'mm' ? 'mm' : 'cm';
      const controls = document.createElement('div');
      controls.className = 'boo-instrument-controls';
      const lengthLabel = document.createElement('output');
      lengthLabel.className = 'boo-instrument-length';
      controls.appendChild(lengthLabel);
      const canvas = document.createElement('canvas');
      canvas.className = 'boo-ruler-scale';
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', 'Шкала линейки с миллиметровыми делениями');
      const status = document.createElement('span');
      status.className = 'boo-instrument-status';
      status.setAttribute('role', 'status');
      body.append(controls, canvas, status);

      const makeButton = (label, action, title) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'boo-instrument-action';
        button.textContent = label;
        button.title = title || label;
        button.setAttribute('aria-label', title || label);
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          if (!isReadOnly) action();
        });
        controls.appendChild(button);
        return button;
      };
      const renderRuler = () => {
        const lengthCm = Math.max(10, Math.min(30, Number(item.data.lengthCm) || 20));
        item.data.lengthCm = lengthCm;
        lengthLabel.textContent = item.data.unit === 'mm' ? (lengthCm * 10) + ' мм' : lengthCm + ' см';
        const context = canvas.getContext('2d');
        if (!context) return;
        canvas.width = 480;
        canvas.height = 92;
        context.clearRect(0, 0, canvas.width, canvas.height);
        context.fillStyle = '#fffdf5';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.strokeStyle = '#64748b';
        context.lineWidth = 1;
        context.strokeRect(0.5, 0.5, canvas.width - 1, canvas.height - 1);
        const left = 24;
        const right = canvas.width - 24;
        const pixelsPerCm = (right - left) / lengthCm;
        context.strokeStyle = '#334155';
        context.fillStyle = '#334155';
        context.font = '11px system-ui, sans-serif';
        context.textAlign = 'center';
        for (let millimeter = 0; millimeter <= lengthCm * 10; millimeter += 1) {
          const x = left + (millimeter / 10) * pixelsPerCm;
          const tickHeight = millimeter % 10 === 0 ? 34 : millimeter % 5 === 0 ? 23 : 13;
          context.beginPath();
          context.moveTo(x, 0);
          context.lineTo(x, tickHeight);
          context.stroke();
          if (millimeter % 10 === 0) {
            const labelValue = item.data.unit === 'mm' ? millimeter : millimeter / 10;
            context.fillText(String(labelValue), x, 50);
          }
        }
        context.font = 'bold 10px system-ui, sans-serif';
        context.textAlign = 'right';
        context.fillText(item.data.unit === 'mm' ? 'мм' : 'см', right, 76);
      };

      makeButton('−', () => {
        item.data.lengthCm = Math.max(10, item.data.lengthCm - 1);
        renderRuler();
        saveWidget();
      }, 'Укоротить линейку на 1 см');
      makeButton('+', () => {
        item.data.lengthCm = Math.min(30, item.data.lengthCm + 1);
        renderRuler();
        saveWidget();
      }, 'Удлинить линейку на 1 см');
      makeButton(item.data.unit === 'cm' ? 'см' : 'мм', () => {
        item.data.unit = item.data.unit === 'cm' ? 'mm' : 'cm';
        unitButton.textContent = item.data.unit === 'cm' ? 'см' : 'мм';
        renderRuler();
        saveWidget();
      }, 'Переключить подписи шкалы');
      const unitButton = controls.lastElementChild;
      makeButton('Создать прямую', () => {
        const first = item.points?.[0];
        const second = item.points?.[1];
        if (!first || !second) return;
        const width = Math.abs(second.x - first.x);
        const height = Math.abs(second.y - first.y);
        const center = { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 };
        const rotation = (Number(item.rotation) || 0) * Math.PI / 180;
        const localY = height * 0.12;
        const rotatePoint = (localX, y) => ({
          x: center.x + localX * Math.cos(rotation) - y * Math.sin(rotation),
          y: center.y + localX * Math.sin(rotation) + y * Math.cos(rotation),
        });
        const lineStart = rotatePoint(-width * 0.44, localY);
        const lineEnd = rotatePoint(width * 0.44, localY);
        const created = insertInstrumentLine(lineStart, lineEnd, 'ruler', {
          lengthCm: item.data.lengthCm,
          unit: item.data.unit,
        });
        status.textContent = created ? 'Прямая создана по шкале линейки.' : 'Не удалось создать прямую.';
      }, 'Провести линию по направлению линейки');
      renderRuler();
      el._onResize = renderRuler;
      setTimeout(renderRuler, 60);
    } else if (item.widgetType === 'protractor') {
      body.classList.add('boo-measuring-instrument', 'boo-protractor-widget');
      item.data.angleDegrees = Number.isFinite(Number(item.data.angleDegrees))
        ? Math.max(0, Math.min(180, Number(item.data.angleDegrees))) : 45;
      const controls = document.createElement('div');
      controls.className = 'boo-instrument-controls';
      const angleLabel = document.createElement('label');
      angleLabel.className = 'boo-protractor-angle-control';
      const angleOutput = document.createElement('output');
      angleOutput.textContent = item.data.angleDegrees + '°';
      const angleInput = document.createElement('input');
      angleInput.type = 'range';
      angleInput.min = '0';
      angleInput.max = '180';
      angleInput.step = '1';
      angleInput.value = String(item.data.angleDegrees);
      angleInput.setAttribute('aria-label', 'Угол транспортира');
      angleLabel.append(angleOutput, angleInput);
      const canvas = document.createElement('canvas');
      canvas.className = 'boo-protractor-scale';
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', 'Транспортир от 0 до 180 градусов');
      const status = document.createElement('span');
      status.className = 'boo-instrument-status';
      status.setAttribute('role', 'status');
      const controlsRow = document.createElement('div');
      controlsRow.className = 'boo-instrument-buttons';
      const measureButton = document.createElement('button');
      measureButton.type = 'button';
      measureButton.className = 'boo-instrument-action';
      measureButton.textContent = 'Измерить 2 линии';
      measureButton.title = 'Измерить угол между двумя выделенными линиями';
      const constructButton = document.createElement('button');
      constructButton.type = 'button';
      constructButton.className = 'boo-instrument-action';
      constructButton.textContent = 'Построить угол';
      constructButton.title = 'Добавить две стороны угла на холст';
      controlsRow.append(measureButton, constructButton);
      body.append(controls, canvas, status);
      controls.appendChild(angleLabel);
      controls.appendChild(controlsRow);

      const renderProtractor = () => {
        item.data.angleDegrees = Math.max(0, Math.min(180, Number(item.data.angleDegrees) || 0));
        angleInput.value = String(item.data.angleDegrees);
        angleOutput.textContent = item.data.angleDegrees + '°';
        const context = canvas.getContext('2d');
        if (!context) return;
        canvas.width = 480;
        canvas.height = 300;
        const centerX = 240;
        const centerY = 250;
        const radius = 205;
        context.clearRect(0, 0, canvas.width, canvas.height);
        context.fillStyle = '#fffdf5';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.strokeStyle = '#cbd5e1';
        context.lineWidth = 1;
        context.beginPath();
        for (let degree = 0; degree <= 180; degree += 1) {
          const radians = degree * Math.PI / 180;
          const outerX = centerX + Math.cos(radians) * radius;
          const outerY = centerY - Math.sin(radians) * radius;
          const innerRadius = degree % 10 === 0 ? radius - 25 : degree % 5 === 0 ? radius - 17 : radius - 9;
          const innerX = centerX + Math.cos(radians) * innerRadius;
          const innerY = centerY - Math.sin(radians) * innerRadius;
          context.moveTo(innerX, innerY);
          context.lineTo(outerX, outerY);
        }
        context.stroke();
        context.strokeStyle = '#334155';
        context.lineWidth = 2;
        context.beginPath();
        context.moveTo(centerX - radius, centerY);
        context.lineTo(centerX + radius, centerY);
        context.stroke();
        context.strokeStyle = '#6366f1';
        context.lineWidth = 2;
        context.beginPath();
        for (let degree = 0; degree <= 180; degree += 2) {
          const radians = degree * Math.PI / 180;
          const x = centerX + Math.cos(radians) * radius;
          const y = centerY - Math.sin(radians) * radius;
          if (degree === 0) context.moveTo(x, y);
          else context.lineTo(x, y);
        }
        context.stroke();
        context.fillStyle = '#334155';
        context.font = '10px system-ui, sans-serif';
        context.textAlign = 'center';
        context.textBaseline = 'middle';
        for (let degree = 0; degree <= 180; degree += 10) {
          const radians = degree * Math.PI / 180;
          const labelRadius = radius - 40;
          context.fillText(String(degree), centerX + Math.cos(radians) * labelRadius, centerY - Math.sin(radians) * labelRadius);
        }
        const selectedRadians = item.data.angleDegrees * Math.PI / 180;
        context.strokeStyle = '#d946ef';
        context.lineWidth = 3;
        context.beginPath();
        context.moveTo(centerX, centerY);
        context.lineTo(centerX + Math.cos(selectedRadians) * (radius - 8), centerY - Math.sin(selectedRadians) * (radius - 8));
        context.stroke();
        context.fillStyle = '#d946ef';
        context.beginPath();
        context.arc(centerX, centerY, 5, 0, Math.PI * 2);
        context.fill();
      };
      angleInput.addEventListener('input', () => {
        item.data.angleDegrees = Number(angleInput.value);
        renderProtractor();
        saveWidget();
      });
      measureButton.addEventListener('click', (event) => {
        event.stopPropagation();
        const selectedLines = getLiveSelectedStrokes().filter((stroke) =>
          stroke.id !== item.id
          && ['connector', 'shape'].includes(stroke.type)
          && ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(stroke.shape)
          && Array.isArray(stroke.points) && stroke.points.length >= 2
        ).slice(0, 2);
        if (selectedLines.length !== 2) {
          status.textContent = 'Выделите на холсте две линии.';
          return;
        }
        const directions = selectedLines.map((stroke) => ({
          x: stroke.points[1].x - stroke.points[0].x,
          y: stroke.points[1].y - stroke.points[0].y,
        }));
        const firstAngle = Math.atan2(directions[0].y, directions[0].x);
        const secondAngle = Math.atan2(directions[1].y, directions[1].x);
        const difference = Math.abs((secondAngle - firstAngle) * 180 / Math.PI) % 360;
        item.data.angleDegrees = Math.round(Math.min(difference, 360 - difference));
        status.textContent = 'Угол между направлениями: ' + item.data.angleDegrees + '°.';
        renderProtractor();
        saveWidget();
      });
      constructButton.addEventListener('click', (event) => {
        event.stopPropagation();
        if (isReadOnly) return;
        const first = item.points?.[0];
        const second = item.points?.[1];
        if (!first || !second) return;
        const center = { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 };
        const rayLength = Math.min(Math.abs(second.x - first.x), Math.abs(second.y - first.y)) * 0.68;
        const radians = item.data.angleDegrees * Math.PI / 180;
        const rotation = (Number(item.rotation) || 0) * Math.PI / 180;
        const transformVector = (x, y) => ({
          x: center.x + x * Math.cos(rotation) - y * Math.sin(rotation),
          y: center.y + x * Math.sin(rotation) + y * Math.cos(rotation),
        });
        const firstEnd = transformVector(rayLength, 0);
        const secondEnd = transformVector(rayLength * Math.cos(radians), -rayLength * Math.sin(radians));
        const firstRay = insertInstrumentLine(center, firstEnd, 'protractor');
        const secondRay = insertInstrumentLine(center, secondEnd, 'protractor');
        if (firstRay && secondRay) {
          selectedIds.clear();
          selectedIds.add(firstRay.id);
          selectedIds.add(secondRay.id);
          groupSelected();
          redraw();
          updateSelectionBox();
          status.textContent = 'Построен угол ' + item.data.angleDegrees + '°.';
        } else {
          status.textContent = 'Не удалось построить угол.';
        }
      });
      renderProtractor();
      el._onResize = renderProtractor;
      setTimeout(renderProtractor, 60);
    } else if (item.widgetType === 'pdf' || item.widgetType === 'file') {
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
      const safeExpressions = window.BooSafeMathExpression;
      const formulaVal = String(item.data.formula || '(A and B) or not C');
      body.innerHTML = `
        <div class="boo-tt-input-row">
          <input type="text" class="boo-tt-formula-input" placeholder="(A and B) or not C" maxlength="256">
        </div>
        <div style="display: flex; gap: 3px; flex-wrap: wrap; margin-bottom: 4px;">
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A and B" style="padding: 2px 4px; font-size: 9px;">AND</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A or B" style="padding: 2px 4px; font-size: 9px;">OR</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="not A" style="padding: 2px 4px; font-size: 9px;">NOT</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A xor B" style="padding: 2px 4px; font-size: 9px;">XOR</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="A -> B" style="padding: 2px 4px; font-size: 9px;">A → B</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-tt-preset" data-f="(A and B) or not C" style="padding: 2px 4px; font-size: 9px;">(A∧B)∨¬C</button>
        </div>
        <div class="boo-education-expression-status" role="status" aria-live="polite"></div>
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
      const status = body.querySelector('.boo-education-expression-status');
      input.value = formulaVal;

      let parsedFormula = null;

      function renderTruthTable() {
        const formStr = input.value.trim() || 'A and B';
        item.data.formula = formStr;
        if (!safeExpressions) {
          status.textContent = 'Математический модуль недоступен. Перезагрузите страницу.';
          thead.replaceChildren();
          tbody.replaceChildren();
          return;
        }
        try {
          parsedFormula = safeExpressions.parseBooleanExpression(formStr);
        } catch (error) {
          status.textContent = error.message || 'Проверьте логическое выражение.';
          thead.replaceChildren();
          tbody.replaceChildren();
          return;
        }
        status.textContent = '';
        const activeVars = parsedFormula.variables;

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
          const computed = safeExpressions.evaluateBooleanExpression(parsedFormula.ast, varVals) ? 1 : 0;
          const overrideVal = item.data.overrides?.[r];
          const finalVal = overrideVal === 0 || overrideVal === 1 ? overrideVal : computed;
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
      const safeExpressions = window.BooSafeMathExpression;
      const exprVal = item.data.expr === undefined ? 'x^2 - 4' : String(item.data.expr);
      body.innerHTML = `
        <div style="display: flex; align-items: center; gap: 4px; margin-bottom: 4px;">
          <span style="font-weight: 700; font-size: 11px; color: #6366f1;">y =</span>
          <input type="text" class="boo-fg-expr" maxlength="256" aria-label="Выражение функции" placeholder="x^2 - 4, sin(x), 2x - 1" style="flex: 1; font-size: 11px; padding: 2px 6px; border: 1px solid #cbd5e1; border-radius: 6px; font-family: ui-monospace, monospace;">
          <input type="color" class="boo-fg-color" aria-label="Цвет графика" title="Цвет графика">
          <button type="button" class="boo-education-math-action boo-fg-add" aria-label="Добавить график" title="Добавить ещё одну функцию">+</button>
        </div>
        <div class="boo-fg-function-list" aria-label="Дополнительные функции"></div>
        <div style="display: flex; gap: 3px; flex-wrap: wrap; margin-bottom: 4px;">
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="x^2 - 4" style="padding: 1px 4px; font-size: 9px;">x²-4</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="sin(x)" style="padding: 1px 4px; font-size: 9px;">sin(x)</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="2*x - 1" style="padding: 1px 4px; font-size: 9px;">2x-1</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="abs(x) - 2" style="padding: 1px 4px; font-size: 9px;">|x|-2</button>
          <button type="button" class="boo-confirm-btn boo-confirm-cancel boo-fg-p" data-e="x^3 - 3*x" style="padding: 1px 4px; font-size: 9px;">x³-3x</button>
        </div>
        <div class="boo-fg-range-controls">
          <label class="boo-fg-range-field"><span>x min</span><input type="number" class="boo-fg-x-min" aria-label="Минимум X" step="any"></label>
          <label class="boo-fg-range-field"><span>x max</span><input type="number" class="boo-fg-x-max" aria-label="Максимум X" step="any"></label>
          <label class="boo-fg-range-field"><span>y min</span><input type="number" class="boo-fg-y-min" aria-label="Минимум Y" step="any"></label>
          <label class="boo-fg-range-field"><span>y max</span><input type="number" class="boo-fg-y-max" aria-label="Максимум Y" step="any"></label>
        </div>
        <div class="boo-education-expression-status boo-fg-status" role="status" aria-live="polite"></div>
        <canvas class="boo-func-canvas" aria-label="График функции"></canvas>
      `;

      const exprInput = body.querySelector('.boo-fg-expr');
      const xMinInput = body.querySelector('.boo-fg-x-min');
      const xMaxInput = body.querySelector('.boo-fg-x-max');
      const yMinInput = body.querySelector('.boo-fg-y-min');
      const yMaxInput = body.querySelector('.boo-fg-y-max');
      const status = body.querySelector('.boo-fg-status');
      const canvasEl = body.querySelector('.boo-func-canvas');
      const colorInput = body.querySelector('.boo-fg-color');
      const defaultColors = ['#6366f1', '#e11d48', '#059669', '#d97706', '#0284c7', '#9333ea', '#475569', '#0f766e'];
      const legacyFunctionColor = normalizePropertyValue(item.data.color || '#6366f1', { type: 'color' }).valid
        ? item.data.color || '#6366f1' : '#6366f1';
      const storedFunctions = Array.isArray(item.data.functions) ? item.data.functions : [{ expr: exprVal, color: legacyFunctionColor }];
      const plotFunctions = storedFunctions.slice(0, 8).map((entry, index) => ({
        expr: typeof entry?.expr === 'string' ? entry.expr.slice(0, 256) : (index === 0 ? exprVal : ''),
        color: normalizePropertyValue(entry?.color || defaultColors[index % defaultColors.length], { type: 'color' }).valid
          ? entry?.color || defaultColors[index % defaultColors.length] : defaultColors[index % defaultColors.length],
      }));
      if (!plotFunctions.length) plotFunctions.push({ expr: exprVal, color: legacyFunctionColor });
      item.data.functions = plotFunctions.map((entry) => ({ ...entry }));
      item.data.expr = plotFunctions[0].expr;
      item.data.color = plotFunctions[0].color;
      exprInput.value = plotFunctions[0].expr;
      colorInput.value = plotFunctions[0].color;
      exprInput.maxLength = safeExpressions?.MAX_EXPRESSION_LENGTH || 256;
      const extraFunctions = body.querySelector('.boo-fg-function-list');

      const expressionCache = new Map();

      function prepareMathExpression(expr) {
        if (!expressionCache.has(expr)) {
          let result = { ast: null, error: '' };
          if (!safeExpressions) {
            result.error = 'Математический модуль недоступен. Перезагрузите страницу.';
          } else {
            try {
              result.ast = safeExpressions.parseMathExpression(expr);
            } catch (error) {
              result.error = error.message || 'Проверьте математическое выражение.';
            }
          }
          if (expressionCache.size >= 16) expressionCache.delete(expressionCache.keys().next().value);
          expressionCache.set(expr, result);
        }
        return expressionCache.get(expr);
      }

      function savePlotFunctions() {
        plotFunctions[0].expr = exprInput.value;
        plotFunctions[0].color = colorInput.value;
        item.data.functions = plotFunctions.map((entry) => ({ ...entry }));
        item.data.expr = plotFunctions[0].expr;
        item.data.color = plotFunctions[0].color;
        drawGraph();
        saveWidget();
      }

      function renderExtraFunctionControls() {
        extraFunctions.replaceChildren();
        plotFunctions.slice(1).forEach((entry, offset) => {
          const index = offset + 1;
          const row = document.createElement('div');
          row.className = 'boo-fg-function-row';
          const label = document.createElement('span');
          label.textContent = 'y' + (index + 1) + ' =';
          const input = document.createElement('input');
          input.type = 'text';
          input.maxLength = safeExpressions?.MAX_EXPRESSION_LENGTH || 256;
          input.value = entry.expr;
          input.setAttribute('aria-label', 'Выражение функции ' + (index + 1));
          const color = document.createElement('input');
          color.type = 'color';
          color.value = entry.color;
          color.setAttribute('aria-label', 'Цвет функции ' + (index + 1));
          const remove = document.createElement('button');
          remove.type = 'button';
          remove.textContent = '×';
          remove.className = 'boo-education-math-action';
          remove.setAttribute('aria-label', 'Удалить функцию ' + (index + 1));
          input.addEventListener('input', () => {
            plotFunctions[index].expr = input.value;
            item.data.functions = plotFunctions.map((functionItem) => ({ ...functionItem }));
            drawGraph();
            saveWidget();
          });
          color.addEventListener('input', () => {
            plotFunctions[index].color = color.value;
            item.data.functions = plotFunctions.map((functionItem) => ({ ...functionItem }));
            drawGraph();
            saveWidget();
          });
          remove.addEventListener('click', (event) => {
            event.stopPropagation();
            plotFunctions.splice(index, 1);
            renderExtraFunctionControls();
            savePlotFunctions();
          });
          row.append(label, input, color, remove);
          extraFunctions.appendChild(row);
        });
      }

      const readRange = (range) => {
        if (!Array.isArray(range) || range.length < 2) return null;
        const min = Number(range[0]);
        const max = Number(range[1]);
        if (!Number.isFinite(min) || !Number.isFinite(max) || Math.abs(min) > 1e6 || Math.abs(max) > 1e6 || min >= max) return null;
        return [min, max];
      };
      let xRange = readRange(item.data.xRange) || [-6, 6];
      let yRange = readRange(item.data.yRange) || [-6, 6];
      item.data.xRange = xRange.slice();
      item.data.yRange = yRange.slice();

      function updateRangeInputs() {
        xMinInput.value = String(xRange[0]);
        xMaxInput.value = String(xRange[1]);
        yMinInput.value = String(yRange[0]);
        yMaxInput.value = String(yRange[1]);
      }

      function commitRanges() {
        const inputs = [xMinInput, xMaxInput, yMinInput, yMaxInput];
        const values = inputs.map((input) => input.value.trim() === '' ? NaN : Number(input.value));
        const isValid = values.every((value) => Number.isFinite(value) && Math.abs(value) <= 1e6)
          && values[0] < values[1] && values[2] < values[3];
        if (!isValid) {
          status.textContent = 'Для каждой оси укажите конечный минимум меньше максимума (от −1 000 000 до 1 000 000).';
          updateRangeInputs();
          return;
        }
        xRange = values.slice(0, 2);
        yRange = values.slice(2, 4);
        item.data.xRange = xRange.slice();
        item.data.yRange = yRange.slice();
        status.textContent = '';
        drawGraph();
        saveWidget();
      }

      function drawGraph() {
        const dprVal = window.devicePixelRatio || 1;
        const cw = Math.max(120, Math.min(1200, canvasEl.clientWidth || 320));
        const ch = Math.max(100, Math.min(800, canvasEl.clientHeight || 180));
        canvasEl.width = Math.floor(cw * dprVal);
        canvasEl.height = Math.floor(ch * dprVal);
        const gctx = canvasEl.getContext('2d');
        if (!gctx) return;
        gctx.setTransform(dprVal, 0, 0, dprVal, 0, 0);
        gctx.clearRect(0, 0, cw, ch);

        const xMin = xRange[0];
        const xMax = xRange[1];
        const yMin = yRange[0];
        const yMax = yRange[1];
        const xSpan = xMax - xMin;
        const ySpan = yMax - yMin;
        const toScreenX = (x) => ((x - xMin) / xSpan) * cw;
        const toScreenY = (y) => ch - ((y - yMin) / ySpan) * ch;
        const tickCount = 6;

        gctx.strokeStyle = '#f1f5f9';
        gctx.lineWidth = 1;
        gctx.fillStyle = '#64748b';
        gctx.font = '9px system-ui';
        gctx.textAlign = 'center';
        for (let tick = 0; tick <= tickCount; tick += 1) {
          const xValue = xMin + (xSpan * tick) / tickCount;
          const yValue = yMin + (ySpan * tick) / tickCount;
          const x = toScreenX(xValue);
          const y = toScreenY(yValue);
          gctx.beginPath();
          gctx.moveTo(x, 0);
          gctx.lineTo(x, ch);
          gctx.moveTo(0, y);
          gctx.lineTo(cw, y);
          gctx.stroke();
          if (tick > 0 && tick < tickCount) {
            const xLabelY = yMin <= 0 && yMax >= 0 ? toScreenY(0) + 12 : ch - 3;
            gctx.fillText(String(Number(xValue.toPrecision(3))), x, Math.min(ch - 2, Math.max(10, xLabelY)));
            gctx.textAlign = 'left';
            const yLabelX = xMin <= 0 && xMax >= 0 ? toScreenX(0) + 4 : 3;
            gctx.fillText(String(Number(yValue.toPrecision(3))), Math.min(cw - 26, Math.max(3, yLabelX)), y - 3);
            gctx.textAlign = 'center';
          }
        }

        const axisY = yMin <= 0 && yMax >= 0 ? toScreenY(0) : ch;
        const axisX = xMin <= 0 && xMax >= 0 ? toScreenX(0) : 0;
        gctx.strokeStyle = '#94a3b8';
        gctx.lineWidth = 1.5;
        gctx.beginPath();
        if (yMin <= 0 && yMax >= 0) {
          gctx.moveTo(0, axisY);
          gctx.lineTo(cw, axisY);
        }
        if (xMin <= 0 && xMax >= 0) {
          gctx.moveTo(axisX, 0);
          gctx.lineTo(axisX, ch);
        }
        gctx.stroke();

        gctx.fillStyle = '#64748b';
        gctx.textAlign = 'left';
        gctx.fillText('x', cw - 10, Math.max(10, axisY - 4));
        gctx.fillText('y', Math.min(cw - 12, axisX + 4), 10);

        const sampleCount = Math.min(600, Math.max(120, Math.ceil(cw / 2)));
        const outsideMargin = ySpan * 0.1;
        const errors = [];
        plotFunctions.forEach((functionItem, index) => {
          const parsed = prepareMathExpression(functionItem.expr);
          if (!parsed.ast) {
            errors.push('Функция ' + (index + 1) + ': ' + (parsed.error || 'проверьте выражение.'));
            return;
          }
          gctx.strokeStyle = functionItem.color;
          gctx.lineWidth = 2.5;
          gctx.beginPath();
          let isFirstPoint = true;
          let previousY = null;
          for (let sample = 0; sample <= sampleCount; sample += 1) {
            const screenX = (sample / sampleCount) * cw;
            const xValue = xMin + (sample / sampleCount) * xSpan;
            const yValue = safeExpressions.evaluateMathExpression(parsed.ast, { x: xValue });
            if (!Number.isFinite(yValue) || yValue < yMin - outsideMargin || yValue > yMax + outsideMargin
                || (previousY !== null && Math.abs(yValue - previousY) > ySpan * 2)) {
              isFirstPoint = true;
              previousY = null;
              continue;
            }
            const screenY = toScreenY(yValue);
            if (isFirstPoint) {
              gctx.moveTo(screenX, screenY);
              isFirstPoint = false;
            } else {
              gctx.lineTo(screenX, screenY);
            }
            previousY = yValue;
          }
          gctx.stroke();
        });
        status.textContent = errors.join(' ');
      }

      updateRangeInputs();
      renderExtraFunctionControls();
      [xMinInput, xMaxInput, yMinInput, yMaxInput].forEach((input) => input.addEventListener('change', commitRanges));
      exprInput.addEventListener('input', () => {
        plotFunctions[0].expr = exprInput.value;
        savePlotFunctions();
      });
      colorInput.addEventListener('input', () => {
        plotFunctions[0].color = colorInput.value;
        savePlotFunctions();
      });
      body.querySelector('.boo-fg-add').addEventListener('click', (event) => {
        event.stopPropagation();
        if (plotFunctions.length >= 8) {
          status.textContent = 'На одной плоскости можно построить не более восьми функций.';
          return;
        }
        plotFunctions.push({ expr: 'cos(x)', color: defaultColors[plotFunctions.length % defaultColors.length] });
        renderExtraFunctionControls();
        status.textContent = '';
        savePlotFunctions();
      });

      body.querySelectorAll('.boo-fg-p').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          exprInput.value = btn.dataset.e;
          plotFunctions[0].expr = btn.dataset.e;
          savePlotFunctions();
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
      const getMin = () => Number.isFinite(Number(item.data.min)) ? Number(item.data.min) : -5;
      const getMax = () => Number.isFinite(Number(item.data.max)) ? Number(item.data.max) : 5;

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
        const minVal = getMin();
        const maxVal = getMax();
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
        const minVal = getMin();
        const range = Math.max(1, getMax() - minVal);
        const clickedVal = minVal + ((mx - pad) / (rect.width - pad * 2)) * range;

        const ptIdx = item.data.points.findIndex((pt) => {
          const px = pad + ((pt.val - minVal) / range) * (rect.width - pad * 2);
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
        const minVal = getMin();
        const maxVal = getMax();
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
        const curMin = getMin();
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
    } else if (item.widgetType === 'editable_table') {
      const maxRows = 24;
      const maxColumns = 8;
      const normalizeCells = () => {
        if (!Array.isArray(item.data.cells) || !item.data.cells.length) item.data.cells = [['', ''], ['', '']];
        item.data.cells = item.data.cells.slice(0, maxRows).map((row) =>
          (Array.isArray(row) ? row : []).slice(0, maxColumns).map((value) => String(value ?? '').slice(0, 200))
        );
        const columns = Math.max(1, Math.min(maxColumns, ...item.data.cells.map((row) => row.length)));
        item.data.cells.forEach((row) => {
          while (row.length < columns) row.push('');
          row.length = columns;
        });
        item.data.headerRow = item.data.headerRow !== false;
        item.data.alignment = ['left', 'center', 'right'].includes(item.data.alignment) ? item.data.alignment : 'left';
        item.data.tableStyle = ['grid', 'plain'].includes(item.data.tableStyle) ? item.data.tableStyle : 'grid';
        item.data.cellWidth = Math.max(80, Math.min(240, Number(item.data.cellWidth) || 132));
        item.data.rowHeight = Math.max(28, Math.min(80, Number(item.data.rowHeight) || 36));
      };
      normalizeCells();

      const toolbar = document.createElement('div');
      toolbar.className = 'boo-editable-table-toolbar';
      const tableWrap = document.createElement('div');
      tableWrap.className = 'boo-editable-table-wrap';
      const table = document.createElement('table');
      table.className = 'boo-editable-table';
      tableWrap.appendChild(table);
      body.append(toolbar, tableWrap);

      const addAction = (label, action, title) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'boo-editable-table-action';
        button.textContent = label;
        button.title = title || label;
        button.addEventListener('click', (event) => {
          event.stopPropagation();
          if (isReadOnly) return;
          action();
          renderTable();
          saveWidget();
        });
        toolbar.appendChild(button);
        return button;
      };
      const markTableStructureChanged = () => {
        const revisions = Object.values(item.data.cellRevisions || {}).map((revision) => Number(revision?.counter) || 0);
        const cellCounter = Math.max(...revisions, 0);
        item.data.tableStructureRevision = {
          counter: Math.max(cellCounter, Number(item.data.tableStructureRevision?.counter) || 0) + 1,
          actor: String(getCurrentUserId() || 'anonymous') + ':' + LOCAL_TABLE_REPLICA_ID,
        };
      };
      const renderTable = () => {
        normalizeCells();
        table.className = 'boo-editable-table is-' + item.data.tableStyle;
        table.style.setProperty('--boo-table-cell-width', item.data.cellWidth + 'px');
        table.style.setProperty('--boo-table-row-height', item.data.rowHeight + 'px');
        table.style.textAlign = item.data.alignment;
        table.replaceChildren();
        item.data.cells.forEach((row, rowIndex) => {
          const tr = document.createElement('tr');
          row.forEach((value, columnIndex) => {
            const isHeader = item.data.headerRow && rowIndex === 0;
            const cell = document.createElement(isHeader ? 'th' : 'td');
            const editor = document.createElement('div');
            editor.className = 'boo-editable-table-cell';
            editor.contentEditable = isReadOnly ? 'false' : 'true';
            editor.setAttribute('role', 'textbox');
            editor.setAttribute('aria-label', 'Строка ' + (rowIndex + 1) + ', столбец ' + (columnIndex + 1));
            editor.setAttribute('aria-multiline', 'false');
            editor.spellcheck = true;
            editor.textContent = value;
            editor.addEventListener('input', () => {
              const nextValue = String(editor.textContent || '').slice(0, 200);
              if (editor.textContent !== nextValue) editor.textContent = nextValue;
              item.data.cells[rowIndex][columnIndex] = nextValue;
              if (!item.data.cellRevisions) item.data.cellRevisions = {};
              const revisions = Object.values(item.data.cellRevisions).map((revision) => Number(revision?.counter) || 0);
              const structureCounter = Number(item.data.tableStructureRevision?.counter) || 0;
              const counter = Math.max(structureCounter, ...revisions, 0) + 1;
              item.data.cellRevisions[rowIndex + ':' + columnIndex] = {
                counter,
                actor: String(getCurrentUserId() || 'anonymous') + ':' + LOCAL_TABLE_REPLICA_ID,
              };
              saveWidget();
            });
            editor.addEventListener('keydown', (event) => {
              if (event.key !== 'Tab') return;
              event.preventDefault();
              const cells = Array.from(table.querySelectorAll('.boo-editable-table-cell'));
              const currentIndex = cells.indexOf(editor);
              cells[Math.max(0, Math.min(cells.length - 1, currentIndex + (event.shiftKey ? -1 : 1)))]?.focus();
            });
            cell.appendChild(editor);
            tr.appendChild(cell);
          });
          table.appendChild(tr);
        });
      };

      addAction('+ Строка', () => {
        if (item.data.cells.length < maxRows) {
          item.data.cells.push(Array(item.data.cells[0].length).fill(''));
          markTableStructureChanged();
        }
      }, 'Добавить строку');
      addAction('− Строка', () => {
        if (item.data.cells.length > 1) {
          item.data.cells.pop();
          markTableStructureChanged();
        }
      }, 'Удалить последнюю строку');
      addAction('+ Столбец', () => {
        const width = item.data.cells[0]?.length || 1;
        if (width < maxColumns) {
          item.data.cells.forEach((row) => row.push(''));
          markTableStructureChanged();
        }
      }, 'Добавить столбец');
      addAction('− Столбец', () => {
        if ((item.data.cells[0]?.length || 1) > 1) {
          item.data.cells.forEach((row) => row.pop());
          markTableStructureChanged();
        }
      }, 'Удалить последний столбец');
      const headerToggle = addAction(item.data.headerRow ? 'Заголовок: вкл.' : 'Заголовок: выкл.', () => {
        item.data.headerRow = !item.data.headerRow;
        headerToggle.textContent = item.data.headerRow ? 'Заголовок: вкл.' : 'Заголовок: выкл.';
        markTableStructureChanged();
      }, 'Показать или скрыть заголовок');
      addAction('Шире', () => { item.data.cellWidth = Math.min(240, item.data.cellWidth + 12); }, 'Увеличить ширину ячеек');
      addAction('Уже', () => { item.data.cellWidth = Math.max(80, item.data.cellWidth - 12); }, 'Уменьшить ширину ячеек');
      addAction('Выше', () => { item.data.rowHeight = Math.min(80, item.data.rowHeight + 6); }, 'Увеличить высоту строк');
      addAction('Ниже', () => { item.data.rowHeight = Math.max(28, item.data.rowHeight - 6); }, 'Уменьшить высоту строк');
      ['left', 'center', 'right'].forEach((alignment) => {
        const label = { left: '←', center: '↔', right: '→' }[alignment];
        addAction(label, () => { item.data.alignment = alignment; }, 'Выравнивание: ' + alignment);
      });
      addAction(item.data.tableStyle === 'grid' ? 'Сетка' : 'Без сетки', () => {
        item.data.tableStyle = item.data.tableStyle === 'grid' ? 'plain' : 'grid';
      }, 'Переключить стиль таблицы');
      renderTable();
    } else if (item.widgetType === 'python_code') {
      body.classList.add('boo-python-code-widget');
      const toolbar = document.createElement('div');
      toolbar.className = 'boo-python-code-toolbar';
      const title = document.createElement('span');
      title.textContent = 'Python · только текст';
      const copyButton = document.createElement('button');
      copyButton.type = 'button';
      copyButton.className = 'boo-editable-table-action';
      copyButton.textContent = 'Копировать';
      const copyStatus = document.createElement('span');
      copyStatus.className = 'boo-python-code-status';
      copyStatus.setAttribute('role', 'status');
      toolbar.append(title, copyButton, copyStatus);

      const editor = document.createElement('textarea');
      editor.className = 'boo-python-code-editor';
      editor.maxLength = 5000;
      editor.spellcheck = false;
      editor.setAttribute('aria-label', 'Редактируемый фрагмент Python');
      editor.value = String(item.data.code || '').slice(0, 5000);
      const highlighted = document.createElement('pre');
      highlighted.className = 'boo-python-code-highlight';
      highlighted.setAttribute('aria-hidden', 'true');
      const code = document.createElement('code');
      highlighted.appendChild(code);
      body.append(toolbar, highlighted, editor);

      const escapeCodeToken = (value) => value.replace(/[&<>"]/g, (character) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
      }[character]));
      const updateHighlight = () => {
        const source = editor.value;
        const tokenPattern = /#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|True|try|while|with|yield)\b|\b(?:abs|all|any|dict|enumerate|float|int|len|list|max|min|print|range|round|set|str|sum|tuple|zip)\b|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b/g;
        let output = '';
        let cursor = 0;
        for (const match of source.matchAll(tokenPattern)) {
          output += escapeCodeToken(source.slice(cursor, match.index));
          const token = match[0];
          const className = token.startsWith('#') ? 'comment'
            : token.startsWith('"') || token.startsWith("'") ? 'string'
              : /^(and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|True|try|while|with|yield)$/.test(token) ? 'keyword'
                : /^(abs|all|any|dict|enumerate|float|int|len|list|max|min|print|range|round|set|str|sum|tuple|zip)$/.test(token) ? 'builtin'
                  : /^\d/.test(token) ? 'number' : 'name';
          output += '<span class="boo-python-token-' + className + '">' + escapeCodeToken(token) + '</span>';
          cursor = match.index + token.length;
        }
        code.innerHTML = output + escapeCodeToken(source.slice(cursor)) + '\n';
        highlighted.scrollTop = editor.scrollTop;
        highlighted.scrollLeft = editor.scrollLeft;
      };
      editor.addEventListener('input', () => {
        item.data.code = editor.value.slice(0, 5000);
        updateHighlight();
        saveWidget();
      });
      editor.addEventListener('scroll', () => {
        highlighted.scrollTop = editor.scrollTop;
        highlighted.scrollLeft = editor.scrollLeft;
      });
      copyButton.addEventListener('click', async (event) => {
        event.stopPropagation();
        try {
          await navigator.clipboard.writeText(editor.value);
          copyStatus.textContent = 'Скопировано';
        } catch (_) {
          editor.focus();
          editor.select();
          const copied = document.execCommand('copy');
          copyStatus.textContent = copied ? 'Скопировано' : 'Выделите код и скопируйте';
        }
        setTimeout(() => { copyStatus.textContent = ''; }, 1800);
      });
      editor.addEventListener('keydown', (event) => {
        if (event.key !== 'Tab') return;
        event.preventDefault();
        const start = editor.selectionStart;
        const end = editor.selectionEnd;
        editor.setRangeText('    ', start, end, 'end');
        editor.dispatchEvent(new Event('input', { bubbles: true }));
      });
      updateHighlight();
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

  function getStrokeScreenBounds(s, activeRect = getActiveTaskContentRect()) {
    if (!s.points || s.points.length === 0) return null;
    const pts = s.type === 'connector'
      ? getConnectorScreenPoints(s, activeRect)
      : s.points.map((p) => pointToScreen(p, s, activeRect));

    if (s.type === 'image') {
      const rect = getRotatedImageScreenRect(s, activeRect);
      if (!rect) return null;
      const cosine = Math.abs(Math.cos(rect.rotation));
      const sine = Math.abs(Math.sin(rect.rotation));
      const width = rect.width * cosine + rect.height * sine;
      const height = rect.width * sine + rect.height * cosine;
      return {
        x: rect.centerX - width / 2,
        y: rect.centerY - height / 2,
        width,
        height,
      };
    }

    if (s.type === 'note') {
      const p1 = pts[0];
      if (!p1) return null;
      return {
        x: p1.x,
        y: p1.y,
        width: (s.width || 190) * viewScale,
        height: (s.height || 130) * viewScale
      };
    }

    if (s.type === 'stamp') {
      const p1 = pts[0];
      if (!p1) return null;
      const sc = (s.stampScale || 1.0) * viewScale;
      return {
        x: p1.x,
        y: p1.y,
        width: 160 * sc,
        height: 42 * sc
      };
    }

    if (s.type === 'image' || s.type === 'shape' || s.type === 'widget' || s.type === 'math') {
      const [p1, p2] = pts;
      if (!p1 || !p2) return null;
      const x = Math.min(p1.x, p2.x);
      const y = Math.min(p1.y, p2.y);
      const width = Math.max(6, Math.abs(p2.x - p1.x));
      const height = Math.max(6, Math.abs(p2.y - p1.y));
      return { x, y, width, height };
    }

    if (s.type === 'text') {
      const p = pts[0];
      const fSize = Math.max(12, Number(s.fontSize) || 20) * viewScale;
      const approxW = Math.max(20, (s.text?.length || 1) * fSize * 0.6);
      const approxH = fSize * 1.3;
      return { x: p.x, y: p.y, width: approxW, height: approxH };
    }

    // Freehand stroke / highlighter / polyline
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    pts.forEach((p) => {
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x);
      maxY = Math.max(maxY, p.y);
    });
    const pad = Math.max(4, (s.width || 3) * viewScale / 2);
    return {
      x: minX - pad,
      y: minY - pad,
      width: Math.max(8, maxX - minX + pad * 2),
      height: Math.max(8, maxY - minY + pad * 2),
    };
  }

  function getRotatedImageScreenRect(image, activeRect = getActiveTaskContentRect()) {
    if (!Array.isArray(image?.points) || image.points.length < 2) return null;
    const [start, end] = image.points.slice(0, 2).map((point) => pointToScreen(point, image, activeRect));
    if (!start || !end) return null;
    return getRotatedRectGeometry(start, end, image.rotation);
  }

  function getRotatedRectGeometry(start, end, rotationDegrees = 0) {
    const rotation = (Number(rotationDegrees) || 0) * Math.PI / 180;
    const cosine = Math.cos(rotation);
    const sine = Math.sin(rotation);
    const deltaX = end.x - start.x;
    const deltaY = end.y - start.y;

    // Endpoints rotate with the object. Undo that rotation to recover its local dimensions.
    const width = Math.abs(deltaX * cosine + deltaY * sine);
    const height = Math.abs(-deltaX * sine + deltaY * cosine);
    return {
      centerX: (start.x + end.x) / 2,
      centerY: (start.y + end.y) / 2,
      width,
      height,
      rotation,
    };
  }

  function viewportPointToStrokePoint(point, stroke, previousPoint = {}) {
    const world = viewportToWorld(point.x, point.y);
    if (stroke?.space) {
      const origin = canvasDocumentOrigin();
      const x = origin.left + world.x;
      const y = origin.top + world.y;
      return {
        ...previousPoint,
        x,
        y,
        rx: (x - stroke.space.left) / Math.max(stroke.space.width, 1),
        ry: (y - stroke.space.top) / Math.max(stroke.space.height, 1),
      };
    }
    const result = { ...previousPoint, x: world.x, y: world.y };
    delete result.rx;
    delete result.ry;
    return result;
  }

  function connectorAttachmentTarget(attachment, connector) {
    if (!attachment?.objectId || !connector) return null;
    return strokes.find((stroke) => (
      String(stroke.id) === String(attachment.objectId)
      && String(stroke.page_id || currentPageId) === String(connector.page_id || currentPageId)
      && stroke.type !== 'connector'
      && !isEraserMask(stroke)
    )) || null;
  }

  function resolveConnectorAttachmentViewport(attachment, connector, activeRect) {
    const target = connectorAttachmentTarget(attachment, connector);
    if (!target) return null;
    const u = Math.max(0, Math.min(1, Number(attachment.u)));
    const v = Math.max(0, Math.min(1, Number(attachment.v)));
    if (!Number.isFinite(u) || !Number.isFinite(v)) return null;

    if (target.type === 'image') {
      const rect = getRotatedImageScreenRect(target, activeRect);
      if (!rect) return null;
      const localX = (u - 0.5) * rect.width;
      const localY = (v - 0.5) * rect.height;
      const cosine = Math.cos(rect.rotation);
      const sine = Math.sin(rect.rotation);
      return {
        x: rect.centerX + localX * cosine - localY * sine,
        y: rect.centerY + localX * sine + localY * cosine,
      };
    }

    const bounds = getStrokeScreenBounds(target, activeRect);
    if (!bounds) return null;
    return { x: bounds.x + u * bounds.width, y: bounds.y + v * bounds.height };
  }

  function connectorAttachmentFromViewport(target, point, activeRect) {
    if (!target || target.type === 'connector' || isEraserMask(target)) return null;
    let u;
    let v;
    let width;
    let height;
    if (target.type === 'image') {
      const rect = getRotatedImageScreenRect(target, activeRect);
      if (!rect) return null;
      const dx = point.x - rect.centerX;
      const dy = point.y - rect.centerY;
      const localX = dx * Math.cos(rect.rotation) + dy * Math.sin(rect.rotation);
      const localY = -dx * Math.sin(rect.rotation) + dy * Math.cos(rect.rotation);
      u = localX / Math.max(rect.width, 1) + 0.5;
      v = localY / Math.max(rect.height, 1) + 0.5;
      width = rect.width;
      height = rect.height;
    } else {
      const bounds = getStrokeScreenBounds(target, activeRect);
      if (!bounds) return null;
      u = (point.x - bounds.x) / Math.max(bounds.width, 1);
      v = (point.y - bounds.y) / Math.max(bounds.height, 1);
      width = bounds.width;
      height = bounds.height;
    }

    u = Math.max(0, Math.min(1, u));
    v = Math.max(0, Math.min(1, v));
    const edgeDistances = [
      { edge: 'left', distance: u * width },
      { edge: 'right', distance: (1 - u) * width },
      { edge: 'top', distance: v * height },
      { edge: 'bottom', distance: (1 - v) * height },
    ].sort((a, b) => a.distance - b.distance);
    if (edgeDistances[0].edge === 'left') u = 0;
    else if (edgeDistances[0].edge === 'right') u = 1;
    else if (edgeDistances[0].edge === 'top') v = 0;
    else v = 1;
    return { objectId: String(target.id), u, v };
  }

  function getConnectorScreenPoints(stroke, activeRect = getActiveTaskContentRect()) {
    if (!Array.isArray(stroke?.points)) return [];
    const attachments = stroke.connectorAnchors || {};
    return stroke.points.map((point, index) => {
      const endName = index === 0 ? 'start' : (index === 1 ? 'end' : '');
      const attachment = endName ? attachments[endName] : null;
      if (!attachment) return pointToScreen(point, stroke, activeRect);

      const resolved = resolveConnectorAttachmentViewport(attachment, stroke, activeRect);
      if (resolved) {
        const materialized = viewportPointToStrokePoint(resolved, stroke, point);
        stroke.points[index] = materialized;
        attachment.lastPoint = { ...materialized };
        return resolved;
      }

      if (attachment.lastPoint && typeof attachment.lastPoint === 'object') {
        stroke.points[index] = { ...attachment.lastPoint };
        return pointToScreen(stroke.points[index], stroke, activeRect);
      }
      return pointToScreen(point, stroke, activeRect);
    });
  }

  function detachConnectorsFromTargets(targetIds, options = {}) {
    const deletedIds = new Set(Array.from(targetIds || []).map(String));
    if (!deletedIds.size) return [];
    const excludedIds = new Set(Array.from(options.excludeIds || []).map(String));
    const activeRect = getActiveTaskContentRect();
    const affected = strokes.filter((stroke) => {
      if (stroke.type !== 'connector' || excludedIds.has(String(stroke.id))) return false;
      const anchors = stroke.connectorAnchors || {};
      return ['start', 'end'].some((end) => deletedIds.has(String(anchors[end]?.objectId || '')));
    });
    if (!affected.length) return [];

    // Materialize the final endpoint positions while targets still exist.
    affected.forEach((connector) => getConnectorScreenPoints(connector, activeRect));
    const before = affected.map(cloneBoardHistoryStroke);
    affected.forEach((connector) => {
      const anchors = connector.connectorAnchors || {};
      ['start', 'end'].forEach((end) => {
        if (deletedIds.has(String(anchors[end]?.objectId || ''))) delete anchors[end];
      });
      if (!anchors.start && !anchors.end) delete connector.connectorAnchors;
    });
    if (options.recordHistory !== false) recordBoardHistoryMutation(before, affected);
    if (options.sync !== false) realtimeSyncAdapter?.onStrokesUpdate?.(affected);
    if (options.persist !== false) {
      dirty = true;
      saveLocal();
      scheduleSave({ reason: 'connector-detach', objectIds: affected.map((stroke) => stroke.id) });
    }
    return affected;
  }

  const IMAGE_ANNOTATION_TYPES = new Set(['text', 'stroke', 'pen', 'pencil', 'brush', 'highlighter', 'shape', 'connector']);

  function isImageAnnotation(stroke) {
    return Boolean(stroke && IMAGE_ANNOTATION_TYPES.has(String(stroke.type || '').toLowerCase())
      && Array.isArray(stroke.points) && stroke.points.length > 0);
  }

  function getAttachedImage(stroke, source = strokes) {
    const imageId = String(stroke?.imageAttachment?.imageId || '');
    if (!imageId) return null;
    return (source || []).find((item) => String(item?.id || '') === imageId && item.type === 'image') || null;
  }

  function attachmentPointFromWorld(point, stroke, image, activeRect) {
    const frame = getRotatedImageScreenRect(image, activeRect);
    if (!frame || frame.width < 1 || frame.height < 1) return null;
    const screenPoint = pointToScreen(point, stroke, activeRect);
    const dx = screenPoint.x - frame.centerX;
    const dy = screenPoint.y - frame.centerY;
    const cosine = Math.cos(frame.rotation);
    const sine = Math.sin(frame.rotation);
    const localX = dx * cosine + dy * sine;
    const localY = -dx * sine + dy * cosine;
    return { u: 0.5 + localX / frame.width, v: 0.5 + localY / frame.height };
  }

  function imageAttachmentWorldPoint(position, stroke, image, activeRect) {
    const frame = getRotatedImageScreenRect(image, activeRect);
    if (!frame || !Number.isFinite(Number(position?.u)) || !Number.isFinite(Number(position?.v))) return null;
    const localX = (Number(position.u) - 0.5) * frame.width;
    const localY = (Number(position.v) - 0.5) * frame.height;
    const cosine = Math.cos(frame.rotation);
    const sine = Math.sin(frame.rotation);
    const viewportPoint = {
      x: frame.centerX + localX * cosine - localY * sine,
      y: frame.centerY + localX * sine + localY * cosine,
    };
    const worldPoint = viewportToWorld(viewportPoint.x, viewportPoint.y);
    const roundWorld = (value) => Math.round(value * 10000) / 10000;
    if (!stroke.space) return { x: roundWorld(worldPoint.x), y: roundWorld(worldPoint.y) };
    const origin = canvasDocumentOrigin();
    const x = roundWorld(origin.left + worldPoint.x);
    const y = roundWorld(origin.top + worldPoint.y);
    return {
      x,
      y,
      rx: (x - stroke.space.left) / Math.max(stroke.space.width, 1),
      ry: (y - stroke.space.top) / Math.max(stroke.space.height, 1),
    };
  }

  function isAttachedAnnotationBeingTransformed(stroke) {
    return Boolean(isPointerDown && ['move', 'resize', 'rotate'].includes(interactionMode)
      && selectedIds.has(String(stroke?.id || '')));
  }

  function canSyncImageAnnotation(stroke) {
    return stroke?.layer !== 'teacher' || isReviewMode || isTeacherDraftMode;
  }

  function updateImageAttachmentFromPoints(stroke) {
    if (!stroke?.imageAttachment || !Array.isArray(stroke.points)) return false;
    const image = getAttachedImage(stroke);
    if (!image) return false;
    const activeRect = getActiveTaskContentRect();
    const positions = stroke.points.map((point) => attachmentPointFromWorld(point, stroke, image, activeRect));
    if (positions.some((position) => !position)) return false;
    stroke.imageAttachment.points = positions;
    const frame = getRotatedImageScreenRect(image, activeRect);
    const baseWidth = Math.max(1, frame.width / Math.max(viewScale, 0.1));
    if (Number.isFinite(Number(stroke.width))) stroke.imageAttachment.widthRatio = Number(stroke.width) / baseWidth;
    if (Number.isFinite(Number(stroke.fontSize))) stroke.imageAttachment.fontSizeRatio = Number(stroke.fontSize) / baseWidth;
    return true;
  }

  function materializeImageAttachments(activeRect = getActiveTaskContentRect(), source = strokes) {
    if (!Array.isArray(source) || !source.length) return;
    const byId = new Map(source.map((stroke) => [String(stroke.id || ''), stroke]));
    source.forEach((stroke) => {
      const attachment = stroke?.imageAttachment;
      if (!attachment || !Array.isArray(attachment.points) || !isImageAnnotation(stroke)
        || isAttachedAnnotationBeingTransformed(stroke)) return;
      const image = byId.get(String(attachment.imageId || ''));
      if (!image || image.type !== 'image' || String(image.page_id || currentPageId) !== String(stroke.page_id || currentPageId)) {
        delete stroke.imageAttachment;
        return;
      }
      const nextPoints = stroke.points.map((point, index) => {
        const mapped = imageAttachmentWorldPoint(attachment.points[index], stroke, image, activeRect);
        return mapped ? { ...point, ...mapped } : point;
      });
      if (nextPoints.some((point) => !point)) return;
      stroke.points = nextPoints;
      const frame = getRotatedImageScreenRect(image, activeRect);
      const baseWidth = Math.max(1, frame.width / Math.max(viewScale, 0.1));
      if (Number.isFinite(Number(attachment.widthRatio))) {
        stroke.width = Number(attachment.widthRatio) * baseWidth;
      }
      if (Number.isFinite(Number(attachment.fontSizeRatio))) {
        stroke.fontSize = Number(attachment.fontSizeRatio) * baseWidth;
      }
      invalidateStrokeBounds(stroke);
    });
  }

  function drawImageAttachmentRelations(activeRect) {
    if (!ctx) return;
    const byId = new Map(strokes.map((stroke) => [String(stroke.id || ''), stroke]));
    strokes.forEach((stroke) => {
      if (!stroke?.imageAttachment || !stroke.points?.length) return;
      const image = byId.get(String(stroke.imageAttachment.imageId || ''));
      if (!image || image.type !== 'image') return;
      const childPoint = pointToScreen(stroke.points[0], stroke, activeRect);
      const frame = getRotatedImageScreenRect(image, activeRect);
      if (!frame) return;
      ctx.save();
      if (selectedIds.has(String(stroke.id)) || selectedIds.has(String(image.id))) {
        ctx.strokeStyle = 'rgba(37, 99, 235, 0.62)';
        ctx.lineWidth = 1.25;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(childPoint.x, childPoint.y);
        ctx.lineTo(frame.centerX, frame.centerY);
        ctx.stroke();
      }
      ctx.fillStyle = '#2563eb';
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(childPoint.x, childPoint.y, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    });
  }

  function attachSelectedAnnotationsToImage(imageId = '') {
    if (isReadOnly) return false;
    const selected = getLiveSelectedStrokes();
    const images = selected.filter((stroke) => stroke.type === 'image');
    const targetImage = imageId
      ? strokes.find((stroke) => String(stroke.id || '') === String(imageId) && stroke.type === 'image')
      : (images.length === 1 ? images[0] : null);
    const annotations = selected.filter(isImageAnnotation);
    if (!targetImage || !annotations.length || images.length > 1 || selected.some((stroke) => stroke !== targetImage && !isImageAnnotation(stroke))) return false;
    if (getObjectInteractionBlockMessage([...annotations, targetImage].map((stroke) => stroke.id))) return false;

    materializeImageAttachments();
    const activeRect = getActiveTaskContentRect();
    const frame = getRotatedImageScreenRect(targetImage, activeRect);
    if (!frame || frame.width < 1 || frame.height < 1) return false;
    const candidates = annotations.filter((stroke) => String(stroke.imageAttachment?.imageId || '') !== String(targetImage.id));
    if (!candidates.length) return false;
    const before = candidates.map(cloneBoardHistoryStroke);
    candidates.forEach((stroke) => {
      const points = stroke.points.map((point) => attachmentPointFromWorld(point, stroke, targetImage, activeRect));
      if (points.some((point) => !point)) return;
      const baseWidth = Math.max(1, frame.width / Math.max(viewScale, 0.1));
      stroke.imageAttachment = {
        imageId: String(targetImage.id),
        points,
        ...(Number.isFinite(Number(stroke.width)) ? { widthRatio: Number(stroke.width) / baseWidth } : {}),
        ...(Number.isFinite(Number(stroke.fontSize)) ? { fontSizeRatio: Number(stroke.fontSize) / baseWidth } : {}),
      };
    });
    const attached = candidates.filter((stroke) => stroke.imageAttachment?.imageId === String(targetImage.id));
    if (!attached.length) return false;
    recordBoardHistoryMutation(before.filter((stroke) => attached.some((item) => String(item.id) === String(stroke.id))), attached);
    dirty = true;
    saveLocal();
    redraw();
    updateSelectionBox();
    scheduleSave({ reason: 'image-annotation-attach', objectIds: attached.map((stroke) => stroke.id) });
    const syncable = attached.filter(canSyncImageAnnotation);
    if (syncable.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncable);
    notifyDocumentChange('image-annotation-attach', attached.map((stroke) => stroke.id));
    return true;
  }

  function detachSelectedAnnotationsFromImages() {
    if (isReadOnly) return false;
    materializeImageAttachments();
    const selected = getLiveSelectedStrokes();
    const selectedImageIds = new Set(selected.filter((stroke) => stroke.type === 'image').map((stroke) => String(stroke.id)));
    const selectedIdsSet = new Set(selected.map((stroke) => String(stroke.id)));
    const annotations = strokes.filter((stroke) => stroke?.imageAttachment
      && (selectedIdsSet.has(String(stroke.id)) || selectedImageIds.has(String(stroke.imageAttachment.imageId))));
    if (!annotations.length || getObjectInteractionBlockMessage(annotations.map((stroke) => stroke.id))) return false;
    const before = annotations.map(cloneBoardHistoryStroke);
    annotations.forEach((stroke) => { delete stroke.imageAttachment; });
    recordBoardHistoryMutation(before, annotations);
    dirty = true;
    saveLocal();
    redraw();
    updateSelectionBox();
    scheduleSave({ reason: 'image-annotation-detach', objectIds: annotations.map((stroke) => stroke.id) });
    const syncable = annotations.filter(canSyncImageAnnotation);
    if (syncable.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncable);
    notifyDocumentChange('image-annotation-detach', annotations.map((stroke) => stroke.id));
    return true;
  }

  function detachAnnotationsForImages(imageIds, excludedIds = new Set()) {
    materializeImageAttachments();
    const ids = new Set((imageIds || []).map(String));
    const annotations = strokes.filter((stroke) => stroke?.imageAttachment
      && ids.has(String(stroke.imageAttachment.imageId || ''))
      && !excludedIds.has(String(stroke.id || '')));
    const before = annotations.map(cloneBoardHistoryStroke);
    annotations.forEach((stroke) => { delete stroke.imageAttachment; });
    return { before, after: annotations };
  }

  function invalidateStrokeBounds(stroke) {
    if (stroke) delete stroke._bounds;
  }

  function getSelectionScreenBox() {
    expandSelectedGroups();
    if (selectedIds.size === 0) return null;
    const activeRect = getActiveTaskContentRect();
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    let found = 0;

    selectedIds.forEach((id) => {
      const s = strokes.find((item) => item.id === id);
      if (!s) return;
      const b = getStrokeScreenBounds(s, activeRect);
      if (b) {
        minX = Math.min(minX, b.x);
        minY = Math.min(minY, b.y);
        maxX = Math.max(maxX, b.x + b.width);
        maxY = Math.max(maxY, b.y + b.height);
        found++;
      }
    });

    if (found === 0) return null;
    return {
      x: minX,
      y: minY,
      width: Math.max(10, maxX - minX),
      height: Math.max(10, maxY - minY),
    };
  }

  function objectLockKey(pageId, objectId) {
    return `${String(pageId || 'page_1')}\u0000${String(objectId || '')}`;
  }

  function getRemoteObjectLock(objectId, pageId = currentPageId) {
    const key = objectLockKey(pageId, objectId);
    const lock = remoteObjectLocks.get(key);
    if (lock && Number(lock.expires_at) > 0 && Number(lock.expires_at) <= Date.now()) {
      remoteObjectLocks.delete(key);
      return null;
    }
    return lock || null;
  }

  function getObjectInteractionBlockMessage(objectIds = Array.from(selectedIds)) {
    if (activeObjectInteraction) {
      return 'Дождитесь завершения синхронизации объекта';
    }
    for (const id of objectIds) {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      const lock = getRemoteObjectLock(id, stroke?.page_id || currentPageId);
      if (lock && lock.token !== activeObjectInteraction?.token) {
        return `${lock.name || 'Участник'} сейчас редактирует этот объект`;
      }
    }
    return '';
  }

  function showObjectInteractionMessage(message) {
    realtimeSyncAdapter?.onObjectInteractionDenied?.(message);
  }

  function clearObjectInteractionTimers(interaction) {
    if (!interaction) return;
    if (interaction.acquireTimer) clearTimeout(interaction.acquireTimer);
    if (interaction.renewTimer) clearInterval(interaction.renewTimer);
    if (interaction.releaseTimer) clearTimeout(interaction.releaseTimer);
    interaction.acquireTimer = null;
    interaction.renewTimer = null;
    interaction.releaseTimer = null;
  }

  function restoreObjectInteraction(interaction) {
    const before = Array.isArray(interaction?.before) ? interaction.before : [];
    const confirmed = interaction?.confirmed instanceof Map ? interaction.confirmed : new Map();
    if (before.length || confirmed.size) {
      const replacements = new Map(before.map((stroke) => [String(stroke.id), stroke]));
      confirmed.forEach((stroke, id) => replacements.set(String(id), stroke));
      strokes = strokes.map((stroke) => {
        const snapshot = replacements.get(String(stroke.id));
        return snapshot ? JSON.parse(JSON.stringify(snapshot)) : stroke;
      });
      getActivePage().strokes = strokes;
    }
    if (selectionSyncTimer !== null) clearTimeout(selectionSyncTimer);
    selectionSyncTimer = null;
    selectionSyncPending = false;
    interactionMode = null;
    isPointerDown = false;
    moveSnapshot = null;
    resizeSnapshot = null;
    rotateSnapshot = null;
    resizeHandle = null;
    selectionHistoryBefore = null;
    moveEraserMaskIds.clear();
    moveLockedIds.clear();
    moveFrameMemberIds.clear();
    activeObjectInteraction = null;
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
  }

  function denyObjectInteraction(interaction, message) {
    if (!interaction || activeObjectInteraction !== interaction) return;
    const needsRelease = interaction.status === 'acquired' || interaction.status === 'pending';
    clearObjectInteractionTimers(interaction);
    restoreObjectInteraction(interaction);
    if (needsRelease) realtimeSyncAdapter?.onObjectInteractionCancel?.(interaction);
    if (message) showObjectInteractionMessage(message);
  }

  function finishObjectInteractionLease(interaction, cancelled = false) {
    if (!interaction || activeObjectInteraction !== interaction) return;
    clearObjectInteractionTimers(interaction);
    interaction.finished = true;
    interaction.cancelled = Boolean(cancelled);
    if (interaction.status === 'acquired') {
      interaction.status = 'releasing';
      realtimeSyncAdapter?.onObjectInteractionEnd?.({
        token: interaction.token,
        page_id: interaction.page_id,
        object_ids: interaction.object_ids,
        cancelled,
      });
      interaction.releaseTimer = setTimeout(() => {
        if (activeObjectInteraction !== interaction || interaction.status !== 'releasing') return;
        reconcileRejectedInteractionHistory(interaction);
        restoreObjectInteraction(interaction);
        showObjectInteractionMessage('Изменение не получило подтверждение сервера и было отменено');
      }, 17000);
      return;
    }
    if (interaction.status === 'pending') {
      interaction.finished = true;
      interaction.cancelled = Boolean(cancelled);
      return;
    }
    activeObjectInteraction = null;
    updateSelectionBox();
  }

  function commitFinishedObjectInteraction(interaction) {
    if (!interaction || activeObjectInteraction !== interaction || !interaction.finished) return;
    const updated = interaction.finalUpdated || [];
    if (!updated.length) {
      selectionHistoryBefore = null;
      moveEraserMaskIds.clear();
      moveLockedIds.clear();
      finishObjectInteractionLease(interaction, true);
      return;
    }
    if (interaction.recordHistory !== false) {
      updated.forEach(updateImageAttachmentFromPoints);
      recordBoardHistoryMutation(interaction.finalHistoryBefore || [], updated);
    }
    selectionHistoryBefore = null;
    dirty = true;
    saveLocal();
    scheduleSave();
    syncSelectedStrokes(true);
    moveEraserMaskIds.clear();
    moveLockedIds.clear();
    finishObjectInteractionLease(interaction, false);
  }

  function beginObjectInteraction(mode, snapshot, additionalIds = []) {
    const selectedObjectIds = Array.from(new Set([...selectedIds, ...additionalIds])).filter((id) => snapshot?.has(id)
      && canSelectStroke(strokes.find((stroke) => String(stroke.id) === String(id))));
    if (!selectedObjectIds.length) return true;
    const message = getObjectInteractionBlockMessage(selectedObjectIds);
    if (message) {
      showObjectInteractionMessage(message);
      return false;
    }

    const firstStroke = strokes.find((stroke) => String(stroke.id) === String(selectedObjectIds[0]));
    const pageId = String(firstStroke?.page_id || currentPageId || 'page_1');
    const selectedPages = new Set(selectedObjectIds.map((id) => {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      return String(stroke?.page_id || currentPageId || 'page_1');
    }));
    if (selectedPages.size !== 1 || selectedObjectIds.length > 100) {
      showObjectInteractionMessage(selectedPages.size !== 1
        ? 'Объекты с разных страниц нельзя изменять одновременно'
        : 'Выберите не более 100 объектов для одного действия');
      return false;
    }
    const objectIds = selectedObjectIds.filter((id) => {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      return String(stroke?.page_id || currentPageId || 'page_1') === pageId;
    }).map(String);
    const interaction = {
      token: `interaction-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`,
      mode,
      page_id: pageId,
      object_ids: objectIds,
      before: (selectionHistoryBefore || []).map(cloneBoardHistoryStroke),
      confirmed: new Map(),
      status: 'local',
      finished: false,
      finalUpdated: null,
      finalHistoryBefore: null,
    };
    activeObjectInteraction = interaction;
    const requestSent = realtimeSyncAdapter?.onObjectInteractionStart?.(interaction);
    if (requestSent === false) {
      activeObjectInteraction = null;
      showObjectInteractionMessage('Для изменения объекта требуется подключение к уроку');
      return false;
    }
    if (requestSent !== true) return true;

    interaction.status = 'pending';
    interaction.acquireTimer = setTimeout(() => {
      if (activeObjectInteraction === interaction && interaction.status === 'pending') {
        denyObjectInteraction(interaction, 'Не удалось получить временный доступ к объекту. Повторите действие.');
      }
    }, 5000);
    return true;
  }

  function abortObjectInteractionStart() {
    interactionMode = null;
    isPointerDown = false;
    moveSnapshot = null;
    resizeSnapshot = null;
    rotateSnapshot = null;
    resizeHandle = null;
    selectionHistoryBefore = null;
    moveEraserMaskIds.clear();
    moveLockedIds.clear();
    moveFrameMemberIds.clear();
    updateSelectionBox();
  }

  function applyRemoteObjectLock(payload) {
    if (!payload || Number(payload.lesson_id) !== Number(window.trainerOsConfig?.lesson_id || payload.lesson_id)) return;
    const now = Date.now();
    remoteObjectLocks.forEach((lock, key) => {
      if (Number(lock?.expires_at) > 0 && Number(lock.expires_at) <= now) remoteObjectLocks.delete(key);
    });
    const action = String(payload.action || '');
    const pageId = String(payload.page_id || 'page_1');
    const objectIds = Array.isArray(payload.object_ids) ? payload.object_ids.map(String) : [];
    const token = String(payload.token || '');
    const userId = String(payload.user_id || '');
    const isRelease = action === 'released' || action === 'cancel';

    if (isRelease) {
      objectIds.forEach((id) => {
        const key = objectLockKey(pageId, id);
        const current = remoteObjectLocks.get(key);
        if (!token || !current || current.token === token) remoteObjectLocks.delete(key);
      });
    } else if (action === 'acquired' || action === 'renewed') {
      const lock = {
        token,
        user_id: userId,
        name: String(payload.name || 'Участник'),
        expires_at: Number(payload.expires_at) || 0,
      };
      objectIds.forEach((id) => remoteObjectLocks.set(objectLockKey(pageId, id), lock));
    }

    const interaction = activeObjectInteraction;
    if (interaction && token && interaction.token === token) {
      if (action === 'acquired' || action === 'renewed') {
        if (interaction.status === 'pending') {
          clearTimeout(interaction.acquireTimer);
          interaction.acquireTimer = null;
          interaction.status = 'acquired';
          interaction.renewTimer = setInterval(() => {
            if (activeObjectInteraction !== interaction || interaction.status !== 'acquired') return;
            realtimeSyncAdapter?.onObjectInteractionRenew?.(interaction);
          }, 7000);
          if (interaction.finished) commitFinishedObjectInteraction(interaction);
          else if (selectionSyncPending) syncSelectedStrokes(true);
        }
      } else if (action === 'denied') {
        if (interaction.status === 'releasing') {
          interaction.object_ids.forEach((id) => {
            const key = objectLockKey(interaction.page_id, id);
            if (remoteObjectLocks.get(key)?.token === interaction.token) remoteObjectLocks.delete(key);
          });
          realtimeSyncAdapter?.onObjectInteractionCancel?.(interaction);
          reconcileRejectedInteractionHistory(interaction);
          restoreObjectInteraction(interaction);
          showObjectInteractionMessage(String(payload.message || 'Временный доступ к объекту завершился'));
        } else {
          denyObjectInteraction(interaction, String(payload.message || 'Объект занят другим участником'));
        }
      } else if (isRelease) {
        clearObjectInteractionTimers(interaction);
        if (interaction.status === 'releasing' || interaction.cancelled) {
          activeObjectInteraction = null;
          updateSelectionBox();
        } else {
          denyObjectInteraction(interaction, 'Временный доступ к объекту завершился. Повторите действие.');
        }
      }
    }
    updateSelectionBox();
  }

  function updateSelectionBox() {
    notifySelectionChange();
    if (!selectionBox) return;
    if (isReadOnly || tool !== 'select' || selectedIds.size === 0) {
      selectionBox.style.display = 'none';
      if (contextBar) contextBar.style.display = 'none';
      return;
    }

    const box = getSelectionScreenBox();
    if (!box) {
      selectionBox.style.display = 'none';
      if (contextBar) contextBar.style.display = 'none';
      return;
    }

    selectionBox.style.display = 'block';
    selectionBox.style.left = `${box.x - 4}px`;
    selectionBox.style.top = `${box.y - 4}px`;
    selectionBox.style.width = `${box.width + 8}px`;
    selectionBox.style.height = `${box.height + 8}px`;

    const lockedBy = Array.from(selectedIds).map((id) => {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      return getRemoteObjectLock(id, stroke?.page_id || currentPageId);
    }).find((lock) => lock && lock.token !== activeObjectInteraction?.token);
    selectionBox.title = lockedBy ? `${lockedBy.name || 'Участник'} сейчас редактирует объект` : '';

    updateContextBar();
  }

  // --- Hit Testing ---

  function hitTest(screenX, screenY, radius = 0) {
    const activeRect = getActiveTaskContentRect();
    const pad = Math.max(12, radius);
    for (let i = strokes.length - 1; i >= 0; i--) {
      const s = strokes[i];
      if (s === currentStroke) continue;
      if (!canSelectStroke(s)) continue;
      const bounds = getStrokeScreenBounds(s, activeRect);
      if (!bounds) continue;

      if (screenX >= bounds.x - pad && screenX <= bounds.x + bounds.width + pad &&
          screenY >= bounds.y - pad && screenY <= bounds.y + bounds.height + pad) {

        if (s.type === 'image') {
          const rect = getRotatedImageScreenRect(s, activeRect);
          if (!rect) continue;
          const deltaX = screenX - rect.centerX;
          const deltaY = screenY - rect.centerY;
          const localX = deltaX * Math.cos(rect.rotation) + deltaY * Math.sin(rect.rotation);
          const localY = -deltaX * Math.sin(rect.rotation) + deltaY * Math.cos(rect.rotation);
          if (Math.abs(localX) <= rect.width / 2 + pad && Math.abs(localY) <= rect.height / 2 + pad) return s;
          continue;
        }

        if (s.type === 'shape' && (s.shape === 'line' || s.shape === 'arrow')) {
          const p1 = pointToScreen(s.points[0], s, activeRect);
          const p2 = pointToScreen(s.points[1], s, activeRect);
          if (distToSegment({ x: screenX, y: screenY }, p1, p2) <= Math.max(12, pad)) return s;
          continue;
        }

        if (s.type === 'connector') {
          const points = getConnectorScreenPoints(s, activeRect);
          if (points.length >= 2 && distToSegment({ x: screenX, y: screenY }, points[0], points[1]) <= Math.max(pad, (s.width || 3) * viewScale)) return s;
          continue;
        }

        if (s.type === 'stroke' || !s.type) {
          const pts = s.points.map((p) => pointToScreen(p, s, activeRect));
          const hitRadius = Math.max(12, (s.width || 3) * viewScale, pad);
          if (pts.length === 1) {
            if (Math.hypot(screenX - pts[0].x, screenY - pts[0].y) <= hitRadius) return s;
            continue;
          }
          let hit = false;
          for (let j = 0; j < pts.length - 1; j++) {
            if (distToSegment({ x: screenX, y: screenY }, pts[j], pts[j + 1]) <= hitRadius) {
              hit = true;
              break;
            }
          }
          if (hit) return s;
          continue;
        }

        return s;
      }
    }
    return null;
  }

  function distToSegment(p, a, b) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const lenSq = dx * dx + dy * dy;
    if (lenSq === 0) return Math.hypot(p.x - a.x, p.y - a.y);
    let t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / lenSq;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
  }

  function pointInPolygon(p, poly) {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const xi = poly[i].x, yi = poly[i].y;
      const xj = poly[j].x, yj = poly[j].y;
      const intersect = ((yi > p.y) !== (yj > p.y)) &&
        (p.x < (xj - xi) * (p.y - yi) / (yj - yi) + xi);
      if (intersect) inside = !inside;
    }
    return inside;
  }

  function canDeleteStroke(s) {
    if (!s || isEraserMask(s)) return false;
    if (s.locked) return false;
    if (getRemoteObjectLock(s.id, s.page_id || currentPageId)) return false;
    const isTeacherUser = isReviewMode || isTeacherDraftMode || (typeof window !== 'undefined' && (window.trainerOsConfig?.role === 'teacher' || window.trainerOsConfig?.is_studio_teacher || window.trainerOsConfig?.room_role === 'teacher'));
    if (s.layer === 'teacher') {
      return Boolean(isTeacherUser);
    }
    if (isReviewMode && s.layer !== 'teacher') {
      return false;
    }
    if (!isTeacherUser) {
      const myUid = getCurrentUserId();
      const strokeOwner = s.userId || s.user_id;
      if (window.trainerOsConfig?.room_mode && (!myUid || !strokeOwner || String(strokeOwner) !== String(myUid))) return false;
    }
    return true;
  }

  function isEraserMask(stroke) {
    return Boolean(stroke?.eraser || stroke?.tool === 'eraser' || stroke?.tool === 'eraser_stroke');
  }

  function canEditStroke(stroke) {
    if (!stroke || isEraserMask(stroke) || stroke.locked || isReadOnly) return false;
    const config = typeof window !== 'undefined' ? window.trainerOsConfig : null;
    if (!config?.room_mode) return true;
    const isTeacherUser = Boolean(isReviewMode || isTeacherDraftMode || config.role === 'teacher' || config.is_studio_teacher || config.room_role === 'teacher');
    if (isTeacherUser) return true;
    if (stroke.layer === 'teacher') return false;
    const currentUserId = getCurrentUserId();
    const ownerId = stroke.userId || stroke.user_id;
    return !ownerId || Boolean(currentUserId && String(ownerId) === String(currentUserId));
  }

  function canUnlockStroke(stroke) {
    if (!stroke || isEraserMask(stroke) || isReadOnly) return false;
    if (getRemoteObjectLock(stroke.id, stroke.page_id || currentPageId)) return false;
    const config = typeof window !== 'undefined' ? window.trainerOsConfig : null;
    const isTeacherUser = Boolean(isReviewMode || isTeacherDraftMode || config?.role === 'teacher'
      || config?.is_studio_teacher || config?.room_role === 'teacher');
    const lockOwnerId = stroke.lockedByUserId || stroke.locked_by_user_id;
    const currentUserId = getCurrentUserId();
    if (lockOwnerId && (!isTeacherUser && (!currentUserId || String(lockOwnerId) !== String(currentUserId)))) return false;
    if (stroke.layer === 'teacher') return isTeacherUser;
    if (isReviewMode) return false;
    if (config?.room_mode && !isTeacherUser) {
      const ownerId = stroke.userId || stroke.user_id;
      return Boolean(currentUserId && ownerId && String(ownerId) === String(currentUserId));
    }
    return true;
  }

  function canSelectStroke(stroke) {
    return !isEraserMask(stroke) && (stroke?.locked ? canUnlockStroke(stroke) : canEditStroke(stroke));
  }

  // --- Pointer Handlers ---

  function onPointerDown(e) {
    // Middle-click pans canvas
    if (e.button === 1) {
      e.preventDefault();
      middlePanActive = true;
      isPointerDown = true;
      interactionMode = 'pan';
      panStart = { x: e.clientX, y: e.clientY, offsetX: viewOffsetX, offsetY: viewOffsetY };
      canvas.setPointerCapture?.(e.pointerId);
      updateCursor();
      return;
    }

    if (e.button !== 0) return;
    if (isReadOnly && !['select', 'pan'].includes(tool)) {
      e.preventDefault();
      return;
    }
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    resizeCanvas();
    isPointerDown = true;
    const { x: screenX, y: screenY } = clientToViewport(e.clientX, e.clientY);

    // Eyedropper: pick color directly from canvas
    if (tool === 'eyedropper') {
      try {
        const pixel = ctx.getImageData(screenX * dpr, screenY * dpr, 1, 1).data;
        const hex = `#${((1 << 24) + (pixel[0] << 16) + (pixel[1] << 8) + pixel[2]).toString(16).slice(1)}`;
        setPenColor(hex);
        setTool('pen');
      } catch (_) {}
      e.preventDefault();
      return;
    }

    // Space key pan override
    if (spaceKeyHeld || tool === 'pan') {
      interactionMode = 'pan';
      panStart = { x: e.clientX, y: e.clientY, offsetX: viewOffsetX, offsetY: viewOffsetY };
      canvas.setPointerCapture?.(e.pointerId);
      updateCursor();
      e.preventDefault();
      return;
    }

    // Laser pointer
    if (tool === 'laser') {
      interactionMode = 'laser';
      const laserWorldPt = pointForEvent ? pointForEvent(e) : { x: (screenX - viewOffsetX) / viewScale, y: (screenY - viewOffsetY) / viewScale };
      laserTrail.push({
        x: screenX,
        y: screenY,
        wx: laserWorldPt.x,
        wy: laserWorldPt.y,
        t: Date.now(),
        isStart: true
      });
      drawLaserTop();
      startLaserLoop();
      updateCursor();
      realtimeSyncAdapter?.onLaserMove?.(laserWorldPt, true, { color: laserColor, width: laserWidth, isStart: true });
      canvas.setPointerCapture?.(e.pointerId);
      e.preventDefault();
      return;
    }

    // Lasso selection tool
    if (tool === 'lasso') {
      interactionMode = 'lasso';
      lassoPoints = [{ x: screenX, y: screenY }];
      canvas.setPointerCapture?.(e.pointerId);
      e.preventDefault();
      return;
    }

    // Select Tool
    if (tool === 'select') {
      if (isReadOnly) {
        e.preventDefault();
        return;
      }
      let hit = hitTest(screenX, screenY);
      // If clicking inside current selection bounding box, treat as hit on the selected items!
      if (!hit && selectedIds.size > 0) {
        const selBox = getSelectionScreenBox();
        if (selBox && screenX >= selBox.x && screenX <= selBox.x + selBox.width &&
            screenY >= selBox.y && screenY <= selBox.y + selBox.height) {
          const firstId = selectedIds.values().next().value;
          hit = strokes.find((s) => s.id === firstId);
        }
      }
      if (hit) {
        const groupIds = groupMemberIds(hit);
        const groupIsSelected = groupIds.some((id) => selectedIds.has(id));
        if (e.shiftKey) {
          groupIds.forEach((id) => {
            if (groupIsSelected) selectedIds.delete(id);
            else selectedIds.add(id);
          });
        } else {
          if (!groupIsSelected || groupIds.some((id) => !selectedIds.has(id))) {
            selectedIds.clear();
            groupIds.forEach((id) => selectedIds.add(id));
          }
        }
        updateSelectionBox();
        startMoveSelection(e);
      } else {
        // Marquee selection
        if (!e.shiftKey) selectedIds.clear();
        updateSelectionBox();
        interactionMode = 'marquee';
        marqueeStart = { x: screenX, y: screenY };
        marqueeBox.style.display = 'block';
        marqueeBox.style.left = `${screenX}px`;
        marqueeBox.style.top = `${screenY}px`;
        marqueeBox.style.width = '0px';
        marqueeBox.style.height = '0px';
      }
      canvas.setPointerCapture?.(e.pointerId);
      e.preventDefault();
      return;
    }

    // Eraser Object tool
    if (tool === 'eraser_object') {
      interactionMode = 'erase_object';
      const eraseRadius = Math.max(14, eraserSize / 2);
      const hit = hitTest(screenX, screenY, eraseRadius);
      if (hit && canDeleteStroke(hit)) {
        deleteSingleStroke(hit.id);
      }
      canvas.setPointerCapture?.(e.pointerId);
      e.preventDefault();
      return;
    }

    if (tool === 'eraser_stroke' && isReviewMode) {
      const hit = hitTest(screenX, screenY);
      if (hit && canDeleteStroke(hit)) {
        deleteSingleStroke(hit.id);
      }
      e.preventDefault();
      return;
    }

    // Sticky Note Creation
    if (tool === 'note') {
      createStickyNoteAt(e);
      e.preventDefault();
      return;
    }

    // Text Tool
    if (tool === 'text') {
      const space = embeddedTarget ? null : getActiveTaskContentRect();
      const pos = pointForEvent(e, space);
      beginTextEntry(e, space, pos);
      e.preventDefault();
      return;
    }

    // Drawing / Shapes / Highlighter
    interactionMode = 'draw';
    const space = embeddedTarget ? null : getActiveTaskContentRect();
    const pos = pointForEvent(e, space);
    pos.p = getPointerPressure(e);
    pos.t = Date.now();
    const shape = ALL_SHAPE_IDS.includes(tool) ? tool : (tool === 'shape' ? currentShape : (tool === 'connector' ? 'arrow' : null));
    const isConnector = tool === 'connector' || ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(shape);
    const activeRect = getActiveTaskContentRect();
    const startAttachment = tool === 'connector'
      ? connectorAttachmentFromViewport(hitTest(screenX, screenY), { x: screenX, y: screenY }, activeRect)
      : null;
    const isHighlighter = tool === 'highlighter' || currentBrush === 'highlighter';
    const bId = isHighlighter ? 'highlighter' : (shape ? null : (currentBrush || 'ballpoint'));

    currentStroke = {
      id: generateId(shape ? 'shp' : (isHighlighter ? 'hl' : 'strk')),
      page_id: currentPageId,
      type: isConnector ? 'connector' : (shape ? 'shape' : (isHighlighter ? 'highlighter' : 'stroke')),
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      brush: bId || 'ballpoint',
      shape: shape || 'rectangle',
      color: tool === 'eraser_stroke' ? null : (isHighlighter ? highlighterColor : penColor),
      fill: shape ? (shapeFill || 'none') : 'none',
      fillColor: penColor,
      density: bId === 'airbrush' ? airbrushDensity : undefined,
      width: getBrushDefaultWidth(bId, tool),
      opacity: getBrushDefaultOpacity(bId, tool),
      style: bId === 'dashed_pen' ? 'dashed' : strokeStyle,
      eraser: tool === 'eraser_stroke',
      space: space ? {
        left: space.left,
        top: space.top,
        width: space.width,
        height: space.height,
        task_id: space.task_id,
      } : null,
      ...(tool === 'connector' ? { connectorAnchors: {} } : {}),
      points: [pos],
    };
    if (startAttachment) currentStroke.connectorAnchors.start = startAttachment;

    currentStrokeInBaseCanvas = realtimeSyncAdapter?.onStrokePreviewLocal?.('start', currentStroke) !== true;
    if (currentStrokeInBaseCanvas) {
      strokes.push(currentStroke);
      redraw();
    }
    if (currentStroke.layer !== 'teacher') {
      realtimeSyncAdapter?.onStrokeLive?.('start', currentStroke);
    }
    canvas.setPointerCapture?.(e.pointerId);
    e.preventDefault();
  }

  function getSnappedMoveDelta(rawDx, rawDy) {
    activeGuides = [];
    if (snapMode === 'none' || !moveStartScreenBounds) return { dx: rawDx, dy: rawDy };
    const proposed = {
      x: moveStartScreenBounds.x + rawDx * viewScale,
      y: moveStartScreenBounds.y + rawDy * viewScale,
      width: moveStartScreenBounds.width,
      height: moveStartScreenBounds.height,
    };

    if (snapMode === 'grid') {
      const worldTopLeft = viewportToWorld(proposed.x, proposed.y);
      const snappedWorldX = Math.round(worldTopLeft.x / SNAP_GRID_WORLD_STEP) * SNAP_GRID_WORLD_STEP;
      const snappedWorldY = Math.round(worldTopLeft.y / SNAP_GRID_WORLD_STEP) * SNAP_GRID_WORLD_STEP;
      const dx = rawDx + snappedWorldX - worldTopLeft.x;
      const dy = rawDy + snappedWorldY - worldTopLeft.y;
      const guide = worldToViewport(snappedWorldX, snappedWorldY);
      activeGuides = [{ type: 'v', pos: guide.x }, { type: 'h', pos: guide.y }];
      return { dx, dy };
    }

    if (snapMode !== 'objects') return { dx: rawDx, dy: rawDy };
    const xAnchors = [proposed.x, proposed.x + proposed.width / 2, proposed.x + proposed.width];
    const yAnchors = [proposed.y, proposed.y + proposed.height / 2, proposed.y + proposed.height];
    const best = { x: null, y: null };
    const consider = (axis, correction, guidePos) => {
      if (Math.abs(correction) > OBJECT_SNAP_TOLERANCE_PX) return;
      if (!best[axis] || Math.abs(correction) < Math.abs(best[axis].correction)) {
        best[axis] = { correction, guidePos };
      }
    };
    strokes.forEach((other) => {
      if (selectedIds.has(other.id) || isEraserMask(other) || (other.layer === 'teacher' && !showTeacherLayer)) return;
      const bounds = getStrokeScreenBounds(other);
      if (!bounds) return;
      const otherX = [bounds.x, bounds.x + bounds.width / 2, bounds.x + bounds.width];
      const otherY = [bounds.y, bounds.y + bounds.height / 2, bounds.y + bounds.height];
      xAnchors.forEach((anchor) => otherX.forEach((target) => consider('x', target - anchor, target)));
      yAnchors.forEach((anchor) => otherY.forEach((target) => consider('y', target - anchor, target)));
    });
    let dx = rawDx;
    let dy = rawDy;
    if (best.x) {
      dx += best.x.correction / Math.max(viewScale, 0.1);
      activeGuides.push({ type: 'v', pos: best.x.guidePos });
    }
    if (best.y) {
      dy += best.y.correction / Math.max(viewScale, 0.1);
      activeGuides.push({ type: 'h', pos: best.y.guidePos });
    }
    return { dx, dy };
  }

  function onPointerMove(e) {
    lastPointerPos = { clientX: e.clientX, clientY: e.clientY };
    const { x: screenX, y: screenY } = clientToViewport(e.clientX, e.clientY);
    if (isOpen && isRoomCursorPilotEnabled() && overlay?.contains(e.target)) {
      const rect = overlay.getBoundingClientRect();
      if (e.clientX >= rect.left && e.clientX <= rect.right && e.clientY >= rect.top && e.clientY <= rect.bottom) {
        const pointer = screenToWorld(e.clientX, e.clientY);
        if (Number.isFinite(pointer.x) && Number.isFinite(pointer.y)) {
          lastRoomCursorWorld = pointer;
          realtimeSyncAdapter?.onCursorMove?.(pointer, roomCursorSpotlight, { pageId: currentPageId });
        }
      }
    }

    // Laser pointer (active only on click/drag, rendered via requestAnimationFrame)
    if (tool === 'laser') {
      if (isPointerDown && interactionMode === 'laser') {
        const laserWorldPt = pointForEvent ? pointForEvent(e) : { x: (screenX - viewOffsetX) / viewScale, y: (screenY - viewOffsetY) / viewScale };
        laserTrail.push({
          x: screenX,
          y: screenY,
          wx: laserWorldPt.x,
          wy: laserWorldPt.y,
          t: Date.now(),
          isStart: false
        });
        startLaserLoop();
        realtimeSyncAdapter?.onLaserMove?.(laserWorldPt, true, { color: laserColor, width: laserWidth, isStart: false });
      }
      e.preventDefault();
      return;
    }

    if (!isPointerDown) {
      return;
    }

    // Pan mode (middle-click drag, spacebar drag, or pan tool)
    if (interactionMode === 'pan' && panStart) {
      viewOffsetX = panStart.offsetX + e.clientX - panStart.x;
      viewOffsetY = panStart.offsetY + e.clientY - panStart.y;
      redraw();
      updateSelectionBox();
      const now = performance.now();
      if (!lastCameraSyncTime || now - lastCameraSyncTime > 40) {
        lastCameraSyncTime = now;
        realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
        notifyCameraChange('pan');
      }
      e.preventDefault();
      return;
    }

    // Object Eraser Drag
    if (interactionMode === 'erase_object') {
      const eraseRadius = Math.max(14, eraserSize / 2);
      const hit = hitTest(screenX, screenY, eraseRadius);
      if (hit && canDeleteStroke(hit)) {
        deleteSingleStroke(hit.id);
      }
      e.preventDefault();
      return;
    }

    // Lasso selection
    if (interactionMode === 'lasso') {
      lassoPoints.push({ x: screenX, y: screenY });
      redraw();
      // Draw lasso polyline on canvas
      ctx.save();
      ctx.strokeStyle = '#6366f1';
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      lassoPoints.forEach((p, idx) => {
        if (idx === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      });
      ctx.stroke();
      ctx.restore();
      e.preventDefault();
      return;
    }

    // Marquee Selection Mode
    if (interactionMode === 'marquee') {
      const left = Math.min(marqueeStart.x, screenX);
      const top = Math.min(marqueeStart.y, screenY);
      const width = Math.abs(screenX - marqueeStart.x);
      const height = Math.abs(screenY - marqueeStart.y);
      marqueeBox.style.left = `${left}px`;
      marqueeBox.style.top = `${top}px`;
      marqueeBox.style.width = `${width}px`;
      marqueeBox.style.height = `${height}px`;
      e.preventDefault();
      return;
    }

    // Move Selection Mode
    if (interactionMode === 'move') {
      const rawDx = (e.clientX - dragStartPos.x) / viewScale;
      const rawDy = (e.clientY - dragStartPos.y) / viewScale;
      const { dx, dy } = getSnappedMoveDelta(rawDx, rawDy);

      selectedIds.forEach((id) => {
        const stroke = strokes.find((s) => s.id === id);
        const snapshot = moveSnapshot?.get(id);
        if (!canSelectStroke(stroke) || !snapshot || stroke.locked || moveLockedIds.has(id)) return;

        stroke.points = snapshot.map((p) => {
          const np = { ...p, x: p.x + dx, y: p.y + dy };
          if (stroke.space) {
            np.rx = (np.x - stroke.space.left) / stroke.space.width;
            np.ry = (np.y - stroke.space.top) / stroke.space.height;
          }
          return np;
        });
        invalidateStrokeBounds(stroke);
      });

      moveFrameMemberIds.forEach((id) => {
        const stroke = strokes.find((item) => item.id === id);
        const snapshot = moveSnapshot?.get(id);
        if (!canSelectStroke(stroke) || !snapshot || stroke.locked || moveLockedIds.has(id)) return;
        stroke.points = snapshot.map((point) => {
          const nextPoint = { ...point, x: point.x + dx, y: point.y + dy };
          if (stroke.space) {
            nextPoint.rx = (nextPoint.x - stroke.space.left) / Math.max(stroke.space.width, 1);
            nextPoint.ry = (nextPoint.y - stroke.space.top) / Math.max(stroke.space.height, 1);
          }
          return nextPoint;
        });
        invalidateStrokeBounds(stroke);
      });

      moveEraserMaskIds.forEach((id) => {
        const mask = strokes.find((stroke) => stroke.id === id);
        const snapshot = moveSnapshot?.get(id);
        if (!mask || !snapshot) return;
        mask.points = snapshot.map((point) => ({ ...point, x: point.x + dx, y: point.y + dy }));
        invalidateStrokeBounds(mask);
      });

      redraw();
      syncDomWidgets();
      updateSelectionBox();

      syncSelectedStrokes();

      e.preventDefault();
      return;
    }

    // Resize Selection Mode
    if (interactionMode === 'resize') {
      applyResize(e);
      e.preventDefault();
      return;
    }

    // Rotate Selection Mode
    if (interactionMode === 'rotate') {
      applyRotate(e);
      e.preventDefault();
      return;
    }

    // Draw / Shape Mode
    if (interactionMode === 'draw' && currentStroke) {
      const point = pointForEvent(e, currentStroke.space);
      point.p = getPointerPressure(e);
      point.t = Date.now();
      if (currentStroke.type === 'shape' || currentStroke.type === 'connector') {
        let finalPt = point;
        const p0 = currentStroke.points[0];
        const isStrict1to1 = e.shiftKey || ['square', 'circle', 'cube', 'star', 'equilateral-triangle'].includes(currentStroke.shape);
        if (isStrict1to1 && p0) {
          const dx = point.x - p0.x;
          const dy = point.y - p0.y;
          const maxDist = Math.max(Math.abs(dx), Math.abs(dy));
          finalPt = {
            ...point,
            x: p0.x + (dx >= 0 ? maxDist : -maxDist),
            y: p0.y + (dy >= 0 ? maxDist : -maxDist),
          };
        }
        currentStroke.points[1] = finalPt;
        if (currentStroke.connectorAnchors) {
          const target = hitTest(screenX, screenY);
          const endAttachment = connectorAttachmentFromViewport(target, { x: screenX, y: screenY }, getActiveTaskContentRect());
          if (endAttachment) currentStroke.connectorAnchors.end = endAttachment;
          else delete currentStroke.connectorAnchors.end;
        }
      } else {
        currentStroke.points.push(point);
      }
      invalidateStrokeBounds(currentStroke);
      if (currentStrokeInBaseCanvas) redraw();
      else realtimeSyncAdapter?.onStrokePreviewLocal?.('move', currentStroke);
      if (currentStroke.layer !== 'teacher') {
        realtimeSyncAdapter?.onStrokeLive?.('move', { stroke_id: currentStroke.id, stroke: currentStroke });
      }
      e.preventDefault();
    }
  }

  function onPointerCancel(e) {
    if (!isPointerDown) return;

    if (interactionMode !== 'draw' || !currentStroke) {
      onPointerUp(e);
      return;
    }

    const cancelledStroke = currentStroke;
    const strokeIndex = strokes.indexOf(cancelledStroke);
    if (strokeIndex >= 0) strokes.splice(strokeIndex, 1);

    isPointerDown = false;
    middlePanActive = false;
    activeGuides = [];
    interactionMode = null;
    currentStroke = null;
    currentStrokeInBaseCanvas = false;

    realtimeSyncAdapter?.onStrokePreviewLocal?.('cancel', cancelledStroke);
    if (cancelledStroke.layer !== 'teacher') {
      realtimeSyncAdapter?.onStrokeLive?.('cancel', {
        stroke_id: cancelledStroke.id,
        stroke: cancelledStroke,
      });
    }

    redraw();
    updateMinimap();
    window.renderStudentViewportIndicators?.();
    try { e.preventDefault(); } catch (_) {}
    if (e.pointerId !== undefined) {
      try { e.target?.releasePointerCapture?.(e.pointerId); } catch (_) {}
      try { canvas.releasePointerCapture?.(e.pointerId); } catch (_) {}
    }
  }

  function createObjectEraserMasks(eraserStroke) {
    const activeRect = getActiveTaskContentRect();
    const eraserBounds = getStrokeScreenBounds(eraserStroke, activeRect);
    if (!eraserBounds) return [];

    const pageId = String(eraserStroke.page_id || currentPageId);
    return strokes.filter((stroke) => {
      if (!stroke || stroke.id === eraserStroke.id || isEraserMask(stroke)
        || String(stroke.page_id || currentPageId) !== pageId
        || ['note', 'widget', 'math', 'stamp'].includes(stroke.type)
        || !canDeleteStroke(stroke)) {
        return false;
      }
      const bounds = getStrokeScreenBounds(stroke, activeRect);
      return Boolean(bounds
        && bounds.x <= eraserBounds.x + eraserBounds.width
        && bounds.x + bounds.width >= eraserBounds.x
        && bounds.y <= eraserBounds.y + eraserBounds.height
        && bounds.y + bounds.height >= eraserBounds.y);
    }).map((stroke, index) => ({
      ...eraserStroke,
      id: index === 0 ? eraserStroke.id : generateId('eraser'),
      target_id: String(stroke.id),
      points: eraserStroke.points.map((point) => ({ ...point })),
    }));
  }

  function onPointerUp(e) {
    if (!isPointerDown) return;
    isPointerDown = false;
    middlePanActive = false;
    activeGuides = [];

    if (interactionMode === 'erase_object') {
      interactionMode = null;
      updateCursor();
      return;
    }

    if (interactionMode === 'pan') {
      panStart = null;
      interactionMode = null;
      updateCursor();
      realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
      notifyCameraChange('pan');
      return;
    }

    if (interactionMode === 'laser') {
      interactionMode = null;
      updateCursor();
      realtimeSyncAdapter?.onLaserMove?.(null, false);
      return;
    }

    // Finish Lasso Selection
    if (interactionMode === 'lasso') {
      interactionMode = null;
      if (lassoPoints.length > 3) {
        const activeRect = getActiveTaskContentRect();
        strokes.forEach((s) => {
          if (!canSelectStroke(s)) return;
          const b = getStrokeScreenBounds(s, activeRect);
          if (b && pointInPolygon({ x: b.x + b.width / 2, y: b.y + b.height / 2 }, lassoPoints)) {
            selectedIds.add(s.id);
          }
        });
      }
      lassoPoints = [];
      setTool('select');
      updateSelectionBox();
      redraw();
      return;
    }

    // Finish Marquee Selection
    if (interactionMode === 'marquee') {
      marqueeBox.style.display = 'none';
      const { x: screenX, y: screenY } = clientToViewport(e.clientX, e.clientY);
      const left = Math.min(marqueeStart.x, screenX);
      const top = Math.min(marqueeStart.y, screenY);
      const width = Math.abs(screenX - marqueeStart.x);
      const height = Math.abs(screenY - marqueeStart.y);

      if (width > 4 || height > 4) {
        const activeRect = getActiveTaskContentRect();
        strokes.forEach((s) => {
          if (!canSelectStroke(s)) return;
          const b = getStrokeScreenBounds(s, activeRect);
          if (b && !(b.x + b.width < left || b.x > left + width || b.y + b.height < top || b.y > top + height)) {
            selectedIds.add(s.id);
          }
        });
      }
      updateSelectionBox();
      interactionMode = null;
      return;
    }

    if (interactionMode === 'move' || interactionMode === 'resize' || interactionMode === 'rotate') {
      const transformMode = interactionMode;
      const updated = strokes.filter((s) => (
        (selectedIds.has(s.id) && canSelectStroke(s))
        || (moveFrameMemberIds.has(String(s.id)) && canSelectStroke(s))
        || moveEraserMaskIds.has(s.id)
      ) && selectionTransformChanged(s, transformMode));
      updated.forEach(updateImageAttachmentFromPoints);
      const activeInteraction = activeObjectInteraction;
      const updatedIds = new Set(updated.map((stroke) => String(stroke.id)));
      const historyBefore = (selectionHistoryBefore || [])
        .filter((stroke) => updatedIds.has(String(stroke.id)));
      interactionMode = null;
      moveSnapshot = null;
      resizeSnapshot = null;
      rotateSnapshot = null;
      resizeHandle = null;
      if (!updated.length) {
        if (activeInteraction?.status === 'acquired' && activeInteraction.sentUpdates) {
          const finalIds = new Set([
            ...activeInteraction.object_ids,
            ...Array.from(moveEraserMaskIds, String),
          ]);
          activeInteraction.finished = true;
          activeInteraction.finalUpdated = strokes.filter((stroke) => finalIds.has(String(stroke.id)));
          activeInteraction.finalHistoryBefore = [];
          activeInteraction.recordHistory = false;
          selectionHistoryBefore = null;
          moveFrameMemberIds.clear();
          commitFinishedObjectInteraction(activeInteraction);
          return;
        }
        if (selectionSyncPending) syncSelectedStrokes(true);
        selectionHistoryBefore = null;
        moveFrameMemberIds.clear();
        moveEraserMaskIds.clear();
        moveLockedIds.clear();
        if (activeInteraction) {
          activeInteraction.finished = true;
          activeInteraction.finalUpdated = [];
          activeInteraction.finalHistoryBefore = [];
          finishObjectInteractionLease(activeInteraction, true);
        }
        updateSelectionBox();
        return;
      }
      if (activeInteraction) {
        activeInteraction.finished = true;
        activeInteraction.finalUpdated = updated;
        activeInteraction.finalHistoryBefore = historyBefore;
        if (activeInteraction.status === 'pending') {
          selectionHistoryBefore = null;
          moveFrameMemberIds.clear();
          updateSelectionBox();
          return;
        }
        moveFrameMemberIds.clear();
        commitFinishedObjectInteraction(activeInteraction);
        return;
      }
      recordBoardHistoryMutation(historyBefore, updated);
      selectionHistoryBefore = null;
      dirty = true;
      saveLocal();
      scheduleSave();
      if (updated.length) syncSelectedStrokes(true);
      moveFrameMemberIds.clear();
      moveEraserMaskIds.clear();
      moveLockedIds.clear();
      return;
    }

    if (interactionMode === 'draw') {
      if (currentStroke?.type === 'connector' && currentStroke.connectorAnchors) {
        const { x: screenX, y: screenY } = clientToViewport(e.clientX, e.clientY);
        const target = hitTest(screenX, screenY);
        const endAttachment = connectorAttachmentFromViewport(target, { x: screenX, y: screenY }, getActiveTaskContentRect());
        if (endAttachment) currentStroke.connectorAnchors.end = endAttachment;
        else delete currentStroke.connectorAnchors.end;
        getConnectorScreenPoints(currentStroke, getActiveTaskContentRect());
      }
      if (currentStroke && (currentStroke.type === 'shape' || currentStroke.type === 'connector')) {
        // If user clicked without dragging, provide default dimensions so the shape appears immediately
        if (currentStroke.points.length < 2 || (Math.abs(currentStroke.points[0].x - currentStroke.points[1].x) < 3 && Math.abs(currentStroke.points[0].y - currentStroke.points[1].y) < 3)) {
          const p0 = currentStroke.points[0];
          const isSq = ['square', 'circle', 'cube', 'star', 'equilateral-triangle'].includes(currentStroke.shape);
          const defW = isSq ? 90 : 130;
          const defH = isSq ? 90 : 85;
          currentStroke.points[1] = {
            x: p0.x + defW,
            y: p0.y + defH,
            p: 0.5,
            t: Date.now(),
          };
          if (currentStrokeInBaseCanvas) redraw();
          else realtimeSyncAdapter?.onStrokePreviewLocal?.('move', currentStroke);
        }
      }

      // Auto-shape recognition & line straightening
      if (currentStroke && currentStroke.points.length > 5 && isStrictShape) {
        recognizeGeometricShape(currentStroke);
      }

      if (currentStroke && currentStroke.brush === 'airbrush') {
        renderAirbrushToCache(currentStroke);
      }

      const finished = currentStroke;
      const useBasePreview = currentStrokeInBaseCanvas;
      const isPointEraser = Boolean(finished && isEraserMask(finished));
      const committedStrokes = isPointEraser ? createObjectEraserMasks(finished) : (finished ? [finished] : []);
      interactionMode = null;
      currentStroke = null;
      currentStrokeInBaseCanvas = false;
      if (finished) {
        redoStack = [];
        finished.page_id = finished.page_id || currentPageId;
        if (isPointEraser) {
          const previewIndex = strokes.indexOf(finished);
          if (previewIndex >= 0) strokes.splice(previewIndex, 1);
          strokes.push(...committedStrokes);
          if (!useBasePreview) realtimeSyncAdapter?.onStrokePreviewLocal?.('cancel', finished);
          redraw();
        } else if (!useBasePreview) {
          strokes.push(finished);
          redraw();
          realtimeSyncAdapter?.onStrokePreviewLocal?.('end', finished);
        }
        if (committedStrokes.length) {
          recordBoardHistoryMutation([], committedStrokes);
          dirty = true;
          saveLocal();
          scheduleSave();
          if (finished.layer !== 'teacher') {
            realtimeSyncAdapter?.onStrokeLive?.('end', { stroke_id: finished.id, page_id: finished.page_id, stroke: finished });
          }
          committedStrokes.forEach((stroke) => realtimeSyncAdapter?.onStrokeCommit?.(stroke));
        } else {
          realtimeSyncAdapter?.onStrokeLive?.('cancel', { stroke_id: finished.id, page_id: finished.page_id, stroke: finished });
        }
      }
      updateMinimap();
      window.renderStudentViewportIndicators?.();
    }

    if (e && e.pointerId !== undefined) {
      try { e.target?.releasePointerCapture?.(e.pointerId); } catch (_) {}
      try { canvas.releasePointerCapture?.(e.pointerId); } catch (_) {}
    }
  }

  // --- Auto Shape Recognition ---

  function recognizeGeometricShape(s) {
    const pts = s.points;
    const p1 = pts[0];
    const p2 = pts[pts.length - 1];
    const dist = Math.hypot(p1.x - p2.x, p1.y - p2.y);

    // If start and end are close: Circle / Rectangle
    if (dist < 40) {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      pts.forEach((p) => {
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x);
        maxY = Math.max(maxY, p.y);
      });
      const w = maxX - minX;
      const h = maxY - minY;
      const aspect = Math.abs(w - h) / Math.max(w, h);

      s.type = 'shape';
      s.shape = aspect < 0.25 ? 'ellipse' : 'rounded-rect';
      s.points = [{ x: minX, y: minY }, { x: maxX, y: maxY }];
      invalidateStrokeBounds(s);
      redraw();
    } else {
      // Check straight line deviation
      let maxDev = 0;
      pts.forEach((p) => {
        maxDev = Math.max(maxDev, distToSegment(p, p1, p2));
      });
      if (maxDev < 15) {
        s.type = 'shape';
        s.shape = 'line';
        s.points = [p1, p2];
        invalidateStrokeBounds(s);
        redraw();
      }
    }
  }

  // --- Move, Resize & Rotate Operations ---

  function selectionTransformChanged(stroke, mode) {
    if (mode === 'move') {
      const points = moveSnapshot?.get(stroke.id);
      return Boolean(points && JSON.stringify(points) !== JSON.stringify(stroke.points));
    }
    if (mode === 'resize') {
      const snapshot = resizeSnapshot?.get(stroke.id);
      return Boolean(snapshot && (
        JSON.stringify(snapshot.points) !== JSON.stringify(stroke.points)
        || snapshot.fontSize !== (stroke.fontSize || 20)
        || snapshot.width !== (stroke.width || 190)
        || snapshot.height !== (stroke.height || 130)
        || snapshot.stampScale !== (stroke.stampScale || 1.0)
      ));
    }
    if (mode === 'rotate') {
      const snapshot = rotateSnapshot?.get(stroke.id);
      return Boolean(snapshot && (
        JSON.stringify(snapshot.points) !== JSON.stringify(stroke.points)
        || snapshot.rotation !== (stroke.rotation || 0)
      ));
    }
    return false;
  }

  function emitSelectedStrokesUpdate() {
    if (activeObjectInteraction?.status === 'pending') {
      selectionSyncPending = true;
      return true;
    }
    if (selectionSyncTimer !== null) {
      clearTimeout(selectionSyncTimer);
      selectionSyncTimer = null;
    }
    selectionSyncPending = false;

    const updated = strokes.filter((stroke) => (
      (selectedIds.has(stroke.id) && canSelectStroke(stroke))
      || (moveFrameMemberIds.has(String(stroke.id)) && canSelectStroke(stroke))
      || moveEraserMaskIds.has(stroke.id)
    ));
    if (!updated.length) return false;

    const syncStrokes = updated.map((stroke) => {
      const interactionToken = activeObjectInteraction?.status === 'acquired'
        ? activeObjectInteraction.token
        : '';
      if (stroke.type === 'image' && stroke.src) {
        const { src, ...rest } = stroke;
        if (interactionToken) activeObjectInteraction.sentUpdates = true;
        return interactionToken ? { ...rest, _interaction_id: interactionToken } : rest;
      }
      if (interactionToken) activeObjectInteraction.sentUpdates = true;
      return interactionToken ? { ...stroke, _interaction_id: interactionToken } : stroke;
    });
    realtimeSyncAdapter?.onStrokesUpdate?.(syncStrokes);
    lastSelectionSyncTime = performance.now();
    return true;
  }

  function syncSelectedStrokes(force = false) {
    const hasUpdatedStrokes = strokes.some((stroke) => (
      (selectedIds.has(stroke.id) && canSelectStroke(stroke))
      || (moveFrameMemberIds.has(String(stroke.id)) && canSelectStroke(stroke))
      || moveEraserMaskIds.has(stroke.id)
    ));
    if (!hasUpdatedStrokes) {
      if (force) {
        if (selectionSyncTimer !== null) clearTimeout(selectionSyncTimer);
        selectionSyncTimer = null;
        selectionSyncPending = false;
      }
      return false;
    }

    const elapsed = performance.now() - lastSelectionSyncTime;
    if (force || lastSelectionSyncTime === 0 || elapsed >= 28) {
      return emitSelectedStrokesUpdate();
    }

    selectionSyncPending = true;
    if (selectionSyncTimer === null) {
      selectionSyncTimer = setTimeout(() => {
        selectionSyncTimer = null;
        if (selectionSyncPending) emitSelectedStrokesUpdate();
      }, Math.max(1, 28 - elapsed));
    }
    return true;
  }

  function startMoveSelection(e) {
    if (isReadOnly) return;
    const blockedMessage = getObjectInteractionBlockMessage();
    if (blockedMessage) {
      showObjectInteractionMessage(blockedMessage);
      return;
    }
    interactionMode = 'move';
    isPointerDown = true;
    resizeSnapshot = null;
    rotateSnapshot = null;
    dragStartPos = { x: e.clientX, y: e.clientY };
    moveStartScreenBounds = getSelectionScreenBox();
    selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
    moveSnapshot = new Map();
    moveFrameMemberIds = new Set();
    moveEraserMaskIds = new Set();
    moveLockedIds = new Set();
    selectedIds.forEach((id) => {
      const s = strokes.find((item) => item.id === id);
      if (canSelectStroke(s)) {
        moveSnapshot.set(id, JSON.parse(JSON.stringify(s.points)));
      }
    });

    const selectedFrameIds = new Set(Array.from(selectedIds).filter((id) => {
      const stroke = strokes.find((item) => String(item.id) === String(id));
      return stroke?.role === 'frame';
    }).map(String));
    if (selectedFrameIds.size) {
      strokes.forEach((stroke) => {
        if (!selectedFrameIds.has(String(stroke.frameId || ''))
          || String(stroke.page_id || currentPageId) !== String(currentPageId)
          || selectedIds.has(String(stroke.id)) || !canSelectStroke(stroke) || stroke.locked) return;
        moveFrameMemberIds.add(String(stroke.id));
        moveSnapshot.set(String(stroke.id), JSON.parse(JSON.stringify(stroke.points || [])));
        selectionHistoryBefore.push(cloneBoardHistoryStroke(stroke));
      });
    }

    const activeRect = getActiveTaskContentRect();
    const overlaps = (first, second) => {
      const a = getStrokeScreenBounds(first, activeRect);
      const b = getStrokeScreenBounds(second, activeRect);
      return Boolean(a && b
        && a.x <= b.x + b.width && a.x + a.width >= b.x
        && a.y <= b.y + b.height && a.y + a.height >= b.y);
    };
    strokes.filter((mask) => isEraserMask(mask) && mask.target_id).forEach((mask) => {
      if (!moveSnapshot.has(String(mask.target_id))) return;
      moveEraserMaskIds.add(mask.id);
      moveSnapshot.set(mask.id, JSON.parse(JSON.stringify(mask.points || [])));
      selectionHistoryBefore.push(cloneBoardHistoryStroke(mask));
    });
    strokes.filter((mask) => isEraserMask(mask) && !mask.target_id).forEach((mask) => {
      const affected = strokes.filter((stroke) => !isEraserMask(stroke) && overlaps(mask, stroke));
      const selectedAffected = affected.filter((stroke) => moveSnapshot.has(stroke.id));
      if (!selectedAffected.length) return;

      if (affected.every((stroke) => moveSnapshot.has(stroke.id))) {
        moveEraserMaskIds.add(mask.id);
        moveSnapshot.set(mask.id, JSON.parse(JSON.stringify(mask.points || [])));
        selectionHistoryBefore.push(cloneBoardHistoryStroke(mask));
      } else {
        selectedAffected.forEach((stroke) => moveLockedIds.add(stroke.id));
      }
    });

    if (e.target && typeof e.target.setPointerCapture === 'function') {
      try { e.target.setPointerCapture(e.pointerId); } catch (_) {}
    }
    if (!beginObjectInteraction('move', moveSnapshot, moveFrameMemberIds)) abortObjectInteractionStart();
  }

  function getSelectionWorldBounds() {
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    let count = 0;
    selectedIds.forEach((id) => {
      const s = strokes.find((item) => item.id === id);
      if (!s || !s.points || s.points.length === 0) return;
      if (s.type === 'note') {
        const p = s.points[0];
        const w = (s.width || 190) / viewScale;
        const h = (s.height || 130) / viewScale;
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x + w);
        maxY = Math.max(maxY, p.y + h);
        count++;
        return;
      }
      if (s.type === 'stamp') {
        const p = s.points[0];
        const sc = s.stampScale || 1.0;
        const w = (160 * sc) / viewScale;
        const h = (42 * sc) / viewScale;
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x + w);
        maxY = Math.max(maxY, p.y + h);
        count++;
        return;
      }
      if (s.type === 'text') {
        const p = s.points[0];
        const fSize = Math.max(12, Number(s.fontSize) || 20);
        const textLen = (s.text && s.text.length) ? s.text.length : 4;
        const approxW = Math.max(24, textLen * fSize * 0.62);
        const approxH = fSize * 1.3;
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x + approxW);
        maxY = Math.max(maxY, p.y + approxH);
        count++;
        return;
      }
      s.points.forEach((p) => {
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x);
        maxY = Math.max(maxY, p.y);
        count++;
      });
    });
    if (count === 0) return null;
    return {
      x: minX,
      y: minY,
      width: Math.max(15, maxX - minX),
      height: Math.max(15, maxY - minY),
      cx: (minX + maxX) / 2,
      cy: (minY + maxY) / 2,
    };
  }

  let resizeStartWorldBounds = null;

  function onHandlePointerDown(e, handle) {
    if (isReadOnly) return;
    const blockedMessage = getObjectInteractionBlockMessage();
    if (blockedMessage) {
      showObjectInteractionMessage(blockedMessage);
      return;
    }
    e.stopPropagation();
    e.preventDefault();
    interactionMode = 'resize';
    isPointerDown = true;
    moveSnapshot = null;
    rotateSnapshot = null;
    resizeHandle = handle;
    dragStartPos = { x: e.clientX, y: e.clientY };
    selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
    resizeStartWorldBounds = getSelectionWorldBounds();
    resizeSnapshot = new Map();
    moveEraserMaskIds = new Set();
    selectedIds.forEach((id) => {
      const s = strokes.find((item) => item.id === id);
      if (canSelectStroke(s) && s.points) {
        resizeSnapshot.set(id, {
          points: JSON.parse(JSON.stringify(s.points)),
          fontSize: s.fontSize || 20,
          width: s.width || 190,
          height: s.height || 130,
          stampScale: s.stampScale || 1.0,
        });
      }
    });
    strokes.filter((mask) => isEraserMask(mask) && mask.target_id && resizeSnapshot.has(String(mask.target_id))).forEach((mask) => {
      moveEraserMaskIds.add(mask.id);
      resizeSnapshot.set(mask.id, {
        points: JSON.parse(JSON.stringify(mask.points || [])),
        fontSize: mask.fontSize || 20,
        width: mask.width || 190,
        height: mask.height || 130,
        stampScale: mask.stampScale || 1.0,
      });
      selectionHistoryBefore.push(cloneBoardHistoryStroke(mask));
    });
    try {
      e.target?.setPointerCapture?.(e.pointerId);
    } catch (_) {}
    if (!beginObjectInteraction('resize', resizeSnapshot)) abortObjectInteractionStart();
  }

  function applyResize(e) {
    if (!resizeStartWorldBounds || !resizeHandle) return;
    const dx = (e.clientX - dragStartPos.x) / viewScale;
    const dy = (e.clientY - dragStartPos.y) / viewScale;

    const origX = resizeStartWorldBounds.x;
    const origY = resizeStartWorldBounds.y;
    const origW = resizeStartWorldBounds.width;
    const origH = resizeStartWorldBounds.height;

    let newW = origW;
    let newH = origH;
    let anchorX = origX;
    let anchorY = origY;

    if (resizeHandle.includes('r')) {
      newW = origW + dx;
      anchorX = origX;
    } else if (resizeHandle.includes('l')) {
      newW = origW - dx;
      anchorX = origX + origW;
    }

    if (resizeHandle.includes('b')) {
      newH = origH + dy;
      anchorY = origY;
    } else if (resizeHandle.includes('t')) {
      newH = origH - dy;
      anchorY = origY + origH;
    }

    newW = Math.max(15, newW);
    newH = Math.max(15, newH);

    let scaleX = newW / origW;
    let scaleY = newH / origH;

    const isCorner = ['tl', 'tr', 'bl', 'br'].includes(resizeHandle);
    const hasImage = selectedIds.size > 0 && Array.from(selectedIds).some((id) => strokes.find((s) => s.id === id)?.type === 'image');
    const hasStamp = selectedIds.size > 0 && Array.from(selectedIds).some((id) => strokes.find((s) => s.id === id)?.type === 'stamp');

    if (e.shiftKey || ((hasImage || hasStamp) && isCorner) || hasStamp) {
      const s = (Math.abs(scaleX - 1) >= Math.abs(scaleY - 1)) ? scaleX : scaleY;
      scaleX = s;
      scaleY = s;
    }

    selectedIds.forEach((id) => {
      const stroke = strokes.find((s) => s.id === id);
      const snapshot = resizeSnapshot?.get(id);
      if (!canSelectStroke(stroke) || !snapshot) return;
      invalidateStrokeBounds(stroke);

      if (stroke.type === 'stamp') {
        const snapPts = snapshot.points || snapshot;
        const p1 = snapPts[0];
        const baseScale = snapshot.stampScale || stroke.stampScale || 1.0;
        const curScale = (Math.abs(scaleX - 1) >= Math.abs(scaleY - 1)) ? scaleX : scaleY;
        stroke.stampScale = Math.max(0.4, Math.min(3.0, Number((baseScale * curScale).toFixed(2))));
        let startX = anchorX + (p1.x - anchorX) * scaleX;
        let startY = anchorY + (p1.y - anchorY) * scaleY;
        stroke.points = [{ x: startX, y: startY }];
        return;
      }

      if (stroke.type === 'note') {
        const snapPts = snapshot.points || snapshot;
        const p1 = snapPts[0];
        const baseW = snapshot.width || stroke.width || 190;
        const baseH = snapshot.height || stroke.height || 130;
        stroke.width = Math.max(120, Math.min(600, Math.round(baseW * scaleX)));
        stroke.height = Math.max(80, Math.min(450, Math.round(baseH * scaleY)));
        let startX = anchorX + (p1.x - anchorX) * scaleX;
        let startY = anchorY + (p1.y - anchorY) * scaleY;
        stroke.points = [{ x: startX, y: startY }];
        return;
      }

      if (stroke.type === 'text') {
        const snapPts = snapshot.points || snapshot;
        const origP = snapPts[0];
        const baseFontSize = snapshot.fontSize || stroke.fontSize || 20;

        let scale = 1;
        if (resizeHandle.includes('r') || resizeHandle.includes('l')) {
          scale = scaleX;
          if (resizeHandle.includes('t') || resizeHandle.includes('b')) {
            scale = Math.max(scaleX, scaleY);
          }
        } else if (resizeHandle.includes('t') || resizeHandle.includes('b')) {
          scale = scaleY;
        }

        stroke.fontSize = Math.max(10, Math.min(160, Math.round(baseFontSize * scale)));

        let nextX = origP.x;
        let nextY = origP.y;

        if (resizeHandle.includes('l')) {
          nextX = (origX + origW) - newW;
        } else if (resizeHandle.includes('r')) {
          nextX = origX;
        }

        if (resizeHandle.includes('t')) {
          nextY = (origY + origH) - newH;
        } else if (resizeHandle.includes('b')) {
          nextY = origY;
        }

        stroke.points = [{ x: nextX, y: nextY }];
        if (stroke.space && origP.rx !== undefined) {
          stroke.points[0].rx = (nextX - stroke.space.left) / Math.max(stroke.space.width, 1);
          stroke.points[0].ry = (nextY - stroke.space.top) / Math.max(stroke.space.height, 1);
        }
        return;
      }

      if (stroke.brush === 'airbrush') {
        stroke._cacheCanvas = null;
      }

      const snapPts = snapshot.points || snapshot;
      stroke.points = snapPts.map((origP) => {
        const nextX = anchorX + (origP.x - anchorX) * scaleX;
        const nextY = anchorY + (origP.y - anchorY) * scaleY;
        const pt = { x: nextX, y: nextY };
        if (stroke.space && origP.rx !== undefined) {
          pt.rx = (nextX - stroke.space.left) / Math.max(stroke.space.width, 1);
          pt.ry = (nextY - stroke.space.top) / Math.max(stroke.space.height, 1);
        }
        return pt;
      });
    });

    const maskScale = Math.sqrt(Math.abs(scaleX * scaleY));
    moveEraserMaskIds.forEach((id) => {
      const mask = strokes.find((stroke) => stroke.id === id);
      const snapshot = resizeSnapshot?.get(id);
      if (!mask || !snapshot?.points) return;
      mask.points = snapshot.points.map((point) => {
        const x = anchorX + (point.x - anchorX) * scaleX;
        const y = anchorY + (point.y - anchorY) * scaleY;
        return {
          ...point,
          x,
          y,
          ...(mask.space && point.rx !== undefined ? {
            rx: (x - mask.space.left) / Math.max(mask.space.width, 1),
            ry: (y - mask.space.top) / Math.max(mask.space.height, 1),
          } : {}),
        };
      });
      mask.width = Math.max(1, (snapshot.width || eraserSize) * maskScale);
      invalidateStrokeBounds(mask);
    });

    dirty = true;
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();

    syncSelectedStrokes();
  }

  function onRotatePointerDown(e) {
    if (isReadOnly) return;
    const blockedMessage = getObjectInteractionBlockMessage();
    if (blockedMessage) {
      showObjectInteractionMessage(blockedMessage);
      return;
    }
    e.stopPropagation();
    e.preventDefault();
    interactionMode = 'rotate';
    isPointerDown = true;
    moveSnapshot = null;
    resizeSnapshot = null;
    const box = getSelectionScreenBox();
    const worldBox = getSelectionWorldBounds();
    if (!box || !worldBox) return;

    rotateCenter = { x: worldBox.cx, y: worldBox.cy };
    const screenCenter = worldToScreen(rotateCenter.x, rotateCenter.y);
    rotateStartAngle = Math.atan2(e.clientY - screenCenter.y, e.clientX - screenCenter.x);
    selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
    rotateSnapshot = new Map();
    moveEraserMaskIds = new Set();
    selectedIds.forEach((id) => {
      const stroke = strokes.find((item) => item.id === id);
      if (stroke?.points) {
        rotateSnapshot.set(id, {
          points: JSON.parse(JSON.stringify(stroke.points)),
          rotation: stroke.rotation || 0,
        });
      }
    });
    strokes.filter((mask) => isEraserMask(mask) && mask.target_id && rotateSnapshot.has(String(mask.target_id))).forEach((mask) => {
      moveEraserMaskIds.add(mask.id);
      rotateSnapshot.set(mask.id, {
        points: JSON.parse(JSON.stringify(mask.points || [])),
        rotation: mask.rotation || 0,
      });
      selectionHistoryBefore.push(cloneBoardHistoryStroke(mask));
    });
    try {
      e.target?.setPointerCapture?.(e.pointerId);
    } catch (_) {}
    if (!beginObjectInteraction('rotate', rotateSnapshot)) abortObjectInteractionStart();
  }

  function applyRotate(e) {
    if (!rotateSnapshot?.size) return;
    const screenCenter = worldToScreen(rotateCenter.x, rotateCenter.y);
    const currentAngle = Math.atan2(e.clientY - screenCenter.y, e.clientX - screenCenter.x);
    let dAngle = currentAngle - rotateStartAngle;
    dAngle = ((dAngle + Math.PI) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2) - Math.PI;
    if (Math.abs(dAngle) < 0.0001) return;
    rotateStartAngle = currentAngle;

    const cos = Math.cos(dAngle);
    const sin = Math.sin(dAngle);

    selectedIds.forEach((id) => {
      const s = strokes.find((item) => item.id === id);
      if (!s || !s.points) return;
      s.rotation = Math.round(((s.rotation || 0) + (dAngle * 180 / Math.PI)) % 360);
      s.points.forEach((p) => {
        const rx = p.x - rotateCenter.x;
        const ry = p.y - rotateCenter.y;
        p.x = rotateCenter.x + rx * cos - ry * sin;
        p.y = rotateCenter.y + rx * sin + ry * cos;
        if (s.space && p.rx !== undefined) {
          p.rx = (p.x - s.space.left) / Math.max(s.space.width, 1);
          p.ry = (p.y - s.space.top) / Math.max(s.space.height, 1);
        }
      });
      invalidateStrokeBounds(s);
      if (s.brush === 'airbrush') {
        s._cacheCanvas = null;
      }
    });

    moveEraserMaskIds.forEach((id) => {
      const mask = strokes.find((stroke) => stroke.id === id);
      if (!mask?.points) return;
      mask.points.forEach((point) => {
        const rx = point.x - rotateCenter.x;
        const ry = point.y - rotateCenter.y;
        point.x = rotateCenter.x + rx * cos - ry * sin;
        point.y = rotateCenter.y + rx * sin + ry * cos;
        if (mask.space && point.rx !== undefined) {
          point.rx = (point.x - mask.space.left) / Math.max(mask.space.width, 1);
          point.ry = (point.y - mask.space.top) / Math.max(mask.space.height, 1);
        }
      });
      invalidateStrokeBounds(mask);
    });

    dirty = true;
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();

    syncSelectedStrokes();
  }

  function flipSelected(direction = 'h') {
    const wBox = getSelectionWorldBounds();
    if (!wBox) return;
    const cx = wBox.cx;
    const cy = wBox.cy;

    commitSelectedMutation((currentSelection) => {
      currentSelection.forEach((s) => {
        if (!s.points) return;
        s.points.forEach((p) => {
          if (direction === 'h') p.x = 2 * cx - p.x;
          else p.y = 2 * cy - p.y;
          if (s.space && p.rx !== undefined) {
            p.rx = (p.x - s.space.left) / Math.max(s.space.width, 1);
            p.ry = (p.y - s.space.top) / Math.max(s.space.height, 1);
          }
        });
        invalidateStrokeBounds(s);
        if (s.shape === 'brackets') {
          if (direction === 'h') s.flipH = !s.flipH;
          else s.flipV = !s.flipV;
        }
        if (s.brush === 'airbrush') s._cacheCanvas = null;
      });
      return currentSelection;
    }, true);
  }

  function groupSelected() {
    commitSelectedMutation((currentSelection) => {
      const groupId = generateId('grp');
      currentSelection.forEach((stroke) => { stroke.groupId = groupId; });
      return currentSelection;
    });
  }

  // --- Sticky Note Creation ---

  function createStickyNoteAt(e) {
    const space = (embeddedTarget || document.getElementById('canvas-window')) ? null : getActiveTaskContentRect();
    const p1 = pointForEvent(e, space);
    const noteW = 180 / viewScale;
    const noteH = 140 / viewScale;
    const p2 = {
      x: p1.x + noteW,
      y: p1.y + noteH,
      ...(space ? {
        rx: (p1.x + noteW - space.left) / space.width,
        ry: (p1.y + noteH - space.top) / space.height,
      } : {})
    };

    const newNote = {
      id: generateId('note'),
      page_id: currentPageId,
      type: 'note',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      text: '',
      colorTheme: 'yellow',
      points: [p1, p2],
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
    };

    strokes.push(newNote);
    selectedIds.clear();
    selectedIds.add(newNote.id);
    setTool('select');
    dirty = true;
    saveLocal();
    redraw();
    updateSelectionBox();
    scheduleSave();
    realtimeSyncAdapter?.onStrokeCommit?.(newNote);

    setTimeout(() => {
      const ta = objectLayer.querySelector(`[data-obj-id="${newNote.id}"] textarea`);
      if (ta) ta.focus();
    }, 50);
  }

  // --- Image Compression & Insertion ---

  function compressAndInsertImage(file, clientX, clientY) {
    if (isReadOnly) return;
    if (!file || !file.type.startsWith('image/')) return;
    const reader = new FileReader();
    reader.onload = (ev) => {
      const img = new Image();
      img.onload = () => {
        const maxDim = 1200;
        let w = img.width;
        let h = img.height;
        if (w > maxDim || h > maxDim) {
          if (w > h) { h = Math.round((h * maxDim) / w); w = maxDim; }
          else { w = Math.round((w * maxDim) / h); h = maxDim; }
        }

        const offCanvas = document.createElement('canvas');
        offCanvas.width = w;
        offCanvas.height = h;
        const oCtx = offCanvas.getContext('2d');
        oCtx.drawImage(img, 0, 0, w, h);
        const mime = 'image/jpeg';
        const dataUrl = offCanvas.toDataURL(mime, 0.82);

        const space = (embeddedTarget || document.getElementById('canvas-window')) ? null : getActiveTaskContentRect();
        const origin = canvasDocumentOrigin();
        const canvasW = canvas.width / Math.max(dpr, 1);
        const canvasH = canvas.height / Math.max(dpr, 1);

        const targetDisplayW = Math.min(420, w);
        const targetDisplayH = Math.round((targetDisplayW * h) / w);
        const worldW = targetDisplayW / viewScale;
        const worldH = targetDisplayH / viewScale;

        let p1;
        if (clientX !== undefined && clientY !== undefined &&
            clientX >= origin.left - window.scrollX && clientX <= origin.left - window.scrollX + canvasW &&
            clientY >= origin.top - window.scrollY && clientY <= origin.top - window.scrollY + canvasH) {
          const clickEv = { pageX: clientX + window.scrollX, pageY: clientY + window.scrollY };
          p1 = pointForEvent(clickEv, space);
        } else {
          // Centered directly in the visible board viewport
          const worldCenterX = (-viewOffsetX) / viewScale + canvasW / 2;
          const worldCenterY = (-viewOffsetY) / viewScale + canvasH / 2;
          p1 = {
            x: worldCenterX - worldW / 2,
            y: worldCenterY - worldH / 2,
          };
          if (space) {
            p1.rx = (p1.x - space.left) / Math.max(space.width, 1);
            p1.ry = (p1.y - space.top) / Math.max(space.height, 1);
          }
        }

        const p2 = {
          x: p1.x + worldW,
          y: p1.y + worldH,
          ...(space ? {
            rx: (p1.x + worldW - space.left) / space.width,
            ry: (p1.y + worldH - space.top) / space.height,
          } : {})
        };

        const newImgStroke = {
          id: generateId('img'),
          page_id: currentPageId,
          type: 'image',
          layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
          userId: getCurrentUserId(),
          src: dataUrl,
          sourceNaturalWidth: Number(img.naturalWidth) || w,
          sourceNaturalHeight: Number(img.naturalHeight) || h,
          initialDisplayWidthWorld: worldW,
          initialDisplayHeightWorld: worldH,
          crop: { x: 0, y: 0, width: 1, height: 1 },
          rotation: 0,
          opacity: 1,
          points: [p1, p2],
          space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
        };

        redoStack = [];
        strokes.push(newImgStroke);
        recordBoardHistoryMutation([], [newImgStroke]);
        selectedIds.clear();
        selectedIds.add(newImgStroke.id);
        setTool('select');
        dirty = true;
        saveLocal();
        redraw();
        updateSelectionBox();
        scheduleSave({ reason: 'insert-image', objectIds: [newImgStroke.id] });
        realtimeSyncAdapter?.onStrokeCommit?.(newImgStroke);
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(file);
  }

  function insertImageFile(file, clientX, clientY) {
    if (isReadOnly || !file || typeof file.type !== 'string' || !file.type.startsWith('image/')) return false;
    compressAndInsertImage(file, clientX, clientY);
    return true;
  }

  function insertPdfPlaceholder(file) {
    if (isReadOnly) return;
    const space = getActiveTaskContentRect();
    const origin = canvasDocumentOrigin();
    const p1 = pointForEvent({ pageX: origin.left + 200, pageY: origin.top + 200 }, space);
    const pdfCard = {
      id: generateId('pdf'),
      page_id: currentPageId,
      type: 'widget',
      widgetType: 'pdf',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      points: [p1, { x: p1.x + 280, y: p1.y + 180 }],
      data: { name: file.name, pagesCount: 1 },
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
    };
    strokes.push(pdfCard);
    recordBoardHistoryMutation([], [pdfCard]);
    setTool('select');
    redraw();
    realtimeSyncAdapter?.onStrokeCommit?.(pdfCard);
  }

  // --- Text Editor ---

  function finishTextEntry(shouldCommit) {
    const input = textEditor;
    if (!input) return;
    textEditor = null;
    const text = String(input.value || '').trim();
    const draft = input._canvasTextDraft;
    input.remove();
    if (!shouldCommit || !text || !draft) return;

    if (draft.existingId) {
      const existing = strokes.find((s) => s.id === draft.existingId);
      if (existing) {
        const before = cloneBoardHistoryStroke(existing);
        existing.text = text;
        dirty = true;
        saveLocal();
        redraw();
        updateSelectionBox();
        recordBoardHistoryMutation([before], [existing]);
        scheduleSave();
        realtimeSyncAdapter?.onStrokeCommit?.(existing);
        return;
      }
    }

    const newText = {
      id: generateId('txt'),
      page_id: currentPageId,
      type: 'text',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      text,
      color: draft.color,
      fontSize: draft.fontSize,
      space: draft.space,
      points: [draft.point],
    };

    strokes.push(newText);
    recordBoardHistoryMutation([], [newText]);
    selectedIds.clear();
    selectedIds.add(newText.id);
    setTool('select');
    redoStack = [];
    dirty = true;
    saveLocal();
    redraw();
    updateSelectionBox();
    scheduleSave();
    realtimeSyncAdapter?.onStrokeCommit?.(newText);
  }

  function beginTextEntry(e, space, point, existingTextObj) {
    if (isReadOnly) return;
    finishTextEntry(true);
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'boo-canvas-text-editor';
    input.setAttribute('aria-label', 'Текстовый блок на доске');
    input.placeholder = 'Введите текст и нажмите Enter';
    if (existingTextObj) {
      input.value = existingTextObj.text || '';
    }
    input._canvasTextDraft = {
      point,
      color: existingTextObj?.color || penColor,
      fontSize: existingTextObj?.fontSize || Math.max(16, penSize * 5),
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
      existingId: existingTextObj?.id || null,
    };
    input.style.left = `${Math.max(8, Math.min(e.clientX, window.innerWidth - 240))}px`;
    input.style.top = `${Math.max(8, Math.min(e.clientY, window.innerHeight - 48))}px`;
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        finishTextEntry(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        finishTextEntry(false);
      }
    });
    input.addEventListener('blur', () => finishTextEntry(true), { once: true });
    document.body.appendChild(input);
    textEditor = input;
    input.focus();
    if (input.select) input.select();
  }

  // --- Operations (Duplicate, Order, Delete) ---

  let pasteLastTargetWorld = null;
  let pasteCount = 0;

  function copySelected() {
    expandSelectedGroups();
    const selectedObjects = strokes.filter((s) => selectedIds.has(s.id) && canSelectStroke(s));
    const selectedFrameIds = new Set(selectedObjects.filter((stroke) => stroke.role === 'frame').map((stroke) => String(stroke.id)));
    const clipboardObjectIds = new Set(selectedObjects.map((stroke) => String(stroke.id)));
    selectedFrameIds.forEach((frameId) => {
      strokes.forEach((stroke) => {
        const strokeId = String(stroke.id);
        if (String(stroke.frameId || '') === frameId && canSelectStroke(stroke) && !clipboardObjectIds.has(strokeId)) {
          selectedObjects.push(stroke);
          clipboardObjectIds.add(strokeId);
        }
      });
    });
    selectedObjects.filter((stroke) => stroke.type === 'connector')
      .forEach((stroke) => getConnectorScreenPoints(stroke, getActiveTaskContentRect()));
    const selectedObjectIds = new Set(selectedObjects.map((stroke) => String(stroke.id)));
    clipboardObjects = [...selectedObjects, ...strokes.filter((stroke) => (
      isEraserMask(stroke) && selectedObjectIds.has(String(stroke.target_id || ''))
    ))]
      .map((s) => JSON.parse(JSON.stringify(s)));
    try {
      if (clipboardObjects.length > 0 && navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(JSON.stringify({
          source: 'boostudy_canvas',
          timestamp: Date.now(),
          objects: clipboardObjects,
        }));
      }
    } catch (_) {}
  }

  function cutSelected() {
    if (isReadOnly) return;
    copySelected();
    deleteSelected();
  }

  function pasteClipboardObjects() {
    if (isReadOnly) return;
    if (!clipboardObjects || clipboardObjects.length === 0) return;
    const newSelected = new Set();

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    let hasPoints = false;
    clipboardObjects.forEach((orig) => {
      if (orig && Array.isArray(orig.points)) {
        orig.points.forEach((p) => {
          if (typeof p.x === 'number' && typeof p.y === 'number') {
            minX = Math.min(minX, p.x);
            maxX = Math.max(maxX, p.x);
            minY = Math.min(minY, p.y);
            maxY = Math.max(maxY, p.y);
            hasPoints = true;
          }
        });
      }
    });

    const origCenterX = hasPoints ? (minX + maxX) / 2 : 0;
    const origCenterY = hasPoints ? (minY + maxY) / 2 : 0;

    let targetWorldX = null;
    let targetWorldY = null;
    if (lastPointerPos && typeof lastPointerPos.clientX === 'number') {
      const origin = canvasDocumentOrigin();
      const canvasW = canvas.width / Math.max(dpr, 1);
      const canvasH = canvas.height / Math.max(dpr, 1);
      const cx = lastPointerPos.clientX;
      const cy = lastPointerPos.clientY;
      if (cx >= origin.left - window.scrollX && cx <= origin.left - window.scrollX + canvasW &&
          cy >= origin.top - window.scrollY && cy <= origin.top - window.scrollY + canvasH) {
        const pt = pointForEvent({ clientX: cx, clientY: cy }, null);
        targetWorldX = pt.x;
        targetWorldY = pt.y;
      }
    }

    let dx, dy;
    if (targetWorldX !== null && hasPoints) {
      dx = targetWorldX - origCenterX;
      dy = targetWorldY - origCenterY;
      if (pasteLastTargetWorld && Math.hypot(targetWorldX - pasteLastTargetWorld.x, targetWorldY - pasteLastTargetWorld.y) < 6) {
        pasteCount += 1;
        dx += (20 * pasteCount) / viewScale;
        dy += (20 * pasteCount) / viewScale;
      } else {
        pasteCount = 0;
        pasteLastTargetWorld = { x: targetWorldX, y: targetWorldY };
        if (Math.hypot(dx, dy) < 8) {
          dx += 24 / viewScale;
          dy += 24 / viewScale;
        }
      }
    } else {
      pasteCount += 1;
      dx = (24 * pasteCount) / viewScale;
      dy = (24 * pasteCount) / viewScale;
    }

    const pastedObjects = [];
    const pastedIds = new Map();
    const pastedGroupIds = new Map();
    clipboardObjects.forEach((orig) => {
      const clone = JSON.parse(JSON.stringify(orig));
      clone.id = generateId(clone.type || 'obj');
      pastedIds.set(String(orig.id), String(clone.id));
      if (clone.groupId) {
        const sourceGroupId = String(clone.groupId);
        if (!pastedGroupIds.has(sourceGroupId)) pastedGroupIds.set(sourceGroupId, generateId('grp'));
        clone.groupId = pastedGroupIds.get(sourceGroupId);
      }
      if (orig.layer === 'teacher' || isTeacherDraftMode) {
        clone.layer = 'teacher';
      }
      if (clone.points) {
        clone.points.forEach((p) => {
          p.x += dx;
          p.y += dy;
          if (clone.space) {
            p.rx = (p.x - clone.space.left) / Math.max(clone.space.width, 1);
            p.ry = (p.y - clone.space.top) / Math.max(clone.space.height, 1);
          }
        });
      }
      invalidateStrokeBounds(clone);
      clone.page_id = currentPageId;
      strokes.push(clone);
      pastedObjects.push(clone);
    });
    pastedObjects.forEach((clone) => {
      if (clone.frameId) {
        const pastedFrameId = pastedIds.get(String(clone.frameId));
        if (pastedFrameId) clone.frameId = pastedFrameId;
        else if (!strokes.some((stroke) => String(stroke.id) === String(clone.frameId) && stroke.role === 'frame')) delete clone.frameId;
      }
      if (clone.target_id) clone.target_id = pastedIds.get(String(clone.target_id)) || '';
      if (clone.connectorAnchors) {
        ['start', 'end'].forEach((end) => {
          const attachment = clone.connectorAnchors[end];
          if (!attachment) return;
          const pastedTargetId = pastedIds.get(String(attachment.objectId));
          if (pastedTargetId) attachment.objectId = pastedTargetId;
          else if (!strokes.some((stroke) => String(stroke.id) === String(attachment.objectId))) {
            delete clone.connectorAnchors[end];
          }
        });
        if (!clone.connectorAnchors.start && !clone.connectorAnchors.end) delete clone.connectorAnchors;
      }
      if (clone.imageAttachment) {
        const pastedImageId = pastedIds.get(String(clone.imageAttachment.imageId || ''));
        if (pastedImageId) clone.imageAttachment.imageId = pastedImageId;
        else delete clone.imageAttachment;
      }
      if (!isEraserMask(clone)) newSelected.add(clone.id);
      realtimeSyncAdapter?.onStrokeCommit?.(clone);
    });

    recordBoardHistoryMutation([], pastedObjects);
    selectedIds = newSelected;
    setTool('select');
    dirty = true;
    saveLocal();
    redraw();
    updateSelectionBox();
    scheduleSave();
  }

  function duplicateSelected() {
    if (isReadOnly) return;
    copySelected();
    pasteClipboardObjects();
  }

  function deleteSelected() {
    if (isReadOnly) return;
    expandSelectedGroups();
    if (selectedIds.size === 0) return;
    const deletedIds = Array.from(selectedIds).filter((id) => {
      const s = strokes.find((item) => item.id === id);
      return canDeleteStroke(s);
    });
    if (deletedIds.length === 0) return;
    const selectedIdSet = new Set(deletedIds.map(String));
    const deletedStrokes = strokes.filter((stroke) => (
      selectedIdSet.has(String(stroke.id))
      || (isEraserMask(stroke) && selectedIdSet.has(String(stroke.target_id || '')))
    ));
    const delSet = new Set(deletedStrokes.map((stroke) => String(stroke.id)));
    const deletedFrameIds = new Set(deletedStrokes.filter((stroke) => stroke.role === 'frame').map((stroke) => String(stroke.id)));
    const detachedMembers = strokes.filter((stroke) => (
      stroke.frameId && deletedFrameIds.has(String(stroke.frameId)) && !delSet.has(String(stroke.id))
    ));
    materializeImageAttachments();
    const deletedImageIds = new Set(deletedStrokes.filter((stroke) => stroke.type === 'image').map((stroke) => String(stroke.id)));
    const detachedAnnotations = strokes.filter((stroke) => (
      stroke.imageAttachment && deletedImageIds.has(String(stroke.imageAttachment.imageId || ''))
      && !delSet.has(String(stroke.id))
    ));
    const detachedBefore = new Map([...detachedMembers, ...detachedAnnotations]
      .map((stroke) => [String(stroke.id), cloneBoardHistoryStroke(stroke)]));
    detachedMembers.forEach((stroke) => { delete stroke.frameId; });
    detachedAnnotations.forEach((stroke) => { delete stroke.imageAttachment; });
    detachConnectorsFromTargets(deletedIds, { excludeIds: delSet });
    const broadcastIds = deletedIds.filter((id) => {
      const s = strokes.find((item) => item.id === id);
      return s && (s.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
    });
    deletedStrokes.forEach((stroke) => {
      if (!broadcastIds.includes(stroke.id)) broadcastIds.push(stroke.id);
    });
    const detachedAfter = [...new Map([...detachedMembers, ...detachedAnnotations]
      .map((stroke) => [String(stroke.id), stroke])).values()];
    recordBoardHistoryMutation([...deletedStrokes, ...detachedBefore.values()], detachedAfter);
    rememberDeletedStrokeIds(Array.from(delSet));
    strokes = strokes.filter((s) => !delSet.has(String(s.id)));
    getActivePage().strokes = strokes;
    deletedIds.forEach((id) => selectedIds.delete(id));
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: 'delete', objectIds: [...deletedStrokes, ...detachedAfter].map((stroke) => stroke.id) });
    if (broadcastIds.length > 0) {
      realtimeSyncAdapter?.onStrokesDelete?.(broadcastIds);
    }
    const detachedUpdates = detachedAfter.filter(canSyncImageAnnotation);
    if (detachedUpdates.length) realtimeSyncAdapter?.onStrokesUpdate?.(detachedUpdates);
  }

  function deleteSingleStroke(id) {
    if (isReadOnly) return;
    const s = strokes.find((item) => item.id === id);
    if (!canDeleteStroke(s)) return;
    const attachedMasks = strokes.filter((item) => isEraserMask(item) && String(item.target_id || '') === String(id));
    const deletedStrokes = [s, ...attachedMasks];
    const detachedMembers = s.role === 'frame'
      ? strokes.filter((stroke) => String(stroke.frameId || '') === String(s.id)) : [];
    materializeImageAttachments();
    const deletedIds = deletedStrokes.map((item) => String(item.id));
    const deletedIdSet = new Set(deletedIds);
    const detachedAnnotations = s.type === 'image' ? strokes.filter((stroke) => (
      stroke.imageAttachment && String(stroke.imageAttachment.imageId || '') === String(s.id)
      && !deletedIdSet.has(String(stroke.id))
    )) : [];
    const detachedBefore = new Map([...detachedMembers, ...detachedAnnotations]
      .map((stroke) => [String(stroke.id), cloneBoardHistoryStroke(stroke)]));
    detachedMembers.forEach((stroke) => { delete stroke.frameId; });
    detachedAnnotations.forEach((stroke) => { delete stroke.imageAttachment; });
    detachConnectorsFromTargets([id], { excludeIds: deletedStrokes.map((stroke) => stroke.id) });
    const detachedAfter = [...new Map([...detachedMembers, ...detachedAnnotations]
      .map((stroke) => [String(stroke.id), stroke])).values()];
    recordBoardHistoryMutation([...deletedStrokes, ...detachedBefore.values()], detachedAfter);
    rememberDeletedStrokeIds(deletedIds);
    const wasTeacherDraft = (s.layer === 'teacher' && !isReviewMode);
    strokes = strokes.filter((item) => !deletedIdSet.has(String(item.id)));
    getActivePage().strokes = strokes;
    selectedIds.delete(id);
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: 'delete', objectIds: [...deletedIds, ...detachedAfter.map((stroke) => stroke.id)] });
    if (!wasTeacherDraft) {
      realtimeSyncAdapter?.onStrokesDelete?.(deletedIds);
    }
    const detachedUpdates = detachedAfter.filter(canSyncImageAnnotation);
    if (detachedUpdates.length) realtimeSyncAdapter?.onStrokesUpdate?.(detachedUpdates);
  }

  function commitBoardOrderMutation(reorder) {
    if (isReadOnly) return false;
    const page = getActivePage();
    const selected = getLiveSelectedStrokes();
    if (!page || !selected.length || !selected.every(canDeleteStroke)) return false;
    const selectedStrokeIds = selected.map((stroke) => String(stroke.id));
    const selectedSet = new Set(selectedStrokeIds);
    const beforeOrder = page.strokes.map((stroke) => String(stroke.id || ''));
    reorder(page.strokes, selectedSet);
    const afterOrder = page.strokes.map((stroke) => String(stroke.id || ''));
    if (!recordBoardOrderMutation(page.id, beforeOrder, afterOrder, selectedStrokeIds)) return false;

    setPageBoardOrderIndexes(page);
    if (page.id === currentPageId) strokes = page.strokes;
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: 'order', objectIds: selectedStrokeIds });
    realtimeSyncAdapter?.onStrokesOrderChange?.(page.id, afterOrder, selectedStrokeIds);
    return true;
  }

  function bringForward() {
    commitBoardOrderMutation((pageStrokes, selectedSet) => {
      for (let i = pageStrokes.length - 2; i >= 0; i--) {
        if (selectedSet.has(String(pageStrokes[i].id)) && !selectedSet.has(String(pageStrokes[i + 1].id))) {
          const temp = pageStrokes[i];
          pageStrokes[i] = pageStrokes[i + 1];
          pageStrokes[i + 1] = temp;
        }
      }
    });
  }

  function sendBackward() {
    commitBoardOrderMutation((pageStrokes, selectedSet) => {
      for (let i = 1; i < pageStrokes.length; i++) {
        if (selectedSet.has(String(pageStrokes[i].id)) && !selectedSet.has(String(pageStrokes[i - 1].id))) {
          const temp = pageStrokes[i];
          pageStrokes[i] = pageStrokes[i - 1];
          pageStrokes[i - 1] = temp;
        }
      }
    });
  }

  function bringToFront() {
    commitBoardOrderMutation((pageStrokes, selectedSet) => {
      const moving = [];
      const remaining = [];
      pageStrokes.forEach((stroke) => (selectedSet.has(String(stroke.id)) ? moving : remaining).push(stroke));
      pageStrokes.splice(0, pageStrokes.length, ...remaining, ...moving);
    });
  }

  function sendToBack() {
    commitBoardOrderMutation((pageStrokes, selectedSet) => {
      const moving = [];
      const remaining = [];
      pageStrokes.forEach((stroke) => (selectedSet.has(String(stroke.id)) ? moving : remaining).push(stroke));
      pageStrokes.splice(0, pageStrokes.length, ...moving, ...remaining);
    });
  }

  function takeLatestActorHistoryAction(history) {
    const actorId = currentHistoryActorId();
    for (let index = history.length - 1; index >= 0; index -= 1) {
      const actionActorId = String(history[index]?.actorId || actorId);
      if (actionActorId === actorId) return history.splice(index, 1)[0];
    }
    return null;
  }

  function undo() {
    if (isReadOnly) return;
    const historyAction = takeLatestActorHistoryAction(boardUndoHistory);
    if (historyAction) {
      const action = historyAction;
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
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    saveLocal();
    scheduleSave({ reason: 'undo', objectIds: [popped.id] });
    if (popped && popped.id && (popped.layer !== 'teacher' || isReviewMode || isTeacherDraftMode)) {
      realtimeSyncAdapter?.onStrokesDelete?.([popped.id]);
    }
  }

  function redo() {
    if (isReadOnly) return;
    const historyAction = takeLatestActorHistoryAction(boardRedoHistory);
    if (historyAction) {
      const action = historyAction;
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
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    saveLocal();
    scheduleSave({ reason: 'redo', objectIds: [restored.id] });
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
    const clearedIds = strokes.map((stroke) => stroke.id);
    recordBoardHistoryMutation(strokes, []);
    rememberDeletedStrokeIds(clearedIds);
    strokes.length = 0;
    redoStack = [];
    selectedIds.clear();
    dirty = true;
    redraw();
    updateSelectionBox();
    saveLocal();
    scheduleSave({ reason: 'clear', objectIds: clearedIds });
    updateSaveStatus('unsaved');
    realtimeSyncAdapter?.onBoardClear?.(currentPageId);
  }

  // --- Persistence Engine ---

  function usesRoomPersistence() {
    return (contextType === 'lesson' || contextType === 'lesson_task' ||
      (contextType === 'sandbox_workspace' && Boolean(window.trainerOsConfig?.sandbox_mode))) &&
      !Boolean(window.trainerOsConfig?.homework_mode);
  }

  function scheduleSave(event = {}) {
    if (event?.notify !== false) {
      notifyDocumentChange(event?.reason || 'local-mutation', event?.objectIds || [], event?.pageId || currentPageId);
    }
    if (usesRoomPersistence()) return;
    if (saveTimer) clearTimeout(saveTimer);
    updateSaveStatus('unsaved');
    saveTimer = setTimeout(() => saveToServer(), 3000);
  }

  async function saveToServer() {
    if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; }
    if (usesRoomPersistence()) return true;
    if (!taskId) return false;
    if (pendingSavePromise) await waitPendingSave();
    if (!dirty && strokes.length === 0) return true;

    updateSaveStatus('saving');

    const cleanStrokesForSave = (arr) => (arr || []).map((s) => {
      const copy = { ...s };
      delete copy._bounds;
      delete copy._cacheCanvas;
      delete copy._cacheOrigin;
      delete copy._airbrushCacheState;
      return copy;
    });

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

    pendingSavePromise = (async () => {
      try {
        const response = await fetch('/api/canvas/save', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
            'X-Requested-With': 'XMLHttpRequest',
          },
          body: JSON.stringify(body),
        });
        if (!response.ok) throw new Error('Не удалось сохранить холст');
        dirty = false;
        updateSaveStatus('saved');
        if (strokes && strokes.length > 0 && typeof window.triggerAchievement === 'function') {
          window.triggerAchievement('canvas_save');
        }
        loadState.lastAt = 0;
        loadState.lastData = null;
        saveLocal();
        updateBadge();
        return true;
      } catch (e) {
        console.warn('Canvas save failed:', e);
        updateSaveStatus('unsaved');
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

    loadState.key = key;
    loadState.promise = fetch('/api/canvas/load?' + params.toString(), {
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
    const isLessonRoom = (contextType === 'lesson' || contextType === 'lesson_task' || (contextType === 'sandbox_workspace' && Boolean(window.trainerOsConfig?.sandbox_mode))) && !Boolean(window.trainerOsConfig?.homework_mode);
    if (isLessonRoom) return;

    if (!taskId) {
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
        if (s) delete s._bounds;
        if (s && s._cacheCanvas && !(s._cacheCanvas instanceof HTMLCanvasElement)) {
          delete s._cacheCanvas;
          delete s._cacheOrigin;
        }
        if (s) delete s._airbrushCacheState;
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
    const metrics = getCanvasViewportMetrics();
    zoomAtPoint(metrics.clientLeft + metrics.width / 2, metrics.clientTop + metrics.height / 2, factor);
  }

  function zoomAtPoint(clientX, clientY, factor) {
    const metrics = getCanvasViewportMetrics();
    const { x: mouseX, y: mouseY } = clientToViewport(clientX, clientY, metrics);
    const { width, height } = metrics;

    const prevScale = viewScale;
    const nextScale = Math.max(0.2, Math.min(4.0, viewScale * factor));
    if (Math.abs(nextScale - prevScale) < 0.001) return;

    const worldX = (mouseX - width / 2 - viewOffsetX) / prevScale + width / 2;
    const worldY = (mouseY - height / 2 - viewOffsetY) / prevScale + height / 2;

    viewScale = nextScale;
    viewOffsetX = mouseX - width / 2 - (worldX - width / 2) * nextScale;
    viewOffsetY = mouseY - height / 2 - (worldY - height / 2) * nextScale;

    updateZoomBadge();
    redraw();
    updateSelectionBox();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
    notifyCameraChange('zoom');
  }

  function resetZoom() {
    viewScale = 1;
    viewOffsetX = 0;
    viewOffsetY = 0;
    updateZoomBadge();
    redraw();
    updateSelectionBox();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
    notifyCameraChange('reset');
  }

  function updateZoomBadge() {
    const zoomLabel = document.getElementById('boo-tb-zoom-label');
    if (zoomLabel) zoomLabel.textContent = `${Math.round(viewScale * 100)}%`;
  }

  function onWheel(e) {
    if (!isOpen) return;
    if (e.shiftKey) {
      e.preventDefault();
      viewOffsetX -= e.deltaY;
      redraw();
      updateSelectionBox();
      realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
      notifyCameraChange('pan');
      return;
    }
    e.preventDefault();
    const zoomFactor = e.deltaY < 0 ? 1.10 : 1 / 1.10;
    zoomAtPoint(e.clientX, e.clientY, zoomFactor);
  }

  function canvasDocumentOrigin() {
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
    const clientX = Number.isFinite(Number(e?.clientX))
      ? Number(e.clientX)
      : (Number.isFinite(Number(e?.pageX)) ? Number(e.pageX) - window.scrollX : undefined);
    const clientY = Number.isFinite(Number(e?.clientY))
      ? Number(e.clientY)
      : (Number.isFinite(Number(e?.pageY)) ? Number(e.pageY) - window.scrollY : undefined);
    const world = screenToWorld(clientX, clientY);
    if (!space) return world;
    const origin = canvasDocumentOrigin();
    const x = origin.left + world.x;
    const y = origin.top + world.y;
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
    const mapped = resolvePointForRender(worldPoint, stroke, activeRect);
    if (stroke && stroke.space) {
      const origin = canvasDocumentOrigin();
      return worldToViewport(mapped.x - origin.left, mapped.y - origin.top);
    }
    return worldToViewport(mapped.x, mapped.y);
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
    if (t === 'ruler' || t === 'protractor') {
      if (!isReadOnly) insertInteractiveWidget(t);
      else t = 'select';
      if (t !== 'select') return;
    }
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
    if (tool === 'shape') {
      currentShape = ALL_SHAPE_IDS.includes(t) ? t : currentShape;
    } else if (tool === 'eraser_stroke' || tool === 'eraser_object') {
      currentEraserMode = tool;
    }
    saveToolFamilyPreferences();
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
    dispatchCanvasEvent('tool-change', {
      tool,
      brush: currentBrush,
      shape: currentShape,
      eraser: currentEraserMode,
    });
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

      if (code === 'KeyG' || key === 'g' || key === 'п') {
        const selected = getLiveSelectedStrokes();
        if (selected.length > 1) {
          if (!isReadOnly) {
            if (e.shiftKey) ungroupSelected();
            else groupSelected();
          }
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

  // --- Open / Close Lifecycle ---

  async function open() {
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

  function close() {
    if (!isOpen) return;
    if (roomCursorSpotlight) setCursorSpotlight(false);
    else if (roomCursorHeartbeat) {
      clearInterval(roomCursorHeartbeat);
      roomCursorHeartbeat = null;
    }
    Array.from(remoteRoomCursors.keys()).forEach(removeRemoteRoomCursor);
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
    syncFabVisibility();
    window.dispatchEvent(new CustomEvent('boo-canvas:statechange', { detail: { open: false, embedded: Boolean(embeddedTarget) } }));
  }

  function toggle() {
    if (!hasValidContext()) return;
    if (isOpen) close(); else open();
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
    if (!isOpen) open();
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
        close();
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
      const penBtn = document.getElementById('boo-tb-pen-disclosure');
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
      penBtn?.setAttribute('aria-expanded', 'true');
    } else {
      brushMenu.style.display = 'none';
      brushMenu.classList.remove('active');
      document.getElementById('boo-tb-pen-disclosure')?.setAttribute('aria-expanded', 'false');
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
      const shapeBtn = document.getElementById('boo-tb-shape-disclosure');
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
      shapeBtn?.setAttribute('aria-expanded', 'true');
    } else {
      shapesMenu.style.display = 'none';
      shapesMenu.classList.remove('active');
      document.getElementById('boo-tb-shape-disclosure')?.setAttribute('aria-expanded', 'false');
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
        carryAirbrushPreviewCache(remoteLiveStrokes.get(strokeId), payload.stroke);
        remoteLiveStrokes.set(strokeId, payload.stroke);
      }
      // Fail-safe auto-commit: if board_stroke was delayed or dropped over network,
      // never let the drawn stroke vanish from the screen!
      setTimeout(() => {
        if (remoteLiveStrokes.has(strokeId)) {
          const fallbackStroke = remoteLiveStrokes.get(strokeId);
          remoteLiveStrokes.delete(strokeId);
          let curPg = pages.find((p) => p.id === pageId);
          let committedFallback = false;
          if (fallbackStroke && curPg && !curPg.strokes.some((s) => s.id === strokeId)) {
            curPg.strokes.push(fallbackStroke);
            if (currentPageId === pageId) strokes = curPg.strokes;
            committedFallback = true;
          }
          redraw();
          if (committedFallback) notifyDocumentChange('remote-live-fallback', [strokeId], pageId);
        }
      }, 4000);
    } else if (payload.stroke && Array.isArray(payload.stroke.points) && payload.stroke.points.length > 0) {
      payload.stroke.page_id = pageId;
      carryAirbrushPreviewCache(remoteLiveStrokes.get(strokeId), payload.stroke);
      remoteLiveStrokes.set(strokeId, payload.stroke);
    } else {
      let existing = remoteLiveStrokes.get(strokeId);
      const isEraser = Boolean(payload.style?.eraser || payload.stroke?.eraser
        || payload.stroke?.tool === 'eraser' || payload.stroke?.tool === 'eraser_stroke');
      const liveType = ['shape', 'connector', 'highlighter'].includes(String(payload.style?.type || ''))
        ? String(payload.style.type)
        : 'stroke';
      if (!existing) {
        existing = {
          id: strokeId,
          page_id: pageId,
          type: liveType,
          shape: String(payload.style?.shape || ''),
          tool: isEraser ? 'eraser_stroke' : 'pen',
          brush: String(payload.style?.brush || 'ballpoint'),
          style: String(payload.style?.stroke_style || 'solid'),
          fill: String(payload.style?.fill || 'none'),
          fillColor: String(payload.style?.fill_color || payload.style?.color || '#4f46e5'),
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
      if (payload.style?.type && ['shape', 'connector', 'highlighter'].includes(String(payload.style.type))) {
        existing.type = String(payload.style.type);
      }
      if (payload.style?.brush) existing.brush = String(payload.style.brush);
      if (payload.style?.stroke_style) existing.style = String(payload.style.stroke_style);
      if (payload.style?.fill) existing.fill = String(payload.style.fill);
      if (payload.style?.fill_color) existing.fillColor = String(payload.style.fill_color);
      if (payload.style?.color) existing.color = String(payload.style.color);
      if (payload.style?.size !== undefined) {
        existing.size = Number(payload.style.size) || existing.size;
        existing.width = existing.size;
      }
      if (payload.style?.opacity !== undefined) existing.opacity = Number(payload.style.opacity);
      if (Array.isArray(payload.points)) {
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
        } else if (!existing.points || existing.points.length === 0) {
          existing.points = payload.points.slice();
        } else {
          payload.points.forEach((pt) => {
            const lastPt = existing.points[existing.points.length - 1];
            if (!lastPt || Math.abs(lastPt.x - pt.x) > 0.001 || Math.abs(lastPt.y - pt.y) > 0.001) {
              existing.points.push(pt);
            }
          });
        }
      }
    }
    const trackedPreview = remoteLiveStrokes.get(strokeId);
    if (trackedPreview && options.skipRedraw) remoteLiveStrokeDedicatedPreview.add(trackedPreview);
    else if (trackedPreview) remoteLiveStrokeDedicatedPreview.delete(trackedPreview);
    if (!options.skipRedraw) scheduleRedraw();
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

  function normalizeTableRevision(revision) {
    if (Number.isFinite(Number(revision))) return { counter: Number(revision), actor: '' };
    if (!revision || typeof revision !== 'object') return { counter: 0, actor: '' };
    return {
      counter: Math.max(0, Number(revision.counter) || 0),
      actor: String(revision.actor || '').slice(0, 120),
    };
  }

  function compareTableRevisions(left, right) {
    const a = normalizeTableRevision(left);
    const b = normalizeTableRevision(right);
    if (a.counter !== b.counter) return a.counter - b.counter;
    return a.actor === b.actor ? 0 : (a.actor > b.actor ? 1 : -1);
  }

  function mergeEditableTableData(existingData, incomingData) {
    const safeCells = (data) => Array.isArray(data?.cells)
      ? data.cells.slice(0, 24).map((row) =>
        (Array.isArray(row) ? row : []).slice(0, 8).map((value) => String(value ?? '').slice(0, 200))
      )
      : [];
    const existingCells = safeCells(existingData);
    const incomingCells = safeCells(incomingData);
    const existingStructure = normalizeTableRevision(existingData?.tableStructureRevision);
    const incomingStructure = normalizeTableRevision(incomingData?.tableStructureRevision);
    const useIncomingStructure = compareTableRevisions(incomingStructure, existingStructure) > 0;
    const baseCells = useIncomingStructure ? incomingCells : existingCells;
    const fallbackCells = useIncomingStructure ? existingCells : incomingCells;
    const shapeCells = baseCells.length ? baseCells : fallbackCells;
    const rowCount = Math.max(1, Math.min(24, shapeCells.length || 1));
    const columnCount = Math.max(1, Math.min(8, Math.max(1, ...shapeCells.slice(0, rowCount).map((row) => row.length))));
    const cells = [];
    const cellRevisions = {};

    for (let rowIndex = 0; rowIndex < rowCount; rowIndex += 1) {
      const row = [];
      for (let columnIndex = 0; columnIndex < columnCount; columnIndex += 1) {
        const key = rowIndex + ':' + columnIndex;
        const localValue = existingCells[rowIndex]?.[columnIndex];
        const remoteValue = incomingCells[rowIndex]?.[columnIndex];
        const localHasValue = localValue !== undefined;
        const remoteHasValue = remoteValue !== undefined;
        const localRevision = existingData?.cellRevisions?.[key];
        const remoteRevision = incomingData?.cellRevisions?.[key];
        let useRemote = false;
        if (!localHasValue) useRemote = true;
        else if (!remoteHasValue) useRemote = false;
        else {
          const revisionOrder = compareTableRevisions(remoteRevision, localRevision);
          useRemote = revisionOrder > 0
            || (revisionOrder === 0 && String(remoteValue) > String(localValue));
        }
        row.push((useRemote ? remoteValue : localValue) ?? '');
        const chosenRevision = useRemote ? remoteRevision : localRevision;
        if (chosenRevision !== undefined) cellRevisions[key] = normalizeTableRevision(chosenRevision);
      }
      cells.push(row);
    }

    const result = { ...existingData, ...incomingData, cells, cellRevisions };
    result.tableStructureRevision = useIncomingStructure ? incomingStructure : existingStructure;
    return result;
  }

  function mergeRemoteStroke(existing, incoming) {
    const merged = { ...existing, ...incoming };
    if (existing?.widgetType === 'editable_table' && incoming?.widgetType === 'editable_table') {
      merged.data = mergeEditableTableData(existing.data, incoming.data);
    }
    return merged;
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
        ...mergeRemoteStroke(existing, remoteStroke),
        userId: remoteStroke.userId || remoteStroke.user_id || existing.userId,
        points: (remoteStroke.points && remoteStroke.points.length > 0) ? remoteStroke.points : existing.points,
        src: remoteStroke.src || existing.src,
      };
      invalidateStrokeBounds(targetPage.strokes[idx]);
    } else {
      remoteStroke.userId = remoteStroke.userId || remoteStroke.user_id;
      invalidateStrokeBounds(remoteStroke);
      targetPage.strokes.push(remoteStroke);
    }
    sortPageStrokesByBoardOrder(targetPage);
    if (currentPageId === targetPageId) {
      strokes = targetPage.strokes;
      redraw();
    }
    notifyDocumentChange('remote-commit', [remoteStroke.id], targetPageId);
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
      redraw();
    }
    notifyDocumentChange('remote-order', [stroke.id], page.id);
  }

  function applyRemoteStrokesUpdate(updatedStrokes) {
    if (!Array.isArray(updatedStrokes)) return;
    let shouldRedraw = false;
    const changedIds = [];
    updatedStrokes.forEach((s) => {
      if (!s || !s.id) return;
      const interactionToken = String(s._interaction_id || '');
      const incomingStroke = { ...s };
      delete incomingStroke._interaction_id;
      if (interactionToken && activeObjectInteraction?.token === interactionToken) {
        activeObjectInteraction.confirmed.set(String(s.id), JSON.parse(JSON.stringify(incomingStroke)));
      }
      const activeInteraction = activeObjectInteraction;
      const affectsActiveObject = activeInteraction && (
        activeInteraction.object_ids.includes(String(s.id))
        || (s.target_id && activeInteraction.object_ids.includes(String(s.target_id)))
      );
      if (affectsActiveObject && interactionToken !== activeInteraction.token) {
        if (activeInteraction.status === 'releasing') {
          realtimeSyncAdapter?.onObjectInteractionCancel?.(activeInteraction);
          reconcileRejectedInteractionHistory(activeInteraction);
          restoreObjectInteraction(activeInteraction);
          showObjectInteractionMessage('Объект изменился на другой стороне; локальная операция отменена');
        } else {
          denyObjectInteraction(activeInteraction, 'Объект изменился на другой стороне; локальная операция отменена');
        }
      }
      if (locallyDeletedStrokeIds.has(String(s.id))) return;
      const preservingActiveSelectionTransform = isPointerDown
        && ['move', 'resize', 'rotate'].includes(interactionMode)
        && activeObjectInteraction
        && (selectedIds.has(s.id) || moveEraserMaskIds.has(s.id));
      if (preservingActiveSelectionTransform) return;
      changedIds.push(String(s.id));
      let found = false;
      pages.forEach((pg) => {
        const idx = pg.strokes.findIndex((item) => item.id === incomingStroke.id);
        if (idx >= 0) {
          found = true;
          const existingSrc = pg.strokes[idx].src;
          const existingPageId = pg.strokes[idx].page_id;
          pg.strokes[idx] = mergeRemoteStroke(pg.strokes[idx], incomingStroke);
          invalidateStrokeBounds(pg.strokes[idx]);
          if (!incomingStroke.src && existingSrc) pg.strokes[idx].src = existingSrc;
          if (!incomingStroke.page_id && existingPageId) pg.strokes[idx].page_id = existingPageId;
          sortPageStrokesByBoardOrder(pg);
          if (pg.id === currentPageId) shouldRedraw = true;
        }
      });
      if (!found) {
        // If stroke wasn't found (update arrived before initial commit), store it so it isn't lost
        const targetPid = incomingStroke.page_id || currentPageId;
        invalidateStrokeBounds(incomingStroke);
        let pg = pages.find((p) => p.id === targetPid);
        if (!pg) {
          pg = { id: targetPid, title: `Страница ${pages.length + 1}`, background: 'dots', strokes: [] };
          pages.push(pg);
        }
        pg.strokes.push(incomingStroke);
        sortPageStrokesByBoardOrder(pg);
        if (targetPid === currentPageId) shouldRedraw = true;
      }
    });
    if (shouldRedraw) {
      strokes = getActivePage().strokes;
      redraw();
      updateSelectionBox();
    }
    if (changedIds.length) notifyDocumentChange('remote-update', changedIds);
  }

  function restoreRejectedRemoteStrokes(restoredStrokes) {
    const items = Array.isArray(restoredStrokes) ? restoredStrokes : [];
    items.forEach((stroke) => {
      if (stroke?.id) {
        locallyDeletedStrokeIds.delete(String(stroke.id));
        discardRejectedStrokeHistoryChange(stroke.id, 'delete');
      }
    });
    applyRemoteStrokesUpdate(items);
  }

  function rejectLocalStroke(strokeId) {
    const targetId = String(strokeId || '');
    if (!targetId) return;
    let removed = false;
    pages.forEach((page) => {
      const beforeCount = (page.strokes || []).length;
      page.strokes = (page.strokes || []).filter((stroke) => String(stroke?.id || '') !== targetId);
      if (page.strokes.length !== beforeCount) removed = true;
    });
    if (!removed) return;
    discardRejectedStrokeHistoryChange(targetId, 'create');
    locallyDeletedStrokeIds.delete(targetId);
    selectedIds.delete(targetId);
    strokes = getActivePage().strokes;
    dirty = true;
    saveLocal();
    scheduleSave();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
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
      redraw();
      updateSelectionBox();
    }
    notifyDocumentChange('remote-order', orderedIds, targetPage.id);
  }

  function pruneDeletedSelectionIds() {
    const availableIds = new Set(pages.flatMap((page) => page.strokes || [])
      .map((stroke) => stroke?.id)
      .filter(Boolean));
    let changed = false;
    selectedIds.forEach((id) => {
      const stroke = strokes.find((item) => item?.id === id);
      if (!availableIds.has(id) || !canSelectStroke(stroke)) {
        selectedIds.delete(id);
        changed = true;
      }
    });
    if (changed) updateSelectionBox();
  }

  function applyRemoteStrokesDelete(strokeIds) {
    const ids = (Array.isArray(strokeIds) ? strokeIds : [strokeIds]).map((id) => String(id || '')).filter(Boolean);
    const activePageStrokes = strokes;
    pages.forEach((page) => {
      strokes = page.strokes || [];
      detachConnectorsFromTargets(ids, { excludeIds: ids, recordHistory: false, sync: false, persist: false });
    });
    strokes = activePageStrokes;
    rememberDeletedStrokeIds(ids);
    const idSet = new Set(ids);
    const removedIds = [];
    const detachedAnnotations = [];
    let shouldRedraw = false;
    pages.forEach((pg) => {
      materializeImageAttachments(getActiveTaskContentRect(), pg.strokes);
      const removedImageIds = new Set(pg.strokes.filter((stroke) => idSet.has(String(stroke.id || '')) && stroke.type === 'image')
        .map((stroke) => String(stroke.id)));
      const prevLen = pg.strokes.length;
      pg.strokes.forEach((stroke) => {
        if (idSet.has(String(stroke.id || ''))) {
          removedIds.push(String(stroke.id));
          return;
        }
        if (stroke.imageAttachment && removedImageIds.has(String(stroke.imageAttachment.imageId || ''))) {
          delete stroke.imageAttachment;
          detachedAnnotations.push(stroke);
        }
      });
      pg.strokes = pg.strokes.filter((s) => !idSet.has(String(s.id || '')));
      if (pg.id === currentPageId && pg.strokes.length !== prevLen) {
        shouldRedraw = true;
      }
    });
    pruneDeletedSelectionIds();
    if (shouldRedraw) {
      strokes = getActivePage().strokes;
      redraw();
      updateSelectionBox();
    }
    const syncableAnnotations = detachedAnnotations.filter(canSyncImageAnnotation);
    if (syncableAnnotations.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncableAnnotations);
    if (removedIds.length) notifyDocumentChange('remote-delete', removedIds);
  }

  function applyRemoteBoardClear(targetPageId) {
    const pId = targetPageId || currentPageId;
    const pg = pages.find((p) => p.id === pId);
    let clearedIds = [];
    if (pg) {
      clearedIds = (pg.strokes || []).map((stroke) => stroke.id);
      rememberDeletedStrokeIds((pg.strokes || []).map((stroke) => stroke.id));
      pg.strokes = [];
    }
    pruneDeletedSelectionIds();
    if (currentPageId === pId) {
      strokes = [];
      remoteLiveStrokes.clear();
      redraw();
      syncDomWidgets();
    }
    if (clearedIds.length) notifyDocumentChange('remote-clear', clearedIds, pId);
  }

  function applyRemoteLaser(worldPoint, visible = true, options = {}) {
    const opts = (typeof visible === 'object' && visible !== null) ? visible : (options || {});
    const isVisible = (typeof visible === 'boolean') ? visible : (opts.visible !== false);
    const userId = String(opts.userId ?? 'unknown');
    const clientId = String(opts.clientId ?? 'default');
    const pageId = String(opts.pageId ?? currentPageId);
    const key = `${userId}:${clientId}:${pageId}`;
    if (!isVisible || !worldPoint) {
      const current = remoteLaserTrails.get(key);
      if (current) current.active = false;
      return;
    }
    let remote = remoteLaserTrails.get(key);
    if (!remote || opts.isStart) {
      remote = {
        points: [],
        pageId,
        color: opts.color || '#ef4444',
        width: Number(opts.width || opts.size) || 6,
        active: true,
      };
      remoteLaserTrails.set(key, remote);
    }
    if (opts.color) remote.color = opts.color;
    if (opts.width || opts.size) remote.width = Number(opts.width || opts.size);
    const screenPt = pointToScreen ? pointToScreen(worldPoint) : {
      x: Number(worldPoint.x) * viewScale + viewOffsetX,
      y: Number(worldPoint.y) * viewScale + viewOffsetY,
    };
    const screenX = screenPt.x;
    const screenY = screenPt.y;
    const wx = Number(worldPoint.x);
    const wy = Number(worldPoint.y);
    const now = Date.now();

    if (opts.isStart || remote.points.length === 0) {
      remote.points.push({
        x: screenX,
        y: screenY,
        wx,
        wy,
        t: now,
        isStart: true,
      });
    } else {
      const lastPt = remote.points[remote.points.length - 1];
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
          remote.points.push({
            x: lastPt.x + dx * ratio,
            y: lastPt.y + dy * ratio,
            wx: (lastPt.wx !== undefined ? lastPt.wx : wx) + dwx * ratio,
            wy: (lastPt.wy !== undefined ? lastPt.wy : wy) + dwy * ratio,
            t: lastPt.t + (now - lastPt.t) * ratio,
            isStart: false,
          });
        }
      } else {
        remote.points.push({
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

  function setCursorSpotlight(enabled) {
    roomCursorSpotlight = isRoomCursorPilotEnabled() && Boolean(enabled);
    if (spotlightButton) {
      spotlightButton.classList.toggle('active', roomCursorSpotlight);
      spotlightButton.setAttribute('aria-pressed', String(roomCursorSpotlight));
      spotlightButton.title = roomCursorSpotlight ? 'Выключить фокус курсора (Spotlight)' : 'Фокус курсора (Spotlight)';
      spotlightButton.setAttribute('aria-label', spotlightButton.title);
    }
    if (roomCursorHeartbeat) {
      clearInterval(roomCursorHeartbeat);
      roomCursorHeartbeat = null;
    }
    if (roomCursorSpotlight) {
      if (lastRoomCursorWorld) realtimeSyncAdapter?.onCursorMove?.(lastRoomCursorWorld, true, { pageId: currentPageId });
      roomCursorHeartbeat = setInterval(() => {
        if (isOpen && roomCursorSpotlight && lastRoomCursorWorld) {
          realtimeSyncAdapter?.onCursorMove?.(lastRoomCursorWorld, true, { pageId: currentPageId });
        }
      }, 2000);
    } else if (lastRoomCursorWorld) {
      realtimeSyncAdapter?.onCursorMove?.(lastRoomCursorWorld, false, { pageId: currentPageId });
    }
  }

  function removeRemoteRoomCursor(userId) {
    const cursor = remoteRoomCursors.get(String(userId));
    if (!cursor) return;
    clearTimeout(cursor.expiryTimer);
    cursor.element.remove();
    remoteRoomCursors.delete(String(userId));
  }

  function createRemoteRoomCursor() {
    const element = document.createElement('div');
    element.className = 'boo-canvas-remote-pointer';
    element.setAttribute('aria-hidden', 'true');
    Object.assign(element.style, {
      position: 'fixed',
      left: '0',
      top: '0',
      width: '1px',
      height: '1px',
      zIndex: '2147483000',
      pointerEvents: 'none',
      transition: 'left 55ms linear, top 55ms linear',
    });
    const ring = document.createElement('span');
    ring.className = 'boo-canvas-remote-pointer-ring';
    Object.assign(ring.style, {
      position: 'absolute',
      left: '0',
      top: '0',
      width: '14px',
      height: '14px',
      boxSizing: 'border-box',
      borderRadius: '50%',
      border: '2px solid #6366f1',
      background: 'rgba(255,255,255,.55)',
      boxShadow: '0 1px 5px rgba(15,23,42,.35)',
      transform: 'translate(-50%, -50%)',
      transition: 'width 140ms ease, height 140ms ease, box-shadow 140ms ease',
    });
    const badge = document.createElement('span');
    badge.className = 'boo-canvas-remote-pointer-name';
    Object.assign(badge.style, {
      position: 'absolute',
      left: '13px',
      top: '12px',
      maxWidth: '180px',
      overflow: 'hidden',
      textOverflow: 'ellipsis',
      whiteSpace: 'nowrap',
      border: '1px solid #6366f1',
      borderRadius: '999px',
      padding: '3px 8px',
      background: 'rgba(255,255,255,.96)',
      color: '#0f172a',
      font: '600 12px/1.2 system-ui, sans-serif',
      boxShadow: '0 2px 8px rgba(15,23,42,.2)',
    });
    element.append(ring, badge);
    document.body.appendChild(element);
    return { element, ring, badge, expiryTimer: null, pointer: null, pageId: '', spotlight: false };
  }

  function updateRemoteRoomCursorPositions() {
    remoteRoomCursors.forEach((cursor, userId) => {
      if (!cursor.pointer || cursor.pageId !== currentPageId) {
        removeRemoteRoomCursor(userId);
        return;
      }
      const point = worldToClient(cursor.pointer.x, cursor.pointer.y);
      cursor.element.style.left = `${point.x}px`;
      cursor.element.style.top = `${point.y}px`;
    });
  }

  function applyRemoteRoomPointer(payload) {
    if (!isRoomCursorPilotEnabled()) return;
    const userId = String(payload?.user_id ?? '');
    const pageId = String(payload?.page_id ?? '');
    const x = payload?.pointer?.x;
    const y = payload?.pointer?.y;
    if (!userId || !pageId || pageId !== currentPageId) {
      if (userId) removeRemoteRoomCursor(userId);
      return;
    }
    if (typeof x !== 'number' || typeof y !== 'number' || !Number.isFinite(x) || !Number.isFinite(y)
      || Math.abs(x) > 10_000_000 || Math.abs(y) > 10_000_000) return;

    let cursor = remoteRoomCursors.get(userId);
    if (!cursor) {
      cursor = createRemoteRoomCursor();
      cursor.element.dataset.userId = userId;
      remoteRoomCursors.set(userId, cursor);
    }
    cursor.pointer = { x, y };
    cursor.pageId = pageId;
    cursor.spotlight = payload?.spotlight === true;
    const color = /^#[0-9a-f]{6}$/i.test(String(payload?.color || '')) ? payload.color : '#6366f1';
    cursor.ring.style.borderColor = color;
    cursor.ring.style.width = cursor.spotlight ? '48px' : '14px';
    cursor.ring.style.height = cursor.spotlight ? '48px' : '14px';
    cursor.ring.style.background = cursor.spotlight ? 'rgba(250,204,21,.18)' : 'rgba(255,255,255,.55)';
    cursor.ring.style.boxShadow = cursor.spotlight
      ? `0 0 0 4px ${color}, 0 0 24px 9px ${color}88`
      : '0 1px 5px rgba(15,23,42,.35)';
    cursor.badge.style.borderColor = color;
    cursor.badge.textContent = String(payload?.name || 'Участник').trim().slice(0, 60) || 'Участник';
    updateRemoteRoomCursorPositions();
    clearTimeout(cursor.expiryTimer);
    const lifetime = cursor.spotlight ? ROOM_CURSOR_SPOTLIGHT_MS : ROOM_CURSOR_TRANSIENT_MS;
    cursor.expiryTimer = setTimeout(() => removeRemoteRoomCursor(userId), lifetime);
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
    // preserving local cached heavy data like base64 image src, and clearing deleted strokes.
    pages.forEach((page) => {
      const pStrokes = [...(pageMap.get(page.id) || [])];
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
        invalidateStrokeBounds(s);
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
    if (activePageId && activePageId !== currentPageId && pages.some((p) => p.id === activePageId)) {
      currentPageId = activePageId;
    }

    applyCanvasBackground(getActivePage()?.background || 'dots', true);
    syncPageStrokes();
    renderPageTabs();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    if (previousPageId && previousPageId !== currentPageId) {
      window.dispatchEvent(new CustomEvent('boostudy:page-changed', { detail: { prevPageId: previousPageId, pageId: currentPageId } }));
      dispatchCanvasEvent('page-change', { prevPageId: previousPageId, pageId: currentPageId });
    }
    notifyDocumentChange('snapshot');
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
      notifyDocumentChange('remote-page-added', [], pageData.id);
    }
  }

  function remoteDeletePage(pageId) {
    if (!pageId || pages.length <= 1) return;
    const idx = pages.findIndex((p) => p.id === pageId);
    if (idx >= 0) {
      rememberDeletedStrokeIds((pages[idx].strokes || []).map((stroke) => stroke.id));
      pages.splice(idx, 1);
      if (currentPageId === pageId) {
        switchPage(pages[0].id, true);
      } else {
        renderPageTabs();
      }
      notifyDocumentChange('remote-page-deleted', [], pageId);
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
      notifyDocumentChange('remote-page-background', [], pageId);
    }
  }

  function remoteRenamePage(pageId, title) {
    const p = pages.find((x) => x.id === pageId);
    if (p && title) {
      p.title = title;
      renderPageTabs();
      notifyDocumentChange('remote-page-renamed', [], pageId);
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
    const metrics = getCanvasViewportMetrics();
    const hasClientX = clientX !== undefined && clientX !== null && Number.isFinite(Number(clientX));
    const hasClientY = clientY !== undefined && clientY !== null && Number.isFinite(Number(clientY));
    const cx = hasClientX ? Number(clientX) : metrics.clientLeft + metrics.width / 2;
    const cy = hasClientY ? Number(clientY) : metrics.clientTop + metrics.height / 2;
    const space = embeddedTarget ? null : getActiveTaskContentRect();
    const centerEv = { clientX: cx, clientY: cy };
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
    const safeColorTheme = NOTE_THEMES.some((theme) => theme.id === colorTheme) ? colorTheme : 'yellow';
    const metrics = getCanvasViewportMetrics();
    const hasClientX = clientX !== undefined && clientX !== null && Number.isFinite(Number(clientX));
    const hasClientY = clientY !== undefined && clientY !== null && Number.isFinite(Number(clientY));
    const cx = hasClientX ? Number(clientX) : metrics.clientLeft + metrics.width / 2;
    const cy = hasClientY ? Number(clientY) : metrics.clientTop + metrics.height / 2;
    const space = embeddedTarget ? null : getActiveTaskContentRect();
    const centerEv = { clientX: cx, clientY: cy };
    const pCenter = pointForEvent(centerEv, space);
    const p1 = { x: pCenter.x, y: pCenter.y };

    const newNote = {
      id: generateId('note'),
      page_id: currentPageId,
      type: 'note',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      text: text || '',
      colorTheme: safeColorTheme,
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
    const metrics = getCanvasViewportMetrics();
    const point = clientToViewport(clientX, clientY, metrics);
    return viewportToWorld(point.x, point.y, metrics);
  }

  function worldToScreen(worldX, worldY) {
    return worldToClient(worldX, worldY);
  }

  function getCanvasViewportMetrics() {
    const rect = overlay?.getBoundingClientRect?.();
    return {
      width: canvas ? canvas.width / Math.max(dpr, 1) : window.innerWidth,
      height: canvas ? canvas.height / Math.max(dpr, 1) : window.innerHeight,
      clientLeft: rect?.left || 0,
      clientTop: rect?.top || 0,
    };
  }

  function viewportToWorld(viewportX, viewportY, metrics = getCanvasViewportMetrics()) {
    return {
      x: (viewportX - metrics.width / 2 - viewOffsetX) / viewScale + metrics.width / 2,
      y: (viewportY - metrics.height / 2 - viewOffsetY) / viewScale + metrics.height / 2,
    };
  }

  function clientToViewport(clientX, clientY, metrics = getCanvasViewportMetrics()) {
    const x = Number.isFinite(Number(clientX)) ? Number(clientX) : metrics.clientLeft + metrics.width / 2;
    const y = Number.isFinite(Number(clientY)) ? Number(clientY) : metrics.clientTop + metrics.height / 2;
    return { x: x - metrics.clientLeft, y: y - metrics.clientTop };
  }

  function viewportToClient(viewportX, viewportY, metrics = getCanvasViewportMetrics()) {
    return {
      x: viewportX + metrics.clientLeft,
      y: viewportY + metrics.clientTop,
    };
  }

  function worldToViewport(worldX, worldY, metrics = getCanvasViewportMetrics()) {
    return {
      x: metrics.width / 2 + (worldX - metrics.width / 2) * viewScale + viewOffsetX,
      y: metrics.height / 2 + (worldY - metrics.height / 2) * viewScale + viewOffsetY,
    };
  }

  function worldToClient(worldX, worldY, metrics = getCanvasViewportMetrics()) {
    const point = worldToViewport(worldX, worldY, metrics);
    return viewportToClient(point.x, point.y, metrics);
  }

  function getViewportWorldBounds() {
    const metrics = getCanvasViewportMetrics();
    const topLeft = viewportToWorld(0, 0, metrics);
    const bottomRight = viewportToWorld(metrics.width, metrics.height, metrics);
    const worldX = topLeft.x;
    const worldY = topLeft.y;
    const worldW = bottomRight.x - topLeft.x;
    const worldH = bottomRight.y - topLeft.y;
    return {
      worldX,
      worldY,
      worldW,
      worldH,
      viewScale,
      viewOffsetX,
      viewOffsetY,
      width: metrics.width,
      height: metrics.height,
    };
  }

  function worldRectToViewport(worldX, worldY, worldW, worldH) {
    const { x, y } = worldToViewport(worldX, worldY);
    const screenW = worldW * viewScale;
    const screenH = worldH * viewScale;
    return {
      screenX: x,
      screenY: y,
      screenW,
      screenH,
    };
  }

  function worldRectToScreen(worldX, worldY, worldW, worldH) {
    return worldRectToViewport(worldX, worldY, worldW, worldH);
  }

  const CANVAS_OBJECT_SCHEMAS = Object.freeze({
    stroke: { label: 'Штрих', category: 'drawing', properties: {
      color: { type: 'color', label: 'Цвет' }, width: { type: 'number', label: 'Толщина', min: 1, max: 32 },
      opacity: { type: 'number', label: 'Непрозрачность', min: 0.05, max: 1 }, style: { type: 'enum', label: 'Стиль', options: ['solid', 'dashed', 'dotted', 'sketch'] },
      locked: { type: 'boolean', label: 'Закреплён' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    highlighter: { label: 'Маркер', category: 'drawing', properties: {
      color: { type: 'color', label: 'Цвет' }, width: { type: 'number', label: 'Толщина', min: 1, max: 48 },
      opacity: { type: 'number', label: 'Непрозрачность', min: 0.05, max: 1 }, locked: { type: 'boolean', label: 'Закреплён' },
      groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    shape: { label: 'Фигура', category: 'shapes', properties: {
      color: { type: 'color', label: 'Цвет контура' }, fill: { type: 'enum', label: 'Заливка', options: ['none', 'semi', 'solid'] },
      fillColor: { type: 'color', label: 'Цвет заливки' }, width: { type: 'number', label: 'Толщина', min: 1, max: 32 },
      opacity: { type: 'number', label: 'Непрозрачность', min: 0.05, max: 1 }, style: { type: 'enum', label: 'Стиль', options: ['solid', 'dashed', 'dotted', 'sketch'] },
      locked: { type: 'boolean', label: 'Закреплена' }, frameTitle: { type: 'string', label: 'Заголовок фрейма', maxLength: 120 },
      groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    connector: { label: 'Соединитель', category: 'shapes', properties: {
      color: { type: 'color', label: 'Цвет' }, width: { type: 'number', label: 'Толщина', min: 1, max: 32 },
      opacity: { type: 'number', label: 'Непрозрачность', min: 0.05, max: 1 }, style: { type: 'enum', label: 'Стиль', options: ['solid', 'dashed', 'dotted', 'sketch'] },
      locked: { type: 'boolean', label: 'Закреплён' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    text: { label: 'Текст', category: 'text', properties: {
      text: { type: 'string', label: 'Текст', maxLength: 10000 }, color: { type: 'color', label: 'Цвет' },
      fontSize: { type: 'number', label: 'Размер', min: 8, max: 128 }, locked: { type: 'boolean', label: 'Закреплён' },
      groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    math: { label: 'Формула', category: 'text', properties: {
      color: { type: 'color', label: 'Цвет' }, fontSize: { type: 'number', label: 'Размер', min: 8, max: 128 },
      locked: { type: 'boolean', label: 'Закреплена' },
      groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    note: { label: 'Заметка', category: 'materials', properties: {
      text: { type: 'string', label: 'Текст', maxLength: 10000 }, colorTheme: { type: 'enum', label: 'Цвет заметки', options: NOTE_THEMES.map((theme) => theme.id) },
      width: { type: 'number', label: 'Ширина', min: 40, max: 1200 }, height: { type: 'number', label: 'Высота', min: 40, max: 900 },
      locked: { type: 'boolean', label: 'Закреплена' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    image: { label: 'Изображение', category: 'materials', properties: {
      annotationText: { type: 'string', label: 'Подпись к изображению', maxLength: 240 },
      opacity: { type: 'number', label: 'Непрозрачность', min: 0, max: 1 },
      rotation: { type: 'number', label: 'Поворот', min: -360, max: 360 },
      crop: { type: 'crop', label: 'Обрезка' },
      locked: { type: 'boolean', label: 'Закреплено' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    stamp: { label: 'Штамп', category: 'materials', properties: {
      label: { type: 'string', label: 'Подпись', maxLength: 256 }, stampScale: { type: 'number', label: 'Масштаб', min: 0.25, max: 3 },
      locked: { type: 'boolean', label: 'Закреплён' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
    widget: { label: 'Учебный объект', category: 'education', properties: {
      rotation: { type: 'number', label: 'Поворот', min: -360, max: 360 },
      locked: { type: 'boolean', label: 'Закреплён' }, groupId: { type: 'string', label: 'Группа', maxLength: 128 },
    } },
  });

  function getObjectSchema(type) {
    const schema = CANVAS_OBJECT_SCHEMAS[String(type || '')];
    return schema ? JSON.parse(JSON.stringify({ type: String(type), ...schema })) : null;
  }

  function getObjectRegistry() {
    return Object.keys(CANVAS_OBJECT_SCHEMAS).map((type) => {
      const { label, category } = CANVAS_OBJECT_SCHEMAS[type];
      return { type, label, category };
    });
  }

  function getToolRegistry() {
    return [
      { id: 'select', label: 'Выбор', family: 'navigation' },
      { id: 'pan', label: 'Перемещение камеры', family: 'navigation' },
      { id: 'pen', label: 'Перо', family: 'drawing' },
      { id: 'ballpoint', label: 'Шариковая ручка', family: 'drawing' },
      { id: 'pencil', label: 'Карандаш', family: 'drawing' },
      { id: 'fountain_pen', label: 'Перьевая ручка', family: 'drawing' },
      { id: 'brush', label: 'Кисть', family: 'drawing' },
      { id: 'highlighter', label: 'Маркер', family: 'drawing' },
      { id: 'shape', label: 'Фигуры', family: 'shapes' },
      { id: 'connector', label: 'Соединитель', family: 'shapes' },
      { id: 'text', label: 'Текст', family: 'text' },
      { id: 'eraser_stroke', label: 'Ластик штрихов', family: 'eraser' },
      { id: 'eraser_object', label: 'Ластик объектов', family: 'eraser' },
      { id: 'laser', label: 'Лазерная указка', family: 'attention' },
    ];
  }

  function getSnapMode() {
    return snapMode;
  }

  function setSnapMode(mode) {
    if (!['none', 'grid', 'objects'].includes(mode)) return false;
    if (snapMode === mode) return true;
    snapMode = mode;
    activeGuides = [];
    redraw();
    dispatchCanvasEvent('snap-mode-change', { mode: snapMode, gridWorldStep: SNAP_GRID_WORLD_STEP, objectTolerancePx: OBJECT_SNAP_TOLERANCE_PX });
    return true;
  }

  function normalizePropertyValue(value, descriptor) {
    if (!descriptor) return { valid: false };
    if (descriptor.type === 'number') {
      if (typeof value !== 'number' || !Number.isFinite(value)) return { valid: false };
      if ((descriptor.min !== undefined && value < descriptor.min) || (descriptor.max !== undefined && value > descriptor.max)) return { valid: false };
      return { valid: true, value };
    }
    if (descriptor.type === 'boolean') return typeof value === 'boolean' ? { valid: true, value } : { valid: false };
    if (descriptor.type === 'color') {
      if (typeof value !== 'string' || value.length > 64 || !isSafeCanvasColor(value)) return { valid: false };
      return { valid: true, value: value.trim() };
    }
    if (descriptor.type === 'crop') {
      if (!value || typeof value !== 'object' || Array.isArray(value)) return { valid: false };
      const { x, y, width, height } = value;
      if (![x, y, width, height].every((part) => typeof part === 'number' && Number.isFinite(part))
        || x < 0 || y < 0 || width < 0.1 || height < 0.1 || x + width > 1 || y + height > 1) return { valid: false };
      return { valid: true, value: { x, y, width, height } };
    }
    if (descriptor.type === 'string') {
      if (typeof value !== 'string' || value.length > (descriptor.maxLength || 256)) return { valid: false };
      return { valid: true, value };
    }
    if (descriptor.type === 'enum') {
      return typeof value === 'string' && Array.isArray(descriptor.options) && descriptor.options.includes(value)
        ? { valid: true, value }
        : { valid: false };
    }
    return { valid: false };
  }

  function isSafeCanvasColor(value) {
    const color = String(value || '').trim().toLowerCase();
    const paletteColors = [...COLOR_PRESETS, ...HIGHLIGHTER_COLORS, ...NOTE_THEMES.map((theme) => theme.color)];
    if (paletteColors.some((item) => item.toLowerCase() === color)) return true;
    if (/^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(color)) return true;
    const rgb = color.match(/^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*(0|1|0?\.\d+))?\s*\)$/i);
    if (!rgb || [rgb[1], rgb[2], rgb[3]].some((channel) => Number(channel) > 255)) return false;
    return rgb[4] === undefined || Number(rgb[4]) <= 1;
  }

  function getSafeImageCrop(crop) {
    const result = normalizePropertyValue(crop, { type: 'crop' });
    return result.valid ? result.value : { x: 0, y: 0, width: 1, height: 1 };
  }

  function updateSelectedProperties(patch, meta = {}) {
    if (isReadOnly || !patch || typeof patch !== 'object' || Array.isArray(patch)) return false;
    const selected = getLiveSelectedStrokes().filter((stroke) => !isEraserMask(stroke));
    if (!selected.length) return false;
    const entries = Object.entries(patch);
    if (!entries.length) return false;
    const selectedSchemas = selected.map((stroke) => getObjectSchema(stroke.type)).filter(Boolean);
    const knownProperties = new Map();
    selectedSchemas.forEach((schema) => Object.entries(schema.properties).forEach(([key, descriptor]) => {
      if (!knownProperties.has(key)) knownProperties.set(key, []);
      knownProperties.get(key).push(descriptor);
    }));
    if (entries.some(([key]) => !knownProperties.has(key))) return false;
    const normalized = new Map();
    for (const [key, value] of entries) {
      const results = knownProperties.get(key).map((descriptor) => normalizePropertyValue(value, descriptor));
      if (results.some((result) => !result.valid)) return false;
      normalized.set(key, results[0].value);
    }
    const updatesById = new Map();
    selected.forEach((stroke) => {
      const schema = getObjectSchema(stroke.type);
      const changes = {};
      entries.forEach(([key]) => {
        if (!Object.prototype.hasOwnProperty.call(schema?.properties || {}, key)) return;
        const nextValue = normalized.get(key);
        const unchanged = (nextValue && typeof nextValue === 'object')
          ? JSON.stringify(stroke[key]) === JSON.stringify(nextValue)
          : Object.is(stroke[key], nextValue);
        if (!unchanged) changes[key] = nextValue;
      });
      if (Object.keys(changes).length) updatesById.set(String(stroke.id), changes);
    });
    if (!updatesById.size) return false;
    const reason = typeof meta.reason === 'string' ? meta.reason.slice(0, 80) : 'properties';
    return commitSelectedMutation((currentSelection) => {
      const changed = [];
      currentSelection.forEach((stroke) => {
        const changes = updatesById.get(String(stroke.id));
        if (!changes) return;
        Object.assign(stroke, changes);
        changed.push(stroke);
      });
      return changed;
    }, false, reason).length > 0;
  }

  function getCanvasInsertionPoint(options, space) {
    const hasX = options.x !== undefined;
    const hasY = options.y !== undefined;
    if (hasX !== hasY) return null;
    if (hasX) {
      const x = Number(options.x);
      const y = Number(options.y);
      return Number.isFinite(x) && Number.isFinite(y) ? { x, y } : null;
    }
    const metrics = getCanvasViewportMetrics();
    return pointForEvent({
      clientX: metrics.clientLeft + metrics.width / 2,
      clientY: metrics.clientTop + metrics.height / 2,
    }, space);
  }

  function insertCanvasObject(object) {
    if (isReadOnly || !object || !getActivePage()) return null;
    object.page_id = currentPageId;
    strokes.push(object);
    getActivePage().strokes = strokes;
    recordBoardHistoryMutation([], [object]);
    redoStack = [];
    selectedIds.clear();
    selectedIds.add(object.id);
    setTool('select');
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    scheduleSave({ reason: 'insert', objectIds: [object.id] });
    realtimeSyncAdapter?.onStrokeCommit?.(object);
    return JSON.parse(JSON.stringify(object));
  }

  function insertShape(shapeId, options = {}) {
    if (isReadOnly || !ALL_SHAPE_IDS.includes(String(shapeId || '')) || !options || typeof options !== 'object') return null;
    if (options.role !== undefined && options.role !== 'frame') return null;
    const isFrame = options.role === 'frame';
    const frameTitle = options.frameTitle === undefined ? 'Фрейм' : options.frameTitle;
    if (isFrame && (typeof frameTitle !== 'string' || frameTitle.length > 120)) return null;
    const space = embeddedTarget ? null : getActiveTaskContentRect();
    const point = getCanvasInsertionPoint(options, space);
    if (!point) return null;
    const width = options.width === undefined ? 160 / Math.max(viewScale, 0.1) : Number(options.width);
    const height = options.height === undefined ? 100 / Math.max(viewScale, 0.1) : Number(options.height);
    const strokeWidth = options.strokeWidth === undefined ? getBrushDefaultWidth(null, 'shape') : Number(options.strokeWidth);
    const opacity = options.opacity === undefined ? 1 : Number(options.opacity);
    const color = options.color === undefined ? penColor : options.color;
    const fillColor = options.fillColor === undefined ? penColor : options.fillColor;
    const fill = options.fill === undefined ? (shapeFill || 'none') : options.fill;
    const style = options.style === undefined ? strokeStyle : options.style;
    if (![width, height, strokeWidth, opacity].every(Number.isFinite) || width <= 0 || height <= 0 || width > 10000 || height > 10000 || strokeWidth < 1 || strokeWidth > 32 || opacity < 0.05 || opacity > 1
      || !normalizePropertyValue(color, { type: 'color' }).valid
      || !normalizePropertyValue(fillColor, { type: 'color' }).valid
      || !normalizePropertyValue(fill, { type: 'enum', options: ['none', 'semi', 'solid'] }).valid
      || !normalizePropertyValue(style, { type: 'enum', options: ['solid', 'dashed', 'dotted', 'sketch'] }).valid) return null;
    const shape = String(shapeId);
    const connector = ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(shape);
    const object = {
      id: generateId(connector ? 'con' : 'shp'),
      page_id: currentPageId,
      type: connector ? 'connector' : 'shape',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      shape,
      color,
      fill,
      fillColor,
      width: strokeWidth,
      opacity,
      style,
      ...(isFrame ? { role: 'frame', frameTitle } : {}),
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
      points: [point, {
        x: point.x + width,
        y: point.y + height,
        ...(space ? {
          rx: (point.x + width - space.left) / Math.max(space.width, 1),
          ry: (point.y + height - space.top) / Math.max(space.height, 1),
        } : {}),
      }],
    };
    return insertCanvasObject(object);
  }

  function insertFrame(options = {}) {
    if (!options || typeof options !== 'object' || Array.isArray(options)) return null;
    return insertShape('rectangle', { width: 640, height: 420, frameTitle: 'Новая область', ...options, role: 'frame' });
  }

  function getCanvasFrames() {
    return pages.flatMap((page) => (Array.isArray(page.strokes) ? page.strokes : [])
      .filter((stroke) => stroke.role === 'frame')
      .map((stroke) => ({
        id: String(stroke.id),
        title: String(stroke.frameTitle || 'Фрейм'),
        pageId: String(page.id || stroke.page_id || 'page_1'),
      })));
  }

  function navigateToFrame(frameId) {
    const frame = pages.flatMap((page) => Array.isArray(page.strokes) ? page.strokes : [])
      .find((stroke) => stroke.role === 'frame' && String(stroke.id) === String(frameId));
    if (!frame || !Array.isArray(frame.points) || frame.points.length < 2) return false;
    const pageId = String(frame.page_id || 'page_1');
    if (pageId !== String(currentPageId || 'page_1')) switchPage(pageId);
    const [first, second] = frame.points;
    const width = Math.max(1, Math.abs(second.x - first.x));
    const height = Math.max(1, Math.abs(second.y - first.y));
    const metrics = getCanvasViewportMetrics();
    const scale = Math.max(0.2, Math.min(2.5, (metrics.width - 80) / width, (metrics.height - 100) / height));
    const centerX = (first.x + second.x) / 2;
    const centerY = (first.y + second.y) / 2;
    const offsetX = -(centerX - metrics.width / 2) * scale;
    const offsetY = -(centerY - metrics.height / 2) * scale;
    window.BooCanvasOverlay?.setCamera?.(offsetX, offsetY, scale, false);
    return true;
  }

  function attachSelectedObjectsToFrame(frameId) {
    if (isReadOnly) return false;
    const frame = strokes.find((stroke) => stroke.role === 'frame' && String(stroke.id) === String(frameId));
    if (!frame || !selectedIds.has(String(frame.id)) || !canSelectStroke(frame)) return false;
    const framePages = new Set([String(frame.page_id || currentPageId || 'page_1')]);
    let updated = [];
    commitSelectedMutation((selection) => {
      updated = selection.filter((stroke) => (
        String(stroke.id) !== String(frame.id)
        && stroke.role !== 'frame'
        && !stroke.locked
        && framePages.has(String(stroke.page_id || currentPageId || 'page_1'))
        && String(stroke.frameId || '') !== String(frame.id)
      ));
      updated.forEach((stroke) => { stroke.frameId = String(frame.id); });
      return updated;
    }, false, 'frame-membership');
    return updated.length > 0;
  }

  function detachSelectedObjectsFromFrames() {
    if (isReadOnly) return false;
    let updated = [];
    commitSelectedMutation((selection) => {
      updated = selection.filter((stroke) => stroke.role !== 'frame' && stroke.frameId && !stroke.locked);
      updated.forEach((stroke) => { delete stroke.frameId; });
      return updated;
    }, false, 'frame-membership');
    return updated.length > 0;
  }

  function insertTextObject(text, options = {}) {
    if (isReadOnly || typeof text !== 'string' || !text.trim() || text.length > 10000 || !options || typeof options !== 'object') return null;
    const fontSize = options.fontSize === undefined ? Math.max(16, penSize * 5) : Number(options.fontSize);
    const color = options.color === undefined ? penColor : options.color;
    if (!Number.isFinite(fontSize) || fontSize < 8 || fontSize > 128 || !normalizePropertyValue(color, { type: 'color' }).valid) return null;
    const space = embeddedTarget ? null : getActiveTaskContentRect();
    const point = getCanvasInsertionPoint(options, space);
    if (!point) return null;
    const object = {
      id: generateId('txt'),
      page_id: currentPageId,
      type: 'text',
      layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
      userId: getCurrentUserId(),
      text,
      color,
      fontSize,
      space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
      points: [point],
    };
    return insertCanvasObject(object);
  }

  function resetSelectedImageTransform() {
    if (isReadOnly) return false;
    const selectedImages = getLiveSelectedStrokes().filter((stroke) => stroke.type === 'image');
    if (!selectedImages.length) return false;
    const selectedImageIds = new Set(selectedImages.map((stroke) => String(stroke.id)));
    return commitSelectedMutation((currentSelection) => {
      const changed = [];
      currentSelection.forEach((stroke) => {
        if (!selectedImageIds.has(String(stroke.id))) return;
        const crop = getSafeImageCrop(stroke.crop);
        const cropIsFull = crop.x === 0 && crop.y === 0 && crop.width === 1 && crop.height === 1;
        const rotationIsReset = (Number(stroke.rotation) || 0) === 0;
        const initialWidth = Number(stroke.initialDisplayWidthWorld);
        const initialHeight = Number(stroke.initialDisplayHeightWorld);
        let sizeChanged = false;
        if (Number.isFinite(initialWidth) && initialWidth > 0
          && Number.isFinite(initialHeight) && initialHeight > 0
          && Array.isArray(stroke.points) && stroke.points.length >= 2) {
          const [first, second] = stroke.points;
          if ([first?.x, first?.y, second?.x, second?.y].every(Number.isFinite)) {
            const centerX = (first.x + second.x) / 2;
            const centerY = (first.y + second.y) / 2;
            const rotation = (Number(stroke.rotation) || 0) * Math.PI / 180;
            const deltaX = second.x - first.x;
            const deltaY = second.y - first.y;
            const currentWidth = Math.abs(deltaX * Math.cos(rotation) + deltaY * Math.sin(rotation));
            const currentHeight = Math.abs(-deltaX * Math.sin(rotation) + deltaY * Math.cos(rotation));
            sizeChanged = Math.abs(currentWidth - initialWidth) > 0.001
              || Math.abs(currentHeight - initialHeight) > 0.001;
            if (sizeChanged) {
              const restoredPoints = [
                { x: centerX - initialWidth / 2, y: centerY - initialHeight / 2 },
                { x: centerX + initialWidth / 2, y: centerY + initialHeight / 2 },
              ];
              stroke.points = stroke.points.map((point, index) => {
                if (index > 1) return point;
                const next = { ...point, ...restoredPoints[index] };
                if (stroke.space && point.rx !== undefined) {
                  next.rx = (next.x - stroke.space.left) / Math.max(stroke.space.width, 1);
                  next.ry = (next.y - stroke.space.top) / Math.max(stroke.space.height, 1);
                }
                return next;
              });
            }
          }
        }
        if (rotationIsReset && cropIsFull && !sizeChanged) return;
        stroke.rotation = 0;
        stroke.crop = { x: 0, y: 0, width: 1, height: 1 };
        changed.push(stroke);
      });
      return changed;
    }, false, 'image-transform-reset').length > 0;
  }

  function ungroupSelected() {
    if (isReadOnly || !getLiveSelectedStrokes().some((stroke) => stroke.groupId)) return false;
    return commitSelectedMutation((currentSelection) => {
      const changed = [];
      currentSelection.forEach((stroke) => {
        if (!stroke.groupId) return;
        delete stroke.groupId;
        changed.push(stroke);
      });
      return changed;
    }).length > 0;
  }

  function setSelectedLocked(locked) {
    if (typeof locked !== 'boolean' || isReadOnly) return false;
    const selected = getLiveSelectedStrokes(true).filter((stroke) => stroke.locked !== locked
      && (stroke.locked ? canUnlockStroke(stroke) : canEditStroke(stroke)));
    if (!selected.length) return false;
    const blocked = getObjectInteractionBlockMessage(selected.map((stroke) => stroke.id));
    if (blocked) {
      showObjectInteractionMessage(blocked);
      return false;
    }
    const before = selected.map(cloneBoardHistoryStroke);
    const lockOwnerId = getCurrentUserId();
    selected.forEach((stroke) => {
      stroke.locked = locked;
      if (locked && lockOwnerId) stroke.lockedByUserId = String(lockOwnerId);
      else if (!locked) {
        delete stroke.lockedByUserId;
        delete stroke.locked_by_user_id;
      }
    });
    recordBoardHistoryMutation(before, selected);
    redoStack = [];
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    updateReviewLayerUI();
    scheduleSave({ reason: 'lock', objectIds: selected.map((stroke) => stroke.id) });
    const syncable = selected.filter((stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
    const syncStrokes = syncable.map((stroke) => {
      if (stroke.type === 'image' && stroke.src) {
        const { src, ...rest } = stroke;
        return rest;
      }
      return stroke;
    });
    if (syncStrokes.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncStrokes);
    return true;
  }

  function moveSelectedToPage(pageId) {
    const sourcePage = getActivePage();
    const targetPage = pages.find((page) => String(page.id) === String(pageId || ''));
    if (isReadOnly || !sourcePage || !targetPage || sourcePage === targetPage) return false;
    const selected = getLiveSelectedStrokes();
    const selectedFrameIds = new Set(selected.filter((stroke) => stroke.role === 'frame').map((stroke) => String(stroke.id)));
    if (selectedFrameIds.size) {
      const selectedObjectIds = new Set(selected.map((stroke) => String(stroke.id)));
      sourcePage.strokes.forEach((stroke) => {
        const strokeId = String(stroke.id);
        if (selectedFrameIds.has(String(stroke.frameId || '')) && !stroke.locked
          && canSelectStroke(stroke) && !selectedObjectIds.has(strokeId)) {
          selected.push(stroke);
          selectedObjectIds.add(strokeId);
        }
      });
    }
    if (!selected.length) return false;
    const blocked = getObjectInteractionBlockMessage(selected.map((stroke) => stroke.id));
    if (blocked) {
      showObjectInteractionMessage(blocked);
      return false;
    }
    const selectedIdsSet = new Set(selected.map((stroke) => String(stroke.id)));
    const movingIds = new Set(selectedIdsSet);
    sourcePage.strokes.filter((stroke) => isEraserMask(stroke) && selectedIdsSet.has(String(stroke.target_id || '')))
      .forEach((stroke) => movingIds.add(String(stroke.id)));
    detachConnectorsFromTargets(selectedIdsSet, { excludeIds: movingIds });
    const moving = sourcePage.strokes.filter((stroke) => movingIds.has(String(stroke.id)));
    if (!moving.length) return false;
    materializeImageAttachments();
    const before = moving.map(cloneBoardHistoryStroke);
    const movingImageIds = new Set(moving.filter((stroke) => stroke.type === 'image').map((stroke) => String(stroke.id)));
    const detachedFromMovingImages = detachAnnotationsForImages(Array.from(movingImageIds), movingIds);
    const detachedMoving = moving.filter((stroke) => stroke.imageAttachment
      && !movingIds.has(String(stroke.imageAttachment.imageId || '')));
    const detachedMovingBefore = detachedMoving.map(cloneBoardHistoryStroke);
    detachedMoving.forEach((stroke) => { delete stroke.imageAttachment; });
    sourcePage.strokes = sourcePage.strokes.filter((stroke) => !movingIds.has(String(stroke.id)));
    if (!Array.isArray(targetPage.strokes)) targetPage.strokes = [];
    moving.forEach((stroke) => {
      stroke.page_id = targetPage.id;
      targetPage.strokes.push(stroke);
    });
    strokes = sourcePage.strokes;
    recordBoardHistoryMutation(
      [...before, ...detachedFromMovingImages.before, ...detachedMovingBefore],
      [...moving, ...detachedFromMovingImages.after],
    );
    selectedIds.clear();
    dirty = true;
    saveLocal();
    redraw();
    syncDomWidgets();
    updateSelectionBox();
    scheduleSave({ notify: false });
    const syncable = (stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode;
    const deletedIds = moving.filter(syncable).map((stroke) => stroke.id);
    if (deletedIds.length) realtimeSyncAdapter?.onStrokesDelete?.(deletedIds);
    moving.filter(syncable).forEach((stroke) => realtimeSyncAdapter?.onStrokeCommit?.(stroke));
    const detachedUpdates = [...detachedFromMovingImages.after, ...detachedMoving]
      .filter((stroke) => syncable(stroke));
    if (detachedUpdates.length) realtimeSyncAdapter?.onStrokesUpdate?.(detachedUpdates);
    notifyDocumentChange('move-page-out', moving.map((stroke) => stroke.id), sourcePage.id);
    notifyDocumentChange('move-page-in', moving.map((stroke) => stroke.id), targetPage.id);
    return true;
  }

  function selectedObjectScreenBounds(object) {
    const bounds = getStrokeScreenBounds(object);
    if (!bounds || ![bounds.x, bounds.y, bounds.width, bounds.height].every(Number.isFinite)) return null;
    return { left: bounds.x, top: bounds.y, right: bounds.x + bounds.width, bottom: bounds.y + bounds.height };
  }

  function translateStrokeByScreenOffset(stroke, dx, dy) {
    if (!stroke?.points?.length || (Math.abs(dx) < 0.01 && Math.abs(dy) < 0.01)) return false;
    const dxWorld = dx / Math.max(viewScale, 0.1);
    const dyWorld = dy / Math.max(viewScale, 0.1);
    stroke.points.forEach((point) => {
      if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) return;
      point.x += dxWorld;
      point.y += dyWorld;
      if (stroke.space && point.rx !== undefined) {
        point.rx = (point.x - stroke.space.left) / Math.max(stroke.space.width, 1);
        point.ry = (point.y - stroke.space.top) / Math.max(stroke.space.height, 1);
      }
    });
    invalidateStrokeBounds(stroke);
    return true;
  }

  function alignSelected(mode) {
    const horizontal = ['left', 'center', 'right'].includes(mode);
    const vertical = ['top', 'middle', 'bottom'].includes(mode);
    if (isReadOnly || (!horizontal && !vertical)) return false;
    const selected = getLiveSelectedStrokes().filter((stroke) => !isEraserMask(stroke));
    if (selected.length < 2) return false;
    const records = selected.map((stroke) => ({ stroke, bounds: selectedObjectScreenBounds(stroke) })).filter((record) => record.bounds);
    if (records.length < 2) return false;
    const target = {
      left: Math.min(...records.map((record) => record.bounds.left)),
      right: Math.max(...records.map((record) => record.bounds.right)),
      top: Math.min(...records.map((record) => record.bounds.top)),
      bottom: Math.max(...records.map((record) => record.bounds.bottom)),
    };
    const targetX = mode === 'left' ? target.left : mode === 'right' ? target.right : (target.left + target.right) / 2;
    const targetY = mode === 'top' ? target.top : mode === 'bottom' ? target.bottom : (target.top + target.bottom) / 2;
    const offsets = new Map();
    records.forEach(({ stroke, bounds }) => {
      const dx = horizontal ? targetX - (mode === 'left' ? bounds.left : mode === 'right' ? bounds.right : (bounds.left + bounds.right) / 2) : 0;
      const dy = vertical ? targetY - (mode === 'top' ? bounds.top : mode === 'bottom' ? bounds.bottom : (bounds.top + bounds.bottom) / 2) : 0;
      if (Math.abs(dx) >= 0.01 || Math.abs(dy) >= 0.01) offsets.set(String(stroke.id), { dx, dy });
    });
    if (!offsets.size) return false;
    const committed = commitSelectedMutation((currentSelection) => {
      const changed = [];
      currentSelection.forEach((stroke) => {
        const offset = offsets.get(String(isEraserMask(stroke) ? stroke.target_id : stroke.id));
        if (offset && translateStrokeByScreenOffset(stroke, offset.dx, offset.dy)) changed.push(stroke);
      });
      return changed;
    }, true, 'align');
    return committed.length > 0;
  }

  function distributeSelected(axis) {
    if (isReadOnly || !['x', 'y'].includes(axis)) return false;
    const selected = getLiveSelectedStrokes().filter((stroke) => !isEraserMask(stroke));
    if (selected.length < 3) return false;
    const horizontal = axis === 'x';
    const records = selected.map((stroke) => {
      const bounds = selectedObjectScreenBounds(stroke);
      return bounds ? { stroke, bounds, start: horizontal ? bounds.left : bounds.top, end: horizontal ? bounds.right : bounds.bottom } : null;
    }).filter(Boolean).sort((a, b) => a.start - b.start);
    if (records.length < 3) return false;
    const totalSize = records.reduce((sum, record) => sum + record.end - record.start, 0);
    const gap = (records[records.length - 1].end - records[0].start - totalSize) / (records.length - 1);
    if (!Number.isFinite(gap)) return false;
    const offsets = new Map();
    let cursor = records[0].start;
    records.forEach((record, index) => {
      const delta = cursor - record.start;
      if (index > 0 && Math.abs(delta) >= 0.01) offsets.set(String(record.stroke.id), horizontal ? { dx: delta, dy: 0 } : { dx: 0, dy: delta });
      cursor += record.end - record.start + gap;
    });
    if (!offsets.size) return false;
    const committed = commitSelectedMutation((currentSelection) => {
      const changed = [];
      currentSelection.forEach((stroke) => {
        const offset = offsets.get(String(isEraserMask(stroke) ? stroke.target_id : stroke.id));
        if (offset && translateStrokeByScreenOffset(stroke, offset.dx, offset.dy)) changed.push(stroke);
      });
      return changed;
    }, true, 'distribute');
    return committed.length > 0;
  }

  function reorderSelected(direction) {
    if (isReadOnly || !selectedIds.size) return false;
    if (direction === 'front') bringToFront();
    else if (direction === 'back') sendToBack();
    else return false;
    return true;
  }

  function duplicateSelectedObject() {
    if (isReadOnly || !getLiveSelectedStrokes().length) return false;
    duplicateSelected();
    return true;
  }

  window.BooCanvasOverlay = {
    open,
    openIn,
    close,
    toggle,
    setContext,
    setTool,
    getTool: () => tool,
    getToolRegistry,
    getObjectRegistry,
    getObjectSchema,
    getSnapMode,
    setSnapMode,
    setPenColor,
    setUserId: (id) => { currentUserId = id; },
    getUserId: () => getCurrentUserId(),
    screenToWorld,
    worldToScreen,
    worldToViewport,
    getViewportWorldBounds,
    worldRectToViewport,
    worldRectToScreen,
    setReviewMode,
    toggleTeacherLayer,
    toggleTeacherDraftMode,
    isTeacherDraftMode: () => isTeacherDraftMode,
    setTeacherDraftMode: (v) => toggleTeacherDraftMode(Boolean(v)),
    insertStamp,
    insertNote,
    insertShape,
    insertFrame,
    insertTextObject,
    getFrames: getCanvasFrames,
    navigateToFrame,
    insertImageFile,
    resetSelectedImageTransform,
    hasTeacherLayer,
    isTeacherLayerVisible: () => showTeacherLayer,
    insertInteractiveWidget,
    zoomIn: () => zoomBy(1.2),
    zoomOut: () => zoomBy(1 / 1.2),
    zoomBy,
    save: saveToServer,
    deleteStroke: deleteSingleStroke,
    deleteSelected,
    undo,
    redo,
    hasContent: () => strokes.length > 0,
    getStrokes: () => strokes,
    getSelectedIds: () => Array.from(selectedIds),
    updateSelectedProperties,
    attachSelectedAnnotationsToImage,
    detachSelectedAnnotationsFromImages,
    groupSelected: () => {
      if (isReadOnly || getLiveSelectedStrokes().length < 2) return false;
      groupSelected();
      return true;
    },
    ungroupSelected,
    duplicateSelected: duplicateSelectedObject,
    setSelectedLocked,
    moveSelectedToPage,
    alignSelected,
    distributeSelected,
    reorderSelected,
    init: window.initCanvasOverlay,
    openCatalog: openCatalogModal,
    openMath: openMathModal,
    exportPNG,
    exportSVG,
    exportJSON,
    addNewPage,
    switchPage,
    deletePage,
    getPages: () => pages,
    getActivePageId: () => currentPageId,
    setCamera: (offsetX, offsetY, scale, broadcast = false) => {
      if (Number.isFinite(offsetX)) viewOffsetX = offsetX;
      if (Number.isFinite(offsetY)) viewOffsetY = offsetY;
      if (Number.isFinite(scale) && scale > 0) viewScale = Math.min(4.0, Math.max(0.2, scale));
      redraw();
      updateZoomBadge();
      realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale, broadcast);
      notifyCameraChange('api');
    },
    setSpaceKeyHeld: (held) => {
      spaceKeyHeld = Boolean(held);
      updateCursor();
    },
    getCamera: () => ({ offsetX: viewOffsetX, offsetY: viewOffsetY, scale: viewScale }),
    setRealtimeSync,
    setReadOnly,
    isReadOnly: () => isReadOnly,
    applyRemoteStrokeLive,
    applyRemoteStrokeCommit,
    applyRemoteObjectLock,
    applyCommittedStrokeOrder,
    applyRemoteStrokesUpdate,
    restoreRejectedRemoteStrokes,
    rejectLocalStroke,
    applyRemoteStrokesOrder,
    applyRemoteStrokesDelete,
    applyRemoteBoardClear,
    applyRemoteLaser,
    applyRemotePointer: applyRemoteRoomPointer,
    setCursorSpotlight,
    setAllStrokes,
    remoteAddPage,
    remoteDeletePage,
    remoteSwitchPage,
    remoteSetPageBackground,
    remoteRenamePage,
    deleteStroke: deleteSingleStroke,
    deleteSelected,
    getCullingStats: () => lastCullingStats,
    redraw,
    scheduleRedraw,
  };
})();
