/* BooStudy Whiteboard OS — thin entrypoint facade (Stage 2 modularization).
 * Load modules in static/canvas-overlay/modules/ in strict numeric order first.
 * See static/canvas-overlay/README.md and templates/sandbox/partials/canvas_overlay_scripts.html.
 */
if (!_BOO_CANVAS_EMBEDDED_ANSWER) window.BooCanvasOverlay = {
  open: _booCanvasOpen,
  openIn,
  close: _booCanvasClose,
  toggle,
  setContext,
  setTool,
  getTool: () => tool,
  setPenColor,
  setUserId: (id) => { currentUserId = id; },
  getUserId: () => getCurrentUserId(),
  screenToWorld,
  worldToScreen,
  getViewportWorldBounds,
  worldRectToScreen,
  setReviewMode,
  toggleTeacherLayer,
  toggleTeacherDraftMode,
  isTeacherDraftMode: () => isTeacherDraftMode,
  setTeacherDraftMode: (v) => toggleTeacherDraftMode(Boolean(v)),
  insertStamp,
  insertNote,
  hasTeacherLayer,
  isTeacherLayerVisible: () => showTeacherLayer,
  insertInteractiveWidget,
  zoomIn: () => zoomBy(1.2),
  zoomOut: () => zoomBy(1 / 1.2),
  zoomBy,
  save: saveToServer,
  load: loadFromServer,
  capturePreview: captureSandboxPreview,
  insertImageFromUrl,
  insertImageDataUrl: (src, name = 'code-card.png') => {
    if (!src || typeof src !== 'string' || !src.startsWith('data:image/') || isReadOnly) return false;
    const img = new Image();
    img.onload = () => {
      const vw = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
      const vh = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
      const naturalW = (img.naturalWidth || 640) / 2;
      const naturalH = (img.naturalHeight || 360) / 2;
      const maxW = Math.min(620, vw * 0.62);
      const maxH = Math.min(480, vh * 0.68);
      const scale = Math.min(1, maxW / naturalW, maxH / naturalH);
      const w = Math.max(120, Math.round(naturalW * scale));
      const h = Math.max(60, Math.round(naturalH * scale));
      const center = screenToWorld(vw / 2, vh / 2);
      const stroke = {
        id: generateId('img'),
        page_id: currentPageId,
        pageId: currentPageId,
        type: 'image',
        layer: (typeof isReviewMode !== 'undefined' && isReviewMode) || (typeof isTeacherDraftMode !== 'undefined' && isTeacherDraftMode) ? 'teacher' : 'student',
        userId: getCurrentUserId(),
        src,
        name: String(name || 'code-card.png').slice(0, 120),
        points: [
          { x: center.x - w / 2, y: center.y - h / 2 },
          { x: center.x + w / 2, y: center.y + h / 2 },
        ],
        createdAt: Date.now(),
      };
      redoStack = [];
      strokes.push(stroke);
      if (typeof syncPageStrokes === 'function') syncPageStrokes();
      if (typeof recordBoardHistoryMutation === 'function') recordBoardHistoryMutation([], [stroke]);
      imageCache.set(src, img);
      dirty = true;
      if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
      if (typeof saveLocal === 'function') saveLocal();
      redraw();
      scheduleSave();
      realtimeSyncAdapter?.onStrokeCommit?.(stroke);
    };
    img.src = src;
    return true;
  },
  deleteStroke: deleteSingleStroke,
  deleteSelected,
  undo,
  redo,
  hasContent: () => strokes.length > 0,
  getStrokes: () => strokes,
  getSelectedIds: () => Array.from(selectedIds),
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
    if (typeof commitCameraState === 'function') {
      commitCameraState({
        zoom: Number.isFinite(scale) && scale > 0 ? scale : viewScale,
        panX: Number.isFinite(offsetX) ? offsetX : viewOffsetX,
        panY: Number.isFinite(offsetY) ? offsetY : viewOffsetY,
        source: 'api',
        persist: broadcast !== false,
        immediate: false,
        broadcast: false,
      });
    } else {
      if (Number.isFinite(offsetX)) viewOffsetX = offsetX;
      if (Number.isFinite(offsetY)) viewOffsetY = offsetY;
      if (Number.isFinite(scale) && scale > 0) viewScale = Math.min(4.0, Math.max(0.2, scale));
      if (broadcast !== false && typeof savePageCamera === 'function') savePageCamera(currentPageId);
      updateZoomBadge();
    }
    redraw();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale, broadcast);
  },
  saveCameraState: () => {
    if (typeof savePageCamera === 'function' && currentPageId) savePageCamera(currentPageId, { immediate: true });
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
  applyCommittedStrokeOrder,
  applyRemoteStrokesUpdate,
  applyObjectVersionsAck,
  applyRemoteObjectTransform,
  applyRemoteObjectLock,
  applyRemoteObjectUnlock,
  applyRemoteObjectLockDenied,
  applyBoardDeltaSync,
  setPendingCommitsProvider,
  applyRemoteStrokesOrder,
  applyRemoteStrokesDelete,
  applyRemoteBoardClear,
  applyRemoteLaser,
  setAllStrokes,
  remoteAddPage,
  remoteDeletePage,
  remoteSwitchPage,
  remoteSetPageBackground,
  remoteRenamePage,
  deleteStroke: deleteSingleStroke,
  deleteSelected,
  getCullingStats: () => lastCullingStats,
  getPerfStats: () => window.BooPerfHud?.getStats?.() || null,
  markStaticLayerDirty: () => (typeof markStaticLayerDirty === 'function' ? markStaticLayerDirty() : undefined),
  redraw,
  scheduleRedraw,
  requestRedraw: scheduleRedraw,
};
