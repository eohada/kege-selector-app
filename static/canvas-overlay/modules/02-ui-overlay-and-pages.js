function createOverlay() {
  overlay = document.createElement('div');
  overlay.className = 'boo-canvas-overlay boo-bg-dots';
  if (isReadOnly) overlay.classList.add('is-read-only');
  overlay.dataset.tool = tool;

  canvas = document.createElement('canvas');
  canvas.setAttribute('aria-label', 'Область интерактивной доски BooStudy.');
  canvas.tabIndex = 0;
  overlay.appendChild(canvas);

  // Interactive DOM Object Layer
  objectLayer = document.createElement('div');
  objectLayer.className = 'boo-canvas-object-layer';
  overlay.appendChild(objectLayer);

  // Selection Bounding Box
  selectionBox = document.createElement('div');
  selectionBox.className = 'boo-canvas-selection-box';
  selectionBox.style.display = 'none';

  // 8 Resize Handles + Rotation Handle
  const handles = ['tl', 'tc', 'tr', 'mr', 'br', 'bc', 'bl', 'ml'];
  handles.forEach((h) => {
    const handleEl = document.createElement('div');
    handleEl.className = `boo-canvas-handle handle-${h}`;
    handleEl.dataset.handle = h;
    handleEl.addEventListener('pointerdown', (e) => onHandlePointerDown(e, h));
    selectionBox.appendChild(handleEl);
  });

  const rotHandle = document.createElement('div');
  rotHandle.className = 'boo-canvas-handle handle-rot';
  rotHandle.title = 'Повернуть объект';
  rotHandle.addEventListener('pointerdown', onRotatePointerDown);
  selectionBox.appendChild(rotHandle);

  overlay.appendChild(selectionBox);

  // Marquee Selection Box
  marqueeBox = document.createElement('div');
  marqueeBox.className = 'boo-canvas-marquee';
  marqueeBox.style.display = 'none';
  overlay.appendChild(marqueeBox);

  // Topmost Canvas for Laser Pointer (ALWAYS on top of all elements)
  laserCanvas = document.createElement('canvas');
  laserCanvas.className = 'boo-canvas-laser-top';
  laserCanvas.setAttribute('aria-hidden', 'true');
  laserCanvas.style.pointerEvents = 'none';
  laserCanvas.style.position = 'absolute';
  laserCanvas.style.top = '0';
  laserCanvas.style.left = '0';
  laserCanvas.style.width = '100%';
  laserCanvas.style.height = '100%';
  laserCanvas.style.zIndex = '2147483647';
  overlay.appendChild(laserCanvas);
  laserCtx = laserCanvas.getContext('2d');

  // Floating Context Bar
  createContextBar();

  document.body.appendChild(overlay);
  ctx = canvas.getContext('2d');

  // Canvas & Pointer Interaction Events
  canvas.addEventListener('pointerdown', onPointerDown);
  window.addEventListener('pointermove', onPointerMove);
  window.addEventListener('pointerup', onPointerUp);
  window.addEventListener('pointercancel', onPointerCancel);
  canvas.addEventListener('pointerleave', () => {
    if (tool === 'laser' && isPointerDown) {
      realtimeSyncAdapter?.onLaserMove?.(null, false);
    }
  });
  canvas.addEventListener('contextmenu', (e) => e.preventDefault());
  canvas.addEventListener('dblclick', (e) => {
    if (isReadOnly) return;
    const origin = canvasOrigin();
    const screenX = e.clientX - origin.left;
    const screenY = e.clientY - origin.top;
    const hit = hitTest(screenX, screenY);
    if (hit) {
      if (hit.type === 'text') {
        const p = hit.points[0];
        const activeRect = getActiveTaskContentRect();
        const sp = pointToScreen(p, hit, activeRect);
        beginTextEntry({ clientX: sp.x, clientY: sp.y }, hit.space, p, hit);
      } else if (hit.type === 'math') {
        openMathModal(hit);
      }
    }
  });

  overlay.addEventListener('wheel', onWheel, { passive: false });

  // Drag & Drop
  overlay.addEventListener('dragover', (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  });
  overlay.addEventListener('drop', (e) => {
    e.preventDefault();
    if (isReadOnly) return;
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      compressAndInsertImage(e.dataTransfer.files[0], e.clientX, e.clientY);
    }
  });
}

// --- Left Dock Toolbar ---

function createToolbar() {
  toolbar = document.createElement('div');
  toolbar.className = 'boo-canvas-toolbar tw-canvas-toolbar-polished';
  toolbar.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    onToolbarDragStart(e);
  });
  toolbar.addEventListener('mousedown', (e) => e.stopPropagation());
  toolbar.addEventListener('pointerup', (e) => e.stopPropagation());
  toolbar.addEventListener('mouseup', (e) => e.stopPropagation());

  // 1. Select (V) / Lasso toggle
  const selectBtn = mkBtn('ph-cursor', 'Выделение (V) / Двойной клик: Лассо', () => {
    if (tool === 'select') setTool('lasso');
    else setTool('select');
  });
  selectBtn.id = 'boo-tb-select';
  toolbar.appendChild(selectBtn);

  // 2. Hand / Pan (H)
  const panBtn = mkBtn('ph-hand', 'Рука / Перемещение (H)', () => setTool('pan'));
  panBtn.id = 'boo-tb-pan';
  toolbar.appendChild(panBtn);

  // 2b. Review Layer Toggle (L)
  const reviewLayerBtn = mkBtn('ph-eye', 'Пометки проверки (L) — скрыть / показать слой учителя', () => {
    toggleTeacherLayer();
  });
  reviewLayerBtn.id = 'boo-tb-review-layer';
  reviewLayerBtn.classList.add('tb-review-layer-btn');
  reviewLayerBtn.style.display = 'none';
  toolbar.appendChild(reviewLayerBtn);

  // 3. Pen / Brush Flyout (P)
  const penBtn = mkBtn('ph-pencil-simple-line', 'Кисти и перья (P) — нажмите для выбора', () => {
    const brushIds = ['pen', 'ballpoint', 'fountain_pen', 'pencil', 'brush', 'felt_tip', 'highlighter', 'neon', 'airbrush', 'dashed_pen'];
    if (!brushIds.includes(tool)) {
      setTool(currentBrush || 'ballpoint');
    }
    toggleBrushMenu();
  });
  penBtn.id = 'boo-tb-pen';
  penBtn.classList.add('active', 'tb-btn-has-menu');
  toolbar.appendChild(penBtn);

  // 4. Color & Thickness Quick Button (opens detailed props popover)
  const propsBtn = document.createElement('button');
  propsBtn.type = 'button';
  propsBtn.className = 'tb-props-btn';
  propsBtn.id = 'boo-tb-props';
  propsBtn.title = 'Параметры кисти, цвет и размер';
  propsBtn.setAttribute('aria-label', propsBtn.title);
  propsBtn.innerHTML = `
    <span class="tb-props-swatch" style="background-color: ${penColor}"></span>
    <span class="tb-props-size-badge">${penSize}</span>
  `;
  propsBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
  propsBtn.addEventListener('mousedown', (e) => e.stopPropagation());
  propsBtn.addEventListener('pointerup', (e) => e.stopPropagation());
  propsBtn.addEventListener('mouseup', (e) => e.stopPropagation());
  propsBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    togglePropPopover();
  });
  toolbar.appendChild(propsBtn);

  // 5. Shapes Flyout (R)
  const shapeBtn = mkBtn('ph-rectangle', 'Библиотека фигур 2D/3D (R)', () => {
    if (selectedIds.size === 0 && tool !== 'shape' && !ALL_SHAPE_IDS.includes(tool)) {
      setTool('shape');
    }
    toggleShapesMenu();
  });
  shapeBtn.id = 'boo-tb-shape';
  shapeBtn.classList.add('tb-btn-has-menu');
  toolbar.appendChild(shapeBtn);

  // 6. Eraser (E) with thickness menu
  const eraserBtn = mkBtn('ph-eraser', `Ластик (E) — ${eraserSize}px`, () => {
    if (tool !== 'eraser_stroke' && tool !== 'eraser_object') {
      setTool('eraser_stroke');
    }
    toggleEraserMenu();
  });
  eraserBtn.id = 'boo-tb-eraser';
  eraserBtn.classList.add('tb-btn-has-menu');
  toolbar.appendChild(eraserBtn);

  // 7. More Tools Flyout (...)
  const moreBtn = mkBtn('ph-dots-three-outline-vertical', 'Ещё инструменты', () => {
    toggleMoreMenu();
  });
  moreBtn.id = 'boo-tb-more';
  moreBtn.classList.add('tb-btn-has-menu');
  toolbar.appendChild(moreBtn);

  toolbar.appendChild(mkSep());

  // 17. Undo & Redo
  const undoBtn = mkBtn('ph-arrow-counter-clockwise', 'Отменить (Ctrl+Z)', undo);
  undoBtn.id = 'boo-tb-undo';
  toolbar.appendChild(undoBtn);

  const redoBtn = mkBtn('ph-arrow-clockwise', 'Вернуть (Ctrl+Y)', redo);
  redoBtn.id = 'boo-tb-redo';
  toolbar.appendChild(redoBtn);

  // 18. Export
  const exportBtn = mkBtn('ph-export', 'Экспорт доски (PNG/SVG/PDF/JSON)', () => openExportModal());
  exportBtn.id = 'boo-tb-export';
  toolbar.appendChild(exportBtn);

  // 19. Clear All
  const clearBtn = mkBtn('ph-trash', 'Очистить страницу', () => {
    if (!strokes.length) return;
    toggleClearConfirm();
  });
  clearBtn.id = 'boo-tb-clear';
  toolbar.appendChild(clearBtn);

  // 20. Close (Overlay mode)
  const closeBtn = mkBtn('ph-x', 'Закрыть холст (Esc)', close);
  closeBtn.className += ' tb-close-btn';
  toolbar.appendChild(closeBtn);

  document.body.appendChild(toolbar);
  if (isReadOnly) toolbar.classList.add('is-read-only');
  toolbar.style.display = 'none';
  setTool(tool);
  updateShapeIcon();
}

// --- Extended Shapes Flyout Menu ---

function createShapesMenu() {
  shapesMenu = document.createElement('div');
  shapesMenu.className = 'boo-canvas-shapes-menu';
  shapesMenu.style.display = 'none';

  // 1. Stroke Color Section
  const colorSec = document.createElement('div');
  colorSec.className = 'boo-shapes-menu-section';
  colorSec.innerHTML = `
    <div class="boo-shapes-menu-label">
      <span>Цвет контура</span>
    </div>
  `;
  const colorGrid = document.createElement('div');
  colorGrid.className = 'boo-brush-color-grid';
  COLOR_PRESETS.forEach((c) => {
    const sw = document.createElement('button');
    sw.type = 'button';
    sw.className = 'boo-brush-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
    sw.dataset.color = c;
    sw.style.backgroundColor = c;
    sw.title = c;
    sw.setAttribute('aria-label', `Цвет контура ${c}`);
    sw.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenColor(c);
    });
    colorGrid.appendChild(sw);
  });
  const customLabel = document.createElement('label');
  customLabel.className = 'boo-brush-custom-color';
  customLabel.title = 'Свой цвет';
  customLabel.innerHTML = `
    <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
    <input type="color" class="boo-brush-native-color" value="${penColor}">
  `;
  const nativeColorInput = customLabel.querySelector('input');
  nativeColorInput.addEventListener('input', (e) => setPenColor(e.target.value));
  colorGrid.appendChild(customLabel);
  colorSec.appendChild(colorGrid);
  shapesMenu.appendChild(colorSec);

  // 2. Fill Style Section
  const fillSec = document.createElement('div');
  fillSec.className = 'boo-shapes-menu-section';
  fillSec.innerHTML = `
    <div class="boo-shapes-menu-label">
      <span>Заливка фигуры</span>
    </div>
    <div class="boo-shapes-fill-group">
      <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'none' ? 'active' : ''}" data-fill="none">
        <i class="ph-bold ph-square" style="font-size: 13px;"></i>
        <span>Контур</span>
      </button>
      <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'semi' ? 'active' : ''}" data-fill="semi">
        <i class="ph-bold ph-square-half" style="font-size: 13px;"></i>
        <span>25% фон</span>
      </button>
      <button type="button" class="boo-shapes-fill-btn ${shapeFill === 'solid' ? 'active' : ''}" data-fill="solid">
        <i class="ph-bold ph-square" style="font-size: 13px; opacity: 0.9;"></i>
        <span>Сплошная</span>
      </button>
    </div>
  `;
  fillSec.querySelectorAll('.boo-shapes-fill-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setShapeFill(btn.dataset.fill);
    });
  });
  shapesMenu.appendChild(fillSec);

  // 3. Stroke Width Section
  const strokeWidthSec = document.createElement('div');
  strokeWidthSec.className = 'boo-shapes-menu-section';
  strokeWidthSec.innerHTML = `
    <div class="boo-shapes-menu-label">
      <span>Толщина контура</span>
      <span class="boo-brush-size-val" id="boo-shape-size-text">${penSize}px</span>
    </div>
    <div class="boo-brush-size-presets">
      <button type="button" class="boo-brush-size-btn ${penSize === 1 ? 'active' : ''}" data-size="1">1px</button>
      <button type="button" class="boo-brush-size-btn ${penSize === 2 ? 'active' : ''}" data-size="2">2px</button>
      <button type="button" class="boo-brush-size-btn ${penSize === 4 ? 'active' : ''}" data-size="4">4px</button>
      <button type="button" class="boo-brush-size-btn ${penSize === 8 ? 'active' : ''}" data-size="8">8px</button>
    </div>
  `;
  strokeWidthSec.querySelectorAll('.boo-brush-size-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenSize(Number(btn.dataset.size));
      const txt = document.getElementById('boo-shape-size-text');
      if (txt) txt.textContent = `${penSize}px`;
    });
  });
  shapesMenu.appendChild(strokeWidthSec);

  // 4. Shape Categories
  const categories = [
    {
      title: 'Основные 2D',
      shapes: [
        { id: 'rectangle', icon: 'ph-rectangle', title: 'Прямоугольник (R)' },
        { id: 'square', icon: 'ph-square', title: 'Квадрат (строгий 1:1)' },
        { id: 'rounded-rect', icon: 'ph-square', title: 'Скруглённый прямоугольник' },
        { id: 'circle', icon: 'ph-circle', title: 'Круг (строгий 1:1)' },
        { id: 'ellipse', icon: 'ph-circle', title: 'Эллипс (O)' },
        { id: 'semicircle', icon: 'ph-circle-half', title: 'Полукруг' },
      ]
    },
    {
      title: 'Геометрия и многоугольники',
      shapes: [
        { id: 'triangle', icon: 'ph-triangle', title: 'Треугольник' },
        { id: 'right-triangle', icon: 'ph-polygon', title: 'Прямоугольный треугольник' },
        { id: 'equilateral-triangle', icon: 'ph-triangle', title: 'Равносторонний треугольник' },
        { id: 'rhombus', icon: 'ph-diamond', title: 'Ромб' },
        { id: 'parallelogram', icon: 'ph-parallelogram', title: 'Параллелограмм' },
        { id: 'trapezoid', icon: 'ph-trapezoid', title: 'Трапеция' },
        { id: 'polygon', icon: 'ph-hexagon', title: 'Правильный 6-угольник' },
        { id: 'star', icon: 'ph-star', title: '5-конечная звезда' },
      ]
    },
    {
      title: 'Специальные и аннотации',
      shapes: [
        { id: 'callout', icon: 'ph-chat-circle-dots', title: 'Выноска с текстом' },
        { id: 'brackets', icon: 'ph-brackets-curly', title: 'Фигурные скобки' },
      ]
    },
    {
      title: '3D Фигуры',
      shapes: [
        { id: 'cube', icon: 'ph-cube', title: '3D Куб' },
        { id: 'cylinder', icon: 'ph-cylinder', title: '3D Цилиндр' },
        { id: 'cone', icon: 'ph-funnel', title: '3D Конус' },
        { id: 'pyramid', icon: 'ph-triangle', title: '3D Пирамида' },
      ]
    },
    {
      title: 'Линии и связи',
      shapes: [
        { id: 'line', icon: 'ph-line-segment', title: 'Прямая линия (L)' },
        { id: 'arrow', icon: 'ph-arrow-up-right', title: 'Стрелка' },
        { id: 'double-arrow', icon: 'ph-arrows-horizontal', title: 'Двусторонняя стрелка' },
        { id: 'curved-arrow', icon: 'ph-arrow-bend-right-up', title: 'Изогнутая стрелка' },
      ]
    },
    {
      title: 'Блок-схемы',
      shapes: [
        { id: 'process', icon: 'ph-square', title: 'Процесс (прямоугольник)' },
        { id: 'decision', icon: 'ph-diamond', title: 'Условие (ромб)' },
        { id: 'io', icon: 'ph-parallelogram', title: 'Ввод / Вывод' },
        { id: 'terminal', icon: 'ph-pill', title: 'Начало / Конец' },
      ]
    }
  ];

  categories.forEach((cat) => {
    const catHead = document.createElement('div');
    catHead.className = 'boo-shapes-menu-label';
    catHead.style.marginTop = '4px';
    catHead.textContent = cat.title;
    shapesMenu.appendChild(catHead);

    const grid = document.createElement('div');
    grid.className = 'boo-shapes-grid';

    cat.shapes.forEach((s) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'tb-shape-opt' + (currentShape === s.id ? ' active' : '');
      btn.dataset.shape = s.id;
      btn.title = s.title;
      btn.setAttribute('aria-label', s.title);
      btn.innerHTML = `<i class="ph-bold ${s.icon}"></i>`;
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        currentShape = s.id;
        const isConn = ['line', 'arrow', 'double-arrow', 'curved-arrow'].includes(s.id);
        if (getLiveSelectedStrokes().length > 0) {
          commitSelectedMutation((currentSelection) => {
            currentSelection.forEach((stroke) => {
              stroke.type = isConn ? 'connector' : 'shape';
              stroke.shape = s.id;
              stroke.fill = shapeFill;
              stroke.fillColor = penColor;
            });
            return currentSelection;
          });
        } else {
          setTool('shape');
        }
        toggleShapesMenu(false);
        updateShapeIcon();
      });
      grid.appendChild(btn);
    });
    shapesMenu.appendChild(grid);
  });

  document.body.appendChild(shapesMenu);
}

// --- Extended Brush Flyout Menu ---

function createBrushMenu() {
  brushMenu = document.createElement('div');
  brushMenu.className = 'boo-canvas-brush-menu';
  brushMenu.style.display = 'none';

  // 1. Color Palette Section
  const colorSec = document.createElement('div');
  colorSec.className = 'boo-brush-menu-section';
  colorSec.innerHTML = `
    <div class="boo-brush-menu-label">
      <span>Цвет линии</span>
    </div>
  `;
  const colorGrid = document.createElement('div');
  colorGrid.className = 'boo-brush-color-grid';
  COLOR_PRESETS.forEach((c) => {
    const sw = document.createElement('button');
    sw.type = 'button';
    sw.className = 'boo-brush-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
    sw.dataset.color = c;
    sw.style.backgroundColor = c;
    sw.title = c;
    sw.setAttribute('aria-label', `Выбрать цвет ${c}`);
    sw.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenColor(c);
    });
    colorGrid.appendChild(sw);
  });
  const customLabel = document.createElement('label');
  customLabel.className = 'boo-brush-custom-color';
  customLabel.title = 'Свой цвет';
  customLabel.innerHTML = `
    <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
    <input type="color" class="boo-brush-native-color" value="${penColor}">
  `;
  const nativeColorInput = customLabel.querySelector('input');
  nativeColorInput.addEventListener('input', (e) => {
    setPenColor(e.target.value);
  });
  colorGrid.appendChild(customLabel);
  colorSec.appendChild(colorGrid);
  brushMenu.appendChild(colorSec);

  // 2. Thickness / Size Section
  const sizeSec = document.createElement('div');
  sizeSec.className = 'boo-brush-menu-section';
  sizeSec.innerHTML = `
    <div class="boo-brush-menu-label">
      <span>Толщина</span>
      <span class="boo-brush-size-val" id="boo-brush-size-text">${penSize}px</span>
    </div>
  `;
  const sizePresets = document.createElement('div');
  sizePresets.className = 'boo-brush-size-presets';
  SIZE_PRESETS.forEach((p) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'boo-brush-size-btn' + (penSize === p.size ? ' active' : '');
    b.dataset.size = p.size;
    b.title = `${p.name} (${p.label})`;
    b.setAttribute('aria-label', `${p.name} (${p.label})`);
    b.innerHTML = `<span class="size-dot" style="width: ${p.dot}px; height: ${p.dot}px;"></span><span>${p.label}</span>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenSize(p.size);
    });
    sizePresets.appendChild(b);
  });
  sizeSec.appendChild(sizePresets);

  const slider = document.createElement('input');
  slider.type = 'range';
  slider.className = 'boo-brush-slider';
  slider.id = 'boo-brush-slider';
  slider.min = '1';
  slider.max = '28';
  slider.value = String(penSize);
  slider.addEventListener('input', (e) => {
    setPenSize(Number(e.target.value));
  });
  sizeSec.appendChild(slider);
  brushMenu.appendChild(sizeSec);

  // 3. Airbrush Density Section
  const airbrushDensitySec = document.createElement('div');
  airbrushDensitySec.className = 'boo-brush-menu-section';
  airbrushDensitySec.id = 'boo-airbrush-density-section';
  airbrushDensitySec.style.display = (currentBrush === 'airbrush' || tool === 'airbrush') ? 'flex' : 'none';
  airbrushDensitySec.innerHTML = `
    <div class="boo-brush-menu-label">
      <span>Плотность распыления</span>
      <span class="boo-brush-size-val" id="boo-airbrush-density-text">${Math.round(airbrushDensity * 100)}%</span>
    </div>
    <div class="boo-brush-size-presets">
      <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.25 ? 'active' : ''}" data-density="0.25">25%</button>
      <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.5 ? 'active' : ''}" data-density="0.5">50%</button>
      <button type="button" class="boo-brush-density-btn ${airbrushDensity === 0.75 ? 'active' : ''}" data-density="0.75">75%</button>
      <button type="button" class="boo-brush-density-btn ${airbrushDensity === 1 ? 'active' : ''}" data-density="1">100%</button>
    </div>
    <input type="range" class="boo-brush-slider" id="boo-airbrush-density-slider" min="15" max="100" value="${Math.round(airbrushDensity * 100)}">
  `;
  airbrushDensitySec.querySelectorAll('.boo-brush-density-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setAirbrushDensity(Number(btn.dataset.density));
    });
  });
  const densitySlider = airbrushDensitySec.querySelector('#boo-airbrush-density-slider');
  densitySlider.addEventListener('input', (e) => {
    setAirbrushDensity(Number(e.target.value) / 100);
  });
  brushMenu.appendChild(airbrushDensitySec);

  // 4. Brush Engine Selection
  const brushesLabel = document.createElement('div');
  brushesLabel.className = 'boo-brush-menu-label';
  brushesLabel.style.padding = '4px 2px 0 2px';
  brushesLabel.innerHTML = `<span>Тип кисти / пера</span>`;
  brushMenu.appendChild(brushesLabel);

  const brushes = [
    { id: 'fountain_pen', icon: 'ph-pen-nib', title: 'Каллиграфическое перо', desc: 'Скошенное перо, динамическая толщина' },
    { id: 'ballpoint', icon: 'ph-pencil-simple-line', title: 'Шариковая ручка', desc: 'Чёткая гладкая линия для записей' },
    { id: 'pencil', icon: 'ph-pencil', title: 'Графитный карандаш', desc: 'Текстура графита и бумажного зерна' },
    { id: 'brush', icon: 'ph-paint-brush', title: 'Художественная кисть', desc: 'Мягкий акварельный мазок щетиной' },
    { id: 'felt_tip', icon: 'ph-pen', title: 'Фломастер (скетч)', desc: 'Сочный цвет для скетчноутинга' },
    { id: 'highlighter', icon: 'ph-highlighter', title: 'Текстовыделитель', desc: 'Полупрозрачный маркер multiply' },
    { id: 'neon', icon: 'ph-sparkle', title: 'Неоновое перо (Glow)', desc: 'Светящийся люминесцентный ореол' },
    { id: 'airbrush', icon: 'ph-spray-bottle', title: 'Аэрограф (спрей)', desc: 'Мягкое распыление микро-точек' },
    { id: 'dashed_pen', icon: 'ph-line-dashed', title: 'Технический пунктир', desc: 'Прерывистая чертёжная линия' },
  ];

  brushes.forEach((b) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'tb-brush-opt' + ((tool === b.id || currentBrush === b.id) ? ' active' : '');
    btn.dataset.brush = b.id;
    btn.innerHTML = `
      <i class="ph-bold ${b.icon}"></i>
      <div class="tb-brush-text">
        <span class="tb-brush-title">${b.title}</span>
        <span class="tb-brush-desc">${b.desc}</span>
      </div>
    `;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      currentBrush = b.id;
      brushMenu.querySelectorAll('.tb-brush-opt').forEach((opt) => opt.classList.remove('active'));
      btn.classList.add('active');
      if (airbrushDensitySec) {
        airbrushDensitySec.style.display = b.id === 'airbrush' ? 'flex' : 'none';
      }
      const nextTool = b.id === 'highlighter' ? 'highlighter' : b.id;
      if (getLiveSelectedStrokes().length > 0) {
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((stroke) => {
            if (b.id === 'highlighter') {
              stroke.type = 'highlighter';
              stroke.brush = 'highlighter';
              stroke.opacity = 0.38;
              stroke.color = stroke.color || highlighterColor;
              stroke.width = Math.max(16, penSize * 3.5);
            } else {
              stroke.type = 'stroke';
              stroke.brush = b.id;
              stroke.width = getBrushDefaultWidth(b.id, nextTool);
              stroke.opacity = getBrushDefaultOpacity(b.id, nextTool);
              if (b.id === 'dashed_pen') stroke.style = 'dashed';
              else if (stroke.style === 'dashed') stroke.style = 'solid';
            }
          });
          return currentSelection;
        });
      }
      setTool(nextTool);
      toggleBrushMenu(false);
      updateBrushIcon();
    });
    brushMenu.appendChild(btn);
  });

  document.body.appendChild(brushMenu);
}

// --- Extended Laser Pointer Flyout Menu ---

function createLaserMenu() {
  laserMenu = document.createElement('div');
  laserMenu.className = 'boo-canvas-laser-menu';
  laserMenu.style.display = 'none';

  // 1. Color Palette Section
  const colorSec = document.createElement('div');
  colorSec.className = 'boo-laser-menu-section';
  colorSec.innerHTML = `
    <div class="boo-laser-menu-label">
      <span>Цвет лазера</span>
    </div>
  `;
  const colorGrid = document.createElement('div');
  colorGrid.className = 'boo-laser-color-grid';
  LASER_COLOR_PRESETS.forEach((preset) => {
    const sw = document.createElement('button');
    sw.type = 'button';
    sw.className = 'boo-laser-color-swatch' + (laserColor.toLowerCase() === preset.color.toLowerCase() ? ' active' : '');
    sw.dataset.color = preset.color;
    sw.style.backgroundColor = preset.color;
    sw.title = preset.name;
    sw.setAttribute('aria-label', preset.name);
    sw.addEventListener('click', (e) => {
      e.stopPropagation();
      setLaserColor(preset.color);
    });
    colorGrid.appendChild(sw);
  });

  // Native Color Picker
  const customLabel = document.createElement('label');
  customLabel.className = 'boo-laser-custom-color';
  customLabel.title = 'Свой цвет лазера';
  customLabel.innerHTML = `
    <i class="ph-bold ph-plus" style="font-size: 13px;"></i>
    <input type="color" class="boo-laser-native-color" value="${laserColor}">
  `;
  const nativeColorInput = customLabel.querySelector('input');
  nativeColorInput.addEventListener('input', (e) => {
    setLaserColor(e.target.value);
  });
  colorGrid.appendChild(customLabel);
  colorSec.appendChild(colorGrid);
  laserMenu.appendChild(colorSec);

  // 2. Thickness / Size Section
  const sizeSec = document.createElement('div');
  sizeSec.className = 'boo-laser-menu-section';
  sizeSec.innerHTML = `
    <div class="boo-laser-menu-label">
      <span>Толщина луча</span>
      <span class="boo-laser-size-val" id="boo-laser-size-text">${laserWidth}px</span>
    </div>
  `;
  const sizePresets = document.createElement('div');
  sizePresets.className = 'boo-laser-size-presets';
  LASER_SIZE_PRESETS.forEach((p) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'boo-laser-size-btn' + (laserWidth === p.width ? ' active' : '');
    b.dataset.width = p.width;
    b.title = `${p.label} (${p.name})`;
    b.textContent = p.label;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      setLaserWidth(p.width);
    });
    sizePresets.appendChild(b);
  });
  sizeSec.appendChild(sizePresets);

  const slider = document.createElement('input');
  slider.type = 'range';
  slider.className = 'boo-brush-slider';
  slider.id = 'boo-laser-slider';
  slider.min = '3';
  slider.max = '20';
  slider.value = String(laserWidth);
  slider.addEventListener('input', (e) => {
    setLaserWidth(Number(e.target.value));
  });
  sizeSec.appendChild(slider);
  laserMenu.appendChild(sizeSec);

  document.body.appendChild(laserMenu);
}

function setLaserColor(c) {
  if (!c) return;
  laserColor = c;
  try {
    localStorage.setItem('boo_whiteboard_laser_color', c);
  } catch (_) {}
  updateLaserUi();
}

function setLaserWidth(w) {
  if (!w || isNaN(w)) return;
  laserWidth = Math.max(2, Math.min(30, Number(w)));
  try {
    localStorage.setItem('boo_whiteboard_laser_width', String(laserWidth));
  } catch (_) {}
  updateLaserUi();
}

function updateLaserUi() {
  const ind = toolbar?.querySelector('.tb-laser-indicator');
  if (ind) {
    ind.style.backgroundColor = laserColor;
    ind.style.boxShadow = `0 0 6px ${laserColor}`;
  }
  if (!laserMenu) return;
  laserMenu.querySelectorAll('.boo-laser-color-swatch').forEach((sw) => {
    sw.classList.toggle('active', sw.dataset.color?.toLowerCase() === laserColor.toLowerCase());
  });
  const nativeInp = laserMenu.querySelector('.boo-laser-native-color');
  if (nativeInp) nativeInp.value = laserColor;
  laserMenu.querySelectorAll('.boo-laser-size-btn').forEach((b) => {
    b.classList.toggle('active', Number(b.dataset.width) === laserWidth);
  });
  const sizeText = document.getElementById('boo-laser-size-text');
  if (sizeText) sizeText.textContent = `${laserWidth}px`;
  const slider = document.getElementById('boo-laser-slider');
  if (slider) slider.value = String(laserWidth);
}

// --- Contextual Floating Action Bar ---

function createContextBar() {
  contextBar = document.createElement('div');
  contextBar.className = 'boo-canvas-context-bar';
  contextBar.style.display = 'none';
  overlay.appendChild(contextBar);
}

const BOARD_HISTORY_MAX_ACTIONS = 50;
const BOARD_HISTORY_MAX_BYTES = 16 * 1024 * 1024;
let boardHistorySnapshotBytes = 0;

function cloneBoardHistoryStroke(stroke) {
  return JSON.parse(JSON.stringify(stroke));
}

function clearBoardRedoHistory() {
  boardRedoHistory.forEach((action) => { boardHistorySnapshotBytes -= action.bytes || 0; });
  boardRedoHistory = [];
  redoStack = [];
}

function pushBoardUndoHistoryAction(action) {
  if (!action || (action.bytes || 0) > BOARD_HISTORY_MAX_BYTES) return false;
  clearBoardRedoHistory();
  while (boardUndoHistory.length && (boardUndoHistory.length >= BOARD_HISTORY_MAX_ACTIONS
    || boardHistorySnapshotBytes + action.bytes > BOARD_HISTORY_MAX_BYTES)) {
    const discarded = boardUndoHistory.shift();
    boardHistorySnapshotBytes -= discarded.bytes || 0;
  }
  boardUndoHistory.push(action);
  boardHistorySnapshotBytes += action.bytes || 0;
  return true;
}

function recordBoardHistoryMutation(beforeStrokes, afterStrokes) {
  const beforeById = new Map((beforeStrokes || []).filter(Boolean).map((stroke) => [String(stroke.id), stroke]));
  const afterById = new Map((afterStrokes || []).filter(Boolean).map((stroke) => [String(stroke.id), stroke]));
  const ids = new Set([...beforeById.keys(), ...afterById.keys()]);
  const changes = [];
  ids.forEach((id) => {
    const before = beforeById.get(id) || null;
    const after = afterById.get(id) || null;
    if (before && after && JSON.stringify(before) === JSON.stringify(after)) return;
    const beforeSnapshot = before ? cloneBoardHistoryStroke(before) : null;
    const afterSnapshot = after ? cloneBoardHistoryStroke(after) : null;
    if (beforeSnapshot?.type === 'image' && afterSnapshot?.type === 'image'
      && beforeSnapshot.src && beforeSnapshot.src === afterSnapshot.src) {
      delete afterSnapshot.src;
    }
    changes.push({ originalId: id, currentId: id, before: beforeSnapshot, after: afterSnapshot });
  });
  if (!changes.length) return false;

  const bytes = JSON.stringify(changes).length * 2;
  return pushBoardUndoHistoryAction({ changes, bytes });
}

function recordBoardOrderMutation(pageId, beforeOrder, afterOrder, selectedStrokeIds) {
  const previousOrder = (beforeOrder || []).map((id) => String(id || '')).filter(Boolean);
  const nextOrder = (afterOrder || []).map((id) => String(id || '')).filter(Boolean);
  if (!pageId || JSON.stringify(previousOrder) === JSON.stringify(nextOrder)) return false;
  const action = {
    kind: 'order',
    pageId: String(pageId),
    beforeOrder: previousOrder,
    afterOrder: nextOrder,
    selectedIds: (selectedStrokeIds || []).map((id) => String(id || '')).filter(Boolean),
  };
  action.bytes = JSON.stringify(action).length * 2;
  return pushBoardUndoHistoryAction(action);
}

function findBoardHistoryStroke(id) {
  for (const page of pages) {
    const pageStrokes = Array.isArray(page.strokes) ? page.strokes : [];
    const index = pageStrokes.findIndex((stroke) => String(stroke.id || '') === String(id));
    if (index >= 0) return { page, pageStrokes, index, stroke: pageStrokes[index] };
  }
  return null;
}

function remapBoardHistoryStrokeId(previousId, nextId) {
  const previousKey = String(previousId || '');
  const nextKey = String(nextId || '');
  if (!previousKey || !nextKey || previousKey === nextKey) return;
  [boardUndoHistory, boardRedoHistory].forEach((history) => {
    history.forEach((action) => {
      if (action.kind === 'order') {
        action.beforeOrder = action.beforeOrder.map((id) => id === previousKey ? nextKey : id);
        action.afterOrder = action.afterOrder.map((id) => id === previousKey ? nextKey : id);
        action.selectedIds = action.selectedIds.map((id) => id === previousKey ? nextKey : id);
        return;
      }
      action.changes.forEach((change) => {
        const currentId = String(change.currentId || change.originalId || '');
        if (currentId === previousKey) change.currentId = nextKey;
      });
    });
  });
}

function applyBoardOrderHistoryMutation(action, direction) {
  const targetPage = pages.find((page) => String(page.id || '') === String(action.pageId || ''));
  if (!targetPage || !Array.isArray(targetPage.strokes)) return false;
  const desiredOrder = direction === 'undo' ? action.beforeOrder : action.afterOrder;
  const strokesById = new Map(targetPage.strokes.map((stroke) => [String(stroke.id || ''), stroke]));
  const orderedIds = (desiredOrder || []).filter((id) => strokesById.has(String(id)));
  const orderedIdSet = new Set(orderedIds.map(String));
  const nextStrokes = [
    ...orderedIds.map((id) => strokesById.get(String(id))),
    ...targetPage.strokes.filter((stroke) => !orderedIdSet.has(String(stroke.id || ''))),
  ];
  if (nextStrokes.every((stroke, index) => stroke === targetPage.strokes[index])) return false;

  targetPage.strokes = nextStrokes;
  setPageBoardOrderIndexes(targetPage);
  if (targetPage.id === currentPageId) strokes = targetPage.strokes;
  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  scheduleSave();
  realtimeSyncAdapter?.onStrokesOrderChange?.(
    targetPage.id,
    nextStrokes.map((stroke) => String(stroke.id || '')),
    action.selectedIds || [],
  );
  return true;
}

function applyBoardHistoryMutation(action, direction) {
  if (action?.kind === 'order') return applyBoardOrderHistoryMutation(action, direction);
  const targetKey = direction === 'undo' ? 'before' : 'after';
  const updates = [];
  const creates = [];
  const deletes = [];
  let changed = false;

  action.changes.forEach((change) => {
    const currentId = String(change.currentId || change.originalId);
    const location = findBoardHistoryStroke(currentId);
    const target = change[targetKey];
    if (!target) {
      if (!location) return;
      location.pageStrokes.splice(location.index, 1);
      if (location.page.id === currentPageId) strokes = location.pageStrokes;
      selectedIds.delete(currentId);
      deletes.push(location.stroke);
      changed = true;
      return;
    }

    const restored = cloneBoardHistoryStroke(target);
    const retainedImageSrc = location?.stroke?.src || change.before?.src || change.after?.src;
    if (restored.type === 'image' && !restored.src && retainedImageSrc) restored.src = retainedImageSrc;
    const targetPageId = String(restored.page_id || currentPageId);
    restored.page_id = targetPageId;
    if (location) {
      restored.id = currentId;
      if (location.page.id !== targetPageId) {
        location.pageStrokes.splice(location.index, 1);
        const targetPage = pages.find((page) => page.id === targetPageId);
        if (!targetPage) return;
        if (!Array.isArray(targetPage.strokes)) targetPage.strokes = [];
        targetPage.strokes.push(restored);
        if (location.page.id === currentPageId) strokes = location.pageStrokes;
        if (targetPage.id === currentPageId) strokes = targetPage.strokes;
        deletes.push(location.stroke);
        creates.push(restored);
      } else {
        location.pageStrokes.splice(location.index, 1, restored);
        if (location.page.id === currentPageId) strokes = location.pageStrokes;
        updates.push(restored);
      }
    } else {
      const targetPage = pages.find((page) => page.id === targetPageId);
      if (!targetPage) return;
      if (!Array.isArray(targetPage.strokes)) targetPage.strokes = [];
      restored.id = generateId(restored.type || 'obj');
      change.currentId = restored.id;
      remapBoardHistoryStrokeId(currentId, restored.id);
      targetPage.strokes.push(restored);
      if (targetPage.id === currentPageId) strokes = targetPage.strokes;
      creates.push(restored);
    }
    changed = true;
  });

  if (!changed) return false;
  dirty = true;
  if (typeof invalidateAllStrokeBboxes === 'function') invalidateAllStrokeBboxes();
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  saveLocal();
  scheduleSave();

  const canSync = (stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode;
  rememberDeletedStrokeIds(deletes.map((stroke) => stroke.id));
  const syncableDeletes = deletes.filter(canSync).map((stroke) => stroke.id);
  if (syncableDeletes.length) realtimeSyncAdapter?.onStrokesDelete?.(syncableDeletes);
  updates.filter(canSync).forEach((stroke) => {
    if (stroke.type === 'image' && stroke.src) {
      const { src, ...rest } = stroke;
      realtimeSyncAdapter?.onStrokesUpdate?.([rest]);
    } else {
      realtimeSyncAdapter?.onStrokesUpdate?.([stroke]);
    }
  });
  creates.filter(canSync).forEach((stroke) => realtimeSyncAdapter?.onStrokeCommit?.(stroke));
  return true;
}

function getLiveSelectedStrokes() {
  const selected = [];
  Array.from(selectedIds).forEach((id) => {
    const stroke = strokes.find((item) => item.id === id);
    if (stroke) selected.push(stroke);
    else selectedIds.delete(id);
  });
  return selected;
}

function commitSelectedMutation(mutate) {
  const currentSelection = getLiveSelectedStrokes();
  if (!currentSelection.length) {
    updateSelectionBox();
    return [];
  }

  const beforeSnapshots = currentSelection.map(cloneBoardHistoryStroke);
  const updated = mutate(currentSelection) || currentSelection;
  const currentStrokes = new Set(strokes);
  const committed = updated.filter((stroke) => currentStrokes.has(stroke));
  if (!committed.length) {
    updateSelectionBox();
    return [];
  }
  const committedIds = new Set(committed.map((stroke) => String(stroke.id)));
  recordBoardHistoryMutation(beforeSnapshots.filter((stroke) => committedIds.has(String(stroke.id))), committed);

  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  scheduleSave();

  const syncable = committed.filter((stroke) => stroke.layer !== 'teacher' || isReviewMode || isTeacherDraftMode);
  const syncStrokes = syncable.map((stroke) => {
    if (stroke.type === 'image' && stroke.src) {
      const { src, ...rest } = stroke;
      return rest;
    }
    return stroke;
  });
  if (syncStrokes.length) realtimeSyncAdapter?.onStrokesUpdate?.(syncStrokes);
  return committed;
}

function updateContextBar() {
  if (!contextBar) return;
  if (selectedIds.size === 0) {
    contextBar.style.display = 'none';
    return;
  }

  const box = getSelectionScreenBox();
  if (!box) {
    contextBar.style.display = 'none';
    return;
  }

  const selectedStrokes = getLiveSelectedStrokes();
  if (!selectedStrokes.length) {
    contextBar.style.display = 'none';
    return;
  }
  const hasNote = selectedStrokes.some((s) => s.type === 'note');
  const firstStroke = selectedStrokes[0];

  contextBar.innerHTML = '';

  if (hasNote) {
    // Color themes for Sticky Notes
    NOTE_THEMES.forEach((theme) => {
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'ctx-swatch' + (firstStroke?.colorTheme === theme.id ? ' active' : '');
      sw.style.backgroundColor = theme.color;
      sw.title = theme.name;
      sw.addEventListener('click', (e) => {
        e.stopPropagation();
        commitSelectedMutation((currentSelection) => {
          const notes = currentSelection.filter((stroke) => stroke.type === 'note');
          notes.forEach((stroke) => { stroke.colorTheme = theme.id; });
          return notes;
        });
      });
      contextBar.appendChild(sw);
    });
  } else {
    // Color swatches for strokes / shapes / text
    const colors = ['#0f172a', '#6366f1', '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#ffffff'];
    colors.forEach((c) => {
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'ctx-swatch' + (firstStroke?.color === c ? ' active' : '');
      sw.style.backgroundColor = c;
      sw.title = c;
      sw.addEventListener('click', (e) => {
        e.stopPropagation();
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((stroke) => { stroke.color = c; });
          return currentSelection;
        });
      });
      contextBar.appendChild(sw);
    });

    contextBar.appendChild(mkCtxSep());

    // Line style: Solid / Dashed / Dotted
    if (firstStroke?.type !== 'stamp') {
      const dashBtn = mkCtxBtn('ph-line-dashed', 'Стиль линии: сплошная / пунктир', () => {
        commitSelectedMutation((currentSelection) => {
          const currentStyle = currentSelection[0]?.style;
          const nextStyle = currentStyle === 'dashed' ? 'dotted' : (currentStyle === 'dotted' ? 'solid' : 'dashed');
          currentSelection.forEach((stroke) => { stroke.style = nextStyle; });
          return currentSelection;
        });
      });
      contextBar.appendChild(dashBtn);
    }

    // Thickness / Scale adjustments
    const minusBtn = mkCtxBtn('ph-minus', 'Уменьшить размер', () => {
      commitSelectedMutation((currentSelection) => {
        currentSelection.forEach((s) => {
        if (s.type === 'stamp') {
          s.stampScale = Math.max(0.4, Number((((s.stampScale || 1.0) * 0.85)).toFixed(2)));
          if (s.points && s.points.length >= 2) {
            const cx = (s.points[0].x + s.points[1].x) / 2;
            const cy = (s.points[0].y + s.points[1].y) / 2;
            const f = 0.85;
            s.points = s.points.map(p => ({
              x: cx + (p.x - cx) * f,
              y: cy + (p.y - cy) * f,
              rx: p.rx,
              ry: p.ry
            }));
          }
        } else if (s.type === 'note') {
          s.width = Math.max(120, (s.width || 190) - 20);
          s.height = Math.max(80, (s.height || 130) - 14);
        } else if (s.type === 'text') s.fontSize = Math.max(10, (s.fontSize || 18) - 2);
        else s.width = Math.max(1, (s.width || 3) - 1);
        });
        return currentSelection;
      });
    });
    contextBar.appendChild(minusBtn);

    const sizeBadge = document.createElement('span');
    sizeBadge.className = 'ctx-size-badge';
    let curSize = penSize;
    if (firstStroke?.type === 'text') {
      curSize = firstStroke.fontSize || 18;
    } else if (firstStroke?.type === 'stamp') {
      curSize = `${Math.round((firstStroke.stampScale || 1.0) * 100)}%`;
    } else if (firstStroke?.type === 'note') {
      curSize = `${firstStroke.width || 190}×${firstStroke.height || 130}`;
    } else {
      curSize = firstStroke?.width || penSize;
    }
    sizeBadge.textContent = `${curSize}`;
    contextBar.appendChild(sizeBadge);

    const plusBtn = mkCtxBtn('ph-plus', 'Увеличить размер', () => {
      commitSelectedMutation((currentSelection) => {
        currentSelection.forEach((s) => {
        if (s.type === 'stamp') {
          s.stampScale = Math.min(3.0, Number((((s.stampScale || 1.0) * 1.18)).toFixed(2)));
          if (s.points && s.points.length >= 2) {
            const cx = (s.points[0].x + s.points[1].x) / 2;
            const cy = (s.points[0].y + s.points[1].y) / 2;
            const f = 1.18;
            s.points = s.points.map(p => ({
              x: cx + (p.x - cx) * f,
              y: cy + (p.y - cy) * f,
              rx: p.rx,
              ry: p.ry
            }));
          }
        } else if (s.type === 'note') {
          s.width = Math.min(600, (s.width || 190) + 20);
          s.height = Math.min(450, (s.height || 130) + 14);
        } else if (s.type === 'text') s.fontSize = Math.min(64, (s.fontSize || 18) + 2);
        else s.width = Math.min(32, (s.width || 3) + 1);
        });
        return currentSelection;
      });
    });
    contextBar.appendChild(plusBtn);

    contextBar.appendChild(mkCtxSep());

    if (firstStroke?.type !== 'stamp') {
      // Flip Horizontal & Vertical
      const flipHBtn = mkCtxBtn('ph-arrows-horizontal', 'Отразить по горизонтали', () => flipSelected('h'));
      contextBar.appendChild(flipHBtn);

      const flipVBtn = mkCtxBtn('ph-arrows-vertical', 'Отразить по вертикали', () => flipSelected('v'));
      contextBar.appendChild(flipVBtn);
    }

    // Lock / Unlock
    const lockBtn = mkCtxBtn(firstStroke?.locked ? 'ph-lock-simple' : 'ph-lock-simple-open', firstStroke?.locked ? 'Разблокировать' : 'Заблокировать', () => {
      commitSelectedMutation((currentSelection) => {
        const targetLock = !currentSelection[0]?.locked;
        currentSelection.forEach((stroke) => { stroke.locked = targetLock; });
        return currentSelection;
      });
    });
    contextBar.appendChild(lockBtn);

    // Group / Ungroup
    if (selectedStrokes.length > 1) {
      const grpBtn = mkCtxBtn('ph-selection-plus', 'Сгруппировать (Ctrl+G)', groupSelected);
      contextBar.appendChild(grpBtn);
    }
  }

  if (firstStroke?.type === 'math') {
    const editMathBtn = mkCtxBtn('ph-pencil-simple', 'Редактировать формулу (LaTeX)', () => {
      const currentMath = getLiveSelectedStrokes().find((stroke) => stroke.type === 'math');
      if (currentMath) openMathModal(currentMath);
      else updateSelectionBox();
    });
    contextBar.appendChild(editMathBtn);
  } else if (firstStroke?.type === 'text') {
    const editTxtBtn = mkCtxBtn('ph-pencil-simple', 'Редактировать текст', () => {
      const currentText = getLiveSelectedStrokes().find((stroke) => stroke.type === 'text');
      const p = currentText?.points?.[0];
      if (!currentText || !p) {
        updateSelectionBox();
        return;
      }
      const activeRect = getActiveTaskContentRect();
      const sp = pointToScreen(p, currentText, activeRect);
      beginTextEntry({ clientX: sp.x, clientY: sp.y }, currentText.space, p, currentText);
    });
    contextBar.appendChild(editTxtBtn);
  }

  contextBar.appendChild(mkCtxSep());

  // Duplicate
  const dupBtn = mkCtxBtn('ph-copy', 'Дублировать (Ctrl+D)', duplicateSelected);
  contextBar.appendChild(dupBtn);

  // Layer ordering
  const frontBtn = mkCtxBtn('ph-arrow-fat-up', 'На передний план', bringToFront);
  contextBar.appendChild(frontBtn);

  const bottomBtn = mkCtxBtn('ph-arrow-fat-down', 'На задний план', sendToBack);
  contextBar.appendChild(bottomBtn);

  contextBar.appendChild(mkCtxSep());

  // Delete
  const delBtn = mkCtxBtn('ph-trash', 'Удалить (Del)', deleteSelected);
  delBtn.classList.add('is-danger');
  contextBar.appendChild(delBtn);

  // Position context bar above or below selection box
  contextBar.style.display = 'flex';
  const barW = contextBar.offsetWidth || 260;
  const barLeft = Math.max(10, Math.min(window.innerWidth - barW - 10, box.x + box.width / 2 - barW / 2));
  let barTop = box.y - 72;
  if (barTop < 10) barTop = box.y + box.height + 12;
  contextBar.style.left = `${barLeft}px`;
  contextBar.style.top = `${barTop}px`;
}

function mkCtxBtn(icon, title, onClick) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'ctx-btn';
  btn.title = title;
  btn.setAttribute('aria-label', title);
  btn.innerHTML = `<i class="ph-bold ${icon}"></i>`;
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    onClick();
  });
  return btn;
}

function mkCtxSep() {
  const s = document.createElement('div');
  s.className = 'ctx-separator';
  return s;
}

// --- Properties Popover ---

function createPropPopover() {
  propPopover = document.createElement('div');
  propPopover.className = 'boo-canvas-props-popover';

  const head = document.createElement('div');
  head.className = 'boo-props-head';
  head.innerHTML = `
    <span class="boo-props-title">Параметры рисования</span>
    <button type="button" class="boo-props-close-btn" aria-label="Закрыть">&times;</button>
  `;
  head.querySelector('.boo-props-close-btn').addEventListener('click', (e) => {
    e.stopPropagation();
    togglePropPopover(false);
  });
  propPopover.appendChild(head);

  // Brush / Tool Type Section
  const brushSection = document.createElement('div');
  brushSection.className = 'boo-props-section';
  brushSection.innerHTML = `
    <div class="boo-props-label"><span>Тип инструмента / кисти</span></div>
    <div class="boo-brush-type-grid">
      <button type="button" class="boo-brush-type-btn ${tool === 'pen' ? 'active' : ''}" data-tool="pen" title="Перо">
        <i class="ph-bold ph-pencil-simple" style="font-size: 15px;"></i>
        <span>Перо</span>
      </button>
      <button type="button" class="boo-brush-type-btn ${tool === 'pencil' ? 'active' : ''}" data-tool="pencil" title="Карандаш">
        <i class="ph-bold ph-pencil" style="font-size: 15px;"></i>
        <span>Карандаш</span>
      </button>
      <button type="button" class="boo-brush-type-btn ${tool === 'brush' ? 'active' : ''}" data-tool="brush" title="Кисть">
        <i class="ph-bold ph-paint-brush" style="font-size: 15px;"></i>
        <span>Кисть</span>
      </button>
      <button type="button" class="boo-brush-type-btn ${tool === 'highlighter' ? 'active' : ''}" data-tool="highlighter" title="Маркер">
        <i class="ph-bold ph-highlighter" style="font-size: 15px;"></i>
        <span>Маркер</span>
      </button>
    </div>
  `;
  brushSection.querySelectorAll('.boo-brush-type-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const targetTool = btn.dataset.tool;
      brushSection.querySelectorAll('.boo-brush-type-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      if (getLiveSelectedStrokes().length > 0) {
        commitSelectedMutation((currentSelection) => {
          currentSelection.forEach((stroke) => {
            stroke.brush = targetTool;
            if (targetTool === 'pencil') {
              stroke.type = 'stroke';
              stroke.width = 1.5;
              stroke.style = 'solid';
              stroke.opacity = 1;
            } else if (targetTool === 'brush') {
              stroke.type = 'stroke';
              stroke.width = Math.max(6, penSize * 2);
              stroke.style = 'sketch';
              stroke.opacity = 1;
            } else if (targetTool === 'highlighter') {
              stroke.type = 'highlighter';
              stroke.opacity = 0.38;
              stroke.width = Math.max(14, penSize * 3);
            } else {
              stroke.type = 'stroke';
              stroke.width = penSize;
              stroke.style = strokeStyle;
              stroke.opacity = 1;
            }
          });
          return currentSelection;
        });
      } else {
        setTool(targetTool);
      }
    });
  });
  propPopover.appendChild(brushSection);

  // Thickness Section
  const sizeSection = document.createElement('div');
  sizeSection.className = 'boo-props-section';
  sizeSection.innerHTML = `
    <div class="boo-props-label">
      <span>Толщина</span>
      <span class="boo-props-size-val" id="boo-props-size-text">${penSize}px</span>
    </div>
  `;

  const sizePresets = document.createElement('div');
  sizePresets.className = 'boo-props-size-presets';
  SIZE_PRESETS.forEach((p) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'boo-props-size-btn' + (penSize === p.size ? ' active' : '');
    b.dataset.size = p.size;
    b.title = `${p.name} (${p.label})`;
    b.innerHTML = `<span class="size-dot" style="width: ${p.dot}px; height: ${p.dot}px;"></span><span class="size-txt">${p.label}</span>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenSize(p.size);
    });
    sizePresets.appendChild(b);
  });
  sizeSection.appendChild(sizePresets);

  const slider = document.createElement('input');
  slider.type = 'range';
  slider.className = 'boo-props-slider';
  slider.id = 'boo-props-slider';
  slider.min = '1';
  slider.max = '28';
  slider.value = String(penSize);
  slider.addEventListener('input', (e) => setPenSize(Number(e.target.value)));
  sizeSection.appendChild(slider);
  propPopover.appendChild(sizeSection);

  // Color Section
  const colorSection = document.createElement('div');
  colorSection.className = 'boo-props-section';
  colorSection.innerHTML = `<div class="boo-props-label"><span>Цвет</span></div>`;

  const colorGrid = document.createElement('div');
  colorGrid.className = 'boo-props-color-grid';
  COLOR_PRESETS.forEach((c) => {
    const s = document.createElement('button');
    s.type = 'button';
    s.className = 'boo-props-color-swatch' + (penColor.toLowerCase() === c.toLowerCase() ? ' active' : '');
    s.dataset.color = c;
    s.style.backgroundColor = c;
    s.title = c;
    s.addEventListener('click', (e) => {
      e.stopPropagation();
      setPenColor(c);
    });
    colorGrid.appendChild(s);
  });

  const customBtn = document.createElement('label');
  customBtn.className = 'boo-props-custom-color';
  customBtn.title = 'Свой цвет';
  customBtn.innerHTML = `
    <i class="ph-bold ph-plus"></i>
    <input type="color" class="boo-props-color-native-input" value="${penColor}">
  `;
  const nativeColorInput = customBtn.querySelector('input');
  nativeColorInput.addEventListener('input', (e) => setPenColor(e.target.value));
  colorGrid.appendChild(customBtn);
  colorSection.appendChild(colorGrid);
  propPopover.appendChild(colorSection);

  // Style & Smoothing Section
  const styleSection = document.createElement('div');
  styleSection.className = 'boo-props-section';
  styleSection.innerHTML = `
    <div class="boo-props-label"><span>Стиль штриха</span></div>
    <div style="display: flex; gap: 4px;">
      <button type="button" class="boo-confirm-btn ${strokeStyle === 'solid' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-solid">Сплошная</button>
      <button type="button" class="boo-confirm-btn ${strokeStyle === 'dashed' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-dashed">Штрих</button>
      <button type="button" class="boo-confirm-btn ${strokeStyle === 'sketch' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}" id="btn-style-sketch">Скетч</button>
    </div>
  `;
  function updateStyleBtns(newStyle) {
    strokeStyle = newStyle;
    styleSection.querySelector('#btn-style-solid').className = `boo-confirm-btn ${newStyle === 'solid' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
    styleSection.querySelector('#btn-style-dashed').className = `boo-confirm-btn ${newStyle === 'dashed' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
    styleSection.querySelector('#btn-style-sketch').className = `boo-confirm-btn ${newStyle === 'sketch' ? 'boo-confirm-danger' : 'boo-confirm-cancel'}`;
    if (getLiveSelectedStrokes().length > 0) {
      commitSelectedMutation((currentSelection) => {
        currentSelection.forEach((stroke) => { stroke.style = newStyle; });
        return currentSelection;
      });
    }
  }
  styleSection.querySelector('#btn-style-solid').addEventListener('click', () => updateStyleBtns('solid'));
  styleSection.querySelector('#btn-style-dashed').addEventListener('click', () => updateStyleBtns('dashed'));
  styleSection.querySelector('#btn-style-sketch').addEventListener('click', () => updateStyleBtns('sketch'));
  propPopover.appendChild(styleSection);

  document.body.appendChild(propPopover);
}

// --- Multi-Page Navigation Bar (Bottom Center) ---

function createPagesBar() {
  pagesBar = document.createElement('div');
  pagesBar.className = 'boo-canvas-pages-bar';
  if (document.getElementById('board-dock')) {
    pagesBar.classList.add('has-board-dock');
    document.body.classList.add('has-board-dock');
  }

  renderPageTabs();
  document.body.appendChild(pagesBar);
}

function renderPageTabs() {
  if (!pagesBar) return;
  pagesBar.innerHTML = '';
  const tabsList = document.createElement('div');
  tabsList.className = 'boo-pages-tabs';
  pagesBar.appendChild(tabsList);

  pages.forEach((pg, index) => {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'boo-page-tab' + (pg.id === currentPageId ? ' active' : '');
    const label = document.createElement('span');
    label.textContent = pg.title || ('Стр ' + (index + 1));
    tab.appendChild(label);
    tab.addEventListener('click', (e) => {
      e.stopPropagation();
      switchPage(pg.id);
    });
    tabsList.appendChild(tab);
  });
  requestAnimationFrame(() => {
    const activeTab = tabsList.querySelector('.boo-page-tab.active');
    if (tabsList.isConnected && activeTab) {
      tabsList.scrollLeft = activeTab.offsetLeft - tabsList.offsetLeft - (tabsList.clientWidth - activeTab.offsetWidth) / 2;
    }
  });

  // Add page button
  const addBtn = document.createElement('button');
  addBtn.type = 'button';
  addBtn.className = 'boo-page-btn';
  addBtn.disabled = isReadOnly;
  addBtn.title = isReadOnly ? 'Создание страниц доступно после разрешения преподавателя' : 'Добавить новую страницу';
  addBtn.innerHTML = '<i class="ph-bold ph-plus"></i>';
  addBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    addNewPage();
  });
  pagesBar.appendChild(addBtn);

  // Background switcher button
  const bgBtn = document.createElement('button');
  bgBtn.type = 'button';
  bgBtn.className = 'boo-page-btn';
  bgBtn.disabled = isReadOnly;
  bgBtn.title = isReadOnly ? 'Изменение фона доступно после разрешения преподавателя' : 'Фон холста (точки, клетка, линейка, координатная)';
  bgBtn.innerHTML = '<i class="ph-bold ph-grid-four"></i>';
  bgBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    toggleBgSelectorPopover();
  });
  pagesBar.appendChild(bgBtn);
}

function switchPage(pageId, skipSync = false) {
  if (!pageId) return;
  const prevPageId = currentPageId;
  if (prevPageId && prevPageId !== pageId && (hasRestoredInitialCameraFromStorage || hasUserCameraState)) {
    savePageCamera(prevPageId, { immediate: true });
  }
  let target = pages.find((p) => p.id === pageId);
  if (!target) {
    target = { id: pageId, title: `Страница ${pages.length + 1}`, background: getActivePage()?.background || 'dots', strokes: [] };
    pages.push(target);
  }
  currentPageId = pageId;
  remoteLiveStrokes.clear();
  if (typeof remoteLiveStrokePendingQueues !== 'undefined') remoteLiveStrokePendingQueues.clear();
  if (typeof remoteObjectMotionMap !== 'undefined') remoteObjectMotionMap.clear();
  if (typeof remoteObjectMotionRaf !== 'undefined' && remoteObjectMotionRaf) {
    cancelAnimationFrame(remoteObjectMotionRaf);
    remoteObjectMotionRaf = null;
  }
  window.stopRemoteCameraAnimation?.();
  window.BooCodeEditor?.clearRemoteCursors?.();
  syncPageStrokes();
  selectedIds.clear();
  persistedActivePageId = pageId;
  restorePageCamera(pageId);
  if (typeof flushPersistCameraState === 'function') flushPersistCameraState();
  applyCanvasBackground(target.background || 'dots', true);
  renderPageTabs();
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  updateMinimap();
  if (!skipSync) {
    realtimeSyncAdapter?.onPageSwitch?.(pageId);
  }
  window.dispatchEvent(new CustomEvent('boostudy:page-changed', { detail: { prevPageId, pageId } }));
  if (isSandboxWorkspaceContext()) {
    window.dispatchEvent(new CustomEvent('boostudy:sandbox-page-state-switch', { detail: { pageId } }));
  }
  if (window.onLessonPageSwitch && prevPageId && prevPageId !== pageId) {
    window.onLessonPageSwitch(prevPageId, pageId);
  }
}

function addNewPage(customTitle, customId, skipSync = false) {
  if (isReadOnly) return null;
  const newId = customId || generateId('page');
  const existing = pages.find((p) => p.id === newId);
  if (existing) {
    switchPage(newId, skipSync);
    return newId;
  }
  const newPage = {
    id: newId,
    title: customTitle || `Страница ${pages.length + 1}`,
    background: getActivePage().background || 'dots',
    strokes: []
  };
  pages.push(newPage);
  switchPage(newId, skipSync);
  dirty = true;
  saveLocal();
  scheduleSave();
  if (!skipSync) realtimeSyncAdapter?.onPageCreate?.(newPage);
  return newId;
}

function deletePage(pageId, skipSync = false) {
  if (isReadOnly) return;
  if (!pageId || pages.length <= 1) return;
  const idx = pages.findIndex((p) => p.id === pageId);
  if (idx >= 0) {
    pages.splice(idx, 1);
    pageCameraById.delete(pageId);
    if (currentPageId === pageId) {
      switchPage(pages[0].id, skipSync);
    } else {
      renderPageTabs();
    }
    dirty = true;
    saveLocal();
    scheduleSave();
    if (!skipSync) realtimeSyncAdapter?.onPageDelete?.(pageId);
  }
}

function applyCanvasBackground(bgType, skipSync = false) {
  if ((isReadOnly && !skipSync) || !overlay) return;
  overlay.className = `boo-canvas-overlay boo-bg-${bgType || 'dots'}` + (embeddedTarget ? ' is-embedded' : '') + (isOpen ? ' active' : '') + (isReadOnly ? ' is-read-only' : '');
  const curPage = getActivePage();
  curPage.background = bgType;
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty(false);
  if (!skipSync) realtimeSyncAdapter?.onPageBackground?.(curPage.id, bgType);
}

function createBgSelectorPopover() {
  bgSelectorPopover = document.createElement('div');
  bgSelectorPopover.className = 'boo-bg-selector-popover';

  const bgOptions = [
    { id: 'dots', icon: 'ph-circle-notch', name: 'В точку' },
    { id: 'grid', icon: 'ph-grid-four', name: 'В клетку' },
    { id: 'ruled', icon: 'ph-rows', name: 'В линейку' },
    { id: 'millimeter', icon: 'ph-checkerboard', name: 'Миллиметровка' },
    { id: 'coord', icon: 'ph-crosshair', name: 'Координатная' },
    { id: 'plain', icon: 'ph-square', name: 'Чистый белый' }
  ];

  bgOptions.forEach((opt) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'boo-bg-opt';
    b.innerHTML = `<i class="ph-bold ${opt.icon}"></i> <span>${opt.name}</span>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      applyCanvasBackground(opt.id);
      toggleBgSelectorPopover(false);
      dirty = true;
      saveLocal();
      scheduleSave();
    });
    bgSelectorPopover.appendChild(b);
  });

  document.body.appendChild(bgSelectorPopover);
}

function toggleBgSelectorPopover(show) {
  if (!bgSelectorPopover) return;
  const next = typeof show === 'boolean' ? show : (bgSelectorPopover.style.display === 'none' || !bgSelectorPopover.classList.contains('active'));
  if (next) {
    if (pagesBar) {
      bgSelectorPopover.style.left = `${pagesBar.offsetLeft + pagesBar.offsetWidth / 2}px`;
      bgSelectorPopover.style.bottom = `${window.innerHeight - pagesBar.offsetTop + 8}px`;
    }
    bgSelectorPopover.style.display = 'grid';
    bgSelectorPopover.classList.add('active');
  } else {
    bgSelectorPopover.style.display = 'none';
    bgSelectorPopover.classList.remove('active');
  }
}

// --- Interactive Minimap (Bottom Right) ---

let lastMinimapWorldBounds = null;
let minimapDragging = false;

function getPageContentWorldBounds(pageStrokes = strokes) {
  if (!Array.isArray(pageStrokes) || !pageStrokes.length) return null;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (let i = 0; i < pageStrokes.length; i++) {
    const s = pageStrokes[i];
    if (!s || s.eraser || s.tool === 'eraser' || s.tool === 'eraser_stroke') continue;
    if (s.layer === 'teacher' && !showTeacherLayer) continue;
    if (!Array.isArray(s.points) || !s.points.length) continue;
    const b = (typeof getStrokeWorldBbox === 'function') ? getStrokeWorldBbox(s) : null;
    if (b) {
      if (b.minX < minX) minX = b.minX;
      if (b.minY < minY) minY = b.minY;
      if (b.maxX > maxX) maxX = b.maxX;
      if (b.maxY > maxY) maxY = b.maxY;
    } else {
      for (let j = 0; j < s.points.length; j++) {
        const px = Number(s.points[j]?.x);
        const py = Number(s.points[j]?.y);
        if (!Number.isFinite(px) || !Number.isFinite(py)) continue;
        if (px < minX) minX = px;
        if (py < minY) minY = py;
        if (px > maxX) maxX = px;
        if (py > maxY) maxY = py;
      }
    }
  }
  if (!Number.isFinite(minX) || !Number.isFinite(minY)) return null;
  return { minX, minY, maxX, maxY, width: Math.max(1, maxX - minX), height: Math.max(1, maxY - minY) };
}

function panCameraToMinimapClientPoint(clientX, clientY, immediate = false) {
  if (!minimapCanvas || !lastMinimapWorldBounds || !canvas) return;
  const rect = minimapCanvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  const nx = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
  const ny = Math.min(1, Math.max(0, (clientY - rect.top) / rect.height));
  const wb = lastMinimapWorldBounds;
  const targetWorldX = wb.minX + nx * wb.width;
  const targetWorldY = wb.minY + ny * wb.height;
  const vw = canvas.width / Math.max(dpr, 1);
  const vh = canvas.height / Math.max(dpr, 1);
  const nextOffsetX = -(targetWorldX - vw / 2) * viewScale;
  const nextOffsetY = -(targetWorldY - vh / 2) * viewScale;
  if (typeof commitCameraState === 'function') {
    commitCameraState({ zoom: viewScale, panX: nextOffsetX, panY: nextOffsetY, source: 'minimap', persist: true, immediate, broadcast: false });
  } else {
    viewOffsetX = nextOffsetX;
    viewOffsetY = nextOffsetY;
    if (typeof savePageCamera === 'function') savePageCamera(currentPageId, { immediate });
    updateZoomBadge();
  }
  if (typeof beginStaticLayerCameraGesture === 'function') beginStaticLayerCameraGesture(90);
  scheduleRedraw();
  updateSelectionBox();
  realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale);
}

function createMinimap() {
  minimapEl = document.createElement('div');
  minimapEl.className = 'boo-canvas-minimap';

  minimapCanvas = document.createElement('canvas');
  minimapCanvas.width = 140;
  minimapCanvas.height = 90;
  minimapCtx = minimapCanvas.getContext('2d');
  minimapEl.appendChild(minimapCanvas);

  const vpBox = document.createElement('div');
  vpBox.className = 'boo-minimap-viewport';
  vpBox.id = 'boo-minimap-vp';
  minimapEl.appendChild(vpBox);

  minimapEl.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    e.preventDefault();
    window.stopRemoteCameraAnimation?.();
    minimapDragging = true;
    minimapEl.setPointerCapture?.(e.pointerId);
    panCameraToMinimapClientPoint(e.clientX, e.clientY, false);
  });
  minimapEl.addEventListener('pointermove', (e) => {
    if (!minimapDragging) return;
    e.stopPropagation();
    e.preventDefault();
    panCameraToMinimapClientPoint(e.clientX, e.clientY, false);
  });
  const stopMinimapDrag = (e) => {
    if (!minimapDragging) return;
    minimapDragging = false;
    try { minimapEl.releasePointerCapture?.(e.pointerId); } catch (_) {}
    panCameraToMinimapClientPoint(e.clientX, e.clientY, true);
  };
  minimapEl.addEventListener('pointerup', stopMinimapDrag);
  minimapEl.addEventListener('pointercancel', stopMinimapDrag);

  document.body.appendChild(minimapEl);
}

function updateMinimap() {
  if (!minimapCtx || !minimapCanvas) return;
  const mw = minimapCanvas.width;
  const mh = minimapCanvas.height;
  minimapCtx.clearRect(0, 0, mw, mh);

  const vw = canvas ? (canvas.width / Math.max(dpr, 1)) : 1280;
  const vh = canvas ? (canvas.height / Math.max(dpr, 1)) : 720;
  const vpBounds = (typeof getViewportWorldBounds === 'function')
    ? getViewportWorldBounds()
    : { worldX: 0, worldY: 0, worldW: vw, worldH: vh };
  const content = getPageContentWorldBounds(strokes);

  let minX = vpBounds.worldX;
  let minY = vpBounds.worldY;
  let maxX = vpBounds.worldX + vpBounds.worldW;
  let maxY = vpBounds.worldY + vpBounds.worldH;
  if (content) {
    minX = Math.min(minX, content.minX);
    minY = Math.min(minY, content.minY);
    maxX = Math.max(maxX, content.maxX);
    maxY = Math.max(maxY, content.maxY);
  }
  const padX = Math.max(100, (maxX - minX) * 0.08);
  const padY = Math.max(80, (maxY - minY) * 0.08);
  minX -= padX; minY -= padY; maxX += padX; maxY += padY;
  const wb = { minX, minY, maxX, maxY, width: Math.max(1, maxX - minX), height: Math.max(1, maxY - minY) };
  lastMinimapWorldBounds = wb;

  minimapCtx.fillStyle = '#6366f1';
  for (let i = 0; i < strokes.length; i++) {
    const s = strokes[i];
    if (!s || s.eraser || s.tool === 'eraser' || s.tool === 'eraser_stroke') continue;
    if (s.layer === 'teacher' && !showTeacherLayer) continue;
    if (!Array.isArray(s.points) || !s.points.length) continue;
    const p = s.points[0];
    const mx = ((p.x - wb.minX) / wb.width) * mw;
    const my = ((p.y - wb.minY) / wb.height) * mh;
    minimapCtx.fillRect(mx, my, 3, 3);
  }

  const vp = document.getElementById('boo-minimap-vp');
  if (vp) {
    const vx = ((vpBounds.worldX - wb.minX) / wb.width) * mw;
    const vy = ((vpBounds.worldY - wb.minY) / wb.height) * mh;
    const wPx = Math.max(10, (vpBounds.worldW / wb.width) * mw);
    const hPx = Math.max(8, (vpBounds.worldH / wb.height) * mh);
    vp.style.left = `${Math.max(0, Math.min(mw - 4, vx))}px`;
    vp.style.top = `${Math.max(0, Math.min(mh - 4, vy))}px`;
    vp.style.width = `${Math.min(mw, wPx)}px`;
    vp.style.height = `${Math.min(mh, hPx)}px`;
  }
}

// --- Zoom Island (Bottom Left) ---

function createZoomIsland() {
  zoomIsland = document.createElement('div');
  zoomIsland.className = 'boo-canvas-zoom-island';

  const zoomOut = document.createElement('button');
  zoomOut.type = 'button';
  zoomOut.className = 'tb-zoom-btn';
  zoomOut.title = 'Уменьшить масштаб (-)';
  zoomOut.innerHTML = '<i class="ph-bold ph-minus"></i>';
  zoomOut.addEventListener('click', (e) => {
    e.stopPropagation();
    zoomBy(1 / 1.2);
  });

  const zoomBadge = document.createElement('button');
  zoomBadge.type = 'button';
  zoomBadge.className = 'tb-zoom-badge';
  zoomBadge.id = 'boo-tb-zoom-label';
  zoomBadge.title = 'Сбросить масштаб (100%)';
  zoomBadge.textContent = '100%';
  zoomBadge.addEventListener('click', (e) => {
    e.stopPropagation();
    resetZoom();
  });

  const zoomIn = document.createElement('button');
  zoomIn.type = 'button';
  zoomIn.className = 'tb-zoom-btn';
  zoomIn.title = 'Увеличить масштаб (+)';
  zoomIn.innerHTML = '<i class="ph-bold ph-plus"></i>';
  zoomIn.addEventListener('click', (e) => {
    e.stopPropagation();
    zoomBy(1.2);
  });

  const fitBtn = document.createElement('button');
  fitBtn.type = 'button';
  fitBtn.className = 'tb-zoom-btn';
  fitBtn.title = 'Подогнать под экран';
  fitBtn.innerHTML = '<i class="ph-bold ph-corners-out"></i>';
  fitBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    fitContentToScreen();
  });

  const studentViewportBtn = document.createElement('button');
  studentViewportBtn.type = 'button';
  studentViewportBtn.className = 'tb-zoom-btn';
  studentViewportBtn.id = 'boo-tb-student-viewport-btn';
  studentViewportBtn.title = 'Контур экрана ученика (показать/скрыть)';
  studentViewportBtn.innerHTML = '<i class="ph-bold ph-bounding-box"></i>';
  const activeVp = typeof window.isStudentViewportActive === 'function' ? window.isStudentViewportActive() : true;
  if (activeVp) studentViewportBtn.classList.add('is-active');
  studentViewportBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    window.toggleStudentViewportOutline?.();
  });

  zoomIsland.append(zoomOut, zoomBadge, zoomIn, fitBtn, studentViewportBtn);
  document.body.appendChild(zoomIsland);
}

function fitContentToScreen(options = {}) {
  const comfortable = Boolean(options.comfortable);
  let targetStrokes = strokes;
  let bounds = getPageContentWorldBounds(targetStrokes);
  if (!bounds || !canvas) {
    if (options.persist !== false) resetZoom();
    return false;
  }
  const vw = Math.max(1, canvas.width / Math.max(dpr, 1));
  const vh = Math.max(1, canvas.height / Math.max(dpr, 1));
  const pad = Number.isFinite(options.padding) ? options.padding : 48;
  const availW = Math.max(80, vw - pad * 2);
  const availH = Math.max(80, vh - pad * 2);
  const maxZoom = Number.isFinite(options.maxZoom) ? options.maxZoom : 1.0;
  const minZoom = Number.isFinite(options.minZoom) ? options.minZoom : (comfortable ? 0.75 : 0.2);

  let rawScale = Math.min(availW / bounds.width, availH / bounds.height);
  // On first-ever visit to a giant board page, never crush text down to 20%:
  // walk backwards from the newest stroke and grow a spatial cluster that stays readable at >= minZoom.
  if (comfortable && rawScale < minZoom && Array.isArray(strokes) && strokes.length > 0) {
    const visibleStrokes = strokes.filter((s) => s && !s.eraser && s.tool !== 'eraser' && s.tool !== 'eraser_stroke' && Array.isArray(s.points) && s.points.length);
    const maxWorldW = Math.max(400, availW / minZoom);
    const maxWorldH = Math.max(300, availH / minZoom);
    let cluster = [];
    let cBounds = null;
    for (let i = visibleStrokes.length - 1; i >= 0; i--) {
      const candidate = visibleStrokes[i];
      const nextList = [candidate, ...cluster];
      const nextBounds = getPageContentWorldBounds(nextList);
      if (!nextBounds) continue;
      if (cluster.length > 0 && (nextBounds.width > maxWorldW || nextBounds.height > maxWorldH)) {
        break;
      }
      cluster = nextList;
      cBounds = nextBounds;
    }
    if (cBounds) {
      bounds = cBounds;
      rawScale = Math.min(availW / bounds.width, availH / bounds.height);
    }
  }
  const nextScale = Math.min(maxZoom, Math.max(minZoom, rawScale));
  const centerX = bounds.minX + bounds.width / 2;
  const centerY = bounds.minY + bounds.height / 2;
  const nextOffsetX = -(centerX - vw / 2) * nextScale;
  const nextOffsetY = -(centerY - vh / 2) * nextScale;
  if (typeof commitCameraState === 'function') {
    commitCameraState({
      zoom: nextScale,
      panX: nextOffsetX,
      panY: nextOffsetY,
      source: comfortable ? 'auto_center' : 'fit',
      persist: options.persist !== false,
      immediate: true,
      broadcast: false,
    });
  } else {
    viewScale = nextScale;
    viewOffsetX = nextOffsetX;
    viewOffsetY = nextOffsetY;
    if (options.persist !== false && typeof savePageCamera === 'function') {
      savePageCamera(currentPageId, { immediate: true });
    }
    updateZoomBadge();
  }
  if (typeof markStaticLayerDirty === 'function') markStaticLayerDirty();
  redraw();
  updateSelectionBox();
  if (options.broadcast !== false) {
    realtimeSyncAdapter?.onCameraChange?.(viewOffsetX, viewOffsetY, viewScale, options.broadcast !== false);
  }
  return true;
}

// --- Tool Catalog Modal (Ctrl+K) ---

function createCatalogModal() {
  catalogModal = document.createElement('div');
  catalogModal.className = 'boo-canvas-catalog-overlay';
  catalogModal.style.display = 'none';

  const modal = document.createElement('div');
  modal.className = 'boo-canvas-catalog-modal';
  modal.innerHTML = `
    <div class="boo-catalog-header">
      <div class="boo-catalog-title"><i class="ph-bold ph-squares-four"></i> Каталог инструментов BooStudy Whiteboard</div>
      <div class="boo-catalog-search">
        <i class="ph-bold ph-magnifying-glass"></i>
        <input type="text" id="boo-catalog-filter" placeholder="Поиск инструментов (Ctrl+K)...">
      </div>
      <button type="button" class="boo-catalog-close" id="boo-catalog-close-btn">&times;</button>
    </div>
    <div class="boo-catalog-tabs">
      <button type="button" class="boo-cat-tab active" data-tab="all">Все</button>
      <button type="button" class="boo-cat-tab" data-tab="math">Математика</button>
      <button type="button" class="boo-cat-tab" data-tab="cs">Информатика</button>
      <button type="button" class="boo-cat-tab" data-tab="shapes">Фигуры 2D/3D</button>
      <button type="button" class="boo-cat-tab" data-tab="widgets">Интерактив</button>
    </div>
    <div class="boo-catalog-body" id="boo-catalog-grid"></div>
  `;

  modal.querySelector('#boo-catalog-close-btn').addEventListener('click', () => closeCatalogModal());
  modal.querySelectorAll('.boo-cat-tab').forEach((tabBtn) => {
    tabBtn.addEventListener('click', () => {
      modal.querySelectorAll('.boo-cat-tab').forEach((t) => t.classList.remove('active'));
      tabBtn.classList.add('active');
      populateCatalogGrid(tabBtn.dataset.tab, modal.querySelector('#boo-catalog-filter').value);
    });
  });

  modal.querySelector('#boo-catalog-filter').addEventListener('input', (e) => {
    const activeTab = modal.querySelector('.boo-cat-tab.active')?.dataset.tab || 'all';
    populateCatalogGrid(activeTab, e.target.value);
  });

  catalogModal.appendChild(modal);
  document.body.appendChild(catalogModal);

  populateCatalogGrid('all');
}

const CATALOG_ITEMS = [
  // Math
  { id: 'math', cat: 'math', icon: 'ph-function', name: 'Редактор формул LaTeX', desc: 'Визуальный ввод дробей, степеней, интегралов и матриц' },
  { id: 'function_graph', cat: 'math', icon: 'ph-chart-line', name: 'График функции y=f(x)', desc: 'Интерактивное построение функций на декартовой плоскости' },
  { id: 'number_line', cat: 'math', icon: 'ph-arrows-horizontal', name: 'Числовая прямая', desc: 'Интервалы, неравенства и координатные отметки' },

  // CS & Informatics
  { id: 'truth_table', cat: 'cs', icon: 'ph-table', name: 'Таблица истинности', desc: 'Автоматический расчёт логических выражений' },
  { id: 'logic_gates', cat: 'cs', icon: 'ph-cpu', name: 'Логические схемы AND/OR/NOT', desc: 'Симулятор логических элементов с живыми проводами' },
  { id: 'binary_calc', cat: 'cs', icon: 'ph-binary', name: 'Двоичный калькулятор', desc: 'Перевод систем счисления (2, 8, 10, 16) и побитовые операции' },
  { id: 'fano_tree', cat: 'cs', icon: 'ph-tree-structure', name: 'Дерево Фано', desc: 'Построение кодовых деревьев и проверка условия префиксности' },
  { id: 'graph', cat: 'cs', icon: 'ph-graph', name: 'Граф и алгоритм Дейкстры', desc: 'Вершины, рёбра, матрица смежности и поиск путей' },
  { id: 'turtle', cat: 'cs', icon: 'ph-navigation-arrow', name: 'Исполнитель Черепаха', desc: 'Пошаговое выполнение алгоритмов движения' },

  // Interactive & Widgets
  { id: 'flashcard', cat: 'widgets', icon: 'ph-cards', name: 'Флеш-карточка', desc: 'Переворачиваемая двусторонняя обучающая карточка' },
  { id: 'spoiler', cat: 'widgets', icon: 'ph-eye-slash', name: 'Спойлер со скрытым ответом', desc: 'Блок с размытием, открывающийся по клику' },
  { id: 'checklist', cat: 'widgets', icon: 'ph-check-square', name: 'Чек-лист', desc: 'Интерактивный список с галочками' },
  { id: 'counter', cat: 'widgets', icon: 'ph-plus-minus', name: 'Интерактивный счётчик', desc: 'Табло с кнопками увеличения и уменьшения' },
  { id: 'timer', cat: 'widgets', icon: 'ph-timer', name: 'Таймер и секундомер', desc: 'Обратный отсчёт времени для самостоятельной работы' },
  { id: 'dice', cat: 'widgets', icon: 'ph-cube', name: 'Виртуальный кубик / ГСЧ', desc: 'Случайное число от 1 до 6 для игровых механик' },

  // Shapes
  { id: 'cube', cat: 'shapes', icon: 'ph-cube', name: '3D Куб', desc: 'Проекция куба со скрытыми штриховыми линиями' },
  { id: 'cylinder', cat: 'shapes', icon: 'ph-cylinder', name: '3D Цилиндр', desc: 'Геометрический цилиндр с верхним и нижним основанием' },
  { id: 'cone', cat: 'shapes', icon: 'ph-funnel', name: '3D Конус', desc: 'Конус с вершиной и основанием' },
  { id: 'pyramid', cat: 'shapes', icon: 'ph-triangle', name: '3D Пирамида', desc: 'Пирамида с рёбрами и высотой' },
  { id: 'process', cat: 'shapes', icon: 'ph-square', name: 'Блок процесса', desc: 'Прямоугольный блок алгоритма' },
  { id: 'decision', cat: 'shapes', icon: 'ph-diamond', name: 'Блок условия', desc: 'Ромб ветвления блок-схемы' },
];

function populateCatalogGrid(filterCat = 'all', searchQuery = '') {
  const grid = document.getElementById('boo-catalog-grid');
  if (!grid) return;
  grid.innerHTML = '';

  const query = searchQuery.trim().toLowerCase();
  const filtered = CATALOG_ITEMS.filter((item) => {
    const matchCat = filterCat === 'all' || item.cat === filterCat;
    const matchText = !query || item.name.toLowerCase().includes(query) || item.desc.toLowerCase().includes(query);
    return matchCat && matchText;
  });

  filtered.forEach((item) => {
    const card = document.createElement('div');
    card.className = 'boo-tool-card';
    card.innerHTML = `
      <i class="ph-bold ${item.icon}"></i>
      <strong>${item.name}</strong>
      <p>${item.desc}</p>
    `;
    card.addEventListener('click', () => {
      closeCatalogModal();
      activateCatalogItem(item.id);
    });
    grid.appendChild(card);
  });
}

function activateCatalogItem(itemId) {
  if (['cube', 'cylinder', 'cone', 'pyramid', 'process', 'decision'].includes(itemId)) {
    currentShape = itemId;
    setTool('shape');
  } else if (itemId === 'math') {
    openMathModal();
  } else {
    // Create widget at canvas center
    insertInteractiveWidget(itemId);
  }
}

function openCatalogModal() {
  if (isReadOnly) return;
  if (catalogModal) {
    catalogModal.style.display = 'flex';
    catalogModal.classList.add('active');
  }
}

function closeCatalogModal() {
  if (catalogModal) {
    catalogModal.style.display = 'none';
    catalogModal.classList.remove('active');
  }
}

// --- Interactive Widgets Insertion & Logic ---

function insertInteractiveWidget(type) {
  if (isReadOnly) return;
  const space = getActiveTaskContentRect();
  const origin = canvasOrigin();
  const centerEv = { pageX: origin.left + window.innerWidth / 3, pageY: origin.top + window.innerHeight / 3 };
  const p1 = pointForEvent(centerEv, space);

  const widget = {
    id: generateId('wdg_' + type),
    page_id: currentPageId,
    type: 'widget',
    widgetType: type,
    layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
    userId: getCurrentUserId(),
    points: [p1, { x: p1.x + 240 / viewScale, y: p1.y + 160 / viewScale }],
    data: getInitialWidgetData(type),
    space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
  };

  strokes.push(widget);
  const activePage = getActivePage();
  if (activePage) activePage.strokes = strokes;
  recordBoardHistoryMutation([], [widget]);
  selectedIds.clear();
  selectedIds.add(widget.id);
  setTool('select');
  redoStack = [];
  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  scheduleSave();
  realtimeSyncAdapter?.onStrokeCommit?.(widget);
}

function getInitialWidgetData(type) {
  if (type === 'flashcard') return { front: 'Формула корней квадратного уравнения', back: 'x = (-b ± √D) / (2a)\nD = b² - 4ac', flipped: false };
  if (type === 'spoiler') return { text: 'Правильный ответ: 42 (нажмите, чтобы скрыть)', revealed: false };
  if (type === 'checklist') return { items: [{ text: 'Проверить ОДЗ', done: true }, { text: 'Найти корни производной', done: false }, { text: 'Записать ответ', done: false }] };
  if (type === 'counter') return { count: 0 };
  if (type === 'timer') return { seconds: 300, running: false };
  if (type === 'dice') return { value: 6 };
  if (type === 'truth_table') return { formula: '(A and B) or not C', vars: ['A', 'B', 'C'] };
  if (type === 'logic_gates') return { in1: 1, in2: 0, gate: 'AND' };
  if (type === 'binary_calc') return { value: 25 };
  if (type === 'function_graph') return { expr: 'x*x - 4' };
  if (type === 'number_line') return { from: -5, to: 5, interval: [1, 4] };
  if (type === 'fano_tree') return { codes: { A: '00', B: '01', C: '1' } };
  return {};
}

// --- Eraser Menu & Thickness Control ---

function createEraserMenu() {
  eraserMenu = document.createElement('div');
  eraserMenu.className = 'boo-canvas-eraser-menu';
  eraserMenu.style.display = 'none';

  // 1. Mode Selector (Strokes / Objects)
  const modeSec = document.createElement('div');
  modeSec.className = 'boo-eraser-menu-section';
  modeSec.innerHTML = `
    <div class="boo-eraser-menu-label">
      <span>Режим ластика</span>
    </div>
    <div class="boo-eraser-mode-group">
      <button type="button" class="boo-eraser-mode-btn" data-mode="eraser_stroke" title="Стирать нарисованные линии как обычной стёркой">
        <i class="ph-bold ph-eraser"></i>
        <span>Штрихи</span>
      </button>
      <button type="button" class="boo-eraser-mode-btn" data-mode="eraser_object" title="Удалять целый объект (фигуру, стикер, линию) в 1 клик">
        <i class="ph-bold ph-trash"></i>
        <span>Объекты</span>
      </button>
    </div>
  `;
  modeSec.querySelectorAll('.boo-eraser-mode-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setTool(btn.dataset.mode);
      updateEraserUi();
    });
  });
  eraserMenu.appendChild(modeSec);

  // 2. Thickness / Size Section
  const sizeSec = document.createElement('div');
  sizeSec.className = 'boo-eraser-menu-section';
  sizeSec.innerHTML = `
    <div class="boo-eraser-menu-label">
      <span>Толщина ластика</span>
      <span class="boo-eraser-size-val" id="boo-eraser-size-text">${eraserSize}px</span>
    </div>
    <div class="boo-eraser-size-presets">
      <button type="button" class="boo-eraser-size-btn" data-size="12" title="Тонкий (12px)">
        <span class="boo-eraser-dot" style="width: 8px; height: 8px;"></span>
        <span>12</span>
      </button>
      <button type="button" class="boo-eraser-size-btn" data-size="24" title="Стандартный (24px)">
        <span class="boo-eraser-dot" style="width: 14px; height: 14px;"></span>
        <span>24</span>
      </button>
      <button type="button" class="boo-eraser-size-btn" data-size="48" title="Широкий (48px)">
        <span class="boo-eraser-dot" style="width: 22px; height: 22px;"></span>
        <span>48</span>
      </button>
      <button type="button" class="boo-eraser-size-btn" data-size="80" title="Очень широкий (80px)">
        <span class="boo-eraser-dot" style="width: 30px; height: 30px;"></span>
        <span>80</span>
      </button>
    </div>
    <div class="boo-eraser-slider-row">
      <input type="range" class="boo-eraser-slider" id="boo-eraser-slider" min="6" max="100" step="2" value="${eraserSize}">
    </div>
    <div class="boo-eraser-preview-wrap">
      <div class="boo-eraser-preview-dot" id="boo-eraser-preview-dot"></div>
    </div>
  `;

  sizeSec.querySelectorAll('.boo-eraser-size-btn').forEach((b) => {
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      setEraserSize(Number(b.dataset.size));
    });
  });

  const slider = sizeSec.querySelector('#boo-eraser-slider');
  slider.addEventListener('input', (e) => {
    setEraserSize(Number(e.target.value));
  });

  eraserMenu.appendChild(sizeSec);
  document.body.appendChild(eraserMenu);
}

function setEraserSize(size) {
  eraserSize = Math.max(6, Math.min(100, Math.round(size)));
  try {
    localStorage.setItem('boo_whiteboard_eraser_size', String(eraserSize));
  } catch (e) {}
  updateEraserUi();
}

function updateEraserUi() {
  const txt = document.getElementById('boo-eraser-size-text');
  if (txt) txt.textContent = `${eraserSize}px`;

  const slider = document.getElementById('boo-eraser-slider');
  if (slider) slider.value = String(eraserSize);

  if (eraserMenu) {
    eraserMenu.querySelectorAll('.boo-eraser-size-btn').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.size) === eraserSize);
    });
    eraserMenu.querySelectorAll('.boo-eraser-mode-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === (tool === 'eraser_object' ? 'eraser_object' : 'eraser_stroke'));
    });
    const dot = document.getElementById('boo-eraser-preview-dot');
    if (dot) {
      const visualSize = Math.max(6, Math.min(48, eraserSize));
      dot.style.width = `${visualSize}px`;
      dot.style.height = `${visualSize}px`;
    }
  }

  const eraserBtn = document.getElementById('boo-tb-eraser');
  if (eraserBtn) {
    eraserBtn.title = `Ластик (E) — ${eraserSize}px`;
  }
}

function toggleEraserMenu(show) {
  if (!eraserMenu || !toolbar) return;
  const isCurrentlyActive = eraserMenu.classList.contains('active') && eraserMenu.style.display !== 'none';
  const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleMoreMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    updateEraserUi();
    const eraserBtn = document.getElementById('boo-tb-eraser');
    eraserMenu.style.display = 'flex';
    eraserMenu.classList.add('active');
    positionFlyoutNextTo(eraserMenu, eraserBtn);
  } else {
    eraserMenu.style.display = 'none';
    eraserMenu.classList.remove('active');
  }
}

// --- Expandable "More Tools" Flyout Panel ---

function createMoreMenu() {
  moreMenu = document.createElement('div');
  moreMenu.className = 'boo-canvas-more-menu';
  moreMenu.style.display = 'none';

  const header = document.createElement('div');
  header.className = 'boo-more-menu-header';
  header.innerHTML = `<span>Дополнительные инструменты</span>`;
  moreMenu.appendChild(header);

  const list = document.createElement('div');
  list.className = 'boo-more-menu-list';

  const items = [
    {
      id: 'connector',
      icon: 'ph-arrow-up-right',
      title: 'Стрелка / Соединитель',
      badge: 'A',
      action: () => { setTool('connector'); toggleMoreMenu(false); },
    },
    {
      id: 'note',
      icon: 'ph-notepad',
      title: 'Стикер / Заметка',
      badge: 'S',
      action: () => { setTool('note'); toggleMoreMenu(false); },
    },
    {
      id: 'text',
      icon: 'ph-text-t',
      title: 'Текст',
      badge: 'T',
      action: () => { setTool('text'); toggleMoreMenu(false); },
    },
    {
      id: 'math',
      icon: 'ph-function',
      title: 'Формула LaTeX / Математика',
      badge: 'F',
      action: () => { openMathModal(); toggleMoreMenu(false); },
    },
    {
      id: 'laser',
      icon: 'ph-sparkle',
      title: 'Лазерная указка',
      badge: 'L',
      action: () => {
        if (tool !== 'laser') setTool('laser');
        toggleLaserMenu();
        toggleMoreMenu(false);
      },
    },
    {
      id: 'eyedropper',
      icon: 'ph-eyedropper',
      title: 'Пипетка цвета',
      badge: '',
      action: () => { setTool('eyedropper'); toggleMoreMenu(false); },
    },
    {
      id: 'image',
      icon: 'ph-image',
      title: 'Вставить изображение',
      badge: 'I',
      action: () => { hiddenFileInput?.click(); toggleMoreMenu(false); },
    },
    {
      id: 'student_viewport',
      icon: 'ph-bounding-box',
      title: 'Контур экрана ученика',
      badge: (typeof window.isStudentViewportActive === 'function' ? (window.isStudentViewportActive() ? 'ВКЛ' : 'ВЫКЛ') : 'ВКЛ'),
      action: () => {
        window.toggleStudentViewportOutline?.();
        updateMoreMenuUi();
        toggleMoreMenu(false);
      },
    },
  ];

  items.forEach((it) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'boo-more-item-btn';
    btn.dataset.toolId = it.id;
    btn.innerHTML = `
      <i class="ph-bold ${it.icon}"></i>
      <span class="boo-more-item-label">${it.title}</span>
      ${it.badge ? `<kbd class="boo-more-kbd">${it.badge}</kbd>` : ''}
    `;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      it.action();
    });
    list.appendChild(btn);
  });

  const sep = document.createElement('div');
  sep.className = 'boo-more-menu-sep';
  list.appendChild(sep);

  // Catalog placeholder (Clock icon, unclickable / disabled)
  const clockBtn = document.createElement('button');
  clockBtn.type = 'button';
  clockBtn.className = 'boo-more-item-btn is-placeholder';
  clockBtn.disabled = true;
  clockBtn.title = 'Каталог инструментов (скоро)';
  clockBtn.innerHTML = `
    <i class="ph-bold ph-clock"></i>
    <span class="boo-more-item-label">Каталог инструментов</span>
    <span class="boo-more-soon-badge">скоро</span>
  `;
  list.appendChild(clockBtn);

  moreMenu.appendChild(list);
  document.body.appendChild(moreMenu);
}

function toggleMoreMenu(show) {
  if (!moreMenu || !toolbar) return;
  const isCurrentlyActive = moreMenu.classList.contains('active') && moreMenu.style.display !== 'none';
  const next = typeof show === 'boolean' ? show : !isCurrentlyActive;
  if (isReadOnly && next) return;
  if (next) {
    toggleBrushMenu(false);
    toggleShapesMenu(false);
    toggleLaserMenu(false);
    toggleEraserMenu(false);
    togglePropPopover(false);
    toggleClearConfirm(false);
    updateMoreMenuUi();
    const moreBtn = document.getElementById('boo-tb-more');
    moreMenu.style.display = 'flex';
    moreMenu.classList.add('active');
    positionFlyoutNextTo(moreMenu, moreBtn);
  } else {
    moreMenu.style.display = 'none';
    moreMenu.classList.remove('active');
  }
}

function updateMoreMenuUi() {
  if (!moreMenu) return;
  const moreToolIds = ['connector', 'note', 'text', 'laser', 'eyedropper'];
  moreMenu.querySelectorAll('.boo-more-item-btn').forEach((btn) => {
    const tId = btn.dataset.toolId;
    if (!tId) return;
    if (tId === 'student_viewport') {
      const active = typeof window.isStudentViewportActive === 'function' ? window.isStudentViewportActive() : true;
      btn.classList.toggle('active', active);
      const kbd = btn.querySelector('.boo-more-kbd');
      if (kbd) {
        kbd.textContent = active ? 'ВКЛ' : 'ВЫКЛ';
        kbd.style.color = active ? '#4f46e5' : '';
        kbd.style.borderColor = active ? '#c7d2fe' : '';
        kbd.style.backgroundColor = active ? '#eef2ff' : '';
      }
    } else {
      btn.classList.toggle('active', tool === tId);
    }
  });
  const moreBtn = document.getElementById('boo-tb-more');
  if (moreBtn) {
    moreBtn.classList.toggle('active', moreToolIds.includes(tool));
  }
}

// --- LaTeX Formula Editor Modal ---

function createMathModal() {
  mathModal = document.createElement('div');
  mathModal.className = 'boo-canvas-catalog-overlay boo-canvas-math-modal';
  mathModal.style.display = 'none';

  const modal = document.createElement('div');
  modal.className = 'boo-canvas-catalog-modal';
  modal.style.maxWidth = '540px';
  modal.innerHTML = `
    <div class="boo-catalog-header">
      <div class="boo-catalog-title"><i class="ph-bold ph-function"></i> Редактор математических формул (LaTeX)</div>
      <button type="button" class="boo-catalog-close" id="boo-math-close-btn">&times;</button>
    </div>
    <div style="padding: 16px 20px; display: flex; flex-direction: column; gap: 12px;">
      <div style="display: flex; gap: 5px; flex-wrap: wrap;">
        <button type="button" class="boo-cat-tab" data-snippet="\\frac{a}{b}">a/b (Дробь)</button>
        <button type="button" class="boo-cat-tab" data-snippet="x^{2}">x² (Степень)</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\sqrt{x}">√x (Корень)</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\sum_{i=1}^{n}">∑</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\lim_{x \\to \\infty}">lim</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\int_{a}^{b}">∫</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\land">∧ (И)</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\lor">∨ (ИЛИ)</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\neg">¬ (НЕ)</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\in">∈</button>
        <button type="button" class="boo-cat-tab" data-snippet="\\cup">∪</button>
      </div>
      <textarea id="boo-math-latex-input" style="width: 100%; height: 90px; padding: 10px; font-family: ui-monospace, monospace; font-size: 13px; border: 1px solid #cbd5e1; border-radius: 10px; outline: none;" placeholder="Введите формулу в формате LaTeX, например: x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}">x = \\frac{-b \\pm \\sqrt{D}}{2a}</textarea>
      <div id="boo-math-preview-render" style="min-height: 44px; padding: 10px; background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 10px; display: flex; align-items: center; justify-content: center; font-size: 16px;"></div>
      <div style="display: flex; justify-content: flex-end; gap: 8px;">
        <button type="button" class="boo-confirm-btn boo-confirm-cancel" id="boo-math-cancel-btn">Отмена</button>
        <button type="button" class="boo-confirm-btn boo-confirm-danger" id="boo-math-insert-btn">Вставить на доску</button>
      </div>
    </div>
  `;

  modal.querySelector('#boo-math-close-btn').addEventListener('click', () => closeMathModal());
  modal.querySelector('#boo-math-cancel-btn').addEventListener('click', () => closeMathModal());

  const input = modal.querySelector('#boo-math-latex-input');
  const preview = modal.querySelector('#boo-math-preview-render');

  modal.querySelectorAll('[data-snippet]').forEach((b) => {
    b.addEventListener('click', () => {
      input.value += b.dataset.snippet;
      updateMathPreview();
    });
  });

  input.addEventListener('input', () => updateMathPreview());

  const insertBtn = modal.querySelector('#boo-math-insert-btn');
  insertBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    e.preventDefault();
    try {
      const latex = input.value.trim();
      if (latex) {
        insertMathFormula(latex, editingMathObj?.id);
      }
    } catch (err) {
      console.error('Error inserting math formula:', err);
    } finally {
      closeMathModal();
    }
  });

  input.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      insertBtn.click();
    }
  });

  mathModal.appendChild(modal);
  document.body.appendChild(mathModal);

  function updateMathPreview() {
    const val = input.value.trim();
    if (window.katex && typeof window.katex.renderToString === 'function') {
      try {
        preview.innerHTML = window.katex.renderToString(val, { displayMode: true, throwOnError: false });
      } catch (e) {
        preview.textContent = val;
      }
    } else {
      preview.textContent = `$${val}$`;
      ensureKaTeXLoaded(updateMathPreview);
    }
  }
}

let editingMathObj = null;
let katexLoadingPromise = null;

function ensureKaTeXLoaded(callback) {
  if (window.katex && typeof window.katex.renderToString === 'function') {
    if (typeof callback === 'function') callback();
    return;
  }
  if (!katexLoadingPromise) {
    katexLoadingPromise = new Promise((resolve) => {
      if (!document.querySelector('link[href*="katex"]')) {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = '/static/katex/katex/katex.css';
        document.head.appendChild(link);
      }
      if (!window.katex) {
        const script = document.createElement('script');
        script.src = '/static/katex/katex/katex.js';
        script.onload = () => {
          resolve(true);
          syncDomWidgets();
        };
        script.onerror = () => resolve(false);
        document.head.appendChild(script);
      } else {
        resolve(true);
      }
    });
  }
  if (typeof callback === 'function') {
    katexLoadingPromise.then(() => {
      if (window.katex) callback();
    });
  }
}

function openMathModal(mathObj) {
  if (isReadOnly) return;
  editingMathObj = mathObj || null;
  const input = mathModal?.querySelector('#boo-math-latex-input');
  const insertBtn = mathModal?.querySelector('#boo-math-insert-btn');
  if (input) {
    input.value = mathObj ? (mathObj.latex || '') : 'x = \\frac{-b \\pm \\sqrt{D}}{2a}';
  }
  if (insertBtn) {
    insertBtn.textContent = mathObj ? 'Сохранить изменения' : 'Вставить на доску';
  }
  const preview = mathModal?.querySelector('#boo-math-preview-render');
  if (preview && input) {
    const updatePreview = () => {
      const val = input.value.trim();
      if (window.katex && typeof window.katex.renderToString === 'function') {
        try {
          preview.innerHTML = window.katex.renderToString(val, { displayMode: true, throwOnError: false });
        } catch (_) { preview.textContent = val; }
      } else {
        preview.textContent = `$${val}$`;
        ensureKaTeXLoaded(updatePreview);
      }
    };
    updatePreview();
  }
  if (mathModal) {
    mathModal.style.display = 'flex';
    mathModal.classList.add('active');
  }
  setTimeout(() => {
    input?.focus();
    input?.select();
  }, 50);
}

function closeMathModal() {
  editingMathObj = null;
  if (mathModal) {
    mathModal.style.display = 'none';
    mathModal.classList.remove('active');
  }
}

function insertMathFormula(latex, existingId) {
  if (isReadOnly) return;
  if (existingId) {
    const existing = strokes.find((s) => s.id === existingId);
    if (existing) {
      const before = cloneBoardHistoryStroke(existing);
      existing.latex = latex;
      existing.layoutBounds = null;
      redoStack = [];
      dirty = true;
      saveLocal();
      redraw();
      syncDomWidgets();
      updateSelectionBox();
      recordBoardHistoryMutation([before], [existing]);
      scheduleSave();
      realtimeSyncAdapter?.onStrokeCommit?.(existing);
      return;
    }
  }

  const space = getActiveTaskContentRect();
  const origin = canvasOrigin();
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : (embeddedTarget ? embeddedTarget.clientWidth : window.innerWidth);
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : (embeddedTarget ? embeddedTarget.clientHeight : window.innerHeight);

  const centerEv = {
    pageX: origin.left + width / 2,
    pageY: origin.top + height / 2,
    clientX: origin.left - window.scrollX + width / 2,
    clientY: origin.top - window.scrollY + height / 2,
  };
  const p1 = pointForEvent(centerEv, space);
  const mathW = 200 / Math.max(viewScale, 0.1);
  const mathH = 60 / Math.max(viewScale, 0.1);
  const startX = p1.x - mathW / 2;
  const startY = p1.y - mathH / 2;
  const pt1 = {
    x: startX,
    y: startY,
  };
  if (space) {
    pt1.rx = (startX - space.left) / Math.max(space.width, 1);
    pt1.ry = (startY - space.top) / Math.max(space.height, 1);
  }
  const pt2 = {
    x: startX + mathW,
    y: startY + mathH,
  };
  if (space) {
    pt2.rx = (startX + mathW - space.left) / Math.max(space.width, 1);
    pt2.ry = (startY + mathH - space.top) / Math.max(space.height, 1);
  }

  const mathObj = {
    id: generateId('math'),
    page_id: currentPageId,
    type: 'math',
    layoutBounds: null,
    layer: (isReviewMode || isTeacherDraftMode) ? 'teacher' : 'student',
    userId: getCurrentUserId(),
    latex,
    fontSize: 22,
    color: '#0f172a',
    points: [pt1, pt2],
    space: space ? { left: space.left, top: space.top, width: space.width, height: space.height, task_id: space.task_id } : null,
  };

  redoStack = [];
  strokes.push(mathObj);
  const curPage = getActivePage();
  if (curPage) {
    curPage.strokes = strokes;
  }
  selectedIds.clear();
  selectedIds.add(mathObj.id);
  setTool('select');
  dirty = true;
  saveLocal();
  redraw();
  syncDomWidgets();
  updateSelectionBox();
  updateReviewLayerUI();
  recordBoardHistoryMutation([], [mathObj]);
  scheduleSave();
  realtimeSyncAdapter?.onStrokeCommit?.(mathObj);
}

// --- Export Modal (PNG, SVG, PDF, JSON) ---

function createExportModal() {
  exportModal = document.createElement('div');
  exportModal.className = 'boo-canvas-catalog-overlay';
  exportModal.style.display = 'none';

  const modal = document.createElement('div');
  modal.className = 'boo-canvas-export-modal';
  modal.innerHTML = `
    <div style="display: flex; align-items: center; justify-content: space-between;">
      <strong style="font-size: 15px; color: #0f172a;"><i class="ph-bold ph-export"></i> Экспорт доски BooStudy</strong>
      <button type="button" class="boo-catalog-close" id="boo-export-close-btn">&times;</button>
    </div>
    <p style="font-size: 12px; color: #64748b; margin: 0;">Выберите формат для сохранения конспекта или решения:</p>
    <div class="boo-export-options">
      <button type="button" class="boo-export-btn" id="boo-exp-png"><i class="ph-bold ph-file-png"></i> <span>Изображение PNG</span></button>
      <button type="button" class="boo-export-btn" id="boo-exp-svg"><i class="ph-bold ph-file-svg"></i> <span>Векторный SVG</span></button>
      <button type="button" class="boo-export-btn" id="boo-exp-pdf"><i class="ph-bold ph-file-pdf"></i> <span>Документ PDF</span></button>
      <button type="button" class="boo-export-btn" id="boo-exp-json"><i class="ph-bold ph-file-code"></i> <span>Файл проекта BooStudy (.json)</span></button>
    </div>
  `;

  modal.querySelector('#boo-export-close-btn').addEventListener('click', () => closeExportModal());
  modal.querySelector('#boo-exp-png').addEventListener('click', () => { exportPNG(); closeExportModal(); });
  modal.querySelector('#boo-exp-svg').addEventListener('click', () => { exportSVG(); closeExportModal(); });
  modal.querySelector('#boo-exp-pdf').addEventListener('click', () => { exportPDF(); closeExportModal(); });
  modal.querySelector('#boo-exp-json').addEventListener('click', () => { exportJSON(); closeExportModal(); });

  exportModal.appendChild(modal);
  document.body.appendChild(exportModal);
}

function openExportModal() {
  if (exportModal) {
    exportModal.style.display = 'flex';
    exportModal.classList.add('active');
  }
}

function closeExportModal() {
  if (exportModal) {
    exportModal.style.display = 'none';
    exportModal.classList.remove('active');
  }
}

function exportPNG() {
  if (!canvas) return;
  const link = document.createElement('a');
  link.download = `boostudy_whiteboard_${Date.now()}.png`;
  link.href = canvas.toDataURL('image/png');
  link.click();
}

function exportSVG() {
  let svgContent = `<svg xmlns="http://www.w3.org/2000/svg" width="${canvas.width}" height="${canvas.height}">\n`;
  svgContent += `<rect width="100%" height="100%" fill="#ffffff" />\n`;
  strokes.forEach((s) => {
    if (s.points && s.points.length > 1) {
      const d = s.points.map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
      svgContent += `<path d="${d}" stroke="${s.color || '#000'}" stroke-width="${s.width || 3}" fill="none" stroke-linecap="round" />\n`;
    }
  });
  svgContent += `</svg>`;
  const blob = new Blob([svgContent], { type: 'image/svg+xml' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.download = `boostudy_whiteboard_${Date.now()}.svg`;
  link.href = url;
  link.click();
  URL.revokeObjectURL(url);
}

function exportPDF() {
  window.print();
}

function exportJSON() {
  const data = {
    version: 2,
    pages,
    currentPageId,
    strokes,
    createdAt: new Date().toISOString(),
  };
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.download = `boostudy_board_${Date.now()}.json`;
  link.href = url;
  link.click();
  URL.revokeObjectURL(url);
}

// --- Laser Pointer Animation Loop & Rendering (ALWAYS Topmost) ---

function drawLaserTop() {
  if (!laserCtx || !laserCanvas) return;

  if (embeddedTarget) {
    const arena = embeddedTarget.closest('#trainer-arena-view');
    if (arena && laserCanvas.parentElement !== arena) {
      arena.appendChild(laserCanvas);
      laserCanvas.style.position = 'absolute';
      laserCanvas.style.zIndex = '999999';
      laserCanvas.style.pointerEvents = 'none';
    }
    if (arena) {
      const origin = canvasOrigin();
      const aRect = arena.getBoundingClientRect();
      laserCanvas.style.left = `${origin.left - aRect.left}px`;
      laserCanvas.style.top = `${origin.top - aRect.top}px`;
    }
  }

  if (canvas && (laserCanvas.width !== canvas.width || laserCanvas.height !== canvas.height)) {
    laserCanvas.width = canvas.width;
    laserCanvas.height = canvas.height;
    laserCanvas.style.width = canvas.style.width;
    laserCanvas.style.height = canvas.style.height;
  }

  const hasTrail = laserTrail.length > 0;

  if (!hasTrail) {
    if (!laserCleared) {
      laserCtx.setTransform(1, 0, 0, 1, 0, 0);
      laserCtx.clearRect(0, 0, laserCanvas.width, laserCanvas.height);
      laserCleared = true;
    }
    return;
  }

  laserCleared = false;
  laserCtx.setTransform(1, 0, 0, 1, 0, 0);
  laserCtx.clearRect(0, 0, laserCanvas.width, laserCanvas.height);

  laserCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  laserCtx.lineCap = 'round';
  laserCtx.lineJoin = 'round';

  let offsetX = 0;
  let offsetY = 0;
  if (laserCanvas.parentElement && laserCanvas.parentElement.id === 'lesson-os-top-laser-layer') {
    const topRect = laserCanvas.parentElement.getBoundingClientRect();
    const origin = canvasOrigin();
    offsetX = origin.left - topRect.left;
    offsetY = origin.top - topRect.top;
  }

  const now = Date.now();
  const lColor = (interactionMode === 'laser' ? laserColor : (remoteLaserColor || laserColor)) || '#ef4444';
  const baseWidth = Math.max(3, (interactionMode === 'laser' ? laserWidth : (remoteLaserWidth || laserWidth || 6)));

  if (laserTrail.length > 1) {
    // Project all points in laserTrail to current screen space for rendering
    // This guarantees the laser trail stays firmly pinned to world coordinates during pan/zoom!
    const projectedTrail = laserTrail.map((p) => {
      if (p.wx !== undefined && p.wy !== undefined && typeof pointToScreen === 'function') {
        const s = pointToScreen({ x: p.wx, y: p.wy });
        return { x: s.x, y: s.y, t: p.t, isStart: p.isStart, wx: p.wx, wy: p.wy };
      }
      return p;
    });

    // Group points into continuous segments by isStart
    const segments = [];
    let currentSeg = [];
    for (let i = 0; i < projectedTrail.length; i++) {
      const pt = projectedTrail[i];
      if (pt.isStart && currentSeg.length > 0) {
        segments.push(currentSeg);
        currentSeg = [];
      }
      currentSeg.push(pt);
    }
    if (currentSeg.length > 0) segments.push(currentSeg);

    // Pre-chunk segments into batches of ~8 points with 1 overlapping point
    // to eliminate per-point stroke() calls while preserving smooth opacity fade
    const segmentBatches = segments.map((seg) => {
      if (seg.length < 2) return [];
      const chunkSize = 8;
      const chunks = [];
      for (let i = 0; i < seg.length; i += (chunkSize - 1)) {
        const chunk = seg.slice(i, i + chunkSize);
        if (chunk.length >= 2) {
          const avgAge = chunk.reduce((sum, p) => sum + (now - p.t), 0) / chunk.length;
          if (avgAge < 1200) {
            const alpha = Math.max(0.04, 1 - avgAge / 1200);
            chunks.push({ points: chunk, alpha });
          }
        }
        if (i + chunkSize >= seg.length) break;
      }
      return chunks;
    });

    // Pass 1: Outer smooth glowing neon bloom (Centripetal Catmull-Rom spline)
    laserCtx.save();
    laserCtx.shadowColor = lColor;
    laserCtx.shadowBlur = Math.min(8, Math.round(baseWidth * 1.1));
    segmentBatches.forEach((chunks) => {
      chunks.forEach(({ points, alpha }) => {
        laserCtx.beginPath();
        laserCtx.strokeStyle = hexToRgba(lColor, alpha * 0.78);
        laserCtx.lineWidth = Math.max(2.5, baseWidth * 1.55 * alpha);
        drawSmoothSpline(laserCtx, points, offsetX, offsetY);
        laserCtx.stroke();
      });
    });
    laserCtx.restore();

    // Pass 2: Inner white-hot smooth core
    laserCtx.save();
    laserCtx.shadowColor = '#ffffff';
    laserCtx.shadowBlur = 2;
    segmentBatches.forEach((chunks) => {
      chunks.forEach(({ points, alpha }) => {
        laserCtx.beginPath();
        laserCtx.strokeStyle = `rgba(255, 255, 255, ${alpha * 0.95})`;
        laserCtx.lineWidth = Math.max(1.2, baseWidth * 0.45 * alpha);
        drawSmoothSpline(laserCtx, points, offsetX, offsetY);
        laserCtx.stroke();
      });
    });
    laserCtx.restore();
  }

  // Pass 3: Glowing laser head dot at current dragging tip
  if (laserTrail.length > 0) {
    const lastRaw = laserTrail[laserTrail.length - 1];
    const tip = (lastRaw.wx !== undefined && lastRaw.wy !== undefined && typeof pointToScreen === 'function')
      ? pointToScreen({ x: lastRaw.wx, y: lastRaw.wy })
      : lastRaw;
    laserCtx.save();
    laserCtx.beginPath();
    laserCtx.arc(tip.x + offsetX, tip.y + offsetY, baseWidth * 0.95, 0, Math.PI * 2);
    laserCtx.fillStyle = '#ffffff';
    laserCtx.shadowColor = lColor;
    laserCtx.shadowBlur = Math.min(10, Math.round(baseWidth * 1.3));
    laserCtx.fill();
    laserCtx.restore();
  }
}

// Mathematically exact Centripetal Catmull-Rom Spline (alpha = 0.5)
// Guarantees zero cusps, zero loops, and zero self-intersections on acute corners!
function drawSmoothSpline(c, pts, offX = 0, offY = 0) {
  if (!pts || pts.length < 2) return;
  if (pts.length === 2) {
    c.moveTo(pts[0].x + offX, pts[0].y + offY);
    c.lineTo(pts[1].x + offX, pts[1].y + offY);
    return;
  }

  c.moveTo(pts[0].x + offX, pts[0].y + offY);
  const alpha = 0.5; // Centripetal parameter

  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = i > 0 ? pts[i - 1] : { x: 2 * pts[0].x - pts[1].x, y: 2 * pts[0].y - pts[1].y };
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = (i + 2 < pts.length) ? pts[i + 2] : { x: 2 * pts[pts.length - 1].x - pts[pts.length - 2].x, y: 2 * pts[pts.length - 1].y - pts[pts.length - 2].y };

    const d01 = Math.max(0.0001, Math.pow(Math.hypot(p1.x - p0.x, p1.y - p0.y), alpha));
    const d12 = Math.max(0.0001, Math.pow(Math.hypot(p2.x - p1.x, p2.y - p1.y), alpha));
    const d23 = Math.max(0.0001, Math.pow(Math.hypot(p3.x - p2.x, p3.y - p2.y), alpha));

    const d01_d12 = d01 + d12;
    const d12_d23 = d12 + d23;

    const c1x = (p1.x * (2 * d01 * d01 + 3 * d01 * d12 + d12 * d12) + p2.x * (d01 * d01) - p0.x * (d12 * d12)) / (3 * d01 * d01_d12);
    const c1y = (p1.y * (2 * d01 * d01 + 3 * d01 * d12 + d12 * d12) + p2.y * (d01 * d01) - p0.y * (d12 * d12)) / (3 * d01 * d01_d12);

    const c2x = (p2.x * (2 * d23 * d23 + 3 * d23 * d12 + d12 * d12) + p1.x * (d23 * d23) - p3.x * (d12 * d12)) / (3 * d23 * d12_d23);
    const c2y = (p2.y * (2 * d23 * d23 + 3 * d23 * d12 + d12 * d12) + p1.y * (d23 * d23) - p3.y * (d12 * d12)) / (3 * d23 * d12_d23);

    c.bezierCurveTo(c1x + offX, c1y + offY, c2x + offX, c2y + offY, p2.x + offX, p2.y + offY);
  }
}

function startLaserLoop() {
  if (laserAnimFrame) return;
  function loop() {
    const now = Date.now();
    if (laserTrail.length > 0) {
      laserTrail = laserTrail.filter((p) => now - p.t < 1200);
      drawLaserTop();
    } else if (!laserCleared) {
      drawLaserTop();
    }
    laserAnimFrame = requestAnimationFrame(loop);
  }
  laserAnimFrame = requestAnimationFrame(loop);
}

// --- Rendering Engine ---

function hexToRgba(hex, alpha = 1) {
  if (!hex || typeof hex !== 'string') return `rgba(239, 68, 68, ${alpha})`;
  if (!hex.startsWith('#')) return hex;
  const h = hex.replace('#', '');
  const r = parseInt(h.length === 3 ? h[0] + h[0] : h.substring(0, 2), 16) || 0;
  const g = parseInt(h.length === 3 ? h[1] + h[1] : h.substring(2, 4), 16) || 0;
  const b = parseInt(h.length === 3 ? h[2] + h[2] : h.substring(4, 6), 16) || 0;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

let lastBgTransformKey = '';
function syncCanvasBackgroundTransform() {
  if (!overlay) return;
  const curPage = getActivePage();
  const bgType = curPage.background || 'dots';
  if (bgType === 'plain') {
    if (lastBgTransformKey !== 'plain') {
      overlay.style.backgroundPosition = '';
      overlay.style.backgroundSize = '';
      lastBgTransformKey = 'plain';
    }
    return;
  }
  const baseSize = (bgType === 'ruled') ? 28 : (bgType === 'millimeter' || bgType === 'coord' ? 40 : 24);
  const curSize = baseSize * viewScale;
  const width = canvas ? (canvas.width / Math.max(dpr, 1)) : window.innerWidth;
  const height = canvas ? (canvas.height / Math.max(dpr, 1)) : window.innerHeight;
  const originX = width / 2 - (width / 2) * viewScale + viewOffsetX;
  const originY = height / 2 - (height / 2) * viewScale + viewOffsetY;
  const posX = ((originX % curSize) + curSize) % curSize;
  const posY = ((originY % curSize) + curSize) % curSize;
  const key = `${bgType}_${posX.toFixed(1)}_${posY.toFixed(1)}_${curSize.toFixed(1)}`;
  if (key === lastBgTransformKey) return;
  lastBgTransformKey = key;
  overlay.style.backgroundPosition = `${posX}px ${posY}px`;
  overlay.style.backgroundSize = (bgType === 'ruled') ? `100% ${curSize}px` : `${curSize}px ${curSize}px`;
}



