/**
 * BooStudy Mobile App Shell JS (v3.26.0)
 * - Quick Search overlay triggered by the App Bar magnifier icon
 * - Reusable Mobile Action Sheet (window.BooMobileShell.openActionSheet)
 * - Zero native alert/confirm/prompt, zero raw emojis
 */
(function () {
  'use strict';

  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  function initQuickSearch() {
    const openBtn = document.getElementById('boo-mbar-search-btn');
    const overlay = document.getElementById('boo-msearch-overlay');
    const input = document.getElementById('boo-msearch-input');
    const closeBtn = document.getElementById('boo-msearch-close');
    const resultsBox = document.getElementById('boo-msearch-results');
    if (!openBtn || !overlay || !input || !resultsBox) return;

    let timer = 0;
    const open = () => {
      if (window.BooUniversalSearch) {
        window.BooUniversalSearch.open({ mode: 'navigate' });
        return;
      }
      overlay.hidden = false;
      window.setTimeout(() => { try { input.focus(); } catch (_) {} }, 40);
    };
    const close = () => {
      overlay.hidden = true;
    };

    openBtn.addEventListener('click', open);
    closeBtn?.addEventListener('click', close);
    overlay.addEventListener('click', (e) => { if (e.target === overlay) close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !overlay.hidden) close(); });

    input.addEventListener('input', () => {
      window.clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 2) {
        resultsBox.innerHTML = '<div style="padding:10px 6px;font-size:12.5px;color:#94a3b8">Введите минимум 2 символа для поиска</div>';
        return;
      }
      resultsBox.innerHTML = '<div style="padding:10px 6px;font-size:12.5px;color:#64748b">Поиск...</div>';
      timer = window.setTimeout(async () => {
        try {
          const resp = await fetch('/api/global-search?q=' + encodeURIComponent(q), { credentials: 'same-origin' });
          const data = await resp.json().catch(() => ({}));
          const items = data.results || data.items || [];
          if (!Array.isArray(items) || !items.length) {
            resultsBox.innerHTML = '<div style="padding:10px 6px;font-size:12.5px;color:#94a3b8">Ничего не найдено</div>';
            return;
          }
          resultsBox.innerHTML = items.slice(0, 10).map((it) => {
            const title = esc(it.title || it.label || it.name || 'Результат');
            const sub = esc(it.type_label || it.category || it.subtitle || '');
            const url = esc(it.url || '#');
            return `<a href="${url}"><span>${title}</span><small style="color:#94a3b8;font-size:11px">${sub}</small></a>`;
          }).join('');
        } catch (_) {
          resultsBox.innerHTML = '<div style="padding:10px 6px;font-size:12.5px;color:#be123c">Не удалось выполнить поиск</div>';
        }
      }, 220);
    });
  }

  function openActionSheet(opts) {
    const title = String(opts?.title || '');
    const subtitle = String(opts?.subtitle || '');
    const actions = Array.isArray(opts?.actions) ? opts.actions : [];

    const backdrop = document.createElement('div');
    backdrop.className = 'boo-action-sheet-backdrop';

    const sheet = document.createElement('div');
    sheet.className = 'boo-action-sheet';
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');

    const headHtml = title
      ? `<div class="boo-as-head"><div class="boo-as-title">${esc(title)}</div>${subtitle ? `<div class="boo-as-sub">${esc(subtitle)}</div>` : ''}</div>`
      : '';

    const itemsHtml = actions.map((a, idx) => {
      const cls = 'boo-as-btn' + (a.danger ? ' is-danger' : '');
      if (a.href) {
        return `<a class="${cls}" href="${esc(a.href)}" ${a.download ? 'download' : ''} data-as-idx="${idx}"><i class="ph-bold ${esc(a.icon || 'ph-circle')}"></i><span>${esc(a.label)}</span></a>`;
      }
      return `<button type="button" class="${cls}" data-as-idx="${idx}"><i class="ph-bold ${esc(a.icon || 'ph-circle')}"></i><span>${esc(a.label)}</span></button>`;
    }).join('');

    sheet.innerHTML = `<div class="boo-more-sheet-grab" aria-hidden="true"></div>${headHtml}${itemsHtml}`;

    const close = () => {
      backdrop.remove();
      sheet.remove();
      document.removeEventListener('keydown', onEsc);
    };
    const onEsc = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('keydown', onEsc);
    backdrop.addEventListener('click', close);

    sheet.querySelectorAll('[data-as-idx]').forEach((el) => {
      el.addEventListener('click', () => {
        const act = actions[Number(el.dataset.asIdx)];
        close();
        if (act && typeof act.onClick === 'function') act.onClick();
      });
    });

    // Swipe down to dismiss
    let sy = null;
    sheet.addEventListener('touchstart', (e) => { sy = e.touches?.[0]?.clientY ?? null; }, { passive: true });
    sheet.addEventListener('touchmove', (e) => {
      if (sy === null) return;
      const dy = (e.touches?.[0]?.clientY ?? 0) - sy;
      if (dy > 0) sheet.style.transform = `translateY(${dy}px)`;
    }, { passive: true });
    sheet.addEventListener('touchend', (e) => {
      if (sy === null) return;
      const dy = (e.changedTouches?.[0]?.clientY ?? 0) - sy;
      sy = null;
      if (dy > 70) close();
      else sheet.style.transform = '';
    }, { passive: true });

    document.body.appendChild(backdrop);
    document.body.appendChild(sheet);
    return { close };
  }

  document.addEventListener('DOMContentLoaded', initQuickSearch);
  window.BooMobileShell = { openActionSheet };
})();
