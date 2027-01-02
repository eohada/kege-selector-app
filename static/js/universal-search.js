/* ==========================================================================
   BooStudy v3.51.0 — Universal Search Command Palette (Ctrl+K)
   Supports: multi-token search, role-aware category chips, assignment/student
   drill-down, keyboard navigation, recent history, BooLinks picker mode,
   and BooModalScrollLock (0 px scroll-bleed).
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

  const GROUP_ORDER = [
    'analytics',
    'students',
    'lessons',
    'assignments',
    'tasks',
    'theory',
    'files',
    'notes',
    'requests',
    'pages',
  ];

  function getUserId() {
    const meta = document.querySelector('meta[name="current-user-id"]');
    return meta ? (meta.getAttribute('content') || 'anon') : 'anon';
  }

  function recentKey() {
    return 'boo_recent_search_v1_' + getUserId();
  }

  function loadRecents() {
    try {
      const raw = window.localStorage.getItem(recentKey());
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr.slice(0, 6) : [];
    } catch (_) {
      return [];
    }
  }

  function pushRecent(item) {
    if (!item || !item.url || !item.title) return;
    try {
      const list = loadRecents().filter(function (x) { return !(x.type === item.type && x.id === item.id); });
      list.unshift({
        type: item.type || 'page',
        id: String(item.id || item.url),
        title: String(item.title).slice(0, 120),
        subtitle: String(item.subtitle || '').slice(0, 120),
        url: item.url,
        icon: item.icon || 'ph-arrow-up-right',
        badge: item.badge || '',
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
    contextLessonId: null,
    category: 'all',
    drillType: '',
    drillId: '',
    breadcrumb: null,
    categories: [],
    items: [],
    activeIndex: -1,
    timer: 0,
    abortCtrl: null,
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

    // Head
    const head = el('div', 'bus-head');
    const searchIcon = el('i', 'ph-bold ph-magnifying-glass bus-head-icon');
    searchIcon.setAttribute('aria-hidden', 'true');
    const input = el('input', 'bus-input');
    input.type = 'search';
    input.placeholder = 'Поиск: ученик, урок 28.12, работа, №7, #12538, файл, раздел…';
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

    // Breadcrumb
    const breadcrumb = el('div', 'bus-breadcrumb');
    breadcrumb.hidden = true;
    const backBtn = el('button', 'bus-back-btn');
    backBtn.type = 'button';
    backBtn.append(el('i', 'ph-bold ph-arrow-left'), document.createTextNode(' Назад к поиску'));
    const crumbTitle = el('span', 'bus-crumb-title');
    const crumbSub = el('span', 'bus-crumb-sub');
    breadcrumb.append(backBtn, crumbTitle, crumbSub);

    // Categories
    const cats = el('div', 'bus-cats');
    cats.setAttribute('role', 'tablist');
    cats.setAttribute('aria-label', 'Категории поиска');

    // Body (marked data-boo-scroll-area for BooModalScrollLock!)
    const body = el('div', 'bus-body');
    body.setAttribute('data-boo-scroll-area', '');
    body.setAttribute('role', 'listbox');

    // Footer hints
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
    const footRight = el('span', '', 'BooSearch · RBAC');
    foot.append(hints, footRight);

    dialog.append(head, breadcrumb, cats, body, foot);
    overlay.appendChild(dialog);

    dom = { overlay, dialog, input, modeBadge, countEl, clearBtn, closeBtn, breadcrumb, backBtn, crumbTitle, crumbSub, cats, body, h2Text, h3Text };

    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) close();
    });
    closeBtn.addEventListener('click', close);
    clearBtn.addEventListener('click', function () {
      dom.input.value = '';
      dom.clearBtn.hidden = true;
      dom.input.focus();
      scheduleFetch(0);
    });
    backBtn.addEventListener('click', exitDrill);
    input.addEventListener('input', function () {
      dom.clearBtn.hidden = !input.value;
      scheduleFetch(150);
    });
    input.addEventListener('keydown', onKeyDown);

    return dom;
  }

  function exitDrill() {
    if (!state.drillType) return;
    state.drillType = '';
    state.drillId = '';
    state.breadcrumb = null;
    dom.input.value = '';
    dom.clearBtn.hidden = true;
    updateBreadcrumb();
    scheduleFetch(0);
    dom.input.focus();
  }

  function enterDrill(item) {
    if (!item || !item.drillable) return;
    state.drillType = item.type;
    state.drillId = String(item.id);
    dom.input.value = '';
    dom.clearBtn.hidden = true;
    scheduleFetch(0);
    dom.input.focus();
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
      dom.input.placeholder = state.drillType === 'assignment'
        ? 'Фильтр по задачам внутри работы (например №7)…'
        : 'Фильтр по разделам, урокам, номерам матрицы…';
    } else {
      dom.breadcrumb.hidden = true;
      dom.cats.hidden = state.categories.length === 0;
      dom.input.placeholder = state.mode === 'insert_link'
        ? 'Найдите конкретный урок, работу, задачу, №7 или файл…'
        : 'Поиск: ученик, урок 28.12, работа, №7, #12538, файл, раздел…';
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
        scheduleFetch(0);
        dom.input.focus();
      });
      dom.cats.appendChild(btn);
    });
    updateBreadcrumb();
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
    scheduleFetch(0);
    if (dom) dom.input.focus();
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
    if (item.url) {
      window.location.href = item.url;
    }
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
    if (item.subtitle) {
      copy.appendChild(el('span', 'bus-row-sub', item.subtitle));
    }

    row.append(iconWrap, copy);

    if (item.badge) {
      row.appendChild(el('span', 'bus-row-badge', item.badge));
    }

    if (state.mode === 'insert_link' && item.type === 'page' && item.browse_category) {
      const browseBtn = el('button', 'bus-drill-btn');
      browseBtn.type = 'button';
      browseBtn.setAttribute('title', 'Открыть список объектов этого раздела');
      browseBtn.append(document.createTextNode('Выбрать '), el('i', 'ph-bold ph-arrow-right'));
      browseBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        browseCategory(item.browse_category);
      });
      const rawLinkBtn = el('button', 'bus-page-link-btn', 'Ссылка');
      rawLinkBtn.type = 'button';
      rawLinkBtn.setAttribute('title', 'Вставить ссылку на сам общий раздел');
      rawLinkBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        selectItem(item, true);
      });
      row.append(rawLinkBtn, browseBtn);
    } else if (item.drillable) {
      const drillBtn = el('button', 'bus-drill-btn');
      drillBtn.type = 'button';
      drillBtn.setAttribute('title', 'Открыть содержимое (клавиша →)');
      drillBtn.append(document.createTextNode((item.drill_label || 'Внутрь') + ' '), el('i', 'ph-bold ph-arrow-right'));
      drillBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        enterDrill(item);
      });
      row.appendChild(drillBtn);
    }

    row.addEventListener('mouseenter', function () {
      setActiveIndex(flatIndex, false);
    });
    row.addEventListener('click', function () {
      selectItem(item);
    });
    return row;
  }

  function renderResults(payload) {
    if (!dom) return;
    dom.body.innerHTML = '';
    const flat = [];

    if (payload.is_empty_query && !state.drillType && state.category === 'all' && state.mode === 'navigate') {
      const recents = loadRecents();
      if (recents.length) {
        dom.body.appendChild(el('p', 'bus-group-title', 'Недавние переходы'));
        recents.forEach(function (it) {
          const idx = flat.length;
          flat.push(it);
          dom.body.appendChild(buildRow(it, idx));
        });
      }
      const pages = (payload.groups && payload.groups.pages) || payload.items || [];
      if (pages.length) {
        dom.body.appendChild(el('p', 'bus-group-title', 'Быстрые разделы'));
        pages.forEach(function (it) {
          const idx = flat.length;
          flat.push(it);
          dom.body.appendChild(buildRow(it, idx));
        });
      }
      state.items = flat;
      dom.countEl.hidden = true;
      setActiveIndex(flat.length ? 0 : -1, false);
      return;
    }

    const items = payload.items || [];
    if (!items.length) {
      dom.countEl.hidden = true;
      dom.body.appendChild(el('div', 'bus-status', 'В этой категории пока нет доступных записей. Попробуйте изменить запрос.'));
      state.items = [];
      state.activeIndex = -1;
      return;
    }

    dom.countEl.hidden = false;
    dom.countEl.textContent = String(payload.total || items.length);

    if (payload.is_empty_query && state.mode === 'insert_link' && state.category === 'all' && payload.context_student_name) {
      dom.body.appendChild(el('p', 'bus-group-title', 'Контекст · ' + payload.context_student_name));
    }

    if (state.drillType || state.category !== 'all') {
      items.forEach(function (it) {
        const idx = flat.length;
        flat.push(it);
        dom.body.appendChild(buildRow(it, idx));
      });
    } else {
      const groups = payload.groups || {};
      GROUP_ORDER.forEach(function (gKey) {
        const arr = groups[gKey];
        if (!arr || !arr.length) return;
        dom.body.appendChild(el('p', 'bus-group-title', GROUP_LABELS[gKey] || gKey));
        arr.forEach(function (it) {
          const idx = flat.length;
          flat.push(it);
          dom.body.appendChild(buildRow(it, idx));
        });
      });
      // Any leftover group
      Object.keys(groups).forEach(function (gKey) {
        if (GROUP_ORDER.indexOf(gKey) !== -1) return;
        const arr = groups[gKey];
        if (!arr || !arr.length) return;
        dom.body.appendChild(el('p', 'bus-group-title', GROUP_LABELS[gKey] || gKey));
        arr.forEach(function (it) {
          const idx = flat.length;
          flat.push(it);
          dom.body.appendChild(buildRow(it, idx));
        });
      });
    }

    state.items = flat;
    setActiveIndex(flat.length ? 0 : -1, false);
  }

  function setActiveIndex(idx, shouldScroll) {
    if (!dom) return;
    if (!state.items.length) {
      state.activeIndex = -1;
      return;
    }
    if (idx < 0) idx = state.items.length - 1;
    if (idx >= state.items.length) idx = 0;
    state.activeIndex = idx;
    const rows = dom.body.querySelectorAll('.bus-row');
    rows.forEach(function (r) {
      const isAct = Number(r.getAttribute('data-flat-idx')) === idx;
      r.classList.toggle('is-active', isAct);
      r.setAttribute('aria-selected', String(isAct));
      if (isAct && shouldScroll) {
        r.scrollIntoView({ block: 'nearest' });
      }
    });
  }

  function onKeyDown(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex(state.activeIndex + 1, true);
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex(state.activeIndex - 1, true);
      return;
    }
    if (e.key === 'Enter') {
      const current = state.items[state.activeIndex];
      if (current) {
        e.preventDefault();
        selectItem(current);
      }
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

  function scheduleFetch(delay) {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(doFetch, delay);
  }

  function doFetch() {
    if (!state.open || !dom) return;
    if (state.abortCtrl) state.abortCtrl.abort();
    state.abortCtrl = new AbortController();

    dom.body.innerHTML = '';
    dom.body.appendChild(el('div', 'bus-status is-loading', 'Загружаем…'));

    const params = new URLSearchParams();
    params.set('q', dom.input.value.trim());
    params.set('category', state.category);
    params.set('mode', state.mode);
    if (state.contextStudentId) params.set('context_student_id', String(state.contextStudentId));
    if (state.contextLessonId) params.set('context_lesson_id', String(state.contextLessonId));
    if (state.drillType && state.drillId) {
      params.set('drill_type', state.drillType);
      params.set('drill_id', state.drillId);
    }

    fetch('/api/search/universal?' + params.toString(), {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      signal: state.abortCtrl.signal,
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.d.success) {
          throw new Error(res.d.error || 'Search error');
        }
        if (Array.isArray(res.d.categories) && res.d.categories.length) {
          state.categories = res.d.categories;
          renderCategories();
        }
        state.breadcrumb = res.d.breadcrumb || null;
        updateBreadcrumb();
        renderResults(res.d);
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        dom.body.innerHTML = '';
        dom.body.appendChild(el('div', 'bus-status', 'Поиск временно недоступен. Попробуйте ещё раз.'));
      });
  }

  function open(opts) {
    opts = opts || {};
    const d = ensureDom();
    state.returnFocus = document.activeElement;
    state.open = true;
    state.mode = (opts.mode === 'insert_link' || opts.mode === 'picker') ? 'insert_link' : 'navigate';
    state.onSelect = typeof opts.onSelect === 'function' ? opts.onSelect : null;
    state.contextStudentId = opts.contextStudentId || null;
    state.contextLessonId = opts.contextLessonId || null;
    state.category = opts.category || 'all';
    state.drillType = opts.drillType || '';
    state.drillId = opts.drillId || '';
    state.breadcrumb = null;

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
    doFetch();
  }

  function close() {
    if (!state.open || !dom) return;
    state.open = false;
    window.clearTimeout(state.timer);
    if (state.abortCtrl) state.abortCtrl.abort();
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
        if (state.open) {
          close();
        } else {
          open({ mode: 'navigate' });
        }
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
