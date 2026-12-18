(() => {
  'use strict';
  const tg = window.Telegram?.WebApp;
  const $ = id => document.getElementById(id);
  const names = {home:'Главная', schedule:'Расписание', students:'Ученики', homework:'Домашние задания',
    review:'Проверка', progress:'Прогресс', materials:'Материалы', finance:'Баланс', tasks:'Личные задачи',
    children:'Дети', users:'Пользователи', problems:'Обращения', metrics:'Показатели',
    notifications:'Уведомления', settings:'Настройки'};
  const roles = {teacher:'Преподаватель', tutor:'Преподаватель', student:'Ученик', parent:'Родитель',
    admin:'Администратор', creator:'Создатель'};
  const paths = {
    home:'M3 10.5 12 3l9 7.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 19.5z M9 21v-8h6v8',
    schedule:'M4 6h16v15H4z M8 3v6 M16 3v6 M4 11h16',
    students:'M16 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M10 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M17 4a4 4 0 0 1 0 8 M20 21v-2a4 4 0 0 0-3-3.9',
    children:'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M5 21a7 7 0 0 1 14 0 M3 8h2 M19 8h2',
    homework:'M6 3h9l5 5v13H6z M15 3v6h5 M9 13h8 M9 17h6',
    review:'M4 5h16v16H4z M8 13l3 3 5-7',
    progress:'M3 20h18 M6 16v-5 M12 16V7 M18 16V3',
    materials:'M4 5h6a3 3 0 0 1 3 3v13a4 4 0 0 0-4-3H4z M13 8a3 3 0 0 1 3-3h4v13h-4a4 4 0 0 0-3 3',
    finance:'M3 6h16a2 2 0 0 1 2 2v11H5a2 2 0 0 1-2-2z M3 7V5a2 2 0 0 1 2-2h13 M17 13h4',
    tasks:'M5 4h14v17H5z M8 9l2 2 4-4 M8 15h8',
    notifications:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9 M9 20a3 3 0 0 0 6 0',
    settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z',
    users:'M8 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M2 21a6 6 0 0 1 12 0 M17 4a4 4 0 0 1 0 8 M17 16a5 5 0 0 1 5 5',
    problems:'M12 3 22 20H2z M12 9v5 M12 17h.01',
    metrics:'M4 20V4 M4 20h17 M8 15l4-5 4 3 5-8',
    more:'M5 12h.01 M12 12h.01 M19 12h.01', down:'M6 9l6 6 6-6',
    back:'M15 5l-7 7 7 7', right:'M9 5l7 7-7 7', close:'M6 6l12 12 M18 6 6 18',
    search:'M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14 M15 15l6 6',
    plus:'M12 4v16 M4 12h16', check:'M4 12l5 5L20 6',
    clock:'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18 M12 7v5l4 2',
    user:'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M4 21a8 8 0 0 1 16 0',
    spark:'M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z'
  };
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox','0 0 24 24'); svg.setAttribute('class','icon');
    svg.setAttribute('aria-hidden','true');
    const path = document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d', paths[name] || paths.spark); svg.append(path);
    return svg;
  }
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function button(text, fn, cls='text-button', glyph) {
    const b = el('button', cls); b.type = 'button';
    if (glyph) b.append(icon(glyph)); if (text) b.append(document.createTextNode(text));
    b.addEventListener('click', fn); return b;
  }
  function iconBox(name) { const box = el('span','tile-icon'); box.append(icon(name)); return box; }
  let token = '', context = '', contexts = [], sections = [], home = null, child = null;
  let current = {section:'home', page:1, period:'week', status:'all', search:''};
  let stack = [], requestVersion = 0, searchTimer, toastTimer, startParam = null;
  const sheet = $('sheet'), body = $('sheet-body');
  $('back').append(icon('back')); $('sheet-close').append(icon('close'));

  function theme() {
    const scheme = tg?.colorScheme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    document.documentElement.dataset.theme = scheme;
    const inset = tg?.contentSafeAreaInset || tg?.safeAreaInset || {};
    for (const edge of ['top','bottom']) {
      document.documentElement.style.setProperty('--tg-content-safe-' + edge, Math.max(0, Number(inset[edge]) || 0) + 'px');
    }
    try { tg?.setHeaderColor(scheme === 'dark' ? '#171728' : '#faf9fc'); tg?.setBackgroundColor(scheme === 'dark' ? '#171728' : '#faf9fc'); } catch (_) {}
  }
  theme(); tg?.onEvent?.('themeChanged', theme); tg?.onEvent?.('contentSafeAreaChanged', theme);
  tg?.onEvent?.('safeAreaChanged', theme); tg?.ready(); tg?.expand();

  function toast(message) {
    $('toast').textContent = message; $('toast').hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 2800);
  }
  function haptic() { try { tg?.HapticFeedback?.selectionChanged(); } catch (_) {} }
  async function api(path, payload={}, authenticated=true) {
    const headers = {'Content-Type':'application/json'};
    if (authenticated && token) headers.Authorization = 'Bearer ' + token;
    const res = await fetch('/tg-app/api/' + path, {method:'POST', headers, body:JSON.stringify(payload), cache:'no-store'});
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      const error = new Error(data.error || 'network_error'); error.status = res.status; throw error;
    }
    return data;
  }
  function messageFor(error) {
    const text = {invalid_session:'Сессия истекла. Закройте и снова откройте приложение в Telegram.',
      session_required:'Откройте приложение из меню Telegram.', expired_or_reused_proof:'Закройте и снова откройте приложение в Telegram.',
      not_linked:'Привяжите Telegram в профиле BooStudy.', invalid_init_data:'Откройте приложение из меню Telegram.',
      session_unavailable:'Сервис сессий временно недоступен.', rate_limited:'Слишком много запросов. Попробуйте позже.',
      section_forbidden:'У вас нет доступа к разделу.', child_not_found:'Связь с ребёнком недоступна.',
      conflict:'Данные изменились. Обновите раздел.', server_error:'Не удалось загрузить данные. Попробуйте ещё раз.',
      network_error:'Нет связи. Проверьте подключение.'};
    return text[error.message] || (error.message?.length < 140 && /[А-Яа-я]/.test(error.message) ? error.message : 'Не удалось выполнить действие.');
  }
  function fail(error, retry) {
    const box = el('div','panel empty'); box.append(el('strong','',messageFor(error)));
    if (retry) box.append(button('Повторить', retry, 'primary'));
    $('content').replaceChildren(box);
  }
  function loading() {
    const box = el('div','loading'); box.append(el('span','spinner'), document.createTextNode('Загрузка…'));
    $('content').replaceChildren(box);
  }
  function dateText(value, options={day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'}) {
    if (!value) return '';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return '';
    try { return new Intl.DateTimeFormat('ru-RU', {...options, timeZone:home?.timezone || 'Europe/Moscow'}).format(d); }
    catch (_) { return ''; }
  }
  function safeLink(raw) {
    if (!raw) return null;
    try { const u = new URL(raw, location.origin); return u.origin === location.origin && ['http:','https:'].includes(u.protocol) ? u.href : null; }
    catch (_) { return null; }
  }
  function openLink(raw) {
    const url = safeLink(raw); if (!url) { toast('Ссылка недоступна'); return; }
    try { if (tg?.openLink && url.startsWith('https:')) { tg.openLink(url); return; } } catch (_) {}
    window.open(url, '_blank', 'noopener,noreferrer');
  }
  function sheetOpen(title, content) {
    $('sheet-title').textContent = title; body.replaceChildren(content);
    if (!sheet.open) sheet.showModal();
    updateBack();
  }
  function sheetClose() { if (sheet.open) sheet.close(); updateBack(); }
  $('sheet-close').addEventListener('click', sheetClose);
  sheet.addEventListener('close', updateBack);
  sheet.addEventListener('click', e => { if (e.target === sheet) sheetClose(); });
  function updateBack() {
    const visible = sheet.open || stack.length > 0;
    $('back').hidden = !visible;
    try { if (visible) tg?.BackButton?.show(); else tg?.BackButton?.hide(); } catch (_) {}
  }
  function back() {
    if (sheet.open) { sheetClose(); return; }
    if (stack.length) { current = stack.pop(); render(); }
  }
  $('back').addEventListener('click', back); tg?.BackButton?.onClick?.(back);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('role-menu').hidden) closeRole(); });
  function go(section, extra={}) {
    if (section !== 'home' && !sections.includes(section)) return;
    sheetClose(); closeRole(); haptic();
    if (section === 'home') { stack = []; current = {section:'home',page:1,period:'week',status:'all',search:''}; }
    else {
      if (current.section !== section) stack.push({...current});
      current = {section,page:1,period:'week',status:'all',days:30,search:'',...extra};
    }
    render();
  }
  $('brand').addEventListener('click', () => go('home'));
  function navButton(section, bottom=false) {
    const b = button('', () => go(section), '', null);
    const wrap = el('span', bottom ? 'nav-icon' : ''); wrap.append(icon(section)); b.append(wrap, el('span','',names[section]));
    if (current.section === section) b.setAttribute('aria-current','page');
    return b;
  }
  function renderNav() {
    const all = ['home',...sections];
    $('side-nav').replaceChildren(...all.map(s => navButton(s)));
    const primary = all.slice(0,4);
    const bottom = primary.map(s => navButton(s,true));
    if (all.length > 4) {
      const more = button('', () => {
        const list = el('div','sheet-body');
        for (const s of all.slice(4)) list.append(button(names[s], () => go(s), 'quick', s));
        sheetOpen('Все разделы', list);
      }, '');
      const wrap = el('span','nav-icon'); wrap.append(icon('more')); more.append(wrap, el('span','','Ещё'));
      if (!primary.includes(current.section)) more.setAttribute('aria-current','page');
      bottom.push(more);
    }
    $('bottom-nav').replaceChildren(...bottom);
    $('top-title').textContent = names[current.section] || 'Главная';
    $('side-name').textContent = home?.name || 'BooStudy';
    $('side-role').textContent = roles[context] || 'Кабинет';
    $('side-avatar').textContent = (home?.name || 'B')[0].toUpperCase();
    updateBack();
  }
  function closeRole() { $('role-menu').hidden = true; $('role-button').setAttribute('aria-expanded','false'); }
  function renderRole() {
    const trigger = $('role-button'), menu = $('role-menu');
    trigger.replaceChildren(document.createTextNode(roles[context] || 'Роль'), icon('down'));
    trigger.disabled = contexts.length < 2;
    trigger.setAttribute('aria-label','Рабочая роль: ' + (roles[context] || ''));
    menu.replaceChildren();
    contexts.forEach(role => {
      const b = button(roles[role] || role, async () => {
        closeRole();
        if (role === context) return;
        try {
          await api('context/switch',{active_context:role});
          context = role; child = null; stack = []; current = {section:'home',page:1,period:'week',status:'all',search:''};
          home = null; await loadHome(); render();
        } catch (e) { toast(messageFor(e)); }
      }, '');
      b.setAttribute('role','menuitemradio'); b.setAttribute('aria-checked',String(role === context)); menu.append(b);
    });
  }
  $('role-button').addEventListener('click', () => {
    const open = $('role-menu').hidden; $('role-menu').hidden = !open; $('role-button').setAttribute('aria-expanded',String(open));
    if (open) $('role-menu').querySelector('[aria-checked="true"]')?.focus();
  });
  document.addEventListener('click', e => { if (!e.target.closest('.role-wrap')) closeRole(); });
  $('role-menu').addEventListener('keydown', e => {
    if (!['ArrowDown','ArrowUp','Home','End','Escape'].includes(e.key)) return;
    e.preventDefault(); if (e.key === 'Escape') { closeRole(); $('role-button').focus(); return; }
    const items = [...$('role-menu').querySelectorAll('button')], i = items.indexOf(document.activeElement);
    const n = e.key === 'Home' ? 0 : e.key === 'End' ? items.length-1 : (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    items[n]?.focus();
  });
  async function loadHome() {
    const data = await api('workspace',{section:'home', context:context || undefined});
    home = data; context = data.context; contexts = data.contexts || []; sections = data.sections || [];
    renderRole(); return data;
  }
  function hero() {
    const box = el('section','hero'), copy = el('div','hero-copy');
    const eyebrow = el('div','eyebrow'); eyebrow.append(icon('spark'), document.createTextNode('КАБИНЕТ BOOSTUDY'));
    copy.append(eyebrow, el('h1','', 'Здравствуйте, ' + (home.name || 'друг') + '!'),
      el('p','',dateText(new Date().toISOString(),{weekday:'long', day:'numeric', month:'long'}) + ' · ' + (roles[context] || 'Кабинет')));
    const art = document.createElementNS('http://www.w3.org/2000/svg','svg');
    art.setAttribute('viewBox','0 0 220 220'); art.setAttribute('class','hero-art'); art.setAttribute('aria-hidden','true');
    art.innerHTML = '<defs><linearGradient id="cardgrad" x1="0" x2="1" y1="0" y2="1"><stop stop-color="#f0ebff"/><stop offset="1" stop-color="#b7a3ff"/></linearGradient></defs>' +
      '<g fill="none" stroke="#fff" opacity=".23"><circle cx="128" cy="112" r="95"/><circle cx="128" cy="112" r="75"/><circle cx="128" cy="112" r="54"/></g>' +
      '<g transform="rotate(-13 126 116)"><rect x="69" y="52" width="106" height="128" rx="18" fill="#3820a8" opacity=".5"/><rect x="65" y="45" width="106" height="128" rx="18" fill="url(#cardgrad)"/><rect x="80" y="62" width="33" height="8" rx="4" fill="#7655f6"/><path d="M81 91h72M81 104h55M81 117h64" stroke="#927aff" stroke-width="6" stroke-linecap="round"/><circle cx="147" cy="146" r="13" fill="#6540f3"/><path d="m141 146 4 4 8-9" fill="none" stroke="white" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>' +
      '<path d="m183 34 3 9 9 3-9 3-3 9-3-9-9-3 9-3z" fill="#fff" opacity=".85"/>';
    box.append(copy,art); return box;
  }
  function heading(title, action) {
    const h = el('div','section-heading'); h.append(el('h2','',title));
    if (action) h.append(button('Все', () => go(action)));
    return h;
  }
  function row(item, kind, fn) {
    const b = button('', fn, 'list-row');
    const badge = el('span','row-icon'); badge.append(icon(kind));
    const copy = el('span','row-copy'); copy.append(el('strong','',item.title || 'Без названия'));
    const sub = [item.subtitle, item.starts_at && dateText(item.starts_at), item.deadline && ('До ' + dateText(item.deadline))].filter(Boolean).join(' · ');
    if (sub) copy.append(el('small','',sub));
    b.append(badge,copy);
    if (item.badge) b.append(el('span','badge',item.badge));
    else b.append(icon('right'));
    return b;
  }
  function panel(title, section, items, kind) {
    const p = el('section','panel'), head = el('div','panel-head');
    head.append(el('h2','',title), button('Все',() => go(section))); p.append(head);
    if (!items.length) p.append(el('p','empty','Пока ничего нет.'));
    items.slice(0,4).forEach(item => p.append(row(item,kind,() => showItem(item,section))));
    return p;
  }
  function showHome() {
    const c = $('content'); c.replaceChildren(hero());
    if (context === 'parent' && home.children?.length) {
      const label = child ? home.children.find(x => x.id === child)?.title : 'Все дети';
      c.append(button(label || 'Выбрать ребёнка', chooseChild, 'pill', 'children'));
    }
    const quick = sections.filter(s => !['settings','notifications'].includes(s)).slice(0,4);
    if (quick.length) {
      c.append(heading('Быстрый доступ'));
      const grid = el('div','quick-grid');
      quick.forEach((s,i) => {
        const b = button('', () => go(s), 'quick tone-' + ['violet','sky','mint','peach'][i]);
        b.append(iconBox(s),el('span','',names[s])); grid.append(b);
      }); c.append(grid);
    }
    if (home.metrics) c.append(metrics(home.metrics));
    const today = home.today || {}, panels = el('div','panel-grid');
    if (sections.includes('schedule')) {
      const lessons = (today.lessons || []).filter(l => !child || l.student_id === child).map(l =>
        ({...l,title:l.topic,subtitle:l.teacher_name || l.subject,badge:l.is_live ? 'Идёт' : ''}));
      panels.append(panel('Ближайшие занятия','schedule',lessons,'schedule'));
    }
    if (sections.includes('homework') || sections.includes('review')) {
      const section = sections.includes('review') ? 'review' : 'homework';
      let work = (today.urgent_assignments || []).map(a => ({...a, title:a.title, subtitle:a.teacher_name,
        badge:a.is_overdue ? 'Просрочено' : 'Скоро срок'}));
      if (section === 'review' && today.oldest_submission) {
        const a = today.oldest_submission; work = [{title:a.assignment_title,subtitle:a.student_name,
          assignment_id:a.assignment_id,submission_id:a.submission_id,student_id:a.student_id,badge:'На проверке'}];
      }
      panels.append(panel(section === 'review' ? 'На проверке' : 'Требует внимания',section,work,'homework'));
    }
    if (panels.children.length) c.append(panels);
  }
  function metrics(m) {
    const wrap = el('div','metric-grid');
    const values = [['Учеников',m.active_students],['Преподавателей',m.active_teachers],
      ['Запланировано',m.scheduled_lessons],['Регистрации',m.current?.registrations]];
    values.filter(v => v[1] !== undefined).forEach(([label,value]) => {
      const cell = el('div','metric'); cell.append(el('strong','',value),el('small','muted',label)); wrap.append(cell);
    }); return wrap;
  }
  function chooseChild() {
    const list = el('div','sheet-body');
    list.append(button('Все дети', () => { child = null; sheetClose(); render(); }, 'quick','children'));
    (home?.children || []).forEach(c => list.append(button(c.title + ' · ' + c.subtitle, () => {
      child = c.id; sheetClose();
      if (current.section === 'home') showHome(); else { current.page = 1; render(); }
    }, 'quick','user')));
    sheetOpen('Выбор ребёнка',list);
  }
  function pills(values, key) {
    const wrap = el('div','pills');
    values.forEach(([value,label]) => {
      const b = button(label, () => { current[key] = value; current.page = 1; render(); }, 'pill');
      b.setAttribute('aria-pressed',String(current[key] === value)); wrap.append(b);
    }); return wrap;
  }
  function listHeader() {
    const h = el('div','page-heading'); h.append(el('h1','',names[current.section]));
    if (current.section === 'tasks') h.append(button('Создать',newTask,'primary','plus'));
    return h;
  }
  function renderList(data) {
    const c = $('content'), section = current.section;
    c.replaceChildren(listHeader());
    if (context === 'parent' && ['schedule','homework','progress','finance'].includes(section)) {
      c.append(button(child ? (home?.children || []).find(x => x.id === child)?.title || 'Ребёнок' : 'Все дети',
        chooseChild,'pill','children'));
    }
    if (section === 'schedule') c.append(pills([['today','Сегодня'],['week','Неделя'],['upcoming','Предстоящие'],['history','История']],'period'));
    if (section === 'homework' || section === 'review') c.append(pills([['all','Все'],['ASSIGNED','Назначены'],['IN_PROGRESS','В работе'],['SUBMITTED','Сданы'],['RETURNED','На доработке'],['GRADED','Проверены']],'status'));
    if (section === 'metrics') c.append(pills([[7,'7 дней'],[30,'30 дней'],[90,'90 дней']],'days'));
    if (!['metrics','settings'].includes(section)) {
      const search = el('div','toolbar'), input = el('input','search'); input.type = 'search';
      input.placeholder = 'Поиск'; input.setAttribute('aria-label','Поиск'); input.value = current.search || '';
      input.addEventListener('input', () => {
        current.search = input.value; current.page = 1; clearTimeout(searchTimer);
        searchTimer = setTimeout(() => renderListOnly(input), 300);
      });
      search.append(input); c.append(search);
    }
    if (data.metrics) c.append(metrics(data.metrics));
    if (section === 'metrics' && data.metrics) {
      const p = el('section','panel');
      p.append(el('div','panel-head','Сравнение периодов'));
      const labels = {registrations:'Регистрации',completed_lessons:'Проведено уроков',assignments:'Создано заданий'};
      Object.entries(labels).forEach(([k,label]) => p.append(row({title:label,subtitle:'Предыдущий период: ' + data.metrics.previous[k],badge:data.metrics.current[k]},'metrics',() => {})));
      c.append(p); return;
    }
    if (section === 'settings') { renderSettings(data); return; }
    const list = el('section','panel'); list.id = 'result-list';
    fillList(list,data,section); c.append(list);
  }
  function fillList(list,data,section) {
    list.replaceChildren();
    if (!data.items?.length) list.append(el('p','empty','Ничего не найдено.'));
    (data.items || []).forEach(item => list.append(row({...item,starts_at:item.starts_at,deadline:item.deadline},section,() => showItem(item,section))));
    if (data.page > 1 || data.has_more) {
      const pages = el('div','toolbar');
      if (data.page > 1) pages.append(button('Предыдущая',() => { current.page--; render(); }));
      if (data.has_more) pages.append(button('Следующая',() => { current.page++; render(); }));
      list.append(pages);
    }
  }
  async function renderListOnly(input) {
    const version = ++requestVersion, section = current.section;
    try {
      const data = await api('workspace',{...current,context,child_id:child || undefined});
      if (version === requestVersion && current.section === section && $('result-list')) fillList($('result-list'),data,section);
    } catch (e) { if (version === requestVersion) toast(messageFor(e)); }
  }
  async function render() {
    renderNav(); const version = ++requestVersion; loading();
    try {
      if (current.section === 'home') {
        await loadHome(); if (version !== requestVersion) return; renderNav(); showHome(); return;
      }
      const data = await api('workspace',{...current, context, child_id:child || undefined});
      if (version !== requestVersion) return;
      renderList(data);
    } catch (e) { if (version === requestVersion) fail(e, render); }
  }
  function detailLine(label,value) {
    const p = el('p',''); p.append(el('strong','',label + ': '),document.createTextNode(String(value))); return p;
  }
  async function showItem(item, section) {
    haptic();
    if (section === 'children') { child = item.id; go(item.badge === 'financial_only' ? 'finance' : 'schedule'); return; }
    const content = el('div','sheet-body');
    if (item.subtitle) content.append(el('p','muted',item.subtitle));
    if (item.badge) content.append(el('span','badge',item.badge));
    if (item.starts_at) content.append(detailLine('Начало',dateText(item.starts_at)), detailLine('Длительность',(item.duration || 60) + ' мин'));
    if (item.deadline) content.append(detailLine('Срок',dateText(item.deadline)));
    sheetOpen(item.title || names[section],content);
    if (['homework','review'].includes(section) && (item.id || item.submission_id)) {
      try {
        let assignmentId = item.assignment_id || item.id;
        if (!assignmentId && item.submission_id) {
          toast('Откройте работу из списка проверки'); sheetClose(); return;
        }
        const data = await api('student/assignment/detail',{assignment_id:assignmentId, submission_id:item.submission_id,
          student_id:item.student_id,active_context:context});
        if (!sheet.open || body.firstChild !== content) return;
        if (data.assignment.description) content.append(el('p','',data.assignment.description));
        if (data.submission?.percentage != null) content.append(detailLine('Результат',data.submission.percentage + '%'));
        if (data.submission?.teacher_comment) content.append(detailLine('Комментарий',data.submission.teacher_comment));
        if (data.assignment.web_url) content.append(button('Открыть на платформе',() => openLink(data.assignment.web_url),'primary'));
      } catch (e) { content.append(el('p','muted',messageFor(e))); }
    }
    if (section === 'tasks' && item.revision) {
      const status = item.badge === 'completed' ? 'active' : 'completed';
      content.append(button(status === 'completed' ? 'Отметить выполненной' : 'Вернуть в работу', () => confirmAction(
        'Изменить статус задачи?', async () => {
          await command('task.update',{id:item.id,revision:item.revision,status,confirmed:true});
          sheetClose(); toast('Задача обновлена'); render();
        }), 'primary'));
    }
    if (section === 'notifications' && !item.read) content.append(button('Отметить прочитанным',async () => {
      try { await command('notification.read',{id:item.id}); sheetClose(); render(); } catch (e) { toast(messageFor(e)); }
    },'primary'));
    if (section === 'materials' && item.download) content.append(button('Скачать',() => downloadMaterial(item.id),'primary'));
    if (item.url && section !== 'materials') content.append(button('Открыть',() => openLink(item.url),'primary'));
  }
  async function command(action,data) { return api('workspace/command',{context,action,data}); }
  function confirmAction(title, fn) {
    const c = el('div','sheet-body'); c.append(el('p','','Подтвердите действие.'));
    const yes = button('Подтвердить',async () => {
      yes.disabled = true; try { await fn(); } catch (e) { toast(messageFor(e)); yes.disabled = false; }
    },'primary'); c.append(yes,button('Отмена',sheetClose)); sheetOpen(title,c);
  }
  function newTask() {
    const form = el('form','sheet-body'), label = el('label','field'), title = el('input');
    title.required = true; title.maxLength = 200; title.placeholder = 'Например, подготовить урок';
    label.append(el('span','','Название'),title);
    const descLabel = el('label','field'), desc = el('textarea'); desc.maxLength = 10000;
    descLabel.append(el('span','','Описание'),desc);
    const dayLabel = el('label','field'), day = el('input'); day.type = 'date'; dayLabel.append(el('span','','Дата'),day);
    const save = el('button','primary','Создать задачу'); save.type = 'submit';
    const key = crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,'0')).join('');
    form.append(label,descLabel,dayLabel,save);
    form.addEventListener('submit',async e => {
      e.preventDefault(); save.disabled = true;
      try {
        await command('task.create',{title:title.value,description:desc.value,planned_on:day.value || null,idempotency_key:key});
        sheetClose(); toast('Задача создана'); render();
      } catch (err) { toast(messageFor(err)); save.disabled = false; }
    });
    sheetOpen('Новая задача',form);
  }
  async function downloadMaterial(id) {
    try {
      const res = await fetch('/tg-app/api/workspace/material/' + id,{method:'POST',headers:{Authorization:'Bearer ' + token,
        'Content-Type':'application/json'},body:JSON.stringify({context})});
      if (!res.ok) throw new Error('server_error');
      const blob = await res.blob(), url = URL.createObjectURL(blob), a = el('a');
      a.href = url; a.download = 'material'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { toast(messageFor(e)); }
  }
  function renderSettings(data) {
    const c = $('content'), p = el('section','panel'); p.append(el('div','panel-head','Уведомления'));
    (data.preferences || []).forEach(pref => {
      const label = el('label','pref'); label.append(el('span','',pref.title));
      const input = el('input'); input.type = 'checkbox'; input.checked = pref.enabled; input.disabled = !pref.editable;
      input.addEventListener('change',async () => {
        input.disabled = true;
        try { await command('notification.preference',{kind:pref.kind,enabled:input.checked}); toast('Настройка сохранена'); }
        catch (e) { input.checked = !input.checked; toast(messageFor(e)); }
        finally { input.disabled = !pref.editable; }
      }); label.append(input); p.append(label);
    }); c.append(p);
    const sessions = el('section','panel'); sessions.append(el('div','panel-head','Активные сессии'));
    (data.sessions || []).forEach(s => sessions.append(row({title:'Сессия Telegram',subtitle:dateText(s.created_at * 1000)},'user',
      () => confirmAction('Отозвать сессию?',async () => {
        await api('session/revoke',{action:'selected',session_id:s.session_id}); sheetClose(); toast('Сессия отозвана'); render();
      }))));
    sessions.append(button('Выйти из всех сессий',() => confirmAction('Завершить все сессии?',async () => {
      await api('session/revoke',{action:'all'}); token = ''; sessionStorage.removeItem('boo_tg_session');
      sheetClose(); fail(new Error('invalid_session'));
    }))); c.append(sessions);
  }
  async function start() {
    const proof = tg?.initData || '';
    if (!proof) { fail(new Error('invalid_init_data')); return; }
    try {
      const tag = new URLSearchParams(proof).get('hash');
      const saved = JSON.parse(sessionStorage.getItem('boo_tg_session') || 'null');
      if (saved && saved.tag === tag) { token = saved.token; startParam = saved.start; }
      if (!token) {
        const data = await api('session',{init_data:proof},false); token = data.token; startParam = data.start_param;
        sessionStorage.setItem('boo_tg_session',JSON.stringify({token,tag,start:startParam}));
      }
      await loadHome();
      const route = typeof startParam === 'string' ? startParam : '';
      if (sections.includes(route)) { go(route); return; }
      if (/^assignment_[1-9]\d{0,14}$/.test(route) && sections.includes('homework')) {
        renderNav(); showHome(); showItem({id:Number(route.split('_')[1]),title:'Задание'},'homework'); return;
      }
      renderNav(); showHome();
    } catch (e) { sessionStorage.removeItem('boo_tg_session'); fail(e, start); }
  }
  start();
})();
