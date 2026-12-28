/* BooStudy QA X-Ray Layout Scanner & Viewport Switcher v3.33.0
 * Loaded ONLY for QA roles or SANDBOX_MODE=1.
 */
(function () {
  'use strict';
  if (window.__QA_XRAY_INIT__) return;
  window.__QA_XRAY_INIT__ = true;

  let scanActive = false;
  let lastReport = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function clearOverlays() {
    document.querySelectorAll('.qa-xray-box').forEach(el => el.remove());
  }

  function isVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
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

  function runScan() {
    clearOverlays();
    const issues = [];
    const vw = window.innerWidth;
    const skip = (el) => el.closest('.qa-dock, .qa-hud, .qa-xray-panel, .qa-bb-backdrop, .qa-vp-overlay, .sb-drawer');

    // 1. Horizontal overflow
    document.querySelectorAll('body *').forEach(el => {
      if (issues.length >= 40 || skip(el) || !isVisible(el)) return;
      const r = el.getBoundingClientRect();
      if (r.right > vw + 2 && r.width < vw * 3) {
        issues.push({ kind: 'overflow-x', selector: shortSel(el), message: `Выход за правый край на ${Math.round(r.right - vw)} px`, rect: r });
      }
    });

    // 2. Native <select> leaking next to custom BooSelect wrapper
    document.querySelectorAll('select').forEach(el => {
      if (skip(el) || !isVisible(el)) return;
      const parent = el.parentElement;
      if (parent && parent.querySelector('.boo-select, .boo-select-trigger, [data-boo-select-wrapper]')) {
        issues.push({ kind: 'native-select', selector: shortSel(el), message: 'Видимый нативный <select> рядом с кастомным', rect: el.getBoundingClientRect() });
      }
    });

    // 3. Broken images
    document.querySelectorAll('img').forEach(img => {
      if (skip(img) || !isVisible(img)) return;
      if (img.complete && img.naturalWidth === 0) {
        issues.push({ kind: 'broken-img', selector: shortSel(img), message: 'Битое изображение: ' + (img.getAttribute('src') || 'empty').slice(0, 60), rect: img.getBoundingClientRect() });
      }
    });

    // 4. Empty buttons without label/icon
    document.querySelectorAll('button, a[role="button"]').forEach(btn => {
      if (issues.length >= 50 || skip(btn) || !isVisible(btn)) return;
      const txt = (btn.innerText || '').trim();
      const aria = (btn.getAttribute('aria-label') || btn.getAttribute('title') || '').trim();
      const hasIcon = !!btn.querySelector('i, svg, img');
      if (!txt && !aria && !hasIcon) {
        issues.push({ kind: 'empty-btn', selector: shortSel(btn), message: 'Пустая кнопка без текста, иконки и aria-label', rect: btn.getBoundingClientRect() });
      }
    });

    // Render outlines
    issues.forEach(it => {
      const box = document.createElement('div');
      box.className = 'qa-xray-box';
      box.style.left = Math.max(0, it.rect.left) + 'px';
      box.style.top = Math.max(0, it.rect.top) + 'px';
      box.style.width = Math.max(12, it.rect.width) + 'px';
      box.style.height = Math.max(12, it.rect.height) + 'px';
      const tip = document.createElement('span');
      tip.className = 'qa-xray-tip';
      tip.textContent = `${it.kind}: ${it.message}`;
      box.appendChild(tip);
      document.body.appendChild(box);
    });

    lastReport = {
      url: window.location.href,
      viewport: vw + 'x' + window.innerHeight,
      count: issues.length,
      issues: issues.map(({ kind, selector, message }) => ({ kind, selector, message })),
    };
    if (window.QABlackbox) window.QABlackbox.setXrayReport(lastReport);
    renderSummary();
    return lastReport;
  }

  function renderSummary() {
    const el = document.getElementById('qa-xray-summary');
    if (!el) return;
    if (!lastReport) {
      el.innerHTML = '<div style="font-size:12px;color:var(--qa-text-3)">Нажмите «Сканировать DOM», чтобы подсветить проблемы вёрстки.</div>';
      return;
    }
    const itemsHtml = lastReport.issues.slice(0, 6).map(i =>
      `<div style="font-size:11px;padding:4px 6px;border-radius:6px;background:var(--qa-surface-2);border:1px solid var(--qa-border)"><strong>${esc(i.kind)}</strong> · ${esc(i.message)}</div>`
    ).join('');
    el.innerHTML = `<div style="font-size:12px;font-weight:700;margin-bottom:6px;color:${lastReport.count ? 'var(--qa-err)' : 'var(--qa-ok)'}">Найдено: ${lastReport.count} проблем</div>` +
      `<div style="display:flex;flex-direction:column;gap:4px;max-height:140px;overflow-y:auto">${itemsHtml || '<div style="font-size:11.5px;color:var(--qa-text-3)">Проблем не обнаружено.</div>'}</div>`;
  }

  function ensurePanel() {
    let p = document.getElementById('qa-xray-panel');
    if (p) return p;
    p = document.createElement('div');
    p.id = 'qa-xray-panel';
    p.className = 'qa-xray-panel';
    p.innerHTML = `
      <div class="qa-xray-head">
        <span><i class="ph ph-scan" style="color:var(--qa-accent)"></i> X-Ray &amp; Viewport</span>
        <button type="button" class="qa-hud-icon-btn" id="qa-xray-close" aria-label="Закрыть"><i class="ph ph-x"></i></button>
      </div>
      <div style="display:flex;gap:6px">
        <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-xray-scan-btn" style="flex:1"><i class="ph ph-crosshair"></i><span>Сканировать DOM</span></button>
        <button type="button" class="qa-ui-btn" id="qa-xray-bug-btn" title="Завести баг с отчётом X-Ray"><i class="ph ph-bug"></i></button>
      </div>
      <div id="qa-xray-summary"></div>
      <div style="border-top:1px solid var(--qa-border);padding-top:8px">
        <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;color:var(--qa-text-3);margin-bottom:6px">Viewport Switcher</div>
        <div class="qa-xray-presets">
          <button type="button" class="qa-ui-btn" data-qa-vp="390x844">Mobile 390×844</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="768x1024">Tablet 768×1024</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="1366x768">Laptop 1366×768</button>
          <button type="button" class="qa-ui-btn" data-qa-vp="full">Full</button>
        </div>
      </div>`;
    document.body.appendChild(p);
    p.querySelector('#qa-xray-close').addEventListener('click', () => {
      p.classList.remove('is-open');
      clearOverlays();
      scanActive = false;
    });
    p.querySelector('#qa-xray-scan-btn').addEventListener('click', () => {
      if (scanActive) {
        clearOverlays();
        scanActive = false;
        p.querySelector('#qa-xray-scan-btn span').textContent = 'Сканировать DOM';
      } else {
        runScan();
        scanActive = true;
        p.querySelector('#qa-xray-scan-btn span').textContent = 'Скрыть рамки';
      }
    });
    p.querySelector('#qa-xray-bug-btn').addEventListener('click', () => {
      const rep = lastReport || runScan();
      if (window.openQaBlackboxModal) {
        window.openQaBlackboxModal({
          title: `Проблемы вёрстки X-Ray (${rep.count}) на ${window.location.pathname}`,
          module: 'UI / Адаптив',
          severity: rep.count > 0 ? 'MEDIUM' : 'LOW',
          description: rep.issues.slice(0, 12).map(i => `- [${i.kind}] ${i.selector}: ${i.message}`).join('\n'),
          xray_report: rep,
        });
      }
    });
    p.querySelectorAll('[data-qa-vp]').forEach(btn => {
      btn.addEventListener('click', () => openViewport(btn.dataset.qaVp));
    });
    renderSummary();
    return p;
  }

  function openViewport(preset) {
    let ov = document.getElementById('qa-vp-overlay');
    if (preset === 'full') {
      if (ov) ov.classList.remove('is-open');
      return;
    }
    const [w, h] = preset.split('x').map(n => parseInt(n, 10));
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'qa-vp-overlay';
      ov.className = 'qa-vp-overlay';
      ov.innerHTML = `
        <div class="qa-vp-bar">
          <span id="qa-vp-label"></span>
          <button type="button" class="qa-ui-btn" data-vp-p="390x844">390×844</button>
          <button type="button" class="qa-ui-btn" data-vp-p="768x1024">768×1024</button>
          <button type="button" class="qa-ui-btn" data-vp-p="1366x768">1366×768</button>
          <button type="button" class="qa-ui-btn qa-ui-btn-primary" id="qa-vp-close">Full / Закрыть</button>
        </div>
        <div class="qa-vp-frame-wrap"><iframe class="qa-vp-frame" id="qa-vp-frame"></iframe></div>`;
      document.body.appendChild(ov);
      ov.querySelector('#qa-vp-close').addEventListener('click', () => ov.classList.remove('is-open'));
      ov.querySelectorAll('[data-vp-p]').forEach(b => b.addEventListener('click', () => openViewport(b.dataset.vpP)));
    }
    const frame = ov.querySelector('#qa-vp-frame');
    frame.style.width = w + 'px';
    frame.style.height = h + 'px';
    if (frame.getAttribute('src') !== window.location.href) {
      frame.setAttribute('src', window.location.href);
    }
    ov.querySelector('#qa-vp-label').textContent = `${w} × ${h} px`;
    ov.classList.add('is-open');
  }

  window.QAXRay = {
    toggle: function () {
      const p = ensurePanel();
      const willOpen = !p.classList.contains('is-open');
      p.classList.toggle('is-open', willOpen);
      if (!willOpen) {
        clearOverlays();
        scanActive = false;
      }
    },
    scan: runScan,
    setViewport: openViewport,
  };
})();
