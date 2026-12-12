/* Canvas Pro tools. Loaded after canvas-overlay.js; all document edits go through the public overlay API. */
(function () {
  'use strict';

  const MODULE_KEY = 'boo-canvas-pro-tools-v1';
  const STORAGE_KEY = 'boo_canvas_pro_last_tab_v1';
  const TOOL_GROUPS = [
    {
      label: 'Работа с холстом',
      tools: [
        { id: 'select', label: 'Выделение', icon: 'ph-cursor', key: 'V' },
        { id: 'pan', label: 'Перемещение холста', icon: 'ph-hand', key: 'H' },
      ],
    },
    {
      label: 'Рисование и линии',
      tools: [
        { id: 'pen', label: 'Кисть', icon: 'ph-pencil-simple-line', key: 'P' },
        { id: 'highlighter', label: 'Маркер', icon: 'ph-highlighter', key: 'M' },
        { id: 'connector', label: 'Соединитель', icon: 'ph-arrow-right', key: 'C' },
        { id: 'line', label: 'Линия', icon: 'ph-line-segment' },
        { id: 'arrow', label: 'Стрелка', icon: 'ph-arrow-up-right' },
      ],
    },
    {
      label: 'Фигуры и текст',
      tools: [
        { id: 'rectangle', label: 'Прямоугольник', icon: 'ph-rectangle' },
        { id: 'circle', label: 'Окружность', icon: 'ph-circle' },
        { id: 'triangle', label: 'Треугольник', icon: 'ph-triangle' },
        { id: 'text', label: 'Текст', icon: 'ph-text-t' },
        { id: 'eraser_object', label: 'Ластик объектов', icon: 'ph-eraser' },
      ],
    },
  ];

  const ARRANGE_ACTIONS = [
    { method: 'groupSelected', label: 'Сгруппировать', icon: 'ph-frames', min: 2 },
    { method: 'ungroupSelected', label: 'Разгруппировать', icon: 'ph-frame-corners', min: 1 },
    { method: 'duplicateSelected', label: 'Создать копию', icon: 'ph-copy', min: 1 },
    { method: 'reorderSelected', args: ['front'], label: 'На передний план', icon: 'ph-stack', min: 1 },
    { method: 'reorderSelected', args: ['back'], label: 'На задний план', icon: 'ph-stack-simple', min: 1 },
    { method: 'deleteSelected', label: 'Удалить', icon: 'ph-trash', min: 1, danger: true },
  ];

  const ALIGN_ACTIONS = [
    { mode: 'left', label: 'По левому краю', icon: 'ph-align-left' },
    { mode: 'center', label: 'По центру по горизонтали', icon: 'ph-align-center-horizontal' },
    { mode: 'right', label: 'По правому краю', icon: 'ph-align-right' },
    { mode: 'top', label: 'По верхнему краю', icon: 'ph-align-top' },
    { mode: 'middle', label: 'По центру по вертикали', icon: 'ph-align-center-vertical' },
    { mode: 'bottom', label: 'По нижнему краю', icon: 'ph-align-bottom' },
  ];

  let trigger = null;
  let panel = null;
  let fileInput = null;
  let activeTab = loadTab();
  let lastFocus = null;
  let observer = null;
  let openPicker = null;

  function api() {
    return window.BooCanvasOverlay || null;
  }

  function loadTab() {
    try {
      return localStorage.getItem(STORAGE_KEY) === 'objects' ? 'objects' : 'tools';
    } catch (_) {
      return 'tools';
    }
  }

  function saveTab() {
    try { localStorage.setItem(STORAGE_KEY, activeTab); } catch (_) { /* Private browsing may disable storage. */ }
  }

  function makeButton({ label, icon, key, action, className = '', pressed = false }) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `boo-canvas-pro-action ${className}`.trim();
    button.dataset.canvasProFocusKey = `action:${label}`;
    button.setAttribute('aria-label', label);
    button.title = key ? `${label} (${key})` : label;
    if (pressed) button.setAttribute('aria-pressed', 'true');
    button.innerHTML = `<i class="ph ${icon}" aria-hidden="true"></i><span>${label}</span>${key ? `<kbd>${key}</kbd>` : ''}`;
    button.addEventListener('click', action);
    return button;
  }

  function makeSection(title) {
    const section = document.createElement('section');
    section.className = 'boo-canvas-pro-section';
    const heading = document.createElement('h3');
    heading.textContent = title;
    section.appendChild(heading);
    return section;
  }

  function getSelection() {
    const canvas = api();
    if (!canvas || typeof canvas.getSelectedIds !== 'function' || typeof canvas.getStrokes !== 'function') return [];
    const ids = new Set(canvas.getSelectedIds().map(String));
    if (!ids.size) return [];
    return canvas.getStrokes().filter((item) => item && ids.has(String(item.id)));
  }

  function makeTrigger(toolbar) {
    const existing = toolbar.querySelector('[data-canvas-pro-trigger]');
    if (existing) {
      trigger = existing;
      return existing;
    }
    const separator = document.createElement('span');
    separator.className = 'tb-separator boo-canvas-pro-separator';
    separator.setAttribute('aria-hidden', 'true');
    toolbar.appendChild(separator);

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tb-btn boo-canvas-pro-trigger';
    button.dataset.canvasProTrigger = 'true';
    button.setAttribute('aria-label', 'Открыть инструменты Canvas Pro');
    button.setAttribute('aria-controls', MODULE_KEY);
    button.setAttribute('aria-expanded', 'false');
    button.title = 'Canvas Pro';
    button.innerHTML = '<i class="ph ph-squares-four" aria-hidden="true"></i>';
    ['pointerdown', 'mousedown', 'pointerup', 'mouseup'].forEach((name) => {
      button.addEventListener(name, (event) => event.stopPropagation());
    });
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      togglePanel();
    });
    toolbar.appendChild(button);
    trigger = button;
    return button;
  }

  function ensurePanel() {
    if (panel) return panel;
    panel = document.createElement('aside');
    panel.id = MODULE_KEY;
    panel.className = 'boo-canvas-pro-panel';
    panel.hidden = true;
    panel.setAttribute('aria-label', 'Инструменты Canvas Pro');
    panel.innerHTML = `
      <header class="boo-canvas-pro-header">
        <div><p class="boo-canvas-pro-eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО</p><h2>Canvas Pro</h2></div>
        <button type="button" class="boo-canvas-pro-close" aria-label="Закрыть панель"><span aria-hidden="true">×</span></button>
      </header>
      <div class="boo-canvas-pro-tabs" role="tablist" aria-label="Разделы Canvas Pro"></div>
      <div id="${MODULE_KEY}-content" class="boo-canvas-pro-content" role="tabpanel" tabindex="0"></div>`;
    document.body.appendChild(panel);
    panel.querySelector('.boo-canvas-pro-close').addEventListener('click', closePanel);
    panel.addEventListener('keydown', onPanelKeydown);
    panel.addEventListener('click', (event) => {
      if (openPicker && !openPicker.button.contains(event.target)) closePicker();
      event.stopPropagation();
    });
    return panel;
  }

  function hasObjectActions() {
    const canvas = api();
    return Boolean(canvas && [
      'groupSelected', 'ungroupSelected', 'duplicateSelected', 'reorderSelected',
      'deleteSelected', 'alignSelected', 'distributeSelected',
      'setSelectedLocked', 'moveSelectedToPage', 'updateSelectedProperties',
      'attachSelectedAnnotationsToImage', 'detachSelectedAnnotationsFromImages',
    ].some((name) => typeof canvas[name] === 'function'));
  }

  function togglePanel() {
    if (!panel || panel.hidden) openPanel();
    else closePanel();
  }

  function openPanel() {
    ensurePanel();
    lastFocus = document.activeElement;
    panel.hidden = false;
    panel.dataset.open = 'true';
    trigger?.setAttribute('aria-expanded', 'true');
    render();
    positionPanel();
    panel.querySelector('.boo-canvas-pro-tabs button[aria-selected="true"]')?.focus();
  }

  function closePanel() {
    if (!panel || panel.hidden) return;
    closePicker();
    panel.hidden = true;
    delete panel.dataset.open;
    trigger?.setAttribute('aria-expanded', 'false');
    if (lastFocus?.isConnected) lastFocus.focus();
  }

  function onPanelKeydown(event) {
    if (event.key === 'Escape') {
      closePanel();
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    const tabs = Array.from(panel.querySelectorAll('[role="tab"]'));
    const current = tabs.indexOf(document.activeElement);
    if (current < 0 || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
      : (current + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
    setTab(tabs[next].dataset.tab);
    panel.querySelector(`[role="tab"][data-tab="${tabs[next].dataset.tab}"]`)?.focus();
  }

  function setTab(tab) {
    activeTab = tab;
    saveTab();
    render();
    positionPanel();
  }

  function renderTabs() {
    const tabs = panel.querySelector('.boo-canvas-pro-tabs');
    tabs.replaceChildren();
    const available = [{ id: 'tools', label: 'Инструменты', icon: 'ph-wrench' }];
    if (hasObjectActions()) available.push({ id: 'objects', label: 'Объекты', icon: 'ph-selection' });
    if (!available.some((tab) => tab.id === activeTab)) activeTab = 'tools';
    available.forEach((tab) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.role = 'tab';
      button.id = `${MODULE_KEY}-tab-${tab.id}`;
      button.dataset.tab = tab.id;
      button.dataset.canvasProFocusKey = `tab:${tab.id}`;
      button.setAttribute('aria-selected', String(activeTab === tab.id));
      button.setAttribute('aria-controls', `${MODULE_KEY}-content`);
      button.tabIndex = activeTab === tab.id ? 0 : -1;
      button.innerHTML = `<i class="ph ${tab.icon}" aria-hidden="true"></i><span>${tab.label}</span>`;
      button.addEventListener('click', () => {
        setTab(tab.id);
        panel.querySelector(`#${MODULE_KEY}-tab-${tab.id}`)?.focus();
      });
      tabs.appendChild(button);
    });
    panel.querySelector('.boo-canvas-pro-content')?.setAttribute('aria-labelledby', `${MODULE_KEY}-tab-${activeTab}`);
  }

  function renderTools(content) {
    const canvas = api();
    const readOnly = Boolean(canvas?.isReadOnly?.());
    TOOL_GROUPS.forEach((group) => {
      const section = makeSection(group.label);
      const grid = document.createElement('div');
      grid.className = 'boo-canvas-pro-tool-grid';
      group.tools.forEach((tool) => {
        const currentTool = canvas?.getTool?.();
        const pressed = tool.id === 'pen'
          ? ['pen', 'ballpoint', 'fountain_pen', 'pencil', 'brush', 'felt_tip', 'neon', 'airbrush', 'dashed_pen'].includes(currentTool)
          : ['rectangle', 'circle', 'triangle', 'line', 'arrow'].includes(tool.id)
            ? currentTool === 'shape'
            : currentTool === tool.id;
        const button = makeButton({
          ...tool,
          pressed,
          className: 'boo-canvas-pro-tool',
          action: () => {
            if (readOnly && !['select', 'pan'].includes(tool.id)) return;
            canvas?.setTool?.(tool.id);
            closePanel();
          },
        });
        button.disabled = readOnly && !['select', 'pan'].includes(tool.id);
        button.setAttribute('aria-pressed', String(pressed));
        grid.appendChild(button);
      });
      section.appendChild(grid);
      content.appendChild(section);
    });

    const insertSection = makeSection('Материалы');
    if (typeof canvas?.insertImageFile === 'function' || (typeof DataTransfer === 'function' && typeof DragEvent === 'function')) {
      const imageButton = makeButton({
        label: 'Добавить изображение',
        icon: 'ph-image',
        className: 'boo-canvas-pro-wide-action',
        action: () => fileInput?.click(),
      });
      imageButton.disabled = readOnly;
      const hint = document.createElement('small');
      hint.textContent = 'PNG, JPG, SVG';
      imageButton.appendChild(hint);
      insertSection.appendChild(imageButton);
      content.appendChild(insertSection);
    }
  }

  function renderObjects(content) {
    const canvas = api();
    const selected = getSelection();
    const canMutate = !canvas?.isReadOnly?.();

    if (typeof canvas?.getSnapMode === 'function' && typeof canvas?.setSnapMode === 'function') {
      const snapSection = makeSection('Привязка');
      const picker = makePicker({
        label: 'Режим привязки',
        value: canvas.getSnapMode(),
        options: [
          { value: 'none', label: 'Без привязки' },
          { value: 'grid', label: 'К сетке' },
          { value: 'objects', label: 'К объектам' },
        ],
        className: 'boo-canvas-pro-snap-picker',
        onChange: (mode) => invoke('setSnapMode', mode),
      });
      picker.element.querySelector('.boo-canvas-pro-picker-trigger').disabled = !canMutate;
      snapSection.appendChild(picker.element);
      content.appendChild(snapSection);
    }

    if (typeof canvas?.insertFrame === 'function') {
      const frameSection = makeSection('Рамка');
      const createFrame = makeButton({
        label: 'Создать рамку',
        icon: 'ph-frame-corners',
        action: () => invoke('insertFrame', {}),
      });
      createFrame.disabled = !canMutate;
      frameSection.appendChild(createFrame);
      content.appendChild(frameSection);
    }

    const selectionSection = makeSection('Выделение');
    const summary = document.createElement('p');
    summary.className = 'boo-canvas-pro-selection-summary';
    summary.textContent = selected.length ? `${selected.length} ${plural(selected.length, 'объект', 'объекта', 'объектов')}` : 'Выберите объект на холсте';
    selectionSection.appendChild(summary);
    if (selected.length) {
      const types = document.createElement('div');
      types.className = 'boo-canvas-pro-object-types';
      types.textContent = [...new Set(selected.map((item) => objectLabel(item)))].join(' · ');
      selectionSection.appendChild(types);
    }
    content.appendChild(selectionSection);

    const selectedImages = selected.filter((item) => item.type === 'image');
    const selectedAnnotations = selected.filter((item) => ['text', 'stroke', 'pen', 'pencil', 'brush', 'highlighter', 'shape', 'connector'].includes(String(item.type || '').toLowerCase()));
    const canAttach = selectedImages.length === 1 && selectedAnnotations.length > 0
      && selected.every((item) => item === selectedImages[0] || selectedAnnotations.includes(item));
    const selectedImageIds = new Set(selectedImages.map((item) => String(item.id)));
    const hasLinkedSelection = selected.some((item) => item.imageAttachment)
      || (selectedImageIds.size > 0 && (canvas?.getStrokes?.() || []).some((item) => selectedImageIds.has(String(item.imageAttachment?.imageId || ''))));
    if (canAttach || hasLinkedSelection) {
      const section = makeSection('Аннотации к фото');
      const hint = document.createElement('p');
      hint.className = 'boo-canvas-pro-selection-summary';
      hint.textContent = 'Привязка явная: пересечения объектов сами по себе связи не создают.';
      section.appendChild(hint);
      if (canAttach) {
        const attach = makeButton({
          label: 'Привязать к фото',
          icon: 'ph-link',
          action: () => invoke('attachSelectedAnnotationsToImage', selectedImages[0].id),
        });
        attach.disabled = !canMutate;
        section.appendChild(attach);
      }
      if (hasLinkedSelection) {
        const detach = makeButton({
          label: 'Отвязать от фото',
          icon: 'ph-link-break',
          action: () => invoke('detachSelectedAnnotationsFromImages'),
        });
        detach.disabled = !canMutate;
        section.appendChild(detach);
      }
      content.appendChild(section);
    }

    const selectionActions = ARRANGE_ACTIONS.filter(({ method }) => typeof canvas?.[method] === 'function');
    if (selectionActions.length) {
      const section = makeSection('Группы и порядок');
      const grid = document.createElement('div');
      grid.className = 'boo-canvas-pro-action-grid';
      selectionActions.forEach((item) => {
        if (selected.length < item.min) return;
        const button = makeButton({
          label: item.label,
          icon: item.icon,
          className: item.danger ? 'is-danger' : '',
          action: () => invoke(item.method, ...(item.args || [])),
        });
        button.disabled = !canMutate;
        grid.appendChild(button);
      });
      if (grid.childElementCount) {
        section.appendChild(grid);
        content.appendChild(section);
      }
    }

    if (selected.length > 1 && typeof canvas?.alignSelected === 'function') {
      const section = makeSection('Выравнивание');
      const grid = document.createElement('div');
      grid.className = 'boo-canvas-pro-icon-grid';
      ALIGN_ACTIONS.forEach((item) => {
        const align = makeButton({
          label: item.label,
          icon: item.icon,
          className: 'boo-canvas-pro-icon-action',
          action: () => invoke('alignSelected', item.mode),
        });
        align.disabled = !canMutate;
        grid.appendChild(align);
      });
      section.appendChild(grid);
      if (typeof canvas.distributeSelected === 'function') {
        const distribute = document.createElement('div');
        distribute.className = 'boo-canvas-pro-action-grid';
        const horizontal = makeButton({ label: 'Распределить по горизонтали', icon: 'ph-distribute-horizontal', action: () => invoke('distributeSelected', 'x') });
        const vertical = makeButton({ label: 'Распределить по вертикали', icon: 'ph-distribute-vertical', action: () => invoke('distributeSelected', 'y') });
        horizontal.disabled = !canMutate;
        vertical.disabled = !canMutate;
        distribute.append(horizontal, vertical);
        section.appendChild(distribute);
      }
      content.appendChild(section);
    }

    if (selected.length && typeof canvas?.setSelectedLocked === 'function') {
      const section = makeSection('Доступ к объектам');
      const locked = selected.every((item) => item.locked === true);
      const button = makeButton({
        label: locked ? 'Разблокировать выделение' : 'Зафиксировать выделение',
        icon: locked ? 'ph-lock-open' : 'ph-lock-key',
        action: () => invoke('setSelectedLocked', !locked),
      });
      button.disabled = !canMutate;
      section.appendChild(button);
      content.appendChild(section);
    }

    if (selected.length && typeof canvas?.moveSelectedToPage === 'function') {
      const pages = canvas.getPages?.() || [];
      const currentPageId = canvas.getActivePageId?.();
      const targetPages = pages.filter((page) => page.id !== currentPageId);
      if (targetPages.length) {
        const section = makeSection('Страницы');
        const target = makePicker({
          label: 'Переместить на страницу',
          value: targetPages[0].id,
          options: targetPages.map((page) => ({ value: page.id, label: page.name || page.title || 'Страница' })),
          className: 'boo-canvas-pro-page-picker',
        });
        const move = makeButton({
          label: 'Переместить',
          icon: 'ph-arrow-square-right',
          action: () => target.getValue() && invoke('moveSelectedToPage', target.getValue()),
        });
        move.disabled = !canMutate;
        section.append(target.element, move);
        content.appendChild(section);
      }
    }

    if (selected.length && typeof canvas?.updateSelectedProperties === 'function' && typeof canvas?.getObjectSchema === 'function') {
      const section = makeSection('Свойства');
      const common = commonProperties(selected, canvas);
      let propertyCount = 0;
      const isImageSelection = selected.every((item) => item.type === 'image');
      const propertyKeys = ['text', 'fontSize', 'fontFamily', 'fontWeight', 'color', 'fill', 'fillColor', 'width', 'opacity', 'strokeStyle', 'rotation'];
      if (isImageSelection) propertyKeys.push('annotationText');
      propertyKeys.forEach((key) => {
        const schema = common.get(key);
        if (!schema) return;
        const value = selected[0][key];
        const row = makePropertyControl(key, schema, value, !canMutate);
        if (!row) return;
        section.appendChild(row);
        propertyCount += 1;
      });

      const frameTitleSchema = canvas.getObjectSchema('shape')?.properties?.frameTitle;
      const isFrameSelection = selected.every((item) => item.type === 'shape' && item.role === 'frame');
      if (isFrameSelection && frameTitleSchema) {
        const row = makePropertyControl('frameTitle', frameTitleSchema, selected[0].frameTitle, !canMutate);
        if (row) {
          section.appendChild(row);
          propertyCount += 1;
        }
      }

      if (isImageSelection) {
        const imageSchema = canvas.getObjectSchema('image')?.properties || {};
        if (imageSchema.crop) {
          const cropRow = makeCropControl(selected, imageSchema.crop, !canMutate);
          if (cropRow) {
            section.appendChild(cropRow);
            propertyCount += 1;
          }
        }
        if (typeof canvas.resetSelectedImageTransform === 'function') {
          const reset = makeButton({
            label: 'Сбросить трансформации',
            icon: 'ph-arrow-counter-clockwise',
            action: () => invoke('resetSelectedImageTransform'),
          });
          reset.title = 'Сбросить размер нового изображения, поворот и обрезку';
          reset.setAttribute('aria-description', reset.title);
          reset.disabled = !canMutate;
          section.appendChild(reset);
          propertyCount += 1;
        }
      }
      if (propertyCount) content.appendChild(section);
    }

    if (content.childElementCount === 1 && !selected.length) return;
  }

  function render() {
    if (!panel || panel.hidden) return;
    const activeElement = document.activeElement;
    const focusKey = panel.contains(activeElement)
      ? activeElement.dataset?.canvasProFocusKey
      : openPicker?.button?.dataset?.canvasProFocusKey;
    closePicker();
    renderTabs();
    const content = panel.querySelector('.boo-canvas-pro-content');
    content.replaceChildren();
    if (activeTab === 'objects') renderObjects(content);
    else renderTools(content);
    if (focusKey) {
      Array.from(panel.querySelectorAll('[data-canvas-pro-focus-key]'))
        .find((element) => element.dataset.canvasProFocusKey === focusKey)
        ?.focus({ preventScroll: true });
    }
    positionPanel();
  }

  function invoke(method, ...args) {
    const canvas = api();
    if (!canvas || typeof canvas[method] !== 'function') return false;
    const result = canvas[method](...args);
    render();
    positionPanel();
    return result;
  }

  function onImageChosen() {
    const canvas = api();
    const file = fileInput?.files?.[0];
    const overlay = document.querySelector('.boo-canvas-overlay.active');
    if (!file || !overlay || canvas?.isReadOnly?.()) return;
    const rect = overlay.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    if (typeof canvas?.insertImageFile === 'function') {
      canvas.insertImageFile(file, x, y);
    } else if (typeof DataTransfer === 'function' && typeof DragEvent === 'function') {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      transfer.dropEffect = 'copy';
      overlay.dispatchEvent(new DragEvent('drop', {
        bubbles: true,
        cancelable: true,
        dataTransfer: transfer,
        clientX: x,
        clientY: y,
      }));
    }
    fileInput.value = '';
    closePanel();
  }

  function mount() {
    if (!api()) return;
    const toolbar = document.querySelector('.boo-canvas-toolbar');
    if (!toolbar) return;
    makeTrigger(toolbar);
    ensurePanel();
    if (!fileInput) {
      fileInput = document.createElement('input');
      fileInput.type = 'file';
      fileInput.accept = 'image/png,image/jpeg,image/webp,image/gif,image/svg+xml';
      fileInput.hidden = true;
      fileInput.setAttribute('aria-label', 'Выбрать изображение для холста');
      fileInput.addEventListener('change', onImageChosen);
      panel.appendChild(fileInput);
    }
  }

  function onStateChange(event) {
    mount();
    if (event.detail?.open === false) closePanel();
  }

  function onDocumentClick(event) {
    if (openPicker && !openPicker.menu.contains(event.target) && !openPicker.button.contains(event.target)) closePicker();
    if (panel && !panel.hidden && !panel.contains(event.target) && !trigger?.contains(event.target)) closePanel();
  }

  function onKeyboard(event) {
    if (event.key === 'Escape' && panel && !panel.hidden) {
      closePanel();
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (event.code !== 'KeyC' || event.repeat || !document.querySelector('.boo-canvas-overlay.active')) return;
    const target = event.target;
    if (target?.closest?.('input, textarea, select, [contenteditable="true"], .monaco-editor, .cm-editor, .terminal-container')) return;
    api()?.setTool?.('connector');
  }

  function start() {
    mount();
    if (!observer && document.body) {
      observer = new MutationObserver(mount);
      observer.observe(document.body, { childList: true, subtree: true });
    }
    window.addEventListener('boo-canvas:statechange', onStateChange);
    ['selection-change', 'document-change', 'page-change', 'tool-change'].forEach((name) => {
      window.addEventListener(`boo-canvas:${name}`, () => {
        if (!panel?.hidden) render();
      });
    });
    window.addEventListener('boo-canvas:camera-change', () => {
      if (!panel?.hidden) positionPanel();
    });
    document.addEventListener('click', onDocumentClick);
    document.addEventListener('keydown', onKeyboard);
    window.addEventListener('resize', positionPanel);
    window.addEventListener('scroll', positionPicker, true);
  }

  function positionPanel() {
    if (!panel || panel.hidden || !trigger) return;
    const toolbarRect = trigger.getBoundingClientRect();
    const panelRect = panel.getBoundingClientRect();
    const margin = 12;
    const width = panelRect.width || 360;
    const height = panelRect.height || 520;
    const left = Math.max(margin, Math.min(window.innerWidth - width - margin, toolbarRect.right + 12));
    const top = Math.max(margin, Math.min(window.innerHeight - height - margin, toolbarRect.top + toolbarRect.height / 2 - height / 2));
    panel.style.left = `${left}px`;
    panel.style.top = `${top}px`;
  }

  function makePicker({ label, value, options, onChange, className = '' }) {
    const wrapper = document.createElement('div');
    wrapper.className = `boo-canvas-pro-picker ${className}`.trim();
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'boo-canvas-pro-picker-trigger';
    button.dataset.canvasProFocusKey = `picker:${label}`;
    button.setAttribute('aria-label', label);
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-expanded', 'false');
    button.innerHTML = `<span class="boo-canvas-pro-picker-value"></span><i class="ph ph-caret-down" aria-hidden="true"></i>`;
    const menu = document.createElement('div');
    menu.className = 'boo-canvas-pro-picker-menu';
    menu.setAttribute('role', 'listbox');
    menu.setAttribute('aria-label', label);
    menu.addEventListener('click', (event) => event.stopPropagation());
    let selectedValue = value;

    function updateLabel() {
      const chosen = options.find((option) => String(option.value) === String(selectedValue));
      button.querySelector('.boo-canvas-pro-picker-value').textContent = chosen?.label || label;
    }

    function close() {
      if (openPicker?.button !== button) return;
      menu.remove();
      button.setAttribute('aria-expanded', 'false');
      openPicker = null;
    }

    function choose(option) {
      if (!option) return;
      selectedValue = option.value;
      updateLabel();
      close();
      button.focus();
      onChange?.(selectedValue);
    }

    options.forEach((option, index) => {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'boo-canvas-pro-picker-option';
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(String(option.value) === String(selectedValue)));
      item.tabIndex = -1;
      item.dataset.index = String(index);
      item.textContent = option.label;
      item.addEventListener('click', () => choose(option));
      item.addEventListener('keydown', (event) => {
        const current = Number(item.dataset.index);
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault();
          event.stopPropagation();
          const next = (current + (event.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length;
          menu.querySelector(`[data-index="${next}"]`)?.focus();
        } else if (event.key === 'Home' || event.key === 'End') {
          event.preventDefault();
          event.stopPropagation();
          menu.querySelector(`[data-index="${event.key === 'Home' ? 0 : options.length - 1}"]`)?.focus();
        } else if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          choose(option);
        } else if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          close();
          button.focus();
        }
      });
      menu.appendChild(item);
    });

    button.addEventListener('click', () => {
      if (openPicker?.button === button) {
        close();
        return;
      }
      closePicker();
      document.body.appendChild(menu);
      button.setAttribute('aria-expanded', 'true');
      openPicker = { button, menu };
      positionPicker();
      menu.querySelector(`[aria-selected="true"]`)?.focus();
      if (!menu.contains(document.activeElement)) menu.querySelector('[role="option"]')?.focus();
    });
    button.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown' || event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        button.click();
      }
    });
    updateLabel();
    wrapper.appendChild(button);
    return { element: wrapper, getValue: () => selectedValue };
  }

  function closePicker() {
    if (!openPicker) return;
    openPicker.menu.remove();
    openPicker.button.setAttribute('aria-expanded', 'false');
    openPicker = null;
  }

  function positionPicker() {
    if (!openPicker) return;
    const rect = openPicker.button.getBoundingClientRect();
    const menu = openPicker.menu;
    const availableBelow = window.innerHeight - rect.bottom - 12;
    const maxHeight = Math.max(100, Math.min(300, availableBelow < 180 ? rect.top - 12 : availableBelow));
    menu.style.left = `${Math.max(12, Math.min(window.innerWidth - Math.max(rect.width, 220) - 12, rect.left))}px`;
    menu.style.width = `${Math.max(rect.width, 220)}px`;
    menu.style.maxHeight = `${maxHeight}px`;
    menu.style.top = availableBelow < 180 ? `${Math.max(12, rect.top - Math.min(menu.offsetHeight || 240, maxHeight) - 6)}px` : `${rect.bottom + 6}px`;
  }

  function commonProperties(selected, canvas) {
    const common = new Map();
    selected.forEach((item, index) => {
      const schema = canvas.getObjectSchema(item.type || 'stroke');
      const props = schema?.properties || {};
      if (index === 0) {
        Object.entries(props).forEach(([key, descriptor]) => common.set(key, descriptor));
      } else {
        Array.from(common.keys()).forEach((key) => {
          if (!Object.prototype.hasOwnProperty.call(props, key) || common.get(key)?.type !== props[key]?.type) common.delete(key);
        });
      }
    });
    return common;
  }

  function makePropertyControl(key, descriptor, currentValue, readOnly) {
    const label = descriptor.label || key;
    const row = document.createElement('label');
    row.className = 'boo-canvas-pro-property';
    const title = document.createElement('span');
    title.textContent = key === 'opacity' ? 'Прозрачность, %' : key === 'rotation' ? 'Поворот, °' : label;
    row.appendChild(title);
    if (descriptor.options?.length) {
      const picker = makePicker({
        label,
        value: descriptor.options.some((option) => (typeof option === 'object' ? option.value : option) === currentValue)
          ? currentValue
          : (typeof descriptor.options[0] === 'object' ? descriptor.options[0].value : descriptor.options[0]),
        options: descriptor.options.map((option) => typeof option === 'object' ? option : ({ value: option, label: String(option) })),
        className: 'boo-canvas-pro-property-picker',
        onChange: (value) => api()?.updateSelectedProperties?.({ [key]: value }, { source: 'canvas-pro', operation: 'property' }),
      });
      picker.element.querySelector('button').disabled = readOnly;
      row.appendChild(picker.element);
      return row;
    }
    if (descriptor.type === 'color') {
      const input = document.createElement('input');
      input.type = 'color';
      input.value = validColor(currentValue) || '#334155';
      input.dataset.canvasProFocusKey = `property:${key}`;
      input.setAttribute('aria-label', label);
      input.addEventListener('change', () => api()?.updateSelectedProperties?.({ [key]: input.value }, { source: 'canvas-pro', operation: 'property' }));
      input.disabled = readOnly;
      row.appendChild(input);
      return row;
    }
    if (descriptor.type === 'number') {
      const input = document.createElement('input');
      input.type = 'number';
      const percentOpacity = key === 'opacity' && Number.isFinite(descriptor.max) && descriptor.max <= 1;
      const initialValue = Number.isFinite(Number(currentValue))
        ? Number(currentValue)
        : (Number.isFinite(descriptor.max) ? descriptor.max : (descriptor.min ?? 1));
      input.value = String(percentOpacity ? Math.round(initialValue * 100) : initialValue);
      input.dataset.canvasProFocusKey = `property:${key}`;
      if (Number.isFinite(descriptor.min)) input.min = String(percentOpacity ? descriptor.min * 100 : descriptor.min);
      if (Number.isFinite(descriptor.max)) input.max = String(percentOpacity ? descriptor.max * 100 : descriptor.max);
      input.step = '1';
      input.setAttribute('aria-label', label);
      input.addEventListener('change', () => {
        const displayedValue = Number(input.value);
        const value = percentOpacity ? displayedValue / 100 : displayedValue;
        if (Number.isFinite(value)) api()?.updateSelectedProperties?.({ [key]: value }, { source: 'canvas-pro', operation: 'property' });
      });
      input.disabled = readOnly;
      row.appendChild(input);
      return row;
    }
    if (key === 'text' && ['text', 'string'].includes(descriptor.type)) {
      const input = document.createElement('textarea');
      input.value = typeof currentValue === 'string' ? currentValue : '';
      input.dataset.canvasProFocusKey = `property:${key}`;
      input.rows = 3;
      if (Number.isFinite(descriptor.maxLength)) input.maxLength = descriptor.maxLength;
      input.setAttribute('aria-label', label);
      input.addEventListener('change', () => api()?.updateSelectedProperties?.({ [key]: input.value }, { source: 'canvas-pro', operation: 'content' }));
      input.disabled = readOnly;
      row.classList.add('is-multiline');
      row.appendChild(input);
      return row;
    }
    if (key === 'annotationText' && ['text', 'string'].includes(descriptor.type)) {
      const editor = document.createElement('div');
      editor.className = 'boo-canvas-pro-annotation-editor';
      const field = document.createElement('label');
      field.className = 'boo-canvas-pro-property is-multiline';
      const title = document.createElement('span');
      title.textContent = label;
      const input = document.createElement('textarea');
      input.value = typeof currentValue === 'string' ? currentValue : '';
      input.dataset.canvasProFocusKey = 'property:annotationText';
      input.rows = 3;
      if (Number.isFinite(descriptor.maxLength)) input.maxLength = descriptor.maxLength;
      input.setAttribute('aria-label', label);
      field.append(title, input);
      const save = makeButton({
        label: 'Сохранить подпись',
        icon: 'ph-floppy-disk',
        className: 'boo-canvas-pro-annotation-save',
        action: () => invoke('updateSelectedProperties', { annotationText: input.value }, { source: 'canvas-pro', operation: 'image-annotation' }),
      });
      save.disabled = readOnly;
      input.disabled = readOnly;
      editor.append(field, save);
      return editor;
    }
    if (key === 'frameTitle' && ['text', 'string'].includes(descriptor.type)) {
      const input = document.createElement('input');
      input.type = 'text';
      input.value = typeof currentValue === 'string' ? currentValue : '';
      input.dataset.canvasProFocusKey = `property:${key}`;
      if (Number.isFinite(descriptor.maxLength)) input.maxLength = descriptor.maxLength;
      input.setAttribute('aria-label', label);
      input.addEventListener('change', () => api()?.updateSelectedProperties?.({ [key]: input.value }, { source: 'canvas-pro', operation: 'frame-title' }));
      input.disabled = readOnly;
      row.appendChild(input);
      return row;
    }
    return null;
  }

  function makeCropControl(selected, descriptor, readOnly) {
    const row = document.createElement('fieldset');
    row.className = 'boo-canvas-pro-crop-control';
    row.disabled = readOnly;
    const legend = document.createElement('legend');
    legend.textContent = descriptor.label || 'Обрезка';
    row.appendChild(legend);

    const crop = normalizeCrop(selected[0].crop);
    const mixed = selected.some((item) => JSON.stringify(normalizeCrop(item.crop)) !== JSON.stringify(crop));
    if (mixed) {
      const note = document.createElement('p');
      note.className = 'boo-canvas-pro-mixed-note';
      note.textContent = 'У изображений разные области обрезки. Новое значение применится ко всем.';
      row.appendChild(note);
    }

    const fields = [
      { key: 'x', label: 'Слева, %' },
      { key: 'y', label: 'Сверху, %' },
      { key: 'width', label: 'Видимая ширина, %' },
      { key: 'height', label: 'Видимая высота, %' },
    ];
    const grid = document.createElement('div');
    grid.className = 'boo-canvas-pro-crop-grid';
    const inputs = new Map();
    const status = document.createElement('p');
    status.className = 'boo-canvas-pro-crop-status';
    status.setAttribute('aria-live', 'polite');

    const commit = () => {
      const next = {};
      fields.forEach(({ key }) => { next[key] = Number(inputs.get(key).value) / 100; });
      const valid = next.x >= 0 && next.y >= 0 && next.width >= 0.1 && next.height >= 0.1
        && next.x + next.width <= 1 && next.y + next.height <= 1;
      inputs.forEach((input) => input.setAttribute('aria-invalid', String(!valid)));
      if (!valid) {
        status.textContent = 'Оставьте не менее 10% ширины и высоты, не выходя за границы изображения.';
        return;
      }
      const updated = api()?.updateSelectedProperties?.({ crop: next }, { source: 'canvas-pro', operation: 'image-crop' });
      status.textContent = updated === false ? 'Не удалось применить обрезку.' : '';
    };

    fields.forEach(({ key, label }) => {
      const field = document.createElement('label');
      field.className = 'boo-canvas-pro-crop-field';
      const caption = document.createElement('span');
      caption.textContent = label;
      const input = document.createElement('input');
      input.type = 'number';
      input.min = key === 'width' || key === 'height' ? '10' : '0';
      input.max = '100';
      input.step = '1';
      input.value = String(Math.round(crop[key] * 100));
      input.dataset.canvasProFocusKey = `crop:${key}`;
      input.setAttribute('aria-label', `${label}, процентов`);
      input.addEventListener('change', commit);
      inputs.set(key, input);
      field.append(caption, input);
      grid.appendChild(field);
    });
    row.append(grid, status);
    return row;
  }

  function normalizeCrop(value) {
    const crop = value && typeof value === 'object' ? value : {};
    return {
      x: Number.isFinite(crop.x) ? crop.x : 0,
      y: Number.isFinite(crop.y) ? crop.y : 0,
      width: Number.isFinite(crop.width) ? crop.width : 1,
      height: Number.isFinite(crop.height) ? crop.height : 1,
    };
  }

  function plural(count, one, few, many) {
    const value = Math.abs(count) % 100;
    const last = value % 10;
    if (value > 10 && value < 20) return many;
    if (last > 1 && last < 5) return few;
    return last === 1 ? one : many;
  }

  function objectLabel(item) {
    const canvas = api();
    const schema = canvas?.getObjectSchema?.(item.type || 'stroke');
    if (schema?.label) return schema.label.toLowerCase();
    const names = { stroke: 'линия', highlighter: 'маркер', shape: 'фигура', connector: 'соединитель', text: 'текст', image: 'изображение', math: 'формула', note: 'заметка', stamp: 'объект' };
    return names[item.type] || 'объект';
  }

  function validColor(value) {
    return typeof value === 'string' && /^#[\da-f]{6}$/i.test(value) ? value : null;
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
