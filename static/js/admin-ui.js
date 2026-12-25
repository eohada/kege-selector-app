/* BooStudy Admin V2 Unified UI Helper (zero native alert/confirm/prompt, theme toggle, clean SVGs) */
(function () {
  if (window.AdminUI) return;

  const THEME_KEY = 'bs_admin_theme';

  const SVG_ICONS = {
    sun: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>',
    moon: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>',
    check: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
    info: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>',
    warning: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/></svg>',
    error: '<svg class="bs-admin-svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="m15 9-6 6M9 9l6 6"/></svg>',
  };

  function icon(name) {
    return SVG_ICONS[name] || SVG_ICONS.info;
  }

  function ensureToastContainer() {
    let wrap = document.getElementById('adm-toast-container');
    if (wrap) return wrap;
    wrap = document.createElement('div');
    wrap.id = 'adm-toast-container';
    wrap.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:10050;display:flex;flex-direction:column;gap:8px;max-width:380px;pointer-events:none;';
    document.body.appendChild(wrap);
    return wrap;
  }

  function toast(message, type = 'info') {
    const tone = type === 'success'
      ? { bg: '#ecfdf5', border: '#6ee7b7', fg: '#065f46', darkBg: '#064e3b', darkBorder: '#10b981', darkFg: '#d1fae5', icon: 'check' }
      : type === 'warning'
        ? { bg: '#fffbeb', border: '#fcd34d', fg: '#92400e', darkBg: '#451a03', darkBorder: '#f59e0b', darkFg: '#fde68a', icon: 'warning' }
        : type === 'error'
          ? { bg: '#fff1f2', border: '#fda4af', fg: '#9f1239', darkBg: '#4c0519', darkBorder: '#f43f5e', darkFg: '#fecdd3', icon: 'error' }
          : { bg: '#eef2ff', border: '#a5b4fc', fg: '#312e81', darkBg: '#1e1b4b', darkBorder: '#6366f1', darkFg: '#e0e7ff', icon: 'info' };
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    const wrap = ensureToastContainer();
    const el = document.createElement('div');
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    el.style.cssText = `pointer-events:auto;display:flex;align-items:center;gap:10px;padding:11px 14px;border-radius:12px;border:1px solid ${isDark ? tone.darkBorder : tone.border};background:${isDark ? tone.darkBg : tone.bg};color:${isDark ? tone.darkFg : tone.fg};font-size:13px;font-weight:700;box-shadow:0 12px 28px rgba(15,23,42,.18);opacity:0;transform:translateY(8px);transition:opacity .18s ease,transform .18s ease;`;
    const iconWrap = document.createElement('span');
    iconWrap.innerHTML = icon(tone.icon);
    iconWrap.style.cssText = 'display:inline-flex;flex-shrink:0;';
    const textNode = document.createElement('span');
    textNode.textContent = String(message ?? '');
    el.append(iconWrap, textNode);
    wrap.appendChild(el);
    requestAnimationFrame(() => {
      el.style.opacity = '1';
      el.style.transform = 'translateY(0)';
    });
    window.setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(8px)';
      window.setTimeout(() => el.remove(), 220);
    }, 3600);
  }

  function _openModal({ title, message, confirmText, cancelText, danger, inputOpts }) {
    return new Promise((resolve) => {
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      const backdrop = document.createElement('div');
      backdrop.className = 'boo-modal-backdrop';
      backdrop.style.cssText = 'position:fixed;inset:0;z-index:10060;background:rgba(15,23,42,.56);backdrop-filter:blur(4px);display:flex;align-items:center;justify-content:center;padding:16px;';

      const card = document.createElement('div');
      card.className = 'boo-modal-card';
      card.setAttribute('role', 'dialog');
      card.setAttribute('aria-modal', 'true');
      card.style.cssText = `width:100%;max-width:440px;background:${isDark ? '#15182d' : '#ffffff'};border:1px solid ${isDark ? 'rgba(148,163,184,.25)' : '#e2e8f0'};border-radius:18px;box-shadow:0 24px 48px rgba(15,23,42,.26);padding:22px;color:${isDark ? '#f1f5f9' : '#0f172a'};`;

      const h3 = document.createElement('h3');
      h3.className = 'boo-modal-title';
      h3.textContent = title || 'Подтвердите действие';
      h3.style.cssText = `margin:0 0 8px;font-size:17px;font-weight:800;color:${isDark ? '#f8fafc' : '#0f172a'};`;

      const p = document.createElement('p');
      p.className = 'boo-modal-msg';
      p.textContent = message || '';
      p.style.cssText = `margin:0 0 ${inputOpts ? '12px' : '18px'};font-size:13.5px;line-height:1.45;color:${isDark ? '#cbd5e1' : '#475569'};white-space:pre-line;`;

      let inputEl = null;
      let errEl = null;
      if (inputOpts) {
        inputEl = document.createElement('input');
        inputEl.type = inputOpts.type || 'text';
        inputEl.placeholder = inputOpts.placeholder || '';
        inputEl.value = inputOpts.defaultValue || '';
        inputEl.style.cssText = `width:100%;box-sizing:border-box;padding:10px 12px;border-radius:10px;border:1px solid ${isDark ? 'rgba(148,163,184,.3)' : '#cbd5e1'};background:${isDark ? '#0f1224' : '#f8fafc'};color:${isDark ? '#f1f5f9' : '#0f172a'};font-size:14px;margin-bottom:6px;outline:none;`;
        errEl = document.createElement('div');
        errEl.style.cssText = 'min-height:16px;font-size:12px;color:#e11d48;margin-bottom:10px;font-weight:600;';
      }

      const actions = document.createElement('div');
      actions.className = 'boo-modal-actions';
      actions.style.cssText = 'display:flex;justify-content:flex-end;gap:10px;';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'boo-modal-btn boo-modal-btn--cancel';
      cancelBtn.textContent = cancelText || 'Отмена';
      cancelBtn.style.cssText = `min-height:36px;padding:8px 15px;border-radius:10px;border:1px solid ${isDark ? 'rgba(148,163,184,.28)' : '#e2e8f0'};background:${isDark ? '#222745' : '#f1f5f9'};color:${isDark ? '#e2e8f0' : '#334155'};font-size:13px;font-weight:700;cursor:pointer;`;

      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = `boo-modal-btn ${danger ? 'boo-modal-btn--danger' : 'boo-modal-btn--primary'}`;
      okBtn.textContent = confirmText || (inputOpts ? 'Сохранить' : 'Подтвердить');
      okBtn.style.cssText = `min-height:36px;padding:8px 15px;border-radius:10px;border:1px solid transparent;background:${danger ? '#e11d48' : '#4f46e5'};color:#ffffff;font-size:13px;font-weight:700;cursor:pointer;`;

      function close(val) {
        document.removeEventListener('keydown', onKey);
        backdrop.remove();
        resolve(val);
      }

      function submit() {
        if (!inputOpts) {
          close(true);
          return;
        }
        const val = inputEl.value;
        if (typeof inputOpts.validator === 'function') {
          const err = inputOpts.validator(val);
          if (err) {
            errEl.textContent = String(err);
            inputEl.focus();
            return;
          }
        }
        close(val);
      }

      function onKey(e) {
        if (e.key === 'Escape') close(inputOpts ? null : false);
        if (e.key === 'Enter' && inputOpts) {
          e.preventDefault();
          submit();
        }
      }

      cancelBtn.addEventListener('click', () => close(inputOpts ? null : false));
      okBtn.addEventListener('click', submit);
      backdrop.addEventListener('click', (e) => {
        if (e.target === backdrop) close(inputOpts ? null : false);
      });
      document.addEventListener('keydown', onKey);

      actions.append(cancelBtn, okBtn);
      card.append(h3);
      if (message) card.append(p);
      if (inputOpts) card.append(inputEl, errEl);
      card.append(actions);
      backdrop.append(card);
      document.body.appendChild(backdrop);
      if (inputEl) inputEl.focus();
      else okBtn.focus();
    });
  }

  function confirmDialog(opts) {
    const o = typeof opts === 'string' ? { message: opts } : (opts || {});
    return _openModal({
      title: o.title || 'Подтвердите действие',
      message: o.message || 'Вы уверены?',
      confirmText: o.confirmText || 'Подтвердить',
      cancelText: o.cancelText || 'Отмена',
      danger: Boolean(o.danger),
    });
  }

  function promptDialog(opts) {
    const o = typeof opts === 'string' ? { message: opts } : (opts || {});
    return _openModal({
      title: o.title || 'Введите значение',
      message: o.message || '',
      confirmText: o.confirmText || 'Сохранить',
      cancelText: o.cancelText || 'Отмена',
      danger: Boolean(o.danger),
      inputOpts: {
        placeholder: o.placeholder || '',
        defaultValue: o.defaultValue || '',
        type: o.type || 'text',
        validator: o.validator,
      },
    });
  }

  function applyTheme(theme) {
    const normalized = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', normalized);
    document.documentElement.classList.toggle('dark', normalized === 'dark');
    try { localStorage.setItem(THEME_KEY, normalized); } catch (_) {}
    const btn = document.getElementById('bs-admin-theme-toggle');
    if (btn) {
      btn.setAttribute('aria-label', normalized === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему');
      btn.setAttribute('title', normalized === 'dark' ? 'Светлая тема' : 'Тёмная тема');
      btn.setAttribute('aria-pressed', normalized === 'dark' ? 'true' : 'false');
      btn.innerHTML = icon(normalized === 'dark' ? 'sun' : 'moon');
    }
    return normalized;
  }

  function currentTheme() {
    const attr = document.documentElement.getAttribute('data-theme');
    if (attr === 'dark' || attr === 'light') return attr;
    try {
      const saved = localStorage.getItem(THEME_KEY);
      if (saved === 'dark' || saved === 'light') return saved;
    } catch (_) {}
    return 'light';
  }

  function toggleTheme() {
    return applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
  }

  function initThemeToggle() {
    applyTheme(currentTheme());
    const btn = document.getElementById('bs-admin-theme-toggle');
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = '1';
      btn.addEventListener('click', toggleTheme);
    }
  }

  // Declarative confirm binding for legacy/admin forms: data-admin-confirm="..."
  function bindConfirmForms() {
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
      if (ok) {
        form.dataset.adminConfirmed = '1';
        form.submit();
      }
    }, true);
  }

  window.AdminUI = { toast, confirm: confirmDialog, prompt: promptDialog, icon, applyTheme, toggleTheme, currentTheme };
  // Unified global aliases so existing code uses the same modern dialogs/toasts.
  window.booToast = toast;
  window.showToast = toast;
  window.booConfirm = confirmDialog;
  window.booPrompt = promptDialog;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      initThemeToggle();
      bindConfirmForms();
    });
  } else {
    initThemeToggle();
    bindConfirmForms();
  }
})();
