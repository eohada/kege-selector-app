(function () {
  'use strict';

  const root = document.getElementById('teacher-timespace');
  if (!root) return;

  const PAGE_DATA = (() => {
    try { return JSON.parse(document.getElementById('ttp-schedule-data')?.textContent || '{}'); }
    catch (_) { return {}; }
  })();

  const CSRF = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
  const RU_MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
  const RU_MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
  const RU_WD_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const RU_WD_FULL = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'];
  const STUDENT_PALETTE = ['#6354dd', '#0284c7', '#169464', '#d07a12', '#d0456c', '#7c3aed', '#0d9488', '#e11d48'];
  const COLOR_TOKENS = [
    { id: 'blue', label: 'Небесный', hex: '#0284c7' },
    { id: 'violet', label: 'Индиго', hex: '#6354dd' },
    { id: 'emerald', label: 'Изумруд', hex: '#169464' },
    { id: 'amber', label: 'Янтарь', hex: '#d07a12' },
    { id: 'rose', label: 'Розовый', hex: '#d0456c' },
  ];
  const COLOR_HEX_MAP = {
    personal: '#0284c7', blue: '#0284c7', cobalt: '#3b6ce8',
    lesson: '#6354dd', violet: '#6354dd', plum: '#9d4edd',
    study: '#169464', emerald: '#169464', mint: '#279b58', teal: '#129a83',
    deadline: '#d07a12', amber: '#d07a12',
    reminder: '#d0456c', rose: '#d0456c', slate: '#5c677d',
  };
  function resolveColorHex(tok, fallback = '#0284c7') {
    const s = String(tok || '').trim();
    if (!s) return fallback;
    if (s.startsWith('#')) return s;
    return COLOR_HEX_MAP[s.toLowerCase()] || fallback;
  }

  // Quota-safe & SecurityError-safe account-scoped Storage (Phase VI §4)
  const ACCOUNT_NS = String(PAGE_DATA.viewer_id || PAGE_DATA.current_user_id || root.dataset.userId || 'anon');
  const memStorage = Object.create(null);
  function storageKey(k) { return `${k}::u${ACCOUNT_NS}`; }
  function safeStorageGet(k, fallback = null) {
    try {
      const v = window.localStorage.getItem(storageKey(k));
      if (v !== null) return v;
      return window.localStorage.getItem(k) ?? fallback;
    } catch (_) {
      return Object.prototype.hasOwnProperty.call(memStorage, k) ? memStorage[k] : fallback;
    }
  }
  function safeStorageSet(k, v) {
    const str = String(v);
    memStorage[k] = str;
    try {
      window.localStorage.setItem(storageKey(k), str);
      return true;
    } catch (_) {
      try {
        for (const legacy of ['ttp_recent_students', 'ttp_view_desktop', 'ttp_view_mobile', 'ttp_zoom', 'ttp_hours_range', 'ttp_layers', 'ttp_hidden_cals', 'ttp_dock_w', 'ttp_color_mode', 'ttp_avail_style']) {
          window.localStorage.removeItem(legacy);
        }
        window.localStorage.setItem(storageKey(k), str);
        return true;
      } catch (__) {
        return false;
      }
    }
  }
  function safeStorageJsonGet(k, fallback) {
    try {
      const raw = safeStorageGet(k, null);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }
  function safeStorageJsonSet(k, obj) {
    return safeStorageSet(k, JSON.stringify(obj));
  }

  // =========================================================================
  // 1. STATE, TIME ENGINE & SAFE PREFERENCES
  // =========================================================================
  const isMobileInit = window.innerWidth <= 768;
  const isCompactInit = window.innerWidth <= 1240;
  const savedPin = safeStorageGet('ttp_inspector_pinned') === '1';

  const urlParams = new URLSearchParams(window.location.search);
  const urlView = urlParams.get('view');
  const urlDate = urlParams.get('date');
  const validViews = new Set(['week', 'day', 'focus', 'month', 'agenda']);
  const savedLayers = {
    lessons: true, homework: true, availability: true, exceptions: true, personal: true, reminders: true,
    ...(safeStorageJsonGet('ttp_layers', {}) || {}),
  };
  const savedHiddenCals = new Set((safeStorageJsonGet('ttp_hidden_cals', []) || []).map(Number));

  const state = {
    view: (urlView && validViews.has(urlView)) ? urlView : (isMobileInit ? (safeStorageGet('ttp_view_mobile') || 'day') : (safeStorageGet('ttp_view_desktop') || PAGE_DATA.view_mode || 'week')),
    focusedDate: (urlDate && /^\d{4}-\d{2}-\d{2}$/.test(urlDate)) ? urlDate : (PAGE_DATA.focused_date || PAGE_DATA.today_iso || new Date().toISOString().slice(0, 10)),
    todayIso: PAGE_DATA.today_iso || new Date().toISOString().slice(0, 10),
    timezone: (window.BooTimezone && window.BooTimezone.getViewerTz()) || PAGE_DATA.timezone || 'Europe/Moscow',
    dockTab: 'layers',
    dockOpen: window.innerWidth > 1200,
    dockWidth: Math.max(230, Math.min(340, Number(safeStorageGet('ttp_dock_w') || 272))),
    inspectorPinned: !isCompactInit || savedPin,
    inspectorOpen: !isCompactInit && !isMobileInit,
    selectedItem: null,
    creatorScope: 'mine',
    colorMode: safeStorageGet('ttp_color_mode') || 'status',
    availStyle: safeStorageGet('ttp_avail_style') || 'quiet',
    zoomPx: Number(safeStorageGet('ttp_zoom') || 64),
    hoursRange: safeStorageGet('ttp_hours_range_v2') || 'full',
    miniCalMonth: ((urlDate && /^\d{4}-\d{2}-\d{2}$/.test(urlDate)) ? urlDate : (PAGE_DATA.focused_date || PAGE_DATA.today_iso || new Date().toISOString().slice(0, 10))).slice(0, 7),
    monthHeatmap: false,
    layers: savedLayers,
    showCancelled: safeStorageGet('ttp_show_cancelled') !== 'false',
    hiddenCalendarIds: savedHiddenCals,
    filters: { studentId: null, studentContextMode: 'only_student', compareIds: new Set(), search: '', status: '', recurringOnly: false, agendaPage: 1, agendaKind: 'all', subject: '' },
    hoveredStudentId: null,
    // Planning Mode (Workflow 3)
    planningMode: false,
    planningDrafts: new Map(), // lessonId -> { lesson, origStartIso, origEndIso, nextStartIso, nextEndIso, scope, status, error }
    planningUndo: [],
    planningRedo: [],
    planningApplying: false,
    // Find a Time Grid Highlights (Workflow 4)
    findHighlights: [],
    findMeta: null,
    remindersList: [],
    // Server + Merged State & Load Status (Defects 5.5 - 5.7)
    fetchSeq: 0,
    dataTruncated: false,
    loadErrors: { calendar: null, personalCalendars: null, tasks: null, notifications: null },
    lessons: Array.isArray(PAGE_DATA.lessons) ? PAGE_DATA.lessons : [],
    lessonMetaCache: new Map((PAGE_DATA.lessons || []).map((l) => [Number(l.lesson_id), l])),
    calendarItems: [],
    calendars: [],
    tasks: [],
    inboxFilter: 'inbox',
    notifications: [],
    students: Array.isArray(PAGE_DATA.accessible_students) ? PAGE_DATA.accessible_students : [],
    myStudents: Array.isArray(PAGE_DATA.accessible_students) ? PAGE_DATA.accessible_students : [],
    allStudents: Array.isArray(PAGE_DATA.all_accessible_students) ? PAGE_DATA.all_accessible_students : (Array.isArray(PAGE_DATA.accessible_students) ? PAGE_DATA.accessible_students : []),
    adminTeachers: Array.isArray(PAGE_DATA.admin_teachers) ? PAGE_DATA.admin_teachers : [],
    homework: Array.isArray(PAGE_DATA.teacher_homework_items) ? PAGE_DATA.teacher_homework_items : [],
    allHomework: Array.isArray(PAGE_DATA.teacher_homework_items) ? PAGE_DATA.teacher_homework_items : [],
    attention: Array.isArray(PAGE_DATA.attention_items) ? PAGE_DATA.attention_items : [],
    allAttention: Array.isArray(PAGE_DATA.attention_items) ? PAGE_DATA.attention_items : [],
    series: Array.isArray(PAGE_DATA.recurring_series) ? PAGE_DATA.recurring_series : [],
    availability: Array.isArray(PAGE_DATA.availability_intervals) ? PAGE_DATA.availability_intervals : [],
    myAvailability: Array.isArray(PAGE_DATA.availability_intervals) ? PAGE_DATA.availability_intervals : [],
    exceptions: Array.isArray(PAGE_DATA.availability_exceptions) ? PAGE_DATA.availability_exceptions : [],
    myExceptions: Array.isArray(PAGE_DATA.availability_exceptions) ? PAGE_DATA.availability_exceptions : [],
    studentSearch: '',
    studentChip: 'all',
    recentStudentIds: (() => { const v = safeStorageJsonGet('ttp_recent_students', []); return Array.isArray(v) ? v.slice(0, 5) : []; })(),
    lastDuration: Number(safeStorageGet('ttp_last_duration') || 60),
    lastCalendarId: Number(safeStorageGet('ttp_last_cal_id') || 0) || null,
    analyticsTab: 'days',
    reminderCluster: null,
    scrollAnchor: (() => {
      const wsKey = `ttp_ws_ctx_${PAGE_DATA.user_id || 'u'}_${PAGE_DATA.role || 't'}`;
      const savedCtx = safeStorageJsonGet(wsKey, null);
      const hasMin = savedCtx && typeof savedCtx.gridTopMinute === 'number' && Number.isFinite(savedCtx.gridTopMinute);
      return {
        initialized: Boolean(hasMin),
        policy: 'preserve',
        gridTopMinute: hasMin ? savedCtx.gridTopMinute : null,
        gridScrollPx: null,
        startHr: null,
        zoomPx: null,
        dockPanes: {},
        inspectorTop: 0,
        agendaTop: 0,
        daySideTop: 0,
        focusSel: null,
      };
    })(),
    remindersEnabled: root.dataset.reminders === 'true',
    personalEnabled: root.dataset.personal === 'true',
    isImpersonating: root.dataset.impersonating === 'true' || Boolean(window.__QA_META__ && window.__QA_META__.is_impersonating),
    role: root.dataset.role || 'tutor',
    isAdmin: root.dataset.isAdmin === 'true',
    canTeach: root.dataset.canTeach === 'true' || ['tutor', 'teacher', 'creator', 'admin', 'chief_admin'].includes((root.dataset.role || '').toLowerCase()),
    userId: Number(root.dataset.userId || 0),
  };

  function inspectedTeacherId() {
    if (!state.isAdmin) return state.userId;
    if (state.creatorScope === 'mine') return state.userId;
    if (state.creatorScope.startsWith('teacher:')) return Number(state.creatorScope.split(':')[1]) || null;
    return null;
  }

  function syncCreatorScopeData() {
    if (!state.isAdmin) return;
    if (state.creatorScope === 'mine') {
      state.students = state.myStudents;
      state.homework = state.allHomework.filter((h) => !h.teacher_id || Number(h.teacher_id) === state.userId);
      state.attention = state.allAttention.filter((a) => !a.teacher_id || Number(a.teacher_id) === state.userId);
    } else if (state.creatorScope === 'all') {
      state.students = state.allStudents;
      state.homework = state.allHomework;
      state.attention = state.allAttention;
    } else if (state.creatorScope.startsWith('teacher:')) {
      const tid = Number(state.creatorScope.split(':')[1]);
      state.students = state.allStudents.filter((s) =>
        (Array.isArray(s.tutor_ids) && s.tutor_ids.includes(tid)) ||
        state.lessons.some((l) => Number(l.teacher_id) === tid && Number(l.student_id) === Number(s.student_id))
      );
      state.homework = state.allHomework.filter((h) => Number(h.teacher_id) === tid);
      state.attention = state.allAttention.filter((a) => Number(a.teacher_id) === tid);
    }
  }
  syncCreatorScopeData();

  async function setCreatorScope(nextScope) {
    state.creatorScope = nextScope || 'mine';
    state.filters.studentId = null;
    state.filters.compareIds.clear();
    state.selectedItem = null;
    state.findHighlights = [];
    state.findMeta = null;
    syncCreatorScopeData();
    updateCreatorLabel();
    await refreshAllData();
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
  }
  function pad2(n) { return String(n).padStart(2, '0'); }
  function parseIsoDate(iso) { const [y, m, d] = String(iso).split('-').map(Number); return new Date(Date.UTC(y, (m || 1) - 1, d || 1, 12, 0, 0)); }
  function formatIsoDate(dt) { return `${dt.getUTCFullYear()}-${pad2(dt.getUTCMonth() + 1)}-${pad2(dt.getUTCDate())}`; }
  function addDays(iso, delta) { const dt = parseIsoDate(iso); dt.setUTCDate(dt.getUTCDate() + delta); return formatIsoDate(dt); }
  function weekdayIndex(iso) { return (parseIsoDate(iso).getUTCDay() + 6) % 7; }
  function weekStartOf(iso) { return addDays(iso, -weekdayIndex(iso)); }
  function parseFlexibleHm(raw) {
    const s = String(raw || '').trim().replace(/[.\s,;/-]+/g, ':');
    let h = NaN, m = NaN;
    if (/^\d{3,4}$/.test(s)) {
      const padded = s.padStart(4, '0');
      h = Number(padded.slice(0, 2));
      m = Number(padded.slice(2, 4));
    } else {
      const match = s.match(/^(\d{1,2}):(\d{1,2})$/);
      if (match) {
        h = Number(match[1]);
        m = Number(match[2]);
      } else if (/^\d{1,2}$/.test(s)) {
        h = Number(s);
        m = 0;
      }
    }
    if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || h > 23 || m < 0 || m > 59) return null;
    return { h, m, mins: h * 60 + m, text: `${pad2(h)}:${pad2(m)}` };
  }
  function minutesFromHm(hm) { const [h, m] = String(hm || '00:00').split(':').map(Number); return (h || 0) * 60 + (m || 0); }
  function hmFromMinutes(mins) { const clamped = Math.max(0, Math.min(23 * 60 + 59, Math.round(mins))); return `${pad2(Math.floor(clamped / 60))}:${pad2(clamped % 60)}`; }

  function tzParts(instant, timeZone) {
    const d = instant instanceof Date ? instant : new Date(instant);
    if (isNaN(d.getTime())) return null;
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat('en-CA', {
        timeZone: timeZone || state.timezone,
        year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
      }).formatToParts(d).map((p) => [p.type, p.value])
    );
    return { date: `${parts.year}-${parts.month}-${parts.day}`, time: `${parts.hour}:${parts.minute}`, hour: Number(parts.hour), minute: Number(parts.minute) };
  }

  // Defect 5.4: Strict BooTimezone contract with NO fallback appending 'Z' to local time
  function localToUtcIso(dateIso, timeHm, tzName, fold = null) {
    if (!window.BooTimezone || typeof window.BooTimezone.localToUtcIso !== 'function') {
      throw new Error('Временной контракт BooTimezone недоступен. Обновите страницу.');
    }
    const iso = window.BooTimezone.localToUtcIso(dateIso, timeHm, tzName || state.timezone, fold);
    if (!iso) {
      throw new Error('Указанное местное время некорректно или попадает на DST-разрыв.');
    }
    return iso;
  }

  // Defect 5.1: Midnight/Week/Month/DST-safe shifting using real instant + local calendar arithmetic
  function shiftIsoInstant(startIso, durationMin, shiftDays = 0, shiftMinutes = 0) {
    const origMs = Date.parse(startIso);
    if (isNaN(origMs)) throw new Error('Некорректный UTC-момент занятия');
    let baseUtcIso = startIso;
    if (shiftDays !== 0) {
      const p = tzParts(new Date(origMs), state.timezone);
      const targetLocalDate = addDays(p.date, shiftDays);
      baseUtcIso = localToUtcIso(targetLocalDate, p.time, state.timezone);
    }
    const nextStartMs = Date.parse(baseUtcIso) + shiftMinutes * 60000;
    const nextEndMs = nextStartMs + Math.max(15, Number(durationMin || 60)) * 60000;
    return {
      startIso: new Date(nextStartMs).toISOString().replace('.000Z', 'Z'),
      endIso: new Date(nextEndMs).toISOString().replace('.000Z', 'Z'),
    };
  }

  function pluralLessons(n) {
    const abs = Math.abs(n) % 100, last = abs % 10;
    if (abs >= 11 && abs <= 19) return `${n} занятий`;
    if (last === 1) return `${n} занятие`;
    if (last >= 2 && last <= 4) return `${n} занятия`;
    return `${n} занятий`;
  }

  function statusLabel(s) {
    return { planned: 'Запланирован', in_progress: 'Идёт сейчас', completed: 'Проведён', cancelled: 'Отменён' }[s] || s || 'Запланирован';
  }
  const TZ_CITY_LABELS = {
    'Europe/Kaliningrad': 'Калининград',
    'Europe/Moscow': 'Москва',
    'Europe/Samara': 'Самара',
    'Asia/Yekaterinburg': 'Екатеринбург',
    'Asia/Omsk': 'Омск',
    'Asia/Novosibirsk': 'Новосибирск',
    'Asia/Krasnoyarsk': 'Красноярск',
    'Asia/Irkutsk': 'Иркутск',
    'Asia/Yakutsk': 'Якутск',
    'Asia/Vladivostok': 'Владивосток',
    'Asia/Magadan': 'Магадан',
    'Asia/Kamchatka': 'Камчатка',
    'Asia/Tbilisi': 'Тбилиси',
    'Asia/Yerevan': 'Ереван',
    'Asia/Baku': 'Баку',
    'Asia/Almaty': 'Алматы',
    'Asia/Tashkent': 'Ташкент',
    'Europe/Minsk': 'Минск',
    'Europe/Kiev': 'Киев',
    'Europe/Kyiv': 'Киев',
    'Europe/London': 'Лондон',
    'Europe/Berlin': 'Берлин',
    'Asia/Dubai': 'Дубай',
    UTC: 'UTC',
  };
  function formatTzHuman(iana) {
    const z = iana || 'Europe/Moscow';
    const city = TZ_CITY_LABELS[z] || z.split('/').pop().replace(/_/g, ' ');
    let off = '';
    try {
      const part = new Intl.DateTimeFormat('en-US', { timeZone: z, timeZoneName: 'shortOffset' }).formatToParts(new Date()).find((p) => p.type === 'timeZoneName')?.value || '';
      if (part) off = part.replace('GMT', 'UTC');
    } catch (_) {}
    if (z === 'UTC') return 'UTC';
    return off ? `${city} (${off})` : city;
  }
  function shiftMonthIso(iso, deltaMonths) {
    const dt = parseIsoDate(iso);
    const y = dt.getUTCFullYear(), m = dt.getUTCMonth(), d = dt.getUTCDate();
    const targetMonthStart = new Date(Date.UTC(y, m + deltaMonths, 1, 12));
    const maxDay = new Date(Date.UTC(targetMonthStart.getUTCFullYear(), targetMonthStart.getUTCMonth() + 1, 0, 12)).getUTCDate();
    targetMonthStart.setUTCDate(Math.min(d, maxDay));
    return formatIsoDate(targetMonthStart);
  }
  function formatRuDateHuman(iso) {
    const dt = parseIsoDate(iso);
    return `${dt.getUTCDate()} ${RU_MONTHS_GEN[dt.getUTCMonth()]}`;
  }
  function formatRuDateShort(iso) {
    const dt = parseIsoDate(iso);
    return `${dt.getUTCDate()}.${pad2(dt.getUTCMonth() + 1)}`;
  }
  function checkSlotAvailability(dateIso, timeHm, durMin) {
    const exc = state.exceptions.find((e) => e.exception_date === dateIso);
    if (exc) {
      if (exc.exception_type === 'unavailable') return { ok: false, reason: `Исключение / отпуск (${exc.reason || 'выходной'})` };
      if (exc.start_time && exc.end_time) {
        const s = minutesFromHm(timeHm), e = s + Number(durMin || 60);
        if (s < minutesFromHm(exc.start_time) || e > minutesFromHm(exc.end_time)) {
          return { ok: false, reason: `Вне особых часов дня (${exc.start_time}–${exc.end_time})` };
        }
        return { ok: true };
      }
    }
    if (!state.availability || !state.availability.length) return { ok: true };
    const wd = weekdayIndex(dateIso);
    const wins = state.availability.filter((a) => Number(a.weekday) === wd);
    if (!wins.length) return { ok: false, reason: `${RU_WD_FULL[wd]} — нерабочий день по графику` };
    const s = minutesFromHm(timeHm), e = s + Number(durMin || 60);
    const fits = wins.some((w) => s >= minutesFromHm(w.start_time) && e <= minutesFromHm(w.end_time));
    return fits ? { ok: true } : { ok: false, reason: `Время ${timeHm} вне рабочего графика (${wins.map((w) => `${w.start_time}–${w.end_time}`).join(', ')})` };
  }

  function studentColor(studentId) { return STUDENT_PALETTE[Math.abs(Number(studentId || 0)) % STUDENT_PALETTE.length]; }
  function initialsOf(name) { const p = String(name || 'У').trim().split(/\s+/); return ((p[0]?.[0] || '') + (p[1]?.[0] || '')).toUpperCase() || 'У'; }
  function studentSubjectOptionsOf(st) {
    if (!st) return [];
    if (Array.isArray(st.subject_options) && st.subject_options.length) {
      return st.subject_options.map((o) => ({
        key: String(o.key || o.subject || ''),
        subject: String(o.subject || '').trim(),
        label: String(o.label || o.subject || '').trim(),
        exam_course_id: o.exam_course_id != null ? Number(o.exam_course_id) : null,
        lessons_remaining: o.lessons_remaining != null ? Number(o.lessons_remaining) : null,
        is_unlimited: Boolean(o.is_unlimited),
        balance_label: o.balance_label || null,
      })).filter((o) => o.subject);
    }
    const arr = Array.isArray(st.subjects) ? st.subjects : (st.subject ? [st.subject] : []);
    return [...new Set(arr.map((s) => String(s || '').trim()).filter(Boolean))].map((s) => ({
      key: s,
      subject: s,
      label: s,
      exam_course_id: null,
      lessons_remaining: null,
      is_unlimited: false,
      balance_label: null,
    }));
  }
  function studentSubjectsOf(st) {
    return [...new Set(studentSubjectOptionsOf(st).map((o) => o.subject))];
  }
  function primarySubject(st) { return studentSubjectsOf(st)[0] || 'Информатика'; }
  function resolveDirectionPick(st, pick = {}) {
    const opts = studentSubjectOptionsOf(st);
    if (!opts.length) return null;
    if (pick.course_key) {
      const byKey = opts.find((o) => o.key === String(pick.course_key));
      if (byKey) return byKey;
    }
    if (pick.exam_course_id) {
      const byCid = opts.find((o) => o.exam_course_id && Number(o.exam_course_id) === Number(pick.exam_course_id));
      if (byCid) return byCid;
    }
    if (pick.subject) {
      const norm = String(pick.subject).trim().toLowerCase().replace(/ё/g, 'е');
      const bySubj = opts.find((o) => o.subject.toLowerCase().replace(/ё/g, 'е') === norm || o.label.toLowerCase().replace(/ё/g, 'е') === norm);
      if (bySubj) return bySubj;
    }
    return opts.length === 1 ? opts[0] : null;
  }
  function formatDirectionOptionText(opt) {
    if (!opt) return 'Выберите направление…';
    return opt.balance_label ? `${opt.label} · ${opt.balance_label}` : opt.label;
  }
  function recordRecentStudent(sid) {
    if (!sid) return;
    state.recentStudentIds = [Number(sid), ...state.recentStudentIds.filter((x) => x !== Number(sid))].slice(0, 5);
    safeStorageJsonSet('ttp_recent_students', state.recentStudentIds);
  }

  async function api(url, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const headers = Object.assign({ 'Accept': 'application/json' }, opts.headers || {});
    if (method !== 'GET' && method !== 'HEAD') {
      headers['Content-Type'] = 'application/json';
      if (CSRF) headers['X-CSRFToken'] = CSRF;
    }
    const res = await fetch(url, { method, headers, credentials: 'same-origin', body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.success === false || data.status === 'error') {
      const err = new Error(data.error || data.message || `Ошибка ${res.status}`);
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function toast(message, kind = 'info', action = null) {
    const stack = root.querySelector('[data-toasts]');
    if (!stack) return;
    const hideIfEmpty = () => {
      try {
        if (!stack.children.length && stack.hidePopover && stack.matches(':popover-open')) stack.hidePopover();
      } catch (_) {}
    };
    const removeToast = (node) => { node.remove(); hideIfEmpty(); };
    const el = document.createElement('div');
    el.className = `ttp-toast ttp-toast--${kind}`;
    el.innerHTML = `<span>${esc(message)}</span>`;
    if (action) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'ttp-btn ttp-btn--xs ttp-btn--soft';
      btn.textContent = action.label;
      btn.addEventListener('click', () => { removeToast(el); action.onClick(); });
      el.appendChild(btn);
    }
    stack.appendChild(el);
    try {
      if (stack.showPopover) {
        if (stack.matches(':popover-open')) stack.hidePopover();
        stack.showPopover();
      }
    } catch (_) {}
    setTimeout(() => removeToast(el), action ? 6500 : 3800);
  }

  // =========================================================================
  // 2. CONFIRMATION DIALOG (ZERO NATIVE DIALOGS, DEFECT 5.9 HONEST COPY)
  // =========================================================================
  function confirmAction({ eyebrow = 'ПОДТВЕРЖДЕНИЕ', title, body, confirmLabel = 'Продолжить', danger = true, inputLabel = null, inputPlaceholder = '', inputValue = '', chips = null, radioGroup = null }) {
    return new Promise((resolve) => {
      const dlg = root.querySelector('[data-confirm-dialog]');
      if (!dlg) return resolve({ confirmed: false });
      dlg.querySelector('[data-confirm-eyebrow]').textContent = eyebrow;
      dlg.querySelector('[data-confirm-title]').textContent = title;
      dlg.querySelector('[data-confirm-copy]').innerHTML = String(body || '').includes('<') ? body : esc(body || '');
      const submitBtn = dlg.querySelector('[data-confirm-submit]');
      submitBtn.textContent = confirmLabel;
      submitBtn.className = `ttp-btn ${danger ? 'ttp-btn--danger-solid' : 'ttp-btn--primary'}`;
      const extra = dlg.querySelector('[data-confirm-extra]');
      extra.innerHTML = '';
      extra.hidden = !(inputLabel || (Array.isArray(chips) && chips.length) || radioGroup);
      if (radioGroup && Array.isArray(radioGroup.options)) {
        const rg = document.createElement('div');
        rg.style.display = 'flex';
        rg.style.flexDirection = 'column';
        rg.style.gap = '7px';
        rg.style.marginBottom = inputLabel ? '10px' : '0';
        rg.innerHTML = radioGroup.options.map((opt, idx) => `
          <label class="ttp-pause-option">
            <input type="radio" name="${esc(radioGroup.name || 'confirm-choice')}" value="${esc(opt.value)}" ${(opt.checked ?? idx === 0) ? 'checked' : ''} style="margin-top:3px">
            <div>
              <strong style="font-size:12.5px;display:block">${esc(opt.label)}</strong>
              ${opt.desc ? `<span style="font-size:11.5px;color:var(--ttp-muted)">${esc(opt.desc)}</span>` : ''}
            </div>
          </label>
        `).join('');
        extra.appendChild(rg);
      }
      if (Array.isArray(chips) && chips.length) {
        const cw = document.createElement('div');
        cw.className = 'ttp-reason-chips';
        cw.style.marginBottom = '8px';
        cw.innerHTML = chips.map((c) => `<button type="button" class="ttp-chip-btn" data-confirm-chip="${esc(c)}">${esc(c)}</button>`).join('');
        extra.appendChild(cw);
      }
      let inputEl = null;
      if (inputLabel) {
        const fw = document.createElement('div');
        fw.className = 'ttp-field';
        fw.innerHTML = `<label>${esc(inputLabel)}</label><input type="text" class="ttp-input" value="${esc(inputValue)}" placeholder="${esc(inputPlaceholder)}">`;
        extra.appendChild(fw);
        inputEl = fw.querySelector('input');
      }
      extra.querySelectorAll('[data-confirm-chip]').forEach((b) => b.addEventListener('click', () => {
        if (!inputEl) return;
        inputEl.value = b.dataset.confirmChip;
        extra.querySelectorAll('[data-confirm-chip]').forEach((x) => x.classList.toggle('is-active', x === b));
      }));
      const cleanup = (confirmed) => {
        const checkedRadio = radioGroup ? extra.querySelector(`input[name="${CSS.escape(radioGroup.name || 'confirm-choice')}"]:checked`) : null;
        dlg.close();
        resolve({ confirmed, value: inputEl ? inputEl.value.trim() : '', choice: checkedRadio ? checkedRadio.value : null });
      };
      const form = dlg.querySelector('[data-confirm-form]');
      const cancelBtn = dlg.querySelector('[data-confirm-cancel]');
      const closeBtn = dlg.querySelector('[data-dialog-close]');
      const onSubmit = (e) => { e.preventDefault(); unbind(); cleanup(true); };
      const onCancel = () => { unbind(); cleanup(false); };
      function unbind() { form.removeEventListener('submit', onSubmit); cancelBtn.removeEventListener('click', onCancel); closeBtn.removeEventListener('click', onCancel); }
      form.addEventListener('submit', onSubmit);
      cancelBtn.addEventListener('click', onCancel);
      closeBtn.addEventListener('click', onCancel);
      dlg.showModal();
    });
  }

  // =========================================================================
  // 3. TOP-LAYER SAFE STACKED POPOVERS, CUSTOM SELECT, DATE & TIME PICKERS
  // =========================================================================
  const overlayStack = [];
  let repositionRaf = 0;
  let lastOverlayOpenAt = 0;
  let lastPopoverEscAt = 0;
  let pendingOverlaySeq = 0;

  function isRealAnchorEl(el) {
    return Boolean(el && typeof el.getBoundingClientRect === 'function' && (!('nodeType' in el) || el.isConnected));
  }

  function hidePopoverDom(pop) {
    if (!pop) return;
    try { if (pop.matches(':popover-open')) pop.hidePopover(); } catch (_) {}
    pop.hidden = true;
    pop.style.width = '';
    pop.style.maxHeight = '';
    pop.style.left = '';
    pop.style.top = '';
    pop.style.visibility = '';
    if (pop.parentElement && pop.parentElement.tagName === 'DIALOG' && pop.parentElement !== root) {
      root.appendChild(pop);
    }
  }

  function closePopover(popOrId, restoreFocus = false) {
    const id = typeof popOrId === 'string' ? popOrId : popOrId?.id;
    if (!id) {
      if (popOrId && popOrId.classList?.contains('ttp-popover')) hidePopoverDom(popOrId);
      return;
    }
    const childIds = overlayStack.filter((o) => o.parentPopId === id).map((o) => o.id);
    childIds.forEach((cid) => closePopover(cid, false));
    const idx = overlayStack.findIndex((o) => o.id === id);
    const pop = document.getElementById(id);
    hidePopoverDom(pop);
    if (idx >= 0) {
      const [entry] = overlayStack.splice(idx, 1);
      if (entry?.anchorEl?.setAttribute) entry.anchorEl.setAttribute('aria-expanded', 'false');
      if (restoreFocus && entry?.openerEl && entry.openerEl.isConnected && typeof entry.openerEl.focus === 'function') {
        try { entry.openerEl.focus({ preventScroll: true }); } catch (_) {}
      }
    }
  }

  function closeTopmostPopover(restoreFocus = true) {
    pendingOverlaySeq++;
    if (!overlayStack.length) return false;
    const top = overlayStack[overlayStack.length - 1];
    closePopover(top.id, restoreFocus);
    return true;
  }

  function closeAllPopovers(exceptId = null, restoreFocus = false) {
    pendingOverlaySeq++;
    const keepIds = new Set();
    let cur = exceptId;
    while (cur) {
      keepIds.add(cur);
      const found = overlayStack.find((o) => o.id === cur);
      cur = found ? found.parentPopId : null;
    }
    for (let i = overlayStack.length - 1; i >= 0; i--) {
      if (!keepIds.has(overlayStack[i].id)) closePopover(overlayStack[i].id, false);
    }
    document.querySelectorAll('.ttp-popover').forEach((p) => {
      if (!keepIds.has(p.id)) hidePopoverDom(p);
    });
    if (restoreFocus && !exceptId && overlayStack.length === 0) {
      // handled per entry if needed
    }
  }

  function hasOpenPopover() {
    return overlayStack.length > 0;
  }

  function applyPopoverPosition(pop, anchorEl, opts = {}) {
    if (!pop || !anchorEl || typeof anchorEl.getBoundingClientRect !== 'function') return false;
    const rect = anchorEl.getBoundingClientRect();
    if ('nodeType' in anchorEl && (!anchorEl.isConnected || (rect.width === 0 && rect.height === 0))) return false;
    const vv = window.visualViewport;
    const vw = vv ? vv.width : window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const M = 12;
    if (rect.bottom < -24 || rect.top > vh + 24 || rect.right < -24 || rect.left > vw + 24) return false;

    const clipRoot = 'closest' in anchorEl ? anchorEl.closest('.ttp-grid-scroll, .ttp-dock-pane, .ttp-inspector-body, .ttp-dialog-body') : null;
    if (clipRoot) {
      const cr = clipRoot.getBoundingClientRect();
      if (rect.bottom < cr.top - 4 || rect.top > cr.bottom + 4) return false;
    }

    pop.style.width = opts.matchWidth ? `${Math.max(220, Math.min(vw - M * 2, Math.round(rect.width)))}px` : '';
    pop.style.maxHeight = '';
    const pw = Math.min(vw - M * 2, pop.offsetWidth || 280);
    const naturalPh = pop.offsetHeight || 240;

    let align = opts.align || 'left';
    if (align === 'auto') {
      align = (rect.left + pw <= vw - M) ? 'left' : (rect.right - pw >= M ? 'right' : 'left');
    }

    const availBelow = Math.max(110, vh - rect.bottom - 14);
    const availAbove = Math.max(110, rect.top - 14);
    const placeBelow = naturalPh <= availBelow || availBelow >= availAbove;
    const maxAllowedH = Math.max(130, Math.min(vh - M * 2, placeBelow ? availBelow : availAbove));
    if (naturalPh > maxAllowedH) pop.style.maxHeight = `${Math.floor(maxAllowedH)}px`;
    const renderedH = Math.min(naturalPh, maxAllowedH);

    let left = align === 'right' ? rect.right - pw : rect.left;
    if (left + pw > vw - M) left = vw - pw - M;
    if (left < M) left = M;

    let top = placeBelow ? rect.bottom + 6 : rect.top - renderedH - 6;
    if (top + renderedH > vh - M) top = Math.max(M, vh - renderedH - M);
    if (top < M) top = M;

    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
    return true;
  }

  function schedulePopoverReposition() {
    if (!overlayStack.length || repositionRaf) return;
    repositionRaf = window.requestAnimationFrame(() => {
      repositionRaf = 0;
      for (const entry of [...overlayStack]) {
        const pop = document.getElementById(entry.id);
        if (!pop || pop.hidden || !pop.matches(':popover-open')) {
          closePopover(entry.id, false);
          continue;
        }
        const ok = applyPopoverPosition(pop, entry.anchorEl, entry.opts);
        if (!ok) closePopover(entry.id, false);
      }
    });
  }

  function positionPopover(pop, anchorEl, alignOrOpts = 'left') {
    const opts = typeof alignOrOpts === 'string' ? { align: alignOrOpts } : { ...(alignOrOpts || {}) };
    const parentPop = anchorEl && anchorEl.closest ? anchorEl.closest('.ttp-popover') : null;
    const parentPopId = parentPop && parentPop.id !== pop.id ? parentPop.id : null;
    const hostDlg = anchorEl && typeof anchorEl.closest === 'function' ? anchorEl.closest('dialog[open]') : null;
    const targetParent = hostDlg || root;
    if (pop.parentElement !== targetParent) targetParent.appendChild(pop);
    if (!pop.hasAttribute('popover')) pop.setAttribute('popover', 'manual');

    closeAllPopovers(parentPopId || pop.id, false);
    const sameParentOtherIds = overlayStack.filter((o) => o.parentPopId === parentPopId && o.id !== pop.id).map((o) => o.id);
    sameParentOtherIds.forEach((oid) => closePopover(oid, false));

    const openerEl = ('nodeType' in (anchorEl || {})) ? anchorEl : document.activeElement;
    const existingIdx = overlayStack.findIndex((o) => o.id === pop.id);
    if (existingIdx >= 0) overlayStack.splice(existingIdx, 1);
    overlayStack.push({ id: pop.id, anchorEl, parentPopId, opts, openerEl });
    if (anchorEl?.setAttribute) anchorEl.setAttribute('aria-expanded', 'true');

    pop.style.visibility = 'hidden';
    pop.hidden = false;
    lastOverlayOpenAt = performance.now();
    try {
      if (pop.matches(':popover-open')) pop.hidePopover();
      pop.showPopover();
    } catch (_) {}
    applyPopoverPosition(pop, anchorEl, opts);
    pop.style.visibility = '';
  }

  function openCustomSelect(anchorBtn, options, currentVal, onChoose, searchable = false) {
    const pop = document.getElementById('ttp-select-menu');
    const renderOpts = (q = '') => {
      const ql = q.trim().toLowerCase();
      return options.filter((o) => !ql || String(o.label).toLowerCase().includes(ql) || String(o.meta || '').toLowerCase().includes(ql)).map((o) => `
        <button type="button" class="ttp-menu-item ${String(o.value) === String(currentVal) ? 'is-active' : ''}" role="option" aria-selected="${String(o.value) === String(currentVal)}" data-opt-val="${esc(o.value)}">
          ${o.dot ? `<span class="ttp-swatch" style="background:${esc(o.dot)}"></span>` : ''}
          <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(o.label)}</span>
          ${o.meta ? `<small style="color:var(--ttp-muted)">${esc(o.meta)}</small>` : ''}
        </button>
      `).join('') || `<div style="padding:10px;color:var(--ttp-muted);font-size:12px">Ничего не найдено</div>`;
    };
    pop.innerHTML = `${searchable ? `<div class="ttp-input-box" style="margin-bottom:6px;flex-shrink:0"><i class="ph ph-magnifying-glass"></i><input type="search" placeholder="Поиск…" data-select-search></div>` : ''}<div data-select-items role="listbox">${renderOpts('')}</div>`;
    positionPopover(pop, anchorBtn, { align: 'left', matchWidth: true });
    const listWrap = pop.querySelector('[data-select-items]');
    const activeItem = listWrap?.querySelector('.ttp-menu-item.is-active');
    if (activeItem && listWrap) {
      listWrap.scrollTop = Math.max(0, activeItem.offsetTop - Math.round(listWrap.clientHeight / 2) + 18);
    }
    const bind = () => pop.querySelectorAll('[data-opt-val]').forEach((btn) => btn.addEventListener('click', () => {
      closePopover(pop, true);
      onChoose(btn.dataset.optVal, options.find((o) => String(o.value) === String(btn.dataset.optVal)));
    }));
    bind();
    pop.onkeydown = (e) => {
      const items = [...pop.querySelectorAll('[data-opt-val]')];
      if (!items.length) return;
      const curIdx = items.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        items[(curIdx + 1) % items.length].focus();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        items[(curIdx <= 0 ? items.length - 1 : curIdx - 1)].focus();
      }
    };
    const sInp = pop.querySelector('[data-select-search]');
    if (sInp) {
      sInp.focus({ preventScroll: true });
      sInp.addEventListener('input', () => { pop.querySelector('[data-select-items]').innerHTML = renderOpts(sInp.value); bind(); });
      sInp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          const first = pop.querySelector('[data-opt-val]');
          if (first) { e.preventDefault(); first.click(); }
        }
      });
    }
  }

  function openTimePicker(anchorBtn, currentHmOrOpts, onChooseCb) {
    const pop = document.getElementById('ttp-time-popover');
    const opts = (currentHmOrOpts && typeof currentHmOrOpts === 'object')
      ? currentHmOrOpts
      : { value: currentHmOrOpts || '15:00', onChoose: onChooseCb };
    const onChoose = opts.onChoose || onChooseCb;
    const startRef = opts.startRef ? parseFlexibleHm(opts.startRef) : null;
    const initialParsed = parseFlexibleHm(opts.value || '15:00') || { h: 15, m: 0, mins: 900, text: '15:00' };
    let draftH = initialParsed.h;
    let draftM = initialParsed.m;

    const hoursHtml = Array.from({ length: 24 }, (_, h) =>
      `<button type="button" class="ttp-tp-cell ${h === draftH ? 'is-active' : ''}" data-tp-hour="${h}">${pad2(h)}</button>`
    ).join('');
    const minsHtml = Array.from({ length: 60 }, (_, m) =>
      `<button type="button" class="ttp-tp-cell ${m === draftM ? 'is-active' : ''}" data-tp-min="${m}" style="${m % 15 === 0 ? 'font-weight:800;' : 'font-weight:500;opacity:0.86;'}">${pad2(m)}</button>`
    ).join('');

    let quickBtnsHtml = '';
    if (startRef) {
      const durSteps = [15, 30, 45, 60, 90, 120, 180].filter((d) => (!opts.minDuration || d >= opts.minDuration) && (!opts.maxDuration || d <= opts.maxDuration));
      quickBtnsHtml = durSteps.map((d) => {
        const total = startRef.mins + d;
        const hm = hmFromMinutes(total % 1440);
        const lbl = d >= 60 ? (d % 60 ? `+${Math.floor(d / 60)}ч ${d % 60}м` : `+${d / 60}ч`) : `+${d}м`;
        return `<button type="button" class="ttp-tp-quick-btn ${hm === initialParsed.text ? 'is-active' : ''}" data-tp-quick="${hm}" title="Окончание ${hm}">${lbl} · ${hm}</button>`;
      }).join('');
    } else {
      quickBtnsHtml = ['08:00', '10:00', '12:00', '15:00', '18:00', '20:00', '21:30'].map((hm) =>
        `<button type="button" class="ttp-tp-quick-btn ${hm === initialParsed.text ? 'is-active' : ''}" data-tp-quick="${hm}">${hm}</button>`
      ).join('');
    }

    pop.innerHTML = `
      <div class="ttp-tp-wrap">
        <div style="font-size:10.5px;font-weight:700;color:var(--ttp-muted);letter-spacing:0.05em;text-transform:uppercase">${esc(opts.title || 'Время (00:00–23:59)')}</div>
        <div class="ttp-tp-input-row">
          <input type="text" inputmode="numeric" maxlength="5" value="${esc(initialParsed.text)}" placeholder="ЧЧ:ММ" aria-label="Точное время ЧЧ:ММ" data-tp-input>
          <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-tp-apply>Ок</button>
        </div>
        <div class="ttp-tp-cols">
          <div>
            <div class="ttp-tp-col-lbl">Часы</div>
            <div class="ttp-tp-scroller" data-tp-hours>${hoursHtml}</div>
          </div>
          <div>
            <div class="ttp-tp-col-lbl">Минуты</div>
            <div class="ttp-tp-scroller" data-tp-mins>${minsHtml}</div>
          </div>
        </div>
        <div class="ttp-tp-quick">${quickBtnsHtml}</div>
      </div>
    `;
    positionPopover(pop, anchorBtn, { align: 'left' });

    const inp = pop.querySelector('[data-tp-input]');
    const hBox = pop.querySelector('[data-tp-hours]');
    const mBox = pop.querySelector('[data-tp-mins]');
    const syncCols = (scrollIt = false) => {
      hBox.querySelectorAll('[data-tp-hour]').forEach((b) => b.classList.toggle('is-active', Number(b.dataset.tpHour) === draftH));
      mBox.querySelectorAll('[data-tp-min]').forEach((b) => b.classList.toggle('is-active', Number(b.dataset.tpMin) === draftM));
      if (scrollIt) {
        const ah = hBox.querySelector('.is-active');
        const am = mBox.querySelector('.is-active');
        if (ah) hBox.scrollTop = Math.max(0, ah.offsetTop - Math.round(hBox.clientHeight / 2) + 14);
        if (am) mBox.scrollTop = Math.max(0, am.offsetTop - Math.round(mBox.clientHeight / 2) + 14);
      }
    };
    syncCols(true);

    const commitVal = (val) => {
      const parsed = parseFlexibleHm(val);
      if (!parsed) {
        inp.setAttribute('aria-invalid', 'true');
        inp.focus();
        return;
      }
      closePopover(pop, true);
      if (typeof onChoose === 'function') onChoose(parsed.text);
    };

    inp.addEventListener('input', () => {
      inp.removeAttribute('aria-invalid');
      const parsed = parseFlexibleHm(inp.value);
      if (parsed) {
        draftH = parsed.h;
        draftM = parsed.m;
        syncCols(false);
      }
    });
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        commitVal(inp.value);
      }
    });
    pop.querySelector('[data-tp-apply]').addEventListener('click', () => commitVal(inp.value));
    hBox.querySelectorAll('[data-tp-hour]').forEach((b) => b.addEventListener('click', () => {
      draftH = Number(b.dataset.tpHour);
      inp.value = `${pad2(draftH)}:${pad2(draftM)}`;
      inp.removeAttribute('aria-invalid');
      syncCols(false);
    }));
    mBox.querySelectorAll('[data-tp-min]').forEach((b) => b.addEventListener('click', () => {
      draftM = Number(b.dataset.tpMin);
      inp.value = `${pad2(draftH)}:${pad2(draftM)}`;
      inp.removeAttribute('aria-invalid');
      syncCols(false);
    }));
    pop.querySelectorAll('[data-tp-quick]').forEach((b) => b.addEventListener('click', () => commitVal(b.dataset.tpQuick)));
    window.setTimeout(() => { try { inp.focus({ preventScroll: true }); inp.select(); } catch (_) {} }, 15);
  }

  function openDatePopover(anchorBtn, currentIso, onChoose) {
    const pop = document.getElementById('ttp-date-popover');
    let cursor = parseIsoDate(currentIso || state.focusedDate);
    const render = () => {
      const y = cursor.getUTCFullYear(), m = cursor.getUTCMonth();
      const first = new Date(Date.UTC(y, m, 1, 12));
      const startIso = addDays(formatIsoDate(first), -((first.getUTCDay() + 6) % 7));
      const cells = Array.from({ length: 42 }, (_, i) => {
        const iso = addDays(startIso, i), dt = parseIsoDate(iso);
        const isOther = dt.getUTCMonth() !== m, isSel = iso === currentIso, isToday = iso === state.todayIso;
        return `<button type="button" class="ttp-time-opt ${isSel ? 'is-active' : ''}" style="${isOther ? 'opacity:.45;' : ''}${isToday && !isSel ? 'border-color:var(--ttp-accent);color:var(--ttp-accent);' : ''}" data-pick-date="${iso}">${dt.getUTCDate()}</button>`;
      });
      pop.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <button type="button" class="ttp-btn ttp-btn--icon ttp-btn--xs ttp-btn--ghost" data-cal-prev><i class="ph ph-caret-left"></i></button>
          <strong style="font-size:13px;text-transform:capitalize">${RU_MONTHS[m]} ${y}</strong>
          <button type="button" class="ttp-btn ttp-btn--icon ttp-btn--xs ttp-btn--ghost" data-cal-next><i class="ph ph-caret-right"></i></button>
        </div>
        <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:3px;text-align:center;font-size:10.5px;color:var(--ttp-muted);margin-bottom:4px">${RU_WD_SHORT.map((w) => `<span>${w}</span>`).join('')}</div>
        <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:3px">${cells.join('')}</div>
      `;
      pop.querySelector('[data-cal-prev]').addEventListener('click', (e) => { e.stopPropagation(); cursor = new Date(Date.UTC(y, m - 1, 1, 12)); render(); });
      pop.querySelector('[data-cal-next]').addEventListener('click', (e) => { e.stopPropagation(); cursor = new Date(Date.UTC(y, m + 1, 1, 12)); render(); });
      pop.querySelectorAll('[data-pick-date]').forEach((b) => b.addEventListener('click', () => { closePopover(pop, false); onChoose(b.dataset.pickDate); }));
    };
    render();
    positionPopover(pop, anchorBtn, { align: 'left' });
  }

  // =========================================================================
  // 4. PAGINATED DATA REFRESH & ERROR SEPARATION (DEFECTS 5.5 - 5.8)
  // =========================================================================
  function currentVisibleRange() {
    if (state.view === 'month') {
      const dt = parseIsoDate(state.focusedDate);
      const first = new Date(Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth(), 1, 12));
      const start = addDays(formatIsoDate(first), -weekdayIndex(formatIsoDate(first)));
      return { start, end: addDays(start, 41) };
    }
    const ws = weekStartOf(state.focusedDate);
    if (state.view === 'agenda') {
      return { start: ws, end: addDays(ws, 34) };
    }
    return { start: ws, end: addDays(ws, 6) };
  }

  async function fetchAllCalendarPages(start, end, tz, scopeOverride = null) {
    const allItems = [];
    let offset = 0;
    let truncated = false;
    let safety = 0;
    const scopeParam = state.isAdmin ? `&teacher_scope=${encodeURIComponent(scopeOverride || state.creatorScope)}` : '';
    while (safety++ < 15) {
      const res = await api(`/api/schedule/calendar-items?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&timezone=${encodeURIComponent(tz)}&limit=500&offset=${offset}${scopeParam}`);
      if (Array.isArray(res.items)) allItems.push(...res.items);
      const nextOffset = res.pagination?.next_offset;
      if (res.pagination?.cap_reached) truncated = true;
      if (nextOffset == null || nextOffset <= offset) break;
      offset = nextOffset;
    }
    return { items: allItems, truncated };
  }

  async function refreshAllData() {
    const seq = ++state.fetchSeq;
    const { start, end } = currentVisibleRange();
    state.loadErrors = { calendar: null, personalCalendars: null, tasks: null, notifications: null };
    const scopeQuery = state.isAdmin ? `teacher_scope=${encodeURIComponent(state.creatorScope)}` : '';
    const targetAvailTid = state.isAdmin && state.creatorScope.startsWith('teacher:') ? Number(state.creatorScope.split(':')[1]) : null;
    const availQ = targetAvailTid ? `?teacher_id=${encodeURIComponent(targetAvailTid)}` : '';

    const canLoadPersonal = state.personalEnabled && !state.isImpersonating;
    const canLoadReminders = state.remindersEnabled && !state.isImpersonating;
    const [calResult, eventsResult, pCalResult, tasksResult, notifResult, remResult, seriesResult, availWResult, availEResult] = await Promise.allSettled([
      fetchAllCalendarPages(start, end, state.timezone),
      api(`/api/schedule/events?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&timezone=${encodeURIComponent(state.timezone)}${scopeQuery ? `&${scopeQuery}` : ''}`).catch(() => ({ events: [] })),
      canLoadPersonal ? api('/api/timespace/calendars') : Promise.resolve({ items: [] }),
      canLoadPersonal ? api('/api/timespace/tasks?limit=200') : Promise.resolve({ items: [] }),
      canLoadReminders ? api('/api/timespace/reminder-notifications') : Promise.resolve({ items: [] }),
      canLoadReminders ? api('/api/timespace/reminders').catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
      state.canTeach ? api(`/api/schedule/recurring/list${scopeQuery ? `?${scopeQuery}` : ''}`).catch(() => null) : Promise.resolve(null),
      state.canTeach ? api(`/api/schedule/availability/weekly${availQ}`).catch(() => null) : Promise.resolve(null),
      state.canTeach ? api(`/api/schedule/availability/exceptions${availQ}`).catch(() => null) : Promise.resolve(null),
    ]);

    if (seq !== state.fetchSeq) return; // Discard stale async response (Defect 5.6)

    if (calResult.status === 'fulfilled') {
      state.calendarItems = calResult.value.items;
      state.dataTruncated = calResult.value.truncated;
    } else {
      state.loadErrors.calendar = calResult.reason?.message || 'Не удалось загрузить календарь';
    }

    if (pCalResult.status === 'fulfilled') {
      const allCals = Array.isArray(pCalResult.value.items) ? pCalResult.value.items : [];
      state.calendars = allCals.filter((c) => !c.archived);
      state.archivedCalendars = allCals.filter((c) => Boolean(c.archived));
    } else if (!state.isImpersonating && pCalResult.reason?.status !== 403) {
      state.loadErrors.personalCalendars = pCalResult.reason?.message || 'Ошибка загрузки личных календарей';
    }

    if (tasksResult.status === 'fulfilled') {
      state.tasks = Array.isArray(tasksResult.value.items) ? tasksResult.value.items : [];
    } else if (!state.isImpersonating && tasksResult.reason?.status !== 403) {
      state.loadErrors.tasks = tasksResult.reason?.message || 'Ошибка загрузки задач';
    }

    if (notifResult.status === 'fulfilled') {
      state.notifications = Array.isArray(notifResult.value.items) ? notifResult.value.items : [];
    } else if (!state.isImpersonating && notifResult.reason?.status !== 403) {
      state.loadErrors.notifications = notifResult.reason?.message || 'Ошибка загрузки напоминаний';
    }

    if (remResult.status === 'fulfilled') {
      state.remindersList = Array.isArray(remResult.value.items) ? remResult.value.items : [];
    }

    if (seriesResult.status === 'fulfilled' && seriesResult.value?.series) {
      state.series = seriesResult.value.series;
    }

    if (availWResult?.status === 'fulfilled' && Array.isArray(availWResult.value?.intervals)) {
      state.availability = availWResult.value.intervals;
      if (!targetAvailTid || targetAvailTid === state.userId) {
        state.myAvailability = availWResult.value.intervals;
      }
    }
    if (availEResult?.status === 'fulfilled' && Array.isArray(availEResult.value?.exceptions)) {
      state.exceptions = availEResult.value.exceptions;
      if (!targetAvailTid || targetAvailTid === state.userId) {
        state.myExceptions = availEResult.value.exceptions;
      }
    }
    syncCreatorScopeData();

    // Merge server capabilities & canonical room_url from eventsResult / lessonMetaCache without mutating empty results into old data
    const evMap = new Map((eventsResult.status === 'fulfilled' ? (eventsResult.value.events || []) : []).map((e) => [Number(e.lesson_id), e]));
    if (calResult.status === 'fulfilled') {
      const rebuilt = [];
      for (const item of state.calendarItems) {
        if (item.type !== 'official_lesson') continue;
        const lid = Number(item.source?.entity_id);
        const cached = state.lessonMetaCache.get(lid) || {};
        const ev = evMap.get(lid) || {};
        const sp = tzParts(item.temporal?.start_at, state.timezone);
        const ep = tzParts(item.temporal?.end_at, state.timezone);
        if (!sp || !ep) continue;
        const stObj = state.students.find((s) => Number(s.student_id) === Number(item.relations?.student_id));
        const resolvedRoomUrl = ev.room_url || item.links?.enter_room || cached.room_url || item.links?.open_source || null;
        const serverCaps = ev.capabilities || item.capabilities;
        const merged = {
          ...cached,
          _detailsFetched: false,
          lesson_id: lid,
          student_id: item.relations?.student_id,
          student_name: item.metadata?.student_name || ev.student || cached.student_name || stObj?.name || `Ученик #${item.relations?.student_id}`,
          student_timezone: cached.student_timezone || stObj?.timezone || 'Europe/Moscow',
          teacher_id: ev.teacher_id ?? item.relations?.teacher_id ?? cached.teacher_id ?? null,
          teacher_name: ev.teacher_name || cached.teacher_name || item.metadata?.teacher_name || null,
          subject: ev.subject || item.metadata?.subject || cached.subject || item.category || 'Информатика',
          exam_course_id: ev.exam_course_id ?? item.metadata?.exam_course_id ?? cached.exam_course_id ?? null,
          direction_label: ev.direction_label || item.metadata?.direction_label || cached.direction_label || ev.subject || item.category || 'Информатика',
          topic: ev.topic ?? cached.topic ?? item.title ?? '',
          notes: ev.notes ?? cached.notes ?? '',
          homework: ev.homework ?? cached.homework ?? '',
          status: item.status || ev.status_code || cached.status || 'planned',
          start_iso: item.temporal.start_at,
          end_iso: item.temporal.end_at,
          start_date: sp.date,
          start_time: sp.time,
          end_time: ep.time,
          duration_minutes: item.metadata?.duration_minutes || ev.duration_minutes || cached.duration_minutes || 60,
          recurring_slot_id: item.relations?.recurring_slot_id || cached.recurring_slot_id || null,
          is_recurring: Boolean(item.relations?.recurring_slot_id || cached.is_recurring),
          is_rescheduled: Boolean(item.metadata?.is_rescheduled || cached.is_rescheduled),
          is_qa: Boolean(item.metadata?.is_qa || stObj?.is_qa || cached.is_qa),
          room_url: resolvedRoomUrl,
          capabilities: serverCaps ? {
            view: Boolean(serverCaps.view ?? true),
            edit: Boolean(serverCaps.edit),
            move: Boolean(serverCaps.move),
            resize: Boolean(serverCaps.resize),
            start: Boolean(serverCaps.start),
            cancel: Boolean(serverCaps.cancel),
            delete: Boolean(serverCaps.delete),
            enter_room: Boolean(serverCaps.enter_room ?? resolvedRoomUrl),
          } : {
            view: true,
            edit: false,
            move: false,
            resize: false,
            start: false,
            cancel: false,
            delete: false,
            enter_room: Boolean(resolvedRoomUrl),
          },
        };
        state.lessonMetaCache.set(lid, merged);
        rebuilt.push(merged);
      }
      state.lessons = rebuilt; // Always reflect empty period accurately!
    }
    renderAll();
  }

  function renderLoadAlert() {
    const bar = root.querySelector('[data-load-alert]');
    const txt = root.querySelector('[data-load-alert-text]');
    const rawErrs = Object.values(state.loadErrors).filter(Boolean);
    const filteredErrs = Array.from(new Set(rawErrs.filter((msg) => !String(msg).includes('Личные данные недоступны в режиме имперсонации'))));
    if (filteredErrs.length === 0 && !state.dataTruncated) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    txt.textContent = filteredErrs.length
      ? `Часть данных не загружена: ${filteredErrs.join('; ')}`
      : 'Показаны не все события периода (достигнут лимит пагинации). Итоги нагрузки и доступности могут быть неполными.';
  }

  // =========================================================================
  // 5. FILTERING, DRAFT OVERLAY & OVERLAP GEOMETRY
  // =========================================================================
  function effectiveLessonPos(l) {
    const draft = state.planningMode ? state.planningDrafts.get(Number(l.lesson_id)) : null;
    if (!draft) return { lesson: l, isDraft: false, startIso: l.start_iso, endIso: l.end_iso, date: l.start_date, startTime: l.start_time, endTime: l.end_time };
    const sp = tzParts(draft.nextStartIso, state.timezone);
    const ep = tzParts(draft.nextEndIso, state.timezone);
    return { lesson: l, isDraft: true, draft, startIso: draft.nextStartIso, endIso: draft.nextEndIso, date: sp.date, startTime: sp.time, endTime: ep.time };
  }

  function filteredLessons() {
    return state.lessons.filter((l) => {
      if (l.status === 'cancelled' && !state.showCancelled && state.filters.status !== 'cancelled') return false;
      if (state.isAdmin && state.creatorScope === 'mine' && l.teacher_id && Number(l.teacher_id) !== state.userId) return false;
      if (state.isAdmin && state.creatorScope.startsWith('teacher:')) {
        if (Number(l.teacher_id) !== Number(state.creatorScope.split(':')[1])) return false;
      }
      if (state.filters.compareIds.size > 0 && !state.filters.compareIds.has(Number(l.student_id))) return false;
      else if (state.filters.studentId && Number(l.student_id) !== Number(state.filters.studentId)) return false;
      if (state.filters.status && l.status !== state.filters.status) return false;
      if (state.filters.recurringOnly && !l.is_recurring) return false;
      if (state.filters.search) {
        const q = state.filters.search.toLowerCase();
        if (!`${l.student_name || ''} ${l.subject || ''} ${l.topic || ''}`.toLowerCase().includes(q)) return false;
      }
      return true;
    });
  }

  function filteredPersonalItems() {
    if (!state.layers.personal) return [];
    if ((state.filters.studentId || state.filters.compareIds.size > 0) && state.filters.studentContextMode === 'only_student') return [];
    return state.calendarItems.filter((item) => {
      if (!['personal_event', 'planned_task_block', 'study_session'].includes(item.type)) return false;
      const cid = item.relations?.calendar_id;
      if (cid && state.hiddenCalendarIds.has(Number(cid))) return false;
      if (state.filters.search && !String(item.title || '').toLowerCase().includes(state.filters.search.toLowerCase())) return false;
      return true;
    });
  }

  function filteredHomeworkItems() {
    if (!state.layers.homework) return [];
    const seen = new Set();
    return state.homework.filter((h) => {
      const k = `${h.id}:${h.submission_id}`;
      if (seen.has(k)) return false;
      seen.add(k);
      if (state.filters.studentId && Number(h.student_id) !== Number(state.filters.studentId)) return false;
      return true;
    });
  }

  function personalItemsOnDate(dateIso) {
    return filteredPersonalItems().filter((item) => {
      const k = item.temporal?.kind;
      if (k === 'all_day') {
        const sd = item.temporal.start_date;
        const ed = item.temporal.end_date || addDays(sd, 1);
        return Boolean(sd && dateIso >= sd && dateIso < ed);
      }
      if (k === 'interval' && item.temporal.start_at) {
        const sp = tzParts(item.temporal.start_at, state.timezone);
        return sp?.date === dateIso;
      }
      if ((k === 'instant' || k === 'point') && (item.temporal.start_at || item.temporal.at)) {
        const sp = tzParts(item.temporal.start_at || item.temporal.at, state.timezone);
        return sp?.date === dateIso;
      }
      if (k === 'date_only' && item.temporal.date) {
        return item.temporal.date === dateIso;
      }
      return false;
    });
  }

  function layoutTimedBlocks(blocks) {
    const sorted = [...blocks].sort((a, b) => a.startMin - b.startMin || (b.endMin - b.startMin) - (a.endMin - a.startMin));
    const clusters = [];
    let cl = [], clEnd = -1;
    for (const blk of sorted) {
      if (!cl.length || blk.startMin < clEnd) { cl.push(blk); clEnd = Math.max(clEnd, blk.endMin); }
      else { clusters.push(cl); cl = [blk]; clEnd = blk.endMin; }
    }
    if (cl.length) clusters.push(cl);
    for (const group of clusters) {
      const cols = [];
      for (const blk of group) {
        let placed = false;
        for (let c = 0; c < cols.length; c++) {
          if (cols[c][cols[c].length - 1].endMin <= blk.startMin) { cols[c].push(blk); blk._col = c; placed = true; break; }
        }
        if (!placed) { blk._col = cols.length; cols.push([blk]); }
      }
      for (const blk of group) { blk._cols = cols.length; blk._isConflict = cols.length > 1 && !blk.isSourceGhost; }
    }
    return sorted;
  }

  function buildDayBlocks(dateIso) {
    const blocks = [];
    if (state.layers.lessons) {
      for (const l of filteredLessons()) {
        const eff = effectiveLessonPos(l);
        if (eff.isDraft && l.start_date === dateIso) {
          // Render source ghost at original location in Planning Mode
          const sMin = minutesFromHm(l.start_time);
          blocks.push({
            kind: 'lesson', id: `ghost:${l.lesson_id}`, lessonId: l.lesson_id, isSourceGhost: true,
            startMin: sMin, endMin: Math.min(24 * 60, sMin + Number(l.duration_minutes || 60)),
            title: `${l.student_name} (исх.)`, sub: `${l.start_time}–${l.end_time}`, timeLabel: `${l.start_time}–${l.end_time}`,
            status: l.status, data: l, capabilities: { move: false, resize: false },
          });
        }
        if (eff.date !== dateIso) continue;
        const startMin = minutesFromHm(eff.startTime);
        blocks.push({
          kind: 'lesson', id: `lesson:${l.lesson_id}`, lessonId: l.lesson_id, isDraftMoved: eff.isDraft,
          startMin, endMin: Math.min(24 * 60, startMin + Number(l.duration_minutes || 60)),
          title: `${l.student_name || 'Ученик'}${l.is_qa ? ' · Тест' : ''}`, sub: `${l.subject || 'Урок'}${l.topic ? ` · ${l.topic}` : ''}`,
          timeLabel: `${eff.startTime}–${eff.endTime}`, status: l.status, data: l,
          capabilities: l.capabilities || {},
        });
      }
    }
    for (const item of filteredPersonalItems()) {
      if (item.temporal?.kind !== 'interval') continue;
      const sp = tzParts(item.temporal.start_at, state.timezone);
      const ep = tzParts(item.temporal.end_at, state.timezone);
      if (!sp || !ep || sp.date !== dateIso) continue;
      const startMin = sp.hour * 60 + sp.minute;
      blocks.push({
        kind: item.type, id: item.id, startMin,
        endMin: Math.max(startMin + 20, ep.date === dateIso ? (ep.hour * 60 + ep.minute) : 24 * 60),
        title: item.title, sub: item.metadata?.calendar_name || 'Личное',
        timeLabel: `${sp.time}–${ep.time}`, status: item.status, data: item, capabilities: item.capabilities || {},
      });
    }
    if (state.layers.reminders) {
      const dayReminders = [];
      for (const item of state.calendarItems) {
        if (item.type !== 'personal_reminder' || !item.temporal?.at) continue;
        const sp = tzParts(item.temporal.at, state.timezone);
        if (!sp || sp.date !== dateIso) continue;
        const sMin = sp.hour * 60 + sp.minute;
        dayReminders.push({ item, sp, sMin });
      }
      const remBuckets = new Map();
      for (const r of dayReminders) {
        const bKey = Math.floor(r.sMin / 30);
        if (!remBuckets.has(bKey)) remBuckets.set(bKey, []);
        remBuckets.get(bKey).push(r);
      }
      for (const [bKey, bucket] of remBuckets.entries()) {
        if (bucket.length >= 2) {
          bucket.sort((a, b) => a.sMin - b.sMin);
          const first = bucket[0];
          blocks.push({
            kind: 'reminder_cluster',
            id: `reminder_cluster:${dateIso}:${bKey}`,
            startMin: first.sMin,
            endMin: Math.min(24 * 60, first.sMin + 24),
            title: `${bucket.length} напом.`,
            sub: `${bucket.length} напоминаний`,
            timeLabel: first.sp.time,
            clusterItems: bucket.map((x) => ({ ...x.item, _timeLabel: x.sp.time })),
            capabilities: {},
          });
        } else {
          const r = bucket[0];
          blocks.push({ kind: 'reminder', id: r.item.id, startMin: r.sMin, endMin: Math.min(24 * 60, r.sMin + 25), title: r.item.title || 'Напоминание', sub: 'Напоминание', timeLabel: r.sp.time, data: r.item, capabilities: r.item.capabilities || {} });
        }
      }
    }
    const activeLessons = blocks.filter((b) => b.kind === 'lesson' && b.status !== 'cancelled');
    const visibleBlocks = [];
    for (const blk of blocks) {
      if (blk.kind === 'lesson' && blk.status === 'cancelled') {
        const host = activeLessons.find((a) => Math.max(a.startMin, blk.startMin) < Math.min(a.endMin, blk.endMin));
        if (host) {
          host._cancelledOverlaps = host._cancelledOverlaps || [];
          host._cancelledOverlaps.push(blk.data);
          continue;
        }
      }
      visibleBlocks.push(blk);
    }
    const laidOut = layoutTimedBlocks(visibleBlocks);
    for (const blk of laidOut) {
      if (blk.kind === 'lesson' && blk.status === 'cancelled') blk.isCancelledCard = true;
    }
    return laidOut;
  }

  // =========================================================================
  // 6. PLANNING MODE WORKFLOW 3 (DRAFT UNDO/REDO, SHIFT, CONFLICT & SEQUENTIAL APPLY)
  // =========================================================================
  function pushPlanningUndo() {
    const snap = [...state.planningDrafts.entries()].map(([k, v]) => [k, { ...v }]);
    state.planningUndo.push(snap);
    if (state.planningUndo.length > 30) state.planningUndo.shift();
    state.planningRedo = [];
  }

  function restorePlanningSnap(snap) {
    state.planningDrafts = new Map(snap.map(([k, v]) => [k, { ...v }]));
    renderPlanningStrip();
    renderView();
  }

  function stageLessonDraft(lesson, nextStartIso, nextEndIso, scope = 'single') {
    if (!lesson?.capabilities?.move) {
      toast('Это занятие нельзя перенести по правилам сервера.', 'error');
      return;
    }
    pushPlanningUndo();
    state.planningDrafts.set(Number(lesson.lesson_id), {
      lesson,
      origStartIso: lesson.start_iso,
      origEndIso: lesson.end_iso,
      nextStartIso,
      nextEndIso,
      scope,
      status: 'draft', // 'draft' | 'applied' | 'error'
      error: null,
    });
    if (!state.planningMode) state.planningMode = true;
    renderAll();
  }

  function draftHasConflict(draft) {
    const nStart = Date.parse(draft.nextStartIso);
    const nEnd = Date.parse(draft.nextEndIso);
    for (const l of state.lessons) {
      if (Number(l.lesson_id) === Number(draft.lesson.lesson_id) || l.status === 'cancelled') continue;
      const eff = effectiveLessonPos(l);
      const oStart = Date.parse(eff.startIso);
      const oEnd = Date.parse(eff.endIso);
      if (Math.max(nStart, oStart) < Math.min(nEnd, oEnd)) {
        return `Пересечение с ${l.student_name} (${eff.startTime}–${eff.endTime})`;
      }
    }
    return null;
  }

  function renderPlanningStrip() {
    const strip = root.querySelector('[data-planning-strip]');
    root.classList.toggle('is-planning-mode', Boolean(state.planningMode));
    root.querySelector('[data-planning-btn]')?.classList.toggle('is-active', state.planningMode);
    if (!state.planningMode) {
      strip.hidden = true;
      const dp = document.getElementById('ttp-planning-drafts-popover');
      if (dp) dp.hidden = true;
      return;
    }
    strip.hidden = false;
    const entries = [...state.planningDrafts.values()];
    const conflictsCount = entries.filter((d) => draftHasConflict(d) || d.error).length;

    strip.innerHTML = `
      <div class="ttp-planning-meta">
        <span class="ttp-badge ttp-badge--accent"><i class="ph ph-kanban"></i>Перестройка</span>
        <strong style="font-size:12.5px">Черновиков: ${entries.length}</strong>
        ${conflictsCount ? `<span class="ttp-badge ttp-badge--danger">Конфликтов: ${conflictsCount}</span>` : ''}
        <span class="ttp-hide-md" style="font-size:11.5px;color:var(--ttp-muted)">Перетаскивайте уроки по сетке — изменения не применяются до подтверждения.</span>
      </div>
      <div class="ttp-planning-ctrls">
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-undo ${state.planningUndo.length ? '' : 'disabled'} title="Отменить шаг"><i class="ph ph-arrow-u-up-left"></i></button>
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-redo ${state.planningRedo.length ? '' : 'disabled'} title="Повторить"><i class="ph ph-arrow-u-up-right"></i></button>
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-shift="-60">-1ч</button>
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-shift="60">+1ч</button>
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-shift-day="1">+1 д</button>
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-list ${entries.length ? '' : 'disabled'} aria-controls="ttp-planning-drafts-popover" aria-expanded="false">Список (${entries.length}) <i class="ph ph-caret-down"></i></button>
        <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--xs" data-pm-apply ${entries.length === 0 || state.planningApplying ? 'disabled' : ''}>Применить (${entries.length})</button>
        <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-pm-clear>Выйти</button>
      </div>
    `;

    strip.querySelector('[data-pm-undo]')?.addEventListener('click', () => {
      if (!state.planningUndo.length) return;
      state.planningRedo.push([...state.planningDrafts.entries()].map(([k, v]) => [k, { ...v }]));
      restorePlanningSnap(state.planningUndo.pop());
    });
    strip.querySelector('[data-pm-redo]')?.addEventListener('click', () => {
      if (!state.planningRedo.length) return;
      state.planningUndo.push([...state.planningDrafts.entries()].map(([k, v]) => [k, { ...v }]));
      restorePlanningSnap(state.planningRedo.pop());
    });
    strip.querySelectorAll('[data-pm-shift]').forEach((b) => {
      b.addEventListener('click', () => {
        const mins = Number(b.dataset.pmShift);
        pushPlanningUndo();
        for (const d of state.planningDrafts.values()) {
          const res = shiftIsoInstant(d.nextStartIso, d.lesson.duration_minutes, 0, mins);
          d.nextStartIso = res.startIso; d.nextEndIso = res.endIso; d.error = null; d.status = 'draft';
        }
        renderPlanningStrip(); renderView();
      });
    });
    strip.querySelector('[data-pm-shift-day]')?.addEventListener('click', (b) => {
      const days = Number(b.currentTarget.dataset.pmShiftDay);
      pushPlanningUndo();
      for (const d of state.planningDrafts.values()) {
        const res = shiftIsoInstant(d.nextStartIso, d.lesson.duration_minutes, days, 0);
        d.nextStartIso = res.startIso; d.nextEndIso = res.endIso; d.error = null; d.status = 'draft';
      }
      renderPlanningStrip(); renderView();
    });
    strip.querySelector('[data-pm-list]')?.addEventListener('click', (e) => {
      e.stopPropagation();
      openPlanningDraftsPopover(e.currentTarget);
    });
    strip.querySelector('[data-pm-clear]')?.addEventListener('click', () => {
      state.planningMode = false;
      state.planningDrafts.clear();
      state.planningUndo = [];
      state.planningRedo = [];
      state.findHighlights = [];
      state.findMeta = null;
      renderAll();
    });
    strip.querySelector('[data-pm-apply]')?.addEventListener('click', applyPlanningDrafts);

    const openDraftPop = document.getElementById('ttp-planning-drafts-popover');
    if (openDraftPop && !openDraftPop.hidden && entries.length) {
      openPlanningDraftsPopover(strip.querySelector('[data-pm-list]'));
    }
  }

  function openPlanningDraftsPopover(anchor) {
    const pop = document.getElementById('ttp-planning-drafts-popover');
    if (!pop || !anchor) return;
    const entries = [...state.planningDrafts.values()];
    pop.innerHTML = `
      <div class="ttp-section-head"><h3>Очередь черновиков (${entries.length})</h3></div>
      <div class="ttp-drafts-list">
        ${entries.map((d) => {
          const np = tzParts(d.nextStartIso, state.timezone);
          const ne = tzParts(d.nextEndIso, state.timezone);
          const stP = tzParts(d.nextStartIso, d.lesson.student_timezone || 'Europe/Moscow');
          const cfl = d.error || draftHasConflict(d);
          return `
            <div class="ttp-draft-pill ${cfl ? 'is-conflict' : d.status === 'applied' ? 'is-ok' : ''}">
              <div style="min-width:0;flex:1">
                <div style="font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(d.lesson.student_name)}</div>
                <div style="font-size:11px;color:var(--ttp-ink-secondary)">${esc(formatRuDateShort(d.lesson.start_date))} ${esc(d.lesson.start_time)} → <strong>${esc(formatRuDateShort(np.date))} ${esc(np.time)}–${esc(ne.time)}</strong></div>
                <div style="font-size:10.5px;color:var(--ttp-muted)">Ученик (${esc(d.lesson.student_timezone || 'MSK')}): ${stP ? `${esc(formatRuDateShort(stP.date))} ${esc(stP.time)}` : '—'}</div>
                ${cfl ? `<div style="font-size:10.5px;color:var(--ttp-danger);font-weight:700;margin-top:2px">${esc(cfl)}</div>` : ''}
              </div>
              <div style="display:flex;gap:4px">
                <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-pm-alt="${d.lesson.lesson_id}" title="Найти свободное окно"><i class="ph ph-sparkle"></i></button>
                <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-pm-drop="${d.lesson.lesson_id}" title="Убрать из черновика"><i class="ph ph-x"></i></button>
              </div>
            </div>
          `;
        }).join('') || '<div class="ttp-empty"><p>Черновиков нет — перетащите любой урок на сетке.</p></div>'}
      </div>
    `;
    positionPopover(pop, anchor, 'right');
    pop.querySelectorAll('[data-pm-drop]').forEach((b) => {
      b.addEventListener('click', (e) => { e.stopPropagation(); pushPlanningUndo(); state.planningDrafts.delete(Number(b.dataset.pmDrop)); renderPlanningStrip(); renderView(); });
    });
    pop.querySelectorAll('[data-pm-alt]').forEach((b) => {
      b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const lid = Number(b.dataset.pmAlt);
        const d = state.planningDrafts.get(lid);
        if (!d) return;
        try {
          const res = await api('/api/schedule/find-free-slots', { method: 'POST', body: { student_id: d.lesson.student_id, duration: d.lesson.duration_minutes || 60, days_ahead: 14, limit: 30 } });
          state.findHighlights = (res.slots || []).map((sl) => ({ ...sl, draftLessonId: lid }));
          state.findMeta = { studentName: d.lesson.student_name, draftLessonId: lid };
          closePopover(pop, false);
          renderFindBanner(); renderView();
          toast(`Подсвечено ${state.findHighlights.length} альтернатив для ${d.lesson.student_name}`, 'info');
        } catch (err) { toast(err.message, 'error'); }
      });
    });
  }

  async function applyPlanningDrafts() {
    if (state.planningApplying || state.planningDrafts.size === 0) return;
    const entries = [...state.planningDrafts.values()].filter((d) => d.status !== 'applied');
    if (!entries.length) return;
    const { confirmed, value: reason } = await confirmAction({
      eyebrow: 'ПРИМЕНЕНИЕ ЧЕРНОВИКА',
      title: `Применить переносы (${entries.length} ур.)?`,
      body: 'Изменения будут проверены и сохранены на сервере последовательно по каждому занятию. Конфликтные переносы останутся в черновике для доработки.',
      chips: ['Сдвиг расписания', 'По просьбе ученика', 'Оптимизация окна'],
      inputLabel: 'Причина переноса (необязательно)',
      inputPlaceholder: 'Например: перестановка рабочего дня',
      confirmLabel: 'Применить изменения',
      danger: false,
    });
    if (!confirmed) return;

    state.planningApplying = true;
    renderPlanningStrip();
    let ok = 0, fail = 0;
    for (const d of entries) {
      try {
        await api(`/schedule/api/lesson/${d.lesson.lesson_id}/reschedule`, {
          method: 'POST',
          body: { start_time_utc: d.nextStartIso, timezone: state.timezone, ...(reason ? { reason } : {}) },
        });
        d.status = 'applied';
        d.error = null;
        ok++;
      } catch (err) {
        d.status = 'error';
        d.error = err.message || 'Отклонено сервером';
        fail++;
      }
    }
    state.planningApplying = false;
    // Remove applied entries cleanly while preserving failed drafts!
    for (const [k, v] of [...state.planningDrafts.entries()]) {
      if (v.status === 'applied') state.planningDrafts.delete(k);
    }
    toast(`Применено: ${ok}${fail ? `, требуют внимания: ${fail}` : ''}`, fail ? 'error' : 'success');
    await refreshAllData();
  }

  // =========================================================================
  // 7. CANVAS INTERACTIONS (5.2 EXACT DRAG + AUTOSCROLL + 5.3 VALIDATED RESIZE + HOVER/MENU)
  // =========================================================================
  function renderFindBanner() {
    const b = root.querySelector('[data-find-banner]');
    if (!state.findHighlights.length) { b.hidden = true; return; }
    b.hidden = false;
    b.innerHTML = `
      <span><i class="ph ph-sparkle"></i> Подсвечено свободных окон: <strong>${state.findHighlights.length}</strong>${state.findMeta?.draftLessonId ? ' — выберите окно для замены черновика' : ' — кликните на зелёное окно для назначения'}</span>
      <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-clear-find-hl>Скрыть подсветку</button>
    `;
    b.querySelector('[data-clear-find-hl]').addEventListener('click', () => { state.findHighlights = []; state.findMeta = null; renderFindBanner(); renderView(); });
  }

  function renderSubbar() {
    const bar = root.querySelector('[data-subbar]');
    const chips = root.querySelector('[data-subbar-chips]');
    const acts = root.querySelector('[data-subbar-actions]');
    const list = [];
    if (state.isAdmin && state.creatorScope !== 'mine') {
      const tid = state.creatorScope.startsWith('teacher:') ? Number(state.creatorScope.split(':')[1]) : null;
      const tMeta = tid ? state.adminTeachers.find((t) => Number(t.id) === tid) : null;
      const scopeText = state.creatorScope === 'all' ? 'Все преподаватели' : (tMeta?.name || `Преподаватель #${tid}`);
      list.push(`<span class="ttp-filter-pill"><i class="ph ph-shield-check"></i>Контекст: ${esc(scopeText)}<button type="button" data-clear-creator><i class="ph ph-x"></i></button></span>`);
    }
    if (state.filters.compareIds.size > 0) {
      list.push(`<span class="ttp-filter-pill">Сравнение учеников: ${state.filters.compareIds.size}<button type="button" data-clear-compare><i class="ph ph-x"></i></button></span>`);
    } else if (state.filters.studentId) {
      const st = state.students.find((s) => Number(s.student_id) === Number(state.filters.studentId));
      const isWithAvail = state.filters.studentContextMode === 'with_availability';
      list.push(`<span class="ttp-filter-pill">Ученик: ${esc(st?.name || state.filters.studentId)}<button type="button" data-clear-student title="Сбросить фильтр"><i class="ph ph-x"></i></button></span>`);
      list.push(`<button type="button" class="ttp-filter-pill" data-toggle-st-ctx style="cursor:pointer" title="Переключить: только ученик или с учётом вашей занятости"><i class="ph ph-${isWithAvail ? 'eye' : 'user-focus'}"></i>${isWithAvail ? 'С моей занятостью' : 'Только ученик'}</button>`);
    }
    if (state.filters.search) {
      list.push(`<span class="ttp-filter-pill">Поиск: «${esc(state.filters.search)}»<button type="button" data-clear-search><i class="ph ph-x"></i></button></span>`);
    }
    bar.hidden = list.length === 0;
    chips.innerHTML = list.join('');
    acts.innerHTML = '';
    chips.querySelector('[data-clear-creator]')?.addEventListener('click', () => { setCreatorScope('mine'); });
    chips.querySelector('[data-clear-compare]')?.addEventListener('click', () => { state.filters.compareIds.clear(); renderAll(); });
    chips.querySelector('[data-clear-student]')?.addEventListener('click', () => { state.filters.studentId = null; renderAll(); });
    chips.querySelector('[data-toggle-st-ctx]')?.addEventListener('click', () => {
      state.filters.studentContextMode = state.filters.studentContextMode === 'with_availability' ? 'only_student' : 'with_availability';
      renderAll();
    });
    chips.querySelector('[data-clear-search]')?.addEventListener('click', () => { state.filters.search = ''; renderAll(); });
  }

  function renderDockMiniCal() {
    const mc = root.querySelector('[data-dock-minical]');
    if (!mc) return;
    const baseDt = parseIsoDate(`${state.miniCalMonth || state.focusedDate.slice(0, 7)}-01`);
    const y = baseDt.getUTCFullYear(), m = baseDt.getUTCMonth();
    const first = new Date(Date.UTC(y, m, 1, 12));
    const startIso = addDays(formatIsoDate(first), -((first.getUTCDay() + 6) % 7));
    const ws = weekStartOf(state.focusedDate), we = addDays(ws, 6);
    const busyDates = new Set();
    for (const l of state.lessons) if (l.status !== 'cancelled') busyDates.add(l.start_date);
    for (const t of state.tasks) if (t.planned_on && t.status !== 'completed') busyDates.add(t.planned_on);

    const cells = Array.from({ length: 42 }, (_, i) => {
      const iso = addDays(startIso, i), dt = parseIsoDate(iso), wd = weekdayIndex(iso);
      const isOther = dt.getUTCMonth() !== m, isSel = iso === state.focusedDate, isToday = iso === state.todayIso;
      const inRange = state.view === 'week' && iso >= ws && iso <= we;
      const hasItems = busyDates.has(iso);
      return `<button type="button" class="ttp-mini-day ${isOther ? 'is-outside' : ''} ${wd >= 5 ? 'is-weekend' : ''} ${inRange ? 'is-in-range' : ''} ${isToday ? 'is-today' : ''} ${isSel ? 'is-selected' : ''} ${hasItems ? 'has-items' : ''}" data-mc-day="${iso}">${dt.getUTCDate()}</button>`;
    });

    mc.innerHTML = `
      <div class="ttp-mini-head">
        <strong class="ttp-mini-title">${RU_MONTHS[m]} ${y}</strong>
        <div style="display:flex;gap:2px">
          <button type="button" class="ttp-btn ttp-btn--icon ttp-btn--ghost ttp-btn--xs" data-mc-prev aria-label="Предыдущий месяц"><i class="ph ph-caret-left"></i></button>
          <button type="button" class="ttp-btn ttp-btn--icon ttp-btn--ghost ttp-btn--xs" data-mc-next aria-label="Следующий месяц"><i class="ph ph-caret-right"></i></button>
        </div>
      </div>
      <div class="ttp-mini-weekdays">${RU_WD_SHORT.map((w, i) => `<span class="${i >= 5 ? 'is-weekend' : ''}">${w}</span>`).join('')}</div>
      <div class="ttp-mini-grid">${cells.join('')}</div>
    `;
    mc.querySelector('[data-mc-prev]').addEventListener('click', () => {
      const p = new Date(Date.UTC(y, m - 1, 1, 12));
      state.miniCalMonth = `${p.getUTCFullYear()}-${pad2(p.getUTCMonth() + 1)}`;
      renderDockMiniCal();
    });
    mc.querySelector('[data-mc-next]').addEventListener('click', () => {
      const p = new Date(Date.UTC(y, m + 1, 1, 12));
      state.miniCalMonth = `${p.getUTCFullYear()}-${pad2(p.getUTCMonth() + 1)}`;
      renderDockMiniCal();
    });
    mc.querySelectorAll('[data-mc-day]').forEach((b) => b.addEventListener('click', () => {
      state.focusedDate = b.dataset.mcDay;
      state.miniCalMonth = state.focusedDate.slice(0, 7);
      refreshAllData();
    }));
  }

  function captureWorkspaceScroll() {
    const sa = state.scrollAnchor;
    const curPanel = root.querySelector(`[data-view-panel="${state.view}"]`);
    const scroller = curPanel && !curPanel.hidden ? curPanel.querySelector('[data-grid-scroll]') : null;
    if (scroller && (state.view === 'week' || state.view === 'day')) {
      const startHr = Number(scroller.dataset.renderedStartHr ?? (state.hoursRange === 'full' ? 0 : 8));
      const zoomPx = Number(scroller.dataset.renderedZoomPx ?? state.zoomPx);
      sa.gridScrollPx = scroller.scrollTop;
      sa.startHr = startHr;
      sa.zoomPx = zoomPx;
      sa.gridTopMinute = startHr * 60 + (scroller.scrollTop / Math.max(1, zoomPx)) * 60;
      sa.initialized = true;
    }
    root.querySelectorAll('.ttp-dock-pane').forEach((p) => {
      if (!p.hidden) sa.dockPanes[p.dataset.dockPane] = p.scrollTop;
    });
    const inspBody = root.querySelector('[data-inspector-body]');
    if (inspBody) sa.inspectorTop = inspBody.scrollTop;
    const agList = root.querySelector('[data-view-panel="agenda"] .ttp-agenda-list');
    if (agList) sa.agendaTop = agList.scrollTop;
    const daySide = root.querySelector('.ttp-day-side');
    if (daySide) sa.daySideTop = daySide.scrollTop;
    const agInp = root.querySelector('[data-ag-search]');
    if (agInp && document.activeElement === agInp) {
      sa.focusSel = { attr: 'data-ag-search', start: agInp.selectionStart, end: agInp.selectionEnd };
    }
  }

  function restoreDockScroll() {
    root.querySelectorAll('.ttp-dock-pane').forEach((p) => {
      const saved = state.scrollAnchor.dockPanes[p.dataset.dockPane];
      if (!p.hidden && typeof saved === 'number' && saved > 0) {
        p.scrollTop = Math.min(saved, Math.max(0, p.scrollHeight - p.clientHeight));
      }
    });
  }

  function renderDock() {
    captureWorkspaceScroll();
    root.style.setProperty('--ttp-dock-w', `${state.dockWidth}px`);
    root.classList.toggle('is-dock-collapsed', !state.dockOpen);
    root.querySelector('[data-action="toggle-dock"]')?.setAttribute('aria-expanded', String(state.dockOpen));
    const scrim = root.querySelector('[data-dock-scrim]');
    if (scrim) scrim.hidden = !(state.dockOpen && window.innerWidth <= 1240);

    root.querySelector('[data-students-count]').textContent = String(state.students.length);
    const activeCount = state.tasks.filter((t) => t.status === 'active').length;
    root.querySelector('[data-inbox-count]').textContent = String(activeCount);

    renderDockMiniCal();

    // Personal Calendars with Error Retry & Custom IV.3 Color Toggle
    const calWrap = root.querySelector('[data-personal-calendars]');
    if (calWrap) {
      if (state.loadErrors.personalCalendars) {
        calWrap.innerHTML = `<div class="ttp-conflict-banner ttp-conflict-banner--danger">${esc(state.loadErrors.personalCalendars)}</div>`;
      } else {
        calWrap.innerHTML = state.calendars.map((c) => {
          const cnt = state.calendarItems.filter((it) => Number(it.relations?.calendar_id || it.metadata?.calendar_id || it.calendar_id) === Number(c.id)).length;
          const calHex = resolveColorHex(c.color || c.color_token, '#0284c7');
          return `
            <div class="ttp-cal-row">
              <label class="ttp-cal-label">
                <input type="checkbox" class="ttp-cal-toggle" style="--cal-color:${esc(calHex)}" data-cal-id="${c.id}" ${!state.hiddenCalendarIds.has(Number(c.id)) ? 'checked' : ''}>
                <span class="ttp-cal-name">${esc(c.name)}</span>
                ${cnt ? `<span class="ttp-cal-count">${cnt}</span>` : ''}
              </label>
              <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs ttp-cal-edit" data-cal-edit="${c.id}" title="Настроить или удалить календарь" aria-label="Настроить календарь ${esc(c.name)}"><i class="ph ph-sliders-horizontal"></i></button>
            </div>
          `;
        }).join('') || `<div style="font-size:12px;color:var(--ttp-muted)">Личных календарей нет</div>`;
        calWrap.querySelectorAll('[data-cal-id]').forEach((cb) => cb.addEventListener('change', () => {
          const id = Number(cb.dataset.calId);
          if (cb.checked) state.hiddenCalendarIds.delete(id); else state.hiddenCalendarIds.add(id);
          safeStorageJsonSet('ttp_hidden_cals', [...state.hiddenCalendarIds]);
          renderView();
        }));
        calWrap.querySelectorAll('[data-cal-edit]').forEach((btn) => btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const cal = state.calendars.find((x) => Number(x.id) === Number(btn.dataset.calEdit));
          if (cal) openPersonalComposer('calendar_edit', { calendar: cal });
        }));
      }
    }

    // Students Tab (Workflow 2 — Clean Compact Cards, Hover Quick Actions)
    const stWrap = root.querySelector('[data-student-list]');
    if (stWrap) {
      const q = state.studentSearch.trim().toLowerCase();
      const nowIso = new Date().toISOString();
      const filtered = state.students.filter((s) => {
        const subs = studentSubjectsOf(s);
        const matchesQ = !q || `${s.name} ${subs.join(' ')}`.toLowerCase().includes(q);
        if (!matchesQ) return false;
        if (state.studentChip === 'attention') return state.homework.some((h) => Number(h.student_id) === Number(s.student_id) && ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'].includes(h.status));
        if (state.studentChip === 'recurring') return state.series.some((sr) => Number(sr.student_id) === Number(s.student_id));
        return true;
      }).sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), 'ru'));

      const clearSearchBtn = root.querySelector('[data-student-search-clear]');
      if (clearSearchBtn) clearSearchBtn.hidden = !q;
      const metaEl = root.querySelector('[data-student-search-meta]');
      if (metaEl) {
        metaEl.hidden = !(q || state.studentChip !== 'all');
        if (!metaEl.hidden) metaEl.textContent = `Найдено: ${filtered.length} из ${state.students.length}`;
      }

      stWrap.innerHTML = filtered.map((s) => {
        const sid = Number(s.student_id);
        const subs = studentSubjectsOf(s);
        const stLessons = state.lessons.filter((l) => Number(l.student_id) === sid);
        const nextL = stLessons.filter((l) => l.status === 'planned' && l.start_iso >= nowIso).sort((a, b) => a.start_iso.localeCompare(b.start_iso))[0];
        const hasSeries = state.series.some((sr) => Number(sr.student_id) === sid);
        const hasAttn = state.homework.some((h) => Number(h.student_id) === sid && ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'].includes(h.status));
        const isFiltered = Number(state.filters.studentId) === sid || state.filters.compareIds.has(sid);
        const subjDisplay = subs.length > 1 ? subs.join(' / ') : primarySubject(s);
        return `
          <div class="ttp-student-card ${isFiltered ? 'is-filtered' : ''}" data-student-card="${sid}">
            <span class="ttp-avatar" style="background:${studentColor(sid)}">${esc(initialsOf(s.name))}</span>
            <div class="ttp-student-meta">
              <div class="ttp-student-name">
                <span>${esc(s.name)}</span>
                ${hasSeries ? '<i class="ph ph-arrows-clockwise" title="Регулярная серия" style="color:var(--ttp-accent);font-size:11px"></i>' : ''}
                ${hasAttn ? '<span class="ttp-attn-dot" title="ДЗ на проверке"></span>' : ''}
              </div>
              <div class="ttp-student-sub">${esc(subjDisplay)}${nextL ? ` · ${formatRuDateShort(nextL.start_date)} ${nextL.start_time}` : ''}</div>
            </div>
            <div class="ttp-student-hover-acts">
              <button type="button" class="ttp-icon-mini" data-st-compare="${sid}" title="Фильтр / сравнение расписания"><i class="ph ph-funnel${isFiltered ? '-x' : ''}"></i></button>
              <button type="button" class="ttp-icon-mini" data-st-find="${sid}" title="Найти свободное окно"><i class="ph ph-sparkle"></i></button>
              <button type="button" class="ttp-icon-mini" data-st-quick="${sid}" title="Назначить урок"><i class="ph ph-plus"></i></button>
            </div>
          </div>
        `;
      }).join('') || `<div class="ttp-empty"><i class="ph ph-users"></i><h4>Ученики не найдены</h4><p>Измените поисковый запрос или фильтр.</p>${q ? '<button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-st-reset-search>Сбросить поиск</button>' : ''}</div>`;
      stWrap.querySelector('[data-st-reset-search]')?.addEventListener('click', () => {
        state.studentSearch = '';
        const inp = root.querySelector('[data-student-search]');
        if (inp) inp.value = '';
        renderDock();
      });

      root.querySelector('[data-action="clear-student-filter"]').hidden = !state.filters.studentId && state.filters.compareIds.size === 0;

      stWrap.querySelectorAll('[data-student-card]').forEach((card) => {
        const sid = Number(card.dataset.studentCard);
        card.addEventListener('mouseenter', () => {
          state.hoveredStudentId = sid;
          root.querySelectorAll('.ttp-event[data-lesson-id]').forEach((evEl) => {
            const matches = Number(evEl.dataset.studentId) === sid;
            evEl.classList.toggle('is-student-glow', matches);
            evEl.classList.toggle('is-dimmed', !matches);
          });
        });
        card.addEventListener('mouseleave', () => {
          state.hoveredStudentId = null;
          root.querySelectorAll('.ttp-event').forEach((evEl) => evEl.classList.remove('is-student-glow', 'is-dimmed'));
        });

        // Drag student card onto Week/Day grid -> Quick Composer draft (touch uses tap -> Inspector cleanly without hijacking scroll)
        card.addEventListener('pointerdown', (ev) => {
          if (ev.target.closest('button')) return;
          const isTouch = ev.pointerType === 'touch';
          const sx = ev.clientX, sy = ev.clientY;
          const dockPane = card.closest('.ttp-dock-pane');
          const startDockScroll = dockPane ? dockPane.scrollTop : 0;
          let dragging = false, ghost = null;
          const onMove = (mv) => {
            if (isTouch) return;
            if (!dragging && Math.hypot(mv.clientX - sx, mv.clientY - sy) > 8) {
              dragging = true;
              ghost = document.createElement('div');
              ghost.className = 'ttp-toast';
              ghost.style.position = 'fixed'; ghost.style.zIndex = '450'; ghost.style.pointerEvents = 'none';
              ghost.textContent = `+ Назначить: ${state.students.find((x) => Number(x.student_id) === sid)?.name || ''}`;
              document.body.appendChild(ghost);
            }
            if (ghost) { ghost.style.left = `${mv.clientX + 12}px`; ghost.style.top = `${mv.clientY + 12}px`; }
          };
          const onUp = (up) => {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            if (ghost) ghost.remove();
            if (!dragging) {
              if (isTouch && (Math.hypot(up.clientX - sx, up.clientY - sy) > 10 || (dockPane && Math.abs(dockPane.scrollTop - startDockScroll) > 6))) return;
              const stObj = state.students.find((x) => Number(x.student_id) === sid);
              if (stObj) { state.selectedItem = { kind: 'student', id: sid, data: stObj }; state.inspectorOpen = true; renderInspector(); }
              return;
            }
            const cols = [...root.querySelectorAll('.ttp-day-col')];
            const col = cols.find((c) => { const r = c.getBoundingClientRect(); return up.clientX >= r.left && up.clientX <= r.right && up.clientY >= r.top && up.clientY <= r.bottom; });
            if (col) {
              const startHr = state.hoursRange === 'work' ? 8 : 0;
              const endHr = state.hoursRange === 'work' ? 22 : 24;
              const relY = Math.max(0, up.clientY - col.getBoundingClientRect().top);
              const snappedMin = Math.max(startHr * 60, Math.min(endHr * 60 - 15, Math.round(((relY / state.zoomPx) * 60 + startHr * 60) / 15) * 15));
              const hm = hmFromMinutes(snappedMin);
              openQuickComposer({ getBoundingClientRect: () => ({ left: up.clientX, right: up.clientX, top: up.clientY, bottom: up.clientY }) }, { student_id: sid, date: col.dataset.date, start_time: hm, duration: state.lastDuration });
            }
          };
          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
        });
      });

      stWrap.querySelectorAll('[data-st-compare]').forEach((b) => b.addEventListener('click', (e) => {
        e.stopPropagation();
        const sid = Number(b.dataset.stCompare);
        if (state.filters.compareIds.has(sid)) state.filters.compareIds.delete(sid);
        else state.filters.compareIds.add(sid);
        state.filters.studentId = null;
        renderAll();
      }));
      stWrap.querySelectorAll('[data-st-find]').forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); openFindTimeStudio(Number(b.dataset.stFind)); }));
      stWrap.querySelectorAll('[data-st-quick]').forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); openLessonStudio({ student_id: Number(b.dataset.stQuick) }); }));
    }

    // Inbox Tab (Defect 5.7 + Workflow 8: unscheduled Inbox vs Scheduled vs Done)
    const inboxWrap = root.querySelector('[data-inbox-list]');
    if (inboxWrap) {
      if (state.loadErrors.tasks) {
        inboxWrap.innerHTML = `<div class="ttp-conflict-banner ttp-conflict-banner--danger">${esc(state.loadErrors.tasks)}</div>`;
      } else {
        const list = state.tasks.filter((t) => {
          const isDone = t.status === 'completed' || t.status === 'done';
          if (state.inboxFilter === 'done') return isDone;
          if (state.inboxFilter === 'scheduled') return !isDone && Boolean(t.planned_on);
          return !isDone && !t.planned_on;
        });
        inboxWrap.innerHTML = list.map((t) => `
          <div class="ttp-task-row ${(t.status === 'completed' || t.status === 'done') ? 'is-done' : ''}" data-task-id="${t.id}">
            <button type="button" class="ttp-task-check" data-toggle-task="${t.id}" aria-label="Отметить выполненным"></button>
            <div class="ttp-task-main">
              <div class="ttp-task-title">${esc(t.title)}</div>
              <div class="ttp-task-sub">${t.planned_on ? `<span>${esc(formatRuDateHuman(t.planned_on))}</span>` : '<span>Без даты</span>'}${Array.isArray(t.checklist) && t.checklist.length ? `<span>· ${t.checklist.filter((c) => c.done).length}/${t.checklist.length}</span>` : ''}</div>
            </div>
            <div class="ttp-task-actions">
              <button type="button" class="ttp-icon-mini" data-plan-task="${t.id}" title="Выделить время в календаре"><i class="ph ph-calendar-plus"></i></button>
              <button type="button" class="ttp-icon-mini" data-del-task="${t.id}" title="В корзину"><i class="ph ph-trash"></i></button>
            </div>
          </div>
        `).join('') || `<div class="ttp-empty"><i class="ph ph-check-circle"></i><h4>Список пуст</h4><p>Добавьте задачу выше — она попадёт прямо сюда.</p></div>`;

        inboxWrap.querySelectorAll('[data-task-id]').forEach((row) => row.addEventListener('click', (e) => {
          if (e.target.closest('button')) return;
          const task = state.tasks.find((x) => x.id === Number(row.dataset.taskId));
          if (task) { state.selectedItem = { kind: 'task', id: `task:${task.id}`, data: task }; state.inspectorOpen = true; renderInspector(); }
        }));
        inboxWrap.querySelectorAll('[data-toggle-task]').forEach((b) => b.addEventListener('click', async () => {
          const task = state.tasks.find((x) => x.id === Number(b.dataset.toggleTask));
          if (!task) return;
          const isDone = task.status === 'completed' || task.status === 'done';
          try {
            const res = await api(`/api/timespace/tasks/${task.id}`, { method: 'PATCH', body: { status: isDone ? 'active' : 'completed', revision: task.revision } });
            if (res?.item && state.selectedItem?.kind === 'task' && Number(state.selectedItem.data?.id) === Number(task.id)) {
              state.selectedItem.data = res.item;
            }
            await refreshAllData();
          } catch (err) { toast(err.message, 'error'); }
        }));
        inboxWrap.querySelectorAll('[data-plan-task]').forEach((b) => b.addEventListener('click', () => {
          const task = state.tasks.find((x) => x.id === Number(b.dataset.planTask));
          if (task) openPersonalComposer('task_block', { task_id: task.id, title: task.title, date: state.focusedDate, start_time: '12:00', duration: 45 });
        }));
        inboxWrap.querySelectorAll('[data-del-task]').forEach((b) => b.addEventListener('click', async () => {
          const tid = Number(b.dataset.delTask);
          await api(`/api/timespace/task/${tid}`, { method: 'DELETE' });
          toast('Задача в корзине', 'info', { label: 'Вернуть', onClick: async () => { await api(`/api/timespace/task/${tid}/restore`, { method: 'POST', body: {} }); refreshAllData(); } });
          await refreshAllData();
        }));
      }
    }
    restoreDockScroll();
  }

  function renderEventCardHtml(blk, colStartHr, colEndHr) {
    const minVis = colStartHr * 60, maxVis = colEndHr * 60;
    const visStart = Math.max(minVis, blk.startMin), visEnd = Math.min(maxVis, blk.endMin);
    const topPx = ((visStart - minVis) / 60) * state.zoomPx;
    const heightPx = Math.max(22, ((visEnd - visStart) / 60) * state.zoomPx);
    const topInset = visStart <= minVis ? 2 : 0;
    const bottomInset = visEnd >= maxVis ? 2 : 0;
    const safeTopPx = topPx + topInset;
    const safeHeightPx = Math.max(20, heightPx - topInset - bottomInset);
    const widthPct = 100 / (blk._cols || 1);
    const leftPct = (blk._col || 0) * widthPct;
    const compact = heightPx < 54;
    const rich = heightPx >= 76;
    const isNarrow = (blk._cols || 1) >= 2;

    let themeClass = 'ttp-event--personal';
    let customStyle = '';
    if (blk.kind === 'lesson') {
      themeClass = `ttp-event--${blk.status || 'planned'}`;
      if (state.colorMode === 'student') customStyle = `border-left-color:${studentColor(blk.data.student_id)};`;
      else if (state.colorMode === 'subject') {
        const subHash = [...String(blk.data.subject || 'Инф')].reduce((a, c) => a + c.charCodeAt(0), 0);
        customStyle = `border-left-color:${STUDENT_PALETTE[subHash % STUDENT_PALETTE.length]};`;
      }
    } else if (blk.kind === 'planned_task_block') themeClass = 'ttp-event--task_block';
    else if (blk.kind === 'reminder_cluster') themeClass = 'ttp-event--reminder_cluster is-compact';
    else if (blk.kind === 'reminder') themeClass = 'ttp-event--reminder_pin';
    else if (blk.kind === 'study_session') {
      themeClass = 'ttp-event--task_block';
      customStyle = `border-left-color:#169464;`;
    } else if (blk.kind === 'personal_event') {
      const calId = blk.data?.relations?.calendar_id;
      const cal = state.calendars.find((c) => Number(c.id) === Number(calId));
      const pHex = resolveColorHex(blk.data?.metadata?.color_token || blk.data?.category || cal?.color_token, '#0284c7');
      customStyle = `border-left-color:${pHex};background:color-mix(in srgb, ${pHex} 11%, #ffffff);`;
    }

    if (blk.kind === 'reminder_cluster') {
      state.reminderClusters = state.reminderClusters || {};
      state.reminderClusters[blk.id] = blk.clusterItems || [];
    }

    if (blk._cancelledOverlaps && blk._cancelledOverlaps.length) {
      state.cancelledOverlaps = state.cancelledOverlaps || {};
      state.cancelledOverlaps[blk.id] = blk._cancelledOverlaps;
    }
    const cancelledOvCount = blk._cancelledOverlaps ? blk._cancelledOverlaps.length : 0;
    const canResize = Boolean(blk.capabilities?.resize);
    const isSel = state.selectedItem?.id === blk.id;

    return `
      <div class="ttp-event ${themeClass} ${compact ? 'is-compact' : ''} ${isNarrow ? 'is-narrow' : ''} ${isSel ? 'is-selected' : ''} ${blk.isSourceGhost ? 'is-source-ghost' : ''} ${blk.isDraftMoved ? 'is-draft-moved' : ''} ${blk._isConflict ? 'is-conflict' : ''} ${blk.isCancelledCard ? 'is-cancelled-muted' : ''}"
           data-block-id="${esc(blk.id)}"
           data-block-kind="${esc(blk.kind)}"
           ${blk.lessonId ? `data-lesson-id="${blk.lessonId}" data-student-id="${blk.data.student_id}"` : ''}
           style="top:${safeTopPx}px;height:${safeHeightPx}px;left:calc(${leftPct}% + 4px);width:calc(${widthPct}% - 8px);${customStyle}">
        <div class="ttp-event-head">
          <span class="ttp-event-title">${esc(blk.title)}</span>
          <span class="ttp-event-icons">
            ${cancelledOvCount ? `<button type="button" class="ttp-cancelled-pill" data-open-cancelled-list="${esc(blk.id)}" title="Отменённые уроки в этом интервале (${cancelledOvCount})"><i class="ph ph-prohibit"></i><span>${cancelledOvCount} отм.</span></button>` : ''}
            ${blk.isDraftMoved ? '<span class="ttp-badge ttp-badge--accent" style="padding:0 4px;font-size:9px;height:15px">Черновик</span>' : ''}
            ${blk.data?.is_recurring ? '<i class="ph ph-arrows-clockwise" title="Регулярная серия"></i>' : ''}
            ${blk._isConflict ? '<i class="ph ph-warning-circle" style="color:var(--ttp-danger)" title="Пересечение по времени"></i>' : ''}
          </span>
        </div>
        <div class="ttp-event-time">${esc(blk.timeLabel)}</div>
        ${!compact && !isNarrow ? `<div class="ttp-event-sub">${esc(blk.sub)}</div>` : ''}
        ${rich && !isNarrow && blk.kind === 'lesson' ? `<div class="ttp-event-foot">${esc(statusLabel(blk.status))} · ${blk.data.duration_minutes || 60}м</div>` : ''}
        ${!blk.isSourceGhost && !isNarrow ? `
          <div class="ttp-event-hover-bar">
            ${blk.kind === 'lesson' && blk.status === 'cancelled' && blk.capabilities?.delete ? `<button type="button" class="ttp-hover-btn" data-hv-del="${blk.lessonId}" title="Удалить отменённый урок"><i class="ph ph-trash"></i></button>` : ''}
            ${blk.kind === 'lesson' && blk.status !== 'cancelled' && blk.capabilities?.move ? `<button type="button" class="ttp-hover-btn" data-hv-resched="${blk.lessonId}" title="Перенести"><i class="ph ph-clock-clockwise"></i></button>` : ''}
            ${blk.kind === 'lesson' && blk.status !== 'cancelled' ? `<button type="button" class="ttp-hover-btn" data-hv-dup="${blk.lessonId}" title="Ещё урок"><i class="ph ph-copy"></i></button>` : ''}
            ${blk.kind === 'lesson' && blk.status !== 'cancelled' && blk.data?.room_url ? `<a href="${esc(blk.data.room_url)}" class="ttp-hover-btn" title="Войти в комнату"><i class="ph ph-video-camera"></i></a>` : ''}
          </div>
        ` : ''}
        ${canResize && !blk.isSourceGhost ? '<div class="ttp-event-resize" data-resize-handle></div>' : ''}
      </div>
    `;
  }

  function renderAvailabilityBandsHtml(dateIso, startHr, endHr) {
    if ((!state.layers.availability || state.availStyle === 'off') && !state.layers.exceptions && !state.findHighlights.length) return '';
    let html = '';
    const wd = weekdayIndex(dateIso);
    const exc = state.exceptions.find((e) => e.exception_date === dateIso);
    if (state.layers.availability && state.availStyle !== 'off' && state.availability.length > 0) {
      const wins = state.availability.filter((a) => Number(a.weekday) === wd);
      if (!wins.length) html += `<div class="ttp-avail-band ttp-avail-band--off" style="top:0;bottom:0"></div>`;
      else {
        // Softly tint non-working gaps while keeping working hours crisp white!
        const sorted = [...wins].sort((a, b) => minutesFromHm(a.start_time) - minutesFromHm(b.start_time));
        let cur = startHr * 60;
        const limit = endHr * 60;
        for (const w of sorted) {
          const s = Math.max(cur, minutesFromHm(w.start_time)), e = Math.min(limit, minutesFromHm(w.end_time));
          if (s > cur) html += `<div class="ttp-avail-band ttp-avail-band--off" style="top:${((cur - startHr * 60) / 60) * state.zoomPx}px;height:${((s - cur) / 60) * state.zoomPx}px"></div>`;
          if (e > s) html += `<div class="ttp-avail-band ttp-avail-band--work" style="top:${((s - startHr * 60) / 60) * state.zoomPx}px;height:${((e - s) / 60) * state.zoomPx}px"></div>`;
          cur = Math.max(cur, e);
        }
        if (cur < limit) html += `<div class="ttp-avail-band ttp-avail-band--off" style="top:${((cur - startHr * 60) / 60) * state.zoomPx}px;height:${((limit - cur) / 60) * state.zoomPx}px"></div>`;
      }
    }
    if (state.layers.exceptions && exc) {
      if (exc.exception_type === 'unavailable') html += `<div class="ttp-avail-band ttp-avail-band--exception" style="top:0;bottom:0"></div>`;
      else if (exc.start_time && exc.end_time) {
        const s = Math.max(startHr * 60, minutesFromHm(exc.start_time)), e = Math.min(endHr * 60, minutesFromHm(exc.end_time));
        if (e > s) html += `<div class="ttp-avail-band ttp-avail-band--work" style="top:${((s - startHr * 60) / 60) * state.zoomPx}px;height:${((e - s) / 60) * state.zoomPx}px"></div>`;
      }
    }
    for (const hl of state.findHighlights) {
      if (hl.date !== dateIso) continue;
      const s = Math.max(startHr * 60, minutesFromHm(hl.start_time)), e = Math.min(endHr * 60, minutesFromHm(hl.end_time));
      if (e > s) html += `<div class="ttp-find-highlight" data-pick-hl="${esc(hl.date)}|${esc(hl.start_time)}|${hl.duration || 60}|${hl.draftLessonId || ''}" style="top:${((s - startHr * 60) / 60) * state.zoomPx}px;height:${Math.max(20, ((e - s) / 60) * state.zoomPx)}px">+ ${esc(hl.start_time)}</div>`;
    }
    return html;
  }

  // Exact Drag & Drop (Defect 5.2) + Validated Resize (Defect 5.3) + Quick Peek + Context Menu + Hover Pill
  function attachGridInteractions(panelEl, dates, startHr, endHr) {
    const scroller = panelEl.querySelector('[data-grid-scroll]');
    const cols = [...panelEl.querySelectorAll('.ttp-day-col')];

    // Hover action bar clicks
    panelEl.querySelectorAll('[data-hv-del]').forEach((b) => b.addEventListener('pointerdown', (e) => e.stopPropagation()));
    panelEl.querySelectorAll('[data-hv-del]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      const l = state.lessons.find((x) => Number(x.lesson_id) === Number(b.dataset.hvDel));
      if (l) deleteLessonWithConfirm(l);
    }));
    panelEl.querySelectorAll('[data-open-cancelled-list]').forEach((b) => b.addEventListener('pointerdown', (e) => e.stopPropagation()));
    panelEl.querySelectorAll('[data-open-cancelled-list]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      const bid = b.dataset.openCancelledList;
      const list = (state.cancelledOverlaps && state.cancelledOverlaps[bid]) || [];
      if (!list.length) return;
      openCustomSelect(
        b,
        list.map((cl) => ({
          value: cl.lesson_id,
          label: `${cl.student_name || 'Ученик'} · ${cl.start_time || ''}–${cl.end_time || ''}`,
          meta: cl.last_cancel_reason ? `Отменён: ${cl.last_cancel_reason}` : 'Отменённый урок (открыть)',
        })),
        '',
        (val) => {
          const picked = list.find((cl) => Number(cl.lesson_id) === Number(val));
          if (picked) {
            state.selectedItem = { kind: 'lesson', id: picked.lesson_id, data: picked };
            state.inspectorOpen = true;
            renderInspector();
          }
        }
      );
    }));
    panelEl.querySelectorAll('[data-hv-resched]').forEach((b) => b.addEventListener('pointerdown', (e) => e.stopPropagation()));
    panelEl.querySelectorAll('[data-hv-resched]').forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); openRescheduleStudio(Number(b.dataset.hvResched)); }));
    panelEl.querySelectorAll('[data-hv-dup]').forEach((b) => b.addEventListener('pointerdown', (e) => e.stopPropagation()));
    panelEl.querySelectorAll('[data-hv-dup]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      const l = state.lessons.find((x) => Number(x.lesson_id) === Number(b.dataset.hvDup));
      if (l) openLessonStudio({ student_id: l.student_id, subject: l.subject, exam_course_id: l.exam_course_id, duration: l.duration_minutes });
    }));
    panelEl.querySelectorAll('.ttp-hover-btn[href]').forEach((a) => a.addEventListener('pointerdown', (e) => e.stopPropagation()));

    // Find a Time highlight clicks directly on grid!
    panelEl.querySelectorAll('[data-pick-hl]').forEach((hlEl) => {
      hlEl.addEventListener('pointerdown', (e) => e.stopPropagation());
      hlEl.addEventListener('click', (e) => {
        e.stopPropagation();
        const [d, t, durStr, draftLid] = hlEl.dataset.pickHl.split('|');
        const dur = Number(durStr || 60);
        if (draftLid) {
          const l = state.lessons.find((x) => Number(x.lesson_id) === Number(draftLid));
          if (l) {
            const sUtc = localToUtcIso(d, t, state.timezone);
            const eUtc = new Date(Date.parse(sUtc) + dur * 60000).toISOString().replace('.000Z', 'Z');
            stageLessonDraft(l, sUtc, eUtc);
            state.findHighlights = []; state.findMeta = null; renderFindBanner();
            toast(`Черновик перенесён на ${d} ${t}`, 'success');
            return;
          }
        }
        openQuickComposer(hlEl, { student_id: state.findMeta?.studentId || state.filters.studentId, date: d, start_time: t, duration: dur });
      });
    });

    // Empty grid hover indicator
    cols.forEach((col) => {
      let hoverPill = null;
      col.addEventListener('mousemove', (ev) => {
        if (ev.target.closest('.ttp-event, .ttp-find-highlight')) { if (hoverPill) hoverPill.style.display = 'none'; return; }
        if (!hoverPill) { hoverPill = document.createElement('div'); hoverPill.className = 'ttp-hover-slot-pill'; col.appendChild(hoverPill); }
        const relY = Math.max(0, ev.clientY - col.getBoundingClientRect().top);
        const mins = Math.round(((relY / state.zoomPx) * 60 + startHr * 60) / 15) * 15;
        hoverPill.style.display = 'block';
        hoverPill.style.top = `${((mins - startHr * 60) / 60) * state.zoomPx + 2}px`;
        hoverPill.textContent = `+ ${hmFromMinutes(mins)}`;
      });
      col.addEventListener('mouseleave', () => { if (hoverPill) hoverPill.style.display = 'none'; });
    });

    // Card Interactions: Click (Quick Peek), ContextMenu, Drag (5.2), Resize (5.3)
    panelEl.querySelectorAll('.ttp-event').forEach((card) => {
      const blockId = card.dataset.blockId;
      const blockKind = card.dataset.blockKind;
      const lessonId = card.dataset.lessonId ? Number(card.dataset.lessonId) : null;

      card.addEventListener('contextmenu', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        openBlockContextMenu(ev.clientX, ev.clientY, blockId);
      });

      card.addEventListener('pointerdown', (ev) => {
        if (ev.button !== 0) return;
        const isResize = Boolean(ev.target.closest('[data-resize-handle]'));
        const blkObj = buildDayBlocks(card.closest('.ttp-day-col').dataset.date).find((b) => b.id === blockId);
        if (!blkObj || blkObj.isSourceGhost) return;

        // 5.3 Resize
        if (isResize) {
          if (!blkObj.capabilities?.resize) return;
          ev.stopPropagation();
          try { card.setPointerCapture(ev.pointerId); } catch (_) {}
          const col = card.closest('.ttp-day-col');
          let newEndMin = blkObj.endMin;
          let cancelled = false;
          const ghost = document.createElement('div');
          ghost.className = 'ttp-drag-ghost';
          col.appendChild(ghost);
          const updateGhost = () => {
            const dur = Math.max(15, newEndMin - blkObj.startMin);
            ghost.style.top = `${((blkObj.startMin - startHr * 60) / 60) * state.zoomPx}px`;
            ghost.style.height = `${Math.max(20, (dur / 60) * state.zoomPx)}px`;
            ghost.textContent = `${hmFromMinutes(blkObj.startMin)}–${hmFromMinutes(blkObj.startMin + dur)} (${dur} мин)`;
          };
          updateGhost();
          const onEsc = (k) => { if (k.key === 'Escape') { cancelled = true; cleanupResize(); } };
          const onMove = (mv) => {
            const relY = Math.max(0, mv.clientY - col.getBoundingClientRect().top);
            newEndMin = Math.max(blkObj.startMin + 15, Math.min(24 * 60, Math.round(((relY / state.zoomPx) * 60 + startHr * 60) / 15) * 15));
            updateGhost();
          };
          const cleanupResize = () => {
            window.removeEventListener('keydown', onEsc);
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            window.removeEventListener('pointercancel', onCancel);
            ghost.remove();
          };
          const onCancel = () => { cancelled = true; cleanupResize(); };
          const onUp = async () => {
            cleanupResize();
            if (cancelled || newEndMin === blkObj.endMin) return;
            const newDur = Math.max(15, newEndMin - blkObj.startMin);
            try {
              if (blockKind === 'lesson' && lessonId) {
                await api(`/api/schedule/update_lesson/${lessonId}`, { method: 'POST', body: { duration: newDur, timezone: state.timezone } });
                toast(`Длительность урока: ${newDur} мин`, 'success');
              } else if (blockKind === 'personal_event') {
                const sIso = blkObj.data.temporal.start_at;
                const eIso = new Date(Date.parse(sIso) + newDur * 60000).toISOString().replace('.000Z', 'Z');
                await api(`/api/timespace/events/${blkObj.data.source.entity_id}`, { method: 'PATCH', body: { end_local: eIso, timezone: state.timezone, revision: blkObj.data.source.revision } });
                toast(`Длительность: ${newDur} мин`, 'success');
              } else if (blockKind === 'planned_task_block') {
                const sIso = blkObj.data.temporal.start_at;
                const eIso = new Date(Date.parse(sIso) + newDur * 60000).toISOString().replace('.000Z', 'Z');
                await api(`/api/timespace/blocks/${blkObj.data.source.entity_id}`, { method: 'PATCH', body: { end_local: eIso, timezone: state.timezone, revision: blkObj.data.source.revision } });
                toast(`Блок обновлён: ${newDur} мин`, 'success');
              }
              await refreshAllData();
            } catch (err) { toast(err.message || 'Не удалось изменить длительность', 'error'); }
          };
          window.addEventListener('keydown', onEsc);
          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
          window.addEventListener('pointercancel', onCancel);
          return;
        }

        // 5.2 Exact Drag & Drop with grabOffsetPx + Autoscroll + Live Conflict Ghost (touch preserves scroll!)
        const isTouch = ev.pointerType === 'touch';
        const canDrag = !isTouch && blkObj.capabilities?.move && (blockKind === 'lesson' || blockKind === 'personal_event' || blockKind === 'planned_task_block');
        const startX = ev.clientX, startY = ev.clientY;
        const startScrollTop = scroller ? scroller.scrollTop : 0;
        const cardRect = card.getBoundingClientRect();
        const grabOffsetPx = ev.clientY - cardRect.top; // Exact relative grab offset inside card!
        const durMin = Math.max(15, blkObj.endMin - blkObj.startMin);
        let moved = false, cancelled = false, ghost = null, autoTimer = null, targetDate = null, newStartMin = blkObj.startMin, lastClientY = startY;

        if (!isTouch) {
          try { card.setPointerCapture(ev.pointerId); } catch (_) {}
        }
        const onEsc = (k) => { if (k.key === 'Escape') { cancelled = true; cleanupDrag(); } };

        const updateAutoScroll = (clientY) => {
          if (!scroller) return;
          const sr = scroller.getBoundingClientRect();
          if (clientY < sr.top + 48) scroller.scrollTop -= 12;
          else if (clientY > sr.bottom - 48) scroller.scrollTop += 12;
        };

        const onMove = (mv) => {
          if (isTouch) return;
          if (!moved && Math.hypot(mv.clientX - startX, mv.clientY - startY) > 6) {
            if (!canDrag) return;
            moved = true;
            card.classList.add('is-source-ghost');
            ghost = document.createElement('div');
            ghost.className = 'ttp-drag-ghost';
            if (!autoTimer) autoTimer = setInterval(() => updateAutoScroll(lastClientY), 30);
          }
          lastClientY = mv.clientY;
          if (!moved || !ghost) return;
          const col = cols.find((c) => { const r = c.getBoundingClientRect(); return mv.clientX >= r.left && mv.clientX <= r.right; }) || card.closest('.ttp-day-col');
          cols.forEach((c) => c.classList.toggle('is-drop-target', c === col));
          targetDate = col.dataset.date;
          const colRect = col.getBoundingClientRect();
          const cardTopRelY = Math.max(0, (mv.clientY - grabOffsetPx) - colRect.top);
          newStartMin = Math.max(0, Math.min(24 * 60 - durMin, Math.round(((cardTopRelY / state.zoomPx) * 60 + startHr * 60) / 15) * 15));
          if (ghost.parentElement !== col) col.appendChild(ghost);
          ghost.style.top = `${((newStartMin - startHr * 60) / 60) * state.zoomPx}px`;
          ghost.style.height = `${Math.max(26, (durMin / 60) * state.zoomPx)}px`;

          const sHm = hmFromMinutes(newStartMin), eHm = hmFromMinutes(newStartMin + durMin);
          let hasConflict = false, stInfo = '';
          try {
            const sUtc = localToUtcIso(targetDate, sHm, state.timezone);
            if (blockKind === 'lesson') {
              const stP = tzParts(sUtc, blkObj.data.student_timezone || 'Europe/Moscow');
              if (stP) stInfo = ` · Уч: ${stP.time}`;
              const eUtcMs = Date.parse(sUtc) + durMin * 60000;
              hasConflict = state.lessons.some((x) => Number(x.lesson_id) !== lessonId && x.status !== 'cancelled' && Math.max(Date.parse(sUtc), Date.parse(x.start_iso)) < Math.min(eUtcMs, Date.parse(x.end_iso)));
            }
          } catch (_) {}
          ghost.classList.toggle('is-conflict', hasConflict);
          ghost.innerHTML = `<div>${esc(targetDate.slice(5))} · ${sHm}–${eHm}${esc(stInfo)}</div>${hasConflict ? '<div style="font-size:10px">⚠ Конфликт!</div>' : ''}`;
        };

        const cleanupDrag = () => {
          window.removeEventListener('keydown', onEsc);
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          window.removeEventListener('pointercancel', onCancel);
          card.classList.remove('is-source-ghost');
          cols.forEach((c) => c.classList.remove('is-drop-target'));
          if (autoTimer) clearInterval(autoTimer);
          if (ghost) ghost.remove();
        };
        const onCancel = () => { cancelled = true; cleanupDrag(); };
        const onUp = async (up) => {
          cleanupDrag();
          if (cancelled) return;
          if (!moved) {
            if (isTouch && (Math.hypot(up.clientX - startX, up.clientY - startY) > 10 || (scroller && Math.abs(scroller.scrollTop - startScrollTop) > 6))) {
              return;
            }
            // Single click -> Anchored Quick Peek + sync Inspector if pinned/open!
            selectBlockById(blockId, card);
            return;
          }
          if (!targetDate) return;
          const sHm = hmFromMinutes(newStartMin);
          try {
            const sUtc = localToUtcIso(targetDate, sHm, state.timezone);
            const eUtc = new Date(Date.parse(sUtc) + durMin * 60000).toISOString().replace('.000Z', 'Z');
            if (blockKind === 'lesson' && lessonId) {
              const lessonObj = state.lessons.find((x) => Number(x.lesson_id) === lessonId);
              if (state.planningMode && lessonObj) {
                stageLessonDraft(lessonObj, sUtc, eUtc);
                return;
              }
              await api(`/schedule/api/lesson/${lessonId}/reschedule`, { method: 'POST', body: { start_time_utc: sUtc, timezone: state.timezone } });
              toast(`Урок перенесён на ${targetDate} ${sHm}`, 'success', {
                label: 'Причина',
                onClick: async () => {
                  const res = await confirmAction({
                    eyebrow: 'ПРИЧИНА ПЕРЕНОСА',
                    title: `Перенос урока (${lessonObj?.student_name || ''})`,
                    body: `Новое время: ${formatRuDateHuman(targetDate)} · ${sHm}`,
                    chips: ['Ученик попросил', 'Сдвиг расписания', 'Техническая причина'],
                    inputLabel: 'Причина (необязательно)',
                    inputPlaceholder: 'Укажите причину переноса…',
                    confirmLabel: 'Сохранить',
                    danger: false,
                  });
                  if (res.confirmed && res.value) {
                    await api(`/schedule/api/lesson/${lessonId}/reschedule`, { method: 'POST', body: { start_time_utc: sUtc, timezone: state.timezone, reason: res.value } });
                    toast('Причина переноса сохранена', 'success');
                    await refreshAllData();
                  }
                },
              });
            } else if (blockKind === 'personal_event') {
              await api(`/api/timespace/events/${blkObj.data.source.entity_id}`, { method: 'PATCH', body: { start_local: sUtc, end_local: eUtc, timezone: state.timezone, revision: blkObj.data.source.revision } });
              toast('Событие перенесено', 'success');
            } else if (blockKind === 'planned_task_block') {
              await api(`/api/timespace/blocks/${blkObj.data.source.entity_id}`, { method: 'PATCH', body: { start_local: sUtc, end_local: eUtc, timezone: state.timezone, revision: blkObj.data.source.revision } });
              toast('Временной блок перенесён', 'success');
            }
            await refreshAllData();
          } catch (err) { toast(err.message || 'Ошибка переноса', 'error'); renderView(); }
        };
        window.addEventListener('keydown', onEsc);
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
        window.addEventListener('pointercancel', onCancel);
      });
    });

    // Empty Grid Click / Drag-to-select -> Anchored Quick Lesson Composer (touch waits for stationary tap!)
    cols.forEach((col) => {
      col.addEventListener('pointerdown', (ev) => {
        if (ev.button !== 0 || ev.target.closest('.ttp-event, .ttp-find-highlight')) return;
        const isTouch = ev.pointerType === 'touch';
        const sx = ev.clientX, sy = ev.clientY, startedAt = performance.now();
        const startScrollTop = scroller ? scroller.scrollTop : 0;
        const rect = col.getBoundingClientRect();
        const startRelY = Math.max(0, ev.clientY - rect.top);
        const startMin = Math.max(startHr * 60, Math.min(endHr * 60 - 15, Math.round(((startRelY / state.zoomPx) * 60 + startHr * 60) / 15) * 15));
        let endMin = Math.min(endHr * 60, startMin + state.lastDuration);
        let selGhost = null;
        const paint = () => {
          if (!selGhost) { selGhost = document.createElement('div'); selGhost.className = 'ttp-drag-select'; col.appendChild(selGhost); }
          const a = Math.min(startMin, endMin), b = Math.min(endHr * 60, Math.max(a + 30, endMin));
          selGhost.style.top = `${((a - startHr * 60) / 60) * state.zoomPx}px`;
          selGhost.style.height = `${Math.max(20, ((b - a) / 60) * state.zoomPx)}px`;
          selGhost.textContent = `${hmFromMinutes(a)}–${hmFromMinutes(Math.min(23 * 60 + 59, b))}`;
        };
        if (!isTouch) paint();
        const onMove = (mv) => {
          if (isTouch) return;
          const rY = Math.max(0, Math.min(rect.height, mv.clientY - rect.top));
          endMin = Math.max(startHr * 60, Math.min(endHr * 60, Math.round(((rY / state.zoomPx) * 60 + startHr * 60) / 15) * 15));
          paint();
        };
        const onUp = (up) => {
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          if (selGhost) selGhost.remove();
          if (isTouch) {
            const movedDist = Math.hypot(up.clientX - sx, up.clientY - sy);
            const scrollDiff = scroller ? Math.abs(scroller.scrollTop - startScrollTop) : 0;
            if (movedDist > 9 || scrollDiff > 6 || performance.now() - startedAt > 450) return;
          }
          const a = Math.max(startHr * 60, Math.min(endHr * 60 - 15, Math.min(startMin, endMin)));
          const b = Math.min(endHr * 60, Math.max(a + 30, endMin));
          const dateIso = col.dataset.date, startHm = hmFromMinutes(a), dur = Math.min(180, Math.max(30, b - a));
          openQuickComposer({ getBoundingClientRect: () => ({ left: up.clientX, right: up.clientX, top: up.clientY, bottom: up.clientY }) }, { date: dateIso, start_time: startHm, duration: dur, student_id: state.filters.studentId });
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
      });
    });
  }

  // =========================================================================
  // 8. QUICK PEEK, QUICK LESSON COMPOSER & CONTEXT MENU (PART D)
  // =========================================================================
  function openQuickPeek(anchorEl, blockId) {
    const pop = document.getElementById('ttp-quick-peek');
    if (blockId.startsWith('reminder_cluster:')) {
      const items = state.reminderClusters?.[blockId] || [];
      if (!items.length) return;
      pop.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <span class="ttp-badge ttp-badge--accent"><i class="ph ph-bell-ringing"></i>&nbsp;Напоминания (${items.length})</span>
          <div style="display:flex;gap:4px">
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qp-add-rem>+ Новое</button>
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qp-close><i class="ph ph-x"></i></button>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:6px;max-height:240px;overflow-y:auto">
          ${items.map((it) => `
            <div class="ttp-flow-item" style="cursor:pointer" data-qp-rem-item="${esc(it.id)}">
              <div style="min-width:0"><strong style="font-size:12.5px">${esc(it.title || 'Напоминание')}</strong><div style="font-size:11px;color:var(--ttp-muted)">${esc(it._timeLabel || '')}</div></div>
              <i class="ph ph-caret-right" style="color:var(--ttp-muted)"></i>
            </div>
          `).join('')}
        </div>
      `;
      positionPopover(pop, anchorEl, { align: 'auto' });
      pop.querySelector('[data-qp-close]')?.addEventListener('click', () => closePopover(pop, true));
      pop.querySelector('[data-qp-add-rem]')?.addEventListener('click', () => { closePopover(pop, false); openPersonalComposer('reminder'); });
      pop.querySelectorAll('[data-qp-rem-item]').forEach((b) => b.addEventListener('click', () => {
        closePopover(pop, false);
        selectBlockById(b.dataset.qpRemItem, anchorEl);
        state.inspectorOpen = true;
        renderInspector();
      }));
      return;
    }
    if (blockId.startsWith('lesson:')) {
      const l = state.lessons.find((x) => Number(x.lesson_id) === Number(blockId.split(':')[1]));
      if (!l) return;
      const stTz = l.student_timezone || 'Europe/Moscow';
      const stStart = tzParts(l.start_iso, stTz);
      const eff = effectiveLessonPos(l);
      const isCancelled = l.status === 'cancelled';
      pop.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:6px">
          <div style="display:flex;align-items:center;gap:4px">
            <span class="ttp-badge ${l.status === 'completed' ? 'ttp-badge--success' : isCancelled ? 'ttp-badge--muted' : l.status === 'in_progress' ? 'ttp-badge--danger' : 'ttp-badge--accent'}">${esc(statusLabel(l.status))}</span>
            ${l.is_qa ? '<span class="ttp-badge" style="background:#fef3c7;color:#92400e;border:1px solid #fcd34d">Тестовый</span>' : ''}
          </div>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qp-close><i class="ph ph-x"></i></button>
        </div>
        <div style="font-family:var(--ttp-font-display);font-size:15px;font-weight:800">${esc(l.student_name)}</div>
        <div style="font-size:12px;color:var(--ttp-muted);margin-bottom:8px">${esc(l.subject)}${l.topic ? ` · ${esc(l.topic)}` : ''}</div>
        <div class="ttp-tz-preview-box" style="margin-bottom:10px">
          <div><strong>Вы:</strong> ${esc(formatRuDateHuman(eff.date))} · ${esc(eff.startTime)}–${esc(eff.endTime)} (${l.duration_minutes || 60} мин)</div>
          <div><strong>Ученик (${esc(formatTzHuman(stTz))}):</strong> ${stStart ? `${esc(formatRuDateHuman(stStart.date))} · ${esc(stStart.time)}` : '—'}</div>
        </div>
        ${l.last_cancel_reason ? `<div class="ttp-conflict-banner" style="margin-bottom:8px">Причина отмены: ${esc(l.last_cancel_reason)}</div>` : ''}
        <div style="display:flex;gap:5px;flex-wrap:wrap">
          ${!isCancelled && l.room_url ? `<a href="${esc(l.room_url)}" class="ttp-btn ttp-btn--primary ttp-btn--xs"><i class="ph ph-video-camera"></i>В комнату</a>` : ''}
          ${!isCancelled && l.capabilities?.move ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-qp-resched>Перенести</button>` : ''}
          ${isCancelled && l.capabilities?.edit ? `<button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-qp-restore>Восстановить</button>` : ''}
          ${isCancelled && l.capabilities?.delete ? `<button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--xs" data-qp-del>Удалить</button>` : ''}
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-qp-dup>Ещё урок</button>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qp-insp>Инспектор →</button>
        </div>
      `;
      positionPopover(pop, anchorEl, { align: 'auto' });
      pop.querySelector('[data-qp-close]').addEventListener('click', () => closePopover(pop, true));
      pop.querySelector('[data-qp-resched]')?.addEventListener('click', () => { closePopover(pop, false); openRescheduleStudio(l.lesson_id); });
      pop.querySelector('[data-qp-restore]')?.addEventListener('click', async () => {
        closePopover(pop, false);
        try {
          await api(`/schedule/api/lesson/${l.lesson_id}/set-status`, { method: 'POST', body: { status: 'planned' } });
          toast('Урок восстановлен в расписание', 'success');
          await refreshAllData();
        } catch (err) { toast(err.message, 'error'); }
      });
      pop.querySelector('[data-qp-del]')?.addEventListener('click', () => { closePopover(pop, false); deleteLessonWithConfirm(l); });
      pop.querySelector('[data-qp-dup]').addEventListener('click', () => { closePopover(pop, false); openLessonStudio({ student_id: l.student_id, subject: l.subject, exam_course_id: l.exam_course_id, duration: l.duration_minutes }); });
      pop.querySelector('[data-qp-insp]').addEventListener('click', () => { closePopover(pop, false); state.inspectorOpen = true; renderInspector(); });
      return;
    }
    const item = state.calendarItems.find((i) => i.id === blockId);
    if (!item) return;
    pop.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
        <span class="ttp-badge ttp-badge--accent">${esc(item.metadata?.calendar_name || 'Личное время')}</span>
        <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qp-close><i class="ph ph-x"></i></button>
      </div>
      <div style="font-weight:700;font-size:14px;margin-bottom:8px">${esc(item.title)}</div>
      <div style="display:flex;gap:6px">
        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-qp-insp>Открыть в инспекторе</button>
      </div>
    `;
    positionPopover(pop, anchorEl, { align: 'auto' });
    pop.querySelector('[data-qp-close]').addEventListener('click', () => closePopover(pop, true));
    pop.querySelector('[data-qp-insp]').addEventListener('click', () => { closePopover(pop, false); state.inspectorOpen = true; renderInspector(); });
  }

  function openQuickComposer(anchorEl, defaults = {}) {
    const pop = document.getElementById('ttp-quick-composer');
    let studentId = defaults.student_id || state.recentStudentIds.find((id) => state.students.some((s) => Number(s.student_id) === id)) || (state.students[0]?.student_id ?? null);
    let dateIso = defaults.date || state.focusedDate;
    let startTime = defaults.start_time || '15:00';
    let duration = Number(defaults.duration || state.lastDuration || 60);
    const initSt = state.students.find((s) => Number(s.student_id) === Number(studentId));
    let selectedDir = resolveDirectionPick(initSt, defaults);
    let allowOutsideAvail = false;
    let submitting = false;

    const renderQC = () => {
      const st = state.students.find((s) => Number(s.student_id) === Number(studentId));
      const stTz = st?.timezone || 'Europe/Moscow';
      let tzBox = '', cflHtml = '';
      try {
        const sUtc = localToUtcIso(dateIso, startTime, state.timezone);
        const eUtc = new Date(Date.parse(sUtc) + duration * 60000);
        const tEnd = tzParts(eUtc, state.timezone), sStart = tzParts(sUtc, stTz), sEnd = tzParts(eUtc, stTz);
        tzBox = `<div><strong>Вы:</strong> ${esc(formatRuDateHuman(dateIso))} ${esc(startTime)}–${esc(tEnd.time)}</div><div><strong>Ученик (${esc(formatTzHuman(stTz))}):</strong> ${esc(formatRuDateHuman(sStart.date))} ${esc(sStart.time)}–${esc(sEnd.time)}</div>`;
        const cfl = state.lessons.find((l) => l.status !== 'cancelled' && Math.max(Date.parse(sUtc), Date.parse(l.start_iso)) < Math.min(eUtc.getTime(), Date.parse(l.end_iso)));
        if (cfl) cflHtml = `<div class="ttp-conflict-banner" style="padding:6px 9px;font-size:11.5px">Пересечение с ${esc(cfl.student_name)} (${esc(cfl.start_time)})</div>`;
      } catch (err) {
        tzBox = `<div style="color:var(--ttp-danger)">${esc(err.message)}</div>`;
      }
      const availCheck = checkSlotAvailability(dateIso, startTime, duration);
      const stDirs = studentSubjectOptionsOf(st);
      if (stDirs.length === 1 && (!selectedDir || selectedDir.key !== stDirs[0].key)) {
        selectedDir = stDirs[0];
      }

      pop.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <span class="ttp-eyebrow">БЫСТРОЕ НАЗНАЧЕНИЕ</span>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qc-close><i class="ph ph-x"></i></button>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px">
          <button type="button" class="ttp-select-trigger" data-qc-student><span>${esc(st ? st.name : 'Выберите ученика…')}</span><i class="ph ph-caret-down"></i></button>
          ${stDirs.length ? `<div class="ttp-field" style="gap:4px">${stDirs.length > 1 ? `<label style="font-size:10.5px;color:${selectedDir ? 'var(--ttp-muted)' : 'var(--ttp-danger)'}">Направление урока${selectedDir ? '' : ' (обязательно выберите)'}</label>` : ''}<div class="ttp-duration-chips">${stDirs.map((opt) => `<button type="button" class="ttp-chip-btn ${selectedDir && selectedDir.key === opt.key ? 'is-active' : ''}" data-qc-dir="${esc(opt.key)}">${esc(formatDirectionOptionText(opt))}</button>`).join('')}</div></div>` : ''}
          <div class="ttp-form-row">
            <button type="button" class="ttp-select-trigger" data-qc-date><span>${esc(formatRuDateHuman(dateIso))}</span><i class="ph ph-calendar"></i></button>
            <button type="button" class="ttp-select-trigger" data-qc-time><span>${esc(startTime)}</span><i class="ph ph-clock"></i></button>
          </div>
          <div class="ttp-duration-chips">${[45, 60, 90, 120].map((d) => `<button type="button" class="ttp-chip-btn ${d === duration ? 'is-active' : ''}" data-qc-dur="${d}">${d} мин</button>`).join('')}</div>
          <div class="ttp-tz-preview-box">${tzBox}</div>
          ${cflHtml}
          ${!availCheck.ok ? `
            <div class="ttp-conflict-banner" style="padding:7px 9px;font-size:11.5px;display:flex;flex-direction:column;gap:6px">
              <span>${esc(availCheck.reason)}</span>
              <label class="ttp-switch-row" style="padding:0;font-size:11.5px"><span>Назначить как исключение вне графика</span><input type="checkbox" class="ttp-switch" data-qc-ignore-avail ${allowOutsideAvail ? 'checked' : ''}></label>
            </div>
          ` : ''}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-top:2px">
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qc-expand>Расширить (Серия / Детали)</button>
            <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-qc-submit>Назначить</button>
          </div>
          <div style="border-top:1px solid var(--ttp-line-subtle);padding-top:6px;display:flex;gap:6px">
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qc-pers>+ Личное событие</button>
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-qc-find>Найти окно</button>
          </div>
        </div>
      `;
      positionPopover(pop, anchorEl, { align: 'auto' });

      pop.querySelector('[data-qc-close]').addEventListener('click', () => closePopover(pop, true));
      pop.querySelector('[data-qc-student]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, state.students.map((s) => { const dirs = studentSubjectOptionsOf(s); return { value: s.student_id, label: s.name, meta: dirs.length > 1 ? dirs.map((d) => d.label).join(' / ') : formatDirectionOptionText(dirs[0]), dot: studentColor(s.student_id) }; }), studentId, (v) => {
        studentId = Number(v);
        const nextSt = state.students.find((s) => Number(s.student_id) === studentId);
        selectedDir = resolveDirectionPick(nextSt, {});
        renderQC();
      }, true));
      pop.querySelectorAll('[data-qc-dir]').forEach((b) => b.addEventListener('click', () => {
        selectedDir = stDirs.find((o) => o.key === b.dataset.qcDir) || null;
        renderQC();
      }));
      pop.querySelector('[data-qc-date]').addEventListener('click', (e) => openDatePopover(e.currentTarget, dateIso, (d) => { dateIso = d; renderQC(); }));
      pop.querySelector('[data-qc-time]').addEventListener('click', (e) => openTimePicker(e.currentTarget, startTime, (t) => { startTime = t; renderQC(); }));
      pop.querySelectorAll('[data-qc-dur]').forEach((b) => b.addEventListener('click', () => { duration = Number(b.dataset.qcDur); state.lastDuration = duration; safeStorageSet('ttp_last_duration', String(duration)); renderQC(); }));
      pop.querySelector('[data-qc-ignore-avail]')?.addEventListener('change', (e) => { allowOutsideAvail = e.target.checked; });
      pop.querySelector('[data-qc-expand]').addEventListener('click', () => { closePopover(pop, false); openLessonStudio({ student_id: studentId, date: dateIso, start_time: startTime, duration, subject: selectedDir?.subject || '', exam_course_id: selectedDir?.exam_course_id ?? null, course_key: selectedDir?.key || '' }); });
      pop.querySelector('[data-qc-pers]').addEventListener('click', () => { closePopover(pop, false); openPersonalComposer('event', { date: dateIso, start_time: startTime, duration }); });
      pop.querySelector('[data-qc-find]').addEventListener('click', () => { closePopover(pop, false); openFindTimeStudio(studentId); });
      const subBtn = pop.querySelector('[data-qc-submit]');
      subBtn.addEventListener('click', async () => {
        if (submitting) return;
        if (!studentId) { toast('Выберите ученика', 'error'); return; }
        if (stDirs.length > 1 && !selectedDir) {
          toast('Выберите направление урока', 'error');
          return;
        }
        if (!availCheck.ok && !allowOutsideAvail) {
          toast('Слот вне рабочего графика: подтвердите исключение или выберите другое время.', 'error');
          return;
        }
        submitting = true;
        subBtn.disabled = true;
        try {
          const utcIso = localToUtcIso(dateIso, startTime, state.timezone);
          const res = await api('/api/schedule/create_lesson', { method: 'POST', body: { student_id: studentId, subject: selectedDir?.subject || primarySubject(st), exam_course_id: selectedDir?.exam_course_id ?? null, course_key: selectedDir?.key || null, start_time_utc: utcIso, duration, timezone: state.timezone, ignore_availability: Boolean(allowOutsideAvail) } });
          if (res?.lesson_id) {
            state.lessonMetaCache.set(Number(res.lesson_id), { lesson_id: Number(res.lesson_id), room_url: res.room_url || `/lesson/${res.lesson_id}/room` });
          }
          recordRecentStudent(studentId);
          closePopover(pop, false);
          state.findHighlights = []; state.findMeta = null; renderFindBanner();
          toast('Урок назначен', 'success');
          await refreshAllData();
        } catch (err) { toast(err.message, 'error'); }
        finally { submitting = false; subBtn.disabled = false; }
      });
    };
    renderQC();
  }

  function openBlockContextMenu(x, y, blockId) {
    const pop = document.getElementById('ttp-context-menu');
    const anchor = { getBoundingClientRect: () => ({ left: x, right: x, top: y, bottom: y }) };
    if (blockId.startsWith('lesson:')) {
      const l = state.lessons.find((x) => Number(x.lesson_id) === Number(blockId.split(':')[1]));
      if (!l) return;
      pop.innerHTML = `
        ${l.room_url ? `<a href="${esc(l.room_url)}" class="ttp-menu-item"><i class="ph ph-video-camera"></i>Войти в комнату</a>` : ''}
        ${l.capabilities?.move ? `<button type="button" class="ttp-menu-item" data-cm-act="resched"><i class="ph ph-clock-clockwise"></i>Перенести</button>` : ''}
        ${l.capabilities?.move ? `<button type="button" class="ttp-menu-item" data-cm-act="plan"><i class="ph ph-kanban"></i>В черновик перестройки</button>` : ''}
        <button type="button" class="ttp-menu-item" data-cm-act="dup"><i class="ph ph-copy"></i>Ещё урок с ${esc(l.student_name)}</button>
        <button type="button" class="ttp-menu-item" data-cm-act="student"><i class="ph ph-user"></i>Контекст ученика</button>
        ${l.capabilities?.cancel ? `<div class="ttp-menu-sep"></div><button type="button" class="ttp-menu-item" style="color:var(--ttp-danger)" data-cm-act="cancel"><i class="ph ph-x-circle"></i>Отменить урок</button>` : ''}
      `;
      positionPopover(pop, anchor);
      pop.querySelector('[data-cm-act="resched"]')?.addEventListener('click', () => { closePopover(pop, false); openRescheduleStudio(l.lesson_id); });
      pop.querySelector('[data-cm-act="plan"]')?.addEventListener('click', () => { closePopover(pop, false); stageLessonDraft(l, l.start_iso, l.end_iso); });
      pop.querySelector('[data-cm-act="dup"]').addEventListener('click', () => { closePopover(pop, false); openLessonStudio({ student_id: l.student_id, subject: l.subject, exam_course_id: l.exam_course_id, duration: l.duration_minutes }); });
      pop.querySelector('[data-cm-act="student"]').addEventListener('click', () => {
        closePopover(pop, false);
        const stObj = state.students.find((s) => Number(s.student_id) === Number(l.student_id));
        if (stObj) { state.selectedItem = { kind: 'student', id: stObj.student_id, data: stObj }; state.inspectorOpen = true; renderInspector(); }
      });
      pop.querySelector('[data-cm-act="cancel"]')?.addEventListener('click', async () => { closePopover(pop, false); await cancelLessonWithConfirm(l); });
      return;
    }

    const item = state.calendarItems.find((i) => i.id === blockId);
    if (!item) return;
    const isPersEv = item.source?.domain === 'timespace_event';
    const isTaskBlk = item.source?.domain === 'timespace_task_block';
    pop.innerHTML = `
      <button type="button" class="ttp-menu-item" data-cm-pers="inspect"><i class="ph ph-sidebar"></i>Открыть в инспекторе</button>
      ${isPersEv ? `<button type="button" class="ttp-menu-item" data-cm-pers="edit"><i class="ph ph-pencil-simple"></i>Изменить событие</button>` : ''}
      ${isPersEv && item.capabilities?.duplicate ? `<button type="button" class="ttp-menu-item" data-cm-pers="dup"><i class="ph ph-copy"></i>Дублировать</button>` : ''}
      ${item.capabilities?.delete ? `<div class="ttp-menu-sep"></div><button type="button" class="ttp-menu-item" style="color:var(--ttp-danger)" data-cm-pers="del"><i class="ph ph-trash"></i>Удалить</button>` : ''}
    `;
    positionPopover(pop, anchor);
    pop.querySelector('[data-cm-pers="inspect"]')?.addEventListener('click', () => {
      closePopover(pop, false);
      selectBlockById(blockId);
      state.inspectorOpen = true;
      renderInspector();
    });
    pop.querySelector('[data-cm-pers="edit"]')?.addEventListener('click', () => {
      closePopover(pop, false);
      openPersonalComposer('event_edit', { item });
    });
    pop.querySelector('[data-cm-pers="dup"]')?.addEventListener('click', async () => {
      closePopover(pop, false);
      await api(`/api/timespace/events/${item.source.entity_id}/duplicate`, { method: 'POST', body: {} });
      toast('Событие продублировано', 'success');
      await refreshAllData();
    });
    pop.querySelector('[data-cm-pers="del"]')?.addEventListener('click', async () => {
      closePopover(pop, false);
      if (isPersEv) await api(`/api/timespace/event/${item.source.entity_id}`, { method: 'DELETE' });
      else if (isTaskBlk) await api(`/api/timespace/block/${item.source.entity_id}`, { method: 'DELETE' });
      if (state.selectedItem?.id === blockId) state.selectedItem = null;
      toast('Удалено в корзину', 'info');
      await refreshAllData();
    });
  }

  async function cancelLessonWithConfirm(l) {
    const recurringHint = l.is_recurring && l.recurring_slot_id
      ? ' Будущие занятия серии продолжат идти по обычному графику, а эта дата не будет пересоздана.'
      : '';
    const { confirmed, value: reason } = await confirmAction({
      eyebrow: l.is_recurring ? 'ОТМЕНА ЭКЗЕМПЛЯРА СЕРИИ' : 'ОТМЕНА ЗАНЯТИЯ',
      title: `Отменить урок с ${l.student_name}?`,
      body: `${formatRuDateHuman(l.start_date)} в ${l.start_time}–${l.end_time} (${l.subject || 'Занятие'}). Статус сменится на «Отменён», слот освободится для других занятий.${recurringHint}`,
      chips: ['Болезнь / самочувствие', 'По просьбе ученика', 'Отмена по инициативе преподавателя', 'Техническая причина', 'Каникулы / поездка'],
      inputLabel: 'Причина отмены (необязательно)',
      inputPlaceholder: 'Укажите причину — она сохранится в истории и уведомлении…',
      confirmLabel: 'Отменить урок',
      danger: true,
    });
    if (!confirmed) return;
    try {
      if (l.is_recurring && l.recurring_slot_id) {
        await api('/api/schedule/recurring/cancel-instance', { method: 'POST', body: { lesson_id: l.lesson_id, ...(reason ? { reason } : {}) } });
      } else {
        await api(`/schedule/api/lesson/${l.lesson_id}/set-status`, { method: 'POST', body: { status: 'cancelled', ...(reason ? { reason } : {}) } });
      }
      toast(reason ? `Урок отменён (${reason})` : 'Урок отменён', 'info');
      await refreshAllData();
    } catch (err) { toast(err.message, 'error'); }
  }

  async function deleteLessonWithConfirm(l) {
    const { confirmed } = await confirmAction({
      eyebrow: 'УДАЛЕНИЕ ЗАНЯТИЯ',
      title: `Удалить урок (${l.student_name}) из расписания?`,
      body: `${formatRuDateHuman(l.start_date)} · ${l.start_time}–${l.end_time}. Запись будет удалена безвозвратно. Для сохранения истории используйте статус «Отменён».`,
      confirmLabel: 'Удалить навсегда',
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api(`/schedule/api/lesson/${l.lesson_id}/delete`, { method: 'POST', body: {} });
      state.lessonMetaCache.delete(Number(l.lesson_id));
      if (state.selectedItem?.id === `lesson:${l.lesson_id}`) state.selectedItem = null;
      toast('Урок удалён из расписания', 'info');
      await refreshAllData();
    } catch (err) { toast(err.message, 'error'); }
  }

  // =========================================================================
  // 9. FIVE CALENDAR VIEWS (WEEK, DAY, FOCUS, MONTH, AGENDA)
  // =========================================================================
  function renderWeekOrDayGrid(mode) {
    captureWorkspaceScroll();
    const panel = root.querySelector(`[data-view-panel="${mode}"]`);
    const isDay = mode === 'day';
    const dates = isDay ? [state.focusedDate] : Array.from({ length: 7 }, (_, i) => addDays(weekStartOf(state.focusedDate), i));
    const startHr = state.hoursRange === 'work' ? 8 : 0;
    const endHr = state.hoursRange === 'work' ? 22 : 24;
    const hours = Array.from({ length: endHr - startHr }, (_, i) => startHr + i);
    root.style.setProperty('--ttp-hour', `${state.zoomPx}px`);

    const hwItems = filteredHomeworkItems();
    const allDayPerDate = new Map(dates.map((d) => [d, []]));
    for (const h of hwItems) if (h.deadline_date && allDayPerDate.has(h.deadline_date)) allDayPerDate.get(h.deadline_date).push({ kind: 'hw', label: `ДЗ: ${h.student_name || h.title}`, item: h });
    for (const item of filteredPersonalItems()) {
      if (item.temporal?.kind === 'all_day' && item.temporal?.start_date) {
        const sd = item.temporal.start_date;
        const ed = item.temporal.end_date || addDays(sd, 1);
        for (const d of dates) {
          if (d >= sd && d < ed && allDayPerDate.has(d)) allDayPerDate.get(d).push({ kind: 'personal', label: item.title, item });
        }
      }
    }
    if (state.layers.exceptions) {
      for (const e of state.exceptions) if (allDayPerDate.has(e.exception_date)) allDayPerDate.get(e.exception_date).push({ kind: 'exc', label: e.exception_type === 'unavailable' ? `Выходной: ${e.reason || 'нет'}` : `Особые часы ${e.start_time}–${e.end_time}`, item: e });
    }
    const hasAllDay = [...allDayPerDate.values()].some((arr) => arr.length > 0);

    const oobBlocks = [];
    const colsHtml = dates.map((dIso) => {
      const wd = weekdayIndex(dIso), allBlks = buildDayBlocks(dIso);
      const visBlks = [];
      for (const b of allBlks) {
        if (b.endMin <= startHr * 60 || b.startMin >= endHr * 60) {
          if (!b.isSourceGhost) oobBlocks.push({ dateIso: dIso, blk: b });
        } else {
          visBlks.push(b);
        }
      }
      return `<div class="ttp-day-col ${wd >= 5 ? 'is-weekend' : ''} ${dIso === state.todayIso ? 'is-today' : ''}" data-date="${dIso}">${renderAvailabilityBandsHtml(dIso, startHr, endHr)}${hours.map(() => `<div class="ttp-hour-slot"></div>`).join('')}${dIso === state.todayIso ? `<div class="ttp-now-line"></div>` : ''}${visBlks.map((b) => renderEventCardHtml(b, startHr, endHr)).join('')}</div>`;
    }).join('');

    const gridHtml = `
      <div class="ttp-grid-wrap">
        <div class="ttp-grid-head ${isDay ? 'ttp-grid-head--day' : ''}">
          <div class="ttp-grid-corner">Время</div>
          ${dates.map((dIso) => {
            const dt = parseIsoDate(dIso), wd = weekdayIndex(dIso);
            const dayLessons = filteredLessons().filter((l) => effectiveLessonPos(l).date === dIso && l.status !== 'cancelled');
            const mins = dayLessons.reduce((acc, l) => acc + Number(l.duration_minutes || 60), 0);
            return `<div class="ttp-day-head ${dIso === state.todayIso ? 'is-today' : ''}" data-head-day="${dIso}"><div class="ttp-day-head-top"><span class="ttp-day-wd">${RU_WD_SHORT[wd]}</span><span class="ttp-day-num">${dt.getUTCDate()}</span></div><div class="ttp-day-load-meta">${dayLessons.length ? `${pluralLessons(dayLessons.length)} · ${(mins / 60).toFixed(1).replace('.0', '')}ч` : 'Свободно'}</div></div>`;
          }).join('')}
        </div>
        <div class="ttp-allday-row ${isDay ? 'ttp-allday-row--day' : ''}" ${hasAllDay ? '' : 'hidden'}>
          <div class="ttp-grid-corner">Весь день</div>
          ${dates.map((dIso) => `<div class="ttp-allday-cell">${(allDayPerDate.get(dIso) || []).map((p, idx) => `<button type="button" class="ttp-allday-pill ttp-allday-pill--${p.kind}" data-ad-date="${dIso}" data-ad-idx="${idx}" title="${esc(p.label)}">${esc(p.label)}</button>`).join('')}</div>`).join('')}
        </div>
        <div class="ttp-grid-scroll" data-grid-scroll>
          <div class="ttp-grid-body ${isDay ? 'ttp-grid-body--day' : ''}">
            <div class="ttp-axis">${hours.map((h) => `<div class="ttp-axis-hour"><span>${pad2(h)}:00</span></div>`).join('')}<div class="ttp-now-axis-pill" data-now-axis-pill style="display:none">--:--</div></div>
            ${colsHtml}
          </div>
        </div>
        <div class="ttp-oob-bar" ${oobBlocks.length ? '' : 'hidden'}>
          <div class="ttp-oob-pills">
            <span style="font-weight:700;color:var(--ttp-muted)"><i class="ph ph-moon-stars"></i> Вне 08–22 (${oobBlocks.length}):</span>
            ${oobBlocks.map(({ dateIso, blk }) => `<button type="button" class="ttp-oob-pill" data-oob-block="${esc(blk.id)}">${esc(formatRuDateShort(dateIso))} ${esc(blk.timeLabel)} · ${esc(blk.title)}</button>`).join('')}
          </div>
          <button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-oob-expand-hours>Показать 00–24</button>
        </div>
      </div>
    `;

    if (isDay) {
      const dayDate = state.focusedDate;
      const dayWins = state.availability.filter((a) => Number(a.weekday) === weekdayIndex(dayDate));
      const dayLessons = filteredLessons().filter((l) => effectiveLessonPos(l).date === dayDate).sort((a, b) => a.start_time.localeCompare(b.start_time));
      panel.innerHTML = `
        <div class="ttp-day-precision">
          ${gridHtml}
          <aside class="ttp-day-side">
            <div class="ttp-card"><div class="ttp-card-head"><h3 class="ttp-card-title"><i class="ph ph-clock-afternoon" style="color:var(--ttp-success)"></i>Окна дня</h3></div>${dayWins.length ? dayWins.map((w) => `<div style="font-size:12.5px;font-weight:600;color:var(--ttp-success)">● ${esc(w.start_time)} — ${esc(w.end_time)}</div>`).join('') : '<div style="font-size:12px;color:var(--ttp-muted)">Рабочий график не задан</div>'}</div>
            <div class="ttp-card"><div class="ttp-card-head"><h3 class="ttp-card-title"><i class="ph ph-list-checks" style="color:var(--ttp-accent)"></i>Итог дня</h3></div><div style="font-size:12.5px;margin-bottom:8px">${pluralLessons(dayLessons.length)}</div><button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" style="width:100%" data-day-quick>+ Назначить на этот день</button></div>
          </aside>
        </div>
      `;
      panel.querySelector('[data-day-quick]')?.addEventListener('click', (e) => openQuickComposer(e.currentTarget, { date: dayDate, start_time: '15:00' }));
    } else {
      panel.innerHTML = gridHtml;
    }

    attachGridInteractions(panel, dates, startHr, endHr);
    panel.querySelectorAll('[data-ad-date]').forEach((btn) => btn.addEventListener('click', (e) => {
      const p = (allDayPerDate.get(btn.dataset.adDate) || [])[Number(btn.dataset.adIdx)];
      if (!p) return;
      if (p.kind === 'hw' && p.item?.url) window.location.href = p.item.url;
      else if (p.kind === 'personal' && p.item?.id) { selectBlockById(p.item.id, e.currentTarget); state.inspectorOpen = true; renderInspector(); }
      else if (p.kind === 'exc') openAvailabilityStudio('exceptions');
    }));
    panel.querySelectorAll('[data-head-day]').forEach((hd) => hd.addEventListener('click', () => { state.focusedDate = hd.dataset.headDay; if (mode === 'week') setView('day'); }));
    panel.querySelectorAll('[data-oob-block]').forEach((b) => b.addEventListener('click', (e) => selectBlockById(b.dataset.oobBlock, e.currentTarget)));
    panel.querySelector('[data-oob-expand-hours]')?.addEventListener('click', () => {
      state.hoursRange = 'full';
      safeStorageSet('ttp_hours_range_v2', 'full');
      if (state.scrollAnchor.gridTopMinute === null || state.scrollAnchor.gridTopMinute === undefined) {
        state.scrollAnchor.gridTopMinute = 21 * 60;
      }
      state.scrollAnchor.gridScrollPx = null;
      state.scrollAnchor.startHr = 0;
      state.scrollAnchor.zoomPx = state.zoomPx;
      state.scrollAnchor.initialized = true;
      state.scrollAnchor.policy = 'preserve';
      renderAll();
    });
    updateLiveClockUI();
    const scroller = panel.querySelector('[data-grid-scroll]');
    if (scroller) {
      const sa = state.scrollAnchor;
      const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      if (!sa.initialized || sa.policy === 'today') {
        const nowP = tzParts(new Date(), state.timezone);
        let targetHr = nowP ? Math.max(startHr, Math.min(endHr - 4, nowP.hour - 1)) : 8;
        const visLessons = filteredLessons().filter((l) => dates.includes(l.start_date) && l.status !== 'cancelled');
        if (visLessons.length) {
          const earliestMin = Math.min(...visLessons.map((l) => {
            const p = String(l.start_time || '08:00').split(':').map(Number);
            return (p[0] || 0) * 60 + (p[1] || 0);
          }));
          const earliestHr = Math.max(startHr, Math.floor(earliestMin / 60) - 1);
          if (nowP && Math.abs(nowP.hour - Math.floor(earliestMin / 60)) > 5) {
            targetHr = Math.min(endHr - 4, earliestHr);
          } else if (earliestHr < targetHr) {
            targetHr = earliestHr;
          }
        }
        scroller.scrollTop = Math.min(maxScroll, Math.max(0, (targetHr - startHr) * state.zoomPx));
        sa.initialized = true;
        sa.policy = 'preserve';
      } else if (sa.gridScrollPx !== null && sa.startHr === startHr && sa.zoomPx === state.zoomPx) {
        scroller.scrollTop = Math.min(maxScroll, Math.max(0, sa.gridScrollPx));
      } else if (sa.gridTopMinute !== null) {
        scroller.scrollTop = Math.min(maxScroll, Math.max(0, ((sa.gridTopMinute - startHr * 60) / 60) * state.zoomPx));
      }
      scroller.dataset.scrolledOnce = '1';
      scroller.dataset.renderedStartHr = String(startHr);
      let persistTmr = null;
      scroller.addEventListener('scroll', () => {
        const curTopMin = startHr * 60 + (scroller.scrollTop / state.zoomPx) * 60;
        state.scrollAnchor.gridTopMinute = Math.max(0, Math.round(curTopMin));
        state.scrollAnchor.gridScrollPx = scroller.scrollTop;
        state.scrollAnchor.startHr = startHr;
        state.scrollAnchor.zoomPx = state.zoomPx;
        clearTimeout(persistTmr);
        persistTmr = setTimeout(() => {
          safeStorageJsonSet(`ttp_ws_ctx_${PAGE_DATA.user_id || 'u'}_${PAGE_DATA.role || 't'}`, {
            gridTopMinute: state.scrollAnchor.gridTopMinute,
            hoursRange: state.hoursRange,
            zoomPx: state.zoomPx,
            view: state.view,
          });
        }, 180);
      }, { passive: true });
      scroller.dataset.renderedZoomPx = String(state.zoomPx);
      sa.gridScrollPx = scroller.scrollTop;
      sa.startHr = startHr;
      sa.zoomPx = state.zoomPx;
      sa.gridTopMinute = startHr * 60 + (scroller.scrollTop / Math.max(1, state.zoomPx)) * 60;
    }
    const daySide = panel.querySelector('.ttp-day-side');
    if (daySide && state.scrollAnchor.daySideTop > 0) {
      daySide.scrollTop = Math.min(state.scrollAnchor.daySideTop, Math.max(0, daySide.scrollHeight - daySide.clientHeight));
    }
  }

  // Workflow 7: Focus — Live Operational Command Center
  function computeCountdownText(hero) {
    if (!hero) return '';
    if (hero.status === 'in_progress') return 'Идёт сейчас';
    const diffMin = Math.round((Date.parse(hero.start_iso) - Date.now()) / 60000);
    if (diffMin <= 0) return 'Начинается';
    if (diffMin < 60) return `Через ${diffMin} мин`;
    return `Через ${Math.floor(diffMin / 60)} ч ${diffMin % 60} мин`;
  }

  function renderFocus() {
    const panel = root.querySelector('[data-view-panel="focus"]');
    const dateIso = state.focusedDate, nowMs = Date.now();
    const dayLessons = filteredLessons().filter((l) => l.start_date === dateIso);
    const dayPersonalAll = personalItemsOnDate(dateIso);
    const dayPersonal = dayPersonalAll.filter((i) => i.temporal?.kind === 'interval');
    const dayPersonalAllDay = dayPersonalAll.filter((i) => i.temporal?.kind !== 'interval');

    const activeDayMins = dayLessons.filter((l) => l.status !== 'cancelled').reduce((s, l) => s + Number(l.duration_minutes || 60), 0);
    const dayActiveLessons = dayLessons.filter((l) => l.status === 'in_progress' || (l.status === 'planned' && Date.parse(l.end_iso) > nowMs)).sort((a, b) => a.start_iso.localeCompare(b.start_iso));
    const nextFutureAnyDay = filteredLessons().filter((l) => l.status === 'in_progress' || (l.status === 'planned' && Date.parse(l.end_iso) > nowMs)).sort((a, b) => a.start_iso.localeCompare(b.start_iso))[0] || null;
    const nextOrLive = dayActiveLessons[0] || nextFutureAnyDay;
    const heroIsOtherDay = Boolean(nextOrLive && nextOrLive.start_date !== dateIso);
    root._focusHero = nextOrLive;

    // Combined chronological flow + detect free windows >= 45 min inside day!
    const rawTimeline = [
      ...dayLessons.map((l) => ({ sort: l.start_time, end: l.end_time, kind: 'lesson', data: l })),
      ...dayPersonal.map((p) => ({ sort: tzParts(p.temporal.start_at, state.timezone).time, end: tzParts(p.temporal.end_at, state.timezone).time, kind: 'personal', data: p })),
    ].sort((a, b) => a.sort.localeCompare(b.sort));

    const railNodes = [];
    for (const p of dayPersonalAllDay) railNodes.push({ kind: 'personal_allday', data: p });
    for (let i = 0; i < rawTimeline.length; i++) {
      const cur = rawTimeline[i];
      railNodes.push(cur);
      if (i + 1 < rawTimeline.length) {
        const next = rawTimeline[i + 1];
        const gapMin = minutesFromHm(next.sort) - minutesFromHm(cur.end);
        if (gapMin >= 45) railNodes.push({ kind: 'gap', start: cur.end, end: next.sort, mins: gapMin });
      }
    }

    const attnRows = [];
    const seenSub = new Set();
    for (const h of state.homework) {
      if (['SUBMITTED', 'NEEDS_MANUAL_REVIEW'].includes(h.status) && !seenSub.has(h.submission_id)) {
        seenSub.add(h.submission_id);
        attnRows.push({ type: 'hw', title: h.student_name, sub: h.title, badge: 'На проверке', url: h.url });
      }
    }
    const dayTasks = state.tasks.filter((t) => t.status === 'active' && (!t.planned_on || t.planned_on === dateIso));
    const isToday = dateIso === state.todayIso;

    panel.innerHTML = `
      <div class="ttp-focus-wrap">
        <div class="ttp-focus-hero">
          <div>
            <span class="ttp-eyebrow">${isToday ? 'ФОКУС НА СЕГОДНЯ' : `План на ${esc(RU_WD_SHORT[weekdayIndex(dateIso)])}`}</span>
            <h2>${esc(RU_WD_FULL[weekdayIndex(dateIso)])}, ${esc(formatRuDateHuman(dateIso))}</h2>
            <div class="ttp-focus-meta-row">
              <span class="ttp-badge ttp-badge--accent">${pluralLessons(dayLessons.length)}</span>
              <span class="ttp-badge ttp-badge--muted">${(activeDayMins / 60).toFixed(1).replace('.0', '')} ч нагрузки</span>
              ${dayPersonalAll.length ? `<span class="ttp-badge ttp-badge--muted">${dayPersonalAll.length} личн.</span>` : ''}
            </div>
          </div>
          <div class="ttp-focus-actions">
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-fc-break><i class="ph ph-coffee"></i>Перерыв 15м</button>
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-fc-prep><i class="ph ph-note-pencil"></i>Подготовка</button>
            <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-fc-new><i class="ph ph-plus"></i>Назначить урок</button>
          </div>
        </div>

        <div class="ttp-focus-grid">
          <div class="ttp-focus-col">
            <div class="ttp-card ttp-hero-lesson">
              <div class="ttp-hero-top">
                <div>
                  <span class="ttp-eyebrow">${nextOrLive?.status === 'in_progress' ? 'ИДЁТ СЕЙЧАС' : heroIsOtherDay ? `БЛИЖАЙШИЙ В РАСПИСАНИИ (${esc(formatRuDateHuman(nextOrLive.start_date))})` : 'БЛИЖАЙШИЙ УРОК'}</span>
                  <h3 style="margin:4px 0 2px;font-family:var(--ttp-font-display);font-size:18px;font-weight:800">${nextOrLive ? esc(nextOrLive.student_name) : 'Предстоящих уроков нет'}</h3>
                  ${nextOrLive ? `<div style="color:var(--ttp-ink-secondary);font-size:13px">${esc(nextOrLive.subject)}${nextOrLive.topic ? ` · ${esc(nextOrLive.topic)}` : ''}</div>` : ''}
                </div>
                ${nextOrLive ? `<span class="ttp-countdown-badge ${nextOrLive.status === 'in_progress' ? 'ttp-countdown-badge--live' : ''}" data-focus-countdown>${esc(computeCountdownText(nextOrLive))}</span>` : ''}
              </div>
              ${nextOrLive ? `
                <div style="display:flex;gap:14px;margin:10px 0 12px;font-size:12.5px;color:var(--ttp-ink-secondary);flex-wrap:wrap">
                  <span><i class="ph ph-clock"></i> ${esc(formatRuDateHuman(nextOrLive.start_date))} · <strong>${esc(nextOrLive.start_time)}–${esc(nextOrLive.end_time)}</strong></span>
                  <span><i class="ph ph-globe"></i> Пояс ученика: ${esc(formatTzHuman(nextOrLive.student_timezone || 'Europe/Moscow'))}</span>
                </div>
                <div data-prev-summary-for="${nextOrLive.lesson_id}" style="display:none;margin:8px 0"></div>
                <div style="display:flex;gap:7px;flex-wrap:wrap">
                  ${nextOrLive.room_url ? `<a href="${esc(nextOrLive.room_url)}" class="ttp-btn ttp-btn--primary ttp-btn--sm"><i class="ph ph-video-camera"></i>Войти в комнату</a>` : ''}
                  <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-fc-inspect="${nextOrLive.lesson_id}">Карточка и заметки</button>
                  ${nextOrLive.capabilities?.move ? `<button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--sm" data-fc-resched="${nextOrLive.lesson_id}">Перенести</button>` : ''}
                </div>
              ` : ''}
            </div>

            <div class="ttp-card">
              <div class="ttp-card-head"><h3 class="ttp-card-title"><i class="ph ph-path" style="color:var(--ttp-accent)"></i>Хронология дня</h3><span class="ttp-badge ttp-badge--accent">${rawTimeline.length}</span></div>
              <div class="ttp-timeline-rail">
                ${railNodes.map((node) => {
                  if (node.kind === 'gap') {
                    return `<div class="ttp-rail-gap" data-fc-gap="${esc(node.start)}"><span>Свободное окно ${esc(node.start)}–${esc(node.end)} (${node.mins} мин)</span><span>+ Назначить</span></div>`;
                  }
                  if (node.kind === 'lesson') {
                    const l = node.data;
                    return `
                      <div class="ttp-rail-node ${l.status === 'completed' ? 'is-past' : l.status === 'in_progress' ? 'is-live' : ''}" data-fc-inspect="${l.lesson_id}">
                        <div style="min-width:0">
                          <div style="font-weight:700;font-size:13px"><span style="font-family:var(--ttp-font-mono);margin-right:6px;color:var(--ttp-accent-active)">${esc(l.start_time)}–${esc(l.end_time)}</span>${esc(l.student_name)}</div>
                          <div style="font-size:11.5px;color:var(--ttp-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(l.subject)}${l.topic ? ` · ${esc(l.topic)}` : ''}</div>
                        </div>
                        <span class="ttp-badge ${l.status === 'completed' ? 'ttp-badge--success' : l.status === 'cancelled' ? 'ttp-badge--muted' : 'ttp-badge--accent'}">${esc(statusLabel(l.status))}</span>
                      </div>
                    `;
                  }
                  if (node.kind === 'personal_allday') {
                    const p = node.data;
                    return `<div class="ttp-rail-node" data-fc-personal="${esc(p.id)}" style="cursor:pointer"><div><strong style="font-size:13px"><span style="font-family:var(--ttp-font-mono);margin-right:6px;color:var(--ttp-sky)">Весь день</span>${esc(p.title)}</strong><div style="font-size:11.5px;color:var(--ttp-muted)">${esc(p.metadata?.calendar_name || 'Личное время')}</div></div><span class="ttp-badge ttp-badge--muted">Личное</span></div>`;
                  }
                  const p = node.data, sp = tzParts(p.temporal.start_at, state.timezone), ep = tzParts(p.temporal.end_at, state.timezone);
                  return `<div class="ttp-rail-node" data-fc-personal="${esc(p.id)}" style="cursor:pointer"><div><strong style="font-size:13px"><span style="font-family:var(--ttp-font-mono);margin-right:6px;color:var(--ttp-sky)">${esc(sp.time)}–${esc(ep.time)}</span>${esc(p.title)}</strong><div style="font-size:11.5px;color:var(--ttp-muted)">${esc(p.metadata?.calendar_name || 'Личное время')}</div></div><span class="ttp-badge ttp-badge--muted">Личное</span></div>`;
                }).join('') || `<div class="ttp-empty"><i class="ph ph-sun-horizon"></i><h4>Свободный день</h4><p>На ${esc(formatRuDateHuman(dateIso))} уроки не запланированы.</p></div>`}
              </div>
            </div>
          </div>

          <div class="ttp-focus-col">
            <div class="ttp-card">
              <div class="ttp-card-head"><h3 class="ttp-card-title"><i class="ph ph-pencil-simple-line" style="color:var(--ttp-warning)"></i>Проверка ДЗ и дедлайны</h3><span class="ttp-badge ttp-badge--warning">${attnRows.length}</span></div>
              <div class="ttp-flow-list">
                ${attnRows.map((a) => `<a href="${esc(a.url)}" class="ttp-flow-item" style="text-decoration:none;color:inherit"><div><strong style="font-size:12.5px">${esc(a.title)}</strong><div style="font-size:11.5px;color:var(--ttp-muted)">${esc(a.sub)}</div></div><span class="ttp-badge ttp-badge--warning">${esc(a.badge)}</span></a>`).join('') || '<div class="ttp-empty" style="padding:16px"><p>Очередь проверки пуста</p></div>'}
              </div>
            </div>
            <div class="ttp-card">
              <div class="ttp-card-head"><h3 class="ttp-card-title"><i class="ph ph-check-square-offset" style="color:var(--ttp-success)"></i>Подготовка и дела дня</h3></div>
              <div class="ttp-flow-list">
                ${dayTasks.slice(0, 6).map((t) => `<div class="ttp-flow-item" style="cursor:default;flex-wrap:wrap;gap:8px;min-width:0"><button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" style="font-size:12.5px;font-weight:600;text-align:left;padding:2px 4px;flex:1 1 160px;min-width:0;justify-content:flex-start;white-space:normal;overflow-wrap:anywhere;word-break:break-word;line-height:1.3" data-fc-task="${t.id}">${esc(t.title)}</button><div style="display:flex;gap:4px;flex-shrink:0;margin-left:auto"><button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" style="flex-shrink:0" data-fc-plan-task="${t.id}">В сетку</button><button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" style="flex-shrink:0" data-fc-done-task="${t.id}">Готово</button></div></div>`).join('') || '<div class="ttp-empty" style="padding:16px"><p>Подготовительных задач на день нет</p></div>'}
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    panel.querySelector('[data-fc-break]')?.addEventListener('click', () => {
      const nowP = tzParts(new Date(), state.timezone);
      openPersonalComposer('event', { title: 'Перерыв', date: dateIso, start_time: nowP ? nowP.time : '14:00', duration: 15 });
    });
    panel.querySelector('[data-fc-prep]')?.addEventListener('click', () => openPersonalComposer('task', { planned_on: dateIso }));
    panel.querySelector('[data-fc-new]')?.addEventListener('click', (e) => openQuickComposer(e.currentTarget, { date: dateIso }));
    panel.querySelectorAll('[data-fc-gap]').forEach((g) => g.addEventListener('click', (e) => openQuickComposer(e.currentTarget, { date: dateIso, start_time: g.dataset.fcGap })));
    panel.querySelectorAll('[data-fc-inspect]').forEach((el) => el.addEventListener('click', (e) => {
      e.preventDefault();
      const lid = Number(el.dataset.fcInspect);
      selectBlockById(`lesson:${lid}`);
      if (!state.selectedItem && typeof nextOrLive !== 'undefined' && nextOrLive && Number(nextOrLive.lesson_id) === lid) {
        state.selectedItem = { kind: 'lesson', id: `lesson:${lid}`, data: nextOrLive };
      }
      state.inspectorOpen = true;
      renderInspector();
      const drawer = document.getElementById('ttp-inspector');
      if (drawer) {
        drawer.hidden = false;
        drawer.classList.add('is-open');
        drawer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
      if (typeof hydratePrevSummaries === 'function') hydratePrevSummaries(drawer || document);
    }));
    if (typeof hydratePrevSummaries === 'function') hydratePrevSummaries(panel);
    panel.querySelectorAll('[data-fc-personal]').forEach((el) => el.addEventListener('click', () => { selectBlockById(el.dataset.fcPersonal); state.inspectorOpen = true; renderInspector(); }));
    panel.querySelectorAll('[data-fc-task]').forEach((el) => el.addEventListener('click', () => {
      const t = state.tasks.find((x) => x.id === Number(el.dataset.fcTask));
      if (t) { state.selectedItem = { kind: 'task', id: `task:${t.id}`, data: t }; state.inspectorOpen = true; renderInspector(); }
    }));
    panel.querySelectorAll('[data-fc-resched]').forEach((el) => el.addEventListener('click', () => openRescheduleStudio(Number(el.dataset.fcResched))));
    panel.querySelectorAll('[data-fc-plan-task]').forEach((el) => el.addEventListener('click', () => {
      const t = state.tasks.find((x) => x.id === Number(el.dataset.fcPlanTask));
      if (t) openPersonalComposer('task_block', { task_id: t.id, title: t.title, date: dateIso, start_time: '12:00', duration: 45 });
    }));
    panel.querySelectorAll('[data-fc-done-task]').forEach((el) => el.addEventListener('click', async () => {
      const t = state.tasks.find((x) => x.id === Number(el.dataset.fcDoneTask));
      await api(`/api/timespace/tasks/${t.id}`, { method: 'PATCH', body: { status: 'completed', revision: t?.revision } });
      await refreshAllData();
    }));
  }

  function renderMonth() {
    const panel = root.querySelector('[data-view-panel="month"]');
    const dt = parseIsoDate(state.focusedDate), m = dt.getUTCMonth();
    const first = new Date(Date.UTC(dt.getUTCFullYear(), m, 1, 12));
    const startIso = addDays(formatIsoDate(first), -weekdayIndex(formatIsoDate(first)));
    const cells = Array.from({ length: 42 }, (_, i) => addDays(startIso, i));

    panel.innerHTML = `
      <div class="ttp-month-toolbar">
        <div class="ttp-month-toolbar-actions"><button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs ${state.monthHeatmap ? 'is-active' : ''}" data-toggle-heatmap><i class="ph ph-fire"></i>Тепловая карта нагрузки</button></div>
      </div>
      <div class="ttp-month-weekdays">${RU_WD_SHORT.map((w) => `<span>${w}</span>`).join('')}</div>
      <div class="ttp-month-grid">
        ${cells.map((cIso) => {
          const cDt = parseIsoDate(cIso), isOther = cDt.getUTCMonth() !== m;
          const dayLessons = filteredLessons().filter((l) => l.start_date === cIso);
          const dayPers = personalItemsOnDate(cIso).map((p) => {
            const pHex = resolveColorHex(p.metadata?.color_token || p.category, '#0284c7');
            const sp = p.temporal?.kind === 'interval' ? tzParts(p.temporal.start_at, state.timezone) : null;
            return { id: p.id, time: sp ? sp.time : 'Весь д.', title: p.title, hex: pHex };
          });
          const hrs = dayLessons.filter((l) => l.status !== 'cancelled').reduce((s, l) => s + Number(l.duration_minutes || 60), 0) / 60;
          const heatBg = state.monthHeatmap && hrs > 0 ? `background:rgba(99,84,221,${Math.min(0.28, 0.06 + hrs * 0.04)});` : '';
          const pills = [
            ...dayLessons.map((l) => ({ sortKey: l.start_time || '99:99', html: `<div class="ttp-month-pill ttp-event--${l.status || 'planned'}">${esc(l.start_time)} ${esc(l.student_name)}</div>` })),
            ...dayPers.map((p) => ({ sortKey: p.time === 'Весь д.' ? '00:00' : p.time, html: `<div class="ttp-month-pill" style="border-left:2px solid ${esc(p.hex)};background:color-mix(in srgb, ${esc(p.hex)} 12%, #fff);color:var(--ttp-ink)">${esc(p.time)} ${esc(p.title)}</div>` })),
          ].sort((a, b) => a.sortKey.localeCompare(b.sortKey)).map((x) => x.html);
          return `
            <div class="ttp-month-cell ${isOther ? 'is-other' : ''} ${cIso === state.todayIso ? 'is-today' : ''}" data-month-day="${cIso}" style="${heatBg}">
              <div class="ttp-month-cell-top"><span class="ttp-month-num">${cDt.getUTCDate()}</span>${hrs > 0 ? `<span class="ttp-month-hrs">${hrs.toFixed(1).replace('.0', '')}ч</span>` : ''}</div>
              ${pills.slice(0, 3).join('')}
              ${pills.length > 3 ? `<div style="font-size:10.5px;color:var(--ttp-accent);font-weight:700">+ ещё ${pills.length - 3}</div>` : ''}
            </div>
          `;
        }).join('')}
      </div>
    `;
    panel.querySelector('[data-toggle-heatmap]')?.addEventListener('click', () => { state.monthHeatmap = !state.monthHeatmap; renderMonth(); });
    panel.querySelectorAll('[data-month-day]').forEach((cell) => cell.addEventListener('click', () => { state.focusedDate = cell.dataset.monthDay; setView('day'); }));
  }

  function renderAgenda() {
    captureWorkspaceScroll();
    const panel = root.querySelector('[data-view-panel="agenda"]');
    const agKind = state.filters.agendaKind || 'all';
    const lessonEntries = (agKind === 'personal' ? [] : filteredLessons()).map((l) => ({
      kind: 'lesson',
      date: l.start_date,
      sortKey: l.start_iso || `${l.start_date}T${l.start_time}`,
      lesson: l,
    }));
    const personalEntries = (agKind === 'lessons' || state.filters.status || state.filters.recurringOnly ? [] : filteredPersonalItems()).map((item) => {
      const t = item.temporal || {};
      if (t.kind === 'all_day' && t.start_date) {
        return { kind: 'personal', date: t.start_date, sortKey: `${t.start_date}T00:00:00Z`, timeLabel: 'Весь день', item };
      }
      if (t.kind === 'date_only' && t.date) {
        return { kind: 'personal', date: t.date, sortKey: `${t.date}T00:00:00Z`, timeLabel: 'На день', item };
      }
      const iso = t.start_at || t.at;
      const sp = iso ? tzParts(iso, state.timezone) : null;
      const ep = t.end_at ? tzParts(t.end_at, state.timezone) : null;
      if (!sp) return null;
      return { kind: 'personal', date: sp.date, sortKey: iso, timeLabel: ep ? `${sp.time}–${ep.time}` : sp.time, item };
    }).filter(Boolean);
    const allEntries = [...lessonEntries, ...personalEntries].sort((a, b) => a.sortKey.localeCompare(b.sortKey));
    const pageSize = 15, totalPages = Math.max(1, Math.ceil(allEntries.length / pageSize));
    const page = Math.min(totalPages, Math.max(1, state.filters.agendaPage));
    const slice = allEntries.slice((page - 1) * pageSize, page * pageSize);
    const groups = new Map();
    for (const e of slice) { if (!groups.has(e.date)) groups.set(e.date, []); groups.get(e.date).push(e); }

    panel.innerHTML = `
      <div class="ttp-agenda-wrap">
        <div class="ttp-agenda-filters">
          <div class="ttp-input-box" style="width:240px"><i class="ph ph-magnifying-glass"></i><input type="search" placeholder="Ученик / тема / событие…" value="${esc(state.filters.search)}" data-ag-search></div>
          <button type="button" class="ttp-chip-btn ${agKind === 'all' && state.filters.status === '' && !state.filters.recurringOnly ? 'is-active' : ''}" data-ag-reset>Все</button>
          <button type="button" class="ttp-chip-btn ${agKind === 'lessons' ? 'is-active' : ''}" data-ag-kind="lessons">Уроки</button>
          <button type="button" class="ttp-chip-btn ${agKind === 'personal' ? 'is-active' : ''}" data-ag-kind="personal">Личное</button>
          <button type="button" class="ttp-chip-btn ${state.filters.status === 'planned' ? 'is-active' : ''}" data-ag-st="planned">План</button>
          <button type="button" class="ttp-chip-btn ${state.filters.status === 'completed' ? 'is-active' : ''}" data-ag-st="completed">Проведён</button>
          <button type="button" class="ttp-chip-btn ${state.filters.status === 'cancelled' ? 'is-active' : ''}" data-ag-st="cancelled">Отменён</button>
          <button type="button" class="ttp-chip-btn ${state.filters.recurringOnly ? 'is-active' : ''}" data-ag-rec>Регулярные</button>
        </div>
        <div class="ttp-agenda-list">
          ${[...groups.entries()].map(([dIso, list]) => `
            <div class="ttp-agenda-day-group">
              <div class="ttp-agenda-day-title">${esc(RU_WD_FULL[weekdayIndex(dIso)])} · ${esc(formatRuDateHuman(dIso))}</div>
              ${list.map((e) => {
                if (e.kind === 'lesson') {
                  const l = e.lesson;
                  return `<div class="ttp-flow-item" data-ag-lesson="${l.lesson_id}"><div><strong>${esc(l.start_time)}–${esc(l.end_time)} · ${esc(l.student_name)}</strong><div style="font-size:11.5px;color:var(--ttp-muted)">${esc(l.subject)}${l.topic ? ` · ${esc(l.topic)}` : ''}${l.is_recurring ? ' · Серия' : ''}</div></div><span class="ttp-badge ${l.status === 'completed' ? 'ttp-badge--success' : l.status === 'cancelled' ? 'ttp-badge--muted' : 'ttp-badge--accent'}">${esc(statusLabel(l.status))}</span></div>`;
                }
                const it = e.item;
                return `<div class="ttp-flow-item" data-ag-personal="${esc(it.id)}"><div><strong>${esc(e.timeLabel)} · ${esc(it.title)}</strong><div style="font-size:11.5px;color:var(--ttp-muted)">${esc(it.metadata?.calendar_name || 'Личное пространство')}</div></div><span class="ttp-badge ttp-badge--muted">Личное</span></div>`;
              }).join('')}
            </div>
          `).join('') || `<div class="ttp-empty"><i class="ph ph-list-dashes"></i><strong>Записей по фильтрам не найдено</strong><p>Сбросьте поиск или выберите другой фильтр.</p></div>`}
        </div>
        <div class="ttp-agenda-pager">
          <span style="font-size:12px;color:var(--ttp-muted)">Всего: ${allEntries.length} · Стр. ${page}/${totalPages}</span>
          <div style="display:flex;gap:6px"><button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-ag-prev ${page <= 1 ? 'disabled' : ''}>Назад</button><button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-ag-next ${page >= totalPages ? 'disabled' : ''}>Вперёд</button></div>
        </div>
      </div>
    `;
    panel.querySelector('[data-ag-search]')?.addEventListener('input', (e) => { state.filters.search = e.target.value; state.filters.agendaPage = 1; renderAgenda(); });
    panel.querySelector('[data-ag-reset]')?.addEventListener('click', () => { state.filters.agendaKind = 'all'; state.filters.status = ''; state.filters.recurringOnly = false; state.filters.agendaPage = 1; renderAgenda(); });
    panel.querySelectorAll('[data-ag-kind]').forEach((b) => b.addEventListener('click', () => { state.filters.agendaKind = state.filters.agendaKind === b.dataset.agKind ? 'all' : b.dataset.agKind; state.filters.agendaPage = 1; renderAgenda(); }));
    panel.querySelectorAll('[data-ag-st]').forEach((b) => b.addEventListener('click', () => { state.filters.status = state.filters.status === b.dataset.agSt ? '' : b.dataset.agSt; state.filters.agendaPage = 1; renderAgenda(); }));
    panel.querySelector('[data-ag-rec]')?.addEventListener('click', () => { state.filters.recurringOnly = !state.filters.recurringOnly; state.filters.agendaPage = 1; renderAgenda(); });
    panel.querySelector('[data-ag-prev]')?.addEventListener('click', () => { state.filters.agendaPage = Math.max(1, page - 1); state.scrollAnchor.agendaTop = 0; renderAgenda(); });
    panel.querySelector('[data-ag-next]')?.addEventListener('click', () => { state.filters.agendaPage = Math.min(totalPages, page + 1); state.scrollAnchor.agendaTop = 0; renderAgenda(); });
    panel.querySelectorAll('[data-ag-lesson]').forEach((r) => r.addEventListener('click', () => { selectBlockById(`lesson:${r.dataset.agLesson}`); state.inspectorOpen = true; renderInspector(); }));
    panel.querySelectorAll('[data-ag-personal]').forEach((r) => r.addEventListener('click', () => { selectBlockById(r.dataset.agPersonal); state.inspectorOpen = true; renderInspector(); }));
    const agList = panel.querySelector('.ttp-agenda-list');
    if (agList && state.scrollAnchor.agendaTop > 0) {
      agList.scrollTop = Math.min(state.scrollAnchor.agendaTop, Math.max(0, agList.scrollHeight - agList.clientHeight));
    }
    if (state.scrollAnchor.focusSel?.attr === 'data-ag-search') {
      const sInp = panel.querySelector('[data-ag-search]');
      if (sInp) {
        sInp.focus({ preventScroll: true });
        try { sInp.setSelectionRange(state.scrollAnchor.focusSel.start, state.scrollAnchor.focusSel.end); } catch (_) {}
      }
      state.scrollAnchor.focusSel = null;
    }
  }

  function renderView() {
    root.querySelectorAll('[data-view-panel]').forEach((p) => { p.hidden = p.dataset.viewPanel !== state.view; });
    root.querySelectorAll('[data-view]').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.view === state.view)));
    updateHeaderPeriod();
    renderMobileStrip();
    if (state.view === 'week') renderWeekOrDayGrid('week');
    else if (state.view === 'day') renderWeekOrDayGrid('day');
    else if (state.view === 'focus') renderFocus();
    else if (state.view === 'month') renderMonth();
    else if (state.view === 'agenda') renderAgenda();
  }

  function renderMobileStrip() {
    const strip = root.querySelector('[data-mobile-strip]');
    if (!strip) return;
    const showStrip = state.view === 'day' || state.view === 'focus';
    strip.hidden = !showStrip;
    if (!showStrip) return;
    const ws = weekStartOf(state.focusedDate);
    strip.innerHTML = Array.from({ length: 7 }, (_, i) => {
      const iso = addDays(ws, i), dt = parseIsoDate(iso);
      return `<button type="button" class="ttp-mobile-day ${iso === state.focusedDate ? 'is-active' : ''}" data-mobile-date="${iso}"><span>${RU_WD_SHORT[i]}</span><strong>${dt.getUTCDate()}</strong></button>`;
    }).join('');
    strip.querySelectorAll('[data-mobile-date]').forEach((b) => b.addEventListener('click', () => { state.focusedDate = b.dataset.mobileDate; renderAll(); }));
  }

  // =========================================================================
  // 10. ADAPTIVE INSPECTOR (9 CONTEXTS)
  // =========================================================================
  function selectBlockById(blockId, anchorEl = null) {
    if (blockId.startsWith('lesson:')) {
      const lid = Number(blockId.split(':')[1]);
      const l = state.lessons.find((x) => Number(x.lesson_id) === lid);
      if (l) {
        state.selectedItem = { kind: 'lesson', id: blockId, data: l };
        if (state.inspectorOpen || state.inspectorPinned) renderInspector();
        else if (anchorEl) openQuickPeek(anchorEl, blockId);
        renderView();
      }
      return;
    }
    if (blockId.startsWith('reminder_cluster:')) {
      if (anchorEl) openQuickPeek(anchorEl, blockId);
      return;
    }
    const item = state.calendarItems.find((i) => i.id === blockId);
    if (item) {
      state.selectedItem = { kind: 'personal', id: blockId, data: item };
      if (state.inspectorOpen || state.inspectorPinned) renderInspector();
      else if (anchorEl) openQuickPeek(anchorEl, blockId);
      renderView();
    }
  }

  const _prevSummaryCache = new Map();
  function hydratePrevSummaries(container) {
    if (!container) return;
    container.querySelectorAll('[data-prev-summary-for]').forEach(async (el) => {
      const lid = Number(el.dataset.prevSummaryFor);
      if (!lid || el.dataset.prevSummaryLoaded === '1') return;
      el.dataset.prevSummaryLoaded = '1';
      let summary = _prevSummaryCache.get(lid);
      if (summary === undefined) {
        try {
          const r = await api(`/api/schedule/lesson/${lid}/previous-summary`);
          summary = r && r.ok ? (r.summary || null) : null;
        } catch (_) {
          summary = null;
        }
        _prevSummaryCache.set(lid, summary);
      }
      if (!summary || !(summary.notes || summary.homework_result_notes)) return;
      const fullText = [summary.notes, summary.homework_result_notes].filter(Boolean).join('\n');
      const isLong = fullText.length > 180;
      const shortText = isLong ? fullText.slice(0, 180) + '…' : fullText;
      el.style.display = 'block';
      el.innerHTML =
        `<div style="padding:10px 12px;border-radius:14px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;line-height:1.45;color:#334155">` +
        `<div style="font-size:11px;font-weight:800;color:#4f46e5;margin-bottom:4px;display:flex;align-items:center;gap:5px"><i class="ph-bold ph-notebook"></i>Итоги прошлого урока · ${esc(summary.subject || '')} · ${esc(summary.date_label || '')}</div>` +
        `<div data-ps-text style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(shortText)}</div>` +
        (isLong ? `<button type="button" data-ps-toggle style="margin-top:4px;background:none;border:none;padding:0;font-size:11px;font-weight:700;color:#4f46e5;cursor:pointer">Показать полностью</button>` : '') +
        `</div>`;
      if (isLong) {
        const btn = el.querySelector('[data-ps-toggle]');
        const txt = el.querySelector('[data-ps-text]');
        let expanded = false;
        btn?.addEventListener('click', () => {
          expanded = !expanded;
          txt.textContent = expanded ? fullText : shortText;
          btn.textContent = expanded ? 'Свернуть' : 'Показать полностью';
        });
      }
    });
  }

  function renderInspector() {
    captureWorkspaceScroll();
    const inspEl = root.querySelector('.ttp-inspector');
    inspEl?.classList.toggle('is-pinned', state.inspectorPinned);
    root.classList.toggle('is-inspector-closed', !state.inspectorOpen);
    root.querySelector('[data-action="toggle-inspector"]')?.setAttribute('aria-expanded', String(state.inspectorOpen));
    root.querySelector('[data-pin-inspector]')?.classList.toggle('is-active', state.inspectorPinned);
    const scrim = root.querySelector('[data-inspector-scrim]');
    if (scrim) scrim.hidden = !(state.inspectorOpen && window.innerWidth <= 1024);

    const eyebrow = root.querySelector('[data-inspector-eyebrow]');
    const title = root.querySelector('[data-inspector-title]');
    const homeBtn = root.querySelector('[data-inspector-home]');
    const body = root.querySelector('[data-inspector-body]');
    const sel = state.selectedItem;
    homeBtn.hidden = !sel;

    const nextKey = sel ? sel.id : 'overview';
    if (state.scrollAnchor.inspectorKey && state.scrollAnchor.inspectorKey !== nextKey) {
      state.scrollAnchor.inspectorTop = 0;
    }
    state.scrollAnchor.inspectorKey = nextKey;

    (() => {
    if (!sel) {
      eyebrow.textContent = 'ОБЗОР';
      title.textContent = 'Рабочий ритм';
      const ls = filteredLessons();
      const planned = ls.filter((l) => l.status === 'planned').length;
      const conducted = ls.filter((l) => l.status === 'completed').length;
      const mins = ls.filter((l) => l.status !== 'cancelled').reduce((s, l) => s + Number(l.duration_minutes || 60), 0);
      const availHrs = state.availability.reduce((s, a) => s + Math.max(0, minutesFromHm(a.end_time) - minutesFromHm(a.start_time)) / 60, 0);
      const occPct = availHrs > 0 ? Math.min(100, Math.round(((mins / 60) / availHrs) * 100)) : 0;
      const nextL = ls.filter((l) => l.status === 'in_progress' || (l.status === 'planned' && Date.parse(l.end_iso) > Date.now())).sort((a, b) => a.start_iso.localeCompare(b.start_iso))[0];
      body.innerHTML = `
        <div class="ttp-stat-grid">
          <div class="ttp-stat-box"><div class="ttp-stat-val">${conducted} / ${planned}</div><div class="ttp-stat-lbl">Пров. / План</div></div>
          <div class="ttp-stat-box"><div class="ttp-stat-val">${(mins / 60).toFixed(1).replace('.0', '')} ч</div><div class="ttp-stat-lbl">Нагрузка недели</div></div>
        </div>
        ${availHrs > 0 ? `
          <div class="ttp-card" style="padding:10px 12px">
            <div style="display:flex;justify-content:space-between;gap:8px;font-size:11.5px;font-weight:600;margin-bottom:6px;align-items:baseline">
              <span>Занятость графика</span><span style="white-space:nowrap;flex-shrink:0">${occPct}% от ${availHrs.toFixed(0)} ч</span>
            </div>
            <div class="ttp-bar-track"><div class="ttp-bar-fill" style="width:${occPct}%"></div></div>
          </div>
        ` : ''}
        ${nextL ? `
          <div class="ttp-card ttp-hero-lesson">
            <span class="ttp-eyebrow">${nextL.status === 'in_progress' ? 'ИДЁТ СЕЙЧАС' : 'БЛИЖАЙШЕЕ ЗАНЯТИЕ'}</span>
            <div style="font-weight:700;margin-top:4px">${esc(nextL.student_name)}</div>
            <div style="font-size:12px;color:var(--ttp-muted)">${esc(formatRuDateHuman(nextL.start_date))} · ${esc(nextL.start_time)}–${esc(nextL.end_time)}</div>
            <div style="display:flex;gap:6px;margin-top:9px">
              ${nextL.room_url ? `<a href="${esc(nextL.room_url)}" class="ttp-btn ttp-btn--primary ttp-btn--xs"><i class="ph ph-video-camera"></i>В комнату</a>` : ''}
              <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-ov-lesson="${nextL.lesson_id}">Карточка</button>
            </div>
          </div>
        ` : ''}
        <div class="ttp-card">
          <div class="ttp-card-head"><h3 class="ttp-card-title">Требует внимания</h3><span class="ttp-badge ttp-badge--warning">${state.attention.length}</span></div>
          <div class="ttp-flow-list">
            ${state.attention.slice(0, 4).map((a) => `<a href="${esc(a.url || '#')}" class="ttp-flow-item" style="text-decoration:none;color:inherit;padding:8px 10px"><div style="min-width:0"><strong style="font-size:12px;display:block">${esc(a.title)}</strong><div style="font-size:11px;color:var(--ttp-muted)">${esc(a.subtitle || '')}</div></div></a>`).join('') || '<div class="ttp-empty" style="padding:14px"><p>Всё под контролем</p></div>'}
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-ov-find><i class="ph ph-sparkle"></i>Найти окно</button>
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-ov-plan><i class="ph ph-kanban"></i>Перестройка</button>
        </div>
      `;
      body.querySelector('[data-ov-lesson]')?.addEventListener('click', (e) => selectBlockById(`lesson:${e.currentTarget.dataset.ovLesson}`));
      body.querySelector('[data-ov-find]')?.addEventListener('click', () => openFindTimeStudio());
      body.querySelector('[data-ov-plan]')?.addEventListener('click', () => { state.planningMode = true; renderAll(); });
      return;
    }

    if (sel.kind === 'lesson') {
      const l = state.lessons.find((x) => Number(x.lesson_id) === Number(sel.data.lesson_id)) || sel.data;
      if (!l._detailsFetched) {
        l._detailsFetched = true;
        api(`/api/schedule/lesson/${l.lesson_id}/details`).then((res) => {
          if (!res?.lesson) return;
          const patched = {
            ...l,
            ...res.lesson,
            last_cancel_reason: res.lesson.last_cancel_reason || null,
            last_reschedule_reason: res.lesson.last_reschedule_reason || null,
            schedule_history: Array.isArray(res.lesson.schedule_history) ? res.lesson.schedule_history : [],
            _detailsFetched: true,
          };
          state.lessonMetaCache.set(Number(l.lesson_id), patched);
          const idx = state.lessons.findIndex((x) => Number(x.lesson_id) === Number(l.lesson_id));
          if (idx >= 0) state.lessons[idx] = patched;
          if (state.selectedItem?.id === `lesson:${l.lesson_id}`) renderInspector();
        }).catch(() => {});
      }
      eyebrow.textContent = l.is_recurring ? 'РЕГУЛЯРНЫЙ УРОК' : 'КАРТОЧКА УРОКА';
      title.textContent = l.student_name || 'Ученик';
      const stTz = l.student_timezone || 'Europe/Moscow';
      const stStart = tzParts(l.start_iso, stTz), stEnd = tzParts(l.end_iso, stTz);
      const caps = l.capabilities || {};
      const isCancelled = l.status === 'cancelled';
      const isCompleted = l.status === 'completed';
      const inspStudent = state.students.find((s) => Number(s.student_id) === Number(l.student_id));
      const inspDirs = studentSubjectOptionsOf(inspStudent);
      let inspDir = resolveDirectionPick(inspStudent, { exam_course_id: l.exam_course_id, subject: l.subject });
      const historyRows = Array.isArray(l.schedule_history) ? l.schedule_history.slice(0, 4) : [];
      body.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">
          <span class="ttp-badge ${isCompleted ? 'ttp-badge--success' : isCancelled ? 'ttp-badge--muted' : l.status === 'in_progress' ? 'ttp-badge--danger' : 'ttp-badge--accent'}">${esc(statusLabel(l.status))}</span>
          <span style="font-size:12px;color:var(--ttp-muted)">${esc(l.direction_label || l.subject)} · ${l.duration_minutes || 60} мин</span>
        </div>
        <div class="ttp-tz-preview-box">
          <div><strong>Вы:</strong> ${esc(formatRuDateHuman(l.start_date))} · ${esc(l.start_time)}–${esc(l.end_time)}</div>
          <div><strong>Ученик (${esc(formatTzHuman(stTz))}):</strong> ${stStart ? `${esc(formatRuDateHuman(stStart.date))} · ${esc(stStart.time)}–${esc(stEnd?.time || '')}` : '—'}</div>
        </div>
        ${l.last_cancel_reason ? `<div class="ttp-conflict-banner"><strong>Причина отмены:</strong> ${esc(l.last_cancel_reason)}</div>` : ''}
        ${l.last_reschedule_reason && !isCancelled ? `<div class="ttp-conflict-banner" style="background:var(--ttp-subtle);border-color:var(--ttp-line);color:var(--ttp-ink)"><strong>Последний перенос:</strong> ${esc(l.last_reschedule_reason)}</div>` : ''}
        ${!isCancelled && l.room_url ? `<a href="${esc(l.room_url)}" class="ttp-btn ttp-btn--primary" style="width:100%"><i class="ph ph-video-camera"></i>Войти в интерактивную комнату</a>` : ''}
        <div class="ttp-dialog-section">
          <div data-prev-summary-for="${l.lesson_id}" style="display:none;margin:0 0 10px"></div>
          <div class="ttp-dialog-section-head">Материалы и заметки</div>
          ${caps.edit && !isCompleted && inspDirs.length > 1 ? `<div class="ttp-field"><label>Направление</label><button type="button" class="ttp-select-trigger" data-insp-direction><span data-insp-dir-label>${esc(formatDirectionOptionText(inspDir) || l.direction_label || l.subject)}</span><i class="ph ph-caret-down"></i></button></div>` : ''}
          <div class="ttp-field"><label>Тема</label><input type="text" class="ttp-input" value="${esc(l.topic || '')}" data-insp-topic ${caps.edit ? '' : 'disabled'}></div>
          <div class="ttp-field"><label>Заметки</label><textarea class="ttp-textarea" data-insp-notes ${caps.edit ? '' : 'disabled'}>${esc(l.notes || '')}</textarea></div>
          ${caps.edit ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-insp-save>Сохранить изменения</button>` : ''}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          ${!isCancelled && caps.move ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-insp-resched>Перенести</button>` : ''}
          ${!isCancelled && caps.move ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-insp-draft>В черновик</button>` : ''}
          ${l.is_recurring && l.recurring_slot_id ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-insp-series><i class="ph ph-arrows-clockwise"></i>Серия</button>` : ''}
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-insp-dup>Ещё урок</button>
          ${!isCancelled && caps.start ? `<button type="button" class="ttp-btn ttp-btn--soft ttp-btn--sm" data-insp-start>Начать</button>` : ''}
          ${caps.cancel ? `<button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--sm" data-insp-cancel>Отменить</button>` : ''}
          ${isCancelled && caps.edit ? `<button type="button" class="ttp-btn ttp-btn--soft ttp-btn--sm" data-insp-restore>Восстановить</button>` : ''}
          ${caps.delete ? `<button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--sm" data-insp-delete><i class="ph ph-trash"></i>Удалить</button>` : ''}
        </div>
        ${l.created_at || historyRows.length ? `
          <div class="ttp-card" style="padding:9px 10px">
            <div style="font-size:11px;font-weight:700;color:var(--ttp-muted);margin-bottom:4px">История изменений</div>
            ${l.created_at ? (() => { const cp = tzParts(l.created_at, state.timezone); return cp ? `<div style="font-size:11.5px;padding:2px 0;color:var(--ttp-muted)">• Создан: ${esc(formatRuDateShort(cp.date))} ${esc(cp.time)}</div>` : ''; })() : ''}
            ${historyRows.map((h) => {
              const fmtD = (iso) => { const p = iso ? tzParts(iso, state.timezone) : null; return p ? `${formatRuDateShort(p.date)} ${p.time}` : ''; };
              const atP = h.timestamp ? tzParts(h.timestamp, state.timezone) : null;
              const whenStr = atP ? ` <span style="color:var(--ttp-muted)">(${esc(formatRuDateShort(atP.date))} ${esc(atP.time)})</span>` : '';
              let descTxt = h.action === 'set_lesson_status'
                ? `Статус: ${statusLabel(h.new_status)}`
                : h.action === 'cancel_recurring_instance'
                  ? 'Отмена экземпляра'
                  : (h.old_date || h.new_date ? `Перенос: ${fmtD(h.old_date) || '—'} → ${fmtD(h.new_date) || '—'}` : 'Перенос');
              return `<div style="font-size:11.5px;padding:2px 0;color:var(--ttp-ink-secondary)">• ${esc(descTxt)}${h.reason ? ` — ${esc(h.reason)}` : ''}${whenStr}</div>`;
            }).join('')}
          </div>
        ` : ''}
        ${state.remindersEnabled ? (() => {
          const linkedRems = (state.remindersList || []).filter((r) => r.target?.type === 'lesson' && Number(r.target?.id) === Number(l.lesson_id));
          return `
            <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--sm" data-insp-rem><i class="ph ph-bell-ringing"></i>+ Напоминание к уроку</button>
            ${linkedRems.length ? `<div class="ttp-card" style="padding:8px 10px"><div style="font-size:11px;font-weight:700;color:var(--ttp-muted);margin-bottom:4px">Активные напоминания (${linkedRems.length})</div>${linkedRems.map((r) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:12px;padding:3px 0"><div style="min-width:0;overflow:hidden"><div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.title || 'Напоминание')}</div><div style="font-size:11px;color:var(--ttp-muted)">${esc(formatReminderRuleSummary(r, l.start_iso))}</div></div><div style="display:flex;gap:3px;flex-shrink:0"><button type="button" class="ttp-icon-mini" data-rem-edit="${esc(r.id)}" title="Изменить"><i class="ph ph-pencil-simple"></i></button><button type="button" class="ttp-icon-mini" data-rem-del="${esc(r.id)}" title="Удалить"><i class="ph ph-trash"></i></button></div></div>`).join('')}</div>` : ''}
          `;
        })() : ''}
      `;
      body.querySelector('[data-insp-direction]')?.addEventListener('click', (e) => {
        openCustomSelect(
          e.currentTarget,
          inspDirs.map((d) => ({ value: d.key, label: d.label, meta: d.balance_label || '' })),
          inspDir?.key || '',
          (val) => {
            inspDir = inspDirs.find((d) => d.key === val) || inspDir;
            const lbl = body.querySelector('[data-insp-dir-label]');
            if (lbl && inspDir) lbl.textContent = formatDirectionOptionText(inspDir);
          }
        );
      });
      body.querySelector('[data-insp-save]')?.addEventListener('click', async () => {
        try {
          const payload = {
            topic: body.querySelector('[data-insp-topic]').value.trim(),
            notes: body.querySelector('[data-insp-notes]').value.trim(),
          };
          if (inspDir && !isCompleted) {
            payload.subject = inspDir.subject;
            payload.exam_course_id = inspDir.exam_course_id;
            payload.course_key = inspDir.key;
          }
          await api(`/api/schedule/update_lesson/${l.lesson_id}`, { method: 'POST', body: payload });
          toast('Изменения сохранены', 'success'); await refreshAllData();
        } catch (err) { toast(err.message, 'error'); }
      });
      body.querySelector('[data-insp-resched]')?.addEventListener('click', () => openRescheduleStudio(l.lesson_id));
      body.querySelector('[data-insp-draft]')?.addEventListener('click', () => stageLessonDraft(l, l.start_iso, l.end_iso));
      body.querySelector('[data-insp-series]')?.addEventListener('click', () => openSeriesManager(l.recurring_slot_id));
      body.querySelector('[data-insp-dup]').addEventListener('click', () => openLessonStudio({ student_id: l.student_id, subject: l.subject, exam_course_id: l.exam_course_id, duration: l.duration_minutes }));
      body.querySelector('[data-insp-start]')?.addEventListener('click', async () => {
        try { await api(`/schedule/api/lesson/${l.lesson_id}/set-status`, { method: 'POST', body: { status: 'in_progress' } }); toast('Урок начат', 'success'); await refreshAllData(); }
        catch (err) { toast(err.message, 'error'); }
      });
      body.querySelector('[data-insp-cancel]')?.addEventListener('click', () => cancelLessonWithConfirm(l));
      body.querySelector('[data-insp-restore]')?.addEventListener('click', async () => {
        try {
          await api(`/schedule/api/lesson/${l.lesson_id}/set-status`, { method: 'POST', body: { status: 'planned' } });
          l._detailsFetched = false;
          toast('Урок восстановлен в план', 'success');
          await refreshAllData();
        } catch (err) { toast(err.message, 'error'); }
      });
      body.querySelector('[data-insp-delete]')?.addEventListener('click', () => deleteLessonWithConfirm(l));
      body.querySelector('[data-insp-rem]')?.addEventListener('click', () => openPersonalComposer('reminder', { target_type: 'lesson', target_id: l.lesson_id, title: `Урок: ${l.student_name}`, target_title: `${l.student_name} (${l.subject || 'Занятие'})`, target_start_iso: l.start_iso, target_end_iso: l.end_iso }));
      body.querySelectorAll('[data-rem-edit]').forEach((b) => b.addEventListener('click', () => {
        const rem = (state.remindersList || []).find((x) => String(x.id) === String(b.dataset.remEdit));
        if (rem) openPersonalComposer('reminder', { reminder: rem, target_type: 'lesson', target_id: l.lesson_id, target_title: `${l.student_name} (${l.subject || 'Занятие'})`, target_start_iso: l.start_iso, target_end_iso: l.end_iso });
      }));
      body.querySelectorAll('[data-rem-del]').forEach((b) => b.addEventListener('click', () => deleteReminderById(b.dataset.remDel)));
      return;
    }

    if (sel.kind === 'student') {
      const st = sel.data;
      eyebrow.textContent = 'КОНТЕКСТ УЧЕНИКА';
      title.textContent = st.name;
      const stLessons = state.lessons.filter((l) => Number(l.student_id) === Number(st.student_id));
      const stSeries = state.series.filter((sr) => Number(sr.student_id) === Number(st.student_id));
      const stHw = state.homework.filter((h) => Number(h.student_id) === Number(st.student_id));
      body.innerHTML = `
        <div style="font-size:12.5px;color:var(--ttp-muted)">Предметы: <strong>${esc((st.subjects || []).join(', ') || primarySubject(st))}</strong> · ${esc(formatTzHuman(st.timezone || 'Europe/Moscow'))}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-st-assign>+ Назначить</button>
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-st-find>Найти окно</button>
          <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-st-filter>Отфильтровать</button>
        </div>
        <div class="ttp-card"><div class="ttp-card-head"><h3 class="ttp-card-title">Регулярные серии (${stSeries.length})</h3></div>${stSeries.map((sr) => `<button type="button" class="ttp-insp-row-btn" data-st-sr="${sr.slot_id}"><span>${RU_WD_SHORT[sr.weekday]} · ${esc(sr.time_hhmm)} (${sr.duration}м)</span><i class="ph ph-caret-right"></i></button>`).join('') || '<div style="font-size:12px;color:var(--ttp-muted)">Нет серий</div>'}</div>
        <div class="ttp-card"><div class="ttp-card-head"><h3 class="ttp-card-title">Домашние задания (${stHw.length})</h3></div>${stHw.slice(0, 4).map((h) => `<a href="${esc(h.url)}" style="display:block;font-size:12px;padding:3px 0;color:var(--ttp-accent)">${esc(h.title)} · ${esc(h.status)}</a>`).join('') || '<div style="font-size:12px;color:var(--ttp-muted)">Заданий нет</div>'}</div>
        <div class="ttp-card"><div class="ttp-card-head"><h3 class="ttp-card-title">Занятия (${stLessons.length})</h3></div>${stLessons.slice(0, 5).map((l) => `<button type="button" class="ttp-insp-row-btn" data-st-ls="${l.lesson_id}"><span>${esc(formatRuDateShort(l.start_date))} ${esc(l.start_time)} · ${esc(statusLabel(l.status))}</span><i class="ph ph-caret-right"></i></button>`).join('') || '<div style="font-size:12px;color:var(--ttp-muted)">В периоде занятий нет</div>'}</div>
      `;
      body.querySelector('[data-st-assign]').addEventListener('click', () => openLessonStudio({ student_id: st.student_id }));
      body.querySelector('[data-st-find]').addEventListener('click', () => openFindTimeStudio(st.student_id));
      body.querySelector('[data-st-filter]').addEventListener('click', () => { state.filters.studentId = st.student_id; renderAll(); });
      body.querySelectorAll('[data-st-sr]').forEach((b) => b.addEventListener('click', () => openSeriesManager()));
      body.querySelectorAll('[data-st-ls]').forEach((b) => b.addEventListener('click', () => { selectBlockById(`lesson:${b.dataset.stLs}`); state.inspectorOpen = true; renderInspector(); }));
      return;
    }

    if (sel.kind === 'task') {
      const t = state.tasks.find((x) => x.id === sel.data.id) || sel.data;
      const isLive = state.tasks.some((x) => x.id === t.id);
      const isDeleted = !isLive || Boolean(t.deleted_at);
      eyebrow.textContent = 'ЗАДАЧА / ПОДГОТОВКА';
      title.textContent = t.title;
      const cl = Array.isArray(t.checklist) ? t.checklist : [];
      body.innerHTML = `
        <div style="font-size:12px;color:var(--ttp-muted)">Статус: <strong>${esc(isDeleted ? 'Удалена (в корзине)' : t.status === 'completed' ? 'Выполнено' : 'Активна')}</strong> · План: ${esc(t.planned_on ? formatRuDateHuman(t.planned_on) : 'Inbox (без даты)')}</div>
        <div class="ttp-card">
          <div class="ttp-card-head"><h3 class="ttp-card-title">Чек-лист</h3></div>
          <div style="display:flex;flex-direction:column;gap:5px">
            ${cl.map((c, idx) => `<label class="ttp-layer-row"><input type="checkbox" class="ttp-cal-toggle ttp-cal-toggle--emerald" data-cl-idx="${idx}" ${c.done ? 'checked' : ''} ${isDeleted ? 'disabled' : ''}><span>${esc(c.text)}</span></label>`).join('') || '<div style="font-size:12px;color:var(--ttp-muted)">Пунктов нет</div>'}
          </div>
          ${!isDeleted ? `<form data-cl-add style="display:flex;gap:5px;margin-top:8px"><input type="text" class="ttp-input" style="min-height:30px;padding:4px 8px" placeholder="Новый пункт…"><button type="submit" class="ttp-btn ttp-btn--secondary ttp-btn--xs">+</button></form>` : `<div style="font-size:11.5px;color:var(--ttp-muted);margin-top:6px">Восстановите задачу из корзины, чтобы редактировать чек-лист.</div>`}
        </div>
        ${!isDeleted ? `
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <button type="button" class="ttp-btn ttp-btn--soft ttp-btn--sm" data-tk-toggle-status>${t.status === 'completed' ? 'Вернуть в работу' : 'Выполнено'}</button>
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-tk-block><i class="ph ph-calendar-plus"></i>Поставить в сетку</button>
          </div>
        ` : ''}
      `;
      const patchTask = async (patchBody) => {
        try {
          const latest = state.tasks.find((x) => x.id === t.id) || t;
          const res = await api(`/api/timespace/tasks/${t.id}`, { method: 'PATCH', body: { ...patchBody, revision: latest.revision } });
          if (res?.item) {
            state.selectedItem = { kind: 'task', id: `task:${t.id}`, data: res.item };
            const idx = state.tasks.findIndex((x) => x.id === t.id);
            if (idx >= 0) state.tasks[idx] = res.item;
          }
          await refreshAllData();
        } catch (err) { toast(err.message || 'Не удалось обновить задачу', 'error'); }
      };
      body.querySelectorAll('[data-cl-idx]').forEach((cb) => cb.addEventListener('change', () => {
        const nextCl = cl.map((c, i) => i === Number(cb.dataset.clIdx) ? { ...c, done: cb.checked } : c);
        patchTask({ checklist: nextCl });
      }));
      body.querySelector('[data-cl-add]')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const txt = e.target.querySelector('input').value.trim();
        if (!txt) return;
        const nextCl = [...cl, { id: String(Date.now()), text: txt, done: false }];
        patchTask({ checklist: nextCl });
      });
      body.querySelector('[data-tk-toggle-status]')?.addEventListener('click', () => {
        patchTask({ status: t.status === 'completed' ? 'active' : 'completed' });
      });
      body.querySelector('[data-tk-block]')?.addEventListener('click', () => openPersonalComposer('task_block', { task_id: t.id, title: t.title, date: t.planned_on || state.focusedDate }));
      return;
    }

    if (sel.kind === 'personal') {
      const item = sel.data;
      const isEvent = item.source?.domain === 'timespace_event';
      const targetType = isEvent ? 'personal_event' : (item.source?.domain === 'timespace_task_block' ? 'planned_task_block' : null);
      const linkedRems = targetType ? (state.remindersList || []).filter((r) => r.target?.type === targetType && Number(r.target?.id) === Number(item.source?.entity_id)) : [];
      eyebrow.textContent = 'ЛИЧНЫЙ TIMESPACE';
      title.textContent = item.title;
      body.innerHTML = `
        <div style="font-size:12.5px;color:var(--ttp-muted)">Категория: ${esc(item.metadata?.calendar_name || item.type)}</div>
        ${item.metadata?.description ? `<div class="ttp-card" style="font-size:12.5px">${esc(item.metadata.description)}</div>` : ''}
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          ${isEvent ? `<button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-pers-edit>Изменить</button>` : ''}
          ${item.capabilities?.duplicate ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--sm" data-pers-dup>Дублировать</button>` : ''}
          ${item.capabilities?.delete ? `<button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--sm" data-pers-del>Удалить</button>` : ''}
        </div>
        ${state.remindersEnabled && targetType ? `
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--sm" data-pers-rem><i class="ph ph-bell-ringing"></i>+ Напоминание</button>
          ${linkedRems.length ? `<div class="ttp-card" style="padding:8px 10px"><div style="font-size:11px;font-weight:700;color:var(--ttp-muted);margin-bottom:4px">Активные напоминания (${linkedRems.length})</div>${linkedRems.map((r) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:12px;padding:3px 0"><div style="min-width:0;overflow:hidden"><div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.title || 'Напоминание')}</div><div style="font-size:11px;color:var(--ttp-muted)">${esc(formatReminderRuleSummary(r, item.temporal?.start_at))}</div></div><div style="display:flex;gap:3px;flex-shrink:0"><button type="button" class="ttp-icon-mini" data-rem-edit="${esc(r.id)}" title="Изменить"><i class="ph ph-pencil-simple"></i></button><button type="button" class="ttp-icon-mini" data-rem-del="${esc(r.id)}" title="Удалить"><i class="ph ph-trash"></i></button></div></div>`).join('')}</div>` : ''}
        ` : ''}
      `;
      body.querySelector('[data-pers-edit]')?.addEventListener('click', () => openPersonalComposer('event_edit', { item }));
      body.querySelector('[data-pers-dup]')?.addEventListener('click', (e) => openCustomSelect(e.currentTarget, [
        { value: '0', label: 'На тот же день' },
        { value: '1', label: 'На следующий день (+1 д)' },
        { value: '7', label: 'Через неделю (+7 д)' },
        { value: 'pick', label: 'Выбрать дату…' },
      ], '1', async (choice) => {
        const runDup = async (dupBody) => {
          try {
            await api(`/api/timespace/events/${item.source.entity_id}/duplicate`, { method: 'POST', body: dupBody });
            toast('Событие продублировано', 'success');
            await refreshAllData();
          } catch (err) { toast(err.message, 'error'); }
        };
        if (choice === 'pick') {
          openDatePopover(body.querySelector('[data-pers-dup]') || e.currentTarget, state.focusedDate, (d) => runDup({ target_date: d }));
        } else {
          await runDup({ offset_days: Number(choice) });
        }
      }));
      body.querySelector('[data-pers-del]')?.addEventListener('click', async () => {
        if (item.source?.domain === 'timespace_event') await api(`/api/timespace/event/${item.source.entity_id}`, { method: 'DELETE' });
        else if (item.source?.domain === 'timespace_task_block') await api(`/api/timespace/block/${item.source.entity_id}`, { method: 'DELETE' });
        state.selectedItem = null; toast('Удалено', 'info'); await refreshAllData();
      });
      body.querySelector('[data-pers-rem]')?.addEventListener('click', () => openPersonalComposer('reminder', { target_type: targetType, target_id: item.source.entity_id, title: item.title, target_title: item.title, target_start_iso: item.temporal?.start_at, target_end_iso: item.temporal?.end_at }));
      body.querySelectorAll('[data-rem-edit]').forEach((b) => b.addEventListener('click', () => {
        const rem = (state.remindersList || []).find((x) => String(x.id) === String(b.dataset.remEdit));
        if (rem) openPersonalComposer('reminder', { reminder: rem, target_type: targetType, target_id: item.source.entity_id, target_title: item.title, target_start_iso: item.temporal?.start_at, target_end_iso: item.temporal?.end_at });
      }));
      body.querySelectorAll('[data-rem-del]').forEach((b) => b.addEventListener('click', () => deleteReminderById(b.dataset.remDel)));
    }
    })();
    if (body && state.scrollAnchor.inspectorTop > 0) {
      body.scrollTop = Math.min(state.scrollAnchor.inspectorTop, Math.max(0, body.scrollHeight - body.clientHeight));
    }
  }

  // =========================================================================
  // 11. STUDIOS: LESSON STUDIO, RESCHEDULE, SERIES CONSTRUCTOR, AVAILABILITY PAINTER, FIND TIME, PERSONAL FULL, ANALYTICS
  // =========================================================================
  function openLessonStudio(defaults = {}) {
    const dlg = root.querySelector('[data-lesson-dialog]');
    const body = dlg.querySelector('[data-lesson-dlg-body]');
    let mode = defaults.mode || 'single';
    let studentId = defaults.student_id || (state.students[0]?.student_id ?? null);
    let dateIso = defaults.date || state.focusedDate;
    let endDateIso = '';
    let startTime = defaults.start_time || '15:00';
    let duration = Number(defaults.duration || state.lastDuration || 60);
    const initSt = state.students.find((s) => Number(s.student_id) === Number(studentId));
    let selectedDir = resolveDirectionPick(initSt, defaults);
    let topicVal = defaults.topic || '';
    let notesVal = defaults.notes || '';
    let allowOutsideAvail = false;
    let submitting = false;

    const renderStudio = () => {
      const sMin = minutesFromHm(startTime);
      const endAbsMin = sMin + Number(duration || 60);
      const endTimeHm = hmFromMinutes(endAbsMin % 1440);
      const rollsOverMidnight = endAbsMin >= 1440;
      const durValid = duration >= 15 && duration <= 360;
      dlg.querySelectorAll('[data-lesson-mode]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.lessonMode === mode)));
      const st = state.students.find((s) => Number(s.student_id) === Number(studentId));
      const stTz = st?.timezone || 'Europe/Moscow';
      const stDirs = studentSubjectOptionsOf(st);
      if (stDirs.length === 1 && (!selectedDir || selectedDir.key !== stDirs[0].key)) {
        selectedDir = stDirs[0];
      }
      const durNum = Number(duration || 60);
      const billedUnitsPreview = Math.max(1, Math.ceil(durNum / 60));
      let tzHtml = '', cflHtml = '';
      try {
        const sUtc = localToUtcIso(dateIso, startTime, state.timezone);
        const eUtc = new Date(Date.parse(sUtc) + duration * 60000);
        const tEnd = tzParts(eUtc, state.timezone), sStart = tzParts(sUtc, stTz), sEnd = tzParts(eUtc, stTz);
        const nextDayDiff = sStart && sStart.date !== dateIso;
        tzHtml = `<div><strong>Преподаватель:</strong> ${esc(formatRuDateHuman(dateIso))} · ${esc(startTime)}–${esc(tEnd.time)}${rollsOverMidnight ? ' <span class="ttp-badge ttp-badge--warning">+1 день (через полночь)</span>' : ''}</div><div><strong>Ученик (${esc(formatTzHuman(stTz))}):</strong> ${esc(formatRuDateHuman(sStart.date))} · ${esc(sStart.time)}–${esc(sEnd.time)} ${nextDayDiff ? '<span class="ttp-badge ttp-badge--warning">Другой день!</span>' : ''}</div>`;
        const cfl = state.lessons.filter((l) => l.status !== 'cancelled' && Math.max(Date.parse(sUtc), Date.parse(l.start_iso)) < Math.min(eUtc.getTime(), Date.parse(l.end_iso)));
        if (cfl.length) cflHtml = `<div class="ttp-conflict-banner">Предварительный конфликт с: ${esc(cfl.map((c) => `${c.student_name} (${c.start_time})`).join(', '))}. Финально проверяет сервер.</div>`;
      } catch (err) {
        tzHtml = `<div style="color:var(--ttp-danger)">${esc(err.message)}</div>`;
      }
      const availCheck = mode === 'single' ? checkSlotAvailability(dateIso, startTime, duration) : { ok: true };

      body.innerHTML = `
        <div class="ttp-dialog-section">
          <div class="ttp-dialog-section-head">Ученик и программа</div>
          <div class="ttp-field"><label>Ученик</label><button type="button" class="ttp-select-trigger" data-ls-student><span>${esc(st ? `${st.name} (${studentSubjectOptionsOf(st).map((d) => d.label).join(', ') || primarySubject(st)})` : 'Выберите ученика…')}</span><i class="ph ph-caret-down"></i></button></div>
          <div class="ttp-form-row">
            <div class="ttp-field">
              <label style="color:${stDirs.length > 1 && !selectedDir ? 'var(--ttp-danger)' : ''}">Учебное направление${stDirs.length > 1 && !selectedDir ? ' (выберите)' : ''}</label>
              <button type="button" class="ttp-select-trigger" data-ls-direction ${stDirs.length <= 1 ? 'aria-readonly="true"' : ''}><span>${esc(formatDirectionOptionText(selectedDir))}</span><i class="ph ph-caret-down"></i></button>
              ${stDirs.length > 1 ? `<div class="ttp-duration-chips">${stDirs.map((opt) => `<button type="button" class="ttp-chip-btn ${selectedDir && selectedDir.key === opt.key ? 'is-active' : ''}" data-ls-dir="${esc(opt.key)}">${esc(formatDirectionOptionText(opt))}</button>`).join('')}</div>` : ''}
              ${selectedDir && (selectedDir.balance_label || !selectedDir.is_unlimited) ? `<div style="font-size:11px;color:var(--ttp-muted)">Предполагаемое списание при завершении: <strong>~${billedUnitsPreview} ед.</strong> (${durNum} мин)${selectedDir.balance_label ? ` · Остаток: <strong>${esc(selectedDir.balance_label)}</strong>` : ''}</div>` : ''}
            </div>
            <div class="ttp-field"><label>Тема</label><input type="text" class="ttp-input" value="${esc(topicVal)}" placeholder="Тема занятия" data-ls-topic></div>
          </div>
          ${mode === 'single' ? `<div class="ttp-field"><label>Заметка к уроку (необязательно)</label><input type="text" class="ttp-input" value="${esc(notesVal)}" placeholder="Материалы или комментарий к уроку" data-ls-notes></div>` : ''}
        </div>
        <div class="ttp-dialog-section">
          <div class="ttp-dialog-section-head">Время и ритм</div>
          <div style="display:grid;grid-template-columns:1.15fr 1fr 1fr;gap:8px">
            <div class="ttp-field"><label>${mode === 'recurring' ? 'Дата старта серии' : 'Дата'}</label><button type="button" class="ttp-select-trigger" data-ls-date><span>${esc(formatRuDateHuman(dateIso))}</span><i class="ph ph-calendar"></i></button></div>
            <div class="ttp-field"><label>Начало (${esc(formatTzHuman(state.timezone))})</label><button type="button" class="ttp-select-trigger" data-ls-time><span>${esc(startTime)}</span><i class="ph ph-clock"></i></button></div>
            <div class="ttp-field"><label>Окончание</label><button type="button" class="ttp-select-trigger" data-ls-end-time><span>${esc(endTimeHm)}${rollsOverMidnight ? ' (+1д)' : ''}</span><i class="ph ph-clock"></i></button></div>
          </div>
          <div class="ttp-field">
            <label style="display:flex;align-items:center;justify-content:space-between"><span>Длительность (связана со временем)</span><span class="ttp-badge ttp-badge--neutral">${duration} мин</span></label>
            <div class="ttp-duration-chips" style="align-items:center">
              ${[30, 45, 60, 90, 120].map((d) => `<button type="button" class="ttp-chip-btn ${d === duration ? 'is-active' : ''}" data-ls-dur="${d}">${d} мин</button>`).join('')}
              <input type="number" min="15" max="360" step="5" class="ttp-input" style="width:82px;min-height:28px;padding:3px 8px;font-size:12px" value="${duration}" title="Своя длительность (15–360 мин)" data-ls-dur-custom>
            </div>
            ${!durValid ? `<div class="ttp-conflict-banner ttp-conflict-banner--danger">Для официального урока сервер допускает длительность от 15 до 360 минут.</div>` : ''}
          </div>
          ${mode === 'recurring' ? `
            <div class="ttp-form-row">
              <div class="ttp-field"><label>День недели</label><input type="text" class="ttp-input" readonly value="${esc(RU_WD_FULL[weekdayIndex(dateIso)])}"></div>
              <div class="ttp-field"><label>Окончание серии (необязательно)</label><button type="button" class="ttp-select-trigger" data-ls-end><span>${esc(endDateIso || 'Без ограничения (горизонт)')}</span><i class="ph ph-calendar"></i></button></div>
            </div>
          ` : ''}
        </div>
        <div class="ttp-tz-preview-box">${tzHtml}</div>
        ${cflHtml}
        ${!availCheck.ok ? `
          <div class="ttp-conflict-banner">
            <div style="margin-bottom:6px">${esc(availCheck.reason)}</div>
            <label class="ttp-switch-row" style="padding:0"><span>Назначить как исключение вне рабочего графика</span><input type="checkbox" class="ttp-switch" data-ls-ignore-avail ${allowOutsideAvail ? 'checked' : ''}></label>
          </div>
        ` : ''}
      `;
      dlg.querySelector('[data-lesson-submit]').textContent = mode === 'recurring' ? 'Создать регулярную серию' : 'Назначить урок';
      body.querySelector('[data-ls-student]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, state.students.map((s) => { const dirs = studentSubjectOptionsOf(s); return { value: s.student_id, label: s.name, meta: dirs.length > 1 ? dirs.map((d) => d.label).join(' / ') : formatDirectionOptionText(dirs[0]), dot: studentColor(s.student_id) }; }), studentId, (v) => {
        studentId = Number(v);
        const nextSt = state.students.find((s) => Number(s.student_id) === studentId);
        selectedDir = resolveDirectionPick(nextSt, {});
        renderStudio();
      }, true));
      body.querySelector('[data-ls-direction]').addEventListener('click', (e) => {
        if (!stDirs.length) return;
        openCustomSelect(
          e.currentTarget,
          stDirs.map((d) => ({ value: d.key, label: d.label, meta: d.balance_label || '' })),
          selectedDir?.key || '',
          (val) => {
            selectedDir = stDirs.find((d) => d.key === val) || null;
            renderStudio();
          }
        );
      });
      body.querySelector('[data-ls-topic]').addEventListener('input', (e) => { topicVal = e.target.value; });
      body.querySelector('[data-ls-notes]')?.addEventListener('input', (e) => { notesVal = e.target.value; });
      body.querySelectorAll('[data-ls-dir]').forEach((b) => b.addEventListener('click', () => { selectedDir = stDirs.find((o) => o.key === b.dataset.lsDir) || null; renderStudio(); }));
      body.querySelector('[data-ls-date]').addEventListener('click', (e) => openDatePopover(e.currentTarget, dateIso, (d) => { dateIso = d; renderStudio(); }));
      body.querySelector('[data-ls-time]').addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: startTime, title: 'Начало урока' }, (t) => { startTime = t; renderStudio(); }));
      body.querySelector('[data-ls-end-time]').addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: endTimeHm, startRef: startTime, minDuration: 15, maxDuration: 360, title: 'Окончание урока' }, (t) => {
        let diff = minutesFromHm(t) - minutesFromHm(startTime);
        if (diff <= 0) diff += 1440;
        if (diff < 15 || diff > 360) {
          toast('Длительность урока должна быть от 15 до 360 минут', 'error');
          return;
        }
        duration = diff;
        state.lastDuration = duration;
        safeStorageSet('ttp_last_duration', String(duration));
        renderStudio();
      }));
      body.querySelector('[data-ls-end]')?.addEventListener('click', (e) => openDatePopover(e.currentTarget, endDateIso || dateIso, (d) => { endDateIso = d; renderStudio(); }));
      body.querySelectorAll('[data-ls-dur]').forEach((b) => b.addEventListener('click', () => { duration = Number(b.dataset.lsDur); state.lastDuration = duration; safeStorageSet('ttp_last_duration', String(duration)); renderStudio(); }));
      body.querySelector('[data-ls-dur-custom]')?.addEventListener('change', (e) => {
        const val = Math.max(15, Math.min(360, Number(e.target.value || 60)));
        duration = val;
        state.lastDuration = duration;
        safeStorageSet('ttp_last_duration', String(duration));
        renderStudio();
      });
      body.querySelector('[data-ls-ignore-avail]')?.addEventListener('change', (e) => { allowOutsideAvail = e.target.checked; });
    };

    dlg.querySelectorAll('[data-lesson-mode]').forEach((b) => { b.onclick = () => { mode = b.dataset.lessonMode; renderStudio(); }; });
    dlg.querySelector('[data-lesson-form]').onsubmit = async (e) => {
      e.preventDefault();
      if (submitting) return;
      if (!studentId) { toast('Выберите ученика', 'error'); return; }
      const curSt = state.students.find((s) => Number(s.student_id) === Number(studentId));
      const curDirs = studentSubjectOptionsOf(curSt);
      if (curDirs.length > 1 && !selectedDir) {
        toast('Выберите учебное направление урока', 'error');
        return;
      }
      if (duration < 15 || duration > 360) { toast('Длительность официального урока должна быть от 15 до 360 минут', 'error'); return; }
      const topic = body.querySelector('[data-ls-topic]')?.value.trim() || '';
      const notes = body.querySelector('[data-ls-notes]')?.value.trim() || '';
      const availCheck = mode === 'single' ? checkSlotAvailability(dateIso, startTime, duration) : { ok: true };
      if (!availCheck.ok && !allowOutsideAvail) {
        toast('Выбранное время вне рабочего графика: отметьте переключатель исключения или измените слот.', 'error');
        return;
      }
      submitting = true;
      const submitBtn = dlg.querySelector('[data-lesson-submit]');
      if (submitBtn) submitBtn.disabled = true;
      try {
        if (mode === 'recurring') {
          const res = await api('/api/schedule/recurring/create', {
            method: 'POST',
            body: { student_id: studentId, weekday: weekdayIndex(dateIso), time_hhmm: startTime, duration, timezone: state.timezone, start_date: dateIso, end_date: endDateIso || null, subject: selectedDir?.subject || primarySubject(curSt), exam_course_id: selectedDir?.exam_course_id ?? null, course_key: selectedDir?.key || null, topic, skip_conflicts: true },
          });
          toast(`Серия создана: ${res.created_count || 0} занятий`, 'success');
        } else {
          const utcIso = localToUtcIso(dateIso, startTime, state.timezone);
          const res = await api('/api/schedule/create_lesson', { method: 'POST', body: { student_id: studentId, subject: selectedDir?.subject || primarySubject(curSt), exam_course_id: selectedDir?.exam_course_id ?? null, course_key: selectedDir?.key || null, topic, notes, start_time_utc: utcIso, duration, timezone: state.timezone, ignore_availability: Boolean(allowOutsideAvail) } });
          if (res?.lesson_id) {
            state.lessonMetaCache.set(Number(res.lesson_id), { lesson_id: Number(res.lesson_id), room_url: res.room_url || `/lesson/${res.lesson_id}/room` });
          }
          const vis = currentVisibleRange();
          if (dateIso < vis.start || dateIso > vis.end) {
            state.focusedDate = dateIso;
          }
          toast('Урок успешно назначен', 'success');
        }
        recordRecentStudent(studentId);
        dlg.close();
        await refreshAllData();
      } catch (err) { toast(err.message, 'error'); }
      finally { submitting = false; if (submitBtn) submitBtn.disabled = false; }
    };
    renderStudio();
    dlg.showModal();
  }

  function openRescheduleStudio(lessonId) {
    const l = state.lessons.find((x) => Number(x.lesson_id) === Number(lessonId));
    if (!l || !l.capabilities?.move) { toast('Перенос для этого урока недоступен', 'error'); return; }
    const dlg = root.querySelector('[data-reschedule-dialog]');
    const body = dlg.querySelector('[data-resched-body]');
    dlg.querySelector('[data-resched-eyebrow]').textContent = l.is_recurring ? 'ПЕРЕНОС РЕГУЛЯРНОГО УРОКА' : 'ПЕРЕНОС ЗАНЯТИЯ';
    dlg.querySelector('[data-resched-title]').textContent = `Перенос: ${l.student_name}`;
    let newDate = l.start_date, newTime = l.start_time, scope = 'only_this', reasonVal = '';

    const renderForm = () => {
      const stTz = l.student_timezone || 'Europe/Moscow';
      let tzHtml = '';
      try {
        const sUtc = localToUtcIso(newDate, newTime, state.timezone);
        const endM = hmFromMinutes((minutesFromHm(newTime) + Number(l.duration_minutes || 60)) % 1440);
        const stP = tzParts(sUtc, stTz);
        tzHtml = `<div><strong>Вы:</strong> ${esc(formatRuDateHuman(newDate))} · ${esc(newTime)}–${esc(endM)}</div><div><strong>Ученик (${esc(formatTzHuman(stTz))}):</strong> ${esc(formatRuDateHuman(stP.date))} · ${esc(stP.time)}</div>`;
      } catch (err) { tzHtml = `<div style="color:var(--ttp-danger)">${esc(err.message)}</div>`; }
      body.innerHTML = `
        <div style="font-size:12.5px;color:var(--ttp-muted)">Текущее время: <strong>${esc(formatRuDateHuman(l.start_date))} · ${esc(l.start_time)}–${esc(l.end_time)}</strong></div>
        <div class="ttp-form-row">
          <div class="ttp-field"><label>Новая дата</label><button type="button" class="ttp-select-trigger" data-rs-date><span>${esc(formatRuDateHuman(newDate))}</span><i class="ph ph-calendar"></i></button></div>
          <div class="ttp-field"><label>Новое время</label><button type="button" class="ttp-select-trigger" data-rs-time><span>${esc(newTime)}</span><i class="ph ph-clock"></i></button></div>
        </div>
        ${l.is_recurring && l.recurring_slot_id ? `<div class="ttp-field"><label>Область операции</label><div class="ttp-segmented ttp-segmented--sm"><button type="button" data-rs-scope="only_this" aria-pressed="${scope === 'only_this'}">Только этот урок</button><button type="button" data-rs-scope="future" aria-pressed="${scope === 'future'}">Этот и последующие (серия)</button></div></div>` : ''}
        <div class="ttp-field">
          <label>Причина переноса (необязательно)</label>
          <div class="ttp-reason-chips" style="margin-bottom:4px">${['Ученик попросил', 'Сдвиг окна', 'Техническая причина'].map((ch) => `<button type="button" class="ttp-chip-btn ${reasonVal === ch ? 'is-active' : ''}" data-rs-chip="${esc(ch)}">${esc(ch)}</button>`).join('')}</div>
          <input type="text" class="ttp-input" value="${esc(reasonVal)}" placeholder="Короткий комментарий…" data-rs-reason>
        </div>
        <div class="ttp-tz-preview-box">${tzHtml}</div>
      `;
      body.querySelector('[data-rs-date]').addEventListener('click', (e) => openDatePopover(e.currentTarget, newDate, (d) => { newDate = d; renderForm(); }));
      body.querySelector('[data-rs-time]').addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: newTime, title: 'Новое время' }, (t) => { newTime = t; renderForm(); }));
      body.querySelectorAll('[data-rs-scope]').forEach((b) => b.addEventListener('click', () => { scope = b.dataset.rsScope; renderForm(); }));
      body.querySelectorAll('[data-rs-chip]').forEach((b) => b.addEventListener('click', () => { reasonVal = b.dataset.rsChip; renderForm(); }));
      body.querySelector('[data-rs-reason]').addEventListener('input', (e) => { reasonVal = e.target.value; });
    };

    dlg.querySelector('[data-reschedule-form]').onsubmit = async (e) => {
      e.preventDefault();
      const reason = body.querySelector('[data-rs-reason]')?.value.trim() || '';
      try {
        const sUtc = localToUtcIso(newDate, newTime, state.timezone);
        if (l.is_recurring && l.recurring_slot_id && scope === 'future') {
          await api('/api/schedule/recurring/update-future', { method: 'POST', body: { slot_id: l.recurring_slot_id, from_date: l.start_date, new_weekday: weekdayIndex(newDate), new_time: newTime, duration: l.duration_minutes || 60 } });
          toast('Будущие уроки серии обновлены', 'success');
        } else if (l.is_recurring && l.recurring_slot_id) {
          await api('/api/schedule/recurring/reschedule-instance', { method: 'POST', body: { lesson_id: l.lesson_id, new_date: newDate, new_time: newTime, ...(reason ? { reason } : {}) } });
          toast('Экземпляр серии перенесён', 'success');
        } else {
          await api(`/schedule/api/lesson/${l.lesson_id}/reschedule`, { method: 'POST', body: { start_time_utc: sUtc, timezone: state.timezone, ...(reason ? { reason } : {}) } });
          toast('Урок перенесён', 'success');
        }
        dlg.close();
        await refreshAllData();
      } catch (err) { toast(err.message, 'error'); }
    };
    renderForm();
    dlg.showModal();
  }

  function formatReminderOffsetHuman(sec) {
    const absMin = Math.round(Math.abs(Number(sec || 0)) / 60);
    if (absMin === 0) return 'В момент начала';
    const dir = Number(sec || 0) <= 0 ? 'За ' : 'Через ';
    if (absMin % 1440 === 0) return `${dir}${absMin / 1440} дн`;
    if (absMin >= 60 && absMin % 60 === 0) return `${dir}${absMin / 60} ч`;
    if (absMin >= 60) return `${dir}${Math.floor(absMin / 60)} ч ${absMin % 60} м`;
    return `${dir}${absMin} мин`;
  }

  function formatReminderRuleSummary(r, targetStartIso = null) {
    const rule = r?.rule || {};
    if (rule.kind === 'absolute' && rule.absolute_at) {
      const p = tzParts(rule.absolute_at, state.timezone);
      return p ? `${formatRuDateHuman(p.date)} в ${p.time}` : rule.absolute_at;
    }
    if (rule.kind === 'relative') {
      if (rule.anchor === 'date') {
        const dOff = Number(rule.days_offset || 0);
        return `${dOff === 0 ? 'В день события' : `За ${Math.abs(dOff)} дн`} в ${rule.local_time || '09:00'}`;
      }
      const offLabel = formatReminderOffsetHuman(rule.offset_seconds ?? -900);
      if (targetStartIso) {
        const fireMs = Date.parse(targetStartIso) + Number(rule.offset_seconds ?? -900) * 1000;
        const fp = tzParts(new Date(fireMs), state.timezone);
        if (fp) return `${offLabel} (${formatRuDateHuman(fp.date)} ${fp.time})`;
      }
      return `${offLabel}${rule.anchor === 'deadline' ? ' до дедлайна' : ' до начала'}`;
    }
    return 'Напоминание';
  }

  // Workflow 5: Weekly Matrix & Full Series Studio
  async function openSeriesManager(initialEditSlotId = null) {
    const dlg = root.querySelector('[data-series-dialog]');
    const body = dlg.querySelector('[data-series-body]');
    dlg.querySelector('.ttp-eyebrow').textContent = 'РЕГУЛЯРНЫЕ СЕРИИ';
    dlg.querySelector('#ttp-series-title').textContent = 'Конструктор серий';
    const tabsEl = dlg.querySelector('[data-series-view-tabs]');
    if (tabsEl) tabsEl.hidden = false;
    const createBtn = dlg.querySelector('[data-action="create-series-from-mgr"]');
    if (createBtn) createBtn.hidden = false;
    let tab = 'matrix';
    let editingSlotId = initialEditSlotId ? Number(initialEditSlotId) : null;
    let editState = null;

    const initEditState = (s) => {
      if (!s) return null;
      const st = state.students.find((x) => Number(x.student_id) === Number(s.student_id));
      const dir = resolveDirectionPick(st, { subject: s.subject, exam_course_id: s.course_id || s.exam_course_id });
      return {
        slot_id: s.slot_id,
        student_id: s.student_id,
        weekday: Number(s.weekday),
        time_hhmm: s.time_hhmm || '15:00',
        duration: Number(s.duration || 60),
        subject: dir?.subject || s.subject || 'Информатика',
        exam_course_id: dir?.exam_course_id ?? s.course_id ?? s.exam_course_id ?? null,
        course_key: dir?.key || '',
        direction_label: dir ? formatDirectionOptionText(dir) : (s.subject || 'Информатика'),
        topic: s.topic || '',
        scope: 'future',
        from_date: state.todayIso,
        end_date: s.end_date || '',
        clear_end_date: false,
        conflictDetails: [],
      };
    };

    const runPauseFlow = async (s) => {
      if (s.is_active) {
        const res = await confirmAction({
          eyebrow: 'ПРИОСТАНОВКА СЕРИИ',
          title: `Приостановить серию «${s.student_name}»?`,
          body: `${RU_WD_FULL[s.weekday]} · ${s.time_hhmm} (${s.duration} мин). Запланированных вперёд уроков: ${s.future_planned_count ?? '—'}. Выберите, как обработать уже сгенерированные будущие уроки:`,
          radioGroup: {
            name: 'pause-mode',
            options: [
              { value: 'stop_generation_only', label: 'Только остановить автогенерацию новых уроков', desc: 'Уже созданные будущие запланированные уроки останутся в календаре.', checked: true },
              { value: 'cancel_future_lessons', label: 'Приостановить и отменить будущие плановые уроки', desc: 'Все будущие запланированные уроки с сегодняшнего дня получат статус «Отменён» с пропуском. Проведённые уроки не изменятся.' },
            ],
          },
          chips: ['Каникулы ученика', 'Временный перерыв', 'Смена расписания'],
          inputLabel: 'Причина приостановки (необязательно)',
          inputPlaceholder: 'Например: каникулы на 2 недели',
          confirmLabel: 'Приостановить серию',
          danger: true,
        });
        if (!res.confirmed) return;
        await api('/api/schedule/recurring/pause', {
          method: 'POST',
          body: { slot_id: s.slot_id, mode: res.choice || 'stop_generation_only', ...(res.value ? { reason: res.value } : {}) },
        });
        toast(res.choice === 'cancel_future_lessons' ? 'Серия приостановлена, будущие плановые уроки отменены' : 'Автогенерация серии остановлена', 'info');
      } else {
        const res = await confirmAction({
          eyebrow: 'ВОЗОБНОВЛЕНИЕ СЕРИИ',
          title: `Возобновить серию «${s.student_name}»?`,
          body: `${RU_WD_FULL[s.weekday]} · ${s.time_hhmm}. Серия снова станет активной и сгенерирует недостающие уроки на горизонт 28 дней. Ранее отменённые уроки НЕ восстановятся.`,
          confirmLabel: 'Возобновить серию',
          danger: false,
        });
        if (!res.confirmed) return;
        const r = await api('/api/schedule/recurring/resume', { method: 'POST', body: { slot_id: s.slot_id } });
        toast(`Серия возобновлена (создано новых уроков: ${r.created_count || 0})`, 'success');
      }
      await refreshAllData();
      const fresh = state.canTeach ? await api('/api/schedule/recurring/list').catch(() => null) : null;
      if (fresh?.series) state.series = fresh.series;
      if (editingSlotId) {
        const refreshedSlot = state.series.find((x) => Number(x.slot_id) === editingSlotId);
        editState = initEditState(refreshedSlot);
      }
      renderSeries();
    };

    body.innerHTML = `<div style="padding:20px;text-align:center;color:var(--ttp-muted)">Загрузка…</div>`;
    dlg.showModal();
    if (!state.canTeach) return;
    try { const r = await api('/api/schedule/recurring/list'); if (r.series) state.series = r.series; } catch (_) {}
    if (editingSlotId) editState = initEditState(state.series.find((x) => Number(x.slot_id) === editingSlotId));

    const renderSeries = () => {
      dlg.querySelectorAll('[data-series-tab]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.seriesTab === tab)));
      if (tabsEl) tabsEl.hidden = Boolean(editingSlotId && editState);
      if (editingSlotId && editState) {
        const s = state.series.find((x) => Number(x.slot_id) === editingSlotId);
        if (!s) { editingSlotId = null; editState = null; renderSeries(); return; }
        const endHm = hmFromMinutes((minutesFromHm(editState.time_hhmm) + editState.duration) % 1440);
        const excList = Array.isArray(s.exceptions) ? s.exceptions : [];
        body.innerHTML = `
          <div class="ttp-series-detail-card">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <div style="display:flex;align-items:center;gap:8px">
                <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-se-back><i class="ph ph-arrow-left"></i>К списку серий</button>
                <span class="ttp-badge ${s.is_active ? 'ttp-badge--success' : 'ttp-badge--muted'}">${s.is_active ? 'Активна' : 'На паузе'}</span>
              </div>
              <div style="display:flex;gap:6px">
                <button type="button" class="ttp-btn ${s.is_active ? 'ttp-btn--danger-soft' : 'ttp-btn--soft'} ttp-btn--xs" data-se-toggle>${s.is_active ? 'Пауза…' : 'Возобновить…'}</button>
              </div>
            </div>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:8px 10px;border-radius:var(--ttp-r-sm);background:var(--ttp-subtle)">
              <div>
                <strong style="font-size:14px">${esc(s.student_name)}</strong>
                <div style="font-size:12px;color:var(--ttp-muted)">Часовой пояс: ${esc(formatTzHuman(s.timezone || state.timezone))} · Старт: ${esc(s.start_date || '—')} · Будущих плановых: ${s.future_planned_count ?? 0}</div>
              </div>
              <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-se-new-student title="Создать новую серию для другого ученика">+ Другой ученик</button>
            </div>
            <div style="font-size:11.5px;color:var(--ttp-muted)">Ученик серии зафиксирован для целостности истории. Чтобы перевести серию на другого ученика, приостановите текущую и создайте новую серию.</div>
            <div class="ttp-dialog-section">
              <div class="ttp-dialog-section-head">Параметры регулярного слота</div>
              <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px">
                <div class="ttp-field"><label>День недели</label><button type="button" class="ttp-select-trigger" data-se-wd><span>${esc(RU_WD_FULL[editState.weekday])}</span><i class="ph ph-caret-down"></i></button></div>
                <div class="ttp-field"><label>Время начала</label><button type="button" class="ttp-select-trigger" data-se-time><span>${esc(editState.time_hhmm)}</span><i class="ph ph-clock"></i></button></div>
                <div class="ttp-field"><label>Окончание (расчёт)</label><button type="button" class="ttp-select-trigger" data-se-endtime><span>${esc(endHm)}</span><i class="ph ph-clock"></i></button></div>
              </div>
              <div class="ttp-field">
                <label>Длительность</label>
                <div class="ttp-duration-chips" style="align-items:center">
                  ${[30, 45, 60, 90, 120].map((d) => `<button type="button" class="ttp-chip-btn ${d === editState.duration ? 'is-active' : ''}" data-se-dur="${d}">${d} мин</button>`).join('')}
                  <input type="number" min="15" max="360" step="5" class="ttp-input" style="width:80px;min-height:28px;padding:3px 8px;font-size:12px" value="${editState.duration}" data-se-dur-custom>
                </div>
              </div>
              <div class="ttp-form-row">
                <div class="ttp-field"><label>Направление</label><button type="button" class="ttp-select-trigger" data-se-sub-btn><span>${esc(editState.direction_label || editState.subject)}</span><i class="ph ph-caret-down"></i></button></div>
                <div class="ttp-field"><label>Тема по умолчанию</label><input type="text" class="ttp-input" value="${esc(editState.topic)}" placeholder="Общая тема серии" data-se-topic></div>
              </div>
              <div class="ttp-form-row">
                <div class="ttp-field">
                  <label>Дата окончания серии</label>
                  <div style="display:flex;gap:5px">
                    <button type="button" class="ttp-select-trigger" style="flex:1" data-se-end><span>${esc(editState.clear_end_date || !editState.end_date ? 'Бессрочно (горизонт 28 дн.)' : formatRuDateHuman(editState.end_date))}</span><i class="ph ph-calendar"></i></button>
                    ${editState.end_date && !editState.clear_end_date ? `<button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-se-clear-end title="Убрать дату окончания">Сбросить</button>` : ''}
                  </div>
                </div>
                <div class="ttp-field">
                  <label>Режим применения изменений</label>
                  <div class="ttp-segmented ttp-segmented--compact">
                    <button type="button" data-se-scope="future" aria-pressed="${editState.scope === 'future'}">С даты…</button>
                    <button type="button" data-se-scope="series" aria-pressed="${editState.scope === 'series'}">Вся серия</button>
                  </div>
                </div>
              </div>
              ${editState.scope === 'future' ? `
                <div class="ttp-form-row" style="align-items:center">
                  <div class="ttp-field"><label>Применить начиная с даты</label><button type="button" class="ttp-select-trigger" data-se-from><span>${esc(formatRuDateHuman(editState.from_date))} (${esc(editState.from_date)})</span><i class="ph ph-calendar"></i></button></div>
                  <div style="font-size:11.5px;color:var(--ttp-muted)">Прошедшие уроки до ${esc(editState.from_date)} не затронутся. Будущие плановые перестроятся по новому правилу.</div>
                </div>
              ` : `<div style="font-size:11.5px;color:var(--ttp-muted)">Обновятся параметры шаблона и все будущие плановые уроки, не перенесённые вручную; проведённая история не изменится.</div>`}
            </div>
            ${editState.conflictDetails.length ? `
              <div class="ttp-conflict-banner ttp-conflict-banner--danger">
                <strong>Обнаружены конфликты при пересчёте (${editState.conflictDetails.length}):</strong>
                <div style="margin-top:4px">${editState.conflictDetails.map((c) => `• ${esc(c.date)}: ${esc(c.reason)}`).join('<br>')}</div>
              </div>
            ` : ''}
            ${excList.length ? `
              <div class="ttp-card" style="padding:9px 11px">
                <div style="font-size:11.5px;font-weight:700;color:var(--ttp-muted);margin-bottom:5px">Исключения серии (${excList.length})</div>
                <div style="display:flex;flex-direction:column;gap:3px;max-height:110px;overflow-y:auto">
                  ${excList.map((ex) => `<div style="font-size:11.5px">${esc(ex.date)} · <strong>${ex.action === 'skip' ? 'Пропуск/отмена' : 'Перенос'}</strong>${ex.reason ? ` — ${esc(ex.reason)}` : ''}</div>`).join('')}
                </div>
              </div>
            ` : ''}
            <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
              <button type="button" class="ttp-btn ttp-btn--ghost" data-se-back>Отмена</button>
              <button type="button" class="ttp-btn ttp-btn--primary" data-se-save>Сохранить изменения серии</button>
            </div>
          </div>
        `;
        body.querySelectorAll('[data-se-back]').forEach((b) => b.addEventListener('click', () => { editingSlotId = null; editState = null; renderSeries(); }));
        body.querySelector('[data-se-toggle]').addEventListener('click', () => runPauseFlow(s));
        body.querySelector('[data-se-new-student]').addEventListener('click', () => { dlg.close(); openLessonStudio({ mode: 'recurring' }); });
        body.querySelector('[data-se-wd]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, RU_WD_FULL.map((w, idx) => ({ value: idx, label: w })), editState.weekday, (v) => { editState.weekday = Number(v); renderSeries(); }));
        body.querySelector('[data-se-time]').addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: editState.time_hhmm, title: 'Время начала серии' }, (t) => { editState.time_hhmm = t; renderSeries(); }));
        body.querySelector('[data-se-endtime]').addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: endHm, startRef: editState.time_hhmm, minDuration: 15, maxDuration: 360, title: 'Окончание урока серии' }, (t) => {
          let diff = minutesFromHm(t) - minutesFromHm(editState.time_hhmm);
          if (diff <= 0) diff += 1440;
          if (diff < 15 || diff > 360) { toast('Длительность должна быть от 15 до 360 минут', 'error'); return; }
          editState.duration = diff; renderSeries();
        }));
        body.querySelectorAll('[data-se-dur]').forEach((b) => b.addEventListener('click', () => { editState.duration = Number(b.dataset.seDur); renderSeries(); }));
        body.querySelector('[data-se-dur-custom]').addEventListener('change', (e) => { editState.duration = Math.max(15, Math.min(360, Number(e.target.value || 60))); renderSeries(); });
        body.querySelector('[data-se-sub-btn]').addEventListener('click', (e) => {
          const seSt = state.students.find((x) => Number(x.student_id) === Number(s.student_id));
          const seDirs = studentSubjectOptionsOf(seSt);
          if (!seDirs.length) return;
          openCustomSelect(
            e.currentTarget,
            seDirs.map((d) => ({ value: d.key, label: d.label, meta: d.balance_label || '' })),
            editState.course_key || '',
            (val) => {
              const picked = seDirs.find((d) => d.key === val);
              if (picked) {
                editState.subject = picked.subject;
                editState.exam_course_id = picked.exam_course_id;
                editState.course_key = picked.key;
                editState.direction_label = formatDirectionOptionText(picked);
                renderSeries();
              }
            }
          );
        });
        body.querySelector('[data-se-topic]').addEventListener('input', (e) => { editState.topic = e.target.value; });
        body.querySelector('[data-se-end]').addEventListener('click', (e) => openDatePopover(e.currentTarget, editState.end_date || editState.from_date, (d) => { editState.end_date = d; editState.clear_end_date = false; renderSeries(); }));
        body.querySelector('[data-se-clear-end]')?.addEventListener('click', () => { editState.end_date = ''; editState.clear_end_date = true; renderSeries(); });
        body.querySelectorAll('[data-se-scope]').forEach((b) => b.addEventListener('click', () => { editState.scope = b.dataset.seScope; renderSeries(); }));
        body.querySelector('[data-se-from]')?.addEventListener('click', (e) => openDatePopover(e.currentTarget, editState.from_date, (d) => { editState.from_date = d; renderSeries(); }));
        body.querySelector('[data-se-save]').addEventListener('click', async () => {
          if (editState.duration < 15 || editState.duration > 360) { toast('Длительность должна быть от 15 до 360 минут', 'error'); return; }
          editState.conflictDetails = [];
          try {
            if (editState.scope === 'series') {
              await api('/api/schedule/recurring/update-series', {
                method: 'POST',
                body: {
                  slot_id: s.slot_id,
                  new_weekday: editState.weekday,
                  new_time: editState.time_hhmm,
                  duration: editState.duration,
                  subject: editState.subject.trim() || s.subject,
                  exam_course_id: editState.exam_course_id ?? null,
                  course_key: editState.course_key || null,
                  topic: editState.topic.trim(),
                  end_date: editState.end_date || null,
                  clear_end_date: Boolean(editState.clear_end_date),
                },
              });
              toast('Параметры всей серии обновлены', 'success');
            } else {
              const res = await api('/api/schedule/recurring/update-future', {
                method: 'POST',
                body: {
                  slot_id: s.slot_id,
                  from_date: editState.from_date,
                  new_weekday: editState.weekday,
                  new_time: editState.time_hhmm,
                  duration: editState.duration,
                  new_subject: editState.subject.trim() || s.subject,
                  exam_course_id: editState.exam_course_id ?? null,
                  course_key: editState.course_key || null,
                  new_topic: editState.topic.trim(),
                  end_date: editState.end_date || null,
                  clear_end_date: Boolean(editState.clear_end_date),
                },
              });
              editingSlotId = Number(res.new_slot_id || s.slot_id);
              toast(`Будущие уроки серии обновлены с ${editState.from_date}`, 'success');
            }
            await refreshAllData();
            const fresh = state.canTeach ? await api('/api/schedule/recurring/list').catch(() => null) : null;
            if (fresh?.series) state.series = fresh.series;
            editingSlotId = null;
            editState = null;
            renderSeries();
          } catch (err) {
            if (Array.isArray(err.payload?.conflict_details) && err.payload.conflict_details.length) {
              editState.conflictDetails = err.payload.conflict_details;
              renderSeries();
            }
            toast(err.message, 'error');
          }
        });
        return;
      }

      if (tab === 'matrix') {
        body.innerHTML = `
          <div style="font-size:12px;color:var(--ttp-muted)">Недельная матрица регулярных слотов. Нажмите на карточку серии для полного редактирования дня, времени, длительности, темы и паузы.</div>
          <div class="ttp-series-matrix">
            ${RU_WD_SHORT.map((wdName, wd) => {
              const daySlots = state.series.filter((s) => Number(s.weekday) === wd).sort((a, b) => a.time_hhmm.localeCompare(b.time_hhmm));
              return `
                <div class="ttp-series-day-col">
                  <strong style="font-size:12px;text-align:center;color:var(--ttp-accent)">${wdName}</strong>
                  ${daySlots.map((s) => `
                    <div class="ttp-card" style="padding:7px 8px;border-left:3px solid ${studentColor(s.student_id)};opacity:${s.is_active ? 1 : .62}">
                      <div style="font-weight:700;font-size:11.5px">${esc(s.time_hhmm)} · ${s.duration}м</div>
                      <div style="font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.student_name)}</div>
                      <div style="font-size:10.5px;color:var(--ttp-muted);margin-bottom:4px">${esc(s.subject)}${!s.is_active ? ' · Пауза' : ''}</div>
                      <div style="display:flex;gap:3px">
                        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-sr-edit="${s.slot_id}" title="Открыть редактор серии"><i class="ph ph-pencil-simple"></i></button>
                        <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-sr-toggle="${s.slot_id}">${s.is_active ? 'Пауза' : 'Вкл'}</button>
                      </div>
                    </div>
                  `).join('') || '<div style="font-size:11px;color:var(--ttp-muted-light);text-align:center;margin-top:16px">—</div>'}
                </div>
              `;
            }).join('')}
          </div>
        `;
      } else {
        body.innerHTML = state.series.map((s) => `
          <div class="ttp-card" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
            <div><div style="font-weight:700">${esc(s.student_name)} · ${esc(s.subject)}</div><div style="font-size:12px;color:var(--ttp-muted)">${esc(RU_WD_FULL[s.weekday] || '')} · ${esc(s.time_hhmm)} (${s.duration} мин) · ${esc(formatTzHuman(s.timezone || state.timezone))}${s.end_date ? ` · до ${esc(s.end_date)}` : ' · бессрочно'} · будущих: ${s.future_planned_count ?? 0}</div></div>
            <div style="display:flex;align-items:center;gap:6px">
              <span class="ttp-badge ${s.is_active ? 'ttp-badge--success' : 'ttp-badge--muted'}">${s.is_active ? 'Активна' : 'На паузе'}</span>
              <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-sr-edit="${s.slot_id}">Редактировать</button>
              <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-sr-toggle="${s.slot_id}">${s.is_active ? 'Пауза…' : 'Возобновить'}</button>
            </div>
          </div>
        `).join('') || `<div style="padding:20px;text-align:center;color:var(--ttp-muted)">Регулярных серий пока нет</div>`;
      }

      body.querySelectorAll('[data-sr-toggle]').forEach((b) => b.addEventListener('click', () => {
        const s = state.series.find((x) => Number(x.slot_id) === Number(b.dataset.srToggle));
        if (s) runPauseFlow(s);
      }));

      body.querySelectorAll('[data-sr-edit]').forEach((b) => b.addEventListener('click', () => {
        const s = state.series.find((x) => Number(x.slot_id) === Number(b.dataset.srEdit));
        if (!s) return;
        editingSlotId = Number(s.slot_id);
        editState = initEditState(s);
        renderSeries();
      }));
    };

    dlg.querySelectorAll('[data-series-tab]').forEach((b) => { b.onclick = () => { tab = b.dataset.seriesTab; editingSlotId = null; editState = null; renderSeries(); }; });
    renderSeries();
  }

  // Workflow 6: Full Visual Availability Studio + Range Vacation + Exact Interval Editor + Undo/Redo
  async function openAvailabilityStudio(tab = 'visual') {
    if (!state.canTeach) { toast('Настройка графика доступна роли преподавателя', 'error'); return; }
    const dlg = root.querySelector('[data-availability-dialog]');
    const body = dlg.querySelector('[data-avail-body]');
    const foot = dlg.querySelector('[data-avail-foot]');
    let activeTab = tab;
    if (state.isAdmin && state.creatorScope !== 'mine') {
      const [myW, myE] = await Promise.all([
        api('/api/schedule/availability/weekly').catch(() => null),
        api('/api/schedule/availability/exceptions').catch(() => null),
      ]);
      if (Array.isArray(myW?.intervals)) state.myAvailability = myW.intervals;
      if (Array.isArray(myE?.exceptions)) state.myExceptions = myE.exceptions;
    }
    let draftIntervals = state.myAvailability.map((a) => ({ weekday: Number(a.weekday), start_time: a.start_time, end_time: a.end_time }));
    let draftUndo = [];
    let draftRedo = [];
    let selectedIdx = null;
    const cloneDraft = (arr) => arr.map((x) => ({ weekday: Number(x.weekday), start_time: x.start_time, end_time: x.end_time }));
    const pushAvailUndo = () => {
      draftUndo.push(cloneDraft(draftIntervals));
      if (draftUndo.length > 30) draftUndo.shift();
      draftRedo = [];
    };
    const normalizeOverlapNotice = () => {
      let overlaps = 0;
      for (let wd = 0; wd < 7; wd++) {
        const w = draftIntervals.filter((x) => x.weekday === wd).sort((a, b) => a.start_time.localeCompare(b.start_time));
        for (let i = 1; i < w.length; i++) if (minutesFromHm(w[i].start_time) < minutesFromHm(w[i - 1].end_time)) overlaps++;
      }
      const outsidePlanned = state.lessons.filter((l) => {
        if (l.status !== 'planned') return false;
        if (state.isAdmin && l.teacher_id && Number(l.teacher_id) !== state.userId) return false;
        const wd = weekdayIndex(l.start_date);
        const s = minutesFromHm(l.start_time), e = s + Number(l.duration_minutes || 60);
        const wins = draftIntervals.filter((x) => x.weekday === wd);
        return wins.length === 0 || !wins.some((w) => s >= minutesFromHm(w.start_time) && e <= minutesFromHm(w.end_time));
      });
      return { overlaps, outsidePlanned };
    };

    const renderAvail = () => {
      dlg.querySelectorAll('[data-avail-tab]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.availTab === activeTab)));
      foot.hidden = activeTab === 'exceptions';
      if (selectedIdx !== null && !draftIntervals[selectedIdx]) selectedIdx = null;
      const totalMins = draftIntervals.reduce((acc, w) => acc + Math.max(0, minutesFromHm(w.end_time) - minutesFromHm(w.start_time)), 0);
      dlg.querySelector('[data-avail-foot-left]').innerHTML = `
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span style="font-size:12.5px;font-weight:600">Всего в неделю: <strong>${(totalMins / 60).toFixed(1).replace('.0', '')} ч</strong></span>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-av-undo ${draftUndo.length ? '' : 'disabled'} title="Отменить действие"><i class="ph ph-arrow-u-up-left"></i></button>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-av-redo ${draftRedo.length ? '' : 'disabled'} title="Повторить"><i class="ph ph-arrow-u-up-right"></i></button>
          <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-av-reset title="Сбросить к сохранённому">Сбросить</button>
        </div>
      `;
      dlg.querySelector('[data-av-undo]')?.addEventListener('click', () => {
        if (!draftUndo.length) return;
        draftRedo.push(cloneDraft(draftIntervals));
        draftIntervals = draftUndo.pop();
        selectedIdx = null;
        renderAvail();
      });
      dlg.querySelector('[data-av-redo]')?.addEventListener('click', () => {
        if (!draftRedo.length) return;
        draftUndo.push(cloneDraft(draftIntervals));
        draftIntervals = draftRedo.pop();
        selectedIdx = null;
        renderAvail();
      });
      dlg.querySelector('[data-av-reset]')?.addEventListener('click', () => {
        pushAvailUndo();
        draftIntervals = cloneDraft(state.myAvailability);
        selectedIdx = null;
        renderAvail();
      });

      const editorHtml = (() => {
        if (selectedIdx === null || !draftIntervals[selectedIdx]) return '';
        const w = draftIntervals[selectedIdx];
        const durMin = Math.max(0, minutesFromHm(w.end_time) - minutesFromHm(w.start_time));
        return `
          <div class="ttp-avail-editor-bar" data-av-sel-editor>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <strong style="font-size:12.5px">Редактирование интервала: ${esc(RU_WD_FULL[w.weekday])} · ${esc(w.start_time)}–${esc(w.end_time)} (${durMin} мин)</strong>
              <div style="display:flex;gap:5px">
                <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-av-copy-item><i class="ph ph-copy"></i>На Пн–Пт</button>
                <button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--xs" data-av-del-sel><i class="ph ph-trash"></i>Удалить</button>
                <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-av-close-sel>Готово</button>
              </div>
            </div>
            <div style="display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:8px">
              <div class="ttp-field"><label>День недели</label><button type="button" class="ttp-select-trigger" data-ave-wd><span>${esc(RU_WD_FULL[w.weekday])}</span><i class="ph ph-caret-down"></i></button></div>
              <div class="ttp-field"><label>Начало</label><button type="button" class="ttp-select-trigger" data-ave-start><span>${esc(w.start_time)}</span><i class="ph ph-clock"></i></button></div>
              <div class="ttp-field"><label>Окончание</label><button type="button" class="ttp-select-trigger" data-ave-end><span>${esc(w.end_time)}</span><i class="ph ph-clock"></i></button></div>
            </div>
          </div>
        `;
      })();

      const chk = normalizeOverlapNotice();
      const noticeHtml = (activeTab !== 'exceptions' && (chk.overlaps > 0 || chk.outsidePlanned.length > 0))
        ? `<div class="ttp-conflict-banner">${chk.overlaps > 0 ? `Есть наложения интервалов (${chk.overlaps}). ` : ''}${chk.outsidePlanned.length > 0 ? `Запланированных уроков вне нового графика: ${chk.outsidePlanned.length} (${esc(chk.outsidePlanned.slice(0, 3).map((x) => `${formatRuDateShort(x.start_date)} ${x.start_time}`).join(', '))}).` : ''}</div>`
        : '';

      if (activeTab === 'visual') {
        const vStartHr = 7, vSpanHr = 15, pxPerHr = 28;
        body.innerHTML = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
            <span style="font-size:12px;color:var(--ttp-muted)">Проведите по пустой сетке для создания окна; перетащите блок или потяните края; кликните по блоку для точного ввода.</span>
            <div style="display:flex;gap:5px">
              <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-av-add-btn>+ Точное окно</button>
              <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-av-copy><i class="ph ph-copy"></i>Пн → Пн–Пт</button>
            </div>
          </div>
          ${editorHtml}
          ${noticeHtml}
          <div class="ttp-avail-visual-grid">
            <div style="background:var(--ttp-weekend-bg)">
              <div style="height:26px;border-bottom:1px solid var(--ttp-line)"></div>
              ${Array.from({ length: vSpanHr }, (_, i) => `<div style="height:${pxPerHr}px;font-family:var(--ttp-font-mono);font-size:10px;color:var(--ttp-muted);text-align:right;padding-right:5px">${pad2(vStartHr + i)}</div>`).join('')}
            </div>
            ${RU_WD_SHORT.map((wdName, wd) => {
              const wins = draftIntervals.map((w, gIdx) => ({ w, gIdx })).filter((x) => x.w.weekday === wd);
              return `
                <div>
                  <div style="height:26px;border-bottom:1px solid var(--ttp-line);border-left:1px solid var(--ttp-line-subtle);display:grid;place-items:center;font-weight:700;font-size:11.5px;background:var(--ttp-weekend-bg)">${wdName}</div>
                  <div class="ttp-avail-vis-col" data-av-col="${wd}">
                    ${wins.map(({ w, gIdx }) => {
                      const s = Math.max(vStartHr * 60, minutesFromHm(w.start_time)), e = Math.min((vStartHr + vSpanHr) * 60, minutesFromHm(w.end_time));
                      if (e <= s) return '';
                      return `<div class="ttp-avail-vis-block ${selectedIdx === gIdx ? 'is-selected' : ''}" data-av-blk="${gIdx}" style="top:${((s - vStartHr * 60) / 60) * pxPerHr}px;height:${Math.max(18, ((e - s) / 60) * pxPerHr)}px"><div class="ttp-avail-vis-resize ttp-avail-vis-resize--top" data-av-rsz="top"></div><span>${esc(w.start_time)}–${esc(w.end_time)}</span><button type="button" style="border:none;background:transparent;cursor:pointer;color:inherit;padding:0 2px;position:relative;z-index:3" data-av-gdel="${gIdx}" title="Удалить">×</button><div class="ttp-avail-vis-resize ttp-avail-vis-resize--bottom" data-av-rsz="bottom"></div></div>`;
                    }).join('')}
                  </div>
                </div>
              `;
            }).join('')}
          </div>
        `;
        body.querySelector('[data-av-add-btn]')?.addEventListener('click', () => {
          pushAvailUndo();
          draftIntervals.push({ weekday: 0, start_time: '10:00', end_time: '18:00' });
          selectedIdx = draftIntervals.length - 1;
          renderAvail();
        });

        const avCols = [...body.querySelectorAll('[data-av-col]')];
        // Existing block: move, resize top/bottom, or click to inspect!
        body.querySelectorAll('[data-av-blk]').forEach((blkEl) => {
          blkEl.addEventListener('pointerdown', (ev) => {
            if (ev.button !== 0 || ev.target.closest('button')) return;
            ev.stopPropagation();
            const gIdx = Number(blkEl.dataset.avBlk);
            const item = draftIntervals[gIdx];
            if (!item) return;
            const rszDir = ev.target.closest('[data-av-rsz]')?.dataset.avRsz || null;
            const startX = ev.clientX, startY = ev.clientY;
            const blkRect = blkEl.getBoundingClientRect();
            const grabOffsetPx = ev.clientY - blkRect.top;
            const origS = minutesFromHm(item.start_time), origE = minutesFromHm(item.end_time);
            const durMin = Math.max(30, origE - origS);
            let moved = false, nextWd = item.weekday, nextS = origS, nextE = origE;
            let previewGhost = null;

            const paintPreview = () => {
              const targetCol = avCols.find((c) => Number(c.dataset.avCol) === nextWd) || avCols[0];
              if (!previewGhost) {
                blkEl.classList.add('is-dragging');
                previewGhost = document.createElement('div');
                previewGhost.className = 'ttp-drag-select';
              }
              if (targetCol && previewGhost.parentElement !== targetCol) targetCol.appendChild(previewGhost);
              const clampedS = Math.max(vStartHr * 60, Math.min((vStartHr + vSpanHr) * 60 - 30, nextS));
              const clampedE = Math.min((vStartHr + vSpanHr) * 60, Math.max(clampedS + 30, nextE));
              previewGhost.style.top = `${((clampedS - vStartHr * 60) / 60) * pxPerHr}px`;
              previewGhost.style.height = `${Math.max(16, ((clampedE - clampedS) / 60) * pxPerHr)}px`;
              previewGhost.textContent = `${hmFromMinutes(clampedS)}–${hmFromMinutes(clampedE)}`;
            };

            const onMove = (mv) => {
              if (!moved && Math.hypot(mv.clientX - startX, mv.clientY - startY) > 4) moved = true;
              if (!moved) return;
              const col = avCols.find((c) => { const r = c.getBoundingClientRect(); return mv.clientX >= r.left && mv.clientX <= r.right; }) || avCols[item.weekday];
              const colRect = col.getBoundingClientRect();
              if (rszDir === 'top') {
                const rawM = Math.round((((mv.clientY - colRect.top) / pxPerHr) * 60 + vStartHr * 60) / 15) * 15;
                nextS = Math.max(vStartHr * 60, Math.min(origE - 30, rawM));
                nextE = origE;
              } else if (rszDir === 'bottom') {
                const rawM = Math.round((((mv.clientY - colRect.top) / pxPerHr) * 60 + vStartHr * 60) / 15) * 15;
                nextS = origS;
                nextE = Math.min((vStartHr + vSpanHr) * 60, Math.max(origS + 30, rawM));
              } else {
                nextWd = Number(col.dataset.avCol);
                const topRel = Math.max(0, (mv.clientY - grabOffsetPx) - colRect.top);
                nextS = Math.max(vStartHr * 60, Math.min((vStartHr + vSpanHr) * 60 - durMin, Math.round(((topRel / pxPerHr) * 60 + vStartHr * 60) / 15) * 15));
                nextE = nextS + durMin;
              }
              paintPreview();
            };

            const onUp = () => {
              window.removeEventListener('pointermove', onMove);
              window.removeEventListener('pointerup', onUp);
              blkEl.classList.remove('is-dragging');
              if (previewGhost) previewGhost.remove();
              if (!moved) {
                selectedIdx = selectedIdx === gIdx ? null : gIdx;
                renderAvail();
                return;
              }
              pushAvailUndo();
              draftIntervals[gIdx] = { weekday: nextWd, start_time: hmFromMinutes(nextS), end_time: hmFromMinutes(nextE) };
              selectedIdx = gIdx;
              renderAvail();
            };
            window.addEventListener('pointermove', onMove);
            window.addEventListener('pointerup', onUp);
          });
        });

        // Empty space drag to draw new interval
        avCols.forEach((col) => {
          col.addEventListener('pointerdown', (ev) => {
            if (ev.button !== 0 || ev.target.closest('.ttp-avail-vis-block, button')) return;
            const wd = Number(col.dataset.avCol), rect = col.getBoundingClientRect();
            const sMin = Math.round((((ev.clientY - rect.top) / pxPerHr) * 60 + vStartHr * 60) / 15) * 15;
            let eMin = sMin + 60;
            const ghost = document.createElement('div');
            ghost.className = 'ttp-drag-select'; col.appendChild(ghost);
            const paint = () => {
              const a = Math.max(vStartHr * 60, Math.min(sMin, eMin)), b = Math.min((vStartHr + vSpanHr) * 60, Math.max(a + 30, eMin));
              ghost.style.top = `${((a - vStartHr * 60) / 60) * pxPerHr}px`;
              ghost.style.height = `${Math.max(15, ((b - a) / 60) * pxPerHr)}px`;
              ghost.textContent = `${hmFromMinutes(a)}–${hmFromMinutes(b)}`;
            };
            paint();
            const onMove = (mv) => { eMin = Math.round((((mv.clientY - rect.top) / pxPerHr) * 60 + vStartHr * 60) / 15) * 15; paint(); };
            const onUp = () => {
              window.removeEventListener('pointermove', onMove); window.removeEventListener('pointerup', onUp); ghost.remove();
              const a = Math.max(vStartHr * 60, Math.min(sMin, eMin)), b = Math.min((vStartHr + vSpanHr) * 60, Math.max(a + 30, eMin));
              pushAvailUndo();
              draftIntervals.push({ weekday: wd, start_time: hmFromMinutes(a), end_time: hmFromMinutes(b) });
              selectedIdx = draftIntervals.length - 1;
              renderAvail();
            };
            window.addEventListener('pointermove', onMove); window.addEventListener('pointerup', onUp);
          });
        });
      } else if (activeTab === 'weekly') {
        body.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <span style="font-size:12px;color:var(--ttp-muted)">Кликните по любому слоту для настройки точного времени или копирования на другие дни.</span>
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-av-copy><i class="ph ph-copy"></i>Пн → Пн–Пт</button>
          </div>
          ${editorHtml}
          ${noticeHtml}
          <div class="ttp-avail-week">
            ${RU_WD_FULL.map((name, wd) => {
              const wins = draftIntervals.map((w, gIdx) => ({ w, gIdx })).filter((x) => x.w.weekday === wd);
              return `
                <div class="ttp-avail-day-row">
                  <strong style="font-size:12.5px;padding-top:4px">${RU_WD_SHORT[wd]}</strong>
                  <div class="ttp-avail-slots">
                    ${wins.map(({ w, gIdx }) => `<span class="ttp-avail-chip" style="cursor:pointer;${selectedIdx === gIdx ? 'outline:2px solid var(--ttp-accent);background:var(--ttp-accent-soft);color:var(--ttp-accent-active);' : ''}" data-av-sel-chip="${gIdx}">${esc(w.start_time)}–${esc(w.end_time)}<button type="button" style="border:none;background:transparent;cursor:pointer;color:inherit;padding:0" data-av-gdel="${gIdx}">×</button></span>`).join('') || '<span style="font-size:12px;color:var(--ttp-muted)">Выходной</span>'}
                  </div>
                  <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-av-add="${wd}">+ Окно</button>
                </div>
              `;
            }).join('')}
          </div>
        `;
        body.querySelectorAll('[data-av-add]').forEach((b) => b.addEventListener('click', () => {
          pushAvailUndo();
          draftIntervals.push({ weekday: Number(b.dataset.avAdd), start_time: '10:00', end_time: '18:00' });
          selectedIdx = draftIntervals.length - 1;
          renderAvail();
        }));
        body.querySelectorAll('[data-av-sel-chip]').forEach((c) => c.addEventListener('click', (e) => {
          if (e.target.closest('button')) return;
          const idx = Number(c.dataset.avSelChip);
          selectedIdx = selectedIdx === idx ? null : idx;
          renderAvail();
        }));
      } else {
        // Range Vacation & Schedule Impact Preview (fetches exact future range from server!)
        let vacStart = state.focusedDate, vacEnd = state.focusedDate, excType = 'unavailable', vacReason = '';
        let affected = state.lessons.filter((l) => l.status !== 'cancelled' && l.start_date >= vacStart && l.start_date <= vacEnd && (!state.isAdmin || !l.teacher_id || Number(l.teacher_id) === state.userId));
        let vacLoading = false, vacSeq = 0;

        const refreshVacImpact = async () => {
          const seq = ++vacSeq;
          vacLoading = true;
          try {
            const res = await fetchAllCalendarPages(vacStart, vacEnd, state.timezone, 'mine');
            if (seq !== vacSeq) return;
            const byId = new Map();
            for (const item of (res.items || [])) {
              if (item.type !== 'official_lesson') continue;
              const st = String(item.status || item.metadata?.status || 'planned').toLowerCase();
              if (st === 'cancelled') continue;
              const sp = tzParts(item.temporal?.start_at, state.timezone);
              const ep = tzParts(item.temporal?.end_at, state.timezone);
              if (!sp || !ep || sp.date < vacStart || sp.date > vacEnd) continue;
              const lid = Number(item.source?.entity_id);
              const existing = state.lessons.find((x) => Number(x.lesson_id) === lid);
              byId.set(lid, existing || {
                lesson_id: lid,
                student_id: item.relations?.student_id,
                student_name: item.metadata?.student_name || `Ученик #${item.relations?.student_id}`,
                student_timezone: state.students.find((s) => Number(s.student_id) === Number(item.relations?.student_id))?.timezone || 'Europe/Moscow',
                start_iso: item.temporal.start_at,
                end_iso: item.temporal.end_at,
                start_date: sp.date,
                start_time: sp.time,
                end_time: ep.time,
                duration_minutes: Math.max(15, Math.round((Date.parse(item.temporal.end_at) - Date.parse(item.temporal.start_at)) / 60000)),
                status: st,
                capabilities: { move: st !== 'completed' && st !== 'cancelled', edit: st !== 'completed', cancel: st !== 'completed' },
              });
            }
            affected = [...byId.values()].sort((a, b) => a.start_iso.localeCompare(b.start_iso));
          } catch (_) {} finally {
            if (seq === vacSeq) { vacLoading = false; renderExc(); }
          }
        };

        const renderExc = () => {
          const curReason = body.querySelector('[data-vac-reason]');
          if (curReason) vacReason = curReason.value;
          body.innerHTML = `
            <div class="ttp-card" style="display:flex;flex-direction:column;gap:10px">
              <div style="font-weight:700;font-size:13px">Добавить отсутствие / отпуск или особые часы</div>
              <div class="ttp-form-row">
                <div class="ttp-field"><label>С даты</label><button type="button" class="ttp-select-trigger" data-vac-s><span>${esc(formatRuDateHuman(vacStart))}</span><i class="ph ph-calendar"></i></button></div>
                <div class="ttp-field"><label>По дату</label><button type="button" class="ttp-select-trigger" data-vac-e><span>${esc(formatRuDateHuman(vacEnd))}</span><i class="ph ph-calendar"></i></button></div>
              </div>
              <div class="ttp-form-row">
                <div class="ttp-field"><label>Тип</label><button type="button" class="ttp-select-trigger" data-vac-type><span>${excType === 'unavailable' ? 'Недоступен / отпуск' : 'Особые часы работы'}</span><i class="ph ph-caret-down"></i></button></div>
                <div class="ttp-field"><label>Причина</label><input type="text" class="ttp-input" value="${esc(vacReason)}" placeholder="Отпуск / конференция" data-vac-reason></div>
              </div>
              <div class="ttp-reason-chips">${['Отпуск', 'Больничный', 'Праздники', 'Методический день'].map((ch) => `<button type="button" class="ttp-chip-btn ${vacReason === ch ? 'is-active' : ''}" data-vac-chip="${esc(ch)}">${esc(ch)}</button>`).join('')}</div>
              ${excType === 'custom_hours' ? `<div class="ttp-field"><label>Особые часы (ЧЧ:ММ-ЧЧ:ММ)</label><input type="text" class="ttp-input" value="12:00-15:00" data-vac-hrs></div>` : ''}
              ${vacLoading ? `<div style="font-size:12px;color:var(--ttp-muted)">Проверяем уроки в выбранном периоде…</div>` : affected.length ? `
                <div class="ttp-conflict-banner">
                  <strong>Затронуто уроков в периоде (${affected.length}):</strong>
                  <div style="margin-top:4px">${affected.map((l) => `${esc(formatRuDateHuman(l.start_date))} ${esc(l.start_time)} — ${esc(l.student_name)}`).join('<br>')}</div>
                  <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap">
                    <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--xs" data-vac-to-plan><i class="ph ph-kanban"></i>Перенести затронутые в План-режиме</button>
                  </div>
                </div>
              ` : `<div style="font-size:12px;color:var(--ttp-success)">✓ В выбранном периоде нет запланированных уроков</div>`}
              <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--sm" data-vac-save>Применить исключение на период</button>
            </div>
            <div class="ttp-flow-list">
              ${state.myExceptions.map((e) => `<div class="ttp-flow-item"><div><strong>${esc(formatRuDateHuman(e.exception_date))}</strong> · ${esc(e.exception_type === 'unavailable' ? 'Выходной / отпуск' : `${e.start_time}–${e.end_time}`)}<div style="font-size:11.5px;color:var(--ttp-muted)">${esc(e.reason || '')}</div></div><button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--xs" data-exc-del="${e.id}">Удалить</button></div>`).join('') || '<div class="ttp-empty" style="padding:16px"><i class="ph ph-sun"></i><strong>Исключений нет</strong></div>'}
            </div>
          `;
          body.querySelector('[data-vac-reason]')?.addEventListener('input', (e) => { vacReason = e.target.value; });
          body.querySelectorAll('[data-vac-chip]').forEach((b) => b.addEventListener('click', () => { vacReason = b.dataset.vacChip; renderExc(); }));
          body.querySelector('[data-vac-s]').addEventListener('click', (e) => openDatePopover(e.currentTarget, vacStart, (d) => { vacStart = d; if (vacEnd < vacStart) vacEnd = vacStart; renderExc(); refreshVacImpact(); }));
          body.querySelector('[data-vac-e]').addEventListener('click', (e) => openDatePopover(e.currentTarget, vacEnd, (d) => { vacEnd = d < vacStart ? vacStart : d; renderExc(); refreshVacImpact(); }));
          body.querySelector('[data-vac-type]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, [{ value: 'unavailable', label: 'Недоступен / отпуск' }, { value: 'custom_hours', label: 'Особые часы работы' }], excType, (v) => { excType = v; renderExc(); }));
          body.querySelector('[data-vac-to-plan]')?.addEventListener('click', async () => {
            dlg.close();
            state.focusedDate = vacStart;
            state.planningMode = true;
            await refreshAllData();
            for (const l of affected) {
              const live = state.lessons.find((x) => Number(x.lesson_id) === Number(l.lesson_id)) || l;
              if (live.capabilities?.move) state.planningDrafts.set(Number(live.lesson_id), { lesson: live, origStartIso: live.start_iso, origEndIso: live.end_iso, nextStartIso: live.start_iso, nextEndIso: live.end_iso, scope: 'single', status: 'draft', error: null });
            }
            renderAll();
            toast('Затронутые уроки добавлены в Planning Mode', 'info');
          });
          body.querySelector('[data-vac-save]').addEventListener('click', async () => {
            const reason = body.querySelector('[data-vac-reason]').value.trim() || 'Отпуск / исключение';
            const hrs = body.querySelector('[data-vac-hrs]')?.value.trim() || '';
            const [st, en] = hrs.includes('-') ? hrs.split('-').map((x) => x.trim()) : [null, null];
            try {
              let cursorD = vacStart, count = 0;
              while (cursorD <= vacEnd && count < 31) {
                try {
                  await api('/api/schedule/availability/exceptions/add', { method: 'POST', body: { exception_date: cursorD, exception_type: excType, start_time: st, end_time: en, reason } });
                } catch (err) {
                  if (err.status === 409) {
                    await api('/api/schedule/availability/exceptions/add', { method: 'POST', body: { exception_date: cursorD, exception_type: excType, start_time: st, end_time: en, reason, resolution_action: 'keep' } });
                  } else throw err;
                }
                cursorD = addDays(cursorD, 1); count++;
              }
              toast(`Сохранено исключений: ${count}`, 'success');
              await refreshAllData();
              await refreshVacImpact();
              renderExc();
            } catch (err) { toast(err.message || 'Не удалось сохранить исключение', 'error'); }
          });
          body.querySelectorAll('[data-exc-del]').forEach((b) => b.addEventListener('click', async () => {
            try {
              await api(`/api/schedule/availability/exceptions/delete/${b.dataset.excDel}`, { method: 'POST', body: {} });
              toast('Исключение удалено', 'info');
              await refreshAllData();
              await refreshVacImpact();
              renderExc();
            } catch (err) { toast(err.message || 'Не удалось удалить', 'error'); }
          }));
        };
        renderExc();
        return;
      }

      // Bind inline Exact Interval Editor
      if (selectedIdx !== null && draftIntervals[selectedIdx]) {
        const curW = draftIntervals[selectedIdx];
        body.querySelector('[data-av-close-sel]')?.addEventListener('click', () => { selectedIdx = null; renderAvail(); });
        body.querySelector('[data-av-del-sel]')?.addEventListener('click', () => {
          pushAvailUndo();
          draftIntervals.splice(selectedIdx, 1);
          selectedIdx = null;
          renderAvail();
        });
        body.querySelector('[data-av-copy-item]')?.addEventListener('click', () => {
          pushAvailUndo();
          for (let wd = 0; wd < 5; wd++) {
            if (!draftIntervals.some((x) => x.weekday === wd && x.start_time === curW.start_time && x.end_time === curW.end_time)) {
              draftIntervals.push({ weekday: wd, start_time: curW.start_time, end_time: curW.end_time });
            }
          }
          toast('Интервал скопирован на Пн–Пт', 'info');
          renderAvail();
        });
        body.querySelector('[data-ave-wd]')?.addEventListener('click', (e) => openCustomSelect(e.currentTarget, RU_WD_FULL.map((nm, idx) => ({ value: idx, label: nm })), curW.weekday, (v) => {
          pushAvailUndo();
          draftIntervals[selectedIdx] = { ...curW, weekday: Number(v) };
          renderAvail();
        }));
        body.querySelector('[data-ave-start]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: curW.start_time, title: 'Начало окна' }, (t) => {
          if (minutesFromHm(t) >= minutesFromHm(curW.end_time)) { toast('Начало должно быть раньше окончания', 'error'); return; }
          pushAvailUndo();
          draftIntervals[selectedIdx] = { ...curW, start_time: t };
          renderAvail();
        }));
        body.querySelector('[data-ave-end]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: curW.end_time, startRef: curW.start_time, title: 'Окончание окна' }, (t) => {
          if (minutesFromHm(t) <= minutesFromHm(curW.start_time)) { toast('Окончание должно быть позже начала', 'error'); return; }
          pushAvailUndo();
          draftIntervals[selectedIdx] = { ...curW, end_time: t };
          renderAvail();
        }));
      }

      body.querySelector('[data-av-copy]')?.addEventListener('click', () => {
        pushAvailUndo();
        const mon = draftIntervals.filter((w) => w.weekday === 0);
        draftIntervals = draftIntervals.filter((w) => w.weekday > 4);
        for (let wd = 0; wd < 5; wd++) for (const w of mon) draftIntervals.push({ weekday: wd, start_time: w.start_time, end_time: w.end_time });
        selectedIdx = null;
        renderAvail();
      });
      body.querySelectorAll('[data-av-gdel]').forEach((b) => b.addEventListener('click', (e) => {
        e.stopPropagation();
        pushAvailUndo();
        const idx = Number(b.dataset.avGdel);
        draftIntervals.splice(idx, 1);
        if (selectedIdx === idx) selectedIdx = null;
        else if (selectedIdx !== null && selectedIdx > idx) selectedIdx--;
        renderAvail();
      }));
    };

    dlg.querySelectorAll('[data-avail-tab]').forEach((b) => { b.onclick = () => { activeTab = b.dataset.availTab; renderAvail(); }; });
    dlg.querySelector('[data-action="save-availability"]').onclick = async () => {
      try {
        const res = await api('/api/schedule/availability/weekly', { method: 'POST', body: { intervals: draftIntervals } });
        state.myAvailability = res.intervals || draftIntervals;
        if (!state.isAdmin || !state.creatorScope.startsWith('teacher:') || Number(state.creatorScope.split(':')[1]) === state.userId) {
          state.availability = state.myAvailability;
        }
        toast('Рабочий график сохранён', 'success');
        dlg.close(); renderView();
      } catch (err) { toast(err.message, 'error'); }
    };
    renderAvail();
    dlg.showModal();
  }

  // Workflow 4: Find a Time Workbench + Grid Highlights
  async function openFindTimeStudio(preselectedStudentId = null) {
    const dlg = root.querySelector('[data-find-time-dialog]');
    const body = dlg.querySelector('[data-find-time-body]');
    let studentId = preselectedStudentId || state.filters.studentId || (state.students[0]?.student_id ?? '');
    let duration = state.lastDuration || 60;
    let startDate = state.todayIso;
    let endDate = addDays(state.todayIso, 13);
    let selWeekdays = new Set([0, 1, 2, 3, 4]);
    let timeFrom = '09:00', timeTo = '21:00', sortBy = 'earliest', limit = 60;
    let lastSlots = [];

    const searchSlots = async () => {
      const st = state.students.find((s) => Number(s.student_id) === Number(studentId));
      body.innerHTML = `
        <div class="ttp-form-row">
          <div class="ttp-field"><label>Ученик</label><button type="button" class="ttp-select-trigger" data-ft-st><span>${esc(st?.name || 'Любой')}</span><i class="ph ph-caret-down"></i></button></div>
          <div class="ttp-field"><label>Длительность (мин)</label><div style="display:flex;gap:5px">${[45, 60, 90, 120].map((d) => `<button type="button" class="ttp-chip-btn ${d === duration ? 'is-active' : ''}" data-ft-dur="${d}">${d}</button>`).join('')}<input type="number" min="15" max="360" step="15" class="ttp-input" style="width:74px;min-height:26px;padding:2px 6px" value="${duration}" data-ft-custom-dur></div></div>
        </div>
        <div class="ttp-form-row">
          <div class="ttp-field"><label>Период поиска</label><div style="display:flex;gap:6px"><button type="button" class="ttp-select-trigger" data-ft-sd><span>${esc(formatRuDateHuman(startDate))}</span></button><button type="button" class="ttp-select-trigger" data-ft-ed><span>${esc(formatRuDateHuman(endDate))}</span></button></div></div>
          <div class="ttp-field"><label>Время суток и сортировка</label><div style="display:flex;gap:6px"><button type="button" class="ttp-select-trigger" data-ft-tf><span>${esc(timeFrom)}</span></button><button type="button" class="ttp-select-trigger" data-ft-tt><span>${esc(timeTo)}</span></button><button type="button" class="ttp-select-trigger" data-ft-sort><span>${sortBy === 'earliest' ? 'Ранние' : 'Мин. разрыв'}</span></button></div></div>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <div style="display:flex;gap:4px">${RU_WD_SHORT.map((w, wd) => `<button type="button" class="ttp-chip-btn ${selWeekdays.has(wd) ? 'is-active' : ''}" data-ft-wd="${wd}">${w}</button>`).join('')}</div>
          <span style="font-size:11px;color:var(--ttp-muted)">Занятость ученика проверена по официальным урокам BooStudy</span>
        </div>
        <div data-ft-results style="display:flex;flex-direction:column;gap:6px;max-height:300px;overflow-y:auto">Поиск…</div>
      `;

      body.querySelector('[data-ft-st]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, state.students.map((s) => ({ value: s.student_id, label: s.name, dot: studentColor(s.student_id) })), studentId, (v) => { studentId = Number(v); searchSlots(); }, true));
      body.querySelectorAll('[data-ft-dur]').forEach((b) => b.addEventListener('click', () => { duration = Number(b.dataset.ftDur); searchSlots(); }));
      body.querySelector('[data-ft-custom-dur]').addEventListener('change', (e) => { duration = Math.max(15, Math.min(360, Number(e.target.value || 60))); searchSlots(); });
      body.querySelector('[data-ft-sd]').addEventListener('click', (e) => openDatePopover(e.currentTarget, startDate, (d) => { startDate = d; searchSlots(); }));
      body.querySelector('[data-ft-ed]').addEventListener('click', (e) => openDatePopover(e.currentTarget, endDate, (d) => { endDate = d; searchSlots(); }));
      body.querySelector('[data-ft-tf]').addEventListener('click', (e) => openTimePicker(e.currentTarget, timeFrom, (t) => { timeFrom = t; searchSlots(); }));
      body.querySelector('[data-ft-tt]').addEventListener('click', (e) => openTimePicker(e.currentTarget, timeTo, (t) => { timeTo = t; searchSlots(); }));
      body.querySelector('[data-ft-sort]').addEventListener('click', (e) => openCustomSelect(e.currentTarget, [{ value: 'earliest', label: 'Самое раннее время' }, { value: 'compact', label: 'Минимальный перерыв' }], sortBy, (v) => { sortBy = v; searchSlots(); }));
      body.querySelectorAll('[data-ft-wd]').forEach((b) => b.addEventListener('click', () => {
        const wd = Number(b.dataset.ftWd);
        if (selWeekdays.has(wd)) selWeekdays.delete(wd); else selWeekdays.add(wd);
        searchSlots();
      }));

      try {
        const scopedTid = (state.isAdmin && state.creatorScope.startsWith('teacher:')) ? Number(state.creatorScope.split(':')[1]) : null;
        const res = await api('/api/schedule/find-free-slots', {
          method: 'POST',
          body: { student_id: studentId || null, duration, start_date: startDate, end_date: endDate, weekdays: [...selWeekdays], time_from: timeFrom, time_to: timeTo, limit, ...(scopedTid ? { teacher_id: scopedTid } : {}) },
        });
        let slots = Array.isArray(res.slots) ? res.slots : [];
        if (sortBy === 'compact') {
          slots = [...slots].sort((a, b) => {
            const dist = (sl) => Math.min(...state.lessons.filter((l) => l.start_date === sl.date).map((l) => Math.abs(minutesFromHm(l.end_time) - minutesFromHm(sl.start_time))), 9999);
            return dist(a) - dist(b);
          });
        }
        lastSlots = slots;
        const wrap = body.querySelector('[data-ft-results]');
        wrap.innerHTML = slots.map((sl) => {
          const hasPers = state.calendarItems.some((p) => p.type === 'personal_event' && p.temporal?.start_at && Math.max(Date.parse(sl.start_iso), Date.parse(p.temporal.start_at)) < Math.min(Date.parse(sl.end_iso), Date.parse(p.temporal.end_at || p.temporal.start_at)));
          return `
            <div class="ttp-flow-item">
              <div>
                <strong>${esc(sl.date_label || sl.date)} · ${esc(sl.start_time)}–${esc(sl.end_time)}</strong>
                <div style="font-size:11.5px;color:var(--ttp-muted)">${sl.student_start_time ? `Ученик (${esc(formatTzHuman(sl.student_timezone))}): ${esc(formatRuDateHuman(sl.student_date))} ${esc(sl.student_start_time)}–${esc(sl.student_end_time)}` : `${sl.duration} мин`} ${hasPers ? '· <span style="color:var(--ttp-warning)">⚠ Есть личное событие</span>' : ''}</div>
              </div>
              <button type="button" class="ttp-btn ttp-btn--primary ttp-btn--xs" data-ft-pick="${esc(sl.date)}|${esc(sl.start_time)}">Назначить сюда</button>
            </div>
          `;
        }).join('') || `<div style="padding:14px;color:var(--ttp-muted)">Подходящих окон в диапазоне ${esc(startDate)}..${esc(endDate)} не найдено.</div>`;
        if (res.truncated) wrap.insertAdjacentHTML('beforeend', `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-ft-more>Показать больше (сейчас ${slots.length})</button>`);
        wrap.querySelector('[data-ft-more]')?.addEventListener('click', () => { limit = Math.min(120, limit + 40); searchSlots(); });
        wrap.querySelectorAll('[data-ft-pick]').forEach((b) => b.addEventListener('click', () => {
          const [d, t] = b.dataset.ftPick.split('|');
          dlg.close();
          openLessonStudio({ student_id: studentId || null, date: d, start_time: t, duration });
        }));
      } catch (err) { body.querySelector('[data-ft-results]').innerHTML = `<div class="ttp-conflict-banner ttp-conflict-banner--danger">${esc(err.message)}</div>`; }
    };

    dlg.querySelector('[data-action="highlight-slots-on-grid"]').onclick = () => {
      state.findHighlights = lastSlots.map((s) => ({ ...s, studentId }));
      state.findMeta = { studentId };
      dlg.close();
      if (lastSlots[0]?.date) state.focusedDate = lastSlots[0].date;
      if (state.view === 'focus' || state.view === 'month') state.view = 'week';
      renderAll();
    };
    dlg.showModal();
    await searchSlots();
  }

  // Workflow 8: Full Personal TimeSpace Studio (Event + Series, Unscheduled/Scheduled Task + Checklist, Block, Reminder, Quiet Hours, Trash)
  function openPersonalComposer(kind = 'event', defaults = {}) {
    const dlg = root.querySelector('[data-personal-dialog]');
    const body = dlg.querySelector('[data-personal-body]');
    const titleEl = dlg.querySelector('[data-personal-title]');
    const eyebrow = dlg.querySelector('[data-personal-eyebrow]');
    const editItem = kind === 'event_edit' ? defaults.item : null;
    const editCal = kind === 'calendar_edit' ? defaults.calendar : null;
    const editRem = kind === 'reminder' ? defaults.reminder || null : null;
    const hasTarget = Boolean(defaults.target_type || editRem?.target?.type && editRem.target.type !== 'standalone');
    const remTargetType = editRem?.target?.type || defaults.target_type || 'standalone';
    const remTargetId = editRem?.target?.id ?? defaults.target_id ?? null;

    // Resolve human-readable target object info for bound reminders
    let targetTitle = defaults.target_title || '';
    let targetStartIso = defaults.target_start_iso || null;
    let targetEndIso = defaults.target_end_iso || null;
    if (hasTarget && remTargetType === 'lesson') {
      const lObj = state.lessons.find((x) => Number(x.lesson_id) === Number(remTargetId));
      if (lObj) {
        if (!targetTitle) targetTitle = `Урок: ${lObj.student_name} (${lObj.subject || 'Занятие'})`;
        if (!targetStartIso) targetStartIso = lObj.start_iso;
        if (!targetEndIso) targetEndIso = lObj.end_iso;
      }
    } else if (hasTarget && (remTargetType === 'personal_event' || remTargetType === 'planned_task_block' || remTargetType === 'study_session')) {
      const itObj = state.calendarItems.find((x) => Number(x.source?.entity_id) === Number(remTargetId));
      if (itObj) {
        if (!targetTitle) targetTitle = itObj.title || 'Личное событие';
        if (!targetStartIso) targetStartIso = itObj.temporal?.start_at;
        if (!targetEndIso) targetEndIso = itObj.temporal?.end_at;
      }
    } else if (hasTarget && remTargetType === 'personal_task') {
      const tkObj = state.tasks.find((x) => Number(x.id) === Number(remTargetId));
      if (tkObj && !targetTitle) targetTitle = tkObj.title;
    }

    let titleVal = editRem ? (editRem.title || targetTitle || '') : (editCal ? (editCal.name || '') : (editItem ? (editItem.title || '') : (defaults.title || '')));
    let descVal = editRem ? (editRem.note || '') : (editItem ? (editItem.metadata?.description || '') : (defaults.description || ''));
    const editStartParts = editItem?.temporal?.start_at ? tzParts(editItem.temporal.start_at, state.timezone) : null;
    let dateIso = editItem?.temporal?.start_date || editStartParts?.date || defaults.date || state.focusedDate;
    let startTime = editStartParts?.time || defaults.start_time || '13:00';
    let duration = (editItem?.temporal?.start_at && editItem?.temporal?.end_at)
      ? Math.max(15, Math.round((Date.parse(editItem.temporal.end_at) - Date.parse(editItem.temporal.start_at)) / 60000))
      : Number(defaults.duration || 45);
    let calendarId = editItem?.metadata?.calendar_id || editItem?.calendar_id || defaults.calendar_id || state.lastCalendarId || state.calendars[0]?.id || null;
    let colorTok = editCal ? (editCal.color_token || editCal.color || 'blue') : (editItem?.metadata?.color_token || '');
    let allDay = editItem ? (editItem.temporal?.kind === 'all_day') : false;
    let repeatRule = 'none';
    let repeatUntil = '';
    let taskUnscheduled = defaults.unscheduled !== false && kind === 'task' && !defaults.planned_on;
    let submitting = false;

    // Reminder Editor state
    const existingRule = editRem?.rule || null;
    let remKind = existingRule?.kind || (hasTarget ? 'relative' : 'absolute');
    let remOffsetSec = existingRule?.offset_seconds ?? -900;
    let remCustomNum = Math.max(1, Math.round(Math.abs(remOffsetSec) / 60));
    let remCustomUnit = 'min';
    if (Math.abs(remOffsetSec) >= 86400 && remOffsetSec % 86400 === 0) { remCustomNum = Math.abs(remOffsetSec) / 86400; remCustomUnit = 'day'; }
    else if (Math.abs(remOffsetSec) >= 3600 && remOffsetSec % 3600 === 0) { remCustomNum = Math.abs(remOffsetSec) / 3600; remCustomUnit = 'hr'; }
    if (existingRule?.kind === 'absolute' && existingRule.absolute_at) {
      const abP = tzParts(existingRule.absolute_at, state.timezone);
      if (abP) { dateIso = abP.date; startTime = abP.time; }
    } else if (targetStartIso && remKind === 'absolute') {
      const tp = tzParts(targetStartIso, state.timezone);
      if (tp) { dateIso = tp.date; startTime = tp.time; }
    }

    const computeRemPreview = () => {
      try {
        if (remKind === 'relative' && targetStartIso) {
          const fireMs = Date.parse(targetStartIso) + Number(remOffsetSec || 0) * 1000;
          const fp = tzParts(new Date(fireMs), state.timezone);
          if (fp) return `Напомним: ${formatRuDateHuman(fp.date)} в ${fp.time} (${formatTzHuman(state.timezone)})`;
        }
        if (remKind === 'absolute') {
          return `Напомним: ${formatRuDateHuman(dateIso)} в ${startTime} (${formatTzHuman(state.timezone)})`;
        }
      } catch (_) {}
      return remKind === 'relative' ? `Напомним ${formatReminderOffsetHuman(remOffsetSec)} до начала` : '';
    };

    const renderPers = () => {
      const prevTitle = body.querySelector('[data-pc-title]');
      if (prevTitle) titleVal = prevTitle.value;
      const prevDesc = body.querySelector('[data-pc-desc]');
      if (prevDesc) descVal = prevDesc.value;
      const calObj = state.calendars.find((c) => Number(c.id) === Number(calendarId));
      if (kind === 'calendar' || kind === 'calendar_edit') {
        eyebrow.textContent = 'ЛИЧНЫЙ КАЛЕНДАРЬ';
        titleEl.textContent = kind === 'calendar_edit' ? `Настройка: ${editCal.name}` : 'Новый календарь';
        body.innerHTML = `
          <div class="ttp-field"><label>Название</label><input type="text" class="ttp-input" value="${esc(titleVal)}" placeholder="Например: Подготовка" data-pc-title required></div>
          <div class="ttp-field"><label>Цвет календаря</label><div class="ttp-duration-chips">${COLOR_TOKENS.map((c) => `<button type="button" class="ttp-chip-btn ${colorTok === c.id || resolveColorHex(colorTok) === c.hex ? 'is-active' : ''}" data-pc-col="${c.id}"><span class="ttp-swatch" style="display:inline-block;background:${c.hex}"></span> ${esc(c.label)}</button>`).join('')}</div></div>
          ${kind === 'calendar_edit' && !editCal.is_default ? `<div style="border-top:1px solid var(--ttp-line-subtle);padding-top:10px;display:flex;justify-content:flex-end"><button type="button" class="ttp-btn ttp-btn--danger-soft ttp-btn--xs" data-pc-cal-arch><i class="ph ph-archive"></i>Архивировать календарь</button></div>` : ''}
        `;
      } else if (kind === 'task') {
        eyebrow.textContent = 'ЗАДАЧА / INBOX'; titleEl.textContent = 'Личная задача';
        body.innerHTML = `
          <div class="ttp-field"><label>Название</label><input type="text" class="ttp-input" value="${esc(titleVal)}" placeholder="Подготовить материалы…" data-pc-title required></div>
          <div class="ttp-dialog-section">
            <label class="ttp-switch-row"><span>Поместить в Inbox без даты</span><input type="checkbox" class="ttp-switch" data-pc-unsched ${taskUnscheduled ? 'checked' : ''}></label>
            ${!taskUnscheduled ? `<div class="ttp-field"><label>Запланировать на дату</label><button type="button" class="ttp-select-trigger" data-pc-date><span>${esc(formatRuDateHuman(dateIso))}</span><i class="ph ph-calendar"></i></button></div>` : ''}
          </div>
          <div class="ttp-field"><label>Описание</label><textarea class="ttp-textarea" data-pc-desc placeholder="Подробности или шаги…">${esc(descVal)}</textarea></div>
        `;
      } else if (kind === 'reminder') {
        eyebrow.textContent = editRem ? 'РЕДАКТОР НАПОМИНАНИЯ' : 'НОВОЕ НАПОМИНАНИЕ';
        titleEl.textContent = editRem ? 'Настроить напоминание' : 'Создать напоминание';
        const targetStartParts = targetStartIso ? tzParts(targetStartIso, state.timezone) : null;
        const relPresets = [
          { sec: 0, label: 'В момент начала' },
          { sec: -300, label: 'За 5 мин' },
          { sec: -600, label: 'За 10 мин' },
          { sec: -900, label: 'За 15 мин' },
          { sec: -1800, label: 'За 30 мин' },
          { sec: -3600, label: 'За 1 час' },
          { sec: -7200, label: 'За 2 часа' },
          { sec: -86400, label: 'За 1 день' },
        ];
        body.innerHTML = `
          ${hasTarget ? `
            <div class="ttp-card" style="padding:10px 12px;background:var(--ttp-subtle)">
              <div style="font-size:10.5px;font-weight:700;color:var(--ttp-accent);letter-spacing:0.05em;text-transform:uppercase">Привязано к объекту</div>
              <div style="font-weight:700;font-size:13.5px;margin-top:2px">${esc(targetTitle || (remTargetType === 'lesson' ? 'Занятие BooStudy' : 'Событие расписания'))}</div>
              ${targetStartParts ? `<div style="font-size:12px;color:var(--ttp-muted)">${esc(formatRuDateHuman(targetStartParts.date))} · ${esc(targetStartParts.time)} (${esc(formatTzHuman(state.timezone))})</div>` : ''}
              <div style="font-size:11px;color:var(--ttp-muted);margin-top:4px">Относительное напоминание автоматически пересчитается при переносе события.</div>
            </div>
          ` : ''}
          <div class="ttp-field"><label>Текст напоминания</label><input type="text" class="ttp-input" value="${esc(titleVal)}" placeholder="О чём напомнить?" ${!hasTarget ? 'required' : ''} data-pc-title></div>
          <div class="ttp-dialog-section">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <div class="ttp-dialog-section-head">Когда напомнить</div>
              ${hasTarget ? `
                <div class="ttp-segmented ttp-segmented--compact">
                  <button type="button" data-rm-kind="relative" aria-pressed="${remKind === 'relative'}">До события</button>
                  <button type="button" data-rm-kind="absolute" aria-pressed="${remKind === 'absolute'}">Точное время</button>
                </div>
              ` : ''}
            </div>
            ${remKind === 'relative' && hasTarget ? `
              <div class="ttp-reason-chips">
                ${relPresets.map((p) => `<button type="button" class="ttp-chip-btn ${Number(remOffsetSec) === p.sec ? 'is-active' : ''}" data-rm-preset="${p.sec}">${p.label}</button>`).join('')}
              </div>
              <div style="display:grid;grid-template-columns:1fr 1.2fr;gap:8px;align-items:end;padding-top:4px">
                <div class="ttp-field"><label>Свой интервал (за сколько)</label><input type="number" min="0" max="525600" class="ttp-input" value="${remCustomNum}" data-rm-cnum></div>
                <div class="ttp-field"><label>Единица</label><button type="button" class="ttp-select-trigger" data-rm-cunit><span>${remCustomUnit === 'min' ? 'минут до начала' : remCustomUnit === 'hr' ? 'часов до начала' : 'дней до начала'}</span><i class="ph ph-caret-down"></i></button></div>
              </div>
            ` : `
              <div class="ttp-form-row">
                <div class="ttp-field"><label>Дата</label><button type="button" class="ttp-select-trigger" data-pc-date><span>${esc(formatRuDateHuman(dateIso))}</span><i class="ph ph-calendar"></i></button></div>
                <div class="ttp-field"><label>Время (${esc(formatTzHuman(state.timezone))})</label><button type="button" class="ttp-select-trigger" data-pc-time><span>${esc(startTime)}</span><i class="ph ph-clock"></i></button></div>
              </div>
            `}
          </div>
          <div class="ttp-tz-preview-box"><strong><i class="ph ph-bell-ringing"></i> ${esc(computeRemPreview())}</strong></div>
          <div class="ttp-field"><label>Комментарий (необязательно)</label><input type="text" class="ttp-input" value="${esc(descVal)}" placeholder="Детали или ссылка" data-pc-desc></div>
        `;
      } else {
        const sM = minutesFromHm(startTime);
        const endAbs = sM + Number(duration || 45);
        const endHm = hmFromMinutes(endAbs % 1440);
        const overMid = endAbs >= 1440;
        eyebrow.textContent = kind === 'task_block' ? 'ВРЕМЕННОЙ БЛОК' : 'ЛИЧНОЕ СОБЫТИЕ';
        titleEl.textContent = kind === 'task_block' ? 'Блок времени для задачи' : (kind === 'event_edit' ? 'Изменить личное событие' : 'Личное событие');
        body.innerHTML = `
          <div class="ttp-field"><label>Название</label><input type="text" class="ttp-input" value="${esc(titleVal)}" required data-pc-title placeholder="Методическая работа / перерыв"></div>
          <div class="ttp-dialog-section">
            <div class="ttp-dialog-section-head">Время и длительность</div>
            ${kind !== 'task_block' && kind !== 'event_edit' ? `<label class="ttp-switch-row"><span>Событие на весь день</span><input type="checkbox" class="ttp-switch" data-pc-allday ${allDay ? 'checked' : ''}></label>` : ''}
            <div style="display:grid;grid-template-columns:1.1fr 1fr 1fr;gap:8px">
              <div class="ttp-field"><label>Дата</label><button type="button" class="ttp-select-trigger" data-pc-date><span>${esc(formatRuDateHuman(dateIso))}</span><i class="ph ph-calendar"></i></button></div>
              ${!allDay ? `<div class="ttp-field"><label>Начало</label><button type="button" class="ttp-select-trigger" data-pc-time><span>${esc(startTime)}</span><i class="ph ph-clock"></i></button></div><div class="ttp-field"><label>Окончание</label><button type="button" class="ttp-select-trigger" data-pc-endtime><span>${esc(endHm)}${overMid ? ' (+1д)' : ''}</span><i class="ph ph-clock"></i></button></div>` : ''}
            </div>
            ${!allDay ? `<div class="ttp-field"><label>Длительность</label><div class="ttp-duration-chips" style="align-items:center">${[15, 30, 45, 60, 90, 120].map((d) => `<button type="button" class="ttp-chip-btn ${d === duration ? 'is-active' : ''}" data-pc-dur="${d}">${d}м</button>`).join('')}<input type="number" min="5" max="1440" step="5" class="ttp-input" style="width:78px;min-height:28px;padding:3px 8px;font-size:12px" value="${duration}" data-pc-dur-custom></div></div>` : ''}
          </div>
          ${kind !== 'task_block' ? `
            <div class="ttp-dialog-section">
              <div class="ttp-dialog-section-head">Календарь, повтор и цвет</div>
              ${state.calendars.length ? `<div class="ttp-field"><label>Личный календарь</label><button type="button" class="ttp-select-trigger" data-pc-cal><span>${esc(calObj?.name || 'По умолчанию')}</span><i class="ph ph-caret-down"></i></button></div>` : ''}
              <div class="ttp-form-row">
                ${kind !== 'event_edit' ? `<div class="ttp-field"><label>Повторение</label><button type="button" class="ttp-select-trigger" data-pc-rep><span>${repeatRule === 'none' ? 'Не повторять' : repeatRule === 'daily' ? 'Каждый день' : repeatRule === 'weekly' ? 'Раз в неделю' : 'По будням'}</span><i class="ph ph-caret-down"></i></button></div>` : ''}
                <div class="ttp-field"><label>Цвет</label><div style="display:flex;gap:7px;padding-top:5px;align-items:center"><button type="button" class="ttp-chip-btn ${!colorTok ? 'is-active' : ''}" data-pc-tok="" title="Цвет календаря" style="padding:3px 7px;font-size:11px">Календ.</button>${COLOR_TOKENS.map((c) => `<button type="button" class="ttp-color-swatch ${colorTok === c.id ? 'is-active' : ''}" style="background:${c.hex}" data-pc-tok="${c.id}" title="${c.label}"></button>`).join('')}</div></div>
              </div>
              ${kind !== 'event_edit' && repeatRule !== 'none' && !allDay ? `
                <div class="ttp-field">
                  <label>Повторять до (необязательно)</label>
                  <div style="display:flex;gap:6px">
                    <button type="button" class="ttp-select-trigger" style="flex:1" data-pc-until><span>${esc(repeatUntil ? formatRuDateHuman(repeatUntil) : 'Без даты окончания')}</span><i class="ph ph-calendar"></i></button>
                    ${repeatUntil ? `<button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-pc-until-clr title="Сбросить"><i class="ph ph-x"></i></button>` : ''}
                  </div>
                </div>
              ` : ''}
              <div class="ttp-field"><label>Описание</label><textarea class="ttp-textarea" data-pc-desc placeholder="Заметка к событию…">${esc(descVal)}</textarea></div>
            </div>
          ` : ''}
        `;
      }

      body.querySelector('[data-pc-title]')?.addEventListener('input', (e) => { titleVal = e.target.value; });
      body.querySelector('[data-pc-desc]')?.addEventListener('input', (e) => { descVal = e.target.value; });
      body.querySelector('[data-pc-cal]')?.addEventListener('click', (e) => openCustomSelect(e.currentTarget, state.calendars.map((c) => ({ value: c.id, label: c.name, dot: resolveColorHex(c.color || c.color_token) })), calendarId, (v) => { calendarId = Number(v); state.lastCalendarId = calendarId; safeStorageSet('ttp_last_cal_id', String(calendarId)); renderPers(); }));
      body.querySelector('[data-pc-until]')?.addEventListener('click', (e) => openDatePopover(e.currentTarget, repeatUntil || dateIso, (d) => { repeatUntil = d; renderPers(); }));
      body.querySelector('[data-pc-until-clr]')?.addEventListener('click', () => { repeatUntil = ''; renderPers(); });
      body.querySelector('[data-pc-allday]')?.addEventListener('change', (e) => { allDay = e.target.checked; renderPers(); });
      body.querySelector('[data-pc-unsched]')?.addEventListener('change', (e) => { taskUnscheduled = e.target.checked; renderPers(); });
      body.querySelector('[data-pc-date]')?.addEventListener('click', (e) => openDatePopover(e.currentTarget, dateIso, (d) => { dateIso = d; renderPers(); }));
      body.querySelector('[data-pc-time]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: startTime, title: 'Время' }, (t) => { startTime = t; renderPers(); }));
      body.querySelector('[data-pc-endtime]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: hmFromMinutes((minutesFromHm(startTime) + duration) % 1440), startRef: startTime, title: 'Окончание' }, (t) => {
        let diff = minutesFromHm(t) - minutesFromHm(startTime);
        if (diff <= 0) diff += 1440;
        duration = Math.max(5, Math.min(1440, diff));
        renderPers();
      }));
      body.querySelectorAll('[data-pc-dur]').forEach((b) => b.addEventListener('click', () => { duration = Number(b.dataset.pcDur); renderPers(); }));
      body.querySelector('[data-pc-dur-custom]')?.addEventListener('change', (e) => { duration = Math.max(5, Math.min(1440, Number(e.target.value || 45))); renderPers(); });
      body.querySelector('[data-pc-rep]')?.addEventListener('click', (e) => openCustomSelect(e.currentTarget, [{ value: 'none', label: 'Не повторять' }, { value: 'daily', label: 'Каждый день' }, { value: 'weekdays', label: 'По будням' }, { value: 'weekly', label: 'Раз в неделю' }], repeatRule, (v) => { repeatRule = v; renderPers(); }));
      body.querySelectorAll('[data-pc-tok]').forEach((b) => b.addEventListener('click', () => { colorTok = b.dataset.pcTok; renderPers(); }));
      body.querySelectorAll('[data-pc-col]').forEach((b) => b.addEventListener('click', () => { colorTok = b.dataset.pcCol; renderPers(); }));
      // Reminder editor handlers
      body.querySelectorAll('[data-rm-kind]').forEach((b) => b.addEventListener('click', () => { remKind = b.dataset.rmKind; renderPers(); }));
      body.querySelectorAll('[data-rm-preset]').forEach((b) => b.addEventListener('click', () => {
        remOffsetSec = Number(b.dataset.rmPreset);
        const absMin = Math.round(Math.abs(remOffsetSec) / 60);
        if (absMin >= 1440 && absMin % 1440 === 0) { remCustomNum = absMin / 1440; remCustomUnit = 'day'; }
        else if (absMin >= 60 && absMin % 60 === 0) { remCustomNum = absMin / 60; remCustomUnit = 'hr'; }
        else { remCustomNum = absMin; remCustomUnit = 'min'; }
        renderPers();
      }));
      const applyCustomRem = () => {
        const mult = remCustomUnit === 'day' ? 86400 : remCustomUnit === 'hr' ? 3600 : 60;
        remOffsetSec = -Math.max(0, Math.round(Number(remCustomNum || 0) * mult));
      };
      body.querySelector('[data-rm-cnum]')?.addEventListener('change', (e) => { remCustomNum = Math.max(0, Number(e.target.value || 0)); applyCustomRem(); renderPers(); });
      body.querySelector('[data-rm-cunit]')?.addEventListener('click', (e) => openCustomSelect(e.currentTarget, [{ value: 'min', label: 'минут до начала' }, { value: 'hr', label: 'часов до начала' }, { value: 'day', label: 'дней до начала' }], remCustomUnit, (v) => { remCustomUnit = v; applyCustomRem(); renderPers(); }));
      body.querySelector('[data-pc-cal-arch]')?.addEventListener('click', async () => {
        try {
          await api(`/api/timespace/calendars/${editCal.id}`, { method: 'PATCH', body: { revision: editCal.revision, archived: true } });
          state.hiddenCalendarIds.delete(Number(editCal.id));
          toast('Календарь архивирован', 'info');
          dlg.close();
          await refreshAllData();
        } catch (err) { toast(err.message, 'error'); }
      });
    };

    dlg.querySelector('[data-personal-form]').onsubmit = async (e) => {
      e.preventDefault();
      if (submitting) return;
      const title = body.querySelector('[data-pc-title]')?.value.trim() || '';
      const desc = body.querySelector('[data-pc-desc]')?.value.trim() || '';
      if (!title && !(kind === 'reminder' && hasTarget)) return;
      submitting = true;
      const submitBtn = dlg.querySelector('[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;
      try {
        if (kind === 'calendar') {
          await api('/api/timespace/calendars', { method: 'POST', body: { name: title, color_token: colorTok || 'blue' } });
        } else if (kind === 'calendar_edit') {
          await api(`/api/timespace/calendars/${editCal.id}`, { method: 'PATCH', body: { revision: editCal.revision, name: title, color_token: colorTok || 'blue' } });
        } else if (kind === 'event_edit' && editItem) {
          const payload = allDay
            ? { revision: editItem.source.revision, title, description: desc, calendar_id: calendarId, color_token: colorTok || null, start_date: dateIso, end_date: addDays(dateIso, 1), timezone: state.timezone }
            : (() => {
                const sUtc = localToUtcIso(dateIso, startTime, state.timezone);
                const eUtc = new Date(Date.parse(sUtc) + duration * 60000).toISOString().replace('.000Z', 'Z');
                return { revision: editItem.source.revision, title, description: desc, calendar_id: calendarId, color_token: colorTok || null, start_local: sUtc, end_local: eUtc, timezone: state.timezone };
              })();
          await api(`/api/timespace/events/${editItem.source.entity_id}`, { method: 'PATCH', body: payload });
        } else if (kind === 'task') {
          await api('/api/timespace/tasks', { method: 'POST', body: { title, description: desc, planned_on: taskUnscheduled ? null : dateIso, timezone: state.timezone } });
        } else if (kind === 'task_block' && defaults.task_id) {
          const sUtc = localToUtcIso(dateIso, startTime, state.timezone);
          const eUtc = new Date(Date.parse(sUtc) + duration * 60000).toISOString().replace('.000Z', 'Z');
          await api(`/api/timespace/tasks/${defaults.task_id}/blocks`, { method: 'POST', body: { start_local: sUtc, end_local: eUtc, timezone: state.timezone } });
        } else if (kind === 'reminder') {
          const remBody = hasTarget && remKind === 'relative'
            ? { target_type: remTargetType, target_id: remTargetId, rule_kind: 'relative', relative_anchor: 'start', offset_seconds: remOffsetSec, title: title || targetTitle || formatReminderOffsetHuman(remOffsetSec), note: desc || undefined, timezone: state.timezone }
            : { target_type: remTargetType, ...(hasTarget ? { target_id: remTargetId } : {}), rule_kind: 'absolute', local_date: dateIso, local_time: startTime, title: title || targetTitle || 'Напоминание', note: desc || undefined, timezone: state.timezone };
          if (editRem) {
            await api(`/api/timespace/reminders/${editRem.id}`, { method: 'PATCH', body: { ...remBody, revision: editRem.revision } });
          } else {
            await api('/api/timespace/reminders', { method: 'POST', body: remBody });
          }
        } else if (repeatRule !== 'none' && !allDay) {
          const recObj = { freq: repeatRule === 'weekdays' ? 'weekly' : repeatRule, weekdays: repeatRule === 'weekdays' ? [0, 1, 2, 3, 4] : [weekdayIndex(dateIso)] };
          if (repeatUntil) recObj.until = repeatUntil;
          await api('/api/timespace/series', { method: 'POST', body: { title, description: desc, calendar_id: calendarId, color_token: colorTok || null, start_date: dateIso, local_time: startTime, duration_minutes: duration, timezone: state.timezone, recurrence: recObj } });
        } else {
          const payload = allDay
            ? { title, description: desc, calendar_id: calendarId, color_token: colorTok || null, temporal_kind: 'all_day', start_date: dateIso, end_date: addDays(dateIso, 1), timezone: state.timezone }
            : (() => {
                const sUtc = localToUtcIso(dateIso, startTime, state.timezone);
                const eUtc = new Date(Date.parse(sUtc) + duration * 60000).toISOString().replace('.000Z', 'Z');
                return { title, description: desc, calendar_id: calendarId, color_token: colorTok || null, temporal_kind: 'interval', start_local: sUtc, end_local: eUtc, timezone: state.timezone };
              })();
          await api('/api/timespace/events', { method: 'POST', body: payload });
        }
        toast(editRem ? 'Напоминание обновлено' : 'Сохранено в личном TimeSpace', 'success');
        dlg.close();
        await refreshAllData();
      } catch (err) { toast(err.message, 'error'); }
      finally { submitting = false; if (submitBtn) submitBtn.disabled = false; }
    };
    renderPers();
    dlg.showModal();
  }

  // Interactive Workload Intelligence Popover (Section 18)
  function openAnalyticsPopover(anchor) {
    const pop = document.getElementById('ttp-analytics-popover');
    const ls = filteredLessons();
    const active = ls.filter((l) => l.status !== 'cancelled');
    const conducted = active.filter((l) => l.status === 'completed');
    const planned = active.filter((l) => l.status === 'planned');
    const cancelled = ls.filter((l) => l.status === 'cancelled');

    // Compute unique occupied minutes by merging overlapping intervals!
    const intervals = active.map((l) => [Date.parse(l.start_iso), Date.parse(l.end_iso)]).sort((a, b) => a[0] - b[0]);
    let uniqueMs = 0, cur = null;
    for (const [s, e] of intervals) {
      if (!cur) cur = [s, e];
      else if (s <= cur[1]) cur[1] = Math.max(cur[1], e);
      else { uniqueMs += cur[1] - cur[0]; cur = [s, e]; }
    }
    if (cur) uniqueMs += cur[1] - cur[0];
    const totalHrs = active.reduce((s, l) => s + Number(l.duration_minutes || 60), 0) / 60;
    const availHrs = state.availability.reduce((s, a) => s + Math.max(0, minutesFromHm(a.end_time) - minutesFromHm(a.start_time)) / 60, 0);

    const renderTab = () => {
      let bodyHtml = '';
      if (state.analyticsTab === 'days') {
        const byWd = Array.from({ length: 7 }, () => 0);
        for (const l of active) byWd[weekdayIndex(l.start_date)] += Number(l.duration_minutes || 60) / 60;
        const max = Math.max(1, ...byWd);
        bodyHtml = RU_WD_SHORT.map((wd, i) => `
          <div class="ttp-bar-row" style="cursor:pointer" data-an-day="${i}" title="Открыть день">
            <strong>${wd}</strong><div class="ttp-bar-track"><div class="ttp-bar-fill" style="width:${(byWd[i] / max) * 100}%"></div></div><span style="text-align:right;font-family:var(--ttp-font-mono)">${byWd[i].toFixed(1).replace('.0', '')}ч</span>
          </div>
        `).join('');
      } else if (state.analyticsTab === 'students') {
        const map = new Map();
        for (const l of active) { const k = l.student_id; map.set(k, { id: k, name: l.student_name, mins: (map.get(k)?.mins || 0) + Number(l.duration_minutes || 60) }); }
        const rows = [...map.values()].sort((a, b) => b.mins - a.mins);
        const max = Math.max(1, rows[0]?.mins || 1);
        bodyHtml = rows.slice(0, 7).map((r) => `
          <div class="ttp-bar-row" style="grid-template-columns:120px 1fr 48px;cursor:pointer" data-an-st="${r.id}">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600">${esc(r.name)}</span>
            <div class="ttp-bar-track"><div class="ttp-bar-fill" style="width:${(r.mins / max) * 100}%"></div></div>
            <span style="text-align:right;font-family:var(--ttp-font-mono)">${(r.mins / 60).toFixed(1).replace('.0', '')}ч</span>
          </div>
        `).join('') || '<div style="font-size:12px;color:var(--ttp-muted)">Данных нет</div>';
      } else {
        const map = new Map();
        for (const l of active) { const k = l.subject || 'Другое'; map.set(k, (map.get(k) || 0) + Number(l.duration_minutes || 60)); }
        const rows = [...map.entries()].sort((a, b) => b[1] - a[1]);
        const max = Math.max(1, rows[0]?.[1] || 1);
        bodyHtml = rows.map(([subj, mins]) => `
          <div class="ttp-bar-row" style="grid-template-columns:140px 1fr 48px">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600">${esc(subj)}</span>
            <div class="ttp-bar-track"><div class="ttp-bar-fill" style="width:${(mins / max) * 100}%"></div></div>
            <span style="text-align:right;font-family:var(--ttp-font-mono)">${(mins / 60).toFixed(1).replace('.0', '')}ч</span>
          </div>
        `).join('');
      }

      pop.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:10px">
          <strong style="font-size:14px">Нагрузка и ритм</strong>
          <div class="ttp-segmented ttp-segmented--sm">
            <button type="button" data-an-tab="days" aria-pressed="${state.analyticsTab === 'days'}">Дни</button>
            <button type="button" data-an-tab="students" aria-pressed="${state.analyticsTab === 'students'}">Ученики</button>
            <button type="button" data-an-tab="subjects" aria-pressed="${state.analyticsTab === 'subjects'}">Предметы</button>
          </div>
        </div>
        <div class="ttp-stat-grid" style="grid-template-columns:repeat(4,1fr);margin-bottom:12px">
          <div class="ttp-stat-box"><div class="ttp-stat-val">${totalHrs.toFixed(1).replace('.0', '')}ч</div><div class="ttp-stat-lbl">Всего</div></div>
          <div class="ttp-stat-box"><div class="ttp-stat-val">${(uniqueMs / 3600000).toFixed(1).replace('.0', '')}ч</div><div class="ttp-stat-lbl">Уникально</div></div>
          <div class="ttp-stat-box"><div class="ttp-stat-val">${conducted.length}/${planned.length}</div><div class="ttp-stat-lbl">Пров./План</div></div>
          <div class="ttp-stat-box"><div class="ttp-stat-val">${availHrs ? `${availHrs.toFixed(0)}ч` : '—'}</div><div class="ttp-stat-lbl">График/нед</div></div>
        </div>
        ${state.dataTruncated ? '<div class="ttp-conflict-banner" style="margin-bottom:8px">Показатели по неполной выборке (превышен лимит страниц).</div>' : ''}
        <div style="display:flex;flex-direction:column;gap:7px">${bodyHtml}</div>
        ${cancelled.length ? `<div style="margin-top:8px;font-size:11.5px;color:var(--ttp-muted)">Отменено в периоде: ${cancelled.length}</div>` : ''}
      `;
      positionPopover(pop, anchor, 'auto');
      pop.querySelectorAll('[data-an-tab]').forEach((b) => b.addEventListener('click', () => { state.analyticsTab = b.dataset.anTab; renderTab(); }));
      pop.querySelectorAll('[data-an-day]').forEach((r) => r.addEventListener('click', () => { closePopover(pop, false); state.focusedDate = addDays(weekStartOf(state.focusedDate), Number(r.dataset.anDay)); setView('day'); }));
      pop.querySelectorAll('[data-an-st]').forEach((r) => r.addEventListener('click', () => { closePopover(pop, false); state.filters.studentId = Number(r.dataset.anSt); renderAll(); }));
    };
    renderTab();
  }

  function openSearchPopover(anchor) {
    const pop = document.getElementById('ttp-search-popover');
    const TOOLS = [
      { id: 'find', label: 'Найти свободное окно (Find a Time)', sub: 'Подбор слота для ученика', keywords: 'окно слот найти find time' },
      { id: 'series', label: 'Конструктор регулярных серий', sub: 'Регулярные уроки и пауза', keywords: 'серия регулярные расписание пауза' },
      { id: 'avail', label: 'Рабочий график и отпуск', sub: 'Часы работы и исключения', keywords: 'график часы работа отпуск выходной' },
      { id: 'plan', label: state.planningMode ? 'Выйти из перестройки (Planning Mode)' : 'Режим перестройки (Planning Mode)', sub: 'Черновик массового переноса', keywords: 'перестройка планирование черновик' },
      { id: 'analytics', label: 'Нагрузка и аналитика', sub: 'Часы по дням и предметам', keywords: 'аналитика нагрузка статистика часы' },
      { id: 'trash', label: 'Корзина личных объектов', sub: 'Удалённые события и задачи', keywords: 'корзина удалить восстановить' },
      { id: 'event', label: '+ Новое личное событие', sub: 'Личный календарь TimeSpace', keywords: 'личное событие перерыв' },
      { id: 'rem', label: '+ Новое напоминание', sub: 'Уведомление по времени', keywords: 'напоминание будильник' },
    ];
    pop.innerHTML = `<div class="ttp-input-box" style="margin-bottom:8px"><i class="ph ph-magnifying-glass"></i><input type="search" placeholder="Ученик, урок, инструмент, тема…" value="${esc(state.filters.search)}" data-pop-search></div><div data-pop-res style="display:flex;flex-direction:column;gap:4px;max-height:280px;overflow-y:auto"></div>`;
    positionPopover(pop, anchor, 'auto');
    const inp = pop.querySelector('[data-pop-search]');
    const run = () => {
      const q = inp.value.trim().toLowerCase();
      state.filters.search = inp.value.trim();
      const hits = [];
      for (const tl of TOOLS) if (!q || `${tl.label} ${tl.sub} ${tl.keywords}`.toLowerCase().includes(q)) hits.push({ kind: 'tool', id: tl.id, label: tl.label, sub: tl.sub });
      for (const s of state.students) if (!q || `${s.name} ${studentSubjectsOf(s).join(' ')}`.toLowerCase().includes(q)) hits.push({ kind: 'student', id: s.student_id, label: s.name, sub: studentSubjectsOf(s).join(' / ') || primarySubject(s) });
      for (const l of state.lessons) if (!q || `${l.student_name} ${l.topic || ''} ${l.subject}`.toLowerCase().includes(q)) hits.push({ kind: 'lesson', id: l.lesson_id, label: `${l.student_name} · ${l.start_date} ${l.start_time}`, sub: l.topic || l.subject });
      for (const t of state.tasks) if (!q || t.title.toLowerCase().includes(q)) hits.push({ kind: 'task', id: t.id, label: t.title, sub: t.planned_on || 'Без даты' });
      pop.querySelector('[data-pop-res]').innerHTML = hits.slice(0, 14).map((h) => `<button type="button" class="ttp-menu-item" data-hk="${h.kind}" data-hi="${esc(h.id)}"><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis">${h.kind === 'tool' ? '<i class="ph ph-wrench" style="color:var(--ttp-accent);margin-right:4px"></i>' : ''}${esc(h.label)}</span><small style="color:var(--ttp-muted)">${esc(h.sub)}</small></button>`).join('') || '<div style="padding:8px;font-size:12px;color:var(--ttp-muted)">Совпадений нет</div>';
      pop.querySelectorAll('[data-hk]').forEach((b) => b.addEventListener('click', () => {
        closePopover(pop, false);
        const hk = b.dataset.hk, hi = b.dataset.hi;
        if (hk === 'tool') {
          if (hi === 'find') openFindTimeStudio();
          else if (hi === 'series') openSeriesManager();
          else if (hi === 'avail') openAvailabilityStudio('visual');
          else if (hi === 'plan') { state.planningMode = !state.planningMode; renderAll(); }
          else if (hi === 'analytics') openAnalyticsPopover(anchor);
          else if (hi === 'trash') openTrashDialog();
          else if (hi === 'event') openPersonalComposer('event');
          else if (hi === 'rem') openPersonalComposer('reminder');
        } else if (hk === 'lesson') { selectBlockById(`lesson:${hi}`); state.inspectorOpen = true; renderInspector(); }
        else if (hk === 'student') { state.filters.studentId = Number(hi); renderAll(); }
        else { const t = state.tasks.find((x) => x.id === Number(hi)); if (t) { state.selectedItem = { kind: 'task', id: `task:${t.id}`, data: t }; state.inspectorOpen = true; renderInspector(); } }
      }));
    };
    inp.focus(); inp.addEventListener('input', run); run();
  }

  async function deleteReminderById(remId) {
    const rem = (state.remindersList || []).find((r) => String(r.id) === String(remId));
    try {
      await api(`/api/timespace/reminders/${remId}`, { method: 'DELETE', body: { revision: rem?.revision ?? 0 } });
      toast('Напоминание удалено', 'info');
      await refreshAllData();
      return true;
    } catch (err) {
      toast(err.message, 'error');
      return false;
    }
  }

  async function openNotificationsPopover(anchor) {
    const pop = document.getElementById('ttp-notif-popover');
    const mySeq = ++pendingOverlaySeq;
    const hasUnread = (state.notifications || []).some((n) => !n.is_read);
    if (hasUnread) {
      state.notifications.forEach((n) => { n.is_read = true; });
      const badgeEl = root.querySelector('[data-notif-badge]');
      if (badgeEl) { badgeEl.textContent = '0'; badgeEl.hidden = true; }
      api('/api/timespace/reminder-notifications/read-all', { method: 'POST', body: {} }).catch(() => {});
    }
    let qh = { quiet_hours_enabled: false, quiet_start: '22:00', quiet_end: '08:00', revision: 0 };
    if (state.remindersEnabled) {
      try { const p = await api('/api/timespace/reminder-preferences'); if (p.item) qh = p.item; } catch (_) {}
    }
    if (mySeq !== pendingOverlaySeq) return;
    pop.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
        <strong style="font-size:14px">Уведомления и напоминания</strong>
        <button type="button" class="ttp-btn ttp-btn--ghost ttp-btn--xs" data-nf-add>+ Новое</button>
      </div>
      ${state.loadErrors.notifications ? `<div class="ttp-conflict-banner ttp-conflict-banner--danger">${esc(state.loadErrors.notifications)}</div>` : ''}
      <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;color:var(--ttp-muted);margin-bottom:4px">Сработавшие уведомления (${state.notifications.length})</div>
      <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:10px;max-height:190px;overflow-y:auto;overscroll-behavior:contain">
        ${state.notifications.map((n) => `
          <div class="ttp-flow-item" style="cursor:default">
            <div style="min-width:0"><div style="font-weight:700;font-size:12.5px">${esc(n.title || 'Напоминание')}</div>${n.body ? `<div style="font-size:11px;color:var(--ttp-ink-secondary)">${esc(n.body)}</div>` : ''}<div style="font-size:10.5px;color:var(--ttp-muted)">${esc(n.created_at ? (tzParts(n.created_at, state.timezone)?.time || '') : '')}${n.is_read ? ' · прочитано' : ''}</div></div>
            <div style="display:flex;gap:4px;flex-shrink:0">
              ${n.delivery_id ? `<button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-nf-snooze="${esc(n.delivery_id)}">Отложить</button>` : ''}
              ${!n.is_read ? `<button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-nf-read="${n.id}">Ок</button>` : ''}
            </div>
          </div>
        `).join('') || `<div style="padding:8px;font-size:12px;color:var(--ttp-muted)">Входящих уведомлений нет</div>`}
      </div>
      ${state.remindersEnabled && (state.remindersList || []).length ? `
        <div style="border-top:1px solid var(--ttp-line-subtle);padding-top:8px;margin-bottom:8px">
          <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;color:var(--ttp-muted);margin-bottom:5px">Настроенные напоминания (${state.remindersList.length})</div>
          <div style="display:flex;flex-direction:column;gap:4px;max-height:150px;overflow-y:auto;overscroll-behavior:contain">
            ${state.remindersList.map((r) => `
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:12px">
                <div style="min-width:0;overflow:hidden"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.title || 'Напоминание')}</div><div style="font-size:10.5px;color:var(--ttp-muted)">${esc(formatReminderRuleSummary(r))}</div></div>
                <div style="display:flex;gap:3px;flex-shrink:0">
                  <button type="button" class="ttp-icon-mini" data-nf-rem-edit="${esc(r.id)}" title="Изменить напоминание"><i class="ph ph-pencil-simple"></i></button>
                  <button type="button" class="ttp-icon-mini" data-nf-rem-del="${esc(r.id)}" title="Удалить напоминание"><i class="ph ph-trash"></i></button>
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      ` : ''}
      ${state.remindersEnabled ? `
        <div style="border-top:1px solid var(--ttp-line-subtle);padding-top:8px;display:flex;flex-direction:column;gap:6px;font-size:12px">
          <label class="ttp-switch-row" style="width:100%;padding:0"><span>Тихие часы</span><input type="checkbox" class="ttp-switch" data-qh-toggle ${qh.quiet_hours_enabled ? 'checked' : ''}></label>
          <div style="display:flex;align-items:center;gap:6px">
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-qh-start>С ${esc(qh.quiet_start || '22:00')}</button>
            <span style="color:var(--ttp-muted)">—</span>
            <button type="button" class="ttp-btn ttp-btn--secondary ttp-btn--xs" data-qh-end>До ${esc(qh.quiet_end || '08:00')}</button>
          </div>
        </div>
      ` : ''}
    `;
    positionPopover(pop, anchor, 'auto');
    pop.querySelector('[data-nf-add]')?.addEventListener('click', () => { closePopover(pop, false); openPersonalComposer('reminder'); });
    pop.querySelectorAll('[data-nf-read]').forEach((b) => b.addEventListener('click', async () => { await api(`/api/timespace/reminder-notifications/${b.dataset.nfRead}/read`, { method: 'POST', body: {} }); await refreshAllData(); openNotificationsPopover(anchor); }));
    pop.querySelectorAll('[data-nf-snooze]').forEach((b) => b.addEventListener('click', (e) => {
      const delId = b.dataset.nfSnooze;
      openCustomSelect(e.currentTarget, [
        { value: '10', label: 'На 10 минут' },
        { value: '30', label: 'На 30 минут' },
        { value: '60', label: 'На 1 час' },
        { value: 'custom', label: 'Выбрать время…' },
      ], '10', async (choice) => {
        if (choice === 'custom') {
          openTimePicker(anchor, { value: tzParts(new Date(Date.now() + 15 * 60000), state.timezone)?.time || '12:00', title: 'Отложить до времени' }, async (hm) => {
            try {
              await api(`/api/timespace/reminder-deliveries/${delId}/snooze`, { method: 'POST', body: { local_date: state.todayIso, local_time: hm, timezone: state.timezone } });
              toast(`Отложено до ${hm}`, 'info');
              await refreshAllData(); openNotificationsPopover(anchor);
            } catch (err) { toast(err.message, 'error'); }
          });
          return;
        }
        try {
          await api(`/api/timespace/reminder-deliveries/${delId}/snooze`, { method: 'POST', body: { minutes: Number(choice) } });
          toast(`Отложено на ${choice} мин`, 'info');
          await refreshAllData(); openNotificationsPopover(anchor);
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
    pop.querySelectorAll('[data-nf-rem-edit]').forEach((b) => b.addEventListener('click', () => {
      const rem = (state.remindersList || []).find((x) => String(x.id) === String(b.dataset.nfRemEdit));
      if (rem) { closePopover(pop, false); openPersonalComposer('reminder', { reminder: rem }); }
    }));
    pop.querySelectorAll('[data-nf-rem-del]').forEach((b) => b.addEventListener('click', async () => {
      if (await deleteReminderById(b.dataset.nfRemDel)) openNotificationsPopover(anchor);
    }));
    const saveQh = async (enabled, qs, qe) => {
      const res = await api('/api/timespace/reminder-preferences', { method: 'PUT', body: { quiet_hours_enabled: enabled, quiet_start: qs, quiet_end: qe, timezone: state.timezone, revision: qh.revision ?? 0 } });
      if (res.item) qh = res.item;
    };
    pop.querySelector('[data-qh-toggle]')?.addEventListener('change', async (e) => {
      try {
        await saveQh(e.target.checked, qh.quiet_start || '22:00', qh.quiet_end || '08:00');
        toast(e.target.checked ? 'Тихие часы включены' : 'Тихие часы выключены', 'info');
      } catch (err) { toast(err.message, 'error'); e.target.checked = !e.target.checked; }
    });
    pop.querySelector('[data-qh-start]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: qh.quiet_start || '22:00', title: 'Начало тихих часов' }, async (hm) => {
      try { await saveQh(true, hm, qh.quiet_end || '08:00'); toast('Тихие часы сохранены', 'success'); openNotificationsPopover(anchor); } catch (err) { toast(err.message, 'error'); }
    }));
    pop.querySelector('[data-qh-end]')?.addEventListener('click', (e) => openTimePicker(e.currentTarget, { value: qh.quiet_end || '08:00', title: 'Конец тихих часов' }, async (hm) => {
      try { await saveQh(true, qh.quiet_start || '22:00', hm); toast('Тихие часы сохранены', 'success'); openNotificationsPopover(anchor); } catch (err) { toast(err.message, 'error'); }
    }));
  }

  async function openTrashDialog() {
    const dlg = root.querySelector('[data-series-dialog]');
    const body = dlg.querySelector('[data-series-body]');
    dlg.querySelector('.ttp-eyebrow').textContent = 'КОРЗИНА TIMESPACE';
    dlg.querySelector('#ttp-series-title').textContent = 'Удалённые личные объекты';
    const tabsEl = dlg.querySelector('[data-series-view-tabs]');
    if (tabsEl) tabsEl.hidden = true;
    const createBtn = dlg.querySelector('[data-action="create-series-from-mgr"]');
    if (createBtn) createBtn.hidden = true;
    dlg.showModal();
    try {
      const res = await api('/api/timespace/trash');
      const items = res.items || [];
      const archCals = state.archivedCalendars || [];
      const itemRows = items.map((it) => `<div class="ttp-flow-item"><div><strong>${esc(it.title || it.name)}</strong><div style="font-size:11px;color:var(--ttp-muted)">${esc(it.kind)}</div></div><button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-tr-res="${esc(it.kind)}:${it.id}">Восстановить</button></div>`).join('');
      const calRows = archCals.map((c) => `<div class="ttp-flow-item"><div><strong>${esc(c.name)}</strong><div style="font-size:11px;color:var(--ttp-muted)">Архивированный календарь</div></div><button type="button" class="ttp-btn ttp-btn--soft ttp-btn--xs" data-tr-cal-unarch="${c.id}">Восстановить</button></div>`).join('');
      body.innerHTML = (itemRows + calRows) || '<div style="padding:20px;text-align:center;color:var(--ttp-muted)">Корзина пуста</div>';
      body.querySelectorAll('[data-tr-res]').forEach((b) => b.addEventListener('click', async () => {
        const [k, id] = b.dataset.trRes.split(':');
        await api(`/api/timespace/${k}/${id}/restore`, { method: 'POST', body: {} });
        toast('Восстановлено', 'success');
        await refreshAllData(); openTrashDialog();
      }));
      body.querySelectorAll('[data-tr-cal-unarch]').forEach((b) => b.addEventListener('click', async () => {
        const cal = (state.archivedCalendars || []).find((x) => Number(x.id) === Number(b.dataset.trCalUnarch));
        if (!cal) return;
        await api(`/api/timespace/calendars/${cal.id}`, { method: 'PATCH', body: { revision: cal.revision, archived: false } });
        toast('Календарь восстановлен', 'success');
        await refreshAllData(); openTrashDialog();
      }));
    } catch (err) { body.innerHTML = `<div class="ttp-conflict-banner ttp-conflict-banner--danger">${esc(err.message)}</div>`; }
  }

  // =========================================================================
  // 12. HEADER CLOCK SYNC, BINDINGS & BOOTSTRAP
  // =========================================================================
  function openViewSettingsPopover(anchor) {
    const pop = document.getElementById('ttp-view-settings-popover');
    if (!pop) return;
    pop.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:12px">
        <div class="ttp-field">
          <label>Цвет карточек уроков</label>
          <div class="ttp-segmented ttp-segmented--compact" style="width:100%;display:grid;grid-template-columns:repeat(3,1fr)" data-color-mode-group>
            <button type="button" data-color-mode="status" aria-pressed="${state.colorMode === 'status'}">Статус</button>
            <button type="button" data-color-mode="student" aria-pressed="${state.colorMode === 'student'}">Ученик</button>
            <button type="button" data-color-mode="subject" aria-pressed="${state.colorMode === 'subject'}">Предмет</button>
          </div>
        </div>
        <div class="ttp-field">
          <label>Фон рабочего графика</label>
          <div class="ttp-segmented ttp-segmented--compact" style="width:100%;display:grid;grid-template-columns:1fr 1fr" data-avail-style-group>
            <button type="button" data-avail-style="quiet" aria-pressed="${state.availStyle === 'quiet'}">Деликатный</button>
            <button type="button" data-avail-style="off" aria-pressed="${state.availStyle === 'off'}">Чистый белый</button>
          </div>
        </div>
      </div>
    `;
    positionPopover(pop, anchor, 'auto');
    pop.querySelectorAll('[data-color-mode]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      state.colorMode = b.dataset.colorMode; safeStorageSet('ttp_color_mode', state.colorMode);
      pop.querySelectorAll('[data-color-mode]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.colorMode === state.colorMode)));
      renderView();
    }));
    pop.querySelectorAll('[data-avail-style]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      state.availStyle = b.dataset.availStyle; safeStorageSet('ttp_avail_style', state.availStyle);
      pop.querySelectorAll('[data-avail-style]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.availStyle === state.availStyle)));
      renderView();
    }));
  }

  function updateLiveClockUI() {
    const tz = (window.BooTimezone && window.BooTimezone.getViewerTz()) || state.timezone;
    state.timezone = tz;
    const nowP = tzParts(new Date(), tz);
    const barClk = root.querySelector('[data-bar-clock]');
    if (barClk && nowP) barClk.textContent = nowP.time;
    const barTz = root.querySelector('[data-bar-tz]');
    if (barTz) barTz.textContent = formatTzHuman(tz);
    root.querySelectorAll('.ttp-now-line').forEach((line) => {
      if (!nowP) return;
      const startHr = state.hoursRange === 'work' ? 8 : 0;
      const mins = nowP.hour * 60 + nowP.minute - startHr * 60;
      if (mins < 0 || mins > (state.hoursRange === 'work' ? 14 : 24) * 60) line.style.display = 'none';
      else { line.style.display = 'block'; line.style.top = `${(mins / 60) * state.zoomPx}px`; }
    });
    root.querySelectorAll('[data-now-axis-pill]').forEach((ap) => {
      if (!nowP) return;
      const startHr = state.hoursRange === 'work' ? 8 : 0;
      const mins = nowP.hour * 60 + nowP.minute - startHr * 60;
      if (mins < 0 || mins > (state.hoursRange === 'work' ? 14 : 24) * 60) ap.style.display = 'none';
      else { ap.style.display = 'block'; ap.style.top = `${(mins / 60) * state.zoomPx}px`; ap.textContent = nowP.time; }
    });
    const cd = root.querySelector('[data-focus-countdown]');
    if (cd && root._focusHero) cd.textContent = computeCountdownText(root._focusHero);
  }

  function updateHeaderPeriod() {
    const titleEl = root.querySelector('[data-period-title]');
    if (!titleEl) return;
    if (state.view === 'day' || state.view === 'focus') {
      const dt = parseIsoDate(state.focusedDate);
      titleEl.textContent = `${RU_WD_SHORT[weekdayIndex(state.focusedDate)]}, ${dt.getUTCDate()} ${RU_MONTHS_GEN[dt.getUTCMonth()]} ${dt.getUTCFullYear()}`;
    } else if (state.view === 'month') {
      const dt = parseIsoDate(state.focusedDate);
      titleEl.textContent = `${RU_MONTHS[dt.getUTCMonth()]} ${dt.getUTCFullYear()}`;
    } else {
      const ws = weekStartOf(state.focusedDate), we = addDays(ws, 6), d1 = parseIsoDate(ws), d2 = parseIsoDate(we);
      titleEl.textContent = d1.getUTCMonth() === d2.getUTCMonth() ? `${d1.getUTCDate()} — ${d2.getUTCDate()} ${RU_MONTHS_GEN[d2.getUTCMonth()]} ${d2.getUTCFullYear()}` : `${d1.getUTCDate()} ${RU_MONTHS_GEN[d1.getUTCMonth()]} — ${d2.getUTCDate()} ${RU_MONTHS_GEN[d2.getUTCMonth()]} ${d2.getUTCFullYear()}`;
    }
  }

  function updateCreatorLabel() {
    const lbl = root.querySelector('[data-creator-scope-label]');
    if (!lbl) return;
    if (state.creatorScope === 'mine') lbl.textContent = 'Мой контекст';
    else if (state.creatorScope === 'all') lbl.textContent = 'Все преподаватели';
    else if (state.creatorScope.startsWith('teacher:')) {
      const tid = Number(state.creatorScope.split(':')[1]);
      const tMeta = state.adminTeachers.find((t) => Number(t.id) === tid);
      const match = state.lessons.find((l) => Number(l.teacher_id) === tid && l.teacher_name);
      lbl.textContent = tMeta?.name || match?.teacher_name || `Преподаватель #${tid}`;
    } else {
      lbl.textContent = state.creatorScope;
    }
  }

  function syncUrlQuery(push = false) {
    try {
      const u = new URL(window.location.href);
      u.searchParams.set('view', state.view);
      u.searchParams.set('date', state.focusedDate);
      const nextUrl = u.pathname + u.search;
      if (nextUrl !== window.location.pathname + window.location.search) {
        if (push) window.history.pushState({ view: state.view, date: state.focusedDate }, '', nextUrl);
        else window.history.replaceState({ view: state.view, date: state.focusedDate }, '', nextUrl);
      }
    } catch (_) {}
  }

  function setView(v, opts = {}) {
    const prev = state.view;
    state.view = v;
    safeStorageSet(window.innerWidth <= 768 ? 'ttp_view_mobile' : 'ttp_view_desktop', v);
    if (!opts.skipHistory) syncUrlQuery(true);
    if ((v === 'month' && prev !== 'month') || (v === 'agenda' && prev !== 'agenda')) {
      refreshAllData();
      return;
    }
    renderAll();
  }

  function renderAll() {
    renderLoadAlert();
    renderSubbar();
    renderPlanningStrip();
    renderFindBanner();
    renderDock();
    renderView();
    renderInspector();
    const hoursLbl = root.querySelector('[data-hours-label]');
    if (hoursLbl) hoursLbl.textContent = state.hoursRange === 'work' ? '08:00–22:00' : '00:00–24:00 (Сутки)';
    root.querySelector('[data-action="toggle-hours-range"]')?.classList.toggle('is-active', state.hoursRange === 'full');
    const sliderEl = root.querySelector('[data-action="zoom-slider"]');
    if (sliderEl) sliderEl.value = String(state.zoomPx);
    const zoomLbl = root.querySelector('[data-zoom-label]');
    if (zoomLbl) zoomLbl.textContent = `${state.zoomPx}px`;
    const loadSum = root.querySelector('[data-bar-load-summary]');
    if (loadSum) {
      const act = filteredLessons().filter((l) => l.status !== 'cancelled');
      const hrs = (act.reduce((s, l) => s + Number(l.duration_minutes || 60), 0) / 60).toFixed(1).replace('.0', '');
      loadSum.textContent = `${hrs} ч · ${act.length} ур.`;
    }
    const badge = root.querySelector('[data-notif-badge]');
    if (badge) { const unread = state.notifications.filter((n) => !n.is_read).length; badge.textContent = String(unread); badge.hidden = unread === 0; }
  }

  // Dock Resizer
  const resizer = root.querySelector('[data-dock-resizer]');
  if (resizer) {
    resizer.addEventListener('pointerdown', (ev) => {
      const sx = ev.clientX, sw = state.dockWidth;
      const onMove = (mv) => { state.dockWidth = Math.max(230, Math.min(340, sw + (mv.clientX - sx))); root.style.setProperty('--ttp-dock-w', `${state.dockWidth}px`); };
      const onUp = () => { window.removeEventListener('pointermove', onMove); window.removeEventListener('pointerup', onUp); safeStorageSet('ttp_dock_w', String(state.dockWidth)); };
      window.addEventListener('pointermove', onMove); window.addEventListener('pointerup', onUp);
    });
  }

  // Bind controls
  root.querySelector('[data-action="retry-load"]')?.addEventListener('click', refreshAllData);
  root.querySelector('[data-action="toggle-dock"]')?.addEventListener('click', () => { state.dockOpen = !state.dockOpen; renderDock(); });
  root.querySelector('[data-dock-scrim]')?.addEventListener('click', () => { state.dockOpen = false; renderDock(); });
  root.querySelector('[data-action="toggle-inspector"]')?.addEventListener('click', () => { state.inspectorOpen = !state.inspectorOpen; if (state.inspectorOpen && window.innerWidth <= 1024) closeAllPopovers(); renderInspector(); });
  root.querySelector('[data-action="pin-inspector"]')?.addEventListener('click', () => { state.inspectorPinned = !state.inspectorPinned; safeStorageSet('ttp_inspector_pinned', state.inspectorPinned ? '1' : '0'); renderInspector(); });
  root.querySelector('[data-action="close-inspector"]')?.addEventListener('click', () => { state.inspectorOpen = false; state.selectedItem = null; renderInspector(); renderView(); });
  root.querySelector('[data-inspector-home]')?.addEventListener('click', () => { state.selectedItem = null; renderInspector(); renderView(); });
  root.querySelector('[data-inspector-scrim]')?.addEventListener('click', () => { state.inspectorOpen = false; state.selectedItem = null; renderInspector(); renderView(); });

  root.querySelector('[data-action="prev"]')?.addEventListener('click', () => {
    state.focusedDate = state.view === 'month'
      ? shiftMonthIso(state.focusedDate, -1)
      : addDays(state.focusedDate, state.view === 'day' || state.view === 'focus' ? -1 : -7);
    syncUrlQuery(true);
    updateHeaderPeriod();
    refreshAllData();
  });
  root.querySelector('[data-action="next"]')?.addEventListener('click', () => {
    state.focusedDate = state.view === 'month'
      ? shiftMonthIso(state.focusedDate, 1)
      : addDays(state.focusedDate, state.view === 'day' || state.view === 'focus' ? 1 : 7);
    syncUrlQuery(true);
    updateHeaderPeriod();
    refreshAllData();
  });
  root.querySelector('[data-action="today"]')?.addEventListener('click', () => { state.focusedDate = state.todayIso; state.scrollAnchor.policy = 'today'; syncUrlQuery(true); updateHeaderPeriod(); refreshAllData(); });
  root.querySelector('[data-action="date-picker"]')?.addEventListener('click', (e) => openDatePopover(e.currentTarget, state.focusedDate, (iso) => { state.focusedDate = iso; syncUrlQuery(true); refreshAllData(); }));

  root.querySelectorAll('[data-view]').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
  root.querySelectorAll('[data-dock-tab]').forEach((b) => b.addEventListener('click', () => {
    state.dockTab = b.dataset.dockTab;
    root.querySelectorAll('[data-dock-tab]').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.dockTab === state.dockTab)));
    root.querySelectorAll('[data-dock-pane]').forEach((p) => { p.hidden = p.dataset.dockPane !== state.dockTab; });
  }));

  root.querySelectorAll('[data-layer]').forEach((cb) => {
    if (cb.dataset.layer in state.layers) cb.checked = Boolean(state.layers[cb.dataset.layer]);
    cb.addEventListener('change', () => {
      state.layers[cb.dataset.layer] = cb.checked;
      safeStorageJsonSet('ttp_layers', state.layers);
      renderView();
    });
  });
  const cancelledToggle = root.querySelector('[data-toggle-cancelled]');
  if (cancelledToggle) {
    cancelledToggle.checked = Boolean(state.showCancelled);
    cancelledToggle.addEventListener('change', () => {
      state.showCancelled = cancelledToggle.checked;
      safeStorageSet('ttp_show_cancelled', String(state.showCancelled));
      renderAll();
    });
  }
  root.querySelectorAll('[data-color-mode]').forEach((b) => b.addEventListener('click', () => {
    state.colorMode = b.dataset.colorMode; safeStorageSet('ttp_color_mode', state.colorMode);
    root.querySelectorAll('[data-color-mode]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.colorMode === state.colorMode)));
    renderView();
  }));
  root.querySelector('[data-action="zoom-slider"]')?.addEventListener('input', (e) => {
    captureWorkspaceScroll();
    state.zoomPx = Number(e.target.value); safeStorageSet('ttp_zoom', String(state.zoomPx));
    root.querySelector('[data-zoom-label]').textContent = `${state.zoomPx}px`; renderView();
  });
  root.querySelector('[data-action="zoom-out"]')?.addEventListener('click', () => {
    captureWorkspaceScroll();
    state.zoomPx = Math.max(48, state.zoomPx - 4); safeStorageSet('ttp_zoom', String(state.zoomPx));
    renderAll();
  });
  root.querySelector('[data-action="zoom-in"]')?.addEventListener('click', () => {
    captureWorkspaceScroll();
    state.zoomPx = Math.min(88, state.zoomPx + 4); safeStorageSet('ttp_zoom', String(state.zoomPx));
    renderAll();
  });
  root.querySelector('[data-action="toggle-hours-range"]')?.addEventListener('click', () => {
    captureWorkspaceScroll();
    state.hoursRange = state.hoursRange === 'work' ? 'full' : 'work';
    safeStorageSet('ttp_hours_range_v2', state.hoursRange);
    renderAll();
  });
  root.querySelector('[data-action="view-settings"]')?.addEventListener('click', (e) => openViewSettingsPopover(e.currentTarget));
  root.querySelectorAll('[data-hours-range]').forEach((b) => b.addEventListener('click', () => {
    captureWorkspaceScroll();
    state.hoursRange = b.dataset.hoursRange; safeStorageSet('ttp_hours_range_v2', state.hoursRange);
    root.querySelectorAll('[data-hours-range]').forEach((x) => x.classList.toggle('is-active', x.dataset.hoursRange === state.hoursRange));
    renderView();
  }));

  root.querySelector('[data-student-search]')?.addEventListener('input', (e) => { state.studentSearch = e.target.value; renderDock(); });
  root.querySelector('[data-student-search-clear]')?.addEventListener('click', () => {
    state.studentSearch = '';
    const inp = root.querySelector('[data-student-search]');
    if (inp) { inp.value = ''; inp.focus(); }
    renderDock();
  });
  root.querySelectorAll('[data-st-chip]').forEach((b) => b.addEventListener('click', () => {
    state.studentChip = b.dataset.stChip;
    root.querySelectorAll('[data-st-chip]').forEach((x) => x.classList.toggle('is-active', x.dataset.stChip === state.studentChip));
    renderDock();
  }));
  root.querySelector('[data-action="clear-student-filter"]')?.addEventListener('click', () => { state.filters.studentId = null; state.filters.compareIds.clear(); renderAll(); });

  root.querySelector('[data-inbox-form]')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const inp = root.querySelector('[data-inbox-input]');
    const title = inp.value.trim(); if (!title) return; inp.value = '';
    // Defect 5.7 / Workflow 8: Inbox creates true unscheduled task (planned_on: null) when in Inbox tab!
    const plannedOn = state.inboxFilter === 'scheduled' ? state.focusedDate : null;
    try { await api('/api/timespace/tasks', { method: 'POST', body: { title, planned_on: plannedOn, timezone: state.timezone } }); await refreshAllData(); }
    catch (err) { toast(err.message, 'error'); }
  });
  root.querySelectorAll('[data-inbox-filter]').forEach((b) => b.addEventListener('click', () => {
    state.inboxFilter = b.dataset.inboxFilter;
    root.querySelectorAll('[data-inbox-filter]').forEach((x) => x.classList.toggle('is-active', x.dataset.inboxFilter === state.inboxFilter));
    renderDock();
  }));

  root.querySelector('[data-action="new-lesson"]')?.addEventListener('click', () => openLessonStudio({ student_id: state.filters.studentId }));
  root.querySelector('[data-action="new-calendar"]')?.addEventListener('click', () => openPersonalComposer('calendar'));
  root.querySelectorAll('[data-action="open-find-time"]').forEach((b) => b.addEventListener('click', () => openFindTimeStudio()));
  root.querySelector('[data-action="open-series-manager"]')?.addEventListener('click', openSeriesManager);
  root.querySelector('[data-action="open-availability"]')?.addEventListener('click', () => openAvailabilityStudio('visual'));
  root.querySelector('[data-action="create-series-from-mgr"]')?.addEventListener('click', () => { root.querySelector('[data-series-dialog]').close(); openLessonStudio({ mode: 'recurring' }); });
  root.querySelectorAll('[data-action="toggle-planning-mode"]').forEach((b) => b.addEventListener('click', () => {
    state.planningMode = !state.planningMode;
    if (state.planningMode && window.innerWidth <= 1460 && !state.inspectorPinned) state.inspectorOpen = false;
    renderAll();
  }));

  root.querySelector('[data-action="search-open"]')?.addEventListener('click', (e) => openSearchPopover(e.currentTarget));
  root.querySelector('[data-action="analytics-open"]')?.addEventListener('click', (e) => openAnalyticsPopover(e.currentTarget));
  root.querySelector('[data-action="notifications"]')?.addEventListener('click', (e) => openNotificationsPopover(e.currentTarget));

  root.querySelector('[data-action="create-menu"]')?.addEventListener('click', (e) => {
    const pop = document.getElementById('ttp-create-menu-popover');
    pop.innerHTML = `
      <button type="button" class="ttp-menu-item" data-cm="lesson"><i class="ph ph-graduation-cap"></i>Официальный урок</button>
      <button type="button" class="ttp-menu-item" data-cm="series"><i class="ph ph-arrows-clockwise"></i>Регулярная серия</button>
      <div class="ttp-menu-sep"></div>
      <button type="button" class="ttp-menu-item" data-cm="event"><i class="ph ph-calendar-plus"></i>Личное событие</button>
      <button type="button" class="ttp-menu-item" data-cm="task"><i class="ph ph-check-square"></i>Задача / Inbox</button>
      <button type="button" class="ttp-menu-item" data-cm="reminder"><i class="ph ph-bell-ringing"></i>Напоминание</button>
    `;
    positionPopover(pop, e.currentTarget, 'auto');
    pop.querySelectorAll('[data-cm]').forEach((b) => b.addEventListener('click', () => {
      closePopover(pop, false);
      const cm = b.dataset.cm;
      if (cm === 'lesson') openLessonStudio();
      else if (cm === 'series') openLessonStudio({ mode: 'recurring' });
      else openPersonalComposer(cm);
    }));
  });

  root.querySelector('[data-action="more-menu"]')?.addEventListener('click', (e) => {
    const pop = document.getElementById('ttp-more-popover');
    pop.innerHTML = `
      <button type="button" class="ttp-menu-item" data-mm="find"><i class="ph ph-sparkle"></i>Подбор окна (Find a Time)</button>
      <button type="button" class="ttp-menu-item" data-mm="series"><i class="ph ph-arrows-clockwise"></i>Конструктор серий</button>
      <button type="button" class="ttp-menu-item" data-mm="avail"><i class="ph ph-clock-afternoon"></i>Рабочие часы и отпуск</button>
      <button type="button" class="ttp-menu-item" data-mm="analytics"><i class="ph ph-chart-bar"></i>Нагрузка и аналитика</button>
      <button type="button" class="ttp-menu-item" data-mm="plan"><i class="ph ph-kanban"></i>${state.planningMode ? 'Выйти из перестройки' : 'Режим перестройки'}</button>
      <button type="button" class="ttp-menu-item" data-mm="trash"><i class="ph ph-trash"></i>Корзина личных объектов</button>
      <div class="ttp-menu-sep"></div>
      <a href="/schedule?tc=1" class="ttp-menu-item"><i class="ph ph-arrow-u-up-left"></i>Temporal Canvas (fallback)</a>
    `;
    const trig = e.currentTarget;
    positionPopover(pop, trig, 'auto');
    pop.querySelector('[data-mm="find"]').addEventListener('click', () => { closePopover(pop, false); openFindTimeStudio(); });
    pop.querySelector('[data-mm="series"]').addEventListener('click', () => { closePopover(pop, false); openSeriesManager(); });
    pop.querySelector('[data-mm="avail"]').addEventListener('click', () => { closePopover(pop, false); openAvailabilityStudio('visual'); });
    pop.querySelector('[data-mm="analytics"]').addEventListener('click', () => { closePopover(pop, false); openAnalyticsPopover(trig); });
    pop.querySelector('[data-mm="plan"]').addEventListener('click', () => { closePopover(pop, false); state.planningMode = !state.planningMode; renderAll(); });
    pop.querySelector('[data-mm="trash"]').addEventListener('click', () => { closePopover(pop, false); openTrashDialog(); });
  });

  root.querySelector('[data-action="creator-scope"]')?.addEventListener('click', (e) => {
    const pop = document.getElementById('ttp-creator-popover');
    const teacherMap = new Map();
    for (const t of state.adminTeachers) {
      if (t?.id && !t.is_self) teacherMap.set(Number(t.id), t.name || `Преподаватель #${t.id}`);
    }
    for (const l of state.lessons) {
      if (l.teacher_id && Number(l.teacher_id) !== state.userId && !teacherMap.has(Number(l.teacher_id))) {
        teacherMap.set(Number(l.teacher_id), l.teacher_name || `Преподаватель #${l.teacher_id}`);
      }
    }
    const teachers = [...teacherMap.entries()];
    pop.innerHTML = `
      <button type="button" class="ttp-menu-item ${state.creatorScope === 'mine' ? 'is-active' : ''}" data-cs="mine"><i class="ph ph-user"></i>Мой личный контекст</button>
      <button type="button" class="ttp-menu-item ${state.creatorScope === 'all' ? 'is-active' : ''}" data-cs="all"><i class="ph ph-users-three"></i>Все преподаватели (обзор)</button>
      ${teachers.length ? '<div class="ttp-menu-sep"></div>' : ''}
      ${teachers.map(([tid, tname]) => `<button type="button" class="ttp-menu-item ${state.creatorScope === `teacher:${tid}` ? 'is-active' : ''}" data-cs="teacher:${tid}"><i class="ph ph-chalkboard-teacher"></i>${esc(tname)}</button>`).join('')}
    `;
    positionPopover(pop, e.currentTarget, 'auto');
    pop.querySelectorAll('[data-cs]').forEach((b) => b.addEventListener('click', () => { closePopover(pop, false); setCreatorScope(b.dataset.cs); }));
  });

  function syncModalScrollLock() {
    const hasModal = Boolean(root.querySelector('dialog.ttp-dialog[open]'));
    document.documentElement.classList.toggle('ttp-modal-open', hasModal);
    document.body.classList.toggle('ttp-modal-open', hasModal);
  }

  function canScrollElementByWheel(el, deltaY) {
    if (!el || el.clientHeight <= 0 || el.scrollHeight <= el.clientHeight + 1) return false;
    const style = window.getComputedStyle(el);
    if (!/(auto|scroll|overlay)/.test(style.overflowY)) return false;
    if (deltaY > 0) return el.scrollTop + el.clientHeight < el.scrollHeight - 1;
    if (deltaY < 0) return el.scrollTop > 1;
    return true;
  }

  root.querySelectorAll('dialog.ttp-dialog').forEach((dlg) => {
    const dlgObs = new MutationObserver(syncModalScrollLock);
    dlgObs.observe(dlg, { attributes: true, attributeFilter: ['open'] });
    dlg.querySelector('[data-dialog-close]')?.addEventListener('click', () => { closeAllPopovers(); dlg.close(); });
    dlg.addEventListener('cancel', (e) => {
      if (hasOpenPopover() || performance.now() - lastPopoverEscAt < 120) {
        e.preventDefault();
        if (hasOpenPopover()) {
          lastPopoverEscAt = performance.now();
          closeTopmostPopover(true);
        }
      }
    });
    dlg.addEventListener('close', () => {
      for (let i = overlayStack.length - 1; i >= 0; i--) {
        const anchor = overlayStack[i].anchorEl;
        if (anchor && 'closest' in anchor && anchor.closest('dialog') === dlg) {
          closePopover(overlayStack[i].id, false);
        }
      }
      syncModalScrollLock();
    });
  });

  document.addEventListener('wheel', (e) => {
    const activeDlg = [...root.querySelectorAll('dialog.ttp-dialog[open]')].pop();
    if (!activeDlg) return;
    if (!activeDlg.contains(e.target)) {
      e.preventDefault();
      return;
    }
    let cur = e.target;
    while (cur && cur !== activeDlg.parentElement) {
      if (canScrollElementByWheel(cur, e.deltaY)) return;
      if (cur === activeDlg) break;
      cur = cur.parentElement;
    }
    e.preventDefault();
  }, { passive: false });

  document.addEventListener('click', (e) => {
    if (!e.target || !e.target.isConnected) return;
    if (performance.now() - lastOverlayOpenAt < 80) return;
    if (!hasOpenPopover()) return;
    if (e.target.closest('.ttp-popover')) return;
    const clickedOpenAnchor = overlayStack.some((o) => o.anchorEl && typeof o.anchorEl.contains === 'function' && o.anchorEl.contains(e.target));
    if (!clickedOpenAnchor) {
      closeAllPopovers(null, false);
    }
  });

  document.addEventListener('scroll', (e) => {
    if (!hasOpenPopover()) return;
    if (e.target && e.target.closest && e.target.closest('.ttp-popover')) return;
    schedulePopoverReposition();
  }, true);

  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return; // Never conflict with Ctrl+K / Cmd+K
    if (e.key === 'Escape') {
      const seqWas = pendingOverlaySeq;
      pendingOverlaySeq++;
      if (overlayStack.length) {
        e.preventDefault();
        e.stopPropagation();
        lastPopoverEscAt = performance.now();
        closeTopmostPopover(true);
      }
      void seqWas;
      return;
    }
    if (e.target.closest('input,textarea,[contenteditable]')) return;
    if (e.key === '/') { e.preventDefault(); openSearchPopover(root.querySelector('[data-action="search-open"]')); }
    else if (e.key.toLowerCase() === 't') { state.focusedDate = state.todayIso; state.scrollAnchor.policy = 'today'; refreshAllData(); }
    else if (e.key.toLowerCase() === 'p') { state.planningMode = !state.planningMode; renderAll(); }
    else if (e.key.toLowerCase() === 'i') { state.inspectorOpen = !state.inspectorOpen; renderInspector(); }
    else if (e.key === '[') { root.querySelector('[data-action="prev"]')?.click(); }
    else if (e.key === ']') { root.querySelector('[data-action="next"]')?.click(); }
    else if (['1', '2', '3', '4', '5'].includes(e.key)) { setView(['week', 'day', 'focus', 'month', 'agenda'][Number(e.key) - 1]); }
  }, true);

  window.addEventListener('resize', () => {
    if (window.innerWidth <= 1200 && state.dockOpen) state.dockOpen = false;
    if (window.innerWidth <= 1240 && state.inspectorOpen && !state.inspectorPinned && !state.selectedItem) state.inspectorOpen = false;
    renderDock();
    renderInspector();
    schedulePopoverReposition();
  });
  window.visualViewport?.addEventListener('resize', schedulePopoverReposition);
  window.visualViewport?.addEventListener('scroll', schedulePopoverReposition);

  // Expose pure calculation helpers safely for automated unit checks (5.1 - 5.4)
  window.__TTP_TEST_HOOKS__ = { shiftIsoInstant, localToUtcIso, tzParts };

  // Timezone Contract Listeners (Zero independent intervals!)
  window.addEventListener('boostudy:clock-tick', updateLiveClockUI);
  window.addEventListener('boostudy:timezone-changed', () => {
    state.timezone = (window.BooTimezone && window.BooTimezone.getViewerTz()) || state.timezone;
    refreshAllData();
  });

  window.addEventListener('popstate', () => {
    const p = new URLSearchParams(window.location.search);
    const pv = p.get('view'), pd = p.get('date');
    if (pv && validViews.has(pv)) state.view = pv;
    if (pd && /^\d{4}-\d{2}-\d{2}$/.test(pd)) state.focusedDate = pd;
    refreshAllData();
  });

  // BooStudy Live — мгновенные обновления расписания без перезагрузки страницы
  (function wireBooLiveTeacher() {
    let syncTimer = null;
    const pendingHighlight = new Map(); // lessonId -> 'enter' | 'pulse' | 'success'

    function isEditingLesson(lessonId) {
      if (!lessonId) return false;
      const sel = state.selectedItem;
      if (!sel) return false;
      const selLid = Number(sel.lesson_id || sel.source?.lesson_id || 0);
      if (selLid !== Number(lessonId)) return false;
      const insp = document.querySelector('#ttp-inspector, .ttp-inspector');
      if (!insp || !state.inspectorOpen) return false;
      const active = document.activeElement;
      return !!(active && insp.contains(active) && /INPUT|TEXTAREA|SELECT/.test(active.tagName));
    }

    function showConflictBanner(lessonId) {
      const insp = document.querySelector('#ttp-inspector, .ttp-inspector');
      if (!insp || insp.querySelector('.boo-live-conflict-banner')) return;
      const banner = document.createElement('div');
      banner.className = 'boo-live-conflict-banner';
      banner.innerHTML = '<span>Урок только что обновился</span><button type="button">Обновить</button>';
      banner.querySelector('button').addEventListener('click', () => {
        banner.remove();
        refreshAllData();
      });
      const host = insp.querySelector('.ttp-inspector-body') || insp;
      host.prepend(banner);
    }

    function applyHighlights() {
      if (!window.BooLive || !pendingHighlight.size) return;
      pendingHighlight.forEach((mode, lid) => {
        document.querySelectorAll(`.ttp-event[data-lesson-id="${lid}"]`).forEach((el) => {
          if (mode === 'enter') window.BooLive.enter(el);
          else if (mode === 'success') window.BooLive.pulse(el, 'success');
          else window.BooLive.pulse(el, 'accent');
        });
      });
      pendingHighlight.clear();
    }

    function scheduleLiveRefresh() {
      if (syncTimer) clearTimeout(syncTimer);
      syncTimer = setTimeout(async () => {
        syncTimer = null;
        const scroller = document.querySelector('.ttp-grid-scroll, .ttp-scroll, main');
        const prevScroll = scroller ? scroller.scrollTop : 0;
        await refreshAllData();
        if (scroller && prevScroll) scroller.scrollTop = prevScroll;
        requestAnimationFrame(applyHighlights);
      }, 110);
    }

    function attach() {
      if (!window.BooLive) return false;
      window.BooLive.on('schedule.*', (evt) => {
        const p = evt && evt.payload ? evt.payload : {};
        const lid = Number(p.lesson_id || (evt.entity && evt.entity.id) || 0);
        if (evt.type === 'schedule.lesson_deleted' && lid) {
          const cards = document.querySelectorAll(`.ttp-event[data-lesson-id="${lid}"]`);
          if (cards.length) {
            cards.forEach((el) => window.BooLive.exit(el, () => {}));
            setTimeout(() => scheduleLiveRefresh(), 240);
            return;
          }
        }
        if (lid && evt.type !== 'schedule.lesson_deleted' && !window.BooLive.isSelfEvent(evt) && isEditingLesson(lid)) {
          showConflictBanner(lid);
          return;
        }
        if (lid) {
          if (evt.type === 'schedule.lesson_created') pendingHighlight.set(lid, 'enter');
          else if (evt.type === 'schedule.lesson_status_changed' && p.status === 'completed') pendingHighlight.set(lid, 'success');
          else pendingHighlight.set(lid, 'pulse');
        }
        scheduleLiveRefresh();
      });
      window.BooLive.on('reconnect', () => {
        scheduleLiveRefresh();
      });
      return true;
    }

    if (!attach()) {
      document.addEventListener('DOMContentLoaded', attach, { once: true });
    }
  })();

  syncUrlQuery(false);
  updateLiveClockUI();
  renderAll();
  refreshAllData();
})();
