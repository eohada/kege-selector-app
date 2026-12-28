/**
 * BooSelect — Global Custom HTML Dropdown Component (v3.23.0)
 * Automatically upgrades every <select:not([multiple]):not(.native-select-ignore):not([data-boo-select="off"])>
 * including dynamically created selects (e.g. inside modals/panels).
 * Renders portal menu in document.body with full keyboard nav, search (>10 opts),
 * optgroup support, and Light/Dark theme support. Zero native dialogs.
 */
(function () {
  'use strict';

  if (window.__booSelectInited) return;
  window.__booSelectInited = true;

  const SELECTOR = 'select:not([multiple]):not(.native-select-ignore):not([data-boo-select="off"]):not(.library-select-native):not(.as-select-native):not(.tomselected):not(.sr-only):not(.hidden):not([hidden]):not([aria-hidden="true"])';
  const CUSTOM_OWNER_SELECTOR = '.as-select-wrap, .lesson-video-custom-select, .ts-wrapper, [data-custom-select], [data-grade-select], .tx-custom-select, .no-tomselect';
  const CHEVRON_SVG = '<svg class="boo-select-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>';
  const CHECK_SVG = '<svg class="boo-select-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';

  const registry = new WeakMap();
  let openMenuState = null;

  function closeOpenMenu(restoreFocus) {
    if (!openMenuState) return;
    const { menu, trigger, onDocClick, onScroll, onResize } = openMenuState;
    document.removeEventListener('mousedown', onDocClick, true);
    window.removeEventListener('scroll', onScroll, true);
    window.removeEventListener('resize', onResize);
    trigger.classList.remove('is-open');
    trigger.setAttribute('aria-expanded', 'false');
    menu.remove();
    openMenuState = null;
    if (restoreFocus) trigger.focus({ preventScroll: true });
  }

  function getSelectedLabel(select) {
    const opt = select.options[select.selectedIndex];
    return opt ? (opt.textContent || opt.label || opt.value || '') : '';
  }

  function syncTrigger(select) {
    const meta = registry.get(select);
    if (!meta) return;
    const labelEl = meta.trigger.querySelector('.boo-select-label');
    if (labelEl) labelEl.textContent = getSelectedLabel(select) || 'Выберите...';
    meta.trigger.disabled = Boolean(select.disabled);
    if (select.style.width) meta.wrap.style.width = select.style.width;
    if (select.style.minWidth) meta.wrap.style.minWidth = select.style.minWidth;
  }

  function openMenu(select, trigger) {
    if (select.disabled) return;
    if (openMenuState && openMenuState.select === select) {
      closeOpenMenu(false);
      return;
    }
    closeOpenMenu(false);

    const menu = document.createElement('div');
    menu.className = 'boo-select-menu';
    menu.setAttribute('role', 'listbox');
    if (document.documentElement.classList.contains('dark') || document.documentElement.getAttribute('data-theme') === 'dark') {
      menu.classList.add('dark');
    }

    const totalOpts = select.options.length;
    let searchInput = null;
    if (totalOpts > 10) {
      const sw = document.createElement('div');
      sw.className = 'boo-select-search-wrap';
      searchInput = document.createElement('input');
      searchInput.type = 'search';
      searchInput.className = 'boo-select-search';
      searchInput.placeholder = 'Поиск...';
      sw.appendChild(searchInput);
      menu.appendChild(sw);
    }

    const listEl = document.createElement('div');
    listEl.className = 'boo-select-options';
    menu.appendChild(listEl);

    let activeIndex = -1;
    let optionButtons = [];

    function renderOptions(filterText) {
      const q = String(filterText || '').trim().toLowerCase();
      listEl.innerHTML = '';
      optionButtons = [];
      let shown = 0;

      const appendOption = (opt) => {
        const text = (opt.textContent || opt.label || opt.value || '').trim();
        if (q && !text.toLowerCase().includes(q) && !String(opt.value || '').toLowerCase().includes(q)) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'boo-select-option';
        btn.setAttribute('role', 'option');
        btn.disabled = Boolean(opt.disabled);
        const isSel = opt.value === select.value && select.selectedIndex === opt.index;
        if (isSel) {
          btn.classList.add('is-selected');
          btn.setAttribute('aria-selected', 'true');
        }
        const span = document.createElement('span');
        span.textContent = text;
        span.style.overflow = 'hidden';
        span.style.textOverflow = 'ellipsis';
        span.style.whiteSpace = 'nowrap';
        btn.appendChild(span);
        if (isSel) {
          const chkWrap = document.createElement('span');
          chkWrap.innerHTML = CHECK_SVG;
          chkWrap.style.display = 'inline-flex';
          btn.appendChild(chkWrap);
        }
        btn.addEventListener('click', () => {
          if (opt.disabled) return;
          select.value = opt.value;
          select.dispatchEvent(new Event('input', { bubbles: true }));
          select.dispatchEvent(new Event('change', { bubbles: true }));
          syncTrigger(select);
          closeOpenMenu(true);
        });
        listEl.appendChild(btn);
        optionButtons.push(btn);
        shown += 1;
      };

      Array.from(select.children).forEach((child) => {
        if (child.tagName === 'OPTGROUP') {
          const groupOpts = Array.from(child.children).filter((o) => o.tagName === 'OPTION');
          const matches = groupOpts.filter((o) => !q || (o.textContent || '').toLowerCase().includes(q));
          if (matches.length) {
            const gl = document.createElement('div');
            gl.className = 'boo-select-optgroup';
            gl.textContent = child.label || '';
            listEl.appendChild(gl);
            matches.forEach(appendOption);
          }
        } else if (child.tagName === 'OPTION') {
          appendOption(child);
        }
      });

      if (!shown) {
        const empty = document.createElement('div');
        empty.className = 'boo-select-empty';
        empty.textContent = 'Ничего не найдено';
        listEl.appendChild(empty);
      }

      activeIndex = optionButtons.findIndex((b) => b.classList.contains('is-selected'));
      if (activeIndex >= 0) optionButtons[activeIndex].classList.add('is-active');
    }

    renderOptions('');
    document.body.appendChild(menu);

    function positionMenu() {
      const rect = trigger.getBoundingClientRect();
      menu.style.minWidth = `${Math.max(150, Math.round(rect.width))}px`;
      const menuRect = menu.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom - 10;
      const spaceAbove = rect.top - 10;
      let top = rect.bottom + 5;
      if (spaceBelow < Math.min(menuRect.height, 200) && spaceAbove > spaceBelow) {
        top = Math.max(8, rect.top - Math.min(menuRect.height, 280) - 5);
      }
      let left = rect.left;
      if (left + menuRect.width > window.innerWidth - 8) {
        left = Math.max(8, window.innerWidth - menuRect.width - 8);
      }
      menu.style.top = `${Math.round(top)}px`;
      menu.style.left = `${Math.round(left)}px`;
    }
    positionMenu();

    trigger.classList.add('is-open');
    trigger.setAttribute('aria-expanded', 'true');

    if (searchInput) {
      searchInput.addEventListener('input', () => {
        renderOptions(searchInput.value);
        positionMenu();
      });
      window.setTimeout(() => searchInput.focus({ preventScroll: true }), 10);
    }

    function moveActive(delta) {
      if (!optionButtons.length) return;
      if (activeIndex >= 0 && optionButtons[activeIndex]) {
        optionButtons[activeIndex].classList.remove('is-active');
      }
      let next = activeIndex + delta;
      for (let i = 0; i < optionButtons.length; i += 1) {
        if (next < 0) next = optionButtons.length - 1;
        if (next >= optionButtons.length) next = 0;
        if (!optionButtons[next].disabled) break;
        next += delta;
      }
      activeIndex = next;
      const target = optionButtons[activeIndex];
      if (target) {
        target.classList.add('is-active');
        target.scrollIntoView({ block: 'nearest' });
      }
    }

    menu.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeOpenMenu(true); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); moveActive(1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); moveActive(-1); }
      else if (e.key === 'Enter' && e.target !== searchInput) {
        e.preventDefault();
        if (activeIndex >= 0 && optionButtons[activeIndex]) optionButtons[activeIndex].click();
      } else if (e.key === 'Enter' && e.target === searchInput) {
        e.preventDefault();
        if (activeIndex >= 0 && optionButtons[activeIndex]) optionButtons[activeIndex].click();
      }
    });

    const onDocClick = (e) => {
      if (menu.contains(e.target) || trigger.contains(e.target)) return;
      closeOpenMenu(false);
    };
    const onScroll = (e) => {
      if (menu.contains(e.target)) return;
      closeOpenMenu(false);
    };
    const onResize = () => closeOpenMenu(false);

    document.addEventListener('mousedown', onDocClick, true);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);

    openMenuState = { select, trigger, menu, onDocClick, onScroll, onResize };
  }

  function shouldSkipSelect(select) {
    if (!select || select.tagName !== 'SELECT') return true;
    if (select.multiple || (select.size && select.size > 1)) return true;
    if (select.dataset.booSelect === 'off') return true;
    if (select.dataset.booSelectInit === '1') return true;
    if (select.dataset.customMenuReady === 'true') return true;
    if (select.tomselect) return true;
    if (
      select.classList.contains('native-select-ignore') ||
      select.classList.contains('library-select-native') ||
      select.classList.contains('as-select-native') ||
      select.classList.contains('assignment-list-select') ||
      select.classList.contains('tomselected') ||
      select.classList.contains('sr-only') ||
      select.classList.contains('hidden') ||
      select.classList.contains('no-tomselect')
    ) {
      return true;
    }
    if (select.hasAttribute('hidden') || select.getAttribute('aria-hidden') === 'true') {
      return true;
    }
    if (select.closest && select.closest(CUSTOM_OWNER_SELECTOR)) {
      return true;
    }
    return false;
  }

  function upgradeSelect(select) {
    if (!select || select.tagName !== 'SELECT') return;
    if (registry.has(select)) {
      syncTrigger(select);
      return;
    }
    if (shouldSkipSelect(select)) return;
    if (select.parentElement && select.parentElement.classList.contains('boo-select-wrap')) {
      return;
    }

    const wrap = document.createElement('span');
    wrap.className = 'boo-select-wrap';
    if (select.style.width) wrap.style.width = select.style.width;
    if (select.style.minWidth) wrap.style.minWidth = select.style.minWidth;

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'boo-select-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    if (select.getAttribute('aria-label')) trigger.setAttribute('aria-label', select.getAttribute('aria-label'));
    trigger.innerHTML = `<span class="boo-select-label"></span>${CHEVRON_SVG}`;

    select.dataset.booSelectInit = '1';
    select.classList.add('boo-select-native-hidden');
    select.setAttribute('tabindex', '-1');
    select.setAttribute('aria-hidden', 'true');
    select.parentNode?.insertBefore(wrap, select);
    wrap.appendChild(select);
    wrap.appendChild(trigger);

    registry.set(select, { wrap, trigger });
    syncTrigger(select);

    trigger.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      openMenu(select, trigger);
    });
    trigger.addEventListener('keydown', (e) => {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
        e.preventDefault();
        openMenu(select, trigger);
      } else if (e.key === 'Escape') {
        closeOpenMenu(false);
      }
    });

    select.addEventListener('change', () => syncTrigger(select));
    const optObs = new MutationObserver(() => syncTrigger(select));
    optObs.observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'selected', 'label'] });
  }

  function scanRoot(root) {
    if (!root || !root.querySelectorAll) return;
    if (root.matches && root.matches(SELECTOR)) upgradeSelect(root);
    root.querySelectorAll(SELECTOR).forEach(upgradeSelect);
  }

  function init() {
    scanRoot(document);
    const mo = new MutationObserver((mutations) => {
      for (const m of mutations) {
        m.addedNodes.forEach((node) => {
          if (node.nodeType === 1) scanRoot(node);
        });
      }
    });
    mo.observe(document.documentElement, { childList: true, subtree: true });
  }

  window.BooSelect = {
    upgrade: upgradeSelect,
    scan: scanRoot,
    sync: syncTrigger,
    closeAll: () => closeOpenMenu(false),
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
