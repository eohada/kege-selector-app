  // 2. УПРАВЛЕНИЕ РЕЖИМАМИ (Хаб Змейки <-> Glass OS Арена)
  // ----------------------------------------------------------------------
  function switchTrainerMode(mode) {
    const catalogView = document.getElementById('trainer-catalog-view');
    const arenaView = document.getElementById('trainer-arena-view');
    const topHeaderBar = document.getElementById('top-header-bar');
    const btnCatalog = document.getElementById('mode-catalog');
    const btnArena = document.getElementById('mode-arena');

    if (mode === 'catalog') {
      catalogView.classList.remove('hidden');
      arenaView.classList.add('hidden');
      if (topHeaderBar) topHeaderBar.classList.remove('hidden');
      if (btnCatalog) {
        btnCatalog.classList.add('active', 'text-indigo-700');
        btnCatalog.classList.remove('text-slate-500');
      }
      if (btnArena) {
        btnArena.classList.remove('active', 'text-indigo-700');
        btnArena.classList.add('text-slate-500');
      }
    } else {
      catalogView.classList.add('hidden');
      arenaView.classList.remove('hidden');
      if (topHeaderBar) topHeaderBar.classList.add('hidden');
      if (btnArena) {
        btnArena.classList.add('active', 'text-indigo-700');
        btnArena.classList.remove('text-slate-500');
      }
      if (btnCatalog) {
        btnCatalog.classList.remove('active', 'text-indigo-700');
        btnCatalog.classList.add('text-slate-500');
      }
    }
  }

  window.openArchivedFilesModal = function() {
    const modal = document.getElementById('hw-archived-files-modal');
    if (!modal) return;
    const listEl = document.getElementById('hw-archived-files-list');
    const viewer = document.getElementById('hw-archived-file-viewer');
    const nameLabel = document.getElementById('hw-archived-file-name');
    const files = window.currentArchivedFiles || (trainerOsConfig && trainerOsConfig.homework_workspace && trainerOsConfig.homework_workspace.archived_files) || {};
    if (listEl) listEl.innerHTML = '';
    const fileNames = Object.keys(files);
    if (!fileNames.length) {
      if (listEl) listEl.innerHTML = '<span class="text-xs text-slate-400 p-2">Архив пуст</span>';
      if (viewer) viewer.value = '';
      if (nameLabel) nameLabel.textContent = 'Нет файлов';
    } else {
      fileNames.forEach((fname, idx) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-mono font-medium hover:bg-slate-200/70 transition-colors flex items-center gap-1.5 cursor-pointer truncate ' + (idx === 0 ? 'bg-indigo-50 text-indigo-700 font-bold' : 'text-slate-700');
        btn.innerHTML = `<i class="ph-bold ph-file-text"></i> <span class="truncate">${fname}</span>`;
        btn.onclick = () => {
          if (listEl) listEl.querySelectorAll('button').forEach(b => {
            b.className = 'w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-mono font-medium hover:bg-slate-200/70 transition-colors flex items-center gap-1.5 cursor-pointer truncate text-slate-700';
          });
          btn.className = 'w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-mono font-bold bg-indigo-50 text-indigo-700 flex items-center gap-1.5 cursor-pointer truncate';
          if (viewer) viewer.value = files[fname] || '';
          if (nameLabel) nameLabel.textContent = fname;
        };
        if (listEl) listEl.appendChild(btn);
      });
      if (viewer) viewer.value = files[fileNames[0]] || '';
      if (nameLabel) nameLabel.textContent = fileNames[0];
    }
    modal.classList.remove('hidden');
  };

  window.closeArchivedFilesModal = function() {
    const modal = document.getElementById('hw-archived-files-modal');
    if (modal) modal.classList.add('hidden');
  };

  window.copyArchivedFileContent = function() {
    const viewer = document.getElementById('hw-archived-file-viewer');
    const label = document.getElementById('hw-archived-copy-label');
    if (!viewer || !viewer.value) return;
    navigator.clipboard.writeText(viewer.value).then(() => {
      if (label) {
        label.textContent = 'Скопировано!';
        setTimeout(() => { label.textContent = 'Копировать'; }, 2000);
      }
    });
  };

  // ----------------------------------------------------------------------
  // 3. HARDWARE ACCELERATED OS WINDOW MANAGER (60 FPS Smooth Drag, Resize & Z-Elevation)
  // ----------------------------------------------------------------------
  function isPrivateWindow(windowId) {
    return ['teacher-task-bank-window', 'teacher-notes-window', 'lesson-info-window', 'homework-window'].includes(windowId);
  }

  function canUserInteractWindow(windowId) {
    if (!trainerOsConfig.room_mode) return true;
    if (trainerOsConfig.homework_mode) return true;
    if (['chat-window', 'video-window', 'tracer-window'].includes(windowId)) return true;
    if (windowId === 'lesson-info-window') return true;
    const isTeacher = Boolean(trainerOsConfig.is_studio_teacher);
    if (isPrivateWindow(windowId)) {
      return isTeacher;
    }
    // A student may open their own filtered task window locally; it does not
    // change the teacher-controlled shared window or reveal server-hidden answers.
    if (!isTeacher && windowId === 'task-window') return true;
    const ctrl = window.boostudyLessonControl?.getControl?.() || {};
    const mode = ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : 'teacher');
    if (mode === 'independent') return true;
    if (mode === 'both') return true;
    if (mode === 'teacher') return isTeacher;
    if (mode === 'student') return !isTeacher;
    return isTeacher;
  }

  function shouldSyncWindowAction(windowId) {
    if (!trainerOsConfig.room_mode) return false;
    if (trainerOsConfig.homework_mode) return false;
    if (isPrivateWindow(windowId)) return false;
    if (['chat-window', 'video-window', 'review-grade-window', 'homework-answer-window', 'homework-files-window'].includes(windowId)) return false;
    const ctrl = window.boostudyLessonControl?.getControl?.() || {};
    const mode = ctrl.windows_mode || (ctrl.windows_sync === false ? 'independent' : 'teacher');
    const isTeacher = Boolean(trainerOsConfig.is_studio_teacher);
    if (mode === 'independent') return false;
    if (mode === 'both') return true;
    if (mode === 'teacher') return isTeacher;
    if (mode === 'student') return !isTeacher;
    return false;
  }

  class RemoteWindowMotionRenderer {
    constructor() {
      this.sessions = new Map();
    }

    handlePacket(payload) {
      if (!payload || !payload.window_id) return;
      const windowId = payload.window_id;
      const win = document.getElementById(windowId);
      if (!win || win.classList.contains('hidden') || win.dataset.isMinimized === 'true') {
        this.cancel(windowId);
        return;
      }

      const dragId = payload.drag_id || 'legacy';
      const seq = typeof payload.seq === 'number' ? payload.seq : 0;
      const phase = payload.phase || (payload.transient ? 'move' : 'commit');
      const now = performance.now();

      let session = this.sessions.get(windowId);

      // Protection 1: Stale move packet arriving after final commit
      if (session && session.committedDragId === dragId && phase === 'move') {
        return;
      }

      // Protection 2: Out of order or duplicate sequence
      if (session && session.dragId === dragId && seq > 0 && seq <= session.lastSeq) {
        return;
      }

      const targetLeft = Number(payload.left);
      const targetTop = Number(payload.top);
      const hasLeft = Number.isFinite(targetLeft);
      const hasTop = Number.isFinite(targetTop);
      const hasWidth = payload.width !== undefined && Number.isFinite(Number(payload.width)) && Number(payload.width) > 0;
      const hasHeight = payload.height !== undefined && Number.isFinite(Number(payload.height)) && Number(payload.height) > 0;
      if (!hasLeft && !hasTop && !hasWidth && !hasHeight) return;

      if (phase === 'commit') {
        this.finish(
          windowId,
          hasLeft ? targetLeft : (win.offsetLeft || 10),
          hasTop ? targetTop : (win.offsetTop || 10),
          dragId,
          hasWidth ? Number(payload.width) : undefined,
          hasHeight ? Number(payload.height) : undefined,
        );
        return;
      }

      // Transient move or resize phase
      if (!session || session.dragId !== dragId) {
        win.classList.remove(
          'left-16', 'right-8', 'bottom-24', 'left-[610px]', 'top-8', 'top-12', 'top-16', 'top-20',
          'left-1/3', 'left-1/4', 'left-1/2', '-translate-x-1/2', '-translate-y-1/2', 'left-[52vw]', 'top-24'
        );
        win.style.position = 'absolute';
        win.style.transition = 'none';
        win.style.right = 'auto';
        win.style.bottom = 'auto';

        const parent = win.parentElement || document.body;
        const parentRect = parent.getBoundingClientRect();
        const rect = win.getBoundingClientRect();
        const startLeft = rect.left - parentRect.left;
        const startTop = rect.top - parentRect.top;
        const startWidth = rect.width || win.offsetWidth || 320;
        const startHeight = rect.height || win.offsetHeight || 220;
        const parentWidth = parent.clientWidth || window.innerWidth;
        const parentHeight = parent.clientHeight || window.innerHeight;
        const maxLeft = Math.max(10, parentWidth - (hasWidth ? Number(payload.width) : startWidth) - 10);
        const maxTop = Math.max(10, parentHeight - (hasHeight ? Number(payload.height) : startHeight) - 10);

        session = {
          dragId,
          committedDragId: null,
          lastSeq: seq,
          currentX: startLeft,
          currentY: startTop,
          currentW: startWidth,
          currentH: startHeight,
          targetX: hasLeft ? Math.max(10, Math.min(maxLeft, targetLeft)) : startLeft,
          targetY: hasTop ? Math.max(10, Math.min(maxTop, targetTop)) : startTop,
          targetW: hasWidth ? Math.max(240, Math.min(parentWidth - 20, Number(payload.width))) : startWidth,
          targetH: hasHeight ? Math.max(140, Math.min(parentHeight - 40, Number(payload.height))) : startHeight,
          hasSize: hasWidth || hasHeight,
          maxLeft,
          maxTop,
          parentWidth,
          parentHeight,
          lastPacketTime: now,
          lastFrameTime: now,
          lastScrollSyncAt: 0,
          rafId: null,
        };
        this.sessions.set(windowId, session);
      } else {
        session.lastSeq = Math.max(session.lastSeq, seq);
        if (hasWidth) session.targetW = Math.max(240, Math.min(session.parentWidth - 20, Number(payload.width)));
        if (hasHeight) session.targetH = Math.max(140, Math.min(session.parentHeight - 40, Number(payload.height)));
        if (hasWidth || hasHeight) session.hasSize = true;
        session.maxLeft = Math.max(10, session.parentWidth - (session.targetW || 300) - 10);
        session.maxTop = Math.max(10, session.parentHeight - (session.targetH || 200) - 10);
        if (hasLeft) session.targetX = Math.max(10, Math.min(session.maxLeft, targetLeft));
        if (hasTop) session.targetY = Math.max(10, Math.min(session.maxTop, targetTop));
        session.lastPacketTime = now;
      }

      if (!session.rafId) {
        this._startRaf(windowId, win);
      }
    }

    _startRaf(windowId, win) {
      const session = this.sessions.get(windowId);
      if (!session) return;
      session.lastFrameTime = performance.now();

      const tick = (now) => {
        const s = this.sessions.get(windowId);
        if (!s || !win || !win.isConnected) {
          if (s) s.rafId = null;
          return;
        }

        const dt = Math.min(0.05, Math.max(0.001, (now - s.lastFrameTime) / 1000));
        s.lastFrameTime = now;

        const dx = s.targetX - s.currentX;
        const dy = s.targetY - s.currentY;
        const dw = s.hasSize ? (s.targetW - s.currentW) : 0;
        const dh = s.hasSize ? (s.targetH - s.currentH) : 0;
        const dist = Math.max(Math.hypot(dx, dy), Math.hypot(dw, dh));

        if (dist < 0.35) {
          s.currentX = s.targetX;
          s.currentY = s.targetY;
          s.currentW = s.targetW;
          s.currentH = s.targetH;
          win.style.setProperty('left', Math.round(s.currentX) + 'px', 'important');
          win.style.setProperty('top', Math.round(s.currentY) + 'px', 'important');
          if (s.hasSize) {
            win.style.setProperty('width', Math.round(s.currentW) + 'px', 'important');
            win.style.setProperty('height', Math.round(s.currentH) + 'px', 'important');
            if (typeof syncCodeEditorScroll === 'function') syncCodeEditorScroll();
          }
          s.rafId = null;
          return;
        }

        // Time-based exponential decay invariant across 60, 144, 165 Hz
        const silence = now - s.lastPacketTime;
        const lambda = silence > 90 ? 32 : 18;
        const alpha = 1 - Math.exp(-lambda * dt);

        s.currentX += dx * alpha;
        s.currentY += dy * alpha;
        win.style.setProperty('left', (Math.round(s.currentX * 10) / 10) + 'px', 'important');
        win.style.setProperty('top', (Math.round(s.currentY * 10) / 10) + 'px', 'important');
        if (s.hasSize) {
          s.currentW += dw * alpha;
          s.currentH += dh * alpha;
          win.style.setProperty('width', (Math.round(s.currentW * 10) / 10) + 'px', 'important');
          win.style.setProperty('height', (Math.round(s.currentH * 10) / 10) + 'px', 'important');
          if (now - s.lastScrollSyncAt >= 100) {
            s.lastScrollSyncAt = now;
            if (typeof syncCodeEditorScroll === 'function') syncCodeEditorScroll();
          }
        }

        s.rafId = requestAnimationFrame(tick);
      };

      session.rafId = requestAnimationFrame(tick);
    }

    finish(windowId, finalLeft, finalTop, dragId, finalWidth, finalHeight) {
      const session = this.sessions.get(windowId);
      if (session) {
        if (session.rafId) {
          cancelAnimationFrame(session.rafId);
          session.rafId = null;
        }
        session.committedDragId = dragId;
        session.currentX = finalLeft;
        session.currentY = finalTop;
        if (Number.isFinite(finalWidth)) session.currentW = finalWidth;
        if (Number.isFinite(finalHeight)) session.currentH = finalHeight;
      }
      const win = document.getElementById(windowId);
      if (win) {
        win.style.setProperty('left', Math.round(finalLeft) + 'px', 'important');
        win.style.setProperty('top', Math.round(finalTop) + 'px', 'important');
        if (Number.isFinite(finalWidth)) win.style.setProperty('width', Math.round(finalWidth) + 'px', 'important');
        if (Number.isFinite(finalHeight)) win.style.setProperty('height', Math.round(finalHeight) + 'px', 'important');
      }
    }

    cancel(windowId) {
      const session = this.sessions.get(windowId);
      if (session && session.rafId) {
        cancelAnimationFrame(session.rafId);
        session.rafId = null;
      }
      this.sessions.delete(windowId);
    }
  }

  const remoteWindowMotionRenderer = new RemoteWindowMotionRenderer();
  window.remoteWindowMotionRenderer = remoteWindowMotionRenderer;

  const PAGE_SCOPED_WINDOWS = new Set([
    'code-window', 'notes-window', 'tracer-window', 'terminal-window', 'theory-window', 'files-window'
  ]);
  const ROOM_SCOPED_WINDOWS = new Set([
    'task-window', 'lesson-info-window', 'teacher-notes-window', 'teacher-task-bank-window', 'chat-window', 'video-window'
  ]);
  const WINDOW_GEOMETRY_STYLE_PROPERTIES = [
    'position', 'left', 'top', 'right', 'bottom', 'inset', 'width', 'height',
    'min-width', 'min-height', 'max-width', 'max-height', 'transform'
  ];

  class OSWindowManager {
    constructor() {
      this.globalZIndex = 50;
      this.registeredWindows = new Map();
      this.initialWindowGeometry = new WeakMap();
      this.storageKey = trainerOsConfig.sandbox_mode
        ? `boostudy_sandbox_os_windows_v1_${trainerOsConfig.sandbox_workspace_id}_${trainerOsConfig.viewer_id}`
        : trainerOsConfig.room_mode
        ? (trainerOsConfig.homework_mode
          ? `boostudy_homework_os_windows_v1_${trainerOsConfig.homework_workspace.assignment_task_id}_${trainerOsConfig.viewer_id}`
          : `boostudy_lesson_os_windows_v7_${trainerOsConfig.lesson_id}_${trainerOsConfig.viewer_id}`)
        : null;
    }

    isSandboxCompactViewport() {
      return Boolean(
        trainerOsConfig.sandbox_mode &&
        window.matchMedia?.('(max-width: 1199px), (max-height: 780px)').matches
      );
    }

    rememberInitialWindowGeometry(windowEl) {
      if (!windowEl || this.initialWindowGeometry.has(windowEl)) return;
      const geometry = {};
      WINDOW_GEOMETRY_STYLE_PROPERTIES.forEach((property) => {
        geometry[property] = {
          value: windowEl.style.getPropertyValue(property),
          priority: windowEl.style.getPropertyPriority(property),
        };
      });
      this.initialWindowGeometry.set(windowEl, geometry);
    }

    resetWindowGeometry(windowEl) {
      const geometry = this.initialWindowGeometry.get(windowEl);
      if (!windowEl || !geometry) return;
      WINDOW_GEOMETRY_STYLE_PROPERTIES.forEach((property) => {
        const original = geometry[property];
        if (original?.value) windowEl.style.setProperty(property, original.value, original.priority);
        else windowEl.style.removeProperty(property);
      });
    }

    getStorageKeyForWindow(windowId, pageId = null) {
      if (trainerOsConfig.homework_mode) {
        return `boostudy_homework_os_windows_v1_${trainerOsConfig.homework_workspace.assignment_task_id}_${trainerOsConfig.viewer_id}`;
      }
      if (trainerOsConfig.sandbox_mode) {
        if (PAGE_SCOPED_WINDOWS.has(windowId)) {
          const activePid = pageId || window.whiteboardState?.currentPageId || window.BooCanvasOverlay?.getActivePageId?.() || trainerOsConfig.sandbox_initial_page_id || 'page_1';
          return `boostudy_sandbox_os_page_windows_v1_${trainerOsConfig.sandbox_workspace_id}_${trainerOsConfig.viewer_id}_${activePid}`;
        }
        return `boostudy_sandbox_os_windows_v1_${trainerOsConfig.sandbox_workspace_id}_${trainerOsConfig.viewer_id}`;
      }
      if (trainerOsConfig.room_mode) {
        if (PAGE_SCOPED_WINDOWS.has(windowId)) {
          const activePid = pageId || window.activeLessonPageId || (typeof window.BooCanvasOverlay !== 'undefined' ? window.BooCanvasOverlay?.getActivePageId?.() : null) || (typeof state !== 'undefined' ? state?.currentPageId : null) || 'page_1';
          return `boostudy_lesson_os_page_windows_${trainerOsConfig.lesson_id}_${trainerOsConfig.viewer_id}_${activePid}`;
        }
        return `boostudy_lesson_os_windows_v7_${trainerOsConfig.lesson_id}_${trainerOsConfig.viewer_id}`;
      }
      return null;
    }

    savedLayouts(windowId = null, pageId = null) {
      const key = windowId ? this.getStorageKeyForWindow(windowId, pageId) : this.storageKey;
      if (!key) return {};
      try { return JSON.parse(localStorage.getItem(key) || '{}') || {}; }
      catch (error) { return {}; }
    }

    safeStorageSet(key, value) {
      if (!key) return;
      try {
        localStorage.setItem(key, value);
      } catch (err) {
        if (err && (err.name === 'QuotaExceededError' || err.code === 22)) {
          try {
            const keysToRemove = [];
            for (let i = 0; i < localStorage.length; i++) {
              const k = localStorage.key(i);
              if (k && (k.startsWith('canvas_') || k.startsWith('boostudy_canvas_')) && k !== key) {
                keysToRemove.push(k);
              }
            }
            keysToRemove.forEach((k) => localStorage.removeItem(k));
            localStorage.setItem(key, value);
          } catch (_) {}
        }
      }
    }

    saveWindowLayout(windowEl, options = {}) {
      if (!windowEl || windowEl.id === 'canvas-window') return;
      const key = this.getStorageKeyForWindow(windowEl.id);
      if (!key) return;
      const parentRect = windowEl.parentElement.getBoundingClientRect();
      const rect = windowEl.getBoundingClientRect();
      const layouts = this.savedLayouts(windowEl.id);
      const compact = window.innerWidth < 1200;
      const entry = { ...(layouts[windowEl.id] || {}) };
      const geometry = {
        left: Math.round(rect.left - parentRect.left),
        top: Math.round(rect.top - parentRect.top),
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      };
      layouts[windowEl.id] = compact ? { ...entry, compact: { ...(entry.compact || {}), ...geometry } } : { ...entry, ...geometry };
      this.safeStorageSet(key, JSON.stringify(layouts));

      if (options && options.broadcast !== false) {
        if (shouldSyncWindowAction(windowEl.id)) {
          const ctrl = window.boostudyLessonControl?.getControl?.() || {};
          const allowed = Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : [
            'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
          ];
          if (windowEl.id === 'tracer-window' || (ctrl.window_positions_sync !== false && allowed.includes(windowEl.id))) {
            const pw = Math.max(1, parentRect.width || parent.clientWidth || window.innerWidth);
            const ph = Math.max(1, parentRect.height || parent.clientHeight || window.innerHeight);
            const clamp01 = (v) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
            window.boostudyLessonControl?.sendUi?.({
              kind: 'window_layout',
              window_id: windowEl.id,
              ...geometry,
              rx: clamp01(geometry.left / pw),
              ry: clamp01(geometry.top / ph),
              rw: clamp01(geometry.width / pw),
              rh: clamp01(geometry.height / ph),
              is_maximized: windowEl.dataset.isMaximized === 'true',
              phase: 'commit',
            });
          }
        }
      }
    }

    saveWindowVisibility(windowEl, open) {
      if (!windowEl || windowEl.id === 'canvas-window') return;
      const roomVisibilityKey = (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && this.storageKey)
        ? this.storageKey
        : null;
      const key = roomVisibilityKey || this.getStorageKeyForWindow(windowEl.id);
      if (!key) return;
      const field = window.innerWidth < 1200 ? 'open_compact' : 'open';
      try {
        const raw = this.safeStorageGet(key);
        const layouts = raw ? JSON.parse(raw) : {};
        layouts[windowEl.id] = { ...(layouts[windowEl.id] || {}), [field]: Boolean(open) };
        this.safeStorageSet(key, JSON.stringify(layouts));
      } catch (_) {}
      // Also mirror closed/open state to page key when closing so legacy page-scoped entries cannot resurrect it.
      if (roomVisibilityKey) {
        const pageKey = this.getStorageKeyForWindow(windowEl.id);
        if (pageKey && pageKey !== roomVisibilityKey) {
          try {
            const pRaw = this.safeStorageGet(pageKey);
            const pLayouts = pRaw ? JSON.parse(pRaw) : {};
            if (pLayouts[windowEl.id]) {
              pLayouts[windowEl.id] = { ...pLayouts[windowEl.id], [field]: Boolean(open) };
              this.safeStorageSet(pageKey, JSON.stringify(pLayouts));
            }
          } catch (_) {}
        }
      }
    }

    restoreWindowVisibility(pageId = null) {
      const compact = window.innerWidth < 1200;
      const roomLayouts = (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && this.storageKey)
        ? this.savedLayouts()
        : null;
      for (const [id, { windowEl }] of this.registeredWindows) {
        const layouts = this.savedLayouts(id, pageId);
        const saved = (roomLayouts && roomLayouts[id] && typeof (compact ? roomLayouts[id].open_compact : roomLayouts[id].open) === 'boolean')
          ? roomLayouts[id]
          : layouts[id];
        let defaultOpen = false;
        if (trainerOsConfig.homework_mode) {
          defaultOpen = (id === 'code-window' || id === 'homework-answer-window' || (!compact && id === 'task-window') || (trainerOsConfig.review_mode && id === 'review-grade-window'));
        } else if (trainerOsConfig.sandbox_mode) {
          defaultOpen = false;
        } else if (trainerOsConfig.room_mode) {
          defaultOpen = false;
        } else {
          defaultOpen = (id === 'code-window' || (!compact && id === 'task-window'));
        }
        const savedOpen = compact ? saved?.open_compact : saved?.open;
        let open;
        if (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && roomLayouts) {
          const roomSaved = roomLayouts[id];
          const roomSavedOpen = compact ? roomSaved?.open_compact : roomSaved?.open;
          open = typeof roomSavedOpen === 'boolean' ? roomSavedOpen : false;
        } else {
          open = typeof savedOpen === 'boolean' ? savedOpen : defaultOpen;
        }
        windowEl.classList.toggle('hidden', !open);
        windowEl.style.display = open ? 'flex' : 'none';
        windowEl.style.opacity = open ? '1' : '0';
        windowEl.style.pointerEvents = open ? 'auto' : 'none';
        windowEl.dataset.isMinimized = String(!open);
        if (open) this.ensureRoomWindowAccessible(windowEl);
      }
    }

    restorePageWindows(pageId) {
      if ((!trainerOsConfig.room_mode && !trainerOsConfig.sandbox_mode) || !pageId) return;
      const compact = window.innerWidth < 1200;
      for (const [id, { windowEl }] of this.registeredWindows) {
        if (id === 'video-window') continue;
        if (!PAGE_SCOPED_WINDOWS.has(id)) continue;
        const layouts = this.savedLayouts(id, pageId);
        const saved = layouts[id];
        const isCurrentlyOpen = !windowEl.classList.contains('hidden') && windowEl.style.display !== 'none';
        let open;
        if (trainerOsConfig.room_mode && id === 'code-window') {
          // Keep current code window visibility across page switches so switching/creating pages never auto-opens it.
          open = isCurrentlyOpen;
        } else {
          const defaultOpen = false;
          const savedOpen = compact ? saved?.open_compact : saved?.open;
          open = typeof savedOpen === 'boolean' ? savedOpen : defaultOpen;
        }
        windowEl.classList.toggle('hidden', !open);
        windowEl.style.display = open ? 'flex' : 'none';
        windowEl.style.opacity = open ? '1' : '0';
        windowEl.style.pointerEvents = open ? 'auto' : 'none';
        windowEl.dataset.isMinimized = String(!open);
        if (saved && (saved.left !== undefined || saved.width !== undefined)) {
          this.restoreWindowLayout(windowEl, pageId);
        }
        if (open) this.ensureRoomWindowAccessible(windowEl);
      }
    }

    savePageWindows(pageId) {
      if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
      if ((!trainerOsConfig.room_mode && !trainerOsConfig.sandbox_mode) || !pageId) return;
      for (const [id, { windowEl }] of this.registeredWindows) {
        if (!PAGE_SCOPED_WINDOWS.has(id)) continue;
        const key = this.getStorageKeyForWindow(id, pageId);
        if (!key) continue;
        const parentRect = windowEl.parentElement.getBoundingClientRect();
        const rect = windowEl.getBoundingClientRect();
        const layouts = this.savedLayouts(id, pageId);
        const compact = window.innerWidth < 1200;
        const entry = { ...(layouts[id] || {}) };
        const geometry = {
          left: Math.round(rect.left - parentRect.left),
          top: Math.round(rect.top - parentRect.top),
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        };
        const open = !windowEl.classList.contains('hidden') && windowEl.style.display !== 'none';
        const field = compact ? 'open_compact' : 'open';
        layouts[id] = compact
          ? { ...entry, compact: { ...(entry.compact || {}), ...geometry }, [field]: open }
          : { ...entry, ...geometry, [field]: open };
        this.safeStorageSet(key, JSON.stringify(layouts));
      }
    }

    restoreWindowLayout(windowEl, pageId = null) {
      if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
      const entry = this.savedLayouts(windowEl.id, pageId)[windowEl.id];
      const saved = window.innerWidth < 1200 ? entry?.compact : entry;
      if (!saved || !Number.isFinite(Number(saved.width)) || !Number.isFinite(Number(saved.height)) || windowEl.id === 'canvas-window') return;
      const parent = windowEl.parentElement;
      const { minWidth, minHeight } = this.getWindowMinSizes(windowEl.id, parent ? parent.clientWidth : 1024, parent ? parent.clientHeight : 768);
      const maxWidth = Math.max(minWidth, (parent ? parent.clientWidth : 1024) - 20);
      const width = Math.min(maxWidth, Math.max(minWidth, Number(saved.width) || windowEl.offsetWidth));
      windowEl.style.setProperty('width', `${width}px`, 'important');
      const left = Math.max(10, Math.min((parent ? parent.clientWidth : 1024) - width - 10, Number(saved.left) || 10));
      windowEl.style.setProperty('left', `${left}px`, 'important');
      const topLimit = this.getRoomWindowTopLimit(parent, windowEl, left);
      const maxHeight = Math.max(minHeight, (parent ? parent.clientHeight : 768) - topLimit - 10);
      const height = Math.min(maxHeight, Math.max(minHeight, Number(saved.height) || windowEl.offsetHeight));
      windowEl.style.setProperty('height', `${height}px`, 'important');
      windowEl.style.setProperty('top', `${this.clampRoomWindowTop(windowEl, parent, Number(saved.top) || 10, left)}px`, 'important');
      windowEl.style.setProperty('right', 'auto', 'important');
      windowEl.style.setProperty('bottom', 'auto', 'important');
    }

    getRoomWindowTopLimit(parentEl, windowEl = null, candidateLeft = null) {
      if ((!trainerOsConfig.room_mode && !trainerOsConfig.sandbox_mode) || !parentEl) return 10;

      const parentRect = parentEl.getBoundingClientRect();
      const currentLeft = windowEl
        ? (Number.isFinite(candidateLeft) ? candidateLeft : windowEl.getBoundingClientRect().left - parentRect.left)
        : 0;
      const windowLeft = parentRect.left + currentLeft;
      const windowRight = windowLeft + (windowEl?.offsetWidth || parentEl.clientWidth);
      let topLimit = 10;
      const obstacles = trainerOsConfig.sandbox_mode
        ? ['.lesson-os-system-bar', '#board-command-bar']
        : ['.homework-os-task-tabs', '.lesson-os-system-bar', '#board-tool-rail', '#board-command-bar > .board-command-group:first-child'];
      for (const selector of obstacles) {
        const obstacle = document.querySelector(selector);
        if (!obstacle || getComputedStyle(obstacle).display === 'none') continue;
        const rect = obstacle.getBoundingClientRect();
        if (rect.bottom > parentRect.top && rect.top < parentRect.bottom &&
            rect.right > windowLeft && rect.left < windowRight) {
          topLimit = Math.max(topLimit, Math.ceil(rect.bottom - parentRect.top + 10));
        }
      }
      return topLimit;
    }

    clampRoomWindowTop(windowEl, parentEl, top, candidateLeft = null) {
      const topLimit = this.getRoomWindowTopLimit(parentEl, windowEl, candidateLeft);
      let maxTop = Math.max(topLimit, parentEl.clientHeight - windowEl.offsetHeight - 10);
      const pagesBar = trainerOsConfig.room_mode
        ? document.querySelector('#trainer-arena-view .boo-canvas-pages-bar')
        : null;
      if (pagesBar && pagesBar.getClientRects().length && windowEl?.dataset.isMaximized !== 'true') {
        const parentRect = parentEl.getBoundingClientRect();
        const barRect = pagesBar.getBoundingClientRect();
        const left = parentRect.left + (Number.isFinite(candidateLeft)
          ? candidateLeft : windowEl.getBoundingClientRect().left - parentRect.left);
        const right = left + windowEl.offsetWidth;
        if (right > barRect.left - 10 && left < barRect.right + 10) {
          const aboveBar = Math.floor(barRect.top - parentRect.top - windowEl.offsetHeight - 10);
          if (aboveBar >= topLimit) maxTop = Math.min(maxTop, aboveBar);
        }
      }
      return Math.min(maxTop, Math.max(topLimit, top));
    }

    getWindowMinSizes(windowId, parentWidth, parentHeight) {
      const pW = parentWidth || 1024;
      const pH = parentHeight || 768;
      const minMap = {
        'code-window': { minWidth: 440, minHeight: 280 },
        'task-window': {
          minWidth: 380,
          minHeight: document.getElementById('task-window')?.classList.contains('teacher-task-window')
            ? 420 : (window.innerWidth > 700 ? 460 : 240),
        },
        'homework-window': { minWidth: 380, minHeight: 240 },
        'homework-answer-window': { minWidth: 460, minHeight: 320 },
        'homework-files-window': { minWidth: 320, minHeight: 200 },
        'review-grade-window': { minWidth: 440, minHeight: 340 },
        'terminal-window': { minWidth: 360, minHeight: 300 },
        'tracer-window': { minWidth: 340, minHeight: 200 },
        'notes-window': { minWidth: 300, minHeight: 180 },
        'teacher-notes-window': { minWidth: 300, minHeight: 180 },
        'theory-window': { minWidth: 600, minHeight: 460 },
        'files-window': { minWidth: 320, minHeight: 200 },
        'teacher-task-bank-window': { minWidth: 360, minHeight: 240 },
        'lesson-info-window': { minWidth: 320, minHeight: 200 },
      };
      const configured = minMap[windowId] || { minWidth: 280, minHeight: 180 };
      return {
        minWidth: Math.min(configured.minWidth, Math.max(220, pW - 20)),
        minHeight: Math.min(configured.minHeight, Math.max(140, pH - 100)),
      };
    }

    ensureRoomWindowAccessible(windowEl) {
      if (!windowEl || windowEl.classList.contains('hidden')) return;
      if (document.body.classList.contains('pocket-os-active')) return;

      if (this.isSandboxCompactViewport() && windowEl.id !== 'canvas-window') {
        windowEl.style.setProperty('position', 'fixed', 'important');
        windowEl.style.setProperty('top', '58px', 'important');
        windowEl.style.setProperty('right', '8px', 'important');
        windowEl.style.setProperty('bottom', '104px', 'important');
        windowEl.style.setProperty('left', '8px', 'important');
        windowEl.style.setProperty('width', 'auto', 'important');
        windowEl.style.setProperty('height', 'auto', 'important');
        windowEl.style.setProperty('min-width', '0px', 'important');
        windowEl.style.setProperty('min-height', '0px', 'important');
        windowEl.style.setProperty('max-width', 'none', 'important');
        windowEl.style.setProperty('max-height', 'none', 'important');
        windowEl.style.setProperty('margin', '0px', 'important');
        windowEl.style.setProperty('transform', 'none', 'important');
        return;
      }

      const parentEl = windowEl.parentElement;
      const rect = windowEl.getBoundingClientRect();
      if (!parentEl || !rect.width || !rect.height) return;

      const parentRect = parentEl.getBoundingClientRect();
      const { minWidth, minHeight } = this.getWindowMinSizes(windowEl.id, parentEl.clientWidth, parentEl.clientHeight);

      if (rect.width < minWidth) {
        windowEl.style.setProperty('width', `${minWidth}px`, 'important');
      } else if (rect.width > parentEl.clientWidth - 20) {
        windowEl.style.setProperty('width', `${Math.max(minWidth, parentEl.clientWidth - 20)}px`, 'important');
      }
      const safeLeft = Math.max(10, Math.min(parentEl.clientWidth - Math.min(windowEl.offsetWidth, parentEl.clientWidth - 20) - 10, rect.left - parentRect.left));
      const topLimit = this.getRoomWindowTopLimit(parentEl, windowEl, safeLeft);
      if (rect.height < minHeight) {
        windowEl.style.setProperty('height', `${minHeight}px`, 'important');
      } else if (rect.height > parentEl.clientHeight - topLimit - 80) {
        windowEl.style.setProperty('height', `${Math.max(minHeight, parentEl.clientHeight - topLimit - 80)}px`, 'important');
      }
      const currentTop = rect.top - parentRect.top;
      const safeTop = this.clampRoomWindowTop(windowEl, parentEl, currentTop, safeLeft);
      if (Math.abs(safeTop - currentTop) > 1) {
        windowEl.style.position = 'absolute';
        windowEl.style.setProperty('top', `${safeTop}px`, 'important');
        windowEl.style.setProperty('bottom', 'auto', 'important');
      }
      if (Math.abs(safeLeft - (rect.left - parentRect.left)) > 1) {
        windowEl.style.setProperty('left', `${safeLeft}px`, 'important');
        windowEl.style.setProperty('right', 'auto', 'important');
      }
    }

    bringToFront(element, options = {}) {
      if (!element) return;
      this.globalZIndex += 1;
      element.style.setProperty('z-index', String(this.globalZIndex), 'important');
      this.registeredWindows.forEach((entry) => {
        if (entry?.windowEl && entry.windowEl !== element) {
          entry.windowEl.classList.remove('is-window-active');
        }
      });
      element.classList.add('is-window-active');

      if (options.broadcast !== false && !options.remote) {
        if (trainerOsConfig.room_mode) {
          const ctrl = window.boostudyLessonControl?.getControl?.() || {};
          const allowed = Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : [
            'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
          ];
          if (shouldSyncWindowAction(element.id) && (element.id === 'tracer-window' || (ctrl.window_positions_sync !== false && allowed.includes(element.id)))) {
            window.boostudyLessonControl?.sendUi?.({
              kind: 'window_order',
              window_id: element.id,
            });
          }
        }
      }
    }

    initWindowResize(windowEl) {
      if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
      if (!windowEl || windowEl._multiResizeInitialized) return;
      windowEl._multiResizeInitialized = true;

      const dirs = ['e', 's', 'w', 'n', 'se', 'sw', 'ne', 'nw'];
      dirs.forEach(dir => {
        let el;
        if (dir === 'se') {
          el = windowEl.querySelector('.window-resize-handle');
          if (!el) {
            el = document.createElement('div');
            el.className = 'window-resize-handle window-edge-resizer resizer-se';
            el.textContent = '⇲';
            windowEl.appendChild(el);
          } else {
            el.classList.add('window-edge-resizer', 'resizer-se');
          }
        } else {
          el = windowEl.querySelector(`.window-edge-resizer.resizer-${dir}`);
          if (!el) {
            el = document.createElement('div');
            el.className = `window-edge-resizer resizer-${dir}`;
            windowEl.appendChild(el);
          }
        }
        el.dataset.resizeDir = dir;
        el.style.touchAction = 'none';

        el.addEventListener('pointerdown', (e) => {
          if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
          if (this.isSandboxCompactViewport()) return;
          if (!e.isPrimary || e.button !== 0) return;
          if (!canUserInteractWindow(windowEl.id)) return;
          if (dir === 'e') {
            const previousPointerEvents = el.style.pointerEvents;
            el.style.pointerEvents = 'none';
            let pointTarget = document.elementFromPoint(e.clientX, e.clientY);
            el.style.pointerEvents = previousPointerEvents;
            while (pointTarget && pointTarget !== windowEl) {
              const pointStyle = getComputedStyle(pointTarget);
              const pointRect = pointTarget.getBoundingClientRect();
              const scrollableY = /auto|scroll/.test(pointStyle.overflowY) && pointTarget.scrollHeight > pointTarget.clientHeight + 2;
              if (scrollableY && e.clientX >= pointRect.right - 14 && e.clientX <= pointRect.right) return;
              pointTarget = pointTarget.parentElement;
            }
          }
          e.stopPropagation();
          e.preventDefault();

          try { el.setPointerCapture?.(e.pointerId); } catch (_) {}
          this.bringToFront(windowEl);

          const cursorMap = {
            e: 'cursor-ew-resize', w: 'cursor-ew-resize',
            s: 'cursor-ns-resize', n: 'cursor-ns-resize',
            se: 'cursor-nwse-resize', nw: 'cursor-nwse-resize',
            sw: 'cursor-nesw-resize', ne: 'cursor-nesw-resize'
          };
          const cursorClass = cursorMap[dir] || 'cursor-se-resize';
          document.body.classList.add('select-none', cursorClass);

          const parentEl = windowEl.parentElement;
          const parentRect = parentEl.getBoundingClientRect();
          const rect = windowEl.getBoundingClientRect();

          const startX = e.clientX;
          const startY = e.clientY;
          const startWidth = windowEl.offsetWidth;
          const startHeight = windowEl.offsetHeight;
          const startLeft = rect.left - parentRect.left;
          const startTop = rect.top - parentRect.top;

          let targetWidth = startWidth;
          let targetHeight = startHeight;
          let targetLeft = startLeft;
          let targetTop = startTop;

          const { minWidth, minHeight } = this.getWindowMinSizes(windowEl.id, parentEl.clientWidth, parentEl.clientHeight);
          let isResizing = true;
          let animationFrameId = null;

          const ctrl = window.boostudyLessonControl?.getControl?.() || {};
          const allowed = Array.isArray(ctrl.windows_allowed) ? ctrl.windows_allowed : [
            'code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'theory-window', 'files-window'
          ];
          const canBroadcast = shouldSyncWindowAction(windowEl.id) &&
                               (windowEl.id === 'tracer-window' || (ctrl.window_positions_sync !== false && allowed.includes(windowEl.id)));
          let lastSyncResizeTime = 0;
          let syncResizeTimer = null;
          let resizeSeq = 0;
          const resizeDragId = 'r_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6);

          const sendResizePacket = () => {
            if (!canBroadcast) return;
            resizeSeq++;
            const pw = Math.max(1, parentEl.clientWidth || window.innerWidth);
            const ph = Math.max(1, parentEl.clientHeight || window.innerHeight);
            const clamp01 = (v) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
            window.boostudyLessonControl?.sendUi?.({
              kind: 'window_layout',
              window_id: windowEl.id,
              drag_id: resizeDragId,
              seq: resizeSeq,
              phase: 'resize',
              transient: true,
              width: Math.round(targetWidth),
              height: Math.round(targetHeight),
              left: Math.round(targetLeft),
              top: Math.round(targetTop),
              rx: clamp01(targetLeft / pw),
              ry: clamp01(targetTop / ph),
              rw: clamp01(targetWidth / pw),
              rh: clamp01(targetHeight / ph),
            });
          };

          const scheduleSyncResize = () => {
            if (!canBroadcast) return;
            const now = performance.now();
            const elapsed = now - lastSyncResizeTime;
            if (elapsed >= 45) {
              lastSyncResizeTime = now;
              if (syncResizeTimer) {
                clearTimeout(syncResizeTimer);
                syncResizeTimer = null;
              }
              sendResizePacket();
            } else if (!syncResizeTimer) {
              syncResizeTimer = setTimeout(() => {
                syncResizeTimer = null;
                lastSyncResizeTime = performance.now();
                sendResizePacket();
              }, 45 - elapsed);
            }
          };

          const updateSize = () => {
            if (!isResizing) return;
            windowEl.style.setProperty('width', targetWidth + 'px', 'important');
            windowEl.style.setProperty('height', targetHeight + 'px', 'important');
            windowEl.style.setProperty('max-height', 'none', 'important');
            windowEl.style.setProperty('max-width', 'none', 'important');
            if (dir.includes('w')) {
              windowEl.style.setProperty('left', targetLeft + 'px', 'important');
              windowEl.style.setProperty('right', 'auto', 'important');
            }
            if (dir.includes('n')) {
              windowEl.style.setProperty('top', targetTop + 'px', 'important');
              windowEl.style.setProperty('bottom', 'auto', 'important');
            }
            this.ensureRoomWindowAccessible(windowEl);
            if (typeof syncCodeEditorScroll === 'function') syncCodeEditorScroll();
            animationFrameId = null;
          };

          const onPointerMove = (moveEvt) => {
            if (moveEvt.pointerId !== e.pointerId || !isResizing) return;
            const dx = moveEvt.clientX - startX;
            const dy = moveEvt.clientY - startY;

            const pWidth = parentEl.clientWidth;
            const pHeight = parentEl.clientHeight;

            // Horizontal resizing
            if (dir.includes('e')) {
              const maxWidth = pWidth - startLeft - 10;
              targetWidth = Math.max(minWidth, Math.min(maxWidth, startWidth + dx));
            } else if (dir.includes('w')) {
              const maxDelta = startWidth - minWidth;
              const safeDx = Math.min(maxDelta, Math.max(-startLeft + 10, dx));
              targetWidth = startWidth - safeDx;
              targetLeft = startLeft + safeDx;
            }

            // Vertical resizing
            if (dir.includes('s')) {
              const maxHeight = pHeight - startTop - 10;
              targetHeight = Math.max(minHeight, Math.min(maxHeight, startHeight + dy));
            } else if (dir.includes('n')) {
              const topLimit = this.getRoomWindowTopLimit(parentEl, windowEl, targetLeft);
              const maxDelta = startHeight - minHeight;
              const desiredTop = startTop + dy;
              const safeTop = Math.max(topLimit, Math.min(startTop + maxDelta, desiredTop));
              targetTop = safeTop;
              targetHeight = startHeight + (startTop - safeTop);
            }

            if (!animationFrameId) {
              animationFrameId = requestAnimationFrame(updateSize);
            }
            scheduleSyncResize();
          };

          const onPointerUp = (upEvt) => {
            if (upEvt.pointerId !== e.pointerId) return;
            if (isResizing) {
              isResizing = false;
              if (syncResizeTimer) {
                clearTimeout(syncResizeTimer);
                syncResizeTimer = null;
              }
              try { if (el.hasPointerCapture?.(e.pointerId)) el.releasePointerCapture(e.pointerId); } catch (_) {}
              document.body.classList.remove('select-none', cursorClass, 'cursor-se-resize');
              if (animationFrameId) {
                cancelAnimationFrame(animationFrameId);
                animationFrameId = null;
              }
              windowEl.style.setProperty('width', targetWidth + 'px', 'important');
              windowEl.style.setProperty('height', targetHeight + 'px', 'important');
              windowEl.style.setProperty('max-height', 'none', 'important');
              windowEl.style.setProperty('max-width', 'none', 'important');
              if (dir.includes('w')) windowEl.style.setProperty('left', targetLeft + 'px', 'important');
              if (dir.includes('n')) windowEl.style.setProperty('top', targetTop + 'px', 'important');
              this.ensureRoomWindowAccessible(windowEl);
              el.removeEventListener('lostpointercapture', onPointerUp);
              document.removeEventListener('pointermove', onPointerMove);
              document.removeEventListener('pointerup', onPointerUp);
              document.removeEventListener('pointercancel', onPointerUp);
              this.saveWindowLayout(windowEl, { broadcast: true, phase: 'commit' });
            }
          };

          el.addEventListener('lostpointercapture', onPointerUp);
          document.addEventListener('pointermove', onPointerMove);
          document.addEventListener('pointerup', onPointerUp);
          document.addEventListener('pointercancel', onPointerUp);
        });
      });
    }

    registerWindow(windowId, headerId) {
      const windowEl = document.getElementById(windowId);
      const headerEl = document.getElementById(headerId || `${windowId}-header`);
      if (!windowEl) return;
      if (this.registeredWindows.has(windowId)) {
        const existing = this.registeredWindows.get(windowId);
        if (existing?.windowEl === windowEl && windowEl.isConnected) return;
      }

      this.registeredWindows.set(windowId, { windowEl, headerEl });
      this.rememberInitialWindowGeometry(windowEl);
      const parent = windowEl.parentElement;
      const { minWidth, minHeight } = this.getWindowMinSizes(windowId, parent ? parent.clientWidth : 1024, parent ? parent.clientHeight : 768);
      windowEl.style.setProperty('min-width', `${minWidth}px`, 'important');
      windowEl.style.setProperty('min-height', `${minHeight}px`, 'important');
      this.initWindowResize(windowEl);
      this.restoreWindowLayout(windowEl);
      this.ensureRoomWindowAccessible(windowEl);

      windowEl.addEventListener('pointerdown', () => {
        this.bringToFront(windowEl);
      }, true);

      if (!headerEl) return;

      let isDragging = false;
      let startX = 0, startY = 0;
      let initialLeft = 0, initialTop = 0;
      let animationFrameId = null;
      headerEl.style.touchAction = 'none';

      headerEl.addEventListener('pointerdown', (e) => {
        if (document.body.classList.contains('pocket-os-active') || window.BooStudyPocketOS?.active) return;
        if (this.isSandboxCompactViewport()) return;
        if (e.target.closest('button, a, input, select, textarea, details, summary, .no-drag, [data-window-action], .lesson-os-window-dot, .window-control-close, [onclick*="closeWindow"], [onclick*="toggleMaximizeWindow"]')) return;
        if (!e.isPrimary || e.button !== 0) return;
        if (!canUserInteractWindow(windowId)) return;

        e.preventDefault();
        try { headerEl.setPointerCapture?.(e.pointerId); } catch (_) {}
        isDragging = true;
        this.activeDraggingWindowId = windowId;
        windowEl.classList.add('is-dragging');
        this.bringToFront(windowEl);
        document.body.classList.add('select-none', 'cursor-grabbing');

        const parentEl = windowEl.parentElement;
        const parentRect = parentEl.getBoundingClientRect();
        const rect = windowEl.getBoundingClientRect();

        const currentWidth = windowEl.offsetWidth;
        const currentHeight = windowEl.offsetHeight;
        const currentLeft = rect.left - parentRect.left;
        const currentTop = rect.top - parentRect.top;

        const parentWidth = parentEl.clientWidth;
        const parentHeight = parentEl.clientHeight;

        windowEl.classList.remove(
          'left-16', 'right-8', 'bottom-24', 'left-[610px]', 'top-8', 'top-12', 'top-16', 'top-20',
          'left-1/3', 'left-1/4', 'left-1/2', '-translate-x-1/2', '-translate-y-1/2', 'left-[52vw]', 'top-24'
        );

        windowEl.style.position = 'absolute';
        windowEl.style.setProperty('width', currentWidth + 'px', 'important');
        windowEl.style.setProperty('height', currentHeight + 'px', 'important');
        windowEl.style.setProperty('max-height', 'none', 'important');
        windowEl.style.setProperty('max-width', 'none', 'important');
        windowEl.style.setProperty('left', currentLeft + 'px', 'important');
        const safeCurrentTop = this.clampRoomWindowTop(windowEl, parentEl, currentTop, currentLeft);
        const topLimit = this.getRoomWindowTopLimit(parentEl, windowEl, currentLeft);
        const maxLeft = Math.max(10, parentWidth - currentWidth - 10);

        windowEl.style.setProperty('top', safeCurrentTop + 'px', 'important');
        windowEl.style.setProperty('right', 'auto', 'important');
        windowEl.style.setProperty('bottom', 'auto', 'important');

        startX = e.clientX;
        startY = e.clientY;
        initialLeft = currentLeft;
        initialTop = safeCurrentTop;

        let targetLeft = currentLeft;
        let targetTop = safeCurrentTop;

        const canBroadcast = shouldSyncWindowAction(windowEl.id);
        const dragId = 'd_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6);
        let seq = 0;
        let syncTimer = null;
        let lastSyncTime = 0;

        const sendMovePacket = () => {
          if (!canBroadcast) return;
          seq++;
          const pw = Math.max(1, parentEl.clientWidth || window.innerWidth);
          const ph = Math.max(1, parentEl.clientHeight || window.innerHeight);
          const clamp01 = (v) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
          window.boostudyLessonControl?.sendUi?.({
            kind: 'window_layout',
            window_id: windowEl.id,
            drag_id: dragId,
            seq: seq,
            phase: 'move',
            transient: true,
            left: Math.round(targetLeft),
            top: Math.round(targetTop),
            rx: clamp01(targetLeft / pw),
            ry: clamp01(targetTop / ph),
            rw: clamp01(currentWidth / pw),
            rh: clamp01(currentHeight / ph),
          });
        };

        const scheduleSyncMove = () => {
          if (!canBroadcast) return;
          const now = performance.now();
          const elapsed = now - lastSyncTime;
          if (elapsed >= 45) {
            lastSyncTime = now;
            if (syncTimer) {
              clearTimeout(syncTimer);
              syncTimer = null;
            }
            sendMovePacket();
          } else if (!syncTimer) {
            syncTimer = setTimeout(() => {
              syncTimer = null;
              lastSyncTime = performance.now();
              sendMovePacket();
            }, 45 - elapsed);
          }
        };

        const updatePosition = () => {
          if (!isDragging) return;
          windowEl.style.setProperty('left', targetLeft + 'px', 'important');
          windowEl.style.setProperty('top', targetTop + 'px', 'important');
          animationFrameId = null;
        };

        const onPointerMove = (moveEvt) => {
          if (moveEvt.pointerId !== e.pointerId || !isDragging) return;

          const deltaX = moveEvt.clientX - startX;
          const deltaY = moveEvt.clientY - startY;

          targetLeft = Math.max(10, Math.min(maxLeft, initialLeft + deltaX));
          targetTop = this.clampRoomWindowTop(windowEl, parentEl, initialTop + deltaY, targetLeft);

          if (!animationFrameId) {
            animationFrameId = requestAnimationFrame(updatePosition);
          }
          scheduleSyncMove();
        };

        const onPointerUp = (upEvt) => {
          if (upEvt.pointerId !== e.pointerId) return;
          if (isDragging) {
            isDragging = false;
            this.activeDraggingWindowId = null;
            if (animationFrameId) {
              cancelAnimationFrame(animationFrameId);
              animationFrameId = null;
            }
            if (syncTimer) {
              clearTimeout(syncTimer);
              syncTimer = null;
            }
            windowEl.classList.remove('is-dragging');
            document.body.classList.remove('select-none', 'cursor-grabbing');
            try { if (headerEl.hasPointerCapture?.(e.pointerId)) headerEl.releasePointerCapture(e.pointerId); } catch (_) {}
            windowEl.style.setProperty('left', targetLeft + 'px', 'important');
            windowEl.style.setProperty('top', targetTop + 'px', 'important');
            this.ensureRoomWindowAccessible(windowEl);

            if (canBroadcast) {
              seq++;
              const pw = Math.max(1, parentEl.clientWidth || window.innerWidth);
              const ph = Math.max(1, parentEl.clientHeight || window.innerHeight);
              const clamp01 = (v) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
              window.boostudyLessonControl?.sendUi?.({
                kind: 'window_layout',
                window_id: windowEl.id,
                drag_id: dragId,
                seq: seq,
                phase: 'commit',
                transient: false,
                left: Math.round(targetLeft),
                top: Math.round(targetTop),
                width: currentWidth,
                height: currentHeight,
                rx: clamp01(targetLeft / pw),
                ry: clamp01(targetTop / ph),
                rw: clamp01(currentWidth / pw),
                rh: clamp01(currentHeight / ph),
                is_maximized: windowEl.dataset.isMaximized === 'true',
              });
            }

            headerEl.removeEventListener('lostpointercapture', onPointerUp);
            document.removeEventListener('pointermove', onPointerMove);
            document.removeEventListener('pointerup', onPointerUp);
            document.removeEventListener('pointercancel', onPointerUp);
            this.saveWindowLayout(windowEl, { broadcast: false });
          }
        };

        headerEl.addEventListener('lostpointercapture', onPointerUp);
        document.addEventListener('pointermove', onPointerMove);
        document.addEventListener('pointerup', onPointerUp);
        document.addEventListener('pointercancel', onPointerUp);
      });
    }
  }

  const windowManager = new OSWindowManager();
  window.windowManager = windowManager;
  window.WindowManager = windowManager;
  window.lessonWindowManager = windowManager;
  window.isPrivateWindow = isPrivateWindow;

  const __booStudyDiagnostics = {
    _buffer: [],
    _max: 100,
    log(category, event, meta = {}) {
      const safeMeta = {};
      const FORBIDDEN_KEYS = new Set(['code', 'token', 'password', 'text', 'email', 'user', 'username', 'phone', 'note', 'content', 'message', 'secret', 'auth']);
      if (meta && typeof meta === 'object') {
        for (const [k, v] of Object.entries(meta)) {
          const lower = k.toLowerCase();
          if (FORBIDDEN_KEYS.has(lower) || lower.includes('token') || lower.includes('secret') || lower.includes('pass')) {
            continue;
          }
          if (typeof v === 'number' || typeof v === 'boolean') {
            safeMeta[k] = v;
          } else if (typeof v === 'string') {
            safeMeta[k] = v.slice(0, 64);
          }
        }
      }
      const entry = {
        ts: new Date().toISOString(),
        cat: String(category || 'ui').slice(0, 32),
        evt: String(event || 'event').slice(0, 48),
        ...safeMeta,
      };
      if (this._buffer.length >= this._max) this._buffer.shift();
      this._buffer.push(entry);
    },
    getReport() {
      return {
        count: this._buffer.length,
        events: [...this._buffer],
        memory: window.performance?.memory ? {
          usedJSHeapSize: Math.round(window.performance.memory.usedJSHeapSize / 1048576) + 'MB',
          totalJSHeapSize: Math.round(window.performance.memory.totalJSHeapSize / 1048576) + 'MB',
        } : null,
      };
    },
  };
  window.__booStudyDiagnostics = __booStudyDiagnostics;

  function mountLessonOsWorkspace() {
    if (!trainerOsConfig.room_mode && !trainerOsConfig.sandbox_mode) return;
    const arena = document.getElementById('trainer-arena-view');
    const tabs = document.getElementById('editor-tabs-bar');
    const board = document.getElementById('canvas-window');
    if (!arena || !tabs || !board) return;

    const editor = tabs.parentElement;
    editor.id = 'code-window';
    editor.classList.add('glass-os-window', 'lesson-os-code-window', 'boo-ide-window');
    if (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode) {
      // Keep #code-window hidden until restoreWindowVisibility() decides from room storage.
      editor.classList.add('hidden');
      editor.style.display = 'none';
      editor.style.opacity = '0';
      editor.style.pointerEvents = 'none';
      editor.dataset.isMinimized = 'true';
    }
    // Single monolithic Linear/Zed-style top bar: wraps #editor-tabs-bar directly
    // so there is NO second stacked header and NO fake macOS traffic-light dots.
    const header = document.createElement('div');
    header.id = 'code-window-header';
    header.className = 'boo-unified-code-header';
    editor.insertBefore(header, tabs);
    header.appendChild(tabs);
    // Append quiet window controls at the right edge of the single top bar
    const rightGroup = document.getElementById('boo-code-header-actions') || tabs.lastElementChild || tabs;
    if (!document.getElementById('boo-code-window-controls')) {
      const divider = document.createElement('span');
      divider.className = 'boo-header-divider';
      divider.setAttribute('aria-hidden', 'true');
      const controls = document.createElement('div');
      controls.id = 'boo-code-window-controls';
      controls.className = 'boo-window-controls no-drag';
      controls.innerHTML =
        '<button type="button" id="boo-code-dock-btn" class="boo-win-icon-btn no-drag" onclick="window.toggleCodeWindowDock?.()" title="Закрепить справа" aria-label="Закрепить справа" aria-pressed="false">' +
        '<svg class="boo-dock-icon" width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="1.75" y="2.5" width="12.5" height="11" rx="2"/><line x1="10" y1="2.5" x2="10" y2="13.5"/><rect class="boo-dock-icon-fill" x="10" y="2.5" width="4.25" height="11" rx="1" fill="currentColor" stroke="none"/></svg>' +
        '</button>' +
        '<button type="button" class="boo-win-icon-btn no-drag" onclick="toggleMaximizeWindow(\'code-window\')" title="Развернуть" aria-label="Развернуть редактор"><i class="ph-bold ph-arrows-out-simple" aria-hidden="true"></i></button>' +
        '<button type="button" class="boo-win-icon-btn is-close no-drag" onclick="closeWindow(\'code-window\')" title="Закрыть" aria-label="Закрыть редактор"><i class="ph-bold ph-x" aria-hidden="true"></i></button>';
      rightGroup.appendChild(divider);
      rightGroup.appendChild(controls);
    }
    const resize = document.createElement('div');
    resize.className = 'window-resize-handle lesson-os-code-resize';
    resize.setAttribute('aria-label', 'Изменить размер редактора');
    resize.setAttribute('title', 'Изменить размер');
    editor.append(resize);
    arena.append(editor);
    const drawer = document.getElementById('sidebar-drawer-panel');
    if (drawer) arena.append(drawer);

    board.classList.remove('hidden');
    board.style.display = 'flex';
    board.dataset.isMinimized = 'false';
    board.classList.add('lesson-os-desktop');
    arena.classList.add('lesson-os-ready');
    let topLaserLayer = document.getElementById('lesson-os-top-laser-layer');
    if (!topLaserLayer) {
      topLaserLayer = document.createElement('div');
      topLaserLayer.id = 'lesson-os-top-laser-layer';
      topLaserLayer.className = 'lesson-os-top-laser-layer';
      arena.append(topLaserLayer);
    }
    const agenda = document.getElementById('lesson-agenda-list')?.closest('section');
    const lessonInfoBody = document.querySelector('#lesson-info-window .lesson-studio-scroll');
    if (agenda && lessonInfoBody) lessonInfoBody.prepend(agenda);
    if (trainerOsConfig.room_mode && window.innerWidth <= 600) {
      ['task-window', 'terminal-window'].forEach((id) => {
        const appWindow = document.getElementById(id);
        if (!appWindow) return;
        appWindow.classList.add('hidden');
        appWindow.style.display = 'none';
        appWindow.dataset.isMinimized = 'true';
      });
    }
  }

  mountLessonOsWorkspace();

  function initLessonOsChat() {
    if (!trainerOsConfig.room_mode) return;
    const windowEl = document.getElementById('chat-window');
    const list = document.getElementById('lesson-os-chat-messages');
    const form = document.getElementById('lesson-os-chat-form');
    const input = document.getElementById('lesson-os-chat-input');
    const status = document.getElementById('lesson-os-chat-status');
    const unread = document.getElementById('lesson-os-chat-unread');
    if (!windowEl || !list || !form || !input || !status) return;
    const seen = new Set();
    let loading = null;
    let sending = false;

    const appendMessage = (message) => {
      if (!message || seen.has(message.id)) return;
      seen.add(message.id);
      list.querySelector('.lesson-os-chat-empty')?.remove();
      const own = Number(message.author_user_id) === Number(trainerOsConfig.viewer_id);
      const row = document.createElement('article');
      row.className = `lesson-os-chat-message${own ? ' is-own' : ''}`;
      const author = document.createElement('strong');
      author.textContent = own ? 'Вы' : (message.author_name || 'Участник');
      const body = document.createElement('p');
      body.textContent = message.body || '';
      row.append(author, body);
      list.append(row);
      list.scrollTop = list.scrollHeight;
    };

    const refresh = async () => {
      if (loading) return loading;
      loading = (async () => {
        status.textContent = 'Загрузка сообщений…';
        try {
          const response = await fetch(`/lesson/${trainerOsConfig.lesson_id}/messages`, { credentials: 'same-origin' });
          const data = await response.json();
          if (!response.ok || !data.success) throw new Error(data.error || 'Не удалось загрузить чат');
          list.replaceChildren();
          seen.clear();
          for (const message of data.messages || []) appendMessage(message);
          if (!seen.size) {
            const empty = document.createElement('p');
            empty.className = 'lesson-os-chat-empty';
            empty.textContent = 'Сообщений пока нет. Начните обсуждение урока.';
            list.append(empty);
          }
          status.textContent = '';
          unread.classList.add('hidden');
        } catch (error) {
          status.textContent = error.message || 'Не удалось загрузить чат';
        } finally {
          loading = null;
        }
      })();
      return loading;
    };

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const body = input.value.trim();
      if (!body || sending) return;
      sending = true;
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      status.textContent = 'Отправка…';
      try {
        const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
        const response = await fetch(`/lesson/${trainerOsConfig.lesson_id}/messages/send`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', ...(csrf ? { 'X-CSRFToken': csrf } : {}) },
          body: JSON.stringify({ body }),
        });
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Не удалось отправить сообщение');
        input.value = '';
        await refresh();
      } catch (error) {
        status.textContent = error.message || 'Не удалось отправить сообщение';
      } finally {
        sending = false;
        button.disabled = false;
        input.focus();
      }
    });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    window.lessonOsChat = {
      refresh,
      receive(message) {
        if (windowEl.classList.contains('hidden') || windowEl.dataset.isMinimized === 'true') unread.classList.remove('hidden');
        else appendMessage(message);
      },
    };
  }

  const runWhenDomReady = (callback) => {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', callback, { once: true });
      return;
    }
    callback();
  };

  runWhenDomReady(() => {
    ['code-window', 'task-window', 'terminal-window', 'tracer-window', 'notes-window', 'lesson-info-window', 'teacher-notes-window', 'teacher-task-bank-window', 'theory-window', 'files-window', 'chat-window', 'reference-window', 'homework-answer-window', 'homework-files-window', 'video-window', 'review-grade-window', 'homework-window', 'skill-trainer-window'].forEach(id => {
      windowManager.registerWindow(id);
    });
    if (trainerOsConfig.sandbox_mode) {
      document.querySelectorAll('.room-lesson-os .glass-os-window [id$="-header"] [onclick]').forEach((control) => {
        if (control.matches('button, a, input, summary')) return;
        const inlineAction = control.getAttribute('onclick') || '';
        let label = '';
        if (inlineAction.includes('closeWindow')) label = 'Закрыть окно';
        else if (inlineAction.includes('minimizeWindow')) label = 'Свернуть окно';
        else if (inlineAction.includes('toggleMaximizeWindow')) label = 'Развернуть или восстановить окно';
        else if (inlineAction.includes('toggleDockMode')) label = 'Изменить режим окна';
        if (!label) return;
        control.setAttribute('role', 'button');
        control.setAttribute('tabindex', '0');
        control.setAttribute('aria-label', label);
        control.addEventListener('keydown', (event) => {
          if ((event.key !== 'Enter' && event.key !== ' ') || event.repeat) return;
          event.preventDefault();
          event.stopPropagation();
          control.click();
        });
      });
      windowManager.restoreWindowVisibility(trainerOsConfig.sandbox_initial_page_id);
      windowManager.restorePageWindows(trainerOsConfig.sandbox_initial_page_id);
      let compactLayout = window.innerWidth < 1200;
      let mobileFocusLayout = windowManager.isSandboxCompactViewport();
      let resizeFrame = null;
      const reflowSandboxWindows = () => {
        const nextCompactLayout = window.innerWidth < 1200;
        const nextMobileFocusLayout = windowManager.isSandboxCompactViewport();
        const compactLayoutChanged = nextCompactLayout !== compactLayout;
        const mobileFocusLayoutChanged = nextMobileFocusLayout !== mobileFocusLayout;
        if (!compactLayoutChanged && !mobileFocusLayoutChanged) return;
        compactLayout = nextCompactLayout;
        mobileFocusLayout = nextMobileFocusLayout;
        const activePageId = window.whiteboardState?.currentPageId ||
          window.BooCanvasOverlay?.getActivePageId?.() ||
          trainerOsConfig.sandbox_initial_page_id;
        const wasOpen = new Map();

        for (const [windowId, { windowEl }] of windowManager.registeredWindows) {
          wasOpen.set(windowId, !windowEl.classList.contains('hidden') && windowEl.style.display !== 'none');
          windowManager.resetWindowGeometry(windowEl);
          const parent = windowEl.parentElement;
          if (parent) {
            const { minWidth, minHeight } = windowManager.getWindowMinSizes(windowId, parent.clientWidth, parent.clientHeight);
            windowEl.style.setProperty('min-width', `${minWidth}px`, 'important');
            windowEl.style.setProperty('min-height', `${minHeight}px`, 'important');
          }
          windowManager.restoreWindowLayout(windowEl, activePageId);
        }

        for (const [windowId, { windowEl }] of windowManager.registeredWindows) {
          const saved = windowManager.savedLayouts(windowId, activePageId)[windowId] || {};
          const savedOpen = compactLayout ? saved.open_compact : saved.open;
          const open = typeof savedOpen === 'boolean' ? savedOpen : Boolean(wasOpen.get(windowId));
          windowEl.classList.toggle('hidden', !open);
          windowEl.style.display = open ? 'flex' : 'none';
          windowEl.style.opacity = open ? '1' : '0';
          windowEl.style.pointerEvents = open ? 'auto' : 'none';
          windowEl.dataset.isMinimized = String(!open);
          if (open) windowManager.ensureRoomWindowAccessible(windowEl);
        }
      };
      window.addEventListener('resize', () => {
        const compactLayoutUnchanged = (window.innerWidth < 1200) === compactLayout;
        const mobileFocusLayoutUnchanged = windowManager.isSandboxCompactViewport() === mobileFocusLayout;
        if ((compactLayoutUnchanged && mobileFocusLayoutUnchanged) || resizeFrame) return;
        resizeFrame = requestAnimationFrame(() => {
          resizeFrame = null;
          reflowSandboxWindows();
        });
      });
      const output = document.getElementById('terminal-console-output');
      if (output) output.replaceChildren();
    }
    if (trainerOsConfig.room_mode) {
      const roomDesktop = document.querySelector('.room-lesson-os');
      ['board-command-bar', 'board-tool-rail'].forEach((id) => {
        const toolbar = document.getElementById(id);
        if (roomDesktop && toolbar && toolbar.parentElement !== roomDesktop) roomDesktop.appendChild(toolbar);
      });
      initLessonOsChat();
      windowManager.restoreWindowVisibility();
      const bindWindowMenu = (windowId) => {
        const toggle = document.getElementById(`${windowId}-menu-toggle`);
        const menu = document.getElementById(`${windowId}-menu`);
        const headerSelector = `#${windowId}-header`;
        const closeMenu = () => {
          if (menu) menu.hidden = true;
          toggle?.setAttribute('aria-expanded', 'false');
        };
        toggle?.addEventListener('click', () => {
          if (!menu) return;
          menu.hidden = !menu.hidden;
          toggle.setAttribute('aria-expanded', String(!menu.hidden));
        });
        menu?.querySelectorAll('[data-window-action]').forEach((button) => button.addEventListener('click', () => {
          if (button.dataset.windowAction === 'minimize') minimizeWindow(windowId);
          if (button.dataset.windowAction === 'maximize') toggleMaximizeWindow(windowId);
          if (button.dataset.windowAction === 'toggle-details' && windowId === 'lesson-info-window') {
            const panel = windowManager.registeredWindows.get(windowId)?.windowEl;
            const isOpen = panel?.classList.toggle('lesson-info-details-open') || false;
            if (isOpen && panel && window.innerWidth > 700) {
              const bounds = panel.getBoundingClientRect();
              panel.style.setProperty('width', `${Math.max(bounds.width, Math.min(480, window.innerWidth - 24))}px`, 'important');
              panel.style.setProperty('height', `${Math.max(bounds.height, Math.min(500, window.innerHeight - 96))}px`, 'important');
              windowManager.ensureRoomWindowAccessible(panel);
            }
            button.setAttribute('aria-expanded', String(isOpen));
            const label = button.querySelector('[data-details-label]');
            if (label) label.textContent = isOpen ? 'Скрыть подробности' : 'Подробнее об уроке';
          }
          closeMenu();
        }));
        document.addEventListener('pointerdown', (event) => {
          if (!event.target.closest(headerSelector)) closeMenu();
        });
        document.addEventListener('keydown', (event) => {
          if (event.key === 'Escape') closeMenu();
        });
      };
      bindWindowMenu('task-window');
      bindWindowMenu('lesson-info-window');
      let compactLayout = window.innerWidth < 1200;
      const refreshWindowBounds = () => {
        const nextCompactLayout = window.innerWidth < 1200;
        if (nextCompactLayout !== compactLayout) {
          compactLayout = nextCompactLayout;
          windowManager.registeredWindows.forEach(({ windowEl }) => {
            for (const property of ['width', 'height', 'left', 'top', 'right', 'bottom']) windowEl.style.removeProperty(property);
            windowManager.restoreWindowLayout(windowEl);
          });
          windowManager.restoreWindowVisibility();
        }
        windowManager.registeredWindows.forEach(({ windowEl }) => windowManager.ensureRoomWindowAccessible(windowEl));
      };
      window.addEventListener('resize', refreshWindowBounds);
      refreshWindowBounds();
      const boardActions = document.getElementById('lesson-os-board-actions-toggle');
      const arenaView = document.getElementById('trainer-arena-view');
      const closeBoardActions = () => {
        arenaView?.classList.remove('lesson-os-board-actions-open');
        boardActions?.setAttribute('aria-expanded', 'false');
      };
      boardActions?.addEventListener('click', () => {
        const open = !arenaView?.classList.contains('lesson-os-board-actions-open');
        arenaView?.classList.toggle('lesson-os-board-actions-open', open);
        boardActions.setAttribute('aria-expanded', String(open));
      });
      window.updateLessonLifecycleHeader = (status) => {
        const labels = { planned: 'Урок запланирован', in_progress: 'Урок в процессе', completed: 'Урок завершён', cancelled: 'Урок отменён' };
        const normalizedStatus = String(status || 'planned').toLowerCase();
        const statusElement = document.getElementById('lesson-os-status');
        if (statusElement && statusElement.dataset.lifecycleStatus !== normalizedStatus) {
          const dot = statusElement.querySelector('.lesson-os-status-dot') || document.createElement('span');
          dot.className = 'lesson-os-status-dot';
          dot.setAttribute('aria-hidden', 'true');
          statusElement.replaceChildren(dot, document.createTextNode(labels[normalizedStatus] || 'Статус урока обновлён'));
          statusElement.classList.toggle('is-live', normalizedStatus === 'in_progress');
          statusElement.dataset.lifecycleStatus = normalizedStatus;
        }
        const startButton = document.getElementById('os-start-lesson');
        if (startButton) {
          const canStart = normalizedStatus === 'planned';
          startButton.classList.toggle('hidden', !canStart);
          startButton.hidden = !canStart;
          startButton.disabled = !canStart;
          startButton.style.display = canStart ? '' : 'none';
        }
        const completionButton = document.getElementById('lesson-open-completion');
        if (completionButton) {
          const canOpenSummary = ['in_progress', 'completed'].includes(normalizedStatus);
          const label = normalizedStatus === 'completed' ? 'Итоги урока' : 'Итоги и завершение';
          completionButton.classList.toggle('hidden', !canOpenSummary);
          completionButton.hidden = !canOpenSummary;
          completionButton.disabled = !canOpenSummary;
          completionButton.style.display = canOpenSummary ? '' : 'none';
          completionButton.setAttribute('aria-label', normalizedStatus === 'completed' ? 'Итоги урока' : 'Итоги и завершение урока');
          const labelNode = completionButton.querySelector('[data-lesson-completion-label]');
          if (labelNode) labelNode.textContent = label;
        }
        const terminalStatus = ['completed', 'cancelled'].includes(normalizedStatus);
        const confirmationControls = document.getElementById('lesson-conducted-confirmation-controls');
        if (confirmationControls) {
          confirmationControls.hidden = terminalStatus;
          confirmationControls.style.display = terminalStatus ? 'none' : '';
        }
        const closeRoomButton = document.getElementById('lesson-room-close-btn');
        if (closeRoomButton) {
          closeRoomButton.hidden = terminalStatus;
          closeRoomButton.style.display = terminalStatus ? 'none' : '';
        }
      };

      const startLessonButton = document.getElementById('os-start-lesson');
      startLessonButton?.addEventListener('click', async () => {
        if (startLessonButton.disabled) return;
        const label = startLessonButton.querySelector('span');
        const icon = startLessonButton.querySelector('i');
        startLessonButton.disabled = true;
        startLessonButton.setAttribute('aria-busy', 'true');
        if (label) label.textContent = 'Запускаем…';
        try {
          const response = await fetch(`/lesson/${encodeURIComponent(trainerOsConfig.lesson_id)}/start?format=json`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-Requested-With': 'XMLHttpRequest',
              'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '',
            },
            body: '{}',
          });
          const result = await response.json();
          if (!response.ok || !result.success || result.status !== 'in_progress') {
            throw new Error(result.error || 'Не удалось начать урок');
          }
          window.updateLessonLifecycleHeader(result.status);
          window.boostudyLessonStudio?.setLifecycleStatus?.(result.status);
          startLessonButton.disabled = result.status !== 'planned';
          startLessonButton.removeAttribute('aria-busy');
          if (icon) icon.className = 'ph-bold ph-play';
          if (label) label.textContent = 'Начать урок';
          startLessonButton.title = 'Начать урок';
          startLessonButton.setAttribute('aria-label', 'Начать урок');
        } catch (error) {
          startLessonButton.disabled = false;
          startLessonButton.removeAttribute('aria-busy');
          if (label) label.textContent = 'Повторить запуск';
          startLessonButton.title = error instanceof Error ? error.message : 'Не удалось начать урок';
        }
      });
      document.addEventListener('pointerdown', (event) => {
        if (!event.target.closest('#lesson-os-board-actions-toggle, #board-command-bar')) closeBoardActions();
      });
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeBoardActions();
      });
      const presenceToggle = document.getElementById('lesson-os-presence-toggle');
      presenceToggle?.addEventListener('click', () => {
        const list = document.getElementById('lesson-os-presence-list');
        const open = list.classList.toggle('hidden') === false;
        presenceToggle.setAttribute('aria-expanded', String(open));
        if (open) {
          document.getElementById('board-reaction-menu')?.classList.add('hidden');
          document.getElementById('board-reaction-btn')?.setAttribute('aria-expanded', 'false');
        }
      });
      document.addEventListener('pointerdown', (event) => {
        if (event.target.closest('.lesson-os-presence-wrap, #glass-modal-overlay, #glass-modal-box, .glass-modal-backdrop')) return;
        document.getElementById('lesson-os-presence-list')?.classList.add('hidden');
        presenceToggle?.setAttribute('aria-expanded', 'false');
      });
      const appendLessonFile = (material) => {
        if (!material?.url) return;
        const list = document.getElementById('lesson-os-files-list');
        if (!list || [...list.querySelectorAll('a')].some((link) => link.getAttribute('href') === material.url)) return;
        list.querySelector('.lesson-os-files-empty')?.remove();
        const link = document.createElement('a');
        link.className = 'lesson-os-file-row';
        link.href = material.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = material.name || 'Материал урока';
        list.append(link);
      };
      window.addEventListener('boostudy:lesson-material-added', (event) => {
        if (Number(event.detail?.lesson_id) === Number(trainerOsConfig.lesson_id)) appendLessonFile(event.detail.material);
      });
      document.getElementById('lesson-os-file-input')?.addEventListener('change', async (event) => {
        const file = event.target.files?.[0];
        if (!file) return;
        const status = document.getElementById('lesson-os-file-status');
        status.textContent = 'Загрузка файла…';
        try {
          const form = new FormData();
          form.append('file', file);
          const csrf = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
          const response = await fetch(`/lesson/${trainerOsConfig.lesson_id}/upload`, {
            method: 'POST', body: form, credentials: 'same-origin', headers: { 'X-CSRFToken': csrf }
          });
          const result = await response.json().catch(() => ({}));
          if (!response.ok || !result.success || !result.material?.url) throw new Error(result.error || 'Не удалось загрузить файл');
          appendLessonFile(result.material);
          status.textContent = 'Файл добавлен';
        } catch (error) {
          status.textContent = error.message || 'Не удалось загрузить файл';
        } finally {
          event.target.value = '';
        }
      });
    }
  });

  // ----------------------------------------------------------------------
  // 4. FORCED REFLOW OPENING & ELEGANT GENIE EFFECT ACTIONS
  // ----------------------------------------------------------------------
  function placeTracerBesideCode(tracer) {
    if (!trainerOsConfig.room_mode || window.innerWidth < 1100 || !tracer) return;
    const code = document.getElementById('code-window');
    if (!code || code.classList.contains('hidden') || code.dataset.isMinimized === 'true') return;
    const codeRect = code.getBoundingClientRect();
    const tracerRect = tracer.getBoundingClientRect();
    const parentRect = tracer.parentElement?.getBoundingClientRect();
    if (!parentRect || !codeRect.width || !tracerRect.width) return;
    const overlapWidth = Math.max(0, Math.min(codeRect.right, tracerRect.right) - Math.max(codeRect.left, tracerRect.left));
    const overlapHeight = Math.max(0, Math.min(codeRect.bottom, tracerRect.bottom) - Math.max(codeRect.top, tracerRect.top));
    if (overlapWidth * overlapHeight < codeRect.width * codeRect.height * 0.25) return;
    const gap = 12;
    const minWidth = windowManager.getWindowMinSizes('tracer-window', tracer.parentElement.clientWidth, tracer.parentElement.clientHeight).minWidth;
    const rightSpace = parentRect.right - codeRect.right - gap * 2;
    const leftSpace = codeRect.left - parentRect.left - gap * 2;
    let left;
    let width;
    if (rightSpace >= minWidth) {
      left = codeRect.right + gap - parentRect.left;
      width = Math.min(tracerRect.width, rightSpace);
    } else if (leftSpace >= minWidth) {
      width = Math.min(tracerRect.width, leftSpace);
      left = codeRect.left - gap - width - parentRect.left;
    } else {
      return;
    }
    tracer.style.setProperty('left', `${Math.round(left)}px`, 'important');
    tracer.style.setProperty('right', 'auto', 'important');
    tracer.style.setProperty('width', `${Math.round(width)}px`, 'important');
  }

  function openWindow(windowId, options = {}) {
    const win = document.getElementById(windowId);
    if (!win) return;
    const roomBridge = window.boostudyLessonControl;
    if (trainerOsConfig.room_mode && !options.remote && !canUserInteractWindow(windowId)) return;

    const dockIcon = document.getElementById(`dock-icon-${windowId}`) || document.querySelector(`.room-dock-icon[data-window-id="${windowId}"]`);
    dockIcon?.classList.add('is-active');

    if (options.instant) {
      win.style.removeProperty('display');
      win.style.display = 'flex';
      win.classList.remove('hidden', 'pointer-events-none', 'window-minimized');
      win.style.pointerEvents = 'auto';
      win.style.opacity = '1';
      win.style.transform = 'none';
      win.style.transition = 'none';
      win.dataset.isMinimized = 'false';
      if (windowId === 'tracer-window') placeTracerBesideCode(win);
      windowManager.bringToFront(win);
      return;
    }

    win.style.removeProperty('display');
    win.style.display = 'flex';
    win.classList.remove('hidden', 'pointer-events-none', 'window-minimized');
    win.style.pointerEvents = 'auto';

    if (trainerOsConfig.room_mode) {
      // Scaling a large translucent layer forces browser compositing and makes
      // the editor behind it look blurred. Room windows use a crisp fade only.
      win.style.transition = 'opacity 0.16s ease';
      win.style.opacity = '0';
      win.style.transform = 'none';
      void win.offsetHeight;
      win.style.opacity = '1';
    } else {
      // Keep the original trainer animation outside of the lesson room.
      win.style.opacity = '0';
      win.style.transform = 'scale(0.92) translateY(15px)';
      void win.offsetHeight;
      win.style.transition = 'transform 0.28s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.22s ease';
      win.style.opacity = '1';
      win.style.transform = 'scale(1) translateY(0)';
    }
    win.dataset.isMinimized = 'false';
    if (trainerOsConfig.room_mode && !options.remote) windowManager.saveWindowVisibility(win, true);

    windowManager.bringToFront(win, { remote: Boolean(options.remote) });
    windowManager.ensureRoomWindowAccessible(win);
    if (windowId === 'chat-window') window.lessonOsChat?.refresh();
    if (windowId === 'video-window') window.lessonLivekit?.openWindow();
    if (windowId === 'code-window') {
      if (!window.BooTracer?.isOpen) {
        const tracerPanel = document.getElementById('editor-tracer-panel');
        if (tracerPanel) {
          tracerPanel.classList.add('hidden');
          tracerPanel.style.display = 'none';
        }
        win.classList.remove('is-tracer-docked');
      }
      const editorContainer = document.getElementById('editor-canvas-container');
      if (editorContainer) {
        editorContainer.style.display = 'flex';
        editorContainer.style.flex = '1 1 auto';
        editorContainer.style.minHeight = '180px';
      }
      window.BooCodeEditor?.requestMeasure?.();
    }
    if (windowId === 'tracer-window') {
      const toggleBtn = document.getElementById('editor-tracer-toggle-btn');
      if (toggleBtn) {
        toggleBtn.classList.add('is-active', 'ring-2', 'ring-cyan-400');
      }
      if (window.BooTracer) {
        if (!window.BooTracer.isDetached) {
          window.BooTracer.isDetached = true;
          window.BooTracer.renderTracerShell();
        }
        window.BooTracer.ensureActive?.({ remote: Boolean(options.remote) });
      }
      placeTracerBesideCode(win);
      windowManager.ensureRoomWindowAccessible(win);
    }
    if (trainerOsConfig.room_mode && !options.remote && shouldSyncWindowAction(windowId)) {
      roomBridge?.sendUi?.({ kind: 'window', window_id: windowId, action: 'open', updated_at: Date.now() });
    }
  }

  window.openLessonCompletionPanel = function openLessonCompletionPanel() {
    const panel = document.getElementById('lesson-info-window');
    if (!panel) return;
    openWindow('lesson-info-window');
    panel.style.setProperty('width', `${Math.max(280, Math.min(520, window.innerWidth - 20))}px`, 'important');
    panel.style.setProperty('height', `${Math.max(320, Math.min(720, window.innerHeight - 90))}px`, 'important');
    panel.style.setProperty('left', '10px', 'important');
    panel.style.setProperty('right', 'auto', 'important');
    windowManager.ensureRoomWindowAccessible(panel);
    panel.classList.add('lesson-info-details-open');
    requestAnimationFrame(() => {
      const closeRoomButton = document.getElementById('lesson-room-close-btn');
      const confirmationButton = document.getElementById('lesson-conducted-confirm-btn');
      const target = closeRoomButton && !closeRoomButton.disabled
        ? closeRoomButton
        : confirmationButton && !confirmationButton.disabled
          ? document.getElementById('lesson-conducted-confirm-check')
          : document.getElementById('lesson-room-work-state');
      target?.scrollIntoView({ block: 'center' });
    });
  };

  function switchRoomWorkMode(mode, options = {}) {
    if (!trainerOsConfig.room_mode) return;

    if (document.getElementById('trainer-arena-view')?.classList.contains('lesson-os-ready')) {
      if (mode === 'code') openWindow('code-window', options);
      else document.getElementById('whiteboard-canvas-viewport')?.focus();
      return;
    }

    const roomBridge = window.boostudyLessonControl;
    if (!options.remote && !trainerOsConfig.is_studio_teacher && roomBridge && !roomBridge.canStudentMode?.()) return;

    const arena = document.getElementById('trainer-arena-view');
    const board = document.getElementById('canvas-window');
    if (!arena || !board) return;

    const isBoardMode = mode === 'board';
    arena.classList.toggle('room-board-mode', isBoardMode);

    document.querySelectorAll('.room-mode-button').forEach((button) => {
      const active = button.dataset.roomMode === (isBoardMode ? 'board' : 'code');
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });

    if (isBoardMode) {
      board.classList.remove('hidden', 'window-minimized', 'pointer-events-none');
      board.dataset.isMinimized = 'false';
      board.style.display = 'flex';
      board.style.opacity = '1';
      board.style.transform = 'none';
      board.style.pointerEvents = 'auto';
      windowManager.bringToFront(board);
    } else {
      board.classList.add('hidden');
      board.classList.remove('window-minimized', 'pointer-events-none');
      board.dataset.isMinimized = 'true';
      board.style.display = 'none';
      board.style.opacity = '';
      board.style.transform = '';
      board.style.pointerEvents = 'none';
    }
    if (!options.remote && trainerOsConfig.is_studio_teacher) roomBridge?.sendUi?.({ kind: 'mode', mode: isBoardMode ? 'board' : 'code' });
    if (window.boostudyWhiteboard?.sendStudentViewport) {
      window.boostudyWhiteboard.sendStudentViewport(true);
    }
  }

  function minimizeToDock(windowId, options = {}) {
    const windowEl = document.getElementById(windowId);
    const dockIconEl = document.getElementById(`dock-icon-${windowId}`) || document.querySelector(`.room-dock-icon[data-window-id="${windowId}"]`);
    if (!windowEl) return;
    const roomBridge = window.boostudyLessonControl;
    if (trainerOsConfig.room_mode && !options.remote && !canUserInteractWindow(windowId)) return;
    if (trainerOsConfig.room_mode && !options.remote && shouldSyncWindowAction(windowId)) {
      roomBridge?.sendUi?.({ kind: 'window', window_id: windowId, action: 'minimize', updated_at: Date.now() });
    }
    if (windowId === 'terminal-window' && (trainerOsConfig.is_studio_teacher || (window.state && window.state.role === 'teacher')) && !options.remote) {
      roomBridge?.sendUi?.({
        kind: 'terminal_close',
        updated_at: Date.now(),
        page_id: window.BooCanvasOverlay?.getActivePageId?.() || window.state?.currentPageId || 'page_1',
      });
      window.dispatchEvent(new CustomEvent('boostudy:terminal-close'));
    }
    if (trainerOsConfig.room_mode && !options.remote) windowManager.saveWindowVisibility(windowEl, false);
    dockIconEl?.classList.remove('is-active');

    if (windowId === 'tracer-window') {
      const toggleBtn = document.getElementById('editor-tracer-toggle-btn');
      if (toggleBtn) {
        toggleBtn.classList.remove('is-active', 'ring-2', 'ring-cyan-400');
      }
      window.BooTracer?.onWindowMinimized?.();
    }

    if (options.instant) {
      windowEl.dataset.isMinimized = 'true';
      windowEl.style.opacity = '0';
      windowEl.style.display = 'none';
      windowEl.style.pointerEvents = 'none';
      windowEl.classList.add('hidden', 'window-minimized');
      return;
    }

    if (!dockIconEl) {
      windowEl.dataset.isMinimized = 'true';
      windowEl.style.opacity = '0';
      windowEl.style.pointerEvents = 'none';
      windowEl.classList.add('window-minimized');
      setTimeout(() => {
        if (windowEl.dataset.isMinimized === 'true') {
          windowEl.classList.add('hidden');
          windowEl.style.setProperty('display', 'none', 'important');
        }
      }, 160);
      return;
    }

    const winRect = windowEl.getBoundingClientRect();
    const iconRect = dockIconEl.getBoundingClientRect();

    const targetX = (iconRect.left + iconRect.width / 2) - (winRect.left + winRect.width / 2);
    const targetY = (iconRect.top + iconRect.height / 2) - (winRect.top + winRect.height / 2);

    if (trainerOsConfig.room_mode) {
      windowEl.dataset.isMinimized = 'true';
      windowEl.style.transition = 'opacity 0.14s ease';
      windowEl.style.opacity = '0';
      windowEl.style.pointerEvents = 'none';
      windowEl.classList.add('hidden');
      windowEl.style.setProperty('display', 'none', 'important');
      windowEl.style.transform = 'none';
      return;
    }

    windowEl.style.transition = 'transform 0.35s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.25s ease';
    windowEl.style.transform = `translate3d(${targetX}px, ${targetY}px, 0) scale(0.05) skewX(-6deg)`;
    windowEl.style.opacity = '0';
    windowEl.style.pointerEvents = 'none';

    setTimeout(() => {
      windowEl.classList.add('hidden');
      windowEl.style.setProperty('display', 'none', 'important');
      windowEl.dataset.isMinimized = 'true';
    }, 350);
  }

  function restoreFromDock(windowId) {
    openWindow(windowId);
  }

  function closeWindow(windowId) {
    if (trainerOsConfig.room_mode && !canUserInteractWindow(windowId)) return;
    if (trainerOsConfig.room_mode && windowId === 'canvas-window') {
      switchRoomWorkMode('code');
      return;
    }
    minimizeToDock(windowId);
  }

  function minimizeWindow(windowId) {
    if (trainerOsConfig.room_mode && !canUserInteractWindow(windowId)) return;
    if (trainerOsConfig.room_mode && windowId === 'canvas-window') {
      switchRoomWorkMode('code');
      return;
    }
    minimizeToDock(windowId);
  }

  function toggleMaximizeWindow(windowId) {
    const el = document.getElementById(windowId);
    if (!el) return;
    if (trainerOsConfig.room_mode && !canUserInteractWindow(windowId)) return;

    windowManager.bringToFront(el);
    if (trainerOsConfig.room_mode) {
      const parent = el.parentElement;
      const top = windowManager.getRoomWindowTopLimit(parent);
      if (el.dataset.isMaximized === 'true') {
        const original = JSON.parse(el.dataset.originalRect || '{}');
        if (original.width) {
          el.style.setProperty('left', `${original.left}px`, 'important');
          el.style.setProperty('top', `${original.top}px`, 'important');
          el.style.setProperty('width', `${original.width}px`, 'important');
          el.style.setProperty('height', `${original.height}px`, 'important');
        }
        el.dataset.isMaximized = 'false';
      } else {
        const parentRect = parent.getBoundingClientRect();
        const rect = el.getBoundingClientRect();
        el.dataset.originalRect = JSON.stringify({ left: rect.left - parentRect.left, top: rect.top - parentRect.top, width: rect.width, height: rect.height });
        el.dataset.isMaximized = 'true';
        el.style.setProperty('left', '10px', 'important');
        el.style.setProperty('top', `${top}px`, 'important');
        el.style.setProperty('width', `${Math.max(280, parent.clientWidth - 20)}px`, 'important');
        el.style.setProperty('height', `${Math.max(180, parent.clientHeight - top - 92)}px`, 'important');
      }
      el.style.setProperty('right', 'auto', 'important');
      el.style.setProperty('bottom', 'auto', 'important');
      el.style.setProperty('max-height', 'none', 'important');
      windowManager.saveWindowLayout(el, { broadcast: true });
      return;
    }
    if (el.dataset.isMaximized === 'true') {
      el.dataset.isMaximized = 'false';
      el.style.width = el.dataset.origWidth || '';
      el.style.height = el.dataset.origHeight || '';
      el.style.maxHeight = el.dataset.origMaxHeight || '60vh';
    } else {
      el.dataset.origWidth = el.style.width || el.offsetWidth + 'px';
      el.dataset.origHeight = el.style.height || el.offsetHeight + 'px';
      el.dataset.origMaxHeight = el.style.maxHeight || '60vh';
      el.dataset.isMaximized = 'true';
      el.style.width = 'calc(100% - 80px)';
      el.style.height = '85vh';
      el.style.maxHeight = '85vh';
    }
  }

  function toggleDockWindow(windowId) {
    const windowEl = document.getElementById(windowId);
    if (!windowEl) return;
    if (trainerOsConfig.room_mode && !canUserInteractWindow(windowId)) {
      const mode = window.boostudyLessonControl?.getControl?.()?.windows_mode || 'teacher';
      window.boostudyLessonControl?.showReaction?.(mode === 'student' ? 'Этим окном управляет ученик' : 'Этим окном управляет преподаватель');
      return;
    }

    if (windowEl.classList.contains('hidden') || windowEl.dataset.isMinimized === 'true' || windowEl.style.opacity === '0') {
      openWindow(windowId);
    } else if (!windowEl.classList.contains('is-window-active')) {
      windowManager.bringToFront(windowEl);
    } else {
      minimizeToDock(windowId);
    }
  }

  function toggleBooAICopilot() {
    if (trainerOsConfig.homework_mode) return;
    const popover = document.getElementById('booai-popover');
    if (popover) {
      if (popover.classList.contains('hidden')) {
        popover.classList.remove('hidden');
        windowManager.bringToFront(popover);
      } else {
        popover.classList.add('hidden');
      }
    }
  }



  // Explicit window assignments for HTML inline events
  window.switchTrainerMode = switchTrainerMode;
  window.switchRoomWorkMode = switchRoomWorkMode;
  window.openWindow = openWindow;
  window.closeWindow = closeWindow;
  window.minimizeWindow = minimizeWindow;
  window.toggleMaximizeWindow = toggleMaximizeWindow;
  window.toggleDockWindow = toggleDockWindow;
  window.toggleBooAICopilot = toggleBooAICopilot;

  // Keep room mode switching functional even when inline handlers are disabled by the host page policy.
  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('.room-mode-button[data-room-mode]');
    if (!button) return;
    event.preventDefault();
    switchRoomWorkMode(button.dataset.roomMode);
  });

  // ----------------------------------------------------------------------
  // 5. ЖИВОЙ ВЫЕЗДНОЙ САЙДБАР (Drawer Panel)
  // ----------------------------------------------------------------------
  let activeToolName = 'explorer';
  function toggleSidebarDrawer(toolName, element) {
    const drawer = document.getElementById('sidebar-drawer-panel');
    const arena = document.getElementById('trainer-arena-view');
    const contents = document.querySelectorAll('.drawer-tab-content');

    if (element) {
      const tools = document.querySelectorAll('#sidebar-tools-palette .sidebar-tool');
      tools.forEach(t => t.classList.remove('text-indigo-600'));
      element.classList.add('text-indigo-600');
    }

    if (drawer.classList.contains('translate-x-0') && activeToolName === toolName) {
      drawer.classList.remove('translate-x-0');
      drawer.classList.add('-translate-x-full');
      arena?.classList.remove('sidebar-drawer-open');
      element?.setAttribute('aria-expanded', 'false');
      return;
    }

    activeToolName = toolName;
    contents.forEach(c => c.classList.add('hidden'));

    const targetContent = document.getElementById(`drawer-content-${toolName}`);
    if (targetContent) {
      targetContent.classList.remove('hidden');
    }

    drawer.classList.remove('-translate-x-full');
    drawer.classList.add('translate-x-0');
    arena?.classList.add('sidebar-drawer-open');
    element?.setAttribute('aria-expanded', 'true');
  }

  // ----------------------------------------------------------------------
