function getStrokeScreenBounds(s, activeRect = getActiveTaskContentRect()) {
  if (!s.points || s.points.length === 0) return null;
  const pts = s.points.map((p) => pointToScreen(p, s, activeRect));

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

function getSelectionScreenBox() {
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

function updateSelectionBox() {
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

  updateContextBar();
}

// --- Hit Testing ---

function hitTest(screenX, screenY, radius = 0) {
  const activeRect = getActiveTaskContentRect();
  const pad = Math.max(12, radius);
  for (let i = strokes.length - 1; i >= 0; i--) {
    const s = strokes[i];
    const bounds = getStrokeScreenBounds(s, activeRect);
    if (!bounds) continue;

    if (screenX >= bounds.x - pad && screenX <= bounds.x + bounds.width + pad &&
        screenY >= bounds.y - pad && screenY <= bounds.y + bounds.height + pad) {

      if (s.type === 'shape' && (s.shape === 'line' || s.shape === 'arrow')) {
        const p1 = pointToScreen(s.points[0], s, activeRect);
        const p2 = pointToScreen(s.points[1], s, activeRect);
        if (distToSegment({ x: screenX, y: screenY }, p1, p2) <= Math.max(12, pad)) return s;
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
  if (!s) return false;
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
    if (myUid && strokeOwner && String(strokeOwner) !== String(myUid)) {
      return false;
    }
  }
  return true;
}

// --- Pointer Handlers ---

function onPointerDown(e) {
  window.stopRemoteCameraAnimation?.();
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
  const origin = canvasOrigin();
  const screenX = e.clientX - origin.left;
  const screenY = e.clientY - origin.top;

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
      if (e.shiftKey) {
        if (selectedIds.has(hit.id)) selectedIds.delete(hit.id);
        else selectedIds.add(hit.id);
      } else {
        if (!selectedIds.has(hit.id)) {
          selectedIds.clear();
          selectedIds.add(hit.id);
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
  const penPressure = (e.pointerType === 'pen' && typeof e.pressure === 'number' && Number.isFinite(e.pressure))
    ? Math.round(Math.min(1, Math.max(0.15, e.pressure)) * 100) / 100
    : undefined;
  if (penPressure !== undefined) pos.p = penPressure;
  pos.t = Date.now();
  const shape = ALL_SHAPE_IDS.includes(tool) ? tool : (tool === 'shape' ? currentShape : (tool === 'connector' ? 'arrow' : null));
  const isConnector = tool === 'connector' || ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(shape);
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
    points: [pos],
  };

  currentStrokeInBaseCanvas = realtimeSyncAdapter?.onStrokePreviewLocal?.('start', currentStroke) !== true;
  if (currentStrokeInBaseCanvas) {
    strokes.push(currentStroke);
    scheduleRedraw();
  }
  if (currentStroke.layer !== 'teacher') {
    realtimeSyncAdapter?.onStrokeLive?.('start', currentStroke);
  }
  canvas.setPointerCapture?.(e.pointerId);
  e.preventDefault();
}

function onPointerMove(e) {
  lastPointerPos = { clientX: e.clientX, clientY: e.clientY };
  const origin = canvasOrigin();
  const screenX = e.clientX - origin.left;
  const screenY = e.clientY - origin.top;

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
    const nextOffsetX = panStart.offsetX + e.clientX - panStart.x;
    const nextOffsetY = panStart.offsetY + e.clientY - panStart.y;
    if (typeof commitCameraState === 'function') {
      commitCameraState({ zoom: viewScale, panX: nextOffsetX, panY: nextOffsetY, source: 'pan', persist: true, immediate: false, broadcast: false });
    } else {
      viewOffsetX = nextOffsetX;
      viewOffsetY = nextOffsetY;
      if (typeof savePageCamera === 'function') savePageCamera(currentPageId);
    }
    if (typeof beginStaticLayerCameraGesture === 'function') beginStaticLayerCameraGesture(90);
    scheduleRedraw();
    updateSelectionBox();
    const now = performance.now();
    if (!lastCameraSyncTime || now - lastCameraSyncTime > 40) {
      lastCameraSyncTime = now;
      realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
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
    let dx = (e.clientX - dragStartPos.x) / viewScale;
    let dy = (e.clientY - dragStartPos.y) / viewScale;

    // Smart Alignment Guides
    activeGuides = [];
    const curBox = getSelectionScreenBox();
    if (curBox) {
      strokes.forEach((other) => {
        if (selectedIds.has(other.id)) return;
        const ob = getStrokeScreenBounds(other);
        if (!ob) return;
        if (Math.abs(curBox.x - ob.x) < 5) activeGuides.push({ type: 'v', pos: ob.x });
        if (Math.abs(curBox.y - ob.y) < 5) activeGuides.push({ type: 'h', pos: ob.y });
      });
    }

    selectedIds.forEach((id) => {
      const stroke = strokes.find((s) => s.id === id);
      const snapshot = moveSnapshot?.get(id);
      if (!stroke || !snapshot || stroke.locked) return;

      stroke.points = snapshot.map((p) => {
        const np = { ...p, x: p.x + dx, y: p.y + dy };
        if (stroke.space) {
          np.rx = (np.x - stroke.space.left) / stroke.space.width;
          np.ry = (np.y - stroke.space.top) / stroke.space.height;
        }
        return np;
      });
      if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(stroke);
    });

    scheduleRedraw();
    syncDomWidgets();
    updateSelectionBox();

    syncSelectedTransform();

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
    const coalesced = (typeof e.getCoalescedEvents === 'function') ? e.getCoalescedEvents() : null;
    const evList = (coalesced && coalesced.length > 0) ? coalesced : [e];
    const minWorldDist = (currentStroke.type === 'stroke' || currentStroke.type === 'highlighter')
      ? (1.15 / Math.max(viewScale, 0.2))
      : 0;
    const minWorldDistSq = minWorldDist * minWorldDist;
    let addedAny = false;

    for (let ei = 0; ei < evList.length; ei++) {
      const ev = evList[ei];
      const point = pointForEvent(ev, currentStroke.space);
      if (ev.pointerType === 'pen' && typeof ev.pressure === 'number' && Number.isFinite(ev.pressure)) {
        point.p = Math.round(Math.min(1, Math.max(0.15, ev.pressure)) * 100) / 100;
      }
      point.t = Date.now();
      if (currentStroke.type === 'shape' || currentStroke.type === 'connector') {
        let finalPt = point;
        const p0 = currentStroke.points[0];
        const isStrict1to1 = ev.shiftKey || e.shiftKey || ['square', 'circle', 'cube', 'star', 'equilateral-triangle'].includes(currentStroke.shape);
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
        addedAny = true;
      } else {
        const prevPt = currentStroke.points[currentStroke.points.length - 1];
        if (prevPt && minWorldDistSq > 0 && ei < evList.length - 1) {
          const dx = point.x - prevPt.x;
          const dy = point.y - prevPt.y;
          if ((dx * dx + dy * dy) < minWorldDistSq) continue;
        } else if (prevPt && minWorldDistSq > 0) {
          const dx = point.x - prevPt.x;
          const dy = point.y - prevPt.y;
          if ((dx * dx + dy * dy) < (minWorldDistSq * 0.25)) continue;
        }
        currentStroke.points.push(point);
        addedAny = true;
      }
    }

    if (addedAny) {
      if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(currentStroke);
      if (currentStrokeInBaseCanvas) scheduleRedraw();
      else realtimeSyncAdapter?.onStrokePreviewLocal?.('move', currentStroke);
      if (currentStroke.layer !== 'teacher') {
        realtimeSyncAdapter?.onStrokeLive?.('move', { stroke_id: currentStroke.id, stroke: currentStroke });
      }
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
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();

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
    if (typeof commitCameraState === 'function') {
      commitCameraState({ zoom: viewScale, panX: viewOffsetX, panY: viewOffsetY, source: 'pan_end', persist: true, immediate: true, broadcast: false });
    } else if (typeof savePageCamera === 'function') {
      savePageCamera(currentPageId, { immediate: true });
    }
    updateCursor();
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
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
    const origin = canvasOrigin();
    const screenX = e.clientX - origin.left;
    const screenY = e.clientY - origin.top;
    const left = Math.min(marqueeStart.x, screenX);
    const top = Math.min(marqueeStart.y, screenY);
    const width = Math.abs(screenX - marqueeStart.x);
    const height = Math.abs(screenY - marqueeStart.y);

    if (width > 4 || height > 4) {
      const activeRect = getActiveTaskContentRect();
      strokes.forEach((s) => {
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
    const finishedDragId = activeDragId;
    const lockedIds = Array.from(selectedIds).filter((id) => {
      const s = strokes.find((item) => item.id === id);
      return s && (s.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
    });
    if (transformEmitTimer !== null) {
      clearTimeout(transformEmitTimer);
      transformEmitTimer = null;
    }
    if (transformEmitRaf !== null) {
      cancelAnimationFrame(transformEmitRaf);
      transformEmitRaf = null;
    }
    pendingTransformEmit = false;
    const updated = strokes.filter((s) => selectedIds.has(s.id)
      && (s.layer !== 'teacher' || isReviewMode || isTeacherDraftMode)
      && selectionTransformChanged(s, transformMode));
    interactionMode = null;
    moveSnapshot = null;
    resizeSnapshot = null;
    rotateSnapshot = null;
    resizeHandle = null;
    activeTransformOrigin.clear();
    activeDragId = null;
    activeDragSeq = 0;
    if (!updated.length) {
      selectionHistoryBefore = null;
      if (lockedIds.length) realtimeSyncAdapter?.onObjectUnlock?.(currentPageId, lockedIds, finishedDragId);
      if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
      scheduleRedraw();
      updateSelectionBox();
      return;
    }
    const updatedIds = new Set(updated.map((stroke) => String(stroke.id)));
    const historyBefore = (selectionHistoryBefore || [])
      .filter((stroke) => updatedIds.has(String(stroke.id)));
    updated.forEach((s) => { if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(s); });
    if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
    recordBoardHistoryMutation(historyBefore, updated);
    selectionHistoryBefore = null;
    dirty = true;
    saveLocal();
    scheduleSave();
    scheduleRedraw();
    // Single reliable commit on pointerup; server releases soft-lock and increments obj_version.
    emitSelectedStrokesUpdate({ drag_id: finishedDragId, updated });
    if (lockedIds.length) realtimeSyncAdapter?.onObjectUnlock?.(currentPageId, lockedIds, finishedDragId);
    return;
  }

  if (interactionMode === 'draw') {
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
    interactionMode = null;
    currentStroke = null;
    currentStrokeInBaseCanvas = false;
    if (finished) {
      redoStack = [];
      finished.page_id = finished.page_id || currentPageId;
      if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(finished);
      const stamped = (typeof stampStrokeIntoStaticLayer === 'function') && stampStrokeIntoStaticLayer(finished);
      if (!stamped && typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
      if (!useBasePreview) {
        strokes.push(finished);
        scheduleRedraw();
        realtimeSyncAdapter?.onStrokePreviewLocal?.('end', finished);
      } else {
        scheduleRedraw();
      }
      recordBoardHistoryMutation([], [finished]);
      dirty = true;
      saveLocal();
      scheduleSave();
      if (finished.layer !== 'teacher') {
        realtimeSyncAdapter?.onStrokeLive?.('end', { stroke_id: finished.id, page_id: finished.page_id, stroke: finished });
      }
      realtimeSyncAdapter?.onStrokeCommit?.(finished);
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

function getStrokeWorldBox(s) {
  if (!s || !Array.isArray(s.points) || !s.points.length) return null;
  if (s.type === 'note') {
    const p = s.points[0];
    return { x: p.x, y: p.y, w: Number(s.width || 190) / Math.max(viewScale, 0.1), h: Number(s.height || 130) / Math.max(viewScale, 0.1), rot: Number(s.rotation || 0) };
  }
  if (s.type === 'stamp') {
    const p = s.points[0];
    const sc = Number(s.stampScale || 1.0);
    return { x: p.x, y: p.y, w: (160 * sc) / Math.max(viewScale, 0.1), h: (42 * sc) / Math.max(viewScale, 0.1), rot: Number(s.rotation || 0) };
  }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  s.points.forEach((p) => {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  });
  return { x: minX, y: minY, w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY), rot: Number(s.rotation || 0) };
}

function captureActiveTransformOrigin(ids) {
  activeTransformOrigin = new Map();
  ids.forEach((id) => {
    const s = strokes.find((item) => item.id === id);
    const box = getStrokeWorldBox(s);
    if (s && box) {
      activeTransformOrigin.set(id, { ...box });
    }
  });
}

function emitSelectedTransform() {
  transformEmitRaf = null;
  if (transformEmitTimer !== null) {
    clearTimeout(transformEmitTimer);
    transformEmitTimer = null;
  }
  pendingTransformEmit = false;
  if (!activeDragId || !selectedIds.size) return false;
  const items = [];
  selectedIds.forEach((id) => {
    const s = strokes.find((item) => item.id === id);
    if (!s || (s.layer === 'teacher' && !isReviewMode && !isTeacherDraftMode)) return;
    if (isObjectLockedByOther(id)) return;
    const box = getStrokeWorldBox(s);
    if (!box) return;
    const orig = activeTransformOrigin.get(id) || box;
    items.push({
      id: String(s.id),
      x: Math.round(box.x * 100) / 100,
      y: Math.round(box.y * 100) / 100,
      w: Math.round(box.w * 100) / 100,
      h: Math.round(box.h * 100) / 100,
      dx: Math.round((box.x - orig.x) * 100) / 100,
      dy: Math.round((box.y - orig.y) * 100) / 100,
      rot: Math.round((Number(s.rotation || 0)) * 100) / 100,
    });
  });
  if (!items.length) return false;
  activeDragSeq += 1;
  lastTransformEmitAt = performance.now();
  realtimeSyncAdapter?.onObjectTransform?.({
    page_id: currentPageId,
    drag_id: activeDragId,
    seq: activeDragSeq,
    items,
  });
  return true;
}

function syncSelectedTransform(force = false) {
  if (!activeDragId || !selectedIds.size) return false;
  const elapsed = performance.now() - lastTransformEmitAt;
  if (force || lastTransformEmitAt === 0 || elapsed >= 33) {
    if (!transformEmitRaf) {
      transformEmitRaf = requestAnimationFrame(() => emitSelectedTransform());
    }
    return true;
  }
  pendingTransformEmit = true;
  if (transformEmitTimer === null) {
    transformEmitTimer = setTimeout(() => {
      transformEmitTimer = null;
      if (pendingTransformEmit && !transformEmitRaf) {
        transformEmitRaf = requestAnimationFrame(() => emitSelectedTransform());
      }
    }, Math.max(4, 33 - elapsed));
  }
  return true;
}

function emitSelectedStrokesUpdate(meta = {}) {
  if (selectionSyncTimer !== null) {
    clearTimeout(selectionSyncTimer);
    selectionSyncTimer = null;
  }
  selectionSyncPending = false;

  const updated = Array.isArray(meta.updated)
    ? meta.updated
    : strokes.filter((stroke) => selectedIds.has(stroke.id)
      && (stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode));
  if (!updated.length) return false;

  const syncStrokes = updated.map((stroke) => {
    const base = (stroke.type === 'image' && stroke.src)
      ? (() => { const { src, ...rest } = stroke; return rest; })()
      : stroke;
    return base;
  });
  const opId = meta.op_id || `upd_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  realtimeSyncAdapter?.onStrokesUpdate?.(syncStrokes, {
    drag_id: meta.drag_id || null,
    op_id: opId,
  });
  lastSelectionSyncTime = performance.now();
  return true;
}

function syncSelectedStrokes(force = false) {
  const hasUpdatedStrokes = strokes.some((stroke) => selectedIds.has(stroke.id)
    && (stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode));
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

function notifyLockedByOther(lockInfo) {
  const who = String(lockInfo?.name || 'Участник');
  window.boostudyLessonControl?.showReaction?.(`Объект сейчас двигает ${who}`);
}

function startMoveSelection(e) {
  if (isReadOnly) return;
  const blocked = Array.from(selectedIds).map((id) => isObjectLockedByOther(id)).find(Boolean);
  if (blocked) {
    notifyLockedByOther(blocked);
    return;
  }
  interactionMode = 'move';
  isPointerDown = true;
  resizeSnapshot = null;
  rotateSnapshot = null;
  dragStartPos = { x: e.clientX, y: e.clientY };
  activeDragId = `drag_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  activeDragSeq = 0;
  lastTransformEmitAt = 0;
  selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
  moveSnapshot = new Map();
  const lockIds = [];
  selectedIds.forEach((id) => {
    const s = strokes.find((item) => item.id === id);
    if (s) {
      moveSnapshot.set(id, JSON.parse(JSON.stringify(s.points)));
      lockIds.push(String(id));
    }
  });
  captureActiveTransformOrigin(lockIds);
  if (lockIds.length) {
    realtimeSyncAdapter?.onObjectLock?.(currentPageId, lockIds, activeDragId);
  }
  if (e.target && typeof e.target.setPointerCapture === 'function') {
    try { e.target.setPointerCapture(e.pointerId); } catch (_) {}
  }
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
  const blocked = Array.from(selectedIds).map((id) => isObjectLockedByOther(id)).find(Boolean);
  if (blocked) {
    e.stopPropagation();
    e.preventDefault();
    notifyLockedByOther(blocked);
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
  activeDragId = `drag_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  activeDragSeq = 0;
  lastTransformEmitAt = 0;
  selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
  resizeStartWorldBounds = getSelectionWorldBounds();
  resizeSnapshot = new Map();
  const lockIds = [];
  selectedIds.forEach((id) => {
    const s = strokes.find((item) => item.id === id);
    if (s && s.points) {
      resizeSnapshot.set(id, {
        points: JSON.parse(JSON.stringify(s.points)),
        fontSize: s.fontSize || 20,
        width: s.width || 190,
        height: s.height || 130,
        stampScale: s.stampScale || 1.0,
      });
      lockIds.push(String(id));
    }
  });
  captureActiveTransformOrigin(lockIds);
  if (lockIds.length) {
    realtimeSyncAdapter?.onObjectLock?.(currentPageId, lockIds, activeDragId);
  }
  try {
    e.target?.setPointerCapture?.(e.pointerId);
  } catch (_) {}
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
    if (!stroke || !snapshot) return;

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
      if (origP.p !== undefined) pt.p = origP.p;
      if (stroke.space && origP.rx !== undefined) {
        pt.rx = (nextX - stroke.space.left) / Math.max(stroke.space.width, 1);
        pt.ry = (nextY - stroke.space.top) / Math.max(stroke.space.height, 1);
      }
      return pt;
    });
    if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(stroke);
  });

  dirty = true;
  scheduleRedraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();

  syncSelectedTransform();
}

function onRotatePointerDown(e) {
  if (isReadOnly) return;
  const blocked = Array.from(selectedIds).map((id) => isObjectLockedByOther(id)).find(Boolean);
  if (blocked) {
    e.stopPropagation();
    e.preventDefault();
    notifyLockedByOther(blocked);
    return;
  }
  e.stopPropagation();
  e.preventDefault();
  interactionMode = 'rotate';
  isPointerDown = true;
  moveSnapshot = null;
  resizeSnapshot = null;
  activeDragId = `drag_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  activeDragSeq = 0;
  lastTransformEmitAt = 0;
  const box = getSelectionScreenBox();
  const worldBox = getSelectionWorldBounds();
  if (!box || !worldBox) return;

  rotateCenter = { x: worldBox.cx, y: worldBox.cy };
  const screenCenter = worldToScreen(rotateCenter.x, rotateCenter.y);
  rotateStartAngle = Math.atan2(e.clientY - screenCenter.y, e.clientX - screenCenter.x);
  selectionHistoryBefore = getLiveSelectedStrokes().map(cloneBoardHistoryStroke);
  rotateSnapshot = new Map();
  const lockIds = [];
  selectedIds.forEach((id) => {
    const stroke = strokes.find((item) => item.id === id);
    if (stroke?.points) {
      rotateSnapshot.set(id, {
        points: JSON.parse(JSON.stringify(stroke.points)),
        rotation: stroke.rotation || 0,
      });
      lockIds.push(String(id));
    }
  });
  captureActiveTransformOrigin(lockIds);
  if (lockIds.length) {
    realtimeSyncAdapter?.onObjectLock?.(currentPageId, lockIds, activeDragId);
  }
  try {
    e.target?.setPointerCapture?.(e.pointerId);
  } catch (_) {}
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
    if (s.brush === 'airbrush') {
      s._cacheCanvas = null;
    }
    if (typeof invalidateStrokeBbox === 'function') invalidateStrokeBbox(s);
  });

  dirty = true;
  scheduleRedraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();

  syncSelectedTransform();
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
      if (s.shape === 'brackets') {
        if (direction === 'h') s.flipH = !s.flipH;
        else s.flipV = !s.flipV;
      }
      if (s.brush === 'airbrush') s._cacheCanvas = null;
    });
    return currentSelection;
  });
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
      const origin = canvasOrigin();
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
      scheduleSave();
      realtimeSyncAdapter?.onStrokeCommit?.(newImgStroke);
    };
    img.src = ev.target.result;
  };
  reader.readAsDataURL(file);
}

function insertPdfPlaceholder(file) {
  if (isReadOnly) return;
  const space = getActiveTaskContentRect();
  const origin = canvasOrigin();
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
  clipboardObjects = strokes
    .filter((s) => selectedIds.has(s.id))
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
    const origin = canvasOrigin();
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
  clipboardObjects.forEach((orig) => {
    const clone = JSON.parse(JSON.stringify(orig));
    clone.id = generateId(clone.type || 'obj');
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
    clone.page_id = currentPageId;
    strokes.push(clone);
    newSelected.add(clone.id);
    pastedObjects.push(clone);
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
  if (selectedIds.size === 0) return;
  const deletedIds = Array.from(selectedIds).filter((id) => {
    const s = strokes.find((item) => item.id === id);
    return canDeleteStroke(s);
  });
  if (deletedIds.length === 0) return;
  const delSet = new Set(deletedIds);
  const deletedStrokes = strokes.filter((stroke) => delSet.has(stroke.id));
  const broadcastIds = deletedIds.filter((id) => {
    const s = strokes.find((item) => item.id === id);
    return s && (s.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
  });
  recordBoardHistoryMutation(deletedStrokes, []);
  rememberDeletedStrokeIds(deletedIds);
  strokes = strokes.filter((s) => !delSet.has(s.id));
  getActivePage().strokes = strokes;
  deletedIds.forEach((id) => selectedIds.delete(id));
  dirty = true;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  scheduleSave();
  if (broadcastIds.length > 0) {
    realtimeSyncAdapter?.onStrokesDelete?.(broadcastIds);
  }
}

function deleteSingleStroke(id) {
  if (isReadOnly) return;
  const s = strokes.find((item) => item.id === id);
  if (!canDeleteStroke(s)) return;
  recordBoardHistoryMutation([s], []);
  rememberDeletedStrokeIds([id]);
  const wasTeacherDraft = (s.layer === 'teacher' && !isReviewMode);
  strokes = strokes.filter((item) => item.id !== id);
  getActivePage().strokes = strokes;
  selectedIds.delete(id);
  dirty = true;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  scheduleSave();
  if (!wasTeacherDraft) {
    realtimeSyncAdapter?.onStrokesDelete?.([id]);
  }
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
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  scheduleSave();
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

