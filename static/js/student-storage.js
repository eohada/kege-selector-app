/**
 * BooStudentStorage — Reusable Two-Panel Mini File Manager & In-Site Preview Lightbox (v3.23.0)
 * Used on /storage (student) AND inside /library ("Хранилища учеников" teacher tab).
 * Zero native alert/confirm/prompt. Zero raw emojis. Full Light + Dark theme support.
 */
(function () {
  'use strict';

  const FOLDER_COLOR_MAP = {
    indigo: '#4f46e5',
    emerald: '#059669',
    amber: '#d97706',
    rose: '#e11d48',
    blue: '#2563eb',
    slate: '#64748b',
  };

  const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function injectStyles() {
    if (document.getElementById('boo-storage-styles')) return;
    const st = document.createElement('style');
    st.id = 'boo-storage-styles';
    st.textContent = `
      .bst-shell{display:grid;grid-template-columns:240px minmax(0,1fr);gap:14px;min-height:560px;font-family:Inter,ui-sans-serif,system-ui,-apple-system,sans-serif;color:#0f172a}
      @media(max-width:860px){.bst-shell{grid-template-columns:1fr}}
      .bst-sidebar,.bst-main{background:#fff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;display:flex;flex-direction:column}
      [data-theme="dark"] .bst-shell,.dark .bst-shell{color:#f1f5f9}
      [data-theme="dark"] .bst-sidebar,[data-theme="dark"] .bst-main,.dark .bst-sidebar,.dark .bst-main{background:#0f172a;border-color:#1e293b}
      .bst-side-head{padding:12px 14px;border-bottom:1px solid #e2e8f0;display:flex;align-items:center;justify-content:space-between;font-size:12.5px;font-weight:800}
      [data-theme="dark"] .bst-side-head,.dark .bst-side-head{border-bottom-color:#1e293b}
      .bst-nav{padding:8px;display:flex;flex-direction:column;gap:2px;overflow-y:auto;flex:1}
      .bst-nav-btn{width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px;border:0;border-radius:9px;background:transparent;color:#334155;font-size:12px;font-weight:600;cursor:pointer;text-align:left}
      .bst-nav-btn:hover{background:#f1f5f9;color:#0f172a}
      .bst-nav-btn.is-active{background:#eef2ff;color:#4338ca;font-weight:800}
      [data-theme="dark"] .bst-nav-btn,.dark .bst-nav-btn{color:#cbd5e1}
      [data-theme="dark"] .bst-nav-btn:hover,.dark .bst-nav-btn:hover{background:#1e293b;color:#f8fafc}
      [data-theme="dark"] .bst-nav-btn.is-active,.dark .bst-nav-btn.is-active{background:rgba(79,70,229,.22);color:#c7d2fe}
      .bst-nav-cnt{font-size:10.5px;color:#64748b;font-weight:700;font-variant-numeric:tabular-nums}
      .bst-sep{height:1px;background:#e2e8f0;margin:6px 4px}
      [data-theme="dark"] .bst-sep,.dark .bst-sep{background:#1e293b}
      .bst-toolbar{padding:12px 14px;border-bottom:1px solid #e2e8f0;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;background:#f8fafc}
      [data-theme="dark"] .bst-toolbar,.dark .bst-toolbar{background:#0b1120;border-bottom-color:#1e293b}
      .bst-input{height:32px;border:1px solid #cbd5e1;border-radius:9px;padding:0 10px;font-size:12px;color:#0f172a;background:#fff;outline:none}
      .bst-input:focus{border-color:#4f46e5;box-shadow:0 0 0 3px rgba(79,70,229,.14)}
      [data-theme="dark"] .bst-input,.dark .bst-input{background:#1e293b;border-color:#334155;color:#f1f5f9}
      .bst-btn{display:inline-flex;align-items:center;gap:5px;height:32px;padding:0 10px;border-radius:9px;border:1px solid #cbd5e1;background:#fff;color:#1e293b;font-size:12px;font-weight:700;cursor:pointer;white-space:nowrap}
      .bst-btn:hover{background:#f1f5f9}
      .bst-btn.is-primary{background:#4f46e5;border-color:#4338ca;color:#fff}
      .bst-btn.is-primary:hover{background:#4338ca}
      .bst-btn.is-danger{color:#be123c;border-color:#fda4af;background:#fff1f2}
      [data-theme="dark"] .bst-btn,.dark .bst-btn{background:#1e293b;border-color:#334155;color:#e2e8f0}
      [data-theme="dark"] .bst-btn.is-primary,.dark .bst-btn.is-primary{background:#4f46e5;border-color:#6366f1;color:#fff}
      [data-theme="dark"] .bst-btn.is-danger,.dark .bst-btn.is-danger{background:rgba(244,63,94,.16);border-color:rgba(251,113,133,.4);color:#fda4af}
      .bst-drop-area{flex:1;padding:14px;overflow-y:auto;position:relative}
      .bst-drop-area.is-dragover{outline:2px dashed #4f46e5;outline-offset:-8px;background:rgba(79,70,229,.05)}
      .bst-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
      .bst-list{display:flex;flex-direction:column;gap:6px}
      .bst-card{border:1px solid #e2e8f0;border-radius:12px;padding:11px;background:#fff;display:flex;flex-direction:column;gap:8px;cursor:pointer;transition:border-color .12s,box-shadow .12s,transform .08s}
      .bst-card:hover{border-color:#818cf8;box-shadow:0 6px 18px -10px rgba(79,70,229,.25);transform:translateY(-1px)}
      [data-theme="dark"] .bst-card,.dark .bst-card{background:#1e293b;border-color:#334155}
      .bst-list .bst-card{flex-direction:row;align-items:center;justify-content:space-between;padding:9px 12px}
      .bst-ext-badge{display:inline-flex;align-items:center;justify-content:center;padding:2px 6px;border-radius:6px;font-size:10px;font-weight:800;text-transform:uppercase;background:#eef2ff;color:#4338ca;flex-shrink:0}
      .bst-ext-badge.is-pdf{background:#fee2e2;color:#b91c1c}
      .bst-ext-badge.is-img{background:#d1fae5;color:#047857}
      .bst-ext-badge.is-py{background:#fef3c7;color:#b45309}
      .bst-ext-badge.is-note{background:#e0e7ff;color:#3730a3}
      .bst-src-tag{display:inline-flex;align-items:center;gap:3px;font-size:10px;font-weight:700;padding:2px 6px;border-radius:99px;background:#dbeafe;color:#1e40af;white-space:nowrap;flex-shrink:0}
      [data-theme="dark"] .bst-src-tag,.dark .bst-src-tag{background:rgba(59,130,246,.22);color:#93c5fd}
      .bst-modal-bg{position:fixed;inset:0;z-index:100040;background:rgba(15,23,42,.62);backdrop-filter:blur(4px);display:flex;align-items:center;justify-content:center;padding:18px}
      .bst-modal{background:#fff;color:#0f172a;border:1px solid #cbd5e1;border-radius:16px;overflow:hidden;display:flex;flex-direction:column;box-shadow:0 24px 64px -16px rgba(15,23,42,.45);max-width:96vw;max-height:92vh}
      [data-theme="dark"] .bst-modal,.dark .bst-modal{background:#0f172a;color:#f1f5f9;border-color:#334155}
      .bst-lightbox{width:min(1180px,94vw);height:min(860px,90vh)}
      .bst-lb-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:11px 16px;border-bottom:1px solid #e2e8f0;background:#f8fafc;flex-shrink:0}
      [data-theme="dark"] .bst-lb-head,.dark .bst-lb-head{background:#0b1120;border-bottom-color:#1e293b}
      .bst-lb-body{flex:1;overflow:auto;display:flex;align-items:center;justify-content:center;background:#f1f5f9;padding:12px}
      [data-theme="dark"] .bst-lb-body,.dark .bst-lb-body{background:#020617}
      .bst-lb-pre{width:100%;height:100%;overflow:auto;background:#fff;color:#0f172a;border:1px solid #e2e8f0;border-radius:10px;padding:14px;font-family:"JetBrains Mono",ui-monospace,monospace;font-size:12px;line-height:1.6;white-space:pre;margin:0}
      [data-theme="dark"] .bst-lb-pre,.dark .bst-lb-pre{background:#0b1120;color:#e2e8f0;border-color:#1e293b}
      .bst-toast{position:fixed;bottom:18px;right:18px;z-index:100080;background:#0f172a;color:#fff;padding:9px 14px;border-radius:10px;font-size:12px;font-weight:700;box-shadow:0 12px 30px -8px rgba(15,23,42,.45)}
    `;
    document.head.appendChild(st);
  }

  function toast(msg, tone) {
    const el = document.createElement('div');
    el.className = 'bst-toast';
    if (tone === 'error') el.style.background = '#be123c';
    el.textContent = msg;
    document.body.appendChild(el);
    window.setTimeout(() => el.remove(), 2600);
  }

  function modalShell(title, bodyHtml, widthPx) {
    const bg = document.createElement('div');
    bg.className = 'bst-modal-bg';
    bg.innerHTML = `
      <div class="bst-modal" style="width:${widthPx || 460}px" role="dialog" aria-modal="true">
        <div class="bst-lb-head">
          <strong style="font-size:14px">${esc(title)}</strong>
          <button type="button" class="bst-btn" data-bst-close style="height:28px;padding:0 8px"><i class="ph-bold ph-x"></i></button>
        </div>
        <div style="padding:14px 16px;overflow:auto">${bodyHtml}</div>
      </div>`;
    const close = () => bg.remove();
    bg.addEventListener('click', (e) => { if (e.target === bg || e.target.closest('[data-bst-close]')) close(); });
    document.body.appendChild(bg);
    return { bg, close };
  }

  function confirmModal(title, message) {
    return new Promise((resolve) => {
      const { bg, close } = modalShell(title, `
        <p style="margin:0 0 14px;font-size:13px;line-height:1.5">${esc(message)}</p>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <button type="button" class="bst-btn" data-no>Отмена</button>
          <button type="button" class="bst-btn is-danger" data-yes>Удалить</button>
        </div>
      `, 400);
      bg.querySelector('[data-no]').addEventListener('click', () => { close(); resolve(false); });
      bg.querySelector('[data-yes]').addEventListener('click', () => { close(); resolve(true); });
    });
  }

  function openLightbox(item, opts) {
    const onSaveNote = opts?.onSaveNote;
    const bg = document.createElement('div');
    bg.className = 'bst-modal-bg';
    bg.id = 'boo-file-lightbox';
    const isImg = ['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(item.ext);
    const isPdf = item.ext === 'pdf';
    const isText = Boolean(item.can_text_preview);
    const isNote = item.kind === 'note';

    const bodyContent = isNote
      ? `<div style="width:100%;max-width:780px;display:flex;flex-direction:column;gap:10px;align-self:stretch">
           <input type="text" id="bst-lb-note-title" class="bst-input" value="${esc(item.title || item.display_name)}" style="font-weight:700">
           <textarea id="bst-lb-note-content" class="bst-input" style="flex:1;padding:12px;height:100%;min-height:360px;resize:none;line-height:1.55">${esc(item.content || '')}</textarea>
           <div style="display:flex;justify-content:flex-end"><button type="button" class="bst-btn is-primary" id="bst-lb-note-save">Сохранить заметку</button></div>
         </div>`
      : isPdf && item.preview_url
        ? `<iframe src="${esc(item.preview_url)}" style="width:100%;height:100%;border:0;border-radius:8px;background:#fff" title="${esc(item.display_name)}"></iframe>`
        : isImg && item.preview_url
          ? `<img id="bst-lb-img" src="${esc(item.preview_url)}" alt="${esc(item.display_name)}" style="max-width:100%;max-height:100%;object-fit:contain;border-radius:8px;transition:transform .14s">`
          : isText
            ? `<pre class="bst-lb-pre" id="bst-lb-code">Загрузка предпросмотра...</pre>`
            : `<div style="text-align:center;padding:36px;color:#64748b"><i class="ph-bold ph-file" style="font-size:42px"></i><p style="margin:10px 0 14px">Предпросмотр для .${esc(item.ext)} недоступен — скачайте файл.</p><a class="bst-btn is-primary" href="${esc(item.download_url)}" style="text-decoration:none"><i class="ph-bold ph-download-simple"></i> Скачать</a></div>`;

    bg.innerHTML = `
      <div class="bst-modal bst-lightbox" role="dialog" aria-modal="true" aria-label="${esc(item.display_name)}">
        <div class="bst-lb-head">
          <div style="display:flex;align-items:center;gap:8px;min-width:0">
            <span class="bst-ext-badge ${isPdf ? 'is-pdf' : (isImg ? 'is-img' : (item.ext === 'py' ? 'is-py' : (isNote ? 'is-note' : '')))}">${esc(item.ext)}</span>
            <strong style="font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.display_name)}</strong>
            <span style="font-size:11px;color:#64748b;white-space:nowrap">${esc(item.formatted_size || '')}</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-shrink:0">
            ${isImg ? `<button type="button" class="bst-btn" data-zoom="-0.25">-</button><button type="button" class="bst-btn" data-zoom="reset">100%</button><button type="button" class="bst-btn" data-zoom="0.25">+</button>` : ''}
            ${isText ? `<button type="button" class="bst-btn" id="bst-lb-copy"><i class="ph-bold ph-copy"></i> Копировать</button>` : ''}
            ${item.download_url ? `<a class="bst-btn is-primary" href="${esc(item.download_url)}" style="text-decoration:none"><i class="ph-bold ph-download-simple"></i> Скачать</a>` : ''}
            <button type="button" class="bst-btn" data-lb-close><i class="ph-bold ph-x"></i></button>
          </div>
        </div>
        <div class="bst-lb-body">${bodyContent}</div>
      </div>`;

    const onKey = (e) => { if (e.key === 'Escape') { bg.remove(); document.removeEventListener('keydown', onKey); } };
    document.addEventListener('keydown', onKey);
    bg.addEventListener('click', (e) => {
      if (e.target === bg || e.target.closest('[data-lb-close]')) {
        bg.remove();
        document.removeEventListener('keydown', onKey);
      }
    });
    document.body.appendChild(bg);

    let zoom = 1;
    bg.querySelectorAll('[data-zoom]').forEach((b) => {
      b.addEventListener('click', () => {
        const img = bg.querySelector('#bst-lb-img');
        if (!img) return;
        zoom = b.dataset.zoom === 'reset' ? 1 : Math.max(0.4, Math.min(4, zoom + Number(b.dataset.zoom)));
        img.style.transform = `scale(${zoom})`;
      });
    });

    if (isText && item.text_preview_url) {
      fetch(item.text_preview_url, { credentials: 'same-origin' })
        .then((r) => r.json())
        .then((d) => {
          const pre = bg.querySelector('#bst-lb-code');
          if (!pre) return;
          const raw = d.success ? String(d.content || '') : (d.error || 'Не удалось загрузить файл');
          pre.textContent = raw;
          bg.querySelector('#bst-lb-copy')?.addEventListener('click', () => {
            navigator.clipboard?.writeText(raw);
            toast('Скопировано');
          });
        })
        .catch(() => {
          const pre = bg.querySelector('#bst-lb-code');
          if (pre) pre.textContent = 'Ошибка загрузки файла';
        });
    }

    bg.querySelector('#bst-lb-note-save')?.addEventListener('click', async () => {
      const title = bg.querySelector('#bst-lb-note-title').value.trim();
      const content = bg.querySelector('#bst-lb-note-content').value;
      if (!title || !onSaveNote) return;
      await onSaveNote(item.id, title, content);
      bg.remove();
    });
  }

  function mount(root, options) {
    injectStyles();
    const studentUserId = Number(options.studentUserId);
    const isTeacherView = Boolean(options.isTeacherView);
    const state = {
      folders: [],
      items: [],
      counts: {},
      filter: 'all', // 'all' | 'teacher' | 'student' | 'pinned' | folder_id
      query: '',
      sort: 'newest',
      viewMode: 'grid',
    };

    async function api(url, opts) {
      const resp = await fetch(url, {
        credentials: 'same-origin',
        headers: {
          ...(opts?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
          'X-CSRFToken': csrfToken(),
        },
        ...opts,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.success === false) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      return data;
    }

    async function load() {
      try {
        const data = await api(`/storage/api/state?student_user_id=${studentUserId}`);
        state.folders = data.folders || [];
        state.items = data.items || [];
        state.counts = data.counts || {};
        render();
      } catch (e) {
        root.innerHTML = `<div style="padding:24px;text-align:center;color:#be123c">${esc(e.message)}</div>`;
      }
    }

    function filteredItems() {
      const q = state.query.trim().toLowerCase();
      let list = state.items.filter((it) => {
        if (state.filter === 'teacher' && it.source !== 'teacher') return false;
        if (state.filter === 'student' && it.source !== 'student') return false;
        if (state.filter === 'pinned' && !it.pinned) return false;
        if (!['all', 'teacher', 'student', 'pinned'].includes(state.filter) && it.folder_id !== state.filter) return false;
        if (q && !(`${it.display_name} ${it.note || ''} ${it.file_name || ''}`).toLowerCase().includes(q)) return false;
        return true;
      });
      if (state.sort === 'name') list.sort((a, b) => a.display_name.localeCompare(b.display_name, 'ru'));
      else if (state.sort === 'size') list.sort((a, b) => (b.file_size || 0) - (a.file_size || 0));
      return list;
    }

    function extClass(ext) {
      if (ext === 'pdf') return 'is-pdf';
      if (['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(ext)) return 'is-img';
      if (ext === 'py') return 'is-py';
      if (ext === 'note') return 'is-note';
      return '';
    }

    function render() {
      const items = filteredItems();
      const folderNavHtml = state.folders.map((f) => `
        <div style="display:flex;align-items:center;gap:2px">
          <button type="button" class="bst-nav-btn ${state.filter === f.id ? 'is-active' : ''}" data-filter="${esc(f.id)}" style="flex:1">
            <span style="display:inline-flex;align-items:center;gap:6px;min-width:0;overflow:hidden">
              <i class="ph-bold ${esc(f.icon || 'ph-folder')}" style="color:${FOLDER_COLOR_MAP[f.color] || '#4f46e5'}"></i>
              <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</span>
            </span>
            <span class="bst-nav-cnt">${f.count || 0}</span>
          </button>
          <button type="button" class="bst-btn" data-folder-del="${esc(f.id)}" title="Удалить папку" style="height:24px;width:24px;padding:0;justify-content:center;border:0;background:transparent;color:#94a3b8"><i class="ph-bold ph-trash"></i></button>
        </div>
      `).join('');

      const cardsHtml = items.length ? items.map((it) => `
        <article class="bst-card" data-item-id="${esc(it.id)}">
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;min-width:0">
            <div style="display:flex;align-items:center;gap:8px;min-width:0">
              <span class="bst-ext-badge ${extClass(it.ext)}">${esc(it.ext)}</span>
              <strong style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.display_name)}</strong>
            </div>
            ${it.source === 'teacher' ? '<span class="bst-src-tag">От преподавателя</span>' : ''}
          </div>
          ${it.note ? `<div style="font-size:11.5px;color:#64748b;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">${esc(it.note)}</div>` : ''}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:10.5px;color:#94a3b8">
            <span>${esc(it.formatted_size)} · ${esc((it.added_at || '').replace('T', ' ').slice(0, 10))}</span>
            <div style="display:inline-flex;gap:4px" data-no-open>
              ${it.download_url ? `<a class="bst-btn" href="${esc(it.download_url)}" title="Скачать" style="height:24px;padding:0 6px;text-decoration:none"><i class="ph-bold ph-download-simple"></i></a>` : ''}
              <button type="button" class="bst-btn" data-edit-item="${esc(it.id)}" title="Заметка / Переименовать" style="height:24px;padding:0 6px"><i class="ph-bold ph-pencil-simple"></i></button>
              <button type="button" class="bst-btn" data-del-item="${esc(it.id)}" title="Удалить" style="height:24px;padding:0 6px;color:#be123c"><i class="ph-bold ph-trash"></i></button>
            </div>
          </div>
        </article>
      `).join('') : '<div style="padding:48px 16px;text-align:center;color:#64748b;font-size:13px">В этой папке пока пусто. Перетащите файл сюда или нажмите «Загрузить файл».</div>';

      root.innerHTML = `
        <div class="bst-shell">
          <aside class="bst-sidebar">
            <div class="bst-side-head">
              <span>${isTeacherView ? 'Папки ученика' : 'Моё хранилище'}</span>
              <button type="button" class="bst-btn" id="bst-new-folder-btn" style="height:24px;padding:0 7px;font-size:11px">+ Папка</button>
            </div>
            <nav class="bst-nav">
              <button type="button" class="bst-nav-btn ${state.filter === 'all' ? 'is-active' : ''}" data-filter="all"><span><i class="ph-bold ph-files"></i> Все файлы</span><span class="bst-nav-cnt">${state.counts.all || 0}</span></button>
              <button type="button" class="bst-nav-btn ${state.filter === 'teacher' ? 'is-active' : ''}" data-filter="teacher"><span><i class="ph-bold ph-chalkboard-teacher"></i> От преподавателя</span><span class="bst-nav-cnt">${state.counts.teacher || 0}</span></button>
              <button type="button" class="bst-nav-btn ${state.filter === 'student' ? 'is-active' : ''}" data-filter="student"><span><i class="ph-bold ph-user"></i> Мои файлы</span><span class="bst-nav-cnt">${state.counts.student || 0}</span></button>
              <button type="button" class="bst-nav-btn ${state.filter === 'pinned' ? 'is-active' : ''}" data-filter="pinned"><span><i class="ph-bold ph-push-pin"></i> Избранное</span><span class="bst-nav-cnt">${state.counts.pinned || 0}</span></button>
              <div class="bst-sep"></div>
              ${folderNavHtml}
            </nav>
          </aside>
          <section class="bst-main">
            <div class="bst-toolbar">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1">
                <input type="search" id="bst-search" class="bst-input" value="${esc(state.query)}" placeholder="Поиск по файлам и заметкам..." style="min-width:190px;flex:1;max-width:300px">
                <select id="bst-sort" class="bst-input" aria-label="Сортировка" style="min-width:130px">
                  <option value="newest" ${state.sort === 'newest' ? 'selected' : ''}>Сначала новые</option>
                  <option value="name" ${state.sort === 'name' ? 'selected' : ''}>По названию</option>
                  <option value="size" ${state.sort === 'size' ? 'selected' : ''}>По размеру</option>
                </select>
                <button type="button" class="bst-btn" id="bst-view-toggle" title="Переключить вид">${state.viewMode === 'grid' ? 'Список' : 'Сетка'}</button>
              </div>
              <div style="display:flex;align-items:center;gap:6px">
                <button type="button" class="bst-btn" id="bst-new-note-btn"><i class="ph-bold ph-note-pencil"></i> + Заметка</button>
                <button type="button" class="bst-btn is-primary" id="bst-upload-btn"><i class="ph-bold ph-upload-simple"></i> Загрузить файл</button>
                <input type="file" id="bst-file-input" style="display:none">
              </div>
            </div>
            <div class="bst-drop-area" id="bst-drop-area">
              <div class="${state.viewMode === 'grid' ? 'bst-grid' : 'bst-list'}">${cardsHtml}</div>
            </div>
          </section>
        </div>
      `;

      // Events
      root.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => { state.filter = b.dataset.filter; render(); }));
      root.querySelector('#bst-search')?.addEventListener('input', (e) => { state.query = e.target.value; render(); });
      root.querySelector('#bst-sort')?.addEventListener('change', (e) => { state.sort = e.target.value; render(); });
      root.querySelector('#bst-view-toggle')?.addEventListener('click', () => { state.viewMode = state.viewMode === 'grid' ? 'list' : 'grid'; render(); });

      root.querySelector('#bst-new-folder-btn')?.addEventListener('click', () => {
        const { bg, close } = modalShell('Новая папка', `
          <div style="display:flex;flex-direction:column;gap:10px">
            <input type="text" id="bst-fn-name" class="bst-input" placeholder="Например: ЕГЭ №6 Черепаха">
            <select id="bst-fn-color" class="bst-input">
              <option value="indigo">Индиго</option>
              <option value="emerald">Изумрудный</option>
              <option value="amber">Янтарный</option>
              <option value="rose">Красный</option>
              <option value="blue">Синий</option>
              <option value="slate">Серый</option>
            </select>
            <div style="display:flex;justify-content:flex-end;gap:6px">
              <button type="button" class="bst-btn" data-bst-close>Отмена</button>
              <button type="button" class="bst-btn is-primary" id="bst-fn-save">Создать</button>
            </div>
          </div>
        `);
        bg.querySelector('#bst-fn-save').addEventListener('click', async () => {
          const name = bg.querySelector('#bst-fn-name').value.trim();
          const color = bg.querySelector('#bst-fn-color').value;
          if (!name) return;
          try {
            const d = await api('/storage/api/folders', { method: 'POST', body: JSON.stringify({ student_user_id: studentUserId, name, color }) });
            state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
            close(); render(); toast('Папка создана');
          } catch (e) { toast(e.message, 'error'); }
        });
      });

      root.querySelectorAll('[data-folder-del]').forEach((b) => b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const ok = await confirmModal('Удалить папку?', 'Файлы и заметки внутри НЕ удалятся — они перейдут в «Все файлы».');
        if (!ok) return;
        try {
          const d = await api(`/storage/api/folders/${encodeURIComponent(b.dataset.folderDel)}`, { method: 'DELETE', body: JSON.stringify({ student_user_id: studentUserId }) });
          state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
          if (state.filter === b.dataset.folderDel) state.filter = 'all';
          render(); toast('Папка удалена');
        } catch (err) { toast(err.message, 'error'); }
      }));

      root.querySelector('#bst-new-note-btn')?.addEventListener('click', () => {
        const { bg, close } = modalShell('Новая заметка', `
          <div style="display:flex;flex-direction:column;gap:10px">
            <input type="text" id="bst-nt-title" class="bst-input" placeholder="Заголовок памятки...">
            <textarea id="bst-nt-content" class="bst-input" rows="6" style="height:auto;padding:10px;resize:vertical" placeholder="Текст заметки..."></textarea>
            <div style="display:flex;justify-content:flex-end;gap:6px">
              <button type="button" class="bst-btn" data-bst-close>Отмена</button>
              <button type="button" class="bst-btn is-primary" id="bst-nt-save">Сохранить</button>
            </div>
          </div>
        `, 520);
        bg.querySelector('#bst-nt-save').addEventListener('click', async () => {
          const title = bg.querySelector('#bst-nt-title').value.trim();
          const content = bg.querySelector('#bst-nt-content').value;
          const folder_id = !['all', 'teacher', 'student', 'pinned'].includes(state.filter) ? state.filter : '';
          if (!title) return;
          try {
            const d = await api('/storage/api/notes', { method: 'POST', body: JSON.stringify({ student_user_id: studentUserId, title, content, folder_id }) });
            state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
            close(); render(); toast('Заметка сохранена');
          } catch (err) { toast(err.message, 'error'); }
        });
      });

      const doUpload = async (file) => {
        const fd = new FormData();
        fd.append('student_user_id', String(studentUserId));
        fd.append('file', file);
        if (!['all', 'teacher', 'student', 'pinned'].includes(state.filter)) fd.append('folder_id', state.filter);
        if (isTeacherView) fd.append('notify_telegram', '1');
        try {
          const d = await api('/storage/api/upload', { method: 'POST', body: fd });
          state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
          render(); toast('Файл загружен');
        } catch (err) { toast(err.message, 'error'); }
      };

      const fileInput = root.querySelector('#bst-file-input');
      root.querySelector('#bst-upload-btn')?.addEventListener('click', () => fileInput?.click());
      fileInput?.addEventListener('change', () => { if (fileInput.files?.[0]) doUpload(fileInput.files[0]); fileInput.value = ''; });

      const dropArea = root.querySelector('#bst-drop-area');
      dropArea?.addEventListener('dragover', (e) => { e.preventDefault(); dropArea.classList.add('is-dragover'); });
      dropArea?.addEventListener('dragleave', () => dropArea.classList.remove('is-dragover'));
      dropArea?.addEventListener('drop', (e) => {
        e.preventDefault();
        dropArea.classList.remove('is-dragover');
        if (e.dataTransfer?.files?.[0]) doUpload(e.dataTransfer.files[0]);
      });

      root.querySelectorAll('.bst-card').forEach((card) => {
        card.addEventListener('click', (e) => {
          if (e.target.closest('[data-no-open]')) return;
          const item = state.items.find((x) => x.id === card.dataset.itemId);
          if (!item) return;
          openLightbox(item, {
            onSaveNote: async (noteId, title, content) => {
              const d = await api(`/storage/api/notes/${encodeURIComponent(noteId)}`, { method: 'PATCH', body: JSON.stringify({ student_user_id: studentUserId, title, content }) });
              state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
              render(); toast('Заметка обновлена');
            },
          });
        });
      });

      root.querySelectorAll('[data-edit-item]').forEach((b) => b.addEventListener('click', (e) => {
        e.stopPropagation();
        const item = state.items.find((x) => x.id === b.dataset.editItem);
        if (!item) return;
        const folderOpts = `<option value="">Без папки</option>` + state.folders.map((f) => `<option value="${esc(f.id)}" ${item.folder_id === f.id ? 'selected' : ''}>${esc(f.name)}</option>`).join('');
        const { bg, close } = modalShell('Настройки файла', `
          <div style="display:flex;flex-direction:column;gap:10px">
            <label style="font-size:11px;font-weight:700">Название<input id="bst-ed-name" class="bst-input" style="width:100%;margin-top:4px" value="${esc(item.display_name)}"></label>
            <label style="font-size:11px;font-weight:700">Папка<select id="bst-ed-folder" class="bst-input" style="width:100%;margin-top:4px">${folderOpts}</select></label>
            ${item.kind === 'file' ? `<label style="font-size:11px;font-weight:700">Заметка<textarea id="bst-ed-note" class="bst-input" rows="3" style="width:100%;height:auto;padding:8px;margin-top:4px">${esc(item.note || '')}</textarea></label>` : ''}
            <label style="display:flex;align-items:center;gap:6px;font-size:12px"><input type="checkbox" id="bst-ed-pin" ${item.pinned ? 'checked' : ''}> Закрепить в избранном</label>
            <div style="display:flex;justify-content:flex-end;gap:6px">
              <button type="button" class="bst-btn" data-bst-close>Отмена</button>
              <button type="button" class="bst-btn is-primary" id="bst-ed-save">Сохранить</button>
            </div>
          </div>
        `);
        bg.querySelector('#bst-ed-save').addEventListener('click', async () => {
          const payload = {
            student_user_id: studentUserId,
            display_name: bg.querySelector('#bst-ed-name').value.trim(),
            folder_id: bg.querySelector('#bst-ed-folder').value,
            pinned: bg.querySelector('#bst-ed-pin').checked,
          };
          const noteEl = bg.querySelector('#bst-ed-note');
          if (noteEl) payload.note = noteEl.value;
          try {
            const d = await api(`/storage/api/items/${encodeURIComponent(item.id)}`, { method: 'PATCH', body: JSON.stringify(payload) });
            state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
            close(); render(); toast('Сохранено');
          } catch (err) { toast(err.message, 'error'); }
        });
      }));

      root.querySelectorAll('[data-del-item]').forEach((b) => b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const ok = await confirmModal('Удалить элемент?', 'Удалить этот файл или заметку из хранилища?');
        if (!ok) return;
        try {
          const d = await api(`/storage/api/items/${encodeURIComponent(b.dataset.delItem)}`, { method: 'DELETE', body: JSON.stringify({ student_user_id: studentUserId }) });
          state.folders = d.state.folders; state.items = d.state.items; state.counts = d.state.counts;
          render(); toast('Удалено');
        } catch (err) { toast(err.message, 'error'); }
      }));
    }

    load();
    return { reload: load };
  }

  window.BooStudentStorage = { mount, openLightbox };
})();
