/* BooStudy Unified QA Dock & Floating Runner HUD v3.33.2
 * - No unexpected auto-advance on Fail, Block, OR Skip!
 * - Step-level Block & Fail badges directly on checklist rows
 * - Freely draggable collapsed dock & HUD header
 */
(function () {
  'use strict';
  if (window.__QA_HUD_INIT__) return;
  if (new URLSearchParams(window.location.search).get('qa_vp_preview') === '1') return;
  window.__QA_HUD_INIT__ = true;

  const STATE_KEY = 'boostudy_qa_hud_state_v1';
  const DOCK_POS_KEY = 'boostudy_qa_dock_pos_v1';
  const DOCK_COL_KEY = 'boostudy_qa_dock_collapsed_v1';
  const HUD_POS_KEY = 'boostudy_qa_hud_pos_v1';

  let hudState = null;
  let timerId = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function loadState() {
    try { const raw = sessionStorage.getItem(STATE_KEY); return raw ? JSON.parse(raw) : null; } catch (_) { return null; }
  }
  function saveState(st) {
    hudState = st;
    window.__QA_ACTIVE_HUD__ = st ? { test_run_id: st.run_id || null, test_case_id: currentCase(st)?.id || null } : null;
    try {
      if (st) sessionStorage.setItem(STATE_KEY, JSON.stringify(st));
      else sessionStorage.removeItem(STATE_KEY);
    } catch (_) {}
  }
  function currentCase(st) {
    if (!st || !Array.isArray(st.cases) || !st.cases.length) return null;
    return st.cases[Math.max(0, Math.min(st.cases.length - 1, st.index || 0))] || null;
  }
  function fmtTimer(sec) {
    return String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0');
  }
  function isEditableTarget(el) {
    if (!el) return false;
    const tag = (el.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
    if (el.isContentEditable) return true;
    if (el.closest && el.closest('[contenteditable="true"], .cm-editor, .CodeMirror, .monaco-editor')) return true;
    return false;
  }
  function applySavedPos(el, key) {
    try {
      const p = JSON.parse(localStorage.getItem(key) || 'null');
      if (p && Number.isFinite(p.left) && Number.isFinite(p.top)) {
        el.style.left = Math.max(8, Math.min(window.innerWidth - (el.offsetWidth || 60) - 8, p.left)) + 'px';
        el.style.top = Math.max(8, Math.min(window.innerHeight - (el.offsetHeight || 40) - 8, p.top)) + 'px';
        el.style.right = 'auto'; el.style.bottom = 'auto';
      }
    } catch (_) {}
  }
  function attachDrag(handle, targetEl, storageKey, onPlainClick) {
    if (!handle || !targetEl || handle.dataset.qaDragBound === '1') return;
    handle.dataset.qaDragBound = '1';
    let dragging = false, moved = false, sx = 0, sy = 0, il = 0, it = 0;
    handle.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button.qa-hud-icon-btn')) return;
      dragging = true; moved = false; sx = e.clientX; sy = e.clientY;
      const r = targetEl.getBoundingClientRect(); il = r.left; it = r.top;
      targetEl.classList.add('is-dragging');
      try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    });
    handle.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - sx, dy = e.clientY - sy;
      if (Math.hypot(dx, dy) > 4) moved = true;
      if (!moved) return;
      targetEl.style.left = Math.max(8, Math.min(window.innerWidth - targetEl.offsetWidth - 8, il + dx)) + 'px';
      targetEl.style.top = Math.max(8, Math.min(window.innerHeight - targetEl.offsetHeight - 8, it + dy)) + 'px';
      targetEl.style.right = 'auto'; targetEl.style.bottom = 'auto';
    });
    handle.addEventListener('pointerup', (e) => {
      if (!dragging) return;
      dragging = false; targetEl.classList.remove('is-dragging');
      try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
      if (moved) {
        const r = targetEl.getBoundingClientRect();
        try { localStorage.setItem(storageKey, JSON.stringify({ left: Math.round(r.left), top: Math.round(r.top) })); } catch (_) {}
      } else if (typeof onPlainClick === 'function') onPlainClick();
    });
  }
  function firstUncheckedStepIndex(tc, checked) {
    if (!tc || !Array.isArray(tc.steps)) return null;
    for (let i = 0; i < tc.steps.length; i++) {
      const s = tc.steps[i];
      if (!checked[tc.id + ':' + (s.id || s.step_number || i)]) return s.step_number || (i + 1);
    }
    return null;
  }
  function ensureHud() {
    let el = document.getElementById('qa-runner-hud');
    if (el) return el;
    el = document.createElement('aside');
    el.id = 'qa-runner-hud'; el.className = 'qa-hud'; el.setAttribute('aria-label', 'QA Runner HUD');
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
    el.classList.toggle('is-minimized', !!hudState.minimized);
    el.classList.add('is-open');
    applySavedPos(el, HUD_POS_KEY);

    const tc = currentCase(hudState);
    if (!tc) {
      el.innerHTML = `
        <div class="qa-hud-head" id="qa-hud-drag-head">
          <span class="qa-hud-progress"><i class="ph ph-dots-six-vertical"></i> QA Runner HUD</span>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
        </div>
        <div class="qa-hud-body">
          <div style="font-size:12.5px;color:var(--qa-text-2)">Нет активного прогона. Запустите тест-кейс или прогон из QA Center.</div>
          <a class="qa-ui-btn qa-ui-btn-primary" href="/qa">Открыть QA Center</a>
        </div>`;
      attachDrag(el.querySelector('#qa-hud-drag-head'), el, HUD_POS_KEY);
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
    const stepMarks = (hudState.step_marks && hudState.step_marks[tc.id]) || {};
    const caseVerdict = (hudState.verdicts && hudState.verdicts[tc.id]) || '';
    const bugsCnt = Number((hudState.bug_counts && hudState.bug_counts[tc.id]) || 0);
    const hasNext = (hudState.index || 0) + 1 < total;
    const elapsed = Math.max(0, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));

    const stepsHtml = (tc.steps && tc.steps.length)
      ? tc.steps.map((s, i) => {
          const num = s.step_number || (i + 1);
          const skey = tc.id + ':' + (s.id || num);
          const isDone = !!checked[skey];
          const mark = stepMarks[num] || null;
          const badge = mark
            ? (mark === 'BLOCKED' ? '<span class="qa-hud-step-badge">Block</span>' : `<span class="qa-hud-step-badge is-bug">Баг</span>`)
            : '';
          return `<label class="qa-hud-step ${isDone ? 'is-done' : ''}" data-skey="${esc(skey)}">
            <input type="checkbox" ${isDone ? 'checked' : ''} data-step-chk="${esc(skey)}">
            <span><strong>${num}.</strong> ${esc(s.action_text || '')}${badge}${s.expected_result ? `<span class="qa-hud-step-exp">Ожидание: ${esc(s.expected_result)}</span>` : ''}</span>
          </label>`;
        }).join('')
      : `<div style="font-size:12px;color:var(--qa-text-3)">${esc(tc.description || 'Отметьте вердикт после проверки сценария на странице.')}</div>`;

    const statusBanner = caseVerdict === 'BLOCKED'
      ? `<div class="qa-hud-status-row"><span>Заблокировано${hudState.last_step && hudState.last_step[tc.id] ? ' · Шаг ' + hudState.last_step[tc.id] : ''}</span>${bugsCnt > 0 ? `<span>Багов: ${bugsCnt}</span>` : ''}</div>`
      : (caseVerdict === 'SKIPPED' ? `<div class="qa-hud-status-row"><span>Пропущено</span></div>` : '');

    el.innerHTML = `
      <div class="qa-hud-head" id="qa-hud-drag-head" title="Перетащите панель в любое место">
        <div class="qa-hud-head-left">
          <i class="ph ph-dots-six-vertical" style="color:var(--qa-text-3);font-size:13px"></i>
          <span class="qa-hud-prio ${prioCls}">${esc(prio)}</span>
          <span class="qa-hud-progress">${pos} / ${total}</span>
          <span class="qa-hud-timer" id="qa-hud-timer">${fmtTimer(elapsed)}</span>
        </div>
        <div style="display:flex;align-items:center;gap:2px">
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
        ${statusBanner}
        ${bugsCnt > 0 ? `<div class="qa-hud-bug-row"><span><i class="ph ph-bug"></i> Багов по кейсу: <strong>${bugsCnt}</strong></span><button type="button" class="qa-ui-btn" id="qa-hud-add-bug" style="padding:3px 8px;font-size:11px">+ Ещё баг</button></div>` : ''}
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
      </div>
      ${hasNext ? `<div class="qa-hud-next-row"><button type="button" class="qa-ui-btn" id="qa-hud-next-btn" style="padding:4px 10px;font-size:11.5px">Следующий кейс <i class="ph ph-arrow-right"></i></button></div>` : ''}`;

    attachDrag(el.querySelector('#qa-hud-drag-head'), el, HUD_POS_KEY);
    el.querySelector('#qa-hud-close')?.addEventListener('click', closeHud);
    el.querySelector('#qa-hud-min')?.addEventListener('click', () => { hudState.minimized = !hudState.minimized; saveState(hudState); renderHud(); });
    el.querySelector('#qa-hud-add-bug')?.addEventListener('click', () => applyVerdict('FAILED'));
    el.querySelector('#qa-hud-next-btn')?.addEventListener('click', () => advanceNext());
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
    el.querySelectorAll('[data-verdict]').forEach(btn => btn.addEventListener('click', () => applyVerdict(btn.dataset.verdict)));

    if (timerId) clearInterval(timerId);
    timerId = setInterval(() => {
      const tEl = document.getElementById('qa-hud-timer');
      if (!tEl || !hudState || !hudState.open) return;
      tEl.textContent = fmtTimer(Math.max(0, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000)));
    }, 1000);
  }

  function closeHud() {
    if (!hudState) return;
    hudState.open = false; saveState(hudState); renderHud();
  }

  async function applyVerdict(verdict) {
    if (!hudState) return;
    const tc = currentCase(hudState);
    if (!tc) return;
    const durationSec = Math.max(1, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));
    const checkedKeys = Object.keys(hudState.checked || {}).filter(k => k.startsWith(tc.id + ':') && hudState.checked[k]);
    const autoStep = firstUncheckedStepIndex(tc, hudState.checked || {});

    if (verdict === 'FAILED' && window.openQaBlackboxModal) {
      window.openQaBlackboxModal({
        mode: 'bug',
        title: `Сбой в кейсе #${tc.id}: ${tc.title}`,
        module: tc.area || '',
        severity: (tc.priority === 'P0' || tc.priority === 'P1') ? 'CRITICAL' : 'HIGH',
        test_case_id: tc.id,
        test_run_id: hudState.run_id || null,
        steps: tc.steps || [],
        step_index: autoStep,
        showAdvanceOption: true,
        onSubmitted: async (d) => {
          hudState.bug_counts = hudState.bug_counts || {};
          hudState.bug_counts[tc.id] = (hudState.bug_counts[tc.id] || 0) + 1;
          hudState.verdicts = hudState.verdicts || {};
          hudState.verdicts[tc.id] = 'FAILED';
          if (d.step_index) {
            hudState.step_marks = hudState.step_marks || {};
            hudState.step_marks[tc.id] = hudState.step_marks[tc.id] || {};
            hudState.step_marks[tc.id][d.step_index] = 'BUG';
          }
          saveState(hudState);
          await persistResult(tc.id, 'FAILED', checkedKeys, durationSec, d.bug_id, null, d.step_index, d.step_label, null);
          if (d.advance) advanceNext();
          else renderHud();
        },
      });
      return;
    }

    if ((verdict === 'BLOCKED' || verdict === 'SKIPPED') && window.openQaBlackboxModal) {
      window.openQaBlackboxModal({
        mode: verdict,
        test_case_id: tc.id,
        test_run_id: hudState.run_id || null,
        steps: tc.steps || [],
        step_index: autoStep,
        showAdvanceOption: true,
        onSubmitted: async (d) => {
          hudState.verdicts = hudState.verdicts || {};
          hudState.verdicts[tc.id] = verdict;
          if (d.step_index) {
            hudState.last_step = hudState.last_step || {};
            hudState.last_step[tc.id] = d.step_index;
            hudState.step_marks = hudState.step_marks || {};
            hudState.step_marks[tc.id] = hudState.step_marks[tc.id] || {};
            hudState.step_marks[tc.id][d.step_index] = verdict;
          }
          saveState(hudState);
          await persistResult(tc.id, verdict, checkedKeys, durationSec, null, d.reason, d.step_index, d.step_label, d.evidence_screenshot);
          if (window.qaToast) window.qaToast(`#${tc.id}: ${verdict}` + (d.step_index ? ` (Шаг ${d.step_index})` : ''), '');
          if (d.advance) advanceNext();
          else renderHud();
        },
      });
      return;
    }

    hudState.verdicts = hudState.verdicts || {};
    hudState.verdicts[tc.id] = verdict;
    saveState(hudState);
    await persistResult(tc.id, verdict, checkedKeys, durationSec, null, null, null, null, null);
    if (window.qaToast) window.qaToast(`#${tc.id}: ${verdict}`, 'ok');
    advanceNext();
  }

  async function persistResult(tcId, verdict, checkedKeys, durationSec, bugId, reason, stepIndex, stepLabel, evidenceScreenshot) {
    if (hudState && hudState.run_id) {
      try {
        await fetch(`/api/qa/runs/${hudState.run_id}/result`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            test_case_id: tcId, verdict, checked_steps: checkedKeys, duration_sec: durationSec,
            bug_report_id: bugId || undefined, reason: reason || undefined,
            step_index: stepIndex || undefined, step_label: stepLabel || undefined,
            evidence_screenshot: evidenceScreenshot || undefined,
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
      hudState.index += 1; hudState.case_started_at = Date.now(); saveState(hudState);
      const nextTc = currentCase(hudState);
      if (nextTc && nextTc.target_url && nextTc.target_url.startsWith('/') && nextTc.target_url !== window.location.pathname) {
        window.location.href = nextTc.target_url; return;
      }
      renderHud();
    } else {
      if (window.qaToast) window.qaToast('Все кейсы прогона завершены!', 'ok');
      closeHud();
    }
  }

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

  function initDock() {
    const dock = document.getElementById('qa-unified-dock');
    if (!dock) return;
    try { if (localStorage.getItem(DOCK_COL_KEY) === '1') dock.classList.add('is-collapsed'); } catch (_) {}
    applySavedPos(dock, DOCK_POS_KEY);
    attachDrag(dock.querySelector('.qa-dock-grip'), dock, DOCK_POS_KEY);
    attachDrag(dock.querySelector('#qa-dock-expand'), dock, DOCK_POS_KEY, () => {
      dock.classList.remove('is-collapsed');
      try { localStorage.setItem(DOCK_COL_KEY, '0'); } catch (_) {}
    });
    dock.querySelector('#qa-dock-collapse')?.addEventListener('click', () => {
      dock.classList.add('is-collapsed');
      try { localStorage.setItem(DOCK_COL_KEY, '1'); } catch (_) {}
    });
  }

  window.QAHud = {
    toggle: function () {
      if (!hudState) hudState = { open: true, cases: [], index: 0, minimized: false, checked: {}, bug_counts: {}, verdicts: {}, step_marks: {}, last_step: {}, case_started_at: Date.now() };
      else hudState.open = !hudState.open;
      saveState(hudState); renderHud();
    },
    startRun: async function (runId, startCaseId, navigate) {
      const r = await fetch(`/api/qa/runs/${runId}`, { credentials: 'same-origin' });
      const d = await r.json();
      if (!r.ok || !d.success || !d.run) { if (window.qaToast) window.qaToast(d.error || 'Не удалось загрузить прогон', 'err'); return; }
      const results = d.run.results || [];
      const cases = results.map(res => res.test_case).filter(Boolean);
      const bugCounts = {}, verdicts = {}, stepMarks = {}, lastStep = {};
      results.forEach(res => {
        bugCounts[res.test_case_id] = Number(res.bugs_count || 0);
        if (res.verdict && res.verdict !== 'PENDING') verdicts[res.test_case_id] = res.verdict;
        if (res.step_index) {
          lastStep[res.test_case_id] = res.step_index;
          stepMarks[res.test_case_id] = stepMarks[res.test_case_id] || {};
          stepMarks[res.test_case_id][res.step_index] = res.verdict;
        }
        (res.bug_reports || []).forEach(b => {
          if (b.step_index) {
            stepMarks[res.test_case_id] = stepMarks[res.test_case_id] || {};
            stepMarks[res.test_case_id][b.step_index] = 'BUG';
          }
        });
      });
      let idx = 0;
      if (startCaseId) { const found = cases.findIndex(c => Number(c.id) === Number(startCaseId)); if (found >= 0) idx = found; }
      else { const firstPending = results.findIndex(res => res.verdict === 'PENDING'); if (firstPending >= 0) idx = firstPending; }
      saveState({ open: true, minimized: false, run_id: d.run.id, run_title: d.run.title, cases, index: idx, checked: {}, bug_counts: bugCounts, verdicts, step_marks: stepMarks, last_step: lastStep, case_started_at: Date.now() });
      const tc = cases[idx];
      if (navigate && tc && tc.target_url && tc.target_url.startsWith('/')) { window.location.href = tc.target_url; return; }
      renderHud();
    },
    startCase: async function (tcId, navigate) {
      const r = await fetch(`/api/qa/hud/test-case/${tcId}`, { credentials: 'same-origin' });
      const d = await r.json();
      if (!r.ok || !d.success || !d.test_case) { if (window.qaToast) window.qaToast(d.error || 'Кейс не найден', 'err'); return; }
      const tc = d.test_case;
      saveState({ open: true, minimized: false, run_id: null, run_title: '', cases: [tc], index: 0, checked: {}, bug_counts: {}, verdicts: {}, step_marks: {}, last_step: {}, case_started_at: Date.now() });
      if (navigate && tc.target_url && tc.target_url.startsWith('/')) { window.location.href = tc.target_url; return; }
      renderHud();
    },
  };

  document.addEventListener('DOMContentLoaded', () => {
    initDock();
    hudState = loadState();
    const params = new URLSearchParams(window.location.search);
    const qRun = params.get('qa_run'), qCase = params.get('qa_case');
    if (qRun) window.QAHud.startRun(parseInt(qRun, 10), qCase ? parseInt(qCase, 10) : null, false);
    else if (qCase) window.QAHud.startCase(parseInt(qCase, 10), false);
    else if (hudState && hudState.open) { saveState(hudState); renderHud(); }
  });
})();
