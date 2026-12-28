/* BooStudy Unified QA Dock & Floating Runner HUD v3.33.0
 * Loaded ONLY for QA roles (creator/admin/chief_tester/tester) or SANDBOX_MODE=1.
 * Features:
 * - Single compact draggable/collapsible dock (HUD / Bug / X-Ray / Sandbox TG+FORCE)
 * - Persistent Runner HUD across page navigations (sessionStorage + server TestRun sync)
 * - 1-click role switch directly inside HUD
 * - Hotkeys P / F / B / N strictly ignored inside input/textarea/contenteditable/.cm-editor
 */
(function () {
  'use strict';
  if (window.__QA_HUD_INIT__) return;
  window.__QA_HUD_INIT__ = true;

  const STATE_KEY = 'boostudy_qa_hud_state_v1';
  const DOCK_POS_KEY = 'boostudy_qa_dock_pos_v1';
  const DOCK_COL_KEY = 'boostudy_qa_dock_collapsed_v1';

  let hudState = null;
  let timerId = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function loadState() {
    try {
      const raw = sessionStorage.getItem(STATE_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_) { return null; }
  }

  function saveState(st) {
    hudState = st;
    window.__QA_ACTIVE_HUD__ = st ? {
      test_run_id: st.run_id || null,
      test_case_id: currentCase(st)?.id || null,
    } : null;
    try {
      if (st) sessionStorage.setItem(STATE_KEY, JSON.stringify(st));
      else sessionStorage.removeItem(STATE_KEY);
    } catch (_) {}
  }

  function currentCase(st) {
    if (!st || !Array.isArray(st.cases) || !st.cases.length) return null;
    const idx = Math.max(0, Math.min(st.cases.length - 1, st.index || 0));
    return st.cases[idx] || null;
  }

  function fmtTimer(sec) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  function isEditableTarget(el) {
    if (!el) return false;
    const tag = (el.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
    if (el.isContentEditable) return true;
    if (el.closest && el.closest('[contenteditable="true"], .cm-editor, .CodeMirror, .monaco-editor')) return true;
    return false;
  }

  function ensureHud() {
    let el = document.getElementById('qa-runner-hud');
    if (el) return el;
    el = document.createElement('aside');
    el.id = 'qa-runner-hud';
    el.className = 'qa-hud';
    el.setAttribute('aria-label', 'QA Runner HUD');
    document.body.appendChild(el);
    return el;
  }

  function renderHud() {
    const el = ensureHud();
    if (!hudState || !hudState.open) {
      el.classList.remove('is-open');
      if (timerId) { clearInterval(timerId); timerId = null; }
      return;
    }
    el.classList.toggle('is-left', hudState.side === 'left');
    el.classList.toggle('is-minimized', !!hudState.minimized);
    el.classList.add('is-open');

    const tc = currentCase(hudState);
    if (!tc) {
      el.innerHTML = `
        <div class="qa-hud-head">
          <span class="qa-hud-progress">QA Runner HUD</span>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
        </div>
        <div class="qa-hud-body">
          <div style="font-size:12.5px;color:var(--qa-text-2)">Нет активного прогона. Запустите тест-кейс или прогон из QA Center.</div>
          <a class="qa-ui-btn qa-ui-btn-primary" href="/qa">Открыть QA Center</a>
        </div>`;
      el.querySelector('#qa-hud-close')?.addEventListener('click', closeHud);
      return;
    }

    const total = hudState.cases.length;
    const pos = Math.min(total, (hudState.index || 0) + 1);
    const prio = String(tc.priority || 'P2').toUpperCase();
    const prioCls = (prio === 'P0' || prio === 'P1') ? '' : 'is-p2';
    const meta = window.__QA_META__ || {};
    const curRole = String(meta.role || '').toLowerCase();
    const reqRole = String(tc.required_role || '').toLowerCase();
    const roleMismatch = reqRole && curRole && !(curRole === reqRole || (reqRole === 'teacher' && curRole === 'tutor') || (reqRole === 'tutor' && curRole === 'teacher'));
    const checked = hudState.checked || {};
    const elapsed = Math.max(0, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));

    const stepsHtml = (tc.steps && tc.steps.length)
      ? tc.steps.map((s, i) => {
          const skey = tc.id + ':' + (s.id || s.step_number || i);
          const isDone = !!checked[skey];
          return `<label class="qa-hud-step ${isDone ? 'is-done' : ''}" data-skey="${esc(skey)}">
            <input type="checkbox" ${isDone ? 'checked' : ''} data-step-chk="${esc(skey)}">
            <span><strong>${i + 1}.</strong> ${esc(s.action_text || '')}${s.expected_result ? `<span class="qa-hud-step-exp">Ожидание: ${esc(s.expected_result)}</span>` : ''}</span>
          </label>`;
        }).join('')
      : `<div style="font-size:12px;color:var(--qa-text-3)">${esc(tc.description || 'Отметьте вердикт после проверки сценария на странице.')}</div>`;

    el.innerHTML = `
      <div class="qa-hud-head">
        <div class="qa-hud-head-left">
          <span class="qa-hud-prio ${prioCls}">${esc(prio)}</span>
          <span class="qa-hud-progress">${pos} / ${total}</span>
          <span class="qa-hud-timer" id="qa-hud-timer">${fmtTimer(elapsed)}</span>
        </div>
        <div style="display:flex;align-items:center;gap:2px">
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-side" title="Перенести влево/вправо"><i class="ph ph-arrows-left-right"></i></button>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-min" title="Свернуть"><i class="ph ${hudState.minimized ? 'ph-caret-down' : 'ph-minus'}"></i></button>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-close" title="Закрыть HUD"><i class="ph ph-x"></i></button>
        </div>
      </div>
      <div class="qa-hud-body">
        <h4 class="qa-hud-title">#${esc(tc.id)} · ${esc(tc.title)}</h4>
        <div class="qa-hud-meta">
          <span class="qa-hud-chip">${esc(tc.area || 'Общее')}</span>
          ${reqRole ? `<span class="qa-hud-chip">Роль: ${esc(reqRole)}</span>` : ''}
          ${hudState.run_title ? `<span class="qa-hud-chip">${esc(hudState.run_title)}</span>` : ''}
        </div>
        ${roleMismatch && meta.is_sandbox ? `
          <div class="qa-hud-role-warn">
            <span>Нужна роль: <strong>${esc(reqRole)}</strong></span>
            <button type="button" class="qa-ui-btn" id="qa-hud-role-btn" style="padding:4px 8px;font-size:11px">Переключиться</button>
          </div>` : ''}
        <div class="qa-hud-steps">${stepsHtml}</div>
      </div>
      <div class="qa-hud-foot">
        <button type="button" class="qa-hud-verdict is-pass" data-verdict="PASSED">Pass<kbd>P</kbd></button>
        <button type="button" class="qa-hud-verdict is-fail" data-verdict="FAILED">Fail<kbd>F</kbd></button>
        <button type="button" class="qa-hud-verdict is-blocked" data-verdict="BLOCKED">Block<kbd>B</kbd></button>
        <button type="button" class="qa-hud-verdict" data-verdict="SKIPPED">Skip<kbd>N</kbd></button>
      </div>`;

    el.querySelector('#qa-hud-close')?.addEventListener('click', closeHud);
    el.querySelector('#qa-hud-side')?.addEventListener('click', () => {
      hudState.side = hudState.side === 'left' ? 'right' : 'left';
      saveState(hudState);
      renderHud();
    });
    el.querySelector('#qa-hud-min')?.addEventListener('click', () => {
      hudState.minimized = !hudState.minimized;
      saveState(hudState);
      renderHud();
    });
    el.querySelector('#qa-hud-role-btn')?.addEventListener('click', async () => {
      const r = await fetch('/api/qa/hud/switch-role', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role: reqRole, next: window.location.pathname + window.location.search }),
      });
      const d = await r.json();
      if (d.success) window.location.reload();
      else if (window.qaToast) window.qaToast(d.error || 'Не удалось сменить роль', 'err');
    });
    el.querySelectorAll('[data-step-chk]').forEach(chk => {
      chk.addEventListener('change', () => {
        hudState.checked = hudState.checked || {};
        hudState.checked[chk.dataset.stepChk] = chk.checked;
        saveState(hudState);
        chk.closest('.qa-hud-step')?.classList.toggle('is-done', chk.checked);
      });
    });
    el.querySelectorAll('[data-verdict]').forEach(btn => {
      btn.addEventListener('click', () => applyVerdict(btn.dataset.verdict));
    });

    if (timerId) clearInterval(timerId);
    timerId = setInterval(() => {
      const tEl = document.getElementById('qa-hud-timer');
      if (!tEl || !hudState || !hudState.open) return;
      const sec = Math.max(0, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));
      tEl.textContent = fmtTimer(sec);
    }, 1000);
  }

  function closeHud() {
    if (!hudState) return;
    hudState.open = false;
    saveState(hudState);
    renderHud();
  }

  async function applyVerdict(verdict) {
    if (!hudState) return;
    const tc = currentCase(hudState);
    if (!tc) return;
    const durationSec = Math.max(1, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));
    const checkedKeys = Object.keys(hudState.checked || {}).filter(k => k.startsWith(tc.id + ':') && hudState.checked[k]);

    if (verdict === 'FAILED' && window.openQaBlackboxModal) {
      const firstUnchecked = (tc.steps || []).find((s, i) => !(hudState.checked || {})[tc.id + ':' + (s.id || s.step_number || i)]);
      window.openQaBlackboxModal({
        title: `Сбой в кейсе #${tc.id}: ${tc.title}`,
        module: tc.area || '',
        severity: (tc.priority === 'P0' || tc.priority === 'P1') ? 'CRITICAL' : 'HIGH',
        test_case_id: tc.id,
        test_run_id: hudState.run_id || null,
        step_failed: firstUnchecked ? firstUnchecked.action_text : '',
        onSubmitted: async (d) => {
          await persistResult(tc.id, 'FAILED', checkedKeys, durationSec, d.bug_id);
          advanceNext();
        },
      });
      return;
    }

    await persistResult(tc.id, verdict, checkedKeys, durationSec, null);
    if (window.qaToast) window.qaToast(`#${tc.id}: ${verdict}`, verdict === 'PASSED' ? 'ok' : '');
    advanceNext();
  }

  async function persistResult(tcId, verdict, checkedKeys, durationSec, bugId) {
    if (hudState && hudState.run_id) {
      try {
        await fetch(`/api/qa/runs/${hudState.run_id}/result`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            test_case_id: tcId,
            verdict,
            checked_steps: checkedKeys,
            duration_sec: durationSec,
            bug_report_id: bugId,
          }),
        });
      } catch (_) {}
    } else if (verdict === 'PASSED' || verdict === 'FAILED') {
      try {
        await fetch(`/api/qa/test-cases/${tcId}/status`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: verdict }),
        });
      } catch (_) {}
    }
  }

  function advanceNext() {
    if (!hudState) return;
    if (hudState.index + 1 < hudState.cases.length) {
      hudState.index += 1;
      hudState.case_started_at = Date.now();
      saveState(hudState);
      const nextTc = currentCase(hudState);
      if (nextTc && nextTc.target_url && nextTc.target_url.startsWith('/') && nextTc.target_url !== window.location.pathname) {
        window.location.href = nextTc.target_url;
        return;
      }
      renderHud();
    } else {
      if (window.qaToast) window.qaToast('Все кейсы прогона завершены!', 'ok');
      closeHud();
    }
  }

  // Hotkeys P / F / B / N ONLY when HUD open & focus NOT in editable/code editor
  document.addEventListener('keydown', (ev) => {
    if (!hudState || !hudState.open || hudState.minimized) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (document.getElementById('qa-bb-backdrop')?.classList.contains('is-open')) return;
    if (isEditableTarget(ev.target) || isEditableTarget(document.activeElement)) return;
    const k = (ev.key || '').toLowerCase();
    if (k === 'p') { ev.preventDefault(); applyVerdict('PASSED'); }
    else if (k === 'f') { ev.preventDefault(); applyVerdict('FAILED'); }
    else if (k === 'b') { ev.preventDefault(); applyVerdict('BLOCKED'); }
    else if (k === 'n') { ev.preventDefault(); applyVerdict('SKIPPED'); }
  });

  // Draggable & collapsible dock
  function initDock() {
    const dock = document.getElementById('qa-unified-dock');
    if (!dock) return;
    try {
      const savedPos = JSON.parse(localStorage.getItem(DOCK_POS_KEY) || 'null');
      if (savedPos && Number.isFinite(savedPos.left) && Number.isFinite(savedPos.top)) {
        dock.style.left = Math.max(8, Math.min(window.innerWidth - 100, savedPos.left)) + 'px';
        dock.style.top = Math.max(8, Math.min(window.innerHeight - 48, savedPos.top)) + 'px';
        dock.style.right = 'auto';
        dock.style.bottom = 'auto';
      }
      if (localStorage.getItem(DOCK_COL_KEY) === '1') dock.classList.add('is-collapsed');
    } catch (_) {}

    const grip = dock.querySelector('.qa-dock-grip');
    if (grip) {
      let dragging = false, sx = 0, sy = 0, il = 0, it = 0;
      grip.addEventListener('pointerdown', (e) => {
        dragging = true;
        sx = e.clientX; sy = e.clientY;
        const r = dock.getBoundingClientRect();
        il = r.left; it = r.top;
        try { grip.setPointerCapture(e.pointerId); } catch (_) {}
      });
      grip.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        const nl = Math.max(8, Math.min(window.innerWidth - dock.offsetWidth - 8, il + (e.clientX - sx)));
        const nt = Math.max(8, Math.min(window.innerHeight - dock.offsetHeight - 8, it + (e.clientY - sy)));
        dock.style.left = nl + 'px'; dock.style.top = nt + 'px';
        dock.style.right = 'auto'; dock.style.bottom = 'auto';
      });
      grip.addEventListener('pointerup', () => {
        if (!dragging) return;
        dragging = false;
        const r = dock.getBoundingClientRect();
        try { localStorage.setItem(DOCK_POS_KEY, JSON.stringify({ left: Math.round(r.left), top: Math.round(r.top) })); } catch (_) {}
      });
    }

    dock.querySelector('#qa-dock-collapse')?.addEventListener('click', () => {
      dock.classList.add('is-collapsed');
      try { localStorage.setItem(DOCK_COL_KEY, '1'); } catch (_) {}
    });
    dock.querySelector('#qa-dock-expand')?.addEventListener('click', () => {
      dock.classList.remove('is-collapsed');
      try { localStorage.setItem(DOCK_COL_KEY, '0'); } catch (_) {}
    });
  }

  window.QAHud = {
    toggle: function () {
      if (!hudState) {
        hudState = { open: true, cases: [], index: 0, side: 'right', minimized: false, checked: {}, case_started_at: Date.now() };
      } else {
        hudState.open = !hudState.open;
      }
      saveState(hudState);
      renderHud();
    },
    startRun: async function (runId, startCaseId, navigate) {
      const r = await fetch(`/api/qa/runs/${runId}`, { credentials: 'same-origin' });
      const d = await r.json();
      if (!r.ok || !d.success || !d.run) {
        if (window.qaToast) window.qaToast(d.error || 'Не удалось загрузить прогон', 'err');
        return;
      }
      const cases = (d.run.results || []).map(res => res.test_case).filter(Boolean);
      let idx = 0;
      if (startCaseId) {
        const found = cases.findIndex(c => Number(c.id) === Number(startCaseId));
        if (found >= 0) idx = found;
      } else {
        const firstPending = (d.run.results || []).findIndex(res => res.verdict === 'PENDING');
        if (firstPending >= 0) idx = firstPending;
      }
      saveState({
        open: true,
        minimized: false,
        side: 'right',
        run_id: d.run.id,
        run_title: d.run.title,
        cases,
        index: idx,
        checked: {},
        case_started_at: Date.now(),
      });
      const tc = cases[idx];
      if (navigate && tc && tc.target_url && tc.target_url.startsWith('/')) {
        window.location.href = tc.target_url;
        return;
      }
      renderHud();
    },
    startCase: async function (tcId, navigate) {
      const r = await fetch(`/api/qa/hud/test-case/${tcId}`, { credentials: 'same-origin' });
      const d = await r.json();
      if (!r.ok || !d.success || !d.test_case) {
        if (window.qaToast) window.qaToast(d.error || 'Кейс не найден', 'err');
        return;
      }
      const tc = d.test_case;
      saveState({
        open: true,
        minimized: false,
        side: 'right',
        run_id: null,
        run_title: '',
        cases: [tc],
        index: 0,
        checked: {},
        case_started_at: Date.now(),
      });
      if (navigate && tc.target_url && tc.target_url.startsWith('/')) {
        window.location.href = tc.target_url;
        return;
      }
      renderHud();
    },
  };

  // Boot: restore state across page navigations + check URL query params (?qa_run= / ?qa_case=)
  document.addEventListener('DOMContentLoaded', () => {
    initDock();
    hudState = loadState();
    const params = new URLSearchParams(window.location.search);
    const qRun = params.get('qa_run');
    const qCase = params.get('qa_case');
    if (qRun) {
      window.QAHud.startRun(parseInt(qRun, 10), qCase ? parseInt(qCase, 10) : null, false);
    } else if (qCase) {
      window.QAHud.startCase(parseInt(qCase, 10), false);
    } else if (hudState && hudState.open) {
      saveState(hudState);
      renderHud();
    }
  });
})();
