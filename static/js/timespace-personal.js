(() => {
  const root = document.getElementById('timespace-personal');
  if (!root) return;
  const base = '/api/timespace';
  const timezone = root.dataset.timezone || window.BooTimezone?.getViewerTz?.() || 'Europe/Moscow';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const $ = (selector) => root.querySelector(selector);
  const state = { calendars: [], items: [], tasks: [], weekStart: null, calendarRange: null, nextCalendarOffset: null, calendarCapped: false, nextTasksOffset: null, tasksCapped: false };
  const requestKey = (form) => form.dataset.idempotencyKey || (form.dataset.idempotencyKey = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`));
  const calendarColors = { blue: 'bg-blue-500', indigo: 'bg-indigo-500', violet: 'bg-violet-500', emerald: 'bg-emerald-500', amber: 'bg-amber-500', rose: 'bg-rose-500', cyan: 'bg-cyan-500' };

  function message(text, isError = false) {
    const node = $('#ts-message');
    node.textContent = text;
    node.className = `mt-3 rounded-xl px-3 py-2 text-sm ${isError ? 'bg-rose-50 text-rose-800' : 'bg-emerald-50 text-emerald-800'}`;
  }

  async function api(path, method = 'GET', payload = null) {
    const outgoing = payload ? { ...payload } : null;
    const idempotencyKey = outgoing?.idempotency_key;
    if (outgoing) delete outgoing.idempotency_key;
    const response = await fetch(path.startsWith('/api/') ? path : `${base}${path}`, {
      method,
      credentials: 'same-origin',
      headers: { ...(outgoing ? { 'Content-Type': 'application/json' } : {}), ...(method !== 'GET' ? { 'X-CSRFToken': csrf } : {}), ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}) },
      body: outgoing ? JSON.stringify(outgoing) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.success === false) throw new Error(data.error || `Ошибка запроса (${response.status})`);
    return data;
  }

  function localISODate(date) {
    return date.toISOString().slice(0, 10);
  }

  function civilDate(value) {
    const [year, month, day] = String(value || '').split('-').map(Number);
    return new Date(Date.UTC(year, month - 1, day, 12));
  }

  function isoDateForTimezone(date, zone) {
    const parts = new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(date);
    const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
    return `${values.year}-${values.month}-${values.day}`;
  }

  function interval() {
    const today = civilDate(isoDateForTimezone(new Date(), timezone));
    const monday = new Date(today);
    monday.setUTCDate(monday.getUTCDate() - ((monday.getUTCDay() + 6) % 7));
    const sunday = new Date(monday);
    sunday.setUTCDate(sunday.getUTCDate() + 6);
    state.weekStart = monday;
    return { start: localISODate(monday), end: localISODate(sunday) };
  }

  function option(node, value, label) {
    const el = document.createElement('option');
    el.value = value;
    el.textContent = label;
    node.append(el);
  }

  function refreshCalendarControls() {
    const host = $('#ts-calendars');
    host.replaceChildren();
    root.querySelectorAll('.ts-calendar-select').forEach((select) => {
      const keep = select.value;
      select.replaceChildren();
      option(select, '', 'Личное пространство');
      state.calendars.filter((calendar) => !calendar.archived).forEach((calendar) => option(select, calendar.id, calendar.name));
      if (keep && [...select.options].some((item) => item.value === keep)) select.value = keep;
    });
    if (!state.calendars.length) {
      const empty = document.createElement('span');
      empty.className = 'text-sm text-slate-500';
      empty.textContent = 'Создайте календарь, чтобы начать.';
      host.append(empty);
      return;
    }
    state.calendars.filter((calendar) => !calendar.archived).forEach((calendar) => {
      const chip = document.createElement('label');
      chip.className = 'inline-flex cursor-pointer items-center gap-2 rounded-full border border-slate-200 bg-white px-3 py-1.5 text-sm font-semibold text-slate-700';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = calendar.is_visible;
      checkbox.setAttribute('aria-label', `Показывать календарь ${calendar.name}`);
      checkbox.addEventListener('change', async () => {
        try { await api(`/calendars/${calendar.id}`, 'PATCH', { is_visible: checkbox.checked }); await load(); }
        catch (error) { checkbox.checked = !checkbox.checked; message(error.message, true); }
      });
      const dot = document.createElement('span');
      dot.className = `h-2.5 w-2.5 rounded-full ${calendarColors[calendar.color_token] || 'bg-slate-500'}`;
      chip.append(checkbox, dot, document.createTextNode(calendar.name));
      host.append(chip);
    });
  }

  function displayTime(item) {
    const temporal = item.temporal || {};
    if (temporal.kind === 'all_day') return `${temporal.start_date} · весь день`;
    if (temporal.kind === 'date_only') return `${temporal.date} · без времени`;
    const stamp = temporal.start_at || temporal.at;
    if (!stamp) return 'Без даты';
    if (!temporal.end_at) return window.BooTimezone?.formatZonedTime(stamp, timezone) || 'Время не задано';
    return window.BooTimezone?.formatZonedTimeRange(stamp, temporal.end_at, timezone) || 'Время не задано';
  }

  function makeAction(label, callback, tone = 'neutral') {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.className = `rounded-lg border px-2.5 py-1.5 text-xs font-bold ${tone === 'danger' ? 'border-rose-200 text-rose-700 hover:bg-rose-50' : 'border-slate-200 text-slate-700 hover:bg-slate-50'}`;
    button.addEventListener('click', callback);
    return button;
  }

  function openAnchoredPopover(trigger, popover, fallbackHeight) {
    const rect = trigger.getBoundingClientRect();
    if (typeof popover.showPopover === 'function') {
      popover.showPopover();
      const dialogFooterTop = trigger.closest('dialog')?.querySelector('.ts-dialog__actions')?.getBoundingClientRect().top;
      const bottomBoundary = Number.isFinite(dialogFooterTop) ? Math.min(window.innerHeight, dialogFooterTop) : window.innerHeight;
      popover.dataset.open = 'true';
      const availableTop = Math.max(12, rect.top - 12);
      const availableBottom = Math.max(12, bottomBoundary - rect.bottom - 12);
      const naturalHeight = Math.min(popover.scrollHeight || fallbackHeight, Math.min(320, window.innerHeight - 24));
      const opensUp = availableBottom < naturalHeight && availableTop > availableBottom;
      const room = Math.max(120, opensUp ? availableTop : availableBottom);
      const maxHeight = Math.min(320, room, window.innerHeight - 24);
      const measuredHeight = Math.min(popover.scrollHeight || fallbackHeight, maxHeight);
      const width = Math.min(Math.max(rect.width, 220), window.innerWidth - 24);
      const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
      const top = opensUp
        ? Math.max(12, rect.top - measuredHeight - 8)
        : Math.min(window.innerHeight - measuredHeight - 12, rect.bottom + 8);
      popover.style.width = `${width}px`;
      popover.style.maxHeight = `${maxHeight}px`;
      popover.style.left = `${left}px`;
      popover.style.top = `${top}px`;
      return;
    }
    popover.hidden = false;
    popover.dataset.open = 'true';
    popover.classList.toggle('opens-up', window.innerHeight - rect.bottom < fallbackHeight);
  }

  function closeAnchoredPopover(trigger, popover) {
    if (typeof popover.hidePopover === 'function' && popover.dataset.open === 'true') popover.hidePopover();
    else popover.hidden = true;
    popover.dataset.open = 'false';
    trigger.setAttribute('aria-expanded', 'false');
  }

  function makeDateControl(initial = '') {
    const wrap = document.createElement('div');
    wrap.className = 'ts-date-control';
    const input = document.createElement('input');
    input.type = 'text'; input.inputMode = 'numeric'; input.placeholder = 'ГГГГ-ММ-ДД';
    input.pattern = '\\d{4}-\\d{2}-\\d{2}'; input.value = initial;
    input.setAttribute('aria-label', 'Дата в формате год-месяц-день');
    const trigger = document.createElement('button'); trigger.type = 'button'; trigger.textContent = 'Открыть календарь';
    trigger.className = 'ts-picker-trigger'; trigger.setAttribute('aria-haspopup', 'dialog'); trigger.setAttribute('aria-expanded', 'false');
    const popover = document.createElement('div'); popover.className = 'ts-date-popover';
    popover.setAttribute('popover', 'auto'); popover.setAttribute('role', 'dialog'); popover.setAttribute('aria-label', 'Календарь выбора даты');
    if (typeof popover.showPopover !== 'function') popover.hidden = true;
    let view = /^\d{4}-\d{2}-\d{2}$/.test(initial) ? civilDate(initial) : civilDate(isoDateForTimezone(new Date(), timezone));
    view.setUTCDate(1);
    const render = () => {
      popover.replaceChildren();
      const head = document.createElement('div'); head.className = 'ts-date-head';
      const prev = document.createElement('button'); prev.type = 'button'; prev.textContent = '‹'; prev.setAttribute('aria-label', 'Предыдущий месяц');
      const next = document.createElement('button'); next.type = 'button'; next.textContent = '›'; next.setAttribute('aria-label', 'Следующий месяц');
      const month = document.createElement('strong'); month.textContent = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(view);
      prev.onclick = () => { view.setUTCMonth(view.getUTCMonth() - 1); render(); prev.focus(); };
      next.onclick = () => { view.setUTCMonth(view.getUTCMonth() + 1); render(); next.focus(); };
      head.append(prev, month, next); popover.append(head);
      const grid = document.createElement('div'); grid.className = 'ts-date-grid'; grid.setAttribute('role', 'grid');
      ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].forEach((name) => { const cell = document.createElement('span'); cell.textContent = name; cell.setAttribute('aria-hidden', 'true'); grid.append(cell); });
      const offset = (view.getUTCDay() + 6) % 7;
      const first = new Date(Date.UTC(view.getUTCFullYear(), view.getUTCMonth(), 1 - offset, 12));
      for (let index = 0; index < 42; index += 1) {
        const day = new Date(first); day.setUTCDate(first.getUTCDate() + index);
        const dateValue = localISODate(day);
        const button = document.createElement('button'); button.type = 'button'; button.textContent = String(day.getUTCDate());
        button.dataset.date = dateValue;
        button.setAttribute('role', 'gridcell'); button.setAttribute('aria-label', new Intl.DateTimeFormat('ru-RU', { dateStyle: 'full', timeZone: 'UTC' }).format(day));
        if (day.getUTCMonth() !== view.getUTCMonth()) button.classList.add('is-outside');
        if (dateValue === input.value) { button.classList.add('is-selected'); button.setAttribute('aria-selected', 'true'); }
        button.onclick = () => { input.value = dateValue; input.dispatchEvent(new Event('input', { bubbles: true })); closeAnchoredPopover(trigger, popover); trigger.focus(); };
        grid.append(button);
      }
      popover.append(grid);
    };
    render();
    popover.addEventListener('toggle', (event) => { popover.dataset.open = String(event.newState === 'open'); trigger.setAttribute('aria-expanded', popover.dataset.open); });
    trigger.onclick = () => {
      const open = popover.dataset.open === 'true';
      if (open) closeAnchoredPopover(trigger, popover);
      else { trigger.setAttribute('aria-expanded', 'true'); openAnchoredPopover(trigger, popover, 350); (popover.querySelector('.is-selected') || popover.querySelector('button'))?.focus(); }
    };
    popover.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') { event.stopPropagation(); closeAnchoredPopover(trigger, popover); trigger.focus(); return; }
      const dayButton = event.target.closest('[data-date]');
      if (!dayButton) return;
      const steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
      let step = steps[event.key];
      if (event.key === 'Home') step = -((civilDate(dayButton.dataset.date).getUTCDay() + 6) % 7);
      if (event.key === 'End') step = 6 - ((civilDate(dayButton.dataset.date).getUTCDay() + 6) % 7);
      if (!Number.isInteger(step)) return;
      event.preventDefault();
      const nextDate = civilDate(dayButton.dataset.date);
      nextDate.setUTCDate(nextDate.getUTCDate() + step);
      const nextKey = localISODate(nextDate);
      let nextButton = popover.querySelector(`[data-date="${nextKey}"]`);
      if (!nextButton) {
        view = new Date(nextDate); view.setUTCDate(1); render();
        nextButton = popover.querySelector(`[data-date="${nextKey}"]`);
      }
      nextButton?.focus();
    });
    wrap.append(input, trigger, popover);
    input._timespaceWrapper = wrap;
    return input;
  }

  function makeTimeControl(initial = '') {
    const wrap = document.createElement('div'); wrap.className = 'ts-time-control';
    const input = document.createElement('input'); input.type = 'text'; input.inputMode = 'numeric'; input.placeholder = 'ЧЧ:ММ';
    input.pattern = '(?:[01]\\d|2[0-3]):[0-5]\\d'; input.value = initial; input.setAttribute('aria-label', 'Время в формате часы и минуты');
    const slots = document.createElement('div'); slots.className = 'ts-time-slots'; slots.setAttribute('aria-label', 'Быстрый выбор времени');
    ['08:00', '09:00', '12:00', '15:00', '18:00', '20:00'].forEach((value) => {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = value;
      button.onclick = () => { input.value = value; input.focus(); };
      slots.append(button);
    });
    wrap.append(input, slots); input._timespaceWrapper = wrap; return input;
  }

  function makeTimezoneControl(initial = '') {
    const wrap = document.createElement('div'); wrap.className = 'ts-timezone-control';
    const input = document.createElement('input'); input.type = 'text'; input.name = 'timezone';
    input.autocomplete = 'off'; input.spellcheck = false; input.value = initial;
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list'); input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-label', 'Часовой пояс IANA');
    const popover = document.createElement('div'); popover.className = 'ts-dropdown__menu ts-timezone-menu';
    popover.setAttribute('popover', 'auto'); popover.setAttribute('role', 'listbox');
    popover.id = `timespace-timezone-options-${crypto.randomUUID()}`; input.setAttribute('aria-controls', popover.id);
    if (typeof popover.showPopover !== 'function') popover.hidden = true;
    const names = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [
      'Asia/Almaty', 'Asia/Novosibirsk', 'Asia/Tokyo', 'Asia/Yekaterinburg', 'Europe/Berlin',
      'Europe/London', 'Europe/Moscow', 'America/Los_Angeles', 'America/New_York', 'UTC',
    ];
    const timezones = [...new Set([...names, 'UTC', 'Etc/UTC', initial].filter(Boolean))].sort((a, b) => a.localeCompare(b));
    let choices = [];
    const renderChoices = () => {
      popover.replaceChildren(); choices = [];
      const needle = input.value.trim().toLocaleLowerCase();
      const matches = timezones.filter((name) => name.toLocaleLowerCase().includes(needle)).slice(0, 18);
      if (!matches.length) {
        const empty = document.createElement('p'); empty.className = 'ts-timezone-empty'; empty.textContent = 'Не найдено. Можно указать любой IANA идентификатор.'; popover.append(empty); return;
      }
      matches.forEach((name) => {
        const choice = document.createElement('button'); choice.type = 'button'; choice.setAttribute('role', 'option');
        choice.setAttribute('aria-selected', String(name === input.value)); choice.textContent = name; choice.dataset.value = name;
        choice.onclick = () => {
          input.value = name; input.dispatchEvent(new Event('input', { bubbles: true }));
          closeAnchoredPopover(input, popover); input.focus({ preventScroll: true });
        };
        choices.push(choice); popover.append(choice);
      });
    };
    const openMatches = (focusFirst = false) => {
      renderChoices();
      if (typeof popover.showPopover === 'function') openAnchoredPopover(input, popover, 280);
      else popover.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      if (focusFirst) choices[0]?.focus();
    };
    popover.addEventListener('toggle', (event) => input.setAttribute('aria-expanded', String(event.newState === 'open')));
    input.addEventListener('input', () => openMatches(false));
    input.addEventListener('focus', () => { if (!popover.dataset.open || popover.dataset.open === 'false') renderChoices(); });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') { event.preventDefault(); openMatches(true); }
      if (event.key === 'Escape' && popover.dataset.open === 'true') { event.stopPropagation(); closeAnchoredPopover(input, popover); }
    });
    popover.addEventListener('keydown', (event) => {
      const index = choices.indexOf(document.activeElement);
      if (event.key === 'Escape') { event.preventDefault(); closeAnchoredPopover(input, popover); input.focus({ preventScroll: true }); }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault(); choices[(index + (event.key === 'ArrowDown' ? 1 : choices.length - 1)) % choices.length]?.focus();
      }
      if (event.key.length === 1 && /^[a-z0-9_+/-]$/i.test(event.key)) { event.preventDefault(); input.focus(); input.value += event.key; input.dispatchEvent(new Event('input', { bubbles: true })); }
    });
    wrap.append(input, popover); input._timespaceWrapper = wrap; return input;
  }

  function makeDropdown(field) {
    const wrap = document.createElement('div'); wrap.className = 'ts-dropdown';
    const input = document.createElement('input'); input.type = 'hidden'; input.name = field.name; input.value = field.value ?? '';
    const trigger = document.createElement('button'); trigger.type = 'button'; trigger.className = 'ts-dropdown__trigger';
    trigger.setAttribute('aria-haspopup', 'listbox'); trigger.setAttribute('aria-expanded', 'false');
    const popover = document.createElement('div'); popover.className = 'ts-dropdown__menu'; popover.setAttribute('role', 'listbox'); popover.setAttribute('popover', 'auto');
    if (typeof popover.showPopover !== 'function') popover.hidden = true;
    const choices = [];
    field.options.forEach(([value, text]) => {
      const choice = document.createElement('button'); choice.type = 'button'; choice.setAttribute('role', 'option');
      choice.textContent = text; choice.dataset.value = value; choices.push(choice);
      choice.onclick = () => { input.value = value; input.dispatchEvent(new Event('input', { bubbles: true })); trigger.textContent = text; choices.forEach((item) => item.setAttribute('aria-selected', String(item === choice))); closeAnchoredPopover(trigger, popover); trigger.focus(); };
      popover.append(choice);
    });
    const selected = choices.find((choice) => choice.dataset.value === String(input.value)) || choices[0];
    if (selected) { trigger.textContent = selected.textContent; selected.setAttribute('aria-selected', 'true'); if (!input.value) input.value = selected.dataset.value; }
    popover.addEventListener('toggle', (event) => { popover.dataset.open = String(event.newState === 'open'); trigger.setAttribute('aria-expanded', popover.dataset.open); });
    const openMenu = () => { trigger.setAttribute('aria-expanded', 'true'); openAnchoredPopover(trigger, popover, 220); (choices.find((choice) => choice.dataset.value === input.value) || choices[0])?.focus(); };
    trigger.onclick = () => { if (popover.dataset.open === 'true') closeAnchoredPopover(trigger, popover); else openMenu(); };
    trigger.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); openMenu(); }
    });
    popover.addEventListener('keydown', (event) => {
      const index = choices.indexOf(document.activeElement);
      if (event.key === 'Escape') { event.preventDefault(); closeAnchoredPopover(trigger, popover); trigger.focus(); }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); choices[(index + (event.key === 'ArrowDown' ? 1 : choices.length - 1)) % choices.length]?.focus(); }
    });
    wrap.append(input, trigger, popover); input._timespaceWrapper = wrap; return input;
  }

  function openEditor({ title, description = '', fields = [], submitLabel = 'Сохранить', danger = false, renderExtra = null, onSubmit }) {
    const dialog = document.getElementById('ts-dialog');
    const form = document.getElementById('ts-dialog-form');
    const host = document.getElementById('ts-dialog-fields');
    const extra = document.getElementById('ts-dialog-extra');
    const submit = document.getElementById('ts-dialog-submit');
    const errorNode = document.getElementById('ts-dialog-error');
    const returnFocus = document.activeElement;
    host.replaceChildren();
    extra.replaceChildren();
    errorNode.hidden = true;
    errorNode.textContent = '';
    document.getElementById('ts-dialog-title').textContent = title;
    document.getElementById('ts-dialog-description').textContent = description;
    submit.textContent = submitLabel;
    submit.disabled = false;
    submit.dataset.danger = String(danger);
    const controls = {};
    const fieldLabels = {};
    fields.forEach((field) => {
      const label = document.createElement('label');
      label.className = 'ts-dialog__field';
      label.textContent = field.label;
      if (field.condition) label.dataset.condition = field.condition;
      let input;
      if (field.type === 'timespace-date') input = makeDateControl(field.value ?? '');
      else if (field.type === 'timespace-time') input = makeTimeControl(field.value ?? '');
      else if (field.type === 'timespace-timezone') input = makeTimezoneControl(field.value ?? '');
      else if (field.options && field.type === 'custom-select') input = makeDropdown(field);
      else {
        input = document.createElement(field.options ? 'select' : field.type === 'textarea' ? 'textarea' : 'input');
        if (!field.options && field.type !== 'textarea') input.type = field.type || 'text';
        input.value = field.value ?? '';
        if (field.options) field.options.forEach(([value, text]) => option(input, value, text));
      }
      input.name = field.name;
      input.required = Boolean(field.required);
      if (field.required && field.type === 'custom-select') input.dataset.requiredChoice = 'true';
      if (field.maxLength) input.maxLength = field.maxLength;
      if (field.min) input.min = field.min;
      if (field.step) input.step = field.step;
      if (field.inputMode) input.inputMode = field.inputMode;
      if (field.placeholder) input.placeholder = field.placeholder;
      controls[field.name] = input;
      fieldLabels[field.name] = label;
      label.append(input._timespaceWrapper || input);
      host.append(label);
    });
    const syncConditionalFields = () => {
      const kind = controls.rule_kind?.value || 'absolute';
      const anchor = controls.relative_anchor?.value || '';
      Object.entries(fieldLabels).forEach(([name, label]) => {
        const condition = label.dataset.condition;
        if (!condition) return;
        const visible = condition === 'absolute' ? kind === 'absolute'
          : condition === 'relative' ? kind === 'relative'
            : condition === 'relative-date' ? kind === 'relative' && anchor === 'date'
              : condition === 'relative-offset' ? kind === 'relative' && anchor !== 'date'
                : condition === 'absolute-or-relative-date' ? kind === 'absolute' || (kind === 'relative' && anchor === 'date')
                : condition === 'standalone-absolute' ? kind === 'absolute'
                  : condition === 'quiet-enabled' ? controls.enabled?.value === 'true'
                  : condition === 'snooze-custom' ? controls.mode?.value === 'custom'
                  : true;
        label.hidden = !visible;
        controls[name].required = visible && Boolean(fields.find((field) => field.name === name)?.required);
      });
    };
    Object.values(controls).forEach((input) => { input.addEventListener('input', syncConditionalFields); input.addEventListener('change', syncConditionalFields); });
    syncConditionalFields();
    if (renderExtra) renderExtra(extra);
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        dialog.close();
        if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true });
        resolve(value);
      };
      dialog.addEventListener('close', () => {
        if (!settled) {
          settled = true;
          if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true });
          resolve(null);
        }
      }, { once: true });
      document.getElementById('ts-dialog-close').onclick = () => finish(null);
      document.getElementById('ts-dialog-cancel').onclick = () => finish(null);
      form.onsubmit = async (event) => {
        event.preventDefault();
        const missingChoice = Object.entries(controls).find(([name, input]) => input.dataset.requiredChoice === 'true' && !input.value);
        if (missingChoice) {
          errorNode.textContent = 'Выберите значение в поле «' + (fields.find((field) => field.name === missingChoice[0])?.label || '') + '».';
          errorNode.hidden = false;
          missingChoice[1]._timespaceWrapper?.querySelector('button')?.focus();
          return;
        }
        if (!form.reportValidity()) return;
        submit.disabled = true;
        submit.textContent = 'Сохраняю…';
        errorNode.hidden = true;
        try {
          const values = Object.fromEntries(Object.entries(controls).map(([name, input]) => [name, input.value]));
          const result = await onSubmit(values);
          finish(result ?? true);
        } catch (error) {
          errorNode.textContent = error.message || 'Не удалось сохранить изменения.';
          errorNode.hidden = false;
          const liveMessage = document.getElementById('ts-message');
          liveMessage.textContent = errorNode.textContent;
          liveMessage.className = 'mt-3 rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-800';
        } finally {
          if (!settled) {
            submit.disabled = false;
            submit.textContent = submitLabel;
          }
        }
      };
      dialog.showModal();
      (Object.values(controls)[0] || submit).focus({ preventScroll: true });
    });
  }

  function confirmAction(title, description, onConfirm) {
    return openEditor({ title, description, submitLabel: 'Подтвердить', danger: true, onSubmit: onConfirm });
  }

  function reminderTarget(item) {
    if (!item || item.type === 'personal_reminder') return { target_type: 'standalone', target_id: null, applies_to: 'single', occurrence_key: null };
    if (item.type === 'official_lesson') return { target_type: 'lesson', target_id: item.source.entity_id };
    if (item.type === 'homework_deadline') return { target_type: 'homework_deadline', target_id: item.source.assignment_id };
    if (item.type === 'personal_event' && item.relations?.series_id) return { target_type: 'personal_series', target_id: item.relations.series_id, applies_to: 'single', occurrence_key: item.occurrence_key };
    if (item.type === 'personal_event') return { target_type: 'personal_event', target_id: item.source.entity_id };
    if (item.type === 'personal_task') return { target_type: 'personal_task', target_id: item.source.entity_id };
    if (item.type === 'planned_task_block') return { target_type: 'planned_task_block', target_id: item.source.entity_id };
    if (item.type === 'study_session') return { target_type: 'study_session', target_id: item.source.entity_id };
    return null;
  }

  function reminderRuleDescription(rule) {
    if (rule.rule.kind === 'absolute') return `${rule.rule.absolute_at ? (window.BooTimezone?.formatZonedTime(rule.rule.absolute_at, timezone) || 'Дата не задана') : 'Дата не задана'} · ${rule.rule.repeat ? 'повторяется' : 'один раз'}`;
    if (rule.rule.anchor === 'date') return `За ${Math.abs(rule.rule.days_offset || 0)} дн. · ${rule.rule.local_time || '09:00'} (${rule.rule.timezone})`;
    const minutes = Math.round(Math.abs(rule.rule.offset_seconds || 0) / 60);
    return `${rule.rule.offset_seconds < 0 ? 'До' : 'После'} ${rule.rule.anchor === 'deadline' ? 'дедлайна' : 'начала'} · ${minutes} мин.`;
  }

  async function openReminderManager(item, editing = null) {
    const target = editing ? {
      target_type: editing.target.type, target_id: editing.target.id,
      occurrence_key: editing.target.occurrence_key, applies_to: editing.target.applies_to,
    } : reminderTarget(item);
    if (!target) return;
    let params = new URLSearchParams({ target_type: target.target_type });
    if (target.target_id !== null && target.target_id !== undefined) params.set('target_id', String(target.target_id));
    if (editing?.target.occurrence_key) params.set('occurrence_key', editing.target.occurrence_key);
    const response = await api(`/reminders?${params}`);
    let rules = response.items || [];
    if (item?.type === 'personal_reminder') rules = rules.filter((row) => row.id === item.source.entity_id);
    const current = editing || null;
    const allDay = item?.temporal?.kind === 'all_day' || item?.temporal?.kind === 'date_only';
    const anchorOptions = [
      ...(allDay ? [['date', 'Локальная дата']] : []),
      ...(item?.type === 'homework_deadline' || item?.metadata?.deadline_at ? [['deadline', 'Дедлайн']] : []),
      ...(!allDay && ['official_lesson', 'personal_event', 'personal_task', 'planned_task_block', 'study_session'].includes(item?.type) ? [['start', 'Начало']] : []),
    ];
    const reminderTimezone = current?.rule.timezone || item?.metadata?.series_timezone || item?.temporal?.timezone || timezone;
    const absoluteLocal = current?.rule.absolute_at ? new Date(current.rule.absolute_at) : new Date(Date.now() + 60 * 60 * 1000);
    const dateDefault = isoDateForTimezone(absoluteLocal, reminderTimezone);
    const timeDefault = current?.rule.absolute_at ? new Intl.DateTimeFormat('en-GB', { timeZone: reminderTimezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(absoluteLocal) : '09:00';
    const fields = [];
    if (target.target_type === 'standalone') fields.push({ name: 'title', label: 'Название напоминания', value: current?.title || '', required: true, maxLength: 200 });
    else fields.push({ name: 'title', label: 'Свое название (необязательно)', value: current?.title || '', maxLength: 200, placeholder: item?.title || 'Напоминание' });
    if (target.target_type === 'personal_series') fields.push({ name: 'applies_to', label: 'Применить к', type: 'custom-select', required: true, value: current?.target.applies_to || 'single', options: [['single', 'Только этот экземпляр'], ['series', 'Каждому экземпляру серии']] });
    const ruleOptions = target.target_type === 'standalone' || !anchorOptions.length
      ? [['absolute', 'В выбранные дату и время']]
      : [['absolute', 'В выбранные дату и время'], ['relative', 'Относительно события']];
    fields.push({ name: 'rule_kind', label: 'Когда напомнить', type: 'custom-select', required: true, value: current?.rule.kind || 'absolute', options: ruleOptions });
    fields.push({ name: 'relative_anchor', label: 'Ориентир', type: 'custom-select', condition: 'relative', required: true, value: current?.rule.anchor || anchorOptions[0]?.[0] || 'start', options: anchorOptions.length ? anchorOptions : [['start', 'Начало'], ['deadline', 'Дедлайн'], ['date', 'Локальная дата']] });
    fields.push({ name: 'local_date', label: 'Дата', type: 'timespace-date', condition: 'absolute-or-relative-date', value: dateDefault, required: true });
    fields.push({ name: 'local_time', label: 'Время', type: 'timespace-time', condition: 'absolute-or-relative-date', value: timeDefault, required: true });
    fields.push({ name: 'fold', label: 'Если местное время повторяется при смене часового пояса', type: 'custom-select', condition: 'absolute-or-relative-date', value: 'auto', options: [['auto', 'Выбрать ранний вариант автоматически'], ['0', 'Первый вариант'], ['1', 'Второй вариант']] });
    fields.push({ name: 'offset_minutes', label: 'Минут до/после начала или дедлайна', type: 'number', condition: 'relative-offset', min: -525600, max: 525600, value: current?.rule.offset_seconds ? String(current.rule.offset_seconds / 60) : '-30' });
    fields.push({ name: 'day_offset', label: 'Дней до/после локальной даты', type: 'number', condition: 'relative-date', min: -366, max: 366, value: String(current?.rule.days_offset ?? -1) });
    fields.push({ name: 'timezone', label: 'Часовой пояс IANA', type: 'timespace-timezone', condition: 'absolute-or-relative-date', value: reminderTimezone, required: true, maxLength: 64 });
    if (target.target_type === 'standalone') fields.push({ name: 'repeat_frequency', label: 'Повтор', type: 'custom-select', condition: 'standalone-absolute', value: current?.rule.repeat?.frequency || 'none', options: [['none', 'Один раз'], ['daily', 'Каждый день'], ['weekdays', 'По будням'], ['weekly', 'Каждую неделю'], ['monthly', 'Каждый месяц']] });
    fields.push({ name: 'note', label: 'Заметка к уведомлению', type: 'textarea', value: current?.note || '', maxLength: 1000 });

    await openEditor({
      title: current ? 'Настроить напоминание' : 'Добавить напоминание',
      description: item ? `Связано с «${item.title}». Изменение напоминания не меняет исходное событие.` : 'Самостоятельное напоминание попадёт в календарь и внутренние уведомления BooStudy.',
      fields,
      renderExtra: (extra) => {
        extra.replaceChildren();
        const heading = document.createElement('h4'); heading.className = 'mt-4 text-sm font-bold text-slate-800'; heading.textContent = `Активные правила (${rules.filter((rule) => rule.is_active).length})`;
        extra.append(heading);
        if (!rules.length) { const empty = document.createElement('p'); empty.className = 'mt-2 text-xs text-slate-500'; empty.textContent = 'Пока нет сохранённых напоминаний.'; extra.append(empty); return; }
        const list = document.createElement('div'); list.className = 'mt-2 grid gap-2';
        rules.forEach((rule) => {
          const row = document.createElement('div'); row.className = 'ts-reminder-row';
          const copy = document.createElement('div'); const name = document.createElement('strong'); name.textContent = rule.title || item?.title || 'Напоминание';
          const detail = document.createElement('span'); detail.textContent = `${reminderRuleDescription(rule)}${rule.is_active ? '' : ' · выключено'}`;
          copy.append(name, detail); row.append(copy);
          const controls = document.createElement('div'); controls.className = 'flex flex-wrap gap-1.5';
          controls.append(makeAction(rule.is_active ? 'Выключить' : 'Включить', async () => {
            try { await api(`/reminders/${rule.id}`, 'PATCH', { revision: rule.revision, is_active: !rule.is_active }); document.getElementById('ts-dialog').close(); await openReminderManager(item); await load(); message(rule.is_active ? 'Напоминание выключено.' : 'Напоминание включено.'); }
            catch (error) { message(error.message, true); }
          }));
          controls.append(makeAction('Изменить', () => { document.getElementById('ts-dialog').close(); openReminderManager(item, rule).catch((error) => message(error.message, true)); }));
          controls.append(makeAction('Удалить', async () => {
            document.getElementById('ts-dialog').close();
            await confirmAction('Удалить это напоминание?', 'Уже доставленные уведомления сохранятся в истории.', async () => {
              await api(`/reminders/${rule.id}`, 'DELETE', { revision: rule.revision });
            });
            await openReminderManager(item); await load(); message('Напоминание удалено.');
          }, 'danger'));
          row.append(controls); list.append(row);
        });
        extra.append(list);
      },
      onSubmit: async (values) => {
        if (target.target_type === 'personal_series' && values.applies_to === 'series' && values.rule_kind === 'absolute') {
          throw new Error('Для всей серии выберите правило относительно каждого экземпляра. Абсолютное время задаётся для одного экземпляра.');
        }
        const payload = { ...target, timezone: values.timezone || reminderTimezone, rule_kind: values.rule_kind, title: values.title || null, note: values.note || null, channel: 'in_app' };
        if (target.target_type === 'personal_series') {
          payload.applies_to = values.applies_to;
          if (values.applies_to === 'series') payload.occurrence_key = null;
        }
        if (values.rule_kind === 'absolute') {
          payload.local_date = values.local_date; payload.local_time = values.local_time; payload.fold = values.fold;
          if (target.target_type === 'standalone' && values.repeat_frequency !== 'none') {
            const repeat = { frequency: values.repeat_frequency, interval: 1 };
            if (values.repeat_frequency === 'weekly') repeat.weekdays = [civilDate(values.local_date).getUTCDay() === 0 ? 6 : civilDate(values.local_date).getUTCDay() - 1];
            if (values.repeat_frequency === 'monthly') repeat.month_day = Number(values.local_date.slice(-2));
            payload.repeat_rule = repeat;
          } else payload.repeat_rule = null;
        } else if (values.relative_anchor === 'date') {
          payload.relative_anchor = 'date'; payload.day_offset = Number(values.day_offset); payload.local_time = values.local_time; payload.fold = values.fold;
        } else {
          payload.relative_anchor = values.relative_anchor; payload.offset_seconds = Math.round(Number(values.offset_minutes || 0) * 60);
        }
        if (current) {
          payload.revision = current.revision;
          await api(`/reminders/${current.id}`, 'PATCH', payload);
        } else {
          payload.idempotency_key = crypto.randomUUID();
          await api('/reminders', 'POST', payload);
        }
        await load(); refreshReminderNotifications(); message('Правило напоминания сохранено.');
      },
    });
  }

  async function refreshReminderNotifications() {
    if (root.dataset.remindersEnabled !== 'true') return;
    try {
      const response = await api('/reminder-notifications');
      const host = $('#ts-notifications'); host.replaceChildren();
      const unread = response.items.filter((item) => !item.is_read).length;
      $('#ts-notification-count').textContent = unread ? `${unread} новых` : 'Нет новых';
      if (!response.items.length) { const empty = document.createElement('p'); empty.className = 'text-sm text-slate-500'; empty.textContent = 'Когда напоминание сработает, уведомление появится здесь.'; host.append(empty); return; }
      response.items.forEach((item) => {
        const row = document.createElement('article'); row.className = `ts-notification${item.is_read ? ' is-read' : ''}`;
        const text = document.createElement('div'); const title = document.createElement('strong'); title.textContent = item.title;
        const body = document.createElement('p'); body.textContent = item.body || '';
        const date = document.createElement('time'); date.textContent = item.created_at ? (window.BooTimezone?.formatZonedTime(item.created_at, timezone) || '') : '';
        text.append(title, body, date); row.append(text);
        const actions = document.createElement('div'); actions.className = 'flex flex-wrap gap-1.5';
        if (item.link_url) { const link = document.createElement('a'); link.href = item.link_url; link.textContent = 'Открыть'; link.className = 'ts-notification-action'; actions.append(link); }
        if (item.delivery_id) {
          actions.append(makeAction('Отложить', async () => {
            const localDue = new Date(Date.now() + 15 * 60 * 1000);
            await openEditor({ title: 'Отложить напоминание', description: 'Связанное событие и дедлайн останутся без изменений.', fields: [
              { name: 'mode', label: 'Как отложить', type: 'custom-select', value: '15', options: [['5', 'На 5 минут'], ['15', 'На 15 минут'], ['30', 'На 30 минут'], ['60', 'На час'], ['custom', 'Выбрать дату и время']] },
              { name: 'local_date', label: 'Новая дата', type: 'timespace-date', condition: 'snooze-custom', value: isoDateForTimezone(localDue, timezone), required: true },
              { name: 'local_time', label: 'Новое время', type: 'timespace-time', condition: 'snooze-custom', value: new Intl.DateTimeFormat('en-GB', { timeZone: timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(localDue), required: true },
              { name: 'timezone', label: 'Часовой пояс IANA', condition: 'snooze-custom', value: timezone, required: true },
            ], onSubmit: async (values) => {
              const payload = values.mode === 'custom'
                ? { local_date: values.local_date, local_time: values.local_time, timezone: values.timezone, fold: 'auto' }
                : { minutes: Number(values.mode) };
              await api(`/reminder-deliveries/${item.delivery_id}/snooze`, 'POST', payload);
              message('Напоминание отложено.'); await refreshReminderNotifications();
            } });
          }));
        }
        if (!item.is_read) actions.append(makeAction('Прочитано', async () => {
          try { await api(`/reminder-notifications/${item.id}/read`, 'POST', {}); await refreshReminderNotifications(); }
          catch (error) { message(error.message, true); }
        }));
        row.append(actions); host.append(row);
      });
    } catch (error) { message(error.message, true); }
  }

  async function editQuietHours() {
    try {
      const response = await api('/reminder-preferences'); const prefs = response.item;
      await openEditor({ title: 'Тихие часы', description: 'Доставка переносится за тихий интервал. Для уроков и дедлайнов напоминание пропускается, если после переноса оно потеряет смысл.', fields: [
        { name: 'in_app_enabled', label: 'Внутренние уведомления', type: 'custom-select', value: String(prefs.in_app_enabled), options: [['true', 'Включены'], ['false', 'Выключены']] },
        { name: 'enabled', label: 'Состояние', type: 'custom-select', value: String(prefs.quiet_hours_enabled), options: [['false', 'Выключены'], ['true', 'Включены']] },
        { name: 'quiet_start', label: 'Начало', type: 'timespace-time', condition: 'quiet-enabled', value: prefs.quiet_start || '23:00', required: true },
        { name: 'quiet_end', label: 'Окончание', type: 'timespace-time', condition: 'quiet-enabled', value: prefs.quiet_end || '08:00', required: true },
        { name: 'timezone', label: 'Часовой пояс IANA', type: 'timespace-timezone', condition: 'quiet-enabled', value: prefs.timezone || timezone, required: true, maxLength: 64 },
      ], onSubmit: async (values) => {
        await api('/reminder-preferences', 'PUT', { revision: prefs.revision, in_app_enabled: values.in_app_enabled === 'true', quiet_hours_enabled: values.enabled === 'true', quiet_start: values.quiet_start, quiet_end: values.quiet_end, timezone: values.timezone });
        await refreshReminderNotifications(); message('Настройки тихих часов сохранены.');
      } });
    } catch (error) { message(error.message, true); }
  }

  function renderItems() {
    const host = $('#ts-items');
    host.replaceChildren();
    const visibleCalendarIds = new Set(state.calendars.filter((calendar) => calendar.is_visible && !calendar.archived).map((calendar) => Number(calendar.id)));
    const rows = state.items.filter((item) => {
      const calendarId = item.relations?.calendar_id;
      return !calendarId || visibleCalendarIds.has(Number(calendarId));
    });
    if (!rows.length) {
      const empty = document.createElement('p');
      empty.className = 'rounded-xl border border-dashed border-slate-300 p-5 text-center text-sm text-slate-500';
      empty.textContent = 'На этой неделе пока нет событий.';
      host.append(empty);
    } else rows.forEach((item) => {
      const card = document.createElement('article');
      card.className = 'flex flex-col justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3 sm:flex-row sm:items-center';
      const content = document.createElement('div');
      content.className = 'min-w-0';
      const name = document.createElement('h4');
      name.className = 'truncate text-sm font-extrabold text-slate-900';
      name.textContent = item.title || 'Событие';
      const meta = document.createElement('p');
      meta.className = 'mt-1 text-xs text-slate-600';
      const typeNames = { official_lesson: 'Урок', homework_deadline: 'Дедлайн', personal_event: 'Личное событие', personal_task: 'Задача', planned_task_block: 'Время на задачу', study_session: 'Самоподготовка', personal_reminder: 'Напоминание' };
      meta.textContent = `${typeNames[item.type] || item.type} · ${displayTime(item)}`;
      content.append(name, meta);
      card.append(content);
      const actions = document.createElement('div');
      actions.className = 'flex flex-wrap gap-1.5';
      if (item.capabilities?.configure_reminder) {
        const count = Number(item.metadata?.active_reminder_count || 0);
        actions.append(makeAction(count ? `Напоминания · ${count}` : 'Напомнить', () => openReminderManager(item).catch((error) => message(error.message, true))));
      }
      if (item.capabilities?.open_source && item.links?.open_source) {
        const link = document.createElement('a');
        link.href = item.links.open_source;
        link.textContent = item.type === 'official_lesson' ? 'Открыть занятие' : 'Открыть источник';
        link.className = 'rounded-lg border border-indigo-200 px-2.5 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-50';
        actions.append(link);
      }
      if (item.type === 'personal_event') {
        if (item.relations?.series_id) {
          actions.append(makeAction('Перенести экземпляр', async () => {
            const allDay = item.temporal.kind === 'all_day';
            const proposed = await openEditor({
              title: 'Перенести экземпляр', description: 'Изменится только выбранная дата серии.',
              fields: [{ name: 'start', label: allDay ? 'Новая дата' : 'Новое начало', type: allDay ? 'date' : 'datetime-local', value: allDay ? item.temporal.start_date : item.temporal.start_at.slice(0, 16) }],
              onSubmit: async ({ start }) => {
                const payload = { action: 'move', scope: 'this', occurrence_key: item.occurrence_key, exception_revision: item.relations.exception_id ? item.metadata.occurrence_revision : undefined };
                if (allDay) {
                  const span = Math.max(1, Math.round((new Date(`${item.temporal.end_date}T00:00:00Z`) - new Date(`${item.temporal.start_date}T00:00:00Z`)) / 86400000));
                  const movedEnd = civilDate(start);
                  movedEnd.setUTCDate(movedEnd.getUTCDate() + span);
                  payload.start_date = start; payload.end_date = localISODate(movedEnd);
                } else payload.start_local = start;
                await api(`/series/${item.relations.series_id}/exceptions`, 'POST', payload);
                await load(); message('Изменение экземпляра сохранено.');
              },
            });
            return proposed;
          }));
          actions.append(makeAction('Отменить экземпляр', async () => {
            await confirmAction('Отменить экземпляр?', 'Другие даты этой серии останутся без изменений.', async () => {
              await api(`/series/${item.relations.series_id}/exceptions`, 'POST', { action: 'cancel', scope: 'this', occurrence_key: item.occurrence_key, exception_revision: item.relations.exception_id ? item.metadata.occurrence_revision : undefined });
              await load(); message('Экземпляр отменён.');
            });
          }, 'danger'));
          actions.append(makeAction('Вся серия', async () => {
            await openEditor({ title: 'Изменить всю серию?', description: 'Новое название применится к прошедшим и будущим экземплярам.', fields: [{ name: 'title', label: 'Название серии', value: item.title, required: true, maxLength: 200 }], onSubmit: async ({ title }) => {
              await api(`/series/${item.relations.series_id}/exceptions`, 'POST', { action: 'update', scope: 'all', occurrence_key: item.occurrence_key, title, series_revision: item.source.revision });
              await load(); message('Серия обновлена.');
            } });
          }));
        } else {
          actions.append(makeAction('Изменить', async () => {
            await openEditor({ title: 'Переименовать событие', fields: [{ name: 'title', label: 'Название', value: item.title, required: true, maxLength: 200 }], onSubmit: async ({ title }) => {
              await api(`/events/${item.source.entity_id}`, 'PATCH', { title, revision: item.source.revision }); await load(); message('Событие обновлено.');
            } });
          }));
          actions.append(makeAction('Дублировать', async () => {
            try { await api(`/events/${item.source.entity_id}/duplicate`, 'POST', {}); await load(); message('Создана копия события.'); }
            catch (error) { message(error.message, true); }
          }));
          actions.append(makeAction('Удалить', async () => {
            await confirmAction('Переместить событие в корзину?', 'Его можно будет восстановить в разделе корзины.', async () => {
              await api(`/events/${item.source.entity_id}`, 'DELETE'); await load(); message('Событие перемещено в корзину.');
            });
          }, 'danger'));
        }
      }
      if (item.type === 'personal_task' && item.capabilities?.complete) {
        actions.append(makeAction('Изменить', async () => {
          await openEditor({ title: 'Изменить задачу', fields: [{ name: 'title', label: 'Название', value: item.title, required: true, maxLength: 200 }], onSubmit: async ({ title }) => {
            await api(`/tasks/${item.source.entity_id}`, 'PATCH', { title, revision: item.source.revision }); await load(); message('Задача обновлена.');
          } });
        }));
        actions.append(makeAction('Готово', async () => {
          try { await api(`/tasks/${item.source.entity_id}`, 'PATCH', { status: 'completed', revision: item.source.revision }); await load(); message('Задача выполнена.'); }
          catch (error) { message(error.message, true); }
        }));
      }
      if (item.type === 'study_session' && item.capabilities?.complete) {
        actions.append(makeAction('Изменить цель', async () => {
          await openEditor({ title: 'Изменить самоподготовку', fields: [{ name: 'title', label: 'Цель сессии', value: item.title, required: true, maxLength: 200 }], onSubmit: async ({ title }) => {
            await api(`/study-sessions/${item.source.entity_id}`, 'PATCH', { title, revision: item.source.revision }); await load(); message('Сессия обновлена.');
          } });
        }));
        actions.append(makeAction('Отметить выполненной', async () => {
          try { await api(`/study-sessions/${item.source.entity_id}`, 'PATCH', { status: 'completed', revision: item.source.revision }); await load(); message('Сессия отмечена выполненной.'); }
          catch (error) { message(error.message, true); }
        }));
      }
      if (item.type === 'planned_task_block') {
        actions.append(makeAction('Перенести', async () => {
          await openEditor({ title: 'Перенести блок задачи', fields: [
            { name: 'start', label: 'Начало', type: 'datetime-local', required: true },
            { name: 'end', label: 'Окончание', type: 'datetime-local', required: true },
          ], onSubmit: async ({ start, end }) => {
            await api(`/blocks/${item.source.entity_id}`, 'PATCH', { start_local: start, end_local: end, timezone, revision: item.source.revision }); await load(); message('Временной блок перенесён.');
          } });
        }));
        actions.append(makeAction('Удалить блок', async () => {
          try { await api(`/block/${item.source.entity_id}`, 'DELETE'); await load(); message('Блок удалён, задача сохранена.'); }
          catch (error) { message(error.message, true); }
        }, 'danger'));
      }
      card.append(actions);
      host.append(card);
    });
    if (state.nextCalendarOffset !== null) {
      host.append(makeAction('Показать ещё события', loadNextCalendarPage));
    }
    if (state.calendarCapped) {
      const warning = document.createElement('p');
      warning.className = 'rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900';
      warning.textContent = 'Календарь очень плотный: показана только первая часть. Сузьте период, чтобы увидеть оставшиеся записи.';
      host.append(warning);
    }
  }

  async function loadNextCalendarPage() {
    if (state.nextCalendarOffset === null || !state.calendarRange) return;
    const offset = state.nextCalendarOffset;
    try {
      const query = new URLSearchParams({ ...state.calendarRange, timezone, limit: '500', offset: String(offset) });
      const page = await api(`/api/schedule/calendar-items?${query}`);
      const seen = new Set(state.items.map((item) => item.id));
      state.items.push(...(page.items || []).filter((item) => !seen.has(item.id)));
      state.nextCalendarOffset = page.pagination?.next_offset ?? null;
      state.calendarCapped = Boolean(page.pagination?.cap_reached);
      refreshStudySourceOptions();
      renderItems();
    } catch (error) {
      message(error.message, true);
    }
  }

  function refreshStudySourceOptions() {
    const source = $('#ts-study-form select[name="source_id"]');
    const selected = source.value;
    source.replaceChildren();
    option(source, '', 'Без привязки');
    state.items.filter((item) => item.type === 'homework_deadline' && item.relations?.submission_id).forEach((item) => option(source, item.relations.submission_id, item.title));
    if ([...source.options].some((item) => item.value === selected)) source.value = selected;
  }

  function renderTasks(tasks) {
    const host = $('#ts-tasks');
    host.replaceChildren();
    const inbox = tasks.filter((task) => task.status === 'active' && !task.planned_on);
    if (!inbox.length) {
      const empty = document.createElement('p');
      empty.className = 'text-sm text-slate-500';
      empty.textContent = 'Inbox пуст — можно добавить дело без даты.';
      host.append(empty);
    }
    inbox.forEach((task) => {
      const row = document.createElement('div');
      row.className = 'rounded-xl border border-amber-200 bg-white p-3';
      const title = document.createElement('p');
      title.className = 'text-sm font-bold text-slate-800';
      title.textContent = task.title;
      row.append(title);
      const controls = document.createElement('div');
      controls.className = 'mt-2 flex flex-wrap gap-1.5';
      controls.append(makeAction('Запланировать блок', async () => {
        await openEditor({ title: 'Выделить время задаче', fields: [
          { name: 'start', label: 'Начало', type: 'datetime-local', required: true },
          { name: 'end', label: 'Окончание', type: 'datetime-local', required: true },
        ], onSubmit: async ({ start, end }) => {
          await api(`/tasks/${task.id}/blocks`, 'POST', { start_local: start, end_local: end, timezone, idempotency_key: crypto.randomUUID() }); await load(); message('Временной блок добавлен.');
        } });
      }));
      controls.append(makeAction('Готово', async () => {
        try { await api(`/tasks/${task.id}`, 'PATCH', { status: 'completed', revision: task.revision }); await load(); message('Задача выполнена.'); }
        catch (error) { message(error.message, true); }
      }));
      controls.append(makeAction('Удалить', async () => {
        try { await api(`/task/${task.id}`, 'DELETE'); await load(); message('Задача перемещена в корзину.'); }
        catch (error) { message(error.message, true); }
      }, 'danger'));
      row.append(controls);
      host.append(row);
    });
    if (state.nextTasksOffset !== null) host.append(makeAction('Показать ещё задачи', loadNextTaskPage));
    if (state.tasksCapped) {
      const warning = document.createElement('p');
      warning.className = 'rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900';
      warning.textContent = 'Показана часть Inbox. Уточните выборку, чтобы открыть оставшиеся задачи.';
      host.append(warning);
    }
  }

  async function loadNextTaskPage() {
    if (state.nextTasksOffset === null) return;
    const offset = state.nextTasksOffset;
    try {
      const page = await api(`/tasks?inbox=1&limit=200&offset=${offset}`);
      const seen = new Set(state.tasks.map((task) => Number(task.id)));
      state.tasks.push(...(page.items || []).filter((task) => !seen.has(Number(task.id))));
      state.nextTasksOffset = page.pagination?.next_offset ?? null;
      state.tasksCapped = Boolean(page.pagination?.cap_reached);
      renderTasks(state.tasks);
    } catch (error) {
      message(error.message, true);
    }
  }

  function renderTrash(items) {
    const host = $('#ts-trash');
    host.replaceChildren();
    if (!items.length) {
      const empty = document.createElement('p');
      empty.className = 'text-sm text-slate-500';
      empty.textContent = 'Корзина пуста.';
      host.append(empty);
      return;
    }
    items.forEach((item) => {
      const row = document.createElement('div');
      row.className = 'flex items-center justify-between gap-2 rounded-lg border border-slate-200 p-2';
      const title = document.createElement('span');
      title.className = 'truncate text-sm text-slate-700';
      title.textContent = item.title;
      row.append(title, makeAction('Восстановить', async () => {
        try { await api(`/${item.kind}/${item.id}/restore`, 'POST', {}); await load(); message('Объект восстановлен.'); }
        catch (error) { message(error.message, true); }
      }));
      host.append(row);
    });
  }

  async function load() {
    try {
      const range = interval();
      state.calendarRange = range;
      $('#ts-range').textContent = `${range.start} — ${range.end}`;
      const query = new URLSearchParams({ start: range.start, end: range.end, timezone, limit: '500' });
      const [calendarData, calendarItems, tasksData, trashData] = await Promise.all([
        api('/calendars'), api(`/api/schedule/calendar-items?${query}`), api('/tasks?inbox=1&limit=200'), api('/trash'),
      ]);
      state.calendars = calendarData.items || [];
      state.items = calendarItems.items || [];
      state.nextCalendarOffset = calendarItems.pagination?.next_offset ?? null;
      state.calendarCapped = Boolean(calendarItems.pagination?.cap_reached);
      state.tasks = tasksData.items || [];
      state.nextTasksOffset = tasksData.pagination?.next_offset ?? null;
      state.tasksCapped = Boolean(tasksData.pagination?.cap_reached);
      refreshCalendarControls();
      renderItems();
      renderTasks(state.tasks);
      renderTrash(trashData.items || []);
      refreshStudySourceOptions();
      refreshReminderNotifications();
    } catch (error) {
      $('#ts-items').textContent = `Не удалось загрузить календарь: ${error.message}`;
      message(error.message, true);
    }
  }

  $('#ts-refresh').addEventListener('click', load);
  if (root.dataset.remindersEnabled === 'true') {
    $('#ts-reminder-controls').hidden = false;
    $('#ts-new-reminder').addEventListener('click', () => openReminderManager(null).catch((error) => message(error.message, true)));
    $('#ts-quiet-hours').addEventListener('click', editQuietHours);
    $('#ts-notifications-toggle').addEventListener('click', async (event) => {
      const panel = $('#ts-notification-panel'); panel.classList.toggle('hidden');
      event.currentTarget.setAttribute('aria-expanded', String(!panel.classList.contains('hidden')));
      await refreshReminderNotifications();
    });
  }
  $('#ts-calendar-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const input = $('#ts-calendar-name');
    try { await api('/calendars', 'POST', { name: input.value.trim(), color_token: form.elements.color_token.value, idempotency_key: requestKey(form) }); delete form.dataset.idempotencyKey; input.value = ''; await load(); message('Календарь создан.'); }
    catch (error) { message(error.message, true); }
  });

  const eventForm = $('#ts-event-form');
  eventForm.elements.date.value = isoDateForTimezone(new Date(), timezone);
  eventForm.elements.all_day.addEventListener('change', () => root.querySelectorAll('.ts-timed').forEach((node) => node.classList.toggle('hidden', eventForm.elements.all_day.checked)));
  eventForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(eventForm);
    const allDay = eventForm.elements.all_day.checked;
    const dateValue = form.get('date');
    const payload = { title: form.get('title'), description: form.get('description'), timezone, calendar_id: form.get('calendar_id') || undefined };
    if (allDay) {
      const nextDate = civilDate(dateValue);
      nextDate.setUTCDate(nextDate.getUTCDate() + 1);
      payload.temporal_kind = 'all_day'; payload.start_date = dateValue; payload.end_date = localISODate(nextDate);
    } else {
      payload.temporal_kind = 'interval'; payload.start_local = `${dateValue}T${form.get('start_time')}`; payload.end_local = `${dateValue}T${form.get('end_time')}`; payload.start_fold = Number(form.get('fold')); payload.end_fold = Number(form.get('fold'));
    }
    payload.idempotency_key = requestKey(eventForm);
    try { await api('/events', 'POST', payload); delete eventForm.dataset.idempotencyKey; eventForm.reset(); eventForm.elements.date.value = isoDateForTimezone(new Date(), timezone); eventForm.elements.start_time.value = '17:00'; eventForm.elements.end_time.value = '18:00'; await load(); message('Событие сохранено.'); }
    catch (error) { message(error.message, true); }
  });

  const seriesForm = $('#ts-series-form');
  seriesForm.elements.start_date.value = isoDateForTimezone(new Date(), timezone);
  seriesForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(seriesForm);
    const frequency = form.get('frequency');
    const recurrence = { frequency, interval: 1 };
    if (frequency === 'weekly') recurrence.weekdays = form.getAll('weekday').map(Number);
    if (frequency === 'monthly') recurrence.month_day = Number(form.get('start_date').slice(-2));
    if (form.get('until')) recurrence.until = form.get('until');
    try { await api('/series', 'POST', { title: form.get('title'), timezone, calendar_id: form.get('calendar_id') || undefined, start_date: form.get('start_date'), local_time: form.get('local_time'), duration_minutes: Number(form.get('duration_minutes')), fold_policy: Number(form.get('fold_policy')), recurrence, idempotency_key: requestKey(seriesForm) }); delete seriesForm.dataset.idempotencyKey; await load(); message('Повторяющаяся серия создана.'); }
    catch (error) { message(error.message, true); }
  });

  $('#ts-task-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    try { await api('/tasks', 'POST', { title: $('#ts-task-title').value.trim(), timezone, idempotency_key: requestKey(form) }); delete form.dataset.idempotencyKey; $('#ts-task-title').value = ''; await load(); message('Задача добавлена в Inbox.'); }
    catch (error) { message(error.message, true); }
  });

  $('#ts-study-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const sourceId = form.get('source_id');
    const calendarId = form.get('calendar_id');
    const targetForm = event.currentTarget;
    try { await api('/study-sessions', 'POST', { title: form.get('title'), start_local: form.get('start_local'), end_local: form.get('end_local'), start_fold: Number(form.get('fold')), end_fold: Number(form.get('fold')), timezone, calendar_id: calendarId || undefined, source_type: sourceId ? 'submission' : undefined, source_id: sourceId || undefined, idempotency_key: requestKey(targetForm) }); delete targetForm.dataset.idempotencyKey; targetForm.reset(); await load(); message('Сессия самоподготовки запланирована.'); }
    catch (error) { message(error.message, true); }
  });

  load();
})();
