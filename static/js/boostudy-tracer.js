/**
 * BooStudy Code Tracer (Бу Трассировщик)
 * Пошаговая визуализация структур памяти Python (Stack & Heap), связей,
 * мутаций списков/словарей и интерактивных брейкпоинтов.
 */
(function (root, factory) {
  if (typeof define === 'function' && define.amd) {
    define([], factory);
  } else if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.BooTracer = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  let instance = null;

  class BooTracerEngine {
    constructor() {
      if (instance) return instance;
      instance = this;

      this.isOpen = false;
      this.isDetached = false;
      this.frames = [];
      this.currentIndex = 0;
      this.isPlaying = false;
      this.playTimer = null;
      this.playSpeed = 1.0;
      this.breakpoints = new Set();
      this.activeFileName = 'main.py';
      this.lastCode = '';
      this.isLoading = false;
      this.inputs = [];
      this._skipInputModal = false;
      this.currentRunId = null;
      this.syncSeq = 0;
      this.lastFramesBroadcastGeneration = null;
      this.traceGeneration = 0;
      this.preDockCodeLayout = null;
      this.lastError = null;

      this.initDom();
      this.bindGutterBreakpoints();
      this.bindGlobalShortcuts();
    }

    /** Глобальные горячие клавиши отладки (F5, F10, Shift+F10, ←/→/Space/Home/End) */
    bindGlobalShortcuts() {
      window.addEventListener('keydown', (e) => {
        if (!this.isOpen) return;
        if (e.key === 'F10') {
          e.preventDefault();
          if (e.shiftKey) {
            this.stepBackward();
          } else {
            this.stepForward();
          }
        } else if (e.key === 'F5') {
          e.preventDefault();
          this.togglePlay();
        } else {
          const panel = document.getElementById('boo-tracer-main-panel');
          const win = document.getElementById('tracer-window');
          const active = document.activeElement;
          const focusedInTracer = Boolean((panel && panel.contains(active)) || (win && win.contains(active)));
          const isTyping = active && ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName);
          if (!focusedInTracer || isTyping) return;
          if (e.key === 'ArrowRight') { e.preventDefault(); this.stepForward(); }
          else if (e.key === 'ArrowLeft') { e.preventDefault(); this.stepBackward(); }
          else if (e.key === ' ') { e.preventDefault(); this.togglePlay(); }
          else if (e.key === 'Home') { e.preventDefault(); this.jumpToStep(0); }
          else if (e.key === 'End') { e.preventDefault(); this.jumpToStep(Math.max(0, this.frames.length - 1)); }
        }
      });

      window.addEventListener('resize', () => {
        if (this.isOpen && this.frames[this.currentIndex]) {
          requestAnimationFrame(() => this.drawPointers(this.frames[this.currentIndex]));
        }
      });
    }

    /** Инициализация разметки интерфейса трассировщика */
    initDom() {
      // 1. Пристыкованная панель в редакторе кода
      this.dockedPanel = document.getElementById('editor-tracer-panel');
      // 2. Отдельное плавающее окно Lesson OS
      this.floatingWindow = document.getElementById('tracer-window');

      // Always keep tracer strictly closed on initial load (never hijack #code-window)
      if (!this.isOpen) {
        if (this.dockedPanel) {
          this.dockedPanel.classList.add('hidden');
          this.dockedPanel.style.display = 'none';
        }
        if (this.floatingWindow) {
          this.floatingWindow.classList.add('hidden');
          this.floatingWindow.style.display = 'none';
        }
        document.getElementById('code-window')?.classList.remove('is-tracer-docked');
      }

      this.renderTracerShell();
    }

    /** Возвращает целевой контейнер для содержимого трассировщика */
    getContentContainer() {
      if (this.isDetached) {
        return document.getElementById('tracer-window-content') || this.floatingWindow;
      }
      return this.dockedPanel;
    }

    /** Создает разметку оболочки трассировщика */
    renderTracerShell() {
      const container = this.getContentContainer();
      if (!container) return;

      // Очищаем противоположный контейнер для избежания дублирования ID в DOM
      if (this.isDetached) {
        if (this.dockedPanel) this.dockedPanel.innerHTML = '';
      } else {
        const floatContent = document.getElementById('tracer-window-content');
        if (floatContent) floatContent.innerHTML = '';
      }

      container.innerHTML = `
        <div class="boo-tracer-panel ${this.isDetached ? 'is-detached' : ''}" id="boo-tracer-main-panel" tabindex="-1">
          ${!this.isDetached ? `
          <div class="boo-tracer-header">
            <div class="boo-tracer-title">
              <i class="ph-bold ph-git-commit"></i>
              <span>Трассировщик</span>
            </div>
            <div class="boo-tracer-header-actions">
              <button type="button" class="boo-tracer-action-btn" id="boo-tracer-dock-toggle-btn" title="Открепить в отдельное окно OS">
                <i class="ph-bold ph-arrow-square-out"></i>
                <span id="boo-tracer-dock-text">Открепить</span>
              </button>
              <button type="button" class="boo-tracer-action-btn" id="boo-tracer-close-btn" title="Закрыть трассировщик">
                <i class="ph-bold ph-x"></i>
              </button>
            </div>
          </div>
          ` : ''}

          <div class="boo-tracer-controls-bar">
            <div class="boo-tracer-controls-row">
              <div class="boo-tracer-buttons-group">
                <button type="button" class="boo-tracer-ctrl-btn" id="boo-tracer-btn-reset" title="В начало (Home)" aria-label="В начало">
                  <i class="ph-bold ph-skip-back"></i>
                </button>
                <button type="button" class="boo-tracer-ctrl-btn" id="boo-tracer-btn-prev" title="Шаг назад (← / Shift+F10)" aria-label="Шаг назад">
                  <i class="ph-bold ph-caret-left"></i>
                </button>
                <button type="button" class="boo-tracer-ctrl-btn is-play" id="boo-tracer-btn-play" title="Воспроизведение / Пауза (Space / F5)" aria-label="Воспроизведение">
                  <i class="ph-bold ph-play" id="boo-tracer-play-icon"></i>
                </button>
                <button type="button" class="boo-tracer-ctrl-btn" id="boo-tracer-btn-next" title="Шаг вперёд (→ / F10)" aria-label="Шаг вперёд">
                  <i class="ph-bold ph-caret-right"></i>
                </button>
                <button type="button" class="boo-tracer-ctrl-btn" id="boo-tracer-btn-end" title="В конец (End)" aria-label="В конец">
                  <i class="ph-bold ph-skip-forward"></i>
                </button>
                <button type="button" class="boo-tracer-ctrl-btn" id="boo-tracer-btn-reload" title="Перезапустить с актуальным кодом" aria-label="Перезапустить">
                  <i class="ph-bold ph-arrows-clockwise"></i>
                </button>
              </div>

              <div class="boo-tracer-step-badge">
                Шаг <strong id="boo-tracer-cur-step">0</strong> / <span id="boo-tracer-total-step">0</span>
              </div>

              <div class="boo-tracer-speed-group">
                <button type="button" class="boo-tracer-speed-btn" data-speed="0.5">0.5×</button>
                <button type="button" class="boo-tracer-speed-btn active" data-speed="1">1×</button>
                <button type="button" class="boo-tracer-speed-btn" data-speed="2">2×</button>
                <button type="button" class="boo-tracer-speed-btn" data-speed="5">5×</button>
              </div>
            </div>

            <div class="boo-tracer-timeline-row">
              <div class="boo-tracer-timeline-markers" id="boo-tracer-timeline-markers"></div>
              <input type="range" class="boo-tracer-slider" id="boo-tracer-slider" min="0" max="0" value="0" step="1" aria-label="Шкала шагов трассировки">
            </div>
          </div>

          <div class="boo-tracer-body" id="boo-tracer-body">
            <svg class="boo-tracer-svg-layer" id="boo-tracer-svg-layer"></svg>
            <div id="boo-tracer-interactive-input-sec" class="hidden"></div>

            <div class="boo-tracer-section" id="boo-tracer-stack-sec">
              <div class="boo-tracer-section-title" data-toggle-sec="boo-tracer-stack-sec">
                <span class="boo-tracer-sec-left"><i class="ph-bold ph-caret-down boo-tracer-sec-caret"></i> Стек и переменные</span>
                <span class="count" id="boo-tracer-vars-count">0</span>
              </div>
              <div class="boo-tracer-section-body" id="boo-tracer-stack-container">
                <div class="boo-tracer-empty-state">
                  <span>Запустите пошаговый разбор, чтобы увидеть значения переменных на каждой строке</span>
                  <button type="button" class="boo-tracer-run-btn" id="boo-tracer-empty-run-btn"><i class="ph-bold ph-play"></i><span>Запустить трассировку</span></button>
                </div>
              </div>
            </div>

            <div class="boo-tracer-section" id="boo-tracer-heap-sec">
              <div class="boo-tracer-section-title" data-toggle-sec="boo-tracer-heap-sec">
                <span class="boo-tracer-sec-left"><i class="ph-bold ph-caret-down boo-tracer-sec-caret"></i> Объекты в памяти (Heap)</span>
                <span class="count" id="boo-tracer-heap-count">0</span>
              </div>
              <div class="boo-tracer-section-body boo-tracer-heap-grid" id="boo-tracer-heap-container"></div>
            </div>

            <div class="boo-tracer-section" id="boo-tracer-stdout-sec">
              <div class="boo-tracer-section-title" data-toggle-sec="boo-tracer-stdout-sec">
                <span class="boo-tracer-sec-left"><i class="ph-bold ph-caret-down boo-tracer-sec-caret"></i> Вывод консоли (stdout)</span>
              </div>
              <div class="boo-tracer-section-body">
                <div class="boo-tracer-stdout-card" id="boo-tracer-stdout-box">
                  <span class="boo-tracer-stdout-empty">Вывод программы пуст</span>
                </div>
              </div>
            </div>
          </div>

          <div class="boo-tracer-footer">
            <span><kbd class="boo-tracer-kbd">←</kbd><kbd class="boo-tracer-kbd">→</kbd> шаг</span>
            <span><kbd class="boo-tracer-kbd">Space</kbd> пуск/пауза</span>
            <span><kbd class="boo-tracer-kbd">Home</kbd><kbd class="boo-tracer-kbd">End</kbd> границы</span>
          </div>
        </div>
      `;

      this.bindControls();
    }

    /** Привязка обработчиков кнопок и контролов */
    bindControls() {
      const panel = document.getElementById('boo-tracer-main-panel');
      if (!panel) return;

      panel.querySelector('#boo-tracer-close-btn')?.addEventListener('click', () => this.close());
      panel.querySelector('#boo-tracer-dock-toggle-btn')?.addEventListener('click', () => this.toggleDockMode());

      panel.querySelector('#boo-tracer-btn-prev')?.addEventListener('click', () => this.stepBackward());
      panel.querySelector('#boo-tracer-btn-next')?.addEventListener('click', () => this.stepForward());
      panel.querySelector('#boo-tracer-btn-play')?.addEventListener('click', () => this.togglePlay());
      panel.querySelector('#boo-tracer-btn-end')?.addEventListener('click', () => this.jumpToStep(Math.max(0, (this.frames?.length || 1) - 1)));
      panel.querySelector('#boo-tracer-btn-bp')?.addEventListener('click', () => this.runToBreakpoint());
      panel.querySelector('#boo-tracer-btn-reset')?.addEventListener('click', () => this.jumpToStep(0));
      panel.querySelector('#boo-tracer-btn-reload')?.addEventListener('click', () => this.restartTrace());
      panel.querySelector('#boo-tracer-empty-run-btn')?.addEventListener('click', () => this.restartTrace());
      panel.querySelectorAll('[data-toggle-sec]').forEach((hdr) => {
        hdr.addEventListener('click', () => {
          const sec = document.getElementById(hdr.dataset.toggleSec);
          if (sec) sec.classList.toggle('is-collapsed');
        });
      });

      const slider = panel.querySelector('#boo-tracer-slider');
      let sliderDebounceTimer = null;
      slider?.addEventListener('input', (e) => {
        this.pause();
        const stepVal = parseInt(e.target.value, 10);
        this.jumpToStep(stepVal, true);
        clearTimeout(sliderDebounceTimer);
        sliderDebounceTimer = setTimeout(() => {
          this.broadcastSync();
        }, 40);
      });
      slider?.addEventListener('change', () => {
        clearTimeout(sliderDebounceTimer);
        this.broadcastSync();
      });

      panel.querySelectorAll('.boo-tracer-speed-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          panel.querySelectorAll('.boo-tracer-speed-btn').forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          this.playSpeed = parseFloat(btn.dataset.speed || '1.0');
          if (this.isPlaying) {
            this.pause();
            this.play();
          } else {
            this.broadcastSync();
          }
        });
      });

      // Скролл тела трассировщика мгновенно пересчитывает стрелки
      const body = panel.querySelector('#boo-tracer-body');
      body?.addEventListener('scroll', () => {
        if (this.frames[this.currentIndex]) {
          this.drawPointers(this.frames[this.currentIndex]);
        }
      }, { passive: true });
    }

    /** Привязка кликов по номерам строк в желобе редактора для брейкпоинтов */
    bindGutterBreakpoints() {
      const gutter = document.getElementById('line-numbers-gutter');
      if (!gutter) return;

      gutter.addEventListener('click', (e) => {
        const lineEl = e.target.closest('.gutter-line, [data-line], div');
        if (!lineEl) return;
        const lineAttr = lineEl.getAttribute('data-line');
        const lineNum = lineAttr ? parseInt(lineAttr, 10) : parseInt(lineEl.textContent.trim(), 10);
        if (isNaN(lineNum) || lineNum <= 0) return;

        this.toggleBreakpoint(lineNum);
      });

      // Перехватываем window.updateLineNumbers, чтобы сохранять брейкпоинты при обновлении кода
      const origUpdate = window.updateLineNumbers;
      if (typeof origUpdate === 'function' && !origUpdate.__tracerHooked) {
        window.updateLineNumbers = (...args) => {
          origUpdate.apply(window, args);
          this.updateGutterBreakpoints();
        };
        window.updateLineNumbers.__tracerHooked = true;
      }
    }

    /** Переключает брейкпоинт на строке */
    toggleBreakpoint(lineNum) {
      if (this.breakpoints.has(lineNum)) {
        this.breakpoints.delete(lineNum);
      } else {
        this.breakpoints.add(lineNum);
      }
      this.updateGutterBreakpoints();
      this.broadcastSync();
    }

    /** Обновляет визуальное отображение брейкпоинтов в желобе */
    updateGutterBreakpoints() {
      const gutter = document.getElementById('line-numbers-gutter');
      if (!gutter) return;

      gutter.querySelectorAll('.gutter-line, [data-line]').forEach((el) => {
        const lineAttr = el.getAttribute('data-line');
        const num = lineAttr ? parseInt(lineAttr, 10) : parseInt(el.textContent.trim(), 10);
        if (this.breakpoints.has(num)) {
          el.classList.add('line-gutter-breakpoint');
        } else {
          el.classList.remove('line-gutter-breakpoint');
        }
      });
    }

    /** Переключает видимость панели трассировщика или выводит на передний план */
    toggle(code, fileName) {
      const win = document.getElementById('tracer-window');
      const isWindowHidden = !win || win.classList.contains('hidden') || win.dataset.isMinimized === 'true' || win.style.display === 'none' || win.style.opacity === '0';
      if (this.isOpen && !isWindowHidden) {
        if (window.windowManager && win) {
          window.windowManager.bringToFront(win);
        }
      } else {
        if (typeof window.openWindow === 'function') {
          window.openWindow('tracer-window');
        } else {
          this.open(code, fileName);
        }
      }
    }

    /** Полный перезапуск трассировщика по актуальному коду с очисткой сохранённых stdin значений */
    async restartTrace(skipSync = false) {
      this.pause();
      this.inputs = [];
      this.frames = [];
      this.lastError = null;
      this.currentIndex = 0;
      this.pendingStep = null;
      this.isWaitingInput = false;
      this.currentInputPrompt = '';
      if (!skipSync) {
        this.currentRunId = 'run_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
      }
      this.activeFileName = window.activeFileName || this.activeFileName || 'main.py';
      this.lastCode = (window.BooCodeEditor?.isActive?.() ? window.BooCodeEditor.getValue() : '') || document.getElementById('code-editor-textarea')?.value || window.virtualFS?.[this.activeFileName] || '';

      const inputSec = document.getElementById('boo-tracer-interactive-input-sec');
      if (inputSec) {
        inputSec.classList.add('hidden');
        inputSec.innerHTML = '';
      }
      document.getElementById('boo-tracer-heap-container')?.replaceChildren();
      document.getElementById('boo-tracer-svg-layer')?.replaceChildren();
      const heapCount = document.getElementById('boo-tracer-heap-count');
      if (heapCount) heapCount.textContent = '0';
      const varsCount = document.getElementById('boo-tracer-vars-count');
      if (varsCount) varsCount.textContent = '0';
      this.clearActiveLineHighlight();
      this.updateSliderBounds();
      this.renderStdout('');

      if (!skipSync && window.boostudyLessonControl?.sendUi) {
        window.boostudyLessonControl.sendUi({
          kind: 'tracer_restart',
          run_id: this.currentRunId,
          code: this.lastCode,
          file_name: this.activeFileName,
          inputs: [],
          step: 0,
        });
      }

      await this.runTrace(this.lastCode, this.activeFileName, []);
      if (!this.isWaitingInput) {
        this.currentIndex = 0;
      }
      this.updateSliderBounds();
      this.renderCurrentStep();
      if (!skipSync) {
        this.broadcastSync();
      }
    }

    /**
     * Активирует оболочку трассировщика при открытии окна Window Manager.
     * Не сбрасывает текущие frames / inputs / step, если код не изменился.
     */
    async ensureActive(options = {}) {
      this.isOpen = true;
      this.isDetached = true;
      const remote = Boolean(options.remote);

      const currentFileName = window.activeFileName || this.activeFileName || 'main.py';
      const currentCode = (window.BooCodeEditor?.isActive?.() ? window.BooCodeEditor.getValue() : '') || document.getElementById('code-editor-textarea')?.value || window.virtualFS?.[currentFileName] || '';
      const codeChanged = Boolean(currentCode && this.lastCode && currentCode !== this.lastCode);

      this.activeFileName = currentFileName;

      const content = document.getElementById('tracer-window-content');
      if (!content || !content.children.length) {
        this.renderTracerShell();
      }

      const toggleBtn = document.getElementById('editor-tracer-toggle-btn');
      if (toggleBtn) {
        toggleBtn.classList.add('is-active', 'ring-2', 'ring-indigo-400');
      }

      const dockIcon = document.getElementById('dock-icon-tracer-window');
      dockIcon?.classList.add('is-active');

      // Ученик получает авторитетные кадры преподавателя для уже запущенной трассы.
      // Изменение текста редактора после запуска не должно скрывать эти кадры при replay окна.
      const currentPageId = window.BooCanvasOverlay?.getActivePageId?.() || window.lessonState?.currentPageId || 'page_1';
      const remoteStudentFrames = remote && window.trainerOsConfig?.room_role === 'student'
        && (!this.activePageId || this.activePageId === currentPageId);
      if (this.frames && this.frames.length > 0 && (!codeChanged || remoteStudentFrames)) {
        if (this.pendingStep !== null && this.pendingStep !== undefined) {
          this.currentIndex = Math.max(0, Math.min(this.pendingStep, this.frames.length - 1));
          this.pendingStep = null;
        }
        this.updateSliderBounds();
        this.renderCurrentStep();
        this.updateStdinIndicator();
        if (!remote) {
          this.broadcastSync();
        }
        return;
      }

      if (remote && window.trainerOsConfig?.room_role === 'student') {
        const stack = document.getElementById('boo-tracer-stack-container');
        if (stack) stack.textContent = 'Ожидаем трассу преподавателя…';
        return;
      }

      // Если кадров нет или код изменился — инициируем сбор трассировки
      this.lastCode = currentCode;
      this.pendingStep = null;
      this.inputs = [];
      this.currentIndex = 0;
      this.isWaitingInput = false;
      this.renderInteractiveInputPrompt(null);
      await this.runTrace(this.lastCode, this.activeFileName, []);

      if (!remote) {
        this.broadcastSync();
      }
    }

    /**
     * Вызывается Window Manager при скрытии / сворачивании окна в Dock.
     * Приостанавливает воспроизведение, снимает подсветку строк,
     * устанавливает isOpen = false, но СОХРАНЯЕТ кадры, ввод и текущий шаг.
     */
    onWindowMinimized() {
      this.pause();
      this.isOpen = false;
      if (this.dockedPanel) {
        this.dockedPanel.classList.add('hidden');
        this.dockedPanel.style.display = 'none';
      }

      // Immediately collapse right dock slot & restore editor canvas to 100% width
      const codeWindow = document.getElementById('code-window');
      if (codeWindow) {
        codeWindow.classList.remove('is-tracer-docked');
        if (this.preDockCodeLayout) {
          Object.assign(codeWindow.style, this.preDockCodeLayout);
          this.preDockCodeLayout = null;
        }
      }
      const editorContainer = document.getElementById('editor-canvas-container');
      if (editorContainer) {
        editorContainer.style.width = '';
        editorContainer.style.maxWidth = '';
        editorContainer.style.marginRight = '';
        editorContainer.style.paddingRight = '';
        editorContainer.style.flex = '1 1 auto';
      }
      requestAnimationFrame(() => {
        try { window.BooCodeEditor?.requestMeasure?.(); } catch (_) {}
      });

      const toggleBtn = document.getElementById('editor-tracer-toggle-btn');
      if (toggleBtn) {
        toggleBtn.classList.remove('is-active', 'ring-2', 'ring-cyan-400');
      }

      const dockIcon = document.getElementById('dock-icon-tracer-window');
      dockIcon?.classList.remove('is-active');

      this.clearActiveLineHighlight();
    }

    /** Открывает трассировщик (делегирует в openWindow или фоллбек) */
    async open(code, fileName, skipSync = false) {
      if (typeof window.openWindow === 'function') {
        const win = document.getElementById('tracer-window');
        const isHidden = !win || win.classList.contains('hidden') || win.dataset.isMinimized === 'true' || win.style.display === 'none' || win.style.opacity === '0';
        if (isHidden) {
          window.openWindow('tracer-window', { remote: Boolean(skipSync) });
          return;
        }
      }

      this.isOpen = true;
      this.isDetached = true;
      this.activeFileName = fileName || window.activeFileName || this.activeFileName || 'main.py';
      const incomingCode = typeof code === 'string' && code ? code : (document.getElementById('code-editor-textarea')?.value || window.virtualFS?.[this.activeFileName] || '');
      const isTeacher = Boolean(window.trainerOsConfig?.is_studio_teacher || window.lessonState?.role === 'teacher');
      const canEdit = window.boostudyLessonControl?.canEditCode ? window.boostudyLessonControl.canEditCode() : isTeacher;

      const hasValidFrames = Boolean(this.frames && this.frames.length > 0 && this.lastCode === incomingCode);
      if (!hasValidFrames) {
        this.lastCode = incomingCode;
        this.inputs = [];
        this.pendingStep = null;
        this.currentIndex = 0;
        this.isWaitingInput = false;
      }
      this.renderInteractiveInputPrompt(null);

      this.renderTracerShell();

      const win = document.getElementById('tracer-window') || this.floatingWindow;
      if (win) {
        win.classList.remove('hidden', 'pointer-events-none', 'window-minimized');
        win.dataset.isMinimized = 'false';
        win.style.display = 'flex';
        win.style.opacity = '1';
        win.style.pointerEvents = 'auto';
        if (window.windowManager) {
          window.windowManager.registerWindow('tracer-window');
          window.windowManager.bringToFront(win, { remote: Boolean(skipSync) });
          window.windowManager.ensureRoomWindowAccessible(win);
        }
      }

      const dockIcon = document.getElementById('dock-icon-tracer-window');
      dockIcon?.classList.add('is-active');

      const toggleBtn = document.getElementById('editor-tracer-toggle-btn');
      if (toggleBtn) {
        toggleBtn.classList.add('is-active', 'ring-2', 'ring-indigo-400');
      }

      if (!hasValidFrames && skipSync && !isTeacher) {
        const stack = document.getElementById('boo-tracer-stack-container');
        if (stack) stack.textContent = 'Ожидаем трассу преподавателя…';
      } else if (!hasValidFrames) {
        await this.runTrace(this.lastCode, this.activeFileName, []);
      } else {
        this.updateSliderBounds();
        this.renderCurrentStep();
      }
      if (!skipSync && (isTeacher || canEdit)) {
        this.broadcastSync();
      }
    }

    /** Закрывает трассировщик (делегирует в minimizeToDock) */
    close(skipSync = false) {
      if (typeof window.minimizeToDock === 'function') {
        const win = document.getElementById('tracer-window');
        const isHidden = !win || win.classList.contains('hidden') || win.dataset.isMinimized === 'true' || win.style.display === 'none';
        if (!isHidden) {
          window.minimizeToDock('tracer-window', { remote: Boolean(skipSync) });
          return;
        }
      }

      this.onWindowMinimized();

      const win = document.getElementById('tracer-window') || this.floatingWindow;
      if (win) {
        win.classList.add('hidden', 'window-minimized');
        win.dataset.isMinimized = 'true';
        win.style.display = 'none';
        win.style.opacity = '0';
        win.style.pointerEvents = 'none';
      }
    }

    /** Переключает между пристыкованной панелью и плавающим окном OS */
    toggleDockMode(skipSync = false) {
      this.isDetached = !this.isDetached;
      const codeWindow = document.getElementById('code-window');
      if (window.trainerOsConfig?.room_mode && codeWindow) {
        if (!this.isDetached) {
          if (!this.preDockCodeLayout) {
            this.preDockCodeLayout = {
              width: codeWindow.style.width,
              height: codeWindow.style.height,
              left: codeWindow.style.left,
              top: codeWindow.style.top,
            };
          }
          const parentRect = codeWindow.offsetParent?.getBoundingClientRect() || { left: 0, top: 0 };
          const width = Math.min(1000, window.innerWidth - 24);
          const height = Math.min(640, window.innerHeight - 120);
          codeWindow.style.width = `${width}px`;
          codeWindow.style.height = `${height}px`;
          codeWindow.style.left = `${Math.max(12, (window.innerWidth - width) / 2) - parentRect.left}px`;
          codeWindow.style.top = `${Math.max(68, (window.innerHeight - height) / 2) - parentRect.top}px`;
          if (this.isOpen) {
            codeWindow.classList.add('is-tracer-docked');
          } else {
            codeWindow.classList.remove('is-tracer-docked');
          }
        } else if (this.preDockCodeLayout) {
          Object.assign(codeWindow.style, this.preDockCodeLayout);
          codeWindow.classList.remove('is-tracer-docked');
          this.preDockCodeLayout = null;
        }
      }
      if (this.isDetached) {
        this.dockedPanel?.classList.add('hidden');
        if (this.dockedPanel) this.dockedPanel.style.display = 'none';
        codeWindow?.classList.remove('is-tracer-docked');
        if (this.isOpen) {
          this.renderTracerShell();
          if (typeof window.openWindow === 'function') {
            window.openWindow('tracer-window');
          } else {
            this.floatingWindow?.classList.remove('hidden');
            if (this.floatingWindow) this.floatingWindow.style.display = 'flex';
          }
          if (window.windowManager && this.floatingWindow) {
            window.windowManager.registerWindow('tracer-window');
            window.windowManager.bringToFront(this.floatingWindow);
          }
        }
      } else {
        // Protect narrow laptop code windows from collapsing editor to 0px
        const cwWidth = codeWindow ? codeWindow.getBoundingClientRect().width : 0;
        if (this.isOpen && cwWidth > 0 && cwWidth < 740) {
          this.isDetached = true;
          this.dockedPanel?.classList.add('hidden');
          if (this.dockedPanel) this.dockedPanel.style.display = 'none';
          codeWindow?.classList.remove('is-tracer-docked');
          this.renderTracerShell();
          if (typeof window.openWindow === 'function') window.openWindow('tracer-window');
          return;
        }
        if (typeof window.closeWindow === 'function') {
          window.closeWindow('tracer-window');
        } else {
          this.floatingWindow?.classList.add('hidden');
        }
        if (this.isOpen) {
          this.renderTracerShell();
          if (this.dockedPanel) {
            this.dockedPanel.classList.remove('hidden');
            this.dockedPanel.style.display = 'flex';
          }
          codeWindow?.classList.add('is-tracer-docked');
        } else {
          this.dockedPanel?.classList.add('hidden');
          if (this.dockedPanel) this.dockedPanel.style.display = 'none';
          codeWindow?.classList.remove('is-tracer-docked');
        }
      }
      this.updateSliderBounds();
      this.renderCurrentStep();
      if (!skipSync) {
        this.broadcastSync();
      }
    }

    /** Запрашивает серверную трассировку кода */
    async runTrace(code, fileName, inputs = null) {
      if (this.isLoading) return;
      this.lastError = null;

      let effectiveCode = typeof code === 'string' ? code : '';
      if (!effectiveCode.trim()) {
        const editorEl = document.getElementById('code-editor-textarea');
        if (editorEl && typeof editorEl.value === 'string') {
          effectiveCode = editorEl.value;
        }
      }
      if (!effectiveCode.trim()) {
        this.frames = [];
        this.currentIndex = 0;
        this.isWaitingInput = false;
        this.lastCode = '';
        this.updateSliderBounds();
        this.renderError('Введите код для трассировки');
        return;
      }
      code = effectiveCode;
      this.lastCode = effectiveCode;

      if (!this.currentRunId || !inputs || !inputs.length) {
        this.currentRunId = 'run_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
      }

      if (Array.isArray(inputs)) {
        this.inputs = inputs;
      } else {
        this.inputs = [];
      }

      this.isLoading = true;
      const traceGeneration = ++this.traceGeneration;
      this.pause();

      const bodyEl = document.getElementById('boo-tracer-body');
      if (bodyEl) {
        const stackCont = document.getElementById('boo-tracer-stack-container');
        if (stackCont) {
          stackCont.innerHTML = `
            <div class="flex items-center gap-2 p-3 text-cyan-400 font-mono text-xs">
              <span class="w-2 h-2 rounded-full bg-cyan-400 animate-ping"></span>
              Анализ выполнения Python 3.12...
            </div>
          `;
        }
      }

      try {
        const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
        const res = await fetch('/api/v2/code/trace', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            ...(csrfToken ? { 'X-CSRFToken': csrfToken } : {}),
          },
          body: JSON.stringify({
            code,
            file_name: fileName || 'main.py',
            inputs: this.inputs || [],
            pause_on_input: true,
            max_steps: 1000
          }),
        });

        if (traceGeneration !== this.traceGeneration) return;

        if (!res.ok) {
          const errPayload = await res.json().catch(() => ({}));
          if (res.status === 404) {
            this.renderError('Маршрут /api/v2/code/trace не найден (требуется деплой бэкенда на прод-сервер)');
          } else if (errPayload && errPayload.error) {
            this.renderError(errPayload.error);
          } else {
            this.renderError(`Ошибка сервера трассировки (HTTP ${res.status})`);
          }
          return;
        }

        const data = await res.json();
        if (traceGeneration !== this.traceGeneration) return;
        if (data.success && Array.isArray(data.frames) && data.frames.length > 0) {
          this.lastError = null;
          this.frames = data.frames;
          this.isWaitingInput = Boolean(data.waiting_input);
          this.currentInputPrompt = data.input_prompt || '';
          this.currentInputLine = data.input_line || (this.frames[this.frames.length - 1]?.line || 1);

          if (this.pendingStep !== null && this.pendingStep !== undefined) {
            this.currentIndex = Math.max(0, Math.min(this.pendingStep, this.frames.length - 1));
            this.pendingStep = null;
          } else if (this.isWaitingInput) {
            this.currentIndex = this.frames.length - 1;
          } else {
            this.currentIndex = 0;
          }
          this.updateSliderBounds();
          this.renderCurrentStep();
          this.updateStdinIndicator();
        } else {
          this.renderError(data.error || 'Не удалось выполнить трассировку кода');
        }
      } catch (err) {
        if (traceGeneration === this.traceGeneration) this.renderError(`Сетевая ошибка: ${err.message}`);
      } finally {
        if (traceGeneration === this.traceGeneration) this.isLoading = false;
      }
    }

    /** Отображает интерактивную карточку ожидания ввода input() */
    renderInteractiveInputPrompt(frame) {
      const container = document.getElementById('boo-tracer-interactive-input-sec');
      if (!container) return;

      if (!this.isWaitingInput || this.currentIndex < this.frames.length - 1) {
        container.classList.add('hidden');
        container.innerHTML = '';
        return;
      }

      container.classList.remove('hidden');
      const promptText = this.currentInputPrompt ? String(this.currentInputPrompt) : '';
      const promptHtml = promptText
        ? `<div class="text-slate-800 font-mono text-xs bg-slate-100/90 px-3 py-1.5 rounded-xl border border-slate-200">Подсказка: <strong>${escapeHtml(promptText)}</strong></div>`
        : '';
      const lineNum = this.currentInputLine || frame?.line || this.frames[this.frames.length - 1]?.line || 1;

      container.innerHTML = `
        <div id="boo-tracer-step-input-card" class="m-3 p-4 bg-[#F8FAFC] border-2 border-slate-300 shadow-[0_8px_20px_rgba(15,23,42,0.14),0_4px_0_#CBD5E1] rounded-[1.25rem] flex flex-col gap-3 z-20">
          <div class="flex items-center justify-between pb-2 border-b border-slate-200">
            <div class="flex items-center gap-2">
              <div class="w-7 h-7 rounded-lg bg-indigo-100 border border-indigo-300 text-indigo-700 flex items-center justify-center font-bold text-xs shadow-xs">
                <i class="ph-bold ph-terminal-window"></i>
              </div>
              <div>
                <h5 class="font-extrabold text-slate-900 text-xs">Программа ожидает ввод для input()</h5>
                <span class="text-[11px] text-indigo-700 font-mono font-bold">Строка ${lineNum}</span>
              </div>
            </div>
            <span class="px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-800 border border-amber-300 text-[10px] font-black uppercase tracking-wider animate-pulse">Ожидание</span>
          </div>
          ${promptHtml}
          ${window.trainerOsConfig?.room_role === 'student' && window.trainerOsConfig?.room_mode ? `
          <div class="rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-semibold text-indigo-800">
            Значение вводит преподаватель. Трассировка продолжится после его ответа.
          </div>` : `<div class="flex items-center gap-2 pt-1">
            <input type="text" id="boo-tracer-step-input-val"
              class="flex-1 px-3.5 py-2 text-xs font-mono font-bold text-slate-900 bg-white border-2 border-slate-300 rounded-xl focus:border-indigo-600 focus:ring-2 focus:ring-indigo-100 outline-none transition-all"
              placeholder="Введите значение (например, 42)..." autofocus autocomplete="off">
            <button type="button" id="boo-tracer-step-input-btn"
              class="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white font-black text-xs rounded-xl border border-indigo-700 border-b-[4px] shadow-[0_4px_10px_rgba(79,70,229,0.25)] active:border-b-[1px] active:translate-y-[2px] transition-all flex items-center gap-1.5 cursor-pointer">
              <span>Ввести</span> <i class="ph-bold ph-arrow-right"></i>
            </button>
          </div>`}
        </div>
      `;

      const inputVal = container.querySelector('#boo-tracer-step-input-val');
      const submitBtn = container.querySelector('#boo-tracer-step-input-btn');

      if (inputVal) {
        setTimeout(() => inputVal.focus(), 60);
        inputVal.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            this.submitStepInput();
          }
        });
      }

      submitBtn?.addEventListener('click', () => this.submitStepInput());
    }

    /** Отправка пошагового значения для input() */
    submitStepInput() {
      const inputEl = document.getElementById('boo-tracer-step-input-val');
      if (!inputEl) return;
      const val = inputEl.value;
      if (!Array.isArray(this.inputs)) this.inputs = [];
      this.inputs.push(val);
      this.isWaitingInput = false;

      const stepAfter = this.frames.length;
      this.pendingStep = stepAfter;

      if (window.boostudyLessonControl?.sendUi) {
        window.boostudyLessonControl.sendUi({
          kind: 'tracer_input_submit',
          run_id: this.currentRunId,
          input_val: val,
          inputs: this.inputs,
          pending_step: stepAfter,
        });
      }

      this.runTrace(this.lastCode, this.activeFileName, this.inputs).then(() => this.broadcastSync());
    }

    /** Обновляет точку-индикатор наличия входных данных в кнопке Stdin */
    updateStdinIndicator() {
      const ind = document.getElementById('boo-tracer-stdin-indicator');
      if (ind) {
        ind.classList.toggle('hidden', !(this.inputs && this.inputs.length));
      }
    }

    /** Обновляет границы ползунка таймлайна */
    updateSliderBounds() {
      const slider = document.getElementById('boo-tracer-slider');
      const curBadge = document.getElementById('boo-tracer-cur-step');
      const totalBadge = document.getElementById('boo-tracer-total-step');
      const max = Math.max(0, (this.frames?.length || 1) - 1);
      const safeIndex = Math.max(0, Math.min(this.currentIndex, max));

      if (slider) {
        slider.max = max;
        slider.value = safeIndex;
      }
      if (curBadge) {
        curBadge.textContent = safeIndex;
      }
      if (totalBadge) {
        totalBadge.textContent = max;
      }
      const winBadge = document.getElementById('boo-tracer-win-step-badge');
      if (winBadge) {
        winBadge.textContent = `Шаг ${safeIndex} / ${max}`;
      }
      // Render timeline markers for print outputs and exceptions
      const markerWrap = document.getElementById('boo-tracer-timeline-markers');
      if (markerWrap) {
        if (this.frames && this.frames.length > 1) {
          const total = this.frames.length - 1;
          const parts = [];
          let prevStdout = '';
          this.frames.forEach((fr, idx) => {
            const pct = (idx / total) * 100;
            const out = String(fr.stdout || '');
            if (out && out !== prevStdout) {
              parts.push(`<span class="boo-tracer-tl-marker is-print" style="left:${pct}%" title="Шаг ${idx}: вывод print"></span>`);
            }
            prevStdout = out;
            if (fr.event === 'exception' || fr.exception || fr.error) {
              parts.push(`<span class="boo-tracer-tl-marker is-error" style="left:${pct}%" title="Шаг ${idx}: ошибка"></span>`);
            }
          });
          markerWrap.innerHTML = parts.join('');
        } else {
          markerWrap.innerHTML = '';
        }
      }
    }

    /** Шаг вперёд */
    stepForward() {
      if (this.currentIndex < this.frames.length - 1) {
        this.jumpToStep(this.currentIndex + 1);
        return true;
      }
      this.pause();
      return false;
    }

    /** Шаг назад */
    stepBackward() {
      if (this.currentIndex > 0) {
        this.jumpToStep(this.currentIndex - 1);
        return true;
      }
      return false;
    }

    /** Переход к конкретному шагу */
    jumpToStep(idx, skipSync = false) {
      if (!this.frames || !this.frames.length) {
        this.currentIndex = 0;
        const curBadge = document.getElementById('boo-tracer-cur-step');
        if (curBadge) curBadge.textContent = '0';
        return;
      }
      if (idx < 0) idx = 0;
      if (idx >= this.frames.length) idx = this.frames.length - 1;
      this.currentIndex = Math.max(0, idx);

      const slider = document.getElementById('boo-tracer-slider');
      const curBadge = document.getElementById('boo-tracer-cur-step');
      if (slider) slider.value = this.currentIndex;
      if (curBadge) curBadge.textContent = this.currentIndex;

      this.renderCurrentStep();
      if (!skipSync) {
        this.broadcastSync();
      }
    }

    /** Воспроизведение / Пауза */
    togglePlay() {
      if (this.isPlaying) {
        this.pause();
      } else {
        this.play();
      }
    }

    play(skipSync = false) {
      if (this.isPlaying) return;
      this.isPlaying = true;
      this.updatePlayBtnUi(true);

      if (!skipSync) {
        this.broadcastSync();
      }

      const delay = Math.round(1000 / this.playSpeed);
      this.playTimer = setInterval(() => {
        const canContinue = this.stepForward();
        if (!canContinue) {
          this.pause();
          return;
        }

        const currentFrame = this.frames[this.currentIndex];
        if (currentFrame && this.breakpoints.has(currentFrame.line)) {
          this.pause();
        }
      }, delay);
    }

    pause(skipSync = false) {
      if (!this.isPlaying) return;
      this.isPlaying = false;
      if (this.playTimer) {
        clearInterval(this.playTimer);
        this.playTimer = null;
      }
      this.updatePlayBtnUi(false);

      if (!skipSync) {
        this.broadcastSync();
      }
    }

    /** Продолжить выполнение до ближайшего брейкпоинта */
    runToBreakpoint() {
      this.pause();
      let nextIdx = this.currentIndex + 1;
      while (nextIdx < this.frames.length) {
        const f = this.frames[nextIdx];
        if (this.breakpoints.has(f.line)) {
          this.jumpToStep(nextIdx);
          return;
        }
        nextIdx++;
      }
      // Если точек останова не встретилось, идём до конца
      this.jumpToStep(this.frames.length - 1);
    }

    updatePlayBtnUi(playing) {
      const playIcon = document.getElementById('boo-tracer-play-icon');
      const playBtn = document.getElementById('boo-tracer-btn-play');
      if (playIcon) {
        playIcon.className = playing ? 'ph-bold ph-pause' : 'ph-bold ph-play';
      }
      if (playBtn) {
        playBtn.classList.toggle('is-active-play', playing);
      }
    }

    /** Отрисовывает состояние памяти текущего шага */
    renderCurrentStep() {
      if (!this.frames.length || this.currentIndex >= this.frames.length) return;
      const curBadge = document.getElementById('boo-tracer-cur-step');
      if (curBadge) curBadge.textContent = this.currentIndex;
      const winBadge = document.getElementById('boo-tracer-win-step-badge');
      if (winBadge) winBadge.textContent = `Шаг ${this.currentIndex} / ${Math.max(0, (this.frames?.length || 1) - 1)}`;
      const slider = document.getElementById('boo-tracer-slider');
      if (slider) slider.value = this.currentIndex;

      const frame = this.frames[this.currentIndex];

      // 0. Интерактивная карточка ожидания ввода input()
      this.renderInteractiveInputPrompt(frame);

      // 1. Подсветка строки в коде
      this.highlightExecutingLine(frame.line);

      // 2. Рендер стека и локальных переменных
      this.renderStackFrame(frame);

      // 3. Рендер объектов кучи (Heap)
      this.renderHeapObjects(frame);

      // 4. Рендер вывода print
      this.renderStdout(frame.stdout);

      // 5. Отрисовка динамических стрелок-указателей
      requestAnimationFrame(() => this.drawPointers(frame));
    }

    /** Подсветка текущей выполняемой строки в редакторе кода */
    highlightExecutingLine(lineNum) {
      this.clearActiveLineHighlight();
      if (!lineNum || lineNum < 1) return;
      const currentPid = window.BooCanvasOverlay?.getActivePageId?.() || window.lessonState?.currentPageId || 'page_1';
      if (this.activePageId && this.activePageId !== currentPid) return;
      this.activeLine = lineNum;

      if (window.BooCodeEditor?.isActive?.()) {
        window.BooCodeEditor.setTraceLine(lineNum);
        return;
      }

      // 1. Позиционируем плавающий оверлей активной строки
      const overlay = document.getElementById('code-tracer-active-line-overlay');
      const textarea = document.getElementById('code-editor-textarea');
      if (overlay && textarea) {
        overlay.classList.remove('hidden');
        this.repositionActiveLineOverlay();

        // Скроллим редактор, если строка не помещается в экран
        const lineTop = 24 + (lineNum - 1) * 22;
        const visibleTop = textarea.scrollTop;
        const visibleBottom = textarea.scrollTop + textarea.clientHeight;
        if (lineTop < visibleTop + 24 || lineTop > visibleBottom - 48) {
          textarea.scrollTop = Math.max(0, lineTop - Math.floor(textarea.clientHeight / 2));
          if (typeof window.syncCodeEditorScroll === 'function') {
            window.syncCodeEditorScroll();
          }
        }
      }

      // 2. Подсвечиваем строку в желобе номеров строк
      const gutter = document.getElementById('line-numbers-gutter');
      if (gutter) {
        const lineEl = gutter.querySelector(`.gutter-line[data-line="${lineNum}"]`) ||
                       Array.from(gutter.querySelectorAll('.gutter-line, div')).find((el) => {
                         const n = el.getAttribute('data-line') || el.textContent.trim();
                         return n === String(lineNum);
                       });
        if (lineEl) {
          lineEl.classList.add('line-gutter-active-tracer');
        }
      }
    }

    /** Пересчет Y-координаты оверлея при скролле редактора */
    repositionActiveLineOverlay() {
      if (!this.activeLine) return;
      const overlay = document.getElementById('code-tracer-active-line-overlay');
      const textarea = document.getElementById('code-editor-textarea');
      if (overlay && textarea) {
        const y = 24 + (this.activeLine - 1) * 22 - textarea.scrollTop;
        overlay.style.top = `${y}px`;
      }
    }

    clearActiveLineHighlight() {
      this.activeLine = null;
      if (window.BooCodeEditor?.isActive?.()) {
        window.BooCodeEditor.clearTraceLine();
      }
      const overlay = document.getElementById('code-tracer-active-line-overlay');
      if (overlay) overlay.classList.add('hidden');

      document.querySelectorAll('.line-gutter-active-tracer').forEach((el) => {
        el.classList.remove('line-gutter-active-tracer');
      });
      document.querySelectorAll('.code-editor-line-active-tracer').forEach((el) => {
        el.classList.remove('code-editor-line-active-tracer');
      });
    }

    _escHtml(v) {
      return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => (
        { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
      ));
    }

    _formatVal(valInfo) {
      if (!valInfo) return '';
      if (valInfo.is_ref) return `-> ${valInfo.preview || '#' + String(valInfo.target_id || '').slice(-4)}`;
      if (valInfo.type === 'str') return `"${valInfo.value}"`;
      return String(valInfo.value);
    }

    /** Отрисовка стека вызовов и локальных переменных с Diff (NEW / old -> new) */
    renderStackFrame(frame) {
      const container = document.getElementById('boo-tracer-stack-container');
      const countBadge = document.getElementById('boo-tracer-vars-count');
      if (!container) return;

      const rawName = frame.func_name || 'main';
      const funcTitle = (rawName === '<module>' || rawName === '__main__') ? 'main' : rawName;
      const locals = frame.locals || {};
      const varKeys = Object.keys(locals);
      const prevFrame = this.currentIndex > 0 ? this.frames[this.currentIndex - 1] : null;
      const prevLocals = (prevFrame && prevFrame.locals) ? prevFrame.locals : {};
      if (countBadge) countBadge.textContent = varKeys.length;

      let errHtml = '';
      const excText = frame.exception || frame.error || (frame.event === 'exception' ? 'Исключение во время выполнения' : '');
      if (excText) {
        errHtml = `<div class="boo-tracer-error-card" style="margin-bottom:6px"><strong>Ошибка (стр. ${this._escHtml(frame.line || '?')}):</strong>\n${this._escHtml(excText)}</div>`;
      }

      if (varKeys.length === 0) {
        container.innerHTML = `${errHtml}
          <div class="boo-tracer-stack-frame">
            <div class="boo-tracer-frame-header">
              <span>${this._escHtml(funcTitle)}()</span>
              <span class="boo-tracer-frame-line">стр. ${this._escHtml(frame.line)}</span>
            </div>
            <div style="font-size:11px;color:#64748b;font-style:italic;padding:4px 2px">Локальные переменные пока не объявлены</div>
          </div>
        `;
        return;
      }

      let varsHtml = '';
      varKeys.forEach((varName) => {
        const valInfo = locals[varName];
        const prevInfo = Object.prototype.hasOwnProperty.call(prevLocals, varName) ? prevLocals[varName] : null;
        const isNew = Boolean(this.currentIndex > 0 && !prevInfo);
        const curFormatted = this._formatVal(valInfo);
        const prevFormatted = prevInfo ? this._formatVal(prevInfo) : '';
        const valueChanged = Boolean(prevInfo && (prevFormatted !== curFormatted || (frame.mutated_vars && frame.mutated_vars.includes(varName))));

        let valDisplay = '';
        if (valInfo.is_ref) {
          valDisplay = `<span class="boo-tracer-var-val is-ref" data-target-id="${this._escHtml(valInfo.target_id)}">${this._escHtml(curFormatted)}</span>`;
        } else {
          const isStr = valInfo.type === 'str';
          valDisplay = `<span class="boo-tracer-var-val ${isStr ? 'is-str' : ''}">${this._escHtml(curFormatted)}</span>`;
        }

        let diffHtml = '';
        if (isNew) {
          diffHtml = '<span class="boo-tracer-diff-new">NEW</span>';
        } else if (valueChanged && prevFormatted !== curFormatted) {
          diffHtml = `<span class="boo-tracer-diff-old">${this._escHtml(prevFormatted)}</span><span class="boo-tracer-diff-arrow">→</span>`;
        }

        const rowCls = isNew ? 'is-new' : (valueChanged ? 'mutated' : '');
        varsHtml += `
          <div class="boo-tracer-var-row ${rowCls}" id="tracer-var-row-${this._escHtml(varName)}">
            <div class="boo-tracer-var-left">
              <span class="boo-tracer-var-name">${this._escHtml(varName)}</span>
              <span class="boo-tracer-var-type">${this._escHtml(valInfo.type)}</span>
            </div>
            <div class="boo-tracer-var-right">
              ${diffHtml}${valDisplay}
            </div>
          </div>
        `;
      });

      const retHtml = (frame.return_value !== undefined && frame.return_value !== null)
        ? `<div class="boo-tracer-return-chip"><span>return →</span><span>${this._escHtml(typeof frame.return_value === 'object' ? JSON.stringify(frame.return_value) : String(frame.return_value))}</span></div>`
        : '';

      container.innerHTML = `${errHtml}
        <div class="boo-tracer-stack-frame">
          <div class="boo-tracer-frame-header">
            <span>${this._escHtml(funcTitle)}()</span>
            <span class="boo-tracer-frame-line">стр. ${this._escHtml(frame.line)}</span>
          </div>
          <div class="boo-tracer-vars-list">
            ${varsHtml}
          </div>
          ${retHtml}
        </div>
      `;
    }

    /** Отрисовка объектов кучи (Heap) */
    renderHeapObjects(frame) {
      const container = document.getElementById('boo-tracer-heap-container');
      const countBadge = document.getElementById('boo-tracer-heap-count');
      if (!container) return;

      const heap = frame.heap || {};
      const heapIds = Object.keys(heap);
      if (countBadge) countBadge.textContent = heapIds.length;

      if (heapIds.length === 0) {
        container.innerHTML = `<div style="font-size:11px;color:#64748b;font-style:italic;padding:2px">В куче нет составных объектов (списков, словарей, множеств)</div>`;
        return;
      }

      if (!this._expandedHeapIds) this._expandedHeapIds = new Set();
      let heapHtml = '';
      heapIds.forEach((objId) => {
        const obj = heap[objId];
        const isMutated = frame.mutated_heap_ids && frame.mutated_heap_ids.includes(objId);
        let bodyHtml = '';

        if (obj.type === 'list' || obj.type === 'tuple') {
          const items = obj.items || [];
          const expanded = this._expandedHeapIds.has(objId);
          const limit = expanded ? items.length : 12;
          const visibleItems = items.slice(0, limit);
          const cellsHtml = visibleItems.map((item, idx) => {
            const itemVal = item.is_ref ? `#${String(item.target_id || '').slice(-4)}` : (item.type === 'str' ? `"${item.value}"` : item.value);
            const isLoopActive = frame.locals && Object.values(frame.locals).some((loc) => loc.value === idx);
            return `
              <div class="boo-tracer-array-cell ${isLoopActive ? 'is-loop-active' : ''}">
                <div class="boo-tracer-cell-index">[${idx}]</div>
                <div class="boo-tracer-cell-value">${this._escHtml(itemVal)}</div>
              </div>
            `;
          }).join('');
          const moreBtn = items.length > 12
            ? `<button type="button" class="boo-tracer-expand-btn" data-heap-expand="${this._escHtml(objId)}">${expanded ? 'Свернуть' : `Показать все (${items.length})`}</button>`
            : '';
          bodyHtml = `<div class="boo-tracer-array-view">${cellsHtml}</div>${moreBtn}`;
        } else if (obj.type === 'dict') {
          const entries = obj.entries || [];
          const rowsHtml = entries.map((entry) => {
            const v = entry.value;
            const valStr = v.is_ref ? `#${String(v.target_id || '').slice(-4)}` : (v.type === 'str' ? `"${v.value}"` : v.value);
            return `
              <div class="boo-tracer-dict-row">
                <span class="boo-tracer-dict-key">${this._escHtml(entry.key)}</span>
                <span class="boo-tracer-dict-sep">→</span>
                <span class="boo-tracer-dict-val">${this._escHtml(valStr)}</span>
              </div>
            `;
          }).join('');
          bodyHtml = `<div class="boo-tracer-dict-view">${rowsHtml}</div>`;
        } else if (obj.type === 'set' || obj.type === 'frozenset') {
          const items = obj.items || [];
          const chips = items.map((item) => {
            const valStr = item.is_ref ? `#${String(item.target_id || '').slice(-4)}` : (item.type === 'str' ? `"${item.value}"` : item.value);
            return `<span class="boo-tracer-set-chip">${this._escHtml(valStr)}</span>`;
          }).join('');
          bodyHtml = `<div class="boo-tracer-set-view">${chips || '<span style="color:#94a3b8;font-style:italic">пусто</span>'}</div>`;
        } else {
          bodyHtml = `<div style="font-size:11px;color:#64748b;padding:2px">${this._escHtml(obj.type)} (${this._escHtml(obj.length)} эл.)</div>`;
        }

        heapHtml += `
          <div class="boo-tracer-heap-card ${isMutated ? 'highlighted-ref' : ''}" id="tracer-heap-card-${this._escHtml(objId)}" data-heap-id="${this._escHtml(objId)}">
            <div class="boo-tracer-heap-header">
              <span class="boo-tracer-heap-type">${this._escHtml(String(obj.type || '').toUpperCase())} [${this._escHtml(obj.length)}]</span>
              <span class="boo-tracer-heap-id">#${this._escHtml(String(objId).slice(-6))}</span>
            </div>
            ${bodyHtml}
          </div>
        `;
      });

      container.innerHTML = heapHtml;
      container.querySelectorAll('[data-heap-expand]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = btn.dataset.heapExpand;
          if (this._expandedHeapIds.has(id)) this._expandedHeapIds.delete(id);
          else this._expandedHeapIds.add(id);
          this.renderHeapObjects(frame);
        });
      });
    }

    /** Отрисовка динамических неоновых стрелок связей Stack -> Heap */
    drawPointers(frame) {
      const svg = document.getElementById('boo-tracer-svg-layer');
      const body = document.getElementById('boo-tracer-body');
      if (!svg || !body) return;

      svg.innerHTML = '';
      const bodyRect = body.getBoundingClientRect();
      const locals = frame.locals || {};

      // Маркер стрелки
      const defs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
      defs.innerHTML = `
        <marker id="boo-tracer-arrow-head" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#4f46e5" />
        </marker>
      `;
      svg.appendChild(defs);

      Object.entries(locals).forEach(([varName, valInfo]) => {
        if (!valInfo.is_ref || !valInfo.target_id) return;

        const varRow = document.getElementById(`tracer-var-row-${varName}`);
        const heapCard = document.getElementById(`tracer-heap-card-${valInfo.target_id}`);
        if (!varRow || !heapCard) return;

        const refSocket = varRow.querySelector('.is-ref') || varRow;
        const startRect = refSocket.getBoundingClientRect();
        const endRect = heapCard.getBoundingClientRect();

        const x1 = startRect.right - bodyRect.left;
        const y1 = startRect.top + startRect.height / 2 - bodyRect.top + body.scrollTop;

        const x2 = endRect.left - bodyRect.left;
        const y2 = endRect.top + 16 - bodyRect.top + body.scrollTop;

        // Плавная кривая Безье
        const dx = Math.abs(x2 - x1);
        const cp1x = x1 + Math.max(30, dx * 0.4);
        const cp1y = y1;
        const cp2x = x2 - Math.max(30, dx * 0.4);
        const cp2y = y2;

        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', `M ${x1} ${y1} C ${cp1x} ${cp1y}, ${cp2x} ${cp2y}, ${x2} ${y2}`);
        path.setAttribute('class', 'boo-tracer-pointer-arrow');
        path.setAttribute('marker-end', 'url(#boo-tracer-arrow-head)');

        svg.appendChild(path);
      });
    }

    /** Отрисовка stdout */
    renderStdout(stdout) {
      const box = document.getElementById('boo-tracer-stdout-box');
      if (!box) return;

      if (!stdout || !stdout.trim()) {
        box.innerHTML = `<span class="boo-tracer-stdout-empty">Вывод программы пуст</span>`;
      } else {
        box.textContent = stdout;
      }
    }

    renderError(msg) {
      this.lastError = String(msg || 'Не удалось построить трассу');
      const stackCont = document.getElementById('boo-tracer-stack-container');
      if (stackCont) {
        stackCont.innerHTML = `<div class="boo-tracer-error-card"><strong>Ошибка трассировки:</strong>\n${this._escHtml(this.lastError)}</div>`;
      }
    }

    /** Двусторонняя синхронизация через Socket.IO комнаты урока */
    broadcastSync() {
      if (!window.boostudyLessonControl?.sendUi) return;
      if (this._suppressBroadcast) return;
      const isTeacher = Boolean(window.trainerOsConfig?.is_studio_teacher || window.lessonState?.role === 'teacher');
      const canEdit = window.boostudyLessonControl?.canEditCode ? window.boostudyLessonControl.canEditCode() : isTeacher;
      if (window.trainerOsConfig?.room_mode && !isTeacher && !canEdit) {
        return;
      }

      const payload = {
        kind: 'tracer_state',
        run_id: this.currentRunId,
        seq: ++this.syncSeq,
        step: this.currentIndex,
        playing: this.isPlaying,
        speed: this.playSpeed,
        file_name: this.activeFileName,
        is_open: this.isOpen,
        is_detached: this.isDetached,
        breakpoints: Array.from(this.breakpoints),
        code: this.lastCode,
        inputs: this.inputs || [],
        waiting_input: this.isWaitingInput,
        input_prompt: this.currentInputPrompt || '',
        input_line: this.currentInputLine || null,
        error: isTeacher && !this.frames.length ? this.lastError : null,
        page_id: this.activePageId || window.BooCanvasOverlay?.getActivePageId?.() || window.lessonState?.currentPageId || 'page_1',
      };
      if (isTeacher && this.frames.length && this.traceGeneration !== this.lastFramesBroadcastGeneration) {
        payload.frames = this.frames;
        this.lastFramesBroadcastGeneration = this.traceGeneration;
      }
      window.boostudyLessonControl.sendUi(payload);
    }

    /** Применение удаленного состояния трассировщика из сети */
    applyRemoteState(payload) {
      if (!payload) return;
      this._suppressBroadcast = true;
      try {
        const remoteStudent = window.trainerOsConfig?.room_role === 'student';
        if (payload.page_id) {
          this.activePageId = payload.page_id;
        }

        // Обработка явного перезапуска трассировки
        if (payload.kind === 'tracer_restart') {
          this.currentRunId = payload.run_id;
          this.inputs = [];
          this.frames = [];
          this.lastError = null;
          this.currentIndex = 0;
          this.pause(true);
          this.clearActiveLineHighlight();
          this.updateSliderBounds();
          const stackCont = document.getElementById('boo-tracer-stack-container');
          if (stackCont && remoteStudent) stackCont.textContent = 'Ожидаем новую трассу преподавателя…';
          const heapCont = document.getElementById('boo-tracer-heap-container');
          if (heapCont) heapCont.replaceChildren();
          document.getElementById('boo-tracer-svg-layer')?.replaceChildren();
          const heapCount = document.getElementById('boo-tracer-heap-count');
          if (heapCount) heapCount.textContent = '0';
          const varsCount = document.getElementById('boo-tracer-vars-count');
          if (varsCount) varsCount.textContent = '0';
          this.renderStdout('');
          this.pendingStep = typeof payload.step === 'number' ? payload.step : 0;
          if (payload.code) {
            this.lastCode = payload.code;
          }
          if (payload.file_name) {
            this.activeFileName = payload.file_name;
          }
          if (!remoteStudent) this.runTrace(this.lastCode, this.activeFileName, this.inputs);
          return;
        }

        if (payload.run_id) {
          this.currentRunId = payload.run_id;
        }

        if (remoteStudent && typeof payload.waiting_input === 'boolean') {
          this.isWaitingInput = payload.waiting_input;
          this.currentInputPrompt = payload.input_prompt || '';
          this.currentInputLine = payload.input_line || null;
        }

        if (Array.isArray(payload.frames) && payload.frames.length && payload.run_id) {
          ++this.traceGeneration;
          this.isLoading = false;
          this.frames = payload.frames;
          this.lastCode = payload.code || this.lastCode;
          this.activeFileName = payload.file_name || this.activeFileName;
          this.currentIndex = Math.max(0, Math.min(Number(payload.step) || 0, this.frames.length - 1));
          this.pendingStep = null;
          this.updateSliderBounds();
          this.renderCurrentStep();
          this.updateStdinIndicator();
        }
        if (remoteStudent && payload.error && !this.frames.length) {
          this.renderError(payload.error);
        }

        // 1. Синхронизация точек останова (брейкпоинтов)
        if (Array.isArray(payload.breakpoints)) {
          const incomingBp = new Set(payload.breakpoints);
          let changed = incomingBp.size !== this.breakpoints.size;
          if (!changed) {
            for (const b of incomingBp) {
              if (!this.breakpoints.has(b)) {
                changed = true;
                break;
              }
            }
          }
          if (changed) {
            this.breakpoints = incomingBp;
            this.updateGutterBreakpoints();
          }
        }

        // 2. Синхронизация флага активности и кода (без принудительного открытия окна DOM)
        if (typeof payload.is_open === 'boolean') {
          this.isOpen = payload.is_open;
        }

        const incomingCode = payload.code || (document.getElementById('code-editor-textarea')?.value) || (window.virtualFS?.[this.activeFileName] || '');
        const codeChanged = Boolean(payload.code && payload.code !== this.lastCode);
        const hasNoFrames = !this.frames || !this.frames.length;
        if (codeChanged || hasNoFrames) {
          if (incomingCode) this.lastCode = incomingCode;
          if (typeof payload.step === 'number') {
            this.pendingStep = payload.step;
          }
          if (incomingCode && !this.isLoading && !remoteStudent) {
            this.runTrace(this.lastCode, this.activeFileName, this.inputs);
          }
        }

        // 3. Синхронизация открепления/прикрепления панели (не открывать закрытый трассировщик!)
        if (typeof payload.is_detached === 'boolean' && payload.is_detached !== this.isDetached) {
          if (this.isOpen) {
            this.toggleDockMode(true);
          } else {
            this.isDetached = payload.is_detached;
          }
        }

        // 4. Синхронизация воспроизведения / паузы
        if (typeof payload.playing === 'boolean') {
          if (payload.playing && !this.isPlaying) {
            this.isPlaying = true;
            this.updatePlayBtnUi(true);
          } else if (!payload.playing && this.isPlaying) {
            this.pause(true);
          }
        }

        // 5. Синхронизация текущего шага
        if (typeof payload.step === 'number' && payload.step !== this.currentIndex) {
          if (this.isLoading || !this.frames || !this.frames.length) {
            this.pendingStep = payload.step;
          } else {
            this.jumpToStep(payload.step, true);
          }
        }

        // 6. Синхронизация скорости
        if (typeof payload.speed === 'number' && payload.speed !== this.playSpeed) {
          this.playSpeed = payload.speed;
          const panel = document.getElementById('boo-tracer-main-panel');
          if (panel) {
            panel.querySelectorAll('.boo-tracer-speed-btn').forEach((b) => {
              b.classList.toggle('active', parseFloat(b.dataset.speed) === payload.speed);
            });
          }
        }

        // 7. Синхронизация входных данных (stdin / input)
        if (Array.isArray(payload.inputs)) {
          this.inputs = payload.inputs;
        }
        if (payload.kind === 'tracer_input_submit') {
          if (payload.run_id) this.currentRunId = payload.run_id;
          const prevLength = this.frames.length;
          if (Array.isArray(payload.inputs)) {
            this.inputs = payload.inputs;
          } else if (payload.input_val) {
            if (!Array.isArray(this.inputs)) this.inputs = [];
            this.inputs.push(payload.input_val);
          }
          this.pendingStep = typeof payload.pending_step === 'number' ? payload.pending_step : prevLength;
          if (remoteStudent) {
            this.isWaitingInput = false;
            this.renderInteractiveInputPrompt(null);
          }
          if (!remoteStudent) this.runTrace(this.lastCode, this.activeFileName, this.inputs);
        }
      } finally {
        this._suppressBroadcast = false;
      }
    }
  }

  // Создаем глобальный синглтон
  const tracerInstance = new BooTracerEngine();
  return tracerInstance;
});
