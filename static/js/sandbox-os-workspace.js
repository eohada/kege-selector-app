(() => {
  const configNode = document.getElementById('trainer-os-config');
  if (!configNode) return;

  let config;
  try {
    config = JSON.parse(configNode.textContent || '{}');
  } catch (_) {
    return;
  }
  if (!config.sandbox_mode || !Number(config.sandbox_workspace_id)) return;

  const workspaceId = Number(config.sandbox_workspace_id);
  const readOnly = Boolean(config.sandbox_readonly);
  const api = `${readOnly ? '/sandbox/api/shared/workspaces' : '/sandbox/api/workspaces'}/${workspaceId}`;
  const versions = new Map();
  const cachedStates = new Map();
  const dirtyFields = new Map();
  const localSnapshots = new Map();
  const saveTimers = new Map();
  const inFlight = new Map();
  let previewTimer = null;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';

  function activePageId() {
    return String(window.whiteboardState?.currentPageId || window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || config.sandbox_initial_page_id || '');
  }

  function setStatus(message, state = 'saved') {
    const item = document.getElementById('sandbox-save-state');
    const text = item?.querySelector('span');
    if (item) item.dataset.state = state;
    if (text) text.textContent = message;
    const notesStatus = document.getElementById('notes-status-text');
    if (notesStatus) notesStatus.textContent = message;
  }

  function markDirty(pageId, field) {
    if (!pageId || !['code', 'editor'].includes(field)) return;
    if (!dirtyFields.has(pageId)) dirtyFields.set(pageId, new Set());
    dirtyFields.get(pageId).add(field);
  }

  function stableValue(value) {
    if (Array.isArray(value)) return value.map(stableValue);
    if (value && typeof value === 'object') {
      return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stableValue(value[key])]));
    }
    return value;
  }

  function equalValue(left, right) {
    return JSON.stringify(stableValue(left ?? null)) === JSON.stringify(stableValue(right ?? null));
  }

  function readLocalState(pageId) {
    const snapshot = localSnapshots.get(pageId) || {};
    const cached = cachedStates.get(pageId) || {};
    const active = pageId === activePageId();
    const editor = active
      ? (window.getSandboxPageEditorState?.() || snapshot.editor || cached.editor || {})
      : (snapshot.editor || cached.editor || { files: { 'main.py': window.pageCodeStore?.[pageId] || cached.code || '' }, active_file: 'main.py', open_tabs: ['main.py'] });
    const code = active
      ? (document.getElementById('code-editor-textarea')?.value ?? editor.files?.[editor.active_file] ?? '')
      : (editor.files?.['main.py'] ?? window.pageCodeStore?.[pageId] ?? cached.code ?? '');
    return { code: String(code), editor };
  }

  function applyState(pageId, state) {
    const dirty = dirtyFields.get(pageId) || new Set();
    if (!dirty.has('editor') && state.editor && typeof state.editor === 'object') {
      window.applySandboxPageFiles?.(pageId, state.editor);
    } else if (!dirty.has('code') && !dirty.has('editor')) {
      window.applySandboxPageCode?.(pageId, String(state.code || ''));
    }
  }

  async function loadPage(pageId, { force = false } = {}) {
    if (!pageId) return null;
    if (!force && versions.has(pageId)) return { version: versions.get(pageId), state: cachedStates.get(pageId) || {} };
    const response = await fetch(`${api}/pages/${encodeURIComponent(pageId)}/state`, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const err = new Error(data.error || 'Не удалось загрузить состояние страницы.');
      err.status = response.status;
      throw err;
    }
    versions.set(pageId, Number(data.version || 0));
    cachedStates.set(pageId, data.state && typeof data.state === 'object' ? data.state : {});
    applyState(pageId, cachedStates.get(pageId));
    return { version: versions.get(pageId), state: cachedStates.get(pageId) };
  }

  window.refreshSandboxPageState = (pageId) => loadPage(String(pageId || activePageId()), { force: true });

  function scheduleSave(pageId, delay = 850) {
    if (!pageId) return;
    clearTimeout(saveTimers.get(pageId));
    saveTimers.set(pageId, setTimeout(() => savePage(pageId), delay));
    setStatus('Сохранение…', 'pending');
  }

  async function writeState(pageId, desired, expectedVersion, keepalive = false) {
    if (readOnly) return null;
    const payload = JSON.stringify({ expected_version: expectedVersion, state: desired });
    return fetch(`${api}/pages/${encodeURIComponent(pageId)}/state`, {
      method: 'PUT',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: payload,
      keepalive: keepalive && new Blob([payload]).size <= 60_000,
    });
  }

  async function savePage(pageId, keepalive = false) {
    if (readOnly) return;
    if (!pageId || inFlight.has(pageId)) return inFlight.get(pageId);
    const promise = (async () => {
      try {
        if (!versions.has(pageId)) await loadPage(pageId);
        const baseState = cachedStates.get(pageId) || {};
        const captured = readLocalState(pageId);
        const dirty = dirtyFields.get(pageId) || new Set();
        const desired = { ...baseState };
        for (const field of dirty) desired[field] = captured[field];
        if (![...dirty].some((field) => !equalValue(baseState[field], captured[field]))) {
          dirtyFields.delete(pageId);
          setStatus('Все изменения сохранены', 'saved');
          return;
        }

        setStatus('Сохранение…', 'saving');
        let response = await writeState(pageId, desired, versions.get(pageId), keepalive);
        let result = await response.json().catch(() => ({}));
        if (response.status === 409) {
          const remote = result.state && typeof result.state === 'object' ? result.state : {};
          const merge = { ...remote };
          let conflict = false;
          for (const field of ['code', 'editor', 'notes']) {
            const baseValue = baseState[field];
            const localValue = desired[field];
            const remoteValue = remote[field];
            if (equalValue(localValue, baseValue)) merge[field] = remoteValue;
            else if (equalValue(remoteValue, baseValue) || equalValue(remoteValue, localValue)) merge[field] = localValue;
            else conflict = true;
          }
          versions.set(pageId, Number(result.version || 0));
          cachedStates.set(pageId, remote);
          if (conflict) {
            setStatus('Есть конфликт изменений. Серверная версия сохранена отдельно.', 'conflict');
            return;
          }
          response = await writeState(pageId, merge, versions.get(pageId), keepalive);
          result = await response.json().catch(() => ({}));
        }
        if (!response.ok) {
          const err = new Error(result.error || 'Сервер не сохранил изменения.');
          err.status = response.status;
          throw err;
        }

        versions.set(pageId, Number(result.version || 0));
        cachedStates.set(pageId, result.state && typeof result.state === 'object' ? result.state : desired);
        const latest = readLocalState(pageId);
        const remaining = dirtyFields.get(pageId) || new Set();
        if (remaining.has('code') && equalValue(latest.code, captured.code)) remaining.delete('code');
        if (remaining.has('editor') && equalValue(latest.editor, captured.editor)) remaining.delete('editor');
        if (remaining.size) scheduleSave(pageId, 150);
        else {
          dirtyFields.delete(pageId);
          localSnapshots.delete(pageId);
        }
        setStatus('Все изменения сохранены', 'saved');
      } catch (error) {
        if ([400, 403, 404].includes(Number(error?.status))) {
          setStatus(error.message || 'Ошибка сохранения', 'error');
          return;
        }
        setStatus('Нет связи с сервером · повторим сохранение', 'offline');
        if (dirtyFields.get(pageId)?.size) scheduleSave(pageId, 3_000);
      }
    })();
    inFlight.set(pageId, promise);
    try {
      await promise;
    } finally {
      inFlight.delete(pageId);
    }
  }

  window.addEventListener('boostudy:sandbox-page-state-input', (event) => {
    if (readOnly) return;
    const pageId = String(event.detail?.pageId || activePageId());
    markDirty(pageId, event.detail?.field);
    if (event.detail?.field === 'code') markDirty(pageId, 'editor');
    scheduleSave(pageId);
  });
  window.addEventListener('boostudy:sandbox-page-state-flush', (event) => {
    if (readOnly) return;
    const pageId = String(event.detail?.pageId || '');
    const snapshot = event.detail?.state && typeof event.detail.state === 'object' ? event.detail.state : {};
    if (typeof event.detail?.code === 'string') {
      window.pageCodeStore = window.pageCodeStore || {};
      window.pageCodeStore[pageId] = event.detail.code;
      markDirty(pageId, 'code');
    }
    if (snapshot.editor && typeof snapshot.editor === 'object') {
      localSnapshots.set(pageId, { ...snapshot, editor: snapshot.editor });
      markDirty(pageId, 'editor');
      if (typeof event.detail?.code !== 'string') {
        window.pageCodeStore = window.pageCodeStore || {};
        window.pageCodeStore[pageId] = String(snapshot.editor.files?.['main.py'] || '');
        markDirty(pageId, 'code');
      }
    }
    if (typeof snapshot.notes === 'string') {
      localSnapshots.set(pageId, { ...(localSnapshots.get(pageId) || {}), notes: snapshot.notes });
      markDirty(pageId, 'notes');
    }
    savePage(pageId, true);
  });
  window.addEventListener('boostudy:sandbox-page-state-switch', (event) => {
    const pageId = String(event.detail?.pageId || activePageId());
    loadPage(pageId, { force: true }).catch(() => setStatus('Не удалось загрузить страницу', 'offline'));
  });
  window.addEventListener('boostudy:sandbox-whiteboard-saved', () => {
    if (readOnly) return;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(async () => {
      try {
        const response = await fetch(`${api}/preview-snapshot`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'X-CSRFToken': csrf(), Accept: 'application/json' },
        });
        const result = await response.json().catch(() => ({}));
        const retryAfter = Number(result.retry_after_seconds || 0);
        if (response.ok && result.reason === 'throttled' && retryAfter > 0) {
          previewTimer = setTimeout(() => {
            window.dispatchEvent(new CustomEvent('boostudy:sandbox-whiteboard-saved'));
          }, retryAfter * 1_000);
        }
      } catch (_) {
        // A thumbnail is secondary to the authoritative saved canvas document.
      }
    }, 1_500);
  });
  window.addEventListener('online', () => {
    if (readOnly) return;
    for (const [pageId, fields] of dirtyFields) if (fields.size) savePage(pageId);
  });
  const flushActivePage = () => {
    if (readOnly) return;
    const pageId = activePageId();
    if (pageId && dirtyFields.get(pageId)?.size) savePage(pageId, true);
  };
  window.addEventListener('pagehide', flushActivePage);
  window.addEventListener('beforeunload', flushActivePage);
  document.querySelector('a[href*="/sandbox"]')?.addEventListener('click', flushActivePage, true);

  const initialPage = activePageId();
  if (initialPage) loadPage(initialPage).catch(() => setStatus('Не удалось загрузить страницу', 'offline'));

  // --- Sandbox Files Window (#files-window) ---
  let filesLoaded = false;
  async function confirmDelete(title, message) {
    if (typeof window.booConfirm === 'function') {
      return await window.booConfirm({ title, message, confirmText: 'Удалить', cancelText: 'Отмена', danger: true });
    }
    return true;
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} Б`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} КБ`;
    return `${(n / (1024 * 1024)).toFixed(1)} МБ`;
  }

  function renderSandboxFiles(assets) {
    const list = document.getElementById('lesson-os-files-list');
    if (!list) return;
    list.replaceChildren();
    if (!assets || !assets.length) {
      const empty = document.createElement('div');
      empty.className = 'lesson-os-files-empty';
      empty.textContent = readOnly ? 'В этом пространстве пока нет файлов.' : 'Файлов пока нет. Добавьте PDF, изображение или документ.';
      list.appendChild(empty);
      return;
    }
    assets.forEach((asset) => {
      const row = document.createElement('div');
      row.className = 'lesson-os-file-row flex items-center gap-2 justify-between';
      row.style.cursor = 'default';

      const link = document.createElement('a');
      link.href = asset.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.className = 'flex items-center gap-2 min-w-0 flex-1 text-slate-800 hover:text-indigo-600 no-underline';
      const icon = document.createElement('i');
      const isImg = String(asset.mime_type || '').startsWith('image/');
      icon.className = isImg ? 'ph-bold ph-image shrink-0' : 'ph-bold ph-file-text shrink-0';
      const nameWrap = document.createElement('span');
      nameWrap.className = 'truncate font-semibold text-xs';
      nameWrap.textContent = asset.name || 'Файл';
      const sizeSpan = document.createElement('small');
      sizeSpan.className = 'text-[10px] text-slate-400 shrink-0';
      sizeSpan.textContent = formatBytes(asset.size);
      link.append(icon, nameWrap, sizeSpan);
      row.appendChild(link);

      const actions = document.createElement('div');
      actions.className = 'flex items-center gap-1 shrink-0';
      if (isImg && !readOnly) {
        const boardBtn = document.createElement('button');
        boardBtn.type = 'button';
        boardBtn.className = 'px-2 py-1 rounded-md text-[10px] font-bold bg-indigo-50 text-indigo-700 hover:bg-indigo-100 cursor-pointer';
        boardBtn.textContent = 'На доску';
        boardBtn.addEventListener('click', () => {
          window.BooCanvasOverlay?.insertImageFromUrl?.(asset.url, asset.name || 'image');
        });
        actions.appendChild(boardBtn);
      }
      if (!readOnly) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.title = 'Удалить файл';
        delBtn.setAttribute('aria-label', 'Удалить файл');
        delBtn.className = 'p-1 rounded-md text-slate-400 hover:text-rose-600 hover:bg-rose-50 cursor-pointer';
        delBtn.innerHTML = '<i class="ph-bold ph-trash"></i>';
        delBtn.addEventListener('click', async () => {
          const ok = await confirmDelete('Удалить файл?', `Файл «${asset.name || 'файл'}» будет удалён из пространства.`);
          if (!ok) return;
          try {
            const resp = await fetch(`${api}/assets/${encodeURIComponent(asset.asset_id)}`, {
              method: 'DELETE',
              credentials: 'same-origin',
              headers: { 'X-CSRFToken': csrf() },
            });
            if (!resp.ok) throw new Error('Не удалось удалить файл');
            loadSandboxFiles();
          } catch (err) {
            const status = document.getElementById('lesson-os-file-status');
            if (status) status.textContent = err.message || 'Ошибка удаления';
          }
        });
        actions.appendChild(delBtn);
      }
      row.appendChild(actions);
      list.appendChild(row);
    });
  }

  async function loadSandboxFiles() {
    const status = document.getElementById('lesson-os-file-status');
    try {
      const resp = await fetch(`${api}/assets`, { credentials: 'same-origin', cache: 'no-store' });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.success) throw new Error(data.error || 'Не удалось загрузить файлы');
      filesLoaded = true;
      renderSandboxFiles(data.assets || []);
    } catch (err) {
      if (status) status.textContent = err.message || 'Не удалось загрузить файлы';
    }
  }

  document.getElementById('dock-icon-files-window')?.addEventListener('click', () => {
    if (!filesLoaded) loadSandboxFiles();
  });

  document.getElementById('lesson-os-file-input')?.addEventListener('change', async (event) => {
    const file = event.target.files?.[0];
    if (!file || readOnly) return;
    const status = document.getElementById('lesson-os-file-status');
    if (status) status.textContent = 'Загрузка файла…';
    try {
      const form = new FormData();
      form.append('file', file);
      const resp = await fetch(`${api}/whiteboard/assets`, {
        method: 'POST',
        body: form,
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': csrf() },
      });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok || !result.success || !result.asset?.url) {
        throw new Error(result.error || 'Не удалось загрузить файл');
      }
      if (status) status.textContent = 'Файл добавлен';
      await loadSandboxFiles();
    } catch (err) {
      if (status) status.textContent = err.message || 'Не удалось загрузить файл';
    } finally {
      event.target.value = '';
    }
  });

  // --- Sandbox Theory OS (#sandbox-theory-os) ---
  const theoryRoot = document.getElementById('sandbox-theory-os');
  let theoryLoaded = false;
  let theoryCourses = [];
  let theoryItems = [];
  let theorySelectedCourseId = null;
  let theorySelectedBlockId = null;

  function renderTheoryList() {
    if (!theoryRoot) return;
    const list = theoryRoot.querySelector('#sandbox-theory-results');
    const q = (theoryRoot.querySelector('#sandbox-theory-search')?.value || '').trim().toLowerCase();
    if (!list) return;
    list.replaceChildren();
    const filtered = theoryItems.filter((item) => {
      if (theorySelectedCourseId && Number(item.course_id) !== Number(theorySelectedCourseId)) return false;
      if (q && !String(item.title || '').toLowerCase().includes(q)) return false;
      return true;
    });
    if (!filtered.length) {
      const empty = document.createElement('p');
      empty.className = 'theory-os-empty';
      empty.textContent = 'Материалы не найдены. Попробуйте другой запрос.';
      list.appendChild(empty);
      return;
    }
    filtered.forEach((item) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'theory-os-library-item';
      btn.classList.toggle('is-active', Number(item.id) === Number(theorySelectedBlockId));
      btn.textContent = item.title;
      btn.addEventListener('click', () => openSandboxTheoryBlock(item.id));
      list.appendChild(btn);
    });
  }

  function renderTheoryCoursePicker() {
    if (!theoryRoot) return;
    const trigger = theoryRoot.querySelector('#sandbox-theory-course-trigger');
    const menu = theoryRoot.querySelector('#sandbox-theory-course-menu');
    const label = theoryRoot.querySelector('#sandbox-theory-course-label');
    if (!trigger || !menu || !label) return;
    menu.replaceChildren();
    const options = [{ id: null, title: 'Все предметы' }, ...theoryCourses];
    const active = options.find((c) => Number(c.id || 0) === Number(theorySelectedCourseId || 0)) || options[0];
    label.textContent = active.title;
    options.forEach((course) => {
      const opt = document.createElement('button');
      opt.type = 'button';
      opt.setAttribute('role', 'option');
      const isSelected = Number(course.id || 0) === Number(theorySelectedCourseId || 0);
      opt.setAttribute('aria-selected', String(isSelected));
      opt.className = `w-full text-left px-3 py-1.5 text-xs rounded-lg flex items-center justify-between gap-2 cursor-pointer transition-colors ${isSelected ? 'bg-indigo-50 text-indigo-700 font-bold' : 'text-slate-700 hover:bg-slate-50 font-medium'}`;
      opt.innerHTML = `<span></span>${isSelected ? '<i class="ph-bold ph-check text-indigo-600"></i>' : ''}`;
      opt.querySelector('span').textContent = course.title;
      opt.addEventListener('click', () => {
        theorySelectedCourseId = course.id;
        menu.classList.add('hidden');
        trigger.setAttribute('aria-expanded', 'false');
        renderTheoryCoursePicker();
        renderTheoryList();
      });
      menu.appendChild(opt);
    });
  }

  async function openSandboxTheoryBlock(blockId) {
    if (!theoryRoot) return;
    theorySelectedBlockId = blockId;
    renderTheoryList();
    const status = theoryRoot.querySelector('#theory-os-status');
    const reader = theoryRoot.querySelector('#theory-os-reading');
    if (status) status.textContent = 'Загрузка…';
    try {
      const resp = await fetch(`/sandbox/api/theory-library?block_id=${encodeURIComponent(blockId)}`, { credentials: 'same-origin' });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.success) throw new Error(data.error || 'Не удалось загрузить материал');
      if (reader) {
        const html = (data.sections || []).map((s) => `<section class="mb-5">${s.html || ''}</section>`).join('');
        reader.replaceChildren();
        const heading = document.createElement('h2');
        heading.className = 'text-base font-black text-slate-900 mb-3';
        heading.textContent = data.title || '';
        const body = document.createElement('div');
        body.innerHTML = html;
        reader.append(heading, body);
        if (typeof window.renderMathInElement === 'function') {
          try {
            window.renderMathInElement(reader, {
              delimiters: [
                { left: '$$', right: '$$', display: true },
                { left: '$', right: '$', display: false },
                { left: '\\(', right: '\\)', display: false },
                { left: '\\[', right: '\\]', display: true },
              ],
              throwOnError: false,
            });
          } catch (_) {}
        }
      }
      if (status) status.textContent = 'Готово';
    } catch (err) {
      if (status) status.textContent = err.message || 'Ошибка загрузки';
    }
  }

  async function loadSandboxTheoryLibrary() {
    if (!theoryRoot || theoryLoaded) return;
    const status = theoryRoot.querySelector('#theory-os-status');
    if (status) status.textContent = 'Загрузка…';
    try {
      const resp = await fetch('/sandbox/api/theory-library', { credentials: 'same-origin' });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || !data.success) throw new Error(data.error || 'Не удалось загрузить теорию');
      theoryLoaded = true;
      theoryCourses = data.courses || [];
      theoryItems = data.items || [];
      renderTheoryCoursePicker();
      renderTheoryList();
      if (status) status.textContent = `${theoryItems.length} тем`;
      if (theoryItems.length && !theorySelectedBlockId) {
        openSandboxTheoryBlock(theoryItems[0].id);
      }
    } catch (err) {
      if (status) status.textContent = err.message || 'Ошибка';
    }
  }

  if (theoryRoot) {
    theoryRoot.querySelector('#sandbox-theory-search')?.addEventListener('input', renderTheoryList);
    const trigger = theoryRoot.querySelector('#sandbox-theory-course-trigger');
    const menu = theoryRoot.querySelector('#sandbox-theory-course-menu');
    trigger?.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = menu?.classList.contains('hidden');
      menu?.classList.toggle('hidden', !willOpen);
      trigger.setAttribute('aria-expanded', String(Boolean(willOpen)));
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('#sandbox-theory-course-wrap')) {
        menu?.classList.add('hidden');
        trigger?.setAttribute('aria-expanded', 'false');
      }
    });
    document.getElementById('dock-icon-theory-window')?.addEventListener('click', () => {
      loadSandboxTheoryLibrary();
    });
  }
})();
