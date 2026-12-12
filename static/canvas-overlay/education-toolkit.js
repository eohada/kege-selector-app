/* BooStudy Education Toolkit: classroom-ready math, geometry and activity tools. */
(() => {
  'use strict';

  const API = () => window.BooCanvasOverlay;
  const ROOT_ID = 'boo-education-toolkit';
  const PANEL_ID = 'boo-education-toolkit-panel';
  const tabs = [
    { id: 'math', label: 'Математика', icon: 'ph-function' },
    { id: 'geometry', label: 'Геометрия', icon: 'ph-triangle' },
    { id: 'activities', label: 'Задания', icon: 'ph-student' },
  ];

  const collections = {
    math: [
      { title: 'Формулы и графики', items: [
        { label: 'Формула LaTeX', icon: 'ph-function', action: () => API()?.openMath?.() },
        { label: 'Координатная плоскость', icon: 'ph-chart-scatter', widget: 'coordinate_plane' },
        { label: 'График функции', icon: 'ph-chart-line', widget: 'function_graph' },
        { label: 'Числовая прямая', icon: 'ph-arrows-horizontal', widget: 'number_line' },
        { label: 'Тригонометрический круг', icon: 'ph-circle', widget: 'trigonometry_circle' },
      ] },
      { title: 'Точки и векторы', items: [
        { label: 'Точка A(2, 3)', icon: 'ph-map-pin', point: { label: 'A(2, 3)', dx: -74, dy: -34 } },
        { label: 'Вектор v = (3, 2)', icon: 'ph-arrow-up-right', vector: { label: 'v = (3, 2)', dx: 150, dy: 80 } },
      ] },
      { title: 'Инструменты построения', items: [
        { label: 'Линейка', icon: 'ph-ruler', tool: 'ruler' },
        { label: 'Транспортир', icon: 'ph-angle', tool: 'protractor' },
      ] },
    ],
    geometry: [
      { title: 'Плоские фигуры', items: [
        { label: 'Прямоугольник', icon: 'ph-rectangle', tool: 'rectangle' },
        { label: 'Квадрат', icon: 'ph-square', tool: 'square' },
        { label: 'Треугольник', icon: 'ph-triangle', tool: 'triangle' },
        { label: 'Равносторонний треугольник', icon: 'ph-triangle', tool: 'equilateral-triangle' },
        { label: 'Прямоугольный треугольник', icon: 'ph-triangle', tool: 'right-triangle' },
        { label: 'Ромб', icon: 'ph-diamond', tool: 'rhombus' },
        { label: 'Параллелограмм', icon: 'ph-parallelogram', tool: 'parallelogram' },
        { label: 'Трапеция', icon: 'ph-parallelogram', tool: 'trapezoid' },
        { label: 'Окружность', icon: 'ph-circle', tool: 'circle' },
        { label: 'Эллипс', icon: 'ph-ellipse', tool: 'ellipse' },
        { label: 'Полукруг', icon: 'ph-circle-half', tool: 'semicircle' },
        { label: 'Сектор', icon: 'ph-chart-pie-slice', tool: 'sector' },
        { label: 'Многоугольник', icon: 'ph-polygon', tool: 'polygon' },
      ] },
      { title: 'Объёмные фигуры', items: [
        { label: 'Куб', icon: 'ph-cube', tool: 'cube' },
        { label: 'Цилиндр', icon: 'ph-cylinder', tool: 'cylinder' },
        { label: 'Конус', icon: 'ph-funnel', tool: 'cone' },
        { label: 'Пирамида', icon: 'ph-triangle', tool: 'pyramid' },
      ] },
    ],
    activities: [
      { title: 'Таблицы', items: [
        { label: 'Таблица истинности', icon: 'ph-table', widget: 'truth_table' },
        { label: 'Таблица значений y = x²', icon: 'ph-table', widget: 'editable_table', widgetData: { cells: [['x', 'y = x²'], ['-2', '4'], ['-1', '1'], ['0', '0'], ['1', '1'], ['2', '4']] } },
        { label: 'Таблица для заполнения', icon: 'ph-table', widget: 'editable_table', widgetData: { cells: [['Понятие', 'Определение', 'Пример'], ['', '', ''], ['', '', '']] } },
      ] },
      { title: 'Python · только текстовые примеры', items: [
        { label: 'Функция среднего', icon: 'ph-code', widget: 'python_code', widgetData: { code: 'def average(values):\n    return sum(values) / len(values)\n\nscores = [5, 4, 5]\nprint(average(scores))' } },
        { label: 'Цикл и накопление', icon: 'ph-code', widget: 'python_code', widgetData: { code: 'total = 0\nfor value in [2, 4, 6]:\n    total += value\n\nprint(total)' } },
        { label: 'Пустой фрагмент Python', icon: 'ph-code', widget: 'python_code', widgetData: { code: '' } },
      ] },
      { title: 'Блок-схемы', items: [
        { label: 'Стартовая блок-схема', icon: 'ph-flow-arrow', flowchart: true },
        { label: 'Фигура «Процесс»', icon: 'ph-rectangle', tool: 'process' },
        { label: 'Фигура «Условие»', icon: 'ph-diamond', tool: 'decision' },
        { label: 'Соединитель-стрелка', icon: 'ph-arrow-right', tool: 'arrow' },
      ] },
      { title: 'Интерактивная практика', items: [
        { label: 'Логические элементы', icon: 'ph-cpu', widget: 'logic_gates' },
        { label: 'Перевод систем счисления', icon: 'ph-binary', widget: 'binary_calc' },
        { label: 'Дерево Фано', icon: 'ph-tree-structure', widget: 'fano_tree' },
        { label: 'Граф и поиск пути', icon: 'ph-graph', widget: 'graph' },
        { label: 'Исполнитель Черепаха', icon: 'ph-navigation-arrow', widget: 'turtle' },
      ] },
      { title: 'Материалы урока', items: [
        { label: 'Карточка вопрос / ответ', icon: 'ph-cards', widget: 'flashcard' },
        { label: 'Чек-лист', icon: 'ph-check-square', widget: 'checklist' },
        { label: 'Скрытый ответ', icon: 'ph-eye-slash', widget: 'spoiler' },
        { label: 'Таймер на 5 минут', icon: 'ph-timer', widget: 'timer' },
        { label: 'Счётчик', icon: 'ph-plus-minus', widget: 'counter' },
        { label: 'Кубик', icon: 'ph-dice-six', widget: 'dice' },
      ] },
    ],
  };

  const savedTab = (() => {
    try { return window.localStorage.getItem('boo_canvas_education_tab_v1'); }
    catch (_) { return null; }
  })();
  let activeTab = savedTab || 'math';
  let outsideHandler;
  let keyHandler;

  function isAvailable() {
    return Boolean(API() && document.querySelector('.boo-canvas-overlay.active'));
  }

  function dispatch(type, detail = {}) {
    window.dispatchEvent(new CustomEvent(`boo-education:${type}`, { detail }));
  }

  function closePanel({ restoreFocus = false } = {}) {
    const root = document.getElementById(ROOT_ID);
    const panel = document.getElementById(PANEL_ID);
    root?.querySelector('button')?.setAttribute('aria-expanded', 'false');
    panel?.remove();
    if (outsideHandler) document.removeEventListener('pointerdown', outsideHandler, true);
    if (keyHandler) document.removeEventListener('keydown', keyHandler, true);
    outsideHandler = null;
    keyHandler = null;
    if (restoreFocus) root?.querySelector('button')?.focus();
  }

  function chooseItem(item) {
    const api = API();
    if (!api || api.isReadOnly?.()) return;
    closePanel({ restoreFocus: true });
    if (typeof item.action === 'function') item.action();
    else if (item.widget) api.insertInteractiveWidget?.(item.widget, item.widgetData);
    else if (item.point) insertPoint(api, item.point);
    else if (item.vector) insertVector(api, item.vector);
    else if (item.codeSnippet) api.insertNote?.({ colorTheme: 'blue', text: item.codeSnippet });
    else if (item.note) api.insertNote?.({ colorTheme: 'yellow', text: item.note });
    else if (item.flowchart) insertFlowchartStarter(api);
    else if (item.tool) api.setTool?.(item.tool);
    dispatch('tool-used', { tab: activeTab, label: item.label, type: item.widget || item.tool || (item.codeSnippet ? 'python-note' : item.flowchart ? 'flowchart' : 'action') });
  }

  function getCanvasCenter(api) {
    const bounds = api.getViewportWorldBounds?.();
    if (bounds && [bounds.worldX, bounds.worldY, bounds.worldW, bounds.worldH].every(Number.isFinite)) {
      return { x: bounds.worldX + bounds.worldW / 2, y: bounds.worldY + bounds.worldH / 2 };
    }
    const viewport = document.getElementById('whiteboard-canvas-viewport');
    const rect = viewport?.getBoundingClientRect();
    if (rect && typeof api.screenToWorld === 'function') return api.screenToWorld(rect.left + rect.width / 2, rect.top + rect.height / 2);
    return { x: 480, y: 320 };
  }

  function insertPoint(api, point) {
    const center = getCanvasCenter(api);
    const x = center.x + (Number(point.dx) || 0);
    const y = center.y + (Number(point.dy) || 0);
    const marker = api.insertShape?.('circle', {
      x: x - 10, y: y - 10, width: 20, height: 20,
      color: '#5b35f5', fill: 'solid', fillColor: '#5b35f5', strokeWidth: 2,
    });
    if (marker) api.insertTextObject?.(String(point.label || 'A'), { x: x + 14, y: y - 10, color: '#11143d', fontSize: 18 });
  }

  function insertVector(api, vector) {
    const center = getCanvasCenter(api);
    const dx = Math.max(60, Number(vector.dx) || 150);
    const dy = Math.max(20, Number(vector.dy) || 80);
    const x = center.x - dx / 2;
    const y = center.y - dy / 2;
    const arrow = api.insertShape?.('arrow', {
      x, y, width: dx, height: dy, color: '#5b35f5', fill: 'none', fillColor: '#5b35f5', strokeWidth: 3,
    });
    if (arrow) api.insertTextObject?.(String(vector.label || 'v'), { x: x + dx + 12, y: y + dy - 8, color: '#11143d', fontSize: 18 });
  }

  function insertFlowchartStarter(api) {
    const center = getCanvasCenter(api);
    const x = center.x - 90;
    const y = center.y - 190;
    const style = { color: '#5b35f5', fill: 'semi', fillColor: '#eeeaff', strokeWidth: 2 };
    const process = api.insertShape?.('process', { ...style, x, y, width: 180, height: 74 });
    if (process) api.insertTextObject?.('Ввод данных', { x: x + 32, y: y + 26, color: '#11143d', fontSize: 17 });

    const decisionY = y + 150;
    const decision = api.insertShape?.('decision', { ...style, x, y: decisionY, width: 180, height: 108 });
    if (decision) api.insertTextObject?.('Условие?', { x: x + 44, y: decisionY + 43, color: '#11143d', fontSize: 17 });

    const branchX = x + 250;
    const branch = api.insertShape?.('process', { ...style, fillColor: '#effbf6', color: '#178a6e', x: branchX, y: decisionY + 12, width: 180, height: 74 });
    if (branch) api.insertTextObject?.('Обработка', { x: branchX + 40, y: decisionY + 38, color: '#11143d', fontSize: 17 });

    api.insertShape?.('arrow', { ...style, fill: 'none', x: center.x - 2, y: y + 74, width: 4, height: 76 });
    api.insertShape?.('arrow', { ...style, fill: 'none', x: x + 180, y: decisionY + 51, width: 70, height: 2 });
    api.insertTextObject?.('Да', { x: x + 206, y: decisionY + 28, color: '#178a6e', fontSize: 14 });
  }

  function makeButton(item) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'boo-education-item';
    button.disabled = Boolean(API()?.isReadOnly?.());
    button.innerHTML = `<i class="ph-bold ${item.icon}" aria-hidden="true"></i><span>${item.label}</span><i class="ph-bold ph-arrow-up-right boo-education-item-arrow" aria-hidden="true"></i>`;
    button.addEventListener('click', () => chooseItem(item));
    return button;
  }

  function renderPanel(anchor) {
    closePanel();
    const panel = document.createElement('section');
    panel.id = PANEL_ID;
    panel.className = 'boo-education-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Образовательные инструменты');
    panel.innerHTML = `
      <header class="boo-education-header">
        <div><span class="boo-education-eyebrow">BooStudy Canvas</span><h2>Учебные инструменты</h2></div>
        <button type="button" class="boo-education-close" aria-label="Закрыть"><i class="ph-bold ph-x"></i></button>
      </header>
      <nav class="boo-education-tabs" role="tablist" aria-label="Категории инструментов"></nav>
      <div class="boo-education-content" role="tabpanel"></div>
      <footer class="boo-education-footer"><span><i class="ph-bold ph-info"></i> Выберите инструмент, затем продолжайте работу на доске</span></footer>
    `;

    const tabList = panel.querySelector('.boo-education-tabs');
    const content = panel.querySelector('.boo-education-content');
    const renderTab = (tabId) => {
      activeTab = tabId;
      try { window.localStorage.setItem('boo_canvas_education_tab_v1', tabId); }
      catch (_) { /* Tab choice is a convenience; tools remain usable without storage. */ }
      tabList.replaceChildren();
      tabs.forEach((tab) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'boo-education-tab';
        button.setAttribute('role', 'tab');
        button.setAttribute('aria-selected', String(tab.id === tabId));
        button.id = `boo-education-tab-${tab.id}`;
        button.innerHTML = `<i class="ph-bold ${tab.icon}" aria-hidden="true"></i><span>${tab.label}</span>`;
        button.addEventListener('click', () => renderTab(tab.id));
        button.addEventListener('keydown', (event) => {
          if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
          event.preventDefault();
          const currentIndex = tabs.findIndex((entry) => entry.id === tab.id);
          const nextIndex = event.key === 'Home' ? 0
            : event.key === 'End' ? tabs.length - 1
              : (currentIndex + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
          renderTab(tabs[nextIndex].id);
          tabList.querySelector('[aria-selected="true"]')?.focus();
        });
        tabList.appendChild(button);
      });
      content.setAttribute('aria-labelledby', `boo-education-tab-${tabId}`);
      content.replaceChildren();
      collections[tabId].forEach((group) => {
        const section = document.createElement('section');
        section.className = 'boo-education-group';
        const heading = document.createElement('h3');
        heading.textContent = group.title;
        const items = document.createElement('div');
        items.className = 'boo-education-items';
        group.items.forEach((item) => items.appendChild(makeButton(item)));
        section.append(heading, items);
        content.appendChild(section);
      });
    };
    renderTab(tabs.some((tab) => tab.id === activeTab) ? activeTab : 'math');

    panel.querySelector('.boo-education-close').addEventListener('click', () => closePanel({ restoreFocus: true }));
    document.body.appendChild(panel);
    const rect = anchor.getBoundingClientRect();
    const margin = 12;
    const width = Math.min(390, window.innerWidth - margin * 2);
    panel.style.setProperty('--boo-education-width', `${width}px`);
    const preferredLeft = rect.right + margin;
    panel.style.left = `${Math.max(margin, Math.min(preferredLeft, window.innerWidth - width - margin))}px`;
    panel.style.top = `${Math.max(margin, Math.min(rect.top, window.innerHeight - Math.min(panel.offsetHeight, window.innerHeight - margin) - margin))}px`;
    requestAnimationFrame(() => panel.querySelector('[aria-selected="true"]')?.focus());

    outsideHandler = (event) => {
      if (!panel.contains(event.target) && !document.getElementById(ROOT_ID)?.contains(event.target)) closePanel();
    };
    keyHandler = (event) => {
      if (event.key === 'Escape') {
        closePanel({ restoreFocus: true });
      }
    };
    document.addEventListener('pointerdown', outsideHandler, true);
    document.addEventListener('keydown', keyHandler, true);
  }

  function mount() {
    if (!isAvailable()) return;
    const toolbar = document.querySelector('.boo-canvas-toolbar');
    if (!toolbar || document.getElementById(ROOT_ID)) return;
    const host = document.createElement('div');
    host.id = ROOT_ID;
    host.className = 'boo-education-toolbar-entry';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'boo-education-launch';
    button.title = 'Учебные инструменты';
    button.setAttribute('aria-label', 'Открыть учебные инструменты');
    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-expanded', 'false');
    button.innerHTML = '<i class="ph-bold ph-graduation-cap" aria-hidden="true"></i>';
    button.addEventListener('pointerdown', (event) => event.stopPropagation());
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      const panel = document.getElementById(PANEL_ID);
      if (panel) closePanel();
      else renderPanel(button);
      button.setAttribute('aria-expanded', String(!panel));
    });
    host.appendChild(button);
    toolbar.appendChild(host);
  }

  window.addEventListener('boo-canvas:statechange', (event) => {
    if (event.detail?.open) requestAnimationFrame(mount);
    else closePanel();
  });
  window.addEventListener('boo-canvas:tool-change', () => {
    if (!isAvailable()) closePanel();
  });
  window.addEventListener('DOMContentLoaded', mount, { once: true });
  requestAnimationFrame(mount);
})();
