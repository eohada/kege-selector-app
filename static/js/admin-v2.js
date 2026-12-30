/* BooStudy Control Center v2 — Shell JS (Command Palette Ctrl+K, Drawer, Toasts, Confirm, Theme, Sidebar) */
(function () {
  if (window.AdminV2) return;

  const THEME_KEY = 'bs_admin_theme';
  const SIDEBAR_KEY = 'bs_admin_v2_sidebar_collapsed';

  const CMDK_ITEMS = [
    { label: 'Пользователи', group: 'Люди и доступ', href: '/admin/users', icon: 'ph-users-three' },
    { label: 'Права доступа', group: 'Люди и доступ', href: '/admin/permissions', icon: 'ph-key' },
    { label: 'Тестировщики', group: 'Люди и доступ', href: '/admin/testers', icon: 'ph-shield-check' },
    { label: 'Telegram-привязки', group: 'Люди и доступ', href: '/admin/telegram-links', icon: 'ph-telegram-logo' },
    { label: 'Тарифы и подписки', group: 'Экономика', href: '/admin/tariffs', icon: 'ph-credit-card' },
    { label: 'Промокоды', group: 'Экономика', href: '/admin/promocodes', icon: 'ph-ticket' },
    { label: 'Темы задач', group: 'Контент и AI', href: '/admin/topics', icon: 'ph-folder-star' },
    { label: 'Формирователь', group: 'Контент и AI', href: '/admin/task-formator', icon: 'ph-pencil-line' },
    { label: 'Тренажёры', group: 'Контент и AI', href: '/admin/tester-entities', icon: 'ph-game-controller' },
    { label: 'AI Lab', group: 'Контент и AI', href: '/admin/ai-lab', icon: 'ph-flask' },
    { label: 'Аудит', group: 'Система', href: '/admin/audit', icon: 'ph-scroll' },
    { label: 'Диагностика', group: 'Система', href: '/admin/diagnostics', icon: 'ph-wrench' },
    { label: 'Создать промокод', group: 'Действия', href: '/admin/promocodes?action=create', icon: 'ph-plus-circle' },
    { label: 'Создать тариф', group: 'Действия', href: '/admin/tariffs?action=create', icon: 'ph-plus-circle' },
    { label: 'Создать пользователя', group: 'Действия', href: '/admin/users?action=create', icon: 'ph-user-plus' },
    { label: 'Открыть аудит', group: 'Действия', href: '/admin/audit', icon: 'ph-scroll' },
    { label: 'Переключить тему', group: 'Действия', action: 'toggle-theme', icon: 'ph-moon' },
    { label: 'Свернуть / развернуть меню', group: 'Действия', action: 'toggle-sidebar', icon: 'ph-sidebar-simple' },
  ];

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function toast(message, type = 'info') {
    let wrap = document.getElementById('adm-toast-wrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'adm-toast-wrap';
      wrap.className = 'adm-toast-wrap';
      document.body.appendChild(wrap);
    }
    const el = document.createElement('div');
    el.className = `adm-toast is-${type}`;
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    const ic = document.createElement('i');
    ic.className = type === 'success' ? 'ph-bold ph-check-circle' : type === 'error' ? 'ph-bold ph-x-circle' : type === 'warning' ? 'ph-bold ph-warning' : 'ph-bold ph-info';
    const txt = document.createElement('span');
    txt.textContent = String(message ?? '');
    el.append(ic, txt);
    wrap.appendChild(el);
    window.setTimeout(() => { el.style.opacity = '0'; window.setTimeout(() => el.remove(), 180); }, 3200);
  }

  function _openModal({ title, message, confirmText, cancelText, danger, inputOpts }) {
    return new Promise((resolve) => {
      const backdrop = document.createElement('div');
      backdrop.style.cssText = 'position:fixed;inset:0;z-index:10060;background:rgba(11,13,18,.52);display:flex;align-items:center;justify-content:center;padding:16px;';
      const card = document.createElement('div');
      card.setAttribute('role', 'dialog');
      card.setAttribute('aria-modal', 'true');
      card.style.cssText = 'width:100%;max-width:420px;background:var(--adm-surface);border:1px solid var(--adm-border-strong);border-radius:12px;padding:20px;color:var(--adm-text);box-shadow:var(--adm-shadow-pop);';
      const h3 = document.createElement('h3');
      h3.textContent = title || 'Подтвердите действие';
      h3.style.cssText = 'margin:0 0 8px;font-size:16px;font-weight:600;color:var(--adm-text);';
      const p = document.createElement('p');
      p.textContent = message || '';
      p.style.cssText = 'margin:0 0 16px;font-size:13px;line-height:1.5;color:var(--adm-text-2);white-space:pre-line;';
      let inputEl = null, errEl = null;
      if (inputOpts) {
        inputEl = document.createElement('input');
        inputEl.type = inputOpts.type || 'text';
        inputEl.className = 'adm-input';
        inputEl.placeholder = inputOpts.placeholder || '';
        inputEl.value = inputOpts.defaultValue || '';
        errEl = document.createElement('div');
        errEl.style.cssText = 'min-height:16px;font-size:12px;color:var(--adm-danger);margin:6px 0 10px;';
      }
      const actions = document.createElement('div');
      actions.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;';
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'adm-btn adm-btn-secondary';
      cancelBtn.textContent = cancelText || 'Отмена';
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = `adm-btn ${danger ? 'adm-btn-danger' : 'adm-btn-primary'}`;
      okBtn.textContent = confirmText || (inputOpts ? 'Сохранить' : 'Подтвердить');
      const close = (val) => { document.removeEventListener('keydown', onKey); backdrop.remove(); resolve(val); };
      const submit = () => {
        if (!inputOpts) return close(true);
        const val = inputEl.value;
        if (typeof inputOpts.validator === 'function') {
          const err = inputOpts.validator(val);
          if (err) { errEl.textContent = String(err); inputEl.focus(); return; }
        }
        close(val);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') close(inputOpts ? null : false);
        if (e.key === 'Enter' && inputOpts) { e.preventDefault(); submit(); }
      };
      cancelBtn.addEventListener('click', () => close(inputOpts ? null : false));
      okBtn.addEventListener('click', submit);
      backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(inputOpts ? null : false); });
      document.addEventListener('keydown', onKey);
      actions.append(cancelBtn, okBtn);
      card.append(h3);
      if (message) card.append(p);
      if (inputOpts) card.append(inputEl, errEl);
      card.append(actions);
      backdrop.append(card);
      document.body.appendChild(backdrop);
      (inputEl || okBtn).focus();
    });
  }

  function confirmDialog(opts) {
    const o = typeof opts === 'string' ? { message: opts } : (opts || {});
    return _openModal({ title: o.title || 'Подтвердите действие', message: o.message || 'Вы уверены?', confirmText: o.confirmText || 'Подтвердить', cancelText: o.cancelText || 'Отмена', danger: Boolean(o.danger) });
  }

  function promptDialog(opts) {
    const o = typeof opts === 'string' ? { message: opts } : (opts || {});
    return _openModal({ title: o.title || 'Введите значение', message: o.message || '', confirmText: o.confirmText || 'Сохранить', cancelText: o.cancelText || 'Отмена', danger: Boolean(o.danger), inputOpts: o });
  }

  function copyText(text, label = 'Скопировано') {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(String(text)).then(() => toast(`${label}: ${text}`, 'success')).catch(() => toast('Не удалось скопировать', 'error'));
    } else {
      const ta = document.createElement('textarea');
      ta.value = String(text);
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); toast(`${label}: ${text}`, 'success'); } catch (_) { toast('Не удалось скопировать', 'error'); }
      ta.remove();
    }
  }

  function currentTheme() {
    const a = document.documentElement.getAttribute('data-theme');
    if (a === 'dark' || a === 'light') return a;
    try { const s = localStorage.getItem(THEME_KEY); if (s === 'dark' || s === 'light') return s; } catch (_) {}
    return 'light';
  }

  function applyTheme(theme) {
    const next = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', next);
    document.documentElement.classList.toggle('dark', next === 'dark');
    try { localStorage.setItem(THEME_KEY, next); } catch (_) {}
    const btn = document.getElementById('adm-theme-toggle');
    if (btn) {
      btn.setAttribute('aria-label', next === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему');
      btn.setAttribute('title', next === 'dark' ? 'Светлая тема' : 'Тёмная тема');
      btn.innerHTML = next === 'dark' ? '<i class="ph ph-sun"></i>' : '<i class="ph ph-moon"></i>';
    }
    return next;
  }

  function toggleTheme() { return applyTheme(currentTheme() === 'dark' ? 'light' : 'dark'); }

  function toggleSidebar() {
    const shell = document.getElementById('adm-shell');
    if (!shell) return;
    const next = !shell.classList.contains('is-collapsed');
    shell.classList.toggle('is-collapsed', next);
    try { localStorage.setItem(SIDEBAR_KEY, next ? '1' : '0'); } catch (_) {}
  }

  // Slide-over Drawer
  function openDrawer(drawerId) {
    const el = document.getElementById(drawerId);
    if (!el) return;
    el.classList.add('is-open');
    el.setAttribute('aria-hidden', 'false');
    const firstInput = el.querySelector('input:not([type="hidden"]), select, textarea');
    if (firstInput) window.setTimeout(() => firstInput.focus(), 60);
  }
  function closeDrawer(drawerId) {
    const el = drawerId ? document.getElementById(drawerId) : document.querySelector('.adm-drawer-backdrop.is-open');
    if (!el) return;
    el.classList.remove('is-open');
    el.setAttribute('aria-hidden', 'true');
  }

  // Command Palette (Ctrl+K / Cmd+K)
  let cmdkIndex = 0;
  let cmdkFiltered = CMDK_ITEMS.slice();

  function renderCmdk() {
    const list = document.getElementById('adm-cmdk-list');
    if (!list) return;
    list.innerHTML = '';
    if (!cmdkFiltered.length) {
      const empty = document.createElement('div');
      empty.className = 'adm-empty';
      empty.style.padding = '24px 12px';
      empty.textContent = 'Ничего не найдено';
      list.appendChild(empty);
      return;
    }
    cmdkFiltered.forEach((item, idx) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `adm-cmdk-item${idx === cmdkIndex ? ' is-selected' : ''}`;
      btn.innerHTML = `<span class="adm-cmdk-left"><i class="ph ${item.icon}"></i><span></span></span><span class="adm-cmdk-group"></span>`;
      btn.querySelector('.adm-cmdk-left span').textContent = item.label;
      btn.querySelector('.adm-cmdk-group').textContent = item.group;
      btn.addEventListener('click', () => runCmdkItem(item));
      list.appendChild(btn);
    });
  }

  function runCmdkItem(item) {
    closeCmdk();
    if (!item) return;
    if (item.action === 'toggle-theme') toggleTheme();
    else if (item.action === 'toggle-sidebar') toggleSidebar();
    else if (item.href) window.location.href = item.href;
  }

  function openCmdk() {
    const bd = document.getElementById('adm-cmdk-backdrop');
    const input = document.getElementById('adm-cmdk-input');
    if (!bd || !input) return;
    bd.hidden = false;
    input.value = '';
    cmdkFiltered = CMDK_ITEMS.slice();
    cmdkIndex = 0;
    renderCmdk();
    window.setTimeout(() => input.focus(), 10);
  }

  function closeCmdk() {
    const bd = document.getElementById('adm-cmdk-backdrop');
    if (bd) bd.hidden = true;
  }

  function initShell() {
    applyTheme(currentTheme());
    const shell = document.getElementById('adm-shell');
    try {
      if (shell && localStorage.getItem(SIDEBAR_KEY) === '1') shell.classList.add('is-collapsed');
    } catch (_) {}

    document.getElementById('adm-theme-toggle')?.addEventListener('click', toggleTheme);
    document.getElementById('adm-sidebar-collapse')?.addEventListener('click', toggleSidebar);
    document.getElementById('adm-cmdk-trigger')?.addEventListener('click', openCmdk);

    const cmdkBd = document.getElementById('adm-cmdk-backdrop');
    const cmdkInput = document.getElementById('adm-cmdk-input');
    cmdkBd?.addEventListener('click', (e) => { if (e.target === cmdkBd) closeCmdk(); });
    cmdkInput?.addEventListener('input', () => {
      const q = cmdkInput.value.trim().toLowerCase();
      cmdkFiltered = q ? CMDK_ITEMS.filter((i) => (`${i.label} ${i.group}`).toLowerCase().includes(q)) : CMDK_ITEMS.slice();
      cmdkIndex = 0;
      renderCmdk();
    });
    cmdkInput?.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); cmdkIndex = Math.min(cmdkFiltered.length - 1, cmdkIndex + 1); renderCmdk(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); cmdkIndex = Math.max(0, cmdkIndex - 1); renderCmdk(); }
      else if (e.key === 'Enter') { e.preventDefault(); runCmdkItem(cmdkFiltered[cmdkIndex]); }
      else if (e.key === 'Escape') { e.preventDefault(); closeCmdk(); }
    });

    // Global shortcuts
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (cmdkBd && !cmdkBd.hidden) closeCmdk();
        else openCmdk();
      } else if (e.key === 'Escape') {
        if (cmdkBd && !cmdkBd.hidden) closeCmdk();
        else closeDrawer();
      }
    });

    // Close drawers on backdrop click
    document.querySelectorAll('.adm-drawer-backdrop').forEach((bd) => {
      bd.addEventListener('click', (e) => { if (e.target === bd) closeDrawer(bd.id); });
    });

    // Profile dropdown
    const profBtn = document.getElementById('adm-profile-trigger');
    const profMenu = document.getElementById('adm-profile-menu');
    profBtn?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!profMenu) return;
      const open = profMenu.hidden;
      profMenu.hidden = !open;
      profBtn.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('click', (e) => {
      if (profMenu && !profMenu.hidden && !profMenu.contains(e.target) && !profBtn?.contains(e.target)) {
        profMenu.hidden = true;
        profBtn?.setAttribute('aria-expanded', 'false');
      }
    });

    // QA visibility segmented switcher (preserves existing backend contract)
    document.querySelectorAll('[data-adm-qa-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.getAttribute('data-adm-qa-mode');
        const nextUrl = new URL(window.location.href);
        nextUrl.searchParams.set('qa_mode', mode);
        window.location.href = `/admin/mode/switch?qa_visibility=${encodeURIComponent(mode)}&next=${encodeURIComponent(nextUrl.pathname + nextUrl.search)}`;
      });
    });

    // Declarative form confirm
    document.addEventListener('submit', async (e) => {
      const form = e.target;
      if (!(form instanceof HTMLFormElement)) return;
      const msg = form.getAttribute('data-admin-confirm');
      if (!msg || form.dataset.adminConfirmed === '1') return;
      e.preventDefault();
      const ok = await confirmDialog({
        title: form.getAttribute('data-admin-confirm-title') || 'Подтвердите действие',
        message: msg,
        confirmText: form.getAttribute('data-admin-confirm-ok') || 'Подтвердить',
        danger: form.getAttribute('data-admin-confirm-danger') !== '0',
      });
      if (ok) { form.dataset.adminConfirmed = '1'; form.submit(); }
    }, true);

    // Server time pill
    const timeEl = document.getElementById('adm-server-time');
    if (timeEl) {
      const tick = () => {
        const tz = document.querySelector('meta[name="user-timezone-effective"]')?.content || 'Europe/Moscow';
        try {
          timeEl.textContent = new Intl.DateTimeFormat('ru-RU', { timeZone: tz, hour: '2-digit', minute: '2-digit' }).format(new Date());
        } catch (_) {
          timeEl.textContent = new Date().toTimeString().slice(0, 5);
        }
      };
      tick();
      window.setInterval(tick, 30000);
    }
  }

  function avatarClass(seed) {
    const s = String(seed ?? '0');
    let h = 0;
    for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return `adm-av-${h % 8}`;
  }

  function initials(name) {
    const parts = String(name ?? '?').trim().split(/[\s._-]+/).filter(Boolean);
    if (!parts.length) return '?';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }

  function highlightJson(raw) {
    let txt = String(raw ?? '');
    try {
      if (txt && (txt.trim().startsWith('{') || txt.trim().startsWith('['))) {
        txt = JSON.stringify(JSON.parse(txt), null, 2);
      }
    } catch (_) {}
    const esc = txt.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
    return esc.replace(/("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)/g, (m) => {
      if (/^"/.test(m)) {
        return /:$/.test(m) ? `<span class="adm-jk">${m}</span>` : `<span class="adm-js">${m}</span>`;
      }
      if (/true|false|null/.test(m)) return `<span class="adm-jb">${m}</span>`;
      return `<span class="adm-jn">${m}</span>`;
    });
  }

  let _admLiveInFlight = false;
  let _admLiveQueued = false;
  let _admLiveTimer = null;

  async function refreshPageSmooth() {
    if (_admLiveInFlight) { _admLiveQueued = true; return; }
    // Не срываем открытый drawer или фокус ввода внутри формы
    const hasOpenDrawer = Boolean(document.querySelector('.adm-drawer-backdrop.is-open, .qa-modal-backdrop.is-open, .qa-drawer.is-open'));
    const active = document.activeElement;
    const isTyping = active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable) && active.type !== 'search';
    if (hasOpenDrawer || isTyping) return;
    _admLiveInFlight = true;
    try {
      const resp = await fetch(window.location.href, {
        credentials: 'same-origin',
        headers: { 'Cache-Control': 'no-cache', 'X-Boo-Live-Partial': '1' },
      });
      if (!resp.ok) return;
      const html = await resp.text();
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const curMain = document.querySelector('main.adm-content, main, .adm-main');
      const nextMain = doc.querySelector('main.adm-content, main, .adm-main');
      if (curMain && nextMain) {
        const scrollY = window.scrollY;
        const searchVal = document.querySelector('input[type="search"], .adm-search input')?.value || '';
        curMain.innerHTML = nextMain.innerHTML;
        if (searchVal) {
          const inp = curMain.querySelector('input[type="search"], .adm-search input');
          if (inp) { inp.value = searchVal; inp.dispatchEvent(new Event('input', { bubbles: true })); }
        }
        window.scrollTo({ top: scrollY, behavior: 'instant' });
        if (window.BooLive) window.BooLive.pulse(curMain);
      }
    } catch (_) {
      // fail-open
    } finally {
      _admLiveInFlight = false;
      if (_admLiveQueued) {
        _admLiveQueued = false;
        refreshPageSmooth();
      }
    }
  }

  function scheduleAdminLiveRefresh() {
    if (_admLiveTimer) clearTimeout(_admLiveTimer);
    _admLiveTimer = setTimeout(refreshPageSmooth, 220);
  }

  function initAdminLiveSubscriptions() {
    const p = window.location.pathname || '';
    if (!p.startsWith('/admin/')) return;
    // users.html и qa_dashboard.html имеют собственные точечные обработчики
    if (p.startsWith('/admin/users') || p.startsWith('/admin/testers')) return;
    if (!window.BooLive || typeof window.BooLive.on !== 'function') return;
    if (p.startsWith('/admin/tariffs') || p.startsWith('/admin/promocodes')) {
      window.BooLive.on('admin.economy_updated', scheduleAdminLiveRefresh);
    } else if (p.startsWith('/admin/permissions')) {
      window.BooLive.on('admin.permissions_updated', scheduleAdminLiveRefresh);
    } else if (p.startsWith('/admin/telegram-links')) {
      window.BooLive.on('admin.telegram_updated', scheduleAdminLiveRefresh);
    } else if (p.startsWith('/admin/diagnostics')) {
      window.BooLive.on('admin.maintenance_toggled', scheduleAdminLiveRefresh);
    } else if (p.startsWith('/admin/audit')) {
      window.BooLive.on('admin.*', scheduleAdminLiveRefresh);
    }
  }

  window.getCsrfToken = getCsrfToken;
  window.AdminV2 = {
    getCsrfToken,
    openDrawer, closeDrawer, openCmdk, closeCmdk,
    toggleTheme, applyTheme, currentTheme, toggleSidebar,
    copyText, toast, confirm: confirmDialog, prompt: promptDialog,
    avatarClass, initials, highlightJson,
    refreshPageSmooth,
  };
  window.AdminUI = { toast, confirm: confirmDialog, prompt: promptDialog, applyTheme, toggleTheme, currentTheme };
  window.booToast = toast;
  window.showToast = toast;
  window.booConfirm = confirmDialog;
  window.booPrompt = promptDialog;

  function bootAll() {
    initShell();
    initAdminLiveSubscriptions();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bootAll);
  else bootAll();
})();
