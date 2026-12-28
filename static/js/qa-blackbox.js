/* BooStudy QA Blackbox Recorder, modern-screenshot Auto-Capture, Fullscreen Editor & Lightbox v3.33.2
 * Supports oklch() / oklab() / color-mix() / backdrop-filter natively via local modern-screenshot.min.js.
 * Loaded ONLY for QA roles (creator/admin/chief_tester/tester) or SANDBOX_MODE=1.
 */
(function () {
  'use strict';
  if (window.__QA_BLACKBOX_INIT__) return;
  window.__QA_BLACKBOX_INIT__ = true;

  const MAX_CONSOLE = 30;
  const MAX_NETWORK = 20;
  const MAX_BREADCRUMBS = 15;
  const SECRET_RE = /(password|passwd|token|secret|csrf|authorization|cookie|api_key)/i;
  const SECRET_TEXT_RE = /("?(?:password|passwd|token|secret|csrf|api_key)"?\s*[:=]\s*["']?)([^"',\s&}]+)/gi;

  const store = {
    console_errors: [],
    network_errors: [],
    breadcrumbs: [],
    last_xray_report: null,
  };

  function pushRing(arr, item, max) {
    arr.push(item);
    if (arr.length > max) arr.splice(0, arr.length - max);
  }
  function maskText(val, maxLen) {
    let s = '';
    try { s = typeof val === 'string' ? val : JSON.stringify(val); } catch (_) { s = String(val); }
    s = s.replace(SECRET_TEXT_RE, '$1***');
    const lim = maxLen || 600;
    return s.length > lim ? s.slice(0, lim) + '…' : s;
  }
  function maskUrl(raw) {
    try {
      const u = new URL(raw, window.location.origin);
      u.searchParams.forEach((_, k) => { if (SECRET_RE.test(k)) u.searchParams.set(k, '***'); });
      return u.pathname + u.search;
    } catch (_) { return String(raw || '').slice(0, 220); }
  }
  function shortSelector(el) {
    if (!el || !el.tagName) return '';
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    else if (el.className && typeof el.className === 'string') {
      const cls = el.className.trim().split(/\s+/).slice(0, 2).join('.');
      if (cls) s += '.' + cls;
    }
    return s.slice(0, 90);
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function toast(msg, kind) {
    let wrap = document.getElementById('qa-ui-toast-wrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'qa-ui-toast-wrap';
      wrap.className = 'qa-ui-toast-wrap';
      document.body.appendChild(wrap);
    }
    const el = document.createElement('div');
    el.className = 'qa-ui-toast ' + (kind === 'err' ? 'is-err' : (kind === 'ok' ? 'is-ok' : ''));
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }
  window.qaToast = window.qaToast || toast;

  // ==================== READ-ONLY LIGHTBOX (for Bug Card & Run Breakdown) ====================
  function ensureLightbox() {
    let lb = document.getElementById('qa-lightbox');
    if (lb) return lb;
    lb = document.createElement('div');
    lb.id = 'qa-lightbox';
    lb.className = 'qa-lightbox';
    lb.innerHTML = `
      <button type="button" class="qa-lightbox-close" id="qa-lb-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
      <img class="qa-lightbox-img" id="qa-lb-img" alt="Просмотр скриншота">
      <div class="qa-lightbox-cap" id="qa-lb-cap"></div>`;
    document.body.appendChild(lb);
    const closeLb = () => lb.classList.remove('is-open');
    lb.querySelector('#qa-lb-close').addEventListener('click', closeLb);
    lb.addEventListener('click', (e) => { if (e.target === lb) closeLb(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && lb.classList.contains('is-open')) closeLb(); });
    return lb;
  }
  window.openQaLightbox = function (src, caption) {
    if (!src) return;
    const lb = ensureLightbox();
    lb.querySelector('#qa-lb-img').src = src;
    const cap = lb.querySelector('#qa-lb-cap');
    cap.textContent = caption || '';
    cap.style.display = caption ? 'block' : 'none';
    lb.classList.add('is-open');
  };

  // ==================== BLACKBOX RECORDERS ====================
  ['error', 'warn'].forEach(level => {
    const orig = console[level];
    console[level] = function () {
      try {
        const msg = Array.prototype.map.call(arguments, a => maskText(a, 500)).join(' ');
        pushRing(store.console_errors, { level, message: msg, ts: new Date().toISOString() }, MAX_CONSOLE);
      } catch (_) {}
      return orig.apply(console, arguments);
    };
  });
  window.addEventListener('error', (ev) => {
    pushRing(store.console_errors, { level: 'onerror', message: maskText((ev.message || 'Script error') + (ev.filename ? ' @ ' + ev.filename + ':' + ev.lineno : ''), 600), ts: new Date().toISOString() }, MAX_CONSOLE);
  });
  window.addEventListener('unhandledrejection', (ev) => {
    const r = ev.reason;
    pushRing(store.console_errors, { level: 'unhandledrejection', message: maskText(r && r.message ? r.message : r, 600), ts: new Date().toISOString() }, MAX_CONSOLE);
  });

  let __qaMsCaptureActive = false;
  const origFetch = window.fetch;
  if (typeof origFetch === 'function') {
    window.fetch = function (input, init) {
      const method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      let rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
      if (__qaMsCaptureActive && method === 'GET') {
        const mPh = rawUrl.match(/\/(regular|bold|fill|light|thin|duotone)\/style\.css(?:\?.*)?$/);
        if (mPh && !rawUrl.includes('/static/vendor/phosphor/')) {
          const w = mPh[1];
          return origFetch.call(this, '/static/vendor/phosphor/' + w + '/style.css', init).then(resp => {
            if (!resp.ok) return resp;
            return resp.text().then(css => new Response(
              css.replace(/url\((['"]?)\.\/(Phosphor)/g, 'url($1/static/vendor/phosphor/' + w + '/$2'),
              { status: resp.status, headers: { 'Content-Type': 'text/css; charset=utf-8' } }
            ));
          });
        }
        const mFont = rawUrl.match(/\/(Phosphor(?:-[A-Za-z]+)?\.(?:woff2|woff|ttf|svg))(?:\?.*)?$/);
        if (mFont && !/\/static\/vendor\/phosphor\/(regular|bold|fill|light|thin|duotone)\//.test(rawUrl)) {
          const w = mFont[1].includes('-') ? mFont[1].split('-')[1].split('.')[0].toLowerCase() : 'regular';
          return origFetch.call(this, '/static/vendor/phosphor/' + w + '/' + mFont[1], init);
        }
      }
      const t0 = performance.now();
      return origFetch.apply(this, arguments).then((resp) => {
        const ms = Math.round(performance.now() - t0);
        const rec = { method, url: maskUrl(rawUrl), status: resp.status, duration_ms: ms, ts: new Date().toISOString(), body_snippet: '' };
        if (resp.status >= 400 && !rawUrl.includes('/api/qa/bugs')) {
          try { resp.clone().text().then(t => { rec.body_snippet = maskText(t, 320); }).catch(() => {}); } catch (_) {}
        }
        if (!rawUrl.includes('/qa/sandbox/tools-state')) pushRing(store.network_errors, rec, MAX_NETWORK);
        return resp;
      }).catch((err) => {
        const ms = Math.round(performance.now() - t0);
        pushRing(store.network_errors, { method, url: maskUrl(rawUrl), status: 0, duration_ms: ms, ts: new Date().toISOString(), body_snippet: maskText(err && err.message || err, 200) }, MAX_NETWORK);
        throw err;
      });
    };
  }
  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__qaMeta = { method: String(method || 'GET').toUpperCase(), url: maskUrl(url), t0: 0 };
    return origOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    const meta = this.__qaMeta;
    if (meta) {
      meta.t0 = performance.now();
      this.addEventListener('loadend', () => {
        const ms = Math.round(performance.now() - meta.t0);
        let snippet = '';
        if (this.status >= 400 && typeof this.responseText === 'string') snippet = maskText(this.responseText, 320);
        pushRing(store.network_errors, { method: meta.method, url: meta.url, status: this.status, duration_ms: ms, ts: new Date().toISOString(), body_snippet: snippet }, MAX_NETWORK);
      });
    }
    return origSend.apply(this, arguments);
  };

  document.addEventListener('click', (ev) => {
    const target = ev.target && ev.target.closest ? (ev.target.closest('button, a, [role="button"], input[type="submit"], .qa-hud-step') || ev.target) : null;
    if (!target || target.closest('.qa-bb-backdrop, .qa-lightbox')) return;
    const text = (target.innerText || target.getAttribute('aria-label') || target.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    pushRing(store.breadcrumbs, { type: 'click', label: text || shortSelector(target), target: shortSelector(target), ts: new Date().toISOString() }, MAX_BREADCRUMBS);
  }, true);
  document.addEventListener('submit', (ev) => {
    pushRing(store.breadcrumbs, { type: 'submit', label: 'Отправка формы ' + shortSelector(ev.target), target: shortSelector(ev.target), ts: new Date().toISOString() }, MAX_BREADCRUMBS);
  }, true);
  pushRing(store.breadcrumbs, { type: 'navigation', label: window.location.pathname + window.location.search, target: 'location', ts: new Date().toISOString() }, MAX_BREADCRUMBS);

  function getEnvMeta() {
    const meta = window.__QA_META__ || {};
    const hud = window.__QA_ACTIVE_HUD__ || null;
    return {
      url: window.location.href,
      path: window.location.pathname,
      version: meta.version || '3.33.2',
      git_sha: meta.git_sha || '',
      role: meta.role || '',
      username: meta.username || '',
      is_impersonating: !!meta.is_impersonating,
      is_sandbox: !!meta.is_sandbox,
      viewport: window.innerWidth + 'x' + window.innerHeight,
      user_agent: navigator.userAgent,
      test_case_id: hud ? hud.test_case_id : null,
      test_run_id: hud ? hud.test_run_id : null,
    };
  }

  window.QABlackbox = {
    getSnapshot: function (extra) {
      return {
        console_errors: store.console_errors.slice(),
        network_errors: store.network_errors.slice(),
        breadcrumbs: store.breadcrumbs.slice(),
        env: getEnvMeta(),
        xray_report: (extra && extra.xray_report) || store.last_xray_report || null,
      };
    },
    setXrayReport: function (rep) { store.last_xray_report = rep; },
    addBreadcrumb: function (type, label, target) {
      pushRing(store.breadcrumbs, { type, label: String(label || '').slice(0, 120), target: target || '', ts: new Date().toISOString() }, MAX_BREADCRUMBS);
    },
  };

  // ==================== CANVAS EDITOR + MODERN-SCREENSHOT + FULLSCREEN EDIT ====================
  const editor = {
    canvas: null,
    ctx: null,
    history: [],
    variants: [],
    activeVariant: -1,
    tool: 'rect',
    color: '#ef4444',
    drawing: false,
    isFullscreen: false,
    sx: 0,
    sy: 0,
    hasImage: false,
    pendingMeta: {},
    mode: 'bug',
  };

  function shouldIgnoreNode(node) {
    if (!node || node.nodeType !== 1 || !node.classList) return false;
    return node.classList.contains('qa-bb-backdrop') ||
      node.classList.contains('qa-dock') ||
      node.classList.contains('qa-xray-panel') ||
      node.classList.contains('qa-hud') ||
      node.classList.contains('qa-lightbox') ||
      node.classList.contains('qa-vp-overlay') ||
      node.classList.contains('qa-ui-toast-wrap') ||
      node.classList.contains('sb-drawer') ||
      node.classList.contains('sb-backdrop') ||
      node.id === 'adm-cmdk-backdrop';
  }

  async function captureViewportSnapshot() {
    const vw = Math.min(window.innerWidth || 1280, 1440);
    const vh = Math.min(window.innerHeight || 720, 900);
    const hidden = [];
    document.querySelectorAll('.qa-bb-backdrop, .qa-dock, .qa-xray-panel, .qa-hud, .qa-lightbox, .qa-vp-overlay, .qa-ui-toast-wrap').forEach(el => {
      hidden.push([el, el.style.visibility]);
      el.style.visibility = 'hidden';
    });
    const restore = () => hidden.forEach(([el, prev]) => { el.style.visibility = prev; });

    // 1. Primary engine: modern-screenshot (native browser engine -> oklch / color-mix / Tailwind v4 / Grid!)
    if (window.modernScreenshot && typeof window.modernScreenshot.domToCanvas === 'function') {
      try {
        __qaMsCaptureActive = true;
        const fullCanvas = await window.modernScreenshot.domToCanvas(document.body, {
          scale: Math.min(window.devicePixelRatio || 1, 1.5),
          backgroundColor: getComputedStyle(document.body).backgroundColor || '#ffffff',
          filter: (n) => !shouldIgnoreNode(n),
          timeout: 6000,
        });
        __qaMsCaptureActive = false;
        restore();
        const scale = fullCanvas.width / Math.max(1, document.body.scrollWidth || vw);
        const sx = Math.max(0, Math.round((window.scrollX || 0) * scale));
        const sy = Math.max(0, Math.round((window.scrollY || 0) * scale));
        const sw = Math.min(fullCanvas.width - sx, Math.round(vw * scale));
        const sh = Math.min(fullCanvas.height - sy, Math.round(vh * scale));
        if (sw > 40 && sh > 40) {
          const out = document.createElement('canvas');
          out.width = vw;
          out.height = vh;
          out.getContext('2d').drawImage(fullCanvas, sx, sy, sw, sh, 0, 0, vw, vh);
          out.toDataURL('image/png');
          return out;
        }
        return fullCanvas;
      } catch (err) {
        __qaMsCaptureActive = false;
        console.warn('modern-screenshot failed, using fallback:', err && err.message ? err.message : err);
      }
    }
    restore();

    // 2. Fallback: styled summary canvas (never crashes)
    const c = document.createElement('canvas');
    c.width = vw; c.height = vh;
    const ctx = c.getContext('2d');
    const isDark = document.documentElement.classList.contains('dark') || document.documentElement.getAttribute('data-theme') === 'dark';
    ctx.fillStyle = isDark ? '#0f172a' : '#f1f5f9';
    ctx.fillRect(0, 0, vw, vh);
    ctx.fillStyle = isDark ? '#e2e8f0' : '#0f172a';
    ctx.font = 'bold 22px Inter, sans-serif';
    ctx.fillText('Страница: ' + window.location.pathname, 48, 84);
    ctx.font = '14px Inter, sans-serif';
    ctx.fillStyle = isDark ? '#94a3b8' : '#475569';
    ctx.fillText('Нажмите «Снимок экрана (браузер)», вставьте Ctrl+V или загрузите файл.', 48, 120);
    return c;
  }

  async function captureViaDisplayMedia() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      toast('Браузер не поддерживает getDisplayMedia — используйте Ctrl+V', 'err');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: { preferCurrentTab: true }, audio: false });
      const video = document.createElement('video');
      video.srcObject = stream;
      await video.play();
      const c = document.createElement('canvas');
      c.width = video.videoWidth;
      c.height = video.videoHeight;
      c.getContext('2d').drawImage(video, 0, 0);
      stream.getTracks().forEach(t => t.stop());
      addVariant('Снимок экрана', c);
      toast('Точный снимок экрана добавлен!', 'ok');
    } catch (_) {
      toast('Захват экрана отменён', '');
    }
  }

  function ensureModal() {
    let bg = document.getElementById('qa-bb-backdrop');
    if (bg) return bg;
    bg = document.createElement('div');
    bg.id = 'qa-bb-backdrop';
    bg.className = 'qa-bb-backdrop';
    bg.innerHTML = `
      <div class="qa-bb-modal" id="qa-bb-modal" role="dialog" aria-modal="true" aria-label="Баг-репорт и Чёрный ящик">
        <div class="qa-bb-head">
          <h3 class="qa-bb-title" id="qa-bb-modal-title"><i class="ph ph-bug" style="color:#dc2626"></i><span>Новый баг-репорт (Чёрный ящик)</span></h3>
          <button type="button" class="qa-hud-icon-btn" id="qa-bb-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
        </div>
        <div class="qa-bb-grid">
          <div class="qa-bb-canvas-panel">
            <div class="qa-bb-toolbar">
              <button type="button" class="qa-bb-tool is-active" data-bb-tool="rect"><i class="ph ph-square"></i>Рамка</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="arrow"><i class="ph ph-arrow-up-right"></i>Стрелка</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="marker"><i class="ph ph-highlighter"></i>Маркер</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="blur"><i class="ph ph-eye-slash"></i>Блюр</button>
              <div style="display:inline-flex;align-items:center;gap:4px;padding:0 4px">
                <button type="button" class="qa-bb-color-dot is-active" data-bb-color="#ef4444" style="background:#ef4444" title="Красный"></button>
                <button type="button" class="qa-bb-color-dot" data-bb-color="#f59e0b" style="background:#f59e0b" title="Янтарный"></button>
                <button type="button" class="qa-bb-color-dot" data-bb-color="#4f46e5" style="background:#4f46e5" title="Индиго"></button>
                <button type="button" class="qa-bb-color-dot" data-bb-color="#10b981" style="background:#10b981" title="Зелёный"></button>
              </div>
              <button type="button" class="qa-bb-tool" id="qa-bb-undo"><i class="ph ph-arrow-u-up-left"></i>Отменить</button>
              <button type="button" class="qa-bb-tool" id="qa-bb-display-btn" title="Сделать точный снимок вкладки браузером"><i class="ph ph-monitor"></i>Экран</button>
              <label class="qa-bb-tool" style="cursor:pointer">
                <i class="ph ph-upload-simple"></i>Файл
                <input type="file" id="qa-bb-file" accept="image/*" style="display:none">
              </label>
              <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-bb-fs-done" style="display:none;margin-left:auto;padding:5px 12px;font-size:11.5px">Готово</button>
            </div>
            <div class="qa-bb-variants" id="qa-bb-variants"></div>
            <div class="qa-bb-canvas-wrap" id="qa-bb-canvas-wrap">
              <button type="button" class="qa-bb-fs-btn" id="qa-bb-fs-btn" title="Развернуть редактор на весь экран">
                <i class="ph ph-arrows-out"></i><span>На весь экран</span>
              </button>
              <canvas id="qa-bb-canvas" width="900" height="520" style="max-width:100%;display:block;cursor:crosshair"></canvas>
            </div>
            <div style="font-size:11px;color:var(--qa-text-3)">Можно вставить скриншот через <strong>Ctrl+V</strong> — исходный автоскриншот сохраняется во вкладках выше.</div>
          </div>
          <form class="qa-bb-form" id="qa-bb-form">
            <div id="qa-bb-step-wrap" style="display:none">
              <label class="qa-bb-label" for="qa-bb-step-select">На каком шаге</label>
              <select class="qa-bb-select" id="qa-bb-step-select"></select>
            </div>
            <div id="qa-bb-bug-fields" style="display:flex;flex-direction:column;gap:10px">
              <div>
                <label class="qa-bb-label" for="qa-bb-title">Заголовок *</label>
                <input class="qa-bb-input" id="qa-bb-title" placeholder="Кратко: что сломалось">
              </div>
              <div class="qa-bb-row2">
                <div>
                  <label class="qa-bb-label" for="qa-bb-severity">Критичность</label>
                  <select class="qa-bb-select" id="qa-bb-severity">
                    <option value="CRITICAL">Критический</option>
                    <option value="HIGH" selected>Высокий</option>
                    <option value="MEDIUM">Средний</option>
                    <option value="LOW">Низкий</option>
                  </select>
                </div>
                <div>
                  <label class="qa-bb-label" for="qa-bb-module">Модуль</label>
                  <input class="qa-bb-input" id="qa-bb-module" placeholder="Уроки / ДЗ / Админка">
                </div>
              </div>
              <div>
                <label class="qa-bb-label" for="qa-bb-desc">Описание / шаги</label>
                <textarea class="qa-bb-textarea" id="qa-bb-desc" rows="3" placeholder="Что сделали и что произошло..."></textarea>
              </div>
              <div>
                <label class="qa-bb-label" for="qa-bb-exp">Ожидаемый результат</label>
                <textarea class="qa-bb-textarea" id="qa-bb-exp" rows="2" placeholder="Как должно работать..."></textarea>
              </div>
            </div>
            <div id="qa-bb-reason-fields" style="display:none;flex-direction:column;gap:10px">
              <div>
                <label class="qa-bb-label" for="qa-bb-reason" id="qa-bb-reason-label">Причина *</label>
                <textarea class="qa-bb-textarea" id="qa-bb-reason" rows="4" placeholder="Например: Заблокировано багом #8 / нет тестовых данных"></textarea>
              </div>
            </div>
            <details class="qa-bb-summary" id="qa-bb-summary">
              <summary>
                <span id="qa-bb-summary-line">Чёрный ящик прикреплён</span>
                <i class="ph ph-caret-down"></i>
              </summary>
              <div id="qa-bb-summary-body" style="margin-top:8px;max-height:130px;overflow-y:auto;font-family:var(--qa-mono);font-size:10.5px;white-space:pre-wrap"></div>
            </details>
          </form>
        </div>
        <div class="qa-bb-foot">
          <div style="display:flex;flex-direction:column;gap:4px">
            <div id="qa-bb-ctx-line" style="font-size:11px;color:var(--qa-text-3)"></div>
            <label class="qa-bb-adv-label" id="qa-bb-adv-wrap" style="display:none">
              <input type="checkbox" id="qa-bb-advance-chk">
              <span>Сразу перейти к следующему кейсу</span>
            </label>
          </div>
          <div style="display:flex;gap:8px">
            <button type="button" class="qa-ui-btn" id="qa-bb-cancel">Отмена</button>
            <button type="button" class="qa-ui-btn qa-ui-btn-danger" id="qa-bb-submit">Отправить баг-репорт</button>
          </div>
        </div>
      </div>`;
    document.body.appendChild(bg);

    editor.canvas = bg.querySelector('#qa-bb-canvas');
    editor.ctx = editor.canvas.getContext('2d');

    bg.querySelector('#qa-bb-close').addEventListener('click', closeModal);
    bg.querySelector('#qa-bb-cancel').addEventListener('click', closeModal);
    bg.addEventListener('click', (e) => { if (e.target === bg && !editor.isFullscreen) closeModal(); });
    bg.querySelector('#qa-bb-fs-btn').addEventListener('click', () => setFullscreenEditor(true));
    bg.querySelector('#qa-bb-fs-done').addEventListener('click', () => setFullscreenEditor(false));
    bg.querySelector('#qa-bb-display-btn').addEventListener('click', captureViaDisplayMedia);

    bg.querySelectorAll('[data-bb-tool]').forEach(btn => {
      btn.addEventListener('click', () => {
        editor.tool = btn.dataset.bbTool;
        bg.querySelectorAll('[data-bb-tool]').forEach(b => b.classList.toggle('is-active', b === btn));
      });
    });
    bg.querySelectorAll('[data-bb-color]').forEach(dot => {
      dot.addEventListener('click', () => {
        editor.color = dot.dataset.bbColor;
        bg.querySelectorAll('[data-bb-color]').forEach(d => d.classList.toggle('is-active', d === dot));
      });
    });
    bg.querySelector('#qa-bb-undo').addEventListener('click', () => {
      if (editor.history.length > 1) {
        editor.history.pop();
        restoreImageData(editor.history[editor.history.length - 1]);
      }
    });
    bg.querySelector('#qa-bb-file').addEventListener('change', (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      loadImageFileAsVariant(f);
      e.target.value = '';
    });
    bg.querySelector('#qa-bb-submit').addEventListener('click', submitModal);

    // Canvas drawing on the exact same canvas in both compact and fullscreen editor modes!
    let beforeStroke = null;
    let lastPx = 0, lastPy = 0;
    function canvasPos(ev) {
      const r = editor.canvas.getBoundingClientRect();
      return {
        x: Math.max(0, Math.min(editor.canvas.width, (ev.clientX - r.left) * (editor.canvas.width / r.width))),
        y: Math.max(0, Math.min(editor.canvas.height, (ev.clientY - r.top) * (editor.canvas.height / r.height))),
      };
    }
    editor.canvas.addEventListener('pointerdown', (ev) => {
      editor.drawing = true;
      const p = canvasPos(ev);
      editor.sx = p.x; editor.sy = p.y; lastPx = p.x; lastPy = p.y;
      beforeStroke = editor.ctx.getImageData(0, 0, editor.canvas.width, editor.canvas.height);
      if (editor.tool === 'marker') {
        editor.ctx.save();
        editor.ctx.strokeStyle = editor.color === '#ef4444' ? 'rgba(250, 204, 21, 0.52)' : editor.color + '88';
        editor.ctx.lineWidth = 18;
        editor.ctx.lineCap = 'round';
        editor.ctx.beginPath();
        editor.ctx.moveTo(p.x, p.y);
      }
    });
    editor.canvas.addEventListener('pointermove', (ev) => {
      if (!editor.drawing) return;
      const p = canvasPos(ev);
      lastPx = p.x; lastPy = p.y;
      const ctx = editor.ctx;
      if (editor.tool === 'marker') { ctx.lineTo(p.x, p.y); ctx.stroke(); return; }
      if (beforeStroke) ctx.putImageData(beforeStroke, 0, 0);
      if (editor.tool === 'rect') {
        ctx.strokeStyle = editor.color; ctx.lineWidth = 4;
        ctx.strokeRect(editor.sx, editor.sy, p.x - editor.sx, p.y - editor.sy);
      } else if (editor.tool === 'arrow') {
        drawArrow(ctx, editor.sx, editor.sy, p.x, p.y, editor.color);
      } else if (editor.tool === 'blur') {
        applyPixelBlur(ctx, editor.sx, editor.sy, p.x - editor.sx, p.y - editor.sy, 12);
        ctx.save();
        ctx.strokeStyle = 'rgba(99, 102, 241, 0.9)'; ctx.lineWidth = 2; ctx.setLineDash([5, 4]);
        ctx.strokeRect(editor.sx, editor.sy, p.x - editor.sx, p.y - editor.sy);
        ctx.restore();
      }
    });
    window.addEventListener('pointerup', () => {
      if (!editor.drawing) return;
      editor.drawing = false;
      if (editor.tool === 'marker') editor.ctx.restore();
      else if (editor.tool === 'blur' && beforeStroke) {
        editor.ctx.putImageData(beforeStroke, 0, 0);
        applyPixelBlur(editor.ctx, editor.sx, editor.sy, lastPx - editor.sx, lastPy - editor.sy, 12);
      }
      pushHistory();
      beforeStroke = null;
    });

    document.addEventListener('paste', (ev) => {
      if (!bg.classList.contains('is-open')) return;
      const items = (ev.clipboardData && ev.clipboardData.items) || [];
      for (let i = 0; i < items.length; i++) {
        if (items[i].type.indexOf('image') !== -1) {
          const blob = items[i].getAsFile();
          if (blob) { loadImageFileAsVariant(blob); toast('Добавлено изображение (исходный автоскриншот сохранён)', 'ok'); }
          break;
        }
      }
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && editor.isFullscreen) setFullscreenEditor(false);
    });
    return bg;
  }

  function setFullscreenEditor(on) {
    editor.isFullscreen = !!on;
    const modal = document.getElementById('qa-bb-modal');
    const fsBtn = document.getElementById('qa-bb-fs-btn');
    const doneBtn = document.getElementById('qa-bb-fs-done');
    if (modal) modal.classList.toggle('is-fs-editor', editor.isFullscreen);
    if (fsBtn) fsBtn.style.display = editor.isFullscreen ? 'none' : 'inline-flex';
    if (doneBtn) doneBtn.style.display = editor.isFullscreen ? 'inline-flex' : 'none';
  }
  window.setQaBlackboxFullscreen = setFullscreenEditor;

  function drawArrow(ctx, x1, y1, x2, y2, color) {
    const head = 16;
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.save();
    ctx.strokeStyle = color || '#ef4444'; ctx.fillStyle = color || '#ef4444'; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
    ctx.closePath(); ctx.fill();
    ctx.restore();
  }

  function applyPixelBlur(ctx, x, y, w, h, blockSize) {
    const cw = ctx.canvas.width, ch = ctx.canvas.height;
    const rx = Math.max(0, Math.floor(Math.min(x, x + w)));
    const ry = Math.max(0, Math.floor(Math.min(y, y + h)));
    const rx2 = Math.min(cw, Math.ceil(Math.max(x, x + w)));
    const ry2 = Math.min(ch, Math.ceil(Math.max(y, y + h)));
    const rw = rx2 - rx, rh = ry2 - ry;
    if (rw < 4 || rh < 4) return;
    const bs = Math.max(6, Math.floor(blockSize || 12));
    const imgData = ctx.getImageData(rx, ry, rw, rh);
    const d = imgData.data;
    for (let py = 0; py < rh; py += bs) {
      for (let px = 0; px < rw; px += bs) {
        let r = 0, g = 0, b = 0, a = 0, cnt = 0;
        const maxY = Math.min(rh, py + bs), maxX = Math.min(rw, px + bs);
        for (let by = py; by < maxY; by++) {
          for (let bx = px; bx < maxX; bx++) {
            const idx = (by * rw + bx) * 4;
            r += d[idx]; g += d[idx + 1]; b += d[idx + 2]; a += d[idx + 3]; cnt++;
          }
        }
        if (!cnt) continue;
        r = Math.round(r / cnt); g = Math.round(g / cnt); b = Math.round(b / cnt); a = Math.round(a / cnt);
        for (let by = py; by < maxY; by++) {
          for (let bx = px; bx < maxX; bx++) {
            const idx = (by * rw + bx) * 4;
            d[idx] = r; d[idx + 1] = g; d[idx + 2] = b; d[idx + 3] = a;
          }
        }
      }
    }
    ctx.putImageData(imgData, rx, ry);
  }
  window.__qaApplyPixelBlur = applyPixelBlur;

  function pushHistory() {
    try {
      editor.history.push(editor.ctx.getImageData(0, 0, editor.canvas.width, editor.canvas.height));
      if (editor.history.length > 18) editor.history.shift();
      if (editor.activeVariant >= 0 && editor.variants[editor.activeVariant]) {
        editor.variants[editor.activeVariant].history = editor.history.slice();
      }
    } catch (_) {}
  }
  function restoreImageData(data) {
    if (!data) return;
    if (editor.canvas.width !== data.width || editor.canvas.height !== data.height) {
      editor.canvas.width = data.width; editor.canvas.height = data.height;
    }
    editor.ctx.putImageData(data, 0, 0);
  }
  function renderVariantsBar() {
    const wrap = document.getElementById('qa-bb-variants');
    if (!wrap) return;
    wrap.innerHTML = editor.variants.map((v, idx) =>
      `<button type="button" class="qa-bb-variant-tab ${idx === editor.activeVariant ? 'is-active' : ''}" data-var-idx="${idx}">${esc(v.label)}</button>`
    ).join('');
    wrap.querySelectorAll('[data-var-idx]').forEach(btn => {
      btn.addEventListener('click', () => activateVariant(parseInt(btn.dataset.varIdx, 10)));
    });
  }
  function activateVariant(idx) {
    const v = editor.variants[idx];
    if (!v) return;
    editor.activeVariant = idx;
    if (v.history && v.history.length) {
      editor.history = v.history.slice();
      restoreImageData(editor.history[editor.history.length - 1]);
      editor.hasImage = true;
      renderVariantsBar();
      return;
    }
    const img = new Image();
    img.onload = () => {
      const maxW = 1280;
      const scale = img.width > maxW ? (maxW / img.width) : 1;
      editor.canvas.width = Math.max(300, Math.round(img.width * scale));
      editor.canvas.height = Math.max(180, Math.round(img.height * scale));
      editor.ctx.drawImage(img, 0, 0, editor.canvas.width, editor.canvas.height);
      editor.history = [];
      pushHistory();
      editor.hasImage = true;
      renderVariantsBar();
    };
    img.src = v.dataUrl;
  }
  function addVariant(label, srcCanvasOrDataUrl) {
    let dataUrl = '';
    if (typeof srcCanvasOrDataUrl === 'string') dataUrl = srcCanvasOrDataUrl;
    else { try { dataUrl = srcCanvasOrDataUrl.toDataURL('image/png'); } catch (_) { return; } }
    editor.variants.push({ label, dataUrl, history: [] });
    activateVariant(editor.variants.length - 1);
  }
  function loadImageFileAsVariant(file) {
    const reader = new FileReader();
    reader.onload = (ev) => {
      const n = editor.variants.filter(v => v.label.startsWith('Вставленное')).length + 1;
      addVariant(`Вставленное #${n}`, ev.target.result);
    };
    reader.readAsDataURL(file);
  }
  function closeModal() {
    setFullscreenEditor(false);
    document.getElementById('qa-bb-backdrop')?.classList.remove('is-open');
  }

  async function openModal(prefill) {
    const meta = prefill || {};
    editor.pendingMeta = meta;
    editor.mode = meta.mode || 'bug';
    editor.variants = [];
    editor.activeVariant = -1;
    setFullscreenEditor(false);
    const bg = ensureModal();
    const snap = window.QABlackbox.getSnapshot({ xray_report: meta.xray_report });
    const netFail = snap.network_errors.filter(n => Number(n.status) >= 400).length;

    const isReasonMode = editor.mode === 'BLOCKED' || editor.mode === 'SKIPPED';
    bg.querySelector('#qa-bb-bug-fields').style.display = isReasonMode ? 'none' : 'flex';
    bg.querySelector('#qa-bb-reason-fields').style.display = isReasonMode ? 'flex' : 'none';
    bg.querySelector('#qa-bb-modal-title').innerHTML = isReasonMode
      ? `<i class="ph ph-${editor.mode === 'BLOCKED' ? 'prohibit' : 'skip-forward'}" style="color:${editor.mode === 'BLOCKED' ? '#d97706' : 'var(--qa-text-2)'}"></i><span>${editor.mode === 'BLOCKED' ? 'Заблокировать кейс (Block)' : 'Пропустить кейс (Skip)'}</span>`
      : '<i class="ph ph-bug" style="color:#dc2626"></i><span>Новый баг-репорт (Чёрный ящик)</span>';
    bg.querySelector('#qa-bb-submit').textContent = isReasonMode
      ? (editor.mode === 'BLOCKED' ? 'Сохранить Block' : 'Сохранить Skip')
      : 'Отправить баг-репорт';
    bg.querySelector('#qa-bb-reason-label').textContent = editor.mode === 'BLOCKED' ? 'Причина блокировки *' : 'Причина пропуска (опционально)';
    bg.querySelector('#qa-bb-reason').value = '';

    // Step selector (for Fail & Block & Skip from HUD)
    const stepWrap = bg.querySelector('#qa-bb-step-wrap');
    const stepSel = bg.querySelector('#qa-bb-step-select');
    const steps = Array.isArray(meta.steps) ? meta.steps : [];
    if (steps.length > 0) {
      stepWrap.style.display = 'block';
      stepSel.innerHTML = `<option value="">Весь кейс</option>` + steps.map((s, i) => {
        const num = s.step_number || (i + 1);
        return `<option value="${num}" ${meta.step_index === num ? 'selected' : ''}>Шаг ${num}: ${esc((s.action_text || '').slice(0, 72))}</option>`;
      }).join('');
    } else {
      stepWrap.style.display = 'none';
      stepSel.innerHTML = '';
    }

    // Advance checkbox: ALWAYS OFF by default for Fail, Block, AND Skip!
    const advWrap = bg.querySelector('#qa-bb-adv-wrap');
    const advChk = bg.querySelector('#qa-bb-advance-chk');
    if (meta.showAdvanceOption) {
      advWrap.style.display = 'inline-flex';
      advChk.checked = false;
    } else {
      advWrap.style.display = 'none';
      advChk.checked = false;
    }

    bg.querySelector('#qa-bb-title').value = meta.title || '';
    bg.querySelector('#qa-bb-module').value = meta.module || '';
    bg.querySelector('#qa-bb-desc').value = meta.description || '';
    bg.querySelector('#qa-bb-exp').value = meta.expected_vs_actual || '';
    bg.querySelector('#qa-bb-severity').value = meta.severity || 'HIGH';
    bg.querySelector('#qa-bb-summary-line').textContent =
      `Ошибок консоли: ${snap.console_errors.length} · Сеть 4xx/5xx: ${netFail} · Действий: ${snap.breadcrumbs.length}`;
    bg.querySelector('#qa-bb-summary-body').textContent =
      [
        snap.console_errors.length ? 'Консоль:\n' + snap.console_errors.slice(-5).map(x => `  [${x.level}] ${x.message}`).join('\n') : '',
        netFail ? 'Сеть 4xx/5xx:\n' + snap.network_errors.filter(n => Number(n.status) >= 400).slice(-5).map(n => `  ${n.method} ${n.url} -> ${n.status}`).join('\n') : '',
        snap.breadcrumbs.length ? 'Действия:\n' + snap.breadcrumbs.slice(-5).map(b => `  ${b.type}: ${b.label}`).join('\n') : '',
      ].filter(Boolean).join('\n\n') || 'Ошибок пока не зафиксировано.';
    bg.querySelector('#qa-bb-ctx-line').textContent =
      `${snap.env.path} · ${snap.env.viewport} · v${snap.env.version}${snap.env.role ? ' · ' + snap.env.role : ''}`;

    const shotCanvas = await captureViewportSnapshot();
    addVariant('Автоскриншот', shotCanvas);
    bg.classList.add('is-open');
    setTimeout(() => bg.querySelector(isReasonMode ? '#qa-bb-reason' : '#qa-bb-title')?.focus(), 60);
  }

  async function submitModal() {
    const bg = document.getElementById('qa-bb-backdrop');
    if (!bg) return;
    const shouldAdvance = !!bg.querySelector('#qa-bb-advance-chk')?.checked;
    const stepSel = bg.querySelector('#qa-bb-step-select');
    const stepIdxRaw = stepSel && stepSel.value ? parseInt(stepSel.value, 10) : null;
    const stepLabel = (stepSel && stepSel.selectedIndex > 0) ? stepSel.options[stepSel.selectedIndex].text : '';
    let shotData = '';
    try { shotData = editor.hasImage ? editor.canvas.toDataURL('image/jpeg', 0.84) : ''; } catch (_) {}

    if (editor.mode === 'BLOCKED' || editor.mode === 'SKIPPED') {
      const reason = (bg.querySelector('#qa-bb-reason').value || '').trim();
      if (editor.mode === 'BLOCKED' && !reason) {
        toast('Укажите причину блокировки кейса', 'err');
        bg.querySelector('#qa-bb-reason').focus();
        return;
      }
      closeModal();
      if (typeof editor.pendingMeta.onSubmitted === 'function') {
        editor.pendingMeta.onSubmitted({
          verdict: editor.mode,
          reason,
          step_index: stepIdxRaw,
          step_label: stepLabel,
          evidence_screenshot: shotData,
          advance: shouldAdvance,
        });
      }
      return;
    }

    const title = (bg.querySelector('#qa-bb-title').value || '').trim();
    if (!title) {
      toast('Введите заголовок проблемы', 'err');
      bg.querySelector('#qa-bb-title').focus();
      return;
    }
    const btn = bg.querySelector('#qa-bb-submit');
    btn.disabled = true;
    const snap = window.QABlackbox.getSnapshot({ xray_report: editor.pendingMeta.xray_report });
    const payload = {
      title,
      severity: bg.querySelector('#qa-bb-severity').value || 'HIGH',
      module: (bg.querySelector('#qa-bb-module').value || '').trim(),
      description: (bg.querySelector('#qa-bb-desc').value || '').trim(),
      expected_vs_actual: (bg.querySelector('#qa-bb-exp').value || '').trim(),
      page_url: window.location.href,
      test_case_id: editor.pendingMeta.test_case_id || null,
      test_run_id: editor.pendingMeta.test_run_id || null,
      step_index: stepIdxRaw,
      step_failed: stepLabel || editor.pendingMeta.step_failed || '',
      viewport: snap.env.viewport,
      app_version: snap.env.version,
      git_sha: snap.env.git_sha,
      actor_role: snap.env.role,
      blackbox: snap,
      screenshot_data: shotData,
    };

    try {
      const r = await fetch('/api/qa/bugs', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast(`Баг #${d.bug_id} сохранён` + (d.bridged ? ' (синхронизирован с продом)' : ''), 'ok');
        closeModal();
        if (typeof editor.pendingMeta.onSubmitted === 'function') {
          editor.pendingMeta.onSubmitted({ ...d, step_index: stepIdxRaw, step_label: stepLabel, advance: shouldAdvance });
        }
        window.dispatchEvent(new CustomEvent('qa:bug-created', { detail: d }));
      } else {
        toast(d.error || 'Ошибка сохранения бага', 'err');
      }
    } catch (_) {
      toast('Сетевая ошибка при отправке баг-репорта', 'err');
    } finally {
      btn.disabled = false;
    }
  }

  window.openQaBlackboxModal = openModal;
  window.openQaWidgetModal = openModal;
  window.openQaWidgetWithTestCase = function (tcId, tcTitle, extra) {
    openModal(Object.assign({ test_case_id: tcId, title: tcTitle ? `Сбой в кейсе #${tcId}: ${tcTitle}` : '' }, extra || {}));
  };
})();
