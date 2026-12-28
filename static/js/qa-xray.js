/* BooStudy QA X-Ray (Leaf-only guilty elements + Block Grid + Smooth Viewport Switcher) v3.33.2 */
(function () {
  'use strict';
  if (window.__QA_XRAY_INIT__) return;
  if (new URLSearchParams(window.location.search).get('qa_vp_preview') === '1') return;
  window.__QA_XRAY_INIT__ = true;

  let lastReport = null;
  let lastNodes = [];
  let selectedIdx = -1;
  let gridOn = false;
  let vpState = { w: 390, h: 844, fit: true, rotated: false };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function pluralRu(n, one, few, many) {
    const abs = Math.abs(n) % 100, d = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (d > 1 && d < 5) return few;
    if (d === 1) return one;
    return many;
  }
  function clearPulse() {
    document.querySelectorAll('.qa-xray-pulse').forEach(el => el.remove());
  }
  function isVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2;
  }
  function shortSel(el) {
    let s = (el.tagName || '').toLowerCase();
    if (el.id) s += '#' + el.id;
    else if (el.className && typeof el.className === 'string') {
      const c = el.className.trim().split(/\s+/).slice(0, 2).join('.');
      if (c) s += '.' + c;
    }
    return s.slice(0, 64);
  }
  function humanLabel(el) {
    const tag = (el.tagName || '').toLowerCase();
    const map = { button: 'Кнопка', a: 'Ссылка', img: 'Картинка', select: 'Список', input: 'Поле', h1: 'Заголовок', h2: 'Заголовок', h3: 'Заголовок' };
    const roleName = map[tag] || 'Элемент';
    const raw = (el.getAttribute('aria-label') || el.getAttribute('alt') || el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 36);
    return raw ? `${roleName} «${raw}»` : `${roleName} (${shortSel(el)})`;
  }

  function runScan() {
    clearPulse();
    selectedIdx = -1;
    const vw = window.innerWidth;
    const skip = (el) => el.closest('.qa-dock, .qa-hud, .qa-xray-panel, .qa-bb-backdrop, .qa-vp-overlay, .sb-drawer, .qa-lightbox');

    // 1. Overflow-x: find ALL overflowing nodes, then keep ONLY deepest LEAF offenders (never wrap <main>/<body>!)
    const isDecorative = (el) => {
      if (el.getAttribute('aria-hidden') === 'true') return true;
      const cs = getComputedStyle(el);
      if (cs.pointerEvents === 'none') {
        const z = parseInt(cs.zIndex, 10);
        if (!Number.isNaN(z) && z < 0) return true;
        if (/(blur-|bg-gradient-|glow|orb|blob)/i.test(String(el.className || ''))) return true;
      }
      return false;
    };
    const overflowSet = new Set();
    document.querySelectorAll('body *').forEach(el => {
      if (skip(el) || !isVisible(el) || isDecorative(el)) return;
      if (el.tagName === 'HTML' || el.tagName === 'BODY') return;
      const r = el.getBoundingClientRect();
      if (r.right > vw + 2) overflowSet.add(el);
    });
    const issues = [];
    const nodes = [];
    overflowSet.forEach(el => {
      if (issues.length >= 25) return;
      // Skip if ANY direct/nested descendant is also in overflowSet
      const hasOverflowChild = Array.from(overflowSet).some(other => other !== el && el.contains(other));
      if (hasOverflowChild) return;
      // Skip clipped elements inside overflow-hidden/clip/auto/scroll containers
      let clippedParent = el.parentElement;
      let isClipped = false;
      while (clippedParent && clippedParent !== document.body) {
        const cs = getComputedStyle(clippedParent);
        if (cs.overflowX === 'hidden' || cs.overflowX === 'clip') {
          const pr = clippedParent.getBoundingClientRect();
          if (pr.right <= vw + 2) { isClipped = true; break; }
        }
        if ((cs.overflowX === 'auto' || cs.overflowX === 'scroll') && clippedParent.clientWidth < clippedParent.scrollWidth) {
          isClipped = true; break;
        }
        clippedParent = clippedParent.parentElement;
      }
      if (isClipped) return;
      const r = el.getBoundingClientRect();
      issues.push({
        kind: 'overflow-x',
        label: `${humanLabel(el)} выходит за правый край на ${Math.round(r.right - vw)} px`,
        selector: shortSel(el),
        size: `${Math.round(r.width)}×${Math.round(r.height)}`,
      });
      nodes.push(el);
    });

    // 2. Visible native <select> leaking next to custom BooSelect
    document.querySelectorAll('select').forEach(el => {
      if (skip(el) || !isVisible(el)) return;
      const parent = el.parentElement;
      if (parent && parent.querySelector('.boo-select, .boo-select-trigger, [data-boo-select-wrapper]')) {
        issues.push({ kind: 'native-select', label: `${humanLabel(el)}: виден нативный select рядом с кастомным`, selector: shortSel(el), size: `${Math.round(el.offsetWidth)}×${Math.round(el.offsetHeight)}` });
        nodes.push(el);
      }
    });

    // 3. Broken images
    document.querySelectorAll('img').forEach(img => {
      if (skip(img) || !isVisible(img)) return;
      if (img.complete && img.naturalWidth === 0) {
        issues.push({ kind: 'broken-img', label: `${humanLabel(img)}: битое изображение`, selector: shortSel(img), size: `${Math.round(img.offsetWidth)}×${Math.round(img.offsetHeight)}` });
        nodes.push(img);
      }
    });

    // 4. Empty buttons without label/icon
    document.querySelectorAll('button, a[role="button"]').forEach(btn => {
      if (issues.length >= 35 || skip(btn) || !isVisible(btn)) return;
      const txt = (btn.innerText || '').trim();
      const aria = (btn.getAttribute('aria-label') || btn.getAttribute('title') || '').trim();
      if (!txt && !aria && !btn.querySelector('i, svg, img')) {
        issues.push({ kind: 'empty-btn', label: `Пустая кнопка без подписи и иконки`, selector: shortSel(btn), size: `${Math.round(btn.offsetWidth)}×${Math.round(btn.offsetHeight)}` });
        nodes.push(btn);
      }
    });

    lastNodes = nodes;
    lastReport = { url: window.location.href, viewport: vw + 'x' + window.innerHeight, count: issues.length, issues };
    if (window.QABlackbox) window.QABlackbox.setXrayReport(lastReport);
    renderSummary();
    return lastReport;
  }

  function highlightSingle(idx) {
    clearPulse();
    selectedIdx = idx;
    const el = lastNodes[idx];
    const it = lastReport && lastReport.issues[idx];
    if (!el || !it) return;
    try { el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' }); } catch (_) {}
    setTimeout(() => {
      const r = el.getBoundingClientRect();
      const box = document.createElement('div');
      box.className = 'qa-xray-pulse';
      box.style.left = Math.max(2, r.left - 3) + 'px';
      box.style.top = Math.max(2, r.top - 3) + 'px';
      box.style.width = Math.max(16, r.width + 6) + 'px';
      box.style.height = Math.max(16, r.height + 6) + 'px';
      const tip = document.createElement('span');
      tip.className = 'qa-xray-tip';
      tip.textContent = it.label;
      if (r.left > window.innerWidth - 280) {
        tip.style.left = 'auto';
        tip.style.right = Math.max(4, Math.round(r.right - window.innerWidth + 12)) + 'px';
      }
      if (r.top < 36) {
        tip.style.top = 'auto';
        tip.style.bottom = '-22px';
      }
      box.appendChild(tip);
      document.body.appendChild(box);
    }, 220);
    renderSummary();
  }

  function renderSummary() {
    const el = document.getElementById('qa-xray-summary');
    if (!el) return;
    if (!lastReport) {
      el.innerHTML = '<div style="font-size:12px;color:var(--qa-text-3)">Нажмите «Найти проблемы вёрстки», чтобы проверить вылет за край, дубли select, битые картинки и пустые кнопки.</div>';
      return;
    }
    const n = lastReport.count;
    if (n === 0) {
      el.innerHTML = '<div style="padding:9px 10px;border-radius:9px;font-size:12px;font-weight:700;background:var(--qa-ok-soft);border:1px solid var(--qa-ok-border);color:var(--qa-ok)">Проблем вёрстки не найдено</div>';
      return;
    }
    const word = pluralRu(n, 'проблема', 'проблемы', 'проблем');
    const verb = word === 'проблема' ? 'Найдена' : 'Найдено';
    const header = `${verb} ${n} ${word}:`;
    el.innerHTML = `<div style="font-size:12px;font-weight:700;margin-bottom:6px;color:var(--qa-err)">${header}</div>` +
      `<div style="display:flex;flex-direction:column;gap:5px;max-height:200px;overflow-y:auto">` +
      lastReport.issues.map((i, idx) =>
        `<button type="button" class="qa-xray-issue ${idx === selectedIdx ? 'is-selected' : ''}" data-xray-idx="${idx}">` +
          `<span style="font-size:11.5px;font-weight:600;line-height:1.35">${esc(i.label)}</span>` +
          `<span style="font-size:10.5px;font-family:var(--qa-mono);color:var(--qa-text-3)">${esc(i.selector)} · ${esc(i.size)}</span>` +
        `</button>`
      ).join('') + `</div>`;
    el.querySelectorAll('[data-xray-idx]').forEach(btn => {
      btn.addEventListener('click', () => highlightSingle(parseInt(btn.dataset.xrayIdx, 10)));
    });
  }

  function ensurePanel() {
    let p = document.getElementById('qa-xray-panel');
    if (p) return p;
    p = document.createElement('div');
    p.id = 'qa-xray-panel';
    p.className = 'qa-xray-panel qa-xray-grid-skip';
    p.style.width = '348px';
    p.innerHTML = `
      <div class="qa-xray-head">
        <div>
          <div><i class="ph ph-scan" style="color:var(--qa-accent)"></i> X-Ray и экраны</div>
          <div style="font-size:11px;font-weight:500;color:var(--qa-text-3);margin-top:2px">Автопроверка вёрстки и предпросмотр экранов</div>
        </div>
        <button type="button" class="qa-hud-icon-btn" id="qa-xray-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-xray-scan-btn" style="flex:1"><i class="ph ph-magnifying-glass"></i><span>Найти проблемы вёрстки</span></button>
        <button type="button" class="qa-ui-btn" id="qa-xray-grid-btn" title="Подсветить контуры блоков для проверки отступов">Сетка</button>
      </div>
      <div id="qa-xray-summary"></div>
      <button type="button" class="qa-ui-btn" id="qa-xray-bug-btn" style="width:100%"><i class="ph ph-bug" style="color:#dc2626"></i><span>Завести баг с этим скрином</span></button>
      <div style="border-top:1px solid var(--qa-border);padding-top:8px">
        <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;color:var(--qa-text-3);margin-bottom:6px">Экраны (Viewport)</div>
        <div class="qa-xray-presets">
          <button type="button" class="qa-ui-btn" data-qa-vp="390x844">Mobile 390×844</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="768x1024">Tablet 768×1024</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="1366x768">Laptop 1366×768</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="full">Full</button>
        </div>
      </div>`;
    document.body.appendChild(p);
    p.querySelector('#qa-xray-close').addEventListener('click', () => {
      p.classList.remove('is-open'); clearPulse(); document.body.classList.remove('qa-xray-grid'); gridOn = false;
    });
    p.querySelector('#qa-xray-scan-btn').addEventListener('click', () => runScan());
    p.querySelector('#qa-xray-grid-btn').addEventListener('click', (e) => {
      gridOn = !gridOn;
      document.body.classList.toggle('qa-xray-grid', gridOn);
      e.currentTarget.classList.toggle('qa-ui-btn-primary', gridOn);
    });
    p.querySelector('#qa-xray-bug-btn').addEventListener('click', () => {
      const rep = lastReport || runScan();
      const sel = (selectedIdx >= 0 && rep.issues[selectedIdx]) ? rep.issues[selectedIdx] : null;
      if (window.openQaBlackboxModal) {
        window.openQaBlackboxModal({
          title: sel ? `Вёрстка: ${sel.label}` : `Проблемы вёрстки (${rep.count}) на ${window.location.pathname}`,
          module: 'UI / Адаптив',
          severity: rep.count > 0 ? 'MEDIUM' : 'LOW',
          description: sel
            ? `${sel.label}\nСелектор: ${sel.selector}\nРазмер: ${sel.size}`
            : rep.issues.slice(0, 12).map(i => `- ${i.label} (${i.selector})`).join('\n'),
          xray_report: rep,
        });
      }
    });
    p.querySelectorAll('[data-qa-vp]').forEach(btn => btn.addEventListener('click', () => openViewport(btn.dataset.qaVp)));
    renderSummary();
    return p;
  }

  function buildPreviewUrl() {
    const u = new URL(window.location.href);
    u.searchParams.set('qa_vp_preview', '1');
    return u.toString();
  }
  function applyVpDimensions() {
    const ov = document.getElementById('qa-vp-overlay');
    if (!ov) return;
    const w = vpState.rotated ? vpState.h : vpState.w;
    const h = vpState.rotated ? vpState.w : vpState.h;
    const frame = ov.querySelector('#qa-vp-frame');
    const box = ov.querySelector('#qa-vp-scale-box');
    frame.style.width = w + 'px'; frame.style.height = h + 'px';
    let scale = 1;
    if (vpState.fit) scale = Math.min(1, Math.max(300, window.innerWidth - 48) / (w + 16), Math.max(300, window.innerHeight - 92) / (h + 16));
    box.style.transform = `scale(${scale.toFixed(3)})`;
    ov.querySelector('#qa-vp-label').textContent = `${w}×${h} px` + (scale < 0.99 ? ` (${Math.round(scale * 100)}%)` : '');
    ov.querySelector('#qa-vp-fit-btn').textContent = vpState.fit ? 'Авто-вписать' : '100%';
  }
  function closeViewport() {
    document.getElementById('qa-vp-overlay')?.classList.remove('is-open');
    document.documentElement.style.overflow = '';
  }
  function openViewport(preset) {
    if (preset === 'full') { closeViewport(); return; }
    const [w, h] = preset.split('x').map(n => parseInt(n, 10));
    vpState.w = w; vpState.h = h; vpState.rotated = false;
    let ov = document.getElementById('qa-vp-overlay');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'qa-vp-overlay'; ov.className = 'qa-vp-overlay qa-xray-grid-skip';
      ov.innerHTML = `
        <div class="qa-vp-bar">
          <span id="qa-vp-label" style="min-width:105px"></span>
          <button type="button" class="qa-ui-btn" data-vp-p="390x844">Mobile</button>
          <button type="button" class="qa-ui-btn" data-vp-p="768x1024">Tablet</button>
          <button type="button" class="qa-ui-btn" data-vp-p="1366x768">Laptop</button>
          <button type="button" class="qa-ui-btn" id="qa-vp-rotate"><i class="ph ph-device-rotate"></i><span>Повернуть</span></button>
          <button type="button" class="qa-ui-btn" id="qa-vp-fit-btn">Авто-вписать</button>
          <span class="qa-vp-url" id="qa-vp-url"></span>
          <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-vp-close">Выйти в Full</button>
        </div>
        <div class="qa-vp-frame-wrap"><div class="qa-vp-scale-box" id="qa-vp-scale-box"><iframe class="qa-vp-frame" id="qa-vp-frame"></iframe></div></div>`;
      document.body.appendChild(ov);
      ov.querySelector('#qa-vp-close').addEventListener('click', closeViewport);
      ov.querySelectorAll('[data-vp-p]').forEach(b => b.addEventListener('click', () => openViewport(b.dataset.vpP)));
      ov.querySelector('#qa-vp-rotate').addEventListener('click', () => { vpState.rotated = !vpState.rotated; applyVpDimensions(); });
      ov.querySelector('#qa-vp-fit-btn').addEventListener('click', () => { vpState.fit = !vpState.fit; applyVpDimensions(); });
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && ov.classList.contains('is-open')) closeViewport(); });
      window.addEventListener('resize', () => { if (ov.classList.contains('is-open')) applyVpDimensions(); });
    }
    const frame = ov.querySelector('#qa-vp-frame');
    if (!frame.dataset.qaLoadBound) {
      frame.dataset.qaLoadBound = '1';
      frame.addEventListener('load', () => {
        try {
          const doc = frame.contentDocument;
          if (!doc) return;
          const st = doc.createElement('style');
          st.textContent = 'html,body{overflow-y:auto !important;overflow-x:auto !important;height:auto !important;min-height:100% !important;}::-webkit-scrollbar{width:6px;height:6px}::-webkit-scrollbar-thumb{background:rgba(100,116,139,0.5);border-radius:999px}';
          doc.head && doc.head.appendChild(st);
          const shell = doc.querySelector('.adm-shell, .adm-main');
          if (shell) { shell.style.height = 'auto'; shell.style.overflow = 'visible'; }
        } catch (_) {}
      });
    }
    const previewUrl = buildPreviewUrl();
    if (frame.getAttribute('src') !== previewUrl) frame.setAttribute('src', previewUrl);
    ov.querySelector('#qa-vp-url').textContent = window.location.pathname;
    document.documentElement.style.overflow = 'hidden';
    ov.classList.add('is-open');
    applyVpDimensions();
  }

  window.QAXRay = {
    toggle: function () {
      const p = ensurePanel();
      const willOpen = !p.classList.contains('is-open');
      p.classList.toggle('is-open', willOpen);
      if (!willOpen) { clearPulse(); document.body.classList.remove('qa-xray-grid'); gridOn = false; }
    },
    scan: runScan,
    highlight: highlightSingle,
    setViewport: openViewport,
  };
})();
