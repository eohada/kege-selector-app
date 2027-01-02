/* BooStudy Analytics Center 360° (v3.50.5) — Авторское (task_number=0) support, quick manual task number edit in Drawer */
(function () {
  'use strict';

  const bootEl = document.getElementById('a360-initial-data');
  if (!bootEl) return;

  let data = null;
  try {
    data = JSON.parse(bootEl.textContent || '{}');
  } catch (e) {
    console.error('Failed to parse initial analytics JSON', e);
    return;
  }

  const PERIOD_LABELS = {
    '7d': '7 дней',
    '30d': '30 дней',
    'month': 'Текущий месяц',
    'year': 'Учебный год',
    'all': 'Всё время',
    'custom': 'Свой диапазон',
  };
  const WT_LABELS = {
    'all': 'Все работы',
    'classwork': 'Классные',
    'homework': 'ДЗ',
    'test': 'Контрольные',
    'exam': 'Пробники',
  };

  const VALID_TABS = ['summary', 'matrix', 'checkpoints', 'lessons', 'dossier'];
  const urlInit = new URLSearchParams(window.location.search || '');
  const initTab = VALID_TABS.includes(urlInit.get('tab')) ? urlInit.get('tab') : 'summary';
  const initLessonFilter = urlInit.get('lesson_filter') || 'all';
  const initMatrixFilter = urlInit.get('matrix_filter') || 'all';

  const state = {
    mode: data.mode || 'all',
    groupId: data.selected_group_id || null,
    studentIds: Array.isArray(data.selected_student_ids) ? data.selected_student_ids.slice() : [],
    period: data.period || '30d',
    dateFrom: data.date_from || '',
    dateTo: data.date_to || '',
    workType: data.work_type || 'all',
    courseKey: data.course_key || 'all',
    activeTab: initTab,
    matrixFilter: initMatrixFilter,
    lessonsFilter: initLessonFilter,
    lessonsSearch: '',
    studentSearch: '',
    editingCheckpointId: null,
    editingNoteId: null,
    editingFamilyCommentId: null,
    pendingConfirm: null,
    activeLessonId: null,
    lastParentReport: null,
    openOverlays: new Set(),
  };

  function syncUrlState() {
    try {
      const p = new URLSearchParams();
      if (state.activeTab && state.activeTab !== 'summary') p.set('tab', state.activeTab);
      if (state.mode && state.mode !== 'all') p.set('mode', state.mode);
      if (state.mode === 'group' && state.groupId) p.set('group_id', String(state.groupId));
      if (state.mode === 'custom' && state.studentIds.length > 0) p.set('student_ids', state.studentIds.join(','));
      if (state.period && state.period !== '30d') p.set('period', state.period);
      if (state.period === 'custom') {
        if (state.dateFrom) p.set('date_from', state.dateFrom);
        if (state.dateTo) p.set('date_to', state.dateTo);
      }
      if (state.workType && state.workType !== 'all') p.set('work_type', state.workType);
      if (state.courseKey && state.courseKey !== 'all') p.set('course_key', state.courseKey);
      if (state.lessonsFilter && state.lessonsFilter !== 'all') p.set('lesson_filter', state.lessonsFilter);
      if (state.matrixFilter && state.matrixFilter !== 'all') p.set('matrix_filter', state.matrixFilter);
      const qs = p.toString();
      const nextUrl = window.location.pathname + (qs ? ('?' + qs) : '') + (window.location.hash || '');
      window.history.replaceState(null, '', nextUrl);
    } catch (_) { /* ignore history errors */ }
  }

  const shell = document.getElementById('a360-shell');
  const csrfToken = () => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
  };

  function esc(val) {
    return String(val == null ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function toast(msg, kind) {
    const stack = document.getElementById('a360-toast-stack');
    if (!stack) return;
    const el = document.createElement('div');
    el.className = 'a360-toast' + (kind === 'error' ? ' is-error' : kind === 'success' ? ' is-success' : '');
    const icon = kind === 'error' ? 'ph-warning-circle' : kind === 'success' ? 'ph-check-circle' : 'ph-info';
    el.innerHTML = '<i class="ph-bold ' + icon + '"></i><span>' + esc(msg) + '</span>';
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  function avatarHtml(avatarUrl, initials, name, extraClass) {
    const cls = extraClass ? (' ' + extraClass) : '';
    const safeInit = esc(initials || 'У');
    if (avatarUrl) {
      return (
        '<img class="a360-avatar' + cls + '" src="' + esc(avatarUrl) + '" alt="' + esc(name || 'Ученик') + '" ' +
        'onerror="this.replaceWith(Object.assign(document.createElement(\'span\'),{className:\'a360-avatar-fallback' + cls + '\',textContent:\'' + safeInit.replace(/'/g, '') + '\'}))">'
      );
    }
    return '<span class="a360-avatar-fallback' + cls + '" aria-hidden="true">' + safeInit + '</span>';
  }

  function openOverlay(id) {
    const el = document.getElementById(id);
    if (!el || state.openOverlays.has(id)) return;
    el.classList.add('is-open');
    state.openOverlays.add(id);
    if (window.BooModalScrollLock) window.BooModalScrollLock.lock();
  }

  function closeOverlay(id) {
    const el = document.getElementById(id);
    if (!el || !state.openOverlays.has(id)) return;
    el.classList.remove('is-open');
    state.openOverlays.delete(id);
    if (window.BooModalScrollLock) window.BooModalScrollLock.unlock();
  }

  function closeAllOverlays() {
    Array.from(state.openOverlays).forEach((id) => closeOverlay(id));
  }

  function buildQueryParams() {
    const p = new URLSearchParams();
    p.set('mode', state.mode);
    if (state.mode === 'group' && state.groupId) p.set('group_id', String(state.groupId));
    if (state.mode === 'custom' && state.studentIds.length > 0) p.set('student_ids', state.studentIds.join(','));
    p.set('period', state.period);
    if (state.period === 'custom') {
      if (state.dateFrom) p.set('date_from', state.dateFrom);
      if (state.dateTo) p.set('date_to', state.dateTo);
    }
    p.set('work_type', state.workType);
    if (state.courseKey && state.courseKey !== 'all') p.set('course_key', state.courseKey);
    return p;
  }

  async function refreshData() {
    if (!shell) return;
    const savedY = window.scrollY;
    shell.classList.add('is-loading');
    try {
      const resp = await fetch('/api/teacher/analytics/360?' + buildQueryParams().toString(), {
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось обновить аналитику', 'error');
        return;
      }
      data = json.data;
      state.mode = data.mode;
      state.groupId = data.selected_group_id;
      state.studentIds = Array.isArray(data.selected_student_ids) ? data.selected_student_ids.slice() : [];
      state.period = data.period;
      state.dateFrom = data.date_from || '';
      state.dateTo = data.date_to || '';
      state.workType = data.work_type || 'all';
      state.courseKey = data.course_key || 'all';
      renderAll();
      syncUrlState();
      if (state.activeLessonId && state.openOverlays.has('a360-lesson-drawer')) {
        renderLessonDrawerContent(state.activeLessonId);
      }
      requestAnimationFrame(() => {
        if (!window.BooModalScrollLock || !window.BooModalScrollLock.isLocked()) {
          window.scrollTo(0, savedY);
        }
      });
    } catch (err) {
      toast('Ошибка сети при загрузке аналитики', 'error');
    } finally {
      shell.classList.remove('is-loading');
    }
  }

  function renderFilterState() {
    document.querySelectorAll('[data-mode-btn]').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.modeBtn === state.mode);
    });
    document.querySelectorAll('[data-period-opt]').forEach((btn) => {
      btn.classList.toggle('is-selected', btn.dataset.periodOpt === state.period);
    });
    document.querySelectorAll('[data-wt-opt]').forEach((btn) => {
      btn.classList.toggle('is-selected', btn.dataset.wtOpt === state.workType);
    });

    const pLbl = document.getElementById('a360-period-label');
    if (pLbl) pLbl.textContent = PERIOD_LABELS[state.period] || state.period;
    const wLbl = document.getElementById('a360-wt-label');
    if (wLbl) wLbl.textContent = WT_LABELS[state.workType] || state.workType;

    const groupDd = document.getElementById('a360-group-dd');
    const studentDd = document.getElementById('a360-student-dd');
    if (groupDd) groupDd.style.display = state.mode === 'group' ? 'inline-block' : 'none';
    if (studentDd) studentDd.style.display = state.mode === 'custom' ? 'inline-block' : 'none';

    const customRange = document.getElementById('a360-custom-range');
    if (customRange) customRange.style.display = state.period === 'custom' ? 'inline-flex' : 'none';

    const reportBtn = document.getElementById('a360-parent-report-btn');
    if (reportBtn) reportBtn.disabled = state.studentIds.length === 0;

    const subtitleEl = document.getElementById('a360-subtitle');
    if (subtitleEl) {
      if (data.is_single_student && data.single_student) {
        subtitleEl.textContent = '· ' + data.single_student.name;
      } else if (state.mode === 'group' && state.groupId) {
        const g = (data.catalog.groups || []).find((x) => x.group_id === Number(state.groupId));
        subtitleEl.textContent = g ? ('· ' + g.title + ' (' + state.studentIds.length + ' уч.)') : '';
      } else if (state.mode === 'custom') {
        subtitleEl.textContent = '· Выборка: ' + state.studentIds.length + ' уч.';
      } else {
        subtitleEl.textContent = '· Все активные: ' + (data.kpi.selected_students_count || 0) + ' уч.';
      }
    }

    renderGroupDropdown();
    renderStudentDropdown();
    renderStudentContextStrip();
    renderTabCounts();
  }

  function renderStudentContextStrip() {
    const strip = document.getElementById('a360-student-strip');
    if (!strip) return;
    const s = data.is_single_student ? data.single_student : null;
    if (!s) {
      strip.style.display = 'none';
      return;
    }
    strip.style.display = 'flex';
    const tgCls = s.tg_state === 'linked' ? 'a360-badge-strong' : s.tg_state === 'pending' ? 'a360-badge-working' : 'a360-badge-muted';
    strip.innerHTML =
      '<div class="a360-student-strip-main">' +
      avatarHtml(s.avatar_url, s.initials, s.name, 'a360-avatar-lg') +
      '<div>' +
      '<div class="a360-student-strip-name">' + esc(s.name) + '</div>' +
      '<div class="a360-student-strip-meta">' +
      '<span>Баланс: <strong>' + s.lessons_balance + ' ур.</strong></span>' +
      (s.target_score ? '<span>Цель: <strong>' + s.target_score + '</strong></span>' : '') +
      (s.group_names && s.group_names.length ? '<span>' + esc(s.group_names.join(', ')) + '</span>' : '') +
      '<span class="a360-badge ' + tgCls + '">' + esc(s.tg_label) + '</span>' +
      '</div></div></div>' +
      '<div class="a360-student-strip-actions">' +
      '<a class="a360-btn a360-btn-sm" href="' + esc(s.profile_url) + '"><i class="ph ph-user"></i><span>Профиль</span></a>' +
      '<a class="a360-btn a360-btn-sm" href="' + esc(s.schedule_url) + '"><i class="ph ph-calendar"></i><span>Расписание</span></a>' +
      '<a class="a360-btn a360-btn-sm" href="' + esc(s.assign_url) + '"><i class="ph ph-plus-circle"></i><span>Выдать ДЗ</span></a>' +
      '<button type="button" class="a360-btn a360-btn-sm" id="a360-reset-single-btn"><i class="ph ph-x"></i><span>К общему виду</span></button>' +
      '</div>';
    document.getElementById('a360-reset-single-btn')?.addEventListener('click', () => {
      state.mode = 'all';
      refreshData();
    });
  }

  function renderTabCounts() {
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = String(v); };
    set('cnt-matrix', (data.task_matrix || []).length);
    set('cnt-checkpoints', (data.checkpoints || []).length);
    set('cnt-lessons', (data.lesson_history || []).length);
    set('cnt-dossier', (data.private_notes || []).length + (data.lesson_notes_feed || []).length);
  }

  function renderGroupDropdown() {
    const label = document.getElementById('a360-group-dd-label');
    const list = document.getElementById('a360-group-dd-list');
    const groups = (data.catalog && data.catalog.groups) || [];
    const current = groups.find((g) => g.group_id === Number(state.groupId));
    if (label) label.textContent = current ? current.title : (groups.length ? 'Выберите группу' : 'Нет групп');
    if (!list) return;
    if (!groups.length) {
      list.innerHTML = '<div class="a360-empty">Нет групп с активными учениками</div>';
      return;
    }
    list.innerHTML = groups.map((g) => {
      const sel = g.group_id === Number(state.groupId);
      return '<button type="button" class="a360-dd-option' + (sel ? ' is-selected' : '') + '" data-select-group="' + g.group_id + '">' +
        '<span>' + esc(g.title) + '</span><span class="a360-dd-option-meta">' + g.students_count + ' уч.</span></button>';
    }).join('');
  }

  function renderStudentDropdown() {
    const label = document.getElementById('a360-student-dd-label');
    const list = document.getElementById('a360-student-dd-list');
    const allSt = (data.catalog && data.catalog.students) || [];
    const selSet = new Set(state.studentIds.map(Number));
    if (label) {
      if (selSet.size === 0) label.textContent = 'Выберите учеников';
      else if (selSet.size === 1) {
        const one = allSt.find((s) => selSet.has(s.student_id));
        label.textContent = one ? one.name : '1 ученик';
      } else label.textContent = 'Выбрано: ' + selSet.size + ' уч.';
    }
    if (!list) return;
    const q = state.studentSearch.trim().toLowerCase();
    const filtered = allSt.filter((s) => !q || (s.name || '').toLowerCase().includes(q));
    if (!filtered.length) {
      list.innerHTML = '<div class="a360-empty">Никого не найдено</div>';
      return;
    }
    list.innerHTML = filtered.map((s) => {
      const sel = selSet.has(s.student_id);
      return '<button type="button" class="a360-dd-option' + (sel ? ' is-selected' : '') + '" data-toggle-student="' + s.student_id + '">' +
        '<span style="display:flex;align-items:center;gap:8px;min-width:0;">' +
        avatarHtml(s.avatar_url, s.initials, s.name) +
        '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + esc(s.name) + '</span></span>' +
        (sel ? '<i class="ph-bold ph-check"></i>' : '') + '</button>';
    }).join('');
  }

  function renderKpi() {
    const k = data.kpi || {};
    const exp = data.kpi_explanations || {};
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    const pShort = data.period_short || PERIOD_LABELS[state.period] || state.period;
    set('kpi-attendance', (k.attendance_pct ?? 0) + '%');
    set('kpi-lessons-meta', 'За период (' + pShort + '): провед. ' + (k.lessons_completed || 0) + ' · отм. ' + ((k.lessons_cancelled || 0) + (k.lessons_missed || 0)) + ' · перен. ' + (k.lessons_rescheduled || 0));
    const cancelHint = document.getElementById('kpi-cancelled-alltime-hint');
    if (cancelHint) {
      const inPeriodCancel = (k.lessons_cancelled || 0) + (k.lessons_missed || 0);
      const allTimeCancel = (k.all_time_cancelled_count || 0) + (k.all_time_missed_count || 0);
      if (state.period !== 'all' && inPeriodCancel === 0 && allTimeCancel > 0) {
        cancelHint.textContent = 'За всё время отмен: ' + allTimeCancel + ' — показать';
        cancelHint.style.display = 'inline-block';
      } else {
        cancelHint.style.display = 'none';
      }
    }
    set('kpi-avg-score', (k.avg_score ?? 0) + '%');
    set('kpi-students-meta', 'Проверено: ' + (k.graded_works_count || 0) + ' из ' + (k.total_works_count || 0) + ' работ');
    set('kpi-hw-ontime', (k.hw_on_time_pct ?? 0) + '%');
    set('kpi-debtors-meta', (k.hw_on_time_count || 0) + ' из ' + (k.hw_submitted_basis_count || 0) + ' до срока · опозд.: ' + (k.hw_late_count || 0) + ' · просрочено: ' + (k.current_overdue_total || 0));
    set('kpi-problems', String(k.problem_topics_count || 0));
    const lbls = (k.problem_labels || []);
    set('kpi-problems-meta', lbls.length ? ('Номера (<60%): ' + lbls.join(', ')) : 'Нет пробелов (<60%)');

    ['attendance', 'avg_score', 'hw_on_time', 'problem_topics'].forEach((key) => {
      const el = document.getElementById('help-' + key);
      if (el && exp[key]) {
        el.innerHTML = '<strong>Как считается</strong><br>' + esc(exp[key].formula) + '<div style="margin-top:5px;color:#CBD5E1;">' + esc(exp[key].breakdown) + '</div>';
      }
    });
  }

  function renderWorkTypes() {
    const box = document.getElementById('a360-worktypes-grid');
    if (!box) return;
    const colors = { classwork: '#0284C7', homework: '#4F46E5', test: '#7C3AED', exam: '#059669' };
    box.innerHTML = (data.work_types_summary || []).map((wt) => {
      const col = colors[wt.key] || '#4F46E5';
      const isCoverage = wt.metric_mode === 'coverage';
      const displayVal = wt.display_value !== undefined ? wt.display_value : (wt.has_data ? (wt.avg_pct + '%') : '—');
      const barPct = isCoverage ? (wt.has_data ? 100 : 0) : (wt.has_data ? (wt.avg_pct || 0) : 0);
      return (
        '<div class="a360-wt-tile">' +
        '<div class="a360-wt-head">' +
        '<span class="a360-wt-name">' + esc(wt.label_long) + '</span>' +
        '<span class="a360-help"><button type="button" class="a360-help-btn" aria-label="Как считается">?</button>' +
        '<span class="a360-help-pop">' + esc(wt.formula || '') + '</span></span>' +
        '</div>' +
        '<div class="a360-wt-val">' + esc(displayVal) + '</div>' +
        '<div class="a360-wt-bar"><span style="width:' + Math.max(0, Math.min(100, barPct)) + '%;background:' + col + ';' + (isCoverage ? 'opacity:0.45;' : '') + '"></span></div>' +
        '<div class="a360-wt-meta">' + esc(wt.subtext || '') + '</div>' +
        '</div>'
      );
    }).join('');
  }

  function renderChart() {
    const box = document.getElementById('a360-chart-box');
    if (!box) return;
    const pts = data.timeline || [];
    if (!pts.length) {
      box.innerHTML = '<div class="a360-empty"><i class="ph ph-chart-line"></i><span>Нет проверенных работ или контрольных точек за период</span></div>';
      return;
    }
    const W = 740, H = 210, padL = 34, padR = 18, padT = 18, padB = 28;
    const uw = W - padL - padR;
    const uh = H - padT - padB;
    const coords = pts.map((p, i) => {
      const x = padL + (pts.length === 1 ? uw / 2 : (uw * i) / (pts.length - 1));
      const y = padT + uh * (1 - Math.max(0, Math.min(100, Number(p.val || 0))) / 100);
      return { x, y, p };
    });

    const linePath = coords.map((c, i) => (i === 0 ? 'M' : 'L') + c.x.toFixed(1) + ' ' + c.y.toFixed(1)).join(' ');
    const areaPath = linePath + ' L ' + coords[coords.length - 1].x.toFixed(1) + ' ' + (H - padB) +
      ' L ' + coords[0].x.toFixed(1) + ' ' + (H - padB) + ' Z';

    const gridLines = [0, 25, 50, 75, 100].map((v) => {
      const y = padT + uh * (1 - v / 100);
      return '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(15,23,42,0.06)" stroke-dasharray="4 4"/>' +
        '<text x="' + (padL - 8) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" font-size="10" fill="#94A3B8" font-weight="600">' + v + '</text>';
    }).join('');

    const step = Math.max(1, Math.ceil(coords.length / 8));
    const labels = coords.filter((_, i) => i % step === 0 || i === coords.length - 1).map((c) => (
      '<text x="' + c.x.toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" font-size="10" fill="#64748B" font-weight="600">' + esc(c.p.date_label) + '</text>'
    )).join('');

    const dots = coords.map((c, i) => {
      const fill = c.p.kind === 'checkpoint' ? '#7C3AED' : c.p.kind === 'exam' ? '#059669' : '#4F46E5';
      const r = c.p.kind === 'checkpoint' ? 5.5 : 4.5;
      return '<circle class="a360-chart-dot" data-pt-idx="' + i + '" cx="' + c.x.toFixed(1) + '" cy="' + c.y.toFixed(1) + '" r="' + r + '" fill="' + fill + '" stroke="#FFFFFF" stroke-width="2"></circle>';
    }).join('');

    box.innerHTML =
      '<svg class="a360-chart-svg" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Динамика результатов">' +
      '<defs><linearGradient id="a360Area" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="#4F46E5" stop-opacity="0.16"/>' +
      '<stop offset="100%" stop-color="#4F46E5" stop-opacity="0.0"/></linearGradient></defs>' +
      gridLines +
      (coords.length > 1 ? '<path d="' + areaPath + '" fill="url(#a360Area)"/>' : '') +
      (coords.length > 1 ? '<path d="' + linePath + '" fill="none" stroke="#4F46E5" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>' : '') +
      dots + labels + '</svg>' +
      '<div id="a360-chart-tooltip" class="a360-chart-tooltip"></div>';

    const tip = document.getElementById('a360-chart-tooltip');
    box.querySelectorAll('.a360-chart-dot').forEach((dot) => {
      const idx = Number(dot.dataset.ptIdx);
      const item = coords[idx];
      if (!item || !tip) return;
      dot.addEventListener('mouseenter', () => {
        const p = item.p;
        const scorePart = (p.score !== null && p.score !== undefined && p.max_score) ? (p.score + '/' + p.max_score + ' · ') : '';
        tip.innerHTML = '<strong>' + esc(p.title) + '</strong>' +
          '<div class="a360-chart-tooltip-meta">' + esc(p.kind_label || '') + ' · ' + esc(p.full_date) + '</div>' +
          '<div style="margin-top:3px;font-weight:700;color:#A5B4FC;">' + esc(scorePart + p.val + '%') + '</div>';
        tip.style.left = ((item.x / W) * 100) + '%';
        tip.style.top = ((item.y / H) * 100) + '%';
        tip.classList.add('is-visible');
      });
      dot.addEventListener('mouseleave', () => tip.classList.remove('is-visible'));
    });
  }

  function renderStudentsTable() {
    const tbody = document.getElementById('a360-students-tbody');
    if (!tbody) return;
    const rows = data.students_table || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="a360-empty"><i class="ph ph-users"></i><span>Нет активных учеников в выборке</span></div></td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((s) => (
      '<tr class="is-clickable" data-focus-student="' + s.student_id + '">' +
      '<td><div class="a360-list-person">' + avatarHtml(s.avatar_url, s.initials, s.name) +
      '<div><div class="a360-list-name">' + esc(s.name) + '</div><div class="a360-list-meta">' + esc(s.group_name) + '</div></div></div></td>' +
      '<td><strong>' + (s.avg_score !== null ? (s.avg_score + '%') : '—') + '</strong></td>' +
      '<td>' + s.graded_count + ' из ' + s.total_works + '</td>' +
      '<td>' + s.lessons_completed + (s.lessons_rescheduled ? (' <span class="a360-badge a360-badge-rescheduled">перен. ' + s.lessons_rescheduled + '</span>') : '') + '</td>' +
      '<td>' + (s.overdue_count > 0 ? '<span class="a360-badge a360-badge-overdue">' + s.overdue_count + '</span>' : '<span class="a360-badge a360-badge-strong">0</span>') + '</td>' +
      '<td style="text-align:right;"><button type="button" class="a360-btn a360-btn-sm" data-focus-student="' + s.student_id + '">360°</button></td>' +
      '</tr>'
    )).join('');
  }

  function renderDebtorsAndSide() {
    const box = document.getElementById('a360-debtors-list');
    if (box) {
      const rows = data.debtors || [];
      if (!rows.length) {
        box.innerHTML = '<div class="a360-ok-strip"><i class="ph-bold ph-check-circle"></i><span>Просроченных ДЗ нет — все открытые работы в сроке</span></div>';
      } else {
        box.innerHTML = rows.map((d) => (
          '<div class="a360-list-item">' +
          '<div class="a360-list-person">' + avatarHtml(d.avatar_url, d.initials, d.name) +
          '<div><div class="a360-list-name">' + esc(d.name) + '</div><div class="a360-list-meta">' + esc(d.group_name) + ' · просрочено: ' + d.overdue_count + '</div></div></div>' +
          '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" data-remind-student="' + d.student_id + '" data-remind-name="' + esc(d.name) + '">' +
          '<i class="ph-bold ph-paper-plane-tilt"></i><span>Напомнить</span></button></div>'
        )).join('');
      }
    }

    const pbox = document.getElementById('a360-problems-preview');
    if (pbox) {
      const rows = (data.problem_topics || []).slice(0, 6);
      pbox.innerHTML = rows.length
        ? rows.map((t) => (
          '<div class="a360-list-item is-clickable" data-open-matrix-row="' + t.task_number + '" data-course-key="' + esc(t.course_key) + '">' +
          '<div><div class="a360-list-name">Задание ' + esc(t.label) + ' <span class="a360-badge a360-badge-course" style="margin-left:4px;">' + esc(t.course_label) + '</span></div>' +
          '<div class="a360-list-meta">Верно: ' + t.correct + ' из ' + t.total + '</div></div>' +
          '<span class="a360-badge a360-badge-gap">' + t.pct + '%</span></div>'
        )).join('')
        : '<div class="a360-ok-strip"><i class="ph-bold ph-sparkle"></i><span>Критических пробелов не выявлено</span></div>';
    }

    const rbox = document.getElementById('a360-recent-works');
    if (rbox) {
      const graded = (data.works_registry || []).filter((w) => w.percentage !== null).slice(0, 4);
      rbox.innerHTML = graded.length
        ? graded.map((w) => (
          '<a class="a360-list-item is-clickable" href="' + esc(w.review_url) + '" style="text-decoration:none;">' +
          '<div style="min-width:0;"><div class="a360-list-name">' + esc(w.title) + '</div>' +
          '<div class="a360-list-meta">' + esc(w.work_type_label) + ' · ' + esc(w.date_label) + '</div></div>' +
          '<span class="a360-badge ' + (w.percentage >= 75 ? 'a360-badge-strong' : w.percentage >= 50 ? 'a360-badge-working' : 'a360-badge-gap') + '">' + w.percentage + '%</span></a>'
        )).join('')
        : '<div class="a360-empty"><i class="ph ph-files"></i><span>Нет проверенных работ</span></div>';
    }
  }

  function cellHtml(bt) {
    if (!bt || !bt.total) return '<span class="a360-cell-pct a360-cell-none">—</span>';
    const cls = bt.pct >= 80 ? 'a360-cell-strong' : bt.pct >= 60 ? 'a360-cell-working' : 'a360-cell-gap';
    return '<span class="a360-cell-pct ' + cls + '">' + bt.pct + '%</span>';
  }

  function renderCourseDropdown() {
    const dd = document.getElementById('a360-course-dd');
    const lbl = document.getElementById('a360-course-label');
    const list = document.getElementById('a360-course-list');
    const courses = (data.catalog && data.catalog.exam_courses) || [];
    if (!dd || !list) return;
    if (courses.length <= 1) {
      dd.style.display = 'none';
      return;
    }
    dd.style.display = 'inline-block';
    const active = courses.find((c) => c.key === state.courseKey);
    if (lbl) lbl.textContent = active ? active.label : 'Все предметы';
    list.innerHTML =
      '<button type="button" class="a360-dd-option' + (state.courseKey === 'all' ? ' is-selected' : '') + '" data-course-opt="all">Все предметы</button>' +
      courses.map((c) =>
        '<button type="button" class="a360-dd-option' + (state.courseKey === c.key ? ' is-selected' : '') + '" data-course-opt="' + esc(c.key) + '">' + esc(c.label) + '</button>'
      ).join('');
  }

  function renderMatrix() {
    renderCourseDropdown();
    document.querySelectorAll('[data-matrix-filter]').forEach((b) => b.classList.toggle('is-active', b.dataset.matrixFilter === state.matrixFilter));
    const tbody = document.getElementById('a360-matrix-tbody');
    if (!tbody) return;
    let rows = data.task_matrix || [];
    if (state.matrixFilter === 'problem') rows = rows.filter((r) => r.status === 'gap');
    else if (state.matrixFilter === 'assigned') rows = rows.filter((r) => r.active_hw_count > 0 || r.pending_review_count > 0);
    else if (state.matrixFilter === 'strong') rows = rows.filter((r) => r.status === 'strong');

    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="12"><div class="a360-empty"><i class="ph ph-grid-four"></i><span>Нет номеров под выбранный фильтр</span></div></td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => {
      const trainerBadge = r.trainer_count > 0 ? '<span class="a360-trainer-tag">Тренажёр: ' + r.trainer_count + '</span>' : '';
      const numCell = r.is_author || r.task_number === 0
        ? ('<span class="a360-author-badge">Авторское</span><span class="a360-author-sub">Без номера ЕГЭ</span>')
        : ('<strong>' + esc(r.label) + '</strong>' + trainerBadge);
      const ratioTxt = r.total > 0 ? (r.correct + ' / ' + r.total) : '—';
      const pctCell = r.total > 0 ? cellHtml({ total: r.total, correct: r.correct, pct: Math.round(r.pct) }) : '<span class="a360-cell-pct a360-cell-none">—</span>';
      const lrTxt = r.lesson_review_count > 0 ? ('<span class="a360-cw-chip">' + r.lesson_review_count + ' зад.</span>') : '—';
      const activeTotal = (r.active_hw_count || 0) + (r.pending_review_count || 0);
      const activeTxt = activeTotal > 0
        ? ('<span class="a360-badge a360-badge-assigned">' + activeTotal + ' шт.</span>')
        : '—';
      const bt = r.by_type || {};
      return (
        '<tr class="is-clickable" data-open-matrix-row="' + r.task_number + '" data-course-key="' + esc(r.course_key) + '">' +
        '<td>' + numCell + '</td>' +
        '<td><span class="a360-badge a360-badge-course">' + esc(r.course_label) + '</span></td>' +
        '<td>' + ratioTxt + '</td>' +
        '<td>' + pctCell + '</td>' +
        '<td>' + cellHtml(bt.homework) + '</td>' +
        '<td>' + cellHtml(bt.test) + '</td>' +
        '<td>' + cellHtml(bt.exam) + '</td>' +
        '<td>' + lrTxt + '</td>' +
        '<td>' + activeTxt + '</td>' +
        '<td><span class="a360-badge a360-badge-' + r.status + '">' + esc(r.status_label) + '</span></td>' +
        '<td style="white-space:nowrap;">' + esc(r.last_seen) + '</td>' +
        '<td style="text-align:right;white-space:nowrap;">' +
        '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" data-open-matrix-row="' + r.task_number + '" data-course-key="' + esc(r.course_key) + '">Детали →</button></td></tr>'
      );
    }).join('');
  }

  function manualNumEditorHtml(it) {
    if (!it || !it.can_edit_number || !it.task_id) return '';
    const cur = Number(it.task_number || 0);
    let opts = '<option value="0"' + (cur === 0 ? ' selected' : '') + '>Авторское</option>';
    for (let n = 1; n <= 27; n += 1) {
      opts += '<option value="' + n + '"' + (cur === n ? ' selected' : '') + '>№' + n + '</option>';
    }
    return (
      '<div class="a360-manual-num-editor" data-manual-num-wrap="' + it.task_id + '">' +
      '<select class="a360-manual-num-select" data-manual-num-select="' + it.task_id + '" aria-label="Номер задания">' + opts + '</select>' +
      '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" data-save-manual-num="' + it.task_id + '">Сохранить</button>' +
      '</div>'
    );
  }

  async function saveManualTaskNumber(taskId, newNum, btnEl) {
    if (btnEl) btnEl.disabled = true;
    try {
      const resp = await fetch('/api/teacher/analytics/manual-task/' + taskId + '/number', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ task_number: Number(newNum) }),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось изменить номер задачи', 'error');
        return;
      }
      toast('Задача #' + taskId + ' → ' + json.label, 'success');
      await refreshData();
      if (state.openMatrixCtx) {
        await openMatrixDrilldown(state.openMatrixCtx.taskNumber, state.openMatrixCtx.courseKey);
      }
    } catch (_) {
      toast('Ошибка сети при сохранении номера', 'error');
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  async function openMatrixDrilldown(taskNumber, courseKey) {
    const titleEl = document.getElementById('a360-md-title');
    const subEl = document.getElementById('a360-md-sub');
    const bodyEl = document.getElementById('a360-md-body');
    const pracBtn = document.getElementById('a360-md-practice-btn');
    if (!bodyEl) return;
    const tnum = Number(taskNumber);
    const isAuthor = tnum === 0;
    state.openMatrixCtx = { taskNumber: tnum, courseKey: courseKey || 'all' };
    titleEl.textContent = isAuthor ? 'Авторские задания' : ('Задание №' + tnum);
    subEl.textContent = 'Загрузка деталей…';
    bodyEl.innerHTML = '<div class="a360-empty">Загружаем работы и разборы…</div>';
    if (pracBtn) {
      pracBtn.href = isAuthor ? '/assignments/create' : ('/assignments/create?task_number=' + tnum);
      pracBtn.innerHTML = isAuthor
        ? '<i class="ph-bold ph-plus"></i><span>Выдать практику</span>'
        : ('<i class="ph-bold ph-plus"></i><span>Выдать практику по №' + tnum + '</span>');
    }
    openOverlay('a360-matrix-drawer');

    const p = buildQueryParams();
    p.set('task_number', String(tnum));
    p.set('course_key', courseKey || 'all');
    try {
      const resp = await fetch('/api/teacher/analytics/matrix-detail?' + p.toString(), { credentials: 'same-origin' });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        bodyEl.innerHTML = '<div class="a360-empty"><i class="ph ph-warning-circle"></i><span>' + esc(json.error || 'Не удалось загрузить детали') + '</span>' +
          '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" style="margin-top:8px;" data-open-matrix-row="' + tnum + '" data-course-key="' + esc(courseKey || 'all') + '">Повторить</button></div>';
        return;
      }
      const d = json.data;
      const sm = d.summary || {};
      titleEl.textContent = (d.is_author || Number(d.task_number) === 0 ? 'Авторские задания' : ('Задание №' + d.task_number)) + ' · ' + (d.course_label || '');
      subEl.textContent = 'Самостоятельно: ' + sm.indep_correct + ' из ' + sm.indep_total +
        (sm.indep_pct !== null ? (' (' + sm.indep_pct + '%)') : '') +
        ' · На уроках: ' + sm.lesson_reviews_count + ' · В акт. ДЗ: ' + sm.active_count;

      const sumCards =
        '<div class="a360-md-summary">' +
        '<div class="a360-md-stat"><div class="a360-md-stat-lbl">Самостоятельно</div><div class="a360-md-stat-val">' +
        (sm.indep_total > 0 ? (sm.indep_correct + '/' + sm.indep_total + ' (' + sm.indep_pct + '%)') : '—') + '</div></div>' +
        '<div class="a360-md-stat"><div class="a360-md-stat-lbl">Разбор на уроке</div><div class="a360-md-stat-val">' + sm.lesson_reviews_count + ' зад.</div></div>' +
        '<div class="a360-md-stat"><div class="a360-md-stat-lbl">В активных ДЗ</div><div class="a360-md-stat-val">' + sm.active_count + ' шт.</div></div>' +
        '</div>';

      const indepHtml =
        '<div class="a360-drawer-section"><h4><i class="ph-bold ph-check-square-offset"></i><span>Самостоятельные проверки (' + (d.independent || []).length + ')</span></h4>' +
        ((d.independent && d.independent.length)
          ? d.independent.map((it) => (
            '<div class="a360-md-row">' +
            '<div style="min-width:0;">' +
            '<div style="font-size:13px;font-weight:700;">' + esc(it.title) + (it.is_manual ? '<span class="a360-manual-tag">Ручная</span>' : '') + '</div>' +
            '<div class="a360-list-meta">' + esc(it.work_type_label) + (it.student_name ? (' · ' + esc(it.student_name)) : '') + ' · ' + esc(it.date_label) + (it.task_id ? (' · task #' + it.task_id) : '') + '</div>' +
            (it.task_topic ? ('<div class="a360-list-meta" style="color:#475569;margin-top:2px;">' + esc(it.task_topic) + '</div>') : '') +
            ((it.student_answer || it.correct_answer) ? ('<div class="a360-md-ans">Ответ: ' + esc(it.student_answer || '—') + ' · Эталон: ' + esc(it.correct_answer || '—') + '</div>') : '') +
            manualNumEditorHtml(it) +
            '</div>' +
            '<div style="display:flex;flex-direction:column;align-items:flex-end;gap:5px;flex-shrink:0;">' +
            '<span class="a360-badge ' + (it.is_correct ? 'a360-badge-strong' : 'a360-badge-gap') + '">' + esc(it.status_label) + '</span>' +
            (it.link_url ? '<a class="a360-btn a360-btn-sm" href="' + esc(it.link_url) + '">Открыть</a>' : '') +
            '</div></div>'
          )).join('')
          : '<div class="a360-list-meta">Проверенных самостоятельных попыток по этому номеру за период нет.</div>') +
        '</div>';

      const activeHtml = (d.active_assignments && d.active_assignments.length)
        ? ('<div class="a360-drawer-section"><h4><i class="ph-bold ph-hourglass"></i><span>В активных работах (' + d.active_assignments.length + ')</span></h4>' +
          d.active_assignments.map((it) => (
            '<div class="a360-md-row">' +
            '<div style="min-width:0;"><div style="font-size:13px;font-weight:700;">' + esc(it.title) + (it.is_manual ? '<span class="a360-manual-tag">Ручная</span>' : '') + '</div>' +
            '<div class="a360-list-meta">' + esc(it.work_type_label) + (it.student_name ? (' · ' + esc(it.student_name)) : '') + (it.is_deadline ? (' · дедлайн ' + esc(it.date_label)) : (' · ' + esc(it.date_label))) + (it.task_id ? (' · task #' + it.task_id) : '') + '</div>' +
            (it.task_topic ? ('<div class="a360-list-meta" style="color:#475569;margin-top:2px;">' + esc(it.task_topic) + '</div>') : '') +
            manualNumEditorHtml(it) +
            '</div>' +
            '<div style="display:flex;flex-direction:column;align-items:flex-end;gap:5px;flex-shrink:0;">' +
            '<span class="a360-badge a360-badge-assigned">' + esc(it.status_label) + '</span>' +
            (it.link_url ? '<a class="a360-btn a360-btn-sm" href="' + esc(it.link_url) + '">Открыть</a>' : '') +
            '</div></div>'
          )).join('') + '</div>')
        : '';

      const lrHtml = (d.lesson_reviews && d.lesson_reviews.length)
        ? ('<div class="a360-drawer-section"><h4><i class="ph-bold ph-chalkboard-teacher"></i><span>Совместный разбор на уроках (' + d.lesson_reviews.length + ' · не влияет на %)</span></h4>' +
          d.lesson_reviews.map((it) => (
            '<div class="a360-md-row">' +
            '<div style="min-width:0;"><div style="font-size:13px;font-weight:700;">' + esc(it.topic) + (it.is_manual ? '<span class="a360-manual-tag">Ручная</span>' : '') + '</div>' +
            '<div class="a360-list-meta">' + (it.student_name ? (esc(it.student_name) + ' · ') : '') + esc(it.date_label) + (it.task_id ? (' · task #' + it.task_id) : '') + '</div>' +
            (it.task_topic ? ('<div class="a360-list-meta" style="color:#475569;margin-top:2px;">' + esc(it.task_topic) + '</div>') : '') +
            (it.teacher_comment ? ('<div style="font-size:12px;color:#475569;margin-top:3px;">' + esc(it.teacher_comment) + '</div>') : '') +
            manualNumEditorHtml(it) +
            '</div>' +
            '<div style="display:flex;flex-direction:column;align-items:flex-end;gap:5px;flex-shrink:0;">' +
            '<span class="a360-badge a360-badge-lesson">' + esc(it.status_label) + '</span>' +
            (it.link_url ? '<a class="a360-btn a360-btn-sm" href="' + esc(it.link_url) + '">К уроку</a>' : '') +
            '</div></div>'
          )).join('') + '</div>')
        : '';

      const evHtml = (d.trainer_events && d.trainer_events.length)
        ? ('<div class="a360-drawer-section"><h4><i class="ph-bold ph-lightning"></i><span>Тренажёр / события (' + d.trainer_events.length + ')</span></h4>' +
          d.trainer_events.map((it) => (
            '<div class="a360-md-row"><div style="min-width:0;"><div style="font-size:13px;font-weight:600;">' + esc(it.source) + (it.task_id ? (' · task #' + it.task_id) : '') + (it.is_manual ? '<span class="a360-manual-tag">Ручная</span>' : '') + '</div>' +
            '<div class="a360-list-meta">' + esc(it.date_label) + (it.time_spent_sec ? (' · ' + it.time_spent_sec + ' сек') : '') + '</div>' +
            (it.task_topic ? ('<div class="a360-list-meta" style="color:#475569;margin-top:2px;">' + esc(it.task_topic) + '</div>') : '') +
            ((it.student_answer || it.correct_answer) ? ('<div class="a360-md-ans">Ответ: ' + esc(it.student_answer || '—') + (it.correct_answer ? (' · Эталон: ' + esc(it.correct_answer)) : '') + '</div>') : '') +
            manualNumEditorHtml(it) +
            '</div>' +
            '<span class="a360-badge ' + (it.is_correct ? 'a360-badge-strong' : 'a360-badge-gap') + '">' + esc(it.status_label) + '</span></div>'
          )).join('') + '</div>')
        : '';

      bodyEl.innerHTML = sumCards + indepHtml + activeHtml + lrHtml + evHtml + '<div id="a360-md-backlinks"></div>';
      if (window.BooLinks && state.studentIds && state.studentIds.length === 1) {
        const blBox = document.getElementById('a360-md-backlinks');
        window.BooLinks.loadBacklinks(blBox, 'analytics_matrix', state.studentIds[0] + ':' + (courseKey || 'all') + ':' + tnum);
      }
    } catch (e) {
      bodyEl.innerHTML = '<div class="a360-empty"><i class="ph ph-wifi-slash"></i><span>Не удалось загрузить детали</span>' +
        '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" style="margin-top:8px;" data-open-matrix-row="' + tnum + '" data-course-key="' + esc(courseKey || 'all') + '">Повторить</button></div>';
    }
  }

  function renderCheckpoints() {
    const box = document.getElementById('a360-checkpoints-grid');
    if (!box) return;
    const rows = data.checkpoints || [];
    if (!rows.length) {
      box.innerHTML = '<div class="a360-empty" style="grid-column:1/-1;"><i class="ph ph-flag-checkered"></i><span>Контрольных точек пока нет</span></div>';
      return;
    }
    box.innerHTML = rows.map((cp) => {
      const scoreLabel = (cp.score_value !== null && cp.max_score)
        ? (cp.score_value + ' / ' + cp.max_score + (cp.pct !== null ? ' (' + cp.pct + '%)' : ''))
        : (cp.grade_text || 'Без оценки');
      const linkChips = (cp.links || []).map((lk) => {
        if (lk.assignment_title) return '<span class="a360-chip"><i class="ph ph-file-text"></i>' + esc(lk.assignment_title) + '</span>';
        if (lk.task_number) return '<span class="a360-chip"><i class="ph ph-hash"></i>№' + lk.task_number + '</span>';
        return '';
      }).join('');
      return (
        '<div class="a360-cp-card">' +
        '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">' +
        '<div><div style="font-size:14px;font-weight:700;">' + esc(cp.title) + '</div>' +
        '<div class="a360-list-meta">' + esc(cp.student_name) + ' · ' + esc(cp.created_at) + '</div></div>' +
        (cp.has_gradebook ? '<span class="a360-badge a360-badge-info">В журнале</span>' : '') + '</div>' +
        '<div style="display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
        '<div class="a360-cp-score">' + esc(scoreLabel) + '</div>' +
        '<div class="a360-list-meta">' + (cp.predicted_score !== null ? ('Прогноз: ' + cp.predicted_score) : '') +
        (cp.target_score !== null ? (' · Цель: ' + cp.target_score) : '') + '</div></div>' +
        (cp.teacher_comment ? '<div style="font-size:12.5px;color:#334155;line-height:1.45;">' + esc(cp.teacher_comment) + '</div>' : '') +
        (linkChips ? '<div class="a360-chips">' + linkChips + '</div>' : '') +
        (cp.can_edit ? (
          '<div style="display:flex;gap:6px;justify-content:flex-end;margin-top:auto;">' +
          '<button type="button" class="a360-btn a360-btn-sm" data-edit-cp="' + cp.checkpoint_id + '"><i class="ph ph-pencil-simple"></i><span>Изменить</span></button>' +
          '<button type="button" class="a360-btn a360-btn-sm a360-btn-danger" data-del-cp="' + cp.checkpoint_id + '"><i class="ph ph-trash"></i></button></div>'
        ) : '') + '</div>'
      );
    }).join('');
  }

  function renderLessons() {
    document.querySelectorAll('[data-lessons-filter]').forEach((b) => b.classList.toggle('is-active', b.dataset.lessonsFilter === state.lessonsFilter));
    const tbody = document.getElementById('a360-lessons-tbody');
    if (!tbody) return;
    let rows = data.lesson_history || [];
    if (state.lessonsFilter === 'completed') rows = rows.filter((l) => l.status === 'completed');
    else if (state.lessonsFilter === 'cancelled') rows = rows.filter((l) => (l.status || '').includes('cancel') || l.status === 'missed');
    else if (state.lessonsFilter === 'rescheduled') rows = rows.filter((l) => l.is_rescheduled);
    else if (state.lessonsFilter === 'with_outcome') rows = rows.filter((l) => l.has_outcome);
    else if (state.lessonsFilter === 'no_outcome') rows = rows.filter((l) => !l.has_outcome && l.status === 'completed');

    const q = state.lessonsSearch.trim().toLowerCase();
    if (q) rows = rows.filter((l) => ((l.topic || '') + ' ' + (l.outcome_preview || '') + ' ' + (l.student_name || '')).toLowerCase().includes(q));

    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="a360-empty"><i class="ph ph-calendar-blank"></i><span>Уроков под выбранный фильтр не найдено</span></div></td></tr>';
      return;
    }
    const statusMap = {
      completed: ['Проведён', 'completed'],
      planned: ['Запланирован', 'planned'],
      in_progress: ['Идёт', 'info'],
      cancelled: ['Отменён', 'cancelled'],
      missed: ['Пропуск', 'missed'],
    };
    tbody.innerHTML = rows.map((l) => {
      const stMeta = statusMap[l.status] || [l.status, 'muted'];
      let reschHtml = '—';
      if (l.is_rescheduled) {
        const lastEv = (l.reschedule_events && l.reschedule_events[0]) || null;
        reschHtml = '<span class="a360-badge a360-badge-rescheduled">Перенесён ×' + l.reschedule_count + '</span>' +
          (lastEv ? ('<div class="a360-list-meta" style="margin-top:2px;">' + esc(lastEv.old_date) + ' → ' + esc(lastEv.new_date) + '</div>') : '');
      }
      const outcomeBadge = l.has_outcome
        ? '<span class="a360-badge a360-badge-strong">Есть итог</span>'
        : '<span class="a360-badge a360-badge-muted">Итог не заполнен</span>';
      return (
        '<tr class="is-clickable" data-open-lesson="' + l.lesson_id + '">' +
        '<td style="white-space:nowrap;"><strong>' + esc(l.date_formatted) + '</strong><div class="a360-list-meta">' + l.duration + ' мин</div></td>' +
        '<td>' + esc(l.student_name) + '</td>' +
        '<td><div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><strong>' + esc(l.topic) + '</strong>' + outcomeBadge + '</div>' +
        (l.outcome_preview ? '<div class="a360-outcome-preview">' + esc(l.outcome_preview) + '</div>' : '') + '</td>' +
        '<td><span class="a360-badge a360-badge-' + stMeta[1] + '">' + esc(stMeta[0]) + '</span></td>' +
        '<td>' + reschHtml + '</td>' +
        '<td>' + (l.classwork_total > 0 ? ('<span class="a360-cw-chip">' + esc(l.classwork_label) + '</span>') : '—') + '</td>' +
        '</tr>'
      );
    }).join('');
  }

  function renderLessonDrawerContent(lessonId) {
    const l = (data.lesson_history || []).find((x) => x.lesson_id === Number(lessonId));
    if (!l) return;
    state.activeLessonId = l.lesson_id;
    document.getElementById('a360-drawer-title').textContent = l.topic || 'Урок';
    document.getElementById('a360-drawer-sub').textContent = l.student_name + ' · ' + l.date_formatted + ' · ' + l.duration + ' мин';

    const od = l.outcome_detail || {};
    const body = document.getElementById('a360-drawer-body');
    const roomLink = document.getElementById('a360-drawer-room-link');
    if (roomLink) roomLink.href = l.room_url || ('/lesson/' + l.lesson_id + '/room');
    if (!body) return;

    const visFamily = '<span class="a360-vis-badge a360-vis-family"><i class="ph-bold ph-eye"></i>Видно ученику и родителю</span>';
    const visPrivate = '<span class="a360-vis-badge a360-vis-private"><i class="ph-bold ph-lock-simple"></i>Только вы</span>';

    const reschBlock = l.is_rescheduled ? (
      '<div class="a360-drawer-section"><h4><i class="ph-bold ph-arrows-clockwise"></i><span>История переносов (×' + l.reschedule_count + ')</span></h4>' +
      ((l.reschedule_events && l.reschedule_events.length)
        ? l.reschedule_events.map((ev) => '<div class="a360-list-meta">' + esc(ev.old_date) + ' → <strong>' + esc(ev.new_date) + '</strong> · ' + esc(ev.initiated_by_role) + (ev.reason ? (' · ' + esc(ev.reason)) : '') + '</div>').join('')
        : '<div class="a360-list-meta">Исторический перенос (флаг урока is_rescheduled).</div>') +
      '</div>'
    ) : '';

    const cwBlock = (l.classwork_items && l.classwork_items.length) ? (
      '<div class="a360-drawer-section"><h4><i class="ph-bold ph-chalkboard-teacher"></i><span>Разобрано на уроке (' + esc(l.classwork_label) + ')</span></h4>' +
      '<div class="a360-list-meta" style="margin-bottom:6px;">Совместный разбор с преподавателем — не влияет на % самостоятельных работ.</div>' +
      '<div class="a360-chips">' +
      l.classwork_items.map((it) => (
        '<span class="a360-badge a360-badge-lesson">' + (it.task_number ? ('№' + it.task_number) : ('task #' + it.task_id)) + '</span>'
      )).join('') +
      '</div></div>'
    ) : '';

    const currentRows = [];
    const oRow = (label, val, badge) =>
      '<div class="a360-outcome-row"><div class="a360-outcome-field"><span class="a360-outcome-lbl">' + esc(label) + '</span><div class="a360-outcome-val" data-boolinks-render data-boolinks-raw="' + esc(val) + '">' + (window.BooLinks ? window.BooLinks.renderHtml(val, state.boolinksMap) : esc(val)) + '</div></div>' + badge + '</div>';

    if (od.completed_text) currentRows.push(oRow('Освоено', od.completed_text, visFamily));
    if (od.repeat_text) currentRows.push(oRow('Повторить', od.repeat_text, visFamily));
    if (od.homework) currentRows.push(oRow('Домашнее задание', od.homework, visFamily));
    if (od.next_action) currentRows.push(oRow('Следующий шаг', od.next_action, visFamily));
    if (od.mastery_label || od.comprehension_score) {
      const mVal = [od.mastery_label, od.comprehension_score ? ('Понимание ' + od.comprehension_score + '/5') : ''].filter(Boolean).join(' · ');
      currentRows.push(oRow('Усвоение материала', mVal, visFamily));
    }
    if (od.homework_result_percent !== null && od.homework_result_percent !== undefined) {
      currentRows.push(oRow('Результат ДЗ на уроке', od.homework_result_percent + '%', visFamily));
    }
    if (od.review_summary_text) currentRows.push(oRow('Сводка', od.review_summary_text, visPrivate));
    if (od.private_note) currentRows.push(oRow('Личная заметка', od.private_note, visPrivate));
    if (od.lesson_notes) currentRows.push(oRow('Заметки урока', od.lesson_notes, visPrivate));
    if (od.homework_result_notes) currentRows.push(oRow('Проверка ДЗ', od.homework_result_notes, visPrivate));
    if (od.family_comments && od.family_comments.length) {
      od.family_comments.forEach((fc) => currentRows.push(oRow('Комментарий семье', fc.body, visFamily)));
    }

    const summaryBlock = '<div class="a360-drawer-section"><h4><i class="ph-bold ph-notebook"></i><span>Текущий итог урока</span></h4>' +
      (currentRows.length ? currentRows.join('') : '<div class="a360-list-meta">Итог урока ещё не заполнен — заполните единый формат ниже.</div>') + '</div>';

    const mCur = od.mastery || '';
    const csCur = od.comprehension_score || '';
    const masteryChips = [
      ['confident', 'Уверенно'],
      ['in_progress', 'В процессе'],
      ['needs_practice', 'Нужна практика'],
    ].map(([k, lbl]) =>
      '<button type="button" class="a360-choice-chip' + (mCur === k ? ' is-active' : '') + '" data-drw-mastery="' + k + '">' + lbl + '</button>'
    ).join('');
    const scoreChips = [1, 2, 3, 4, 5].map((n) =>
      '<button type="button" class="a360-choice-chip is-score' + (Number(csCur) === n ? ' is-active' : '') + '" data-drw-score="' + n + '">' + n + '</button>'
    ).join('');

    const editForm =
      '<div class="a360-drawer-section"><h4><i class="ph-bold ph-pencil-simple"></i><span>Единый итог урока</span></h4>' +
      '<div class="a360-list-meta" style="margin-bottom:9px;">Синхронно с окном завершения урока в комнате — без дублирования.</div>' +
      '<div style="display:flex;flex-direction:column;gap:10px;">' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;" for="drw-completed"><span>Освоено (через «;» или с новой строки)</span>' + visFamily + '</label>' +
      '<textarea id="drw-completed" class="a360-textarea" data-boolinks="1" style="min-height:56px;" placeholder="Правило произведения; задачи №8">' + esc(od.completed_text || '') + '</textarea></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;" for="drw-repeat"><span>Повторить</span>' + visFamily + '</label>' +
      '<textarea id="drw-repeat" class="a360-textarea" data-boolinks="1" style="min-height:50px;" placeholder="Условия с ограничениями; перестановки">' + esc(od.repeat_text || '') + '</textarea></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;" for="drw-homework"><span>Домашнее задание</span>' + visFamily + '</label>' +
      '<textarea id="drw-homework" class="a360-textarea" data-boolinks="1" style="min-height:50px;" placeholder="Решить вариант №5...">' + esc(od.homework || '') + '</textarea></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;" for="drw-next-action"><span>Следующий шаг / рекомендация</span>' + visFamily + '</label>' +
      '<input id="drw-next-action" class="a360-input" value="' + esc(od.next_action || '') + '" placeholder="Закрепить №8 в тренажёре и перейти к №11"></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;"><span>Степень усвоения</span>' + visFamily + '</label>' +
      '<input type="hidden" id="drw-mastery-val" value="' + esc(mCur) + '">' +
      '<div class="a360-chip-group">' + masteryChips + '</div></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;"><span>Понимание материала (1–5)</span>' + visFamily + '</label>' +
      '<input type="hidden" id="drw-score-val" value="' + esc(csCur) + '">' +
      '<div class="a360-chip-group">' + scoreChips + '</div></div>' +
      '<div class="a360-field"><label style="display:flex;justify-content:space-between;align-items:center;gap:6px;" for="drw-private-note"><span>Личная заметка преподавателя</span>' + visPrivate + '</label>' +
      '<textarea id="drw-private-note" class="a360-textarea" data-boolinks="1" style="min-height:56px;" placeholder="Рабочие наблюдения, которые видит только преподаватель...">' + esc(od.private_note || '') + '</textarea></div>' +
      '</div></div>';

    body.innerHTML = reschBlock + cwBlock + summaryBlock + editForm + '<div id="a360-lesson-backlinks"></div>';
    if (window.BooLinks) {
      window.BooLinks.setContext({ studentId: l.student_id || (state.studentIds.length === 1 ? state.studentIds[0] : null), lessonId: l.lesson_id });
      window.BooLinks.attachAll(body);
      window.BooLinks.hydrateContainers(body);
      window.BooLinks.loadBacklinks(document.getElementById('a360-lesson-backlinks'), 'lesson', String(l.lesson_id));
    }
  }

  async function saveLessonOutcome() {
    if (!state.activeLessonId) return;
    const payload = {
      completed: document.getElementById('drw-completed')?.value || '',
      repeat: document.getElementById('drw-repeat')?.value || '',
      homework: document.getElementById('drw-homework')?.value || '',
      next_action: document.getElementById('drw-next-action')?.value || '',
      mastery: document.getElementById('drw-mastery-val')?.value || '',
      comprehension_score: document.getElementById('drw-score-val')?.value || '',
      private_note: document.getElementById('drw-private-note')?.value || '',
    };
    try {
      const resp = await fetch('/api/teacher/analytics/lessons/' + state.activeLessonId + '/outcome', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось сохранить итог', 'error');
        return;
      }
      toast('Итог урока сохранён', 'success');
      await refreshData();
    } catch (e) {
      toast('Ошибка сети при сохранении итога', 'error');
    }
  }

  function renderDossier() {
    const privList = document.getElementById('a360-private-notes-list');
    const famList = document.getElementById('a360-family-comments-list');
    const feedList = document.getElementById('a360-lesson-notes-feed');
    const worksBody = document.getElementById('a360-works-tbody');

    if (privList) {
      const notes = data.private_notes || [];
      privList.innerHTML = notes.length
        ? notes.map((n) => {
          const isEditing = state.editingNoteId === String(n.id);
          const actions = n.can_edit ? (
            '<span class="a360-note-actions">' +
            '<button type="button" class="a360-note-icon-btn" data-edit-note="' + esc(n.id) + '" aria-label="Редактировать"><i class="ph ph-pencil-simple"></i></button>' +
            '<button type="button" class="a360-note-icon-btn is-danger" data-del-note="' + esc(n.id) + '" aria-label="Удалить"><i class="ph ph-trash"></i></button>' +
            '</span>'
          ) : '';
          const bodyHtml = isEditing
            ? ('<div class="a360-note-edit-box">' +
              '<textarea class="a360-textarea" data-boolinks="1" data-note-edit-input="' + esc(n.id) + '">' + esc(n.body) + '</textarea>' +
              '<div style="display:flex;gap:6px;justify-content:flex-end;">' +
              '<button type="button" class="a360-btn a360-btn-sm" data-cancel-note-edit="1">Отмена</button>' +
              '<button type="button" class="a360-btn a360-btn-sm a360-btn-primary" data-save-note-edit="' + esc(n.id) + '">Сохранить</button>' +
              '</div></div>')
            : ('<div style="white-space:pre-wrap;" data-boolinks-render data-boolinks-raw="' + esc(n.body) + '">' + (window.BooLinks ? window.BooLinks.renderHtml(n.body, state.boolinksMap) : esc(n.body)) + '</div>');
          return (
            '<div class="a360-note-item" data-note-card="' + esc(n.id) + '">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;" class="a360-list-meta">' +
            '<span><strong>' + esc(n.student_name) + '</strong> · ' + esc(n.updated_at) + '</span>' +
            '<span style="display:inline-flex;align-items:center;gap:4px;">' +
            '<span class="a360-badge a360-badge-muted">' + esc(n.source_label || 'Заметка') + '</span>' + actions + '</span></div>' +
            bodyHtml + '</div>'
          );
        }).join('')
        : '<div class="a360-empty"><i class="ph ph-lock-simple"></i><span>Личных заметок пока нет</span></div>';
    }

    if (famList) {
      const fcs = data.family_comments || [];
      famList.innerHTML = fcs.length
        ? fcs.map((c) => {
          const isEditing = state.editingFamilyCommentId === Number(c.id);
          const actions = c.can_edit ? (
            '<span class="a360-note-actions">' +
            '<button type="button" class="a360-note-icon-btn" data-edit-fam="' + c.id + '" aria-label="Редактировать"><i class="ph ph-pencil-simple"></i></button>' +
            '<button type="button" class="a360-note-icon-btn is-danger" data-del-fam="' + c.id + '" aria-label="Отозвать"><i class="ph ph-trash"></i></button>' +
            '</span>'
          ) : '';
          const bodyHtml = isEditing
            ? ('<div class="a360-note-edit-box">' +
              '<textarea class="a360-textarea" data-boolinks="1" data-fam-edit-input="' + c.id + '">' + esc(c.body) + '</textarea>' +
              '<div style="display:flex;gap:6px;justify-content:flex-end;">' +
              '<button type="button" class="a360-btn a360-btn-sm" data-cancel-fam-edit="1">Отмена</button>' +
              '<button type="button" class="a360-btn a360-btn-sm a360-btn-primary" data-save-fam-edit="' + c.id + '">Сохранить</button>' +
              '</div></div>')
            : ('<div style="white-space:pre-wrap;" data-boolinks-render data-boolinks-raw="' + esc(c.body) + '">' + (window.BooLinks ? window.BooLinks.renderHtml(c.body, state.boolinksMap) : esc(c.body)) + '</div>');
          return (
            '<div class="a360-note-item" data-fam-card="' + c.id + '">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;" class="a360-list-meta">' +
            '<span><strong>' + esc(c.author_name) + '</strong> · ' + esc(c.created_at) + '</span>' + actions + '</div>' +
            bodyHtml + '</div>'
          );
        }).join('')
        : '<div class="a360-empty"><i class="ph ph-chats"></i><span>Комментариев для семьи пока нет</span></div>';
    }

    if (feedList) {
      const feed = data.lesson_notes_feed || [];
      feedList.innerHTML = feed.length
        ? feed.map((f) => (
          '<div class="a360-note-item is-clickable" data-open-lesson="' + f.lesson_id + '">' +
          '<div style="display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap;" class="a360-list-meta">' +
          '<span><strong>' + esc(f.topic) + '</strong> · ' + esc(f.student_name) + ' · ' + esc(f.date_formatted) + '</span></div>' +
          (f.completed_text ? '<div style="font-size:12.5px;"><strong>Освоено:</strong> ' + esc(f.completed_text) + '</div>' : '') +
          (f.repeat_text ? '<div style="font-size:12.5px;"><strong>Повторить:</strong> ' + esc(f.repeat_text) + '</div>' : '') +
          (f.homework ? '<div style="font-size:12.5px;color:#475569;"><strong>ДЗ:</strong> ' + esc(f.homework) + '</div>' : '') +
          (f.private_note ? '<div style="font-size:12.5px;color:#92400E;">' + esc(f.private_note) + '</div>' : '') +
          (f.lesson_notes ? '<div style="font-size:12.5px;color:#475569;">' + esc(f.lesson_notes) + '</div>' : '') +
          (f.hw_result_notes ? '<div style="font-size:12.5px;color:#475569;"><strong>Проверка ДЗ:</strong> ' + esc(f.hw_result_notes) + '</div>' : '') +
          '</div>'
        )).join('')
        : '<div class="a360-empty"><i class="ph ph-notebook"></i><span>Заполненных итогов уроков за выбранный период нет</span></div>';
    }

    const canWriteNote = state.studentIds.length >= 1;
    const privBtn = document.getElementById('a360-save-private-note-btn');
    const famBtn = document.getElementById('a360-save-family-note-btn');
    if (privBtn) privBtn.disabled = !canWriteNote;
    if (famBtn) famBtn.disabled = !canWriteNote;

    if (window.BooLinks) {
      window.BooLinks.setContext({ studentId: state.studentIds.length === 1 ? state.studentIds[0] : null, lessonId: null });
      const dossierPanel = document.querySelector('[data-tab-panel="dossier"]');
      if (dossierPanel) {
        window.BooLinks.attachAll(dossierPanel);
        window.BooLinks.hydrateContainers(dossierPanel);
      }
      const dossierBl = document.getElementById('a360-dossier-backlinks');
      if (dossierBl) {
        if (state.studentIds.length === 1) {
          window.BooLinks.loadBacklinks(dossierBl, 'student', String(state.studentIds[0]));
        } else {
          dossierBl.hidden = true;
        }
      }
    }

    if (worksBody) {
      const wr = data.works_registry || [];
      worksBody.innerHTML = wr.length
        ? wr.map((w) => (
          '<tr>' +
          '<td><strong>' + esc(w.title) + '</strong><div class="a360-list-meta">' + esc(w.student_name) + ' · ' + esc(w.date_label) + '</div></td>' +
          '<td><span class="a360-badge a360-badge-info">' + esc(w.work_type_label) + '</span></td>' +
          '<td><span class="a360-badge a360-badge-' + (w.status === 'GRADED' ? 'graded' : w.status === 'SUBMITTED' ? 'submitted' : 'muted') + '">' + esc(w.status) + '</span></td>' +
          '<td><strong>' + (w.percentage !== null ? (w.percentage + '%') : '—') + '</strong></td>' +
          '<td style="text-align:right;"><a class="a360-btn a360-btn-sm" href="' + esc(w.review_url) + '">Открыть</a></td></tr>'
        )).join('')
        : '<tr><td colspan="5"><div class="a360-empty"><i class="ph ph-files"></i><span>Работ за выбранный период нет</span></div></td></tr>';
    }
  }

  function renderAll() {
    renderFilterState();
    renderKpi();
    renderWorkTypes();
    renderChart();
    renderStudentsTable();
    renderDebtorsAndSide();
    renderMatrix();
    renderCheckpoints();
    renderLessons();
    renderDossier();
  }

  function switchTab(tab, skipUrlSync) {
    state.activeTab = VALID_TABS.includes(tab) ? tab : 'summary';
    document.querySelectorAll('[data-tab-btn]').forEach((b) => b.classList.toggle('is-active', b.dataset.tabBtn === state.activeTab));
    document.querySelectorAll('[data-tab-panel]').forEach((p) => p.classList.toggle('is-active', p.dataset.tabPanel === state.activeTab));
    if (!skipUrlSync) syncUrlState();
  }

  async function askConfirm(title, description, dangerLabel) {
    if (window.BooLive && typeof window.BooLive.confirm === 'function') {
      try {
        return await window.BooLive.confirm({
          title: title,
          message: description,
          confirmText: dangerLabel || 'Удалить',
          cancelText: 'Отмена',
          danger: true,
        });
      } catch (_) { /* fall back to local modal */ }
    }
    return new Promise((resolve) => {
      document.getElementById('a360-confirm-title').textContent = title;
      document.getElementById('a360-confirm-desc').textContent = description;
      document.getElementById('a360-confirm-yes').textContent = dangerLabel || 'Удалить';
      state.pendingConfirm = resolve;
      openOverlay('a360-confirm-modal');
    });
  }

  function openCheckpointModal(cp) {
    state.editingCheckpointId = cp ? cp.checkpoint_id : null;
    document.getElementById('a360-cp-modal-title').textContent = cp ? 'Редактировать контрольную точку' : 'Новая контрольная точка';
    const stSelect = document.getElementById('cp-student-id');
    const allSt = (data.catalog && data.catalog.students) || [];
    stSelect.innerHTML = allSt.map((s) => '<option value="' + s.student_id + '">' + esc(s.name) + '</option>').join('');
    stSelect.value = cp ? String(cp.student_id) : String(state.studentIds[0] || (allSt[0] ? allSt[0].student_id : ''));
    stSelect.disabled = Boolean(cp);
    const cSelect = document.getElementById('cp-course-id');
    cSelect.innerHTML = '<option value="">Без курса</option>' + ((data.catalog.courses || []).map((c) => '<option value="' + c.id + '">' + esc(c.title) + '</option>').join(''));
    cSelect.value = cp && cp.course_id ? String(cp.course_id) : '';
    const asgSelect = document.getElementById('cp-assignments');
    asgSelect.innerHTML = (data.catalog.assignments || []).map((a) => '<option value="' + a.assignment_id + '">' + esc(a.title) + ' (' + esc(a.work_type_label) + ')</option>').join('');
    document.getElementById('cp-title').value = cp ? (cp.title || '') : '';
    document.getElementById('cp-date').value = cp ? (cp.created_date_iso || '') : new Date().toISOString().slice(0, 10);
    document.getElementById('cp-score').value = cp && cp.score_value !== null ? cp.score_value : '';
    document.getElementById('cp-max-score').value = cp && cp.max_score !== null ? cp.max_score : '';
    document.getElementById('cp-grade').value = cp ? (cp.grade_text || '') : '';
    document.getElementById('cp-predicted').value = cp && cp.predicted_score !== null ? cp.predicted_score : '';
    document.getElementById('cp-target').value = cp && cp.target_score !== null ? cp.target_score : '';
    document.getElementById('cp-task-numbers').value = cp ? (cp.links || []).filter((l) => l.task_number).map((l) => l.task_number).join(', ') : '';
    document.getElementById('cp-comment').value = cp ? (cp.teacher_comment || '') : '';
    document.getElementById('cp-sync-gb').checked = true;
    document.getElementById('cp-links-wrap').style.display = cp ? 'none' : 'grid';
    openOverlay('a360-cp-modal');
  }

  async function saveCheckpoint() {
    const payload = {
      student_id: Number(document.getElementById('cp-student-id').value),
      course_id: document.getElementById('cp-course-id').value || null,
      title: document.getElementById('cp-title').value.trim() || 'Контрольная точка',
      date: document.getElementById('cp-date').value,
      score_value: document.getElementById('cp-score').value,
      max_score: document.getElementById('cp-max-score').value,
      grade_text: document.getElementById('cp-grade').value.trim(),
      predicted_score: document.getElementById('cp-predicted').value,
      target_score: document.getElementById('cp-target').value,
      teacher_comment: document.getElementById('cp-comment').value.trim(),
      sync_gradebook: document.getElementById('cp-sync-gb').checked,
      task_numbers: document.getElementById('cp-task-numbers').value,
      assignment_ids: Array.from(document.getElementById('cp-assignments').selectedOptions).map((o) => Number(o.value)),
    };
    const isEdit = Boolean(state.editingCheckpointId);
    try {
      const resp = await fetch(isEdit ? '/api/teacher/analytics/checkpoints/' + state.editingCheckpointId : '/api/teacher/analytics/checkpoints', {
        method: isEdit ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) return toast(json.error || 'Не удалось сохранить точку', 'error');
      closeOverlay('a360-cp-modal');
      toast(isEdit ? 'Контрольная точка обновлена' : 'Контрольная точка создана', 'success');
      await refreshData();
    } catch (e) { toast('Ошибка сети', 'error'); }
  }

  async function confirmDeleteCheckpoint() {
    if (typeof state.pendingConfirm === 'function') {
      const fn = state.pendingConfirm;
      state.pendingConfirm = null;
      closeOverlay('a360-confirm-modal');
      fn(true);
      return;
    }
  }

  async function openParentReport() {
    if (!state.studentIds.length) return toast('Выберите хотя бы одного ученика', 'error');
    const qs = new URLSearchParams({ student_ids: state.studentIds.join(','), period: state.period, work_type: state.workType });
    if (state.period === 'custom') {
      if (state.dateFrom) qs.set('date_from', state.dateFrom);
      if (state.dateTo) qs.set('date_to', state.dateTo);
    }
    try {
      const resp = await fetch('/api/teacher/analytics/parent-report?' + qs.toString(), { credentials: 'same-origin' });
      const json = await resp.json();
      if (!resp.ok || !json.success) return toast(json.error || 'Не удалось сформировать отчёт', 'error');
      state.lastParentReport = json.report;
      document.getElementById('a360-report-title').textContent = json.report.title;
      document.getElementById('a360-report-text').textContent = json.report.telegram_text;
      document.getElementById('a360-report-csv').href = '/api/teacher/analytics/parent-report?' + qs.toString() + '&format=csv';
      openOverlay('a360-report-modal');
    } catch (e) { toast('Ошибка сети', 'error'); }
  }

  async function sendReminder(studentId, name) {
    try {
      const resp = await fetch('/api/teacher/students/' + studentId + '/remind', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({}),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) return toast(json.error || json.message || 'Не удалось отправить', 'error');
      toast('Напоминание отправлено: ' + name, 'success');
    } catch (e) { toast('Ошибка сети', 'error'); }
  }

  async function saveNote(kind) {
    const sid = state.studentIds[0];
    if (!sid) return toast('Выберите ученика', 'error');
    const ta = document.getElementById(kind === 'private' ? 'a360-private-note-input' : 'a360-family-note-input');
    const body = (ta ? ta.value : '').trim();
    if (!body) return toast('Введите текст заметки', 'error');
    try {
      const resp = await fetch(kind === 'private' ? '/api/teacher/analytics/notes/private' : '/api/teacher/analytics/notes/family', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ student_id: sid, body }),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) return toast(json.error || 'Не удалось сохранить', 'error');
      if (ta) ta.value = '';
      toast(kind === 'private' ? 'Личная заметка сохранена' : 'Комментарий семье отправлен', 'success');
      await refreshData();
    } catch (e) { toast('Ошибка сети', 'error'); }
  }

  // Event delegation
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.a360-dd')) {
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
    }
    if (!e.target.closest('.a360-help')) {
      document.querySelectorAll('.a360-help.is-open').forEach((h) => h.classList.remove('is-open'));
    }
    const helpBtn = e.target.closest('.a360-help-btn');
    if (helpBtn) {
      e.stopPropagation();
      helpBtn.closest('.a360-help').classList.toggle('is-open');
      return;
    }

    const ddTrigger = e.target.closest('[data-dd-trigger]');
    if (ddTrigger) {
      const dd = ddTrigger.closest('.a360-dd');
      const wasOpen = dd.classList.contains('is-open');
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      if (!wasOpen) dd.classList.add('is-open');
      return;
    }

    const modeBtn = e.target.closest('[data-mode-btn]');
    if (modeBtn) {
      state.mode = modeBtn.dataset.modeBtn;
      if (state.mode === 'group' && !state.groupId && data.catalog.groups.length) state.groupId = data.catalog.groups[0].group_id;
      refreshData();
      return;
    }

    const grpBtn = e.target.closest('[data-select-group]');
    if (grpBtn) {
      state.groupId = Number(grpBtn.dataset.selectGroup);
      state.mode = 'group';
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      refreshData();
      return;
    }

    const stToggle = e.target.closest('[data-toggle-student]');
    if (stToggle) {
      const sid = Number(stToggle.dataset.toggleStudent);
      const idx = state.studentIds.indexOf(sid);
      if (idx >= 0) state.studentIds.splice(idx, 1);
      else state.studentIds.push(sid);
      renderStudentDropdown();
      return;
    }

    const periodOpt = e.target.closest('[data-period-opt]');
    if (periodOpt) {
      state.period = periodOpt.dataset.periodOpt;
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      if (state.period !== 'custom') refreshData();
      else renderFilterState();
      return;
    }

    const wtOpt = e.target.closest('[data-wt-opt]');
    if (wtOpt) {
      state.workType = wtOpt.dataset.wtOpt;
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      refreshData();
      return;
    }

    const courseOpt = e.target.closest('[data-course-opt]');
    if (courseOpt) {
      state.courseKey = courseOpt.dataset.courseOpt;
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      refreshData();
      return;
    }

    const mdOpen = e.target.closest('[data-open-matrix-row]');
    if (mdOpen) {
      e.stopPropagation();
      openMatrixDrilldown(Number(mdOpen.dataset.openMatrixRow), mdOpen.dataset.courseKey || 'all');
      return;
    }

    const cancelHint = e.target.closest('#kpi-cancelled-alltime-hint');
    if (cancelHint) {
      e.stopPropagation();
      state.period = 'all';
      state.lessonsFilter = 'cancelled';
      switchTab('lessons');
      refreshData();
      return;
    }

    const tabBtn = e.target.closest('[data-tab-btn]');
    if (tabBtn) { switchTab(tabBtn.dataset.tabBtn); return; }

    const kpiJump = e.target.closest('[data-kpi-jump]');
    if (kpiJump && !e.target.closest('.a360-help') && !e.target.closest('#kpi-cancelled-alltime-hint')) {
      const target = kpiJump.dataset.kpiJump;
      if (target === 'matrix-problem') { state.matrixFilter = 'problem'; renderMatrix(); switchTab('matrix'); }
      else if (target === 'lessons') switchTab('lessons');
      return;
    }

    const mFilter = e.target.closest('[data-matrix-filter]');
    if (mFilter) { state.matrixFilter = mFilter.dataset.matrixFilter; renderMatrix(); syncUrlState(); return; }

    const lFilter = e.target.closest('[data-lessons-filter]');
    if (lFilter) { state.lessonsFilter = lFilter.dataset.lessonsFilter; renderLessons(); syncUrlState(); return; }

    const mChip = e.target.closest('[data-drw-mastery]');
    if (mChip) {
      const hidden = document.getElementById('drw-mastery-val');
      const val = mChip.dataset.drwMastery;
      if (hidden) hidden.value = hidden.value === val ? '' : val;
      mChip.closest('.a360-chip-group')?.querySelectorAll('[data-drw-mastery]').forEach((b) => {
        b.classList.toggle('is-active', hidden && hidden.value === b.dataset.drwMastery);
      });
      return;
    }

    const sChip = e.target.closest('[data-drw-score]');
    if (sChip) {
      const hidden = document.getElementById('drw-score-val');
      const val = sChip.dataset.drwScore;
      if (hidden) hidden.value = hidden.value === val ? '' : val;
      sChip.closest('.a360-chip-group')?.querySelectorAll('[data-drw-score]').forEach((b) => {
        b.classList.toggle('is-active', hidden && hidden.value === b.dataset.drwScore);
      });
      return;
    }

    const editNoteBtn = e.target.closest('[data-edit-note]');
    if (editNoteBtn) { state.editingNoteId = editNoteBtn.dataset.editNote; renderDossier(); return; }
    if (e.target.closest('[data-cancel-note-edit]')) { state.editingNoteId = null; renderDossier(); return; }
    const saveNoteEditBtn = e.target.closest('[data-save-note-edit]');
    if (saveNoteEditBtn) {
      const nid = saveNoteEditBtn.dataset.saveNoteEdit;
      const val = (document.querySelector('[data-note-edit-input="' + nid + '"]')?.value || '').trim();
      if (!val) { toast('Введите текст заметки', 'error'); return; }
      fetch('/api/teacher/analytics/notes/private/' + encodeURIComponent(nid), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ body: val }),
      }).then((r) => r.json().then((j) => ({ ok: r.ok, j }))).then(({ ok, j }) => {
        if (!ok || !j.success) return toast(j.error || 'Не удалось обновить заметку', 'error');
        state.editingNoteId = null;
        toast('Заметка обновлена', 'success');
        refreshData();
      }).catch(() => toast('Ошибка сети', 'error'));
      return;
    }
    const delNoteBtn = e.target.closest('[data-del-note]');
    if (delNoteBtn) {
      const nid = delNoteBtn.dataset.delNote;
      askConfirm('Удалить заметку?', 'Личная заметка будет удалена из досье ученика.', 'Удалить').then((ok) => {
        if (!ok) return;
        fetch('/api/teacher/analytics/notes/private/' + encodeURIComponent(nid), {
          method: 'DELETE',
          headers: { 'X-CSRFToken': csrfToken() },
          credentials: 'same-origin',
        }).then((r) => r.json().then((j) => ({ ok: r.ok, j }))).then(({ ok: rok, j }) => {
          if (!rok || !j.success) return toast(j.error || 'Не удалось удалить заметку', 'error');
          toast('Заметка удалена', 'success');
          refreshData();
        }).catch(() => toast('Ошибка сети', 'error'));
      });
      return;
    }

    const editFamBtn = e.target.closest('[data-edit-fam]');
    if (editFamBtn) { state.editingFamilyCommentId = Number(editFamBtn.dataset.editFam); renderDossier(); return; }
    if (e.target.closest('[data-cancel-fam-edit]')) { state.editingFamilyCommentId = null; renderDossier(); return; }
    const saveFamEditBtn = e.target.closest('[data-save-fam-edit]');
    if (saveFamEditBtn) {
      const fid = Number(saveFamEditBtn.dataset.saveFamEdit);
      const val = (document.querySelector('[data-fam-edit-input="' + fid + '"]')?.value || '').trim();
      if (!val) { toast('Введите текст комментария', 'error'); return; }
      fetch('/api/teacher/analytics/notes/family/' + fid, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ body: val }),
      }).then((r) => r.json().then((j) => ({ ok: r.ok, j }))).then(({ ok, j }) => {
        if (!ok || !j.success) return toast(j.error || 'Не удалось обновить комментарий', 'error');
        state.editingFamilyCommentId = null;
        toast('Комментарий обновлён', 'success');
        refreshData();
      }).catch(() => toast('Ошибка сети', 'error'));
      return;
    }
    const delFamBtn = e.target.closest('[data-del-fam]');
    if (delFamBtn) {
      const fid = Number(delFamBtn.dataset.delFam);
      askConfirm('Отозвать комментарий семье?', 'Родитель больше не увидит этот комментарий.', 'Отозвать').then((ok) => {
        if (!ok) return;
        fetch('/api/teacher/analytics/notes/family/' + fid, {
          method: 'DELETE',
          headers: { 'X-CSRFToken': csrfToken() },
          credentials: 'same-origin',
        }).then((r) => r.json().then((j) => ({ ok: r.ok, j }))).then(({ ok: rok, j }) => {
          if (!rok || !j.success) return toast(j.error || 'Не удалось отозвать комментарий', 'error');
          toast('Комментарий отозван', 'success');
          refreshData();
        }).catch(() => toast('Ошибка сети', 'error'));
      });
      return;
    }

    const openLesson = e.target.closest('[data-open-lesson]');
    if (openLesson) {
      renderLessonDrawerContent(Number(openLesson.dataset.openLesson));
      openOverlay('a360-lesson-drawer');
      return;
    }

    const saveManBtn = e.target.closest('[data-save-manual-num]');
    if (saveManBtn) {
      const tid = Number(saveManBtn.dataset.saveManualNum);
      const wrap = saveManBtn.closest('[data-manual-num-wrap]');
      const sel = wrap ? wrap.querySelector('[data-manual-num-select]') : null;
      if (tid && sel) saveManualTaskNumber(tid, sel.value, saveManBtn);
      return;
    }

    const focusSt = e.target.closest('[data-focus-student]');
    if (focusSt) {
      state.mode = 'custom';
      state.studentIds = [Number(focusSt.dataset.focusStudent)];
      refreshData();
      return;
    }

    const remindBtn = e.target.closest('[data-remind-student]');
    if (remindBtn) { sendReminder(Number(remindBtn.dataset.remindStudent), remindBtn.dataset.remindName || 'Ученик'); return; }

    const editCp = e.target.closest('[data-edit-cp]');
    if (editCp) {
      const cp = (data.checkpoints || []).find((x) => x.checkpoint_id === Number(editCp.dataset.editCp));
      if (cp) openCheckpointModal(cp);
      return;
    }

    const delCp = e.target.closest('[data-del-cp]');
    if (delCp) {
      const cpId = Number(delCp.dataset.delCp);
      askConfirm('Удалить контрольную точку?', 'Связанная запись в журнале оценок также будет удалена.', 'Удалить').then((ok) => {
        if (!ok) return;
        fetch('/api/teacher/analytics/checkpoints/' + cpId, {
          method: 'DELETE',
          headers: { 'X-CSRFToken': csrfToken() },
          credentials: 'same-origin',
        }).then((r) => r.json().then((j) => ({ ok: r.ok, j }))).then(({ ok: rok, j }) => {
          if (!rok || !j.success) return toast(j.error || 'Не удалось удалить', 'error');
          toast('Контрольная точка удалена', 'success');
          refreshData();
        }).catch(() => toast('Ошибка сети', 'error'));
      });
      return;
    }

    const closeBtn = e.target.closest('[data-close-overlay]');
    if (closeBtn) {
      if (closeBtn.dataset.closeOverlay === 'a360-confirm-modal' && typeof state.pendingConfirm === 'function') {
        const fn = state.pendingConfirm; state.pendingConfirm = null; fn(false);
      }
      closeOverlay(closeBtn.dataset.closeOverlay);
      return;
    }

    // Click directly on backdrop closes overlay
    if (e.target.classList && (e.target.classList.contains('a360-modal-backdrop') || e.target.classList.contains('a360-drawer-backdrop'))) {
      closeOverlay(e.target.id);
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      closeAllOverlays();
    }
  });

  document.getElementById('a360-student-search')?.addEventListener('input', (e) => { state.studentSearch = e.target.value || ''; renderStudentDropdown(); });
  document.getElementById('a360-lessons-search')?.addEventListener('input', (e) => { state.lessonsSearch = e.target.value || ''; renderLessons(); });
  document.getElementById('a360-student-apply')?.addEventListener('click', () => {
    document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
    state.mode = 'custom';
    refreshData();
  });
  document.getElementById('a360-student-clear')?.addEventListener('click', () => { state.studentIds = []; renderStudentDropdown(); });
  document.getElementById('a360-apply-dates')?.addEventListener('click', () => {
    state.dateFrom = document.getElementById('a360-date-from').value;
    state.dateTo = document.getElementById('a360-date-to').value;
    refreshData();
  });
  document.getElementById('a360-parent-report-btn')?.addEventListener('click', openParentReport);
  document.getElementById('a360-new-cp-btn')?.addEventListener('click', () => openCheckpointModal(null));
  document.getElementById('a360-new-cp-btn-tab')?.addEventListener('click', () => openCheckpointModal(null));
  document.getElementById('a360-cp-save')?.addEventListener('click', saveCheckpoint);
  document.getElementById('a360-confirm-yes')?.addEventListener('click', confirmDeleteCheckpoint);
  document.getElementById('a360-drawer-save')?.addEventListener('click', saveLessonOutcome);
  document.getElementById('a360-save-private-note-btn')?.addEventListener('click', () => saveNote('private'));
  document.getElementById('a360-save-family-note-btn')?.addEventListener('click', () => saveNote('family'));
  document.getElementById('a360-copy-report-btn')?.addEventListener('click', async () => {
    if (!state.lastParentReport) return;
    try {
      await navigator.clipboard.writeText(state.lastParentReport.telegram_text || '');
      toast('Отчёт скопирован для Telegram', 'success');
    } catch (e) { toast('Не удалось скопировать автоматически', 'error'); }
  });

  renderAll();
  switchTab(state.activeTab, true);
  syncUrlState();
  const deepMatrix = urlInit.get('open_matrix');
  if (deepMatrix && deepMatrix.includes(':')) {
    const parts = deepMatrix.split(':');
    const tn = Number(parts.pop());
    const ck = parts.join(':');
    if (!Number.isNaN(tn) && tn >= 0) openMatrixDrilldown(tn, ck || 'all');
  }
  const deepLesson = urlInit.get('open_lesson');
  if (deepLesson && /^\d+$/.test(deepLesson)) {
    renderLessonDrawerContent(Number(deepLesson));
    openOverlay('a360-lesson-drawer');
  }
})();
