(function () {
  'use strict';

  const root = document.getElementById('student-timespace');
  if (!root) return;

  /* ------------------------------------------------------------------------
     1. CONFIGURATION, PALETTE, TIMEZONE & UTILITIES
     ------------------------------------------------------------------------ */
  const BooTz = window.BooTimezone || null;
  const urlParams = new URLSearchParams(window.location.search);
  const explicitZoneOverride = urlParams.get('timezone') ? root.dataset.timezone : '';
  const remindersEnabled = root.dataset.reminders !== 'false';
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = csrfMeta ? csrfMeta.getAttribute('content') || '' : '';

  const MONTHS_RU = [
    'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
    'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'
  ];
  const MONTHS_GEN = [
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
  ];
  const WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const WEEKDAYS_LONG = [
    'воскресенье', 'понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота'
  ];

  const COLORS = {
    violet: { label: 'Фиолетовый', accent: '#6b5ae0', bg: '#f4f2ff', border: '#d9d4fb', ink: '#342989' },
    cobalt: { label: 'Кобальт', accent: '#3b6ce8', bg: '#eff4ff', border: '#c9dafd', ink: '#1d4199' },
    blue: { label: 'Синий', accent: '#3b6ce8', bg: '#eff4ff', border: '#c9dafd', ink: '#1d4199' },
    teal: { label: 'Бирюзовый', accent: '#129a83', bg: '#ebfbf7', border: '#b8eae0', ink: '#0e5c4e' },
    emerald: { label: 'Изумрудный', accent: '#189668', bg: '#ecfbf4', border: '#b7e9d1', ink: '#105a3e' },
    mint: { label: 'Мятный', accent: '#279b58', bg: '#eefbf3', border: '#bfead0', ink: '#165d33' },
    amber: { label: 'Янтарный', accent: '#d88116', bg: '#fff6ea', border: '#f7dab0', ink: '#7c4605' },
    rose: { label: 'Розовый', accent: '#d4486d', bg: '#fff1f5', border: '#f6c8d5', ink: '#7f213b' },
    plum: { label: 'Сливовый', accent: '#9d4edd', bg: '#f9f2ff', border: '#e4ccf9', ink: '#592089' },
    slate: { label: 'Графит', accent: '#5c677d', bg: '#f2f4f8', border: '#d5dce7', ink: '#333b4b' }
  };

  const PICKER_SWATCH_KEYS = ['violet', 'cobalt', 'teal', 'mint', 'amber', 'rose', 'plum', 'slate'];

  const CATEGORIES = {
    official_lesson: {
      label: 'Урок BooStudy',
      badgeClass: 'ts4-badge--lesson',
      icon: 'ph-chalkboard-teacher',
      accent: '#5e4ede',
      bg: '#f3f1ff',
      border: '#d8d3fb',
      ink: '#342989'
    },
    study_session: {
      label: 'Подготовка',
      badgeClass: 'ts4-badge--study',
      icon: 'ph-book-open-text',
      accent: '#189668',
      bg: '#ecfbf4',
      border: '#b7e9d1',
      ink: '#105a3e'
    },
    planned_task_block: {
      label: 'План задачи',
      badgeClass: 'ts4-badge--task',
      icon: 'ph-check-square',
      accent: '#668e23',
      bg: '#f4faeb',
      border: '#cfe4af',
      ink: '#3c5910'
    },
    homework_deadline: {
      label: 'Дедлайн ДЗ',
      badgeClass: 'ts4-badge--deadline',
      icon: 'ph-flag',
      accent: '#cf7911',
      bg: '#fff6e9',
      border: '#f8d8a6',
      ink: '#7d4404'
    },
    personal_reminder: {
      label: 'Напоминание',
      badgeClass: 'ts4-badge--reminder',
      icon: 'ph-bell-ringing',
      accent: '#d0456c',
      bg: '#fff0f4',
      border: '#f7c6d4',
      ink: '#7d1d39'
    },
    personal_event: {
      label: 'Личное событие',
      badgeClass: 'ts4-badge--neutral',
      icon: 'ph-calendar-check',
      accent: '#6354dd',
      bg: '#f4f2ff',
      border: '#d9d4fb',
      ink: '#342989'
    },
    personal_task: {
      label: 'Задача',
      badgeClass: 'ts4-badge--task',
      icon: 'ph-check-circle',
      accent: '#668e23',
      bg: '#f4faeb',
      border: '#cfe4af',
      ink: '#3c5910'
    }
  };

  const ZONE_LABELS = {
    'Europe/Moscow': 'Москва (МСК)',
    'Europe/Kaliningrad': 'Калининград',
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
    'UTC': 'UTC'
  };

  const LAYERS = [
    { key: 'official_lesson', label: 'Уроки BooStudy', dot: '#5e4ede' },
    { key: 'homework_deadline', label: 'Дедлайны ДЗ', dot: '#cf7911' },
    { key: 'study_session', label: 'Блоки подготовки', dot: '#189668' },
    { key: 'planned_task_block', label: 'Запланированные дела', dot: '#668e23' },
    { key: 'personal_event', label: 'Личные события', dot: '#3b6ce8' },
    { key: 'personal_reminder', label: 'Напоминания', dot: '#d0456c' }
  ];

  const $ = (sel, scope) => (scope || root).querySelector(sel);
  const $$ = (sel, scope) => Array.from((scope || root).querySelectorAll(sel));

  function esc(val) {
    return String(val == null ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function uuidKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return window.crypto.randomUUID();
    }
    return `ts4-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  }

  function viewerZone() {
    if (explicitZoneOverride) return explicitZoneOverride;
    if (BooTz && typeof BooTz.getViewerTz === 'function') {
      return BooTz.getViewerTz() || root.dataset.timezone || 'Europe/Moscow';
    }
    return root.dataset.timezone || 'Europe/Moscow';
  }

  function nowPartsInZone(nowDate) {
    const d = nowDate || new Date();
    const z = viewerZone();
    if (BooTz && typeof BooTz.getPartsInTz === 'function') {
      const p = BooTz.getPartsInTz(d, z);
      const iso = `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`;
      return {
        dateIso: iso,
        hour: p.hour,
        minute: p.minute,
        minutesOfDay: p.hour * 60 + p.minute,
        timeText: `${String(p.hour).padStart(2, '0')}:${String(p.minute).padStart(2, '0')}`,
        now: d
      };
    }
    const fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: z,
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    });
    const parts = Object.fromEntries(fmt.formatToParts(d).map(x => [x.type, x.value]));
    const hour = Number(parts.hour || 0);
    const minute = Number(parts.minute || 0);
    return {
      dateIso: `${parts.year}-${parts.month}-${parts.day}`,
      hour,
      minute,
      minutesOfDay: hour * 60 + minute,
      timeText: `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`,
      now: d
    };
  }

  function parseIsoDate(iso) {
    const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
    return new Date(Date.UTC(y || 2026, (m || 1) - 1, d || 1, 12, 0, 0));
  }

  function toIsoDate(d) {
    const y = d.getUTCFullYear();
    const m = String(d.getUTCMonth() + 1).padStart(2, '0');
    const day = String(d.getUTCDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function addDays(iso, delta) {
    const d = parseIsoDate(iso);
    d.setUTCDate(d.getUTCDate() + delta);
    return toIsoDate(d);
  }

  function weekdayMon0(iso) {
    const d = parseIsoDate(iso);
    return (d.getUTCDay() + 6) % 7;
  }

  function startOfWeek(iso) {
    return addDays(iso, -weekdayMon0(iso));
  }

  function startOfMonth(iso) {
    const [y, m] = iso.split('-').map(Number);
    return `${y}-${String(m).padStart(2, '0')}-01`;
  }

  function endOfMonth(iso) {
    const [y, m] = iso.split('-').map(Number);
    const d = new Date(Date.UTC(y, m, 0, 12, 0, 0));
    return toIsoDate(d);
  }

  function capitalizeFirst(str) {
    const s = String(str || '');
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
  }

  function pluralRu(n, forms) {
    const abs = Math.abs(Number(n) || 0) % 100;
    const n1 = abs % 10;
    if (abs > 10 && abs < 20) return forms[2];
    if (n1 > 1 && n1 < 5) return forms[1];
    if (n1 === 1) return forms[0];
    return forms[2];
  }

  function formatDateHuman(iso, withWeekday) {
    if (!iso) return '';
    const d = parseIsoDate(iso);
    const day = d.getUTCDate();
    const month = MONTHS_GEN[d.getUTCMonth()];
    if (!withWeekday) return `${day} ${month}`;
    const wd = WEEKDAYS_LONG[d.getUTCDay()];
    return capitalizeFirst(`${wd}, ${day} ${month}`);
  }

  function formatTimeFromMins(mins) {
    const clamped = Math.max(0, Math.min(23 * 60 + 59, Math.round(mins)));
    const h = Math.floor(clamped / 60);
    const m = clamped % 60;
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  }

  function parseTimeToMins(str) {
    const s = String(str || '').trim().replace(/[.\s,;/-]+/g, ':');
    let hh = NaN, mm = NaN;
    if (/^\d{3,4}$/.test(s)) {
      const padded = s.padStart(4, '0');
      hh = Number(padded.slice(0, 2));
      mm = Number(padded.slice(2, 4));
    } else {
      const m = /^(\d{1,2}):(\d{1,2})$/.exec(s);
      if (m) {
        hh = Number(m[1]);
        mm = Number(m[2]);
      } else if (/^\d{1,2}$/.test(s)) {
        hh = Number(s);
        mm = 0;
      }
    }
    if (!Number.isInteger(hh) || !Number.isInteger(mm) || hh < 0 || hh > 23 || mm < 0 || mm > 59) return null;
    return hh * 60 + mm;
  }

  function formatDurationShort(minutes) {
    const m = Math.max(0, Math.round(minutes));
    if (m < 60) return `${m} мин`;
    const h = Math.floor(m / 60);
    const rem = m % 60;
    return rem ? `${h} ч ${rem} м` : `${h} ч`;
  }

  function itemLocalParts(isoUtc) {
    if (!isoUtc) return null;
    const d = new Date(isoUtc);
    if (Number.isNaN(d.getTime())) return null;
    const z = viewerZone();
    if (BooTz && typeof BooTz.getPartsInTz === 'function') {
      const p = BooTz.getPartsInTz(d, z);
      const dateIso = `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`;
      const timeText = `${String(p.hour).padStart(2, '0')}:${String(p.minute).padStart(2, '0')}`;
      return { dateIso, hour: p.hour, minute: p.minute, mins: p.hour * 60 + p.minute, timeText, date: d };
    }
    const fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: z,
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    });
    const parts = Object.fromEntries(fmt.formatToParts(d).map(x => [x.type, x.value]));
    const hour = Number(parts.hour || 0);
    const minute = Number(parts.minute || 0);
    return {
      dateIso: `${parts.year}-${parts.month}-${parts.day}`,
      hour,
      minute,
      mins: hour * 60 + minute,
      timeText: `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`,
      date: d
    };
  }

  function itemKindKey(item) {
    if (item.kind === 'personal_event' && item.temporal_kind === 'instant' && (item.color_token === 'rose' || item.source?.is_reminder)) {
      return 'personal_reminder';
    }
    return item.kind || 'personal_event';
  }

  function itemColors(item) {
    const kindKey = itemKindKey(item);
    if (kindKey === 'personal_event' || kindKey === 'series_occurrence') {
      const token = item.color_token || calendarById(item.calendar_id || item.source?.calendar_id)?.color_token || 'violet';
      return COLORS[token] || COLORS.violet;
    }
    const cat = CATEGORIES[kindKey];
    if (item.color_token && COLORS[item.color_token] && kindKey !== 'official_lesson') {
      return COLORS[item.color_token];
    }
    return cat || COLORS.violet;
  }

  function itemBadgeMeta(item) {
    const key = itemKindKey(item);
    return CATEGORIES[key] || CATEGORIES.personal_event;
  }

  const ACCOUNT_NS = String(root.dataset.userId || root.dataset.studentId || 'student');
  const memStorage = Object.create(null);
  function safeStorageGet(k, fallback = null) {
    const key = `${k}::u${ACCOUNT_NS}`;
    try { return window.localStorage.getItem(key) ?? fallback; }
    catch (_) { return Object.prototype.hasOwnProperty.call(memStorage, key) ? memStorage[key] : fallback; }
  }
  function safeStorageSet(k, v) {
    const key = `${k}::u${ACCOUNT_NS}`;
    const str = String(v);
    memStorage[key] = str;
    try { window.localStorage.setItem(key, str); return true; }
    catch (_) { return false; }
  }

  function initialViewForViewport() {
    const q = urlParams.get('view');
    if (q && ['day', 'week', 'month', 'agenda'].includes(q)) return q;
    const isMob = window.innerWidth <= 768;
    const saved = safeStorageGet(isMob ? 'ts4_view_mobile' : 'ts4_view_desktop', null);
    if (saved && ['day', 'week', 'month', 'agenda'].includes(saved)) return saved;
    return isMob ? 'day' : 'week';
  }

  function renderEmptySvg(kind) {
    if (kind === 'inbox') {
      return `<svg class="ts4-empty-art" viewBox="0 0 72 56" fill="none" aria-hidden="true">
        <rect x="10" y="10" width="52" height="38" rx="10" fill="#EEECFD" stroke="#CFC8FA" stroke-width="1.5"/>
        <rect x="18" y="21" width="22" height="6" rx="3" fill="#6354DD" opacity="0.85"/>
        <rect x="18" y="31" width="36" height="5" rx="2.5" fill="#C9C2F7"/>
        <circle cx="52" cy="18" r="8" fill="#169464"/>
        <path d="M48.8 18.2L51 20.4L55.3 15.9" stroke="#fff" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>`;
    }
    if (kind === 'notif') {
      return `<svg class="ts4-empty-art" viewBox="0 0 72 56" fill="none" aria-hidden="true">
        <circle cx="36" cy="28" r="21" fill="#F1F3F9" stroke="#DCE1EE" stroke-width="1.5"/>
        <path d="M36 16c-5 0-8.5 3.6-8.5 8.5v4.3l-2.1 3.2c-.4.6 0 1.4.8 1.4h19.6c.8 0 1.2-.8.8-1.4l-2.1-3.2v-4.3c0-4.9-3.5-8.5-8.5-8.5Z" fill="#6354DD" opacity="0.85"/>
        <path d="M33 36.2a3 3 0 0 0 6 0" stroke="#43475E" stroke-width="1.8" stroke-linecap="round"/>
      </svg>`;
    }
    if (kind === 'search') {
      return `<svg class="ts4-empty-art" viewBox="0 0 72 56" fill="none" aria-hidden="true">
        <circle cx="32" cy="25" r="14" fill="#F4F2FF" stroke="#CFC8FA" stroke-width="1.6"/>
        <path d="M42.5 35.5L53 46" stroke="#6354DD" stroke-width="3" stroke-linecap="round"/>
        <path d="M27 25h10" stroke="#989EB5" stroke-width="2" stroke-linecap="round"/>
      </svg>`;
    }
    return `<svg class="ts4-empty-art" viewBox="0 0 72 56" fill="none" aria-hidden="true">
      <rect x="11" y="10" width="50" height="38" rx="10" fill="#F4F2FF" stroke="#CFC8FA" stroke-width="1.5"/>
      <path d="M11 20h50" stroke="#CFC8FA" stroke-width="1.5"/>
      <rect x="20" y="7" width="4" height="7" rx="2" fill="#6354DD"/>
      <rect x="48" y="7" width="4" height="7" rx="2" fill="#6354DD"/>
      <rect x="20" y="27" width="16" height="5" rx="2.5" fill="#6354DD" opacity="0.75"/>
      <rect x="20" y="36" width="28" height="4.5" rx="2.25" fill="#D5CEF8"/>
    </svg>`;
  }

  /* ------------------------------------------------------------------------
     2. STATE & SERVER SYNCHRONIZATION
     ------------------------------------------------------------------------ */
  const nowInitial = nowPartsInZone();
  const state = {
    view: initialViewForViewport(),
    today: nowInitial.dateIso || root.dataset.today || '2026-11-26',
    focusedDate: root.dataset.focusedDate || nowInitial.dateIso || '2026-11-26',
    miniMonth: startOfMonth(root.dataset.focusedDate || nowInitial.dateIso || '2026-11-26'),
    hourHeight: 64,
    startHour: 0,
    endHour: 24,
    dockTab: 'calendars',
    inboxFilter: 'active',
    lensOpen: false,
    dimPast: false,
    hiddenLayers: new Set(),
    calendars: [],
    items: [],
    tasks: [],
    notifications: [],
    remindersList: [],
    trashItems: [],
    rangeStart: '',
    rangeEnd: '',
    capped: false,
    loadError: '',
    initialScrolled: false,
    scrollAnchor: {
      initialized: false,
      policy: 'preserve',
      topMinute: null,
      scrollPx: null,
      startHour: null,
      hourHeight: null,
      dockPanels: {},
      windowY: 0,
      viewContentTop: 0
    },
    undoStack: [],
    searchExtended: false,
    searchExtraItems: [],
    qcDraft: null,
    activePopoverTrigger: null
  };

  function calendarById(id) {
    return state.calendars.find(c => String(c.id) === String(id));
  }

  function defaultCalendarId() {
    const vis = state.calendars.find(c => !c.archived && c.is_default) || state.calendars.find(c => !c.archived && c.is_visible) || state.calendars[0];
    return vis ? vis.id : null;
  }

  async function api(path, options) {
    const opts = Object.assign({ credentials: 'same-origin', headers: {} }, options || {});
    const headers = Object.assign({}, opts.headers);
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    if (csrfToken && opts.method && opts.method.toUpperCase() !== 'GET') {
      headers['X-CSRFToken'] = csrfToken;
    }
    opts.headers = headers;
    const res = await fetch(path, opts);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = {};
    }
    if (!res.ok) {
      const msg = data.error || data.message || `Ошибка сервера (${res.status})`;
      const err = new Error(msg);
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  /* ------------------------------------------------------------------------
     3. TOASTS WITH DEDUPE & WORKING UNDO
     ------------------------------------------------------------------------ */
  const toastStack = $('[data-toasts]');
  function showToast(message, opts) {
    const o = opts || {};
    const type = o.type || 'info';
    const existing = $$('.ts4-toast', toastStack).find(el => el.dataset.msg === message);
    if (existing) existing.remove();
    const visible = $$('.ts4-toast', toastStack);
    if (visible.length >= 3) visible[0].remove();

    const el = document.createElement('div');
    el.className = `ts4-toast is-${type}`;
    el.dataset.msg = message;
    const span = document.createElement('span');
    span.textContent = message;
    el.appendChild(span);

    const actions = document.createElement('div');
    actions.className = 'ts4-toast-actions';
    if (typeof o.onUndo === 'function') {
      const undoBtn = document.createElement('button');
      undoBtn.type = 'button';
      undoBtn.className = 'ts4-toast-undo';
      undoBtn.textContent = o.undoLabel || 'Отменить';
      undoBtn.addEventListener('click', async () => {
        undoBtn.disabled = true;
        try {
          await o.onUndo();
          el.remove();
        } catch (err) {
          showToast(err.message || 'Не удалось отменить действие', { type: 'error' });
          el.remove();
        }
      });
      actions.appendChild(undoBtn);
    }
    const removeToastEl = () => {
      el.remove();
      if (toastStack && !toastStack.children.length) {
        try { if (toastStack.matches(':popover-open')) toastStack.hidePopover(); } catch (_) {}
      }
    };
    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost';
    closeBtn.style.color = '#ffffff';
    closeBtn.innerHTML = '<i class="ph ph-x"></i>';
    closeBtn.setAttribute('aria-label', 'Закрыть уведомление');
    closeBtn.addEventListener('click', removeToastEl);
    actions.appendChild(closeBtn);
    el.appendChild(actions);

    toastStack.appendChild(el);
    try {
      if (toastStack.hasAttribute('popover')) {
        if (toastStack.matches(':popover-open')) toastStack.hidePopover();
        toastStack.showPopover();
      }
    } catch (_) {}
    let timer = window.setTimeout(removeToastEl, o.duration || (o.onUndo ? 7500 : 4200));
    el.addEventListener('mouseenter', () => window.clearTimeout(timer));
    el.addEventListener('mouseleave', () => {
      timer = window.setTimeout(removeToastEl, 2600);
    });
  }

  /* ------------------------------------------------------------------------
     4. TOP-LAYER STACKED OVERLAY CONTROLLER (Popover API + Collision + Clip)
     ------------------------------------------------------------------------ */
  const openOverlays = [];
  let repositionRaf = 0;
  let lastOverlayOpenAt = 0;
  let lastPopoverEscAt = 0;

  function isMobileSheetViewport() {
    return window.innerWidth <= 640;
  }

  function getParentPopover(el) {
    return el && typeof el.closest === 'function' ? el.closest('.ts4-popover') : null;
  }

  function applyPopoverPosition(popEl, anchorEl, opts) {
    if (!popEl) return false;
    if (isMobileSheetViewport() && popEl.classList.contains('is-sheet-mobile')) {
      popEl.style.left = '';
      popEl.style.top = '';
      popEl.style.width = '';
      popEl.style.maxHeight = '';
      return true;
    }
    const o = opts || {};
    const gap = o.offset != null ? o.offset : 6;
    const vv = window.visualViewport;
    const vw = vv ? vv.width : window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const margin = 10;

    let rect;
    if (anchorEl && typeof anchorEl.getBoundingClientRect === 'function') {
      rect = anchorEl.getBoundingClientRect();
      if ('nodeType' in anchorEl && (!anchorEl.isConnected || (rect.width === 0 && rect.height === 0))) {
        return false;
      }
      if (rect.bottom < -24 || rect.top > vh + 24 || rect.right < -24 || rect.left > vw + 24) {
        return false;
      }
      const clipRoot = typeof anchorEl.closest === 'function'
        ? anchorEl.closest('[data-week-scroll], .ts4-day-timeline-wrap, .ts4-dock-panel, .ts4-dialog-body')
        : null;
      if (clipRoot) {
        const cr = clipRoot.getBoundingClientRect();
        if (rect.bottom < cr.top - 4 || rect.top > cr.bottom + 4) return false;
      }
    } else if (o.point) {
      rect = { left: o.point.x, right: o.point.x, top: o.point.y, bottom: o.point.y, width: 0, height: 0 };
    } else {
      rect = { left: vw / 2 - 180, right: vw / 2 + 180, top: 88, bottom: 88, width: 360, height: 0 };
    }

    popEl.style.maxHeight = '';
    if (o.matchWidth && rect.width > 120) {
      popEl.style.width = `${Math.min(vw - margin * 2, Math.round(rect.width))}px`;
    } else {
      popEl.style.width = '';
    }

    const popRect = popEl.getBoundingClientRect();
    const pw = Math.min(vw - margin * 2, popRect.width || 320);
    const naturalPh = popRect.height || 260;

    let left;
    if (o.placement === 'right-start') {
      left = rect.right + gap;
      if (left + pw + margin > vw) left = rect.left - pw - gap;
    } else if (o.placement === 'bottom-end') {
      left = rect.right - pw;
    } else if (o.placement === 'auto') {
      left = (rect.left + pw <= vw - margin) ? rect.left : (rect.right - pw >= margin ? rect.right - pw : rect.left);
    } else {
      left = rect.left;
    }
    left = Math.max(margin, Math.min(vw - pw - margin, left));

    let top;
    if (o.placement === 'right-start') {
      const maxRightH = Math.max(140, vh - margin * 2);
      if (naturalPh > maxRightH) popEl.style.maxHeight = `${Math.floor(maxRightH)}px`;
      const rPh = Math.min(naturalPh, maxRightH);
      top = Math.max(margin, Math.min(vh - rPh - margin, rect.top));
    } else {
      const belowSpace = Math.max(110, vh - rect.bottom - gap - margin);
      const aboveSpace = Math.max(110, rect.top - gap - margin);
      const placeBelow = belowSpace >= naturalPh || belowSpace >= aboveSpace;
      const maxH = Math.max(130, Math.min(vh - margin * 2, placeBelow ? belowSpace : aboveSpace));
      if (naturalPh > maxH) popEl.style.maxHeight = `${Math.floor(maxH)}px`;
      const rPh = Math.min(naturalPh, maxH);
      top = placeBelow ? rect.bottom + gap : Math.max(margin, rect.top - rPh - gap);
      if (top + rPh + margin > vh) {
        top = Math.max(margin, vh - rPh - margin);
      }
      if (top < margin) top = margin;
    }

    popEl.style.position = 'fixed';
    popEl.style.inset = 'auto';
    popEl.style.left = `${Math.round(left)}px`;
    popEl.style.top = `${Math.round(top)}px`;
    return true;
  }

  function positionPopover(popEl, anchorEl, opts) {
    return applyPopoverPosition(popEl, anchorEl, opts);
  }

  const popoverHomeParent = new WeakMap();

  function hidePopoverDom(popEl) {
    if (!popEl) return;
    if (typeof popEl.hidePopover === 'function') {
      try {
        if (popEl.matches(':popover-open')) popEl.hidePopover();
      } catch (_) { /* noop */ }
    }
    popEl.style.maxHeight = '';
    popEl.style.left = '';
    popEl.style.top = '';
    const homeParent = popoverHomeParent.get(popEl);
    if (homeParent && popEl.parentElement !== homeParent) {
      homeParent.appendChild(popEl);
    }
  }

  function closePopover(popEl, restoreFocus = false) {
    if (!popEl) return;
    const children = openOverlays.filter(o => o.parentPopEl === popEl).map(o => o.popEl);
    children.forEach(c => closePopover(c, false));

    const idx = openOverlays.findIndex(o => o.popEl === popEl);
    hidePopoverDom(popEl);
    if (idx >= 0) {
      const [entry] = openOverlays.splice(idx, 1);
      if (entry.anchorEl && entry.anchorEl.setAttribute) {
        entry.anchorEl.setAttribute('aria-expanded', 'false');
      }
      if (restoreFocus && entry.openerEl && entry.openerEl.isConnected && typeof entry.openerEl.focus === 'function') {
        try { entry.openerEl.focus({ preventScroll: true }); } catch (_) {}
      }
    }
  }

  function closeTopmostPopover(restoreFocus = true) {
    if (!openOverlays.length) return false;
    closePopover(openOverlays[openOverlays.length - 1].popEl, restoreFocus);
    return true;
  }

  function closeUnrelatedOverlays(keepAncestorPop) {
    const keep = new Set();
    let cur = keepAncestorPop;
    while (cur) {
      keep.add(cur);
      const entry = openOverlays.find(o => o.popEl === cur);
      cur = entry ? entry.parentPopEl : null;
    }
    for (let i = openOverlays.length - 1; i >= 0; i--) {
      if (!keep.has(openOverlays[i].popEl)) {
        closePopover(openOverlays[i].popEl, false);
      }
    }
  }

  function openPopover(popEl, anchorEl, opts) {
    if (!popEl) return false;
    const existing = openOverlays.find(o => o.popEl === popEl);
    const sameAnchor = existing && existing.anchorEl === anchorEl && popEl.matches(':popover-open');
    if (sameAnchor && opts?.toggle !== false) {
      closePopover(popEl, true);
      return false;
    }

    const parentPopEl = getParentPopover(anchorEl);
    closeUnrelatedOverlays(parentPopEl && parentPopEl !== popEl ? parentPopEl : null);
    if (existing) closePopover(popEl, false);
    const sameLevelSiblings = openOverlays.filter(o => o.parentPopEl === (parentPopEl || null) && o.popEl !== popEl).map(o => o.popEl);
    sameLevelSiblings.forEach(s => closePopover(s, false));

    if (!popoverHomeParent.has(popEl) && popEl.parentElement) {
      popoverHomeParent.set(popEl, popEl.parentElement);
    }
    const hostDlg = anchorEl && typeof anchorEl.closest === 'function' ? anchorEl.closest('dialog[open]') : null;
    const homeParent = popoverHomeParent.get(popEl);
    const targetParent = hostDlg || homeParent;
    if (targetParent && popEl.parentElement !== targetParent) {
      targetParent.appendChild(popEl);
    }

    if (!popEl.hasAttribute('popover')) popEl.setAttribute('popover', 'manual');
    const openerEl = (anchorEl && 'nodeType' in anchorEl) ? anchorEl : document.activeElement;

    lastOverlayOpenAt = performance.now();
    if (typeof popEl.showPopover === 'function') {
      try {
        if (popEl.matches(':popover-open')) popEl.hidePopover();
        popEl.showPopover();
      } catch (_) {
        popEl.setAttribute('open', '');
      }
    }
    const entry = { popEl, anchorEl, parentPopEl: parentPopEl && parentPopEl !== popEl ? parentPopEl : null, opts: opts || {}, openerEl };
    openOverlays.push(entry);
    if (anchorEl && anchorEl.setAttribute) {
      anchorEl.setAttribute('aria-expanded', 'true');
    }
    applyPopoverPosition(popEl, anchorEl, opts);
    return true;
  }

  $$('.ts4-popover').forEach(popEl => {
    popEl.addEventListener('toggle', e => {
      if (e.newState === 'closed') {
        const idx = openOverlays.findIndex(o => o.popEl === popEl);
        if (idx >= 0) closePopover(popEl, false);
      }
    });
  });

  function scheduleReposition() {
    if (!openOverlays.length) return;
    window.cancelAnimationFrame(repositionRaf);
    repositionRaf = window.requestAnimationFrame(() => {
      for (const entry of [...openOverlays]) {
        if (!entry.popEl.matches(':popover-open')) {
          closePopover(entry.popEl, false);
          continue;
        }
        const ok = applyPopoverPosition(entry.popEl, entry.anchorEl, entry.opts);
        if (!ok) closePopover(entry.popEl, false);
      }
    });
  }

  window.addEventListener('resize', scheduleReposition);
  window.visualViewport?.addEventListener('resize', scheduleReposition);
  window.visualViewport?.addEventListener('scroll', scheduleReposition);
  document.addEventListener('scroll', e => {
    if (!openOverlays.length) return;
    if (e.target && typeof e.target.closest === 'function' && e.target.closest('.ts4-popover')) return;
    scheduleReposition();
  }, true);

  document.addEventListener('click', e => {
    if (!e.target || !e.target.isConnected) return;
    if (performance.now() - lastOverlayOpenAt < 80) return;
    if (!openOverlays.length) return;
    let keepIdx = -1;
    for (let i = openOverlays.length - 1; i >= 0; i--) {
      const o = openOverlays[i];
      const inPop = o.popEl.contains(e.target);
      const inAnchor = o.anchorEl && typeof o.anchorEl.contains === 'function' && o.anchorEl.contains(e.target);
      if (inPop || inAnchor) {
        keepIdx = i;
        break;
      }
    }
    for (let i = openOverlays.length - 1; i > keepIdx; i--) {
      closePopover(openOverlays[i].popEl, false);
    }
  });

  /* ------------------------------------------------------------------------
     5. UNIFIED UI COMPONENT FACTORIES (Select, Date Popover, Time Popover, Confirm)
     ------------------------------------------------------------------------ */
  const selectPopover = $('[data-select-popover]');
  const menuPopover = $('[data-menu-popover]');
  const datePopover = $('[data-date-popover]');
  const timePopover = $('[data-time-popover]');

  function createSelectControl(cfg) {
    const wrap = document.createElement('div');
    wrap.className = 'ts4-select';
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = cfg.name || '';
    const options = cfg.options || [];
    let current = options.find(o => String(o.value) === String(cfg.value)) || options[0] || { value: '', label: 'Выбрать' };
    hidden.value = current.value ?? '';

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = `ts4-select-trigger ${cfg.compact ? 'ts4-select-trigger--sm' : ''}`;
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');

    function renderTrigger() {
      const dot = current.color ? `<span class="ts4-color-dot" style="background:${esc(current.color)}"></span>` : '';
      trigger.innerHTML = `
        <span class="ts4-select-value">${dot}<span>${esc(current.label)}</span></span>
        <i class="ph ph-caret-down ts4-caret"></i>
      `;
    }
    renderTrigger();

    trigger.addEventListener('click', () => {
      openSelectMenu(trigger, options, current.value, cfg.searchable, picked => {
        current = picked;
        hidden.value = picked.value;
        renderTrigger();
        if (typeof cfg.onChange === 'function') cfg.onChange(picked.value, picked);
      });
    });

    wrap.appendChild(hidden);
    wrap.appendChild(trigger);
    wrap.getValue = () => hidden.value;
    wrap.setValue = val => {
      const match = options.find(o => String(o.value) === String(val));
      if (match) {
        current = match;
        hidden.value = match.value;
        renderTrigger();
      }
    };
    return wrap;
  }

  function openSelectMenu(anchorEl, options, selectedVal, searchable, onPick) {
    selectPopover.innerHTML = '';
    let searchEl = null;
    if (searchable || options.length > 8) {
      const box = document.createElement('div');
      box.className = 'ts4-select-search';
      box.innerHTML = `
        <div class="ts4-input-box" style="height:32px;">
          <i class="ph ph-magnifying-glass"></i>
          <input type="search" placeholder="Найти…" aria-label="Фильтр списка">
        </div>
      `;
      searchEl = $('input', box);
      selectPopover.appendChild(box);
    }

    const list = document.createElement('div');
    list.className = 'ts4-menu-list';
    list.setAttribute('role', 'listbox');
    selectPopover.appendChild(list);

    function drawList(filter) {
      const q = String(filter || '').trim().toLowerCase();
      const visible = q ? options.filter(o => String(o.label).toLowerCase().includes(q)) : options;
      list.innerHTML = '';
      if (!visible.length) {
        list.innerHTML = '<div style="padding:10px;text-align:center;color:var(--ts-muted);font-size:12px;">Ничего не найдено</div>';
        return;
      }
      visible.forEach(opt => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `ts4-menu-item ${String(opt.value) === String(selectedVal) ? 'is-selected' : ''}`;
        btn.setAttribute('role', 'option');
        const dot = opt.color ? `<span class="ts4-color-dot" style="background:${esc(opt.color)}"></span>` : '';
        const icon = opt.icon ? `<i class="ph ${esc(opt.icon)}"></i>` : '';
        btn.innerHTML = `
          <span class="ts4-menu-item-left">${dot}${icon}<span>${esc(opt.label)}</span></span>
          ${String(opt.value) === String(selectedVal) ? '<i class="ph ph-check"></i>' : ''}
        `;
        btn.addEventListener('click', () => {
          closePopover(selectPopover);
          onPick(opt);
        });
        list.appendChild(btn);
      });
    }

    drawList('');
    if (searchEl) {
      searchEl.addEventListener('input', () => drawList(searchEl.value));
    }
    const opened = openPopover(selectPopover, anchorEl, { placement: 'bottom-start', matchWidth: true });
    if (opened) {
      const activeItem = $('.ts4-menu-item.is-selected', list);
      if (activeItem) list.scrollTop = Math.max(0, activeItem.offsetTop - Math.round(list.clientHeight / 2) + 18);
      selectPopover.onkeydown = e => {
        const items = $$('[role="option"]', list);
        if (!items.length) return;
        const idx = items.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); items[(idx + 1) % items.length].focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); items[(idx <= 0 ? items.length - 1 : idx - 1)].focus(); }
      };
      if (searchEl) {
        searchEl.addEventListener('keydown', e => {
          if (e.key === 'Enter') {
            const first = $('[role="option"]', list);
            if (first) { e.preventDefault(); first.click(); }
          }
        });
        window.setTimeout(() => searchEl.focus({ preventScroll: true }), 20);
      }
    }
  }

  function openMenuPopover(anchorEl, items) {
    menuPopover.innerHTML = '';
    const list = document.createElement('div');
    list.className = 'ts4-menu-list';
    items.forEach(item => {
      if (item.divider) {
        const hr = document.createElement('div');
        hr.className = 'ts4-menu-divider';
        list.appendChild(hr);
        return;
      }
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ts4-menu-item ${item.danger ? 'is-danger' : ''}`;
      btn.innerHTML = `<span class="ts4-menu-item-left">${item.icon ? `<i class="ph ${esc(item.icon)}"></i>` : ''}<span>${esc(item.label)}</span></span>`;
      btn.addEventListener('click', () => {
        closePopover(menuPopover);
        if (typeof item.onClick === 'function') item.onClick();
      });
      list.appendChild(btn);
    });
    menuPopover.appendChild(list);
    openPopover(menuPopover, anchorEl, { placement: 'bottom-end' });
  }

  function openDatePopover(anchorEl, opts) {
    const o = opts || {};
    let selectedIso = o.valueIso || state.focusedDate;
    let monthIso = startOfMonth(selectedIso);

    function buildMonthDays(mIso) {
      const first = parseIsoDate(mIso);
      const offset = (first.getUTCDay() + 6) % 7;
      const start = addDays(mIso, -offset);
      const out = [];
      for (let i = 0; i < 42; i++) out.push(addDays(start, i));
      return out;
    }

    function renderCal() {
      const mDate = parseIsoDate(monthIso);
      const title = `${MONTHS_RU[mDate.getUTCMonth()]} ${mDate.getUTCFullYear()}`;
      const days = buildMonthDays(monthIso);
      const itemDays = new Set();
      state.items.forEach(it => {
        if (it.start_date) itemDays.add(it.start_date);
        const p = itemLocalParts(it.start_at);
        if (p) itemDays.add(p.dateIso);
      });

      datePopover.innerHTML = `
        <div class="ts4-popover-sheet-grip" aria-hidden="true"><span></span></div>
        <div class="ts4-mini-cal">
          <div class="ts4-mini-head">
            <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-dp-prev aria-label="Предыдущий месяц"><i class="ph ph-caret-left"></i></button>
            <span class="ts4-mini-title">${esc(title)}</span>
            <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-dp-next aria-label="Следующий месяц"><i class="ph ph-caret-right"></i></button>
          </div>
          <div class="ts4-mini-weekdays">
            ${WEEKDAYS_SHORT.map((d, i) => `<span class="${i >= 5 ? 'is-weekend' : ''}">${d}</span>`).join('')}
          </div>
          <div class="ts4-mini-grid">
            ${days.map(iso => {
              const outside = iso.slice(0, 7) !== monthIso.slice(0, 7);
              const wd = weekdayMon0(iso);
              const cls = [
                'ts4-mini-day',
                outside ? 'is-outside' : '',
                wd >= 5 ? 'is-weekend' : '',
                iso === state.today ? 'is-today' : '',
                iso === selectedIso ? 'is-selected' : '',
                itemDays.has(iso) ? 'has-items' : ''
              ].filter(Boolean).join(' ');
              return `<button type="button" class="${cls}" data-dp-day="${iso}">${Number(iso.slice(8, 10))}</button>`;
            }).join('')}
          </div>
        </div>
        <div class="ts4-date-pop-foot">
          <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-dp-today>Сегодня</button>
          ${o.allowSwitchDay ? `<button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-dp-open-day>Открыть День</button>` : '<span></span>'}
        </div>
      `;

      $('[data-dp-prev]', datePopover).addEventListener('click', () => {
        const d = parseIsoDate(monthIso);
        d.setUTCMonth(d.getUTCMonth() - 1);
        monthIso = startOfMonth(toIsoDate(d));
        renderCal();
      });
      $('[data-dp-next]', datePopover).addEventListener('click', () => {
        const d = parseIsoDate(monthIso);
        d.setUTCMonth(d.getUTCMonth() + 1);
        monthIso = startOfMonth(toIsoDate(d));
        renderCal();
      });
      $$('[data-dp-day]', datePopover).forEach(btn => {
        btn.addEventListener('click', () => {
          selectedIso = btn.dataset.dpDay;
          closePopover(datePopover);
          if (typeof o.onSelect === 'function') o.onSelect(selectedIso, false);
        });
      });
      $('[data-dp-today]', datePopover).addEventListener('click', () => {
        selectedIso = state.today;
        closePopover(datePopover);
        if (typeof o.onSelect === 'function') o.onSelect(state.today, false);
      });
      const openDayBtn = $('[data-dp-open-day]', datePopover);
      if (openDayBtn) {
        openDayBtn.addEventListener('click', () => {
          closePopover(datePopover);
          if (typeof o.onSelect === 'function') o.onSelect(selectedIso, true);
        });
      }
    }

    renderCal();
    openPopover(datePopover, anchorEl, { placement: 'bottom-start' });
  }

  function openTimePopover(anchorEl, opts) {
    const o = opts || {};
    const selected = o.value || '16:00';
    const refMins = o.startRef ? parseTimeToMins(o.startRef) : null;
    const initMins = parseTimeToMins(selected);
    let draftH = initMins != null ? Math.floor(initMins / 60) : 16;
    let draftM = initMins != null ? initMins % 60 : 0;

    const hoursHtml = Array.from({ length: 24 }, (_, h) =>
      `<button type="button" class="ts4-tp-cell ${h === draftH ? 'is-active' : ''}" data-tp-hour="${h}">${String(h).padStart(2, '0')}</button>`
    ).join('');
    const minsHtml = Array.from({ length: 60 }, (_, m) =>
      `<button type="button" class="ts4-tp-cell ${m === draftM ? 'is-active' : ''}" data-tp-min="${m}" style="${m % 15 === 0 ? 'font-weight:800;' : 'font-weight:500;opacity:0.86;'}">${String(m).padStart(2, '0')}</button>`
    ).join('');

    let quickHtml = '';
    if (refMins != null) {
      quickHtml = [15, 30, 45, 60, 90, 120].map(d => {
        const txt = formatTimeFromMins((refMins + d) % 1440);
        return `<button type="button" class="ts4-tp-quick-btn ${txt === selected ? 'is-active' : ''}" data-tp-val="${txt}">+${esc(formatDurationShort(d))} · ${txt}</button>`;
      }).join('');
    } else {
      quickHtml = ['08:00', '10:00', '12:00', '15:00', '17:00', '19:00', '21:00'].map(txt =>
        `<button type="button" class="ts4-tp-quick-btn ${txt === selected ? 'is-active' : ''}" data-tp-val="${txt}">${txt}</button>`
      ).join('');
    }

    timePopover.innerHTML = `
      <div style="display:flex;align-items:center;gap:6px;">
        <input type="text" inputmode="numeric" maxlength="5" class="ts4-input" style="height:32px;font-family:var(--ts-font-mono);font-size:13px;font-weight:700;" placeholder="ЧЧ:ММ" value="${esc(selected)}" data-tp-custom aria-label="Точное время">
        <button type="button" class="ts4-btn ts4-btn--primary ts4-btn--sm" data-tp-apply>Ок</button>
      </div>
      <div class="ts4-tp-cols">
        <div>
          <div class="ts4-tp-col-lbl">Часы</div>
          <div class="ts4-tp-scroller" data-tp-hours>${hoursHtml}</div>
        </div>
        <div>
          <div class="ts4-tp-col-lbl">Минуты</div>
          <div class="ts4-tp-scroller" data-tp-mins>${minsHtml}</div>
        </div>
      </div>
      <div class="ts4-tp-quick">${quickHtml}</div>
    `;

    const customInput = $('[data-tp-custom]', timePopover);
    const hBox = $('[data-tp-hours]', timePopover);
    const mBox = $('[data-tp-mins]', timePopover);
    const syncCols = (scrollIt = false) => {
      $$('[data-tp-hour]', hBox).forEach(b => b.classList.toggle('is-active', Number(b.dataset.tpHour) === draftH));
      $$('[data-tp-min]', mBox).forEach(b => b.classList.toggle('is-active', Number(b.dataset.tpMin) === draftM));
      if (scrollIt) {
        const ah = $('.is-active', hBox);
        const am = $('.is-active', mBox);
        if (ah) hBox.scrollTop = Math.max(0, ah.offsetTop - Math.round(hBox.clientHeight / 2) + 14);
        if (am) mBox.scrollTop = Math.max(0, am.offsetTop - Math.round(mBox.clientHeight / 2) + 14);
      }
    };

    const commit = val => {
      const mins = parseTimeToMins(val);
      if (mins == null) {
        customInput.setAttribute('aria-invalid', 'true');
        customInput.focus();
        return;
      }
      closePopover(timePopover, true);
      if (typeof o.onSelect === 'function') o.onSelect(formatTimeFromMins(mins));
    };

    customInput.addEventListener('input', () => {
      customInput.removeAttribute('aria-invalid');
      const mins = parseTimeToMins(customInput.value);
      if (mins != null) {
        draftH = Math.floor(mins / 60);
        draftM = mins % 60;
        syncCols(false);
      }
    });
    customInput.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        commit(customInput.value);
      }
    });
    $('[data-tp-apply]', timePopover).addEventListener('click', () => commit(customInput.value));
    $$('[data-tp-hour]', hBox).forEach(btn => btn.addEventListener('click', () => {
      draftH = Number(btn.dataset.tpHour);
      customInput.value = `${String(draftH).padStart(2, '0')}:${String(draftM).padStart(2, '0')}`;
      customInput.removeAttribute('aria-invalid');
      syncCols(false);
    }));
    $$('[data-tp-min]', mBox).forEach(btn => btn.addEventListener('click', () => {
      draftM = Number(btn.dataset.tpMin);
      customInput.value = `${String(draftH).padStart(2, '0')}:${String(draftM).padStart(2, '0')}`;
      customInput.removeAttribute('aria-invalid');
      syncCols(false);
    }));
    $$('[data-tp-val]', timePopover).forEach(btn => btn.addEventListener('click', () => commit(btn.dataset.tpVal)));

    const opened = openPopover(timePopover, anchorEl, { placement: 'bottom-start' });
    if (opened) {
      syncCols(true);
      window.setTimeout(() => { try { customInput.focus({ preventScroll: true }); customInput.select(); } catch (_) {} }, 15);
    }
  }

  /* Confirmation & Series Scope Dialog */
  const confirmDialog = $('[data-confirm-dialog]');
  const confirmTitleEl = $('[data-confirm-title]');
  const confirmCopyEl = $('[data-confirm-copy]');
  const confirmExtraEl = $('[data-confirm-extra]');
  const confirmSubmitBtn = $('[data-confirm-submit]');
  const confirmCancelBtn = $('[data-confirm-cancel]');
  const confirmCloseBtn = $('[data-confirm-close]');

  function openConfirmDialog(cfg) {
    return new Promise(resolve => {
      let settled = false;
      confirmTitleEl.textContent = cfg.title || 'Подтвердить действие';
      confirmCopyEl.textContent = cfg.copy || '';
      confirmSubmitBtn.textContent = cfg.submitLabel || 'Продолжить';
      confirmSubmitBtn.className = `ts4-btn ${cfg.danger !== false ? 'ts4-btn--danger-solid' : 'ts4-btn--primary'}`;

      if (Array.isArray(cfg.choices) && cfg.choices.length) {
        confirmExtraEl.hidden = false;
        confirmExtraEl.innerHTML = `<div class="ts4-scope-options">${cfg.choices.map((ch, idx) => `
          <label class="ts4-scope-card">
            <input type="radio" name="ts4-confirm-choice" value="${esc(ch.value)}" ${idx === 0 ? 'checked' : ''}>
            <div>
              <div style="font-weight:600;font-size:13px;">${esc(ch.label)}</div>
              ${ch.hint ? `<div style="font-size:11.5px;color:var(--ts-muted);">${esc(ch.hint)}</div>` : ''}
            </div>
          </label>
        `).join('')}</div>`;
      } else {
        confirmExtraEl.hidden = true;
        confirmExtraEl.innerHTML = '';
      }

      function finish(ok) {
        if (settled) return;
        settled = true;
        confirmDialog.removeEventListener('close', onClose);
        if (confirmDialog.open) confirmDialog.close();
        if (!ok) {
          resolve({ confirmed: false, choice: null });
        } else {
          const picked = $('input[name="ts4-confirm-choice"]:checked', confirmExtraEl);
          resolve({ confirmed: true, choice: picked ? picked.value : null });
        }
      }

      function onClose() { finish(false); }
      confirmDialog.addEventListener('close', onClose);
      confirmCancelBtn.onclick = () => finish(false);
      confirmCloseBtn.onclick = () => finish(false);
      $('[data-confirm-form]').onsubmit = e => {
        e.preventDefault();
        finish(true);
      };
      confirmDialog.showModal();
    });
  }

  /* ------------------------------------------------------------------------
     6. TIME SYNCHRONIZATION & HEADER CLOCK / TIMEZONE LABEL
     ------------------------------------------------------------------------ */
  function updateLiveTimeIndicators(nowDate) {
    const snap = nowPartsInZone(nowDate);
    const z = viewerZone();
    const labelEl = $('[data-timezone-label]');
    if (labelEl) {
      labelEl.textContent = ZONE_LABELS[z] || z;
      const zoneBtn = labelEl.closest('[data-action="timezone-info"]');
      if (zoneBtn && BooTz && typeof BooTz.timezoneExplanation === 'function') {
        zoneBtn.title = BooTz.timezoneExplanation(z, snap.now.toISOString());
      }
    }

    const liveEl = $('[data-live-time]');
    if (liveEl) {
      const offsetStr = BooTz && typeof BooTz.formatMoscowOffset === 'function'
        ? BooTz.formatMoscowOffset(snap.now.toISOString(), z)
        : '';
      liveEl.textContent = offsetStr ? `${snap.timeText} (${offsetStr})` : snap.timeText;
    }

    // Midnight rollover protection
    if (snap.dateIso !== state.today) {
      state.today = snap.dateIso;
      renderAll();
    }

    // Week now line
    const nowMarker = $('[data-now-marker]');
    const nowBadge = $('[data-now-badge]');
    const weekCols = $('[data-week-cols]');
    if (nowMarker && weekCols && state.view === 'week') {
      const startMin = state.startHour * 60;
      const endMin = state.endHour * 60;
      const weekDays = Array.from({ length: 7 }, (_, i) => addDays(startOfWeek(state.focusedDate), i));
      const todayCol = weekDays.indexOf(state.today);
      if (todayCol !== -1 && snap.minutesOfDay >= startMin && snap.minutesOfDay <= endMin) {
        const pxPerMin = state.hourHeight / 60;
        const topPx = (snap.minutesOfDay - startMin) * pxPerMin;
        nowMarker.hidden = false;
        nowMarker.style.top = `${Math.round(topPx)}px`;
        if (nowBadge) nowBadge.textContent = snap.timeText;
      } else {
        nowMarker.hidden = true;
      }
    }

    // Day Studio live marker
    const dayNowMarker = $('[data-day-now-marker]');
    const dayNowBadge = $('[data-day-now-badge]');
    if (dayNowMarker && state.view === 'day' && state.focusedDate === state.today) {
      const startMin = state.startHour * 60;
      const endMin = state.endHour * 60;
      if (snap.minutesOfDay >= startMin && snap.minutesOfDay <= endMin) {
        dayNowMarker.hidden = false;
        dayNowMarker.style.top = `${Math.round((snap.minutesOfDay - startMin) * (state.hourHeight / 60))}px`;
        if (dayNowBadge) dayNowBadge.textContent = snap.timeText;
      } else {
        dayNowMarker.hidden = true;
      }
    }
  }

  window.addEventListener('boostudy:clock-tick', e => {
    const dt = e.detail?.timestamp ? new Date(e.detail.timestamp) : new Date();
    updateLiveTimeIndicators(dt);
  });
  window.addEventListener('boostudy:timezone-changed', () => {
    updateLiveTimeIndicators(new Date());
    loadAll();
  });

  /* ------------------------------------------------------------------------
     7. DATA LOADING (Paginated Calendar Items, Calendars, Tasks, Notifications)
     ------------------------------------------------------------------------ */
  function computeLoadRange() {
    if (state.view === 'month') {
      const ms = startOfMonth(state.focusedDate);
      const me = endOfMonth(state.focusedDate);
      return { start: addDays(ms, -7), end: addDays(me, 7) };
    }
    if (state.view === 'agenda') {
      return { start: addDays(state.focusedDate, -3), end: addDays(state.focusedDate, 24) };
    }
    if (state.view === 'day') {
      return { start: addDays(state.focusedDate, -3), end: addDays(state.focusedDate, 6) };
    }
    const ws = startOfWeek(state.focusedDate);
    return { start: addDays(ws, -7), end: addDays(ws, 13) };
  }

  function normalizeCalendarItem(raw) {
    const temp = raw.temporal || {};
    const tKind = temp.kind || raw.temporal_kind || 'interval';
    const startAt = temp.start_at || temp.at || raw.start_at || null;
    const endAt = temp.end_at || raw.end_at || null;
    const startDate = temp.start_date || raw.start_date || (tKind === 'all_day' && startAt ? String(startAt).slice(0, 10) : null);
    const endDate = temp.end_date || raw.end_date || (tKind === 'all_day' && endAt ? String(endAt).slice(0, 10) : null);
    const rel = raw.relations || {};
    const meta = raw.metadata || {};
    const src = raw.source || {};
    const caps = raw.capabilities || {};
    const kind = raw.type || raw.kind || 'personal_event';
    const seriesId = rel.series_id ?? (src.domain === 'timespace_event_series' ? src.entity_id : null);
    const remCount = Number(meta.active_reminder_count || 0);

    let subtitle = '';
    if (meta.goal) subtitle = meta.goal;
    else if (kind === 'official_lesson') subtitle = meta.direction_label || (raw.category && raw.category !== 'lesson' ? raw.category : 'Урок с наставником');
    else if (kind === 'homework_deadline') subtitle = 'Домашнее задание';
    else if (meta.calendar_name) subtitle = meta.calendar_name;

    return {
      id: raw.id,
      kind,
      temporal_kind: tKind,
      start_at: startAt,
      end_at: endAt,
      start_date: startDate,
      end_date: endDate,
      title: raw.title || '',
      category: raw.category || '',
      subtitle,
      description: meta.description || meta.note || raw.description || '',
      color_token: meta.color_token || raw.color_token || null,
      calendar_id: rel.calendar_id ?? raw.calendar_id ?? null,
      status: raw.status || 'planned',
      reminders: remCount > 0 ? new Array(remCount).fill({}) : (Array.isArray(raw.reminders) ? raw.reminders : []),
      links: raw.links || {},
      source: {
        id: src.entity_id ?? src.id ?? null,
        domain: src.domain || '',
        revision: src.revision ?? null,
        series_id: seriesId,
        series_revision: src.revision ?? null,
        occurrence_key: raw.occurrence_key || rel.occurrence_key || null,
        exception_id: rel.exception_id ?? null,
        exception_revision: meta.exception_revision ?? meta.occurrence_revision ?? null,
        calendar_id: rel.calendar_id ?? null,
        task_id: rel.task_id ?? null,
        submission_id: rel.submission_id ?? src.submission_id ?? null,
        lesson_id: src.domain === 'lesson' ? src.entity_id : null,
        goal: meta.goal || null,
        private_note: meta.private_note || null,
        recurrence: meta.recurrence || null,
        is_reminder: kind === 'personal_reminder' || src.domain === 'timespace_reminder'
      },
      capabilities: {
        editable: Boolean(caps.edit),
        movable: Boolean(caps.move),
        resizable: Boolean(caps.resize),
        deletable: Boolean(caps.delete),
        completable: Boolean(caps.complete),
        duplicable: Boolean(caps.duplicate),
        configure_reminder: Boolean(caps.configure_reminder),
        open_source: Boolean(caps.open_source),
        enter_room: Boolean(caps.enter_room)
      }
    };
  }

  async function fetchWindowItems(startIso, endIso) {
    const all = [];
    let offset = 0;
    let capReached = false;
    const z = viewerZone();
    for (let page = 0; page < 10; page++) {
      const res = await api(`/api/schedule/calendar-items?start=${encodeURIComponent(startIso)}&end=${encodeURIComponent(endIso)}&timezone=${encodeURIComponent(z)}&limit=500&offset=${offset}`);
      const batch = Array.isArray(res.items) ? res.items : [];
      all.push(...batch.map(normalizeCalendarItem));
      if (res.pagination?.cap_reached) capReached = true;
      if (!res.pagination || res.pagination.next_offset == null) break;
      offset = res.pagination.next_offset;
    }
    return { items: all, capReached };
  }

  async function loadAll() {
    const range = computeLoadRange();
    state.rangeStart = range.start;
    state.rangeEnd = range.end;
    state.loadError = '';

    try {
      const [calsRes, winRes, tasksRes, notifRes, remsRes] = await Promise.all([
        api('/api/timespace/calendars'),
        fetchWindowItems(range.start, range.end),
        api('/api/timespace/tasks?limit=200'),
        remindersEnabled ? api('/api/timespace/reminder-notifications').catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        remindersEnabled ? api('/api/timespace/reminders').catch(() => ({ items: [] })) : Promise.resolve({ items: [] })
      ]);

      state.calendars = Array.isArray(calsRes.items) ? calsRes.items : [];
      state.items = winRes.items || [];
      state.capped = Boolean(winRes.capReached);
      state.tasks = Array.isArray(tasksRes.items) ? tasksRes.items : [];
      state.notifications = Array.isArray(notifRes.items) ? notifRes.items : [];
      state.remindersList = Array.isArray(remsRes.items) ? remsRes.items : [];

      renderAll();
    } catch (err) {
      state.loadError = err.message || 'Не удалось загрузить расписание';
      showToast(state.loadError, { type: 'error' });
      renderAll();
    }
  }

  function isItemVisible(item) {
    if (item.kind === 'official_lesson' && item.status === 'cancelled') return false;
    const kindKey = itemKindKey(item);
    if (state.hiddenLayers.has(item.kind) || state.hiddenLayers.has(kindKey)) return false;
    const calId = item.calendar_id || item.source?.calendar_id;
    if (calId != null) {
      const cal = calendarById(calId);
      if (cal && (cal.archived || !cal.is_visible)) return false;
    }
    return true;
  }

  function visibleItems() {
    return state.items.filter(isItemVisible);
  }

  function itemCoversDay(item, dayIso) {
    if (item.temporal_kind === 'all_day' || (!item.start_at && item.start_date)) {
      const startD = item.start_date || dayIso;
      const endExcl = item.end_date || addDays(startD, 1);
      return dayIso >= startD && dayIso < endExcl;
    }
    const s = itemLocalParts(item.start_at);
    return s && s.dateIso === dayIso;
  }

  function activeTimelineScroller() {
    if (state.view === 'week') return $('[data-week-scroll]');
    if (state.view === 'day') return $('.ts4-day-timeline-wrap');
    return null;
  }

  function captureScrollAnchor() {
    const sa = state.scrollAnchor;
    if (!sa.initialized) return;
    const scroller = activeTimelineScroller();
    if (scroller && scroller.clientHeight > 0) {
      const renderedStart = Number(scroller.dataset.renderedStartHour ?? state.startHour);
      const renderedZoom = Number(scroller.dataset.renderedHourHeight ?? state.hourHeight);
      sa.scrollPx = scroller.scrollTop;
      sa.startHour = renderedStart;
      sa.hourHeight = renderedZoom;
      sa.topMinute = renderedStart * 60 + (scroller.scrollTop / Math.max(1, renderedZoom)) * 60;
      sa.initialized = true;
      try {
        const wsUid = (typeof BOOTSTRAP !== 'undefined' && BOOTSTRAP?.user_id) ? BOOTSTRAP.user_id : 's';
        localStorage.setItem(`stv4_ws_ctx_${wsUid}`, JSON.stringify({ topMinute: sa.topMinute }));
      } catch (_) {}
    }
    $$('[data-dock-panel]').forEach(p => {
      if (!p.hidden) sa.dockPanels[p.dataset.dockPanel] = p.scrollTop;
    });
    const vc = $('[data-view-content]');
    if (vc && !vc.hidden) sa.viewContentTop = vc.scrollTop;
    sa.windowY = window.scrollY || 0;
  }

  function restoreScrollAnchor() {
    const sa = state.scrollAnchor;
    const scroller = activeTimelineScroller();
    if (scroller) {
      const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      if (maxScroll <= 0) return;
      const wsUid = (typeof BOOTSTRAP !== 'undefined' && BOOTSTRAP?.user_id) ? BOOTSTRAP.user_id : 's';
      const wsKey = `stv4_ws_ctx_${wsUid}`;
      if (!scroller.dataset.wsScrollTracked) {
        scroller.dataset.wsScrollTracked = '1';
        scroller.addEventListener('scroll', () => captureScrollAnchor(), { passive: true });
      }
      if (!sa.initialized && sa.policy !== 'today') {
        try {
          const saved = JSON.parse(localStorage.getItem(wsKey) || 'null');
          if (saved && typeof saved.topMinute === 'number' && Number.isFinite(saved.topMinute)) {
            sa.initialized = true;
            sa.topMinute = saved.topMinute;
          }
        } catch (_) {}
      }
      if (!sa.initialized || sa.policy === 'today') {
        scrollGridToSmartHour();
        sa.initialized = true;
        sa.policy = 'preserve';
        state.initialScrolled = true;
      } else if (sa.scrollPx !== null && sa.startHour === state.startHour && sa.hourHeight === state.hourHeight) {
        scroller.scrollTop = Math.min(maxScroll, Math.max(0, sa.scrollPx));
      } else if (sa.topMinute !== null) {
        const target = ((sa.topMinute - state.startHour * 60) / 60) * state.hourHeight;
        scroller.scrollTop = Math.min(maxScroll, Math.max(0, target));
      }
      scroller.dataset.renderedStartHour = String(state.startHour);
      scroller.dataset.renderedHourHeight = String(state.hourHeight);
      sa.scrollPx = scroller.scrollTop;
      sa.startHour = state.startHour;
      sa.hourHeight = state.hourHeight;
      sa.topMinute = state.startHour * 60 + (scroller.scrollTop / Math.max(1, state.hourHeight)) * 60;
      if (!scroller.dataset.wsScrollBound) {
        scroller.dataset.wsScrollBound = '1';
        let stTmr = null;
        scroller.addEventListener('scroll', () => {
          const m = Math.max(0, Math.round(state.startHour * 60 + (scroller.scrollTop / Math.max(1, state.hourHeight)) * 60));
          sa.topMinute = m;
          clearTimeout(stTmr);
          stTmr = setTimeout(() => {
            try { localStorage.setItem(wsKey, JSON.stringify({ topMinute: m })); } catch (_) {}
          }, 80);
        }, { passive: true });
      }
    }
    $$('[data-dock-panel]').forEach(p => {
      const saved = sa.dockPanels[p.dataset.dockPanel];
      if (!p.hidden && typeof saved === 'number' && saved > 0) {
        p.scrollTop = Math.min(saved, Math.max(0, p.scrollHeight - p.clientHeight));
      }
    });
    const vc = $('[data-view-content]');
    if (vc && !vc.hidden && (state.view === 'agenda' || state.view === 'month') && sa.viewContentTop > 0) {
      vc.scrollTop = Math.min(sa.viewContentTop, Math.max(0, vc.scrollHeight - vc.clientHeight));
    }
  }

  function scrollGridToSmartHour() {
    const snap = nowPartsInZone();
    let targetHour = Math.max(state.startHour, Math.min(state.endHour - 7, snap.hour - 3));
    const vis = typeof visibleItems === 'function' ? visibleItems().filter(it => it && it.start_time && it.kind === 'official_lesson') : [];
    if (vis.length) {
      const mins = vis.map(it => {
        const parts = String(it.start_time || '08:00').split(':').map(Number);
        return (parts[0] || 0) * 60 + (parts[1] || 0);
      }).filter(Number.isFinite);
      if (mins.length) {
        const earliestHr = Math.max(state.startHour, Math.floor(Math.min(...mins) / 60) - 1);
        if (Math.abs(snap.hour - Math.floor(Math.min(...mins) / 60)) > 5 || earliestHr < targetHour) {
          targetHour = Math.min(state.endHour - 4, earliestHr);
        }
      }
    }
    const offsetPx = Math.max(0, (targetHour - state.startHour) * state.hourHeight);
    const weekScroller = $('[data-week-scroll]');
    if (weekScroller) weekScroller.scrollTop = offsetPx;
    const dayScroller = $('.ts4-day-timeline-wrap');
    if (dayScroller) dayScroller.scrollTop = offsetPx;
  }

  /* ------------------------------------------------------------------------
     8. NAVIGATION, COMMAND BAR & DOCK RENDERING
     ------------------------------------------------------------------------ */
  function syncPeriodHeader() {
    const titleEl = $('[data-period-title]');
    const rangeHintEl = $('[data-toolbar-subtitle]');
    const d = parseIsoDate(state.focusedDate);
    if (state.view === 'day') {
      if (titleEl) titleEl.textContent = formatDateHuman(state.focusedDate, true);
      if (rangeHintEl) rangeHintEl.textContent = state.focusedDate === state.today ? 'Сегодня' : 'Персональный фокус дня';
    } else if (state.view === 'week') {
      const ws = startOfWeek(state.focusedDate);
      const we = addDays(ws, 6);
      const ds = parseIsoDate(ws);
      const de = parseIsoDate(we);
      const sameMonth = ds.getUTCMonth() === de.getUTCMonth();
      const label = sameMonth
        ? `${ds.getUTCDate()}–${de.getUTCDate()} ${MONTHS_GEN[de.getUTCMonth()]}`
        : `${ds.getUTCDate()} ${MONTHS_GEN[ds.getUTCMonth()].slice(0, 3)} – ${de.getUTCDate()} ${MONTHS_GEN[de.getUTCMonth()].slice(0, 3)}`;
      if (titleEl) titleEl.textContent = label;
      if (rangeHintEl) rangeHintEl.textContent = `${ds.getUTCFullYear()} год · недельный ритм`;
    } else if (state.view === 'month') {
      const label = `${MONTHS_RU[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
      if (titleEl) titleEl.textContent = label.charAt(0).toUpperCase() + label.slice(1);
      if (rangeHintEl) rangeHintEl.textContent = 'Обзор месяца';
    } else {
      if (titleEl) titleEl.textContent = `Лента с ${formatDateHuman(state.focusedDate, false)}`;
      if (rangeHintEl) rangeHintEl.textContent = 'Хронология ближайших событий и дедлайнов';
    }

    $$('.ts4-view-switcher button').forEach(btn => {
      const active = btn.dataset.view === state.view;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    const zoomRange = $('[data-zoom]');
    const zoomWrap = $('[data-zoom-wrap]');
    const hoursWrap = $('[data-hours-toggle-wrap]');
    const isTimeline = state.view === 'week' || state.view === 'day';
    if (zoomWrap) zoomWrap.hidden = !isTimeline;
    if (hoursWrap) hoursWrap.hidden = !isTimeline;
    if (zoomRange) {
      const pct = Math.round((state.hourHeight / 64) * 100);
      const prog = Math.round(((state.hourHeight - 48) / (96 - 48)) * 100);
      zoomRange.value = String(state.hourHeight);
      zoomRange.style.setProperty('--range-progress', `${prog}%`);
      const zv = $('[data-zoom-value]');
      if (zv) zv.textContent = `${pct}%`;
    }
    const hoursLabel = $('[data-hours-label]');
    const hoursBtn = $('[data-action="toggle-hours"]');
    if (hoursLabel && hoursBtn) {
      const fullDay = state.startHour === 0 && state.endHour === 24;
      hoursLabel.textContent = fullDay ? '00:00–24:00 (Сутки)' : '07:00–23:00';
      hoursBtn.setAttribute('aria-pressed', fullDay ? 'true' : 'false');
    }
  }

  function renderMiniCal() {
    const host = $('[data-mini-cal]');
    if (!host) return;
    const mDate = parseIsoDate(state.miniMonth);
    const firstOffset = (mDate.getUTCDay() + 6) % 7;
    const gridStart = addDays(state.miniMonth, -firstOffset);
    const activeWeekStart = startOfWeek(state.focusedDate);
    const activeWeekEnd = addDays(activeWeekStart, 6);

    const itemDays = new Set();
    visibleItems().forEach(it => {
      if (it.start_date) itemDays.add(it.start_date);
      const p = itemLocalParts(it.start_at);
      if (p) itemDays.add(p.dateIso);
    });

    const cells = [];
    for (let i = 0; i < 42; i++) {
      const iso = addDays(gridStart, i);
      const outside = iso.slice(0, 7) !== state.miniMonth.slice(0, 7);
      const wd = weekdayMon0(iso);
      const inRange = state.view === 'week' && iso >= activeWeekStart && iso <= activeWeekEnd;
      const cls = [
        'ts4-mini-day',
        outside ? 'is-outside' : '',
        wd >= 5 ? 'is-weekend' : '',
        inRange ? 'is-in-range' : '',
        iso === state.today ? 'is-today' : '',
        iso === state.focusedDate ? 'is-selected' : '',
        itemDays.has(iso) ? 'has-items' : ''
      ].filter(Boolean).join(' ');
      cells.push(`<button type="button" class="${cls}" data-mini-day="${iso}">${Number(iso.slice(8, 10))}</button>`);
    }

    host.innerHTML = `
      <div class="ts4-mini-head">
        <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-mini-prev aria-label="Предыдущий месяц"><i class="ph ph-caret-left"></i></button>
        <span class="ts4-mini-title">${esc(`${MONTHS_RU[mDate.getUTCMonth()]} ${mDate.getUTCFullYear()}`)}</span>
        <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-mini-next aria-label="Следующий месяц"><i class="ph ph-caret-right"></i></button>
      </div>
      <div class="ts4-mini-weekdays">
        ${WEEKDAYS_SHORT.map((d, i) => `<span class="${i >= 5 ? 'is-weekend' : ''}">${d}</span>`).join('')}
      </div>
      <div class="ts4-mini-grid">${cells.join('')}</div>
    `;

    $('[data-mini-prev]', host).addEventListener('click', () => {
      const d = parseIsoDate(state.miniMonth);
      d.setUTCMonth(d.getUTCMonth() - 1);
      state.miniMonth = startOfMonth(toIsoDate(d));
      renderMiniCal();
    });
    $('[data-mini-next]', host).addEventListener('click', () => {
      const d = parseIsoDate(state.miniMonth);
      d.setUTCMonth(d.getUTCMonth() + 1);
      state.miniMonth = startOfMonth(toIsoDate(d));
      renderMiniCal();
    });
    $$('[data-mini-day]', host).forEach(btn => {
      btn.addEventListener('click', () => {
        state.focusedDate = btn.dataset.miniDay;
        state.miniMonth = startOfMonth(state.focusedDate);
        loadAll();
      });
    });
  }

  function renderCalendarsAndLayers() {
    const calList = $('[data-calendar-list]');
    if (calList) {
      const activeCals = state.calendars.filter(c => !c.archived);
      if (!activeCals.length) {
        calList.innerHTML = `<div class="ts4-empty ts4-empty--compact">
          <h4>Нет личных календарей</h4>
          <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-action="new-calendar"><i class="ph ph-plus"></i>Создать</button>
        </div>`;
      } else {
        calList.innerHTML = activeCals.map(cal => {
          const pal = COLORS[cal.color_token] || COLORS.violet;
          const cnt = state.items.filter(it => String(it.calendar_id || it.source?.calendar_id) === String(cal.id)).length;
          return `
            <div class="ts4-cal-row ${cal.is_visible ? '' : 'is-hidden'}" data-cal-id="${esc(cal.id)}">
              <label class="ts4-cal-label">
                <input type="checkbox" class="ts4-cal-toggle" style="--cal-color:${esc(pal.accent)}" ${cal.is_visible ? 'checked' : ''} data-cal-toggle="${esc(cal.id)}">
                <span class="ts4-cal-name">${esc(cal.name)}</span>
              </label>
              <span class="ts4-cal-count ts4-tabular">${cnt || ''}</span>
              <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost ts4-cal-more" data-cal-menu="${esc(cal.id)}" aria-label="Действия с календарём ${esc(cal.name)}">
                <i class="ph ph-dots-three"></i>
              </button>
            </div>
          `;
        }).join('');

        $$('[data-cal-toggle]', calList).forEach(cb => {
          cb.addEventListener('change', async () => {
            const cal = calendarById(cb.dataset.calToggle);
            if (!cal) return;
            const prev = cal.is_visible;
            cal.is_visible = cb.checked;
            renderAll();
            try {
              const res = await api(`/api/timespace/calendars/${cal.id}`, {
                method: 'PATCH',
                body: { revision: cal.revision, is_visible: cb.checked }
              });
              if (res.item) Object.assign(cal, res.item);
            } catch (err) {
              cal.is_visible = prev;
              renderAll();
              showToast(err.message || 'Не удалось обновить видимость', { type: 'error' });
            }
          });
        });

        $$('[data-cal-menu]', calList).forEach(btn => {
          btn.addEventListener('click', () => {
            const cal = calendarById(btn.dataset.calMenu);
            if (!cal) return;
            openMenuPopover(btn, [
              {
                label: 'Создать событие здесь',
                icon: 'ph-plus-circle',
                onClick: () => openQuickComposer(btn, { calendarId: cal.id })
              },
              {
                label: 'Показать только этот',
                icon: 'ph-eye',
                onClick: () => isolateCalendar(cal.id)
              },
              {
                label: 'Настроить календарь',
                icon: 'ph-sliders-horizontal',
                onClick: () => openCalendarModal(cal)
              },
              { divider: true },
              {
                label: 'Архивировать',
                icon: 'ph-archive',
                danger: true,
                onClick: async () => {
                  const res = await openConfirmDialog({
                    title: 'Архивировать календарь?',
                    copy: `Календарь «${cal.name}» скроется из боковой панели. Его можно будет вернуть из меню настроек.`,
                    submitLabel: 'Архивировать'
                  });
                  if (!res.confirmed) return;
                  try {
                    await api(`/api/timespace/calendars/${cal.id}`, {
                      method: 'PATCH',
                      body: { revision: cal.revision, archived: true }
                    });
                    showToast('Календарь отправлен в архив', { type: 'success' });
                    loadAll();
                  } catch (err) {
                    showToast(err.message, { type: 'error' });
                  }
                }
              }
            ]);
          });
        });
      }
    }

    const layerList = $('[data-layer-list]');
    if (layerList) {
      layerList.innerHTML = LAYERS.map(layer => {
        const checked = !state.hiddenLayers.has(layer.key);
        return `
          <div class="ts4-layer-row ${checked ? '' : 'is-hidden'}">
            <label class="ts4-layer-label">
              <input type="checkbox" class="ts4-checkbox" ${checked ? 'checked' : ''} data-layer-toggle="${layer.key}">
              <span class="ts4-layer-dot" style="background:${layer.dot}"></span>
              <span class="ts4-layer-name">${esc(layer.label)}</span>
            </label>
          </div>
        `;
      }).join('') + `
        <div class="ts4-layer-row">
          <label class="ts4-layer-label">
            <input type="checkbox" class="ts4-checkbox" ${state.dimPast ? 'checked' : ''} data-dim-past-toggle>
            <i class="ph ph-clock-counter-clockwise" style="color:var(--ts-muted);font-size:13px;"></i>
            <span class="ts4-layer-name">Приглушать прошедшее</span>
          </label>
        </div>
      `;

      $$('[data-layer-toggle]', layerList).forEach(cb => {
        cb.addEventListener('change', () => {
          if (cb.checked) state.hiddenLayers.delete(cb.dataset.layerToggle);
          else state.hiddenLayers.add(cb.dataset.layerToggle);
          renderAll();
        });
      });

      const dimCb = $('[data-dim-past-toggle]', layerList);
      if (dimCb) {
        dimCb.addEventListener('change', () => {
          state.dimPast = dimCb.checked;
          renderAll();
        });
      }
    }
  }

  async function isolateCalendar(targetId) {
    try {
      await Promise.all(
        state.calendars
          .filter(c => !c.archived && c.is_visible !== (String(c.id) === String(targetId)))
          .map(c => api(`/api/timespace/calendars/${c.id}`, {
            method: 'PATCH',
            body: { revision: c.revision, is_visible: String(c.id) === String(targetId) }
          }))
      );
      await loadAll();
    } catch (err) {
      showToast(err.message, { type: 'error' });
    }
  }

  function renderInbox() {
    const activeCount = state.tasks.filter(t => t.status === 'active').length;
    const badge = $('[data-inbox-count]');
    if (badge) badge.textContent = String(activeCount);
    const mobBadge = $('[data-mobile-inbox-count]');
    if (mobBadge) {
      mobBadge.textContent = String(activeCount);
      mobBadge.hidden = activeCount === 0;
    }

    $$('[data-inbox-mode]').forEach(btn => {
      btn.classList.toggle('is-active', btn.dataset.inboxMode === state.inboxFilter);
    });

    const list = $('[data-inbox-list]');
    if (!list) return;

    let filtered = state.tasks.filter(t => t.status !== 'archived');
    if (state.inboxFilter === 'active') {
      filtered = filtered.filter(t => t.status === 'active');
    } else if (state.inboxFilter === 'planned') {
      filtered = filtered.filter(t => t.status === 'active' && t.planned_on);
    } else if (state.inboxFilter === 'completed') {
      filtered = filtered.filter(t => t.status === 'completed');
    }

    if (!filtered.length) {
      const emptyTitle = state.inboxFilter === 'completed' ? 'Выполненных дел пока нет' : 'Список дел чист';
      list.innerHTML = `<div class="ts4-empty ts4-empty--compact">
        ${renderEmptySvg('inbox')}
        <h4>${emptyTitle}</h4>
        <p>Добавь задачу строкой выше или разбей домашнее задание на шаги.</p>
      </div>`;
      return;
    }

    list.innerHTML = filtered.map(t => {
      const done = t.status === 'completed';
      const checks = Array.isArray(t.checklist) ? t.checklist : [];
      const doneChecks = checks.filter(c => c.done).length;
      const prioLabel = t.priority === 'high' ? 'Важно' : (t.priority === 'low' ? 'Низкий' : '');
      return `
        <article class="ts4-task-card ${done ? 'is-completed' : ''}" draggable="true" data-task-id="${esc(t.id)}">
          <button type="button" class="ts4-task-check ${done ? 'is-done' : ''}" aria-checked="${done ? 'true' : 'false'}" data-task-toggle="${esc(t.id)}" title="${done ? 'Вернуть в активные' : 'Отметить выполненной'}"></button>
          <div class="ts4-task-main">
            <div class="ts4-task-title">${esc(t.title)}</div>
            <div class="ts4-task-meta">
              ${prioLabel ? `<span class="ts4-mini-chip ${t.priority === 'high' ? 'is-high' : ''}">${prioLabel}</span>` : ''}
              ${t.planned_on ? `<span class="ts4-mini-chip"><i class="ph ph-calendar"></i>${esc(formatDateHuman(t.planned_on, false))}</span>` : ''}
              ${checks.length ? `<span class="ts4-mini-chip"><i class="ph ph-list-checks"></i>${doneChecks}/${checks.length}</span>` : ''}
            </div>
          </div>
          <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-task-menu="${esc(t.id)}" aria-label="Действия с задачей">
            <i class="ph ph-dots-three-vertical"></i>
          </button>
        </article>
      `;
    }).join('');

    $$('[data-task-toggle]', list).forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        toggleTaskComplete(btn.dataset.taskToggle);
      });
    });

    $$('[data-task-card], .ts4-task-card', list).forEach(card => {
      const task = state.tasks.find(x => String(x.id) === String(card.dataset.taskId));
      if (!task) return;
      card.addEventListener('click', e => {
        if (e.target.closest('button')) return;
        openTaskModal(task);
      });
      card.addEventListener('dragstart', e => {
        e.dataTransfer.setData('application/x-timespace-task', String(task.id));
        e.dataTransfer.effectAllowed = 'copyMove';
      });
    });

    $$('[data-task-menu]', list).forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        const task = state.tasks.find(x => String(x.id) === String(btn.dataset.taskMenu));
        if (!task) return;
        openMenuPopover(btn, [
          { label: 'Редактировать и чек-лист', icon: 'ph-pencil-simple', onClick: () => openTaskModal(task) },
          { label: 'Поставить слот в календарь', icon: 'ph-calendar-plus', onClick: () => openStudyModal({ title: task.title, taskId: task.id }) },
          {
            label: 'Запланировать на сегодня',
            icon: 'ph-sun',
            onClick: async () => {
              try {
                await api(`/api/timespace/tasks/${task.id}`, {
                  method: 'PATCH',
                  body: { revision: task.revision, planned_on: state.today }
                });
                showToast('Задача добавлена в фокус дня', { type: 'success' });
                loadAll();
              } catch (err) {
                showToast(err.message, { type: 'error' });
              }
            }
          },
          { divider: true },
          {
            label: 'Удалить в корзину',
            icon: 'ph-trash',
            danger: true,
            onClick: async () => {
              try {
                await api(`/api/timespace/task/${task.id}`, { method: 'DELETE' });
                showToast('Задача перемещена в корзину', {
                  type: 'info',
                  onUndo: async () => {
                    await api(`/api/timespace/task/${task.id}/restore`, { method: 'POST', body: {} });
                    await loadAll();
                  }
                });
                loadAll();
              } catch (err) {
                showToast(err.message, { type: 'error' });
              }
            }
          }
        ]);
      });
    });
  }

  async function toggleTaskComplete(taskId) {
    const task = state.tasks.find(t => String(t.id) === String(taskId));
    if (!task) return;
    const nextStatus = task.status === 'completed' ? 'active' : 'completed';
    try {
      const res = await api(`/api/timespace/tasks/${task.id}`, {
        method: 'PATCH',
        body: { revision: task.revision, status: nextStatus }
      });
      if (res.item) Object.assign(task, res.item);
      else task.status = nextStatus;
      renderAll();
    } catch (err) {
      showToast(err.message, { type: 'error' });
    }
  }

  /* ------------------------------------------------------------------------
     9. TIMELINE GEOMETRY, OVERLAP ENGINE & EVENT CARD BUILDER
     ------------------------------------------------------------------------ */
  function assignColumns(events) {
    const sorted = events.slice().sort((a, b) => a.startMin - b.startMin || (b.endMin - b.startMin) - (a.endMin - a.startMin));
    const clusters = [];
    let cluster = [];
    let clusterMaxEnd = -1;

    sorted.forEach(ev => {
      if (cluster.length && ev.startMin >= clusterMaxEnd) {
        clusters.push(cluster);
        cluster = [];
        clusterMaxEnd = -1;
      }
      cluster.push(ev);
      clusterMaxEnd = Math.max(clusterMaxEnd, ev.endMin);
    });
    if (cluster.length) clusters.push(cluster);

    clusters.forEach(group => {
      const cols = [];
      group.forEach(ev => {
        let placedCol = -1;
        for (let c = 0; c < cols.length; c++) {
          if (cols[c] <= ev.startMin) {
            placedCol = c;
            cols[c] = ev.endMin;
            break;
          }
        }
        if (placedCol === -1) {
          placedCol = cols.length;
          cols.push(ev.endMin);
        }
        ev._col = placedCol;
      });
      group.forEach(ev => {
        ev._totalCols = cols.length;
      });
    });
    return sorted;
  }

  function buildEventCard(ev, dayIso) {
    const pal = itemColors(ev.item);
    const meta = itemBadgeMeta(ev.item);
    const durMin = Math.max(20, ev.endMin - ev.startMin);
    const pxPerMin = state.hourHeight / 60;
    const startMinVis = state.startHour * 60;
    const endMinVis = state.endHour * 60;
    const clippedStart = Math.max(startMinVis, ev.startMin);
    const clippedEnd = Math.min(endMinVis, Math.max(clippedStart + 22, ev.endMin));

    const top = (clippedStart - startMinVis) * pxPerMin + 1;
    const height = Math.max(24, (clippedEnd - clippedStart) * pxPerMin - 2);

    const card = document.createElement('div');
    const densityClass = height < 38 ? 'is-compact' : (height < 64 ? 'is-standard' : 'is-rich');
    const isCompleted = ev.item.status === 'completed';
    const nowSnap = nowPartsInZone();
    const isPast = state.dimPast && (dayIso < state.today || (dayIso === state.today && ev.endMin < nowSnap.minutesOfDay));

    card.className = `ts4-event ${densityClass} ${ev._totalCols > 1 ? 'is-narrow' : ''} kind-${esc(ev.item.kind || 'personal_event')} ${isCompleted ? 'is-completed' : ''} ${isPast ? 'is-past' : ''}`;
    card.title = `${ev.item.title} (${ev.item.temporal_kind === 'instant' ? ev.startText : `${ev.startText}–${ev.endText}`})`;
    card.style.setProperty('--ev-bg', pal.bg);
    card.style.setProperty('--ev-border', pal.border);
    card.style.setProperty('--ev-accent', pal.accent);
    card.style.setProperty('--ev-ink', pal.ink);
    card.style.top = `${Math.round(top)}px`;
    card.style.height = `${Math.round(height)}px`;

    const colW = 100 / (ev._totalCols || 1);
    card.style.left = `calc(${ev._col * colW}% + 2px)`;
    card.style.width = `calc(${colW}% - 4px)`;
    card.dataset.itemId = ev.item.id;
    const rawLessonId = ev.item.source?.lesson_id || (String(ev.item.id || '').startsWith('lesson:') ? String(ev.item.id).split(':')[1] : '');
    if (rawLessonId) card.dataset.lessonId = String(rawLessonId);
    card.setAttribute('role', 'button');
    card.setAttribute('tabindex', '0');

    const timeLabel = ev.item.temporal_kind === 'instant'
      ? ev.startText
      : `${ev.startText}–${ev.endText}`;
    const hasReminders = Array.isArray(ev.item.reminders) && ev.item.reminders.length > 0;
    const isRecurring = Boolean(ev.item.source?.series_id || ev.item.kind === 'series_occurrence');
    const subText = ev.item.subtitle || ev.item.source?.goal || calendarById(ev.item.calendar_id)?.name || '';

    card.innerHTML = `
      <div class="ts4-event-top">
        <span class="ts4-event-time">${esc(timeLabel)}</span>
        <span class="ts4-event-icons">
          <i class="ph ${esc(meta.icon)}"></i>
          ${isRecurring ? '<i class="ph ph-arrows-clockwise" title="Повторяющееся"></i>' : ''}
          ${hasReminders ? '<i class="ph ph-bell" title="Есть напоминание"></i>' : ''}
        </span>
      </div>
      <div class="ts4-event-title">${esc(ev.item.title)}</div>
      ${subText ? `<div class="ts4-event-sub">${esc(subText)}</div>` : ''}
      ${ev.item.capabilities?.resizable && height >= 34 ? '<div class="ts4-event-resize" data-resize></div>' : ''}
    `;

    let pointerMoved = false;
    card.addEventListener('click', e => {
      if (pointerMoved) {
        pointerMoved = false;
        return;
      }
      e.stopPropagation();
      openQuickPeek(ev.item, card);
    });
    card.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openQuickPeek(ev.item, card);
      }
    });

    if (ev.item.capabilities?.movable || ev.item.capabilities?.resizable) {
      setupCardDragAndResize(card, ev, dayIso, () => { pointerMoved = true; });
    }

    return card;
  }

  function buildDayTimedEvents(dayIso) {
    const timed = [];
    const allday = [];
    visibleItems().forEach(item => {
      if (!itemCoversDay(item, dayIso)) return;
      if (item.temporal_kind === 'all_day' || (!item.start_at && item.start_date)) {
        allday.push(item);
        return;
      }
      const s = itemLocalParts(item.start_at);
      if (!s) return;
      const e = item.end_at ? itemLocalParts(item.end_at) : null;
      const startMin = s.mins;
      const endMin = e && e.dateIso === dayIso ? Math.max(startMin + 25, e.mins) : Math.min(24 * 60, startMin + 45);
      if (endMin <= state.startHour * 60 || startMin >= state.endHour * 60) return;
      timed.push({
        item,
        startMin,
        endMin,
        startText: s.timeText,
        endText: e ? e.timeText : formatTimeFromMins(endMin)
      });
    });
    return { timed: assignColumns(timed), allday };
  }

  function renderPillEvent(item) {
    const pal = itemColors(item);
    const meta = itemBadgeMeta(item);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ts4-pill-event';
    btn.style.setProperty('--ev-bg', pal.bg);
    btn.style.setProperty('--ev-border', pal.border);
    btn.style.setProperty('--ev-accent', pal.accent);
    btn.style.setProperty('--ev-ink', pal.ink);
    btn.title = item.title;
    const p = itemLocalParts(item.start_at);
    const timePrefix = p && item.temporal_kind !== 'all_day' ? `${p.timeText} ` : '';
    btn.innerHTML = `<i class="ph ${esc(meta.icon)}" style="font-size:12px;flex-shrink:0;"></i><span>${esc(timePrefix + item.title)}</span>`;
    btn.addEventListener('click', e => {
      e.stopPropagation();
      openQuickPeek(item, btn);
    });
    return btn;
  }

  /* Drag-Create on Empty Grid + Move & Resize (touch waits cleanly for stationary tap) */
  function setupColumnSlotCreation(colEl, dayIso) {
    colEl.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('.ts4-event')) return;
      const isTouch = e.pointerType === 'touch';
      const scroller = colEl.closest('[data-grid-scroll], .ts4-grid-scroll');
      const startScrollTop = scroller ? scroller.scrollTop : 0;
      const startedAt = performance.now();
      const sx = e.clientX, sy = e.clientY;
      const rect = colEl.getBoundingClientRect();
      const pxPerMin = state.hourHeight / 60;
      const startY = e.clientY - rect.top;
      const rawStartMin = state.startHour * 60 + startY / pxPerMin;
      const snapStart = Math.max(state.startHour * 60, Math.min(state.endHour * 60 - 15, Math.floor(rawStartMin / 15) * 15));
      let snapEnd = Math.min(state.endHour * 60, snapStart + 60);
      let moved = false;

      const preview = document.createElement('div');
      preview.className = 'ts4-drag-preview';
      preview.textContent = `${formatTimeFromMins(snapStart)}–${formatTimeFromMins(Math.min(23 * 60 + 59, snapEnd))}`;

      function updatePreview() {
        preview.style.top = `${Math.round((snapStart - state.startHour * 60) * pxPerMin)}px`;
        preview.style.height = `${Math.max(20, Math.round((snapEnd - snapStart) * pxPerMin))}px`;
        preview.textContent = `${formatTimeFromMins(snapStart)}–${formatTimeFromMins(Math.min(23 * 60 + 59, snapEnd))}`;
      }

      function onMove(mv) {
        if (isTouch) return;
        if (Math.abs(mv.clientY - e.clientY) > 6) {
          moved = true;
          if (!preview.parentNode) colEl.appendChild(preview);
        }
        if (!moved) return;
        const curY = Math.max(0, Math.min(rect.height, mv.clientY - rect.top));
        const curMin = state.startHour * 60 + curY / pxPerMin;
        const snapped = Math.max(snapStart + 30, Math.min(state.endHour * 60, Math.ceil(curMin / 15) * 15));
        snapEnd = snapped;
        updatePreview();
      }

      function onUp(up) {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        if (isTouch) {
          preview.remove();
          const dist = Math.hypot(up.clientX - sx, up.clientY - sy);
          const sDelta = scroller ? Math.abs(scroller.scrollTop - startScrollTop) : 0;
          if (dist > 9 || sDelta > 6 || performance.now() - startedAt > 450) return;
        }
        if (!moved) {
          updatePreview();
          colEl.appendChild(preview);
        }
        const anchorRect = preview.getBoundingClientRect();
        preview.remove();
        window.setTimeout(() => {
          openQuickComposer({
            getBoundingClientRect: () => anchorRect
          }, {
            kind: 'event',
            date: dayIso,
            start: formatTimeFromMins(snapStart),
            end: formatTimeFromMins(Math.min(23 * 60 + 59, Math.max(snapStart + 30, snapEnd)))
          });
        }, 0);
      }

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });

    // Drop task card from Inbox onto grid slot
    colEl.addEventListener('dragover', e => {
      if (e.dataTransfer.types.includes('application/x-timespace-task')) {
        e.preventDefault();
        colEl.classList.add('is-drop-target');
      }
    });
    colEl.addEventListener('dragleave', () => colEl.classList.remove('is-drop-target'));
    colEl.addEventListener('drop', async e => {
      colEl.classList.remove('is-drop-target');
      const taskId = e.dataTransfer.getData('application/x-timespace-task');
      if (!taskId) return;
      e.preventDefault();
      const rect = colEl.getBoundingClientRect();
      const pxPerMin = state.hourHeight / 60;
      const startMin = Math.max(state.startHour * 60, Math.min(state.endHour * 60 - 60, Math.floor((state.startHour * 60 + (e.clientY - rect.top) / pxPerMin) / 15) * 15));
      const endMin = Math.min(23 * 60 + 45, startMin + 45);
      try {
        await api(`/api/timespace/tasks/${taskId}/blocks`, {
          method: 'POST',
          body: {
            start_local: `${dayIso}T${formatTimeFromMins(startMin)}`,
            end_local: `${dayIso}T${formatTimeFromMins(endMin)}`,
            timezone: viewerZone(),
            idempotency_key: uuidKey()
          }
        });
        showToast('Задача запланирована в расписание', { type: 'success' });
        await loadAll();
      } catch (err) {
        showToast(err.message, { type: 'error' });
      }
    });
  }

  function setupCardDragAndResize(card, ev, dayIso, markDragged) {
    card.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.pointerType === 'touch') return;
      const isResize = Boolean(e.target.closest('[data-resize]'));
      if (isResize && !ev.item.capabilities?.resizable) return;
      if (!isResize && !ev.item.capabilities?.movable) return;

      const colsWrap = card.closest('[data-week-cols]') || card.closest('[data-day-col-wrap]');
      const colEls = $$('[data-day-col]', colsWrap || root);
      const startX = e.clientX;
      const startY = e.clientY;
      const pxPerMin = state.hourHeight / 60;
      const duration = Math.max(25, ev.endMin - ev.startMin);
      const origStart = ev.startMin;
      const origEnd = ev.endMin;
      let targetDay = dayIso;
      let nextStart = origStart;
      let nextEnd = origEnd;
      let activeDrag = false;

      function onMove(mv) {
        if (!activeDrag && (Math.abs(mv.clientX - startX) > 6 || Math.abs(mv.clientY - startY) > 6)) {
          activeDrag = true;
          card.classList.add('is-dragging');
          markDragged();
        }
        if (!activeDrag) return;
        const deltaMins = Math.round((mv.clientY - startY) / pxPerMin / 15) * 15;
        if (isResize) {
          nextEnd = Math.max(origStart + 15, Math.min(24 * 60 - 1, origEnd + deltaMins));
          card.style.height = `${Math.max(22, Math.round((nextEnd - origStart) * pxPerMin - 2))}px`;
        } else {
          nextStart = Math.max(state.startHour * 60, Math.min(state.endHour * 60 - duration, origStart + deltaMins));
          nextEnd = nextStart + duration;
          card.style.top = `${Math.round((nextStart - state.startHour * 60) * pxPerMin + 1)}px`;
          colEls.forEach(c => {
            const r = c.getBoundingClientRect();
            if (mv.clientX >= r.left && mv.clientX <= r.right) {
              targetDay = c.dataset.dayCol;
            }
          });
        }
      }

      async function onUp() {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        card.classList.remove('is-dragging');
        if (!activeDrag) return;
        if (targetDay === dayIso && nextStart === origStart && nextEnd === origEnd) {
          renderAll();
          return;
        }
        try {
          await commitItemMove(ev.item, dayIso, origStart, origEnd, targetDay, nextStart, nextEnd);
        } catch (err) {
          showToast(err.message || 'Конфликт версии при перемещении', { type: 'error' });
          await loadAll();
        }
      }

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });
  }

  async function commitItemMove(item, oldDay, oldStart, oldEnd, newDay, newStart, newEnd) {
    const src = item.source || {};
    const z = viewerZone();
    const startLocal = `${newDay}T${formatTimeFromMins(newStart)}`;
    const endLocal = `${newDay}T${formatTimeFromMins(newEnd)}`;
    const oldStartLocal = `${oldDay}T${formatTimeFromMins(oldStart)}`;
    const oldEndLocal = `${oldDay}T${formatTimeFromMins(oldEnd)}`;

    if (item.kind === 'personal_event' && !src.series_id) {
      const id = src.id || item.id.replace(/\D+/g, '');
      const res = await api(`/api/timespace/events/${id}`, {
        method: 'PATCH',
        body: { revision: src.revision, start_local: startLocal, end_local: endLocal, timezone: z }
      });
      const freshRev = res.item?.revision || (src.revision + 1);
      await loadAll();
      showToast('Событие перенесено', {
        type: 'success',
        onUndo: async () => {
          await api(`/api/timespace/events/${id}`, {
            method: 'PATCH',
            body: { revision: freshRev, start_local: oldStartLocal, end_local: oldEndLocal, timezone: z }
          });
          await loadAll();
        }
      });
      return;
    }

    if (src.series_id) {
      const choice = await openConfirmDialog({
        title: 'Перенос повторяющегося занятия',
        copy: `Как применить новое время (${formatDateHuman(newDay, false)}, ${formatTimeFromMins(newStart)}–${formatTimeFromMins(newEnd)})?`,
        submitLabel: 'Применить',
        danger: false,
        choices: [
          { value: 'this', label: 'Только это занятие', hint: 'Остальные повторения останутся по прежнему графику' },
          { value: 'future', label: 'Это и все следующие' }
        ]
      });
      if (!choice.confirmed) {
        renderAll();
        return;
      }
      const scope = choice.choice || 'this';
      await api(`/api/timespace/series/${src.series_id}/exceptions`, {
        method: 'POST',
        body: {
          occurrence_key: src.occurrence_key,
          action: 'move',
          scope,
          series_revision: src.series_revision,
          exception_revision: src.exception_revision,
          start_local: startLocal,
          duration_minutes: newEnd - newStart,
          local_time: formatTimeFromMins(newStart),
          timezone: z
        }
      });
      await loadAll();
      showToast('Повторяющееся событие обновлено', {
        type: 'success',
        onUndo: async () => {
          const refreshed = state.items.find(x => x.source?.series_id === src.series_id && x.source?.occurrence_key === src.occurrence_key);
          await api(`/api/timespace/series/${src.series_id}/exceptions`, {
            method: 'POST',
            body: {
              occurrence_key: src.occurrence_key,
              action: 'move',
              scope,
              series_revision: refreshed?.source?.series_revision || src.series_revision,
              exception_revision: refreshed?.source?.exception_revision,
              start_local: oldStartLocal,
              duration_minutes: oldEnd - oldStart,
              local_time: formatTimeFromMins(oldStart),
              timezone: z
            }
          });
          await loadAll();
        }
      });
      return;
    }

    if (item.kind === 'study_session') {
      const id = src.id || item.id.replace(/\D+/g, '');
      const res = await api(`/api/timespace/study-sessions/${id}`, {
        method: 'PATCH',
        body: { revision: src.revision, start_local: startLocal, end_local: endLocal, timezone: z }
      });
      const freshRev = res.revision || (src.revision + 1);
      await loadAll();
      showToast('Сессия подготовки перенесена', {
        type: 'success',
        onUndo: async () => {
          await api(`/api/timespace/study-sessions/${id}`, {
            method: 'PATCH',
            body: { revision: freshRev, start_local: oldStartLocal, end_local: oldEndLocal, timezone: z }
          });
          await loadAll();
        }
      });
      return;
    }

    if (item.kind === 'planned_task_block') {
      const id = src.id || item.id.replace(/\D+/g, '');
      const res = await api(`/api/timespace/blocks/${id}`, {
        method: 'PATCH',
        body: { revision: src.revision, start_local: startLocal, end_local: endLocal, timezone: z }
      });
      const freshRev = res.revision || (src.revision + 1);
      await loadAll();
      showToast('Слот задачи перенесён', {
        type: 'success',
        onUndo: async () => {
          await api(`/api/timespace/blocks/${id}`, {
            method: 'PATCH',
            body: { revision: freshRev, start_local: oldStartLocal, end_local: oldEndLocal, timezone: z }
          });
          await loadAll();
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     10. FOUR CALENDAR VIEWS + TIME LENS
     ------------------------------------------------------------------------ */
  function renderWeekView() {
    const weekHead = $('[data-week-head]');
    const allDayRow = $('[data-allday]');
    const timeAxis = $('[data-time-axis]');
    const weekCols = $('[data-week-cols]');
    if (!weekHead || !timeAxis || !weekCols) return;

    root.style.setProperty('--ts-hour', `${state.hourHeight}px`);
    const ws = startOfWeek(state.focusedDate);
    const days = Array.from({ length: 7 }, (_, i) => addDays(ws, i));

    weekHead.innerHTML = `<div class="ts4-axis-corner">${esc(ZONE_LABELS[viewerZone()]?.slice(0, 3).toUpperCase() || 'TZ')}</div>` + days.map((iso, idx) => {
      const d = parseIsoDate(iso);
      const cls = [
        'ts4-day-head',
        idx >= 5 ? 'is-weekend' : '',
        iso === state.today ? 'is-today' : '',
        iso === state.focusedDate ? 'is-focused' : ''
      ].filter(Boolean).join(' ');
      return `
        <div class="${cls}" data-focus-day="${iso}">
          <span class="ts4-day-head-dow">${WEEKDAYS_SHORT[idx]}</span>
          <span class="ts4-day-head-num">${d.getUTCDate()}</span>
        </div>
      `;
    }).join('');

    $$('[data-focus-day]', weekHead).forEach(h => {
      h.addEventListener('click', () => {
        state.focusedDate = h.dataset.focusDay;
        state.view = 'day';
        renderAll();
      });
    });

    const dayBundles = days.map(iso => buildDayTimedEvents(iso));
    const hasAllDay = dayBundles.some(b => b.allday.length > 0);
    if (allDayRow) {
      allDayRow.hidden = !hasAllDay;
      if (hasAllDay) {
        allDayRow.innerHTML = '<div class="ts4-allday-label">Весь день</div>';
        dayBundles.forEach((b, idx) => {
          const cell = document.createElement('div');
          cell.className = `ts4-allday-cell ${idx >= 5 ? 'is-weekend' : ''}`;
          b.allday.slice(0, 2).forEach(it => cell.appendChild(renderPillEvent(it)));
          if (b.allday.length > 2) {
            const moreBtn = document.createElement('button');
            moreBtn.type = 'button';
            moreBtn.className = 'ts4-overflow-btn';
            moreBtn.textContent = `+${b.allday.length - 2} ещё`;
            moreBtn.addEventListener('click', () => openDayOverflowPopover(days[idx], b.allday, moreBtn));
            cell.appendChild(moreBtn);
          }
          allDayRow.appendChild(cell);
        });
      }
    }

    const totalHours = state.endHour - state.startHour;
    timeAxis.innerHTML = Array.from({ length: totalHours }, (_, i) => {
      const h = state.startHour + i;
      return `<div class="ts4-hour-label">${String(h).padStart(2, '0')}:00</div>`;
    }).join('');

    weekCols.innerHTML = '';
    const colHeight = totalHours * state.hourHeight;
    weekCols.style.height = `${colHeight}px`;

    days.forEach((iso, idx) => {
      const col = document.createElement('div');
      col.className = `ts4-day-col ${idx >= 5 ? 'is-weekend' : ''} ${iso === state.today ? 'is-today' : ''}`;
      col.dataset.dayCol = iso;
      col.style.height = `${colHeight}px`;
      setupColumnSlotCreation(col, iso);
      dayBundles[idx].timed.forEach(ev => col.appendChild(buildEventCard(ev, iso)));
      weekCols.appendChild(col);
    });
  }

  function renderDayView() {
    const host = $('[data-view-content]');
    if (!host) return;
    root.style.setProperty('--ts-hour', `${state.hourHeight}px`);
    const iso = state.focusedDate;
    const bundle = buildDayTimedEvents(iso);
    const allTodayItems = [...bundle.allday, ...bundle.timed.map(t => t.item)];

    const dayTasks = state.tasks
      .filter(t => t.status !== 'archived' && (t.planned_on === iso || (!t.planned_on && t.status === 'active')))
      .sort((a, b) => (b.planned_on === iso ? 1 : 0) - (a.planned_on === iso ? 1 : 0))
      .slice(0, 6);
    const deadlinesAndLessons = visibleItems().filter(it => (it.kind === 'homework_deadline' || it.kind === 'official_lesson') && itemCoversDay(it, iso) || (it.kind === 'homework_deadline' && it.start_at && itemLocalParts(it.start_at)?.dateIso >= iso)).slice(0, 4);

    let occupiedMins = 0;
    bundle.timed.forEach(ev => { occupiedMins += Math.max(0, ev.endMin - ev.startMin); });
    const nextItem = bundle.timed.find(ev => iso > state.today || (iso === state.today && ev.endMin >= nowPartsInZone().minutesOfDay));

    const totalHours = state.endHour - state.startHour;
    const colHeight = totalHours * state.hourHeight;

    host.innerHTML = `
      <div class="ts4-day-studio">
        <div class="ts4-day-main">
          <section class="ts4-day-hero">
            <div class="ts4-day-hero-info">
              <span class="ts4-day-eyebrow"><i class="ph ph-sun-horizon"></i> ${iso === state.today ? 'Сегодняшний фокус' : 'План на день'}</span>
              <h2>${esc(formatDateHuman(iso, true))}</h2>
              <div class="ts4-day-hero-meta">
                <span class="ts4-badge ts4-badge--lesson">${allTodayItems.length} ${pluralRu(allTodayItems.length, ['запись', 'записи', 'записей'])}</span>
                <span class="ts4-badge ts4-badge--neutral">${esc(formatDurationShort(occupiedMins))} занято</span>
                ${nextItem ? `<span class="ts4-badge ts4-badge--study">Далее в ${esc(nextItem.startText)}: ${esc(nextItem.item.title)}</span>` : ''}
              </div>
            </div>
            <div class="ts4-day-hero-side">
              <button type="button" class="ts4-btn ts4-btn--primary ts4-btn--sm" data-day-quick-add><i class="ph ph-plus"></i>Добавить в день</button>
            </div>
          </section>

          <section class="ts4-day-timeline-card">
            ${bundle.allday.length ? `<div class="ts4-day-allday-strip" data-day-allday><span style="font-size:11.5px;font-weight:700;color:var(--ts-muted);margin-right:4px;">Весь день:</span></div>` : ''}
            ${!allTodayItems.length ? `<div class="ts4-day-empty-slot">
              <div class="ts4-empty ts4-empty--compact">
                ${renderEmptySvg('calendar')}
                <h4>День пока свободен</h4>
                <p>Нажми на любое время на шкале ниже или добавь блок подготовки в один клик.</p>
                <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;">
                  <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--sm" data-day-preset="study"><i class="ph ph-book-open"></i>+ Подготовка 45 мин</button>
                  <button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--sm" data-day-preset="event"><i class="ph ph-calendar-plus"></i>+ Событие</button>
                </div>
              </div>
            </div>` : ''}
            <div class="ts4-day-timeline-wrap">
              <div class="ts4-time-axis">
                ${Array.from({ length: totalHours }, (_, i) => `<div class="ts4-hour-label">${String(state.startHour + i).padStart(2, '0')}:00</div>`).join('')}
              </div>
              <div class="ts4-day-col-wrap" data-day-col-wrap style="position:relative;height:${colHeight}px;">
                <div class="ts4-day-col ${iso === state.today ? 'is-today' : ''}" data-day-col="${iso}" style="height:${colHeight}px;"></div>
                <div class="ts4-now-marker" data-day-now-marker hidden>
                  <span class="ts4-day-now-badge" data-day-now-badge></span>
                  <span class="ts4-now-line"></span>
                </div>
              </div>
            </div>
          </section>
        </div>

        <aside class="ts4-day-rail">
          <section class="ts4-studio-card">
            <div class="ts4-studio-card-head">
              <h3>Задачи дня</h3>
              <button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-action="new-task"><i class="ph ph-plus"></i>Задача</button>
            </div>
            ${dayTasks.length ? dayTasks.map(t => {
              const done = t.status === 'completed';
              const checks = Array.isArray(t.checklist) ? t.checklist : [];
              return `<div class="ts4-day-focus-item" data-day-task="${esc(t.id)}">
                <div style="display:flex;align-items:center;gap:9px;min-width:0;">
                  <button type="button" class="ts4-task-check ${done ? 'is-done' : ''}" data-day-task-toggle="${esc(t.id)}"></button>
                  <div style="min-width:0;">
                    <strong style="${done ? 'text-decoration:line-through;color:var(--ts-muted);' : ''}">${esc(t.title)}</strong>
                    <small>${t.planned_on === iso ? 'В плане на день' : 'Из входящих'}${checks.length ? ` · чек-лист ${checks.filter(c => c.done).length}/${checks.length}` : ''}</small>
                  </div>
                </div>
                <i class="ph ph-caret-right" style="color:var(--ts-muted);"></i>
              </div>`;
            }).join('') : '<p style="margin:0;font-size:12.5px;color:var(--ts-muted);">Нет невыполненных дел на этот день.</p>'}
          </section>

          <section class="ts4-studio-card">
            <div class="ts4-studio-card-head">
              <h3>Ближайшие уроки и ДЗ</h3>
            </div>
            ${deadlinesAndLessons.length ? deadlinesAndLessons.map(it => {
              const p = itemLocalParts(it.start_at);
              return `<div class="ts4-day-focus-item" data-day-focus-item="${esc(it.id)}">
                <div style="min-width:0;">
                  <strong>${esc(it.title)}</strong>
                  <small>${p ? `${formatDateHuman(p.dateIso, false)} · ${p.timeText}` : ''}</small>
                </div>
                <span class="ts4-badge ${itemBadgeMeta(it).badgeClass}">${it.kind === 'homework_deadline' ? 'ДЗ' : 'Урок'}</span>
              </div>`;
            }).join('') : '<p style="margin:0;font-size:12.5px;color:var(--ts-muted);">Срочных дедлайнов на горизонте нет.</p>'}
          </section>
        </aside>
      </div>
    `;

    const allDayStrip = $('[data-day-allday]', host);
    if (allDayStrip) {
      bundle.allday.forEach(it => {
        const pill = renderPillEvent(it);
        pill.style.width = 'auto';
        allDayStrip.appendChild(pill);
      });
    }

    const col = $('[data-day-col]', host);
    if (col) {
      setupColumnSlotCreation(col, iso);
      bundle.timed.forEach(ev => col.appendChild(buildEventCard(ev, iso)));
    }

    const qaBtn = $('[data-day-quick-add]', host);
    if (qaBtn) {
      qaBtn.addEventListener('click', () => openQuickComposer(qaBtn, { kind: 'event', date: iso, start: '16:00', end: '17:00' }));
    }
    $$('[data-day-preset]', host).forEach(btn => {
      btn.addEventListener('click', () => {
        const isStudy = btn.dataset.dayPreset === 'study';
        openQuickComposer(btn, { kind: isStudy ? 'study' : 'event', date: iso, start: '16:00', end: isStudy ? '16:45' : '17:00' });
      });
    });
    $$('[data-day-task-toggle]', host).forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        toggleTaskComplete(btn.dataset.dayTaskToggle);
      });
    });
    $$('[data-day-task]', host).forEach(row => {
      row.addEventListener('click', e => {
        if (e.target.closest('button')) return;
        const task = state.tasks.find(x => String(x.id) === String(row.dataset.dayTask));
        if (task) openTaskModal(task);
      });
    });
    $$('[data-day-focus-item]', host).forEach(row => {
      row.addEventListener('click', () => {
        const item = state.items.find(x => String(x.id) === String(row.dataset.dayFocusItem));
        if (item) openQuickPeek(item, row);
      });
    });
  }

  function renderMonthView() {
    const host = $('[data-view-content]');
    if (!host) return;
    const ms = startOfMonth(state.focusedDate);
    const offset = (parseIsoDate(ms).getUTCDay() + 6) % 7;
    const start = addDays(ms, -offset);
    const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));

    host.innerHTML = `
      <div class="ts4-month-shell">
        <div class="ts4-month-weekdays">
          ${WEEKDAYS_SHORT.map((d, i) => `<span class="${i >= 5 ? 'is-weekend' : ''}">${d}</span>`).join('')}
        </div>
        <div class="ts4-month-grid" data-month-grid></div>
      </div>
    `;

    const grid = $('[data-month-grid]', host);
    const vItems = visibleItems();
    cells.forEach((iso, idx) => {
      const outside = iso.slice(0, 7) !== ms.slice(0, 7);
      const isWeekend = idx % 7 >= 5;
      const dayItems = vItems.filter(it => itemCoversDay(it, iso));
      const cell = document.createElement('div');
      cell.className = `ts4-month-cell ${outside ? 'is-outside' : ''} ${isWeekend ? 'is-weekend' : ''} ${iso === state.today ? 'is-today' : ''}`;
      cell.innerHTML = `
        <div class="ts4-month-cell-head">
          <button type="button" class="ts4-month-date" data-month-day="${iso}">${Number(iso.slice(8, 10))}</button>
          <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost ts4-month-add" data-month-add="${iso}" aria-label="Добавить на ${iso}"><i class="ph ph-plus"></i></button>
        </div>
        <div class="ts4-month-items" data-month-items></div>
      `;
      const itemsHost = $('[data-month-items]', cell);
      dayItems.slice(0, 3).forEach(it => itemsHost.appendChild(renderPillEvent(it)));
      if (dayItems.length > 3) {
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'ts4-overflow-btn';
        more.textContent = `+${dayItems.length - 3} ещё`;
        more.addEventListener('click', e => {
          e.stopPropagation();
          openDayOverflowPopover(iso, dayItems, more);
        });
        itemsHost.appendChild(more);
      }
      grid.appendChild(cell);
    });

    $$('[data-month-day]', grid).forEach(btn => {
      btn.addEventListener('click', () => {
        state.focusedDate = btn.dataset.monthDay;
        state.view = 'day';
        renderAll();
      });
    });
    $$('[data-month-add]', grid).forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        openQuickComposer(btn, { kind: 'event', date: btn.dataset.monthAdd, start: '16:00', end: '17:00' });
      });
    });
  }

  function openDayOverflowPopover(dayIso, items, anchorEl) {
    const pop = $('[data-overflow-popover]');
    if (!pop) return;
    pop.innerHTML = `
      <div class="ts4-popover-sheet-grip" aria-hidden="true"><span></span></div>
      <div class="ts4-overflow-head">
        <strong>${esc(formatDateHuman(dayIso, true))}</strong>
        <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-of-close aria-label="Закрыть"><i class="ph ph-x"></i></button>
      </div>
      <div class="ts4-overflow-list" data-of-list></div>
    `;
    const list = $('[data-of-list]', pop);
    items.forEach(it => list.appendChild(renderPillEvent(it)));
    $('[data-of-close]', pop).addEventListener('click', () => closePopover(pop));
    openPopover(pop, anchorEl, { placement: 'bottom-start' });
  }

  function renderAgendaView() {
    const host = $('[data-view-content]');
    if (!host) return;
    const entriesWithKeys = [];
    visibleItems().forEach(it => {
      if (it.kind === 'personal_task') return;
      const p = itemLocalParts(it.start_at);
      const key = p ? p.dateIso : it.start_date;
      if (!key || key < state.focusedDate) return;
      const sortMin = it.temporal_kind === 'all_day' ? -1 : (p ? p.mins : 0);
      entriesWithKeys.push({ item: it, parts: p, key, sortMin });
    });

    entriesWithKeys.sort((a, b) => a.key.localeCompare(b.key) || a.sortMin - b.sortMin);
    const grouped = new Map();
    entriesWithKeys.forEach(entry => {
      if (!grouped.has(entry.key)) grouped.set(entry.key, []);
      grouped.get(entry.key).push(entry);
    });

    if (!grouped.size) {
      host.innerHTML = `<div class="ts4-empty">
        ${renderEmptySvg('calendar')}
        <h4>В ленте на этот период пусто</h4>
        <p>Запланируй событие, тренировку или подготовку к экзамену — все ближайшие ориентиры появятся здесь.</p>
        <div style="display:flex;gap:8px;">
          <button type="button" class="ts4-btn ts4-btn--primary ts4-btn--sm" data-agenda-add><i class="ph ph-plus"></i>Создать событие</button>
          <button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--sm" data-action="next">Следующий период</button>
        </div>
      </div>`;
      const addBtn = $('[data-agenda-add]', host);
      if (addBtn) addBtn.addEventListener('click', () => openQuickComposer(addBtn, { date: state.focusedDate }));
      return;
    }

    host.innerHTML = `<div class="ts4-agenda-shell">${Array.from(grouped.entries()).map(([dayIso, entries]) => `
      <section class="ts4-agenda-group ${dayIso === state.today ? 'is-today' : ''}">
        <header class="ts4-agenda-group-head">
          <strong>${dayIso === state.today ? 'Сегодня · ' : ''}${esc(formatDateHuman(dayIso, true))}</strong>
          <span>${entries.length} ${pluralRu(entries.length, ['событие', 'события', 'событий'])}</span>
        </header>
        <div class="ts4-agenda-rows">
          ${entries.map(({ item, parts }) => {
            const pal = itemColors(item);
            const meta = itemBadgeMeta(item);
            const endP = item.end_at ? itemLocalParts(item.end_at) : null;
            const timeTxt = item.temporal_kind === 'all_day' ? 'Весь день' : (parts && endP ? `${parts.timeText}–${endP.timeText}` : (parts ? parts.timeText : '—'));
            return `<div class="ts4-agenda-row" data-agenda-item="${esc(item.id)}">
              <div class="ts4-agenda-time">${esc(timeTxt)}</div>
              <div class="ts4-agenda-main">
                <span class="ts4-agenda-bar" style="background:${esc(pal.accent)}"></span>
                <div class="ts4-agenda-title-wrap">
                  <div class="ts4-agenda-title">${esc(item.title)}</div>
                  ${item.subtitle ? `<div class="ts4-agenda-sub">${esc(item.subtitle)}</div>` : ''}
                </div>
              </div>
              <span class="ts4-badge ${meta.badgeClass}"><i class="ph ${meta.icon}"></i>${esc(meta.label)}</span>
            </div>`;
          }).join('')}
        </div>
      </section>
    `).join('')}</div>`;

    $$('[data-agenda-item]', host).forEach(row => {
      row.addEventListener('click', () => {
        const it = state.items.find(x => String(x.id) === String(row.dataset.agendaItem));
        if (it) openQuickPeek(it, row);
      });
    });
  }

  function renderTimeLens() {
    const lens = $('[data-time-lens]');
    const trigger = $('[data-action="time-lens"]');
    if (!lens || !trigger) return;
    trigger.setAttribute('aria-expanded', state.lensOpen ? 'true' : 'false');
    trigger.classList.toggle('is-active', state.lensOpen);
    lens.hidden = !state.lensOpen;
    if (!state.lensOpen) return;

    const ws = startOfWeek(state.focusedDate);
    const weekDays = Array.from({ length: 7 }, (_, i) => addDays(ws, i));
    const vItems = visibleItems();
    const periodItems = vItems.filter(it => {
      const p = itemLocalParts(it.start_at);
      const d = p ? p.dateIso : it.start_date;
      return d && d >= weekDays[0] && d <= weekDays[6];
    });

    let plannedSumMins = 0;
    const intervalsByDay = new Map(weekDays.map(d => [d, []]));
    const byKindMins = { official_lesson: 0, study_session: 0, planned_task_block: 0, personal_event: 0 };
    let lessonCount = 0;
    let deadlineCount = 0;

    periodItems.forEach(it => {
      if (it.kind === 'official_lesson') lessonCount++;
      if (it.kind === 'homework_deadline') deadlineCount++;
      if (it.temporal_kind !== 'interval' || !it.start_at || !it.end_at) return;
      const s = itemLocalParts(it.start_at);
      const e = itemLocalParts(it.end_at);
      if (!s || !e || s.dateIso !== e.dateIso) return;
      const dur = Math.max(0, e.mins - s.mins);
      plannedSumMins += dur;
      if (intervalsByDay.has(s.dateIso)) intervalsByDay.get(s.dateIso).push([s.mins, e.mins]);
      const bucket = byKindMins[it.kind] != null ? it.kind : 'personal_event';
      byKindMins[bucket] += dur;
    });

    // Interval merge for honest unique occupied hours
    let uniqueOccupiedMins = 0;
    const dayTotals = weekDays.map(d => {
      const segs = (intervalsByDay.get(d) || []).sort((a, b) => a[0] - b[0]);
      const merged = [];
      segs.forEach(([a, b]) => {
        if (!merged.length || a > merged[merged.length - 1][1]) merged.push([a, b]);
        else merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], b);
      });
      const sum = merged.reduce((acc, [a, b]) => acc + (b - a), 0);
      uniqueOccupiedMins += sum;
      return sum;
    });

    const maxDayMins = Math.max(120, ...dayTotals);
    const totalStudyHours = 7 * 12 * 60; // 09:00..21:00 nominal daytime focus pool
    const freeFocusMins = Math.max(0, totalStudyHours - uniqueOccupiedMins);
    const totalCatMins = Math.max(1, Object.values(byKindMins).reduce((a, b) => a + b, 0));

    lens.innerHTML = `
      <div class="ts4-lens-grid">
        <div class="ts4-lens-stat">
          <small>Уникальная занятость</small>
          <strong>${esc(formatDurationShort(uniqueOccupiedMins))}</strong>
          <span>${plannedSumMins > uniqueOccupiedMins ? `С учётом наложений (${esc(formatDurationShort(plannedSumMins))} сумм.)` : 'Без пересечений'}</span>
        </div>
        <div class="ts4-lens-stat">
          <small>Свободный дневной ресурс</small>
          <strong>${esc(formatDurationShort(freeFocusMins))}</strong>
          <span>Окна 09:00–21:00 за неделю</span>
        </div>
        <div class="ts4-lens-stat">
          <small>Уроки с наставником</small>
          <strong>${lessonCount}</strong>
          <span>Официальные занятия</span>
        </div>
        <div class="ts4-lens-stat">
          <small>Активные дедлайны ДЗ</small>
          <strong>${deadlineCount}</strong>
          <span>Требуют внимания на неделе</span>
        </div>
        <div class="ts4-lens-bars">
          <div class="ts4-lens-bars-head"><span>Ритм по дням недели</span><span>пик ${esc(formatDurationShort(maxDayMins))}</span></div>
          <div class="ts4-lens-minichart">
            ${dayTotals.map((m, idx) => {
              const hPct = Math.max(6, Math.round((m / maxDayMins) * 100));
              return `<div class="ts4-lens-bar-col" title="${WEEKDAYS_SHORT[idx]}: ${formatDurationShort(m)}">
                <div class="ts4-lens-bar-track"><div class="ts4-lens-bar-fill" style="height:${m ? hPct : 0}%"></div></div>
                <span>${WEEKDAYS_SHORT[idx]}</span>
              </div>`;
            }).join('')}
          </div>
        </div>
      </div>
      <div class="ts4-lens-footer">
        <div class="ts4-lens-legend">
          <span class="ts4-legend-item"><span class="ts4-layer-dot" style="background:var(--cat-lesson-accent)"></span>Уроки ${formatDurationShort(byKindMins.official_lesson)}</span>
          <span class="ts4-legend-item"><span class="ts4-layer-dot" style="background:var(--cat-study-accent)"></span>Подготовка ${formatDurationShort(byKindMins.study_session)}</span>
          <span class="ts4-legend-item"><span class="ts4-layer-dot" style="background:var(--cat-task-accent)"></span>Задачи ${formatDurationShort(byKindMins.planned_task_block)}</span>
          <span class="ts4-legend-item"><span class="ts4-layer-dot" style="background:#3b6ce8"></span>Личное ${formatDurationShort(byKindMins.personal_event)}</span>
        </div>
        <div class="ts4-lens-stack" aria-hidden="true">
          <span style="width:${(byKindMins.official_lesson / totalCatMins) * 100}%;background:var(--cat-lesson-accent);"></span>
          <span style="width:${(byKindMins.study_session / totalCatMins) * 100}%;background:var(--cat-study-accent);"></span>
          <span style="width:${(byKindMins.planned_task_block / totalCatMins) * 100}%;background:var(--cat-task-accent);"></span>
          <span style="width:${(byKindMins.personal_event / totalCatMins) * 100}%;background:#3b6ce8;"></span>
        </div>
        ${state.capped || state.loadError ? `<div class="ts4-lens-warn"><i class="ph ph-warning-circle"></i>${state.loadError ? esc(state.loadError) : 'Показаны первые 5000 записей диапазона'}</div>` : ''}
      </div>
    `;
  }

  function renderAll() {
    captureScrollAnchor();
    syncPeriodHeader();
    renderMiniCal();
    renderCalendarsAndLayers();
    renderInbox();
    updateNotifBadge();
    renderTimeLens();

    const weekWrap = $('[data-week-wrap]');
    const viewContent = $('[data-view-content]');
    if (state.view === 'week') {
      if (weekWrap) weekWrap.hidden = false;
      if (viewContent) viewContent.hidden = true;
      renderWeekView();
    } else {
      if (weekWrap) weekWrap.hidden = true;
      if (viewContent) viewContent.hidden = false;
      if (state.view === 'day') renderDayView();
      else if (state.view === 'month') renderMonthView();
      else renderAgendaView();
    }

    updateLiveTimeIndicators(new Date());
    restoreScrollAnchor();
  }

  /* ------------------------------------------------------------------------
     11. ADAPTIVE QUICK COMPOSER + FULL CONTEXT DIALOG
     ------------------------------------------------------------------------ */
  const qcPop = $('[data-quick-composer]');
  const qcForm = $('[data-qc-form]');
  const qcTitle = $('[data-qc-title]');
  let qcCalendarControl = null;

  function openQuickComposer(anchorEl, draft) {
    const d = Object.assign({
      kind: 'event',
      title: '',
      date: state.focusedDate,
      start: '16:00',
      end: '17:00',
      allDay: false,
      repeat: false,
      repeatFreq: 'weekly',
      priority: 'normal',
      calendarId: defaultCalendarId()
    }, draft || {});
    state.qcDraft = d;

    qcTitle.value = d.title;
    qcTitle.removeAttribute('aria-invalid');
    $('[data-qc-allday]').checked = Boolean(d.allDay);
    $('[data-qc-repeat]').checked = Boolean(d.repeat);

    const calSlot = $('[data-qc-calendar-slot]');
    calSlot.innerHTML = '';
    const calOptions = state.calendars.filter(c => !c.archived).map(c => ({
      value: c.id,
      label: c.name,
      color: (COLORS[c.color_token] || COLORS.violet).accent
    }));
    qcCalendarControl = createSelectControl({
      name: 'calendar_id',
      value: d.calendarId,
      compact: true,
      options: calOptions.length ? calOptions : [{ value: '', label: 'Основной календарь', color: '#6354dd' }],
      onChange: val => { state.qcDraft.calendarId = val; }
    });
    calSlot.appendChild(qcCalendarControl);

    syncQcUi();
    openPopover(qcPop, anchorEl, { placement: 'bottom-end', toggle: false });
    window.setTimeout(() => qcTitle.focus(), 30);
  }

  function syncQcUi() {
    const d = state.qcDraft;
    if (!d) return;
    $$('[data-qc-kind]').forEach(tab => {
      const act = tab.dataset.qcKind === d.kind;
      tab.classList.toggle('is-active', act);
      tab.setAttribute('aria-selected', act ? 'true' : 'false');
    });

    const isTask = d.kind === 'task';
    const isRem = d.kind === 'reminder';
    const isStudy = d.kind === 'study';

    $('[data-qc-date-label]').textContent = d.date === state.today ? 'Сегодня' : formatDateHuman(d.date, false);
    $('[data-qc-start-label]').textContent = d.start;
    $('[data-qc-end-label]').textContent = d.end;

    const sM = parseTimeToMins(d.start) || 0;
    const eM = parseTimeToMins(d.end) || 0;
    $('[data-qc-duration]').textContent = formatDurationShort(Math.max(15, eM - sM));

    $('[data-qc-time-pair]').hidden = isTask || d.allDay;
    $('[data-qc-end-btn]').hidden = isRem;
    $('[data-qc-duration]').hidden = isRem;
    $('[data-qc-allday-wrap]').hidden = isTask || isRem || isStudy;
    $('[data-qc-repeat-wrap]').hidden = isTask || isRem || isStudy;
    $('[data-qc-repeat-strip]').hidden = !(d.kind === 'event' && d.repeat);
    $('[data-qc-priority-strip]').hidden = !isTask;

    qcTitle.placeholder = isTask ? 'Что нужно сделать?' : (isRem ? 'О чём напомнить?' : (isStudy ? 'Тема подготовки…' : 'Название события…'));
    $$('[data-qc-repeat-freq] .ts4-chip-btn').forEach(b => b.classList.toggle('is-active', b.dataset.freq === d.repeatFreq));
    $$('[data-qc-priority] .ts4-chip-btn').forEach(b => b.classList.toggle('is-active', b.dataset.prio === d.priority));
  }

  $$('[data-qc-kind]').forEach(btn => {
    btn.addEventListener('click', () => {
      if (!state.qcDraft) return;
      state.qcDraft.kind = btn.dataset.qcKind;
      syncQcUi();
    });
  });

  $('[data-qc-date-btn]').addEventListener('click', e => {
    openDatePopover(e.currentTarget, {
      valueIso: state.qcDraft?.date || state.focusedDate,
      onSelect: iso => {
        state.qcDraft.date = iso;
        syncQcUi();
      }
    });
  });

  $('[data-qc-start-btn]').addEventListener('click', e => {
    openTimePopover(e.currentTarget, {
      value: state.qcDraft.start,
      onSelect: val => {
        const s = parseTimeToMins(val);
        const oldS = parseTimeToMins(state.qcDraft.start) ?? 960;
        const oldE = parseTimeToMins(state.qcDraft.end) ?? 1020;
        const curDur = Math.max(15, oldE >= oldS ? oldE - oldS : 60);
        state.qcDraft.start = val;
        if (s != null) state.qcDraft.end = formatTimeFromMins(Math.min(23 * 60 + 59, s + curDur));
        syncQcUi();
      }
    });
  });

  $('[data-qc-end-btn]').addEventListener('click', e => {
    openTimePopover(e.currentTarget, {
      value: state.qcDraft.end,
      startRef: state.qcDraft.start,
      onSelect: val => {
        const sM = parseTimeToMins(state.qcDraft.start) ?? 0;
        const eM = parseTimeToMins(val) ?? 0;
        if (eM <= sM) {
          showToast('Время окончания должно быть позже начала', { type: 'error' });
          return;
        }
        state.qcDraft.end = val;
        syncQcUi();
      }
    });
  });

  $('[data-qc-allday]').addEventListener('change', e => {
    state.qcDraft.allDay = e.target.checked;
    syncQcUi();
  });

  $('[data-qc-repeat]').addEventListener('change', e => {
    state.qcDraft.repeat = e.target.checked;
    syncQcUi();
  });

  $$('[data-qc-repeat-freq] .ts4-chip-btn').forEach(b => {
    b.addEventListener('click', () => {
      state.qcDraft.repeatFreq = b.dataset.freq;
      syncQcUi();
    });
  });

  $$('[data-qc-priority] .ts4-chip-btn').forEach(b => {
    b.addEventListener('click', () => {
      state.qcDraft.priority = b.dataset.prio;
      syncQcUi();
    });
  });

  $$('[data-qc-close]').forEach(b => b.addEventListener('click', () => closePopover(qcPop)));

  $('[data-qc-expand]').addEventListener('click', () => {
    const d = Object.assign({}, state.qcDraft, { title: qcTitle.value.trim() });
    closePopover(qcPop);
    if (d.kind === 'task') openTaskModal(null, d);
    else if (d.kind === 'study') openStudyModal(d);
    else if (d.kind === 'reminder') openReminderModal({ presetTitle: d.title, defaultDate: d.date, defaultStart: d.start });
    else openEventModal(null, d);
  });

  qcForm.addEventListener('submit', async e => {
    e.preventDefault();
    const d = state.qcDraft;
    const title = qcTitle.value.trim();
    if (!title) {
      qcTitle.setAttribute('aria-invalid', 'true');
      qcTitle.focus();
      return;
    }
    const z = viewerZone();
    const submitBtn = $('[data-qc-submit]');
    submitBtn.classList.add('is-loading');
    try {
      if (d.kind === 'task') {
        await api('/api/timespace/tasks', {
          method: 'POST',
          body: {
            title,
            calendar_id: d.calendarId || undefined,
            planned_on: d.date,
            priority: d.priority || 'normal',
            timezone: z,
            idempotency_key: uuidKey()
          }
        });
        showToast('Задача добавлена', { type: 'success' });
      } else if (d.kind === 'study') {
        await api('/api/timespace/study-sessions', {
          method: 'POST',
          body: {
            title,
            calendar_id: d.calendarId || undefined,
            start_local: `${d.date}T${d.start}`,
            end_local: `${d.date}T${d.end}`,
            timezone: z,
            idempotency_key: uuidKey()
          }
        });
        showToast('Сессия подготовки запланирована', { type: 'success' });
      } else if (d.kind === 'reminder') {
        const res = await api('/api/timespace/events', {
          method: 'POST',
          body: {
            title,
            calendar_id: d.calendarId || undefined,
            temporal_kind: 'instant',
            start_local: `${d.date}T${d.start}`,
            color_token: 'rose',
            timezone: z,
            idempotency_key: uuidKey()
          }
        });
        if (remindersEnabled && res.item?.id) {
          await api('/api/timespace/reminders', {
            method: 'POST',
            body: {
              target_type: 'personal_event',
              target_id: res.item.id,
              rule_kind: 'relative',
              relative_anchor: 'start',
              offset_seconds: 0,
              title: 'В момент напоминания'
            }
          }).catch(() => {});
        }
        showToast('Напоминание создано', { type: 'success' });
      } else if (d.repeat) {
        const dur = Math.max(15, (parseTimeToMins(d.end) || 1020) - (parseTimeToMins(d.start) || 960));
        await api('/api/timespace/series', {
          method: 'POST',
          body: {
            title,
            start_date: d.date,
            timezone: z,
            calendar_id: d.calendarId || undefined,
            all_day: d.allDay,
            local_time: d.allDay ? undefined : d.start,
            duration_minutes: d.allDay ? undefined : dur,
            recurrence: {
              frequency: d.repeatFreq || 'weekly',
              interval: 1,
              weekdays: d.repeatFreq === 'weekly' ? [weekdayMon0(d.date)] : undefined
            },
            idempotency_key: uuidKey()
          }
        });
        showToast('Повторяющаяся серия создана', { type: 'success' });
      } else {
        const body = {
          title,
          calendar_id: d.calendarId || undefined,
          timezone: z,
          temporal_kind: d.allDay ? 'all_day' : 'interval',
          idempotency_key: uuidKey()
        };
        if (d.allDay) {
          body.start_date = d.date;
          body.end_date = addDays(d.date, 1);
        } else {
          body.start_local = `${d.date}T${d.start}`;
          body.end_local = `${d.date}T${d.end}`;
        }
        await api('/api/timespace/events', { method: 'POST', body });
        showToast('Событие создано', { type: 'success' });
      }
      closePopover(qcPop);
      await loadAll();
    } catch (err) {
      showToast(err.message || 'Ошибка сохранения', { type: 'error' });
    } finally {
      submitBtn.classList.remove('is-loading');
    }
  });

  /* ------------------------------------------------------------------------
     12. FULL CONTEXT MODALS (Events, Series, Tasks + Checklist, Study, Calendar, Quiet Hours, Trash)
     ------------------------------------------------------------------------ */
  const mainDialog = $('[data-dialog]');
  const dialogEyebrow = $('[data-dialog-eyebrow]');
  const dialogTitle = $('[data-dialog-title]');
  const dialogBody = $('[data-dialog-body]');
  const dialogFootLeft = $('[data-dialog-foot-left]');
  const dialogSubmitBtn = $('[data-dialog-submit]');
  const dialogForm = $('[data-dialog-form]');

  function openModalFrame(cfg) {
    closeUnrelatedOverlays(null);
    dialogEyebrow.textContent = cfg.eyebrow || 'TIMESPACE';
    dialogTitle.textContent = cfg.title || 'Редактор';
    dialogSubmitBtn.textContent = cfg.submitLabel || 'Сохранить';
    dialogSubmitBtn.hidden = cfg.hideSubmit === true;
    dialogBody.innerHTML = '';
    dialogFootLeft.innerHTML = '';
    if (cfg.leftActions) dialogFootLeft.appendChild(cfg.leftActions);
    dialogForm.onsubmit = async e => {
      e.preventDefault();
      if (typeof cfg.onSubmit !== 'function') {
        mainDialog.close();
        return;
      }
      dialogSubmitBtn.classList.add('is-loading');
      try {
        const keepOpen = await cfg.onSubmit();
        if (!keepOpen && mainDialog.open) mainDialog.close();
      } catch (err) {
        showToast(err.message || 'Проверьте заполнение полей', { type: 'error' });
      } finally {
        dialogSubmitBtn.classList.remove('is-loading');
      }
    };
    $('[data-dialog-close]').onclick = () => mainDialog.close();
    $('[data-dialog-cancel]').onclick = () => mainDialog.close();
    mainDialog.showModal();
  }

  function buildPalettePicker(initialToken, includeInherit, onPick) {
    let active = initialToken || (includeInherit ? '' : 'violet');
    const wrap = document.createElement('div');
    wrap.className = 'ts4-palette';

    function redraw() {
      wrap.innerHTML = '';
      if (includeInherit) {
        const inh = document.createElement('button');
        inh.type = 'button';
        inh.className = `ts4-swatch ts4-swatch-inherit ${active === '' ? 'is-active' : ''}`;
        inh.innerHTML = '<i class="ph ph-link-simple"></i> По календарю';
        inh.addEventListener('click', () => { active = ''; redraw(); onPick(''); });
        wrap.appendChild(inh);
      }
      PICKER_SWATCH_KEYS.forEach(k => {
        const pal = COLORS[k];
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `ts4-swatch ${active === k ? 'is-active' : ''}`;
        btn.style.setProperty('--swatch-color', pal.accent);
        btn.title = pal.label;
        btn.innerHTML = active === k ? '<i class="ph ph-check"></i>' : '';
        btn.addEventListener('click', () => { active = k; redraw(); onPick(k); });
        wrap.appendChild(btn);
      });
    }
    redraw();
    wrap.getValue = () => active;
    return wrap;
  }

  async function openEventModal(existingItem, draft) {
    const isEdit = Boolean(existingItem);
    const src = existingItem?.source || {};
    const isSeries = Boolean(src.series_id || existingItem?.kind === 'series_occurrence');
    const pStart = existingItem?.start_at ? itemLocalParts(existingItem.start_at) : null;
    const pEnd = existingItem?.end_at ? itemLocalParts(existingItem.end_at) : null;

    const formState = {
      title: existingItem?.title || draft?.title || '',
      calendarId: existingItem?.calendar_id || src.calendar_id || draft?.calendarId || defaultCalendarId(),
      date: pStart?.dateIso || existingItem?.start_date || draft?.date || state.focusedDate,
      endDate: existingItem?.end_date ? addDays(existingItem.end_date, -1) : (pStart?.dateIso || draft?.date || state.focusedDate),
      start: pStart?.timeText || draft?.start || '16:00',
      end: pEnd?.timeText || draft?.end || '17:00',
      allDay: existingItem ? existingItem.temporal_kind === 'all_day' : Boolean(draft?.allDay),
      isRepeat: isSeries ? true : Boolean(draft?.repeat),
      freq: src.recurrence?.frequency || draft?.repeatFreq || 'weekly',
      interval: src.recurrence?.interval || 1,
      weekdays: Array.isArray(src.recurrence?.weekdays) ? [...src.recurrence.weekdays] : [weekdayMon0(pStart?.dateIso || draft?.date || state.focusedDate)],
      until: src.recurrence?.until || '',
      color: existingItem?.color_token || '',
      description: existingItem?.description || existingItem?.subtitle || '',
      privateNote: src.private_note || '',
      scope: 'this',
      newReminderOffsets: []
    };

    const existingId = src.id || (existingItem?.id ? existingItem.id.replace(/\D+/g, '') : null);
    let currentReminders = [];
    if (isEdit && remindersEnabled && existingId && !isSeries) {
      const rRes = await api('/api/timespace/reminders').catch(() => ({ items: [] }));
      currentReminders = (Array.isArray(rRes.items) ? rRes.items : []).filter(
        r => r.target?.type === 'personal_event' && String(r.target?.id) === String(existingId)
      );
    }

    openModalFrame({
      eyebrow: isEdit ? (isSeries ? 'РЕДАКТОР СЕРИИ' : 'РЕДАКТОР СОБЫТИЯ') : 'НОВОЕ СОБЫТИЕ',
      title: isEdit ? 'Редактировать событие' : 'Детальное планирование',
      submitLabel: isEdit ? 'Сохранить изменения' : 'Создать',
      onSubmit: async () => {
        const title = titleInput.value.trim();
        if (!title) {
          titleInput.setAttribute('aria-invalid', 'true');
          titleInput.focus();
          throw new Error('Укажите название события');
        }
        const z = viewerZone();
        const dur = Math.max(15, (parseTimeToMins(formState.end) || 1020) - (parseTimeToMins(formState.start) || 960));

        if (!isEdit && !formState.isRepeat) {
          const payload = {
            title,
            calendar_id: formState.calendarId || undefined,
            timezone: z,
            temporal_kind: formState.allDay ? 'all_day' : 'interval',
            description: descInput.value.trim() || undefined,
            private_note: noteInput.value.trim() || undefined,
            color_token: formState.color || undefined,
            idempotency_key: uuidKey()
          };
          if (formState.allDay) {
            payload.start_date = formState.date;
            payload.end_date = addDays(formState.endDate >= formState.date ? formState.endDate : formState.date, 1);
          } else {
            payload.start_local = `${formState.date}T${formState.start}`;
            payload.end_local = `${formState.date}T${formState.end}`;
          }
          const created = await api('/api/timespace/events', { method: 'POST', body: payload });
          if (remindersEnabled && created.item?.id && formState.newReminderOffsets.length) {
            await Promise.all(formState.newReminderOffsets.map(sec => api('/api/timespace/reminders', {
              method: 'POST',
              body: {
                target_type: 'personal_event',
                target_id: created.item.id,
                rule_kind: 'relative',
                relative_anchor: 'start',
                offset_seconds: sec,
                title: `За ${formatDurationShort(Math.abs(sec / 60))}`
              }
            }).catch(() => {})));
          }
          showToast('Событие создано', { type: 'success' });
        } else if (!isEdit && formState.isRepeat) {
          await api('/api/timespace/series', {
            method: 'POST',
            body: {
              title,
              start_date: formState.date,
              timezone: z,
              calendar_id: formState.calendarId || undefined,
              all_day: formState.allDay,
              local_time: formState.allDay ? undefined : formState.start,
              duration_minutes: formState.allDay ? undefined : dur,
              description: descInput.value.trim() || undefined,
              private_note: noteInput.value.trim() || undefined,
              color_token: formState.color || undefined,
              recurrence: {
                frequency: formState.freq,
                interval: Number(formState.interval) || 1,
                weekdays: formState.freq === 'weekly' ? (formState.weekdays.length ? formState.weekdays : [weekdayMon0(formState.date)]) : undefined,
                until: formState.until || undefined
              },
              idempotency_key: uuidKey()
            }
          });
          showToast('Серия повторений создана', { type: 'success' });
        } else if (isSeries) {
          await api(`/api/timespace/series/${src.series_id}/exceptions`, {
            method: 'POST',
            body: {
              occurrence_key: src.occurrence_key,
              action: 'update',
              scope: formState.scope,
              series_revision: src.series_revision,
              exception_revision: src.exception_revision,
              title,
              description: descInput.value.trim() || undefined,
              private_note: noteInput.value.trim() || undefined,
              color_token: formState.color || undefined,
              start_local: formState.allDay ? undefined : `${formState.date}T${formState.start}`,
              local_time: formState.allDay ? undefined : formState.start,
              duration_minutes: dur,
              timezone: z
            }
          });
          showToast('Серия обновлена', { type: 'success' });
        } else {
          const payload = {
            revision: src.revision,
            calendar_id: formState.calendarId || undefined,
            title,
            description: descInput.value.trim() || '',
            private_note: noteInput.value.trim() || '',
            color_token: formState.color || undefined,
            timezone: z
          };
          if (formState.allDay) {
            payload.start_date = formState.date;
            payload.end_date = addDays(formState.endDate >= formState.date ? formState.endDate : formState.date, 1);
          } else {
            payload.start_local = `${formState.date}T${formState.start}`;
            payload.end_local = `${formState.date}T${formState.end}`;
          }
          await api(`/api/timespace/events/${existingId}`, { method: 'PATCH', body: payload });
          if (remindersEnabled && formState.newReminderOffsets.length) {
            await Promise.all(formState.newReminderOffsets.map(sec => api('/api/timespace/reminders', {
              method: 'POST',
              body: {
                target_type: 'personal_event',
                target_id: existingId,
                rule_kind: 'relative',
                relative_anchor: 'start',
                offset_seconds: sec,
                title: `За ${formatDurationShort(Math.abs(sec / 60))}`
              }
            }).catch(() => {})));
          }
          showToast('Изменения сохранены', { type: 'success' });
        }
        await loadAll();
      }
    });

    // Title section
    const titleField = document.createElement('div');
    titleField.className = 'ts4-field';
    titleField.innerHTML = `<label class="ts4-field-label">Название</label><input type="text" class="ts4-input ts4-input--hero" placeholder="Например: Консультация по ЕГЭ" value="${esc(formState.title)}">`;
    const titleInput = $('input', titleField);
    dialogBody.appendChild(titleField);

    // Date & Time section
    const whenSec = document.createElement('div');
    whenSec.className = 'ts4-dialog-section';
    whenSec.innerHTML = `
      <div class="ts4-dialog-section-head">
        <strong>Время и повторение</strong>
        <label style="display:inline-flex;align-items:center;gap:8px;font-size:12.5px;font-weight:600;cursor:pointer;">
          <span>Весь день</span>
          <input type="checkbox" class="ts4-switch" ${formState.allDay ? 'checked' : ''} data-ev-allday>
        </label>
      </div>
      <div class="ts4-grid-3" data-ev-time-grid>
        <div class="ts4-field">
          <span class="ts4-field-label">Дата</span>
          <button type="button" class="ts4-select-trigger" data-ev-date-btn>${esc(formatDateHuman(formState.date, false))}</button>
        </div>
        <div class="ts4-field" data-ev-start-wrap>
          <span class="ts4-field-label">Начало</span>
          <button type="button" class="ts4-select-trigger ts4-tabular" data-ev-start-btn>${esc(formState.start)}</button>
        </div>
        <div class="ts4-field" data-ev-end-wrap>
          <span class="ts4-field-label">Конец</span>
          <button type="button" class="ts4-select-trigger ts4-tabular" data-ev-end-btn>${esc(formState.end)}</button>
        </div>
      </div>
      ${!isEdit ? `<div class="ts4-toggle-row">
        <div class="ts4-toggle-row-text"><strong>Повторять регулярно</strong><small>Создать серию по расписанию</small></div>
        <input type="checkbox" class="ts4-switch" ${formState.isRepeat ? 'checked' : ''} data-ev-repeat-switch>
      </div>` : ''}
      <div data-ev-repeat-box ${formState.isRepeat && !isSeries ? '' : 'hidden'} style="display:grid;gap:10px;padding-top:6px;border-top:1px solid var(--ts-line-subtle);"></div>
      ${isSeries ? `<div class="ts4-scope-options">
        <label class="ts4-scope-card"><input type="radio" name="ev-scope" value="this" checked><div><strong style="font-size:12.5px;">Только это занятие</strong></div></label>
        <label class="ts4-scope-card"><input type="radio" name="ev-scope" value="future"><div><strong style="font-size:12.5px;">Это и все следующие</strong></div></label>
        <label class="ts4-scope-card"><input type="radio" name="ev-scope" value="all"><div><strong style="font-size:12.5px;">Вся серия целиком</strong></div></label>
      </div>` : ''}
    `;
    dialogBody.appendChild(whenSec);

    function syncWhenUi() {
      $('[data-ev-date-btn]', whenSec).textContent = formatDateHuman(formState.date, false);
      $('[data-ev-start-btn]', whenSec).textContent = formState.start;
      $('[data-ev-end-btn]', whenSec).textContent = formState.end;
      $('[data-ev-start-wrap]', whenSec).hidden = formState.allDay;
      $('[data-ev-end-wrap]', whenSec).hidden = formState.allDay;
    }

    $('[data-ev-allday]', whenSec).addEventListener('change', e => {
      formState.allDay = e.target.checked;
      syncWhenUi();
    });
    $('[data-ev-date-btn]', whenSec).addEventListener('click', e => {
      openDatePopover(e.currentTarget, {
        valueIso: formState.date,
        onSelect: iso => { formState.date = iso; formState.endDate = iso; syncWhenUi(); }
      });
    });
    $('[data-ev-start-btn]', whenSec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, {
        value: formState.start,
        onSelect: v => {
          const oldS = parseTimeToMins(formState.start) ?? 960;
          const oldE = parseTimeToMins(formState.end) ?? 1020;
          const dur = Math.max(15, oldE >= oldS ? oldE - oldS : 60);
          formState.start = v;
          const newS = parseTimeToMins(v);
          if (newS != null) formState.end = formatTimeFromMins(Math.min(23 * 60 + 59, newS + dur));
          syncWhenUi();
        }
      });
    });
    $('[data-ev-end-btn]', whenSec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, {
        value: formState.end,
        startRef: formState.start,
        onSelect: v => {
          const sM = parseTimeToMins(formState.start) ?? 0;
          const eM = parseTimeToMins(v) ?? 0;
          if (eM <= sM) {
            showToast('Конец должен быть позже начала', { type: 'error' });
            return;
          }
          formState.end = v;
          syncWhenUi();
        }
      });
    });

    if (isSeries) {
      $$('input[name="ev-scope"]', whenSec).forEach(r => {
        r.addEventListener('change', () => { formState.scope = r.value; });
      });
    }

    const repeatBox = $('[data-ev-repeat-box]', whenSec);
    function renderRepeatControls() {
      if (isSeries || !formState.isRepeat) {
        repeatBox.hidden = true;
        return;
      }
      repeatBox.hidden = false;
      repeatBox.innerHTML = `
        <div class="ts4-grid-2">
          <div class="ts4-field"><span class="ts4-field-label">Частота</span><div data-rep-freq-slot></div></div>
          <div class="ts4-field">
            <span class="ts4-field-label">Закончить после (опц.)</span>
            <div style="display:flex;gap:5px;">
              <button type="button" class="ts4-select-trigger" style="flex:1;" data-rep-until>${esc(formState.until ? formatDateHuman(formState.until, false) : 'Без окончания')}</button>
              ${formState.until ? `<button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-rep-until-clr title="Сбросить"><i class="ph ph-x"></i></button>` : ''}
            </div>
          </div>
        </div>
        <div class="ts4-field" ${formState.freq === 'weekly' ? '' : 'hidden'}>
          <span class="ts4-field-label">Дни недели</span>
          <div class="ts4-weekday-pills">
            ${WEEKDAYS_SHORT.map((d, idx) => `<button type="button" class="ts4-weekday-pill ${formState.weekdays.includes(idx) ? 'is-active' : ''}" data-wd="${idx}">${d}</button>`).join('')}
          </div>
        </div>
      `;
      $('[data-rep-freq-slot]', repeatBox).appendChild(createSelectControl({
        name: 'rep_freq',
        value: formState.freq,
        options: [
          { value: 'daily', label: 'Каждый день' },
          { value: 'weekdays', label: 'По будням (Пн–Пт)' },
          { value: 'weekly', label: 'Еженедельно' },
          { value: 'monthly', label: 'Ежемесячно' }
        ],
        onChange: v => { formState.freq = v; renderRepeatControls(); }
      }));
      $('[data-rep-until]', repeatBox).addEventListener('click', e => {
        openDatePopover(e.currentTarget, {
          valueIso: formState.until || formState.date,
          onSelect: iso => { formState.until = iso; renderRepeatControls(); }
        });
      });
      const clrUntil = $('[data-rep-until-clr]', repeatBox);
      if (clrUntil) clrUntil.addEventListener('click', () => { formState.until = ''; renderRepeatControls(); });
      $$('[data-wd]', repeatBox).forEach(btn => {
        btn.addEventListener('click', () => {
          const wd = Number(btn.dataset.wd);
          if (formState.weekdays.includes(wd)) formState.weekdays = formState.weekdays.filter(x => x !== wd);
          else formState.weekdays.push(wd);
          btn.classList.toggle('is-active', formState.weekdays.includes(wd));
        });
      });
    }
    const repSwitch = $('[data-ev-repeat-switch]', whenSec);
    if (repSwitch) {
      repSwitch.addEventListener('change', e => { formState.isRepeat = e.target.checked; renderRepeatControls(); });
      renderRepeatControls();
    }
    syncWhenUi();

    // Organization section
    const orgSec = document.createElement('div');
    orgSec.className = 'ts4-dialog-section';
    orgSec.innerHTML = `
      <div class="ts4-dialog-section-head"><strong>Календарь, цвет и напоминания</strong></div>
      <div class="ts4-field"><span class="ts4-field-label">Календарь</span><div data-ev-cal-slot></div></div>
      <div class="ts4-field"><span class="ts4-field-label">Цвет карточки</span><div data-ev-palette-slot></div></div>
      ${remindersEnabled && !isSeries ? `<div class="ts4-field">
        <span class="ts4-field-label">Напоминания</span>
        <div class="ts4-chip-group" data-ev-rem-chips></div>
        <div data-ev-rem-list style="display:flex;flex-wrap:wrap;gap:6px;"></div>
      </div>` : ''}
    `;
    $('[data-ev-cal-slot]', orgSec).appendChild(createSelectControl({
      name: 'calendar_id',
      value: formState.calendarId,
      options: state.calendars.filter(c => !c.archived).map(c => ({
        value: c.id,
        label: c.name,
        color: (COLORS[c.color_token] || COLORS.violet).accent
      })),
      onChange: v => { formState.calendarId = v; }
    }));
    $('[data-ev-palette-slot]', orgSec).appendChild(buildPalettePicker(formState.color, true, k => { formState.color = k; }));

    if (remindersEnabled && !isSeries) {
      const presets = [
        { sec: 0, label: 'В начало' },
        { sec: -300, label: 'За 5 мин' },
        { sec: -900, label: 'За 15 мин' },
        { sec: -1800, label: 'За 30 мин' },
        { sec: -3600, label: 'За 1 час' },
        { sec: -86400, label: 'За 1 день' }
      ];
      const chipHost = $('[data-ev-rem-chips]', orgSec);
      const listHost = $('[data-ev-rem-list]', orgSec);

      function renderRemList() {
        listHost.innerHTML = currentReminders.map(r => `<span class="ts4-mini-chip">
          <i class="ph ph-bell"></i>${esc(r.title || (r.rule?.offset_seconds === 0 ? 'В момент начала' : `За ${formatDurationShort(Math.abs((r.rule?.offset_seconds || 0) / 60))}`))}
          <button type="button" data-edit-rem="${esc(r.id)}" title="Настроить" style="border:0;background:none;padding:0;cursor:pointer;color:var(--ts-accent);"><i class="ph ph-pencil-simple"></i></button>
          <button type="button" data-del-rem="${esc(r.id)}" title="Удалить" style="border:0;background:none;padding:0;cursor:pointer;color:var(--ts-muted);"><i class="ph ph-x"></i></button>
        </span>`).join('');
        $$('[data-edit-rem]', listHost).forEach(b => {
          b.addEventListener('click', () => {
            const rem = currentReminders.find(x => String(x.id) === String(b.dataset.editRem));
            if (rem) openReminderModal({ existingReminder: rem, targetItem: existingItem });
          });
        });
        $$('[data-del-rem]', listHost).forEach(b => {
          b.addEventListener('click', async () => {
            const rem = currentReminders.find(x => String(x.id) === String(b.dataset.delRem));
            await api(`/api/timespace/reminders/${b.dataset.delRem}`, { method: 'DELETE', body: { revision: rem?.revision ?? 0 } }).catch(() => {});
            currentReminders = currentReminders.filter(x => String(x.id) !== String(b.dataset.delRem));
            renderRemList();
          });
        });
      }
      presets.forEach(p => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'ts4-chip-btn';
        b.textContent = p.label;
        b.addEventListener('click', () => {
          const active = b.classList.toggle('is-active');
          if (active) formState.newReminderOffsets.push(p.sec);
          else formState.newReminderOffsets = formState.newReminderOffsets.filter(x => x !== p.sec);
        });
        chipHost.appendChild(b);
      });
      const customWrap = document.createElement('div');
      customWrap.style.cssText = 'display:inline-flex;align-items:center;gap:4px;';
      customWrap.innerHTML = `<input type="number" min="1" max="10080" placeholder="мин" class="ts4-input" style="width:66px;height:26px;padding:0 7px;font-size:11.5px;" data-ev-rem-cmin><button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--xs" data-ev-rem-cadd>+ Своё</button>`;
      $('[data-ev-rem-cadd]', customWrap).addEventListener('click', () => {
        const mins = Number($('[data-ev-rem-cmin]', customWrap).value);
        if (!mins || mins < 1) { showToast('Укажите минуты (от 1)', { type: 'error' }); return; }
        const sec = -Math.round(mins * 60);
        if (!formState.newReminderOffsets.includes(sec)) formState.newReminderOffsets.push(sec);
        const tag = document.createElement('span');
        tag.className = 'ts4-mini-chip is-active';
        tag.innerHTML = `<i class="ph ph-bell"></i>За ${formatDurationShort(mins)}`;
        listHost.appendChild(tag);
        $('[data-ev-rem-cmin]', customWrap).value = '';
      });
      chipHost.appendChild(customWrap);
      renderRemList();
    }
    dialogBody.appendChild(orgSec);

    // Notes section
    const notesSec = document.createElement('div');
    notesSec.className = 'ts4-dialog-section';
    notesSec.innerHTML = `
      <div class="ts4-field"><span class="ts4-field-label">Описание</span><textarea class="ts4-textarea" rows="2" placeholder="Ссылки, детали, формат занятия…">${esc(formState.description)}</textarea></div>
      <div class="ts4-field"><span class="ts4-field-label">Личная заметка <small>видна только тебе</small></span><textarea class="ts4-textarea" rows="2" data-ev-note placeholder="Например: повторить §14 перед началом">${esc(formState.privateNote)}</textarea></div>
    `;
    const descInput = $('textarea', notesSec);
    const noteInput = $('[data-ev-note]', notesSec);
    dialogBody.appendChild(notesSec);

    window.setTimeout(() => titleInput.focus(), 25);
  }

  function openTaskModal(existingTask, draft) {
    const isEdit = Boolean(existingTask);
    const checks = Array.isArray(existingTask?.checklist)
      ? existingTask.checklist.map(c => ({ text: c.text || '', done: Boolean(c.done) }))
      : [];
    const tState = {
      title: existingTask?.title || draft?.title || '',
      priority: existingTask?.priority || draft?.priority || 'normal',
      plannedOn: existingTask?.planned_on || draft?.date || '',
      calendarId: existingTask?.calendar_id || draft?.calendarId || defaultCalendarId(),
      description: existingTask?.description || '',
      checklist: checks
    };

    openModalFrame({
      eyebrow: isEdit ? 'ЗАДАЧА' : 'НОВАЯ ЗАДАЧА',
      title: isEdit ? 'Редактировать задачу' : 'Создать задачу с чек-листом',
      submitLabel: isEdit ? 'Сохранить' : 'Добавить дело',
      onSubmit: async () => {
        const title = titleInput.value.trim();
        if (!title) {
          titleInput.setAttribute('aria-invalid', 'true');
          titleInput.focus();
          throw new Error('Введите название задачи');
        }
        const cleanChecklist = tState.checklist
          .map(c => ({ text: String(c.text || '').trim(), done: Boolean(c.done) }))
          .filter(c => c.text.length > 0);

        if (isEdit) {
          await api(`/api/timespace/tasks/${existingTask.id}`, {
            method: 'PATCH',
            body: {
              revision: existingTask.revision,
              title,
              description: descInput.value.trim(),
              priority: tState.priority,
              planned_on: tState.plannedOn || null,
              checklist: cleanChecklist
            }
          });
          showToast('Задача обновлена', { type: 'success' });
        } else {
          await api('/api/timespace/tasks', {
            method: 'POST',
            body: {
              title,
              description: descInput.value.trim() || undefined,
              priority: tState.priority,
              planned_on: tState.plannedOn || undefined,
              calendar_id: tState.calendarId || undefined,
              checklist: cleanChecklist,
              timezone: viewerZone(),
              idempotency_key: uuidKey()
            }
          });
          showToast('Задача добавлена в список дел', { type: 'success' });
        }
        await loadAll();
      }
    });

    const titleField = document.createElement('div');
    titleField.className = 'ts4-field';
    titleField.innerHTML = `<span class="ts4-field-label">Задача</span><input type="text" class="ts4-input ts4-input--hero" placeholder="Например: Прорешать варианты №12–15" value="${esc(tState.title)}">`;
    const titleInput = $('input', titleField);
    dialogBody.appendChild(titleField);

    const metaSec = document.createElement('div');
    metaSec.className = 'ts4-dialog-section';
    metaSec.innerHTML = `
      <div class="ts4-grid-2">
        <div class="ts4-field"><span class="ts4-field-label">Приоритет</span><div data-tk-prio></div></div>
        <div class="ts4-field"><span class="ts4-field-label">План на день</span><div style="display:flex;gap:6px;"><button type="button" class="ts4-select-trigger" style="flex:1;" data-tk-date>${tState.plannedOn ? esc(formatDateHuman(tState.plannedOn, false)) : 'Не привязано'}</button><button type="button" class="ts4-btn ts4-btn--icon ts4-btn--ghost" data-tk-clear-date title="Убрать дату"><i class="ph ph-x"></i></button></div></div>
      </div>
      <div class="ts4-field"><span class="ts4-field-label">Заметки к задаче</span><textarea class="ts4-textarea" rows="2" placeholder="Что важно не упустить…">${esc(tState.description)}</textarea></div>
    `;
    const descInput = $('textarea', metaSec);
    $('[data-tk-prio]', metaSec).appendChild(createSelectControl({
      name: 'priority',
      value: tState.priority,
      options: [
        { value: 'low', label: 'Низкий' },
        { value: 'normal', label: 'Обычный' },
        { value: 'high', label: 'Высокий' }
      ],
      onChange: v => { tState.priority = v; }
    }));
    const dateBtn = $('[data-tk-date]', metaSec);
    dateBtn.addEventListener('click', () => {
      openDatePopover(dateBtn, {
        valueIso: tState.plannedOn || state.focusedDate,
        onSelect: iso => { tState.plannedOn = iso; dateBtn.textContent = formatDateHuman(iso, false); }
      });
    });
    $('[data-tk-clear-date]', metaSec).addEventListener('click', () => {
      tState.plannedOn = '';
      dateBtn.textContent = 'Не привязано';
    });
    dialogBody.appendChild(metaSec);

    const checkSec = document.createElement('div');
    checkSec.className = 'ts4-dialog-section';
    checkSec.innerHTML = `
      <div class="ts4-dialog-section-head">
        <strong>Чек-лист шагов</strong>
        <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-tk-add-step><i class="ph ph-plus"></i>Шаг</button>
      </div>
      <div class="ts4-checklist-editor" data-tk-list></div>
    `;
    const clHost = $('[data-tk-list]', checkSec);
    function drawChecklist() {
      if (!tState.checklist.length) {
        clHost.innerHTML = '<div style="font-size:12px;color:var(--ts-muted);">Разбей большую задачу на понятные шаги.</div>';
        return;
      }
      clHost.innerHTML = '';
      tState.checklist.forEach((step, idx) => {
        const row = document.createElement('div');
        row.className = 'ts4-checklist-item-row';
        row.innerHTML = `
          <input type="checkbox" class="ts4-checkbox" ${step.done ? 'checked' : ''}>
          <input type="text" class="ts4-input" value="${esc(step.text)}" placeholder="Шаг ${idx + 1}">
          <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" aria-label="Удалить шаг"><i class="ph ph-trash"></i></button>
        `;
        $('input[type="checkbox"]', row).addEventListener('change', e => { step.done = e.target.checked; });
        $('input[type="text"]', row).addEventListener('input', e => { step.text = e.target.value; });
        $('button', row).addEventListener('click', () => {
          tState.checklist.splice(idx, 1);
          drawChecklist();
        });
        clHost.appendChild(row);
      });
    }
    $('[data-tk-add-step]', checkSec).addEventListener('click', () => {
      tState.checklist.push({ text: '', done: false });
      drawChecklist();
      const inputs = $$('input[type="text"]', clHost);
      if (inputs.length) inputs[inputs.length - 1].focus();
    });
    drawChecklist();
    dialogBody.appendChild(checkSec);
    window.setTimeout(() => titleInput.focus(), 25);
  }

  function openStudyModal(opts) {
    const o = opts || {};
    const existing = o.existingItem || null;
    const src = existing?.source || {};
    const pS = existing?.start_at ? itemLocalParts(existing.start_at) : null;
    const pE = existing?.end_at ? itemLocalParts(existing.end_at) : null;

    const sState = {
      title: existing?.title || o.title || '',
      goal: src.goal || o.goal || '',
      date: pS?.dateIso || o.date || state.focusedDate,
      start: pS?.timeText || o.start || '17:00',
      end: pE?.timeText || o.end || '17:45',
      calendarId: existing?.calendar_id || defaultCalendarId(),
      splitCount: 1
    };

    openModalFrame({
      eyebrow: 'УЧЕБНЫЙ РИТМ',
      title: existing ? 'Редактировать подготовку' : 'Блок самостоятельной подготовки',
      submitLabel: existing ? 'Сохранить' : 'Запланировать',
      onSubmit: async () => {
        const title = titleInput.value.trim();
        if (!title) throw new Error('Укажите тему подготовки');
        const z = viewerZone();
        if (existing) {
          const id = src.id || existing.id.replace(/\D+/g, '');
          await api(`/api/timespace/study-sessions/${id}`, {
            method: 'PATCH',
            body: {
              revision: src.revision,
              title,
              goal: goalInput.value.trim(),
              start_local: `${sState.date}T${sState.start}`,
              end_local: `${sState.date}T${sState.end}`,
              timezone: z
            }
          });
          showToast('Блок подготовки обновлён', { type: 'success' });
        } else {
          const count = Number(sState.splitCount) || 1;
          for (let idx = 0; idx < count; idx++) {
            const slotDate = addDays(sState.date, idx * 2);
            await api('/api/timespace/study-sessions', {
              method: 'POST',
              body: {
                title: count > 1 ? `${title} (${idx + 1}/${count})` : title,
                goal: goalInput.value.trim() || undefined,
                calendar_id: sState.calendarId || undefined,
                task_id: o.taskId || undefined,
                source_type: o.sourceType || undefined,
                source_id: o.sourceId || undefined,
                start_local: `${slotDate}T${sState.start}`,
                end_local: `${slotDate}T${sState.end}`,
                timezone: z,
                idempotency_key: uuidKey()
              }
            });
          }
          showToast(count > 1 ? `Создано ${count} слота подготовки` : 'Подготовка добавлена в расписание', { type: 'success' });
        }
        await loadAll();
      }
    });

    const f1 = document.createElement('div');
    f1.className = 'ts4-field';
    f1.innerHTML = `<span class="ts4-field-label">Тема подготовки</span><input type="text" class="ts4-input ts4-input--hero" placeholder="Например: Повторение задания №27" value="${esc(sState.title)}">`;
    const titleInput = $('input', f1);
    dialogBody.appendChild(f1);

    const sec = document.createElement('div');
    sec.className = 'ts4-dialog-section';
    sec.innerHTML = `
      <div class="ts4-grid-3">
        <div class="ts4-field"><span class="ts4-field-label">Дата</span><button type="button" class="ts4-select-trigger" data-ss-date>${esc(formatDateHuman(sState.date, false))}</button></div>
        <div class="ts4-field"><span class="ts4-field-label">Начало</span><button type="button" class="ts4-select-trigger ts4-tabular" data-ss-start>${esc(sState.start)}</button></div>
        <div class="ts4-field"><span class="ts4-field-label">Конец</span><button type="button" class="ts4-select-trigger ts4-tabular" data-ss-end>${esc(sState.end)}</button></div>
      </div>
      <div class="ts4-field"><span class="ts4-field-label">Цель сессии</span><textarea class="ts4-textarea" rows="2" placeholder="Что должно получиться в итоге?">${esc(sState.goal)}</textarea></div>
      ${!existing ? `<div class="ts4-field"><span class="ts4-field-label">Разбить на серию подходов</span><div data-ss-split></div></div>` : ''}
    `;
    const goalInput = $('textarea', sec);
    $('[data-ss-date]', sec).addEventListener('click', e => {
      openDatePopover(e.currentTarget, { valueIso: sState.date, onSelect: iso => { sState.date = iso; e.currentTarget.textContent = formatDateHuman(iso, false); } });
    });
    $('[data-ss-start]', sec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, {
        value: sState.start,
        onSelect: v => {
          const oldS = parseTimeToMins(sState.start) ?? 1020;
          const oldE = parseTimeToMins(sState.end) ?? 1065;
          const dur = Math.max(15, oldE >= oldS ? oldE - oldS : 45);
          sState.start = v;
          const newS = parseTimeToMins(v);
          if (newS != null) sState.end = formatTimeFromMins(Math.min(23 * 60 + 59, newS + dur));
          e.currentTarget.textContent = sState.start;
          $('[data-ss-end]', sec).textContent = sState.end;
        }
      });
    });
    $('[data-ss-end]', sec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, {
        value: sState.end,
        startRef: sState.start,
        onSelect: v => {
          const sM = parseTimeToMins(sState.start) ?? 0;
          const eM = parseTimeToMins(v) ?? 0;
          if (eM <= sM) {
            showToast('Конец должен быть позже начала', { type: 'error' });
            return;
          }
          sState.end = v;
          e.currentTarget.textContent = v;
        }
      });
    });
    const splitSlot = $('[data-ss-split]', sec);
    if (splitSlot) {
      splitSlot.appendChild(createSelectControl({
        name: 'split',
        value: '1',
        options: [
          { value: '1', label: 'Один сфокусированный блок' },
          { value: '2', label: '2 блока (через день)' },
          { value: '3', label: '3 блока (каждые 2 дня до дедлайна)' }
        ],
        onChange: v => { sState.splitCount = Number(v); }
      }));
    }
    dialogBody.appendChild(sec);
    window.setTimeout(() => titleInput.focus(), 25);
  }

  function openCalendarModal(existingCal) {
    const isEdit = Boolean(existingCal);
    let chosenColor = existingCal?.color_token || 'violet';

    openModalFrame({
      eyebrow: 'ЛИЧНЫЙ КАЛЕНДАРЬ',
      title: isEdit ? `Настройка: ${existingCal.name}` : 'Новый календарь',
      submitLabel: isEdit ? 'Сохранить' : 'Создать календарь',
      onSubmit: async () => {
        const name = nameInput.value.trim();
        if (!name) throw new Error('Введите название календаря');
        if (isEdit) {
          await api(`/api/timespace/calendars/${existingCal.id}`, {
            method: 'PATCH',
            body: { revision: existingCal.revision, name, color_token: chosenColor }
          });
          showToast('Календарь обновлён', { type: 'success' });
        } else {
          await api('/api/timespace/calendars', {
            method: 'POST',
            body: { name, color_token: chosenColor, idempotency_key: uuidKey() }
          });
          showToast('Календарь создан', { type: 'success' });
        }
        await loadAll();
      }
    });

    const f1 = document.createElement('div');
    f1.className = 'ts4-field';
    f1.innerHTML = `<span class="ts4-field-label">Название</span><input type="text" class="ts4-input ts4-input--hero" placeholder="Например: Олимпиады или Спорт" value="${esc(existingCal?.name || '')}">`;
    const nameInput = $('input', f1);
    dialogBody.appendChild(f1);

    const f2 = document.createElement('div');
    f2.className = 'ts4-field';
    f2.innerHTML = '<span class="ts4-field-label">Цветовая метка</span>';
    f2.appendChild(buildPalettePicker(chosenColor, false, k => { chosenColor = k; }));
    dialogBody.appendChild(f2);
    window.setTimeout(() => nameInput.focus(), 25);
  }

  function formatReminderOffsetStudent(sec) {
    const absMin = Math.round(Math.abs(Number(sec || 0)) / 60);
    if (absMin === 0) return 'В момент начала';
    const dir = Number(sec || 0) <= 0 ? 'За ' : 'Через ';
    if (absMin % 1440 === 0) return `${dir}${absMin / 1440} дн`;
    return `${dir}${formatDurationShort(absMin)}`;
  }

  function formatReminderRuleStudent(r, targetStartIso = null) {
    const rule = r?.rule || {};
    if (rule.kind === 'absolute' && rule.absolute_at) {
      const p = itemLocalParts(rule.absolute_at);
      return p ? `${formatDateHuman(p.dateIso, false)} в ${p.timeText}` : rule.absolute_at;
    }
    if (rule.kind === 'relative') {
      if (rule.anchor === 'date') {
        const dOff = Number(rule.days_offset || 0);
        return `${dOff === 0 ? 'В день события' : `За ${Math.abs(dOff)} дн`} в ${rule.local_time || '09:00'}`;
      }
      const offLabel = formatReminderOffsetStudent(rule.offset_seconds ?? -900);
      if (targetStartIso) {
        const fp = itemLocalParts(new Date(Date.parse(targetStartIso) + Number(rule.offset_seconds ?? -900) * 1000).toISOString());
        if (fp) return `${offLabel} (${formatDateHuman(fp.dateIso, false)} ${fp.timeText})`;
      }
      return `${offLabel}${rule.anchor === 'deadline' ? ' до дедлайна' : ' до начала'}`;
    }
    return 'Напоминание';
  }

  function openReminderModal(opts = {}) {
    const existing = opts.existingReminder || null;
    const targetItem = opts.targetItem || null;
    const src = targetItem?.source || {};
    let tType = existing?.target?.type || opts.targetType || (targetItem ? (targetItem.kind === 'official_lesson' ? 'lesson' : (targetItem.kind === 'personal_event' ? 'personal_event' : (targetItem.kind === 'study_session' ? 'study_session' : (targetItem.kind === 'planned_task_block' ? 'planned_task_block' : 'standalone')))) : 'standalone');
    let tId = existing?.target?.id ?? opts.targetId ?? (targetItem ? (src.entity_id || src.lesson_id || src.id || Number(String(targetItem.id).replace(/\D+/g, ''))) : null);
    const hasTarget = tType !== 'standalone' && tId != null;
    let targetTitle = targetItem?.title || '';
    let targetStartIso = targetItem?.start_at || null;
    if (hasTarget && !targetItem) {
      const matched = state.items.find(it => {
        if (tType === 'lesson' && it.kind === 'official_lesson') return String(it.source?.entity_id || it.source?.lesson_id || it.id.replace(/\D+/g, '')) === String(tId);
        if (tType === 'personal_event' && it.kind === 'personal_event') return String(it.source?.id || it.id.replace(/\D+/g, '')) === String(tId);
        if (tType === 'study_session' && it.kind === 'study_session') return String(it.source?.id || it.id.replace(/\D+/g, '')) === String(tId);
        if (tType === 'planned_task_block' && it.kind === 'planned_task_block') return String(it.source?.id || it.id.replace(/\D+/g, '')) === String(tId);
        return false;
      });
      if (matched) { targetTitle = matched.title; targetStartIso = matched.start_at; }
    }

    const exRule = existing?.rule || {};
    const absParts = exRule.absolute_at ? itemLocalParts(exRule.absolute_at) : (targetStartIso ? itemLocalParts(targetStartIso) : null);
    const rState = {
      title: existing?.title || opts.presetTitle || (targetTitle ? `Скоро: ${targetTitle}` : ''),
      note: existing?.note || '',
      kind: exRule.kind || (hasTarget ? 'relative' : 'absolute'),
      offsetSec: exRule.offset_seconds ?? -900,
      customNum: Math.max(1, Math.round(Math.abs(exRule.offset_seconds ?? -900) / 60)),
      customUnit: 'min',
      date: absParts?.dateIso || opts.defaultDate || state.focusedDate,
      time: absParts?.timeText || opts.defaultStart || '16:00'
    };
    if (Math.abs(rState.offsetSec) >= 86400 && rState.offsetSec % 86400 === 0) { rState.customNum = Math.abs(rState.offsetSec) / 86400; rState.customUnit = 'day'; }
    else if (Math.abs(rState.offsetSec) >= 3600 && rState.offsetSec % 3600 === 0) { rState.customNum = Math.abs(rState.offsetSec) / 3600; rState.customUnit = 'hr'; }

    openModalFrame({
      eyebrow: existing ? 'РЕДАКТОР НАПОМИНАНИЯ' : 'НОВОЕ НАПОМИНАНИЕ',
      title: existing ? 'Настроить напоминание' : 'Создать напоминание',
      submitLabel: existing ? 'Сохранить' : 'Добавить напоминание',
      onSubmit: async () => {
        const title = ($('[data-rm-title]', dialogBody)?.value || '').trim();
        const note = ($('[data-rm-note]', dialogBody)?.value || '').trim();
        if (!title && !hasTarget) throw new Error('Укажите текст напоминания');
        const z = viewerZone();
        const body = hasTarget && rState.kind === 'relative'
          ? { target_type: tType, target_id: Number(tId), rule_kind: 'relative', relative_anchor: 'start', offset_seconds: Number(rState.offsetSec), title: title || targetTitle || formatReminderOffsetStudent(rState.offsetSec), note: note || undefined, timezone: z }
          : { target_type: tType, ...(hasTarget ? { target_id: Number(tId) } : {}), rule_kind: 'absolute', local_date: rState.date, local_time: rState.time, title: title || targetTitle || 'Напоминание', note: note || undefined, timezone: z };
        if (existing) {
          await api(`/api/timespace/reminders/${existing.id}`, { method: 'PATCH', body: { ...body, revision: existing.revision } });
          showToast('Напоминание обновлено', { type: 'success' });
        } else {
          await api('/api/timespace/reminders', { method: 'POST', body });
          showToast('Напоминание создано', { type: 'success' });
        }
        await loadAll();
      }
    });

    function computePreviewText() {
      if (rState.kind === 'relative' && targetStartIso) {
        const fp = itemLocalParts(new Date(Date.parse(targetStartIso) + Number(rState.offsetSec || 0) * 1000).toISOString());
        if (fp) return `Напомним: ${formatDateHuman(fp.dateIso, false)} в ${fp.timeText} (${viewerZone()})`;
      }
      if (rState.kind === 'absolute') return `Напомним: ${formatDateHuman(rState.date, false)} в ${rState.time} (${viewerZone()})`;
      return `Напомним ${formatReminderOffsetStudent(rState.offsetSec)} до начала`;
    }

    function drawBody() {
      const prevTitle = $('[data-rm-title]', dialogBody)?.value;
      const prevNote = $('[data-rm-note]', dialogBody)?.value;
      if (prevTitle != null) rState.title = prevTitle;
      if (prevNote != null) rState.note = prevNote;
      const tp = targetStartIso ? itemLocalParts(targetStartIso) : null;
      const presets = [
        { sec: 0, label: 'В начало' },
        { sec: -300, label: 'За 5 мин' },
        { sec: -600, label: 'За 10 мин' },
        { sec: -900, label: 'За 15 мин' },
        { sec: -1800, label: 'За 30 мин' },
        { sec: -3600, label: 'За 1 час' },
        { sec: -7200, label: 'За 2 часа' },
        { sec: -86400, label: 'За 1 день' }
      ];
      dialogBody.innerHTML = `
        ${hasTarget ? `
          <div class="ts4-dialog-section" style="background:var(--ts-subtle);">
            <div style="font-size:10.5px;font-weight:700;color:var(--ts-accent);text-transform:uppercase;">Привязано к событию</div>
            <strong style="font-size:13.5px;">${esc(targetTitle || 'Запланированное событие')}</strong>
            ${tp ? `<small style="color:var(--ts-muted);">${esc(formatDateHuman(tp.dateIso, false))} · ${esc(tp.timeText)} · при переносе обновится автоматически</small>` : ''}
          </div>
        ` : ''}
        <div class="ts4-field"><span class="ts4-field-label">Текст напоминания</span><input type="text" class="ts4-input ts4-input--hero" placeholder="Например: Повторить задание №15" value="${esc(rState.title)}" data-rm-title></div>
        <div class="ts4-dialog-section">
          <div class="ts4-dialog-section-head">
            <strong>Когда напомнить</strong>
            ${hasTarget ? `<div class="ts4-segmented"><button type="button" data-rm-mode="relative" aria-pressed="${rState.kind === 'relative'}">До события</button><button type="button" data-rm-mode="absolute" aria-pressed="${rState.kind === 'absolute'}">Точное время</button></div>` : ''}
          </div>
          ${rState.kind === 'relative' && hasTarget ? `
            <div class="ts4-chip-group">
              ${presets.map(p => `<button type="button" class="ts4-chip-btn ${Number(rState.offsetSec) === p.sec ? 'is-active' : ''}" data-rm-p="${p.sec}">${p.label}</button>`).join('')}
            </div>
            <div class="ts4-grid-2">
              <div class="ts4-field"><span class="ts4-field-label">Свой интервал</span><input type="number" min="0" max="525600" class="ts4-input" value="${rState.customNum}" data-rm-cnum></div>
              <div class="ts4-field"><span class="ts4-field-label">Единица</span><div data-rm-cunit-slot></div></div>
            </div>
          ` : `
            <div class="ts4-grid-2">
              <div class="ts4-field"><span class="ts4-field-label">Дата</span><button type="button" class="ts4-select-trigger" data-rm-date>${esc(formatDateHuman(rState.date, false))}</button></div>
              <div class="ts4-field"><span class="ts4-field-label">Время</span><button type="button" class="ts4-select-trigger ts4-tabular" data-rm-time>${esc(rState.time)}</button></div>
            </div>
          `}
        </div>
        <div style="padding:10px 12px;border-radius:var(--r-md);background:var(--ts-accent-subtle);border:1px solid var(--cat-lesson-border);font-size:12.5px;font-weight:600;color:var(--ts-accent-active);">
          <i class="ph ph-bell-ringing"></i> ${esc(computePreviewText())}
        </div>
        <div class="ts4-field"><span class="ts4-field-label">Комментарий (опционально)</span><input type="text" class="ts4-input" placeholder="Ссылка или детали…" value="${esc(rState.note)}" data-rm-note></div>
      `;

      $$('[data-rm-mode]', dialogBody).forEach(b => b.addEventListener('click', () => { rState.kind = b.dataset.rmMode; drawBody(); }));
      $$('[data-rm-p]', dialogBody).forEach(b => b.addEventListener('click', () => {
        rState.offsetSec = Number(b.dataset.rmP);
        const absM = Math.round(Math.abs(rState.offsetSec) / 60);
        if (absM >= 1440 && absM % 1440 === 0) { rState.customNum = absM / 1440; rState.customUnit = 'day'; }
        else if (absM >= 60 && absM % 60 === 0) { rState.customNum = absM / 60; rState.customUnit = 'hr'; }
        else { rState.customNum = absM; rState.customUnit = 'min'; }
        drawBody();
      }));
      const recalcCustom = () => {
        const mult = rState.customUnit === 'day' ? 86400 : rState.customUnit === 'hr' ? 3600 : 60;
        rState.offsetSec = -Math.max(0, Math.round(Number(rState.customNum || 0) * mult));
      };
      const cnumEl = $('[data-rm-cnum]', dialogBody);
      if (cnumEl) cnumEl.addEventListener('change', e => { rState.customNum = Math.max(0, Number(e.target.value || 0)); recalcCustom(); drawBody(); });
      const unitSlot = $('[data-rm-cunit-slot]', dialogBody);
      if (unitSlot) {
        unitSlot.appendChild(createSelectControl({
          name: 'rm_unit',
          value: rState.customUnit,
          options: [
            { value: 'min', label: 'минут до начала' },
            { value: 'hr', label: 'часов до начала' },
            { value: 'day', label: 'дней до начала' }
          ],
          onChange: v => { rState.customUnit = v; recalcCustom(); drawBody(); }
        }));
      }
      const dBtn = $('[data-rm-date]', dialogBody);
      if (dBtn) dBtn.addEventListener('click', e => openDatePopover(e.currentTarget, { valueIso: rState.date, onSelect: iso => { rState.date = iso; drawBody(); } }));
      const tBtn = $('[data-rm-time]', dialogBody);
      if (tBtn) tBtn.addEventListener('click', e => openTimePopover(e.currentTarget, { value: rState.time, onSelect: v => { rState.time = v; drawBody(); } }));
    }
    drawBody();
    window.setTimeout(() => $('[data-rm-title]', dialogBody)?.focus(), 25);
  }

  async function openQuietHoursModal() {
    const res = await api('/api/timespace/reminder-preferences').catch(() => ({}));
    const prefs = res.item || res || {};
    const pState = {
      enabled: Boolean(prefs.quiet_hours_enabled),
      start: String(prefs.quiet_start || '22:00').slice(0, 5),
      end: String(prefs.quiet_end || '08:00').slice(0, 5)
    };

    openModalFrame({
      eyebrow: 'РЕЖИМ ТИШИНЫ',
      title: 'Тихие часы для напоминаний',
      submitLabel: 'Сохранить настройки',
      onSubmit: async () => {
        await api('/api/timespace/reminder-preferences', {
          method: 'PUT',
          body: {
            revision: prefs.revision,
            quiet_hours_enabled: pState.enabled,
            quiet_start: pState.start,
            quiet_end: pState.end,
            timezone: viewerZone()
          }
        });
        showToast('Настройки тихих часов сохранены', { type: 'success' });
      }
    });

    const sec = document.createElement('div');
    sec.className = 'ts4-dialog-section';
    sec.innerHTML = `
      <div class="ts4-toggle-row">
        <div class="ts4-toggle-row-text">
          <strong>Не беспокоить ночью</strong>
          <small>Напоминания не будут всплывать в выбранный ночной интервал (${esc(viewerZone())})</small>
        </div>
        <input type="checkbox" class="ts4-switch" ${pState.enabled ? 'checked' : ''} data-qh-enabled>
      </div>
      <div class="ts4-grid-2">
        <div class="ts4-field"><span class="ts4-field-label">Начало тишины</span><button type="button" class="ts4-select-trigger ts4-tabular" data-qh-start>${esc(pState.start)}</button></div>
        <div class="ts4-field"><span class="ts4-field-label">Окончание</span><button type="button" class="ts4-select-trigger ts4-tabular" data-qh-end>${esc(pState.end)}</button></div>
      </div>
    `;
    $('[data-qh-enabled]', sec).addEventListener('change', e => { pState.enabled = e.target.checked; });
    $('[data-qh-start]', sec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, { value: pState.start, onSelect: v => { pState.start = v; e.currentTarget.textContent = v; } });
    });
    $('[data-qh-end]', sec).addEventListener('click', e => {
      openTimePopover(e.currentTarget, { value: pState.end, onSelect: v => { pState.end = v; e.currentTarget.textContent = v; } });
    });
    dialogBody.appendChild(sec);
  }

  async function openTrashModal() {
    const res = await api('/api/timespace/trash').catch(() => ({ items: [] }));
    const archivedCals = state.calendars.filter(c => c.archived);
    const items = Array.isArray(res.items) ? res.items : [];

    openModalFrame({
      eyebrow: 'ВОССТАНОВЛЕНИЕ',
      title: 'Корзина и архив календарей',
      submitLabel: 'Готово',
      hideSubmit: true
    });

    const wrap = document.createElement('div');
    wrap.className = 'ts4-trash-list';
    if (!items.length && !archivedCals.length) {
      wrap.innerHTML = `<div class="ts4-empty ts4-empty--compact">
        ${renderEmptySvg('calendar')}
        <h4>Корзина пуста</h4>
        <p>Удалённые события, задачи и архивные календари можно будет вернуть отсюда.</p>
      </div>`;
    } else {
      items.forEach(it => {
        const row = document.createElement('div');
        row.className = 'ts4-trash-row';
        row.innerHTML = `
          <div>
            <strong style="font-size:13px;">${esc(it.title)}</strong>
            <div style="font-size:11.5px;color:var(--ts-muted);">${esc(it.kind)}</div>
          </div>
          <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-restore-item>Восстановить</button>
        `;
        $('[data-restore-item]', row).addEventListener('click', async () => {
          try {
            await api(`/api/timespace/${it.kind}/${it.id}/restore`, { method: 'POST', body: {} });
            row.remove();
            showToast('Запись восстановлена', { type: 'success' });
            await loadAll();
          } catch (err) {
            showToast(err.message, { type: 'error' });
          }
        });
        wrap.appendChild(row);
      });

      archivedCals.forEach(cal => {
        const row = document.createElement('div');
        row.className = 'ts4-trash-row';
        row.innerHTML = `
          <div>
            <strong style="font-size:13px;">Календарь: ${esc(cal.name)}</strong>
            <div style="font-size:11.5px;color:var(--ts-muted);">Архивный календарь</div>
          </div>
          <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-restore-cal>Вернуть из архива</button>
        `;
        $('[data-restore-cal]', row).addEventListener('click', async () => {
          try {
            await api(`/api/timespace/calendars/${cal.id}`, {
              method: 'PATCH',
              body: { revision: cal.revision, archived: false, is_visible: true }
            });
            row.remove();
            showToast('Календарь возвращён', { type: 'success' });
            await loadAll();
          } catch (err) {
            showToast(err.message, { type: 'error' });
          }
        });
        wrap.appendChild(row);
      });
    }
    dialogBody.appendChild(wrap);
  }

  /* ------------------------------------------------------------------------
     13. QUICK PEEK INSPECTOR
     ------------------------------------------------------------------------ */
  const peekPop = $('[data-peek]');
  function openQuickPeek(item, anchorEl) {
    const pal = itemColors(item);
    const meta = itemBadgeMeta(item);
    const pS = itemLocalParts(item.start_at);
    const pE = item.end_at ? itemLocalParts(item.end_at) : null;
    const cal = calendarById(item.calendar_id || item.source?.calendar_id);
    const caps = item.capabilities || {};
    const src = item.source || {};
    const timeLabel = item.temporal_kind === 'all_day'
      ? `Весь день · ${formatDateHuman(item.start_date, true)}`
      : (pS && pE ? `${formatDateHuman(pS.dateIso, true)} · ${pS.timeText}–${pE.timeText}` : (pS ? `${formatDateHuman(pS.dateIso, true)} · ${pS.timeText}` : '—'));

    const linkedTask = item.kind === 'planned_task_block' && src.task_id
      ? state.tasks.find(t => String(t.id) === String(src.task_id))
      : null;
    const checklist = Array.isArray(linkedTask?.checklist)
      ? linkedTask.checklist
      : (Array.isArray(src.checklist) ? src.checklist : []);

    const linkedRems = remindersEnabled ? (state.remindersList || []).filter(r => {
      if (item.kind === 'official_lesson') return r.target?.type === 'lesson' && String(r.target?.id) === String(src.entity_id || src.lesson_id || item.id.replace(/\D+/g, ''));
      if (item.kind === 'personal_event') return r.target?.type === 'personal_event' && String(r.target?.id) === String(src.id || item.id.replace(/\D+/g, ''));
      if (item.kind === 'study_session') return r.target?.type === 'study_session' && String(r.target?.id) === String(src.id || item.id.replace(/\D+/g, ''));
      if (item.kind === 'planned_task_block') return r.target?.type === 'planned_task_block' && String(r.target?.id) === String(src.id || item.id.replace(/\D+/g, ''));
      return false;
    }) : [];
    const canAddRem = remindersEnabled && ['official_lesson', 'personal_event', 'study_session', 'planned_task_block'].includes(item.kind) && !src.series_id;

    peekPop.innerHTML = `
      <div class="ts4-popover-sheet-grip" aria-hidden="true"><span></span></div>
      <div class="ts4-peek-accent-bar" style="background:${esc(pal.accent)}"></div>
      <div class="ts4-peek-inner">
        <div class="ts4-peek-head">
          <div>
            <span class="ts4-badge ${meta.badgeClass}"><i class="ph ${meta.icon}"></i>${esc(meta.label)}</span>
            <h3 id="ts4-peek-title" class="ts4-peek-title">${esc(item.title)}</h3>
          </div>
          <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-peek-close aria-label="Закрыть"><i class="ph ph-x"></i></button>
        </div>

        <div class="ts4-peek-meta">
          <div class="ts4-peek-meta-row"><i class="ph ph-clock"></i><span>${esc(timeLabel)}</span></div>
          ${cal ? `<div class="ts4-peek-meta-row"><i class="ph ph-folder-simple"></i><span>${esc(cal.name)}</span></div>` : ''}
          ${src.goal ? `<div class="ts4-peek-meta-row"><i class="ph ph-target"></i><span>Цель: ${esc(src.goal)}</span></div>` : ''}
          ${linkedRems.length ? `<div class="ts4-peek-meta-row"><i class="ph ph-bell-ringing"></i><span>Напоминаний: ${linkedRems.length}</span></div>` : ''}
        </div>

        ${item.description || item.subtitle ? `<p class="ts4-peek-desc">${esc(item.description || item.subtitle)}</p>` : ''}

        ${linkedRems.length ? `<div style="display:grid;gap:4px;padding:7px 9px;border-radius:var(--r-sm);background:var(--ts-subtle);">
          ${linkedRems.map(r => `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:12px;">
            <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><i class="ph ph-bell"></i> ${esc(r.title || formatReminderRuleStudent(r, item.start_at))}</span>
            <span style="display:flex;gap:4px;flex-shrink:0;">
              <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-peek-rem-edit="${esc(r.id)}" title="Изменить"><i class="ph ph-pencil-simple"></i></button>
              <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-peek-rem-del="${esc(r.id)}" title="Удалить"><i class="ph ph-trash"></i></button>
            </span>
          </div>`).join('')}
        </div>` : ''}

        ${checklist.length ? `<div class="ts4-peek-checklist">
          ${checklist.map((c, idx) => `<label class="ts4-peek-check-row ${c.done ? 'is-done' : ''}">
            <input type="checkbox" class="ts4-checkbox" ${c.done ? 'checked' : ''} data-peek-cl="${idx}">
            <span>${esc(c.text)}</span>
          </label>`).join('')}
        </div>` : ''}

        <div class="ts4-peek-actions">
          <div class="ts4-peek-actions-main">
            ${caps.editable && src.domain !== 'timespace_reminder' ? `<button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-peek-edit><i class="ph ph-pencil-simple"></i>Изменить</button>` : ''}
            ${src.domain === 'timespace_reminder' ? `<button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-peek-edit-rem><i class="ph ph-pencil-simple"></i>Настроить</button>` : ''}
            ${canAddRem ? `<button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--xs" data-peek-add-rem><i class="ph ph-bell-ringing"></i>+ Напомнить</button>` : ''}
            ${item.kind === 'homework_deadline' ? `<button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-peek-prepare><i class="ph ph-book-open-text"></i>Запланировать подготовку</button>` : ''}
            ${item.kind === 'homework_deadline' && item.links?.open_source ? `<a class="ts4-btn ts4-btn--secondary ts4-btn--xs" href="${esc(item.links.open_source)}"><i class="ph ph-arrow-square-out"></i>Открыть ДЗ</a>` : ''}
            ${item.kind === 'official_lesson' && (item.links?.enter_room || item.links?.open_source || src.lesson_id) ? `<a class="ts4-btn ts4-btn--primary ts4-btn--xs" href="${esc(item.links?.enter_room || item.links?.open_source || `/lesson/${src.lesson_id}/room`)}"><i class="ph ph-door-open"></i>Открыть урок</a>` : ''}
            ${caps.completable && item.kind === 'study_session' ? `<button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--xs" data-peek-complete><i class="ph ph-check-circle"></i>${item.status === 'completed' ? 'Возобновить' : 'Выполнено'}</button>` : ''}
            ${caps.duplicable && item.kind === 'personal_event' && !src.series_id ? `<button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-peek-dup title="Дублировать"><i class="ph ph-copy"></i></button>` : ''}
          </div>
          ${caps.deletable ? `<button type="button" class="ts4-btn ts4-btn--danger ts4-btn--xs" data-peek-del aria-label="Удалить"><i class="ph ph-trash"></i>Удалить</button>` : ''}
        </div>
      </div>
    `;

    $('[data-peek-close]', peekPop).addEventListener('click', () => closePopover(peekPop));

    $$('[data-peek-cl]', peekPop).forEach(cb => {
      cb.addEventListener('change', async () => {
        if (!linkedTask || linkedTask.deleted_at) return;
        const idx = Number(cb.dataset.peekCl);
        const baseList = Array.isArray(linkedTask.checklist) ? linkedTask.checklist : checklist;
        const nextList = baseList.map((c, i) => i === idx ? { text: c.text, done: cb.checked } : { text: c.text, done: Boolean(c.done) });
        cb.closest('.ts4-peek-check-row')?.classList.toggle('is-done', cb.checked);
        try {
          const res = await api(`/api/timespace/tasks/${linkedTask.id}`, {
            method: 'PATCH',
            body: { revision: linkedTask.revision, checklist: nextList }
          });
          if (res.item) Object.assign(linkedTask, res.item);
          else linkedTask.checklist = nextList;
          renderAll();
        } catch (err) {
          cb.checked = !cb.checked;
          cb.closest('.ts4-peek-check-row')?.classList.toggle('is-done', cb.checked);
          showToast(err.message, { type: 'error' });
        }
      });
    });

    const editBtn = $('[data-peek-edit]', peekPop);
    if (editBtn) {
      editBtn.addEventListener('click', () => {
        closePopover(peekPop);
        if (item.kind === 'study_session') openStudyModal({ existingItem: item });
        else if (item.kind === 'planned_task_block') {
          const linked = state.tasks.find(t => String(t.id) === String(src.task_id));
          if (linked) openTaskModal(linked);
          else openEventModal(item);
        } else openEventModal(item);
      });
    }

    const editRemBtn = $('[data-peek-edit-rem]', peekPop);
    if (editRemBtn) {
      editRemBtn.addEventListener('click', () => {
        closePopover(peekPop);
        const remId = src.schedule_id || src.id || item.id.replace(/^reminder:/, '');
        const foundRem = (state.remindersList || []).find(r => String(r.id) === String(remId));
        openReminderModal({ existingReminder: foundRem || { id: remId, title: item.title, revision: src.revision ?? 0, target: { type: 'standalone' }, rule: { kind: 'absolute', absolute_at: item.start_at } } });
      });
    }

    const addRemBtn = $('[data-peek-add-rem]', peekPop);
    if (addRemBtn) {
      addRemBtn.addEventListener('click', () => {
        closePopover(peekPop);
        openReminderModal({ targetItem: item });
      });
    }

    $$('[data-peek-rem-edit]', peekPop).forEach(b => b.addEventListener('click', () => {
      closePopover(peekPop);
      const rem = (state.remindersList || []).find(r => String(r.id) === String(b.dataset.peekRemEdit));
      if (rem) openReminderModal({ existingReminder: rem, targetItem: item });
    }));

    $$('[data-peek-rem-del]', peekPop).forEach(b => b.addEventListener('click', async () => {
      const rem = (state.remindersList || []).find(r => String(r.id) === String(b.dataset.peekRemDel));
      await api(`/api/timespace/reminders/${b.dataset.peekRemDel}`, { method: 'DELETE', body: { revision: rem?.revision ?? 0 } }).catch(() => {});
      closePopover(peekPop);
      showToast('Напоминание удалено', { type: 'info' });
      await loadAll();
    }));

    const prepBtn = $('[data-peek-prepare]', peekPop);
    if (prepBtn) {
      prepBtn.addEventListener('click', () => {
        closePopover(peekPop);
        openStudyModal({
          title: `Подготовка: ${item.title}`,
          sourceType: src.submission_id ? 'submission' : undefined,
          sourceId: src.submission_id,
          date: state.focusedDate
        });
      });
    }

    const compBtn = $('[data-peek-complete]', peekPop);
    if (compBtn) {
      compBtn.addEventListener('click', async () => {
        const id = src.id || item.id.replace(/\D+/g, '');
        const next = item.status === 'completed' ? 'planned' : 'completed';
        try {
          await api(`/api/timespace/study-sessions/${id}`, {
            method: 'PATCH',
            body: { revision: src.revision, status: next }
          });
          closePopover(peekPop);
          showToast(next === 'completed' ? 'Подготовка отмечена выполненной' : 'Сессия возобновлена', { type: 'success' });
          await loadAll();
        } catch (err) {
          showToast(err.message, { type: 'error' });
        }
      });
    }

    const dupBtn = $('[data-peek-dup]', peekPop);
    if (dupBtn) {
      dupBtn.addEventListener('click', () => {
        const id = src.id || item.id.replace(/\D+/g, '');
        const runDup = async (dupBody) => {
          try {
            await api(`/api/timespace/events/${id}/duplicate`, { method: 'POST', body: dupBody });
            closePopover(peekPop);
            showToast('Создана копия события', { type: 'success' });
            await loadAll();
          } catch (err) {
            showToast(err.message, { type: 'error' });
          }
        };
        openMenuPopover(dupBtn, [
          { label: 'На тот же день', icon: 'ph-copy', onClick: () => runDup({ offset_days: 0 }) },
          { label: 'На завтра (+1 д)', icon: 'ph-arrow-right', onClick: () => runDup({ offset_days: 1 }) },
          { label: 'Через неделю (+7 д)', icon: 'ph-calendar-plus', onClick: () => runDup({ offset_days: 7 }) },
          {
            label: 'Выбрать дату…',
            icon: 'ph-calendar',
            onClick: () => openCalendarPopover(dupBtn, {
              valueIso: state.focusedDate,
              onSelect: d => runDup({ target_date: d })
            })
          }
        ]);
      });
    }

    const delBtn = $('[data-peek-del]', peekPop);
    if (delBtn) {
      delBtn.addEventListener('click', async () => {
        closePopover(peekPop);
        await handleItemDelete(item);
      });
    }

    openPopover(peekPop, anchorEl, { placement: 'right-start', toggle: false });
  }

  async function handleItemDelete(item) {
    const src = item.source || {};
    if (src.series_id) {
      const choice = await openConfirmDialog({
        title: 'Удаление повторяющегося события',
        copy: `Выбери, что именно удалить для «${item.title}»:`,
        submitLabel: 'Удалить',
        choices: [
          { value: 'this', label: 'Только это повторение' },
          { value: 'future', label: 'Это и все следующие' },
          { value: 'all', label: 'Удалить всю серию' }
        ]
      });
      if (!choice.confirmed) return;
      try {
        if (choice.choice === 'all') {
          await api(`/api/timespace/series/${src.series_id}`, { method: 'DELETE' });
          showToast('Серия удалена в корзину', {
            type: 'info',
            onUndo: async () => {
              await api(`/api/timespace/series/${src.series_id}/restore`, { method: 'POST', body: {} });
              await loadAll();
            }
          });
        } else {
          await api(`/api/timespace/series/${src.series_id}/exceptions`, {
            method: 'POST',
            body: {
              occurrence_key: src.occurrence_key,
              action: 'cancel',
              scope: choice.choice,
              series_revision: src.series_revision,
              exception_revision: src.exception_revision
            }
          });
          showToast('Повторение отменено', { type: 'success' });
        }
        await loadAll();
      } catch (err) {
        showToast(err.message, { type: 'error' });
      }
      return;
    }

    const remId = src.id || src.entity_id;
    if (src.domain === 'timespace_reminder' && remId) {
      const ok = await openConfirmDialog({
        title: 'Удалить напоминание?',
        copy: `Напоминание «${item.title}» будет удалено.`,
        submitLabel: 'Удалить'
      });
      if (!ok.confirmed) return;
      try {
        await api(`/api/timespace/reminders/${remId}`, { method: 'DELETE', body: { revision: src.revision ?? 0 } });
        showToast('Напоминание удалено', { type: 'info' });
        await loadAll();
      } catch (err) {
        showToast(err.message, { type: 'error' });
      }
      return;
    }

    const kindMap = {
      personal_event: 'event',
      study_session: 'study-session',
      planned_task_block: 'block'
    };
    const delKind = kindMap[item.kind];
    const id = src.id || item.id.replace(/\D+/g, '');
    if (!delKind || !id) return;

    const ok = await openConfirmDialog({
      title: 'Удалить запись?',
      copy: `Запись «${item.title}» будет перемещена в корзину, откуда её можно восстановить.`,
      submitLabel: 'В корзину'
    });
    if (!ok.confirmed) return;
    try {
      await api(`/api/timespace/${delKind}/${id}`, { method: 'DELETE' });
      await loadAll();
      showToast('Запись в корзине', {
        type: 'info',
        onUndo: async () => {
          await api(`/api/timespace/${delKind}/${id}/restore`, { method: 'POST', body: {} });
          await loadAll();
        }
      });
    } catch (err) {
      showToast(err.message, { type: 'error' });
    }
  }

  /* ------------------------------------------------------------------------
     14. ANCHORED SEARCH POPOVER & NOTIFICATION HUB POPOVER
     ------------------------------------------------------------------------ */
  const searchPop = $('[data-search-popover]');
  const searchInput = $('[data-search-input]');
  const searchScopeEl = $('[data-search-scope]');
  const searchResultsEl = $('[data-search-results]');
  let searchIdx = 0;

  function openSearchPopover(anchorEl) {
    state.searchExtended = false;
    state.searchExtraItems = [];
    searchIdx = 0;
    searchInput.value = '';
    renderSearchResults('');
    openPopover(searchPop, anchorEl, { placement: 'bottom-end', toggle: true });
    window.setTimeout(() => searchInput.focus(), 30);
  }

  function renderSearchResults(rawQuery) {
    const q = String(rawQuery || '').trim().toLowerCase();
    const pool = state.searchExtended ? state.searchExtraItems : state.items;
    searchScopeEl.innerHTML = `
      <span>${state.searchExtended ? 'Диапазон ±30 дней' : `Окно ${formatDateHuman(state.rangeStart, false)} – ${formatDateHuman(state.rangeEnd, false)}`}</span>
      ${!state.searchExtended ? `<button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-search-expand>Искать ±30 дней</button>` : '<span>Расширено</span>'}
    `;
    const expandBtn = $('[data-search-expand]', searchScopeEl);
    if (expandBtn) {
      expandBtn.addEventListener('click', async () => {
        expandBtn.classList.add('is-loading');
        try {
          const res = await fetchWindowItems(addDays(state.focusedDate, -30), addDays(state.focusedDate, 30));
          state.searchExtended = true;
          state.searchExtraItems = res.items || [];
          renderSearchResults(searchInput.value);
        } catch (err) {
          showToast(err.message, { type: 'error' });
        }
      });
    }

    const itemHits = pool.filter(it => !q || `${it.title} ${it.subtitle || ''} ${it.description || ''}`.toLowerCase().includes(q)).slice(0, 12);
    const taskHits = state.tasks.filter(t => t.status !== 'archived' && (!q || `${t.title} ${t.description || ''}`.toLowerCase().includes(q))).slice(0, 8);
    const hits = [
      ...itemHits.map(it => ({ type: 'item', item: it })),
      ...taskHits.map(t => ({ type: 'task', task: t }))
    ];

    if (!hits.length) {
      searchResultsEl.innerHTML = `<div class="ts4-empty ts4-empty--compact">
        ${renderEmptySvg('search')}
        <h4>Ничего не найдено</h4>
        <p>${!state.searchExtended ? 'Попробуй другой запрос или расширь поиск на ±30 дней.' : 'В ближайшие ±30 дней совпадений нет.'}</p>
      </div>`;
      return;
    }

    searchResultsEl.innerHTML = '';
    hits.forEach((h, i) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ts4-search-hit ${i === searchIdx ? 'is-selected' : ''}`;
      if (h.type === 'item') {
        const pal = itemColors(h.item);
        const meta = itemBadgeMeta(h.item);
        const p = itemLocalParts(h.item.start_at);
        const when = p ? `${formatDateHuman(p.dateIso, false)} · ${p.timeText}` : (h.item.start_date || '');
        btn.innerHTML = `
          <span class="ts4-color-dot" style="background:${esc(pal.accent)}"></span>
          <div style="min-width:0;">
            <div class="ts4-search-hit-title">${esc(h.item.title)}</div>
            <div class="ts4-search-hit-meta">${esc(when)}</div>
          </div>
          <span class="ts4-badge ${meta.badgeClass}">${esc(meta.label)}</span>
        `;
        btn.addEventListener('click', () => {
          closePopover(searchPop);
          if (p) state.focusedDate = p.dateIso;
          else if (h.item.start_date) state.focusedDate = h.item.start_date;
          loadAll().then(() => {
            const found = root.querySelector(`[data-item-id="${CSS.escape(String(h.item.id))}"]`) || $('[data-action="search-open"]');
            openQuickPeek(h.item, found);
          });
        });
      } else {
        btn.innerHTML = `
          <i class="ph ph-check-square" style="color:var(--cat-task-accent)"></i>
          <div style="min-width:0;">
            <div class="ts4-search-hit-title">${esc(h.task.title)}</div>
            <div class="ts4-search-hit-meta">${h.task.planned_on ? formatDateHuman(h.task.planned_on, false) : 'Дело во входящих'}</div>
          </div>
          <span class="ts4-badge ts4-badge--task">Дело</span>
        `;
        btn.addEventListener('click', () => {
          closePopover(searchPop);
          openTaskModal(h.task);
        });
      }
      searchResultsEl.appendChild(btn);
    });
  }

  searchInput.addEventListener('input', () => {
    searchIdx = 0;
    renderSearchResults(searchInput.value);
  });
  searchInput.addEventListener('keydown', e => {
    const btns = $$('.ts4-search-hit', searchResultsEl);
    if (!btns.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      searchIdx = (searchIdx + 1) % btns.length;
      btns.forEach((b, idx) => b.classList.toggle('is-selected', idx === searchIdx));
      btns[searchIdx].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      searchIdx = (searchIdx - 1 + btns.length) % btns.length;
      btns.forEach((b, idx) => b.classList.toggle('is-selected', idx === searchIdx));
      btns[searchIdx].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      btns[searchIdx]?.click();
    }
  });

  /* Notification Hub Popover */
  const notifPop = $('[data-notif-hub]');
  function updateNotifBadge() {
    const badge = $('[data-notif-badge]');
    if (!badge) return;
    const unread = state.notifications.filter(n => !n.is_read && !n.read_at).length;
    badge.textContent = String(unread);
    badge.hidden = unread === 0;
  }

  function openNotifPopover(anchorEl) {
    renderNotifHub();
    openPopover(notifPop, anchorEl, { placement: 'bottom-end', toggle: true });
  }

  function renderNotifHub() {
    const unreadCount = state.notifications.filter(n => !n.is_read && !n.read_at).length;
    const upcomingWithReminders = state.items.filter(it => Array.isArray(it.reminders) && it.reminders.length && itemLocalParts(it.start_at)?.dateIso >= state.today).slice(0, 3);

    notifPop.innerHTML = `
      <div class="ts4-popover-sheet-grip" aria-hidden="true"><span></span></div>
      <header class="ts4-notif-head">
        <h3>Напоминания ${unreadCount ? `<span class="ts4-tab-badge">${unreadCount}</span>` : ''}</h3>
        <div style="display:flex;gap:4px;">
          <button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-nf-new><i class="ph ph-plus"></i>Создать</button>
          <button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-nf-read-all ${unreadCount ? '' : 'disabled'}>Прочитать все</button>
        </div>
      </header>
      <div class="ts4-notif-list">
        ${state.notifications.length ? state.notifications.map(n => {
          const unread = !n.is_read && !n.read_at;
          const deliveryId = n.delivery_id || n.id;
          return `<article class="ts4-notif-card ${unread ? 'is-unread' : ''}">
            <div class="ts4-notif-card-top">
              <div>
                <div class="ts4-notif-card-title">${esc(n.title || n.message || 'Напоминание TimeSpace')}</div>
                ${n.body ? `<div class="ts4-notif-card-meta">${esc(n.body)}</div>` : ''}
              </div>
              <span class="ts4-badge ts4-badge--reminder">Входящее</span>
            </div>
            <div class="ts4-notif-card-actions">
              ${unread ? `<button type="button" class="ts4-btn ts4-btn--soft ts4-btn--xs" data-nf-read="${esc(n.id)}">Прочитано</button>` : ''}
              <button type="button" class="ts4-btn ts4-btn--secondary ts4-btn--xs" data-nf-snooze="${esc(deliveryId)}">Отложить <i class="ph ph-caret-down"></i></button>
            </div>
          </article>`;
        }).join('') : `<div class="ts4-empty ts4-empty--compact">
          ${renderEmptySvg('notif')}
          <h4>Новых уведомлений нет</h4>
          <p>Когда подойдёт время напоминания перед уроком или дедлайном, оно появится здесь.</p>
        </div>`}
        ${(state.remindersList || []).length ? `<div style="padding-top:6px;">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;color:var(--ts-muted);margin-bottom:5px;">Настроенные правила (${state.remindersList.length})</div>
          ${state.remindersList.slice(0, 6).map(r => `
            <div class="ts4-notif-card" style="padding:8px 10px;flex-direction:row;align-items:center;justify-content:space-between;gap:8px;">
              <div style="min-width:0;overflow:hidden;">
                <div class="ts4-notif-card-title" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(r.title || 'Напоминание')}</div>
                <div class="ts4-notif-card-meta">${esc(formatReminderRuleStudent(r))}</div>
              </div>
              <div style="display:flex;gap:3px;flex-shrink:0;">
                <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-nf-rem-edit="${esc(r.id)}" title="Изменить"><i class="ph ph-pencil-simple"></i></button>
                <button type="button" class="ts4-btn ts4-btn--icon ts4-btn--xs ts4-btn--ghost" data-nf-rem-del="${esc(r.id)}" title="Удалить"><i class="ph ph-trash"></i></button>
              </div>
            </div>`).join('')}
        </div>` : (upcomingWithReminders.length ? `<div style="padding-top:6px;">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;color:var(--ts-muted);margin-bottom:5px;">Запланировано на ближайшее время</div>
          ${upcomingWithReminders.map(it => {
            const p = itemLocalParts(it.start_at);
            return `<div class="ts4-notif-card" style="padding:8px 10px;">
              <div class="ts4-notif-card-title">${esc(it.title)}</div>
              <div class="ts4-notif-card-meta">${p ? `${formatDateHuman(p.dateIso, false)} · ${p.timeText}` : ''} · ${it.reminders.length} напом.</div>
            </div>`;
          }).join('')}
        </div>` : '')}
      </div>
      <footer class="ts4-notif-foot">
        <button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-nf-quiet><i class="ph ph-moon-stars"></i>Тихие часы</button>
        <button type="button" class="ts4-btn ts4-btn--ghost ts4-btn--xs" data-nf-close>Закрыть</button>
      </footer>
    `;

    const newRemBtn = $('[data-nf-new]', notifPop);
    if (newRemBtn) newRemBtn.addEventListener('click', () => { closePopover(notifPop); openReminderModal({}); });
    $$('[data-nf-rem-edit]', notifPop).forEach(b => b.addEventListener('click', () => {
      const rem = (state.remindersList || []).find(r => String(r.id) === String(b.dataset.nfRemEdit));
      if (rem) { closePopover(notifPop); openReminderModal({ existingReminder: rem }); }
    }));
    $$('[data-nf-rem-del]', notifPop).forEach(b => b.addEventListener('click', async () => {
      const rem = (state.remindersList || []).find(r => String(r.id) === String(b.dataset.nfRemDel));
      await api(`/api/timespace/reminders/${b.dataset.nfRemDel}`, { method: 'DELETE', body: { revision: rem?.revision ?? 0 } }).catch(() => {});
      await loadAll();
      renderNotifHub();
    }));

    $$('[data-nf-read]', notifPop).forEach(btn => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/timespace/reminder-notifications/${btn.dataset.nfRead}/read`, { method: 'POST', body: {} });
          await loadAll();
          renderNotifHub();
        } catch (err) {
          showToast(err.message, { type: 'error' });
        }
      });
    });

    const readAllBtn = $('[data-nf-read-all]', notifPop);
    if (readAllBtn) {
      readAllBtn.addEventListener('click', async () => {
        const unread = state.notifications.filter(n => !n.is_read && !n.read_at);
        await Promise.all(unread.map(n => api(`/api/timespace/reminder-notifications/${n.id}/read`, { method: 'POST', body: {} }).catch(() => {})));
        await loadAll();
        renderNotifHub();
      });
    }

    $$('[data-nf-snooze]', notifPop).forEach(btn => {
      btn.addEventListener('click', () => {
        const delId = btn.dataset.nfSnooze;
        openMenuPopover(btn, [
          { label: 'На 10 минут', icon: 'ph-clock', onClick: () => snoozeDelivery(delId, 10) },
          { label: 'На 30 минут', icon: 'ph-clock', onClick: () => snoozeDelivery(delId, 30) },
          { label: 'На 1 час', icon: 'ph-clock-countdown', onClick: () => snoozeDelivery(delId, 60) },
          {
            label: 'Выбрать время…',
            icon: 'ph-calendar-check',
            onClick: () => openTimePopover(btn, {
              value: itemLocalParts(new Date(Date.now() + 15 * 60000).toISOString())?.timeText || '12:00',
              onSelect: async hm => {
                try {
                  await api(`/api/timespace/reminder-deliveries/${delId}/snooze`, {
                    method: 'POST',
                    body: { local_date: state.today, local_time: hm, timezone: viewerZone() }
                  });
                  showToast(`Отложено до ${hm}`, { type: 'success' });
                  await loadAll();
                  if (notifPop.matches(':popover-open')) renderNotifHub();
                } catch (err) {
                  showToast(err.message || 'Не удалось отложить', { type: 'error' });
                }
              }
            })
          }
        ]);
      });
    });

    $('[data-nf-quiet]', notifPop).addEventListener('click', () => {
      closePopover(notifPop);
      openQuietHoursModal();
    });
    $('[data-nf-close]', notifPop).addEventListener('click', () => closePopover(notifPop));
  }

  async function snoozeDelivery(deliveryId, minutes) {
    try {
      await api(`/api/timespace/reminder-deliveries/${deliveryId}/snooze`, {
        method: 'POST',
        body: { minutes: minutes }
      });
      showToast(`Отложено на ${minutes} мин`, { type: 'success' });
      await loadAll();
      if (notifPop.matches(':popover-open')) renderNotifHub();
    } catch (err) {
      showToast(err.message || 'Не удалось отложить напоминание', { type: 'error' });
    }
  }

  /* ------------------------------------------------------------------------
     15. EVENT BINDINGS, GLOBAL ACTIONS & KEYBOARD SHORTCUTS
     ------------------------------------------------------------------------ */
  function stepPeriod(dir) {
    if (state.view === 'day') state.focusedDate = addDays(state.focusedDate, dir);
    else if (state.view === 'week') state.focusedDate = addDays(state.focusedDate, dir * 7);
    else if (state.view === 'month') {
      const d = parseIsoDate(state.focusedDate);
      d.setUTCMonth(d.getUTCMonth() + dir);
      state.focusedDate = toIsoDate(d);
    } else state.focusedDate = addDays(state.focusedDate, dir * 14);
    state.miniMonth = startOfMonth(state.focusedDate);
    loadAll();
  }

  $$('[data-action="prev"]').forEach(b => b.addEventListener('click', () => stepPeriod(-1)));
  $$('[data-action="next"]').forEach(b => b.addEventListener('click', () => stepPeriod(1)));
  $$('[data-action="today"]').forEach(b => b.addEventListener('click', () => {
    state.focusedDate = state.today;
    state.miniMonth = startOfMonth(state.today);
    state.scrollAnchor.policy = 'today';
    loadAll();
  }));

  $$('[data-action="date-picker"]').forEach(b => b.addEventListener('click', () => {
    openDatePopover(b, {
      valueIso: state.focusedDate,
      allowSwitchDay: state.view !== 'day',
      onSelect: (iso, openDay) => {
        captureScrollAnchor();
        state.focusedDate = iso;
        state.miniMonth = startOfMonth(iso);
        if (openDay) state.view = 'day';
        loadAll();
      }
    });
  }));

  $$('.ts4-view-switcher button').forEach(btn => {
    btn.addEventListener('click', () => {
      captureScrollAnchor();
      state.view = btn.dataset.view;
      safeStorageSet(window.innerWidth <= 768 ? 'ts4_view_mobile' : 'ts4_view_desktop', state.view);
      loadAll();
    });
  });

  $$('[data-action="search-open"]').forEach(b => b.addEventListener('click', () => openSearchPopover(b)));
  $$('[data-action="notifications"]').forEach(b => b.addEventListener('click', () => openNotifPopover(b)));
  $$('[data-action="time-lens"]').forEach(b => b.addEventListener('click', () => {
    state.lensOpen = !state.lensOpen;
    renderTimeLens();
  }));

  $$('[data-action="create"]').forEach(b => b.addEventListener('click', () => {
    openQuickComposer(b, { kind: 'event', date: state.focusedDate, start: '16:00', end: '17:00' });
  }));

  $$('[data-action="more-menu"]').forEach(b => b.addEventListener('click', () => {
    openMenuPopover(b, [
      { label: 'Новый календарь', icon: 'ph-folder-plus', onClick: () => openCalendarModal(null) },
      { label: 'Сессия подготовки', icon: 'ph-book-open-text', onClick: () => openStudyModal({ date: state.focusedDate }) },
      { label: 'Новая детальная задача', icon: 'ph-check-square-offset', onClick: () => openTaskModal(null) },
      { label: 'Тихие часы', icon: 'ph-moon-stars', onClick: () => openQuietHoursModal() },
      { label: 'Корзина и архив', icon: 'ph-trash', onClick: () => openTrashModal() },
      { divider: true },
      { label: 'Часовой пояс в профиле', icon: 'ph-globe', onClick: () => { window.location.href = '/workspace/profile'; } }
    ]);
  }));

  $$('[data-action="timezone-info"]').forEach(b => b.addEventListener('click', () => {
    const msg = BooTz?.timezoneExplanation?.(viewerZone(), new Date().toISOString()) || `Текущий часовой пояс: ${viewerZone()}`;
    showToast(msg, { type: 'info', duration: 5500 });
  }));

  $$('[data-action="new-calendar"]').forEach(b => b.addEventListener('click', () => openCalendarModal(null)));
  $$('[data-action="new-task"]').forEach(b => b.addEventListener('click', () => openTaskModal(null)));
  $$('[data-action="quiet-hours"]').forEach(b => b.addEventListener('click', () => openQuietHoursModal()));
  $$('[data-action="trash"]').forEach(b => b.addEventListener('click', () => openTrashModal()));

  // Dock Tabs & Mobile Drawer
  const dock = $('[data-dock]');
  const dockBackdrop = $('[data-dock-backdrop]');
  function setDockOpen(open) {
    if (dock) dock.classList.toggle('is-open', open);
    if (dockBackdrop) dockBackdrop.hidden = !open;
  }
  $$('[data-action="toggle-dock"]').forEach(b => b.addEventListener('click', () => setDockOpen(true)));
  $$('[data-action="close-dock"]').forEach(b => b.addEventListener('click', () => setDockOpen(false)));
  if (dockBackdrop) dockBackdrop.addEventListener('click', () => setDockOpen(false));

  $$('[data-dock-tab]').forEach(tab => {
    tab.addEventListener('click', () => {
      state.dockTab = tab.dataset.dockTab;
      $$('[data-dock-tab]').forEach(t => {
        const act = t.dataset.dockTab === state.dockTab;
        t.classList.toggle('is-active', act);
        t.setAttribute('aria-selected', act ? 'true' : 'false');
      });
      $$('[data-dock-panel]').forEach(p => {
        const act = p.dataset.dockPanel === state.dockTab;
        p.classList.toggle('is-active', act);
        p.hidden = !act;
      });
    });
  });

  // Inline Quick Add Task in Inbox
  const inboxQuickForm = $('[data-inbox-quick-form]');
  const inboxQuickInput = $('[data-inbox-quick-input]');
  if (inboxQuickForm && inboxQuickInput) {
    inboxQuickForm.addEventListener('submit', async e => {
      e.preventDefault();
      const title = inboxQuickInput.value.trim();
      if (!title) return;
      inboxQuickInput.disabled = true;
      try {
        await api('/api/timespace/tasks', {
          method: 'POST',
          body: {
            title,
            calendar_id: defaultCalendarId() || undefined,
            timezone: viewerZone(),
            idempotency_key: uuidKey()
          }
        });
        inboxQuickInput.value = '';
        showToast('Дело добавлено', { type: 'success' });
        await loadAll();
      } catch (err) {
        showToast(err.message, { type: 'error' });
      } finally {
        inboxQuickInput.disabled = false;
        inboxQuickInput.focus();
      }
    });
  }

  $$('[data-inbox-mode]').forEach(btn => {
    btn.addEventListener('click', () => {
      state.inboxFilter = btn.dataset.inboxMode;
      renderInbox();
    });
  });

  // Zoom Slider & Hour Span Toggle
  const zoomRange = $('[data-zoom]');
  if (zoomRange) {
    zoomRange.addEventListener('input', () => {
      captureScrollAnchor();
      state.hourHeight = Number(zoomRange.value) || 64;
      renderAll();
    });
  }
  const zoomOutBtn = $('[data-action="zoom-out"]');
  const zoomInBtn = $('[data-action="zoom-in"]');
  if (zoomOutBtn) zoomOutBtn.addEventListener('click', () => {
    captureScrollAnchor();
    state.hourHeight = Math.max(48, state.hourHeight - 8);
    renderAll();
  });
  if (zoomInBtn) zoomInBtn.addEventListener('click', () => {
    captureScrollAnchor();
    state.hourHeight = Math.min(96, state.hourHeight + 8);
    renderAll();
  });
  const toggleHoursBtn = $('[data-action="toggle-hours"]');
  if (toggleHoursBtn) {
    toggleHoursBtn.addEventListener('click', () => {
      captureScrollAnchor();
      if (state.startHour === 0 && state.endHour === 24) {
        state.startHour = 7;
        state.endHour = 23;
      } else {
        state.startHour = 0;
        state.endHour = 24;
      }
      renderAll();
    });
  }

  function syncStudentModalScrollLock() {
    const hasModal = Boolean([mainDialog, confirmDialog].some(d => d && d.open));
    document.documentElement.classList.toggle('ts4-modal-open', hasModal);
    document.body.classList.toggle('ts4-modal-open', hasModal);
  }

  function canScrollElementByWheel(el, deltaY) {
    if (!el || el.clientHeight <= 0 || el.scrollHeight <= el.clientHeight + 1) return false;
    const style = window.getComputedStyle(el);
    if (!/(auto|scroll|overlay)/.test(style.overflowY)) return false;
    if (deltaY > 0) return el.scrollTop + el.clientHeight < el.scrollHeight - 1;
    if (deltaY < 0) return el.scrollTop > 1;
    return true;
  }

  [mainDialog, confirmDialog].forEach(dlg => {
    if (!dlg) return;
    const obs = new MutationObserver(syncStudentModalScrollLock);
    obs.observe(dlg, { attributes: true, attributeFilter: ['open'] });
    dlg.addEventListener('cancel', e => {
      if (openOverlays.length > 0 || performance.now() - lastPopoverEscAt < 120) {
        e.preventDefault();
        if (openOverlays.length > 0) {
          lastPopoverEscAt = performance.now();
          closeTopmostPopover(true);
        }
      }
    });
    dlg.addEventListener('close', () => {
      for (let i = openOverlays.length - 1; i >= 0; i--) {
        const anchor = openOverlays[i].anchorEl;
        if (anchor && typeof anchor.closest === 'function' && anchor.closest('dialog') === dlg) {
          closePopover(openOverlays[i].popEl, false);
        }
      }
      syncStudentModalScrollLock();
    });
  });

  document.addEventListener('wheel', e => {
    const activeDlg = [confirmDialog, mainDialog].find(d => d && d.open);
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

  // Non-conflicting Keyboard Shortcuts (Escape for topmost popover, '/' for TimeSpace Search)
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (openOverlays.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        lastPopoverEscAt = performance.now();
        closeTopmostPopover(true);
        return;
      }
    }
    const tag = document.activeElement?.tagName;
    const isTyping = tag === 'INPUT' || tag === 'TEXTAREA' || document.activeElement?.isContentEditable;
    if (e.key === '/' && !isTyping && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      const trigger = $('[data-action="search-open"]');
      if (trigger) openSearchPopover(trigger);
    }
  }, true);

  // BooStudy Live — мгновенные обновления расписания ученика без перезагрузки страницы
  (function wireBooLiveStudent() {
    let syncTimer = null;
    const pendingHighlight = new Map();

    function applyHighlights() {
      if (!window.BooLive || !pendingHighlight.size) return;
      pendingHighlight.forEach((mode, lid) => {
        document.querySelectorAll(`.ts4-event[data-lesson-id="${lid}"], [data-lesson-id="${lid}"]`).forEach((el) => {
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
        const scroller = document.querySelector('.ts4-grid-scroll, .ts4-main, main');
        const prevScroll = scroller ? scroller.scrollTop : 0;
        await loadAll();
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
          const cards = document.querySelectorAll(`.ts4-event[data-lesson-id="${lid}"], [data-lesson-id="${lid}"]`);
          if (cards.length) {
            cards.forEach((el) => window.BooLive.exit(el, () => {}));
            setTimeout(() => scheduleLiveRefresh(), 240);
            return;
          }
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

  // Start
  loadAll();
})();
