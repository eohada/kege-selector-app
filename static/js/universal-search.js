/* ==========================================================================
   BooStudy v3.51.2 — Universal Search Command Palette (Ctrl+K) & BooLinks Picker
   - Strict QA visibility filtering & staff exclusion (server-side)
   - Rich 2-line metadata + colored status badges
   - Contextual subfilters: student chip/select, lesson_status, assignment_status,
     task_course_id, task_number
   - Real offset/limit pagination with honest counter ("Показано X из Y"),
     "Показать ещё (+20)" button, and infinite scroll loading
   - BooModalScrollLock (0 px scroll-bleed)
   ========================================================================== */
(function () {
  'use strict';

  if (window.BooUniversalSearch) return;

  const GROUP_LABELS = {
    students: 'Ученики и группы',
    lessons: 'Уроки',
    assignments: 'Работы и задачи',
    tasks: 'Банк задач',
    analytics: 'Аналитика и точки',
    theory: 'Теория и курсы',
    files: 'Файлы и материалы',
    notes: 'Заметки и комментарии',
    requests: 'Обращения',
    pages: 'Разделы платформы',
  };
  const GROUP_ORDER = ['analytics', 'students', 'lessons', 'assignments', 'tasks', 'theory', 'files', 'notes', 'requests', 'pages'];

  const LESSON_SUBFILTERS = [
    { key: 'recent', label: 'Недавние и проведённые' },
    { key: 'completed', label: 'Только проведённые' },
    { key: 'planned', label: 'Запланированные' },
    { key: 'rescheduled_cancelled', label: 'Перенесённые / Отменённые' },
    { key: 'all', label: 'Все' },
  ];
  const ASSIGNMENT_SUBFILTERS = [
    { key: 'all', label: 'Все' },
    { key: 'active', label: 'На проверке / Активные' },
    { key: 'graded', label: 'Проверенные' },
    { key: 'overdue', label: 'Просроченные' },
  ];
  const PAGE_SIZE = 20;

  function getUserId() {
    const meta = document.querySelector('meta[name="current-user-id"]');
    return meta ? (meta.getAttribute('content') || 'anon') : 'anon';
  }
  function recentKey() { return 'boo_recent_search_v1_' + getUserId(); }
  function loadRecents() {
    try {
      const raw = window.localStorage.getItem(recentKey());
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr.slice(0, 6) : [];
    } catch (_) { return []; }
  }
  function pushRecent(item) {
    if (!item || !item.url || !item.title) return;
    try {
      const list = loadRecents().filter(function (x) { return !(x.type === item.type && x.id === item.id); });
      list.unshift({
        type: item.type || 'page',
        id: String(item.id || item.url),
        title: String(item.title).slice(0, 120),
        subtitle: String(item.subtitle || '').slice(0, 140),
        preview: String(item.preview || '').slice(0, 120),
        url: item.url,
        icon: item.icon || 'ph-arrow-up-right',
        badge: item.badge || '',
        badge_tone: item.badge_tone || 'slate',
        drillable: Boolean(item.drillable),
      });
      window.localStorage.setItem(recentKey(), JSON.stringify(list.slice(0, 6)));
    } catch (_) {}
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  let state = {
    open: false,
    mode: 'navigate', // 'navigate' | 'insert_link'
    onSelect: null,
    contextStudentId: null,
    contextStudentName: null,
    contextLessonId: null,
    category: 'all',
    lessonStatus: 'recent',
    assignmentStatus: 'all',
    taskCourseId: '',
    taskNumber: '',
    drillType: '',
    drillId: '',
    breadcrumb: null,
    categories: [],
    facets: { students: [], courses: [] },
    items: [],
    total: 0,
    hasMore: false,
    nextOffset: 0,
    loadingMore: false,
    activeIndex: -1,
    timer: 0,
    fetchSeq: 0,
    abortCtrl: null,
    appendAbortCtrl: null,
    returnFocus: null,
  };

  let dom = null;

  function ensureDom() {
    if (dom) return dom;
    let overlay = document.getElementById('boo-universal-search-overlay');
    if (!overlay) {
      overlay = el('div', 'bus-overlay');
      overlay.id = 'boo-universal-search-overlay';
      overlay.hidden = true;
      overlay.setAttribute('role', 'dialog');
      overlay.setAttribute('aria-modal', 'true');
      overlay.setAttribute('aria-label', 'Универсальный поиск по BooStudy');
      document.body.appendChild(overlay);
    }
    overlay.innerHTML = '';

    const dialog = el('div', 'bus-dialog');

    const head = el('div', 'bus-head');
    const searchIcon = el('i', 'ph-bold ph-magnifying-glass bus-head-icon');
    searchIcon.setAttribute('aria-hidden', 'true');
    const input = el('input', 'bus-input');
    input.type = 'search';
    input.setAttribute('aria-label', 'Поисковый запрос');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('spellcheck', 'false');

    const modeBadge = el('span', 'bus-mode-badge', 'Вставить ссылку');
    modeBadge.hidden = true;
    const countEl = el('span', 'bus-count');
    countEl.hidden = true;
    const clearBtn = el('button', 'bus-icon-btn');
    clearBtn.type = 'button';
    clearBtn.title = 'Очистить';
    clearBtn.setAttribute('aria-label', 'Очистить запрос');
    clearBtn.hidden = true;
    clearBtn.appendChild(el('i', 'ph-bold ph-backspace'));
    const closeBtn = el('button', 'bus-icon-btn');
    closeBtn.type = 'button';
    closeBtn.title = 'Закрыть (Esc)';
    closeBtn.setAttribute('aria-label', 'Закрыть поиск');
    closeBtn.appendChild(el('i', 'ph-bold ph-x'));
    head.append(searchIcon, input, modeBadge, countEl, clearBtn, closeBtn);

    const breadcrumb = el('div', 'bus-breadcrumb');
    breadcrumb.hidden = true;
    const backBtn = el('button', 'bus-back-btn');
    backBtn.type = 'button';
    backBtn.append(el('i', 'ph-bold ph-arrow-left'), document.createTextNode(' Назад к поиску'));
    const crumbTitle = el('span', 'bus-crumb-title');
    const crumbSub = el('span', 'bus-crumb-sub');
    breadcrumb.append(backBtn, crumbTitle, crumbSub);

    const cats = el('div', 'bus-cats');
    cats.setAttribute('role', 'tablist');
    cats.setAttribute('aria-label', 'Категории поиска');

    const subfilters = el('div', 'bus-subfilters');
    subfilters.hidden = true;

    const body = el('div', 'bus-body');
    body.setAttribute('data-boo-scroll-area', '');
    body.setAttribute('role', 'listbox');

    const foot = el('div', 'bus-foot');
    const hints = el('div', 'bus-hints');
    const h1 = el('span');
    h1.append(el('kbd', 'bus-kbd', '↑↓'), document.createTextNode(' выбор'));
    const h2 = el('span');
    const h2Text = document.createTextNode(' открыть');
    h2.append(el('kbd', 'bus-kbd', 'Enter'), h2Text);
    const h3 = el('span');
    const h3Text = document.createTextNode(' внутрь');
    h3.append(el('kbd', 'bus-kbd', '→'), h3Text);
    const h4 = el('span');
    h4.append(el('kbd', 'bus-kbd', 'Esc'), document.createTextNode(' закрыть'));
    hints.append(h1, h2, h3, h4);
    foot.append(hints, el('span', '', 'BooSearch · RBAC'));

    dialog.append(head, breadcrumb, cats, subfilters, body, foot);
    overlay.appendChild(dialog);

    dom = { overlay, dialog, input, modeBadge, countEl, clearBtn, closeBtn, breadcrumb, backBtn, crumbTitle, crumbSub, cats, subfilters, body, h2Text, h3Text };

    overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
    closeBtn.addEventListener('click', close);
    clearBtn.addEventListener('click', function () {
      dom.input.value = '';
      dom.clearBtn.hidden = true;
      dom.input.focus();
      scheduleFetch(0, false);
    });
    backBtn.addEventListener('click', exitDrill);
    input.addEventListener('input', function () {
      dom.clearBtn.hidden = !input.value;
      scheduleFetch(150, false);
    });
    input.addEventListener('keydown', onKeyDown);

    // Infinite scroll auto-load
    body.addEventListener('scroll', function () {
      if (!state.open || !state.hasMore || state.loadingMore || state.drillType) return;
      if (body.scrollHeight - body.scrollTop - body.clientHeight < 140) {
        doFetch(true);
      }
    });

    return dom;
  }

  function updateCountLabel() {
    if (!dom) return;
    if (!state.items.length) {
      dom.countEl.hidden = true;
      return;
    }
    dom.countEl.hidden = false;
    if (state.total > state.items.length) {
      dom.countEl.textContent = 'Показано ' + state.items.length + ' из ' + state.total;
    } else {
      dom.countEl.textContent = String(state.total || state.items.length);
    }
  }

  function exitDrill() {
    if (!state.drillType) return;
    state.drillType = '';
    state.drillId = '';
    state.breadcrumb = null;
    dom.input.value = '';
    dom.clearBtn.hidden = true;
    updateBreadcrumb();
    scheduleFetch(0, false);
    dom.input.focus();
  }

  function enterDrill(item) {
    if (!item || !item.drillable) return;
    state.drillType = item.type;
    state.drillId = String(item.id);
    dom.input.value = '';
    dom.clearBtn.hidden = true;
    scheduleFetch(0, false);
    dom.input.focus();
  }

  function browseCategory(catKey) {
    state.category = catKey;
    state.drillType = '';
    state.drillId = '';
    state.breadcrumb = null;
    if (dom) {
      dom.input.value = '';
      dom.clearBtn.hidden = true;
    }
    renderCategories();
    renderSubfilters();
    scheduleFetch(0, false);
    if (dom) dom.input.focus();
  }

  function updateBreadcrumb() {
    if (!dom) return;
    if (dom.h2Text) dom.h2Text.textContent = state.mode === 'insert_link' ? ' вставить чип' : ' открыть';
    if (dom.h3Text) dom.h3Text.textContent = state.mode === 'insert_link' ? ' внутрь (урок / задача)' : ' внутрь';
    if (state.drillType && state.breadcrumb) {
      dom.breadcrumb.hidden = false;
      dom.crumbTitle.textContent = state.breadcrumb.title || '';
      dom.crumbSub.textContent = state.breadcrumb.subtitle || '';
      dom.cats.hidden = true;
      dom.subfilters.hidden = true;
      dom.input.placeholder = state.drillType === 'assignment'
        ? 'Фильтр по задачам внутри работы (например №7)…'
        : 'Фильтр по разделам, урокам, номерам матрицы…';
    } else {
      dom.breadcrumb.hidden = true;
      dom.cats.hidden = state.categories.length === 0;
      dom.input.placeholder = state.mode === 'insert_link'
        ? 'Найдите конкретный урок, работу, задачу, №7 или файл…'
        : 'Поиск: ученик, урок 28.12, работа, №7, #12538, файл, раздел…';
      renderSubfilters();
    }
  }

  function renderCategories() {
    if (!dom) return;
    dom.cats.innerHTML = '';
    state.categories.forEach(function (cat) {
      const btn = el('button', 'bus-cat-chip' + (state.category === cat.key ? ' is-active' : ''), cat.label);
      btn.type = 'button';
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', String(state.category === cat.key));
      btn.addEventListener('click', function () {
        state.category = cat.key;
        renderCategories();
        renderSubfilters();
        scheduleFetch(0, false);
        dom.input.focus();
      });
      dom.cats.appendChild(btn);
    });
    updateBreadcrumb();
  }

  function renderSubfilters() {
    if (!dom || state.drillType) return;
    const bar = dom.subfilters;
    bar.innerHTML = '';
    let hasAny = false;

    // 1. Contextual student chip (removable!)
    if (state.contextStudentId && state.contextStudentName) {
      hasAny = true;
      const chip = el('span', 'bus-ctx-chip');
      chip.appendChild(document.createTextNode('Только: ' + state.contextStudentName));
      const x = el('button', 'bus-ctx-chip-x', '×');
      x.type = 'button';
      x.title = 'Искать по всем ученикам';
      x.setAttribute('aria-label', 'Снять фильтр по ученику');
      x.addEventListener('click', function () {
        state.contextStudentId = null;
        state.contextStudentName = null;
        renderSubfilters();
        scheduleFetch(0, false);
      });
      chip.appendChild(x);
      bar.appendChild(chip);
    } else if (
      state.facets.students &&
      state.facets.students.length > 0 &&
      ['lessons', 'assignments', 'analytics', 'notes', 'requests'].indexOf(state.category) !== -1
    ) {
      hasAny = true;
      const sel = el('select', 'bus-sub-select');
      sel.setAttribute('aria-label', 'Фильтр по ученику');
      sel.appendChild(new Option('Все ученики', ''));
      state.facets.students.forEach(function (s) {
        sel.appendChild(new Option(s.name, String(s.id)));
      });
      sel.value = state.contextStudentId ? String(state.contextStudentId) : '';
      sel.addEventListener('change', function () {
        state.contextStudentId = sel.value || null;
        const found = state.facets.students.find(function (s) { return String(s.id) === sel.value; });
        state.contextStudentName = found ? found.name : null;
        renderSubfilters();
        scheduleFetch(0, false);
      });
      bar.appendChild(sel);
    }

    // 2. Category-specific pills / selects
    if (state.category === 'lessons') {
      hasAny = true;
      LESSON_SUBFILTERS.forEach(function (f) {
        const b = el('button', 'bus-sub-pill' + (state.lessonStatus === f.key ? ' is-active' : ''), f.label);
        b.type = 'button';
        b.addEventListener('click', function () {
          state.lessonStatus = f.key;
          renderSubfilters();
          scheduleFetch(0, false);
        });
        bar.appendChild(b);
      });
    } else if (state.category === 'assignments') {
      hasAny = true;
      ASSIGNMENT_SUBFILTERS.forEach(function (f) {
        const b = el('button', 'bus-sub-pill' + (state.assignmentStatus === f.key ? ' is-active' : ''), f.label);
        b.type = 'button';
        b.addEventListener('click', function () {
          state.assignmentStatus = f.key;
          renderSubfilters();
          scheduleFetch(0, false);
        });
        bar.appendChild(b);
      });
    } else if (state.category === 'tasks') {
      hasAny = true;
      const cSel = el('select', 'bus-sub-select');
      cSel.setAttribute('aria-label', 'Фильтр по курсу');
      cSel.appendChild(new Option('Все курсы', ''));
      (state.facets.courses || []).forEach(function (c) {
        cSel.appendChild(new Option(c.title, String(c.id)));
      });
      cSel.value = state.taskCourseId || '';
      cSel.addEventListener('change', function () {
        state.taskCourseId = cSel.value;
        scheduleFetch(0, false);
      });
      bar.appendChild(cSel);

      const nSel = el('select', 'bus-sub-select');
      nSel.setAttribute('aria-label', 'Фильтр по номеру задания');
      nSel.appendChild(new Option('Любой номер', ''));
      nSel.appendChild(new Option('Авторское', '0'));
      for (let n = 1; n <= 27; n += 1) {
        nSel.appendChild(new Option('№' + n, String(n)));
      }
      nSel.value = state.taskNumber || '';
      nSel.addEventListener('change', function () {
        state.taskNumber = nSel.value;
        scheduleFetch(0, false);
      });
      bar.appendChild(nSel);
    }

    bar.hidden = !hasAny;
  }

  function selectItem(item, forceInsert) {
    if (!item) return;
    if (state.mode === 'insert_link' && !forceInsert && item.type === 'page' && item.browse_category) {
      browseCategory(item.browse_category);
      return;
    }
    if (state.mode === 'insert_link' && typeof state.onSelect === 'function') {
      const cb = state.onSelect;
      close();
      cb(item);
      return;
    }
    pushRecent(item);
    close();
    if (item.url) window.location.href = item.url;
  }

  function buildRow(item, flatIndex) {
    const row = el('div', 'bus-row' + (flatIndex === state.activeIndex ? ' is-active' : ''));
    row.setAttribute('role', 'option');
    row.setAttribute('data-flat-idx', String(flatIndex));
    row.setAttribute('aria-selected', String(flatIndex === state.activeIndex));

    const iconWrap = el('span', 'bus-row-icon');
    const ic = el('i', 'ph-bold ' + (item.icon || 'ph-arrow-up-right'));
    ic.setAttribute('aria-hidden', 'true');
    iconWrap.appendChild(ic);

    const copy = el('span', 'bus-row-copy');
    copy.appendChild(el('span', 'bus-row-title', item.title || 'Без названия'));
    if (item.subtitle) copy.appendChild(el('span', 'bus-row-sub', item.subtitle));
    if (item.preview) copy.appendChild(el('span', 'bus-row-preview', item.preview));

    row.append(iconWrap, copy);

    if (item.badge) {
      const tone = item.badge_tone || 'slate';
      row.appendChild(el('span', 'bus-row-badge bus-badge-' + tone, item.badge));
    }

    if (state.mode === 'insert_link' && item.type === 'page' && item.browse_category) {
      const browseBtn = el('button', 'bus-drill-btn');
      browseBtn.type = 'button';
      browseBtn.append(document.createTextNode('Выбрать '), el('i', 'ph-bold ph-arrow-right'));
      browseBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        browseCategory(item.browse_category);
      });
      const rawBtn = el('button', 'bus-page-link-btn', 'Ссылка');
      rawBtn.type = 'button';
      rawBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        selectItem(item, true);
      });
      row.append(rawBtn, browseBtn);
    } else if (item.drillable) {
      const drillBtn = el('button', 'bus-drill-btn');
      drillBtn.type = 'button';
      drillBtn.append(document.createTextNode((item.drill_label || 'Внутрь') + ' '), el('i', 'ph-bold ph-arrow-right'));
      drillBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        enterDrill(item);
      });
      row.appendChild(drillBtn);
    }

    row.addEventListener('mouseenter', function () { setActiveIndex(flatIndex, false); });
    row.addEventListener('click', function () { selectItem(item); });
    return row;
  }

  function appendLoadMoreButton() {
    if (!dom) return;
    const existing = dom.body.querySelector('.bus-load-more-wrap');
    if (existing) existing.remove();
    if (!state.hasMore || state.drillType) return;
    const remaining = Math.max(1, state.total - state.items.length);
    const nextBatch = Math.min(PAGE_SIZE, remaining);
    const wrap = el('div', 'bus-load-more-wrap');
    const btn = el('button', 'bus-load-more-btn', state.loadingMore ? 'Загружаем…' : ('Показать ещё (+' + nextBatch + ')'));
    btn.type = 'button';
    btn.disabled = state.loadingMore;
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      doFetch(true);
    });
    wrap.appendChild(btn);
    dom.body.appendChild(wrap);
  }

  function renderResults(payload, append) {
    if (!dom) return;
    if (!append) {
      dom.body.innerHTML = '';
      state.items = [];
    } else {
      const oldMore = dom.body.querySelector('.bus-load-more-wrap');
      if (oldMore) oldMore.remove();
    }

    const existingKeys = new Set();
    if (append) {
      state.items.forEach(function (it) {
        if (it && it.type !== undefined && it.id !== undefined) {
          existingKeys.add(String(it.type) + ':' + String(it.id));
        }
      });
    }

    if (!append && payload.is_empty_query && !state.drillType && state.category === 'all' && state.mode === 'navigate') {
      const flat = [];
      const recents = loadRecents();
      if (recents.length) {
        dom.body.appendChild(el('p', 'bus-group-title', 'Недавние переходы'));
        recents.forEach(function (it) {
          dom.body.appendChild(buildRow(it, flat.length));
          flat.push(it);
        });
      }
      const pages = (payload.groups && payload.groups.pages) || payload.items || [];
      if (pages.length) {
        dom.body.appendChild(el('p', 'bus-group-title', 'Быстрые разделы'));
        pages.forEach(function (it) {
          dom.body.appendChild(buildRow(it, flat.length));
          flat.push(it);
        });
      }
      state.items = flat;
      state.total = flat.length;
      state.hasMore = false;
      dom.countEl.hidden = true;
      setActiveIndex(flat.length ? 0 : -1, false);
      return;
    }

    const newItems = payload.items || [];
    if (!append && !newItems.length) {
      dom.countEl.hidden = true;
      dom.body.appendChild(el('div', 'bus-status', 'В этой категории по текущим фильтрам ничего не найдено.'));
      state.items = [];
      state.total = 0;
      state.hasMore = false;
      state.activeIndex = -1;
      return;
    }

    if (state.drillType || state.category !== 'all') {
      newItems.forEach(function (it) {
        const key = String(it.type) + ':' + String(it.id);
        if (existingKeys.has(key)) return;
        existingKeys.add(key);
        dom.body.appendChild(buildRow(it, state.items.length));
        state.items.push(it);
      });
    } else {
      const groups = payload.groups || {};
      GROUP_ORDER.forEach(function (gKey) {
        const arr = groups[gKey];
        if (!arr || !arr.length) return;
        if (!append) dom.body.appendChild(el('p', 'bus-group-title', GROUP_LABELS[gKey] || gKey));
        arr.forEach(function (it) {
          const key = String(it.type) + ':' + String(it.id);
          if (existingKeys.has(key)) return;
          existingKeys.add(key);
          dom.body.appendChild(buildRow(it, state.items.length));
          state.items.push(it);
        });
      });
    }

    state.total = Number(payload.total || state.items.length);
    state.hasMore = Boolean(payload.has_more);
    state.nextOffset = Number(payload.next_offset || state.items.length);
    updateCountLabel();
    appendLoadMoreButton();
    if (!append) setActiveIndex(state.items.length ? 0 : -1, false);
  }

  function setActiveIndex(idx, shouldScroll) {
    if (!dom || !state.items.length) { state.activeIndex = -1; return; }
    if (idx < 0) idx = state.items.length - 1;
    if (idx >= state.items.length) idx = 0;
    state.activeIndex = idx;
    dom.body.querySelectorAll('.bus-row').forEach(function (r) {
      const isAct = Number(r.getAttribute('data-flat-idx')) === idx;
      r.classList.toggle('is-active', isAct);
      r.setAttribute('aria-selected', String(isAct));
      if (isAct && shouldScroll) r.scrollIntoView({ block: 'nearest' });
    });
  }

  function onKeyDown(e) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActiveIndex(state.activeIndex + 1, true); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); setActiveIndex(state.activeIndex - 1, true); return; }
    if (e.key === 'Enter') {
      const current = state.items[state.activeIndex];
      if (current) { e.preventDefault(); selectItem(current); }
      return;
    }
    if (e.key === 'ArrowRight') {
      const input = dom.input;
      const atEnd = input.selectionStart === input.value.length && input.selectionEnd === input.value.length;
      const current = state.items[state.activeIndex];
      if (atEnd && current) {
        if (state.mode === 'insert_link' && current.type === 'page' && current.browse_category) {
          e.preventDefault();
          browseCategory(current.browse_category);
        } else if (current.drillable) {
          e.preventDefault();
          enterDrill(current);
        }
      }
      return;
    }
    if (e.key === 'Backspace' && !dom.input.value && state.drillType) {
      e.preventDefault();
      exitDrill();
    }
  }

  function scheduleFetch(delay, append) {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(function () { doFetch(Boolean(append)); }, delay);
  }

  function doFetch(append) {
    if (!state.open || !dom) return;
    if (append && (state.loadingMore || !state.hasMore)) return;
    const seq = append ? state.fetchSeq : (state.fetchSeq += 1);
    const ctrl = new AbortController();
    if (!append) {
      if (state.abortCtrl) state.abortCtrl.abort();
      if (state.appendAbortCtrl) {
        state.appendAbortCtrl.abort();
        state.appendAbortCtrl = null;
      }
      state.abortCtrl = ctrl;
      state.hasMore = false;
      state.nextOffset = 0;
      state.total = 0;
      state.loadingMore = false;
      dom.body.innerHTML = '';
      dom.body.appendChild(el('div', 'bus-status is-loading', 'Загружаем…'));
    } else {
      if (state.appendAbortCtrl) state.appendAbortCtrl.abort();
      state.appendAbortCtrl = ctrl;
      state.loadingMore = true;
      appendLoadMoreButton();
    }

    const params = new URLSearchParams();
    params.set('q', dom.input.value.trim());
    params.set('category', state.category);
    params.set('mode', state.mode);
    params.set('offset', String(append ? state.nextOffset : 0));
    params.set('limit', String(PAGE_SIZE));
    if (state.contextStudentId) params.set('context_student_id', String(state.contextStudentId));
    if (state.contextLessonId) params.set('context_lesson_id', String(state.contextLessonId));
    if (state.category === 'lessons') params.set('lesson_status', state.lessonStatus);
    if (state.category === 'assignments') params.set('assignment_status', state.assignmentStatus);
    if (state.category === 'tasks') {
      if (state.taskCourseId) params.set('task_course_id', state.taskCourseId);
      if (state.taskNumber !== '') params.set('task_number', state.taskNumber);
    }
    if (state.drillType && state.drillId) {
      params.set('drill_type', state.drillType);
      params.set('drill_id', state.drillId);
    }

    fetch('/api/search/universal?' + params.toString(), {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      signal: ctrl.signal,
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!state.open || seq !== state.fetchSeq) return;
        if (append) state.appendAbortCtrl = null;
        if (!res.ok || !res.d.success) throw new Error(res.d.error || 'Search error');
        state.loadingMore = false;
        if (res.d.facets) state.facets = res.d.facets;
        if (res.d.context_student_name && res.d.context_student_id) {
          state.contextStudentId = String(res.d.context_student_id);
          state.contextStudentName = res.d.context_student_name;
        }
        if (Array.isArray(res.d.categories) && res.d.categories.length) {
          state.categories = res.d.categories;
          renderCategories();
        } else {
          renderSubfilters();
        }
        state.breadcrumb = res.d.breadcrumb || null;
        updateBreadcrumb();
        renderResults(res.d, Boolean(append));
      })
      .catch(function (err) {
        if (append && state.appendAbortCtrl === ctrl) state.appendAbortCtrl = null;
        if (!state.open || seq !== state.fetchSeq) return;
        state.loadingMore = false;
        if (err && err.name === 'AbortError') return;
        if (!append) {
          dom.body.innerHTML = '';
          dom.body.appendChild(el('div', 'bus-status', 'Поиск временно недоступен. Попробуйте ещё раз.'));
        } else {
          appendLoadMoreButton();
        }
      });
  }

  function open(opts) {
    opts = opts || {};
    const d = ensureDom();
    state.returnFocus = document.activeElement;
    state.open = true;
    state.mode = (opts.mode === 'insert_link' || opts.mode === 'picker') ? 'insert_link' : 'navigate';
    state.onSelect = typeof opts.onSelect === 'function' ? opts.onSelect : null;
    state.contextStudentId = opts.contextStudentId ? String(opts.contextStudentId) : null;
    state.contextStudentName = null;
    state.contextLessonId = opts.contextLessonId ? String(opts.contextLessonId) : null;
    state.category = opts.category || 'all';
    state.lessonStatus = opts.lessonStatus || 'recent';
    state.assignmentStatus = opts.assignmentStatus || 'all';
    state.taskCourseId = '';
    state.taskNumber = '';
    state.drillType = opts.drillType || '';
    state.drillId = opts.drillId || '';
    state.breadcrumb = null;
    state.nextOffset = 0;
    state.hasMore = false;
    state.loadingMore = false;

    d.modeBadge.hidden = state.mode !== 'insert_link';
    d.input.value = opts.initialQuery || '';
    d.clearBtn.hidden = !d.input.value;
    d.overlay.hidden = false;

    if (window.BooModalScrollLock) window.BooModalScrollLock.lock();
    updateBreadcrumb();
    window.requestAnimationFrame(function () {
      d.input.focus();
      d.input.select();
    });
    doFetch(false);
  }

  function close() {
    if (!state.open || !dom) return;
    state.open = false;
    state.loadingMore = false;
    state.fetchSeq += 1;
    window.clearTimeout(state.timer);
    if (state.abortCtrl) state.abortCtrl.abort();
    if (state.appendAbortCtrl) {
      state.appendAbortCtrl.abort();
      state.appendAbortCtrl = null;
    }
    dom.overlay.hidden = true;
    if (window.BooModalScrollLock) window.BooModalScrollLock.unlock();
    const prev = state.returnFocus;
    state.returnFocus = null;
    state.onSelect = null;
    if (prev && typeof prev.focus === 'function') {
      try { prev.focus(); } catch (_) {}
    }
  }

  function bindGlobalTriggers() {
    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && String(e.key || '').toLowerCase() === 'k') {
        e.preventDefault();
        if (state.open) close();
        else open({ mode: 'navigate' });
      }
    });
    document.addEventListener('click', function (e) {
      const trigger = e.target.closest('[data-universal-search-trigger], #boo-mbar-search-btn');
      if (!trigger) return;
      e.preventDefault();
      open({ mode: 'navigate' });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindGlobalTriggers);
  } else {
    bindGlobalTriggers();
  }

  window.BooUniversalSearch = {
    open: open,
    close: close,
    isOpen: function () { return state.open; },
  };
})();
