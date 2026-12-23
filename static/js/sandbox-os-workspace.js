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
    if (!pageId || !['code', 'editor', 'notes'].includes(field)) return;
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
    const notes = active
      ? (document.getElementById('notes-textarea')?.value ?? snapshot.notes ?? cached.notes ?? '')
      : (snapshot.notes ?? cached.notes ?? '');
    return { code: String(code), editor, notes: String(notes) };
  }

  function applyState(pageId, state) {
    const dirty = dirtyFields.get(pageId) || new Set();
    if (!dirty.has('editor') && state.editor && typeof state.editor === 'object') {
      window.applySandboxPageFiles?.(pageId, state.editor);
    } else if (!dirty.has('code') && !dirty.has('editor')) {
      window.applySandboxPageCode?.(pageId, String(state.code || ''));
    }
    if (!dirty.has('notes') && pageId === activePageId()) {
      const notes = document.getElementById('notes-textarea');
      if (notes) notes.value = String(state.notes || '');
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
    if (!response.ok) throw new Error(data.error || 'Не удалось загрузить состояние страницы.');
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
        if (!response.ok) throw new Error(result.error || 'Сервер не сохранил изменения.');

        versions.set(pageId, Number(result.version || 0));
        cachedStates.set(pageId, result.state && typeof result.state === 'object' ? result.state : desired);
        const latest = readLocalState(pageId);
        const remaining = dirtyFields.get(pageId) || new Set();
        for (const field of ['code', 'notes']) {
          if (remaining.has(field) && equalValue(latest[field], captured[field])) remaining.delete(field);
        }
        if (remaining.has('editor') && equalValue(latest.editor, captured.editor)) remaining.delete('editor');
        if (remaining.size) scheduleSave(pageId, 150);
        else {
          dirtyFields.delete(pageId);
          localSnapshots.delete(pageId);
        }
        setStatus('Все изменения сохранены', 'saved');
      } catch (error) {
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
  window.addEventListener('pagehide', () => {
    if (readOnly) return;
    const pageId = activePageId();
    if (pageId && dirtyFields.get(pageId)?.size) savePage(pageId, true);
  });

  const initialPage = activePageId();
  if (initialPage) loadPage(initialPage).catch(() => setStatus('Не удалось загрузить страницу', 'offline'));
})();
