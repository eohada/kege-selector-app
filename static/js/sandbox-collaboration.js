(() => {
  const configNode = document.getElementById('trainer-os-config');
  if (!configNode) return;
  let config;
  try { config = JSON.parse(configNode.textContent || '{}'); }
  catch (_) { return; }
  if (!config.sandbox_mode || !Number(config.sandbox_workspace_id)) return;

  const workspaceId = Number(config.sandbox_workspace_id);
  const ownerMode = typeof config.sandbox_is_owner === 'boolean'
    ? config.sandbox_is_owner
    : !config.sandbox_is_staff;
  const root = document.getElementById('sandbox-collaboration-content');
  const panel = document.getElementById('sandbox-collaboration-panel');
  const status = document.getElementById('sandbox-collaboration-status');
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  let socket = null;
  let pollTimer = null;
  let requestPending = false;

  const escape = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);

  async function request(url, options = {}) {
    const response = await fetch(url, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.method ? { 'X-CSRFToken': csrf() } : {}) },
      ...options,
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || 'Не удалось выполнить действие.');
    return payload;
  }

  function announce(message, error = false) {
    if (status) {
      status.textContent = message;
      status.dataset.state = error ? 'error' : 'ok';
    }
    if (window.showToast) window.showToast(message, error ? 'error' : 'success');
  }

  function button(label, action, value, variant = '') {
    return `<button class="sandbox-collab-action ${variant}" type="button" data-collab-action="${action}" data-collab-id="${escape(value)}">${escape(label)}</button>`;
  }

  function renderOwnerState(data) {
    if (!root) return;
    const requests = Array.isArray(data.requests) ? data.requests : [];
    const participants = Array.isArray(data.participants) ? data.participants : [];
    const count = document.getElementById('sandbox-collaboration-count');
    if (count) {
      count.hidden = participants.length === 0;
      count.textContent = String(participants.length);
    }
    const pendingHtml = requests.length ? requests.map((item) => `
      <article class="sandbox-collab-card">
        <div class="sandbox-collab-person"><strong>${escape(item.name)}</strong><span>${escape(item.role === 'teacher' ? 'Преподаватель' : item.role)}</span></div>
        ${item.message ? `<p>${escape(item.message)}</p>` : ''}
        <div class="sandbox-collab-actions">${button('Разрешить', 'accept', item.id, 'is-primary')}${button('Отклонить', 'reject', item.id)}</div>
      </article>`).join('') : '<p class="sandbox-collaboration-empty">Новых запросов нет.</p>';
    const participantsHtml = participants.length ? participants.map((item) => `
      <article class="sandbox-collab-card">
        <div class="sandbox-collab-person"><strong>${escape(item.name)}</strong><span>${escape(item.role === 'teacher' ? 'Преподаватель' : item.role)} · совместная работа</span></div>
        <p>Доступ завершится ${escape(new Date(item.expires_at).toLocaleString())}.</p>
        <div class="sandbox-collab-actions">${button('Отозвать доступ', 'revoke', item.session_id, 'is-danger')}</div>
      </article>`).join('') : '<p class="sandbox-collaboration-empty">Участников нет.</p>';
    root.innerHTML = `<section class="sandbox-collab-group"><h3>Ожидают разрешения</h3>${pendingHtml}</section><section class="sandbox-collab-group"><h3>В пространстве</h3>${participantsHtml}</section>`;
  }

  async function refreshOwnerState() {
    if (!ownerMode) return;
    try { renderOwnerState(await request(`/sandbox/api/workspaces/${workspaceId}/collaboration`)); }
    catch (error) { announce(error.message, true); }
  }

  async function refreshStaffSessions() {
    if (ownerMode) return;
    try {
      const result = await request('/sandbox/api/staff/collaboration-sessions');
      const active = (result.sessions || []).find((item) => Number(item.workspace_id) === workspaceId);
      if (active && config.sandbox_readonly) window.location.assign(active.href);
    } catch (_) { /* Access may have been removed; the next protected request is authoritative. */ }
  }

  async function postAction(url, body = {}) {
    return request(url, { method: 'POST', body: JSON.stringify(body) });
  }

  panel?.addEventListener('click', async (event) => {
    const actionButton = event.target.closest('[data-collab-action]');
    if (!actionButton) return;
    const action = actionButton.dataset.collabAction;
    const id = encodeURIComponent(actionButton.dataset.collabId || '');
    actionButton.disabled = true;
    try {
      if (action === 'accept' || action === 'reject') {
        await postAction(`/sandbox/api/workspaces/${workspaceId}/access-requests/${id}/resolve`, { decision: action });
        announce(action === 'accept' ? 'Совместный доступ разрешён на одну сессию.' : 'Запрос отклонён.');
        await refreshOwnerState();
      } else if (action === 'revoke') {
        await postAction(`/sandbox/api/workspaces/${workspaceId}/collaboration-sessions/${id}/revoke`);
        announce('Доступ отозван.');
        await refreshOwnerState();
      }
    } catch (error) {
      announce(error.message, true);
    } finally {
      actionButton.disabled = false;
    }
  });

  document.getElementById('sandbox-collaboration-open')?.addEventListener('click', async (event) => {
    const open = panel?.hidden;
    if (panel) panel.hidden = !open;
    event.currentTarget.setAttribute('aria-expanded', String(Boolean(open)));
    if (open) await refreshOwnerState();
  });
  document.getElementById('sandbox-collaboration-close')?.addEventListener('click', () => {
    if (panel) panel.hidden = true;
    document.getElementById('sandbox-collaboration-open')?.setAttribute('aria-expanded', 'false');
  });

  document.getElementById('sandbox-request-collaboration')?.addEventListener('click', async (event) => {
    const actionButton = event.currentTarget;
    if (requestPending) return;
    requestPending = true;
    actionButton.disabled = true;
    try {
      const data = await postAction(`/sandbox/shared/${workspaceId}/access-request`, {});
      announce(data.already_active ? 'Совместная сессия уже действует.' : data.created ? 'Запрос отправлен ученику.' : 'Запрос уже ожидает ответа.');
      await refreshStaffSessions();
    } catch (error) {
      announce(error.message, true);
    } finally {
      requestPending = false;
      actionButton.disabled = false;
    }
  });

  document.getElementById('sandbox-close-collaboration')?.addEventListener('click', async (event) => {
    const sessionId = encodeURIComponent(event.currentTarget.dataset.sessionId || '');
    event.currentTarget.disabled = true;
    try {
      await postAction(`/sandbox/api/staff/collaboration-sessions/${sessionId}/close`);
      window.location.assign(`/sandbox/shared/${workspaceId}`);
    } catch (error) {
      announce(error.message, true);
      event.currentTarget.disabled = false;
    }
  });

  const hasActiveCollab = Boolean(
    !ownerMode
    || config.sandbox_collaboration_expires_at
    || config.sandbox_has_active_collab
  );
  if (hasActiveCollab && typeof window.io === 'function') {
    socket = window.io('/sandbox-workspace', {
      path: '/socket.io',
      transports: ['polling', 'websocket'],
      reconnection: true,
      reconnectionDelay: 500,
      reconnectionDelayMax: 2500,
    });
    socket.on('connect', () => {
      if (ownerMode || !config.sandbox_readonly) socket.emit('join_workspace', { workspace_id: workspaceId });
    });
    socket.on('workspace_access_request', (payload) => {
      if (ownerMode && Number(payload.workspace_id) === workspaceId) {
        announce('Поступил запрос на совместную работу.');
        refreshOwnerState();
      }
    });
    socket.on('workspace_access_approved', (payload) => {
      if (!ownerMode && Number(payload.workspace_id) === workspaceId && payload.href) window.location.assign(payload.href);
    });
    socket.on('workspace_access_revoked', (payload) => {
      if (!ownerMode && Number(payload.workspace_id) === workspaceId) window.location.assign(payload.href || `/sandbox/shared/${workspaceId}`);
    });
    socket.on('workspace_session_closed', (payload) => {
      if (!ownerMode && Number(payload.workspace_id) === workspaceId) window.location.assign(`/sandbox/shared/${workspaceId}`);
    });
    socket.on('workspace_operations', (payload) => {
      if (Number(payload.workspace_id) === workspaceId && payload.client_id !== window.boostudyWhiteboardClientId) {
        window.refreshSandboxBoardSnapshot?.();
      }
    });
    socket.on('workspace_page_state_updated', (payload) => {
      if (Number(payload.workspace_id) === workspaceId && Number(payload.actor_user_id) !== Number(config.user_id)) {
        window.refreshSandboxPageState?.(String(payload.page_id || ''));
      }
    });
    socket.on('disconnect', () => announce('Соединение с участниками прервано.', true));
  }

  const refresh = ownerMode ? refreshOwnerState : refreshStaffSessions;
  pollTimer = window.setInterval(refresh, 20_000);
  window.addEventListener('pagehide', () => {
    if (pollTimer) window.clearInterval(pollTimer);
    socket?.disconnect();
  }, { once: true });
  if (ownerMode) refreshOwnerState();
  else refreshStaffSessions();
})();
