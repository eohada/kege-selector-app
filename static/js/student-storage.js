/**
 * BooStudentStorage v3.24.0
 * Flagship Student Mini-Storage & Light PDF.js In-Site Viewer.
 * Used on /storage (student) AND inside /library ("Хранилища учеников" teacher tab).
 * Zero native alert/confirm/prompt. Zero raw emojis. Zero dark Chrome PDF iframes.
 */
(function () {
  'use strict';

  const PDFJS_MODULE_URL = '/static/vendor/pdfjs/pdf.min.js';
  const PDFJS_WORKER_URL = '/static/vendor/pdfjs/pdf.worker.min.js';
  const FOLDER_COLOR_MAP = {
    indigo: '#4f46e5',
    emerald: '#059669',
    amber: '#d97706',
    rose: '#e11d48',
    blue: '#2563eb',
    slate: '#64748b',
  };
  const IMG_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp']);
  const CODE_EXTS = new Set(['py', 'txt', 'md', 'csv', 'json']);

  const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  let _pdfjsPromise = null;
  function loadPdfJs() {
    if (_pdfjsPromise) return _pdfjsPromise;
    _pdfjsPromise = import(PDFJS_MODULE_URL).then((lib) => {
      if (lib && lib.GlobalWorkerOptions) {
        lib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
      }
      return lib;
    }).catch((err) => {
      _pdfjsPromise = null;
      throw err;
    });
    return _pdfjsPromise;
  }

  function ensureStylesheet() {
    if (document.querySelector('link[href*="student-storage.css"]')) return;
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = '/static/css/student-storage.css';
    document.head.appendChild(link);
  }

  function toast(msg, tone) {
    const el = document.createElement('div');
    el.className = 'bst-toast' + (tone === 'error' ? ' is-error' : '');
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
          <strong style="font-size:14px;color:#0f172a">${esc(title)}</strong>
          <button type="button" class="bst-btn is-sm is-ghost" data-bst-close aria-label="Закрыть"><i class="ph-bold ph-x"></i></button>
        </div>
        <div style="padding:16px 18px;overflow:auto">${bodyHtml}</div>
      </div>`;
    const close = () => { bg.remove(); document.removeEventListener('keydown', onEsc); };
    const onEsc = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('keydown', onEsc);
    bg.addEventListener('click', (e) => { if (e.target === bg || e.target.closest('[data-bst-close]')) close(); });
    document.body.appendChild(bg);
    return { bg, close };
  }

  function confirmModal(title, message, confirmLabel) {
    return new Promise((resolve) => {
      const { bg, close } = modalShell(title, `
        <p style="margin:0 0 16px;font-size:13px;line-height:1.5;color:#334155">${esc(message)}</p>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <button type="button" class="bst-btn is-sm" data-no>Отмена</button>
          <button type="button" class="bst-btn is-sm is-danger" data-yes>${esc(confirmLabel || 'Удалить')}</button>
        </div>
      `, 420);
      bg.querySelector('[data-no]').addEventListener('click', () => { close(); resolve(false); });
      bg.querySelector('[data-yes]').addEventListener('click', () => { close(); resolve(true); });
    });
  }

  function fmtDate(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
    return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
  }

  function extClass(ext) {
    if (ext === 'pdf') return 'is-pdf';
    if (IMG_EXTS.has(ext)) return 'is-img';
    if (CODE_EXTS.has(ext)) return 'is-code';
    if (ext === 'note') return 'is-note';
    return '';
  }

  function upgradeSelects(container) {
    if (window.BooSelect && typeof window.BooSelect.upgradeAll === 'function') {
      try { window.BooSelect.upgradeAll(container); } catch (_) {}
    }
  }

  /**
   * Light BooStudy Unified Viewer (PDF.js HiDPI Canvas / Image Zoom+Rotate / Code with Line Numbers / Note Editor)
   * + Right Inspector Panel (Properties, Folder BooSelect, Inline Rename, File Note)
   */
  function openLightbox(item, opts) {
    ensureStylesheet();
    const folders = Array.isArray(opts?.folders) ? opts.folders : [];
    const onSaveNote = opts?.onSaveNote;
    const onUpdateItem = opts?.onUpdateItem;

    const ext = String(item.ext || '').toLowerCase();
    const isImg = IMG_EXTS.has(ext);
    const isPdf = ext === 'pdf';
    const isText = Boolean(item.can_text_preview) || CODE_EXTS.has(ext);
    const isNote = item.kind === 'note';

    const bg = document.createElement('div');
    bg.className = 'bst-modal-bg';
    bg.id = 'boo-file-lightbox';

    const centerControlsHtml = isPdf
      ? `
        <button type="button" class="bst-btn is-sm is-ghost" id="bst-pdf-prev" title="Предыдущая страница"><i class="ph-bold ph-caret-left"></i></button>
        <span class="bst-lb-page-ind" id="bst-pdf-page-ind">Загрузка...</span>
        <button type="button" class="bst-btn is-sm is-ghost" id="bst-pdf-next" title="Следующая страница"><i class="ph-bold ph-caret-right"></i></button>
        <span style="width:1px;height:18px;background:#e2e8f0;margin:0 4px"></span>
        <button type="button" class="bst-btn is-sm is-ghost" id="bst-pdf-zoom-out" title="Уменьшить"><i class="ph-bold ph-minus"></i></button>
        <span class="bst-lb-page-ind" id="bst-pdf-zoom-ind">100%</span>
        <button type="button" class="bst-btn is-sm is-ghost" id="bst-pdf-zoom-in" title="Увеличить"><i class="ph-bold ph-plus"></i></button>
        <button type="button" class="bst-btn is-sm" id="bst-pdf-fit">По ширине</button>
      `
      : isImg
        ? `
          <button type="button" class="bst-btn is-sm is-ghost" data-img-zoom="-0.25"><i class="ph-bold ph-minus"></i></button>
          <span class="bst-lb-page-ind" id="bst-img-zoom-ind">100%</span>
          <button type="button" class="bst-btn is-sm is-ghost" data-img-zoom="0.25"><i class="ph-bold ph-plus"></i></button>
          <button type="button" class="bst-btn is-sm" data-img-zoom="reset">По экрану</button>
          <button type="button" class="bst-btn is-sm" id="bst-img-rotate" title="Повернуть на 90°"><i class="ph-bold ph-arrow-clockwise"></i> Повернуть</button>
        `
        : (isText && !isNote)
          ? `<button type="button" class="bst-btn is-sm" id="bst-lb-copy"><i class="ph-bold ph-copy"></i> Копировать код</button>`
          : '';

    const canvasBodyHtml = isNote
      ? `
        <div style="width:100%;max-width:800px;background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:24px;display:flex;flex-direction:column;gap:12px;box-shadow:0 8px 24px -12px rgba(15,23,42,.12);align-self:center;min-height:420px">
          <input type="text" id="bst-lb-note-title" class="bst-input" value="${esc(item.title || item.display_name)}" style="font-size:16px;font-weight:800;height:42px">
          <textarea id="bst-lb-note-content" class="bst-input" style="flex:1;padding:12px 14px;height:100%;min-height:320px;resize:vertical;line-height:1.6;font-size:13.5px">${esc(item.content || '')}</textarea>
          <div style="display:flex;justify-content:flex-end">
            <button type="button" class="bst-btn is-primary" id="bst-lb-note-save"><i class="ph-bold ph-floppy-disk"></i> Сохранить заметку</button>
          </div>
        </div>`
      : isPdf && item.preview_url
        ? `<div class="bst-pdf-pages" id="bst-pdf-pages"><div class="bst-pdf-status">Загружаем документ в светлом просмотрщике...</div></div>`
        : isImg && item.preview_url
          ? `<img id="bst-lb-img" src="${esc(item.preview_url)}" alt="${esc(item.display_name)}" style="max-width:100%;max-height:100%;object-fit:contain;border-radius:8px;box-shadow:0 12px 32px -12px rgba(15,23,42,.2);transition:transform .16s ease">`
          : (isText && item.text_preview_url)
            ? `<div class="bst-code-viewer" id="bst-lb-code"><div class="bst-pdf-status">Загрузка файла...</div></div>`
            : `<div class="bst-pdf-status" style="max-width:380px">
                 <i class="ph-bold ph-file" style="font-size:44px;color:#94a3b8;display:block;margin-bottom:10px"></i>
                 <div style="margin-bottom:14px">Предпросмотр для формата .${esc(item.ext)} недоступен.</div>
                 ${item.download_url ? `<a class="bst-btn is-primary" href="${esc(item.download_url)}"><i class="ph-bold ph-download-simple"></i> Скачать файл</a>` : ''}
               </div>`;

    const folderOptsHtml = `<option value="">Без папки</option>` + folders.map((f) =>
      `<option value="${esc(f.id)}" ${item.folder_id === f.id ? 'selected' : ''}>${esc(f.name)}</option>`
    ).join('');

    const rightPanelHtml = `
      <aside class="bst-lb-side" aria-label="Свойства файла">
        <div class="bst-lb-side-section">
          <div class="bst-lb-side-label">Свойства файла</div>
          <div class="bst-prop-grid">
            <span>Источник</span><span>${item.source === 'teacher' ? 'От преподавателя' : 'Загружено вами'}</span>
            <span>Формат</span><span>${esc((item.ext || 'file').toUpperCase())}</span>
            <span>Размер</span><span>${esc(item.formatted_size || '—')}</span>
            <span>Добавлен</span><span>${esc(fmtDate(item.added_at) || '—')}</span>
          </div>
        </div>
        ${onUpdateItem ? `
          <div class="bst-lb-side-section">
            <label class="bst-lb-side-label" for="bst-side-name">Название</label>
            <input type="text" id="bst-side-name" class="bst-input" value="${esc(item.display_name)}">
          </div>
          <div class="bst-lb-side-section">
            <label class="bst-lb-side-label" for="bst-side-folder">Папка</label>
            <select id="bst-side-folder" class="bst-input" data-boo-select>${folderOptsHtml}</select>
          </div>
          ${!isNote ? `
            <div class="bst-lb-side-section" style="flex:1">
              <label class="bst-lb-side-label" for="bst-side-note">Заметка к файлу</label>
              <textarea id="bst-side-note" class="bst-input" rows="5" style="height:auto;padding:10px;resize:vertical;line-height:1.5" placeholder="Добавьте пояснение, формулы или вопросы...">${esc(item.note || '')}</textarea>
            </div>
          ` : ''}
          <button type="button" class="bst-btn is-primary" id="bst-side-save" style="width:100%">
            <i class="ph-bold ph-floppy-disk"></i> ${isNote ? 'Сохранить свойства' : 'Сохранить заметку'}
          </button>
        ` : ''}
      </aside>
    `;

    bg.innerHTML = `
      <div class="bst-modal bst-lightbox" role="dialog" aria-modal="true" aria-label="${esc(item.display_name)}">
        <div class="bst-lb-head">
          <div class="bst-lb-head-left">
            <span class="bst-ext-badge ${extClass(ext)}">${esc(ext || 'file')}</span>
            <span class="bst-lb-title" id="bst-lb-title-text">${esc(item.display_name)}</span>
            <span class="bst-lb-size">${esc(item.formatted_size || '')}</span>
          </div>
          <div class="bst-lb-controls bst-lb-controls-center">${centerControlsHtml}</div>
          <div class="bst-lb-controls">
            <button type="button" class="bst-btn is-sm bst-mob-info-btn" id="bst-lb-info-toggle" aria-label="Свойства и заметки"><i class="ph-bold ph-info"></i> Инфо</button>
            ${item.download_url ? `<a class="bst-btn is-sm is-primary" href="${esc(item.download_url)}"><i class="ph-bold ph-download-simple"></i> Скачать</a>` : ''}
            ${item.preview_url && !isNote ? `<a class="bst-btn is-sm is-ghost" href="${esc(item.preview_url)}" target="_blank" rel="noopener" title="Открыть отдельно"><i class="ph-bold ph-arrow-square-out"></i></a>` : ''}
            <button type="button" class="bst-btn is-sm is-ghost" data-lb-close aria-label="Закрыть"><i class="ph-bold ph-x"></i></button>
          </div>
        </div>
        <div class="bst-lb-main">
          <div class="bst-lb-canvas-area ${isImg || (!isPdf && !isText && !isNote) ? 'is-centered' : ''}" id="bst-lb-canvas-area">
            ${canvasBodyHtml}
          </div>
          ${rightPanelHtml}
        </div>
      </div>`;

    let closed = false;
    const closeLb = () => {
      if (closed) return;
      closed = true;
      document.removeEventListener('keydown', onKey);
      bg.remove();
    };
    const onKey = (e) => { if (e.key === 'Escape') closeLb(); };
    document.addEventListener('keydown', onKey);
    bg.addEventListener('click', (e) => {
      if (e.target === bg || e.target.closest('[data-lb-close]')) closeLb();
    });
    document.body.appendChild(bg);
    upgradeSelects(bg);

    bg.querySelector('#bst-lb-info-toggle')?.addEventListener('click', () => {
      bg.classList.toggle('is-info-open');
    });

    // ===== PDF.js HiDPI Rendering (NO dark Chrome iframe!) =====
    if (isPdf && item.preview_url) {
      let pdfDoc = null;
      let scale = 1.0;
      let currentPage = 1;
      let renderSeq = 0;

      const pagesBox = bg.querySelector('#bst-pdf-pages');
      const pageInd = bg.querySelector('#bst-pdf-page-ind');
      const zoomInd = bg.querySelector('#bst-pdf-zoom-ind');
      const canvasArea = bg.querySelector('#bst-lb-canvas-area');

      const updatePageInd = () => {
        if (!pdfDoc || !pageInd) return;
        pageInd.textContent = `Стр. ${currentPage} / ${pdfDoc.numPages}`;
      };

      const renderAllPages = async () => {
        if (!pdfDoc || closed || !pagesBox) return;
        const seq = ++renderSeq;
        if (zoomInd) zoomInd.textContent = `${Math.round(scale * 100)}%`;
        pagesBox.innerHTML = '';
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        for (let num = 1; num <= pdfDoc.numPages; num++) {
          if (closed || seq !== renderSeq) return;
          const page = await pdfDoc.getPage(num);
          const vp = page.getViewport({ scale });
          const wrap = document.createElement('div');
          wrap.className = 'bst-pdf-page-wrap';
          wrap.dataset.pageNum = String(num);
          const canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.floor(vp.width * dpr));
          canvas.height = Math.max(1, Math.floor(vp.height * dpr));
          canvas.style.width = `${Math.floor(vp.width)}px`;
          canvas.style.height = `${Math.floor(vp.height)}px`;
          wrap.appendChild(canvas);
          pagesBox.appendChild(wrap);
          const ctx = canvas.getContext('2d');
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          await page.render({ canvasContext: ctx, viewport: vp }).promise;
        }
        updatePageInd();
      };

      const calcFitScale = async () => {
        if (!pdfDoc || !canvasArea) return 1.0;
        const first = await pdfDoc.getPage(1);
        const vp1 = first.getViewport({ scale: 1.0 });
        const pad = window.innerWidth < 900 ? 24 : 64;
        const availW = Math.max(260, (canvasArea.clientWidth || window.innerWidth) - pad);
        return Math.max(0.45, Math.min(2.2, availW / vp1.width));
      };

      const scrollToPage = (num) => {
        if (!pdfDoc || !pagesBox) return;
        const target = Math.max(1, Math.min(pdfDoc.numPages, num));
        currentPage = target;
        updatePageInd();
        const el = pagesBox.querySelector(`[data-page-num="${target}"]`);
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      };

      canvasArea?.addEventListener('scroll', () => {
        if (!pdfDoc || !pagesBox) return;
        const areaTop = canvasArea.getBoundingClientRect().top + 80;
        let best = 1;
        pagesBox.querySelectorAll('.bst-pdf-page-wrap').forEach((w) => {
          if (w.getBoundingClientRect().top <= areaTop) best = Number(w.dataset.pageNum || 1);
        });
        if (best !== currentPage) { currentPage = best; updatePageInd(); }
      }, { passive: true });

      bg.querySelector('#bst-pdf-prev')?.addEventListener('click', () => scrollToPage(currentPage - 1));
      bg.querySelector('#bst-pdf-next')?.addEventListener('click', () => scrollToPage(currentPage + 1));
      bg.querySelector('#bst-pdf-zoom-in')?.addEventListener('click', () => {
        scale = Math.min(2.5, Math.round((scale + 0.2) * 100) / 100);
        renderAllPages();
      });
      bg.querySelector('#bst-pdf-zoom-out')?.addEventListener('click', () => {
        scale = Math.max(0.45, Math.round((scale - 0.2) * 100) / 100);
        renderAllPages();
      });
      bg.querySelector('#bst-pdf-fit')?.addEventListener('click', async () => {
        scale = await calcFitScale();
        renderAllPages();
      });

      (async () => {
        try {
          const pdfjsLib = await loadPdfJs();
          const resp = await fetch(item.preview_url, { credentials: 'same-origin' });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const buf = await resp.arrayBuffer();
          pdfDoc = await pdfjsLib.getDocument({ data: new Uint8Array(buf) }).promise;
          if (closed) return;
          scale = await calcFitScale();
          await renderAllPages();
        } catch (err) {
          if (pagesBox && !closed) {
            pagesBox.innerHTML = `<div class="bst-pdf-status">
              <i class="ph-bold ph-warning-circle" style="font-size:36px;color:#e11d48;display:block;margin-bottom:8px"></i>
              Не удалось отобразить PDF (${esc(err.message || 'ошибка')}).
              <div style="margin-top:12px"><a class="bst-btn is-primary" href="${esc(item.download_url)}"><i class="ph-bold ph-download-simple"></i> Скачать файл</a></div>
            </div>`;
          }
          if (pageInd) pageInd.textContent = 'Ошибка';
        }
      })();
    }

    // ===== Image Zoom & Rotate =====
    if (isImg) {
      let zoom = 1;
      let rot = 0;
      const img = bg.querySelector('#bst-lb-img');
      const ind = bg.querySelector('#bst-img-zoom-ind');
      const applyImg = () => {
        if (!img) return;
        img.style.transform = `scale(${zoom}) rotate(${rot}deg)`;
        if (ind) ind.textContent = `${Math.round(zoom * 100)}%`;
      };
      bg.querySelectorAll('[data-img-zoom]').forEach((b) => {
        b.addEventListener('click', () => {
          if (b.dataset.imgZoom === 'reset') { zoom = 1; rot = 0; }
          else zoom = Math.max(0.4, Math.min(4, zoom + Number(b.dataset.imgZoom)));
          applyImg();
        });
      });
      bg.querySelector('#bst-img-rotate')?.addEventListener('click', () => {
        rot = (rot + 90) % 360;
        applyImg();
      });
    }

    // ===== Code / Text Preview with Line Numbers =====
    if (isText && !isNote && item.text_preview_url) {
      fetch(item.text_preview_url, { credentials: 'same-origin' })
        .then((r) => r.json())
        .then((d) => {
          const box = bg.querySelector('#bst-lb-code');
          if (!box || closed) return;
          if (!d.success) {
            box.innerHTML = `<div class="bst-pdf-status">${esc(d.error || 'Не удалось загрузить файл')}</div>`;
            return;
          }
          const raw = String(d.content || '');
          const lines = raw.split('\n');
          box.innerHTML = lines.map((ln, idx) =>
            `<div class="bst-code-line"><span class="bst-code-ln">${idx + 1}</span><span class="bst-code-txt">${esc(ln || ' ')}</span></div>`
          ).join('');
          bg.querySelector('#bst-lb-copy')?.addEventListener('click', () => {
            navigator.clipboard?.writeText(raw);
            toast('Код скопирован');
          });
        })
        .catch(() => {
          const box = bg.querySelector('#bst-lb-code');
          if (box && !closed) box.innerHTML = '<div class="bst-pdf-status">Ошибка загрузки файла</div>';
        });
    }

    // ===== Note Save (Center Editor) =====
    bg.querySelector('#bst-lb-note-save')?.addEventListener('click', async () => {
      const title = bg.querySelector('#bst-lb-note-title').value.trim();
      const content = bg.querySelector('#bst-lb-note-content').value;
      if (!title || !onSaveNote) return;
      try {
        await onSaveNote(item.id, title, content);
        const t = bg.querySelector('#bst-lb-title-text');
        if (t) t.textContent = title;
        const sideN = bg.querySelector('#bst-side-name');
        if (sideN) sideN.value = title;
        toast('Заметка сохранена');
      } catch (err) {
        toast(err.message || 'Ошибка сохранения', 'error');
      }
    });

    // ===== Right Inspector Save (Rename / Move Folder / File Note) =====
    bg.querySelector('#bst-side-save')?.addEventListener('click', async () => {
      if (!onUpdateItem) return;
      const newName = (bg.querySelector('#bst-side-name')?.value || '').trim();
      const newFolder = bg.querySelector('#bst-side-folder')?.value || '';
      const noteEl = bg.querySelector('#bst-side-note');
      const payload = { display_name: newName, folder_id: newFolder };
      if (noteEl) payload.note = noteEl.value;
      if (!newName) { toast('Название не может быть пустым', 'error'); return; }
      try {
        await onUpdateItem(item.id, payload);
        const t = bg.querySelector('#bst-lb-title-text');
        if (t) t.textContent = newName;
        const nt = bg.querySelector('#bst-lb-note-title');
        if (nt) nt.value = newName;
        item.display_name = newName;
        item.folder_id = newFolder;
        if (noteEl) item.note = noteEl.value;
        toast('Сохранено');
      } catch (err) {
        toast(err.message || 'Ошибка сохранения', 'error');
      }
    });
  }

  function mount(root, options) {
    ensureStylesheet();
    const studentUserId = Number(options.studentUserId);
    const isTeacherView = Boolean(options.isTeacherView);
    const studentMeta = options.studentMeta || null;
    const onStateChange = typeof options.onStateChange === 'function' ? options.onStateChange : null;
    const onBackToRoster = typeof options.onBackToRoster === 'function' ? options.onBackToRoster : null;

    const state = {
      studentName: studentMeta?.full_name || studentMeta?.name || '',
      folders: [],
      items: [],
      counts: {},
      filter: 'all',
      query: '',
      sort: 'newest',
      viewMode: window.innerWidth < 640 ? 'list' : 'grid',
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

    function applyStatePayload(payload) {
      state.folders = payload.folders || [];
      state.items = payload.items || [];
      state.counts = payload.counts || {};
      if (!state.studentName && payload.student_name) state.studentName = payload.student_name;
      if (onStateChange) onStateChange(studentUserId, state.counts);
    }

    async function load() {
      root.innerHTML = `<div class="bst-app"><div class="bst-empty" style="min-height:420px"><div class="bst-empty-icon"><i class="ph-bold ph-spinner-gap"></i></div><div class="bst-empty-title">Загрузка хранилища...</div></div></div>`;
      try {
        const data = await api(`/storage/api/state?student_user_id=${studentUserId}`);
        applyStatePayload(data);
        render();
      } catch (e) {
        root.innerHTML = `<div class="bst-app"><div class="bst-empty" style="min-height:360px"><div class="bst-empty-icon" style="color:#be123c;background:#fff1f2;border-color:#fecdd3"><i class="ph-bold ph-warning"></i></div><div class="bst-empty-title">Не удалось загрузить хранилище</div><div class="bst-empty-desc">${esc(e.message)}</div></div></div>`;
      }
    }

    function filteredItems() {
      const q = state.query.trim().toLowerCase();
      const list = state.items.filter((it) => {
        if (state.filter === 'teacher' && it.source !== 'teacher') return false;
        if (state.filter === 'student' && it.source !== 'student') return false;
        if (state.filter === 'pinned' && !it.pinned) return false;
        if (!['all', 'teacher', 'student', 'pinned'].includes(state.filter) && it.folder_id !== state.filter) return false;
        if (q && !(`${it.display_name} ${it.note || ''} ${it.content || ''} ${it.file_name || ''}`).toLowerCase().includes(q)) return false;
        return true;
      });
      if (state.sort === 'name') list.sort((a, b) => a.display_name.localeCompare(b.display_name, 'ru'));
      else if (state.sort === 'size') list.sort((a, b) => (b.file_size || 0) - (a.file_size || 0));
      return list;
    }

    function folderNameById(fid) {
      if (!fid) return '';
      const f = state.folders.find((x) => x.id === fid);
      return f ? f.name : '';
    }

    function openFolderModal(existing) {
      const isEdit = Boolean(existing);
      const { bg, close } = modalShell(isEdit ? 'Переименовать папку' : 'Новая папка', `
        <div style="display:flex;flex-direction:column;gap:12px">
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Название папки</label>
            <input type="text" id="bst-fn-name" class="bst-input" style="width:100%" value="${esc(existing?.name || '')}" placeholder="Например: ЕГЭ №6 Черепаха">
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Цвет</label>
            <select id="bst-fn-color" class="bst-input" style="width:100%" data-boo-select>
              <option value="indigo" ${(!existing || existing.color === 'indigo') ? 'selected' : ''}>Индиго</option>
              <option value="emerald" ${existing?.color === 'emerald' ? 'selected' : ''}>Изумрудный</option>
              <option value="amber" ${existing?.color === 'amber' ? 'selected' : ''}>Янтарный</option>
              <option value="rose" ${existing?.color === 'rose' ? 'selected' : ''}>Малиновый</option>
              <option value="blue" ${existing?.color === 'blue' ? 'selected' : ''}>Синий</option>
              <option value="slate" ${existing?.color === 'slate' ? 'selected' : ''}>Серый</option>
            </select>
          </div>
          <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
            <button type="button" class="bst-btn is-sm" data-bst-close>Отмена</button>
            <button type="button" class="bst-btn is-sm is-primary" id="bst-fn-save">${isEdit ? 'Сохранить' : 'Создать папку'}</button>
          </div>
        </div>
      `, 420);
      upgradeSelects(bg);
      bg.querySelector('#bst-fn-save').addEventListener('click', async () => {
        const name = bg.querySelector('#bst-fn-name').value.trim();
        const color = bg.querySelector('#bst-fn-color').value;
        if (!name) return;
        try {
          const url = isEdit ? `/storage/api/folders/${encodeURIComponent(existing.id)}` : '/storage/api/folders';
          const method = isEdit ? 'PATCH' : 'POST';
          const d = await api(url, { method, body: JSON.stringify({ student_user_id: studentUserId, name, color }) });
          applyStatePayload(d.state);
          close();
          render();
          toast(isEdit ? 'Папка обновлена' : 'Папка создана');
        } catch (e) { toast(e.message, 'error'); }
      });
    }

    function openNoteModal() {
      const { bg, close } = modalShell(isTeacherView ? 'Заметка ученику' : 'Новая заметка', `
        <div style="display:flex;flex-direction:column;gap:12px">
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Заголовок</label>
            <input type="text" id="bst-nt-title" class="bst-input" style="width:100%" placeholder="Например: Формулы комбинаторики">
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Папка</label>
            <select id="bst-nt-folder" class="bst-input" style="width:100%" data-boo-select>
              <option value="">Без папки</option>
              ${state.folders.map((f) => `<option value="${esc(f.id)}" ${state.filter === f.id ? 'selected' : ''}>${esc(f.name)}</option>`).join('')}
            </select>
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Текст заметки</label>
            <textarea id="bst-nt-content" class="bst-input" rows="7" style="width:100%;height:auto;padding:10px;resize:vertical;line-height:1.55" placeholder="Запишите важное правило, подсказку или план разбора..."></textarea>
          </div>
          <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
            <button type="button" class="bst-btn is-sm" data-bst-close>Отмена</button>
            <button type="button" class="bst-btn is-sm is-primary" id="bst-nt-save">Сохранить заметку</button>
          </div>
        </div>
      `, 540);
      upgradeSelects(bg);
      bg.querySelector('#bst-nt-save').addEventListener('click', async () => {
        const title = bg.querySelector('#bst-nt-title').value.trim();
        const content = bg.querySelector('#bst-nt-content').value;
        const folder_id = bg.querySelector('#bst-nt-folder').value;
        if (!title) { toast('Введите заголовок заметки', 'error'); return; }
        try {
          const d = await api('/storage/api/notes', { method: 'POST', body: JSON.stringify({ student_user_id: studentUserId, title, content, folder_id }) });
          applyStatePayload(d.state);
          close();
          render();
          toast('Заметка сохранена');
        } catch (err) { toast(err.message, 'error'); }
      });
    }

    function openTeacherUploadModal() {
      let pickedFile = null;
      const folderOpts = `<option value="">Корень хранилища</option>` + state.folders.map((f) =>
        `<option value="${esc(f.id)}" ${state.filter === f.id ? 'selected' : ''}>${esc(f.name)}</option>`
      ).join('');
      const { bg, close } = modalShell('Отправить файл ученику', `
        <div style="display:flex;flex-direction:column;gap:12px">
          <div id="bst-tu-drop" style="border:2px dashed #c7d2fe;border-radius:14px;background:#f8fafc;padding:22px 16px;text-align:center;cursor:pointer">
            <input type="file" id="bst-tu-file" style="display:none">
            <i class="ph-bold ph-cloud-arrow-up" style="font-size:28px;color:#4f46e5;display:block;margin-bottom:6px"></i>
            <div id="bst-tu-label" style="font-size:13px;font-weight:700;color:#0f172a">Перетащите файл сюда или нажмите, чтобы выбрать</div>
            <div style="font-size:11.5px;color:#64748b;margin-top:3px">PDF, изображения, Python, TXT, документы до 50 МБ</div>
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Папка ученика</label>
            <select id="bst-tu-folder" class="bst-input" style="width:100%" data-boo-select>${folderOpts}</select>
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Комментарий к файлу</label>
            <textarea id="bst-tu-note" class="bst-input" rows="3" style="width:100%;height:auto;padding:10px;resize:vertical" placeholder="Например: Посмотри к следующему уроку..."></textarea>
          </div>
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;font-weight:600;color:#334155;cursor:pointer">
            <input type="checkbox" id="bst-tu-tg" checked style="width:16px;height:16px;accent-color:#4f46e5">
            Уведомить в Telegram
          </label>
          <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
            <button type="button" class="bst-btn is-sm" data-bst-close>Отмена</button>
            <button type="button" class="bst-btn is-sm is-primary" id="bst-tu-send"><i class="ph-bold ph-paper-plane-tilt"></i> Отправить</button>
          </div>
        </div>
      `, 500);
      upgradeSelects(bg);

      const drop = bg.querySelector('#bst-tu-drop');
      const fileInp = bg.querySelector('#bst-tu-file');
      const label = bg.querySelector('#bst-tu-label');
      const pick = (f) => {
        if (!f) return;
        pickedFile = f;
        label.textContent = f.name;
      };
      drop.addEventListener('click', () => fileInp.click());
      fileInp.addEventListener('change', () => pick(fileInp.files?.[0]));
      drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.style.background = '#eef2ff'; });
      drop.addEventListener('dragleave', () => { drop.style.background = '#f8fafc'; });
      drop.addEventListener('drop', (e) => { e.preventDefault(); drop.style.background = '#f8fafc'; pick(e.dataTransfer?.files?.[0]); });

      bg.querySelector('#bst-tu-send').addEventListener('click', async () => {
        if (!pickedFile) { toast('Выберите файл для отправки', 'error'); return; }
        const fd = new FormData();
        fd.append('student_user_id', String(studentUserId));
        fd.append('file', pickedFile);
        fd.append('folder_id', bg.querySelector('#bst-tu-folder').value);
        fd.append('note', bg.querySelector('#bst-tu-note').value.trim());
        fd.append('notify_telegram', bg.querySelector('#bst-tu-tg').checked ? '1' : '0');
        try {
          const d = await api('/storage/api/upload', { method: 'POST', body: fd });
          applyStatePayload(d.state);
          close();
          render();
          toast('Файл отправлен ученику');
        } catch (err) { toast(err.message, 'error'); }
      });
    }

    function openEditItemModal(item) {
      const folderOpts = `<option value="">Без папки</option>` + state.folders.map((f) =>
        `<option value="${esc(f.id)}" ${item.folder_id === f.id ? 'selected' : ''}>${esc(f.name)}</option>`
      ).join('');
      const { bg, close } = modalShell('Настройки материала', `
        <div style="display:flex;flex-direction:column;gap:12px">
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Название</label>
            <input id="bst-ed-name" class="bst-input" style="width:100%" value="${esc(item.display_name)}">
          </div>
          <div>
            <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Папка</label>
            <select id="bst-ed-folder" class="bst-input" style="width:100%" data-boo-select>${folderOpts}</select>
          </div>
          ${item.kind === 'file' ? `
            <div>
              <label class="bst-lb-side-label" style="display:block;margin-bottom:4px">Заметка</label>
              <textarea id="bst-ed-note" class="bst-input" rows="3" style="width:100%;height:auto;padding:10px;resize:vertical">${esc(item.note || '')}</textarea>
            </div>
          ` : ''}
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;font-weight:600;color:#334155;cursor:pointer">
            <input type="checkbox" id="bst-ed-pin" ${item.pinned ? 'checked' : ''} style="width:16px;height:16px;accent-color:#4f46e5">
            Закрепить в избранном
          </label>
          <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
            <button type="button" class="bst-btn is-sm" data-bst-close>Отмена</button>
            <button type="button" class="bst-btn is-sm is-primary" id="bst-ed-save">Сохранить</button>
          </div>
        </div>
      `, 440);
      upgradeSelects(bg);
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
          applyStatePayload(d.state);
          close();
          render();
          toast('Сохранено');
        } catch (err) { toast(err.message, 'error'); }
      });
    }

    function renderPreviewHtml(it) {
      const ext = String(it.ext || '').toLowerCase();
      const pinHtml = it.pinned ? `<span class="bst-card-pin-dot" title="В избранном"><i class="ph-fill ph-push-pin"></i></span>` : '<span></span>';
      const badgeHtml = `<span class="bst-ext-badge ${extClass(ext)}">${esc(ext || 'file')}</span>`;
      const topOverlay = `<div class="bst-card-top-badges">${badgeHtml}${pinHtml}</div>`;

      if (it.kind === 'note') {
        return `<div class="bst-card-preview is-note">${topOverlay}<div class="bst-note-snippet" style="margin-top:24px">${esc(it.content || it.note || 'Пустая заметка')}</div></div>`;
      }
      if (IMG_EXTS.has(ext) && it.preview_url) {
        return `<div class="bst-card-preview is-img"><img class="bst-thumb-img" src="${esc(it.preview_url)}" alt="${esc(it.display_name)}" loading="lazy">${topOverlay}</div>`;
      }
      if (ext === 'pdf') {
        return `<div class="bst-card-preview is-pdf">${topOverlay}<i class="ph-duotone ph-file-pdf" style="font-size:44px;color:#e11d48"></i></div>`;
      }
      if (CODE_EXTS.has(ext)) {
        return `<div class="bst-card-preview is-code">${topOverlay}<div class="bst-code-sheet"><div style="color:#4f46e5;font-weight:800">${esc(ext.toUpperCase())}</div><div style="opacity:.7">def solve():<br>&nbsp;&nbsp;return 42</div></div></div>`;
      }
      return `<div class="bst-card-preview">${topOverlay}<i class="ph-bold ph-file-text" style="font-size:40px;color:#94a3b8"></i></div>`;
    }

    function renderGrid(items) {
      return `<div class="bst-grid">${items.map((it) => {
        const fname = folderNameById(it.folder_id);
        return `
          <article class="bst-card" data-item-id="${esc(it.id)}">
            ${renderPreviewHtml(it)}
            <div class="bst-card-body">
              <h4 class="bst-card-title" title="${esc(it.display_name)}">${esc(it.display_name)}</h4>
              ${it.kind !== 'note' && it.note ? `<div class="bst-card-note">${esc(it.note)}</div>` : ''}
              <div class="bst-card-tags">
                ${it.source === 'teacher' ? '<span class="bst-src-tag">От преподавателя</span>' : ''}
                ${fname ? `<span class="bst-folder-tag"><i class="ph-bold ph-folder"></i>${esc(fname)}</span>` : ''}
              </div>
              <div class="bst-card-foot">
                <span>${esc(it.formatted_size)} · ${esc(fmtDate(it.added_at))}</span>
                <button type="button" class="bst-mob-more-btn" data-mob-more="${esc(it.id)}" data-no-open aria-label="Действия"><i class="ph-bold ph-dots-three-vertical"></i></button>
                <div class="bst-hover-actions" data-no-open>
                  <button type="button" class="bst-icon-btn" data-pin-item="${esc(it.id)}" title="${it.pinned ? 'Убрать из избранного' : 'В избранное'}" style="${it.pinned ? 'color:#d97706' : ''}"><i class="${it.pinned ? 'ph-fill' : 'ph-bold'} ph-push-pin"></i></button>
                  ${it.download_url ? `<a class="bst-icon-btn" href="${esc(it.download_url)}" title="Скачать"><i class="ph-bold ph-download-simple"></i></a>` : ''}
                  <button type="button" class="bst-icon-btn" data-edit-item="${esc(it.id)}" title="Настроить / Заметка"><i class="ph-bold ph-pencil-simple"></i></button>
                  <button type="button" class="bst-icon-btn is-danger" data-del-item="${esc(it.id)}" title="Удалить"><i class="ph-bold ph-trash"></i></button>
                </div>
              </div>
            </div>
          </article>`;
      }).join('')}</div>`;
    }

    function renderSquircleThumb(it) {
      const ext = String(it.ext || '').toLowerCase();
      if (it.kind === 'note') {
        return `<div class="bst-ios-thumb is-note"><i class="ph-bold ph-note-pencil"></i></div>`;
      }
      if (IMG_EXTS.has(ext) && it.preview_url) {
        return `<div class="bst-ios-thumb is-img"><img src="${esc(it.preview_url)}" alt="${esc(it.display_name)}" loading="lazy"></div>`;
      }
      if (ext === 'pdf') {
        return `<div class="bst-ios-thumb is-pdf"><i class="ph-duotone ph-file-pdf"></i></div>`;
      }
      if (CODE_EXTS.has(ext)) {
        return `<div class="bst-ios-thumb is-code"><i class="ph-bold ph-code"></i></div>`;
      }
      return `<div class="bst-ios-thumb"><i class="ph-bold ph-file-text"></i></div>`;
    }

    function renderMobileGroupedList(items) {
      const rows = items.map((it) => {
        const ext = String(it.ext || '').toLowerCase();
        const showTeacherDot = state.filter === 'all' && it.source === 'teacher';
        const fmtLabel = it.kind === 'note' ? 'Заметка' : (ext || 'FILE').toUpperCase();
        const metaParts = [fmtLabel, it.formatted_size, fmtDate(it.added_at)].filter(Boolean).join(' · ');
        return `
          <div class="bst-ios-row" data-item-id="${esc(it.id)}">
            ${renderSquircleThumb(it)}
            <div class="bst-ios-mid">
              <div class="bst-ios-name">${esc(it.display_name)}</div>
              <div class="bst-ios-meta">
                <span>${esc(metaParts)}</span>
                ${showTeacherDot ? '<span class="bst-ios-teacher-badge">От учителя</span>' : ''}
              </div>
            </div>
            <button type="button" class="bst-mob-more-btn bst-ios-more" data-mob-more="${esc(it.id)}" data-no-open aria-label="Действия"><i class="ph-bold ph-dots-three-vertical"></i></button>
          </div>`;
      }).join('');
      return `<div class="bst-ios-group">${rows}</div>`;
    }

    function renderList(items) {
      const deskTable = `
        <table class="bst-list-table">
          <thead>
            <tr>
              <th>Материал</th>
              <th>Папка</th>
              <th>Источник</th>
              <th>Размер</th>
              <th>Дата</th>
              <th style="text-align:right">Действия</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((it) => {
              const fname = folderNameById(it.folder_id) || '—';
              return `
                <tr class="bst-list-row" data-item-id="${esc(it.id)}">
                  <td>
                    <div style="display:flex;align-items:center;gap:10px;min-width:0">
                      <span class="bst-ext-badge ${extClass(String(it.ext || '').toLowerCase())}">${esc(it.ext || 'file')}</span>
                      <div style="min-width:0">
                        <div style="font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:340px">${esc(it.display_name)}</div>
                        ${it.note ? `<div style="font-size:11px;color:#64748b;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:340px">${esc(it.note)}</div>` : ''}
                      </div>
                    </div>
                  </td>
                  <td><span style="font-size:12px;color:#475569">${esc(fname)}</span></td>
                  <td>${it.source === 'teacher' ? '<span class="bst-src-tag">От преподавателя</span>' : '<span style="font-size:12px;color:#64748b">Ученик</span>'}</td>
                  <td style="font-variant-numeric:tabular-nums;color:#64748b">${esc(it.formatted_size)}</td>
                  <td style="font-variant-numeric:tabular-nums;color:#64748b">${esc(fmtDate(it.added_at))}</td>
                  <td style="text-align:right" data-no-open>
                    <div class="bst-hover-actions" style="opacity:1">
                      <button type="button" class="bst-icon-btn" data-pin-item="${esc(it.id)}" title="Избранное" style="${it.pinned ? 'color:#d97706' : ''}"><i class="${it.pinned ? 'ph-fill' : 'ph-bold'} ph-push-pin"></i></button>
                      ${it.download_url ? `<a class="bst-icon-btn" href="${esc(it.download_url)}" title="Скачать"><i class="ph-bold ph-download-simple"></i></a>` : ''}
                      <button type="button" class="bst-icon-btn" data-edit-item="${esc(it.id)}" title="Настроить"><i class="ph-bold ph-pencil-simple"></i></button>
                      <button type="button" class="bst-icon-btn is-danger" data-del-item="${esc(it.id)}" title="Удалить"><i class="ph-bold ph-trash"></i></button>
                    </div>
                  </td>
                </tr>`;
            }).join('')}
          </tbody>
        </table>`;
      return deskTable + renderMobileGroupedList(items);
    }

    function render() {
      const items = filteredItems();
      const filesCount = state.items.filter((x) => x.kind !== 'note').length;
      const notesCount = state.counts.notes || state.items.filter((x) => x.kind === 'note').length;
      const foldersCount = state.folders.length;

      const pluralRu = (n, one, few, many) => {
        const abs = Math.abs(n) % 100;
        const d = abs % 10;
        if (abs > 10 && abs < 20) return many;
        if (d > 1 && d < 5) return few;
        if (d === 1) return one;
        return many;
      };
      const totalItemsCount = filesCount + notesCount;
      const mobSummaryText = `${totalItemsCount} ${pluralRu(totalItemsCount, 'материал', 'материала', 'материалов')} · ${foldersCount} ${pluralRu(foldersCount, 'папка', 'папки', 'папок')}`;

      const headerHtml = isTeacherView
        ? `
          ${onBackToRoster ? `<button type="button" class="bst-btn is-sm bst-mob-back-roster" id="bst-back-to-roster"><i class="ph-bold ph-arrow-left"></i> Все ученики</button>` : ''}
          <div class="bst-teacher-bar">
            <div class="bst-teacher-student">
              <div class="bst-avatar" style="background:${esc(studentMeta?.avatar_color || '#4f46e5')}">${esc(studentMeta?.initials || (state.studentName || 'У').slice(0, 2).toUpperCase())}</div>
              <div style="min-width:0">
                <div class="bst-teacher-name">
                  <span>${esc(state.studentName || 'Хранилище ученика')}</span>
                  ${studentMeta?.is_qa ? '<span class="bst-qa-badge">QA</span>' : ''}
                  ${studentMeta ? (studentMeta.tg_linked
                    ? '<span class="bst-tg-pill is-on"><i class="ph-bold ph-paper-plane-tilt"></i> Уведомления в Telegram активны</span>'
                    : '<span class="bst-tg-pill is-off"><i class="ph-bold ph-bell-slash"></i> Telegram не привязан</span>') : ''}
                </div>
                <div style="font-size:11.5px;color:#64748b;margin-top:2px">
                  Файлов: <strong>${filesCount}</strong> · Заметок: <strong>${notesCount}</strong> · Папок: <strong>${foldersCount}</strong>
                  ${studentMeta?.username ? ` · @${esc(studentMeta.username)}` : ''}
                </div>
              </div>
            </div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <button type="button" class="bst-btn is-sm" id="bst-new-folder-btn"><i class="ph-bold ph-folder-plus"></i> + Папка</button>
              <button type="button" class="bst-btn is-sm" id="bst-new-note-btn"><i class="ph-bold ph-note-pencil"></i> + Заметка ученику</button>
              <button type="button" class="bst-btn is-sm is-primary" id="bst-teacher-upload-btn"><i class="ph-bold ph-paper-plane-tilt"></i> Отправить файл ученику</button>
            </div>
          </div>`
        : `
          <header class="bst-hero">
            <div class="bst-hero-left">
              <div class="bst-hero-icon"><i class="ph-bold ph-folder-open"></i></div>
              <div>
                <h1 class="bst-hero-title">Моё хранилище</h1>
                <p class="bst-hero-sub">Конспекты, памятки, файлы от преподавателя и личные заметки</p>
              </div>
            </div>
            <div class="bst-mob-summary">${esc(mobSummaryText)}</div>
            <div class="bst-hero-right">
              <div class="bst-stats-strip">
                <span>Файлов: <strong>${filesCount}</strong></span>
                <span class="bst-stats-dot">·</span>
                <span>Заметок: <strong>${notesCount}</strong></span>
                <span class="bst-stats-dot">·</span>
                <span>Папок: <strong>${foldersCount}</strong></span>
              </div>
              <button type="button" class="bst-btn" id="bst-new-note-btn"><i class="ph-bold ph-note-pencil"></i> + Заметка</button>
              <button type="button" class="bst-btn is-primary" id="bst-upload-btn"><i class="ph-bold ph-upload-simple"></i> Загрузить файл</button>
              <div class="bst-mob-actions">
                <button type="button" class="bst-btn bst-mob-btn" id="bst-mob-note-btn"><i class="ph-bold ph-plus"></i> Заметка</button>
                <button type="button" class="bst-btn is-primary bst-mob-btn" id="bst-mob-upload-btn"><i class="ph-bold ph-plus"></i> Файл</button>
              </div>
            </div>
          </header>`;

      const folderNavHtml = state.folders.map((f) => `
        <div class="bst-folder-row">
          <button type="button" class="bst-nav-btn ${state.filter === f.id ? 'is-active' : ''}" data-filter="${esc(f.id)}" style="flex:1">
            <span class="bst-nav-main">
              <i class="ph-bold ${esc(f.icon || 'ph-folder')}" style="color:${FOLDER_COLOR_MAP[f.color] || '#4f46e5'}"></i>
              <span>${esc(f.name)}</span>
            </span>
            <span class="bst-nav-cnt">${f.count || 0}</span>
          </button>
          <span class="bst-folder-actions">
            <button type="button" class="bst-icon-btn" data-folder-edit="${esc(f.id)}" title="Переименовать папку"><i class="ph-bold ph-pencil-simple"></i></button>
            <button type="button" class="bst-icon-btn is-danger" data-folder-del="${esc(f.id)}" title="Удалить папку"><i class="ph-bold ph-trash"></i></button>
          </span>
        </div>
      `).join('');

      const mobFoldersSectionHtml = (state.filter === 'all' && !state.query)
        ? `
          <div class="bst-mob-folders-section">
            <div class="bst-mob-folders-strip">
              ${state.folders.map((f) => `
                <button type="button" class="bst-mob-folder-chip" data-filter="${esc(f.id)}">
                  <span class="bst-mob-folder-ico" style="color:${FOLDER_COLOR_MAP[f.color] || '#4f46e5'}"><i class="ph-duotone ${esc(f.icon || 'ph-folder')}"></i></span>
                  <span class="bst-mob-folder-name">${esc(f.name)}</span>
                  <small>${f.count || 0}</small>
                </button>
              `).join('')}
              <button type="button" class="bst-mob-folder-add" id="bst-mob-new-folder"><i class="ph-bold ph-plus"></i><span>Новая папка</span></button>
            </div>
          </div>`
        : '';

      const emptyHtml = `
        <div class="bst-empty">
          <div class="bst-empty-icon"><i class="ph-bold ph-cloud-arrow-up"></i></div>
          <h3 class="bst-empty-title">${state.query ? 'Ничего не найдено' : 'В этом разделе пока пусто'}</h3>
          <p class="bst-empty-desc">${state.query ? 'Попробуйте изменить поисковый запрос или очистить фильтр.' : 'Перетащите PDF, картинки, код или конспекты прямо сюда — они сохранятся в выбранной папке.'}</p>
          <div class="bst-empty-actions">
            ${state.query
              ? `<button type="button" class="bst-btn" id="bst-reset-search"><i class="ph-bold ph-x"></i> Сбросить поиск</button>`
              : `<button type="button" class="bst-btn is-primary" id="bst-empty-upload"><i class="ph-bold ph-upload-simple"></i> Выбрать файлы</button>
                 <button type="button" class="bst-btn" id="bst-empty-note"><i class="ph-bold ph-note-pencil"></i> Создать заметку</button>`}
          </div>
        </div>`;

      root.innerHTML = `
        <div class="bst-app">
          ${headerHtml}
          <input type="file" id="bst-file-input" style="display:none">
          <div class="bst-shell">
            <aside class="bst-sidebar">
              <div class="bst-side-inner">
                <div class="bst-side-group">
                  <div class="bst-side-label"><span>Обзор</span></div>
                  <button type="button" class="bst-nav-btn ${state.filter === 'all' ? 'is-active' : ''}" data-filter="all">
                    <span class="bst-nav-main"><i class="ph-bold ph-files"></i><span>Все</span></span>
                    <span class="bst-nav-cnt">${state.counts.all || 0}</span>
                  </button>
                  <button type="button" class="bst-nav-btn ${state.filter === 'teacher' ? 'is-active' : ''}" data-filter="teacher">
                    <span class="bst-nav-main"><i class="ph-bold ph-chalkboard-teacher"></i><span>От учителя</span></span>
                    <span class="bst-nav-cnt ${(state.counts.teacher || 0) > 0 ? 'is-accent' : ''}">${state.counts.teacher || 0}</span>
                  </button>
                  <button type="button" class="bst-nav-btn ${state.filter === 'student' ? 'is-active' : ''}" data-filter="student">
                    <span class="bst-nav-main"><i class="ph-bold ph-user"></i><span>Мои</span></span>
                    <span class="bst-nav-cnt">${state.counts.student || 0}</span>
                  </button>
                  <button type="button" class="bst-nav-btn ${state.filter === 'pinned' ? 'is-active' : ''}" data-filter="pinned">
                    <span class="bst-nav-main"><i class="ph-bold ph-push-pin"></i><span>Избранное</span></span>
                    <span class="bst-nav-cnt">${state.counts.pinned || 0}</span>
                  </button>
                </div>
                <div class="bst-side-group bst-side-folders-desk">
                  <div class="bst-side-label">
                    <span>Мои папки</span>
                    <button type="button" class="bst-icon-btn" id="bst-side-new-folder" title="Создать папку"><i class="ph-bold ph-plus"></i></button>
                  </div>
                  ${folderNavHtml || '<div style="padding:6px 10px;font-size:12px;color:#94a3b8">Папок пока нет</div>'}
                </div>
              </div>
            </aside>
            <section class="bst-main">
              <div class="bst-toolbar">
                <div class="bst-toolbar-left">
                  <div class="bst-search-wrap">
                    <i class="ph-bold ph-magnifying-glass bst-search-ico"></i>
                    <input type="text" id="bst-search" class="bst-search-input" value="${esc(state.query)}" placeholder="Поиск…">
                    ${state.query ? '<button type="button" class="bst-search-clear" id="bst-search-clear" aria-label="Очистить поиск"><i class="ph-bold ph-x"></i></button>' : ''}
                  </div>
                  <select id="bst-sort" class="bst-input" aria-label="Сортировка" style="min-width:155px" data-boo-select>
                    <option value="newest" ${state.sort === 'newest' ? 'selected' : ''}>Сначала новые</option>
                    <option value="name" ${state.sort === 'name' ? 'selected' : ''}>По имени А–Я</option>
                    <option value="size" ${state.sort === 'size' ? 'selected' : ''}>По размеру</option>
                  </select>
                </div>
                <div class="bst-toolbar-right">
                  <button type="button" class="bst-mob-sort-btn" id="bst-mob-sort-btn" aria-label="Сортировка"><i class="ph-bold ph-arrows-down-up"></i></button>
                  <div class="bst-seg" role="group" aria-label="Вид отображения">
                    <button type="button" class="bst-seg-btn ${state.viewMode === 'grid' ? 'is-active' : ''}" data-view="grid"><i class="ph-bold ph-squares-four"></i> Сетка</button>
                    <button type="button" class="bst-seg-btn ${state.viewMode === 'list' ? 'is-active' : ''}" data-view="list"><i class="ph-bold ph-list-bullets"></i> Список</button>
                  </div>
                </div>
              </div>
              <div class="bst-drop-area" id="bst-drop-area">
                <div class="bst-drag-overlay"><i class="ph-bold ph-cloud-arrow-up" style="font-size:34px"></i><span>Отпустите файл, чтобы загрузить</span></div>
                ${mobFoldersSectionHtml}
                ${items.length ? `<div class="bst-mob-sec-head bst-mob-files-head"><span>Файлы и заметки</span><small>${items.length}</small></div>` : ''}
                ${items.length ? (state.viewMode === 'grid' ? renderGrid(items) : renderList(items)) : emptyHtml}
              </div>
            </section>
          </div>
        </div>`;

      upgradeSelects(root);

      // Events
      root.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => { state.filter = b.dataset.filter; render(); }));
      root.querySelectorAll('[data-view]').forEach((b) => b.addEventListener('click', () => { state.viewMode = b.dataset.view; render(); }));
      const searchEl = root.querySelector('#bst-search');
      searchEl?.addEventListener('input', (e) => {
        state.query = e.target.value;
        const pos = e.target.selectionStart;
        render();
        const next = root.querySelector('#bst-search');
        if (next) { next.focus(); try { next.setSelectionRange(pos, pos); } catch (_) {} }
      });
      root.querySelector('#bst-search-clear')?.addEventListener('click', () => { state.query = ''; render(); });
      root.querySelector('#bst-reset-search')?.addEventListener('click', () => { state.query = ''; render(); });
      root.querySelector('#bst-sort')?.addEventListener('change', (e) => { state.sort = e.target.value; render(); });

      root.querySelector('#bst-new-folder-btn')?.addEventListener('click', () => openFolderModal(null));
      root.querySelector('#bst-back-to-roster')?.addEventListener('click', () => { if (onBackToRoster) onBackToRoster(); });
      root.querySelector('#bst-side-new-folder')?.addEventListener('click', () => openFolderModal(null));
      root.querySelectorAll('[data-folder-edit]').forEach((b) => b.addEventListener('click', (e) => {
        e.stopPropagation();
        const f = state.folders.find((x) => x.id === b.dataset.folderEdit);
        if (f) openFolderModal(f);
      }));
      root.querySelectorAll('[data-folder-del]').forEach((b) => b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const ok = await confirmModal('Удалить папку?', 'Файлы и заметки внутри не удалятся — они перейдут в «Все материалы».', 'Удалить папку');
        if (!ok) return;
        try {
          const d = await api(`/storage/api/folders/${encodeURIComponent(b.dataset.folderDel)}`, { method: 'DELETE', body: JSON.stringify({ student_user_id: studentUserId }) });
          applyStatePayload(d.state);
          if (state.filter === b.dataset.folderDel) state.filter = 'all';
          render();
          toast('Папка удалена');
        } catch (err) { toast(err.message, 'error'); }
      }));

      root.querySelector('#bst-new-note-btn')?.addEventListener('click', openNoteModal);
      root.querySelector('#bst-empty-note')?.addEventListener('click', openNoteModal);
      root.querySelector('#bst-teacher-upload-btn')?.addEventListener('click', openTeacherUploadModal);

      const fileInput = root.querySelector('#bst-file-input');
      const doUpload = async (file) => {
        const fd = new FormData();
        fd.append('student_user_id', String(studentUserId));
        fd.append('file', file);
        if (!['all', 'teacher', 'student', 'pinned'].includes(state.filter)) fd.append('folder_id', state.filter);
        if (isTeacherView) fd.append('notify_telegram', '1');
        try {
          const d = await api('/storage/api/upload', { method: 'POST', body: fd });
          applyStatePayload(d.state);
          render();
          toast(isTeacherView ? 'Файл отправлен ученику' : 'Файл загружен');
        } catch (err) { toast(err.message, 'error'); }
      };
      const triggerUpload = () => isTeacherView ? openTeacherUploadModal() : fileInput?.click();
      root.querySelector('#bst-upload-btn')?.addEventListener('click', triggerUpload);
      root.querySelector('#bst-empty-upload')?.addEventListener('click', triggerUpload);
      fileInput?.addEventListener('change', () => { if (fileInput.files?.[0]) doUpload(fileInput.files[0]); fileInput.value = ''; });

      const dropArea = root.querySelector('#bst-drop-area');
      dropArea?.addEventListener('dragover', (e) => { e.preventDefault(); dropArea.classList.add('is-dragover'); });
      dropArea?.addEventListener('dragleave', (e) => { if (e.target === dropArea) dropArea.classList.remove('is-dragover'); });
      dropArea?.addEventListener('drop', (e) => {
        e.preventDefault();
        dropArea.classList.remove('is-dragover');
        if (e.dataTransfer?.files?.[0]) doUpload(e.dataTransfer.files[0]);
      });

      // Open unified light viewer
      root.querySelectorAll('[data-item-id]').forEach((el) => {
        el.addEventListener('click', (e) => {
          if (e.target.closest('[data-no-open]')) return;
          const item = state.items.find((x) => x.id === el.dataset.itemId);
          if (!item) return;
          openLightbox(item, {
            folders: state.folders,
            onSaveNote: async (noteId, title, content) => {
              const d = await api(`/storage/api/notes/${encodeURIComponent(noteId)}`, { method: 'PATCH', body: JSON.stringify({ student_user_id: studentUserId, title, content }) });
              applyStatePayload(d.state);
              render();
            },
            onUpdateItem: async (itemId, payload) => {
              const d = await api(`/storage/api/items/${encodeURIComponent(itemId)}`, { method: 'PATCH', body: JSON.stringify({ student_user_id: studentUserId, ...payload }) });
              applyStatePayload(d.state);
              render();
            },
          });
        });
      });

      root.querySelectorAll('[data-pin-item]').forEach((b) => b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const item = state.items.find((x) => x.id === b.dataset.pinItem);
        if (!item) return;
        try {
          const d = await api(`/storage/api/items/${encodeURIComponent(item.id)}`, { method: 'PATCH', body: JSON.stringify({ student_user_id: studentUserId, pinned: !item.pinned }) });
          applyStatePayload(d.state);
          render();
        } catch (err) { toast(err.message, 'error'); }
      }));

      root.querySelectorAll('[data-edit-item]').forEach((b) => b.addEventListener('click', (e) => {
        e.stopPropagation();
        const item = state.items.find((x) => x.id === b.dataset.editItem);
        if (item) openEditItemModal(item);
      }));

      root.querySelectorAll('[data-del-item]').forEach((b) => b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const ok = await confirmModal('Удалить материал?', 'Удалить этот файл или заметку из хранилища?');
        if (!ok) return;
        try {
          const d = await api(`/storage/api/items/${encodeURIComponent(b.dataset.delItem)}`, { method: 'DELETE', body: JSON.stringify({ student_user_id: studentUserId }) });
          applyStatePayload(d.state);
          render();
          toast('Удалено');
        } catch (err) { toast(err.message, 'error'); }
      }));

      // Mobile Action Sheet for card "•••", sort button & FAB "+"
      root.querySelectorAll('[data-mob-more]').forEach((btn) => btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const item = state.items.find((x) => x.id === btn.dataset.mobMore);
        if (!item || !window.BooMobileShell?.openActionSheet) return;
        const actions = [
          { label: 'Открыть', icon: 'ph-eye', onClick: () => root.querySelector(`[data-item-id="${CSS.escape(item.id)}"]`)?.click() },
        ];
        if (item.download_url) {
          actions.push({ label: 'Скачать', icon: 'ph-download-simple', href: item.download_url, download: true });
        }
        actions.push(
          { label: 'Переименовать / Заметка', icon: 'ph-pencil-simple', onClick: () => openEditItemModal(item) },
          {
            label: item.pinned ? 'Убрать из избранного' : 'В избранное',
            icon: 'ph-push-pin',
            onClick: async () => {
              const d = await api(`/storage/api/items/${encodeURIComponent(item.id)}`, { method: 'PATCH', body: JSON.stringify({ student_user_id: studentUserId, pinned: !item.pinned }) });
              applyStatePayload(d.state); render();
            },
          },
          {
            label: 'Удалить',
            icon: 'ph-trash',
            danger: true,
            onClick: async () => {
              const ok = await confirmModal('Удалить материал?', 'Удалить этот файл или заметку из хранилища?');
              if (!ok) return;
              const d = await api(`/storage/api/items/${encodeURIComponent(item.id)}`, { method: 'DELETE', body: JSON.stringify({ student_user_id: studentUserId }) });
              applyStatePayload(d.state); render(); toast('Удалено');
            },
          },
        );
        window.BooMobileShell.openActionSheet({ title: item.display_name, subtitle: `${item.formatted_size} · ${fmtDate(item.added_at)}`, actions });
      }));

      root.querySelector('#bst-mob-sort-btn')?.addEventListener('click', () => {
        if (!window.BooMobileShell?.openActionSheet) return;
        window.BooMobileShell.openActionSheet({
          title: 'Сортировка',
          actions: [
            { label: 'Сначала новые', icon: state.sort === 'newest' ? 'ph-check' : 'ph-clock', onClick: () => { state.sort = 'newest'; render(); } },
            { label: 'По имени А–Я', icon: state.sort === 'name' ? 'ph-check' : 'ph-sort-ascending', onClick: () => { state.sort = 'name'; render(); } },
            { label: 'По размеру', icon: state.sort === 'size' ? 'ph-check' : 'ph-hard-drives', onClick: () => { state.sort = 'size'; render(); } },
          ],
        });
      });

      root.querySelector('#bst-mob-note-btn')?.addEventListener('click', openNoteModal);
      root.querySelector('#bst-mob-upload-btn')?.addEventListener('click', triggerUpload);
      root.querySelector('#bst-mob-new-folder')?.addEventListener('click', () => openFolderModal(null));
    }

    load();
    if (window.BooLive && typeof window.BooLive.on === 'function') {
      let liveTimer = null;
      const onFileEvt = (evt) => {
        const p = (evt && evt.payload) || {};
        if (p.target_student_user_id && Number(p.target_student_user_id) !== Number(studentUserId)) return;
        if (liveTimer) clearTimeout(liveTimer);
        liveTimer = setTimeout(() => {
          Promise.resolve(load()).then(() => {
            if (window.BooLive && window.BooLive.pulse) {
              const grid = root.querySelector('.bst-grid, .bst-list, .bst-files, #bst-items-host');
              if (grid) window.BooLive.pulse(grid, 'success');
            }
          }).catch(() => {});
        }, 120);
      };
      window.BooLive.on('file.*', onFileEvt);
      window.BooLive.on('reconnect', () => load());
    }
    return { reload: load };
  }

  window.BooStudentStorage = { mount, openLightbox };
})();
