/* BooStudy QA Blackbox Recorder & Canvas Screenshot Editor v3.33.0
 * Loaded ONLY for QA roles (creator/admin/chief_tester/tester) or SANDBOX_MODE=1.
 * Ring buffers: 30 console errors/warns, 20 network requests (secrets masked), 15 breadcrumbs.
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
    } catch (_) {
      return String(raw || '').slice(0, 220);
    }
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

  // 1. Console recorder (30)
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
    pushRing(store.console_errors, {
      level: 'onerror',
      message: maskText((ev.message || 'Script error') + (ev.filename ? ' @ ' + ev.filename + ':' + ev.lineno : ''), 600),
      ts: new Date().toISOString(),
    }, MAX_CONSOLE);
  });
  window.addEventListener('unhandledrejection', (ev) => {
    const r = ev.reason;
    pushRing(store.console_errors, {
      level: 'unhandledrejection',
      message: maskText(r && r.message ? r.message : r, 600),
      ts: new Date().toISOString(),
    }, MAX_CONSOLE);
  });

  // 2. Network recorder: fetch + XHR (20)
  const origFetch = window.fetch;
  if (typeof origFetch === 'function') {
    window.fetch = function (input, init) {
      const method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      const rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
      const t0 = performance.now();
      return origFetch.apply(this, arguments).then((resp) => {
        const ms = Math.round(performance.now() - t0);
        const rec = { method, url: maskUrl(rawUrl), status: resp.status, duration_ms: ms, ts: new Date().toISOString(), body_snippet: '' };
        if (resp.status >= 400 && !rawUrl.includes('/api/qa/bugs')) {
          try {
            resp.clone().text().then(t => { rec.body_snippet = maskText(t, 320); }).catch(() => {});
          } catch (_) {}
        }
        if (!rawUrl.includes('/qa/sandbox/tools-state')) {
          pushRing(store.network_errors, rec, MAX_NETWORK);
        }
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
        if (this.status >= 400 && typeof this.responseText === 'string') {
          snippet = maskText(this.responseText, 320);
        }
        pushRing(store.network_errors, { method: meta.method, url: meta.url, status: this.status, duration_ms: ms, ts: new Date().toISOString(), body_snippet: snippet }, MAX_NETWORK);
      });
    }
    return origSend.apply(this, arguments);
  };

  // 3. Breadcrumbs recorder (15)
  document.addEventListener('click', (ev) => {
    const target = ev.target && ev.target.closest ? (ev.target.closest('button, a, [role="button"], input[type="submit"], .qa-hud-step') || ev.target) : null;
    if (!target || target.closest('.qa-bb-backdrop')) return;
    const text = (target.innerText || target.getAttribute('aria-label') || target.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    const sel = shortSelector(target);
    pushRing(store.breadcrumbs, { type: 'click', label: text || sel, target: sel, ts: new Date().toISOString() }, MAX_BREADCRUMBS);
  }, true);

  document.addEventListener('submit', (ev) => {
    const f = ev.target;
    const sel = shortSelector(f);
    pushRing(store.breadcrumbs, { type: 'submit', label: 'Отправка формы ' + sel, target: sel, ts: new Date().toISOString() }, MAX_BREADCRUMBS);
  }, true);

  pushRing(store.breadcrumbs, { type: 'navigation', label: window.location.pathname + window.location.search, target: 'location', ts: new Date().toISOString() }, MAX_BREADCRUMBS);

  function getEnvMeta() {
    const meta = window.__QA_META__ || {};
    const hud = window.__QA_ACTIVE_HUD__ || null;
    return {
      url: window.location.href,
      path: window.location.pathname,
      version: meta.version || '3.33.0',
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

  // ==================== CANVAS SCREENSHOT CAPTURE & EDITOR ====================
  let editor = {
    canvas: null,
    ctx: null,
    baseImg: null,
    history: [],
    tool: 'rect', // rect | arrow | marker | blur
    drawing: false,
    sx: 0,
    sy: 0,
    hasImage: false,
    pendingMeta: {},
  };

  function captureViewportSnapshot() {
    return new Promise((resolve) => {
      const w = Math.min(window.innerWidth || 1280, 1440);
      const h = Math.min(window.innerHeight || 720, 900);
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext('2d');

      // Try clean SVG foreignObject render of visible DOM with inlined same-origin CSS (QA overlays & hidden modals stripped)
      const hiddenEls = [];
      document.querySelectorAll('.qa-bb-backdrop, .qa-dock, .qa-xray-panel, .qa-hud').forEach(el => {
        hiddenEls.push([el, el.style.visibility]);
        el.style.visibility = 'hidden';
      });
      try {
        const clone = document.documentElement.cloneNode(true);
        clone.querySelectorAll(
          'script, link[rel="stylesheet"], .qa-bb-backdrop, .qa-dock, .qa-xray-panel, .qa-hud, .qa-drawer-bg, .qa-drawer, .qa-modal-backdrop, .sb-drawer, .sb-backdrop, .sb-modal-bg, #adm-cmdk-backdrop, #qa-test-case-modal, #test-case-modal, [hidden], .hidden'
        ).forEach(n => n.remove());
        // Strip inline-hidden elements from clone so invisible modal placeholders never leak
        const srcAll = document.body ? document.body.querySelectorAll('*') : [];
        const clBody = clone.querySelector('body');
        if (clBody) {
          const clAll = clBody.querySelectorAll('*');
          if (srcAll.length === clAll.length) {
            for (let i = 0; i < srcAll.length; i++) {
              const cs = getComputedStyle(srcAll[i]);
              if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') {
                clAll[i].setAttribute('style', 'display:none !important');
              }
            }
          }
        }
        // Inline accessible same-origin CSS rules so layout & colors match the real page
        let cssText = '';
        for (let i = 0; i < document.styleSheets.length; i++) {
          const sheet = document.styleSheets[i];
          try {
            const rules = sheet.cssRules || [];
            for (let j = 0; j < rules.length; j++) {
              cssText += rules[j].cssText + '\n';
            }
          } catch (_) {}
        }
        if (cssText && cssText.length < 400000) {
          const stEl = document.createElement('style');
          stEl.textContent = cssText;
          const head = clone.querySelector('head') || clone;
          head.appendChild(stEl);
        }
        const bg = getComputedStyle(document.body).backgroundColor || '#ffffff';
        const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}">` +
          `<foreignObject width="100%" height="100%">` +
          `<div xmlns="http://www.w3.org/1999/xhtml" style="width:${w}px;height:${h}px;overflow:hidden;background:${bg};transform:translateY(-${window.scrollY}px)">` +
          new XMLSerializer().serializeToString(clone) +
          `</div></foreignObject></svg>`;
        const img = new Image();
        const timer = setTimeout(() => finishFallback(), 900);
        img.onload = () => {
          clearTimeout(timer);
          try {
            ctx.fillStyle = bg;
            ctx.fillRect(0, 0, w, h);
            ctx.drawImage(img, 0, 0, w, h);
            // Verify canvas is not tainted
            canvas.toDataURL('image/png');
            restore();
            resolve(canvas);
          } catch (_) {
            finishFallback();
          }
        };
        img.onerror = () => { clearTimeout(timer); finishFallback(); };
        img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
      } catch (_) {
        finishFallback();
      }

      function restore() {
        hiddenEls.forEach(([el, prev]) => { el.style.visibility = prev; });
      }
      function finishFallback() {
        restore();
        const isDark = document.documentElement.classList.contains('dark') || document.documentElement.getAttribute('data-theme') === 'dark';
        ctx.fillStyle = isDark ? '#0f172a' : '#f8fafc';
        ctx.fillRect(0, 0, w, h);
        ctx.strokeStyle = isDark ? '#334155' : '#cbd5e1';
        ctx.lineWidth = 2;
        ctx.strokeRect(20, 20, w - 40, h - 40);
        ctx.fillStyle = isDark ? '#e2e8f0' : '#0f172a';
        ctx.font = 'bold 20px Inter, sans-serif';
        ctx.fillText('Снимок контекста страницы: ' + window.location.pathname, 48, 72);
        ctx.fillStyle = isDark ? '#94a3b8' : '#475569';
        ctx.font = '14px Inter, sans-serif';
        ctx.fillText('URL: ' + window.location.href.slice(0, 95), 48, 106);
        ctx.fillText('Viewport: ' + w + 'x' + h + ' · Вставьте скриншот через Ctrl+V или загрузите файл', 48, 134);
        resolve(canvas);
      }
    });
  }

  function ensureModal() {
    let bg = document.getElementById('qa-bb-backdrop');
    if (bg) return bg;
    bg = document.createElement('div');
    bg.id = 'qa-bb-backdrop';
    bg.className = 'qa-bb-backdrop';
    bg.innerHTML = `
      <div class="qa-bb-modal" role="dialog" aria-modal="true" aria-label="Баг-репорт и Чёрный ящик">
        <div class="qa-bb-head">
          <h3 class="qa-bb-title"><i class="ph ph-bug" style="color:var(--qa-err)"></i><span>Новый баг-репорт (Чёрный ящик)</span></h3>
          <button type="button" class="qa-hud-icon-btn" id="qa-bb-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
        </div>
        <div class="qa-bb-grid">
          <div class="qa-bb-canvas-panel">
            <div class="qa-bb-toolbar">
              <button type="button" class="qa-bb-tool is-active" data-bb-tool="rect"><i class="ph ph-square"></i>Рамка</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="arrow"><i class="ph ph-arrow-up-right"></i>Стрелка</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="marker"><i class="ph ph-highlighter"></i>Маркер</button>
              <button type="button" class="qa-bb-tool" data-bb-tool="blur"><i class="ph ph-eye-slash"></i>Блюр</button>
              <button type="button" class="qa-bb-tool" id="qa-bb-undo"><i class="ph ph-arrow-u-up-left"></i>Отменить</button>
              <label class="qa-bb-tool" style="margin-left:auto;cursor:pointer">
                <i class="ph ph-upload-simple"></i>Файл
                <input type="file" id="qa-bb-file" accept="image/*" style="display:none">
              </label>
            </div>
            <div class="qa-bb-canvas-wrap" id="qa-bb-canvas-wrap">
              <canvas id="qa-bb-canvas" width="900" height="520"></canvas>
            </div>
            <div style="font-size:11px;color:var(--qa-text-3)">Совет: можно вставить любой скриншот из буфера обмена через <strong>Ctrl+V</strong>.</div>
          </div>
          <form class="qa-bb-form" id="qa-bb-form">
            <div>
              <label class="qa-bb-label" for="qa-bb-title">Заголовок *</label>
              <input class="qa-bb-input" id="qa-bb-title" required placeholder="Кратко: что сломалось">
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
          <div id="qa-bb-ctx-line" style="font-size:11px;color:var(--qa-text-3)"></div>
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
    bg.addEventListener('click', (e) => { if (e.target === bg) closeModal(); });

    bg.querySelectorAll('[data-bb-tool]').forEach(btn => {
      btn.addEventListener('click', () => {
        editor.tool = btn.dataset.bbTool;
        bg.querySelectorAll('[data-bb-tool]').forEach(b => b.classList.toggle('is-active', b === btn));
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
      loadImageFile(f);
    });

    bg.querySelector('#qa-bb-submit').addEventListener('click', submitBug);

    // Canvas pointer drawing
    let beforeStroke = null;
    function canvasPos(ev) {
      const r = editor.canvas.getBoundingClientRect();
      return {
        x: (ev.clientX - r.left) * (editor.canvas.width / r.width),
        y: (ev.clientY - r.top) * (editor.canvas.height / r.height),
      };
    }
    editor.canvas.addEventListener('pointerdown', (ev) => {
      editor.drawing = true;
      const p = canvasPos(ev);
      editor.sx = p.x;
      editor.sy = p.y;
      beforeStroke = editor.ctx.getImageData(0, 0, editor.canvas.width, editor.canvas.height);
      if (editor.tool === 'marker') {
        editor.ctx.save();
        editor.ctx.strokeStyle = 'rgba(250, 204, 21, 0.52)';
        editor.ctx.lineWidth = 18;
        editor.ctx.lineCap = 'round';
        editor.ctx.beginPath();
        editor.ctx.moveTo(p.x, p.y);
      }
    });
    editor.canvas.addEventListener('pointermove', (ev) => {
      if (!editor.drawing) return;
      const p = canvasPos(ev);
      const ctx = editor.ctx;
      if (editor.tool === 'marker') {
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
        return;
      }
      if (beforeStroke) ctx.putImageData(beforeStroke, 0, 0);
      if (editor.tool === 'rect') {
        ctx.strokeStyle = '#ef4444';
        ctx.lineWidth = 4;
        ctx.strokeRect(editor.sx, editor.sy, p.x - editor.sx, p.y - editor.sy);
      } else if (editor.tool === 'arrow') {
        drawArrow(ctx, editor.sx, editor.sy, p.x, p.y);
      } else if (editor.tool === 'blur') {
        applyBlur(ctx, editor.sx, editor.sy, p.x - editor.sx, p.y - editor.sy);
      }
    });
    window.addEventListener('pointerup', () => {
      if (!editor.drawing) return;
      editor.drawing = false;
      if (editor.tool === 'marker') editor.ctx.restore();
      pushHistory();
      beforeStroke = null;
    });

    // Clipboard paste (Ctrl+V) while modal open
    document.addEventListener('paste', (ev) => {
      if (!bg.classList.contains('is-open')) return;
      const items = (ev.clipboardData && ev.clipboardData.items) || [];
      for (let i = 0; i < items.length; i++) {
        if (items[i].type.indexOf('image') !== -1) {
          const blob = items[i].getAsFile();
          if (blob) { loadImageFile(blob); toast('Скриншот вставлен из буфера обмена', 'ok'); }
          break;
        }
      }
    });

    return bg;
  }

  function drawArrow(ctx, x1, y1, x2, y2) {
    const head = 16;
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.save();
    ctx.strokeStyle = '#ef4444';
    ctx.fillStyle = '#ef4444';
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function applyBlur(ctx, x, y, w, h) {
    const rx = Math.min(x, x + w), ry = Math.min(y, y + h);
    const rw = Math.abs(w), rh = Math.abs(h);
    if (rw < 4 || rh < 4) return;
    // Pixelation blur works everywhere (zero CSS filter cross-browser quirk)
    const size = 10;
    const imgData = ctx.getImageData(rx, ry, rw, rh);
    const d = imgData.data;
    for (let py = 0; py < rh; py += size) {
      for (let px = 0; px < rw; px += size) {
        const idx = ((py * rw) + px) * 4;
        const r = d[idx], g = d[idx + 1], b = d[idx + 2];
        for (let by = 0; by < size && py + by < rh; by++) {
          for (let bx = 0; bx < size && px + bx < rw; bx++) {
            const bi = (((py + by) * rw) + (px + bx)) * 4;
            d[bi] = r; d[bi + 1] = g; d[bi + 2] = b;
          }
        }
      }
    }
    ctx.putImageData(imgData, rx, ry);
  }

  function pushHistory() {
    try {
      editor.history.push(editor.ctx.getImageData(0, 0, editor.canvas.width, editor.canvas.height));
      if (editor.history.length > 15) editor.history.shift();
    } catch (_) {}
  }

  function restoreImageData(data) {
    if (data) editor.ctx.putImageData(data, 0, 0);
  }

  function loadCanvasFromSource(srcCanvas) {
    const maxW = 1100;
    const scale = srcCanvas.width > maxW ? (maxW / srcCanvas.width) : 1;
    editor.canvas.width = Math.max(300, Math.round(srcCanvas.width * scale));
    editor.canvas.height = Math.max(180, Math.round(srcCanvas.height * scale));
    editor.ctx.drawImage(srcCanvas, 0, 0, editor.canvas.width, editor.canvas.height);
    editor.history = [];
    pushHistory();
    editor.hasImage = true;
  }

  function loadImageFile(file) {
    const reader = new FileReader();
    reader.onload = (ev) => {
      const img = new Image();
      img.onload = () => {
        const c = document.createElement('canvas');
        c.width = img.width;
        c.height = img.height;
        c.getContext('2d').drawImage(img, 0, 0);
        loadCanvasFromSource(c);
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(file);
  }

  function closeModal() {
    const bg = document.getElementById('qa-bb-backdrop');
    if (bg) bg.classList.remove('is-open');
  }

  async function openModal(prefill) {
    editor.pendingMeta = prefill || {};
    const bg = ensureModal();
    const snap = window.QABlackbox.getSnapshot({ xray_report: editor.pendingMeta.xray_report });
    const netFail = snap.network_errors.filter(n => Number(n.status) >= 400).length;

    bg.querySelector('#qa-bb-title').value = editor.pendingMeta.title || '';
    bg.querySelector('#qa-bb-module').value = editor.pendingMeta.module || '';
    bg.querySelector('#qa-bb-desc').value = editor.pendingMeta.description || '';
    bg.querySelector('#qa-bb-exp').value = editor.pendingMeta.expected_vs_actual || '';
    bg.querySelector('#qa-bb-severity').value = editor.pendingMeta.severity || 'HIGH';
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
    loadCanvasFromSource(shotCanvas);
    bg.classList.add('is-open');
    setTimeout(() => bg.querySelector('#qa-bb-title')?.focus(), 60);
  }

  async function submitBug() {
    const bg = document.getElementById('qa-bb-backdrop');
    if (!bg) return;
    const title = (bg.querySelector('#qa-bb-title').value || '').trim();
    if (!title) {
      toast('Введите заголовок проблемы', 'err');
      bg.querySelector('#qa-bb-title').focus();
      return;
    }
    const btn = bg.querySelector('#qa-bb-submit');
    btn.disabled = true;
    const snap = window.QABlackbox.getSnapshot({ xray_report: editor.pendingMeta.xray_report });
    let shotData = '';
    try { shotData = editor.hasImage ? editor.canvas.toDataURL('image/jpeg', 0.82) : ''; } catch (_) {}

    const payload = {
      title,
      severity: bg.querySelector('#qa-bb-severity').value || 'HIGH',
      module: (bg.querySelector('#qa-bb-module').value || '').trim(),
      description: (bg.querySelector('#qa-bb-desc').value || '').trim(),
      expected_vs_actual: (bg.querySelector('#qa-bb-exp').value || '').trim(),
      page_url: window.location.href,
      test_case_id: editor.pendingMeta.test_case_id || null,
      test_run_id: editor.pendingMeta.test_run_id || null,
      step_failed: editor.pendingMeta.step_failed || '',
      viewport: snap.env.viewport,
      app_version: snap.env.version,
      git_sha: snap.env.git_sha,
      actor_role: snap.env.role,
      blackbox: snap,
      screenshot_data: shotData,
    };

    try {
      const r = await fetch('/api/qa/bugs', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const d = await r.json();
      if (r.ok && d.success) {
        toast(`Баг #${d.bug_id} сохранён` + (d.bridged ? ' (синхронизирован с продом)' : ''), 'ok');
        closeModal();
        if (typeof editor.pendingMeta.onSubmitted === 'function') {
          editor.pendingMeta.onSubmitted(d);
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
