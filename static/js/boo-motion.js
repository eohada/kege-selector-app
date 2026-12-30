/* BooStudy Motion v3.41.0 — лёгкий слой плавности переходов и защиты форм от двойной отправки.
 * Строго безопасен для основной светлой темы и тёмной админки.
 * Автоматически отключается внутри живой комнаты урока / доски (NO-TOUCH). */
(function (window, document) {
  'use strict';
  if (window.__booMotionInit) return;
  window.__booMotionInit = true;

  function isLessonRoom() {
    if (document.body && document.body.classList.contains('bs-lesson-room')) return true;
    if (/^\/lesson\/\d+/.test(window.location.pathname || '')) return true;
    if (document.querySelector('#lesson-livekit-root, .lesson-room-shell, [data-lesson-room]')) return true;
    return false;
  }

  if (isLessonRoom()) {
    window.BooMotion = { active: false, reason: 'lesson-room', startProgress() {}, doneProgress() {} };
    return;
  }

  const prefersReduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  /* ── 1. Верхний тонкий индикатор прогресса навигации (#boo-nav-progress, 2.5px) ── */
  let barEl = null;
  let trickleTimer = null;
  let hideTimer = null;
  let progressVal = 0;

  function ensureBar() {
    if (barEl && barEl.isConnected) return barEl;
    barEl = document.getElementById('boo-nav-progress');
    if (!barEl) {
      barEl = document.createElement('div');
      barEl.id = 'boo-nav-progress';
      barEl.className = 'boo-nav-progress';
      barEl.setAttribute('role', 'progressbar');
      barEl.setAttribute('aria-hidden', 'true');
      barEl.setAttribute('aria-valuemin', '0');
      barEl.setAttribute('aria-valuemax', '100');
      (document.body || document.documentElement).appendChild(barEl);
    }
    return barEl;
  }

  function renderProgress(pct, instant) {
    const el = ensureBar();
    progressVal = Math.max(0, Math.min(100, pct));
    if (instant) el.classList.add('is-instant');
    else el.classList.remove('is-instant');
    el.style.width = progressVal + '%';
    el.setAttribute('aria-valuenow', String(Math.round(progressVal)));
  }

  function clearTimers() {
    if (trickleTimer) { clearInterval(trickleTimer); trickleTimer = null; }
    if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
  }

  function startProgress() {
    clearTimers();
    const el = ensureBar();
    el.classList.remove('is-done');
    el.classList.add('is-active');
    renderProgress(14, true);
    requestAnimationFrame(() => {
      el.classList.remove('is-instant');
      renderProgress(36, false);
    });
    if (!prefersReduced) {
      trickleTimer = setInterval(() => {
        if (progressVal >= 85) {
          clearInterval(trickleTimer);
          trickleTimer = null;
          return;
        }
        const step = progressVal < 55 ? 9 : progressVal < 72 ? 4 : 1.8;
        renderProgress(Math.min(85, progressVal + step), false);
      }, 240);
    } else {
      renderProgress(85, true);
    }
    // Safety auto-hide if navigation was cancelled (e.g., file download or SPA)
    hideTimer = setTimeout(() => doneProgress(), 8000);
  }

  function doneProgress(instantReset) {
    clearTimers();
    if (!barEl) return;
    if (instantReset) {
      barEl.classList.remove('is-active', 'is-done');
      renderProgress(0, true);
      return;
    }
    renderProgress(100, false);
    barEl.classList.add('is-done');
    hideTimer = setTimeout(() => {
      if (!barEl) return;
      barEl.classList.remove('is-active', 'is-done');
      renderProgress(0, true);
    }, 260);
  }

  function isNavigableAnchor(anchor, event) {
    if (!anchor || !anchor.getAttribute) return false;
    if (event.defaultPrevented || event.button !== 0) return false;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
    if (anchor.hasAttribute('download') || anchor.hasAttribute('data-no-progress')) return false;
    const target = (anchor.getAttribute('target') || '').toLowerCase();
    if (target && target !== '_self') return false;
    const rawHref = (anchor.getAttribute('href') || '').trim();
    if (!rawHref || rawHref.startsWith('#')) return false;
    if (/^(javascript:|mailto:|tel:|blob:|data:)/i.test(rawHref)) return false;
    let parsed;
    try {
      parsed = new URL(anchor.href, window.location.href);
    } catch (_) {
      return false;
    }
    if (parsed.origin !== window.location.origin) return false;
    // Skip pure same-page hash changes
    if (
      parsed.pathname === window.location.pathname &&
      parsed.search === window.location.search &&
      parsed.hash !== ''
    ) {
      return false;
    }
    // Skip same exact URL clicks
    if (
      parsed.pathname === window.location.pathname &&
      parsed.search === window.location.search &&
      parsed.hash === window.location.hash
    ) {
      return false;
    }
    return true;
  }

  document.addEventListener('click', (event) => {
    const anchor = event.target && event.target.closest ? event.target.closest('a[href]') : null;
    if (!anchor) return;
    // Defer one microtask-ish check via setTimeout(0) so inline/bubbled handlers calling preventDefault win
    if (!isNavigableAnchor(anchor, event)) return;
    setTimeout(() => {
      if (!event.defaultPrevented) startProgress();
    }, 0);
  }, false);

  /* ── 2. Автозащита стандартных POST-форм от двойной отправки ── */
  const guardedButtons = new WeakMap();

  function releaseGuard(btn) {
    if (!btn) return;
    const state = guardedButtons.get(btn);
    if (state && state.timer) clearTimeout(state.timer);
    guardedButtons.delete(btn);
    btn.classList.remove('boo-btn-busy');
    if (btn.dataset.booPrevDisabled !== '1') {
      btn.disabled = false;
    }
    delete btn.dataset.booPrevDisabled;
    delete btn.dataset.booGuardActive;
  }

  function releaseAllGuards() {
    document.querySelectorAll('[data-boo-guard-active="1"]').forEach(releaseGuard);
  }

  function shouldGuardForm(form) {
    if (!form || form.tagName !== 'FORM') return false;
    if (form.hasAttribute('data-no-submit-guard')) return false;
    const target = (form.getAttribute('target') || '').toLowerCase();
    if (target && target !== '_self') return false;
    const method = (form.getAttribute('method') || 'get').toLowerCase();
    const explicit = form.hasAttribute('data-boo-submit-guard');
    return explicit || method === 'post';
  }

  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!shouldGuardForm(form)) return;
    if (event.defaultPrevented) return;
    if (typeof form.checkValidity === 'function' && !form.checkValidity()) return;

    const submitter = event.submitter
      || form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');

    if (submitter && submitter.dataset.booGuardActive === '1') {
      event.preventDefault();
      return;
    }

    if (submitter) {
      submitter.dataset.booGuardActive = '1';
      submitter.dataset.booPrevDisabled = submitter.disabled ? '1' : '0';
      // Disable on next tick so browser still serializes button name/value into form data
      setTimeout(() => {
        if (submitter.dataset.booGuardActive === '1') {
          submitter.classList.add('boo-btn-busy');
          submitter.disabled = true;
        }
      }, 0);
      const timer = setTimeout(() => releaseGuard(submitter), 8000);
      guardedButtons.set(submitter, { timer });
    }

    if (!form.hasAttribute('data-no-progress')) {
      startProgress();
    }
  }, false);

  /* ── 3. Корректный сброс при bfcache / переходе Назад / выгрузке ── */
  window.addEventListener('pageshow', (event) => {
    releaseAllGuards();
    if (event && event.persisted) {
      doneProgress(true);
    } else if (barEl && barEl.classList.contains('is-active')) {
      doneProgress(false);
    }
  });

  window.addEventListener('beforeunload', () => {
    if (barEl && barEl.classList.contains('is-active')) {
      renderProgress(92, false);
    }
  });

  /* ── 4. Мягкий вход контента (без transform, чтобы не ломать position:fixed) ── */
  if (!prefersReduced) {
    document.documentElement.classList.add('boo-motion-ready');
  }

  window.BooMotion = {
    active: true,
    startProgress,
    doneProgress,
    releaseAllGuards,
  };
})(window, document);
