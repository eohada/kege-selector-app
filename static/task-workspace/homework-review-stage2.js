/**
 * BooStudy Homework Review Stage 2 (v3.20.0):
 *  - Two-layer code editor: "Код ученика" (original) | "Исправление учителя" (editable, autosave 700ms)
 *  - Visibility toggle: "Скрыто от ученика" <-> "Видно ученику"
 *  - Built-in LCS Diff viewer modal (light + dark theme, zero CDN)
 *  - Structured annotations (code lines + task + canvas-overlay layer block)
 *    with Private <-> Student visibility, 5 quick stamps, line jumping & markers
 *  - Student read-only view for published teacher_code & student-visible annotations
 *
 * Zero native alert/confirm/prompt. Zero raw emojis.
 */
(function () {
  'use strict';

  const QUICK_STAMPS = [
    'Границы цикла',
    'Неверное условие',
    'Пропущен сброс',
    'Масштаб Черепахи',
    'Отличное решение',
  ];

  const cfg = window.trainerOsConfig || {};
  const ws = (cfg.homework_mode || cfg.review_mode) ? cfg.homework_workspace : null;
  if (!ws || ws.context_type !== 'submission_task') return;

  const isTeacher = Boolean(cfg.review_mode || ws.can_review);
  const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';

  const state = {
    activeLayer: 'student', // 'student' | 'teacher'
    studentCode: '',
    teacherCode: '',
    teacherVisible: false,
    teacherLoaded: false,
    teacherSaving: false,
    teacherDirty: false,
    saveTimer: null,
    annotations: [],
    annFilter: 'all', // 'all' | 'student' | 'private'
    annPanelOpen: false,
    editingAnnId: null,
    pendingDeleteAnnId: null,
    boardLayerVisible: true,
  };

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
    ));
  }

  function ctxParams() {
    return {
      context_type: ws.context_type || 'submission_task',
      context_id: ws.context_id || ws.submission_id,
      assignment_task_id: ws.assignment_task_id,
    };
  }

  function ctxQuery() {
    const p = ctxParams();
    const qs = new URLSearchParams();
    qs.set('context_type', String(p.context_type || ''));
    if (p.context_id != null) qs.set('context_id', String(p.context_id));
    if (p.assignment_task_id != null) qs.set('assignment_task_id', String(p.assignment_task_id));
    return qs.toString();
  }

  function getEditorCode() {
    if (window.BooCodeEditor?.isActive?.()) return window.BooCodeEditor.getValue();
    if (typeof window.getEditorMainPyCode === 'function') return window.getEditorMainPyCode();
    return document.getElementById('code-editor-textarea')?.value || '';
  }

  function getAuthoritativeStudentCode() {
    const hwWs = window.homeworkWorkspace || ws || {};
    const fromEditor = state.activeLayer === 'student' ? getEditorCode() : '';
    const candidate = fromEditor || state.studentCode || String(hwWs.code || '') || String(ws.code || '');
    return candidate;
  }

  function setEditorCode(code, readOnly) {
    const val = String(code == null ? '' : code);
    // Hard guard: never wipe non-empty student code with an empty string
    if (state.activeLayer === 'student' && !val && getEditorCode().trim()) {
      if (typeof readOnly === 'boolean' && window.BooCodeEditor?.isActive?.()) {
        window.BooCodeEditor.setReadOnly(readOnly);
      }
      return;
    }
    if (window.BooCodeEditor?.isActive?.()) {
      window.BooCodeEditor.setValue(val, { silent: true });
      if (typeof readOnly === 'boolean') window.BooCodeEditor.setReadOnly(readOnly);
    } else if (typeof window.setEditorMainPyCode === 'function') {
      window.setEditorMainPyCode(val);
    } else {
      const ta = document.getElementById('code-editor-textarea');
      if (ta) {
        ta.value = val;
        if (typeof readOnly === 'boolean') ta.readOnly = readOnly;
      }
    }
  }

  function toast(msg, tone) {
    let wrap = document.getElementById('boo-hw2-toast');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'boo-hw2-toast';
      wrap.style.cssText = 'position:fixed;bottom:18px;right:18px;z-index:99990;display:flex;flex-direction:column;gap:6px;pointer-events:none';
      document.body.appendChild(wrap);
    }
    const el = document.createElement('div');
    const bg = tone === 'error' ? '#be123c' : (tone === 'warn' ? '#b45309' : '#0f172a');
    el.style.cssText = `background:${bg};color:#fff;padding:8px 13px;border-radius:10px;font-size:12px;font-weight:600;box-shadow:0 10px 25px -8px rgba(15,23,42,.45);max-width:340px;font-family:ui-sans-serif,system-ui,sans-serif`;
    el.textContent = msg;
    wrap.appendChild(el);
    window.setTimeout(() => el.remove(), 2600);
  }

  function injectStyles() {
    if (document.getElementById('boo-hw2-styles')) return;
    const style = document.createElement('style');
    style.id = 'boo-hw2-styles';
    style.textContent = `
      .boo-hw2-bar{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:nowrap;height:36px;min-height:36px;max-height:36px;flex:0 0 36px;padding:0 10px;background:#f8fafc;border-bottom:1px solid #e2e8f0;font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;font-size:11.5px;color:#0f172a;overflow:hidden;white-space:nowrap}
      [data-theme="dark"] .boo-hw2-bar,.dark .boo-hw2-bar{background:#0f172a;border-color:#1e293b;color:#f1f5f9}
      #code-window #editor-canvas-container{flex:1 1 auto !important;min-height:220px !important}
      #code-window #editor-canvas-container .cm-editor{height:100% !important}
      .boo-hw2-bar-left,.boo-hw2-bar-right{display:inline-flex;align-items:center;gap:6px;flex-wrap:nowrap;min-width:0}
      .boo-hw2-tabs{display:inline-flex;align-items:center;gap:2px;background:#e2e8f0;border-radius:7px;padding:2px;flex-shrink:0}
      [data-theme="dark"] .boo-hw2-tabs,.dark .boo-hw2-tabs{background:#1e293b}
      .boo-hw2-tab{border:0;background:transparent;color:#475569;height:24px;padding:0 9px;border-radius:5px;font-size:11.5px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;gap:5px;white-space:nowrap;transition:background .12s,color .12s}
      .boo-hw2-tab.is-active{background:#ffffff;color:#0f172a;box-shadow:0 1px 2px rgba(15,23,42,.08)}
      [data-theme="dark"] .boo-hw2-tab,.dark .boo-hw2-tab{color:#94a3b8}
      [data-theme="dark"] .boo-hw2-tab.is-active,.dark .boo-hw2-tab.is-active{background:#334155;color:#f8fafc}
      .boo-hw2-dot{width:6px;height:6px;border-radius:99px;background:#4f46e5;display:inline-block;flex-shrink:0}
      .boo-hw2-badge{display:inline-flex;align-items:center;gap:3px;height:18px;padding:0 6px;border-radius:99px;font-size:10px;font-weight:700;background:#e2e8f0;color:#334155;white-space:nowrap}
      .boo-hw2-badge.is-orig{background:#dbeafe;color:#1e40af}
      .boo-hw2-badge.is-vis{background:#d1fae5;color:#065f46}
      .boo-hw2-badge.is-priv{background:#fef3c7;color:#92400e}
      .boo-hw2-btn{display:inline-flex;align-items:center;gap:4px;height:26px;padding:0 8px;border-radius:6px;border:1px solid #cbd5e1;background:#ffffff;color:#1e293b;font-size:11px;font-weight:700;cursor:pointer;white-space:nowrap;flex-shrink:0;transition:background .12s,border-color .12s}
      .boo-hw2-btn:hover{background:#f1f5f9;border-color:#94a3b8}
      .boo-hw2-btn.is-primary{background:#4f46e5;border-color:#4338ca;color:#ffffff}
      .boo-hw2-btn.is-primary:hover{background:#4338ca}
      .boo-hw2-btn.is-visible{background:#ecfdf5;border-color:#6ee7b7;color:#065f46}
      .boo-hw2-btn.is-hidden{background:#fffbeb;border-color:#fcd34d;color:#92400e}
      [data-theme="dark"] .boo-hw2-btn,.dark .boo-hw2-btn{background:#1e293b;border-color:#334155;color:#e2e8f0}
      [data-theme="dark"] .boo-hw2-btn:hover,.dark .boo-hw2-btn:hover{background:#334155}
      [data-theme="dark"] .boo-hw2-btn.is-visible,.dark .boo-hw2-btn.is-visible{background:rgba(16,185,129,.16);border-color:rgba(16,185,129,.45);color:#6ee7b7}
      [data-theme="dark"] .boo-hw2-btn.is-hidden,.dark .boo-hw2-btn.is-hidden{background:rgba(245,158,11,.16);border-color:rgba(245,158,11,.45);color:#fcd34d}
      .boo-hw2-status{font-size:10.5px;color:#64748b;font-weight:600;white-space:nowrap;flex-shrink:0}
      /* Diff Modal */
      .boo-hw2-modal-bg{position:fixed;inset:0;background:rgba(15,23,42,.55);backdrop-filter:blur(3px);z-index:99960;display:flex;align-items:center;justify-content:center;padding:20px}
      .boo-hw2-modal{width:min(960px,96vw);max-height:86vh;background:#ffffff;color:#0f172a;border:1px solid #cbd5e1;border-radius:14px;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 24px 60px -12px rgba(15,23,42,.45);font-family:ui-sans-serif,system-ui,sans-serif}
      [data-theme="dark"] .boo-hw2-modal,.dark .boo-hw2-modal{background:#0f172a;color:#f1f5f9;border-color:#334155}
      .boo-hw2-diff-body{flex:1;overflow:auto;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.55;padding:8px 0}
      .boo-hw2-diff-line{display:grid;grid-template-columns:40px 40px 20px 1fr;padding:1px 10px;white-space:pre-wrap;word-break:break-word}
      .boo-hw2-diff-line.is-add{background:rgba(16,185,129,.16);color:#065f46}
      .boo-hw2-diff-line.is-del{background:rgba(244,63,94,.14);color:#9f1239}
      [data-theme="dark"] .boo-hw2-diff-line.is-add,.dark .boo-hw2-diff-line.is-add{background:rgba(16,185,129,.22);color:#a7f3d0}
      [data-theme="dark"] .boo-hw2-diff-line.is-del,.dark .boo-hw2-diff-line.is-del{background:rgba(244,63,94,.22);color:#fecdd3}
      /* Unified Annotations Panel */
      .boo-hw2-panel{position:fixed;top:64px;right:14px;bottom:14px;width:min(380px,92vw);z-index:99940;background:#ffffff;border:1px solid #cbd5e1;border-radius:14px;box-shadow:0 20px 50px -15px rgba(15,23,42,.35);display:flex;flex-direction:column;overflow:hidden;font-family:ui-sans-serif,system-ui,sans-serif;color:#0f172a}
      [data-theme="dark"] .boo-hw2-panel,.dark .boo-hw2-panel{background:#0f172a;border-color:#334155;color:#f1f5f9}
      .boo-hw2-panel[hidden]{display:none !important}
      .boo-hw2-ann-card{border:1px solid #e2e8f0;border-radius:10px;padding:9px 10px;background:#ffffff;display:flex;flex-direction:column;gap:6px}
      .boo-hw2-ann-card.is-private{border-left:3px solid #f59e0b;background:#fffbeb}
      .boo-hw2-ann-card.is-student{border-left:3px solid #4f46e5;background:#eef2ff}
      [data-theme="dark"] .boo-hw2-ann-card,.dark .boo-hw2-ann-card{background:#1e293b;border-color:#334155}
      [data-theme="dark"] .boo-hw2-ann-card.is-private,.dark .boo-hw2-ann-card.is-private{background:#2d2412}
      [data-theme="dark"] .boo-hw2-ann-card.is-student,.dark .boo-hw2-ann-card.is-student{background:#1a2140}
      /* CM6 line highlight classes */
      .cm-line.boo-ann-line-private{background:rgba(245,158,11,.13) !important;box-shadow:inset 3px 0 0 #f59e0b}
      .cm-line.boo-ann-line-student{background:rgba(79,70,229,.12) !important;box-shadow:inset 3px 0 0 #4f46e5}
      .boo-hw2-stamp{border:1px solid #cbd5e1;background:#f8fafc;color:#334155;border-radius:99px;padding:2px 8px;font-size:10.5px;font-weight:700;cursor:pointer}
      .boo-hw2-stamp:hover{background:#e2e8f0}
      [data-theme="dark"] .boo-hw2-stamp,.dark .boo-hw2-stamp{background:#1e293b;border-color:#334155;color:#cbd5e1}
      [data-theme="dark"] .boo-hw2-stamp:hover,.dark .boo-hw2-stamp:hover{background:#334155;color:#f8fafc}
      .boo-hw2-ann-form{padding:10px;border-bottom:1px solid #e2e8f0;display:flex;flex-direction:column;gap:7px;background:#f8fafc}
      [data-theme="dark"] .boo-hw2-ann-form,.dark .boo-hw2-ann-form{background:#0b1120;border-bottom-color:#1e293b}
      .boo-hw2-ann-input{border:1px solid #cbd5e1;border-radius:7px;padding:0 7px;font-size:12px;color:#0f172a;background:#fff}
      .boo-hw2-ann-textarea{width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:7px 9px;font-size:12px;color:#0f172a;background:#fff;resize:vertical}
      [data-theme="dark"] .boo-hw2-ann-input,[data-theme="dark"] .boo-hw2-ann-textarea,.dark .boo-hw2-ann-input,.dark .boo-hw2-ann-textarea{background:#1e293b;border-color:#334155;color:#f1f5f9}
      .boo-hw2-board-card{margin:4px 10px 12px;padding:10px;border:1px solid #e2e8f0;border-radius:10px;background:#f8fafc}
      .boo-hw2-board-card-sub{font-size:11.5px;color:#475569}
      [data-theme="dark"] .boo-hw2-board-card,.dark .boo-hw2-board-card{background:#1e293b;border-color:#334155;color:#f1f5f9}
      [data-theme="dark"] .boo-hw2-board-card-sub,.dark .boo-hw2-board-card-sub{color:#94a3b8}
    `;
    document.head.appendChild(style);
  }

  // ------------------------------------------------------------------
  // LCS Line Diff (pure JS, zero external dependencies)
  // ------------------------------------------------------------------
  function computeLineDiff(oldText, newText) {
    const a = String(oldText || '').split('\n');
    const b = String(newText || '').split('\n');
    const m = a.length;
    const n = b.length;
    // Cap matrix size to stay instant on huge files
    if (m * n > 250000) {
      const out = [];
      const maxLen = Math.max(m, n);
      for (let i = 0; i < maxLen; i++) {
        if (i < m && i < n && a[i] === b[i]) out.push({ type: 'eq', oldNo: i + 1, newNo: i + 1, text: a[i] });
        else {
          if (i < m) out.push({ type: 'del', oldNo: i + 1, newNo: '', text: a[i] });
          if (i < n) out.push({ type: 'add', oldNo: '', newNo: i + 1, text: b[i] });
        }
      }
      return out;
    }
    const dp = Array.from({ length: m + 1 }, () => new Int32Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const out = [];
    let i = 0; let j = 0;
    while (i < m && j < n) {
      if (a[i] === b[j]) { out.push({ type: 'eq', oldNo: i + 1, newNo: j + 1, text: a[i] }); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push({ type: 'del', oldNo: i + 1, newNo: '', text: a[i] }); i++; }
      else { out.push({ type: 'add', oldNo: '', newNo: j + 1, text: b[j] }); j++; }
    }
    while (i < m) { out.push({ type: 'del', oldNo: i + 1, newNo: '', text: a[i] }); i++; }
    while (j < n) { out.push({ type: 'add', oldNo: '', newNo: j + 1, text: b[j] }); j++; }
    return out;
  }

  function openDiffModal() {
    if (state.activeLayer === 'teacher' && isTeacher) {
      state.teacherCode = getEditorCode();
    } else if (state.activeLayer === 'student') {
      state.studentCode = getEditorCode() || String(ws.code || '');
    }
    const diff = computeLineDiff(state.studentCode, state.teacherCode);
    const adds = diff.filter((d) => d.type === 'add').length;
    const dels = diff.filter((d) => d.type === 'del').length;

    const bg = document.createElement('div');
    bg.className = 'boo-hw2-modal-bg';
    bg.id = 'boo-hw2-diff-modal';
    const leftLabel = isTeacher ? 'Код ученика' : 'Мой код';
    const rightLabel = isTeacher ? 'Исправление учителя' : 'Разбор преподавателя';
    bg.innerHTML = `
      <div class="boo-hw2-modal" role="dialog" aria-modal="true" aria-label="Сравнение кода">
        <div style="display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid #e2e8f0">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <strong style="font-size:14px">Сравнение: ${esc(leftLabel)} -> ${esc(rightLabel)}</strong>
            <span class="boo-hw2-badge is-vis">+${adds}</span>
            <span class="boo-hw2-badge" style="background:#ffe4e6;color:#9f1239">-${dels}</span>
          </div>
          <button type="button" class="boo-hw2-btn" data-diff-close>Закрыть</button>
        </div>
        <div class="boo-hw2-diff-body">
          ${diff.map((d) => {
            const cls = d.type === 'add' ? 'is-add' : (d.type === 'del' ? 'is-del' : '');
            const sym = d.type === 'add' ? '+' : (d.type === 'del' ? '-' : ' ');
            return `<div class="boo-hw2-diff-line ${cls}"><span>${d.oldNo}</span><span>${d.newNo}</span><span>${sym}</span><span>${esc(d.text)}</span></div>`;
          }).join('')}
        </div>
      </div>
    `;
    bg.addEventListener('click', (e) => { if (e.target === bg || e.target.closest('[data-diff-close]')) bg.remove(); });
    document.body.appendChild(bg);
  }

  // ------------------------------------------------------------------
  // In-page Confirm Modal (zero native window.confirm)
  // ------------------------------------------------------------------
  function confirmDialog(title, message, okText) {
    return new Promise((resolve) => {
      const bg = document.createElement('div');
      bg.className = 'boo-hw2-modal-bg';
      bg.innerHTML = `
        <div class="boo-hw2-modal" style="width:min(420px,92vw)">
          <div style="padding:14px 16px;border-bottom:1px solid #e2e8f0"><strong>${esc(title)}</strong></div>
          <div style="padding:14px 16px;font-size:13px;line-height:1.5">${esc(message)}</div>
          <div style="display:flex;justify-content:flex-end;gap:8px;padding:12px 16px;border-top:1px solid #e2e8f0">
            <button type="button" class="boo-hw2-btn" data-c-no>Отмена</button>
            <button type="button" class="boo-hw2-btn" style="background:#be123c;border-color:#9f1239;color:#fff" data-c-yes>${esc(okText || 'Удалить')}</button>
          </div>
        </div>
      `;
      const done = (v) => { bg.remove(); resolve(v); };
      bg.querySelector('[data-c-no]').addEventListener('click', () => done(false));
      bg.querySelector('[data-c-yes]').addEventListener('click', () => done(true));
      bg.addEventListener('click', (e) => { if (e.target === bg) done(false); });
      document.body.appendChild(bg);
    });
  }

  // ------------------------------------------------------------------
  // API Sync: teacher_code & annotations
  // ------------------------------------------------------------------
  async function loadStage2Data() {
    try {
      const [tcResp, annResp] = await Promise.all([
        fetch(`/task-workspace/api/teacher-code?${ctxQuery()}`, { credentials: 'same-origin' }),
        fetch(`/task-workspace/api/annotations?${ctxQuery()}`, { credentials: 'same-origin' }),
      ]);
      if (tcResp.ok) {
        const tc = await tcResp.json();
        state.teacherCode = tc.teacher_code != null ? String(tc.teacher_code) : '';
        state.teacherVisible = Boolean(tc.visible_to_student);
        state.teacherLoaded = true;
      }
      if (annResp.ok) {
        const ad = await annResp.json();
        state.annotations = Array.isArray(ad.annotations) ? ad.annotations : [];
      }
    } catch (_) {}
    renderLayerBar();
    renderAnnotationsPanel();
    syncEditorAnnotationMarkers();
    updateTopAnnotationsCount();
  }

  async function saveTeacherCodeNow(explicitVisible) {
    if (!isTeacher) return;
    if (state.saveTimer) { window.clearTimeout(state.saveTimer); state.saveTimer = null; }
    if (state.activeLayer === 'teacher') {
      state.teacherCode = getEditorCode();
    }
    const nextVis = typeof explicitVisible === 'boolean' ? explicitVisible : state.teacherVisible;
    state.teacherSaving = true;
    updateSaveStatus('Сохраняю...');
    try {
      const resp = await fetch('/task-workspace/api/teacher-code', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({
          ...ctxParams(),
          teacher_code: state.teacherCode,
          visible_to_student: nextVis,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.success) {
        state.teacherVisible = Boolean(data.visible_to_student);
        state.teacherDirty = false;
        updateSaveStatus('Сохранено');
        renderLayerBar();
        if (typeof explicitVisible === 'boolean') {
          toast(state.teacherVisible ? 'Исправление видно ученику' : 'Исправление скрыто от ученика');
        }
      } else {
        updateSaveStatus('Ошибка');
        toast(data.error || 'Не удалось сохранить исправление', 'error');
      }
    } catch (_) {
      updateSaveStatus('Ошибка сети');
      toast('Ошибка сети при сохранении', 'error');
    } finally {
      state.teacherSaving = false;
    }
  }

  function scheduleTeacherAutosave() {
    if (!isTeacher || state.activeLayer !== 'teacher') return;
    state.teacherCode = getEditorCode();
    state.teacherDirty = true;
    updateSaveStatus('Изменено...');
    if (state.saveTimer) window.clearTimeout(state.saveTimer);
    state.saveTimer = window.setTimeout(() => saveTeacherCodeNow(), 700);
  }

  function updateSaveStatus(text) {
    const el = document.getElementById('boo-hw2-save-status');
    if (el) el.textContent = text;
  }

  function updateTopAnnotationsCount() {
    const btn = document.getElementById('hw-review-annotations-count');
    if (btn) btn.textContent = String(state.annotations.length);
  }

  function syncEditorAnnotationMarkers() {
    if (window.BooCodeEditor?.setAnnotationLines) {
      window.BooCodeEditor.setAnnotationLines(state.annotations);
    }
  }

  // ------------------------------------------------------------------
  // Layer Switching ("Код ученика" | "Исправление учителя")
  // ------------------------------------------------------------------
  function switchLayer(layer) {
    if (layer === state.activeLayer) return;
    if (layer === 'teacher' && !isTeacher && !(state.teacherVisible && state.teacherCode.trim())) return;

    if (state.activeLayer === 'student') {
      const liveCode = getEditorCode();
      if (liveCode) state.studentCode = liveCode;
      else if (!state.studentCode) state.studentCode = getAuthoritativeStudentCode();
    } else if (state.activeLayer === 'teacher' && isTeacher) {
      state.teacherCode = getEditorCode();
      if (state.teacherDirty) saveTeacherCodeNow();
    }

    state.activeLayer = layer;
    if (layer === 'teacher') {
      setEditorCode(state.teacherCode, !isTeacher);
    } else {
      const restored = state.studentCode || getAuthoritativeStudentCode();
      state.studentCode = restored;
      setEditorCode(restored, isTeacher ? true : !ws.can_edit);
    }
    renderLayerBar();
    syncEditorAnnotationMarkers();
  }

  function copyStudentCodeToTeacherLayer() {
    if (!isTeacher) return;
    state.studentCode = getAuthoritativeStudentCode();
    state.teacherCode = state.studentCode;
    state.activeLayer = 'teacher';
    setEditorCode(state.teacherCode, false);
    renderLayerBar();
    saveTeacherCodeNow();
    toast('Код ученика скопирован в слой исправления');
  }

  function renderLayerBar() {
    const codeWin = document.getElementById('code-window');
    if (!codeWin) return;
    let bar = document.getElementById('boo-hw2-layer-bar');
    const showForStudent = !isTeacher && state.teacherVisible && Boolean(state.teacherCode.trim());
    if (!isTeacher && !showForStudent) {
      if (bar) bar.remove();
      return;
    }

    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'boo-hw2-layer-bar';
      bar.className = 'boo-hw2-bar';
      // CRITICAL: mount strictly ABOVE #editor-canvas-container (never inside its horizontal flex row!)
      const editorCanvas = codeWin.querySelector('#editor-canvas-container');
      const codeHeader = codeWin.querySelector('#code-window-header');
      if (editorCanvas && editorCanvas.parentNode) {
        editorCanvas.parentNode.insertBefore(bar, editorCanvas);
      } else if (codeHeader && codeHeader.parentNode) {
        codeHeader.parentNode.insertBefore(bar, codeHeader.nextSibling);
      } else {
        codeWin.insertBefore(bar, codeWin.firstChild);
      }
    }

    if (isTeacher) {
      const hasTeacherCode = Boolean(state.teacherCode.trim());
      const visCls = state.teacherVisible ? 'is-visible' : 'is-hidden';
      const visLbl = state.teacherVisible ? 'Видно ученику' : 'Скрыто';
      const visIcon = state.teacherVisible ? 'ph-eye' : 'ph-lock-simple';
      const onTeacher = state.activeLayer === 'teacher';
      bar.innerHTML = `
        <div class="boo-hw2-bar-left">
          <div class="boo-hw2-tabs" role="tablist" aria-label="Слой кода">
            <button type="button" class="boo-hw2-tab ${!onTeacher ? 'is-active' : ''}" data-layer="student" role="tab" aria-selected="${!onTeacher}">
              <span>Код ученика</span>
            </button>
            <button type="button" class="boo-hw2-tab ${onTeacher ? 'is-active' : ''}" data-layer="teacher" role="tab" aria-selected="${onTeacher}">
              <span>Исправление</span>
              ${hasTeacherCode ? '<span class="boo-hw2-dot" title="Есть исправление"></span>' : ''}
            </button>
          </div>
          ${(onTeacher && !hasTeacherCode) ? `<button type="button" class="boo-hw2-btn" data-act="copy-student" title="Скопировать код ученика в слой исправления"><i class="ph-bold ph-copy"></i><span>Скопировать от ученика</span></button>` : ''}
        </div>
        <div class="boo-hw2-bar-right">
          ${onTeacher ? `
          <button type="button" class="boo-hw2-btn ${visCls}" data-act="toggle-vis" title="Переключить видимость исправления для ученика">
            <i class="ph-bold ${visIcon}"></i><span>${visLbl}</span>
          </button>
          <span class="boo-hw2-status" id="boo-hw2-save-status">${state.teacherDirty ? 'Изменено...' : 'Сохранено'}</span>
          ` : ''}
          <button type="button" class="boo-hw2-btn" data-act="diff" title="Построчное сравнение кода">
            <i class="ph-bold ph-git-diff"></i><span>Diff</span>
          </button>
          <button type="button" class="boo-hw2-btn" data-act="add-line-ann" title="Добавить пометку к текущей строке">
            <i class="ph-bold ph-note-pencil"></i><span>+ Пометка</span>
          </button>
        </div>
      `;
    } else {
      bar.innerHTML = `
        <div class="boo-hw2-bar-left">
          <div class="boo-hw2-tabs" role="tablist" aria-label="Слой кода">
            <button type="button" class="boo-hw2-tab ${state.activeLayer === 'student' ? 'is-active' : ''}" data-layer="student" role="tab">Мой код</button>
            <button type="button" class="boo-hw2-tab ${state.activeLayer === 'teacher' ? 'is-active' : ''}" data-layer="teacher" role="tab">
              <span>Разбор преподавателя</span>
              <span class="boo-hw2-dot"></span>
            </button>
          </div>
        </div>
        <div class="boo-hw2-bar-right">
          <button type="button" class="boo-hw2-btn" data-act="diff"><i class="ph-bold ph-git-diff"></i><span>Diff</span></button>
        </div>
      `;
    }

    bar.querySelectorAll('[data-layer]').forEach((b) => {
      b.addEventListener('click', () => switchLayer(b.dataset.layer));
    });
    bar.querySelector('[data-act="copy-student"]')?.addEventListener('click', copyStudentCodeToTeacherLayer);
    bar.querySelector('[data-act="toggle-vis"]')?.addEventListener('click', () => saveTeacherCodeNow(!state.teacherVisible));
    bar.querySelector('[data-act="diff"]')?.addEventListener('click', openDiffModal);
    bar.querySelector('[data-act="add-line-ann"]')?.addEventListener('click', () => {
      const line = window.BooCodeEditor?.getCursorPos?.()?.line || 1;
      openAnnotationForLine(line);
    });
  }

  // ------------------------------------------------------------------
  // Unified Annotations Panel (Code + Task + Canvas Layer)
  // ------------------------------------------------------------------
  function ensureAnnotationsPanel() {
    let panel = document.getElementById('boo-hw2-annotations-panel');
    if (panel) return panel;
    panel = document.createElement('aside');
    panel.id = 'boo-hw2-annotations-panel';
    panel.className = 'boo-hw2-panel';
    panel.hidden = true;
    panel.setAttribute('aria-label', 'Пометки к работе');
    document.body.appendChild(panel);
    return panel;
  }

  function renderAnnotationsPanel(prefillLine) {
    const panel = ensureAnnotationsPanel();
    const filtered = state.annotations.filter((a) => {
      if (state.annFilter === 'student') return a.visibility === 'student';
      if (state.annFilter === 'private') return a.visibility === 'private';
      return true;
    });

    const cardsHtml = filtered.length
      ? filtered.map((a) => {
          const isPriv = a.visibility !== 'student';
          const visBadge = isPriv
            ? '<span class="boo-hw2-badge is-priv"><i class="ph-bold ph-lock-simple"></i> Приватно</span>'
            : '<span class="boo-hw2-badge is-vis"><i class="ph-bold ph-eye"></i> Ученику</span>';
          const locBadge = a.kind === 'code' && a.line
            ? `<button type="button" class="boo-hw2-btn" style="height:20px;padding:0 6px;font-size:10.5px" data-jump-line="${esc(a.line)}">Строка ${esc(a.line)}</button>`
            : `<span class="boo-hw2-badge">${a.kind === 'task' ? 'К заданию' : 'К коду'}</span>`;
          const actions = isTeacher ? `
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding-top:4px;border-top:1px solid rgba(148,163,184,.25)">
              <button type="button" class="boo-hw2-btn" style="height:22px;padding:0 7px;font-size:10.5px" data-ann-toggle="${esc(a.id)}">${isPriv ? 'Показать ученику' : 'Скрыть'}</button>
              <button type="button" class="boo-hw2-btn" style="height:22px;padding:0 7px;font-size:10.5px" data-ann-edit="${esc(a.id)}">Изменить</button>
              <button type="button" class="boo-hw2-btn" style="height:22px;padding:0 7px;font-size:10.5px;color:#be123c" data-ann-del="${esc(a.id)}">Удалить</button>
            </div>` : '';
          return `
            <div class="boo-hw2-ann-card ${isPriv ? 'is-private' : 'is-student'}" data-ann-id="${esc(a.id)}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
                <div style="display:inline-flex;align-items:center;gap:5px">${locBadge}${visBadge}</div>
                <span style="font-size:10px;color:#64748b">${esc((a.updated_at || a.created_at || '').replace('T', ' ').slice(0, 16))}</span>
              </div>
              <div style="font-size:12.5px;line-height:1.45;white-space:pre-wrap">${esc(a.text)}</div>
              ${actions}
            </div>`;
        }).join('')
      : '<div style="padding:18px 10px;text-align:center;color:#64748b;font-size:12px">Пометок пока нет.</div>';

    const formHtml = isTeacher ? `
      <form id="boo-hw2-ann-form" class="boo-hw2-ann-form">
        <div style="display:flex;gap:6px;align-items:center">
          <select id="boo-hw2-ann-kind" class="boo-hw2-btn" style="height:28px">
            <option value="code">К строке кода</option>
            <option value="task">К заданию</option>
          </select>
          <input id="boo-hw2-ann-line" type="number" min="1" max="5000" placeholder="Строка" value="${prefillLine ? esc(prefillLine) : ''}" class="boo-hw2-ann-input" style="width:74px;height:28px">
          <select id="boo-hw2-ann-vis" class="boo-hw2-btn" style="height:28px;margin-left:auto">
            <option value="private">Приватно</option>
            <option value="student">Ученику</option>
          </select>
        </div>
        <textarea id="boo-hw2-ann-text" rows="2" placeholder="Текст пометки..." class="boo-hw2-ann-textarea"></textarea>
        <div style="display:flex;flex-wrap:wrap;gap:4px">
          ${QUICK_STAMPS.map((s) => `<button type="button" class="boo-hw2-stamp" data-stamp="${esc(s)}">${esc(s)}</button>`).join('')}
        </div>
        <div style="display:flex;justify-content:flex-end;gap:6px">
          <button type="submit" class="boo-hw2-btn is-primary">Добавить пометку</button>
        </div>
      </form>` : '';

    const filterHtml = isTeacher ? `
      <div class="boo-hw2-tabs" style="margin:8px 10px 0">
        <button type="button" class="boo-hw2-tab ${state.annFilter === 'all' ? 'is-active' : ''}" data-af="all">Все (${state.annotations.length})</button>
        <button type="button" class="boo-hw2-tab ${state.annFilter === 'student' ? 'is-active' : ''}" data-af="student">Ученику</button>
        <button type="button" class="boo-hw2-tab ${state.annFilter === 'private' ? 'is-active' : ''}" data-af="private">Приватные</button>
      </div>` : '';

    panel.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;padding:11px 13px;border-bottom:1px solid #e2e8f0">
        <strong style="font-size:13.5px">Пометки (${state.annotations.length})</strong>
        <button type="button" class="boo-hw2-btn" data-ann-close>Закрыть</button>
      </div>
      ${formHtml}
      <div style="flex:1;overflow:auto;display:flex;flex-direction:column;gap:8px">
        ${filterHtml}
        <div style="padding:8px 10px;display:flex;flex-direction:column;gap:8px">${cardsHtml}</div>
        <div class="boo-hw2-board-card">
          <div style="font-size:11.5px;font-weight:700;margin-bottom:6px">Пометки на доске (canvas)</div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span class="boo-hw2-board-card-sub">${state.boardLayerVisible ? 'Слой разбора отображается' : 'Слой разбора скрыт'}</span>
            <button type="button" class="boo-hw2-btn" data-toggle-board-layer>${state.boardLayerVisible ? 'Скрыть слой' : 'Показать слой'}</button>
          </div>
        </div>
      </div>
    `;

    panel.querySelector('[data-ann-close]')?.addEventListener('click', () => toggleAnnotationsPanel(false));
    panel.querySelector('[data-toggle-board-layer]')?.addEventListener('click', () => {
      state.boardLayerVisible = !state.boardLayerVisible;
      window.BooCanvasOverlay?.toggleTeacherLayer?.(state.boardLayerVisible);
      renderAnnotationsPanel();
    });
    panel.querySelectorAll('[data-af]').forEach((b) => {
      b.addEventListener('click', () => { state.annFilter = b.dataset.af; renderAnnotationsPanel(); });
    });
    panel.querySelectorAll('[data-stamp]').forEach((b) => {
      b.addEventListener('click', () => {
        const ta = panel.querySelector('#boo-hw2-ann-text');
        if (ta) {
          ta.value = ta.value.trim() ? `${ta.value.trim()}. ${b.dataset.stamp}` : b.dataset.stamp;
          ta.focus();
        }
      });
    });
    panel.querySelectorAll('[data-jump-line]').forEach((b) => {
      b.addEventListener('click', () => {
        const ln = Number(b.dataset.jumpLine);
        if (ln >= 1) window.BooCodeEditor?.goToLine?.(ln);
      });
    });
    panel.querySelectorAll('[data-ann-toggle]').forEach((b) => {
      b.addEventListener('click', async () => {
        const id = b.dataset.annToggle;
        const item = state.annotations.find((x) => x.id === id);
        if (!item) return;
        const nextVis = item.visibility === 'student' ? 'private' : 'student';
        await patchAnnotation(id, { visibility: nextVis });
      });
    });
    panel.querySelectorAll('[data-ann-edit]').forEach((b) => {
      b.addEventListener('click', async () => {
        const id = b.dataset.annEdit;
        const item = state.annotations.find((x) => x.id === id);
        if (!item) return;
        const card = b.closest('.boo-hw2-ann-card');
        if (!card) return;
        card.innerHTML = `
          <textarea class="boo-hw2-edit-ta" rows="2" style="width:100%;border:1px solid #cbd5e1;border-radius:7px;padding:6px;font-size:12px">${esc(item.text)}</textarea>
          <div style="display:flex;justify-content:flex-end;gap:6px">
            <button type="button" class="boo-hw2-btn" data-edit-cancel>Отмена</button>
            <button type="button" class="boo-hw2-btn is-primary" data-edit-save>Сохранить</button>
          </div>
        `;
        card.querySelector('[data-edit-cancel]').addEventListener('click', () => renderAnnotationsPanel());
        card.querySelector('[data-edit-save]').addEventListener('click', async () => {
          const val = card.querySelector('.boo-hw2-edit-ta').value.trim();
          if (val) await patchAnnotation(id, { text: val });
        });
      });
    });
    panel.querySelectorAll('[data-ann-del]').forEach((b) => {
      b.addEventListener('click', async () => {
        const id = b.dataset.annDel;
        const ok = await confirmDialog('Удаление пометки', 'Удалить эту пометку без возможности восстановления?', 'Удалить');
        if (!ok) return;
        await removeAnnotation(id);
      });
    });

    panel.querySelector('#boo-hw2-ann-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const kind = panel.querySelector('#boo-hw2-ann-kind').value;
      const lineRaw = panel.querySelector('#boo-hw2-ann-line').value;
      const vis = panel.querySelector('#boo-hw2-ann-vis').value;
      const text = panel.querySelector('#boo-hw2-ann-text').value.trim();
      if (!text) return;
      await createAnnotation({ kind, line: kind === 'code' && lineRaw ? Number(lineRaw) : null, visibility: vis, text });
    });
  }

  async function createAnnotation(body) {
    try {
      const resp = await fetch('/task-workspace/api/annotations', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ ...ctxParams(), ...body }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.success) {
        state.annotations = data.annotations || [];
        renderAnnotationsPanel();
        syncEditorAnnotationMarkers();
        updateTopAnnotationsCount();
        toast('Пометка сохранена');
      } else {
        toast(data.error || 'Не удалось сохранить пометку', 'error');
      }
    } catch (_) { toast('Ошибка сети', 'error'); }
  }

  async function patchAnnotation(id, patch) {
    try {
      const resp = await fetch(`/task-workspace/api/annotations/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ ...ctxParams(), ...patch }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.success) {
        state.annotations = data.annotations || [];
        renderAnnotationsPanel();
        syncEditorAnnotationMarkers();
        toast('Пометка обновлена');
      } else {
        toast(data.error || 'Ошибка обновления', 'error');
      }
    } catch (_) { toast('Ошибка сети', 'error'); }
  }

  async function removeAnnotation(id) {
    try {
      const resp = await fetch(`/task-workspace/api/annotations/${encodeURIComponent(id)}`, {
        method: 'DELETE',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify(ctxParams()),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.success) {
        state.annotations = data.annotations || [];
        renderAnnotationsPanel();
        syncEditorAnnotationMarkers();
        updateTopAnnotationsCount();
        toast('Пометка удалена');
      } else {
        toast(data.error || 'Ошибка удаления', 'error');
      }
    } catch (_) { toast('Ошибка сети', 'error'); }
  }

  function toggleAnnotationsPanel(forceState) {
    const panel = ensureAnnotationsPanel();
    const next = typeof forceState === 'boolean' ? forceState : panel.hidden;
    panel.hidden = !next;
    state.annPanelOpen = next;
    if (next) renderAnnotationsPanel();
  }

  function openAnnotationForLine(lineNum) {
    if (!isTeacher) return;
    toggleAnnotationsPanel(true);
    renderAnnotationsPanel(lineNum);
    window.setTimeout(() => {
      document.getElementById('boo-hw2-ann-text')?.focus();
    }, 30);
  }

  // Listen to edits inside editor while on teacher layer + Ctrl+S
  function bindEditorHooks() {
    document.addEventListener('input', (e) => {
      if (!isTeacher || state.activeLayer !== 'teacher') return;
      if (e.target?.closest?.('#code-window')) scheduleTeacherAutosave();
    });
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && isTeacher && state.activeLayer === 'teacher') {
        if (document.getElementById('code-window')?.contains(document.activeElement)) {
          e.preventDefault();
          saveTeacherCodeNow();
        }
      }
    });
    // Also detect CM6 DOM edits via MutationObserver on .cm-content
    const attachObserver = () => {
      const cmContent = document.querySelector('#code-window .cm-content');
      if (!cmContent || cmContent.__booHw2Obs) return;
      cmContent.__booHw2Obs = true;
      const obs = new MutationObserver(() => {
        if (isTeacher && state.activeLayer === 'teacher') scheduleTeacherAutosave();
      });
      obs.observe(cmContent, { childList: true, subtree: true, characterData: true });
    };
    window.setTimeout(attachObserver, 500);
    window.setTimeout(attachObserver, 1800);
  }

  function init() {
    injectStyles();
    const liveVal = getEditorCode();
    const fallbackVal = String(ws.code || '');
    state.studentCode = liveVal || fallbackVal;
    if (!isTeacher) {
      if (!liveVal && fallbackVal) {
        setEditorCode(fallbackVal, !ws.can_edit);
      } else if (window.BooCodeEditor?.isActive?.()) {
        window.BooCodeEditor.setReadOnly(!ws.can_edit);
      }
    } else {
      // Protect student's original code immediately in review mode
      window.BooCodeEditor?.setReadOnly?.(true);
    }
    bindEditorHooks();
    loadStage2Data();
  }

  window.BooHwReviewStage2 = {
    toggleAnnotationsPanel,
    openAnnotationForLine,
    openDiffModal,
    switchLayer,
    saveTeacherCodeNow,
    reload: loadStage2Data,
    getState: () => state,
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
