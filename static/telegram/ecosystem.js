(() => {
  'use strict';
  const tg = window.Telegram?.WebApp;
  const apiBase = document.querySelector('meta[name="telegram-api-base"]').content;
  const $ = id => document.getElementById(id);
  const names = {home:'Главная', schedule:'Расписание', students:'Ученики', homework:'Домашние задания',
    review:'Проверка', progress:'Прогресс', materials:'Материалы', finance:'Баланс', tasks:'Личные задачи',
    children:'Дети', family_comments:'Комментарии для семьи', users:'Пользователи', problems:'Обращения', metrics:'Показатели',
    notifications:'Уведомления', delivery_history:'Доставка Telegram', settings:'Настройки', moderation:'Модерация', activity:'Журнал событий', support:'Поддержка'};
  const roles = {teacher:'Преподаватель', tutor:'Преподаватель', student:'Ученик', parent:'Родитель',
    admin:'Администратор', creator:'Создатель'};
  const statuses = {planned:'Запланировано',in_progress:'В работе',completed:'Проведено',cancelled:'Отменено',
    canceled_student:'Отменено учеником',missed:'Пропущено',ASSIGNED:'Назначено',IN_PROGRESS:'В работе',
    SUBMITTED:'На проверке',IN_REVIEW:'На проверке',NEEDS_MANUAL_REVIEW:'Нужна проверка',RETURNED:'На доработке',
    GRADED:'Проверено',CHECKED:'Проверено',COMPLETED:'Выполнено',new:'Новое',resolved:'Решено',
    full:'Полный доступ',schedule_only:'Только расписание',financial_only:'Только баланс'};
  const paths = {
    home:'M3 10.5 12 3l9 7.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 19.5z M9 21v-8h6v8',
    schedule:'M4 6h16v15H4z M8 3v6 M16 3v6 M4 11h16',
    students:'M16 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M10 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M17 4a4 4 0 0 1 0 8 M20 21v-2a4 4 0 0 0-3-3.9',
    children:'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M5 21a7 7 0 0 1 14 0 M3 8h2 M19 8h2',
    family_comments:'M4 4h16v12H9l-5 4z M8 8h8 M8 12h6',
    homework:'M6 3h9l5 5v13H6z M15 3v6h5 M9 13h8 M9 17h6',
    review:'M4 5h16v16H4z M8 13l3 3 5-7',
    progress:'M3 20h18 M6 16v-5 M12 16V7 M18 16V3',
    materials:'M4 5h6a3 3 0 0 1 3 3v13a4 4 0 0 0-4-3H4z M13 8a3 3 0 0 1 3-3h4v13h-4a4 4 0 0 0-3 3',
    finance:'M3 6h16a2 2 0 0 1 2 2v11H5a2 2 0 0 1-2-2z M3 7V5a2 2 0 0 1 2-2h13 M17 13h4',
    tasks:'M5 4h14v17H5z M8 9l2 2 4-4 M8 15h8',
    notifications:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9 M9 20a3 3 0 0 0 6 0',
    delivery_history:'M4 5h16v14H4z M4 7l8 6 8-6 M8 17h4',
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
    spark:'M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z',
    support:'M4 13v-2a8 8 0 0 1 16 0v2 M4 12h3v6H5a2 2 0 0 1-2-2v-2a2 2 0 0 1 1-2 M20 12h-3v6h2a2 2 0 0 0 2-2v-2a2 2 0 0 0-1-2 M18 19c-1 2-3 2-6 2'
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
  let stack = [], requestVersion = 0, searchTimer, toastTimer, startParam = null, workDraftGuard = null, restoreScroll = null;
  const sheet = $('sheet'), body = $('sheet-body');
  $('back').append(icon('back')); $('sheet-close').append(icon('close'));

  function theme() {
    document.documentElement.dataset.theme = 'light';
    const inset = tg?.contentSafeAreaInset || tg?.safeAreaInset || {};
    for (const edge of ['top','bottom']) {
      document.documentElement.style.setProperty('--tg-content-safe-' + edge, Math.max(0, Number(inset[edge]) || 0) + 'px');
    }
    try { tg?.setHeaderColor?.('#faf9fc'); tg?.setBackgroundColor?.('#faf9fc'); tg?.setBottomBarColor?.('#faf9fc'); } catch (_) {}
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
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 15000);
    try {
      let res, data;
      try {
        res = await fetch(apiBase + path, {method:'POST', headers, body:JSON.stringify(payload),
          cache:'no-store', signal:controller.signal});
        data = await res.json();
      } catch (_) { throw new Error('network_error'); }
      if (!data || !res.ok || data.ok === false) {
        const error = new Error(data?.error || 'network_error'); error.status = res.status; throw error;
      }
      return data;
    } finally {
      clearTimeout(timeout);
    }
  }
  async function transfer(path, options, kind='blob') {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 60000);
    try {
      const res = await fetch(apiBase + path,{...options,signal:controller.signal,cache:'no-store'});
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        throw Object.assign(new Error(data?.error || 'server_error'),{serverResponse:true});
      }
      if (kind === 'blob' && !/^attachment(?:;|$)/i.test(res.headers.get('Content-Disposition') || '')) {
        throw new Error('invalid_download');
      }
      const data = kind === 'json' ? await res.json() : await res.blob();
      if (kind === 'json' && !data?.ok) throw Object.assign(new Error(data?.error || 'server_error'),{serverResponse:true});
      return {data,headers:res.headers};
    } catch (error) {
      if (error.serverResponse) throw error;
      throw new Error('network_error');
    } finally { clearTimeout(timeout); }
  }
  function messageFor(error) {
    const text = {invalid_session:'Сессия истекла. Закройте и снова откройте приложение в Telegram.',
      session_required:'Откройте приложение из меню Telegram.', expired_or_reused_proof:'Закройте и снова откройте приложение в Telegram.',
      not_linked:'Привяжите Telegram в профиле BooStudy.', invalid_init_data:'Откройте приложение из меню Telegram.',
      session_unavailable:'Сервис сессий временно недоступен.', rate_limited:'Слишком много запросов. Попробуйте позже.',
      section_forbidden:'У вас нет доступа к разделу.', child_not_found:'Связь с ребёнком недоступна.',
      invalid_local_time:'Проверьте дату и время. При переводе часов выберите нужное вхождение.',
      invalid_timezone:'Укажите действующий часовой пояс IANA.', invalid_delivery_settings:'Проверьте часы начала и окончания.',
      invalid_priority:'Недоступный приоритет уведомления.',
      invalid_notification_category:'Категория уведомлений недоступна.',
      teacher_unavailable:'В это время нет доступных часов преподавателя.', schedule_conflict:'Время занято или урок изменился. Обновите расписание.',
      lesson_forbidden:'Нет права изменять урок.', lesson_not_found:'Урок недоступен.', student_not_found:'Ученик недоступен.',
      invalid_subject:'Выберите доступный предмет.', invalid_topic:'Укажите тему урока.', invalid_duration:'Проверьте длительность.',
      recurrence_conflict:'Не удалось создать серию. Проверьте расписание.', idempotency_conflict:'Запрос уже обработан с другими данными. Обновите раздел.',
      work_not_found:'Работа недоступна.', work_forbidden:'Нет доступа к действию.', invalid_answers:'Проверьте ответы.',
      invalid_scores:'Проверьте баллы и комментарии.', task_exposure_conflict:'Некоторые задания уже выдавались выбранным ученикам. Замените их.',
      workspace_required:'Для этой работы откройте рабочее пространство платформы.',
      notes_changed:'Заметки изменились на другом устройстве. Откройте карточку заново.',
      notes_too_long:'Заметки слишком длинные для редактирования здесь. Откройте профиль на сайте.',
      invalid_notes:'Проверьте длину заметок.',
      invalid_support_text:'Опишите вопрос подробнее, от 10 до 5000 символов.',
      invalid_support_category:'Выберите категорию обращения.',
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
    try {
      const zone = home?.timezone || 'Europe/Moscow';
      const format = options.hour ? BooTimezone.formatZonedTime : BooTimezone.formatZonedDate;
      return format(d, zone, {day:undefined,month:undefined,year:undefined,hour:undefined,minute:undefined,
        ...options}).replace(/\s*\([+-]\d+(?::\d+)?\)\s*$/, '');
    }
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
  function closeSheetNow() { workDraftGuard = null; if (sheet.open) sheet.close(); updateBack(); }
  function sheetClose() { if (workDraftGuard) { workDraftGuard.close(); return; } closeSheetNow(); }
  $('sheet-close').addEventListener('click', sheetClose);
  sheet.addEventListener('close', updateBack);
  sheet.addEventListener('cancel', e => { if (workDraftGuard) { e.preventDefault(); sheetClose(); } });
  sheet.addEventListener('click', e => { if (e.target === sheet) sheetClose(); });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden' && workDraftGuard?.pending()) workDraftGuard.flush().catch(() => {});
  });
  window.addEventListener('beforeunload', e => {
    if (workDraftGuard?.pending()) { e.preventDefault(); e.returnValue = ''; }
  });
  function updateBack() {
    const visible = sheet.open || stack.length > 0;
    $('back').hidden = !visible;
    try { if (visible) tg?.BackButton?.show(); else tg?.BackButton?.hide(); } catch (_) {}
  }
  function back() {
    if (sheet.open) { sheetClose(); return; }
    if (stack.length) {
      const previous = stack.pop(); current = previous.current; child = previous.child; restoreScroll = previous.scroll; render();
    }
  }
  $('back').addEventListener('click', back); tg?.BackButton?.onClick?.(back);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('role-menu').hidden) closeRole(); });
  function go(section, extra={}, selectedChild=child) {
    if (section !== 'home' && !sections.includes(section)) return;
    sheetClose(); closeRole(); haptic();
    if (section !== 'home' && current.section !== section) stack.push({current:{...current},child,scroll:$('content').scrollTop});
    child = selectedChild;
    if (context === 'parent' && child && ['schedule','homework','progress','finance','family_comments'].includes(section)) {
      const level = home?.children?.find(c => c.id === child)?.badge;
      const allowed = section === 'schedule' ? ['full','schedule_only'] : section === 'finance' ? ['full','financial_only'] : ['full'];
      if (!allowed.includes(level)) child = null;
    }
    if (section === 'home') { stack = []; current = {section:'home',page:1,period:'week',status:'all',search:''}; }
    else {
      current = {section,page:1,period:'week',status:'all',days:30,search:'',...extra};
    }
    $('content').scrollTop = 0;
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
    const menu = home?.dashboard?.menu || [];
    const secondary = home?.dashboard?.more || [];
    function moreButton(items, bottom=false) {
      const b = button('', () => {
        const list = el('div','sheet-body');
        for (const s of [...new Set(items)]) list.append(button(names[s], () => go(s), 'quick', s));
        sheetOpen('Ещё', list);
      }, '');
      const wrap = el('span', bottom ? 'nav-icon' : '');
      wrap.append(icon('more')); b.append(wrap, el('span','','Ещё'));
      if (items.includes(current.section)) b.setAttribute('aria-current','page');
      return b;
    }
    const side = ['home', ...menu].map(s => navButton(s));
    if (secondary.length) side.push(moreButton(secondary));
    $('side-nav').replaceChildren(...side);
    const preferred = {student:['schedule','homework','progress'],teacher:['schedule','review','students'],
      tutor:['schedule','review','students'],parent:['children','schedule','progress'],
      admin:['problems','moderation','users'],creator:['metrics','problems','activity']}[context] || [];
    const all = [...new Set([...menu,...secondary,'support'])].filter(s => sections.includes(s));
    const main = preferred.filter(s => all.includes(s));
    const bottom = ['home',...main].map(s => {
      const b = navButton(s,true);
      if (s === 'schedule' && context === 'student') b.lastChild.textContent = 'Уроки';
      if (s === 'homework') b.lastChild.textContent = 'Задания';
      return b;
    });
    const rest = all.filter(s => !main.includes(s));
    if (rest.length) bottom.push(moreButton(rest, true));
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
    trigger.replaceChildren(icon('user'), document.createTextNode('Профиль'), icon('down'));
    trigger.hidden = false;
    trigger.setAttribute('aria-label','Профиль и настройки');
    menu.replaceChildren();
    menu.append(el('div','profile-menu-heading',home?.name || 'Профиль'));
    if (contexts.length > 1) menu.append(el('div','profile-menu-label','Рабочая роль'));
    (contexts.length > 1 ? contexts : []).forEach(role => {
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
    for (const section of ['support','settings'].filter(s => sections.includes(s))) {
      const b = button(names[section],() => { closeRole(); go(section); },'',section);
      b.setAttribute('role','menuitem'); menu.append(b);
    }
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
    const data = await api('workspace',{section:'home', context:context || undefined, child_id:child || undefined});
    home = data; context = data.context; contexts = data.contexts || []; sections = data.sections || [];
    if (context === 'parent') child = data.dashboard?.child_id || null;
    BooTimezone.setViewerTz(data.timezone);
    $('time-zone').textContent = '';
    renderRole(); return data;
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
    const extras = [];
    if (kind === 'schedule') {
      if (item.starts_at) extras.push(dateText(item.starts_at,{hour:'2-digit',minute:'2-digit'}));
      if (item.subject) extras.push(item.subject);
      if (item.duration) extras.push(item.duration + ' мин');
    } else {
      if (item.starts_at) extras.push(dateText(item.starts_at));
      if (item.deadline) extras.push('До ' + dateText(item.deadline));
      if (item.at) extras.push(dateText(item.at));
    }
    if (['homework','review'].includes(kind)) {
      if (item.total_tasks != null) extras.push(item.completed_tasks + '/' + item.total_tasks + ' заданий');
      if (item.percentage != null) extras.push(item.percentage + '%');
      if (context === 'student' && ['ASSIGNED','IN_PROGRESS','RETURNED'].includes(item.badge))
        extras.push(item.badge === 'ASSIGNED' ? 'Начать' : item.badge === 'RETURNED' ? 'Доработать' : 'Продолжить');
      if (kind === 'review') extras.push('Проверить');
    }
    if (kind === 'students') {
      extras.push(item.next_lesson_date ? 'Далее: ' + dateText(item.next_lesson_date) : 'Нет ближайшего занятия');
      if (item.next_lesson_topic) extras.push(item.next_lesson_topic);
      if (item.active_assignments != null) extras.push('В работе ' + item.active_assignments + ' · проверка ' + item.in_review);
    }
    const sub = [item.subtitle, ...extras].filter(Boolean).join(' · ');
    if (sub) copy.append(el('small','',sub));
    b.append(badge,copy);
    if (item.badge) b.append(el('span','badge',kind === 'schedule' && item.badge === 'in_progress' ? 'Идёт' : statuses[item.badge] || item.badge));
    else b.append(icon('right'));
    return b;
  }
  function plural(n, forms) {
    const form = new Intl.PluralRules('ru').select(Number(n));
    return forms[form] || forms.other;
  }
  function dayKey(value) {
    if (!value) return '';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return '';
    return new Intl.DateTimeFormat('sv-SE',{timeZone:home?.timezone || 'Europe/Moscow',
      year:'numeric',month:'2-digit',day:'2-digit'}).format(d);
  }
  function relativeDay(value) {
    const key = dayKey(value), today = dayKey(new Date());
    if (!key) return '';
    const distance = Math.round((Date.parse(key) - Date.parse(today)) / 86400000);
    if (distance === 0) return 'Сегодня';
    if (distance === 1) return 'Завтра';
    if (distance === -1) return 'Вчера';
    if (distance > 1 && distance < 5) return 'Через ' + distance + ' ' + plural(distance,{few:'дня',other:'дней'});
    return dateText(value,{day:'numeric',month:'long'});
  }
  function timeRange(item) {
    if (!item.starts_at) return '';
    const end = new Date(new Date(item.starts_at).getTime() + (item.duration || 60) * 60000);
    return dateText(item.starts_at,{hour:'2-digit',minute:'2-digit'}) + '–' +
      dateText(end,{hour:'2-digit',minute:'2-digit'});
  }
  function statusChip(value, label) {
    const tone = ['cancelled','canceled_student','missed','overdue','RETURNED'].includes(value) ? 'danger' :
      ['in_progress','IN_PROGRESS','SUBMITTED','IN_REVIEW','NEEDS_MANUAL_REVIEW','new'].includes(value) ? 'warm' :
      ['completed','COMPLETED','GRADED','CHECKED','resolved'].includes(value) ? 'success' : 'neutral';
    return el('span','status-chip ' + tone,label || statuses[value] || value || '');
  }
  function sectionLink(label, section) {
    const b = button(label,() => go(section),'section-link'); b.append(icon('right')); return b;
  }
  function homePanel(title, section) {
    const panel = el('section','home-panel');
    const head = el('div','home-panel-head'); head.append(el('h2','',title));
    if (section && sections.includes(section)) head.append(sectionLink('Все',section));
    panel.append(head); return panel;
  }
  function compactEntry(item, section) {
    const b = button('',() => showItem(item,section),'compact-entry');
    const copy = el('span','compact-copy');
    copy.append(el('strong','',item.title || 'Запись'));
    const detail = section === 'schedule' ? [relativeDay(item.starts_at),timeRange(item),item.participant] :
      [item.subtitle,item.deadline ? 'До ' + dateText(item.deadline) : ''];
    copy.append(el('small','',detail.filter(Boolean).join(' · ')));
    b.append(iconBox(section),copy,icon('right')); return b;
  }
  function lessonFeature(item, title) {
    const card = el('section','lesson-feature');
    const label = el('div','feature-label'); label.append(icon('schedule'),document.createTextNode(title));
    card.append(label);
    if (!item) {
      card.append(el('h2','','Пока без занятий'),el('p','','В расписании появятся запланированные уроки.'));
      if (sections.includes('schedule')) card.append(button('Открыть расписание',() => go('schedule'),'primary','schedule'));
      return card;
    }
    const when = el('div','feature-when');
    when.append(el('strong','',relativeDay(item.starts_at)),el('span','',timeRange(item)));
    card.append(when,el('h2','',item.title || 'Занятие'));
    card.append(el('p','feature-sub', [item.subject,item.participant].filter(Boolean).join(' · ')));
    if (item.badge === 'in_progress') card.append(statusChip('in_progress','Идёт сейчас'));
    const live = (home.today?.lessons || []).find(l => l.is_live && l.room_available && l.id === item.id);
    if (context !== 'parent' && live && safeLink(live.lesson_url))
      card.append(button('Войти в занятие',() => openLink(live.lesson_url),'primary'));
    else card.append(button('Подробнее о занятии',() => showLessonItem(item),'primary'));
    return card;
  }
  function homeFacts(title, facts) {
    const p = homePanel(title);
    const list = el('div','fact-strip');
    for (const f of facts) {
      const cell = f.section && sections.includes(f.section) ? button('',() => go(f.section),'fact-cell') : el('div','fact-cell');
      cell.append(el('strong','',f.value),el('span','',f.label)); list.append(cell);
    }
    p.append(list); return p;
  }
  function platformSummary(metrics) {
    const panel = homePanel('Показатели платформы','metrics');
    const facts = [
      {label:'Активных учеников',value:metrics.active_students,section:'users'},
      {label:'Активных преподавателей',value:metrics.active_teachers,section:'users'},
      {label:'Запланировано занятий',value:metrics.scheduled_lessons,section:null},
      {label:'Регистрации за период',value:metrics.current?.registrations,section:null}
    ].filter(f => f.value != null);
    const strip = el('div','fact-strip platform-facts');
    for (const f of facts) {
      const cell = f.section && sections.includes(f.section) ? button('',() => go(f.section),'fact-cell') : el('div','fact-cell');
      cell.append(el('strong','',f.value),el('span','',f.label)); strip.append(cell);
    }
    panel.append(strip);
    const currentCount = metrics.current?.completed_lessons, previous = metrics.previous?.completed_lessons;
    if (currentCount != null && previous != null) {
      const chart = el('div','period-chart'), max = Math.max(currentCount,previous,1);
      chart.append(el('h3','','Проведённые занятия'));
      for (const [label,value] of [['Последние ' + metrics.days + ' дней',currentCount],['Предыдущий период',previous]]) {
        const line = el('div','period-line'), track = el('span','period-track'), fill = el('span','period-fill');
        fill.style.width = (value / max * 100) + '%'; track.append(fill);
        line.append(el('span','',label),track,el('strong','',value)); chart.append(line);
      }
      panel.append(chart);
    }
    return panel;
  }
  function showHome() {
    const c = $('content'), d = home.dashboard, p = d.premium || {};
    const intro = el('header','premium-intro');
    intro.append(el('p','intro-date',dateText(new Date().toISOString(),{weekday:'long',day:'numeric',month:'long'})),
      el('h1','','Здравствуйте, ' + (home.name || 'пользователь') + '!'));
    const greetings = {student:'Ваш план обучения на сегодня',teacher:'Ваши занятия и работа с учениками',
      tutor:'Ваши занятия и работа с учениками',parent:'Обучение вашей семьи',admin:'Что требует внимания',creator:'Сводка платформы'};
    intro.append(el('p','intro-sub',greetings[context] || 'Ваш кабинет'));
    c.replaceChildren(intro);
    const layout = el('div','premium-layout'), main = el('div','premium-main'), aside = el('div','premium-aside');
    const lessons = (p.lessons || []).filter(l => !['cancelled','canceled_student','missed','completed'].includes(l.badge));
    const live = (p.today_lessons || []).find(l => (home.today?.lessons || []).some(t => t.id === l.id && t.is_live));
    const next = live || lessons[0];
    if (['student','teacher','tutor','parent'].includes(context) && p.lessons) {
      if (context === 'parent' && p.child) {
        const family = el('div','child-selector');
        family.append(iconBox('children'),el('strong','',p.child.name));
        if ((home.children || []).length > 1) family.append(button('Сменить',chooseChild,'section-link','down'));
        main.append(family);
      }
      main.append(lessonFeature(next,'Ближайшее занятие'));
    } else if (context === 'parent' && p.child) {
      const family = el('div','child-selector'); family.append(iconBox('children'),el('strong','',p.child.name));
      if ((home.children || []).length > 1) family.append(button('Сменить',chooseChild,'section-link','down'));
      main.append(family);
    }
    if (context === 'student' && sections.includes('homework')) {
      const work = p.work || [], panel = homePanel('Домашние задания','homework');
      if (work.length) {
        const first = work[0], feature = el('div','work-highlight');
        feature.append(statusChip(first.badge),el('h3','',first.title),
          el('p','muted',[first.subtitle,first.deadline ? 'Срок ' + dateText(first.deadline) : ''].filter(Boolean).join(' · ')));
        const label = {ASSIGNED:'Начать',IN_PROGRESS:'Продолжить',RETURNED:'Доработать'}[first.badge] || 'Открыть';
        feature.append(button(label,() => showWork(first),'primary','right')); panel.append(feature);
        work.slice(1,3).forEach(w => panel.append(compactEntry(w,'homework')));
      } else panel.append(el('p','panel-empty','Все задания выполнены. Новые появятся здесь.'));
      main.append(panel);
    }
    if (['teacher','tutor'].includes(context)) {
      const today = p.today_lessons || [], schedule = homePanel('Занятия сегодня','schedule');
      if (today.length) today.slice(0,4).forEach(l => schedule.append(compactEntry(l,'schedule')));
      else schedule.append(el('p','panel-empty','Сегодня занятий нет.'));
      main.append(schedule);
      if (sections.includes('review')) {
        const review = homePanel('Ожидают проверки','review');
        if (p.review?.length) p.review.forEach(w => review.append(compactEntry(w,'review')));
        else review.append(el('p','panel-empty','Все работы проверены.'));
        aside.append(review);
      }
    }
    if (context === 'parent' && p.work) {
      const work = homePanel('Домашние задания','homework');
      if (p.work.length) p.work.slice(0,3).forEach(w => work.append(compactEntry(w,'homework')));
      else work.append(el('p','panel-empty','Активных заданий пока нет.'));
      main.append(work);
    }
    if (['admin','creator'].includes(context)) {
      if (context === 'creator' && p.metrics) main.append(platformSummary(p.metrics));
      else {
        const attention = homePanel('Требует внимания','problems');
        const facts = (d.facts || []).filter(f => ['problems','moderation'].includes(f.section));
        if (facts.length) {
          const strip = el('div','fact-strip');
          for (const f of facts) {
            const cell = button('',() => go(f.section),'fact-cell');
            cell.append(el('strong','',f.value),el('span','',f.label)); strip.append(cell);
          }
          attention.append(strip);
        }
        main.append(attention);
      }
      if (p.support?.length) {
        const queue = homePanel('Открытые обращения','problems');
        for (const item of p.support) {
          const entry = button('',() => showItem({...item,title:'Обращение №' + item.id},'problems'),'compact-entry');
          const copy = el('span','compact-copy');
          copy.append(el('strong','','Обращение №' + item.id),el('small','',item.summary));
          entry.append(iconBox('problems'),copy,statusChip(item.status)); queue.append(entry);
        }
        main.append(queue);
      }
      for (const block of d.blocks || []) {
        if (!['moderation','activity'].includes(block.section)) continue;
        const card = homePanel(block.title,block.section);
        block.lines.forEach(line => card.append(el('p','panel-text',line))); main.append(card);
      }
    }
    if (context === 'parent') {
      const comments = (d.blocks || []).find(b => b.section === 'family_comments');
      if (comments) {
        const card = homePanel('Комментарии преподавателей','family_comments');
        comments.lines.forEach(line => card.append(el('p','panel-text',line))); main.append(card);
      }
    }
    const facts = (d.facts || []).filter(f => !['admin','creator'].includes(context) && f.value !== 'Нет результатов');
    if (facts.length) aside.append(homeFacts(context === 'parent' ? 'Сводка ребёнка' : 'Коротко о главном',facts));
    if (context === 'student' && p.progress) {
      const progress = homePanel('Учебный прогресс','progress'), recent = p.progress.weeks?.at(-1);
      if (recent?.average != null) {
        progress.append(el('p','progress-value',recent.average + '%'),el('p','muted','Средний результат за 7 дней'));
        const bar = el('progress','progress-bar'); bar.max = 100; bar.value = recent.average;
        bar.setAttribute('aria-label','Средний результат'); progress.append(bar);
      } else progress.append(el('p','panel-empty','Результаты появятся после проверки работ.'));
      if (p.progress.experience?.length) {
        const xp = p.progress.experience[0]; progress.append(el('p','panel-text','Уровень ' + xp.level + ' · ' + xp.xp + ' XP'));
      }
      aside.append(progress);
    }
    if (lessons.length > 1) {
      const upcoming = homePanel('Далее в расписании','schedule');
      lessons.filter(l => l.id !== next?.id).slice(0,3).forEach(l => upcoming.append(compactEntry(l,'schedule')));
      aside.append(upcoming);
    }
    if (context === 'student' && sections.includes('materials')) {
      const library = homePanel('Учебные материалы');
      library.append(el('p','panel-text','Теория и материалы преподавателя в библиотеке.'),
        button('Открыть библиотеку',() => go('materials'),'access-link','materials')); aside.append(library);
    }
    if (sections.includes('support')) {
      const support = homePanel('Нужна помощь?');
      support.append(el('p','panel-text','Напишите в поддержку или проверьте ответ на обращение.'),
        button('Поддержка',() => go('support'),'access-link','support')); aside.append(support);
    }
    layout.append(main,aside); c.append(layout);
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
    if (current.section !== 'home')
      list.append(button('Все дети', () => { child = null; sheetClose(); render(); }, 'quick','children'));
    const level = current.section === 'schedule' ? ['full','schedule_only'] : current.section === 'finance' ?
      ['full','financial_only'] : ['homework','progress','family_comments'].includes(current.section) ? ['full'] : ['full','schedule_only','financial_only'];
    (home?.children || []).filter(c => level.includes(c.badge)).forEach(c => list.append(button(c.title + ' · ' + (statuses[c.badge] || ''), () => {
      child = c.id; sheetClose();
      if (current.section === 'home') render(); else { current.page = 1; render(); }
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
  function dateStrip() {
    const strip = el('div','date-strip'); strip.setAttribute('role','group'); strip.setAttribute('aria-label','Выбор даты');
    const first = Date.parse(dayKey(new Date()));
    const format = new Intl.DateTimeFormat('ru-RU',{timeZone:'UTC',weekday:'short'});
    const number = new Intl.DateTimeFormat('ru-RU',{timeZone:'UTC',day:'numeric'});
    for (let i=0;i<7;i++) {
      const date = new Date(first + i * 86400000), key = date.toISOString().slice(0,10);
      const b = button('',() => { current.period = 'day'; current.day = key; current.page = 1; render(); },'date-option');
      b.append(el('small','',i === 0 ? 'Сегодня' : format.format(date).replace('.','')),el('strong','',number.format(date)));
      b.setAttribute('aria-pressed',String(current.period === 'day' && current.day === key));
      strip.append(b);
    }
    return strip;
  }
  function listHeader(data) {
    const h = el('div','page-heading'); h.append(el('h1','',names[current.section]));
    if (current.section === 'support') h.append(button('Новое обращение',() => supportForm(),'primary','plus'));
    if (current.section === 'tasks') h.append(button('Создать',newTask,'primary','plus'));
    if (current.section === 'schedule' && data.can_create) h.append(button('Создать',() => lessonForm(),'primary','plus'));
    if (current.section === 'homework' && data.can_create) h.append(button('Создать',assignmentForm,'primary','plus'));
    return h;
  }
  function renderList(data) {
    const c = $('content'), section = current.section;
    c.replaceChildren(listHeader(data));
    if (context === 'parent' && ['schedule','homework','progress','finance','family_comments'].includes(section)) {
      c.append(button(child ? (home?.children || []).find(x => x.id === child)?.title || 'Ребёнок' : 'Все дети',
        chooseChild,'pill','children'));
    }
    if (section === 'schedule') {
      c.append(pills([['today','Сегодня'],['tomorrow','Завтра'],['week','Неделя']],'period'));
      c.append(dateStrip());
      if (data.can_create) c.append(button('Свободные окна',freeSlots,'pill','clock'));
      if (data.attendance) {
        const a = data.attendance, panel = el('section','panel');
        panel.append(el('div','panel-head',`Посещаемость за ${a.days} дней`),
          detailLine('Проведено',a.completed),detailLine('Пропущено',a.missed),
          detailLine('Отменено',a.cancelled),detailLine('Не подтверждено',a.unconfirmed));
        c.append(panel);
      }
    }
    if (section === 'family_comments' && ['teacher','tutor'].includes(context)) {
      c.append(button('Написать комментарий',() => go('students'),'pill','students'));
    }
    if (section === 'delivery_history') c.append(el('p','muted','Статус и число попыток доставки ваших сообщений в выбранной роли.'));
    if (section === 'homework' || section === 'review') {
      const active = section === 'review' ? [] : [['active','В работе']];
      c.append(pills([['all','Все'],...active,['review_pending','На проверке']],'status'));
    }
    if (section === 'metrics') c.append(pills([[7,'7 дней'],[30,'30 дней'],[90,'90 дней']],'days'));
    if (section === 'problems') c.append(pills([['all','Все'],['new','Новые'],['in_progress','В работе'],['resolved','Решённые']],'status'));
    if (section === 'notifications' && sections.includes('settings'))
      c.append(button('Настройки уведомлений',() => go('settings'),'pill','settings'));
    if (!['metrics','settings','support'].includes(section)) {
      const advanced = el('details','advanced-filters'), summary = el('summary','','Поиск и фильтры');
      advanced.open = Boolean(current.filtersOpen);
      advanced.addEventListener('toggle',() => { current.filtersOpen = advanced.open; });
      advanced.append(summary);
      if (section === 'schedule') advanced.append(pills([['upcoming','Предстоящие'],['history','История']],'period'));
      if (section === 'homework' || section === 'review')
        advanced.append(pills([['RETURNED','На доработке'], ...(section === 'homework' ? [['finished','Проверены']] : [])],'status'));
      if (section === 'users') advanced.append(pills([['all','Все'],['student','Ученики'],['teacher','Преподаватели'],
        ['parent','Родители'],['admin','Администраторы'],['creator','Создатели']],'filter'));
      if (data.sort_options?.length) {
        current.sort = data.sort;
        const sorting = el('div',''), choices = pills(data.sort_options.map(s => [s.value,s.label]),'sort');
        choices.setAttribute('role','group'); choices.setAttribute('aria-label','Сортировка');
        sorting.append(el('span','muted','Сортировка'),choices); advanced.append(sorting);
      }
      const search = el('div','toolbar'), input = el('input','search'); input.type = 'search';
      input.placeholder = 'Поиск'; input.setAttribute('aria-label','Поиск'); input.value = current.search || '';
      input.addEventListener('input', () => {
        current.search = input.value; current.page = 1; clearTimeout(searchTimer);
        searchTimer = setTimeout(() => renderListOnly(input), 300);
      });
      search.append(input); advanced.append(search); c.append(advanced);
    }
    if (data.metrics) c.append(metrics(data.metrics));
    if (section === 'progress' && data.summary) c.append(learningSummary(data.summary));
    if (current.student_id) c.append(button('Все ученики',() => go(section),'pill','students'));
    if (section === 'metrics' && data.metrics) {
      const p = el('section','panel');
      p.append(el('div','panel-head','Сравнение периодов'));
      const labels = {registrations:'Регистрации',completed_lessons:'Проведено уроков',assignments:'Создано заданий',
        recorded_login_users:'Пользователи с записью о входе',teaching_users:'Преподаватели с проведёнными уроками'};
      Object.entries(labels).forEach(([k,label]) => {
        if (['registrations','completed_lessons','assignments'].includes(k)) {
          p.append(row({title:label,subtitle:'Предыдущий период: ' + data.metrics.previous[k],badge:data.metrics.current[k]},
            'metrics',() => metricDetail(k,label,data.metrics.days)));
        } else p.append(detailLine(label,data.metrics.current[k] + ' · ранее: ' + data.metrics.previous[k]));
      });
      const cohort = data.metrics.login_return;
      if (cohort) p.append(detailLine('Повторный вход',cohort.previous_users ? cohort.returning + ' из ' + cohort.previous_users : 'Нет данных'));
      if (data.metrics.open_support != null) p.append(detailLine('Открытые обращения',data.metrics.open_support));
      c.append(p); return;
    }
    if (section === 'settings') { renderSettings(data); return; }
    const list = el('section','panel'); list.id = 'result-list';
    fillList(list,data,section); c.append(list);
  }
  async function metricDetail(metric,label,days) {
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…')); sheetOpen(label,content);
    try {
      const data = await api('workspace',{context,section:'metrics_detail',metric,days});
      content.replaceChildren(el('p','muted','По дням · UTC'));
      if (!data.days.length) content.append(el('p','empty','Нет событий за период.'));
      data.days.forEach(d => content.append(detailLine(d.date,d.count)));
    } catch (e) { content.replaceChildren(el('p','muted',messageFor(e))); }
  }
  function learningSummary(data) {
    const panel = el('section','panel'); panel.append(el('div','panel-head','Динамика опубликованных результатов'));
    const chart = el('div','insight-chart');
    for (const [i,week] of (data.weeks || []).entries()) {
      const line = el('div','insight-week'), label = i === 3 ? 'Последние 7 дней' : (3-i)*7 + '–' + (4-i)*7 + ' дней назад';
      line.append(el('span','muted',label));
      if (week.average != null) {
        const meter = el('meter'); meter.min = 0; meter.max = 100; meter.value = week.average;
        meter.setAttribute('aria-label',label); line.append(meter,el('strong','',week.average + '%'));
      } else line.append(el('small','muted','Нет результатов'));
      chart.append(line);
    }
    panel.append(chart);
    if (data.experience?.length) for (const e of data.experience) panel.append(detailLine('Опыт',e.xp + ' XP · уровень ' + e.level));
    if (data.achievements?.length) panel.append(detailLine('Достижения',data.achievements.join(', ')));
    if (data.topics) {
      const groups = [['covered','Пройденные на уроках'],['mastered','Освоенные навыки'],
        ['weak','Слабые навыки'],['recommendations','Что повторить']];
      for (const [key,label] of groups) {
        const entries = data.topics[key] || [];
        if (!entries.length) continue;
        const group = el('div','insight-topics'), heading = el('div','panel-head');
        heading.append(el('h3','',label)); group.append(heading);
        for (const item of entries) {
          const line = el('div','insight-topic'), text = el('div','insight-topic-text');
          text.append(el('strong','',item.title));
          const subtitle = [context === 'parent' ? item.student_name : '',
            item.topic !== item.title ? item.topic : '', item.reason === 'scheduled' ? 'Пора повторить' : '']
            .filter(Boolean).join(' · ');
          if (subtitle) text.append(el('small','muted',subtitle));
          line.append(text);
          if (item.percent != null) line.append(el('span','insight-percent',item.percent + '%'));
          group.append(line);
        }
        panel.append(group);
      }
    }
    if (data.review?.length) {
      panel.append(el('div','panel-head','Стоит повторить'));
      data.review.forEach(r => panel.append(row({...r,badge:r.percentage + '%'},'homework',() => showWork(r))));
    }
    return panel;
  }
  function workState(item) {
    if (item.deadline && new Date(item.deadline) < new Date() && ['ASSIGNED','IN_PROGRESS','RETURNED'].includes(item.badge))
      return 'overdue';
    return item.badge;
  }
  function productRow(item,section) {
    const b = button('',() => section === 'support' ? supportDetail(item.id) : showItem(item,section),
      'product-row ' + section + '-row');
    const copy = el('span','product-copy'), meta = el('span','product-meta');
    if (section === 'schedule') {
      const time = el('span','schedule-time');
      time.append(el('strong','',dateText(item.starts_at,{hour:'2-digit',minute:'2-digit'})),
        el('small','',timeRange(item).split('–')[1] || ''));
      b.append(time);
      copy.append(el('strong','',item.title),el('small','',[item.subject,item.participant].filter(Boolean).join(' · ')));
      meta.append(statusChip(item.badge));
    } else {
      b.append(iconBox(section));
      copy.append(el('strong','',item.title));
      if (['homework','review'].includes(section)) {
        copy.append(el('small','',[item.subject,item.subtitle].filter(Boolean).join(' · ')));
        if (item.deadline) copy.append(el('small',workState(item) === 'overdue' ? 'overdue-text' : '',
          'Срок ' + dateText(item.deadline)));
        if (item.total_tasks != null) {
          const n = item.completed_tasks || 0, total = item.total_tasks;
          copy.append(el('small','','Выполнено ' + n + ' из ' + total + ' ' +
            plural(total,{one:'задания',few:'заданий',many:'заданий',other:'заданий'})));
          if (total > 0) {
            const bar = el('progress','progress-bar'); bar.max = total; bar.value = n;
            bar.setAttribute('aria-label','Выполнено заданий'); copy.append(bar);
          }
        }
        if (item.percentage != null) copy.append(el('small','','Результат ' + item.percentage + '%'));
        meta.append(statusChip(workState(item),workState(item) === 'overdue' ? 'Просрочено' : undefined));
        if (context === 'student') meta.append(el('small','row-action',
          {ASSIGNED:'Начать',IN_PROGRESS:'Продолжить',RETURNED:'Доработать',GRADED:'Результат',CHECKED:'Результат'}[item.badge] || 'Открыть'));
      } else if (section === 'materials') {
        copy.append(el('small','',[item.badge,item.teacher_name,item.created_at ? dateText(item.created_at,{day:'numeric',month:'long'}) : ''].filter(Boolean).join(' · ')));
        if (item.subtitle) copy.append(el('small','',item.subtitle));
      } else if (section === 'notifications') {
        b.classList.toggle('unread-row',!item.read);
        if (item.subtitle) copy.append(el('small','',item.subtitle));
        if (!item.read) meta.append(statusChip('new','Новое'));
      } else if (section === 'tasks') {
        if (item.subtitle) copy.append(el('small','',item.subtitle));
        if (item.deadline) copy.append(el('small','','Срок ' + dateText(item.deadline)));
        if (item.priority === 'high') meta.append(statusChip('new','Высокий приоритет'));
      } else if (section === 'students') {
        copy.append(el('small','',item.next_lesson_date ? 'Далее ' + dateText(item.next_lesson_date) : 'Нет ближайшего занятия'));
        if (item.next_lesson_topic) copy.append(el('small','',item.next_lesson_topic));
        if (item.active_assignments != null) copy.append(el('small','','В работе ' + item.active_assignments + ' · На проверке ' + (item.in_review || 0)));
      } else if (section === 'support') {
        copy.append(el('small','',[item.subtitle,item.created_at ? dateText(item.created_at,{day:'numeric',month:'long'}) : ''].filter(Boolean).join(' · ')));
        meta.append(statusChip(item.badge));
      } else if (section === 'problems') {
        if (item.summary) copy.append(el('small','',item.summary));
        if (item.subtitle) copy.append(el('small','',item.subtitle));
        meta.append(statusChip(item.badge));
      }
    }
    b.append(copy,meta,icon('right')); return b;
  }
  function listGroup(item,section) {
    if (section === 'homework' || section === 'review') {
      const state = workState(item);
      if (state === 'overdue') return 'Просроченные';
      if (state === 'RETURNED') return 'На доработке';
      if (['SUBMITTED','IN_REVIEW','NEEDS_MANUAL_REVIEW'].includes(state)) return 'На проверке';
      if (['GRADED','CHECKED','COMPLETED'].includes(state)) return 'Завершённые';
      return 'К выполнению';
    }
    if (section === 'notifications') return item.read ? 'Прочитанные' : 'Новые';
    if (section === 'tasks') {
      if (item.badge === 'completed') return 'Завершённые';
      return !item.planned_on || item.planned_on <= dayKey(new Date()) ? 'Сегодня' : 'Предстоящие';
    }
    return '';
  }
  function fillList(list,data,section) {
    list.hidden = section === 'progress' && !data.items?.length && !current.search;
    list.replaceChildren();
    if (!data.items?.length) {
      const empty = el('div','section-empty');
      const messages = {tasks:['Пока нет личных задач','Создайте первую задачу, чтобы не потерять важное.'],
        homework:['Заданий пока нет','Новые домашние задания появятся здесь.'],
        schedule:['Занятий пока нет','Выберите другой период или вернитесь позже.'],
        notifications:['Вы в курсе','Новые уведомления появятся здесь.'],
        materials:['Библиотека пока пуста','Доступные учебные материалы появятся здесь.'],
        support:['Обращений пока нет','Если нужна помощь, создайте первое обращение.']};
      const [title,description] = !current.search && messages[section] || ['Ничего не найдено','Попробуйте изменить фильтры.'];
      empty.append(iconBox(section),el('strong','',title),el('p','muted',description));
      if (section === 'tasks' && !current.search) empty.append(button('Создать задачу',newTask,'primary','plus'));
      if (section === 'support' && !current.search) empty.append(button('Создать обращение',() => supportForm(),'primary','plus'));
      list.append(empty);
    }
    let previousDay = '';
    const groups = new Map();
    for (const item of data.items || []) {
      const group = listGroup(item,section);
      if (!groups.has(group)) groups.set(group,[]);
      groups.get(group).push(item);
    }
    const order = ['Просроченные','К выполнению','На доработке','На проверке','Завершённые','Сегодня','Предстоящие','Новые','Прочитанные'];
    for (const [group,items] of [...groups].sort(([a],[b]) => order.indexOf(a) - order.indexOf(b))) {
      if (group) list.append(el('div','list-group-title',group));
      items.forEach(item => {
      if (section === 'schedule' && item.starts_at) {
        const day = dateText(item.starts_at,{day:'numeric',month:'long',year:'numeric'});
        if (day !== previousDay) { list.append(el('div','list-day',day)); previousDay = day; }
      }
      if (['schedule','homework','review','tasks','materials','notifications','support','students','problems'].includes(section))
        list.append(productRow(item,section));
      else list.append(row(item,section,() => showItem(item,section)));
      });
    }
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
        await loadHome(); if (version !== requestVersion) return; renderNav(); showHome();
        if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; } return;
      }
      const data = await api('workspace',{...current, context, child_id:child || undefined});
      if (version !== requestVersion) return;
      renderList(data);
      if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
    } catch (e) { if (version === requestVersion) fail(e, render); }
  }
  function detailLine(label,value) {
    const p = el('p',''); p.append(el('strong','',label + ': '),document.createTextNode(String(value))); return p;
  }
  async function showLessonItem(item) {
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…'));
    sheetOpen(item.title || 'Урок',content);
    try {
      const data = await api('workspace',{context,section:'entity_detail',kind:'schedule',id:item.id});
      if (!content.isConnected || body.firstChild !== content) return;
      const lesson = {id:item.id,starts_at:data.starts_at,badge:data.status};
      $('sheet-title').textContent = data.topic || 'Урок';
      content.replaceChildren();
      if (data.subject) content.append(el('p','muted',data.subject));
      const statuses = {planned:'Запланирован',in_progress:'Идёт',completed:'Проведён',
        cancelled:'Отменён',canceled_student:'Отменён учеником',missed:'Пропущен'};
      if (data.status) content.append(el('span','badge',statuses[data.status] || 'Другой статус'));
      if (data.starts_at) content.append(detailLine('Начало',dateText(data.starts_at)),
        detailLine('Длительность',(data.duration || 60) + ' мин'));
      renderEntity(content,'schedule',data,item.id);
      if (data.can_edit) {
        if (data.status === 'planned') content.append(button('Перенести',() => lessonForm(lesson),'primary','clock'));
        content.append(button('Отменить урок',() => {
          const key = requestKey();
          confirmAction('Отменить урок?',async () => {
            await command('lesson.cancel',{id:lesson.id,expected_start:lesson.starts_at,confirmed:true,idempotency_key:key});
            sheetClose(); toast('Урок отменён'); render();
          });
        }));
      }
      if (data.url) content.append(button(data.status === 'in_progress' ? 'Войти в занятие' : 'Открыть занятие',
        () => openLink(data.url),'primary'));
    } catch (e) {
      if (content.isConnected && body.firstChild === content) content.replaceChildren(el('p','muted',messageFor(e)));
    }
  }
  async function showItem(item, section) {
    haptic();
    if (section === 'support') return supportDetail(item.id);
    if (section === 'children') { go(item.badge === 'financial_only' ? 'finance' : 'schedule',{},item.id); return; }
    if (section === 'schedule') return showLessonItem(item);
    if (['homework','review','progress'].includes(section)) { showWork(item); return; }
    const content = el('div','sheet-body');
    if (item.subtitle) content.append(el('p','muted',item.subtitle));
    if (item.badge) content.append(statusChip(item.badge));
    if (item.starts_at) content.append(detailLine('Начало',dateText(item.starts_at)), detailLine('Длительность',(item.duration || 60) + ' мин'));
    if (item.deadline) content.append(detailLine('Срок',dateText(item.deadline)));
    sheetOpen(item.title || names[section],content);
    if (section === 'tasks' && item.revision) {
      content.append(button('Изменить', () => taskForm(item), 'secondary'));
      const status = item.badge === 'completed' ? 'active' : 'completed';
      content.append(button(status === 'completed' ? 'Отметить выполненной' : 'Вернуть в работу', () => confirmAction(
        'Изменить статус задачи?', async () => {
          await command('task.update',{id:item.id,revision:item.revision,status,confirmed:true});
          sheetClose(); toast('Задача обновлена'); render();
        }), 'primary'));
    }
    if (section === 'notifications') {
      if (!item.read) content.append(button('Отметить прочитанным',async () => {
        try { await command('notification.read',{id:item.id}); sheetClose(); render(); } catch (e) { toast(messageFor(e)); }
      },'primary'));
      try {
        const detail = await api('workspace',{context,section:'notification_detail',id:item.id});
        if (!content.isConnected || !detail.target) return;
        const target = detail.target;
        content.append(button('Открыть связанный раздел',async () => {
          try {
            if (!item.read) await command('notification.read',{id:item.id});
            go(target.section,{},context === 'parent' ? target.child_id || null : child);
            if (target.assignment_id && target.submission_id) showWork(target);
            else if (target.item_id) showItem({id:target.item_id,title:names[target.section]},target.section);
          } catch (e) { toast(messageFor(e)); }
        },'pill','right'));
      } catch (e) { if (content.isConnected) toast(messageFor(e)); }
    }
    if (section === 'materials' && item.download) content.append(button('Скачать',() => downloadMaterial(item.id),'primary'));
    if (['students','finance','users','activity','problems','moderation'].includes(section)) {
      try {
        const operation = ['problems','moderation'].includes(section);
        const data = await api('workspace',{context,section:operation ? 'operation_detail' : 'entity_detail',
          kind:section,id:item.id});
        if (!content.isConnected) return;
        if (operation) renderOperation(content,section,item.id,data);
        else renderEntity(content,section,data,item.id);
        if (section === 'finance' && data.finance) {
          const f = data.finance;
          content.append(detailLine('Учтено за 30 дней',f.deducted_lessons + ' занятий'),
            detailLine('План на 30 дней',f.upcoming_lessons + ' занятий, ориентировочно ' + f.estimated_units + ' ед.'));
          for (const [kind,label] of [['lessons','История списаний'],['upcoming','Предстоящие списания'],
            ...(['student','parent'].includes(context) ? [['changes','Изменения баланса'],['subscriptions','История тарифов']] : [])]) {
            content.append(button(label,() => financeHistory(item,kind), 'pill','right'));
          }
        }
        if (section === 'students') {
          if (data.can_edit_notes) content.append(button('Изменить заметки',() => studentNotesForm(item,data),'pill'));
          else if (data.notes_version) {
            content.append(el('p','muted','Для редактирования длинных заметок откройте профиль на сайте.'));
            if (safeLink(data.notes_profile_url)) content.append(button('Открыть профиль на сайте',() => openLink(data.notes_profile_url),'pill'));
          }
          if (sections.includes('homework')) content.append(button('Домашние задания ученика',() => go('homework',{student_id:item.id}),'pill','homework'));
          if (sections.includes('schedule')) content.append(button('Расписание ученика',() => go('schedule',{student_id:item.id,period:'history'}),'pill','schedule'));
          if (sections.includes('family_comments')) content.append(button('Комментарий родителям',() => familyCommentForm(item),'pill'));
        }
      } catch (e) { content.append(el('p','muted',messageFor(e))); }
    }
    if (section === 'family_comments' && item.can_revoke) {
      const key = requestKey();
      content.append(button('Отозвать публикацию',() => confirmAction('Отозвать комментарий?',async () => {
        await command('family_comment.revoke',{id:item.id,confirmed:true,idempotency_key:key});
        sheetClose(); toast('Публикация отозвана'); render();
      }),'pill'));
    }
    if (item.url && section !== 'materials') content.append(button('Открыть',() => openLink(item.url),'primary'));
  }
  function renderEntity(content,section,data,id) {
    if (data.name) content.append(detailLine('Имя',data.name));
    if (data.balance != null) content.append(detailLine('Баланс занятий',data.balance));
    if (data.deducted_lessons != null) content.append(detailLine('Списано занятий',data.deducted_lessons));
    for (const c of data.courses || []) content.append(detailLine(c.label,c.is_unlimited ? 'Без ограничений' : c.lessons_remaining));
    if (data.lessons) {
      const labels = {completed:'Проведено',planned:'Запланировано',cancelled:'Отменено'};
      Object.entries(data.lessons).forEach(([k,v]) => content.append(detailLine(labels[k] || k,v)));
    }
    if (data.published_average != null) content.append(detailLine('Средний результат',data.published_average + '%'));
    if (data.progress) content.append(learningSummary(data.progress));
    if (data.xp != null) content.append(detailLine('Опыт',data.xp + ' XP'),detailLine('Уровень',data.level));
    if (data.achievements?.length) content.append(detailLine('Достижения',data.achievements.join(', ')));
    if (data.private_notes) content.append(detailLine('Заметки об ученике',
      data.private_notes.length > 4000 ? data.private_notes.slice(0,4000) + '…' : data.private_notes));
    if (data.strengths) content.append(detailLine('Сильные стороны',data.strengths));
    if (data.weaknesses) content.append(detailLine('Зоны роста',data.weaknesses));
    if (data.mastery) content.append(detailLine('Итог урока',data.mastery));
    if (data.covered?.length) content.append(detailLine('Пройденные темы',data.covered.join(', ')));
    if (data.roles) content.append(detailLine('Роли',data.roles.map(r => roles[r] || r).join(', ')));
    if (data.active != null) content.append(detailLine('Активен',data.active ? 'Да' : 'Нет'));
    if (data.action) content.append(detailLine('Действие',data.action),detailLine('Объект',data.entity + ' #' + data.entity_id));
    if (data.reason) content.append(detailLine('Причина',data.reason));
    for (const file of data.materials || []) content.append(button('Скачать: ' + file.name,
      () => downloadLessonFile(id,file),'pill','materials'));
  }
  async function financeHistory(item,kind,page=1,days=30) {
    const labels = {lessons:'История списаний',upcoming:'Предстоящие списания',changes:'Изменения баланса',subscriptions:'История тарифов'};
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…'));
    sheetOpen(labels[kind],content);
    try {
      const data = await api('workspace',{context,section:'finance_history',student_id:item.id,kind,page,days});
      if (!content.isConnected || body.firstChild !== content) return;
      content.replaceChildren(button('К балансу',() => showItem(item,'finance'),'pill','back'));
      const filters = el('div','pills');
      for (const [value,label] of [[7,'7 дней'],[30,'30 дней'],[90,'90 дней'],['all','Всё время']]) {
        const b = button(label,() => financeHistory(item,kind,1,value),'pill');
        b.setAttribute('aria-pressed',String(value === days)); filters.append(b);
      }
      content.append(filters);
      if (kind === 'upcoming') content.append(el('p','muted','Списание произойдёт после подтверждения занятия.'));
      if (kind === 'subscriptions') content.append(el('p','muted','Продление может обновлять запись тарифа. Запись не подтверждает оплату.'));
      if (kind === 'changes') content.append(el('p','muted','По уведомлениям об изменениях. История может быть неполной.'));
      if (!data.items.length) content.append(el('p','muted','За этот период записей нет.'));
      for (const entry of data.items) {
        const card = el('section','work-card'); card.append(el('strong','',entry.title));
        if (entry.date) card.append(detailLine(kind === 'subscriptions' ? 'Начало' : kind === 'changes' ? 'Дата изменения' : 'Дата занятия',dateText(entry.date)));
        if (entry.units != null) card.append(detailLine('Единиц',entry.units));
        if (entry.delta) card.append(detailLine('Изменение',entry.delta));
        if (entry.unlimited) card.append(el('p','muted','Без списания с безлимитного тарифа.'));
        if (entry.remaining != null) card.append(detailLine('Остаток',entry.remaining));
        if (entry.status) card.append(detailLine('Статус',entry.status));
        content.append(card);
      }
      const pages = el('div','toolbar');
      if (page > 1) pages.append(button('Предыдущая',() => financeHistory(item,kind,page-1,days),'pill'));
      if (data.has_more) pages.append(button('Следующая',() => financeHistory(item,kind,page+1,days),'pill'));
      content.append(pages);
    } catch (e) { if (content.isConnected) content.replaceChildren(el('p','muted',messageFor(e))); }
  }
  function renderOperation(content,section,id,data) {
    if (data.description) content.append(el('p','work-text',data.description));
    if (data.priority) content.append(detailLine('Приоритет',
      {low:'Низкий',normal:'Обычный',high:'Высокий',critical:'Критический'}[data.priority] || 'Обычный'));
    content.append(detailLine('Статус',statuses[data.status] || data.status));
    if (section === 'problems') {
      if (data.category) content.append(el('p','muted',data.category));
      appendReplies(content,data.replies || [],true);
      if (data.can_manage) content.append(button('Ответить пользователю',() => supportForm({id,admin:true}),'primary','support'));
    }
    if (!data.can_manage) return;
    const support = section === 'problems', choices = support ? data.transitions : ['new','ok','needs_fix','skip'];
    const labels = {new:'Новое',in_progress:'В работе',resolved:'Решено',ok:'Проверено',needs_fix:'Нужны исправления',skip:'Пропустить'};
    const [reasonWrap,reason] = field(support ? 'Причина изменения' : 'Комментарий','text',data.notes || '',support ? 300 : 4000);
    content.append(reasonWrap);
    for (const status of choices || []) {
      if (status === data.status) continue;
      content.append(button(labels[status] || status,() => {
        if (support && !reason.value.trim()) { toast('Укажите причину'); return; }
        const key = requestKey(), payload = {id,status,expected_status:data.status,confirmed:true,idempotency_key:key};
        if (support) payload.reason = reason.value; else payload.notes = reason.value;
        confirmAction('Изменить статус?',async () => {
          await command(support ? 'support.status' : 'moderation.review',payload);
          sheetClose(); toast('Статус сохранён'); render();
        });
      },'pill'));
    }
  }
  const supportCategories = {lesson:'Занятие',homework:'Домашнее задание',account:'Профиль и доступ',
    technical:'Техническая проблема',general:'Общий вопрос',other:'Другое'};
  function appendReplies(content,replies,admin=false) {
    if (!replies.length) return;
    content.append(el('h3','','Обсуждение'));
    for (const reply of replies) {
      const card = el('div','reply-card');
      card.append(el('strong','',reply.from_support ? 'Поддержка' : admin ? 'Автор обращения' : 'Вы'),
        el('small','muted',dateText(reply.created_at)),el('p','work-text',reply.body));
      content.append(card);
    }
  }
  async function supportDetail(id,confirmed=false) {
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…'));
    sheetOpen('Обращение №' + id,content);
    try {
      const data = await api('workspace',{context,section:'support_detail',id});
      if (!content.isConnected || body.firstChild !== content) return;
      content.replaceChildren();
      if (confirmed) content.append(el('p','success-note','Обращение отправлено. Поддержка увидит его в очереди.'));
      content.append(statusChip(data.status),el('p','muted',[data.category,dateText(data.created_at)].filter(Boolean).join(' · ')),
        el('p','work-text',data.description));
      appendReplies(content,data.replies || []);
      content.append(button('Продолжить обсуждение',() => supportForm({id}),'primary','support'));
    } catch (e) { content.replaceChildren(el('p','muted',messageFor(e)),button('Повторить',() => supportDetail(id),'pill')); }
  }
  function supportForm({id=null,admin=false}={}) {
    const form = el('form','sheet-body support-form'), key = requestKey();
    let category = 'general';
    if (!id) {
      form.append(el('p','muted','Выберите тему, чтобы мы направили вопрос нужному специалисту.'));
      const options = el('div','category-options'); options.setAttribute('role','group'); options.setAttribute('aria-label','Категория');
      for (const [value,label] of Object.entries(supportCategories)) {
        const option = button(label,() => {
          category = value;
          for (const b of options.children) b.setAttribute('aria-pressed',String(b === option));
        },'pill');
        option.setAttribute('aria-pressed',String(value === category)); options.append(option);
      }
      form.append(options);
    }
    const label = el('label','field'), input = el('textarea');
    input.rows = 6; input.minLength = 10; input.maxLength = 5000; input.required = true;
    input.placeholder = admin ? 'Ответ, который увидит автор обращения' : 'Что произошло и как можно повторить проблему?';
    label.append(el('span','',admin ? 'Ответ пользователю' : 'Описание'),input);
    const send = el('button','primary',admin ? 'Отправить ответ' : 'Отправить'); send.type = 'submit';
    form.append(label,el('p','muted','Не указывайте пароли и токены.'),send);
    const guard = {
      pending:() => !!input.value.trim(), flush:() => Promise.resolve(),
      close:() => {
        if (!input.value.trim()) { closeSheetNow(); return; }
        form.hidden = true;
        const warning = el('div','sheet-body');
        warning.append(el('p','','Черновик ещё не отправлен.'),
          button('Продолжить редактирование',() => { warning.remove(); form.hidden = false; input.focus(); },'primary'),
          button('Удалить черновик',closeSheetNow,'pill'));
        body.append(warning);
      }
    };
    form.addEventListener('submit',async e => {
      e.preventDefault(); if (!form.reportValidity() || send.disabled) return;
      send.disabled = true;
      try {
        const action = admin ? 'support.reply' : id ? 'support.followup' : 'support.create';
        const result = await command(action,{...(id ? {id} : {category}),text:input.value,confirmed:true,idempotency_key:key});
        workDraftGuard = null; sheetClose(); toast(admin ? 'Ответ отправлен' : 'Сообщение отправлено');
        if (admin) { render(); showItem({id,title:'Обращение №' + id},'problems'); }
        else { if (current.section === 'support') render(); supportDetail(result.id,!id); }
      } catch (e) { toast(messageFor(e)); send.disabled = false; }
    });
    sheetOpen(admin ? 'Ответ пользователю' : id ? 'Продолжить обсуждение' : 'Новое обращение',form);
    workDraftGuard = guard;
  }
  async function command(action,data) { return api('workspace/command',{context,action,data}); }
  async function showWork(item) {
    const assignmentId = item.assignment_id || item.id, content = el('div','sheet-body');
    content.append(el('p','muted','Загрузка…')); sheetOpen(item.title || 'Работа',content);
    try {
      const work = await api('workspace',{context,section:'work_detail',assignment_id:assignmentId,
        submission_id:item.submission_id,student_id:item.student_id});
      if (!sheet.open || body.firstChild !== content) return;
      renderWork(work,content);
    } catch (e) { content.replaceChildren(el('p','muted',messageFor(e))); }
  }
  async function showTask(id) {
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…'));
    sheetOpen('Личная задача',content);
    try {
      const task = await api('workspace',{context,section:'task_detail',id});
      if (sheet.open && body.firstChild === content) showItem(task,'tasks');
    } catch (e) { content.replaceChildren(el('p','muted',messageFor(e))); }
  }
  async function showMaterial(id) {
    const content = el('div','sheet-body'); content.append(el('p','muted','Загрузка…'));
    sheetOpen('Материал',content);
    try {
      const material = await api('workspace',{context,section:'material_detail',id});
      if (sheet.open && body.firstChild === content) showItem(material,'materials');
    } catch (e) { content.replaceChildren(el('p','muted',messageFor(e))); }
  }
  function renderWork(work,content) {
    content.replaceChildren();
    content.append(el('span','badge',work.status));
    if (work.description) content.append(el('p','work-text',work.description));
    if (work.deadline) content.append(detailLine('Срок',dateText(work.deadline)));
    if (work.can_edit_deadline) content.append(button('Изменить срок',() => deadlineForm(work,workContext),'pill'));
    if (work.percentage != null) content.append(detailLine('Результат',work.percentage + '%'));
    if (work.feedback) content.append(detailLine('Комментарий',work.feedback));
    const workContext = context;
    const state = {version:work.version,dirty:{},inflight:null,timer:null,
      values:new Map((work.tasks || []).map(t => [String(t.id),t.value ?? '']))};
    const readCurrent = () => api('workspace',{context:workContext,section:'work_detail',
      assignment_id:work.assignment_id,submission_id:work.id});
    const matchesValues = (current, overrides={}) => current.status === work.status &&
      current.tasks?.length === state.values.size && current.tasks.every(t =>
        (t.value ?? '') === (Object.prototype.hasOwnProperty.call(overrides,t.id) ? overrides[t.id] : state.values.get(String(t.id))));
    const transition = async (action, data, accepted) => {
      try { return await api('workspace/command',{context:workContext,action,data}); }
      catch (error) {
        if (!['network_error','conflict'].includes(error.message)) throw error;
        let current; try { current = await readCurrent(); } catch (_) { throw error; }
        if (!accepted(current.status)) throw error;
        return current;
      }
    };
    const saveDraft = async () => {
      clearTimeout(state.timer);
      if (state.inflight) { await state.inflight; return saveDraft(); }
      if (!Object.keys(state.dirty).length) return;
      const snapshot = {...state.dirty};
      state.inflight = (async () => {
        try {
          return await api('workspace/command',{context:workContext,action:'work.save',
            data:{id:work.id,version:state.version,answers:snapshot}});
        } catch (error) {
          if (!['network_error','conflict'].includes(error.message)) throw error;
          let current; try { current = await readCurrent(); } catch (_) { throw error; }
          if (!matchesValues(current,snapshot)) throw error;
          return current;
        }
      })();
      try {
        const result = await state.inflight; state.version = result.version;
        for (const [k,v] of Object.entries(snapshot)) {
          state.values.set(k,v);
          if (state.dirty[k] === v) delete state.dirty[k];
        }
      } finally { state.inflight = null; }
    };
    const changed = (id,value) => {
      state.dirty[id] = value; clearTimeout(state.timer);
      state.timer = setTimeout(() => saveDraft().catch(e => toast(messageFor(e))),900);
    };
    if ((work.tasks || []).some(t => t.editable)) {
      let closing = false, resolving = false;
      const compareDraft = async () => {
        let current;
        try { current = await readCurrent(); } catch (error) { toast(messageFor(error)); return; }
        const snapshot = {...state.dirty}, entries = Object.entries(snapshot);
        const tasks = new Map((current.tasks || []).map(t => [String(t.id),t]));
        const panel = el('div','sheet-body');
        panel.append(el('p','muted','Сравните изменённые ответы. Остальные сохранённые ответы останутся без изменений.'));
        for (const [id,value] of entries) {
          const task = tasks.get(id), index = (work.tasks || []).findIndex(t => String(t.id) === id);
          const detail = el('details','work-card'); detail.open = entries.length === 1;
          detail.append(el('summary','','Задание ' + (index + 1)),el('p','muted','Сейчас сохранено'),
            el('p','work-text',task?.value || 'Пустой ответ'),el('p','muted','Ваш вариант'),el('p','work-text',value || 'Пустой ответ'));
          panel.append(detail);
        }
        const editable = entries.length > 0 && current.status === work.status && entries.every(([id]) => tasks.get(id)?.editable);
        if (editable) {
          const apply = button('Заменить эти ответы моими',async () => {
            apply.disabled = true; resolving = true;
            try {
              try { await api('workspace/command',{context:workContext,action:'work.save',
                data:{id:work.id,version:current.version,answers:snapshot}}); }
              catch (error) {
                if (error.message !== 'network_error') throw error;
                const latest = await readCurrent();
                if (!entries.every(([id,value]) => latest.tasks?.some(t => String(t.id) === id && (t.value ?? '') === value))) throw error;
              }
              clearTimeout(state.timer); state.dirty = {}; workDraftGuard = null;
              await showWork({title:work.title,assignment_id:work.assignment_id,submission_id:work.id});
              toast('Черновик сохранён');
            } catch (error) {
              toast(messageFor(error));
              apply.disabled = false;
              if (error.message === 'conflict') await compareDraft();
            } finally { resolving = false; }
          },'primary');
          panel.append(el('p','muted','Это заменит показанные сохранённые ответы.'),apply);
        } else panel.append(el('p','muted','Работа больше недоступна для изменения.'));
        panel.append(button('Вернуться к ответам', () => sheetOpen(work.title || 'Работа',content),'pill'));
        sheetOpen('Сравнение ответов',panel);
      };
      const guard = {
        pending: () => !!state.inflight || Object.keys(state.dirty).length > 0,
        flush: saveDraft,
        close: async () => {
          if (closing || resolving) return;
          closing = true; content.inert = true;
          try {
            await saveDraft();
            if (workDraftGuard === guard) closeSheetNow();
          } catch (error) {
            if (workDraftGuard !== guard) return;
            const panel = el('div','sheet-body');
            panel.append(el('p','muted','Ответы не сохранены. Повторите попытку или вернитесь к ответам.'));
            panel.append(el('p','muted',messageFor(error)));
            panel.append(error.message === 'conflict' ? button('Сравнить ответы',compareDraft,'primary') :
              button('Повторить сохранение', () => guard.close(),'primary'),
              button('Вернуться к ответам', () => sheetOpen(work.title || 'Работа',content),'pill'),
              button('Закрыть без сохранения', () => { clearTimeout(state.timer); closeSheetNow(); },'pill'));
            sheetOpen('Черновик не сохранён',panel);
          } finally { closing = false; content.inert = false; }
        }
      };
      workDraftGuard = guard;
    }
    if (work.can_start) content.append(button('Начать работу',() => confirmAction('Начать работу?',async () => {
      await transition('work.start',{id:work.id,version:state.version},status => status === 'IN_PROGRESS');
      showWork({assignment_id:work.assignment_id,submission_id:work.id});
    }),'primary'));
    const grades = [];
    for (const [index,task] of (work.tasks || []).entries()) {
      const card = el('section','work-card'); card.append(el('h3','','Задание ' + (index + 1)),el('p','work-text',task.text));
      for (const file of task.attachments || []) card.append(button(file.name,
        () => downloadTaskFile(work.id,task.id,file),'pill','materials'));
      if (task.editable) {
        if (['short_answer','long_answer'].includes(task.type)) {
          const label = el('label','field'), input = task.type === 'long_answer' ? el('textarea') : el('input');
          input.value = task.value || ''; input.maxLength = 100000;
          label.append(el('span','','Ответ'),input); card.append(label);
          input.addEventListener('input',() => changed(task.id,input.value));
        } else if (['single_choice','multiple_choice','matching'].includes(task.type)) {
          const options = el('div','work-options'); let selected;
          try { selected = JSON.parse(task.value || (task.type === 'multiple_choice' ? '[]' : '{}')); } catch (_) { selected = {}; }
          if (task.type === 'single_choice') selected = task.value || '';
          if (task.type === 'multiple_choice' && !Array.isArray(selected)) selected = [];
          if (task.type === 'matching' && (Array.isArray(selected) || typeof selected !== 'object' || !selected)) selected = {};
          const draw = () => {
            options.replaceChildren();
            if (task.type === 'matching') {
              for (const pair of task.pairs || []) {
                const group = el('div','field'); group.append(el('span','',pair.left));
                for (const opt of task.options || []) {
                  const b = button(opt.label,() => { selected[pair.key] = opt.value; changed(task.id,JSON.stringify(selected)); draw(); },'pill');
                  b.setAttribute('aria-pressed',String(selected[pair.key] === opt.value)); group.append(b);
                }
                options.append(group);
              }
            } else for (const opt of task.options || []) {
              const active = task.type === 'single_choice' ? selected === opt.value : selected.includes(opt.value);
              const b = button(opt.label,() => {
                if (task.type === 'single_choice') selected = opt.value;
                else selected = active ? selected.filter(v => v !== opt.value) : [...selected,opt.value];
                changed(task.id,task.type === 'single_choice' ? selected : JSON.stringify(selected)); draw();
              },'pill'); b.setAttribute('aria-pressed',String(active)); options.append(b);
            }
          }; draw(); card.append(options);
        } else card.append(el('p','muted','Откройте рабочее пространство платформы для этого задания.'));
        const fileLabel = el('label','field'), input = el('input'); input.type = 'file';
        input.accept = '.pdf,.png,.jpg,.jpeg,.docx,.xlsx,.txt,.csv,.json,.py,.tsv,.dat,.in,.out';
        fileLabel.append(el('span','','Прикрепить файл до 10 МБ'),input); card.append(fileLabel);
        input.addEventListener('change',async () => {
          if (!input.files[0]) return;
          input.disabled = true;
          try {
            await saveDraft(); const form = new FormData(); form.append('file',input.files[0]);
            form.append('task_id',String(task.id)); form.append('context',context);
            const {data:result} = await transfer('workspace/work/' + work.id + '/upload',{
              method:'POST',headers:{Authorization:'Bearer ' + token},body:form},'json');
            const current = await readCurrent();
            if (!matchesValues(current)) throw new Error('conflict');
            state.version = current.version; addFile(result.file); toast('Файл прикреплён');
          } catch (e) { toast(messageFor(e)); } finally { input.value = ''; input.disabled = false; }
        });
      } else if (task.value) card.append(detailLine('Ответ',task.value));
      const addFile = file => card.append(button(file.name,() => downloadWorkFile(work.id,file),'pill','materials'));
      for (const file of task.files || []) addFile(file);
      if (task.score != null) card.append(detailLine('Балл',task.score + ' / ' + task.max_score));
      if (task.comment) card.append(detailLine('Комментарий',task.comment));
      if (work.can_review) {
        const [scoreWrap,score] = field('Балл из ' + task.max_score,'number',task.score == null ? '' : String(task.score));
        score.min = 0; score.max = task.max_score; score.step = 1;
        const [commentWrap,comment] = field('Комментарий','text',task.comment || '',4000);
        const label = el('label','check-field'), ret = el('input'); ret.type = 'checkbox';
        label.append(ret,document.createTextNode('Вернуть это задание')); card.append(scoreWrap,commentWrap,label);
        grades.push({id:task.id,score,comment,ret});
      }
      content.append(card);
    }
    if (work.requires_workspace && context === 'student') content.append(el('p','muted','Для сдачи откройте рабочее пространство платформы.'));
    if (work.can_submit) {
      content.append(button('Сохранить черновик',async () => {
        try { await saveDraft(); toast('Черновик сохранён'); } catch (e) { toast(messageFor(e)); }
      },'pill'));
      content.append(button('Сдать работу',() => confirmAction('Сдать работу?',async () => {
        await saveDraft(); await transition('work.submit',{id:work.id,version:state.version,confirmed:true},
          status => ['SUBMITTED','IN_REVIEW','NEEDS_MANUAL_REVIEW','GRADED','CHECKED','COMPLETED'].includes(status));
        sheetClose(); toast('Работа отправлена'); render();
      }),'primary'));
    }
    if (work.can_review) {
      const [feedbackWrap,feedback] = field('Общий комментарий','text',work.feedback || '',4000); content.append(feedbackWrap);
      const key = requestKey();
      for (const [mode,label] of [['partial','Сохранить проверку'],['publish','Опубликовать результат'],['return','Вернуть на доработку']]) {
        content.append(button(label,() => confirmAction(label + '?',async () => {
          if (grades.some(g => g.score.value !== '' && !g.score.checkValidity())) throw new Error('Проверьте баллы');
          if (grades.some(g => g.comment.value && g.score.value === '')) throw new Error('Укажите балл для комментария');
          const scores = grades.filter(g => g.score.value !== '').map(g => ({assignment_task_id:g.id,score:Number(g.score.value),comment:g.comment.value}));
          const ids = grades.filter(g => g.ret.checked).map(g => g.id);
          await command('work.review',{id:work.id,version:state.version,mode,scores,feedback:feedback.value,
            return_task_ids:ids,confirmed:true,idempotency_key:key});
          sheetClose(); toast('Проверка сохранена'); render();
        }),mode === 'publish' ? 'primary' : 'pill'));
      }
    }
    if (work.web_url) content.append(button('Рабочее пространство платформы',() => openLink(work.web_url),'pill'));
  }
  async function downloadWorkFile(id,file) {
    try {
      const {data:blob} = await transfer('workspace/work/' + id + '/file',{method:'POST',headers:{
        Authorization:'Bearer ' + token,'Content-Type':'application/json'},body:JSON.stringify({context,filename:file.filename})});
      const url = URL.createObjectURL(blob), a = el('a'); a.href = url; a.download = file.name; a.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (e) { toast(messageFor(e)); }
  }
  async function downloadLessonFile(id,file) {
    try {
      const {data:blob} = await transfer('workspace/lesson/' + id + '/file',{method:'POST',headers:{
        Authorization:'Bearer ' + token,'Content-Type':'application/json'},body:JSON.stringify({context,id:file.id})});
      const url = URL.createObjectURL(blob), a = el('a'); a.href = url; a.download = file.name; a.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (e) { toast(messageFor(e)); }
  }
  async function downloadTaskFile(id,taskId,file) {
    try {
      const {data:blob} = await transfer('workspace/work/' + id + '/task-file',{method:'POST',headers:{
        Authorization:'Bearer ' + token,'Content-Type':'application/json'},
        body:JSON.stringify({context,task_id:taskId,index:file.index})});
      const url = URL.createObjectURL(blob), a = el('a'); a.href = url; a.download = file.name; a.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (e) { toast(messageFor(e)); }
  }
  function requestKey() {
    return crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,'0')).join('');
  }
  function studentNotesForm(student,data) {
    const form = el('form','sheet-body'), label = el('label','field'), input = el('textarea'), key = requestKey();
    input.value = data.private_notes || ''; input.maxLength = 20000; input.rows = 8;
    label.append(el('span','','Заметки об ученике'),input);
    const save = el('button','primary','Сохранить заметки'); save.type = 'submit';
    form.append(el('p','muted',student.title),label,save);
    form.addEventListener('submit',async e => {
      e.preventDefault(); save.disabled = true;
      try {
        await command('student.notes.update',{student_id:student.id,text:input.value,
          version:data.notes_version,confirmed:true,idempotency_key:key});
        sheetClose(); toast('Заметки сохранены'); render();
      } catch (err) { toast(messageFor(err)); save.disabled = false; }
    });
    sheetOpen('Заметки об ученике',form);
  }
  function familyCommentForm(student) {
    const form = el('form','sheet-body'), label = el('label','field'), body = el('textarea');
    body.required = true; body.maxLength = 2000; body.rows = 5;
    label.append(el('span','','Текст для родителей с полным доступом'),body);
    const submit = el('button','primary','Опубликовать для семьи'); submit.type = 'submit';
    const key = requestKey(); form.append(el('p','muted',student.title),label,submit);
    form.addEventListener('submit',async e => {
      e.preventDefault(); submit.disabled = true;
      try {
        await command('family_comment.publish',{student_id:student.id,body:body.value,confirmed:true,idempotency_key:key});
        sheetClose(); toast('Комментарий опубликован'); go('family_comments');
      } catch (err) { toast(messageFor(err)); submit.disabled = false; }
    });
    sheetOpen('Комментарий родителям',form);
  }
  function field(label, type, value='', maxLength) {
    const wrap = el('label','field'), input = el('input'); input.type = type; input.value = value || '';
    if (maxLength) input.maxLength = maxLength;
    wrap.append(el('span','',label),input); return [wrap,input];
  }
  function deadlineForm(work,workContext) {
    const form = el('form','sheet-body'), key = requestKey(), zone = home?.timezone || 'Europe/Moscow';
    const initial = wallParts(work.deadline);
    const [dayWrap,day] = field('Новый срок · ' + zone,'date',initial.date);
    const [timeWrap,time] = field('Время','time',initial.time);
    day.required = time.required = true;
    const folds = el('fieldset','field'); folds.hidden = true;
    folds.append(el('legend','','Это время встречается дважды. Выберите вхождение.'));
    for (const [value,name] of [['0','Первое'],['1','Второе']]) {
      const option = el('label','check-field'), radio = el('input');
      radio.type = 'radio'; radio.name = 'deadline-work-fold'; radio.value = value;
      option.append(radio,document.createTextNode(name)); folds.append(option);
    }
    const resetFold = () => { folds.hidden = true; folds.querySelectorAll('input').forEach(r => r.checked = false); };
    day.addEventListener('change',resetFold); time.addEventListener('change',resetFold);
    const save = el('button','primary','Подготовить изменение'); save.type = 'submit';
    form.append(el('p','muted','Срок изменится для всех получателей работы.'),dayWrap,timeWrap,folds,save);
    form.addEventListener('submit',e => {
      e.preventDefault();
      if (day.value === initial.date && time.value === initial.time) { toast('Срок не изменён'); return; }
      const fold = folds.querySelector('input:checked')?.value;
      try {
        const first = BooTimezone.localToUtcIso(day.value,time.value,zone,0);
        const last = BooTimezone.localToUtcIso(day.value,time.value,zone,1);
        if (first !== last && fold == null) { folds.hidden = false; toast('Выберите вхождение времени'); return; }
      } catch (err) { toast(err.message || 'Проверьте время'); return; }
      const data = {id:work.assignment_id,expected_deadline:work.deadline,date:day.value,time:time.value,
        fold,confirmed:true,idempotency_key:key};
      confirmAction('Изменить срок для всех получателей?',async () => {
        try { await api('workspace/command',{context:workContext,action:'work.deadline.update',data}); }
        catch (err) { sheetOpen('Изменение срока',form); throw err; }
        sheetClose(); toast('Срок изменён'); render();
      });
    });
    sheetOpen('Изменение срока',form);
  }
  function assignmentForm() {
    const form = el('form','sheet-body'), key = requestKey(), students = new Map(), tasks = new Map();
    const [titleWrap,title] = field('Название работы','text','',200);
    const descriptionWrap = el('label','field'), description = el('textarea');
    description.maxLength = 10000;
    descriptionWrap.append(el('span','','Описание'),description);
    const [dateWrap,day] = field('Срок · ' + (home?.timezone || 'Europe/Moscow'),'date',wallParts(Date.now()+86400000).date);
    const [timeWrap,time] = field('Время','time','23:59');
    const folds = el('fieldset','field'); folds.hidden = true;
    folds.append(el('legend','','Это время встречается дважды. Выберите вхождение.'));
    for (const [value,name] of [['0','Первое'],['1','Второе']]) {
      const option = el('label','check-field'), radio = el('input');
      radio.type = 'radio'; radio.name = 'assignment-fold'; radio.value = value;
      option.append(radio,document.createTextNode(name)); folds.append(option);
    }
    const resetFold = () => { folds.hidden = true; folds.querySelectorAll('input').forEach(r => r.checked = false); };
    day.addEventListener('change',resetFold); time.addEventListener('change',resetFold);
    title.required = day.required = time.required = true;
    const hard = el('label','check-field'), hardInput = el('input'); hardInput.type = 'checkbox';
    hard.append(hardInput,document.createTextNode('Закрыть сдачу после срока'));
    const selected = el('div','picker-results');
    const draw = () => {
      selected.replaceChildren(el('strong','','Получатели'));
      students.forEach(s => selected.append(button(s.title + ' ×',() => { students.delete(s.id); draw(); },'pill')));
      selected.append(el('strong','','Задания'));
      tasks.forEach(t => {
        const line = el('div','field'), score = el('input'); score.type = 'number'; score.min = 1; score.max = 100;
        score.value = t.score; score.addEventListener('input',() => t.score = Number(score.value));
        line.append(el('span','',t.title),score,button('Удалить',() => { tasks.delete(t.id); draw(); },'pill'));
        selected.append(line);
      });
    };
    const pick = (label,section,mode,onPick) => {
      const box = el('div','field'), search = el('input'), results = el('div','picker-results');
      search.type = 'search'; search.placeholder = label; search.setAttribute('aria-label',label);
      box.append(el('span','',label),search,results);
      let timer, seq = 0;
      const load = async (page=1) => {
        const version = ++seq;
        try {
          const r = await api('workspace',{context,section,mode,search:search.value,page});
          if (version !== seq) return;
          results.replaceChildren();
          for (const item of r.items || []) results.append(button(item.title,async () => {
            try { await onPick(item); draw(); } catch (e) { toast(messageFor(e)); }
          },'pill'));
          if (!r.items?.length) results.append(el('small','muted','Ничего не найдено.'));
          if (r.has_more) results.append(button('Ещё',() => load(page+1),'pill'));
          if (page > 1) results.append(button('Назад',() => load(page-1),'pill'));
        } catch (e) { if (version === seq) results.replaceChildren(el('small','muted',messageFor(e))); }
      };
      search.addEventListener('input',() => { clearTimeout(timer); timer = setTimeout(() => load(),250); });
      load(); return box;
    };
    const addTask = t => { if (tasks.size < 100 && !tasks.has(t.id)) tasks.set(t.id,{...t,score:1}); };
    form.append(titleWrap,descriptionWrap,dateWrap,timeWrap,folds,hard,
      pick('Найти ученика','students',undefined,s => { if (students.size < 50) students.set(s.id,s); }),
      pick('Найти задачу в банке','homework','bank',addTask),
      pick('Выбрать шаблон','homework','templates',async t => {
        const r = await api('workspace',{context,section:'homework',mode:'template',template_id:t.id});
        for (const task of r.items || []) addTask(task);
      }),selected);
    const submit = el('button','primary','Подготовить назначение'); submit.type = 'submit'; form.append(submit); draw();
    form.addEventListener('submit',e => {
      e.preventDefault();
      if (!students.size || !tasks.size || [...tasks.values()].some(t => !Number.isInteger(t.score) || t.score < 1 || t.score > 100)) {
        toast('Выберите учеников и задания, проверьте баллы.'); return;
      }
      let fold = folds.querySelector('input:checked')?.value;
      try {
        const first = BooTimezone.localToUtcIso(day.value,time.value,home?.timezone || 'Europe/Moscow',0);
        const last = BooTimezone.localToUtcIso(day.value,time.value,home?.timezone || 'Europe/Moscow',1);
        if (first !== last && fold == null) { folds.hidden = false; toast('Выберите вхождение времени'); return; }
      } catch (e) { toast(e.message || 'Проверьте время'); return; }
      const payload = {title:title.value,description:description.value,date:day.value,time:time.value,fold,hard_deadline:hardInput.checked,
        student_ids:[...students.keys()],tasks:[...tasks.values()].map(t => ({id:t.id,max_score:t.score})),
        confirmed:true,idempotency_key:key};
      confirmAction('Назначить работу ' + students.size + ' ученикам?',async () => {
        try { await command('work.create',payload); }
        catch (e) { sheetOpen('Новая домашняя работа',form); throw e; }
        sheetClose(); toast('Работа назначена'); render();
      });
    });
    sheetOpen('Новая домашняя работа',form);
  }
  function wallParts(instant) {
    const parts = BooTimezone.getPartsInTz(new Date(instant), home?.timezone || 'Europe/Moscow');
    return {date:parts.date, time:parts.time};
  }
  function lessonForm(item=null, preset={}) {
    const form = el('form','sheet-body'), key = requestKey(), zone = home?.timezone || 'Europe/Moscow';
    const initial = item ? wallParts(item.starts_at) : wallParts(Date.now() + 3600000);
    const [dayWrap,day] = field('Дата · ' + zone,'date',preset.date || initial.date);
    const [timeWrap,time] = field('Время','time',preset.time || initial.time);
    day.required = time.required = true;
    let studentId = null, direction = null, duration = null, topic = null, recurring = null, end = null;
    if (!item) {
      const chooser = el('div','field'), search = el('input'), results = el('div','picker-results');
      const directionPicker = el('div','field'), directionOptions = el('div','picker-results');
      directionPicker.append(el('span','','Направление'),directionOptions); directionPicker.hidden = true;
      search.type = 'search'; search.placeholder = 'Найти ученика'; search.setAttribute('aria-label','Найти ученика');
      chooser.append(el('span','','Ученик'),search,results); form.append(chooser);
      const selectStudent = async student => {
        studentId = student.id; direction = null; search.value = student.title; results.replaceChildren();
        directionPicker.hidden = false; directionOptions.replaceChildren(el('small','muted','Загрузка…'));
        try {
          const r = await api('workspace',{context,section:'schedule',mode:'directions',student_id:student.id});
          if (studentId !== student.id) return;
          directionOptions.replaceChildren();
          for (const opt of r.directions || []) {
            const b = button(opt.label,() => {
              direction = opt.key;
              directionOptions.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed',String(x === b)));
            },'pill');
            b.setAttribute('aria-pressed','false'); directionOptions.append(b);
            if (r.directions.length === 1) b.click();
          }
          if (!r.directions?.length) directionOptions.append(el('small','muted','Нет доступных направлений.'));
        } catch (e) { directionOptions.replaceChildren(el('small','muted',messageFor(e))); }
      };
      let timer, seq = 0;
      const find = async () => {
        const version = ++seq;
        try {
          const r = await api('workspace',{context,section:'students',search:search.value});
          if (version !== seq) return;
          results.replaceChildren();
          for (const student of r.items || []) results.append(button(student.title,() => selectStudent(student),'pill'));
          if (r.has_more) results.append(el('small','muted','Уточните поиск.'));
          if (!r.items?.length) results.append(el('small','muted','Ученики не найдены.'));
        } catch (e) { results.replaceChildren(el('small','muted',messageFor(e))); }
      };
      search.addEventListener('input',() => { studentId = direction = null; directionPicker.hidden = true; clearTimeout(timer); timer = setTimeout(find,250); });
      find();
      const [topicWrap,t] = field('Тема урока','text','',200); topic = t; topic.required = true;
      const [durationWrap,d] = field('Длительность, минут','number','60'); duration = d;
      duration.min = 15; duration.max = 360; duration.required = true;
      const recurWrap = el('label','check-field'); recurring = el('input'); recurring.type = 'checkbox';
      recurWrap.append(recurring,document.createTextNode('Повторять еженедельно'));
      const [endWrap,e] = field('Последняя дата серии (необязательно)','date'); end = e; endWrap.hidden = true;
      recurring.addEventListener('change',() => { endWrap.hidden = !recurring.checked; });
      form.append(directionPicker,topicWrap,durationWrap,recurWrap,endWrap);
    }
    const save = el('button','primary',item ? 'Перенести урок' : 'Запланировать урок'); save.type = 'submit';
    form.append(dayWrap,timeWrap,save);
    form.addEventListener('submit',e => {
      e.preventDefault();
      if (!item && !studentId) { toast('Выберите ученика из списка'); return; }
      if (!item && !direction) { toast('Выберите направление'); return; }
      const payload = {local_date:day.value,local_time:time.value,confirmed:true,idempotency_key:key};
      if (item) Object.assign(payload,{id:item.id,expected_start:item.starts_at});
      else Object.assign(payload,{student_id:studentId,course_key:direction,topic:topic.value,duration:Number(duration.value),
        recurring:recurring.checked,end_date:recurring.checked ? end.value : null});
      confirmAction(item ? 'Подтвердить перенос?' : 'Подтвердить создание?',async () => {
        const result = await command(item ? 'lesson.reschedule' : 'lesson.create',payload);
        const message = result.created_count != null ? `Серия создана · уроков: ${result.created_count} · пропущено: ${(result.skipped || []).length}` :
          item ? 'Урок перенесён' : 'Урок запланирован';
        sheetClose(); toast(message); render();
      });
    });
    sheetOpen(item ? 'Перенос урока' : 'Новый урок',form);
  }
  function freeSlots() {
    const form = el('form','sheet-body'), zone = home?.timezone || 'Europe/Moscow';
    const [dayWrap,day] = field('Дата · ' + zone,'date',wallParts(Date.now()).date);
    const [durationWrap,duration] = field('Длительность, минут','number','60');
    day.required = duration.required = true; duration.min = 15; duration.max = 360;
    const submit = el('button','primary','Найти окна'), results = el('div','picker-results'); submit.type = 'submit';
    form.append(dayWrap,durationWrap,submit,results);
    form.addEventListener('submit',async e => {
      e.preventDefault(); submit.disabled = true;
      try {
        const r = await api('workspace',{context,section:'schedule',mode:'availability',date:day.value,duration:Number(duration.value)});
        results.replaceChildren();
        for (const time of r.slots || []) results.append(button(time,() => lessonForm(null,{date:day.value,time}),'pill'));
        if (!r.slots?.length) results.append(el('p','muted','Свободных окон нет.'));
      } catch (err) { results.replaceChildren(el('p','muted',messageFor(err))); }
      finally { submit.disabled = false; }
    });
    sheetOpen('Свободные окна',form);
  }
  function confirmAction(title, fn) {
    const c = el('div','sheet-body'); c.append(el('p','','Подтвердите действие.'));
    const yes = button('Подтвердить',async () => {
      yes.disabled = true; try { await fn(); } catch (e) { toast(messageFor(e)); yes.disabled = false; }
    },'primary'); c.append(yes,button('Отмена',sheetClose)); sheetOpen(title,c);
  }
  function newTask() { taskForm(); }
  function taskForm(item=null) {
    const zone = home?.timezone || 'Europe/Moscow';
    const form = el('form','sheet-body'), label = el('label','field'), title = el('input');
    title.required = true; title.maxLength = 200; title.placeholder = 'Например, подготовить урок';
    title.value = item?.title || '';
    label.append(el('span','','Название'),title);
    const descLabel = el('label','field'), desc = el('textarea'); desc.maxLength = 10000;
    desc.value = item?.subtitle || '';
    descLabel.append(el('span','','Описание'),desc);
    const [dayLabel,day] = field('Дата', 'date', item?.planned_on);
    const initial = item?.deadline ? wallParts(item.deadline) : {date:'',time:''};
    const [deadlineLabel,deadline] = field('Срок · ' + zone, 'date', initial.date);
    const [timeLabel,time] = field('Время срока', 'time', initial.time);
    const folds = el('fieldset','field'); folds.hidden = true;
    folds.append(el('legend','','Это время встречается дважды. Выберите вхождение.'));
    for (const [value,name] of [['0','Первое'],['1','Второе']]) {
      const option = el('label','check-field'), radio = el('input');
      radio.type = 'radio'; radio.name = 'deadline-fold'; radio.value = value;
      option.append(radio,document.createTextNode(name)); folds.append(option);
    }
    const resetFold = () => { folds.hidden = true; folds.querySelectorAll('input').forEach(r => r.checked = false); };
    deadline.addEventListener('change',resetFold); time.addEventListener('change',resetFold);
    const save = el('button','primary',item ? 'Сохранить' : 'Создать задачу'); save.type = 'submit';
    const key = requestKey();
    form.append(label,descLabel,dayLabel,deadlineLabel,timeLabel,folds,save);
    form.addEventListener('submit',async e => {
      e.preventDefault();
      if (!!deadline.value !== !!time.value) { toast('Укажите дату и время срока'); return; }
      let stamp = null;
      if (deadline.value) {
        try {
          const first = BooTimezone.localToUtcIso(deadline.value,time.value,zone,0);
          const last = BooTimezone.localToUtcIso(deadline.value,time.value,zone,1);
          const choice = folds.querySelector('input:checked')?.value;
          if (first !== last && choice === undefined && (deadline.value !== initial.date || time.value !== initial.time)) {
            folds.hidden = false; toast('Выберите вхождение времени'); return;
          }
          stamp = choice === '1' ? last : first;
        } catch (err) { toast(err.message || 'Проверьте время'); return; }
      }
      save.disabled = true;
      try {
        const data = {title:title.value,description:desc.value,planned_on:day.value || null};
        if (item) {
          Object.assign(data,{id:item.id,revision:item.revision});
          if (deadline.value !== initial.date || time.value !== initial.time) data.deadline_local = stamp;
        } else Object.assign(data,{deadline_local:stamp,idempotency_key:key});
        await command(item ? 'task.update' : 'task.create',data);
        sheetClose(); toast(item ? 'Задача обновлена' : 'Задача создана'); render();
      } catch (err) { toast(messageFor(err)); save.disabled = false; }
    });
    sheetOpen(item ? 'Изменить задачу' : 'Новая задача',form);
  }
  async function downloadMaterial(id) {
    try {
      const {data:blob,headers} = await transfer('workspace/material/' + id,{method:'POST',headers:{Authorization:'Bearer ' + token,
        'Content-Type':'application/json'},body:JSON.stringify({context})});
      const url = URL.createObjectURL(blob), a = el('a');
      const disposition = headers.get('Content-Disposition') || '';
      const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i);
      const plain = disposition.match(/filename="([^"]+)"/i);
      let filename = plain?.[1] || 'material';
      if (encoded) { try { filename = decodeURIComponent(encoded[1]); } catch (_) {} }
      a.href = url; a.download = filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { toast(messageFor(e)); }
  }
  function renderSettings(data) {
    const c = $('content'), p = el('section','panel'); p.append(el('div','panel-head','Уведомления'));
    const delivery = data.delivery || {}, deliveryForm = el('form','sheet-body');
    const enabledLabel = el('label','pref'), enabled = el('input'); enabled.type = 'checkbox'; enabled.checked = !!delivery.enabled;
    enabledLabel.append(el('span','','Доставка в Telegram'),enabled);
    const quietLabel = el('label','pref'), quiet = el('input'); quiet.type = 'checkbox';
    quiet.checked = delivery.quiet_start != null && delivery.quiet_end != null;
    quietLabel.append(el('span','','Тихие часы'),quiet);
    const [startWrap,start] = field('Начало, час МСК','number',String(delivery.quiet_start ?? 22));
    const [endWrap,end] = field('Конец, час МСК','number',String(delivery.quiet_end ?? 8));
    for (const input of [start,end]) { input.min = 0; input.max = 23; input.step = 1; input.required = true; }
    const toggleQuiet = () => { startWrap.hidden = endWrap.hidden = !quiet.checked;
      start.disabled = end.disabled = !quiet.checked; };
    quiet.addEventListener('change',toggleQuiet); toggleQuiet();
    const saveDelivery = el('button','primary','Сохранить доставку'); saveDelivery.type = 'submit';
    deliveryForm.append(enabledLabel,quietLabel,startWrap,endWrap,saveDelivery);
    deliveryForm.addEventListener('submit',async e => {
      e.preventDefault();
      if (quiet.checked && start.value === end.value) { toast('Начало и конец должны различаться'); return; }
      saveDelivery.disabled = true;
      try {
        await command('notification.schedule',{enabled:enabled.checked,quiet_start:quiet.checked ? Number(start.value) : null,
          quiet_end:quiet.checked ? Number(end.value) : null});
        toast('Настройки доставки сохранены');
      } catch (error) { toast(messageFor(error)); } finally { saveDelivery.disabled = false; }
    });
    p.append(deliveryForm);
    const categoryPanel = el('section','panel'), categoryCounts = new Map();
    categoryPanel.append(el('div','panel-head','Категории уведомлений'),
      el('p','muted','Изменения затрагивают только необязательные события выбранной роли.'));
    function refreshCategoryCounts() {
      for (const [category, node] of categoryCounts) {
        const prefs = (data.preferences || []).filter(p => p.category === category && p.editable);
        node.textContent = `Включено ${prefs.filter(p => p.enabled).length} из ${prefs.length}`;
      }
    }
    for (const category of data.categories || []) {
      const card = el('div','work-card'), count = el('p','muted');
      card.append(el('strong','',category.title),count); categoryCounts.set(category.category,count);
      for (const [enabled,label] of [[true,'Включить'],[false,'Выключить']]) {
        card.append(button(label,() => confirmAction(`${label} необязательные события категории «${category.title}»?`,async () => {
          await command('notification.category',{category:category.category,enabled});
          sheetClose(); toast('Категория сохранена'); render();
        }),'pill'));
      }
      categoryPanel.append(card);
    }
    refreshCategoryCounts();
    if (categoryCounts.size) c.append(categoryPanel);
    const priorityPanel = el('section','panel');
    priorityPanel.append(el('div','panel-head','Приоритеты Telegram'),
      el('p','muted','Настройки применяются к необязательным сообщениям выбранной роли. Критические события этим способом не отключаются.'));
    const priorityLabels = {urgent:'Срочные',normal:'Обычные',informational:'Информационные',
      analytics:'Аналитические',motivational:'Мотивационные'};
    Object.keys(priorityLabels).filter(priority => priority in (data.priorities || {})).forEach(priority => {
      const enabled = data.priorities[priority];
      const label = el('label','pref'), input = el('input'); input.type = 'checkbox'; input.checked = enabled;
      label.append(el('span','',priorityLabels[priority]),input);
      input.addEventListener('change',async () => {
        input.disabled = true;
        try { await command('notification.priority',{priority,enabled:input.checked}); toast('Приоритет сохранён'); }
        catch (error) { input.checked = !input.checked; toast(messageFor(error)); }
        finally { input.disabled = false; }
      });
      priorityPanel.append(label);
    });
    if (priorityPanel.querySelector('input')) c.append(priorityPanel);
    const zonePanel = el('section','panel'); zonePanel.append(el('div','panel-head','Часовой пояс платформы'));
    const [zoneWrap,zone] = field('IANA, например Europe/Moscow','text',home?.timezone || 'Europe/Moscow',64);
    zone.required = true;
    zonePanel.append(zoneWrap,button('Изменить часовой пояс',() => confirmAction('Изменить часовой пояс всей платформы?',async () => {
      await command('timezone.update',{timezone:zone.value.trim(),confirmed:true});
      await loadHome(); sheetClose(); toast('Часовой пояс сохранён'); render();
    }),'pill'));
    c.append(zonePanel);
    const digests = el('section','panel'); digests.append(el('div','panel-head','Расписание сводок · ' + (home?.timezone || '')));
    const labels = {morning:'Утренний план',evening:'Итоги дня',weekly:'Сводка за неделю'};
    const days = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
    (data.digests || []).forEach(pref => {
      const box = el('div','work-card'), toggle = el('label','pref'), enabled = el('input'); enabled.type = 'checkbox';
      enabled.checked = pref.enabled; toggle.append(el('strong','',labels[pref.period]),enabled);
      const [timeWrap,time] = field('Время','time',pref.time); time.required = true;
      let weekday = pref.weekday;
      const dayPicker = el('div','pills');
      if (pref.period === 'weekly') days.forEach((day,i) => {
        const b = button(day,() => { weekday = i; dayPicker.querySelectorAll('button').forEach((x,j) =>
          x.setAttribute('aria-pressed',String(i === j))); },'pill');
        b.setAttribute('aria-pressed',String(i === weekday)); dayPicker.append(b);
      });
      box.append(toggle,timeWrap,dayPicker,button('Сохранить',async () => {
        try {
          await command('digest.preference',{period:pref.period,time:time.value,weekday,enabled:enabled.checked});
          toast('Расписание сохранено');
        } catch (e) { toast(messageFor(e)); }
      },'pill')); digests.append(box);
    });
    c.append(digests);
    const reminderPanel = el('section','panel');
    reminderPanel.append(el('div','panel-head','Частота напоминаний'),
      el('p','muted','Окна работают, когда включены общие напоминания об уроках и сроках.'));
    const reminderKinds = new Set(['lesson_reminder_30','lesson_reminder_60','assignment_deadline_24h','assignment_deadline_1h','personal_task_due']);
    (data.preferences || []).forEach(pref => {
      const label = el('label','pref'); label.append(el('span','',pref.title));
      const input = el('input'); input.type = 'checkbox'; input.checked = pref.enabled; input.disabled = !pref.editable;
      input.addEventListener('change',async () => {
        input.disabled = true;
        try { await command('notification.preference',{kind:pref.kind,enabled:input.checked});
          pref.enabled = input.checked; refreshCategoryCounts(); toast('Настройка сохранена'); }
        catch (e) { input.checked = !input.checked; toast(messageFor(e)); }
        finally { input.disabled = !pref.editable; }
      }); label.append(input); (reminderKinds.has(pref.kind) ? reminderPanel : p).append(label);
    }); c.append(p);
    if (reminderPanel.querySelector('input')) c.append(reminderPanel);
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
      const query = new URLSearchParams(location.search), requestedRole = query.get('context');
      if (requestedRole && contexts.includes(requestedRole) && requestedRole !== context) {
        await api('context/switch',{active_context:requestedRole}); context = requestedRole; await loadHome();
      }
      const section = query.get('section');
      if (section && sections.includes(section)) {
        const selected = query.get('child_id');
        if (context === 'parent' && /^[1-9]\d{0,14}$/.test(selected || '') &&
            ['home','schedule','homework','progress','finance','family_comments'].includes(section)) {
          const entry = home.children?.find(c => c.id === Number(selected));
          const levels = {home:['full','schedule_only','financial_only'],schedule:['full','schedule_only'],homework:['full'],progress:['full'],finance:['full','financial_only'],family_comments:['full']};
          if (entry && levels[section].includes(entry.badge)) child = entry.id;
        }
        if (section === 'home') { await loadHome(); renderNav(); showHome(); return; }
        if (['homework','review'].includes(section) && /^[1-9]\d{0,14}$/.test(query.get('assignment_id') || '') &&
            /^[1-9]\d{0,14}$/.test(query.get('submission_id') || '')) {
          renderNav(); showHome(); showWork({assignment_id:Number(query.get('assignment_id')),
            submission_id:Number(query.get('submission_id')),student_id:Number(query.get('student_id')) || undefined}); return;
        }
        if (section === 'tasks' && /^[1-9]\d{0,14}$/.test(query.get('task_id') || '')) {
          go('tasks'); showTask(Number(query.get('task_id'))); return;
        }
        if (section === 'support' && /^[1-9]\d{0,14}$/.test(query.get('item_id') || '')) {
          go('support'); supportDetail(Number(query.get('item_id'))); return;
        }
        if (section === 'materials' && /^[1-9]\d{0,14}$/.test(query.get('item_id') || '')) {
          go('materials'); showMaterial(Number(query.get('item_id'))); return;
        }
        if (['students','finance','schedule','users','activity','problems','moderation'].includes(section) &&
            /^[1-9]\d{0,14}$/.test(query.get('item_id') || '')) {
          renderNav(); showHome(); showItem({id:Number(query.get('item_id')),title:names[section]},section); return;
        }
        go(section); return;
      }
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
