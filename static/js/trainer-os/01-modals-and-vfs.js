  // ----------------------------------------------------------------------
  // 0. GLASS OS CUSTOM MODALS SYSTEM (Complete replacement of prompt, alert, confirm)
  // ----------------------------------------------------------------------
  let currentGlassModalResolver = null;

  function openGlassModal() {
    const overlay = document.getElementById('glass-modal-overlay');
    const box = document.getElementById('glass-modal-box');
    if (!overlay || !box) return;

    overlay.classList.remove('hidden', 'pointer-events-none');
    requestAnimationFrame(() => {
      overlay.classList.remove('opacity-0');
      box.classList.remove('scale-95');
      box.classList.add('scale-100');
    });
  }

  function closeGlassModal() {
    const overlay = document.getElementById('glass-modal-overlay');
    const box = document.getElementById('glass-modal-box');
    if (!overlay || !box) return;

    overlay.classList.add('opacity-0');
    box.classList.remove('scale-100');
    box.classList.add('scale-95');

    setTimeout(() => {
      overlay.classList.add('hidden', 'pointer-events-none');
      if (currentGlassModalResolver) {
        currentGlassModalResolver(null);
        currentGlassModalResolver = null;
      }
    }, 200);
  }

  function showGlassPrompt({ title, placeholder, initialValue, onConfirm }) {
    document.getElementById('glass-modal-title').textContent = title || 'Ввод данных';
    const msgEl = document.getElementById('glass-modal-message');
    msgEl.classList.add('hidden');

    const inputWrap = document.getElementById('glass-modal-input-wrap');
    const inputEl = document.getElementById('glass-modal-input');
    const previewWrap = document.getElementById('glass-modal-preview-wrap');

    inputWrap.classList.remove('hidden');
    previewWrap.classList.add('hidden');

    inputEl.placeholder = placeholder || '';
    inputEl.value = initialValue || '';

    const confirmBtn = document.getElementById('glass-modal-btn-confirm');
    const cancelBtn = document.getElementById('glass-modal-btn-cancel');
    cancelBtn.classList.remove('hidden');
    cancelBtn.className = 'px-4 py-2 rounded-xl text-xs font-bold text-slate-600 bg-slate-100 hover:bg-slate-200 border border-slate-200/80 cursor-pointer transition-all active:translate-y-0.5 shadow-sm';
    cancelBtn.textContent = 'Отмена';
    confirmBtn.className = 'px-4 py-2 rounded-xl text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-700 shadow-sm border border-indigo-500 cursor-pointer transition-all active:translate-y-0.5';
    confirmBtn.textContent = 'Сохранить';

    confirmBtn.onclick = () => {
      const val = inputEl.value;
      closeGlassModal();
      if (onConfirm) onConfirm(val);
    };

    inputEl.onkeydown = (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        confirmBtn.click();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        closeGlassModal();
      }
    };

    openGlassModal();
    setTimeout(() => { inputEl.focus(); inputEl.select(); }, 60);
  }

  function showGlassConfirm({ title, message, confirmText, confirmDanger, onConfirm }) {
    document.getElementById('glass-modal-title').textContent = title || 'Подтверждение';
    const msgEl = document.getElementById('glass-modal-message');
    msgEl.textContent = message || '';
    msgEl.classList.remove('hidden');

    document.getElementById('glass-modal-input-wrap').classList.add('hidden');
    document.getElementById('glass-modal-preview-wrap').classList.add('hidden');

    const confirmBtn = document.getElementById('glass-modal-btn-confirm');
    const cancelBtn = document.getElementById('glass-modal-btn-cancel');
    cancelBtn.classList.remove('hidden');
    cancelBtn.className = 'px-4 py-2 rounded-xl text-xs font-bold text-slate-600 bg-slate-100 hover:bg-slate-200 border border-slate-200/80 cursor-pointer transition-all active:translate-y-0.5 shadow-sm';
    cancelBtn.textContent = 'Отмена';
    confirmBtn.className = confirmDanger !== false
      ? 'px-4 py-2 rounded-xl text-xs font-bold text-white bg-rose-600 hover:bg-rose-700 shadow-sm border border-rose-500 cursor-pointer transition-all active:translate-y-0.5'
      : 'px-4 py-2 rounded-xl text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-700 shadow-sm border border-indigo-500 cursor-pointer transition-all active:translate-y-0.5';
    confirmBtn.textContent = confirmText || (confirmDanger !== false ? 'Удалить' : 'Подтвердить');

    confirmBtn.onclick = () => {
      closeGlassModal();
      if (onConfirm) onConfirm(true);
    };

    openGlassModal();
  }

  function showGlassAlert({ title, message }) {
    document.getElementById('glass-modal-title').textContent = title || 'Уведомление';
    const msgEl = document.getElementById('glass-modal-message');
    msgEl.textContent = message || '';
    msgEl.classList.remove('hidden');

    document.getElementById('glass-modal-input-wrap').classList.add('hidden');
    document.getElementById('glass-modal-preview-wrap').classList.add('hidden');

    const cancelBtn = document.getElementById('glass-modal-btn-cancel');
    cancelBtn.classList.add('hidden');

    const confirmBtn = document.getElementById('glass-modal-btn-confirm');
    confirmBtn.className = 'px-4 py-2 rounded-xl text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-700 shadow-sm border border-indigo-500 cursor-pointer transition-all active:translate-y-0.5';
    confirmBtn.textContent = 'ОК';
    confirmBtn.onclick = () => {
      closeGlassModal();
    };

    openGlassModal();
  }

  function showGlassPreview({ title, code, onConfirm }) {
    document.getElementById('glass-modal-title').textContent = title || 'Предпросмотр снимка';
    document.getElementById('glass-modal-message').classList.add('hidden');
    document.getElementById('glass-modal-input-wrap').classList.add('hidden');

    const previewWrap = document.getElementById('glass-modal-preview-wrap');
    const previewCode = document.getElementById('glass-modal-preview-code');
    previewWrap.classList.remove('hidden');
    previewCode.textContent = code || '';

    const cancelBtn = document.getElementById('glass-modal-btn-cancel');
    cancelBtn.classList.remove('hidden');
    cancelBtn.textContent = 'Закрыть';

    const confirmBtn = document.getElementById('glass-modal-btn-confirm');
    confirmBtn.textContent = 'Загрузить в файл';
    confirmBtn.onclick = () => {
      closeGlassModal();
      if (onConfirm) onConfirm();
    };

    openGlassModal();
  }

  // Keyboard accessibility for modal (Enter confirm, Escape close)
  document.addEventListener('keydown', (e) => {
    const overlay = document.getElementById('glass-modal-overlay');
    if (overlay && !overlay.classList.contains('hidden')) {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeGlassModal();
      } else if (e.key === 'Enter') {
        const inputWrap = document.getElementById('glass-modal-input-wrap');
        if (!inputWrap.classList.contains('hidden') || e.target.id === 'glass-modal-input') {
          e.preventDefault();
          document.getElementById('glass-modal-btn-confirm').click();
        }
      }
    }
  });

  window.openGlassModal = openGlassModal;
  window.closeGlassModal = closeGlassModal;
  window.showGlassPrompt = showGlassPrompt;
  window.showGlassConfirm = showGlassConfirm;
  window.showGlassAlert = showGlassAlert;
  window.showGlassPreview = showGlassPreview;


  // ----------------------------------------------------------------------
  // 1. VIRTUAL FILE SYSTEM (VFS) & EXPLORER MANAGER
  // ----------------------------------------------------------------------
  const trainerOsConfig = (() => {
    try {
      return JSON.parse(document.getElementById('trainer-os-config')?.textContent || '{}');
    } catch (error) {
      return {};
    }
  })();
  window.trainerOsConfig = trainerOsConfig;
  const lessonRoomKeyboard = (() => {
    if (!trainerOsConfig.room_mode || trainerOsConfig.homework_mode || trainerOsConfig.review_mode) return null;

    let context = document.getElementById('trainer-arena-view')?.classList.contains('room-board-mode')
      ? 'board'
      : 'code';
    const nodeContext = (node) => {
      const target = node instanceof Element ? node : node?.parentElement;
      if (!target) return null;
      const windowEl = target.closest('.glass-os-window');
      if (windowEl?.id === 'code-window' || target.closest('.monaco-editor, .cm-editor')) return 'code';
      if (windowEl?.id === 'terminal-window' || target.closest('.terminal-container, .terminal-input')) return 'terminal';
      if (windowEl?.id === 'notes-window') return 'notes';
      if (target.closest('input, textarea, select, [contenteditable="true"]')) return 'text';
      const dockItem = target.closest('#board-dock [data-window-id], .board-dock [data-window-id], .room-dock-icon[data-window-id], #dock-icon-code-window, #dock-icon-terminal-window, #dock-icon-notes-window');
      if (dockItem) {
        const windowId = dockItem.dataset.windowId || dockItem.id?.replace('dock-icon-', '');
        if (windowId === 'code-window') return 'code';
        if (windowId === 'terminal-window') return 'terminal';
        if (windowId === 'notes-window') return 'notes';
        return 'window';
      }
      if (target.closest('#canvas-window, .boo-canvas-overlay, .boo-canvas-toolbar, #whiteboard-canvas-viewport, #reference-canvas-viewport, #board-tool-rail, #board-command-bar, #board-workspace-shell')) return 'board';
      if (windowEl) return 'window';
      return null;
    };
    const api = {
      setContext(next) {
        if (next) context = next;
      },
      getContext: () => context,
      isRoomMode: () => true,
      isBoardActive: () => context === 'board',
      blocksBoardHotkeys: () => context !== 'board',
      treatsTargetAsText: (target) => {
        const el = target instanceof Element ? target : target?.parentElement;
        return Boolean(el?.closest('.boo-canvas-text-editor, [data-board-text-editor]'));
      },
    };
    window.lessonRoomKeyboard = api;

    window.addEventListener('pointerdown', (event) => {
      const next = nodeContext(event.target);
      if (next) api.setContext(next);
    }, true);
    window.addEventListener('focusin', (event) => {
      const next = nodeContext(event.target);
      if (next) api.setContext(next);
    }, true);
    window.addEventListener('keydown', (event) => {
      if (context !== 'board') return;
      const command = event.ctrlKey || event.metaKey;
      const key = (event.key || '').toLowerCase();
      if (command && !event.altKey && ['z', 'я', 'y', 'н'].includes(key)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (key === 'y' || key === 'н' || event.shiftKey) window.BooCanvasOverlay?.redo?.();
        else window.BooCanvasOverlay?.undo?.();
        return;
      }
      if (command && !event.altKey && (key === 'enter' || key === 'k')) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      if (event.code === 'Space') event.preventDefault();
      const target = event.target instanceof Element ? event.target : event.target?.parentElement;
      if (target?.closest('input, textarea, select, [contenteditable="true"]') && !api.treatsTargetAsText(target)) {
        event.preventDefault();
      }
    }, true);
    return api;
  })();
  window.__pocketOsFeatureEnabled = Boolean(trainerOsConfig.pocket_os_enabled);
  let sandboxApplyingPageState = false;

  const configuredRoomStarterCode = (trainerOsConfig.room_mode && typeof trainerOsConfig.starter_code === 'string')
    ? trainerOsConfig.starter_code.trim()
    : '';
  const roomStarterCode = trainerOsConfig.homework_mode ? configuredRoomStarterCode : (configuredRoomStarterCode || (trainerOsConfig.room_mode
    ? `# ${trainerOsConfig.lesson_topic || 'Комната урока'}\n\n# Начни решение здесь\n`
    : ''));

  const storedWs = trainerOsConfig.room_os_workspace || {};
  // Hydrate initial code revision from server snapshot so room_mode never sends base_revision: 0
  // when the server already has a newer revision for this page.
  let currentRevision = Number(storedWs.revision || storedWs.version || (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode ? 0 : 1));
  window.pageRevisionStore = window.pageRevisionStore || {};
  if (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && currentRevision > 0) {
    const _initPid = trainerOsConfig.sandbox_initial_page_id || storedWs.page_id || 'page_1';
    window.pageRevisionStore[_initPid] = Math.max(Number(window.pageRevisionStore[_initPid] || 0), currentRevision);
  }
  let restoredVfsEmergencyBackup = false;
  let localCodeEditedSinceLoad = false;

  let virtualFS = trainerOsConfig.sandbox_mode ? { 'main.py': '' } : {
    'main.py': roomStarterCode || `# ----------------------------------------------------------------------\n# BooStudy Glass OS: Решение задачи КЕГЭ №27B (Кольцевой буфер)\n# ----------------------------------------------------------------------\nfrom typing import List\n\ndef solve_27b(filename: str) -> int:\n    with open(filename) as f:\n        n = int(f.readline())\n        # Считываем первые 5 элементов в кольцевой буфер\n        buf = [int(f.readline()) for _ in range(5)]\n        # Массив максимальных значений для остатков деления на 43\n        rem_max = [0] * 43\n        max_sum = 0\n\n        for _ in range(n - 5):\n            val = int(f.readline())\n            leaving = buf.pop(0)\n            buf.append(val)\n            rem_max[leaving % 43] = max(rem_max[leaving % 43], leaving)\n\n            needed = (43 - (val % 43)) % 43\n            if rem_max[needed] > 0:\n                max_sum = max(max_sum, val + rem_max[needed])\n\n        return max_sum\n\n# Точка входа в программу\nans = solve_27b('27_B.txt')\nprint("Результат 27B:", ans)`,

    '27_A.txt': `100\n15\n86\n129\n43\n90\n215\n300\n444\n12\n98\n105\n320\n67\n89\n143\n555\n234\n876\n543`,

    '27_B.txt': `1000\n984000\n210\n430\n860\n984210\n12345\n67890\n11111\n22222\n33333\n44444\n55555\n66666\n77777`
  };

  let openTabs = (trainerOsConfig.sandbox_mode || trainerOsConfig.room_mode) ? ['main.py'] : ['main.py', '27_A.txt', '27_B.txt'];
  let activeFileName = 'main.py';
  window.activeFileName = activeFileName;

  const serverDeletedFiles = Array.isArray(storedWs.deleted_files) ? storedWs.deleted_files : [];
  window.deletedFileNames = new Set(serverDeletedFiles);

  const isHwModeInitial = Boolean(trainerOsConfig.homework_mode || trainerOsConfig.review_mode);
  if (isHwModeInitial) {
    delete virtualFS['27_A.txt'];
    delete virtualFS['27_B.txt'];
    const hwWs = trainerOsConfig.homework_workspace || {};
    const hwCode = (hwWs.has_saved_code || (hwWs.code !== null && hwWs.code !== undefined))
      ? (hwWs.code || '')
      : (hwWs.starter_code || roomStarterCode || '');
    virtualFS = { 'main.py': hwCode };
    openTabs = ['main.py'];
    activeFileName = 'main.py';
  } else if (trainerOsConfig.room_mode) {
    if (storedWs.files && typeof storedWs.files === 'object' && Object.keys(storedWs.files).length > 0) {
      virtualFS = { ...storedWs.files };
      window.deletedFileNames.forEach(df => delete virtualFS[df]);
      if (Array.isArray(storedWs.open_tabs) && storedWs.open_tabs.length > 0) {
        openTabs = storedWs.open_tabs.filter((t) => typeof t === 'string' && virtualFS.hasOwnProperty(t) && !window.deletedFileNames.has(t));
        if (!openTabs.length) openTabs = Object.keys(virtualFS).slice(0, 1);
      } else {
        openTabs = Object.keys(virtualFS).slice(0, 1);
      }
      activeFileName = (storedWs.active_file && virtualFS.hasOwnProperty(storedWs.active_file) && !window.deletedFileNames.has(storedWs.active_file))
        ? storedWs.active_file
        : (openTabs[0] || 'main.py');
    } else {
      delete virtualFS['27_A.txt'];
      delete virtualFS['27_B.txt'];
      if (trainerOsConfig.homework_mode) virtualFS['main.py'] = roomStarterCode;
      else if (roomStarterCode) virtualFS['main.py'] = roomStarterCode;
    }
  }

    const initialRoomPageId = String(trainerOsConfig.sandbox_initial_page_id || 'page_1');
    const activeStashKey = (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)
      ? ('boostudy_vfs_backup_hw_' + (trainerOsConfig.homework_workspace?.submission_id || '0') + '_' + (trainerOsConfig.homework_workspace?.assignment_task_id || '0') + '_' + (trainerOsConfig.user_id || 'anon'))
      : (trainerOsConfig.lesson_id ? ('boostudy_vfs_backup_' + trainerOsConfig.lesson_id + '_' + (trainerOsConfig.user_id || 'anon') + (trainerOsConfig.room_mode ? '_' + initialRoomPageId : '')) : null);

    if (activeStashKey) {
      try {
        let localStashRaw = localStorage.getItem(activeStashKey);
        if (!localStashRaw && trainerOsConfig.lesson_id && !trainerOsConfig.room_mode) {
          localStashRaw = localStorage.getItem('boostudy_vfs_backup_' + trainerOsConfig.lesson_id);
        }
        if (localStashRaw) {
          const localStash = JSON.parse(localStashRaw);
          const maxAge = 24 * 60 * 60 * 1000;
          const isExpired = localStash.ts && (Date.now() - Number(localStash.ts)) > maxAge;
          const serverRev = Number(storedWs.revision || storedWs.version || 0);
          const stashRev = Number(localStash.revision || 0);
          const backedMainCode = localStash.files && localStash.files['main.py'];
          const serverMainCode = storedWs.files && storedWs.files['main.py'] !== undefined
            ? storedWs.files['main.py'] : (storedWs.code || '');
          const roomDraftNeeded = trainerOsConfig.room_mode
            && localStash.page_id === initialRoomPageId
            && typeof backedMainCode === 'string'
            && backedMainCode.replace(/\r\n?/g, '\n') !== String(serverMainCode).replace(/\r\n?/g, '\n');

          // After a tab reload the original OT base is gone. Keep the local work
          // available as a draft instead of applying a blind full-file overwrite.
          if (roomDraftNeeded) {
            const draftKey = `lesson_${trainerOsConfig.lesson_id}_${initialRoomPageId}_draft_main.py`;
            if (localStorage.getItem(draftKey) === null) localStorage.setItem(draftKey, backedMainCode);
          }

          // Server Revision Supremacy: do not overwrite newer server revisions with older local backups
          if (!roomDraftNeeded && !isExpired && (!trainerOsConfig.room_mode || localStash.page_id === initialRoomPageId) && stashRev >= serverRev && localStash.files && Object.keys(localStash.files).length > 0) {
            if (!storedWs.updated_at || (localStash.ts && localStash.ts > Number(storedWs.updated_at))) {
              const purged = { ...localStash.files };
              if (window.deletedFileNames) {
                window.deletedFileNames.forEach(df => delete purged[df]);
              }
              if (storedWs.files && typeof storedWs.files === 'object') {
                for (const fn of Object.keys(purged)) {
                  if (fn !== 'main.py' && storedWs.files[fn] === undefined) {
                    delete purged[fn];
                  }
                }
              }
              virtualFS = purged;
              restoredVfsEmergencyBackup = true;
              if (Array.isArray(localStash.open_tabs) && localStash.open_tabs.length) {
                openTabs = localStash.open_tabs.filter(t => !window.deletedFileNames?.has(t) && virtualFS.hasOwnProperty(t));
                if (!openTabs.length) openTabs = ['main.py'];
              }
              if (localStash.active_file && virtualFS[localStash.active_file] && !window.deletedFileNames?.has(localStash.active_file)) {
                activeFileName = localStash.active_file;
              } else {
                activeFileName = openTabs[0] || 'main.py';
              }
              if (localStash.revision && !trainerOsConfig.room_mode) currentRevision = Math.max(currentRevision, stashRev);
            }
          }
        }
      } catch (e) {}
    }

  if (isHwModeInitial) {
    virtualFS = { 'main.py': virtualFS['main.py'] || '' };
    openTabs = ['main.py'];
    activeFileName = 'main.py';
  }

  try {
    Object.defineProperty(window, 'virtualFS', {
      get() { return virtualFS; },
      set(val) { virtualFS = val; },
      configurable: true
    });
  } catch (_) {
    window.virtualFS = virtualFS;
  }

  function getSandboxActivePageId() {
    return String(window.whiteboardState?.currentPageId || window.activeLessonPageId || trainerOsConfig.sandbox_initial_page_id || '');
  }

  function getSandboxFileState() {
    const files = {};
    Object.entries(virtualFS || {}).forEach(([name, content]) => {
      if (typeof name === 'string' && typeof content === 'string') files[name] = content;
    });
    if (files['main.py'] === undefined) files['main.py'] = '';
    return {
      files,
      active_file: files[activeFileName] !== undefined ? activeFileName : 'main.py',
      open_tabs: openTabs.filter((name) => files[name] !== undefined),
    };
  }

  function dispatchSandboxFileState() {
    if (!trainerOsConfig.sandbox_mode || sandboxApplyingPageState) return;
    window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-input', {
      detail: { field: 'editor', value: getSandboxFileState(), pageId: getSandboxActivePageId() },
    }));
  }

  window.getSandboxPageEditorState = getSandboxFileState;

  window.applySandboxPageFiles = function(pageId, value) {
    const state = value && typeof value === 'object' ? value : {};
    const files = state.files && typeof state.files === 'object' && !Array.isArray(state.files)
      ? Object.fromEntries(Object.entries(state.files).filter(([name, content]) => typeof name === 'string' && typeof content === 'string'))
      : { 'main.py': String(state.code || '') };
    if (files['main.py'] === undefined) files['main.py'] = '';
    window.pageCodeStore = window.pageCodeStore || {};
    window.pageCodeStore[pageId] = files['main.py'];
    if (String(pageId) !== getSandboxActivePageId()) return;

    sandboxApplyingPageState = true;
    try {
      virtualFS = files;
      const nextTabs = Array.isArray(state.open_tabs) ? state.open_tabs.filter((name) => files[name] !== undefined) : [];
      openTabs = nextTabs.length ? nextTabs : ['main.py'];
      activeFileName = typeof state.active_file === 'string' && files[state.active_file] !== undefined
        ? state.active_file
        : (openTabs[0] || 'main.py');
      window.activeFileName = activeFileName;
      renderEditorTabs();
      renderExplorerFileList();
      switchEditorTab(null, activeFileName);
    } finally {
      sandboxApplyingPageState = false;
    }
  };

  try {
    Object.defineProperty(window, 'openTabs', {
      get() { return openTabs; },
      set(val) { openTabs = val; },
      configurable: true
    });
  } catch (_) {
    window.openTabs = openTabs;
  }
  window.getVirtualFS = () => virtualFS;

  function renderExplorerFileList() {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    const listContainer = document.getElementById('explorer-file-list');
    if (!listContainer) return;

    listContainer.innerHTML = `<div class="font-bold text-indigo-700 flex items-center gap-1.5 pb-1"><i class="ph-bold ph-folder"></i> ${trainerOsConfig.homework_mode ? 'HOMEWORK_WORKSPACE' : 'KEGE_27_WORKSPACE'}</div>`;

    Object.keys(virtualFS).forEach(filename => {
      const isSelected = (filename === activeFileName);
      const fileDiv = document.createElement('div');
      fileDiv.className = `pl-4 py-1.5 rounded-lg cursor-pointer flex items-center justify-between gap-2 transition-colors ${isSelected ? 'bg-indigo-100/70 text-indigo-900 font-bold' : 'text-slate-600 hover:bg-slate-200/60 hover:text-slate-900'
        }`;

      let iconClass = 'ph-file-text text-slate-500';
      if (filename.endsWith('.py')) iconClass = 'ph-file-code text-indigo-600';
      else if (filename.endsWith('.txt')) iconClass = 'ph-file-text text-amber-600';

      fileDiv.innerHTML = `
        <div onclick="openFileFromExplorer('${filename}')" class="flex items-center gap-2 flex-1">
          <i class="ph-bold ${iconClass}"></i>
          <span>${filename}</span>
        </div>
        ${filename !== 'main.py' ? `<span onclick="deleteFileFromVFS(event, '${filename}')" class="text-slate-400 hover:text-rose-600 px-1 text-[10px]" title="Удалить файл с диска"><i class="ph-bold ph-trash"></i></span>` : ''}
      `;
      listContainer.appendChild(fileDiv);
    });
  }

  function renderEditorTabs() {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    const tabsList = document.getElementById('editor-tabs-list');
    if (!tabsList) return;

    if (trainerOsConfig?.sandbox_mode) {
      tabsList.setAttribute('role', 'tablist');
      tabsList.setAttribute('aria-label', 'Файлы кода');
    }

    tabsList.innerHTML = '';
    openTabs.forEach(filename => {
      const isActive = (filename === activeFileName);
      const tabEl = document.createElement('div');
      tabEl.id = `tab-${filename}`;
      tabEl.className = `editor-tab group ${isActive
          ? 'active bg-white text-indigo-600 font-semibold border-t-2 border-indigo-600 border-x border-slate-200/80 shadow-xs rounded-t-xl px-3.5 py-2'
          : 'bg-transparent text-slate-500 hover:text-slate-800 hover:bg-slate-200/50 border-t-2 border-transparent px-3.5 py-2 rounded-t-xl transition-colors'
        } flex items-center gap-2 cursor-pointer select-none text-xs`;
      if (trainerOsConfig?.sandbox_mode) {
        tabEl.setAttribute('role', 'tab');
        tabEl.setAttribute('aria-selected', String(isActive));
        tabEl.setAttribute('aria-label', `${filename}${isActive ? ', текущий файл' : ''}`);
        tabEl.setAttribute('tabindex', isActive ? '0' : '-1');
        tabEl.dataset.filename = filename;
      }

      let icon = '<i class="ph-bold ph-file-text"></i>';
      if (filename.endsWith('.py')) icon = '<i class="ph-bold ph-file-code text-indigo-600"></i>';

      const isTeacher = Boolean(trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher' || window.boostudyLessonControl?.getRole?.() === 'teacher');
      const canEdit = trainerOsConfig?.sandbox_mode
        ? trainerOsConfig.sandbox_readonly === false
        : isTeacher || Boolean(window.boostudyLessonControl?.canEditCode?.());
      const canClose = openTabs.length > 1;

      tabEl.innerHTML = `
        <span class="flex items-center gap-1.5 tab-name-container" onclick="if (!this.querySelector('.tab-rename-input')) switchEditorTab(this.closest('.editor-tab'), '${escapeHtml(filename)}')">
          ${icon}
          <span class="tab-filename" title="Дважды кликните для переименования">${escapeHtml(filename)}</span>
        </span>
        ${canEdit && filename !== 'main.py' ? `
          <button type="button" class="tab-rename-btn opacity-60 hover:opacity-100 text-slate-400 hover:text-indigo-600 transition-opacity p-0.5 rounded text-[10px]" title="Переименовать файл" aria-label="Переименовать файл ${escapeHtml(filename)}" data-filename="${escapeHtml(filename)}" onclick="startTabRename(event, '${escapeHtml(filename)}')">
            <i class="ph-bold ph-pencil-simple"></i>
          </button>
          <button type="button" class="tab-delete-btn opacity-60 hover:opacity-100 text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition-all p-0.5 rounded text-[10px]" title="Удалить файл из проекта (удалит у всех участников)" aria-label="Удалить файл ${escapeHtml(filename)} из проекта" onclick="deleteFileFromVFS(event, '${escapeHtml(filename)}')">
            <i class="ph-bold ph-trash"></i>
          </button>
        ` : ''}
        ${canClose ? `<span onclick="closeEditorTab(event, '${escapeHtml(filename)}')" class="tab-close-btn text-slate-400 hover:text-slate-600 hover:bg-slate-100 rounded-md p-0.5 transition-colors text-[10px]" title="Закрыть вкладку (файл останется в проводнике)" aria-label="Закрыть вкладку ${escapeHtml(filename)}"><i class="ph-bold ph-x"></i></span>` : ''}
      `;

      tabEl.addEventListener('dblclick', (e) => {
        if (!e.target.closest('button, .ph-x, .tab-rename-input')) {
          startTabRename(e, filename);
        }
      });

      if (trainerOsConfig?.sandbox_mode) {
        const activateFileTab = (targetTab) => {
          const targetFilename = targetTab?.dataset.filename;
          if (!targetFilename) return;
          switchEditorTab(targetTab, targetFilename);
          requestAnimationFrame(() => document.getElementById(`tab-${targetFilename}`)?.focus());
        };
        tabEl.querySelector('.tab-name-container')?.addEventListener('click', () => {
          requestAnimationFrame(() => document.getElementById(`tab-${filename}`)?.focus());
        });
        tabEl.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            activateFileTab(tabEl);
            return;
          }
          const fileTabs = [...tabsList.querySelectorAll('.editor-tab')];
          const currentIndex = fileTabs.indexOf(tabEl);
          let nextIndex = null;
          if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % fileTabs.length;
          if (event.key === 'ArrowLeft') nextIndex = (currentIndex - 1 + fileTabs.length) % fileTabs.length;
          if (event.key === 'Home') nextIndex = 0;
          if (event.key === 'End') nextIndex = fileTabs.length - 1;
          if (nextIndex === null || !fileTabs[nextIndex]) return;
          event.preventDefault();
          activateFileTab(fileTabs[nextIndex]);
        });
      }

      tabsList.appendChild(tabEl);
    });

    // Кнопка быстрого добавления файла '+'
    const addBtn = document.createElement('button');
    addBtn.type = 'button';
    addBtn.id = 'editor-tabs-add-btn';
    addBtn.title = 'Создать новый файл кода или текста';
    addBtn.setAttribute('aria-label', 'Создать новый файл кода или текста');
    addBtn.className = 'h-7 w-7 my-auto mb-1 flex items-center justify-center rounded-lg text-slate-400 hover:text-indigo-600 hover:bg-white/90 border border-dashed border-slate-300 hover:border-indigo-400 hover:shadow-xs transition-all cursor-pointer text-xs shrink-0';
    addBtn.innerHTML = '<i class="ph-bold ph-plus"></i>';
    addBtn.onclick = () => promptCreateNewFile();
    tabsList.appendChild(addBtn);
  }

  function promptCreateNewFile() {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    const modal = document.getElementById('lesson-vfs-new-file-modal');
    const input = document.getElementById('lesson-vfs-new-filename-input');
    if (!modal || !input) return;
    const defaultName = `task_${openTabs.length + 1}.py`;
    input.value = defaultName;
    modal.classList.remove('hidden');
    setTimeout(() => {
      input.focus();
      const dotIdx = defaultName.lastIndexOf('.');
      input.setSelectionRange(0, dotIdx !== -1 ? dotIdx : defaultName.length);
    }, 50);

    input.onkeydown = (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        submitCreateNewFile();
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        closeNewFileModal();
      }
    };
  }

  function closeNewFileModal() {
    const modal = document.getElementById('lesson-vfs-new-file-modal');
    if (modal) modal.classList.add('hidden');
  }

  function setNewFileExtension(ext) {
    const input = document.getElementById('lesson-vfs-new-filename-input');
    if (!input) return;
    let val = input.value.trim();
    if (!val) {
      input.value = `solution${ext}`;
    } else {
      val = val.replace(/\.[a-zA-Z0-9]+$/, '');
      input.value = `${val}${ext}`;
    }
    input.focus();
  }

  function submitCreateNewFile() {
    const input = document.getElementById('lesson-vfs-new-filename-input');
    if (!input) return;
    let cleanName = input.value.trim();
    if (!cleanName) return;
    if (!cleanName.includes('.')) cleanName += '.py';

    closeNewFileModal();

    if (window.deletedFileNames) {
      window.deletedFileNames.delete(cleanName);
    }

    if (virtualFS[cleanName] !== undefined) {
      if (!openTabs.includes(cleanName)) openTabs.push(cleanName);
      switchEditorTab(null, cleanName);
      return;
    }

    const initCode = cleanName.endsWith('.py') ? `# ${cleanName}\n\n` : '';
    virtualFS[cleanName] = initCode;
    if (!openTabs.includes(cleanName)) openTabs.push(cleanName);
    activeFileName = cleanName;
    window.activeFileName = cleanName;

    const editorArea = document.getElementById('code-editor-textarea');
    if (editorArea) {
      editorArea.value = initCode;
      if (window.boostudyLessonControl?.canEditCode) {
        editorArea.readOnly = !window.boostudyLessonControl.canEditCode();
      }
    }
    updateCodeHighlight();
    updateStatusBarCursorPos();
    renderEditorTabs();
    renderExplorerFileList();
    if (typeof renderSourceControlList === 'function') renderSourceControlList();

    window.boostudyLessonControl?.createVfsFile?.(cleanName, initCode);
    if (trainerOsConfig.homework_mode) {
      window.dispatchEvent(new CustomEvent('boostudy:homework-code-input', { detail: { action: 'create', filename: cleanName } }));
    }
  }

  window.getActiveEditorFileName = () => activeFileName;
  window.addVirtualFSFile = function (rawName, content, options = {}) {
    const cleanName = String(rawName || '').trim().replace(/[\\/]/g, '_');
    if (!cleanName) return;
    const text = String(content ?? '');
    virtualFS[cleanName] = text;
    if (!openTabs.includes(cleanName)) openTabs.push(cleanName);
    if (options.open !== false) {
      activeFileName = cleanName;
      window.activeFileName = cleanName;
      const editorArea = document.getElementById('code-editor-textarea');
      if (editorArea) editorArea.value = text;
      window.BooCodeEditor?.setLanguageByFilename?.(cleanName);
      window.BooCodeEditor?.clearErrorLine?.();
    }
    updateCodeHighlight();
    updateStatusBarCursorPos();
    renderEditorTabs();
    renderExplorerFileList();
    if (typeof renderSourceControlList === 'function') renderSourceControlList();
    window.boostudyLessonControl?.createVfsFile?.(cleanName, text);
    window.boostudyLessonControl?.queueCodeSync?.(text, cleanName);
    window.booToast?.(`Файл ${cleanName} добавлен в проект`, 'success');
  };

  function startTabRename(e, oldName) {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    if (e) {
      e.stopPropagation();
      e.preventDefault();
    }
    const tabEl = document.getElementById(`tab-${oldName}`);
    if (!tabEl) return;
    const nameSpan = tabEl.querySelector('.tab-filename');
    if (!nameSpan) return;

    // Blur active editor so key events aren't captured by editor
    const activeEl = document.activeElement;
    if (activeEl && typeof activeEl.blur === 'function') {
      activeEl.blur();
    }

    const input = document.createElement('input');
    input.type = 'text';
    input.value = oldName;
    input.className = 'tab-rename-input w-28 px-1.5 py-0.5 text-xs font-mono font-bold bg-white text-indigo-700 border-2 border-indigo-500 rounded outline-none shadow-sm ring-2 ring-indigo-300';
    input.setAttribute('data-old-filename', oldName);
    input.setAttribute('data-tab-rename-input', 'true');

    // Prevent any mouse interactions inside the input from triggering tab switch or dblclick
    input.addEventListener('click', (ev) => ev.stopPropagation());
    input.addEventListener('mousedown', (ev) => ev.stopPropagation());
    input.addEventListener('mouseup', (ev) => ev.stopPropagation());
    input.addEventListener('dblclick', (ev) => ev.stopPropagation());

    nameSpan.replaceWith(input);
    setTimeout(() => {
      input.focus();
      const dotIdx = oldName.lastIndexOf('.');
      input.setSelectionRange(0, dotIdx !== -1 ? dotIdx : oldName.length);
    }, 20);

    let committed = false;
    const commit = () => {
      if (committed) return;
      committed = true;
      let newName = input.value.trim();
      if (!newName || newName === oldName) {
        renderEditorTabs();
        return;
      }
      if (!newName.includes('.')) newName += '.py';
      if (virtualFS[newName] !== undefined && newName !== oldName) {
        showGlassAlert({
          title: 'Ошибка переименования',
          message: `Файл "${newName}" уже существует на VFS!`
        });
        renderEditorTabs();
        return;
      }

      virtualFS[newName] = virtualFS[oldName] || '';
      delete virtualFS[oldName];
      if (typeof previousFileCode === 'object' && previousFileCode) {
        previousFileCode[newName] = virtualFS[newName];
        delete previousFileCode[oldName];
      }

      const idx = openTabs.indexOf(oldName);
      if (idx !== -1) openTabs[idx] = newName;
      if (activeFileName === oldName) {
        activeFileName = newName;
        const editorArea = document.getElementById('code-editor-textarea');
        if (editorArea) editorArea.value = virtualFS[newName] || '';
      }

      renderEditorTabs();
      renderExplorerFileList();
      updateStatusBarCursorPos();
      window.boostudyLessonControl?.renameVfsFile?.(oldName, newName, virtualFS[newName]);
      window.boostudyLessonControl?.queueCodeSync?.(virtualFS[newName], newName);
      if (trainerOsConfig.homework_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:homework-code-input', { detail: { action: 'rename', oldName, newName } }));
      }
    };

    input.addEventListener('keydown', (ev) => {
      ev.stopPropagation(); // Stop propagation to global hotkeys
      if (ev.key === 'Enter') {
        ev.preventDefault();
        commit();
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        committed = true;
        renderEditorTabs();
      }
    });
    input.addEventListener('blur', commit);
  }

  // ----------------------------------------------------------------------
  // SMART IDE ENGINE (Tab, Auto-close, Auto-indent)
  // ----------------------------------------------------------------------
  function editorUndo() {
    if (window.BooCodeEditor?.isActive?.()) {
      window.BooCodeEditor.undo();
      return;
    }
    const textarea = document.getElementById('code-editor-textarea');
    if (!textarea) return;
    textarea.focus();
    document.execCommand('undo');
    onCodeEditorInput(textarea.value);
  }

  function editorRedo() {
    if (window.BooCodeEditor?.isActive?.()) {
      window.BooCodeEditor.redo();
      return;
    }
    const textarea = document.getElementById('code-editor-textarea');
    if (!textarea) return;
    textarea.focus();
    document.execCommand('redo');
    onCodeEditorInput(textarea.value);
  }

  function toggleEditorComments() {
    if (window.BooCodeEditor?.isActive?.()) {
      window.BooCodeEditor.toggleComment();
      return;
    }
    const textarea = document.getElementById('code-editor-textarea');
    if (!textarea) return;
    const value = textarea.value;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const lineStart = value.lastIndexOf('\n', start - 1) + 1;
    const lineEndIndex = value.indexOf('\n', end);
    const lineEnd = lineEndIndex === -1 ? value.length : lineEndIndex;
    const lines = value.slice(lineStart, lineEnd).split('\n');
    const uncomment = lines.every((line) => !line.trim() || /^\s*#/.test(line));
    const nextLines = lines.map((line) => {
      if (!line.trim()) return line;
      if (uncomment) return line.replace(/^(\s*)# ?/, '$1');
      return line.replace(/^(\s*)/, '$1# ');
    });
    const replacement = nextLines.join('\n');
    textarea.setRangeText(replacement, lineStart, lineEnd, 'select');
    onCodeEditorInput(textarea.value);
  }

  function formatEditorCode() {
    const textarea = document.getElementById('code-editor-textarea');
    if (!textarea) return;
    const current = textarea.value;
    const formatted = current
      .split('\n')
      .map((line) => line.replace(/\t/g, '    ').replace(/\s+$/g, ''))
      .join('\n');
    if (formatted === current) return;
    textarea.value = formatted;
    onCodeEditorInput(formatted);
  }

  function setupSmartIDEKeybindings() {
    const textarea = document.getElementById('code-editor-textarea');
    if (!textarea || textarea.dataset.keybindingsInitialized === 'true') return;
    textarea.dataset.keybindingsInitialized = 'true';

    textarea.addEventListener('keydown', function (e) {
      const start = this.selectionStart;
      const end = this.selectionEnd;
      const val = this.value;
      const isPlainText = Boolean(activeFileName && activeFileName.endsWith('.txt'));

      // 0. Editor shortcuts that are expected from a code editor.
      if ((e.ctrlKey || e.metaKey) && e.key === '/') {
        if (isPlainText) return;
        e.preventDefault();
        const lineStart = val.lastIndexOf('\n', start - 1) + 1;
        const lineEndIndex = val.indexOf('\n', end);
        const lineEnd = lineEndIndex === -1 ? val.length : lineEndIndex;
        const selectedLines = val.slice(lineStart, lineEnd).split('\n');
        const shouldUncomment = selectedLines.every((line) => !line.trim() || /^\s*#/.test(line));
        const nextLines = selectedLines.map((line) => {
          if (!line.trim()) return line;
          if (shouldUncomment) return line.replace(/^(\s*)# ?/, '$1');
          return line.replace(/^(\s*)/, '$1# ');
        });
        this.value = val.slice(0, lineStart) + nextLines.join('\n') + val.slice(lineEnd);
        this.selectionStart = lineStart;
        this.selectionEnd = lineStart + nextLines.join('\n').length;
        onCodeEditorInput(this.value);
        return;
      }

      if (e.altKey && e.shiftKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        const lineStart = val.lastIndexOf('\n', start - 1) + 1;
        const lineEndIndex = val.indexOf('\n', end);
        const lineEnd = lineEndIndex === -1 ? val.length : lineEndIndex;
        const line = val.slice(lineStart, lineEnd);
        const insertAt = e.key === 'ArrowDown' ? lineEnd : lineStart;
        const insertion = e.key === 'ArrowDown' ? `\n${line}` : `${line}\n`;
        this.value = val.slice(0, insertAt) + insertion + val.slice(insertAt);
        const delta = e.key === 'ArrowDown' ? insertion.length : 0;
        this.selectionStart = start + delta;
        this.selectionEnd = end + delta;
        onCodeEditorInput(this.value);
        return;
      }

      // 1. Tab & Shift+Tab
      if (e.key === 'Tab') {
        e.preventDefault();
        if (start !== end) {
          const blockStart = val.lastIndexOf('\n', start - 1) + 1;
          const lastSelected = val[end - 1] === '\n' ? end - 1 : end;
          const nextNewline = val.indexOf('\n', lastSelected);
          const blockEnd = nextNewline === -1 ? val.length : nextNewline;
          const block = val.slice(blockStart, blockEnd);
          const changed = block.split('\n').map((line) => {
            if (!e.shiftKey) return '    ' + line;
            return line.replace(/^( {1,4}|\t)/, '');
          }).join('\n');
          this.value = val.slice(0, blockStart) + changed + val.slice(blockEnd);
          this.selectionStart = blockStart;
          this.selectionEnd = blockStart + changed.length;
        } else if (e.shiftKey) {
          // Shift+Tab: Remove indentation from the current line.
          const lineStart = val.lastIndexOf('\n', start - 1) + 1;
          const indent = val.slice(lineStart).match(/^( {1,4}|\t)/)?.[0] || '';
          if (indent) {
            this.value = val.slice(0, lineStart) + val.slice(lineStart + indent.length);
            this.selectionStart = this.selectionEnd = Math.max(lineStart, start - indent.length);
          }
        } else {
          this.value = val.substring(0, start) + '    ' + val.substring(start);
          this.selectionStart = this.selectionEnd = start + 4;
        }
        onCodeEditorInput(this.value);
        return;
      }

      // 2. Auto-close brackets and quotes (Python/code only)
      const pairs = { '(': ')', '[': ']', '{': '}', "'": "'", '"': '"' };
      if (!isPlainText && pairs[e.key]) {
        const openChar = e.key;
        const closeChar = pairs[openChar];

        if ((openChar === "'" || openChar === '"') && val[start] === openChar) {
          e.preventDefault();
          this.selectionStart = this.selectionEnd = start + 1;
          return;
        }

        e.preventDefault();
        const selectedText = val.substring(start, end);
        this.value = val.substring(0, start) + openChar + selectedText + closeChar + val.substring(end);
        this.selectionStart = start + 1;
        this.selectionEnd = start + 1 + selectedText.length;
        onCodeEditorInput(this.value);
        return;
      }

      // Over-type closing bracket
      if (!isPlainText && [')', ']', '}'].includes(e.key) && val[start] === e.key) {
        e.preventDefault();
        this.selectionStart = this.selectionEnd = start + 1;
        return;
      }

      // Backspace: Delete matching pair if cursor is directly between (|) OR smart unindent
      if (e.key === 'Backspace' && start === end && start > 0) {
        const charBefore = val[start - 1];
        const charAfter = val[start];
        const matchingPairs = { '(': ')', '[': ']', '{': '}', "'": "'", '"': '"' };

        if (!isPlainText && matchingPairs[charBefore] && matchingPairs[charBefore] === charAfter) {
          e.preventDefault();
          this.value = val.substring(0, start - 1) + val.substring(start + 1);
          this.selectionStart = this.selectionEnd = start - 1;
          onCodeEditorInput(this.value);
          return;
        }

        const lineStart = val.lastIndexOf('\n', start - 1) + 1;
        const linePrefix = val.substring(lineStart, start);
        if (/^ +$/.test(linePrefix)) {
          e.preventDefault();
          const spacesToDelete = ((linePrefix.length - 1) % 4) + 1;
          this.value = val.substring(0, start - spacesToDelete) + val.substring(start);
          this.selectionStart = this.selectionEnd = start - spacesToDelete;
          onCodeEditorInput(this.value);
          return;
        }
      }

      // 3. Smart Enter (Auto-indent)
      if (e.key === 'Enter') {
        e.preventDefault();
        const lineStart = val.lastIndexOf('\n', start - 1) + 1;
        const currentLine = val.substring(lineStart, start);
        const indentMatch = currentLine.match(/^(\s*)/);
        let indent = indentMatch ? indentMatch[1] : '';

        if (!isPlainText && currentLine.trim().endsWith(':')) {
          indent += '    ';
        }

        const newText = '\n' + indent;
        this.value = val.substring(0, start) + newText + val.substring(end);
        this.selectionStart = this.selectionEnd = start + newText.length;
        onCodeEditorInput(this.value);
        return;
      }
    });
  }

  // ----------------------------------------------------------------------
  // 2. LINE NUMBERS GUTTER & SYNTAX HIGHLIGHT ENGINE
  // ----------------------------------------------------------------------
  function escapeHtml(text) {
    if (!text) return '';
    return text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  window.codeLineCommentsMap = window.codeLineCommentsMap || {};
  window.activeGutterLine = null;

  function updateLineNumbers() {
    const gutter = document.getElementById('line-numbers-gutter');
    const textarea = document.getElementById('code-editor-textarea');
    if (!gutter || !textarea) return;

    const lineCount = (textarea.value.match(/\n/g) || []).length + 1;
    const commentsMap = window.codeLineCommentsMap || {};
    const isReview = !!(trainerOsConfig.review_mode || window.trainerOsConfig?.review_mode);
    let numbersHtml = '';

    for (let i = 1; i <= lineCount; i++) {
      const lineComments = commentsMap[i] || [];
      const hasComment = lineComments.length > 0;

      let badgeHtml = '';
      if (hasComment) {
        badgeHtml = `<span class="inline-flex items-center justify-center w-3.5 h-3.5 rounded-full bg-amber-500 text-white text-[9px] font-bold shadow-xs hover:scale-110 transition-transform" title="${lineComments.length} помет."><i class="ph-bold ph-chat-circle-dots"></i></span>`;
      } else if (isReview) {
        badgeHtml = `<span class="opacity-0 group-hover:opacity-100 text-amber-500 hover:text-amber-600 transition-opacity text-[11px]" title="Добавить пометку к строке ${i}"><i class="ph-bold ph-plus"></i></span>`;
      }

      numbersHtml += `<div class="gutter-line group flex items-center justify-between cursor-pointer hover:text-amber-600 select-none transition-colors" data-line="${i}" onclick="window.onGutterLineClick?.(${i}, event)">` +
        `<span class="w-3.5 h-3.5 flex items-center justify-center shrink-0">${badgeHtml}</span>` +
        `<span class="font-mono text-xs leading-[22px] ${hasComment ? 'text-amber-600 font-bold' : ''}">${i}</span>` +
      `</div>`;
    }
    gutter.innerHTML = numbersHtml;
    gutter.scrollTop = textarea.scrollTop;
  }
  window.updateLineNumbers = updateLineNumbers;

  function renderGutterLineComments(line) {
    const listEl = document.getElementById('code-line-popover-list');
    if (!listEl) return;
    const comments = (window.codeLineCommentsMap && window.codeLineCommentsMap[line]) || [];
    const isReview = !!(trainerOsConfig.review_mode || window.trainerOsConfig?.review_mode);

    if (comments.length === 0) {
      listEl.innerHTML = `<div class="text-slate-400 italic text-[11px] py-2 text-center">${isReview ? 'Нет замечаний. Добавьте замечание ниже.' : 'К этой строке нет замечаний.'}</div>`;
      return;
    }

    listEl.innerHTML = comments.map(c => {
      const authorName = escapeHtml(c.author?.name || 'Преподаватель');
      const timeStr = escapeHtml(c.created_human || '');
      const textHtml = escapeHtml(c.text || '').replace(/\n/g, '<br>');
      const canDelete = isReview;
      return `
        <div class="pt-2 first:pt-0">
          <div class="flex items-center justify-between gap-2">
            <span class="font-bold text-slate-700 text-[11px] flex items-center gap-1">
              <i class="ph-bold ph-user text-amber-600"></i> ${authorName}
            </span>
            <div class="flex items-center gap-1.5">
              <span class="text-[10px] text-slate-400 font-mono">${timeStr}</span>
              ${canDelete ? `<button type="button" class="text-slate-400 hover:text-rose-500 transition-colors p-0.5 rounded" title="Удалить пометку" onclick="window.deleteCodeLineComment?.(${c.id}, ${line})"><i class="ph-bold ph-trash text-xs"></i></button>` : ''}
            </div>
          </div>
          <div class="mt-1 text-slate-800 text-xs leading-relaxed bg-amber-50/50 rounded-lg p-2 border border-amber-100/60 font-sans">${textHtml}</div>
        </div>
      `;
    }).join('');
  }
  window.renderGutterLineComments = renderGutterLineComments;

  window.onGutterLineClick = function(line, event) {
    const popover = document.getElementById('code-line-comment-popover');
    const container = document.getElementById('editor-canvas-container');
    const gutter = document.getElementById('line-numbers-gutter');
    if (!popover || !container) return;

    window.activeGutterLine = line;
    const titleEl = document.getElementById('code-line-popover-title');
    if (titleEl) titleEl.textContent = `Строка ${line} · Замечания`;

    renderGutterLineComments(line);

    const isReview = !!(trainerOsConfig.review_mode || window.trainerOsConfig?.review_mode);
    const formEl = document.getElementById('code-line-popover-form');
    if (formEl) formEl.classList.toggle('hidden', !isReview);

    const containerRect = container.getBoundingClientRect();
    const lineEl = (event && event.currentTarget) || (gutter ? gutter.querySelector(`[data-line="${line}"]`) : null);
    let top = 20;
    if (lineEl) {
      const lineRect = lineEl.getBoundingClientRect();
      top = lineRect.top - containerRect.top;
    }
    top = Math.max(8, Math.min(containerRect.height - 240, top - 8));
    popover.style.top = `${top}px`;
    popover.classList.remove('hidden');

    if (isReview) {
      const input = document.getElementById('code-line-popover-input');
      if (input) {
        input.value = '';
        setTimeout(() => input.focus(), 50);
      }
    }
  };

  window.closeCodeLinePopover = function() {
    const popover = document.getElementById('code-line-comment-popover');
    if (popover) popover.classList.add('hidden');
    window.activeGutterLine = null;
  };

  // Private HTML escaper for code highlighting — NEVER relies on global escapeHtml
  // (which canvas-overlay/modules/03-renderer-and-brushes.js overrides with &#039;).
  function _escapeCodeHtml(text) {
    if (!text) return '';
    return String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function highlightPythonSyntax(code) {
    if (!code) return '';
    const src = String(code);

    const KEYWORDS = new Set([
      'def', 'return', 'for', 'in', 'if', 'else', 'elif', 'while', 'import',
      'from', 'with', 'as', 'try', 'except', 'finally', 'raise', 'pass',
      'break', 'continue', 'class', 'is', 'not', 'and', 'or', 'lambda',
      'yield', 'global', 'nonlocal', 'assert', 'del', 'None', 'True', 'False',
      'async', 'await',
    ]);
    const BUILTINS = new Set([
      'print', 'int', 'float', 'bool', 'max', 'min', 'len', 'range', 'open',
      'sum', 'list', 'dict', 'set', 'tuple', 'str', 'type', 'abs', 'round',
      'sorted', 'reversed', 'enumerate', 'zip', 'map', 'filter', 'input',
      'any', 'all', 'bin', 'oct', 'hex', 'ord', 'chr', 'pow', 'divmod',
    ]);

    // Single-pass tokenizer so '#' inside strings or entities can NEVER be parsed as a comment.
    const tokenRe = /("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|#[^\n]*|@[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\b\d+(?:\.\d+)?\b|\b[A-Za-z_]\w*\b|==|!=|<=|>=|\/\/|\*\*|\+=|-=|\*=|\/=|%=|[+\-*\/%=<>|&^~])/g;

    let out = '';
    let lastIndex = 0;
    let m;
    while ((m = tokenRe.exec(src)) !== null) {
      if (m.index > lastIndex) {
        out += _escapeCodeHtml(src.slice(lastIndex, m.index));
      }
      const tok = m[0];
      const escTok = _escapeCodeHtml(tok);
      const ch = tok[0];
      if (ch === '#') {
        out += `<span class="syn-comment">${escTok}</span>`;
      } else if (ch === '"' || ch === "'") {
        out += `<span class="syn-string">${escTok}</span>`;
      } else if (ch === '@') {
        out += `<span class="syn-decorator">${escTok}</span>`;
      } else if (ch >= '0' && ch <= '9') {
        out += `<span class="syn-number">${escTok}</span>`;
      } else if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || ch === '_') {
        if (KEYWORDS.has(tok)) {
          out += `<span class="syn-keyword">${escTok}</span>`;
        } else if (BUILTINS.has(tok)) {
          out += `<span class="syn-builtin">${escTok}</span>`;
        } else {
          // Function call if followed by '(' (ignoring spaces)
          let j = tokenRe.lastIndex;
          while (j < src.length && (src[j] === ' ' || src[j] === '\t')) j++;
          if (src[j] === '(') {
            out += `<span class="syn-function">${escTok}</span>`;
          } else {
            out += escTok;
          }
        }
      } else {
        out += `<span class="syn-operator">${escTok}</span>`;
      }
      lastIndex = tokenRe.lastIndex;
    }
    if (lastIndex < src.length) {
      out += _escapeCodeHtml(src.slice(lastIndex));
    }
    return out + '\n';
  }

  // Reuse the same tokenizer for code snippets shown in lesson tasks.
  window.boostudyHighlightPythonSyntax = highlightPythonSyntax;

  function updateCodeHighlight() {
    if (window.BooCodeEditor?.isActive?.()) return;
    const highlightPre = document.getElementById('code-editor-highlight');
    const textarea = document.getElementById('code-editor-textarea');
    if (highlightPre && textarea) {
      if (activeFileName.endsWith('.py')) {
        highlightPre.innerHTML = highlightPythonSyntax(textarea.value);
      } else {
        highlightPre.textContent = textarea.value;
      }
      updateLineNumbers();
      syncCodeEditorScroll();
    }
  }

  function syncCodeEditorScroll() {
    const highlightPre = document.getElementById('code-editor-highlight');
    const textarea = document.getElementById('code-editor-textarea');
    const gutter = document.getElementById('line-numbers-gutter');
    const cursorStage = document.getElementById('code-remote-cursor-stage');
    const popover = document.getElementById('code-line-comment-popover');
    if (textarea) {
      if (highlightPre) {
        highlightPre.scrollTop = textarea.scrollTop;
        highlightPre.scrollLeft = textarea.scrollLeft;
      }
      if (gutter) {
        gutter.scrollTop = textarea.scrollTop;
      }
      if (cursorStage) {
        cursorStage.style.transform = `translate(${-textarea.scrollLeft}px, ${-textarea.scrollTop}px)`;
        window.BooTracer?.repositionActiveLineOverlay?.();
      }
      if (popover && !popover.classList.contains('hidden') && window.activeGutterLine) {
        const lineEl = gutter?.querySelector(`[data-line="${window.activeGutterLine}"]`);
        const container = document.getElementById('editor-canvas-container');
        if (lineEl && container) {
          const containerRect = container.getBoundingClientRect();
          const lineRect = lineEl.getBoundingClientRect();
          const top = Math.max(8, Math.min(containerRect.height - 240, lineRect.top - containerRect.top - 8));
          popover.style.top = `${top}px`;
        }
      }
    }
  }

  function closeSidebarDrawer() {
    const drawer = document.getElementById('sidebar-drawer-panel');
    const arena = document.getElementById('trainer-arena-view');
    if (drawer && drawer.classList.contains('translate-x-0')) {
      drawer.classList.remove('translate-x-0');
      drawer.classList.add('-translate-x-full');
      arena?.classList.remove('sidebar-drawer-open');
      const tools = document.querySelectorAll('#sidebar-tools-palette .sidebar-tool');
      tools.forEach(t => t.classList.remove('text-indigo-600'));
    }
  }

  // ----------------------------------------------------------------------
  // STATUS BAR & DUAL-MODE STOPWATCH ENGINE (Auto / Manual)
  // ----------------------------------------------------------------------
  let stopwatchMode = 'auto'; // 'auto' | 'manual'
  let stopwatchInterval = null;
  let stopwatchSeconds = 0;
  let stopwatchRunning = false;
  let stopwatchIdleTimeout = null;

  let activeTypingCursorTimer = null;
  let hasActiveRemoteCursor = false;

  function updateStatusBarCursorPos(activeInteraction = false) {
    const textarea = document.getElementById('code-editor-textarea');
    const posSpan = document.getElementById('status-bar-cursor-pos');
    const charSpan = document.getElementById('status-bar-char-count');
    const fileSpan = document.getElementById('status-bar-file-type');

    if (!textarea) return;

    const val = textarea.value || '';
    const selStart = textarea.selectionStart || 0;
    const selEnd = textarea.selectionEnd || selStart;

    const lines = val.substring(0, selStart).split('\n');
    const lineNum = lines.length;
    const colNum = lines[lines.length - 1].length + 1;

    if (posSpan) posSpan.textContent = `Стр ${lineNum}, Кол ${colNum}`;
    if (charSpan) charSpan.textContent = `${val.length} символов`;
    if (fileSpan) {
      const icon = activeFileName.endsWith('.py') ? '<i class="ph-bold ph-file-code text-indigo-600"></i>' : '<i class="ph-bold ph-file-text"></i>';
      fileSpan.innerHTML = `${icon} <span>${activeFileName}</span>`;
    }

    const isTyping = activeInteraction === true;
    const isFocused = document.activeElement === textarea;

    // Когда активен CodeMirror 6, курсор и выделение отправляет code-editor-cm6.js (не перетираем legacy-эмитом)
    if (window.BooCodeEditor?.isActive?.() || document.querySelector('#boo-cm6-host .cm-editor')) {
      return;
    }
    // Курсор устойчиво отображается во время фокуса в редакторе (при наборе, клике, выделении и паузах)
    if (isFocused) {
      hasActiveRemoteCursor = true;
      clearTimeout(activeTypingCursorTimer);
      window.boostudyLessonControl?.sendCodeCursor?.(selStart, selEnd, activeFileName, { immediate: isTyping });
    } else if (hasActiveRemoteCursor) {
      hasActiveRemoteCursor = false;
      clearTimeout(activeTypingCursorTimer);
      window.boostudyLessonControl?.sendCodeCursor?.(-1, -1, activeFileName, { hidden: true });
    }
  }

  function toggleStopwatchMode() {
    const btn = document.getElementById('stopwatch-mode-btn');
    if (stopwatchMode === 'auto') {
      stopwatchMode = 'manual';
      if (btn) {
        btn.innerHTML = '<i class="ph-bold ph-hand"></i> Ручной';
        btn.className = 'px-1.5 py-0.5 bg-amber-50 hover:bg-amber-100 text-amber-800 font-sans font-bold text-[10px] rounded-md border border-amber-200 cursor-pointer transition-colors flex items-center gap-1';
      }
    } else {
      stopwatchMode = 'auto';
      if (btn) {
        btn.innerHTML = '<i class="ph-bold ph-lightning"></i> Авто';
        btn.className = 'px-1.5 py-0.5 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-sans font-bold text-[10px] rounded-md border border-indigo-200 cursor-pointer transition-colors flex items-center gap-1';
      }
    }
  }

  function handleAutoStopwatchActivity() {
    if (stopwatchMode !== 'auto') return;

    // Reset 60-second idle timer
    clearTimeout(stopwatchIdleTimeout);

    // Auto-start stopwatch if currently paused
    if (!stopwatchRunning) {
      startStopwatch();
    }

    // Schedule auto-pause after 60 seconds of inactivity
    stopwatchIdleTimeout = setTimeout(() => {
      if (stopwatchMode === 'auto' && stopwatchRunning) {
        pauseStopwatch();
      }
    }, 60000);
  }

  function startStopwatch() {
    if (stopwatchRunning) return;
    stopwatchRunning = true;
    const toggleBtn = document.getElementById('stopwatch-toggle-btn');
    if (toggleBtn) toggleBtn.textContent = '⏸';
    stopwatchInterval = setInterval(() => {
      stopwatchSeconds++;
      updateStopwatchDisplay();
    }, 1000);
  }

  function pauseStopwatch() {
    if (!stopwatchRunning) return;
    clearInterval(stopwatchInterval);
    stopwatchRunning = false;
    const toggleBtn = document.getElementById('stopwatch-toggle-btn');
    if (toggleBtn) toggleBtn.textContent = '▶';
  }

  function toggleStopwatch() {
    if (stopwatchRunning) {
      pauseStopwatch();
    } else {
      startStopwatch();
    }
  }

  function resetStopwatch() {
    pauseStopwatch();
    stopwatchSeconds = 0;
    updateStopwatchDisplay();
  }

  function updateStopwatchDisplay() {
    const display = document.getElementById('stopwatch-display');
    if (!display) return;
    const hrs = String(Math.floor(stopwatchSeconds / 3600)).padStart(2, '0');
    const mins = String(Math.floor((stopwatchSeconds % 3600) / 60)).padStart(2, '0');
    const secs = String(stopwatchSeconds % 60).padStart(2, '0');
    display.textContent = `${hrs}:${mins}:${secs}`;
  }

  function setExecutionStatus(status) {
    const indicator = document.getElementById('status-bar-exec-indicator');
    if (!indicator) return;
    if (status === 'running') {
      indicator.className = 'flex items-center gap-1 font-bold text-amber-500';
      indicator.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-400 animate-ping"></span><span>Выполнение</span>`;
    } else {
      indicator.className = 'flex items-center gap-1 font-bold text-emerald-600';
      indicator.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span><span>Готов</span>`;
    }
  }



  function initCodeEditor() {
    const editorArea = document.getElementById('code-editor-textarea');
    if (editorArea) {
      editorArea.value = virtualFS[activeFileName] || '';
      editorArea.addEventListener('keyup', () => updateStatusBarCursorPos(false));
      editorArea.addEventListener('click', () => updateStatusBarCursorPos(false));
      editorArea.addEventListener('mouseup', () => updateStatusBarCursorPos(false));
      editorArea.addEventListener('select', () => updateStatusBarCursorPos(false));
      editorArea.addEventListener('selectionchange', () => updateStatusBarCursorPos(false));
      document.addEventListener('selectionchange', () => {
        if (document.activeElement === editorArea) updateStatusBarCursorPos(false);
      });
      editorArea.addEventListener('blur', () => {
        hasActiveRemoteCursor = false;
        clearTimeout(activeTypingCursorTimer);
        window.boostudyLessonControl?.sendCodeCursor?.(-1, -1, activeFileName, { hidden: true });
      });
      editorArea.addEventListener('focus', () => updateStatusBarCursorPos(true));
      editorArea.addEventListener('keydown', handleAutoStopwatchActivity);
    }

    const canvasContainer = document.getElementById('editor-canvas-container');
    if (canvasContainer && canvasContainer.dataset.autoCloseListener !== 'true') {
      canvasContainer.dataset.autoCloseListener = 'true';
      canvasContainer.addEventListener('click', () => {
        closeSidebarDrawer();
      });
    }

    renderEditorTabs();
    renderExplorerFileList();
    updateCodeHighlight();
    updateStatusBarCursorPos();
    setupSmartIDEKeybindings();
  }

  function onCodeEditorInput(value) {
    if (trainerOsConfig.room_mode && window.boostudyLessonControl) {
      if (window.boostudyLessonControl.canEditCode && !window.boostudyLessonControl.canEditCode()) {
        const editorArea = document.getElementById('code-editor-textarea');
        if (editorArea) {
          editorArea.value = virtualFS[activeFileName] || '';
          editorArea.readOnly = true;
        }
        return;
      }
    }
    if (typeof value === 'string' && value.includes('\r')) {
      value = value.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    }
    virtualFS[activeFileName] = value;
    localCodeEditedSinceLoad = true;
    if (!window.BooCodeEditor?.isActive?.()) {
      window.BooCodeAutocomplete?.onInput?.();
    }
    updateCodeHighlight();
    updateStatusBarCursorPos(true);
    renderSourceControlList();
    handleAutoStopwatchActivity();
    window.boostudyLessonControl?.queueCodeSync?.(value, activeFileName);
    if (trainerOsConfig.homework_mode) {
      window.dispatchEvent(new CustomEvent('boostudy:homework-code-input', { detail: { filename: activeFileName } }));
    }
  }

  function switchEditorTab(element, filename) {
    window.deletedFileNames = window.deletedFileNames || new Set();
    if (filename && virtualFS[filename] === undefined) {
      window.deletedFileNames.add(filename);
      filename = null;
    } else if (filename && virtualFS[filename] !== undefined) {
      window.deletedFileNames.delete(filename);
    }
    if (!filename || virtualFS[filename] === undefined) {
      openTabs = openTabs.filter(t => virtualFS[t] !== undefined);
      if (!openTabs.length) {
        if (virtualFS['main.py'] === undefined) virtualFS['main.py'] = '';
        openTabs = ['main.py'];
      }
      filename = openTabs[0];
    }
    const isTeacher = Boolean(trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher' || window.boostudyLessonControl?.getRole?.() === 'teacher');
    const canEdit = isTeacher || Boolean(window.boostudyLessonControl?.canEditCode?.());

    activeFileName = filename;
    window.activeFileName = filename;
    renderEditorTabs();
    renderExplorerFileList();
    renderSourceControlList();

    const editorArea = document.getElementById('code-editor-textarea');
    if (editorArea) {
      editorArea.value = virtualFS[filename] || '';
      editorArea.readOnly = !canEdit;
    }
    window.BooCodeEditor?.setLanguageByFilename?.(filename);
    window.BooCodeEditor?.clearErrorLine?.();
    updateCodeHighlight();
    updateStatusBarCursorPos();

    if (canEdit) {
      window.boostudyLessonControl?.switchVfsTab?.(filename);
    }
    window.boostudyLessonControl?.refreshRemoteCodeCursors?.();
  }

  window.setEditorMainPyCode = function(newCode) {
    virtualFS['main.py'] = newCode || '';
    const editorArea = document.getElementById('code-editor-textarea');
    if (editorArea && activeFileName === 'main.py') {
      editorArea.value = newCode || '';
    }
    updateCodeHighlight();
    updateStatusBarCursorPos();
  };

  window.getEditorMainPyCode = function() {
    const editorArea = document.getElementById('code-editor-textarea');
    if (activeFileName === 'main.py' && editorArea) {
      return editorArea.value;
    }
    if (typeof virtualFS === 'object' && virtualFS && virtualFS['main.py'] !== undefined) {
      return virtualFS['main.py'];
    }
    return editorArea ? editorArea.value : '';
  };

  function closeEditorTab(e, filename) {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
    if (openTabs.length <= 1) {
      showGlassAlert({
        title: 'Предупреждение',
        message: 'Нельзя закрыть единственную открытую вкладку!'
      });
      return;
    }

    const idx = openTabs.indexOf(filename);
    if (idx !== -1) {
      openTabs.splice(idx, 1);
    }

    if (activeFileName === filename) {
      activeFileName = openTabs[Math.max(0, idx - 1)];
    }

    renderEditorTabs();
    renderExplorerFileList();
    switchEditorTab(null, activeFileName);
  }

  function openFileFromExplorer(filename) {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    if (virtualFS[filename] === undefined) return;
    if (!openTabs.includes(filename)) {
      openTabs.push(filename);
    }
    activeFileName = filename;
    switchEditorTab(null, filename);
  }

  function createNewFileOfType(targetExt, explicitName) {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    const handleCreate = (input) => {
      if (!input || !input.trim()) return;
      const cleanName = input.trim();

      if (!cleanName.endsWith('.py') && !cleanName.endsWith('.txt')) {
        showGlassAlert({
          title: 'Ошибка валидации VFS',
          message: `Разрешено создавать файлы ТОЛЬКО с расширениями .py или .txt!\nВы ввели: "${cleanName}"`
        });
        return;
      }

      if (virtualFS[cleanName] !== undefined) {
        showGlassAlert({
          title: 'Ошибка VFS',
          message: `Файл "${cleanName}" уже существует в хранилище!`
        });
        return;
      }

      // 100% PURE EMPTY STRING! No default text or comments!
      virtualFS[cleanName] = "";
      if (window.deletedFileNames) {
        window.deletedFileNames.delete(cleanName);
      }

      if (!openTabs.includes(cleanName)) {
        openTabs.push(cleanName);
      }

      activeFileName = cleanName;
      renderEditorTabs();
      renderExplorerFileList();
      window.boostudyLessonControl?.createVfsFile?.(cleanName, "");
      if (trainerOsConfig.homework_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:homework-code-input', { detail: { action: 'create', filename: cleanName } }));
      }
      switchEditorTab(null, cleanName);
    };

    if (explicitName) {
      handleCreate(explicitName);
      return;
    }

    const defaultName = targetExt === 'py' ? 'solution_alt.py' : 'data.txt';
    showGlassPrompt({
      title: `Создание файла (.${targetExt})`,
      placeholder: 'Имя нового файла (например, task27.py)',
      initialValue: defaultName,
      onConfirm: handleCreate
    });
  }

  function purgeFileFromLocalStorage(filename) {
    if (!filename) return;
    try {
      const activeStashKey = (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)
        ? ('boostudy_vfs_backup_hw_' + (trainerOsConfig.homework_workspace?.submission_id || '0') + '_' + (trainerOsConfig.homework_workspace?.assignment_task_id || '0') + '_' + (trainerOsConfig.user_id || 'anon'))
        : (trainerOsConfig.lesson_id ? ('boostudy_vfs_backup_' + trainerOsConfig.lesson_id + '_' + (trainerOsConfig.user_id || 'anon')) : null);
      const keysToClean = [activeStashKey];
      if (trainerOsConfig.lesson_id) {
        keysToClean.push('boostudy_vfs_backup_' + trainerOsConfig.lesson_id);
      }
      keysToClean.forEach(k => {
        if (!k) return;
        const raw = localStorage.getItem(k);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === 'object') {
            if (parsed.files) delete parsed.files[filename];
            if (Array.isArray(parsed.open_tabs)) {
              parsed.open_tabs = parsed.open_tabs.filter(t => t !== filename);
            }
            parsed.deleted_files = parsed.deleted_files || [];
            if (!parsed.deleted_files.includes(filename)) parsed.deleted_files.push(filename);
            localStorage.setItem(k, JSON.stringify(parsed));
          }
        }
      });
    } catch (_) {}
  }

  function deleteFileFromVFS(e, filename, skipConfirm = false) {
    if (trainerOsConfig && (trainerOsConfig.homework_mode || trainerOsConfig.review_mode)) return;
    if (typeof e === 'string' && !filename) {
      filename = e;
      e = null;
      skipConfirm = true;
    }
    if (e && typeof e.stopPropagation === 'function') {
      e.stopPropagation();
    }
    if (filename === 'main.py') {
      showGlassAlert({
        title: 'Защита VFS',
        message: 'Системный файл main.py не может быть удален!'
      });
      return;
    }

    const performDelete = () => {
      window.deletedFileNames = window.deletedFileNames || new Set();
      window.deletedFileNames.add(filename);
      delete virtualFS[filename];
      purgeFileFromLocalStorage(filename);
      if (sourceControlEngine.lastCodeState[filename]) {
        delete sourceControlEngine.lastCodeState[filename];
      }
      sourceControlEngine.snapshots = sourceControlEngine.snapshots.filter(s => s.filename !== filename);

      const tabIdx = openTabs.indexOf(filename);
      if (tabIdx !== -1) {
        openTabs.splice(tabIdx, 1);
      }

      if (activeFileName === filename) {
        activeFileName = openTabs[0] || 'main.py';
      }

      renderEditorTabs();
      renderExplorerFileList();
      window.boostudyLessonControl?.deleteVfsFile?.(filename);
      if (trainerOsConfig.homework_mode) {
        window.dispatchEvent(new CustomEvent('boostudy:homework-code-input', { detail: { action: 'delete', filename: filename } }));
      }
      initCodeEditor();
    };

    if (skipConfirm) {
      performDelete();
      return;
    }

    showGlassConfirm({
      title: 'Удаление файла из проекта',
      message: `Вы уверены, что хотите безвозвратно удалить файл "${filename}"? Он будет удален из проекта у всех участников.`,
      onConfirm: performDelete
    });
  }

  window.createNewFileOfType = createNewFileOfType;
  window.deleteFileFromVFS = deleteFileFromVFS;
  window.openFileFromExplorer = openFileFromExplorer;

  // ----------------------------------------------------------------------
