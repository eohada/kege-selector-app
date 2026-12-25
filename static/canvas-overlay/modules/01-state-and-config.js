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
'use strict';

// Do not initialize whiteboard overlay in embedded answer window
const _BOO_CANVAS_EMBEDDED_ANSWER = typeof window !== 'undefined' && Boolean(
  window.location.search.includes('embedded=answer') ||
  document.body?.classList.contains('tw-embedded-answer') ||
  document.documentElement?.classList.contains('tw-embedded-answer')
);

// --- Palettes & Constants ---
const COLOR_PRESETS = [
  '#0f172a', '#6366f1', '#3b82f6', '#06b6d4',
  '#10b981', '#84cc16', '#f59e0b', '#ef4444',
  '#ec4899', '#8b5cf6', '#64748b', '#ffffff'
];

const HIGHLIGHTER_COLORS = [
  '#fef08a', '#bbf7d0', '#bfdbfe', '#fbcfe8', '#fed7aa', '#ddd6fe'
];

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
let recentColors = ['#0f172a', '#6366f1', '#10b981', '#f59e0b'];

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
let viewOffsetX = 0;
let viewOffsetY = 0;
const pageCameraById = new Map();
let persistedActivePageId = null;
let cameraPersistLoadedForKey = null;
let cameraPersistTimer = null;
let hasRestoredInitialCameraFromStorage = false;
let hasUserCameraState = false;
const persistedCameraPageIds = new Set();
let dpr = 1;
let lastCullingStats = null;

// --- Stage 1 Performance Engine State (v3.9.0) ---
let strokeBboxCache = new WeakMap();
let staticLayerCanvas = null;
let staticLayerCtx = null;
let staticLayerDirty = true;
let staticLayerCamera = {
  scale: 1,
  offsetX: 0,
  offsetY: 0,
  width: 0,
  height: 0,
  dpr: 1,
  pageId: null,
  showTeacherLayer: true,
  excludedKey: '',
};
let staticLayerGestureActive = false;
let staticLayerRebuildTimer = null;
let staticLayerBakedIds = new Set();
let staticLayerCacheHits = 0;
let staticLayerCacheMisses = 0;
let lastCacheStatus = 'MISS';
let perfHudEnabled = false;
let perfHudEl = null;
let perfLastFrameMs = 0;
let perfFrameSamples = [];
let perfLastHudUpdateAt = 0;
let perfFps = 0;
let perfLastTickAt = 0;
let perfFrameIntervalSamples = [];

function _normalizeCameraState(cam) {
  if (!cam || typeof cam !== 'object') {
    return { zoom: 1, panX: 0, panY: 0 };
  }
  const rawZoom = cam.zoom !== undefined ? cam.zoom : cam.scale;
  const rawPanX = cam.panX !== undefined ? cam.panX : (cam.offsetX !== undefined ? cam.offsetX : (cam.pan_x !== undefined ? cam.pan_x : cam.x));
  const rawPanY = cam.panY !== undefined ? cam.panY : (cam.offsetY !== undefined ? cam.offsetY : (cam.pan_y !== undefined ? cam.pan_y : cam.y));
  const zoom = Number(rawZoom);
  const panX = Number(rawPanX);
  const panY = Number(rawPanY);
  return {
    zoom: (Number.isFinite(zoom) && zoom > 0) ? Math.min(4.0, Math.max(0.2, zoom)) : 1,
    panX: Number.isFinite(panX) ? panX : 0,
    panY: Number.isFinite(panY) ? panY : 0,
  };
}

function cameraStorageKey() {
  if (typeof window === 'undefined') return null;
  // URL is available at t=0ms before trainerOsConfig / setContext, so the key can never drift.
  if (window.location?.pathname) {
    const m = window.location.pathname.match(/\/lesson\/(\d+)\b/);
    if (m && Number(m[1]) > 0) {
      return `boostudy_cam_v2_lesson_${Number(m[1])}`;
    }
  }
  const cfg = window.trainerOsConfig || {};
  const sandboxId = Number(cfg.sandbox_workspace_id || (contextType === 'sandbox' || contextType === 'sandbox_workspace' ? contextId : 0) || 0);
  if (cfg.sandbox_mode && sandboxId > 0) {
    return `boostudy_cam_v2_sandbox_${sandboxId}`;
  }
  const lessonId = Number(cfg.lesson_id || (contextType === 'lesson' || contextType === 'lesson_task' ? contextId : 0) || 0);
  if (lessonId > 0) {
    return `boostudy_cam_v2_lesson_${lessonId}`;
  }
  return null;
}

function _legacyCameraStorageKeys() {
  if (typeof window === 'undefined') return [];
  const cfg = window.trainerOsConfig || {};
  let lessonId = 0;
  if (window.location?.pathname) {
    const m = window.location.pathname.match(/\/lesson\/(\d+)\b/);
    if (m) lessonId = Number(m[1]);
  }
  if (!(lessonId > 0)) lessonId = Number(cfg.lesson_id || 0);
  if (!(lessonId > 0)) return [];
  const candidates = new Set([
    `boostudy_lesson_camera_v1_${lessonId}_${cfg.viewer_id || 'self'}`,
    `boostudy_lesson_camera_v1_${lessonId}_${cfg.current_user_id || 'self'}`,
    `boostudy_lesson_camera_v1_${lessonId}_${cfg.user_id || 'self'}`,
    `boostudy_lesson_camera_v1_${lessonId}_${currentUserId || 'self'}`,
    `boostudy_lesson_camera_v1_${lessonId}_self`,
    `boostudy_lesson_camera_v1_${lessonId}_anon`,
  ]);
  return Array.from(candidates);
}

function hasPersistedCameraForPage(pageId) {
  return Boolean(pageId && persistedCameraPageIds.has(String(pageId)));
}

function _parseCameraPayload(raw) {
  if (!raw) return null;
  const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
  if (!parsed || typeof parsed !== 'object') return null;
  const ts = Number(parsed.ts || parsed.updatedAt || 0);
  const cameras = {};
  if (parsed.cameras && typeof parsed.cameras === 'object') {
    Object.entries(parsed.cameras).forEach(([pid, cam]) => {
      if (!pid || !cam || typeof cam !== 'object') return;
      cameras[String(pid)] = _normalizeCameraState(cam);
    });
  }
  return {
    key: typeof parsed.key === 'string' ? parsed.key : null,
    activePageId: (typeof parsed.activePageId === 'string' && parsed.activePageId) ? parsed.activePageId : null,
    cameras,
    ts: Number.isFinite(ts) ? ts : 0,
  };
}

function _pruneLocalStorageForCamera(keepKey) {
  try {
    if (typeof localStorage === 'undefined') return;
    const toRemove = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k || k === keepKey || k.startsWith('boostudy_cam_v2_')) continue;
      const isCanvasCache = k.startsWith('canvas_')
        || k.startsWith('boostudy_canvas_')
        || k.startsWith('boostudy_lesson_camera_v1_')
        || k.startsWith('boostudy_sandbox_camera_v1_');
      if (isCanvasCache) {
        toRemove.push(k);
        continue;
      }
      // Also drop oversized (>50KB) non-auth/non-settings cache entries if storage is full.
      if (/auth|token|session|csrf|theme|settings|pref|timezone/i.test(k)) continue;
      try {
        const val = localStorage.getItem(k);
        if (val && val.length > 50000) toRemove.push(k);
      } catch (_) {}
    }
    toRemove.forEach((k) => {
      try { localStorage.removeItem(k); } catch (_) {}
    });
  } catch (_) {}
}

function readCameraState(force = false) {
  const key = cameraStorageKey();
  if (!key) return null;
  if (!force && cameraPersistLoadedForKey === key) {
    return { activePageId: persistedActivePageId, cameras: pageCameraById };
  }
  cameraPersistLoadedForKey = key;

  const sources = [];
  // Tier 1: sessionStorage (isolated 5MB quota, immune to bloated localStorage, survives F5)
  try {
    if (typeof sessionStorage !== 'undefined') {
      const p = _parseCameraPayload(sessionStorage.getItem(key));
      if (p) sources.push({ tier: 'session', ...p });
    }
  } catch (_) {}
  // Tier 2: localStorage (survives across tabs/restarts)
  try {
    if (typeof localStorage !== 'undefined') {
      const p = _parseCameraPayload(localStorage.getItem(key));
      if (p) sources.push({ tier: 'local', ...p });
    }
  } catch (_) {}
  // Tier 3: history.state (survives F5 even when all web storage is disabled/full)
  try {
    const hs = window.history?.state?.booCamera;
    if (hs && (!hs.key || hs.key === key)) {
      const p = _parseCameraPayload(hs);
      if (p) sources.push({ tier: 'history', ...p });
    }
  } catch (_) {}

  // Soft migration fallback from v1 keys only if no v2 state exists yet.
  if (sources.length === 0) {
    try {
      if (typeof localStorage !== 'undefined') {
        for (const legKey of _legacyCameraStorageKeys()) {
          const p = _parseCameraPayload(localStorage.getItem(legKey));
          if (p) sources.push({ tier: 'legacy', ...p });
        }
      }
    } catch (_) {}
  }

  if (sources.length === 0) return null;
  // Sort ascending by ts so the freshest source wins on overlapping pageIds.
  sources.sort((a, b) => a.ts - b.ts);
  sources.forEach((src) => {
    if (src.activePageId) persistedActivePageId = src.activePageId;
    Object.entries(src.cameras).forEach(([pid, cam]) => {
      pageCameraById.set(pid, _normalizeCameraState(cam));
      persistedCameraPageIds.add(String(pid));
    });
  });
  return { activePageId: persistedActivePageId, cameras: pageCameraById };
}

function loadPersistedCameraState(force = false) {
  return readCameraState(force);
}

function saveCameraState(payload) {
  const key = cameraStorageKey();
  if (!key || !payload) return;
  const full = {
    key,
    activePageId: payload.activePageId || persistedActivePageId || currentPageId || 'page_1',
    cameras: payload.cameras || {},
    ts: Number(payload.ts || Date.now()),
  };
  let json = '';
  try {
    json = JSON.stringify(full);
  } catch (_) {
    return;
  }
  // Tier 1: sessionStorage (instant, immune to bloated localStorage)
  try {
    if (typeof sessionStorage !== 'undefined') {
      sessionStorage.setItem(key, json);
    }
  } catch (_) {}
  // Tier 2: localStorage with QuotaExceededError pruning + retry
  try {
    if (typeof localStorage !== 'undefined') {
      try {
        localStorage.setItem(key, json);
      } catch (err) {
        const isQuota = err && (err.name === 'QuotaExceededError' || err.name === 'NS_ERROR_DOM_QUOTA_REACHED' || err.code === 22);
        if (isQuota) {
          _pruneLocalStorageForCamera(key);
          try { localStorage.setItem(key, json); } catch (_) {}
        }
      }
    }
  } catch (_) {}
  // Tier 3: history.state backup (guaranteed F5 survival even with storage disabled)
  try {
    if (typeof window !== 'undefined' && window.history && typeof window.history.replaceState === 'function') {
      const curState = (window.history.state && typeof window.history.state === 'object') ? window.history.state : {};
      window.history.replaceState({ ...curState, booCamera: full }, '');
    }
  } catch (_) {}
}

function flushPersistCameraState() {
  if (cameraPersistTimer !== null) {
    clearTimeout(cameraPersistTimer);
    cameraPersistTimer = null;
  }
  const key = cameraStorageKey();
  if (!key) return;
  const cameras = {};
  pageCameraById.forEach((cam, pid) => {
    if (!pid || !cam) return;
    if (!persistedCameraPageIds.has(String(pid))) return;
    cameras[pid] = {
      zoom: Math.round(cam.zoom * 10000) / 10000,
      panX: Math.round(cam.panX * 100) / 100,
      panY: Math.round(cam.panY * 100) / 100,
    };
  });
  saveCameraState({
    activePageId: persistedActivePageId || currentPageId || 'page_1',
    cameras,
    ts: Date.now(),
  });
}

function schedulePersistCameraState(delayMs = 80) {
  if (cameraPersistTimer !== null) clearTimeout(cameraPersistTimer);
  cameraPersistTimer = setTimeout(() => {
    cameraPersistTimer = null;
    flushPersistCameraState();
  }, delayMs);
}

if (typeof window !== 'undefined' && !window.__booCameraPersistListenersBound) {
  window.__booCameraPersistListenersBound = true;
  const _flushCam = () => {
    try {
      // Never overwrite persisted storage before initial snapshot OR user camera interaction.
      if (!hasRestoredInitialCameraFromStorage && !hasUserCameraState) return;
      if (currentPageId && (hasUserCameraState || hasPersistedCameraForPage(currentPageId))) {
        const cam = _normalizeCameraState({ zoom: viewScale, panX: viewOffsetX, panY: viewOffsetY });
        pageCameraById.set(currentPageId, cam);
        persistedCameraPageIds.add(String(currentPageId));
        persistedActivePageId = currentPageId;
      }
      flushPersistCameraState();
    } catch (_) {}
  };
  window.addEventListener('pagehide', _flushCam);
  window.addEventListener('beforeunload', _flushCam);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') _flushCam();
  });
}

function commitCameraState({ zoom, panX, panY, source = 'gesture', persist = true, immediate = false, broadcast = false } = {}) {
  const norm = _normalizeCameraState({
    zoom: zoom !== undefined ? zoom : viewScale,
    panX: panX !== undefined ? panX : viewOffsetX,
    panY: panY !== undefined ? panY : viewOffsetY,
  });
  viewScale = norm.zoom;
  viewOffsetX = norm.panX;
  viewOffsetY = norm.panY;
  if (persist !== false && currentPageId) {
    hasUserCameraState = true;
    pageCameraById.set(currentPageId, { ...norm });
    persistedCameraPageIds.add(String(currentPageId));
    persistedActivePageId = currentPageId;
    const page = pages.find((p) => p.id === currentPageId);
    if (page) page.camera = { ...norm };
    if (immediate) flushPersistCameraState();
    else schedulePersistCameraState(80);
  }
  if (typeof updateZoomBadge === 'function') updateZoomBadge();
  if (broadcast) {
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale, true);
  }
  return norm;
}

function savePageCamera(pageId, options = {}) {
  if (!pageId) return;
  const cam = _normalizeCameraState({ zoom: viewScale, panX: viewOffsetX, panY: viewOffsetY });
  hasUserCameraState = true;
  pageCameraById.set(pageId, cam);
  persistedCameraPageIds.add(String(pageId));
  persistedActivePageId = pageId;
  const page = pages.find((p) => p.id === pageId);
  if (page) {
    page.camera = { ...cam };
  }
  if (options && options.immediate) flushPersistCameraState();
  else schedulePersistCameraState(80);
}

function restorePageCamera(pageId) {
  readCameraState();
  const page = pages.find((p) => p.id === pageId);
  const saved = pageCameraById.get(pageId) || page?.camera || null;
  const cam = _normalizeCameraState(saved);
  viewScale = cam.zoom;
  viewOffsetX = cam.panX;
  viewOffsetY = cam.panY;
  if (saved) {
    pageCameraById.set(pageId, { ...cam });
  }
  if (typeof updateZoomBadge === 'function') updateZoomBadge();
  return cam;
}

// Laser Pointer State
let laserTrail = [];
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
let remoteLaserColor = null;
let remoteLaserWidth = null;
let lastPointerPos = null;
let currentBrush = 'pen'; // 'pen' | 'pencil' | 'brush' | 'highlighter'

// Realtime Sync Adapter & Remote State
let realtimeSyncAdapter = null;
const remoteLiveStrokes = new Map();
const remoteLiveStrokeDedicatedPreview = new WeakSet();
const remoteObjectLocks = new Map(); // objectId -> { userId, name, dragId, expiresAt }
const remoteObjectMotionMap = new Map(); // objectId -> { pageId, targetX, targetY, targetW, targetH, targetRot, hasSize }
let remoteObjectMotionRaf = null;
let remoteObjectMotionLastAt = 0;
const remoteLiveStrokePendingQueues = new Map(); // strokeId -> { pageId, points: [], done: false }
let remoteLiveStrokeDrainRaf = null;
let remoteLiveStrokeDrainLastAt = 0;
const objectVersions = new Map(); // objectId -> integer obj_version
let activeDragId = null;
let activeDragSeq = 0;
let activeTransformOrigin = new Map(); // objectId -> { x, y, w, h, rot, points }
let lastTransformEmitAt = 0;
let transformEmitTimer = null;
let pendingTransformEmit = false;
let transformEmitRaf = null;
let pendingCommitsProvider = null;
const locallyDeletedStrokeIds = new Set();
const LOCAL_DELETE_TOMBSTONE_LIMIT = 10000;
let isReadOnly = false;
let isReviewMode = false;
let showTeacherLayer = true;
let isTeacherDraftMode = false;
let currentUserId = null;

function pruneExpiredRemoteObjectLocks() {
  const now = Date.now();
  remoteObjectLocks.forEach((info, id) => {
    if (!info || info.expiresAt <= now) {
      remoteObjectLocks.delete(id);
    }
  });
}

function isObjectLockedByOther(objectId) {
  pruneExpiredRemoteObjectLocks();
  const info = remoteObjectLocks.get(String(objectId || ''));
  if (!info) return null;
  const myUid = getCurrentUserId();
  if (myUid !== null && myUid !== undefined && String(info.userId) === String(myUid)) {
    return null;
  }
  return info;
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
let rotateSnapshot = null;
let selectionHistoryBefore = null;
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

