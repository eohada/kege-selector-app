/* BooStudy Adaptive Workspace. Loads after canvas-overlay.js. */
(() => {
  'use strict';

  const STORAGE_KEY = 'boo_canvas_adaptive_workspace_v1';
  const TOOL_FAMILIES = [
    { id: 'selection', label: 'Выделение', icon: 'ph-cursor', tools: [
      { id: 'select', label: 'Обычное выделение', icon: 'ph-cursor', shortcut: 'V' },
      { id: 'lasso', label: 'Лассо', icon: 'ph-selection-all' },
      { id: 'pan', label: 'Рука', icon: 'ph-hand', shortcut: 'H' },
    ] },
    { id: 'drawing', label: 'Рисование', icon: 'ph-pencil-simple-line', tools: [
      { id: 'pen', label: 'Перо', icon: 'ph-pen', shortcut: 'P' },
      { id: 'pencil', label: 'Карандаш', icon: 'ph-pencil' },
      { id: 'brush', label: 'Кисть', icon: 'ph-paint-brush' },
      { id: 'highlighter', label: 'Маркер', icon: 'ph-highlighter-circle', shortcut: 'M' },
      { id: 'airbrush', label: 'Аэрограф', icon: 'ph-spray-bottle' },
    ] },
    { id: 'eraser', label: 'Ластик', icon: 'ph-eraser', tools: [
      { id: 'eraser_stroke', label: 'Точечный ластик', icon: 'ph-eraser', shortcut: 'E' },
      { id: 'eraser_object', label: 'Объектный ластик', icon: 'ph-trash' },
    ] },
    { id: 'shapes', label: 'Фигуры', icon: 'ph-shapes', tools: [
      { id: 'shape', label: 'Последняя фигура', icon: 'ph-shapes' },
      { id: 'rectangle', label: 'Прямоугольник', icon: 'ph-rectangle', shortcut: 'R' },
      { id: 'circle', label: 'Эллипс', icon: 'ph-circle', shortcut: 'O' },
      { id: 'line', label: 'Линия', icon: 'ph-line-segment', shortcut: 'L' },
      { id: 'arrow', label: 'Стрелка', icon: 'ph-arrow-up-right' },
      { id: 'triangle', label: 'Треугольник', icon: 'ph-triangle' },
      { id: 'connector', label: 'Соединитель', icon: 'ph-arrow-right' },
    ] },
    { id: 'text', label: 'Текст', icon: 'ph-text-t', tools: [
      { id: 'text', label: 'Текстовый блок', icon: 'ph-text-t', shortcut: 'T' },
      { id: 'note', label: 'Заметка', icon: 'ph-note' },
    ] },
    { id: 'images', label: 'Изображения', icon: 'ph-image', tools: [
      { id: 'insert-image', label: 'Добавить изображение', icon: 'ph-image', action: 'insert-image' },
    ] },
    { id: 'math', label: 'Математика', icon: 'ph-function', tools: [
      { id: 'math', label: 'Формула', icon: 'ph-function' },
      { id: 'ruler', label: 'Линейка', icon: 'ph-ruler' },
      { id: 'protractor', label: 'Транспортир', icon: 'ph-triangle' },
    ] },
    { id: 'organization', label: 'Организация', icon: 'ph-squares-four', tools: [
      { id: 'insert-frame', label: 'Создать фрейм', icon: 'ph-frame-corners', action: 'insert-frame' },
      { id: 'frame-navigator', label: 'Перейти к фрейму', icon: 'ph-list-bullets', action: 'frame-navigator' },
      { id: 'snap-grid', label: 'Привязка к сетке', icon: 'ph-grid-four', action: 'snap-grid' },
      { id: 'snap-objects', label: 'Привязка к объектам', icon: 'ph-magnet-straight', action: 'snap-objects' },
    ] },
    { id: 'attention', label: 'Внимание', icon: 'ph-crosshair', tools: [
      { id: 'laser', label: 'Лазерная указка', icon: 'ph-lightning' },
      { id: 'spotlight', label: 'Фокус курсора', icon: 'ph-crosshair', action: 'spotlight' },
    ] },
    { id: 'additional', label: 'Дополнительно', icon: 'ph-dots-three-outline', tools: [
      { id: 'fit-page', label: 'Показать всю страницу', icon: 'ph-arrows-in', action: 'fit-page' },
      { id: 'focus-canvas', label: 'Фокус-холст', icon: 'ph-arrows-out', action: 'focus-canvas' },
      { id: 'workspace-settings', label: 'Настроить панель', icon: 'ph-sliders-horizontal', action: 'workspace-settings' },
    ] },
  ];
  const TOOL_CATALOG = TOOL_FAMILIES.flatMap((family) => family.tools.map((tool) => ({ ...tool, familyId: family.id })));
  const FAMILY_IDS = TOOL_FAMILIES.map((family) => family.id);
  const PROFILES = {
    teaching: { label: 'Универсальный', families: FAMILY_IDS },
    presentation: { label: 'Показ', families: ['selection', 'drawing', 'eraser', 'shapes', 'text', 'images', 'attention', 'additional'] },
    math: { label: 'Математика', families: ['selection', 'drawing', 'eraser', 'shapes', 'text', 'math', 'organization', 'attention', 'additional'] },
  };
  const COLORS = ['#11143d', '#5b35f5', '#e34b65', '#178a6e', '#e6a51a', '#1685bd'];
  const MAX_PAGES = 80;

  let api = null;
  let root = null;
  let layer = null;
  let prefs = readPrefs();
  let activeProfile = prefs.profile;
  let selectedIds = [];
  let listeners = [];
  let resizeObserver = null;
  let mapDrag = false;
  let mapBounds = null;
  let lastSnapshot = '';
  let radialTrigger = null;
  let selectionMutationBlocked = false;
  let openFamilyId = null;
  let lastPointer = null;
  let radialPointerMoved = false;
  let radialPointerIndex = -1;
  let radialPointerGestureHandled = false;

  function readPrefs() {
    const defaults = {
      theme: 'light', profile: 'teaching', compact: false,
      gallery: true, minimap: true, inspectorCollapsed: false,
      radialTools: ['select', 'pen', 'highlighter', 'shape', 'text', 'note', 'math', 'pan'],
      familyLayouts: {}, lastTools: {},
    };
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
      const merged = {
        ...defaults,
        ...saved,
        theme: saved.theme === 'dark' ? 'dark' : 'light',
        profile: Object.hasOwn(PROFILES, saved.profile) ? saved.profile : defaults.profile,
        radialTools: Array.isArray(saved.radialTools)
          ? saved.radialTools.filter((id) => TOOL_CATALOG.some((tool) => tool.id === id)).slice(0, 8)
          : defaults.radialTools,
        familyLayouts: saved.familyLayouts && typeof saved.familyLayouts === 'object' ? saved.familyLayouts : {},
        lastTools: saved.lastTools && typeof saved.lastTools === 'object' ? saved.lastTools : {},
      };
      Object.entries(PROFILES).forEach(([profileId, profile]) => {
        const layout = merged.familyLayouts[profileId] || {};
        const allowed = profile.families;
        const savedOrder = Array.isArray(layout.order) ? layout.order.filter((id) => allowed.includes(id)) : [];
        const hidden = Array.isArray(layout.hidden) ? layout.hidden.filter((id) => allowed.includes(id)) : [];
        merged.familyLayouts[profileId] = { order: [...new Set([...savedOrder, ...allowed])], hidden: [...new Set(hidden)] };
      });
      Object.entries(merged.lastTools).forEach(([familyId, toolId]) => {
        const family = TOOL_FAMILIES.find((item) => item.id === familyId);
        if (!family?.tools.some((tool) => tool.id === toolId)) delete merged.lastTools[familyId];
      });
      return merged;
    } catch (_) {
      return defaults;
    }
  }

  function savePrefs() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs)); } catch (_) { /* Private browsing may disable storage. */ }
  }

  function on(target, eventName, handler, options) {
    target.addEventListener(eventName, handler, options);
    listeners.push(() => target.removeEventListener(eventName, handler, options));
  }

  function icon(name) { return `<i class="ph-bold ${name}" aria-hidden="true"></i>`; }
  function button(className, label, content, extra = '') {
    return `<button type="button" class="${className}" aria-label="${label}" title="${label}" ${extra}>${content}</button>`;
  }

  function mount() {
    if (window.BooAdaptiveWorkspace?.destroy) window.BooAdaptiveWorkspace.destroy();
    api = window.BooCanvasOverlay;
    root = document.getElementById('board-workspace-shell');
    const canvas = document.getElementById('whiteboard-canvas');
    if (!api || !root || !canvas) return false;

    layer = document.createElement('div');
    layer.className = 'bca-layer';
    layer.dataset.theme = prefs.theme;
    layer.dataset.compact = String(Boolean(prefs.compact));
    layer.innerHTML = `
      <div class="bca-top-controls" role="toolbar" aria-label="Рабочее пространство">
        <button type="button" class="bca-control" data-action="profile" aria-label="Профиль инструментов" aria-haspopup="listbox" aria-expanded="false">
          ${icon('ph-squares-four')}<span data-profile-label>Урок</span>${icon('ph-caret-down')}
        </button>
        ${button('bca-icon-control', 'Быстрые инструменты (Ctrl+Shift+K)', icon('ph-circles-three-plus'), 'data-action="radial" aria-haspopup="dialog" aria-expanded="false"')}
        ${button('bca-icon-control', 'Настроить рабочее пространство', icon('ph-sliders-horizontal'), 'data-action="settings" aria-haspopup="dialog" aria-expanded="false"')}
        ${button('bca-icon-control', 'Сменить тему', icon(prefs.theme === 'dark' ? 'ph-sun' : 'ph-moon'), 'data-action="theme"')}
        ${button('bca-icon-control', 'Развернуть или свернуть свойства', icon('ph-sidebar-simple'), 'data-action="inspector" aria-pressed="false"')}
        ${button('bca-icon-control bca-focus-trigger', 'Режим «Фокус-холст» (Ctrl+Shift+F)', icon('ph-arrows-out'), 'data-action="focus" aria-pressed="false"')}
      </div>
      <nav class="bca-family-rail" data-region="families" role="toolbar" aria-label="Семейства инструментов"></nav>
      <div class="bca-family-menu" data-region="family-menu" role="group" aria-label="Инструменты семейства" hidden></div>
      <div class="bca-gallery" role="tablist" aria-label="Страницы доски" data-region="gallery"></div>
      <section class="bca-floating" data-region="floating" aria-label="Действия с выбранным объектом" hidden>
        <div class="bca-floating-summary"><span class="bca-object-mark">${icon('ph-cursor-text')}</span><span><strong data-selected-title>Объект</strong><small data-selected-meta></small></span></div>
        <div class="bca-floating-actions">
          ${button('bca-icon-control', 'Отменить действие', icon('ph-arrow-counter-clockwise'), 'data-action="undo"')}
          ${button('bca-icon-control', 'Повторить действие', icon('ph-arrow-clockwise'), 'data-action="redo"')}
          ${button('bca-icon-control', 'Показать свойства', icon('ph-sliders-horizontal'), 'data-action="inspector"')}
          ${button('bca-icon-control is-danger', 'Удалить выбранное', icon('ph-trash'), 'data-action="delete"')}
        </div>
      </section>
      <section class="bca-properties" data-region="properties" aria-label="Свойства выбранных объектов" hidden>
        <div class="bca-properties-heading"><strong data-property-heading>Свойства объекта</strong><span data-property-status aria-live="polite"></span></div>
        <div class="bca-property-row">
          <div class="bca-swatches" data-property-control="color" role="group" aria-label="Цвет объекта"></div>
          <label class="bca-range" data-property-control="width"><span>Толщина</span><input data-property="width" type="range" min="1" max="48" step="1" value="3" aria-label="Толщина линии"><output data-width-value>3</output></label>
          <label class="bca-opacity" data-property-control="opacity"><span>Непрозрачность</span><input data-property="opacity" type="range" min="0.1" max="1" step="0.05" value="1" aria-label="Непрозрачность объекта"><output data-opacity-value>100%</output></label>
          <label class="bca-fill-field" data-property-control="fillColor"><span>Заливка</span><input data-property="fillColor" type="color" value="#5b35f5" aria-label="Цвет заливки"></label>
        </div>
      </section>
      <input data-region="image-input" type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml" aria-label="Выбрать изображение для холста" hidden>
      <section class="bca-minimap" data-region="minimap" aria-label="Миникарта и обзор доски">
        <header><span>Обзор холста</span><span data-map-zoom>100%</span></header>
        <canvas data-map-canvas aria-label="Миникарта страницы; щёлкните для перемещения камеры" tabindex="0"></canvas>
        <footer>${button('bca-mini-action', 'Уменьшить масштаб', '−', 'data-action="zoom-out"')}${button('bca-mini-action', 'Центрировать страницу', icon('ph-arrows-in'), 'data-action="fit"')}${button('bca-mini-action', 'Увеличить масштаб', '+', 'data-action="zoom-in"')}</footer>
      </section>
      <button class="bca-focus-exit" data-action="focus" type="button" hidden>${icon('ph-arrows-in')}<span>Выйти из фокуса</span></button>
      <div class="bca-popover" data-region="profile-menu" role="listbox" aria-label="Профили инструментов" hidden></div>
      <div class="bca-popover bca-settings" data-region="settings" role="dialog" aria-label="Настройка рабочего пространства" hidden></div>
      <div class="bca-radial" data-region="radial" role="dialog" aria-label="Быстрые инструменты" aria-modal="true" hidden><button type="button" class="bca-radial-close" data-action="close-popovers" aria-label="Закрыть">${icon('ph-x')}</button><div class="bca-radial-items"></div></div>
      <div class="bca-live-region" role="status" aria-live="polite"></div>`;
    root.appendChild(layer);
    renderSwatches();
    bindEvents();
    renderAll();
    applyPrefs();
    resizeObserver = new ResizeObserver(() => { drawMinimap(); if (openFamilyId) positionFamilyMenu(); });
    resizeObserver.observe(document.getElementById('whiteboard-canvas-viewport') || root);
    window.BooAdaptiveWorkspace = { refresh: renderAll, destroy, openRadial, setTheme, toggleFocus };
    return true;
  }

  function bindEvents() {
    on(layer, 'click', handleClick);
    on(layer, 'input', handleInput);
    on(layer, 'change', handleChange);
    on(layer, 'keydown', handleLayerKeydown);
    on(layer, 'pointermove', handleRadialPointerMove);
    on(layer, 'pointerup', handleRadialPointerUp);
    on(window, 'keydown', handleGlobalKeydown, true);
    on(window, 'pointermove', rememberPointerPosition, { passive: true });
    on(window, 'boo-canvas:selection-change', () => renderSelection());
    on(window, 'boo-canvas:document-change', () => { refreshCurrentPageThumbnail(); renderSelection(); drawMinimap(); });
    on(window, 'boo-canvas:page-change', () => { renderGallery(); renderSelection(); drawMinimap(); });
    on(window, 'boo-canvas:camera-change', drawMinimap);
    on(window, 'boo-canvas:tool-change', handleToolChange);
    on(window, 'boostudy:page-changed', () => { renderGallery(); renderSelection(); drawMinimap(); });
    on(window, 'resize', drawMinimap, { passive: true });
    const map = layer.querySelector('[data-map-canvas]');
    on(map, 'pointerdown', (event) => { mapDrag = true; map.setPointerCapture?.(event.pointerId); moveCameraFromMap(event); });
    on(map, 'pointermove', (event) => { if (mapDrag) moveCameraFromMap(event); });
    on(map, 'pointerup', () => { mapDrag = false; });
    on(map, 'pointercancel', () => { mapDrag = false; });
    on(map, 'keydown', handleMapKeydown);
    on(document, 'pointerdown', handleOutsidePointer, true);
    on(layer.querySelector('[data-region="image-input"]'), 'change', insertSelectedImage);
  }

  function handleClick(event) {
    if (radialPointerGestureHandled) { radialPointerGestureHandled = false; return; }
    if (event.target.matches?.('[data-region="radial"]')) { closePopovers(); return; }
    const familyId = event.target.closest('[data-family-activate]')?.dataset.familyActivate;
    if (familyId) { activateFamily(familyId); return; }
    const expandFamilyId = event.target.closest('[data-family-expand]')?.dataset.familyExpand;
    if (expandFamilyId) { toggleFamilyMenu(expandFamilyId); return; }
    const familyMove = event.target.closest('[data-family-move]');
    if (familyMove) { moveFamily(familyMove.dataset.familyMove, Number(familyMove.dataset.direction)); return; }
    const action = event.target.closest('[data-action]')?.dataset.action;
    if (action) {
      event.preventDefault();
      switch (action) {
        case 'profile': togglePopover('profile-menu'); break;
        case 'radial': openRadial(event); break;
        case 'settings': togglePopover('settings'); break;
        case 'theme': setTheme(prefs.theme === 'dark' ? 'light' : 'dark'); break;
        case 'inspector': toggleInspector(); break;
        case 'focus': toggleFocus(); break;
        case 'undo': api.undo?.(); break;
        case 'redo': api.redo?.(); break;
        case 'delete': api.deleteSelected?.(); break;
        case 'zoom-in': api.zoomIn?.(); break;
        case 'zoom-out': api.zoomOut?.(); break;
        case 'fit': fitPage(); break;
        case 'close-popovers': closePopovers(); break;
      }
      return;
    }
    const profile = event.target.closest('[data-profile]')?.dataset.profile;
    if (profile) { setProfile(profile); return; }
    const toolId = event.target.closest('[data-tool]')?.dataset.tool;
    if (toolId) { activateTool(toolId); return; }
    const pageId = event.target.closest('[data-page-id]')?.dataset.pageId;
    if (pageId) { api.switchPage?.(pageId); return; }
    const color = event.target.closest('[data-color]')?.dataset.color;
    if (color) updateSelection({ color }, 'color');
  }

  function handleInput(event) {
    const property = event.target.dataset.property;
    if (property === 'width') {
      layer.querySelector('[data-width-value]').value = event.target.value;
      layer.querySelector('[data-width-value]').textContent = event.target.value;
    } else if (property === 'opacity') {
      const percent = `${Math.round(Number(event.target.value) * 100)}%`;
      layer.querySelector('[data-opacity-value]').value = percent;
      layer.querySelector('[data-opacity-value]').textContent = percent;
    }
  }

  function handleChange(event) {
    const property = event.target.dataset.property;
    if (property === 'width') { updateSelection({ width: Number(event.target.value) }, 'width'); return; }
    if (property === 'opacity') { updateSelection({ opacity: Number(event.target.value) }, 'opacity'); return; }
    if (property === 'fillColor') { updateSelection({ fillColor: event.target.value }, 'fillColor'); return; }
    const field = event.target.dataset.preference;
    if (!field) return;
    if (field === 'familyVisibility') {
      setFamilyVisibility(event.target.dataset.familyId, event.target.checked);
      return;
    }
    if (field === 'radialTools') {
      prefs.radialTools = Array.from(layer.querySelectorAll('[data-preference="radialTools"]:checked')).map((item) => item.value);
      if (prefs.radialTools.length > 8) {
        event.target.checked = false;
        prefs.radialTools = Array.from(layer.querySelectorAll('[data-preference="radialTools"]:checked')).map((item) => item.value);
        layer.querySelector('.bca-live-region').textContent = 'В быстрый круг можно добавить не более восьми инструментов';
      }
      if (!prefs.radialTools.length) {
        prefs.radialTools = ['select'];
        const select = layer.querySelector('[data-preference="radialTools"][value="select"]');
        if (select) select.checked = true;
      }
      savePrefs(); renderRadial(); syncRadialSettings();
      return;
    }
    prefs[field] = event.target.checked;
    savePrefs(); applyPrefs(); renderGallery();
  }

  function handleLayerKeydown(event) {
    if (event.key === 'Escape') { closePopovers(); return; }
    if (event.key === 'Tab' && !layer.querySelector('[data-region="radial"]').hidden) {
      const items = Array.from(layer.querySelector('[data-region="radial"]').querySelectorAll('button'));
      if (items.length) {
        const index = items.indexOf(document.activeElement);
        if (event.shiftKey && index <= 0) { event.preventDefault(); items.at(-1).focus(); }
        else if (!event.shiftKey && index === items.length - 1) { event.preventDefault(); items[0].focus(); }
      }
      return;
    }
    const menu = event.target.closest('[role="listbox"], [data-region="radial"], [data-region="family-menu"]');
    if (!menu || !['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = Array.from(menu.querySelectorAll('[data-profile], [data-tool]')).filter((item) => !item.disabled);
    if (!items.length) return;
    const index = Math.max(0, items.indexOf(document.activeElement));
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
      : (index + (event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    event.preventDefault(); items[next].focus();
  }

  function handleGlobalKeydown(event) {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.metaKey) return;
    if (event.target?.matches?.('input, textarea, select, [contenteditable="true"]')) return;
    if (event.ctrlKey && event.shiftKey && event.code === 'KeyK') { event.preventDefault(); openRadial(event); return; }
    if (event.ctrlKey && event.shiftKey && event.code === 'KeyF') { event.preventDefault(); toggleFocus(); return; }
    if (event.ctrlKey && event.shiftKey && event.code === 'KeyI') { event.preventDefault(); toggleInspector(); return; }
    if (event.key === 'Escape') {
      if (!layer.querySelector('[data-region="radial"]').hidden) { closePopovers(); event.preventDefault(); }
      return;
    }
  }

  function handleOutsidePointer(event) {
    if (layer.contains(event.target)) return;
    if (event.target.closest('.boo-canvas-toolbar, #board-more-tools-menu')) { closeFamilyMenu(); return; }
    layer.querySelector('.bca-frame-navigator')?.remove();
    closePopover('profile-menu'); closePopover('settings'); closeFamilyMenu();
  }

  function handleMapKeydown(event) {
    const camera = api.getCamera?.();
    if (!camera || !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const step = 80 / Math.max(camera.scale, .2);
    const dx = event.key === 'ArrowLeft' ? step : event.key === 'ArrowRight' ? -step : 0;
    const dy = event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0;
    api.setCamera(camera.offsetX + dx, camera.offsetY + dy, camera.scale);
  }

  function renderAll() {
    renderProfileMenu(); renderProfile(); renderFamilies(); renderGallery(); renderSelection(); renderSettings(); renderRadial(); drawMinimap();
  }

  function renderProfileMenu() {
    const menu = layer.querySelector('[data-region="profile-menu"]');
    menu.innerHTML = Object.entries(PROFILES).map(([id, profile]) => `<button type="button" role="option" data-profile="${id}" aria-selected="${id === activeProfile}"><span>${profile.label}</span><small>${profile.families.length} семейств</small>${id === activeProfile ? icon('ph-check') : ''}</button>`).join('');
  }

  function renderProfile() {
    const profile = PROFILES[activeProfile] || PROFILES.teaching;
    layer.querySelector('[data-profile-label]').textContent = profile.label;
    layer.querySelector('[data-action="profile"]').setAttribute('aria-label', `Профиль инструментов: ${profile.label}`);
  }

  function handleToolChange() {
    const activeId = api.getTool?.();
    const activeItem = TOOL_CATALOG.find((item) => item.id === activeId && !item.action);
    if (activeItem && prefs.lastTools[activeItem.familyId] !== activeItem.id) {
      prefs.lastTools[activeItem.familyId] = activeItem.id;
      savePrefs();
    }
    renderProfile(); renderFamilies();
  }

  function setProfile(id) {
    if (!PROFILES[id]) return;
    activeProfile = id; prefs.profile = id; savePrefs(); renderProfile(); renderProfileMenu(); renderFamilies(); renderSettings(); closePopover('profile-menu'); closeFamilyMenu();
    const current = api.getTool?.();
    const visibleTools = getVisibleFamilyIds(id).flatMap((familyId) => TOOL_FAMILIES.find((family) => family.id === familyId)?.tools || []);
    if (!visibleTools.some((tool) => tool.id === current)) {
      const firstTool = visibleTools.find((tool) => !tool.action);
      if (firstTool) selectTool(firstTool.id);
    }
    layer.querySelector('.bca-live-region').textContent = `Профиль «${PROFILES[id].label}» включён`;
  }

  function selectTool(id) {
    const item = TOOL_CATALOG.find((tool) => tool.id === id);
    if (!item || item.action) return;
    api.setTool?.(id);
    closePopovers();
    document.getElementById('whiteboard-canvas-viewport')?.focus({ preventScroll: true });
  }

  function activateFamily(familyId) {
    if (!getVisibleFamilyIds().includes(familyId)) return;
    const family = TOOL_FAMILIES.find((item) => item.id === familyId);
    if (!family) return;
    const last = family.tools.find((item) => item.id === prefs.lastTools[familyId]) || family.tools[0];
    activateTool(last.id);
  }

  function activateTool(id) {
    const item = TOOL_CATALOG.find((tool) => tool.id === id);
    if (!item) return false;
    if (item.familyId) {
      prefs.lastTools[item.familyId] = id;
      savePrefs();
    }
    switch (item.action) {
      case 'insert-image': layer.querySelector('[data-region="image-input"]').click(); break;
      case 'insert-frame': api.insertFrame?.({}); break;
      case 'frame-navigator': openFrameNavigator(); return true;
      case 'snap-grid': api.setSnapMode?.(api.getSnapMode?.() === 'grid' ? 'none' : 'grid'); break;
      case 'snap-objects': api.setSnapMode?.(api.getSnapMode?.() === 'objects' ? 'none' : 'objects'); break;
      case 'spotlight': document.getElementById('boo-tb-spotlight')?.click(); break;
      case 'fit-page': fitPage(); break;
      case 'focus-canvas': toggleFocus(); break;
      case 'workspace-settings': togglePopover('settings'); return true;
      default: selectTool(id);
    }
    closePopovers(); closeFamilyMenu();
    if (item.action !== 'insert-image') document.getElementById('whiteboard-canvas-viewport')?.focus({ preventScroll: true });
    return true;
  }

  function openFrameNavigator() {
    const existing = layer.querySelector('.bca-frame-navigator');
    if (existing) { existing.remove(); return; }
    closePopovers();
    const panel = document.createElement('section');
    panel.className = 'bca-frame-navigator';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Навигация по фреймам');
    const heading = document.createElement('strong');
    heading.textContent = 'Фреймы доски';
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'bca-frame-navigator-close';
    close.setAttribute('aria-label', 'Закрыть список фреймов');
    close.textContent = '×';
    close.addEventListener('click', () => panel.remove());
    const list = document.createElement('div');
    list.className = 'bca-frame-navigator-list';
    const frames = api.getFrames?.() || [];
    if (!frames.length) {
      const empty = document.createElement('p');
      empty.textContent = 'На доске пока нет фреймов.';
      list.appendChild(empty);
    }
    frames.forEach((frame) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'bca-frame-navigator-item';
      button.textContent = frame.title || 'Фрейм';
      const page = (api.getPages?.() || []).find((item) => String(item.id) === String(frame.pageId));
      if (page) button.title = `${frame.title || 'Фрейм'} · ${page.title || 'Страница'}`;
      button.addEventListener('click', () => {
        api.navigateToFrame?.(frame.id);
        panel.remove();
      });
      list.appendChild(button);
    });
    panel.append(heading, close, list);
    layer.appendChild(panel);
    (list.querySelector('button') || close).focus({ preventScroll: true });
  }

  function getFamilyLayout(profileId = activeProfile) {
    const allowed = PROFILES[profileId]?.families || [];
    const saved = prefs.familyLayouts?.[profileId] || {};
    const order = Array.isArray(saved.order) ? saved.order.filter((id) => allowed.includes(id)) : [];
    return {
      order: [...new Set([...order, ...allowed])],
      hidden: new Set(Array.isArray(saved.hidden) ? saved.hidden.filter((id) => allowed.includes(id)) : []),
    };
  }

  function getVisibleFamilyIds(profileId = activeProfile) {
    const layout = getFamilyLayout(profileId);
    const visible = layout.order.filter((id) => !layout.hidden.has(id));
    return visible.length ? visible : [layout.order[0]].filter(Boolean);
  }

  function setFamilyVisibility(familyId, isVisible) {
    const layout = getFamilyLayout();
    const family = TOOL_FAMILIES.find((item) => item.id === familyId);
    if (!family || !PROFILES[activeProfile].families.includes(familyId)) return;
    if (!isVisible && getVisibleFamilyIds().length <= 1) {
      layer.querySelector('.bca-live-region').textContent = 'Оставьте хотя бы одно семейство на панели';
      renderSettings();
      return;
    }
    if (!isVisible) layout.hidden.add(familyId); else layout.hidden.delete(familyId);
    prefs.familyLayouts[activeProfile] = { order: layout.order, hidden: [...layout.hidden] };
    savePrefs(); renderFamilies(); renderSettings();
  }

  function moveFamily(familyId, direction) {
    const layout = getFamilyLayout();
    const index = layout.order.indexOf(familyId);
    const target = index + (direction < 0 ? -1 : 1);
    if (index < 0 || target < 0 || target >= layout.order.length) return;
    [layout.order[index], layout.order[target]] = [layout.order[target], layout.order[index]];
    prefs.familyLayouts[activeProfile] = { order: layout.order, hidden: [...layout.hidden] };
    savePrefs(); renderFamilies(); renderSettings();
  }

  function renderFamilies() {
    if (!layer) return;
    const rail = layer.querySelector('[data-region="families"]');
    const layout = getFamilyLayout();
    rail.innerHTML = layout.order.map((familyId) => {
      if (layout.hidden.has(familyId)) return '';
      const family = TOOL_FAMILIES.find((item) => item.id === familyId);
      if (!family) return '';
      const lastTool = family.tools.find((tool) => tool.id === prefs.lastTools[familyId]) || family.tools[0];
      const activeId = api.getTool?.();
      const active = family.tools.some((tool) => tool.id === activeId || (activeId === 'shape' && ['rectangle', 'circle', 'line', 'arrow', 'triangle'].includes(tool.id)));
      const expanded = openFamilyId === familyId;
      return `<div class="bca-family-group" data-family-group="${family.id}">
        <button type="button" class="bca-family-trigger${active ? ' is-active' : ''}" data-family-activate="${family.id}" aria-label="${family.label}: выбрать ${lastTool.label}" aria-pressed="${active}" title="${family.label} · ${lastTool.label}${lastTool.shortcut ? ` (${lastTool.shortcut})` : ''}">${icon(family.icon)}<span>${family.label}</span></button>
        <button type="button" class="bca-family-expand" data-family-expand="${family.id}" aria-label="Инструменты: ${family.label}" aria-expanded="${expanded}" title="Показать инструменты: ${family.label}">${icon('ph-caret-right')}</button>
      </div>`;
    }).join('');
    const menu = layer.querySelector('[data-region="family-menu"]');
    if (!openFamilyId || !getVisibleFamilyIds().includes(openFamilyId)) {
      menu.hidden = true; menu.replaceChildren(); openFamilyId = null; return;
    }
    const family = TOOL_FAMILIES.find((item) => item.id === openFamilyId);
    menu.setAttribute('aria-label', `Инструменты: ${family.label}`);
    menu.innerHTML = family.tools.map((tool) => `<button type="button" data-tool="${tool.id}" aria-label="${tool.label}${tool.shortcut ? ` (${tool.shortcut})` : ''}" title="${tool.label}${tool.shortcut ? ` (${tool.shortcut})` : ''}">${icon(tool.icon)}<span>${tool.label}</span>${tool.shortcut ? `<kbd>${tool.shortcut}</kbd>` : ''}</button>`).join('');
    menu.hidden = false;
    positionFamilyMenu();
  }

  function toggleFamilyMenu(familyId) {
    openFamilyId = openFamilyId === familyId ? null : familyId;
    renderFamilies();
    if (openFamilyId) layer.querySelector('[data-region="family-menu"] [data-tool]')?.focus();
  }

  function closeFamilyMenu() {
    if (!layer) return;
    openFamilyId = null;
    const menu = layer.querySelector('[data-region="family-menu"]');
    if (menu) { menu.hidden = true; menu.replaceChildren(); }
    layer.querySelectorAll('[data-family-expand]').forEach((button) => button.setAttribute('aria-expanded', 'false'));
  }

  function positionFamilyMenu() {
    const menu = layer.querySelector('[data-region="family-menu"]');
    const trigger = layer.querySelector(`[data-family-group="${cssEscape(openFamilyId || '')}"] [data-family-expand]`);
    if (!menu || menu.hidden || !trigger) return;
    const rootRect = layer.getBoundingClientRect();
    const triggerRect = trigger.getBoundingClientRect();
    const menuRect = menu.getBoundingClientRect();
    const gap = 7;
    const leftOfTrigger = triggerRect.right - rootRect.left + gap;
    const rightEdge = leftOfTrigger + menuRect.width;
    const left = rightEdge <= rootRect.width - 8
      ? leftOfTrigger
      : Math.max(8, triggerRect.left - rootRect.left - menuRect.width - gap);
    const top = Math.max(8, Math.min(rootRect.height - menuRect.height - 8, triggerRect.top - rootRect.top));
    menu.style.left = `${left}px`; menu.style.top = `${top}px`;
  }

  function insertSelectedImage(event) {
    const file = event.target.files?.[0];
    if (!file || api.isReadOnly?.() || typeof api.insertImageFile !== 'function') { event.target.value = ''; return; }
    const viewport = document.getElementById('whiteboard-canvas-viewport') || root;
    const rect = viewport.getBoundingClientRect();
    api.insertImageFile(file, rect.left + rect.width / 2, rect.top + rect.height / 2);
    event.target.value = '';
  }

  function renderGallery() {
    const gallery = layer.querySelector('[data-region="gallery"]');
    const pages = Array.isArray(api.getPages?.()) ? api.getPages().slice(0, MAX_PAGES) : [];
    if (!prefs.gallery || pages.length < 2) { gallery.hidden = true; return; }
    gallery.hidden = false;
    const activeId = api.getActivePageId?.();
    gallery.innerHTML = pages.map((page, index) => {
      const pageStrokes = Array.isArray(page.strokes) ? page.strokes : (String(page.id) === String(activeId) ? api.getStrokes?.() || [] : []);
      const count = visibleStrokes(pageStrokes).length;
      return `<button type="button" role="tab" class="bca-page-card${String(page.id) === String(activeId) ? ' is-active' : ''}" data-page-id="${escapeAttr(page.id)}" aria-selected="${String(page.id) === String(activeId)}" aria-label="${escapeAttr(page.title || `Страница ${index + 1}`)}, ${count} объектов"><canvas width="80" height="46" data-page-thumb="${escapeAttr(page.id)}" aria-hidden="true"></canvas><span>${escapeHtml(page.title || `Страница ${index + 1}`)}</span><small>${count}</small></button>`;
    }).join('');
    pages.forEach((page) => drawThumbnail(gallery.querySelector(`[data-page-thumb="${cssEscape(page.id)}"]`), page));
  }

  function refreshCurrentPageThumbnail() {
    const pageId = api.getActivePageId?.();
    if (pageId == null) return;
    const gallery = layer.querySelector('[data-region="gallery"]');
    const card = Array.from(gallery.querySelectorAll('[data-page-id]')).find((item) => item.dataset.pageId === String(pageId));
    if (!card) return;
    const strokes = visibleStrokes(api.getStrokes?.() || []);
    card.querySelector('small').textContent = String(strokes.length);
    card.setAttribute('aria-label', `${card.querySelector('span').textContent}, ${strokes.length} объектов`);
    const canvas = card.querySelector('canvas');
    const context = canvas.getContext('2d');
    if (context) drawObjects(context, canvas.width, canvas.height, strokes, false);
  }

  function renderSelection() {
    const ids = api.getSelectedIds?.() || [];
    const snapshot = `${ids.join('|')}|${api.getTool?.() || ''}`;
    selectedIds = ids;
    const floating = layer.querySelector('[data-region="floating"]');
    const properties = layer.querySelector('[data-region="properties"]');
    if (!ids.length) {
      floating.hidden = true; properties.hidden = true; lastSnapshot = snapshot; return;
    }
    const objects = (api.getStrokes?.() || []).filter((item) => ids.includes(item.id));
    const first = objects[0];
    const sharedProperties = getCommonProperties(objects);
    const availableControls = ['color', 'width', 'opacity', 'fillColor'].filter((key) => sharedProperties.has(key));
    const remoteBlock = api.getSelectionInteractionBlockMessage?.() || api.getObjectInteractionBlockMessage?.(ids) || '';
    const hasMissingObjects = objects.length !== ids.length;
    const hasLockedObjects = objects.some((object) => object.locked === true);
    const readOnly = Boolean(api.isReadOnly?.());
    selectionMutationBlocked = Boolean(readOnly || hasMissingObjects || hasLockedObjects || remoteBlock || typeof api.updateSelectedProperties !== 'function');
    floating.hidden = false;
    properties.hidden = availableControls.length === 0;
    const objectName = ids.length > 1 ? `${ids.length} объекта` : getObjectLabel(first);
    layer.querySelector('[data-selected-title]').textContent = objectName;
    const stateLabel = hasLockedObjects ? ' · заблокирован' : remoteBlock ? ' · занят другим участником' : '';
    layer.querySelector('[data-selected-meta]').textContent = first ? `${first.type || 'штрих'} · ${formatPoint(first.points?.[0])}${stateLabel}` : 'Выбранный объект';
    layer.querySelector('[data-property-heading]').textContent = ids.length > 1 ? `Свойства ${ids.length} объектов` : `Свойства: ${objectName}`;
    const color = first?.color || '#11143d';
    layer.querySelectorAll('.bca-swatch').forEach((item) => item.setAttribute('aria-pressed', String(item.dataset.color.toLowerCase() === String(color).toLowerCase())));
    layer.querySelectorAll('[data-property-control]').forEach((control) => {
      const property = control.dataset.propertyControl;
      control.hidden = !sharedProperties.has(property);
    });
    const widthSchema = sharedProperties.get('width');
    const width = Number(first?.width ?? widthSchema?.min ?? 3);
    const widthInput = layer.querySelector('[data-property="width"]');
    if (widthSchema) {
      widthInput.min = String(widthSchema.min ?? 1);
      widthInput.max = String(widthSchema.max ?? 48);
      widthInput.setAttribute('aria-label', widthSchema.label || 'Толщина');
      widthInput.previousElementSibling.textContent = widthSchema.label || 'Толщина';
    }
    const widthValue = Math.max(Number(widthInput.min), Math.min(Number(widthInput.max), width));
    widthInput.value = String(widthValue);
    layer.querySelector('[data-width-value]').value = String(Math.round(widthValue));
    layer.querySelector('[data-width-value]').textContent = String(Math.round(widthValue));
    const opacitySchema = sharedProperties.get('opacity');
    const opacityInput = layer.querySelector('[data-property="opacity"]');
    if (opacitySchema) {
      opacityInput.min = String(opacitySchema.min ?? .05);
      opacityInput.max = String(opacitySchema.max ?? 1);
      opacityInput.previousElementSibling.textContent = opacitySchema.label || 'Непрозрачность';
    }
    const opacity = Math.max(Number(opacityInput.min), Math.min(Number(opacityInput.max), Number(first?.opacity ?? opacityInput.max)));
    opacityInput.value = String(opacity);
    layer.querySelector('[data-opacity-value]').value = `${Math.round(opacity * 100)}%`;
    layer.querySelector('[data-opacity-value]').textContent = `${Math.round(opacity * 100)}%`;
    if (first?.fillColor && /^#[0-9a-f]{6}$/i.test(first.fillColor)) layer.querySelector('[data-property="fillColor"]').value = first.fillColor;
    ['color', 'width', 'opacity', 'fillColor'].forEach((key) => {
      const schema = sharedProperties.get(key);
      const control = layer.querySelector(`[data-property-control="${key}"]`);
      if (!schema || !control) return;
      if (key === 'color') control.setAttribute('aria-label', schema.label || 'Цвет объекта');
      else if (key !== 'width') control.querySelector('span')?.replaceChildren(document.createTextNode(schema.label || (key === 'fillColor' ? 'Цвет заливки' : 'Непрозрачность')));
    });
    const controls = layer.querySelectorAll('[data-color], [data-property]');
    controls.forEach((control) => { control.disabled = selectionMutationBlocked || !sharedProperties.has(control.dataset.property || 'color'); });
    const deleteButton = layer.querySelector('[data-action="delete"]');
    deleteButton.disabled = selectionMutationBlocked;
    deleteButton.setAttribute('aria-disabled', String(selectionMutationBlocked));
    const status = readOnly ? 'Доска доступна только для просмотра'
      : hasLockedObjects ? 'Объект заблокирован. Разблокировка находится в Canvas Pro'
        : remoteBlock ? (typeof remoteBlock === 'string' ? remoteBlock : 'Выбранный объект временно занят другим участником') : hasMissingObjects ? 'Нет доступа к одному из выбранных объектов'
          : typeof api.updateSelectedProperties !== 'function' ? 'Изменение свойств недоступно' : '';
    layer.querySelector('[data-property-status]').textContent = status;
    if (snapshot !== lastSnapshot) drawMinimap();
    lastSnapshot = snapshot;
  }

  function getCommonProperties(objects) {
    if (!objects.length || typeof api.getObjectSchema !== 'function') return new Map();
    const schemas = objects.map((object) => api.getObjectSchema(object.type || 'stroke'));
    if (schemas.some((schema) => !schema || !schema.properties)) return new Map();
    const common = new Map();
    Object.entries(schemas[0].properties).forEach(([key, descriptor]) => {
      const descriptors = schemas.map((schema) => schema.properties[key]);
      if (descriptors.some((item) => !item || item.type !== descriptor.type)) return;
      if (descriptor.type === 'number' && descriptors.some((item) => item.label !== descriptor.label)) return;
      if (descriptor.type === 'number') {
        const min = Math.max(...descriptors.map((item) => Number.isFinite(item.min) ? item.min : -Infinity));
        const max = Math.min(...descriptors.map((item) => Number.isFinite(item.max) ? item.max : Infinity));
        if (min > max) return;
        common.set(key, { ...descriptor, min: Number.isFinite(min) ? min : undefined, max: Number.isFinite(max) ? max : undefined });
      } else {
        common.set(key, descriptor);
      }
    });
    return common;
  }

  function renderSettings() {
    const settings = layer.querySelector('[data-region="settings"]');
    const tools = TOOL_CATALOG.map((tool) => {
      const checked = prefs.radialTools.includes(tool.id);
      const disabled = !checked && prefs.radialTools.length >= 8;
      return `<label><input type="checkbox" data-preference="radialTools" value="${tool.id}" ${checked ? 'checked' : ''} ${disabled ? 'disabled' : ''}><span>${tool.label}</span><kbd>${tool.shortcut || '·'}</kbd></label>`;
    }).join('');
    const layout = getFamilyLayout();
    const familyRows = layout.order.map((familyId, index) => {
      const family = TOOL_FAMILIES.find((item) => item.id === familyId);
      if (!family) return '';
      return `<div class="bca-family-setting-row">
        <label><input type="checkbox" data-preference="familyVisibility" data-family-id="${family.id}" ${layout.hidden.has(family.id) ? '' : 'checked'}><span>${icon(family.icon)}${family.label}</span></label>
        <div><button type="button" data-family-move="${family.id}" data-direction="-1" aria-label="Переместить ${family.label} выше" title="Переместить выше" ${index === 0 ? 'disabled' : ''}>${icon('ph-caret-up')}</button><button type="button" data-family-move="${family.id}" data-direction="1" aria-label="Переместить ${family.label} ниже" title="Переместить ниже" ${index === layout.order.length - 1 ? 'disabled' : ''}>${icon('ph-caret-down')}</button></div>
      </div>`;
    }).join('');
    settings.innerHTML = `<header><strong>Рабочее пространство</strong><button type="button" class="bca-close" data-action="close-popovers" aria-label="Закрыть">${icon('ph-x')}</button></header>
      <label class="bca-setting"><span><strong>Компактный режим</strong><small>Панели занимают меньше места</small></span><input type="checkbox" data-preference="compact" ${prefs.compact ? 'checked' : ''}></label>
      <label class="bca-setting"><span><strong>Галерея страниц</strong><small>Быстрое переключение между страницами</small></span><input type="checkbox" data-preference="gallery" ${prefs.gallery ? 'checked' : ''}></label>
      <label class="bca-setting"><span><strong>Миникарта</strong><small>Обзор содержимого и камеры</small></span><input type="checkbox" data-preference="minimap" ${prefs.minimap ? 'checked' : ''}></label>
      <fieldset class="bca-family-settings"><legend>Семейства панели</legend><p>Профиль «${PROFILES[activeProfile].label}»</p>${familyRows}</fieldset>
      <fieldset><legend>Инструменты быстрого меню</legend>${tools}</fieldset>`;
    syncRadialSettings();
  }

  function syncRadialSettings() {
    const checkedCount = layer.querySelectorAll('[data-preference="radialTools"]:checked').length;
    layer.querySelectorAll('[data-preference="radialTools"]').forEach((input) => {
      input.disabled = !input.checked && checkedCount >= 8;
    });
  }

  function renderRadial() {
    const host = layer.querySelector('.bca-radial-items');
    const tools = prefs.radialTools.slice(0, 8).map((id) => TOOL_CATALOG.find((item) => item.id === id)).filter(Boolean);
    host.innerHTML = tools.map((tool, index) => `<button type="button" data-tool="${tool.id}" aria-label="${tool.label}${tool.shortcut ? ` (${tool.shortcut})` : ''}" title="${tool.label}${tool.shortcut ? ` (${tool.shortcut})` : ''}" style="--bca-angle:${index * (360 / Math.max(tools.length, 1))}deg">${icon(tool.icon)}<span>${tool.label}</span></button>`).join('');
  }

  function renderSwatches() {
    layer.querySelector('.bca-swatches').innerHTML = COLORS.map((color) => `<button type="button" class="bca-swatch" data-color="${color}" style="--swatch:${color}" aria-label="Цвет ${color}" aria-pressed="false"></button>`).join('');
  }

  function drawThumbnail(canvas, page) {
    if (!canvas) return;
    const context = canvas.getContext('2d');
    if (!context) return;
    const strokes = Array.isArray(page.strokes) ? page.strokes : (String(page.id) === String(api.getActivePageId?.()) ? api.getStrokes?.() || [] : []);
    drawObjects(context, canvas.width, canvas.height, visibleStrokes(strokes), false);
  }

  function visibleStrokes(strokes) {
    const teacherLayerVisible = Boolean(api.isTeacherLayerVisible?.() || api.isTeacherDraftMode?.());
    return (Array.isArray(strokes) ? strokes : []).filter((object) => object?.layer !== 'teacher' || teacherLayerVisible);
  }

  function getPointBounds(objects) {
    let minX = Infinity; let minY = Infinity; let maxX = -Infinity; let maxY = -Infinity;
    objects.forEach((object) => (object.points || []).forEach((point) => {
      if (!Number.isFinite(point?.x) || !Number.isFinite(point?.y)) return;
      minX = Math.min(minX, point.x); minY = Math.min(minY, point.y);
      maxX = Math.max(maxX, point.x); maxY = Math.max(maxY, point.y);
    }));
    if (!Number.isFinite(minX)) return { minX: 0, minY: 0, maxX: 1000, maxY: 650 };
    return { minX, minY, maxX, maxY };
  }

  function drawObjects(context, width, height, objects, drawCamera) {
    const safeObjects = objects.filter((item) => Array.isArray(item?.points) && item.points.length);
    const visibleBounds = api.getViewportWorldBounds?.();
    const bounds = getPointBounds(safeObjects);
    if (drawCamera && visibleBounds) {
      bounds.minX = Math.min(bounds.minX, visibleBounds.worldX);
      bounds.minY = Math.min(bounds.minY, visibleBounds.worldY);
      bounds.maxX = Math.max(bounds.maxX, visibleBounds.worldX + visibleBounds.worldW);
      bounds.maxY = Math.max(bounds.maxY, visibleBounds.worldY + visibleBounds.worldH);
    }
    const margin = Math.max((bounds.maxX - bounds.minX) * .06, 30);
    bounds.minX -= margin; bounds.minY -= margin; bounds.maxX += margin; bounds.maxY += margin;
    const worldWidth = Math.max(bounds.maxX - bounds.minX, 1);
    const worldHeight = Math.max(bounds.maxY - bounds.minY, 1);
    const scale = Math.min((width - 10) / worldWidth, (height - 10) / worldHeight);
    const offsetX = (width - worldWidth * scale) / 2 - bounds.minX * scale;
    const offsetY = (height - worldHeight * scale) / 2 - bounds.minY * scale;
    context.clearRect(0, 0, width, height);
    context.fillStyle = prefs.theme === 'dark' ? '#171c2d' : '#f7f6fb';
    context.fillRect(0, 0, width, height);
    safeObjects.forEach((object) => {
      const sourcePoints = object.points.filter((point) => Number.isFinite(point?.x) && Number.isFinite(point?.y));
      const sampleStep = Math.max(1, Math.ceil(sourcePoints.length / 120));
      const points = sourcePoints.filter((_, index) => index % sampleStep === 0 || index === sourcePoints.length - 1);
      if (!points.length) return;
      context.beginPath();
      context.moveTo(offsetX + points[0].x * scale, offsetY + points[0].y * scale);
      points.slice(1).forEach((point) => context.lineTo(offsetX + point.x * scale, offsetY + point.y * scale));
      context.strokeStyle = object.color || '#5b35f5';
      context.lineWidth = Math.max(1.2, Math.min(3.5, (Number(object.width) || 2) * scale));
      context.lineCap = 'round'; context.lineJoin = 'round'; context.stroke();
    });
    if (drawCamera && visibleBounds) {
      context.strokeStyle = '#5b35f5'; context.lineWidth = 1.6; context.setLineDash([4, 3]);
      context.strokeRect(offsetX + visibleBounds.worldX * scale, offsetY + visibleBounds.worldY * scale, Math.max(3, visibleBounds.worldW * scale), Math.max(3, visibleBounds.worldH * scale));
      context.setLineDash([]);
    }
    if (drawCamera) mapBounds = { bounds, scale, offsetX, offsetY };
  }

  function drawMinimap() {
    if (!layer || layer.querySelector('[data-region="minimap"]').hidden) return;
    const canvas = layer.querySelector('[data-map-canvas]');
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.round(rect.width * dpr); const height = Math.round(rect.height * dpr);
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const ctx = canvas.getContext('2d'); if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const logicalWidth = rect.width; const logicalHeight = rect.height;
    drawObjects(ctx, logicalWidth, logicalHeight, visibleStrokes(api.getStrokes?.() || []), true);
    const camera = api.getCamera?.();
    layer.querySelector('[data-map-zoom]').textContent = `${Math.round((camera?.scale || 1) * 100)}%`;
  }

  function moveCameraFromMap(event) {
    if (!mapBounds) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, event.clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, event.clientY - rect.top));
    const worldX = (x - mapBounds.offsetX) / mapBounds.scale;
    const worldY = (y - mapBounds.offsetY) / mapBounds.scale;
    const camera = api.getCamera?.(); const view = api.getViewportWorldBounds?.();
    if (!camera || !view) return;
    const offsetX = -(worldX - view.width / 2) * camera.scale;
    const offsetY = -(worldY - view.height / 2) * camera.scale;
    api.setCamera(offsetX, offsetY, camera.scale);
  }

  function fitPage() {
    const objects = visibleStrokes(api.getStrokes?.() || []);
    const viewport = api.getViewportWorldBounds?.();
    if (!viewport) return;
    const bounds = getPointBounds(objects);
    const contentW = Math.max(bounds.maxX - bounds.minX, 160);
    const contentH = Math.max(bounds.maxY - bounds.minY, 100);
    const scale = Math.max(.2, Math.min(4, Math.min(viewport.width / contentW, viewport.height / contentH) * .88));
    const centerX = (bounds.minX + bounds.maxX) / 2;
    const centerY = (bounds.minY + bounds.maxY) / 2;
    api.setCamera(-(centerX - viewport.width / 2) * scale, -(centerY - viewport.height / 2) * scale, scale);
  }

  function updateSelection(patch, property) {
    if (!selectedIds.length || typeof api.updateSelectedProperties !== 'function') return;
    const result = api.updateSelectedProperties(patch, { source: 'adaptive-workspace', property });
    if (result === false) layer.querySelector('[data-property-status]').textContent = 'Изменение не сохранено';
  }

  function toggleInspector() {
    prefs.inspectorCollapsed = !prefs.inspectorCollapsed;
    savePrefs(); applyPrefs();
  }

  function applyPrefs() {
    if (!layer) return;
    layer.dataset.theme = prefs.theme;
    layer.dataset.compact = String(Boolean(prefs.compact));
    layer.querySelector('[data-region="minimap"]').hidden = !prefs.minimap;
    layer.querySelector('[data-action="inspector"]').setAttribute('aria-pressed', String(!prefs.inspectorCollapsed));
    root.parentElement?.classList.toggle('bca-inspector-collapsed', prefs.inspectorCollapsed);
    document.body.dataset.bcaTheme = prefs.theme;
    renderProfile(); drawMinimap();
  }

  function setTheme(theme) {
    prefs.theme = theme === 'dark' ? 'dark' : 'light';
    savePrefs(); applyPrefs();
    const iconNode = layer.querySelector('[data-action="theme"] i');
    iconNode.className = `ph-bold ${prefs.theme === 'dark' ? 'ph-sun' : 'ph-moon'}`;
    layer.querySelector('[data-action="theme"]').setAttribute('aria-label', prefs.theme === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему');
    layer.querySelector('[data-action="theme"]').title = prefs.theme === 'dark' ? 'Включить светлую тему' : 'Включить тёмную тему';
    drawMinimap();
  }

  function toggleFocus() {
    const focused = document.body.classList.toggle('bca-focus-canvas');
    layer.querySelector('[data-action="focus"]').setAttribute('aria-pressed', String(focused));
    layer.querySelector('.bca-focus-exit').hidden = !focused;
    layer.querySelector('[data-action="focus"] i').className = `ph-bold ${focused ? 'ph-arrows-in' : 'ph-arrows-out'}`;
    layer.querySelector('[data-action="focus"]').setAttribute('aria-label', focused ? 'Выйти из режима «Фокус-холст»' : 'Режим «Фокус-холст» (Ctrl+Shift+F)');
    if (focused) closePopovers();
    layer.querySelector('.bca-live-region').textContent = focused ? 'Фокус-холст включён' : 'Фокус-холст выключен';
  }

  function rememberPointerPosition(event) {
    lastPointer = { x: event.clientX, y: event.clientY };
  }

  function positionRadial(event) {
    const radial = layer.querySelector('[data-region="radial"]');
    const items = radial.querySelector('.bca-radial-items');
    const rootRect = layer.getBoundingClientRect();
    const isPointerClick = event?.type === 'click' && Number(event.detail) > 0;
    const source = isPointerClick ? { x: event.clientX, y: event.clientY } : lastPointer;
    const defaultPoint = { x: rootRect.left + rootRect.width / 2, y: rootRect.top + rootRect.height / 2 };
    const point = source || defaultPoint;
    const buttonSize = window.matchMedia('(max-width: 760px)').matches ? 70 : 78;
    const defaultRadius = window.matchMedia('(max-width: 760px)').matches ? 89 : 106;
    const radius = Math.max(34, Math.min(defaultRadius, (Math.min(rootRect.width, rootRect.height) - buttonSize - 20) / 2));
    const padding = radius + buttonSize / 2 + 8;
    const minX = Math.min(padding, rootRect.width / 2);
    const maxX = Math.max(rootRect.width - padding, rootRect.width / 2);
    const minY = Math.min(padding, rootRect.height / 2);
    const maxY = Math.max(rootRect.height - padding, rootRect.height / 2);
    const x = Math.max(minX, Math.min(maxX, point.x - rootRect.left));
    const y = Math.max(minY, Math.min(maxY, point.y - rootRect.top));
    items.style.setProperty('--bca-radial-x', `${x}px`);
    items.style.setProperty('--bca-radial-y', `${y}px`);
    items.style.setProperty('--bca-radial-radius', `${radius}px`);
    radial.style.setProperty('--bca-radial-x', `${x}px`);
    radial.style.setProperty('--bca-radial-y', `${y}px`);
    radial.style.setProperty('--bca-radial-radius', `${radius}px`);
    radial.dataset.centerX = String(x);
    radial.dataset.centerY = String(y);
  }

  function handleRadialPointerMove(event) {
    const radial = layer.querySelector('[data-region="radial"]');
    if (radial.hidden) return;
    const dx = event.clientX - (radial.getBoundingClientRect().left + Number(radial.dataset.centerX || 0));
    const dy = event.clientY - (radial.getBoundingClientRect().top + Number(radial.dataset.centerY || 0));
    const distance = Math.hypot(dx, dy);
    if (distance < 38) return;
    radialPointerMoved = true;
    const items = Array.from(radial.querySelectorAll('[data-tool]'));
    if (!items.length) return;
    const angle = (Math.atan2(dy, dx) * 180 / Math.PI + 90 + 360) % 360;
    radialPointerIndex = Math.round(angle / (360 / items.length)) % items.length;
    items.forEach((item, index) => {
      const active = index === radialPointerIndex;
      item.classList.toggle('is-pointer-active', active);
      item.setAttribute('aria-pressed', String(active));
    });
  }

  function handleRadialPointerUp(event) {
    const radial = layer.querySelector('[data-region="radial"]');
    if (radial.hidden || !radialPointerMoved || radialPointerIndex < 0) return;
    const item = radial.querySelectorAll('[data-tool]')[radialPointerIndex];
    if (!item) return;
    event.preventDefault(); event.stopPropagation();
    radialPointerGestureHandled = true;
    setTimeout(() => { radialPointerGestureHandled = false; }, 0);
    activateTool(item.dataset.tool);
    radialPointerMoved = false; radialPointerIndex = -1;
  }

  function openRadial(event) {
    closePopover('settings'); closePopover('profile-menu'); closeFamilyMenu();
    const radial = layer.querySelector('[data-region="radial"]');
    radialTrigger = document.activeElement;
    radial.hidden = false;
    radialPointerMoved = false; radialPointerIndex = -1;
    radial.querySelectorAll('[data-tool]').forEach((item) => { item.classList.remove('is-pointer-active'); item.setAttribute('aria-pressed', 'false'); });
    positionRadial(event);
    layer.querySelector('[data-action="radial"]').setAttribute('aria-expanded', 'true');
    radial.querySelector('[data-tool]')?.focus();
  }

  function togglePopover(region) {
    const host = layer.querySelector(`[data-region="${region}"]`);
    const isOpen = !host.hidden;
    closePopovers();
    if (isOpen) return;
    host.hidden = false;
    const action = region === 'settings' ? 'settings' : 'profile';
    layer.querySelector(`[data-action="${action}"]`)?.setAttribute('aria-expanded', 'true');
    host.querySelector('button, input')?.focus();
  }

  function closePopover(region) {
    const host = layer?.querySelector(`[data-region="${region}"]`);
    if (host) host.hidden = true;
    const action = region === 'settings' ? 'settings' : 'profile';
    layer?.querySelector(`[data-action="${action}"]`)?.setAttribute('aria-expanded', 'false');
  }

  function closePopovers() {
    closePopover('profile-menu'); closePopover('settings'); closeFamilyMenu();
    layer?.querySelector('.bca-frame-navigator')?.remove();
    const radial = layer?.querySelector('[data-region="radial"]');
    if (radial && !radial.hidden) {
      radial.hidden = true;
      if (radialTrigger?.isConnected) radialTrigger.focus({ preventScroll: true });
      radialTrigger = null;
    }
    layer?.querySelector('[data-action="radial"]')?.setAttribute('aria-expanded', 'false');
  }

  function destroy() {
    listeners.forEach((remove) => remove()); listeners = [];
    resizeObserver?.disconnect(); resizeObserver = null;
    document.body?.classList.remove('bca-focus-canvas');
    delete document.body?.dataset?.bcaTheme;
    root?.parentElement?.classList.remove('bca-inspector-collapsed');
    layer?.remove(); layer = null; root = null;
    delete window.BooAdaptiveWorkspace;
  }

  function getObjectLabel(object) {
    if (!object) return 'Объект';
    const labels = { stroke: 'Штрих', shape: 'Фигура', text: 'Текст', note: 'Заметка', math: 'Формула', image: 'Изображение', connector: 'Связь', stamp: 'Метка', frame: 'Фрейм' };
    return labels[object.type] || 'Объект';
  }

  function formatPoint(point) {
    if (!Number.isFinite(point?.x) || !Number.isFinite(point?.y)) return 'на доске';
    return `x ${Math.round(point.x)} · y ${Math.round(point.y)}`;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  }

  function escapeAttr(value) { return escapeHtml(value).replace(/`/g, '&#96;'); }
  function cssEscape(value) { return window.CSS?.escape ? CSS.escape(String(value)) : String(value).replace(/[^a-zA-Z0-9_-]/g, '\\$&'); }

  function start() {
    if (document.getElementById('whiteboard-canvas') && window.BooCanvasOverlay) {
      mount(); return;
    }
    if (document.readyState === 'loading') on(document, 'DOMContentLoaded', start, { once: true });
  }

  start();
})();
