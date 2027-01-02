/* BooStudy Analytics Center 360° (v3.50.0) — async client controller */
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

  const state = {
    mode: data.mode || 'all',
    groupId: data.selected_group_id || null,
    studentIds: Array.isArray(data.selected_student_ids) ? data.selected_student_ids.slice() : [],
    period: data.period || '30d',
    dateFrom: data.date_from || '',
    dateTo: data.date_to || '',
    workType: data.work_type || 'all',
    activeTab: 'summary',
    studentSearch: '',
    editingCheckpointId: null,
    pendingDeleteCheckpointId: null,
    lastParentReport: null,
  };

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

  function avatarHtml(avatarUrl, initials, name) {
    const safeInit = esc(initials || 'У');
    if (avatarUrl) {
      return (
        '<img class="a360-avatar" src="' + esc(avatarUrl) + '" alt="' + esc(name || 'Ученик') + '" ' +
        'onerror="this.replaceWith(Object.assign(document.createElement(\'span\'),{className:\'a360-avatar-fallback\',textContent:\'' + safeInit.replace(/'/g, '') + '\'}))">'
      );
    }
    return '<span class="a360-avatar-fallback" aria-hidden="true">' + safeInit + '</span>';
  }

  function buildQueryParams() {
    const p = new URLSearchParams();
    p.set('mode', state.mode);
    if (state.mode === 'group' && state.groupId) {
      p.set('group_id', String(state.groupId));
    }
    if (state.mode === 'custom' && state.studentIds.length > 0) {
      p.set('student_ids', state.studentIds.join(','));
    }
    p.set('period', state.period);
    if (state.period === 'custom') {
      if (state.dateFrom) p.set('date_from', state.dateFrom);
      if (state.dateTo) p.set('date_to', state.dateTo);
    }
    p.set('work_type', state.workType);
    return p;
  }

  async function refreshData() {
    if (!shell) return;
    shell.classList.add('is-loading');
    try {
      const qs = buildQueryParams().toString();
      const resp = await fetch('/api/teacher/analytics/360?' + qs, {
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
      renderAll();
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
    document.querySelectorAll('[data-period-btn]').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.periodBtn === state.period);
    });
    document.querySelectorAll('[data-wt-btn]').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.wtBtn === state.workType);
    });

    const groupDd = document.getElementById('a360-group-dd');
    const studentDd = document.getElementById('a360-student-dd');
    if (groupDd) groupDd.style.display = state.mode === 'group' ? 'inline-block' : 'none';
    if (studentDd) studentDd.style.display = state.mode === 'custom' ? 'inline-block' : 'none';

    const customRange = document.getElementById('a360-custom-range');
    if (customRange) customRange.style.display = state.period === 'custom' ? 'inline-flex' : 'none';

    const reportBtn = document.getElementById('a360-parent-report-btn');
    if (reportBtn) {
      reportBtn.disabled = state.studentIds.length === 0;
    }

    const subtitleEl = document.getElementById('a360-subtitle');
    if (subtitleEl) {
      if (data.is_single_student && data.single_student) {
        subtitleEl.textContent = 'Режим 360° досье: ' + data.single_student.name +
          (data.single_student.target_score ? ' · цель ' + data.single_student.target_score : '');
      } else if (state.mode === 'group' && state.groupId) {
        const g = (data.catalog.groups || []).find((x) => x.group_id === Number(state.groupId));
        subtitleEl.textContent = g ? ('Группа: ' + g.title + ' · ' + state.studentIds.length + ' акт. уч.') : 'Выборка по группе';
      } else if (state.mode === 'custom') {
        subtitleEl.textContent = 'Произвольная выборка: ' + state.studentIds.length + ' ученик(ов)';
      } else {
        subtitleEl.textContent = 'Все активные ученики: ' + (data.kpi.selected_students_count || 0);
      }
    }

    renderGroupDropdown();
    renderStudentDropdown();
  }

  function renderGroupDropdown() {
    const label = document.getElementById('a360-group-dd-label');
    const list = document.getElementById('a360-group-dd-list');
    const groups = (data.catalog && data.catalog.groups) || [];
    const current = groups.find((g) => g.group_id === Number(state.groupId));
    if (label) {
      label.textContent = current ? current.title : (groups.length ? 'Выберите группу' : 'Нет активных групп');
    }
    if (!list) return;
    if (!groups.length) {
      list.innerHTML = '<div class="a360-empty" style="padding:14px;">Нет групп с активными учениками</div>';
      return;
    }
    list.innerHTML = groups.map((g) => {
      const sel = g.group_id === Number(state.groupId);
      return (
        '<button type="button" class="a360-dd-option' + (sel ? ' is-selected' : '') + '" data-select-group="' + g.group_id + '">' +
        '<span>' + esc(g.title) + '</span>' +
        '<span class="a360-dd-option-meta">' + g.students_count + ' уч.</span>' +
        '</button>'
      );
    }).join('');
  }

  function renderStudentDropdown() {
    const label = document.getElementById('a360-student-dd-label');
    const list = document.getElementById('a360-student-dd-list');
    const allSt = (data.catalog && data.catalog.students) || [];
    const selSet = new Set(state.studentIds.map(Number));

    if (label) {
      if (selSet.size === 0) {
        label.textContent = 'Выберите учеников';
      } else if (selSet.size === 1) {
        const one = allSt.find((s) => selSet.has(s.student_id));
        label.textContent = one ? one.name : '1 ученик';
      } else {
        label.textContent = 'Выбрано: ' + selSet.size + ' уч.';
      }
    }
    if (!list) return;
    const q = state.studentSearch.trim().toLowerCase();
    const filtered = allSt.filter((s) => !q || (s.name || '').toLowerCase().includes(q));
    if (!filtered.length) {
      list.innerHTML = '<div class="a360-empty" style="padding:14px;">Никого не найдено</div>';
      return;
    }
    list.innerHTML = filtered.map((s) => {
      const sel = selSet.has(s.student_id);
      return (
        '<button type="button" class="a360-dd-option' + (sel ? ' is-selected' : '') + '" data-toggle-student="' + s.student_id + '">' +
        '<span style="display:flex;align-items:center;gap:8px;min-width:0;">' +
        avatarHtml(s.avatar_url, s.initials, s.name) +
        '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + esc(s.name) + '</span>' +
        '</span>' +
        (sel ? '<i class="ph-bold ph-check"></i>' : '') +
        '</button>'
      );
    }).join('');
  }

  function renderKpi() {
    const k = data.kpi || {};
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('kpi-attendance', (k.attendance_pct ?? 0) + '%');
    set('kpi-lessons-meta', 'Проведено: ' + (k.lessons_completed || 0) + ' · Перенесено: ' + (k.lessons_rescheduled || 0) + ' · Отменено: ' + (k.lessons_cancelled || 0));
    set('kpi-avg-score', (k.avg_score ?? 0) + '%');
    set('kpi-students-meta', 'В выборке: ' + (k.selected_students_count || 0) + ' акт. уч.');
    set('kpi-hw-ontime', (k.hw_on_time_pct ?? 0) + '%');
    set('kpi-debtors-meta', (k.debtors_count || 0) > 0 ? ('Должников: ' + k.debtors_count) : 'Просрочек нет');
    set('kpi-problems', String(k.problem_topics_count || 0));
    set('kpi-resch-meta', 'Событий переноса: ' + (k.reschedule_events_total || 0));
  }

  function renderWorkTypes() {
    const box = document.getElementById('a360-worktypes-grid');
    if (!box) return;
    const colors = { classwork: '#0284C7', homework: '#4F46E5', test: '#7C3AED', exam: '#059669' };
    box.innerHTML = (data.work_types_summary || []).map((wt) => {
      const col = colors[wt.key] || '#4F46E5';
      const pct = wt.has_data ? wt.avg_pct : 0;
      return (
        '<div class="a360-wt-tile">' +
        '<div class="a360-wt-name">' + esc(wt.label_long) + '</div>' +
        '<div class="a360-wt-val">' + (wt.has_data ? (wt.avg_pct + '%') : '—') + '</div>' +
        '<div class="a360-wt-bar"><span style="width:' + Math.max(0, Math.min(100, pct)) + '%;background:' + col + ';"></span></div>' +
        '<div class="a360-wt-meta">Проверено: ' + wt.count_graded + ' / ' + wt.count_total + '</div>' +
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
    const W = 720, H = 220, padL = 36, padR = 20, padT = 18, padB = 30;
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

    const dots = coords.map((c) => {
      const isCp = c.p.kind === 'checkpoint';
      const fill = isCp ? '#7C3AED' : '#4F46E5';
      const r = isCp ? 5.5 : 4;
      return '<circle cx="' + c.x.toFixed(1) + '" cy="' + c.y.toFixed(1) + '" r="' + r + '" fill="' + fill + '" stroke="#FFFFFF" stroke-width="2">' +
        '<title>' + esc(c.p.full_date + ' · ' + c.p.title + ': ' + c.p.val + '%') + '</title></circle>';
    }).join('');

    box.innerHTML =
      '<svg class="a360-chart-svg" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" role="img" aria-label="Динамика результатов">' +
      '<defs><linearGradient id="a360Area" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="#4F46E5" stop-opacity="0.16"/>' +
      '<stop offset="100%" stop-color="#4F46E5" stop-opacity="0.0"/>' +
      '</linearGradient></defs>' +
      gridLines +
      (coords.length > 1 ? '<path d="' + areaPath + '" fill="url(#a360Area)"/>' : '') +
      (coords.length > 1 ? '<path d="' + linePath + '" fill="none" stroke="#4F46E5" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>' : '') +
      dots + labels + '</svg>';
  }

  function renderStudentsTable() {
    const tbody = document.getElementById('a360-students-tbody');
    if (!tbody) return;
    const rows = data.students_table || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="a360-empty"><i class="ph ph-users"></i><span>Нет активных учеников в текущей выборке</span></div></td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((s) => (
      '<tr class="is-clickable" data-focus-student="' + s.student_id + '" title="Открыть 360° досье ученика">' +
      '<td><div class="a360-list-person">' + avatarHtml(s.avatar_url, s.initials, s.name) +
      '<div><div class="a360-list-name">' + esc(s.name) + '</div><div class="a360-list-meta">' + esc(s.group_name) + '</div></div></div></td>' +
      '<td><strong>' + (s.avg_score !== null ? (s.avg_score + '%') : '—') + '</strong></td>' +
      '<td>' + s.graded_count + ' / ' + s.total_works + '</td>' +
      '<td>' + s.lessons_completed + (s.lessons_rescheduled ? (' <span class="a360-badge a360-badge-rescheduled">перен. ' + s.lessons_rescheduled + '</span>') : '') + '</td>' +
      '<td>' + (s.overdue_count > 0 ? '<span class="a360-badge a360-badge-overdue">' + s.overdue_count + '</span>' : '<span class="a360-badge a360-badge-strong">0</span>') + '</td>' +
      '<td style="text-align:right;"><button type="button" class="a360-btn a360-btn-sm" data-focus-student="' + s.student_id + '">Досье</button></td>' +
      '</tr>'
    )).join('');
  }

  function renderDebtors() {
    const box = document.getElementById('a360-debtors-list');
    if (!box) return;
    const rows = data.debtors || [];
    if (!rows.length) {
      box.innerHTML = '<div class="a360-empty"><i class="ph ph-check-circle"></i><span>Просроченных ДЗ нет</span></div>';
      return;
    }
    box.innerHTML = rows.map((d) => (
      '<div class="a360-list-item">' +
      '<div class="a360-list-person">' + avatarHtml(d.avatar_url, d.initials, d.name) +
      '<div><div class="a360-list-name">' + esc(d.name) + '</div><div class="a360-list-meta">' + esc(d.group_name) + ' · просрочено: ' + d.overdue_count + '</div></div></div>' +
      '<button type="button" class="a360-btn a360-btn-sm a360-btn-soft" data-remind-student="' + d.student_id + '" data-remind-name="' + esc(d.name) + '" title="Напомнить в Telegram">' +
      '<i class="ph-bold ph-paper-plane-tilt"></i><span>Напомнить</span></button>' +
      '</div>'
    )).join('');
  }

  function renderProblemPreview() {
    const box = document.getElementById('a360-problems-preview');
    if (!box) return;
    const rows = (data.problem_topics || []).slice(0, 6);
    if (!rows.length) {
      box.innerHTML = '<div class="a360-empty"><i class="ph ph-sparkle"></i><span>Критических пробелов не выявлено</span></div>';
      return;
    }
    box.innerHTML = rows.map((t) => (
      '<div class="a360-list-item">' +
      '<div><div class="a360-list-name">Задание ' + esc(t.label) + '</div><div class="a360-list-meta">Попыток: ' + t.total + ' · верно: ' + t.correct + '</div></div>' +
      '<span class="a360-badge ' + (t.pct < 50 ? 'a360-badge-gap' : 'a360-badge-working') + '">' + t.pct + '%</span>' +
      '</div>'
    )).join('');
  }

  function cellHtml(bt) {
    if (!bt || !bt.total) return '<span class="a360-cell-pct a360-cell-none">—</span>';
    const cls = bt.pct >= 75 ? 'a360-cell-strong' : bt.pct >= 50 ? 'a360-cell-working' : 'a360-cell-gap';
    return '<span class="a360-cell-pct ' + cls + '" title="' + bt.correct + '/' + bt.total + '">' + bt.pct + '%</span>';
  }

  function renderMatrix() {
    const tbody = document.getElementById('a360-matrix-tbody');
    if (!tbody) return;
    const rows = data.task_matrix || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="9"><div class="a360-empty"><i class="ph ph-grid-four"></i><span>Недостаточно решений для построения матрицы за выбранный период</span></div></td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => (
      '<tr>' +
      '<td><strong>' + esc(r.label) + '</strong></td>' +
      '<td>' + r.correct + ' / ' + r.total + '</td>' +
      '<td>' + cellHtml({ total: r.total, correct: r.correct, pct: Math.round(r.pct) }) + '</td>' +
      '<td>' + cellHtml(r.by_type.classwork) + '</td>' +
      '<td>' + cellHtml(r.by_type.homework) + '</td>' +
      '<td>' + cellHtml(r.by_type.test) + '</td>' +
      '<td>' + cellHtml(r.by_type.exam) + '</td>' +
      '<td><span class="a360-badge a360-badge-' + r.status + '">' + esc(r.status_label) + '</span></td>' +
      '<td style="white-space:nowrap;">' + esc(r.last_seen) + '</td>' +
      '<td style="text-align:right;"><a class="a360-btn a360-btn-sm" href="/assignments/create?task_number=' + r.task_number + '"><i class="ph-bold ph-plus"></i><span>Практика</span></a></td>' +
      '</tr>'
    )).join('');
  }

  function renderCheckpoints() {
    const box = document.getElementById('a360-checkpoints-grid');
    if (!box) return;
    const rows = data.checkpoints || [];
    if (!rows.length) {
      box.innerHTML = '<div class="a360-empty" style="grid-column:1/-1;"><i class="ph ph-flag-checkered"></i><span>Контрольных точек пока нет. Создайте первую точку, чтобы фиксировать прогресс и оценки.</span></div>';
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
        (cp.has_gradebook ? '<span class="a360-badge a360-badge-info">В журнале</span>' : '') +
        '</div>' +
        '<div style="display:flex;align-items:baseline;justify-content:space-between;gap:10px;flex-wrap:wrap;">' +
        '<div class="a360-cp-score">' + esc(scoreLabel) + '</div>' +
        '<div class="a360-list-meta">' +
        (cp.predicted_score !== null ? ('Прогноз: ' + cp.predicted_score) : '') +
        (cp.target_score !== null ? (' · Цель: ' + cp.target_score) : '') +
        '</div></div>' +
        (cp.teacher_comment ? '<div style="font-size:13px;color:#334155;line-height:1.45;">' + esc(cp.teacher_comment) + '</div>' : '') +
        (linkChips ? '<div class="a360-chips">' + linkChips + '</div>' : '') +
        (cp.can_edit ? (
          '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:auto;">' +
          '<button type="button" class="a360-btn a360-btn-sm" data-edit-cp="' + cp.checkpoint_id + '"><i class="ph ph-pencil-simple"></i><span>Изменить</span></button>' +
          '<button type="button" class="a360-btn a360-btn-sm a360-btn-danger" data-del-cp="' + cp.checkpoint_id + '"><i class="ph ph-trash"></i></button>' +
          '</div>'
        ) : '') +
        '</div>'
      );
    }).join('');
  }

  function renderLessons() {
    const tbody = document.getElementById('a360-lessons-tbody');
    if (!tbody) return;
    const rows = data.lesson_history || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="a360-empty"><i class="ph ph-calendar-blank"></i><span>Уроков за выбранный период не найдено</span></div></td></tr>';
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
          (lastEv ? ('<div class="a360-list-meta" style="margin-top:3px;">' + esc(lastEv.old_date) + ' → ' + esc(lastEv.new_date) + '</div>') : '');
      }
      const cw = l.classwork_total > 0 ? (l.classwork_correct + '/' + l.classwork_done + ' (из ' + l.classwork_total + ')') : '—';
      return (
        '<tr>' +
        '<td style="white-space:nowrap;"><strong>' + esc(l.date_formatted) + '</strong><div class="a360-list-meta">' + l.duration + ' мин</div></td>' +
        '<td>' + esc(l.student_name) + '</td>' +
        '<td>' + esc(l.topic) + (l.outcome_summary ? '<div class="a360-list-meta">' + esc(l.outcome_summary) + '</div>' : '') + '</td>' +
        '<td><span class="a360-badge a360-badge-' + stMeta[1] + '">' + esc(stMeta[0]) + '</span></td>' +
        '<td>' + reschHtml + '</td>' +
        '<td>' + esc(cw) + '</td>' +
        '</tr>'
      );
    }).join('');
  }

  function renderDossier() {
    const privList = document.getElementById('a360-private-notes-list');
    const famList = document.getElementById('a360-family-comments-list');
    const worksBody = document.getElementById('a360-works-tbody');

    if (privList) {
      const notes = data.private_notes || [];
      privList.innerHTML = notes.length
        ? notes.map((n) => (
          '<div class="a360-note-item">' +
          '<div class="a360-list-meta"><strong>' + esc(n.student_name) + '</strong> · ' + esc(n.updated_at) + '</div>' +
          '<div>' + esc(n.body) + '</div></div>'
        )).join('')
        : '<div class="a360-empty"><i class="ph ph-lock-simple"></i><span>Личных заметок пока нет</span></div>';
    }

    if (famList) {
      const fcs = data.family_comments || [];
      famList.innerHTML = fcs.length
        ? fcs.map((c) => (
          '<div class="a360-note-item">' +
          '<div class="a360-list-meta"><strong>' + esc(c.author_name) + '</strong> · ' + esc(c.created_at) + '</div>' +
          '<div>' + esc(c.body) + '</div></div>'
        )).join('')
        : '<div class="a360-empty"><i class="ph ph-chats"></i><span>Публичных комментариев для семьи пока нет</span></div>';
    }

    const noteStudentHint = document.getElementById('a360-note-student-hint');
    const canWriteNote = state.studentIds.length >= 1;
    const privBtn = document.getElementById('a360-save-private-note-btn');
    const famBtn = document.getElementById('a360-save-family-note-btn');
    if (privBtn) privBtn.disabled = !canWriteNote;
    if (famBtn) famBtn.disabled = !canWriteNote;
    if (noteStudentHint) {
      noteStudentHint.textContent = data.is_single_student && data.single_student
        ? ('Ученик: ' + data.single_student.name)
        : (canWriteNote ? 'Сохраняется к первому ученику выборки (выберите 1 ученика для точности)' : 'Выберите ученика');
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
          '<td style="text-align:right;"><a class="a360-btn a360-btn-sm" href="' + esc(w.review_url) + '">Открыть</a></td>' +
          '</tr>'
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
    renderDebtors();
    renderProblemPreview();
    renderMatrix();
    renderCheckpoints();
    renderLessons();
    renderDossier();
  }

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('[data-tab-btn]').forEach((b) => {
      b.classList.toggle('is-active', b.dataset.tabBtn === tab);
    });
    document.querySelectorAll('[data-tab-panel]').forEach((p) => {
      p.classList.toggle('is-active', p.dataset.tabPanel === tab);
    });
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add('is-open');
  }
  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove('is-open');
  }

  function openCheckpointModal(cp) {
    state.editingCheckpointId = cp ? cp.checkpoint_id : null;
    const titleEl = document.getElementById('a360-cp-modal-title');
    if (titleEl) titleEl.textContent = cp ? 'Редактировать контрольную точку' : 'Новая контрольная точка';

    const stSelect = document.getElementById('cp-student-id');
    const allSt = (data.catalog && data.catalog.students) || [];
    if (stSelect) {
      stSelect.innerHTML = allSt.map((s) => '<option value="' + s.student_id + '">' + esc(s.name) + '</option>').join('');
      stSelect.value = cp ? String(cp.student_id) : String(state.studentIds[0] || (allSt[0] ? allSt[0].student_id : ''));
      stSelect.disabled = Boolean(cp);
    }

    const cSelect = document.getElementById('cp-course-id');
    const courses = (data.catalog && data.catalog.courses) || [];
    if (cSelect) {
      cSelect.innerHTML = '<option value="">Без курса</option>' +
        courses.map((c) => '<option value="' + c.id + '">' + esc(c.title) + '</option>').join('');
      cSelect.value = cp && cp.course_id ? String(cp.course_id) : '';
    }

    const asgSelect = document.getElementById('cp-assignments');
    const asgs = (data.catalog && data.catalog.assignments) || [];
    if (asgSelect) {
      asgSelect.innerHTML = asgs.map((a) => '<option value="' + a.assignment_id + '">' + esc(a.title) + ' (' + esc(a.work_type_label) + ')</option>').join('');
    }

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

    openModal('a360-cp-modal');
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
    const url = isEdit
      ? '/api/teacher/analytics/checkpoints/' + state.editingCheckpointId
      : '/api/teacher/analytics/checkpoints';
    try {
      const resp = await fetch(url, {
        method: isEdit ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось сохранить точку', 'error');
        return;
      }
      closeModal('a360-cp-modal');
      toast(isEdit ? 'Контрольная точка обновлена' : 'Контрольная точка создана', 'success');
      await refreshData();
    } catch (e) {
      toast('Ошибка сети при сохранении точки', 'error');
    }
  }

  async function confirmDeleteCheckpoint() {
    const id = state.pendingDeleteCheckpointId;
    if (!id) return;
    try {
      const resp = await fetch('/api/teacher/analytics/checkpoints/' + id, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось удалить точку', 'error');
        return;
      }
      closeModal('a360-confirm-modal');
      state.pendingDeleteCheckpointId = null;
      toast('Контрольная точка удалена', 'success');
      await refreshData();
    } catch (e) {
      toast('Ошибка сети при удалении', 'error');
    }
  }

  async function openParentReport() {
    if (!state.studentIds.length) {
      toast('Выберите хотя бы одного ученика', 'error');
      return;
    }
    const qs = new URLSearchParams({
      student_ids: state.studentIds.join(','),
      period: state.period,
      work_type: state.workType,
    });
    if (state.period === 'custom') {
      if (state.dateFrom) qs.set('date_from', state.dateFrom);
      if (state.dateTo) qs.set('date_to', state.dateTo);
    }
    try {
      const resp = await fetch('/api/teacher/analytics/parent-report?' + qs.toString(), {
        credentials: 'same-origin',
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось сформировать отчёт', 'error');
        return;
      }
      state.lastParentReport = json.report;
      document.getElementById('a360-report-title').textContent = json.report.title;
      document.getElementById('a360-report-text').textContent = json.report.telegram_text;
      document.getElementById('a360-report-csv').href = '/api/teacher/analytics/parent-report?' + qs.toString() + '&format=csv';
      openModal('a360-report-modal');
    } catch (e) {
      toast('Ошибка сети при генерации отчёта', 'error');
    }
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
      if (!resp.ok || !json.success) {
        toast(json.error || json.message || 'Не удалось отправить напоминание', 'error');
        return;
      }
      toast('Напоминание отправлено: ' + name, 'success');
    } catch (e) {
      toast('Ошибка сети при отправке напоминания', 'error');
    }
  }

  async function saveNote(kind) {
    const sid = state.studentIds[0];
    if (!sid) {
      toast('Выберите ученика', 'error');
      return;
    }
    const taId = kind === 'private' ? 'a360-private-note-input' : 'a360-family-note-input';
    const ta = document.getElementById(taId);
    const body = (ta ? ta.value : '').trim();
    if (!body) {
      toast('Введите текст заметки', 'error');
      return;
    }
    const url = kind === 'private'
      ? '/api/teacher/analytics/notes/private'
      : '/api/teacher/analytics/notes/family';
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ student_id: sid, body }),
      });
      const json = await resp.json();
      if (!resp.ok || !json.success) {
        toast(json.error || 'Не удалось сохранить', 'error');
        return;
      }
      if (ta) ta.value = '';
      toast(kind === 'private' ? 'Личная заметка сохранена' : 'Комментарий для семьи добавлен', 'success');
      await refreshData();
    } catch (e) {
      toast('Ошибка сети', 'error');
    }
  }

  // Event delegation
  document.addEventListener('click', (e) => {
    const closeDd = !e.target.closest('.a360-dd');
    if (closeDd) {
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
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
      const m = modeBtn.dataset.modeBtn;
      state.mode = m;
      if (m === 'group' && !state.groupId && data.catalog.groups.length) {
        state.groupId = data.catalog.groups[0].group_id;
      }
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

    const periodBtn = e.target.closest('[data-period-btn]');
    if (periodBtn) {
      state.period = periodBtn.dataset.periodBtn;
      if (state.period !== 'custom') refreshData();
      else renderFilterState();
      return;
    }

    const wtBtn = e.target.closest('[data-wt-btn]');
    if (wtBtn) {
      state.workType = wtBtn.dataset.wtBtn;
      refreshData();
      return;
    }

    const tabBtn = e.target.closest('[data-tab-btn]');
    if (tabBtn) {
      switchTab(tabBtn.dataset.tabBtn);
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
    if (remindBtn) {
      sendReminder(Number(remindBtn.dataset.remindStudent), remindBtn.dataset.remindName || 'Ученик');
      return;
    }

    const editCp = e.target.closest('[data-edit-cp]');
    if (editCp) {
      const cid = Number(editCp.dataset.editCp);
      const cp = (data.checkpoints || []).find((x) => x.checkpoint_id === cid);
      if (cp) openCheckpointModal(cp);
      return;
    }

    const delCp = e.target.closest('[data-del-cp]');
    if (delCp) {
      state.pendingDeleteCheckpointId = Number(delCp.dataset.delCp);
      openModal('a360-confirm-modal');
      return;
    }

    const closeModalBtn = e.target.closest('[data-close-modal]');
    if (closeModalBtn) {
      closeModal(closeModalBtn.dataset.closeModal);
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
      document.querySelectorAll('.a360-modal-backdrop.is-open').forEach((m) => m.classList.remove('is-open'));
    }
  });

  document.getElementById('a360-student-search')?.addEventListener('input', (e) => {
    state.studentSearch = e.target.value || '';
    renderStudentDropdown();
  });
  document.getElementById('a360-student-apply')?.addEventListener('click', () => {
    document.querySelectorAll('.a360-dd.is-open').forEach((d) => d.classList.remove('is-open'));
    state.mode = 'custom';
    refreshData();
  });
  document.getElementById('a360-student-clear')?.addEventListener('click', () => {
    state.studentIds = [];
    renderStudentDropdown();
  });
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
  document.getElementById('a360-save-private-note-btn')?.addEventListener('click', () => saveNote('private'));
  document.getElementById('a360-save-family-note-btn')?.addEventListener('click', () => saveNote('family'));
  document.getElementById('a360-copy-report-btn')?.addEventListener('click', async () => {
    if (!state.lastParentReport) return;
    try {
      await navigator.clipboard.writeText(state.lastParentReport.telegram_text || '');
      toast('Отчёт скопирован для Telegram', 'success');
    } catch (e) {
      toast('Не удалось скопировать автоматически', 'error');
    }
  });

  renderAll();
})();
