(function () {
  if (window.__bsTaskLightboxInit) return;
  window.__bsTaskLightboxInit = true;

  var overlay = null;
  var imgEl = null;

  function ensureOverlay() {
    if (overlay) return overlay;
    overlay = document.createElement('div');
    overlay.className = 'bs-task-lightbox';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.hidden = true;

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'bs-task-lightbox-close';
    closeBtn.setAttribute('aria-label', 'Закрыть изображение');
    closeBtn.innerHTML = '&times;';

    imgEl = document.createElement('img');
    imgEl.alt = 'Увеличенное изображение задания';

    overlay.appendChild(closeBtn);
    overlay.appendChild(imgEl);
    document.body.appendChild(overlay);

    overlay.addEventListener('click', function (e) {
      if (e.target === overlay || e.target === closeBtn) {
        close();
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && overlay && !overlay.hidden) {
        close();
      }
    });
    return overlay;
  }

  function close() {
    if (!overlay) return;
    overlay.hidden = true;
    if (imgEl) imgEl.removeAttribute('src');
  }

  document.addEventListener('click', function (e) {
    var target = e.target;
    if (!target || target.tagName !== 'IMG') return;
    if (!target.closest('.task-content-prose')) return;
    var src = target.currentSrc || target.getAttribute('src');
    if (!src) return;
    e.preventDefault();
    var el = ensureOverlay();
    imgEl.src = src;
    imgEl.alt = target.alt || 'Увеличенное изображение задания';
    el.hidden = false;
  });
})();
