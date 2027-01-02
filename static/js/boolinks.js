/* ==========================================================================
   BooStudy v3.51.0 — BooLinks & Backlinks Frontend Component
   - Typing `[[` in any `<textarea data-boolinks="1">` opens BooUniversalSearch picker
   - Adds a compact `+ Ссылка` button below/beside the textarea
   - Renders `[[type:id|Label]]` into tactile colored chips with Phosphor icons
   - Shows hover-preview card (220ms delay, in-memory cache, RBAC-safe)
   - Loads backlinks («Упомянуто в…») into any container via API
   ========================================================================== */
(function () {
  'use strict';

  if (window.BooLinks) return;

  const BOOLINK_RE = /\[\[([a-z_]{2,40}):([^|\]]{1,128})\|([^\]]{1,255})\]\]/g;
  const ENTITY_META = {
    page: { icon: 'ph-compass', tone: 'slate', label: 'Раздел' },
    student: { icon: 'ph-user', tone: 'indigo', label: 'Ученик' },
    group: { icon: 'ph-users-three', tone: 'indigo', label: 'Группа' },
    lesson: { icon: 'ph-video-camera', tone: 'emerald', label: 'Урок' },
    assignment: { icon: 'ph-clipboard-text', tone: 'amber', label: 'Работа' },
    assignment_task: { icon: 'ph-file-text', tone: 'amber', label: 'Задача в работе' },
    task: { icon: 'ph-file-code', tone: 'violet', label: 'Задача банка' },
    analytics_matrix: { icon: 'ph-hash', tone: 'rose', label: 'Матрица' },
    analytics_tab: { icon: 'ph-chart-line-up', tone: 'rose', label: 'Аналитика' },
    checkpoint: { icon: 'ph-flag-checkered', tone: 'sky', label: 'Точка' },
    theory: { icon: 'ph-notebook', tone: 'teal', label: 'Теория' },
    course: { icon: 'ph-graduation-cap', tone: 'teal', label: 'Курс' },
    library_material: { icon: 'ph-folder-open', tone: 'slate', label: 'Материал' },
    storage_file: { icon: 'ph-folder-open', tone: 'slate', label: 'Файл' },
    material_asset: { icon: 'ph-paperclip', tone: 'slate', label: 'Библиотека' },
    workspace_file: { icon: 'ph-file', tone: 'slate', label: 'Файл' },
    template: { icon: 'ph-stack', tone: 'amber', label: 'Шаблон' },
    note_item: { icon: 'ph-lock-simple', tone: 'violet', label: 'Личная заметка' },
    family_comment: { icon: 'ph-chat-circle-text', tone: 'sky', label: 'Комментарий семье' },
    call_request: { icon: 'ph-tray', tone: 'amber', label: 'Обращение' },
  };

  const previewCache = new Map();
  const resolveCache = new Map();

  function escHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function csrfToken() {
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? (m.getAttribute('content') || '') : '';
  }

  function formatToken(item) {
    const safeLabel = String(item.title || item.label || item.type + ':' + item.id)
      .replace(/[\[\]|]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 120);
    return '[[' + item.type + ':' + item.id + '|' + safeLabel + ']]';
  }

  function insertAtCaret(textarea, token, replaceLen) {
    const start = Math.max(0, (textarea.selectionStart || 0) - (replaceLen || 0));
    const end = textarea.selectionEnd || 0;
    const before = textarea.value.slice(0, start);
    const after = textarea.value.slice(end);
    const spacer = after && !after.startsWith(' ') && !after.startsWith('\n') ? ' ' : '';
    textarea.value = before + token + spacer + after;
    const newPos = before.length + token.length + spacer.length;
    try {
      textarea.focus();
      textarea.setSelectionRange(newPos, newPos);
    } catch (_) {}
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    textarea.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function openPickerForTextarea(textarea, replaceLen) {
    if (!window.BooUniversalSearch) return;
    window.BooUniversalSearch.open({
      mode: 'picker',
      onSelect: function (item) {
        insertAtCaret(textarea, formatToken(item), replaceLen || 0);
      },
    });
  }

  function attach(textarea) {
    if (!textarea || textarea.dataset.boolinksBound === '1') return;
    textarea.dataset.boolinksBound = '1';

    textarea.addEventListener('input', function () {
      const pos = textarea.selectionStart || 0;
      if (pos >= 2 && textarea.value.slice(pos - 2, pos) === '[[') {
        openPickerForTextarea(textarea, 2);
      }
    });

    if (textarea.dataset.boolinksNoBtn === '1') return;

    const toolbar = document.createElement('div');
    toolbar.className = 'bl-toolbar';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'bl-add-btn';
    btn.innerHTML = '<i class="ph-bold ph-link-simple" aria-hidden="true"></i><span>+ Ссылка</span>';
    btn.title = 'Вставить BooLink (или введите [[ в тексте)';
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      openPickerForTextarea(textarea, 0);
    });
    const hint = document.createElement('span');
    hint.className = 'bl-add-hint';
    hint.textContent = 'Подсказка: введите [[ для быстрой ссылки';
    toolbar.append(btn, hint);
    textarea.insertAdjacentElement('afterend', toolbar);
  }

  function attachAll(root) {
    (root || document).querySelectorAll('textarea[data-boolinks="1"]').forEach(attach);
  }

  function hasTokens(text) {
    if (!text) return false;
    BOOLINK_RE.lastIndex = 0;
    return BOOLINK_RE.test(String(text));
  }

  async function resolveBatch(texts) {
    const clean = (Array.isArray(texts) ? texts : [texts]).filter(function (t) { return hasTokens(t); });
    if (!clean.length) return {};
    const combined = clean.join('\n');
    const missing = [];
    BOOLINK_RE.lastIndex = 0;
    let m;
    while ((m = BOOLINK_RE.exec(combined)) !== null) {
      const key = m[1].toLowerCase() + ':' + m[2].trim();
      if (!resolveCache.has(key)) missing.push(m[0]);
    }
    if (missing.length) {
      try {
        const resp = await fetch('/api/links/resolve', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
            Accept: 'application/json',
          },
          body: JSON.stringify({ text: missing.join('\n') }),
        });
        if (resp.ok) {
          const data = await resp.json();
          const map = (data && data.links) || {};
          Object.keys(map).forEach(function (k) { resolveCache.set(k, map[k]); });
        }
      } catch (_) {}
    }
    const out = {};
    resolveCache.forEach(function (v, k) { out[k] = v; });
    return out;
  }

  function renderHtml(text, resolvedMap) {
    const raw = String(text == null ? '' : text);
    const map = resolvedMap || {};
    let out = '';
    let lastIdx = 0;
    BOOLINK_RE.lastIndex = 0;
    let m;
    while ((m = BOOLINK_RE.exec(raw)) !== null) {
      out += escHtml(raw.slice(lastIdx, m.index));
      const etype = m[1].toLowerCase();
      const eid = m[2].trim();
      const fallbackLabel = m[3].trim();
      const key = etype + ':' + eid;
      const meta = ENTITY_META[etype] || { icon: 'ph-link-simple', tone: 'slate', label: 'Ссылка' };
      const info = map[key];
      if (info && info.accessible === false) {
        out += '<span class="bl-chip is-locked" title="Нет доступа к объекту">' +
          '<i class="ph-bold ph-lock-simple" aria-hidden="true"></i>' +
          '<span class="bl-chip-label">Недоступно</span></span>';
      } else {
        const url = (info && info.url) ? info.url : '';
        const tone = (info && info.tone) || meta.tone;
        const icon = (info && info.icon) || meta.icon;
        const label = (info && info.label) || fallbackLabel;
        if (url) {
          out += '<a class="bl-chip bl-tone-' + escHtml(tone) + '" href="' + escHtml(url) + '"' +
            ' data-bl-type="' + escHtml(etype) + '" data-bl-id="' + escHtml(eid) + '">' +
            '<i class="ph-bold ' + escHtml(icon) + '" aria-hidden="true"></i>' +
            '<span class="bl-chip-label">' + escHtml(label) + '</span></a>';
        } else {
          out += '<span class="bl-chip bl-tone-' + escHtml(tone) + '"' +
            ' data-bl-type="' + escHtml(etype) + '" data-bl-id="' + escHtml(eid) + '">' +
            '<i class="ph-bold ' + escHtml(icon) + '" aria-hidden="true"></i>' +
            '<span class="bl-chip-label">' + escHtml(label) + '</span></span>';
        }
      }
      lastIdx = m.index + m[0].length;
    }
    out += escHtml(raw.slice(lastIdx));
    return out.replace(/\n/g, '<br>');
  }

  async function hydrateContainers(root) {
    const nodes = Array.from((root || document).querySelectorAll('[data-boolinks-render]'));
    if (!nodes.length) return;
    const texts = nodes.map(function (n) { return n.getAttribute('data-boolinks-raw') || n.textContent || ''; });
    const map = await resolveBatch(texts);
    nodes.forEach(function (n, idx) {
      n.innerHTML = renderHtml(texts[idx], map);
    });
  }

  // Hover preview controller
  let previewCard = null;
  let previewTimer = 0;
  let hideTimer = 0;
  let activeChip = null;

  function ensurePreviewCard() {
    if (previewCard) return previewCard;
    previewCard = document.createElement('div');
    previewCard.className = 'bl-preview-card';
    previewCard.hidden = true;
    previewCard.addEventListener('mouseenter', function () { window.clearTimeout(hideTimer); });
    previewCard.addEventListener('mouseleave', scheduleHidePreview);
    document.body.appendChild(previewCard);
    return previewCard;
  }

  function scheduleHidePreview() {
    window.clearTimeout(previewTimer);
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(function () {
      if (previewCard) previewCard.hidden = true;
      activeChip = null;
    }, 160);
  }

  function positionCard(chip) {
    const card = ensurePreviewCard();
    const rect = chip.getBoundingClientRect();
    const cw = Math.min(320, window.innerWidth - 24);
    card.style.width = cw + 'px';
    let left = rect.left;
    if (left + cw > window.innerWidth - 12) left = window.innerWidth - cw - 12;
    if (left < 12) left = 12;
    let top = rect.bottom + 8;
    const ch = card.offsetHeight || 120;
    if (top + ch > window.innerHeight - 12 && rect.top - ch - 8 > 12) {
      top = rect.top - ch - 8;
    }
    card.style.left = Math.round(left) + 'px';
    card.style.top = Math.round(top) + 'px';
  }

  async function showPreviewForChip(chip) {
    const etype = chip.getAttribute('data-bl-type');
    const eid = chip.getAttribute('data-bl-id');
    if (!etype || !eid) return;
    const key = etype + ':' + eid;
    let data = previewCache.get(key);
    if (!data) {
      try {
        const resp = await fetch(
          '/api/links/preview?type=' + encodeURIComponent(etype) + '&id=' + encodeURIComponent(eid),
          { credentials: 'same-origin', headers: { Accept: 'application/json' } }
        );
        if (!resp.ok) return;
        const json = await resp.json();
        if (!json.success || !json.preview) return;
        data = json.preview;
        previewCache.set(key, data);
      } catch (_) {
        return;
      }
    }
    if (activeChip !== chip) return;
    const card = ensurePreviewCard();
    const meta = ENTITY_META[etype] || { icon: 'ph-link-simple', label: 'Объект' };
    card.innerHTML = '';

    const top = document.createElement('div');
    top.className = 'bl-preview-top';
    const typeEl = document.createElement('span');
    typeEl.className = 'bl-preview-type';
    typeEl.innerHTML = '<i class="ph-bold ' + escHtml(data.icon || meta.icon) + '" aria-hidden="true"></i>';
    typeEl.appendChild(document.createTextNode(' ' + meta.label));
    top.appendChild(typeEl);
    if (data.status) {
      const st = document.createElement('span');
      st.className = 'bl-preview-status';
      st.textContent = data.status;
      top.appendChild(st);
    }

    const title = document.createElement('div');
    title.className = 'bl-preview-title';
    title.textContent = data.title || '';

    const sub = document.createElement('div');
    sub.className = 'bl-preview-sub';
    sub.textContent = data.subtitle || '';

    card.append(top, title);
    if (data.subtitle) card.appendChild(sub);
    if (data.snippet) {
      const sn = document.createElement('div');
      sn.className = 'bl-preview-snippet';
      sn.textContent = data.snippet;
      card.appendChild(sn);
    }
    card.hidden = false;
    positionCard(chip);
  }

  document.addEventListener('mouseover', function (e) {
    const chip = e.target.closest('.bl-chip[data-bl-type][data-bl-id]');
    if (!chip) return;
    window.clearTimeout(hideTimer);
    if (activeChip === chip) return;
    activeChip = chip;
    window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(function () { showPreviewForChip(chip); }, 220);
  });
  document.addEventListener('mouseout', function (e) {
    const chip = e.target.closest('.bl-chip[data-bl-type][data-bl-id]');
    if (!chip) return;
    const related = e.relatedTarget;
    if (related && (chip.contains(related) || (previewCard && previewCard.contains(related)))) return;
    scheduleHidePreview();
  });
  window.addEventListener('scroll', scheduleHidePreview, { passive: true, capture: true });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && previewCard && !previewCard.hidden) {
      previewCard.hidden = true;
      activeChip = null;
    }
  });

  async function loadBacklinks(container, targetType, targetId, opts) {
    if (!container || !targetType || !targetId) return;
    opts = opts || {};
    container.innerHTML = '';
    try {
      const resp = await fetch(
        '/api/links/backlinks?type=' + encodeURIComponent(targetType) + '&id=' + encodeURIComponent(targetId),
        { credentials: 'same-origin', headers: { Accept: 'application/json' } }
      );
      if (!resp.ok) {
        if (opts.hideWhenEmpty) container.hidden = true;
        return;
      }
      const data = await resp.json();
      const links = (data && Array.isArray(data.backlinks)) ? data.backlinks : [];
      if (!links.length) {
        if (opts.hideWhenEmpty) {
          container.hidden = true;
          return;
        }
        container.hidden = false;
        container.innerHTML =
          '<div class="bl-backlinks">' +
          '<div class="bl-backlinks-head"><span><i class="ph-bold ph-link-simple" aria-hidden="true"></i> Упомянуто в…</span><span class="bl-backlinks-count">0</span></div>' +
          '<div class="bl-backlinks-empty">Пока нет обратных ссылок из заметок или итогов уроков.</div>' +
          '</div>';
        return;
      }

      container.hidden = false;
      const box = document.createElement('div');
      box.className = 'bl-backlinks';
      const head = document.createElement('div');
      head.className = 'bl-backlinks-head';
      head.innerHTML = '<span><i class="ph-bold ph-link-simple" aria-hidden="true"></i> Упомянуто в…</span>';
      const cnt = document.createElement('span');
      cnt.className = 'bl-backlinks-count';
      cnt.textContent = String(links.length);
      head.appendChild(cnt);

      const list = document.createElement('div');
      list.className = 'bl-backlinks-list';
      links.forEach(function (item) {
        const a = document.createElement('a');
        a.className = 'bl-backlink-item';
        a.href = item.source_url || '#';
        const ic = document.createElement('i');
        ic.className = 'ph-bold ' + (item.icon || 'ph-link-simple');
        ic.setAttribute('aria-hidden', 'true');
        const copy = document.createElement('div');
        copy.className = 'bl-backlink-copy';
        const t = document.createElement('div');
        t.className = 'bl-backlink-title';
        t.textContent = item.source_title || item.source_label || 'Запись';
        const m = document.createElement('div');
        m.className = 'bl-backlink-meta';
        const visLabel = item.visibility === 'private_teacher' ? 'Личное' : 'Семье';
        m.textContent = (item.source_label || 'Запись') + ' · ' + visLabel;
        copy.append(t, m);
        const arr = document.createElement('i');
        arr.className = 'ph-bold ph-arrow-up-right';
        arr.setAttribute('aria-hidden', 'true');
        a.append(ic, copy, arr);
        list.appendChild(a);
      });
      box.append(head, list);
      container.appendChild(box);
    } catch (_) {
      if (opts.hideWhenEmpty) container.hidden = true;
    }
  }

  function init() {
    attachAll(document);
    hydrateContainers(document);
    const mo = new MutationObserver(function (mutations) {
      mutations.forEach(function (mut) {
        mut.addedNodes.forEach(function (n) {
          if (n && n.nodeType === 1) {
            if (n.matches && n.matches('textarea[data-boolinks="1"]')) attach(n);
            else attachAll(n);
          }
        });
      });
    });
    mo.observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  window.BooLinks = {
    attach: attach,
    attachAll: attachAll,
    hasTokens: hasTokens,
    resolveBatch: resolveBatch,
    renderHtml: renderHtml,
    hydrateContainers: hydrateContainers,
    loadBacklinks: loadBacklinks,
    openPickerForTextarea: openPickerForTextarea,
    formatToken: formatToken,
  };
})();
