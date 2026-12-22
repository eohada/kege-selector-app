/* BooStudy unified CSP-compatible modal dialogs (no native alert/confirm/prompt). */
(function () {
  if (window.__booDialogsReady) return;
  window.__booDialogsReady = true;

  function ensureStyles() {
    if (document.getElementById('boo-dialogs-style')) return;
    const style = document.createElement('style');
    style.id = 'boo-dialogs-style';
    style.textContent =
      '.boo-modal-backdrop{position:fixed;inset:0;z-index:9999;background:rgba(15,23,42,.48);backdrop-filter:blur(4px);display:flex;align-items:center;justify-content:center;padding:16px;}' +
      '.boo-modal-card{width:100%;max-width:420px;background:#fff;border:1px solid #e2e8f0;border-radius:20px;box-shadow:0 24px 48px rgba(15,23,42,.18);padding:22px;font-family:inherit;color:#0f172a;}' +
      '.boo-modal-title{font-size:17px;font-weight:800;margin:0 0 8px;color:#0f172a;}' +
      '.boo-modal-msg{font-size:13.5px;line-height:1.45;color:#475569;margin:0 0 18px;}' +
      '.boo-modal-actions{display:flex;justify-content:flex-end;gap:10px;}' +
      '.boo-modal-btn{border-radius:12px;padding:9px 16px;font-size:13px;font-weight:700;cursor:pointer;border:1px solid transparent;transition:background .15s ease;}' +
      '.boo-modal-btn--cancel{background:#f1f5f9;color:#334155;border-color:#e2e8f0;}' +
      '.boo-modal-btn--cancel:hover{background:#e2e8f0;}' +
      '.boo-modal-btn--primary{background:#4f46e5;color:#fff;}' +
      '.boo-modal-btn--primary:hover{background:#4338ca;}' +
      '.boo-modal-btn--danger{background:#e11d48;color:#fff;}' +
      '.boo-modal-btn--danger:hover{background:#be123c;}' +
      '.boo-toast-wrap{position:fixed;bottom:20px;right:20px;z-index:10000;display:flex;flex-direction:column;gap:8px;pointer-events:none;}' +
      '.boo-toast-item{pointer-events:auto;padding:11px 16px;border-radius:14px;font-size:13px;font-weight:700;box-shadow:0 10px 25px rgba(15,23,42,.14);border:1px solid #e2e8f0;background:#fff;color:#0f172a;}' +
      '.boo-toast-item--success{background:#ecfdf5;border-color:#a7f3d0;color:#065f46;}' +
      '.boo-toast-item--error{background:#fff1f2;border-color:#fecdd3;color:#9f1239;}';
    document.head.appendChild(style);
  }

  window.booToast = function (message, type) {
    if (typeof window.showToast === 'function') {
      window.showToast(message, type || 'info');
      return;
    }
    ensureStyles();
    let wrap = document.getElementById('boo-toast-wrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'boo-toast-wrap';
      wrap.className = 'boo-toast-wrap';
      document.body.appendChild(wrap);
    }
    const el = document.createElement('div');
    el.className = 'boo-toast-item' + (type === 'success' ? ' boo-toast-item--success' : type === 'error' ? ' boo-toast-item--error' : '');
    el.textContent = String(message || '');
    wrap.appendChild(el);
    window.setTimeout(function () { el.remove(); }, 3500);
  };

  window.booConfirm = function (opts) {
    opts = typeof opts === 'string' ? { message: opts } : (opts || {});
    ensureStyles();
    return new Promise(function (resolve) {
      const backdrop = document.createElement('div');
      backdrop.className = 'boo-modal-backdrop';
      const card = document.createElement('div');
      card.className = 'boo-modal-card';
      card.setAttribute('role', 'dialog');
      card.setAttribute('aria-modal', 'true');

      const title = document.createElement('h3');
      title.className = 'boo-modal-title';
      title.textContent = opts.title || 'Подтвердите действие';

      const msg = document.createElement('p');
      msg.className = 'boo-modal-msg';
      msg.textContent = opts.message || 'Вы уверены?';

      const actions = document.createElement('div');
      actions.className = 'boo-modal-actions';

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'boo-modal-btn boo-modal-btn--cancel';
      cancelBtn.textContent = opts.cancelText || 'Отмена';

      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'boo-modal-btn ' + (opts.danger ? 'boo-modal-btn--danger' : 'boo-modal-btn--primary');
      okBtn.textContent = opts.confirmText || 'Подтвердить';

      function close(result) {
        document.removeEventListener('keydown', onKey);
        backdrop.remove();
        resolve(result);
      }
      function onKey(e) {
        if (e.key === 'Escape') close(false);
      }

      cancelBtn.addEventListener('click', function () { close(false); });
      okBtn.addEventListener('click', function () { close(true); });
      backdrop.addEventListener('click', function (e) { if (e.target === backdrop) close(false); });
      document.addEventListener('keydown', onKey);

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(title);
      card.appendChild(msg);
      card.appendChild(actions);
      backdrop.appendChild(card);
      document.body.appendChild(backdrop);
      okBtn.focus();
    });
  };

  window.booAlert = function (opts) {
    opts = typeof opts === 'string' ? { message: opts } : (opts || {});
    ensureStyles();
    return new Promise(function (resolve) {
      const backdrop = document.createElement('div');
      backdrop.className = 'boo-modal-backdrop';
      const card = document.createElement('div');
      card.className = 'boo-modal-card';
      const title = document.createElement('h3');
      title.className = 'boo-modal-title';
      title.textContent = opts.title || 'Уведомление';
      const msg = document.createElement('p');
      msg.className = 'boo-modal-msg';
      msg.textContent = opts.message || '';
      const actions = document.createElement('div');
      actions.className = 'boo-modal-actions';
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'boo-modal-btn boo-modal-btn--primary';
      okBtn.textContent = opts.buttonText || 'Понятно';
      function close() { document.removeEventListener('keydown', onKey); backdrop.remove(); resolve(); }
      function onKey(e) { if (e.key === 'Escape' || e.key === 'Enter') close(); }
      okBtn.addEventListener('click', close);
      backdrop.addEventListener('click', function (e) { if (e.target === backdrop) close(); });
      document.addEventListener('keydown', onKey);
      actions.appendChild(okBtn);
      card.appendChild(title);
      card.appendChild(msg);
      card.appendChild(actions);
      backdrop.appendChild(card);
      document.body.appendChild(backdrop);
      okBtn.focus();
    });
  };
})();
