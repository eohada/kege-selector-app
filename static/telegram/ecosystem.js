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
    star:'M12 3l2.7 5.5 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.8 1-6.1-4.4-4.3 6.1-.9z',
    external:'M14 4h6v6 M10 14L20 4 M20 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h5',
    globe:'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18 M3 12h18 M12 3a14 14 0 0 1 0 18 M12 3a14 14 0 0 0 0 18',
    shield:'M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6z',
    support:'M4 13v-2a8 8 0 0 1 16 0v2 M4 12h3v6H5a2 2 0 0 1-2-2v-2a2 2 0 0 1 1-2 M20 12h-3v6h2a2 2 0 0 0 2-2v-2a2 2 0 0 0-1-2 M18 19c-1 2-3 2-6 2'
  };
  const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B50}\u{2300}-\u{23FF}\u{FE0F}\u{200D}]/gu;
  function stripEmoji(raw) {
    return String(raw || '').replace(EMOJI_RE, '').replace(/\s{2,}/g, ' ').trim();
  }
  function iosSwitch(checked, onChange, ariaLabel) {
    const label = el('label', 'ios-switch');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = Boolean(checked);
    if (ariaLabel) input.setAttribute('aria-label', stripEmoji(ariaLabel));
    const track = el('span', 'ios-switch-track');
    track.setAttribute('aria-hidden', 'true');
    input.addEventListener('change', () => onChange(input));
    label.append(input, track);
    return {wrap: label, input};
  }
  function safeExternalUrl(raw) {
    if (!raw) return null;
    try {
      const u = new URL(raw, location.origin);
      return ['http:', 'https:'].includes(u.protocol) ? u.href : null;
    } catch (_) { return null; }
  }
  function openExternalUrl(raw) {
    const url = safeExternalUrl(raw);
    if (!url) { toast('Ссылка недоступна'); return; }
    try { if (tg?.openLink && url.startsWith('https:')) { tg.openLink(url); return; } } catch (_) {}
    window.open(url, '_blank', 'noopener,noreferrer');
  }
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox','0 0 24 24'); svg.setAttribute('class','icon');
    svg.setAttribute('aria-hidden','true');
    const path = document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d', paths[name] || paths.spark); svg.append(path);
    return svg;
  }
  function statusLabel(value) {
    if (!value) return '';
    if (statuses[value]) return statuses[value];
    const upper = String(value).toUpperCase();
    const lower = String(value).toLowerCase();
    return statuses[upper] || statuses[lower] || String(value);
  }
  function panelHead(title) {
    const h = el('div','home-panel-head');
    h.append(el('h2','',title));
    return h;
  }
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text instanceof Node) node.append(text);
    else if (text !== undefined && text !== null) node.textContent = stripEmoji(text);
    return node;
  }
  function button(text, fn, cls='text-button', glyph) {
    const b = el('button', cls); b.type = 'button';
    if (glyph) b.append(icon(glyph)); if (text) b.append(document.createTextNode(stripEmoji(text)));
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
    if (section !== 'home' && section !== 'more' && !sections.includes(section)) return;
    sheetClose(); closeRole();
    try { tg?.HapticFeedback?.selectionChanged?.(); } catch (_) { haptic(); }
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
      const b = button('', () => go('more', {moreItems: [...new Set(items)]}), '');
      const wrap = el('span', bottom ? 'nav-icon' : '');
      wrap.append(icon('more')); b.append(wrap, el('span','','Ещё'));
      if (current.section === 'more' || items.includes(current.section)) b.setAttribute('aria-current','page');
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
    const isHome = current.section === 'home';
    const topbar = $('topbar') || document.querySelector('.topbar');
    if (topbar) topbar.classList.toggle('is-home', isHome);
    $('top-title').textContent = isHome ? 'BooStudy' : (current.section === 'more' ? 'Ещё' : (names[current.section] || 'BooStudy'));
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
    const v = String(value || '');
    const upper = v.toUpperCase();
    const tone = ['CANCELLED','CANCELED_STUDENT','MISSED','OVERDUE','RETURNED'].includes(upper) ? 'danger' :
      ['IN_PROGRESS','SUBMITTED','IN_REVIEW','NEEDS_MANUAL_REVIEW','NEW'].includes(upper) ? 'warm' :
      ['COMPLETED','GRADED','CHECKED','RESOLVED'].includes(upper) ? 'success' : 'neutral';
    return el('span','status-chip ' + tone, label || statusLabel(value));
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
  function cleanLabel(raw) {
    return stripEmoji(raw).replace(/\s*\bQA\b\s*$/g, '').replace(/\bQA\b\s*[:·—-]\s*/g, '').replace(/\s{2,}/g, ' ').trim();
  }
  function fmtPct(value) {
    if (value == null || value === '') return '';
    const num = Number(value);
    if (Number.isNaN(num)) return String(value) + '%';
    return (Number.isInteger(num) ? String(num) : num.toFixed(1).replace(/\.0$/, '')) + '%';
  }
  function countdownLabel(item) {
    if (!item?.starts_at) return '';
    if (item.badge === 'in_progress') return 'Идёт сейчас';
    const start = new Date(item.starts_at).getTime();
    const diffMin = Math.round((start - Date.now()) / 60000);
    if (diffMin >= -((item.duration || 60)) && diffMin <= 0) return 'Идёт сейчас';
    if (diffMin > 0 && diffMin < 60) return 'Через ' + diffMin + ' мин';
    if (diffMin >= 60 && diffMin < 1440) {
      const h = Math.floor(diffMin / 60), m = diffMin % 60;
      return m >= 10 ? `Через ${h} ч ${m} мин` : `Через ${h} ч`;
    }
    return relativeDay(item.starts_at);
  }
  function iconBoxTone(section, tone) {
    const box = el('span', 'tile-icon' + (tone ? ' tone-' + tone : ''));
    box.append(icon(section));
    return box;
  }
  function lessonFeature(item, title) {
    const card = el('section','lesson-feature' + (item ? '' : ' is-empty'));
    const top = el('div','feature-top');
    const label = el('div','feature-label'); label.append(icon('schedule'),document.createTextNode(title));
    top.append(label);
    if (item) {
      const cd = countdownLabel(item);
      if (cd) top.append(el('span','feature-countdown',cd));
    }
    card.append(top);
    if (!item) {
      card.append(el('h2','','Пока без занятий'),el('p','feature-sub','Запланированные уроки появятся здесь и в расписании.'));
      if (sections.includes('schedule')) card.append(button('К расписанию',() => go('schedule'),'primary','schedule'));
      return card;
    }
    const when = el('div','feature-when');
    const startTime = dateText(item.starts_at,{hour:'2-digit',minute:'2-digit'});
    when.append(el('strong','',startTime),el('span','',relativeDay(item.starts_at) + ' · ' + timeRange(item)));
    card.append(when,el('h2','',cleanLabel(item.title) || 'Занятие'));
    const subText = [cleanLabel(item.subject),cleanLabel(item.participant)].filter(Boolean).join(' · ');
    if (subText) card.append(el('p','feature-sub', subText));
    const live = (home.today?.lessons || []).find(l => l.is_live && l.room_available && l.id === item.id);
    if (context !== 'parent' && live && safeLink(live.lesson_url))
      card.append(button('Войти в урок',() => openLink(live.lesson_url),'primary'));
    else card.append(button('Открыть урок',() => showLessonItem(item),'primary'));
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
    const firstName = cleanLabel((home.name || '').split(/\s+/)[0] || '');
    const hello = context === 'student' ? (firstName ? 'Привет, ' + firstName : 'Привет!') : ('Здравствуйте, ' + (home.name || 'пользователь'));
    intro.append(el('p','intro-date',dateText(new Date().toISOString(),{weekday:'long',day:'numeric',month:'long'})),
      el('h1','',hello));
    if (context !== 'student') {
      const greetings = {teacher:'Ваши занятия и работа с учениками',
        tutor:'Ваши занятия и работа с учениками',parent:'Обучение вашей семьи',admin:'Что требует внимания',creator:'Сводка платформы'};
      intro.append(el('p','intro-sub',greetings[context] || 'Ваш кабинет'));
    }
    c.replaceChildren(intro);
    const layout = el('div','premium-layout'), main = el('div','premium-main'), aside = el('div','premium-aside');
    const mergedLessons = [...(p.today_lessons || []), ...(p.lessons || [])].filter((l, idx, arr) =>
      arr.findIndex(x => x.id === l.id) === idx && !['cancelled','canceled_student','missed','completed'].includes(l.badge) &&
      (l.badge === 'in_progress' || !l.starts_at || new Date(l.starts_at).getTime() + (l.duration || 60) * 60000 >= Date.now())
    ).sort((a, b) => String(a.starts_at || '').localeCompare(String(b.starts_at || '')));
    const live = mergedLessons.find(l => l.badge === 'in_progress' || (home.today?.lessons || []).some(t => t.id === l.id && t.is_live));
    const next = live || mergedLessons[0];
    if (['student','teacher','tutor','parent'].includes(context) && p.lessons) {
      if (context === 'parent' && p.child) {
        const family = el('div','child-selector');
        family.append(iconBox('children'),el('strong','',p.child.name));
        if ((home.children || []).length > 1) family.append(button('Сменить',chooseChild,'section-link','down'));
        main.append(family);
      }
      main.append(lessonFeature(next,'Ближайший урок'));
    } else if (context === 'parent' && p.child) {
      const family = el('div','child-selector'); family.append(iconBox('children'),el('strong','',p.child.name));
      if ((home.children || []).length > 1) family.append(button('Сменить',chooseChild,'section-link','down'));
      main.append(family);
    }
    if (context === 'student' && sections.includes('homework')) {
      const work = p.work || [], panel = homePanel('Активные задания','homework');
      if (work.length) {
        work.slice(0,2).forEach((w, idx) => {
          const box = el('div','work-highlight'), top = el('div','work-highlight-head');
          const st = workState(w);
          top.append(statusChip(st, st === 'overdue' ? 'Просрочено' : undefined));
          if (w.deadline) top.append(el('span','hw-deadline' + (st === 'overdue' ? ' is-overdue' : ''), 'До ' + dateText(w.deadline,{day:'numeric',month:'short'})));
          box.append(top, el('h3','',cleanLabel(w.title)));
          if (w.subtitle) box.append(el('p','',cleanLabel(w.subtitle)));
          if (w.total_tasks > 0) {
            const done = w.completed_tasks || 0, pw = el('div','progress-wrap');
            const cap = el('div','progress-caption');
            cap.append(el('span','','Прогресс'), el('span','',`${done} из ${w.total_tasks}`));
            const bar = el('progress','progress-bar'); bar.max = w.total_tasks; bar.value = done;
            pw.append(cap, bar); box.append(pw);
          }
          const label = {ASSIGNED:'Начать',IN_PROGRESS:'Продолжить',RETURNED:'Доработать'}[w.badge] || 'Открыть';
          box.append(button(label,() => showWork(w),'primary' + (idx === 0 ? '' : ' full')));
          panel.append(box);
        });
      } else panel.append(el('p','panel-empty','Все задания выполнены — отличная работа!'));
      main.append(panel);
    }
    if (context === 'student') {
      const bento = el('section','bento-stats');
      const hwActive = (d.facts || []).find(f => f.label === 'Заданий в работе')?.value ?? (p.work?.length || 0);
      const hwOverdue = (d.facts || []).find(f => f.label === 'Просрочено')?.value ?? 0;
      const t1 = button('', () => go('homework', {status:'active'}), 'bento-tile is-sky');
      t1.append(el('span','bento-tile-label','В работе'), el('strong','bento-tile-val',String(hwActive)));
      const t2 = button('', () => go('homework', {status:'active'}), 'bento-tile ' + (Number(hwOverdue) > 0 ? 'is-rose' : 'is-mint'));
      t2.append(el('span','bento-tile-label','Просрочено'), el('strong','bento-tile-val',String(hwOverdue)));
      bento.append(t1, t2);
      const recentAvg = p.progress?.weeks?.at(-1)?.average;
      if (recentAvg != null) {
        const tAvg = button('', () => go('progress'), 'bento-tile is-mint span-2');
        const head = el('div','bento-tile-head');
        head.append(el('span','bento-tile-label','Средний балл за 7 дней'), el('strong','bento-tile-val',fmtPct(recentAvg)));
        const bar = el('progress','progress-bar'); bar.max = 100; bar.value = Number(recentAvg) || 0;
        tAvg.append(head, bar); bento.append(tAvg);
      }
      const xp = p.progress?.experience?.[0];
      if (xp) {
        const tXp = button('', () => go('progress'), 'bento-tile is-lilac span-2');
        const head = el('div','bento-tile-head');
        head.append(el('strong','bento-tile-val','Уровень ' + xp.level), el('span','bento-xp-meta',xp.xp + ' XP'));
        tXp.append(head); bento.append(tXp);
      }
      aside.append(bento);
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
    const facts = context === 'student' ? [] : (d.facts || []).filter(f => !['admin','creator'].includes(context) && f.value !== 'Нет результатов');
    if (facts.length) aside.append(homeFacts(context === 'parent' ? 'Сводка ребёнка' : 'Коротко о главном',facts));
    if (context !== 'student' && mergedLessons.length > 1) {
      const upcoming = homePanel('Далее в расписании','schedule');
      mergedLessons.filter(l => l.id !== next?.id).slice(0,3).forEach(l => upcoming.append(compactEntry(l,'schedule')));
      aside.append(upcoming);
    }
    if (context !== 'student' && sections.includes('support')) {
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
  function dateStrip(items=[]) {
    const lessonDays = new Set((items || []).map(i => dayKey(i.starts_at)).filter(Boolean));
    for (const l of (home?.dashboard?.premium?.lessons || [])) {
      const k = dayKey(l.starts_at); if (k) lessonDays.add(k);
    }
    const strip = el('div','date-strip'); strip.setAttribute('role','group'); strip.setAttribute('aria-label','Выбор даты');
    const first = Date.parse(dayKey(new Date()));
    const format = new Intl.DateTimeFormat('ru-RU',{timeZone:'UTC',weekday:'short'});
    const number = new Intl.DateTimeFormat('ru-RU',{timeZone:'UTC',day:'numeric'});
    for (let i=0;i<7;i++) {
      const date = new Date(first + i * 86400000), key = date.toISOString().slice(0,10);
      const b = button('',() => { current.period = 'day'; current.day = key; current.page = 1; render(); },'date-option');
      b.append(el('small','',i === 0 ? 'Сег.' : format.format(date).replace('.','')),el('strong','',number.format(date)));
      if (lessonDays.has(key)) b.append(el('span','date-dot'));
      b.setAttribute('aria-pressed',String(current.period === 'day' && current.day === key));
      strip.append(b);
    }
    return strip;
  }
  function listHeader(data) {
    const h = el('div','page-heading is-mobile-dup'); h.append(el('h1','',names[current.section]));
    if (current.section === 'support') h.append(button('Написать',() => supportForm(),'primary','plus'));
    if (current.section === 'tasks') h.append(button('Создать',newTask,'primary','plus'));
    if (current.section === 'schedule' && data.can_create) h.append(button('Создать',() => lessonForm(),'primary','plus'));
    if (current.section === 'homework' && data.can_create) h.append(button('Создать',assignmentForm,'primary','plus'));
    return h;
  }
  function showMoreScreen() {
    const c = $('content');
    const wrap = el('div','more-screen');
    const items = [...new Set([...(current.moreItems || []), ...(home?.dashboard?.more || []), 'support'].filter(s => sections.includes(s)))];
    const tones = {materials:'sky',finance:'butter',tasks:'mint',notifications:'lilac',settings:'neutral',delivery_history:'sky',children:'lilac',family_comments:'mint'};
    const groupItems = items.filter(s => s !== 'support');
    if (groupItems.length) {
      const group = el('section','ios-group');
      groupItems.forEach(s => {
        const b = button('', () => go(s), 'ios-row');
        b.append(iconBoxTone(s, tones[s] || 'lilac'), el('span','ios-row-copy', el('strong','',names[s] || s)), icon('right'));
        group.append(b);
      });
      wrap.append(group);
    }
    if (sections.includes('support')) {
      const card = el('section','support-card');
      card.append(el('h2','','Поддержка'), el('p','','Если что-то не работает или есть вопрос по уроку — напишите команде.'));
      const actions = el('div','support-actions');
      actions.append(button('Написать в поддержку', () => supportForm(), 'primary'),
        button('Мои обращения', () => go('support'), 'secondary'));
      card.append(actions);
      wrap.append(card);
    }
    c.replaceChildren(wrap);
  }
  function renderList(data) {
    const c = $('content'), section = current.section;
    c.replaceChildren(listHeader(data));
    if (context === 'parent' && ['schedule','homework','progress','finance','family_comments'].includes(section)) {
      c.append(button(child ? (home?.children || []).find(x => x.id === child)?.title || 'Ребёнок' : 'Все дети',
        chooseChild,'pill','children'));
    }
    const itemsCount = (data.items || []).length;
    const hasFilter = Boolean(current.search) || (section === 'homework' && current.status !== 'all') || (section === 'schedule' && !['week','day'].includes(current.period));
    const showSearchBtn = !['metrics','settings','support','progress'].includes(section) && (itemsCount > 3 || data.has_more || hasFilter);
    let drawer = null;
    function makeSearchToggle() {
      if (!showSearchBtn) return null;
      const btn = button('', () => {
        current.filtersOpen = !current.filtersOpen;
        btn.setAttribute('aria-expanded', String(Boolean(current.filtersOpen)));
        if (drawer) drawer.hidden = !current.filtersOpen;
      }, 'search-toggle');
      btn.innerHTML = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>';
      btn.setAttribute('aria-label','Поиск и фильтры');
      btn.setAttribute('aria-expanded', String(Boolean(current.filtersOpen)));
      return btn;
    }
    if (section === 'schedule') {
      const row = el('div','controls-row');
      const seg = pills([['week','Неделя'],['upcoming','Все']],'period');
      seg.className = 'segmented';
      row.append(seg);
      const sBtn = makeSearchToggle(); if (sBtn) row.append(sBtn);
      c.append(row, dateStrip(data.items || []));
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
      const row = el('div','controls-row');
      const active = section === 'review' ? [] : [['active','В работе']];
      const finished = section === 'homework' ? [['finished','Готовые']] : [];
      const seg = pills([['all','Все'],...active,['review_pending','На проверке'],...finished],'status');
      seg.className = 'segmented';
      row.append(seg);
      const sBtn = makeSearchToggle(); if (sBtn) row.append(sBtn);
      c.append(row);
    }
    if (section === 'metrics') c.append(pills([[7,'7 дней'],[30,'30 дней'],[90,'90 дней']],'days'));
    if (section === 'problems') c.append(pills([['all','Все'],['new','Новые'],['in_progress','В работе'],['resolved','Решённые']],'status'));
    if (section === 'notifications' && sections.includes('settings')) {
      const topRow = el('div','top-pill-row');
      topRow.append(button('Настройки', () => go('settings'), 'subtle', 'settings'));
      c.append(topRow);
    }
    if (showSearchBtn) {
      drawer = el('div','search-drawer'); drawer.hidden = !current.filtersOpen;
      const input = el('input','search'); input.type = 'search';
      input.placeholder = 'Поиск по разделу…'; input.setAttribute('aria-label','Поиск'); input.value = current.search || '';
      input.addEventListener('input', () => {
        current.search = input.value; current.page = 1; clearTimeout(searchTimer);
        searchTimer = setTimeout(() => renderListOnly(input), 300);
      });
      drawer.append(input);
      if (section === 'schedule') drawer.append(pills([['history','История']],'period'));
      if (section === 'homework' || section === 'review') drawer.append(pills([['RETURNED','На доработке']],'status'));
      if (section === 'users') drawer.append(pills([['all','Все'],['student','Ученики'],['teacher','Преподаватели'],
        ['parent','Родители'],['admin','Администраторы'],['creator','Создатели']],'filter'));
      if (data.sort_options?.length) {
        current.sort = data.sort;
        drawer.append(pills(data.sort_options.map(s => [s.value,s.label]),'sort'));
      }
      c.append(drawer);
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
    const list = el('section','panel' + (['homework','schedule','review','tasks','materials','notifications','support','students','problems'].includes(section) ? ' card-stack' : '')); list.id = 'result-list';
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
    const stack = el('div','progress-stack');
    const weeks = data.weeks || [];
    const recent = weeks.at(-1);
    const xp = data.experience?.[0];
    // 1. Hero Level Card
    const hero = el('section','progress-hero');
    const top = el('div','progress-hero-top');
    top.append(el('span','level-pill', xp ? 'Уровень ' + xp.level : 'Прогресс'));
    const avgBox = el('div','progress-hero-avg');
    avgBox.append(el('strong','', recent?.average != null ? fmtPct(recent.average) : '—'),
      el('small','', 'за 7 дней'));
    top.append(avgBox);
    hero.append(top);
    if (xp) {
      const xpMeta = el('div','progress-caption');
      xpMeta.append(el('span','', 'Накопленный опыт'), el('strong','', xp.xp + ' XP'));
      hero.append(xpMeta);
    }
    stack.append(hero);

    // 2. Clean SVG Bar Chart (last 4 weeks)
    const chartCard = el('section','home-panel');
    chartCard.append(panelHead('Динамика результатов'));
    const labels = ['3 нед.', '2 нед.', 'Прошлая', 'Эта нед.'];
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 320 132');
    svg.setAttribute('class', 'svg-chart');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'График средних результатов за 4 недели');
    const baseLine = document.createElementNS(ns, 'line');
    baseLine.setAttribute('x1', '12'); baseLine.setAttribute('x2', '308');
    baseLine.setAttribute('y1', '100'); baseLine.setAttribute('y2', '100');
    baseLine.setAttribute('stroke', '#e9e5f0'); baseLine.setAttribute('stroke-width', '1.5');
    svg.append(baseLine);
    weeks.slice(-4).forEach((w, i) => {
      const x = 32 + i * 74;
      const val = w.average != null ? Math.max(4, Math.min(100, Number(w.average))) : 0;
      const h = val > 0 ? Math.round((val / 100) * 74) : 6;
      const rect = document.createElementNS(ns, 'rect');
      rect.setAttribute('x', String(x));
      rect.setAttribute('y', String(100 - h));
      rect.setAttribute('width', '36');
      rect.setAttribute('height', String(h));
      rect.setAttribute('rx', '8');
      rect.setAttribute('fill', w.average != null ? (i === 3 ? '#5b35f5' : '#9c86ff') : '#ece8f4');
      svg.append(rect);
      const valTxt = document.createElementNS(ns, 'text');
      valTxt.setAttribute('x', String(x + 18));
      valTxt.setAttribute('y', String(Math.max(14, 92 - h)));
      valTxt.setAttribute('text-anchor', 'middle');
      valTxt.setAttribute('font-size', '12');
      valTxt.setAttribute('font-weight', '700');
      valTxt.setAttribute('fill', w.average != null ? '#11143d' : '#969ab0');
      valTxt.textContent = w.average != null ? fmtPct(w.average) : '—';
      svg.append(valTxt);
      const lbl = document.createElementNS(ns, 'text');
      lbl.setAttribute('x', String(x + 18));
      lbl.setAttribute('y', '120');
      lbl.setAttribute('text-anchor', 'middle');
      lbl.setAttribute('font-size', '11');
      lbl.setAttribute('fill', '#62677b');
      lbl.textContent = labels[i] || '';
      svg.append(lbl);
    });
    chartCard.append(svg);
    stack.append(chartCard);

    // 3. Achievements
    if (data.achievements?.length) {
      const achCard = el('section','home-panel');
      achCard.append(panelHead('Достижения'));
      const wrap = el('div','chips-wrap');
      data.achievements.forEach(a => {
        const chip = el('span','ach-chip');
        chip.append(icon('star'), document.createTextNode(cleanLabel(a)));
        wrap.append(chip);
      });
      achCard.append(wrap);
      stack.append(achCard);
    }

    // 4. Topics & skills
    if (data.topics) {
      const groups = [['mastered','Освоенные навыки'],['covered','Пройденные темы'],
        ['weak','Нужно подтянуть'],['recommendations','Что повторить']];
      for (const [key,label] of groups) {
        const entries = data.topics[key] || [];
        if (!entries.length) continue;
        const card = el('section','home-panel');
        card.append(panelHead(label));
        entries.forEach(item => {
          const r = el('div','skill-row'), head = el('div','skill-row-head');
          head.append(el('strong','',cleanLabel(item.title)));
          if (item.percent != null) head.append(el('span','',fmtPct(item.percent)));
          r.append(head);
          if (item.percent != null) {
            const bar = el('progress','progress-bar'); bar.max = 100; bar.value = Number(item.percent) || 0;
            r.append(bar);
          }
          card.append(r);
        });
        stack.append(card);
      }
    }

    // 5. Checked works to revisit
    if (data.review?.length) {
      const revCard = el('section','home-panel');
      revCard.append(panelHead('Проверенные работы'));
      data.review.forEach(r => revCard.append(compactEntry({...r, title: cleanLabel(r.title), subtitle: fmtPct(r.percentage)}, 'homework')));
      stack.append(revCard);
    }
    return stack;
  }
  function workState(item) {
    if (item.deadline && new Date(item.deadline) < new Date() && ['ASSIGNED','IN_PROGRESS','RETURNED'].includes(item.badge))
      return 'overdue';
    return item.badge;
  }
  function productRow(item,section) {
    if (section === 'homework') {
      const st = workState(item);
      const card = el('div','hw-card');
      const top = el('div','hw-card-top');
      top.append(statusChip(st, st === 'overdue' ? 'Просрочено' : undefined));
      if (item.deadline) {
        const dl = el('span','hw-deadline' + (st === 'overdue' ? ' is-overdue' : ''), 'До ' + dateText(item.deadline,{day:'numeric',month:'short'}));
        top.append(dl);
      }
      card.append(top, el('div','hw-card-title',cleanLabel(item.title)));
      const sub = [cleanLabel(item.subject), cleanLabel(item.subtitle)].filter(Boolean).join(' · ');
      if (sub) card.append(el('div','hw-card-sub',sub));
      if (item.total_tasks > 0) {
        const done = item.completed_tasks || 0, pw = el('div','progress-wrap');
        const cap = el('div','progress-caption');
        cap.append(el('span','','Выполнено'), el('span','',`${done} из ${item.total_tasks}`));
        const bar = el('progress','progress-bar'); bar.max = item.total_tasks; bar.value = done;
        pw.append(cap, bar); card.append(pw);
      }
      if (item.percentage != null) {
        card.append(el('div','hw-card-score','Результат: ' + fmtPct(item.percentage)));
      }
      const isAction = ['ASSIGNED','IN_PROGRESS','RETURNED'].includes(item.badge);
      const label = {ASSIGNED:'Начать',IN_PROGRESS:'Продолжить',RETURNED:'Доработать',GRADED:'Смотреть разбор',CHECKED:'Смотреть разбор'}[item.badge] || 'Открыть';
      card.append(button(label, () => showItem(item, section), 'hw-card-cta' + (isAction ? ' is-primary' : '')));
      return card;
    }
    const b = button('',() => section === 'support' ? supportDetail(item.id) : showItem(item,section),
      'product-row ' + section + '-row');
    const copy = el('span','product-copy'), meta = el('span','product-meta');
    if (section === 'schedule') {
      const timeCls = item.badge === 'completed' ? ' is-completed' : ['cancelled','canceled_student','missed'].includes(item.badge) ? ' is-cancelled' : item.badge === 'in_progress' ? ' is-live' : '';
      const time = el('span','schedule-time' + timeCls);
      time.append(el('strong','',dateText(item.starts_at,{hour:'2-digit',minute:'2-digit'})),
        el('small','',timeRange(item).split('–')[1] || ''));
      b.append(time);
      copy.append(el('strong','',cleanLabel(item.title)),el('small','',[cleanLabel(item.subject),cleanLabel(item.participant)].filter(Boolean).join(' · ')));
      meta.append(statusChip(item.badge));
    } else {
      b.append(iconBox(section));
      copy.append(el('strong','',cleanLabel(item.title)));
      if (section === 'review') {
        copy.append(el('small','',[cleanLabel(item.subject),cleanLabel(item.subtitle)].filter(Boolean).join(' · ')));
        if (item.deadline) copy.append(el('small',workState(item) === 'overdue' ? 'overdue-text' : '',
          'Срок ' + dateText(item.deadline)));
        if (item.percentage != null) copy.append(el('small','','Результат ' + fmtPct(item.percentage)));
        meta.append(statusChip(workState(item),workState(item) === 'overdue' ? 'Просрочено' : undefined));
      } else if (section === 'materials') {
        copy.append(el('small','',[item.badge,item.teacher_name,item.created_at ? dateText(item.created_at,{day:'numeric',month:'long'}) : ''].filter(Boolean).join(' · ')));
        if (item.subtitle) copy.append(el('small','',cleanLabel(item.subtitle)));
      } else if (section === 'notifications') {
        b.classList.toggle('unread-row',!item.read);
        if (item.subtitle) copy.append(el('small','',cleanLabel(item.subtitle)));
        if (!item.read) meta.append(el('span','unread-dot'));
      } else if (section === 'tasks') {
        if (item.subtitle) copy.append(el('small','',cleanLabel(item.subtitle)));
        if (item.deadline) copy.append(el('small','','Срок ' + dateText(item.deadline)));
        if (item.priority === 'high') meta.append(statusChip('new','Высокий приоритет'));
      } else if (section === 'students') {
        copy.append(el('small','',item.next_lesson_date ? 'Далее ' + dateText(item.next_lesson_date) : 'Нет ближайшего занятия'));
        if (item.next_lesson_topic) copy.append(el('small','',cleanLabel(item.next_lesson_topic)));
        if (item.active_assignments != null) copy.append(el('small','','В работе ' + item.active_assignments + ' · На проверке ' + (item.in_review || 0)));
      } else if (section === 'support') {
        copy.append(el('small','',[item.subtitle,item.created_at ? dateText(item.created_at,{day:'numeric',month:'long'}) : ''].filter(Boolean).join(' · ')));
        meta.append(statusChip(item.badge));
      } else if (section === 'problems') {
        if (item.summary) copy.append(el('small','',cleanLabel(item.summary)));
        if (item.subtitle) copy.append(el('small','',cleanLabel(item.subtitle)));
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
  const sectionCache = new Map();
  function cacheKey(sec, stateObj) {
    return JSON.stringify([context, child || '', sec, stateObj.page || 1, stateObj.period || '', stateObj.day || '', stateObj.status || '', stateObj.search || '', stateObj.days || '', stateObj.sort || '']);
  }
  function animateScreen() {
    const c = $('content');
    c.classList.remove('screen-enter');
    void c.offsetWidth;
    c.classList.add('screen-enter');
  }
  async function render() {
    renderNav();
    const version = ++requestVersion;
    const key = cacheKey(current.section, current);
    const cached = sectionCache.get(key);
    if (current.section === 'home') {
      if (cached) {
        home = cached; context = cached.context; contexts = cached.contexts || []; sections = cached.sections || [];
        renderNav(); showHome(); animateScreen();
        if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
      } else { loading(); }
      try {
        const fresh = await loadHome();
        if (version !== requestVersion) return;
        const freshJson = JSON.stringify(fresh), oldJson = cached ? JSON.stringify(cached) : '';
        sectionCache.set(key, fresh);
        if (!cached || freshJson !== oldJson) { renderNav(); showHome(); if (!cached) animateScreen(); }
        if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
      } catch (e) { if (version === requestVersion && !cached) fail(e, render); }
      return;
    }
    if (current.section === 'more') {
      if (!home) { try { await loadHome(); } catch (_) {} }
      if (version !== requestVersion) return;
      renderNav(); showMoreScreen(); animateScreen();
      if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
      return;
    }
    if (cached) {
      renderList(cached); animateScreen();
      if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
    } else {
      loading();
    }
    try {
      const data = await api('workspace',{...current, context, child_id:child || undefined});
      if (version !== requestVersion) return;
      const freshJson = JSON.stringify(data), oldJson = cached ? JSON.stringify(cached) : '';
      sectionCache.set(key, data);
      if (!cached || freshJson !== oldJson) { renderList(data); if (!cached) animateScreen(); }
      if (restoreScroll !== null) { $('content').scrollTop = restoreScroll; restoreScroll = null; }
    } catch (e) { if (version === requestVersion && !cached) fail(e, render); }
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
        else if (section !== 'finance' || !data.finance) renderEntity(content,section,data,item.id);
        if (section === 'finance' && data.finance) {
          content.replaceChildren();
          const f = data.finance;
          const bal = data.balance;
          const hero = el('section', 'finance-hero');
          const balText = bal != null ? `${bal} ${plural(bal, {one:'урок', few:'урока', many:'уроков', other:'уроков'})}` : 'Без ограничений';
          hero.append(el('span', 'finance-hero-sub', 'Остаток на балансе'), el('strong', 'finance-hero-val', balText));
          const minis = el('div', 'finance-minis');
          const m1 = el('div', 'finance-mini');
          m1.append(el('strong', '', String(f.deducted_lessons ?? 0)), el('span', '', 'Списано за 30 дн.'));
          const m2 = el('div', 'finance-mini');
          m2.append(el('strong', '', String(f.upcoming_lessons ?? 0)), el('span', '', 'В плане на 30 дн.'));
          minis.append(m1, m2);
          hero.append(minis);
          content.append(hero);

          const group = el('section', 'ios-group');
          const finLinks = [
            ['lessons', 'История списаний', 'clock', 'sky'],
            ['upcoming', 'Предстоящие списания', 'schedule', 'lilac'],
            ...(['student','parent'].includes(context) ? [
              ['changes', 'Изменения баланса', 'finance', 'mint'],
              ['subscriptions', 'История тарифов', 'spark', 'butter'],
            ] : []),
          ];
          finLinks.forEach(([kind, label, glyph, tone]) => {
            const r = button('', () => financeHistory(item, kind), 'ios-row');
            r.append(iconBoxTone(glyph, tone), el('span', 'ios-row-copy', el('strong', '', label)), icon('right'));
            group.append(r);
          });
          content.append(group);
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
    content.append(el('p','muted','Загрузка…')); sheetOpen(cleanLabel(item.title) || 'Работа',content);
    try {
      const work = await api('workspace',{context,section:'work_detail',assignment_id:assignmentId,
        submission_id:item.submission_id,student_id:item.student_id});
      if (!sheet.open || body.firstChild !== content) return;
      if (!work.url && item.url) work.url = item.url;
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
    const st = work.status;
    content.append(statusChip(st, statusLabel(st)));
    const metaParts = [cleanLabel(work.subject), cleanLabel(work.teacher_name)].filter(Boolean);
    if (metaParts.length) content.append(el('p','muted',metaParts.join(' · ')));
    if (work.description) content.append(el('p','work-text',cleanLabel(work.description)));
    if (work.deadline) content.append(detailLine('Срок сдачи',dateText(work.deadline)));
    const workContext = context;
    if (work.can_edit_deadline) content.append(button('Изменить срок',() => deadlineForm(work,workContext),'pill'));
    if (work.percentage != null) {
      const scoreBox = el('div','work-score-card');
      scoreBox.append(el('strong','',fmtPct(work.percentage)), el('span','muted','Результат проверки'));
      content.append(scoreBox);
    }
    if (work.feedback) {
      const fb = el('div','reply-card');
      fb.append(el('strong','','Комментарий преподавателя'), el('p','work-text',cleanLabel(work.feedback)));
      content.append(fb);
    }
    const tasks = work.tasks || [];
    if (workContext === 'student' || workContext === 'parent') {
      const metaList = el('div', 'meta-list');
      if (work.teacher_name) {
        const mr = el('div', 'meta-row');
        mr.append(el('span', '', 'Преподаватель'), el('strong', '', cleanLabel(work.teacher_name)));
        metaList.append(mr);
      }
      if (work.deadline) {
        const mr = el('div', 'meta-row');
        mr.append(el('span', '', 'Срок сдачи'), el('strong', '', dateText(work.deadline)));
        metaList.append(mr);
      }
      if (metaList.children.length) content.append(metaList);
      if (tasks.length) {
        const doneCount = tasks.filter(t => t.value || t.score != null).length;
        const pw = el('div', 'progress-wrap');
        const cap = el('div', 'progress-caption');
        cap.append(el('span', '', 'Прогресс выполнения'), el('strong', '', `${doneCount} из ${tasks.length}`));
        const bar = el('progress', 'progress-bar'); bar.max = tasks.length; bar.value = doneCount;
        pw.append(cap, bar); content.append(pw);
      }
      const platformUrl = safeExternalUrl(work.open_url) || safeExternalUrl(work.url) || safeExternalUrl(work.platform_url) ||
        safeExternalUrl(location.origin + '/homework/' + (work.assignment_id || work.id || ''));
      content.append(button('Открыть на платформе', () => openExternalUrl(platformUrl), 'primary full', 'external'));
      return;
    }
    const state = {version:work.version,dirty:{},inflight:null,timer:null,
      values:new Map(tasks.map(t => [String(t.id),t.value ?? '']))};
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
    const c = $('content');
    const stack = el('div', 'settings-stack');

    function makeSection(title, note) {
      const sec = el('div', 'settings-section');
      sec.append(el('div', 'ios-group-title', title));
      const group = el('section', 'ios-group');
      sec.append(group);
      if (note) sec.append(el('p', 'ios-group-note', note));
      return {sec, group};
    }

    // 1. Delivery & Quiet hours
    const delivery = data.delivery || {};
    const {sec: delSec, group: delGroup} = makeSection('Доставка уведомлений');
    const enRow = el('div', 'ios-row');
    const enCopy = el('span', 'ios-row-copy');
    enCopy.append(el('strong', '', 'Уведомления в Telegram'), el('small', '', delivery.enabled ? 'Включено' : 'Выключено'));
    const enSw = iosSwitch(!!delivery.enabled, async input => {
      input.disabled = true;
      try {
        await command('notification.schedule', {
          enabled: input.checked,
          quiet_start: qSw.input.checked ? Number(start.value) : null,
          quiet_end: qSw.input.checked ? Number(end.value) : null,
        });
        enCopy.lastChild.textContent = input.checked ? 'Включено' : 'Выключено';
        toast('Сохранено');
      } catch (err) { input.checked = !input.checked; toast(messageFor(err)); }
      finally { input.disabled = false; }
    }, 'Уведомления в Telegram');
    enRow.append(iconBoxTone('notifications', 'lilac'), enCopy, enSw.wrap);
    delGroup.append(enRow);

    const qRow = el('div', 'ios-row');
    const qCopy = el('span', 'ios-row-copy');
    const qInit = delivery.quiet_start != null && delivery.quiet_end != null;
    qCopy.append(el('strong', '', 'Тихие часы'), el('small', '', qInit ? `С ${delivery.quiet_start}:00 до ${delivery.quiet_end}:00 МСК` : 'Выключено'));
    const qTimes = el('div', 'settings-form-pad');
    const [startWrap, start] = field('Начало (час МСК)', 'number', String(delivery.quiet_start ?? 22));
    const [endWrap, end] = field('Окончание (час МСК)', 'number', String(delivery.quiet_end ?? 8));
    for (const inp of [start, end]) { inp.min = 0; inp.max = 23; inp.step = 1; inp.required = true; }
    const saveQuiet = button('Сохранить тихие часы', async () => {
      if (start.value === end.value) { toast('Начало и окончание должны различаться'); return; }
      saveQuiet.disabled = true;
      try {
        await command('notification.schedule', {enabled: enSw.input.checked, quiet_start: Number(start.value), quiet_end: Number(end.value)});
        qCopy.lastChild.textContent = `С ${start.value}:00 до ${end.value}:00 МСК`;
        toast('Тихие часы сохранены');
      } catch (err) { toast(messageFor(err)); }
      finally { saveQuiet.disabled = false; }
    }, 'secondary full');
    qTimes.append(startWrap, endWrap, saveQuiet);
    qTimes.hidden = !qInit;
    const qSw = iosSwitch(qInit, async input => {
      qTimes.hidden = !input.checked;
      if (!input.checked) {
        input.disabled = true;
        try {
          await command('notification.schedule', {enabled: enSw.input.checked, quiet_start: null, quiet_end: null});
          qCopy.lastChild.textContent = 'Выключено';
          toast('Тихие часы выключены');
        } catch (err) { input.checked = true; qTimes.hidden = false; toast(messageFor(err)); }
        finally { input.disabled = false; }
      }
    }, 'Тихие часы');
    qRow.append(iconBoxTone('clock', 'butter'), qCopy, qSw.wrap);
    delGroup.append(qRow, qTimes);
    stack.append(delSec);

    // 2. Notification Categories (single grouped card with iOS switches, zero emojis, zero Enable/Disable pairs)
    const categoryMeta = new Map();
    const catGlyphs = {lessons:['schedule','sky'], homework:['homework','lilac'], billing:['finance','butter'], family:['children','mint'], general:['star','lilac'], system:['shield','rose'], broadcast:['notifications','sky']};
    const categories = data.categories || [];
    if (categories.length) {
      const {sec: catSec, group: catGroup} = makeSection(
        'Категории уведомлений',
        'Управляются только необязательные уведомления выбранной роли.'
      );
      function refreshCategoryCounts() {
        for (const [category, info] of categoryMeta) {
          const prefs = (data.preferences || []).filter(p => p.category === category && p.editable);
          const onCount = prefs.filter(p => p.enabled).length;
          info.sub.textContent = prefs.length ? (onCount > 0 ? `Включено · ${onCount} из ${prefs.length}` : 'Выключено') : 'Всегда включено';
          if (info.input) info.input.checked = onCount > 0;
        }
      }
      categories.forEach(category => {
        const rowNode = el('div', 'ios-row');
        const [glyph, tone] = catGlyphs[category.category] || ['notifications', 'lilac'];
        const copy = el('span', 'ios-row-copy');
        const sub = el('small', '', '');
        copy.append(el('strong', '', stripEmoji(category.title)), sub);
        const prefs = (data.preferences || []).filter(p => p.category === category.category && p.editable);
        const anyOn = prefs.some(p => p.enabled);
        const sw = iosSwitch(anyOn, async input => {
          input.disabled = true;
          try {
            await command('notification.category', {category: category.category, enabled: input.checked});
            (data.preferences || []).filter(p => p.category === category.category && p.editable).forEach(p => { p.enabled = input.checked; });
            refreshCategoryCounts();
            toast('Категория сохранена');
          } catch (err) {
            input.checked = !input.checked;
            toast(messageFor(err));
          } finally { input.disabled = false; }
        }, stripEmoji(category.title));
        categoryMeta.set(category.category, {sub, input: sw.input});
        rowNode.append(iconBoxTone(glyph, tone), copy, sw.wrap);
        catGroup.append(rowNode);
      });
      refreshCategoryCounts();
      stack.append(catSec);
    }

    // 3. Telegram Priorities (iOS switches)
    const priorityLabels = {urgent:'Срочные', normal:'Обычные', informational:'Информационные', analytics:'Аналитические', motivational:'Мотивационные'};
    const activePriorities = Object.keys(priorityLabels).filter(p => p in (data.priorities || {}));
    if (activePriorities.length) {
      const {sec: prSec, group: prGroup} = makeSection(
        'Приоритеты Telegram',
        'Критические системные уведомления не отключаются.'
      );
      activePriorities.forEach(priority => {
        const rowNode = el('div', 'ios-row');
        const copy = el('span', 'ios-row-copy');
        copy.append(el('strong', '', priorityLabels[priority]));
        const sw = iosSwitch(data.priorities[priority], async input => {
          input.disabled = true;
          try { await command('notification.priority', {priority, enabled: input.checked}); toast('Приоритет сохранён'); }
          catch (err) { input.checked = !input.checked; toast(messageFor(err)); }
          finally { input.disabled = false; }
        }, priorityLabels[priority]);
        rowNode.append(copy, sw.wrap);
        prGroup.append(rowNode);
      });
      stack.append(prSec);
    }

    // 4. Timezone (styled select with Russian city names — zero "IANA" text)
    const TZ_OPTIONS = [
      ['Europe/Kaliningrad', 'Калининград (UTC+2)'],
      ['Europe/Moscow', 'Москва (UTC+3)'],
      ['Europe/Samara', 'Самара (UTC+4)'],
      ['Asia/Yekaterinburg', 'Екатеринбург (UTC+5)'],
      ['Asia/Omsk', 'Омск (UTC+6)'],
      ['Asia/Novosibirsk', 'Новосибирск (UTC+7)'],
      ['Asia/Tomsk', 'Томск (UTC+7)'],
      ['Asia/Krasnoyarsk', 'Красноярск (UTC+7)'],
      ['Asia/Irkutsk', 'Иркутск (UTC+8)'],
      ['Asia/Yakutsk', 'Якутск (UTC+9)'],
      ['Asia/Vladivostok', 'Владивосток (UTC+10)'],
    ];
    const currentTz = home?.timezone || 'Europe/Moscow';
    const {sec: tzSec, group: tzGroup} = makeSection('Часовой пояс');
    const tzPad = el('div', 'settings-form-pad');
    const tzWrap = el('label', 'field');
    tzWrap.append(el('span', '', 'Ваш регион'));
    const tzSelect = el('select');
    const hasCurrent = TZ_OPTIONS.some(([val]) => val === currentTz);
    if (!hasCurrent) {
      const opt = el('option', '', currentTz); opt.value = currentTz; tzSelect.append(opt);
    }
    TZ_OPTIONS.forEach(([val, lbl]) => {
      const opt = el('option', '', lbl); opt.value = val; tzSelect.append(opt);
    });
    tzSelect.value = currentTz;
    tzWrap.append(tzSelect);
    const tzSave = button('Сохранить часовой пояс', async () => {
      tzSave.disabled = true;
      try {
        await command('timezone.update', {timezone: tzSelect.value, confirmed: true});
        await loadHome();
        toast('Сохранено');
      } catch (err) { toast(messageFor(err)); }
      finally { tzSave.disabled = tzSelect.value === (home?.timezone || currentTz); }
    }, 'secondary full');
    tzSave.disabled = true;
    tzSelect.addEventListener('change', () => { tzSave.disabled = tzSelect.value === (home?.timezone || currentTz); });
    tzPad.append(tzWrap, tzSave);
    tzGroup.append(tzPad);
    stack.append(tzSec);

    // 5. Digest Schedule (single grouped card, no nested borders)
    const digestsList = data.digests || [];
    if (digestsList.length) {
      const {sec: dgSec, group: dgGroup} = makeSection('Расписание сводок');
      const labels = {morning:'Утренний план', evening:'Итоги дня', weekly:'Сводка за неделю'};
      const days = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
      digestsList.forEach(pref => {
        const block = el('div', 'ios-row-stack');
        const head = el('div', 'ios-row-head');
        let weekday = pref.weekday;
        const [timeWrap, time] = field('Время отправки', 'time', pref.time);
        time.required = true;
        const saveBtn = button('Сохранить', async () => {
          saveBtn.disabled = true;
          try {
            await command('digest.preference', {period: pref.period, time: time.value, weekday, enabled: sw.input.checked});
            pref.time = time.value; pref.weekday = weekday; pref.enabled = sw.input.checked;
            toast('Расписание сохранено');
          } catch (err) { toast(messageFor(err)); saveBtn.disabled = false; }
        }, 'secondary full');
        saveBtn.disabled = true;
        const markDirty = () => {
          saveBtn.disabled = (time.value === pref.time && weekday === pref.weekday && sw.input.checked === !!pref.enabled);
        };
        const sw = iosSwitch(pref.enabled, async input => {
          timeWrap.hidden = !input.checked;
          if (dayPicker) dayPicker.hidden = !input.checked;
          markDirty();
          if (!input.checked) {
            input.disabled = true;
            try {
              await command('digest.preference', {period: pref.period, time: time.value, weekday, enabled: false});
              pref.enabled = false; saveBtn.disabled = true;
              toast('Сводка выключена');
            } catch (err) { input.checked = true; timeWrap.hidden = false; if (dayPicker) dayPicker.hidden = false; toast(messageFor(err)); }
            finally { input.disabled = false; }
          }
        }, labels[pref.period] || pref.period);
        head.append(el('strong', '', labels[pref.period] || pref.period), sw.wrap);
        let dayPicker = null;
        if (pref.period === 'weekly') {
          dayPicker = el('div', 'pills');
          days.forEach((day, i) => {
            const b = button(day, () => {
              weekday = i;
              dayPicker.querySelectorAll('button').forEach((x, j) => x.setAttribute('aria-pressed', String(i === j)));
              markDirty();
            }, 'pill');
            b.setAttribute('aria-pressed', String(i === weekday));
            dayPicker.append(b);
          });
          dayPicker.hidden = !pref.enabled;
        }
        timeWrap.hidden = !pref.enabled;
        time.addEventListener('input', markDirty);
        block.append(head, timeWrap);
        if (dayPicker) block.append(dayPicker);
        block.append(saveBtn);
        dgGroup.append(block);
      });
      stack.append(dgSec);
    }

    // 6. Reminder frequency (iOS switches)
    const reminderKinds = new Set(['lesson_reminder_30','lesson_reminder_60','assignment_deadline_24h','assignment_deadline_1h','personal_task_due']);
    const reminderPrefs = (data.preferences || []).filter(p => reminderKinds.has(p.kind));
    if (reminderPrefs.length) {
      const {sec: remSec, group: remGroup} = makeSection(
        'Частота напоминаний',
        'Работает, когда включены общие напоминания об уроках и сроках.'
      );
      reminderPrefs.forEach(pref => {
        const rowNode = el('div', 'ios-row');
        const copy = el('span', 'ios-row-copy');
        copy.append(el('strong', '', stripEmoji(pref.title)));
        const sw = iosSwitch(pref.enabled, async input => {
          input.disabled = true;
          try { await command('notification.preference', {kind: pref.kind, enabled: input.checked}); pref.enabled = input.checked; toast('Сохранено'); }
          catch (err) { input.checked = !input.checked; toast(messageFor(err)); }
          finally { input.disabled = !pref.editable; }
        }, stripEmoji(pref.title));
        sw.input.disabled = !pref.editable;
        rowNode.append(copy, sw.wrap);
        remGroup.append(rowNode);
      });
      stack.append(remSec);
    }

    // 7. Active Sessions
    const {sec: sesSec, group: sesGroup} = makeSection('Активные сессии');
    (data.sessions || []).forEach(s => {
      const r = button('', () => confirmAction('Отозвать сессию?', async () => {
        await api('session/revoke', {action: 'selected', session_id: s.session_id});
        sheetClose(); toast('Сессия отозвана'); render();
      }), 'ios-row');
      const copy = el('span', 'ios-row-copy');
      copy.append(el('strong', '', 'Сессия Telegram'), el('small', '', dateText(s.created_at * 1000)));
      r.append(iconBoxTone('user', 'sky'), copy, icon('right'));
      sesGroup.append(r);
    });
    const logoutRow = button('Выйти из всех сессий', () => confirmAction('Завершить все сессии?', async () => {
      await api('session/revoke', {action: 'all'});
      token = ''; sessionStorage.removeItem('boo_tg_session');
      sheetClose(); fail(new Error('invalid_session'));
    }), 'ios-row');
    logoutRow.style.color = 'var(--rose-ink)';
    logoutRow.style.fontWeight = '600';
    sesGroup.append(logoutRow);
    stack.append(sesSec);

    c.append(stack);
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
