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
    const curUser = String(meta.username || '').toLowerCase();
    const reqRole = String(tc.required_role || '').toLowerCase();
    const reqProfile = String(tc.sandbox_profile || '').trim();
    const reqPreset = String(tc.sandbox_preset || '').trim();
    const roleMismatch = reqRole && curRole && !(curRole === reqRole || (reqRole === 'teacher' && curRole === 'tutor') || (reqRole === 'tutor' && curRole === 'teacher'));
    const profileMismatch = reqProfile && curUser && curUser !== reqProfile.toLowerCase();
    const checked = hudState.checked || {};
    const stepMarks = (hudState.step_marks && hudState.step_marks[tc.id]) || {};
    const caseVerdict = (hudState.verdicts && hudState.verdicts[tc.id]) || '';
    const bugsCnt = Number((hudState.bug_counts && hudState.bug_counts[tc.id]) || 0);
    const hasNext = (hudState.index || 0) + 1 < total;
    const elapsed = Math.max(0, Math.floor((Date.now() - (hudState.case_started_at || Date.now())) / 1000));
    const precond = String(tc.preconditions || '').trim();
    const howToMark = String(tc.how_to_mark || '').trim();
    const presetLabels = {
      live_lesson: 'Урок на сейчас',
      homework_pack: 'Набор ДЗ (4 случая)',
      pending_and_parent: 'Заявка + Родитель',
      baseline: 'Базовые аккаунты',
    };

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
            <span style="flex:1;min-width:0">
              <span class="qa-hud-step-act"><strong>Шаг ${num}.</strong> ${esc(s.action_text || '')}${badge}</span>
              ${s.expected_result ? `<span class="qa-hud-step-exp"><strong>Ожидаемый результат:</strong> ${esc(s.expected_result)}</span>` : ''}
              ${s.watch_for ? `<span class="qa-hud-step-watch"><i class="ph ph-eye"></i> На что смотреть: ${esc(s.watch_for)}</span>` : ''}
            </span>
          </label>`;
        }).join('')
      : `<div style="font-size:12px;color:var(--qa-text-3)">${esc(tc.description || 'Отметьте вердикт после проверки сценария на странице.')}</div>`;

    const statusBanner = caseVerdict === 'BLOCKED'
      ? `<div class="qa-hud-status-row"><span>Заблокировано${hudState.last_step && hudState.last_step[tc.id] ? ' · Шаг ' + hudState.last_step[tc.id] : ''}</span>${bugsCnt > 0 ? `<span>Багов: ${bugsCnt}</span>` : ''}</div>`
      : (caseVerdict === 'SKIPPED' ? `<div class="qa-hud-status-row"><span>Пропущено</span></div>` : '');

    const prepButtons = [];
    if (meta.is_sandbox && (reqProfile || roleMismatch)) {
      const btnLabel = reqProfile
        ? (profileMismatch ? `Войти как ${reqProfile}` : `Профиль: ${reqProfile} (OK)`)
        : `Войти как ${reqRole}`;
      prepButtons.push(`<button type="button" class="qa-ui-btn ${profileMismatch || roleMismatch ? 'qa-ui-btn-primary' : ''}" id="qa-hud-role-btn" style="padding:4px 9px;font-size:11px"><i class="ph ph-user-switch"></i><span>${esc(btnLabel)}</span></button>`);
    }
    if (meta.is_sandbox && reqPreset) {
      prepButtons.push(`<button type="button" class="qa-ui-btn" id="qa-hud-preset-btn" style="padding:4px 9px;font-size:11px" title="${esc(presetLabels[reqPreset] || reqPreset)}"><i class="ph ph-magic-wand"></i><span>Подготовить данные для кейса</span></button>`);
    }

    const showCreds = !!(meta.is_sandbox && meta.sandbox_password && (reqProfile || String(tc.area || '').toLowerCase().includes('авторизац')));
    const credLogin = reqProfile || 'sb_student_1';
    const credsHtml = showCreds ? `
      <div class="qa-hud-creds" data-qa-hud-creds>
        <div class="qa-hud-creds-lbl">Данные для ручного входа</div>
        <div class="qa-hud-cred-row">
          <span>Логин: <span class="qa-hud-cred-val">${esc(credLogin)}</span></span>
          <button type="button" class="qa-hud-copy-btn" data-qa-copy="${esc(credLogin)}">Копировать</button>
        </div>
        <div class="qa-hud-cred-row">
          <span>Пароль: <span class="qa-hud-cred-val">${esc(meta.sandbox_password)}</span></span>
          <button type="button" class="qa-hud-copy-btn" data-qa-copy="${esc(meta.sandbox_password)}">Копировать</button>
        </div>
      </div>` : '';

    el.innerHTML = `
      <div class="qa-hud-head" id="qa-hud-drag-head" title="Перетащите панель в любое место">
        <div class="qa-hud-head-left">
          <i class="ph ph-dots-six-vertical" style="color:var(--qa-text-3);font-size:13px"></i>
          <span class="qa-hud-prio ${prioCls}">${esc(prio)}</span>
          ${tc.code ? `<span class="qa-hud-progress" style="color:var(--qa-accent)">${esc(tc.code)}</span>` : ''}
          <span class="qa-hud-progress">${pos} / ${total}</span>
          <span class="qa-hud-timer" id="qa-hud-timer">${fmtTimer(elapsed)}</span>
        </div>
        <div style="display:flex;align-items:center;gap:2px">
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-guide-btn" title="Как тестировать?"><i class="ph ph-question"></i></button>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-min" title="Свернуть"><i class="ph ${hudState.minimized ? 'ph-caret-down' : 'ph-minus'}"></i></button>
          <button type="button" class="qa-hud-icon-btn" id="qa-hud-close" title="Закрыть HUD"><i class="ph ph-x"></i></button>
        </div>
      </div>
      <div class="qa-hud-body">
        <h4 class="qa-hud-title">${tc.code ? esc(tc.code) + ' · ' : '#' + esc(tc.id) + ' · '}${esc(tc.title)}</h4>
        <div class="qa-hud-meta">
          <span class="qa-hud-chip">${esc(tc.area || 'Общее')}</span>
          ${reqRole ? `<span class="qa-hud-chip">Роль: ${esc(reqRole)}</span>` : ''}
          ${hudState.run_title ? `<span class="qa-hud-chip">${esc(hudState.run_title)}</span>` : ''}
        </div>
        ${statusBanner}
        ${bugsCnt > 0 ? `<div class="qa-hud-bug-row"><span><i class="ph ph-bug"></i> Багов по кейсу: <strong>${bugsCnt}</strong></span><button type="button" class="qa-ui-btn" id="qa-hud-add-bug" style="padding:3px 8px;font-size:11px">+ Ещё баг</button></div>` : ''}
        ${precond ? `<div class="qa-hud-precond"><div class="qa-hud-precond-lbl"><i class="ph ph-flag"></i><span>Перед началом</span></div><div>${esc(precond)}</div></div>` : ''}
        ${prepButtons.length ? `<div class="qa-hud-prep-row">${prepButtons.join('')}</div>` : ''}
        ${credsHtml}
        <div class="qa-hud-steps">${stepsHtml}</div>
        ${howToMark ? `<div class="qa-hud-how"><strong>Как отметить:</strong> ${esc(howToMark)}</div>` : ''}
      </div>
      <div class="qa-hud-foot">
        <button type="button" class="qa-hud-verdict is-pass" data-verdict="PASSED">Pass<kbd>P</kbd></button>
        <button type="button" class="qa-hud-verdict is-fail" data-verdict="FAILED">Fail<kbd>F</kbd></button>
        <button type="button" class="qa-hud-verdict is-blocked" data-verdict="BLOCKED">Block<kbd>B</kbd></button>
        <button type="button" class="qa-hud-verdict" data-verdict="SKIPPED">Skip<kbd>N</kbd></button>
      </div>
      ${hasNext ? `<div class="qa-hud-next-row"><button type="button" class="qa-ui-btn" id="qa-hud-next-btn" style="padding:4px 10px;font-size:11.5px">Следующий кейс <i class="ph ph-arrow-right"></i></button></div>` : ''}`;

    attachDrag(el.querySelector('#qa-hud-drag-head'), el, HUD_POS_KEY);
    el.querySelector('#qa-hud-guide-btn')?.addEventListener('click', () => window.openQaTesterGuide && window.openQaTesterGuide());
    el.querySelectorAll('[data-qa-copy]').forEach(btn => {
      btn.addEventListener('click', () => {
        const val = btn.dataset.qaCopy || '';
        navigator.clipboard?.writeText(val).catch(() => {});
        btn.textContent = 'Скопировано';
        btn.classList.add('is-copied');
        setTimeout(() => { btn.textContent = 'Копировать'; btn.classList.remove('is-copied'); }, 1500);
      });
    });
    el.querySelector('#qa-hud-close')?.addEventListener('click', closeHud);
    el.querySelector('#qa-hud-min')?.addEventListener('click', () => { hudState.minimized = !hudState.minimized; saveState(hudState); renderHud(); });
    el.querySelector('#qa-hud-add-bug')?.addEventListener('click', () => applyVerdict('FAILED'));
    el.querySelector('#qa-hud-next-btn')?.addEventListener('click', () => advanceNext());
    el.querySelector('#qa-hud-role-btn')?.addEventListener('click', async () => {
      const r = await fetch('/api/qa/hud/switch-role', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role: reqRole, username: reqProfile || undefined, next: window.location.pathname + window.location.search }),
      });
      const d = await r.json();
      if (d.success) window.location.reload();
      else if (window.qaToast) window.qaToast(d.error || 'Не удалось сменить роль', 'err');
    });
    el.querySelector('#qa-hud-preset-btn')?.addEventListener('click', async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try {
        const r = await fetch(`/qa/sandbox/scenarios/${encodeURIComponent(reqPreset)}`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
        });
        const d = await r.json();
        if (r.ok && d.success) {
          if (window.qaToast) window.qaToast(`Данные готовы: ${presetLabels[reqPreset] || reqPreset}`, 'ok');
          if (d.url && d.url.startsWith('/')) window.location.href = d.url;
        } else if (window.qaToast) window.qaToast(d.error || 'Не удалось подготовить данные', 'err');
      } catch (_) {
        if (window.qaToast) window.qaToast('Сетевая ошибка подготовки данных', 'err');
      } finally {
        btn.disabled = false;
      }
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

  window.openQaTesterGuide = function () {
    let bg = document.getElementById('qa-guide-backdrop');
    if (!bg) {
      bg = document.createElement('div');
      bg.id = 'qa-guide-backdrop';
      bg.className = 'qa-guide-backdrop';
      bg.innerHTML = `
        <div class="qa-guide-modal" role="dialog" aria-modal="true" aria-label="Памятка тестировщика">
          <div class="qa-guide-head">
            <div style="display:flex;align-items:center;gap:8px;font-size:15px;font-weight:800">
              <i class="ph ph-book-open-text" style="color:var(--qa-accent)"></i>
              <span>Памятка: как тестировать BooStudy (за 2 минуты)</span>
            </div>
            <button type="button" class="qa-hud-icon-btn" id="qa-guide-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
          </div>
          <div class="qa-guide-body">
            <div class="qa-guide-step">
              <span class="qa-guide-num">1</span>
              <div>
                <h4>Все проверки делайте в Sandbox (песочнице)</h4>
                <p>Нажмите кнопку <strong>Открыть Sandbox</strong> в шапке QA Center. База <code>sandbox.boostudy.ru</code> полностью изолирована от реальных учеников — там можно смело удалять уроки, сдавать ДЗ, менять роли и пробовать любые сценарии.</p>
              </div>
            </div>
            <div class="qa-guide-step">
              <span class="qa-guide-num">2</span>
              <div>
                <h4>Меняйте роль за 1 секунду и открывайте 2-е окно</h4>
                <p>Нажмите <strong>Alt + I</strong> (или кнопку <strong>Войти как ...</strong> прямо внутри HUD), чтобы мгновенно переключиться между Преподавателем, Учеником, Родителем и Админом. Для парных тестов («Препод + Ученик» на уроке) откройте <strong>второе окно Инкогнито</strong>.</p>
              </div>
            </div>
            <div class="qa-guide-step">
              <span class="qa-guide-num">3</span>
              <div>
                <h4>Идите строго по шагам в окне HUD</h4>
                <p>Сначала прочитайте блок <strong>«Перед началом»</strong> и при необходимости нажмите <strong>«Подготовить данные для кейса»</strong>. Затем выполняйте шаги по порядку: <strong>Что сделать</strong> → сверьте <strong>Ожидаемый результат</strong> → проверьте подсказку <strong>На что смотреть</strong>.</p>
              </div>
            </div>
            <div class="qa-guide-step">
              <span class="qa-guide-num">4</span>
              <div>
                <h4>Когда какую кнопку нажимать</h4>
                <div class="qa-guide-legend">
                  <div class="qa-guide-chip"><strong style="color:var(--qa-ok)">Pass (P)</strong> — всё сработало идеально и совпало с ожиданием на всех шагах.</div>
                  <div class="qa-guide-chip"><strong style="color:var(--qa-err)">Fail (F)</strong> — что-то сломалось или криво выглядит. Сделайте пометку на скрине (рамка/стрелка/ластик/блюр) и опишите. На один кейс можно отправить несколько багов.</div>
                  <div class="qa-guide-chip"><strong style="color:var(--qa-warn)">Block (B)</strong> — невозможно проверить шаг из-за другого бага или нехватки данных. Укажите номер шага и причину — блок попадёт прямо в очередь Создателя.</div>
                  <div class="qa-guide-chip"><strong>Skip (N)</strong> — пропустить кейс на потом и вернуться позже (причина по желанию).</div>
                </div>
              </div>
            </div>
            <div class="qa-guide-step">
              <span class="qa-guide-num">5</span>
              <div>
                <h4>Telegram, сроки и готовые данные</h4>
                <p>Нажмите кнопку <strong>Sandbox</strong> в нижней плавающей панели: вкладка <strong>TG</strong> показывает все перехваченные сообщения бота, <strong>Сроки</strong> сдвигает дедлайны ДЗ и даты уроков, а <strong>Сценарии</strong> создаёт готовые уроки и наборы ДЗ в 1 клик.</p>
              </div>
            </div>
            ${(window.__QA_META__ && window.__QA_META__.is_sandbox && window.__QA_META__.sandbox_password) ? `
            <div class="qa-guide-creds">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
                <strong>Единый пароль песочницы: <code>${esc(window.__QA_META__.sandbox_password)}</code></strong>
                <button type="button" class="qa-hud-copy-btn" data-qa-guide-copy="${esc(window.__QA_META__.sandbox_password)}">Копировать</button>
              </div>
              <div style="font-size:11.5px;color:var(--qa-text-2);line-height:1.5">
                Логины: <code>sb_teacher_1..3</code> · <code>sb_student_1..3</code> · <code>sb_parent_1..3</code> · <code>sb_admin_1..3</code> · <code>sb_pending_1..3</code>
              </div>
            </div>` : ''}
          </div>
          <div class="qa-guide-foot">
            <span style="font-size:11.5px;color:var(--qa-text-3)">Горячие клавиши HUD: P / F / B / N · Роль: Alt + I</span>
            <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-guide-ok">Всё понятно</button>
          </div>
        </div>`;
      document.body.appendChild(bg);
      const close = () => bg.classList.remove('is-open');
      bg.querySelector('#qa-guide-close').addEventListener('click', close);
      bg.querySelector('#qa-guide-ok').addEventListener('click', close);
      bg.querySelectorAll('[data-qa-guide-copy]').forEach(btn => {
        btn.addEventListener('click', () => {
          navigator.clipboard?.writeText(btn.dataset.qaGuideCopy || '').catch(() => {});
          btn.textContent = 'Скопировано';
          btn.classList.add('is-copied');
          setTimeout(() => { btn.textContent = 'Копировать'; btn.classList.remove('is-copied'); }, 1500);
        });
      });
      bg.addEventListener('click', (e) => { if (e.target === bg) close(); });
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && bg.classList.contains('is-open')) close(); });
    }
    bg.classList.add('is-open');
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
