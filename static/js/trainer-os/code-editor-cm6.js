/* BooStudy OS CodeMirror 6 Adapter, IDE Terminal Drawer, Right Docking & Drag-and-Drop */
(function () {
  const FONT_STORAGE_KEY = 'boostudy_cm6_font_size';
  const TERM_HEIGHT_KEY = 'boostudy_ide_term_height';
  const MIN_FONT = 12;
  const MAX_FONT = 24;
  const MAX_DROP_BYTES = 5 * 1024 * 1024;
  const ALLOWED_EXTS = ['.txt', '.py', '.csv'];

  const ERROR_HINTS = {
    SyntaxError: 'Проверь скобки, кавычки, двоеточие после if/for/def/while и лишние символы',
    IndentationError: 'Проверь отступы (в Python принято 4 пробела на каждый уровень вложенности)',
    TabError: 'В коде смешаны табы и пробелы — выровняй отступы пробелами',
    NameError: 'Переменная или функция используется до объявления, проверь опечатку в имени',
    IndexError: 'Индекс вышел за границы списка или строки (индексация начинается с 0)',
    KeyError: 'Такого ключа нет в словаре — проверь имя ключа или используй .get()',
    TypeError: 'Несовместимые типы данных (например, сложение строки и числа без int/str)',
    ValueError: 'Неверное значение для преобразования (например, int() от нечисловой строки)',
    ZeroDivisionError: 'Деление на ноль — добавь проверку делителя != 0',
    FileNotFoundError: 'Файл не найден — перетащи .txt файл в окно кода или проверь его имя',
    RecursionError: 'Слишком глубокая рекурсия — проверь условие выхода из функции',
    AttributeError: 'У этого типа объекта нет такого метода или свойства',
    EOFError: 'Программа ждёт ввод через input() — впишите входные данные во вкладке «Ввод (stdin)»',
    ModuleNotFoundError: 'Этот модуль недоступен в песочнице — используй стандартные модули ЕГЭ',
    MemoryError: 'Превышен лимит памяти песочницы — избегай создания огромных списков в памяти',
    TimeoutError: 'Превышено время выполнения — проверь, нет ли бесконечного цикла',
  };

  function parsePythonTracebackError(rawText, entryFile) {
    const text = String(rawText || '');
    const expectedFile = String(entryFile || '').trim().toLowerCase();
    const frameMatches = [...text.matchAll(/File\s+["']([^"']+)["'],\s*line\s+(\d+)/gi)];
    let line = null;
    let file = '';

    if (frameMatches.length) {
      let chosen = frameMatches[frameMatches.length - 1];
      if (expectedFile) {
        for (let i = frameMatches.length - 1; i >= 0; i -= 1) {
          const fname = frameMatches[i][1].split(/[\\/]/).pop().toLowerCase();
          if (fname === expectedFile || fname === '<stdin>' || fname === '<string>') {
            chosen = frameMatches[i];
            break;
          }
        }
      }
      file = chosen[1].split(/[\\/]/).pop();
      line = Number(chosen[2]) || null;
    } else {
      const skulptMatches = [...text.matchAll(/(?:on\s+)?line\s+(\d+)/gi)];
      if (skulptMatches.length) {
        line = Number(skulptMatches[skulptMatches.length - 1][1]) || null;
      }
    }

    let errType = '';
    const typeMatch = text.match(/\b(SyntaxError|IndentationError|TabError|NameError|IndexError|KeyError|TypeError|ValueError|ZeroDivisionError|FileNotFoundError|RecursionError|AttributeError|EOFError|ModuleNotFoundError|MemoryError|TimeoutError|OverflowError|RuntimeError)\b/);
    if (typeMatch) errType = typeMatch[1];
    return {
      file,
      line,
      type: errType,
      needsStdin: errType === 'EOFError',
      hint: errType ? (ERROR_HINTS[errType] || '') : '',
      message: text,
    };
  }
  window.parsePythonTracebackError = parsePythonTracebackError;

  // ------------------------------------------------------------------
  // HYBRID PYTHON ENGINE SELECTION (AUTO / SERVER 3.12 / SKULPT)
  // ------------------------------------------------------------------
  const ENGINE_STORAGE_KEY = 'boostudy_python_engine_mode';
  const VALID_ENGINE_MODES = ['auto', 'server', 'skulpt'];
  const SERVER_CODE_PATTERNS = [
    /\bopen\s*\(/,
    /^\s*match\s+[^:\n]+:/m,
    /\b(?:itertools|functools|ipaddress|fnmatch|re|sys|decimal|fractions|collections|heapq|bisect|turtle)\b/,
    /^\s*(?:from\s+turtle|import\s+turtle)\b/m,
    /\bmath\.(?:comb|perm|lcm|gcd|isqrt|prod|dist)\b/,
    /\bf(?:'''|"""|'|")[\s\S]*?\{[^{}]+=\s*\}[\s\S]*?(?:'''|"""|'|")/,
  ];

  function shouldUseServerPython(code, vfs, activeFileName) {
    const src = String(code || '');
    for (const re of SERVER_CODE_PATTERNS) {
      if (re.test(src)) return true;
    }
    const filesObj = (vfs && typeof vfs === 'object') ? vfs : {};
    let pyCount = 0;
    for (const name of Object.keys(filesObj)) {
      const lower = String(name || '').toLowerCase();
      if (lower.endsWith('.txt') || lower.endsWith('.csv') || lower.endsWith('.dat')) {
        return true;
      }
      if (lower.endsWith('.py')) {
        pyCount += 1;
        if (pyCount > 1) return true;
      }
    }
    if (activeFileName && pyCount === 1 && !filesObj[activeFileName]) return true;
    return false;
  }
  window.shouldUseServerPython = shouldUseServerPython;

  function getPythonEngineMode() {
    try {
      const saved = String(localStorage.getItem(ENGINE_STORAGE_KEY) || 'auto').toLowerCase();
      if (VALID_ENGINE_MODES.includes(saved)) return saved;
    } catch (_) {}
    return 'auto';
  }
  window.getPythonEngineMode = getPythonEngineMode;

  function resolvePythonEngine(code, vfs, activeFileName) {
    const mode = getPythonEngineMode();
    if (mode === 'server') return 'server';
    if (mode === 'skulpt') return 'skulpt';
    return shouldUseServerPython(code, vfs, activeFileName) ? 'server' : 'skulpt';
  }
  window.resolvePythonEngine = resolvePythonEngine;

  function updateEngineSwitchUi() {
    const mode = getPythonEngineMode();
    const btn = document.getElementById('boo-engine-switch-btn');
    const lbl = document.getElementById('boo-engine-switch-label');
    if (lbl) {
      lbl.textContent = mode === 'skulpt'
        ? 'Skulpt'
        : (mode === 'server' ? 'Python 3.12 · Сервер' : 'Python 3.12 · Авто');
    }
    if (btn) {
      btn.dataset.engineMode = mode;
    }
    document.querySelectorAll('#boo-engine-popover [data-engine-option]').forEach((el) => {
      el.classList.toggle('is-selected', el.dataset.engineOption === mode);
    });
  }

  function setPythonEngineMode(mode) {
    const next = VALID_ENGINE_MODES.includes(mode) ? mode : 'auto';
    try { localStorage.setItem(ENGINE_STORAGE_KEY, next); } catch (_) {}
    updateEngineSwitchUi();
    closeEnginePopover();
  }
  window.setPythonEngineMode = setPythonEngineMode;

  function closeEnginePopover() {
    const pop = document.getElementById('boo-engine-popover');
    const btn = document.getElementById('boo-engine-switch-btn');
    if (pop) pop.classList.add('hidden');
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }

  function ensureEnginePopover() {
    const codeWin = document.getElementById('code-window');
    if (!codeWin) return null;
    let pop = document.getElementById('boo-engine-popover');
    if (pop) return pop;
    pop = document.createElement('div');
    pop.id = 'boo-engine-popover';
    pop.className = 'boo-engine-popover hidden';
    pop.setAttribute('role', 'menu');
    pop.innerHTML = `
      <div class="boo-engine-popover-title">Движок запуска Python</div>
      <button type="button" class="boo-engine-option" data-engine-option="auto" role="menuitemradio" onclick="window.setPythonEngineMode('auto')">
        <span class="boo-engine-opt-name">Авто</span>
        <span class="boo-engine-opt-desc">Умный выбор: Skulpt или CPython 3.12</span>
      </button>
      <button type="button" class="boo-engine-option" data-engine-option="server" role="menuitemradio" onclick="window.setPythonEngineMode('server')">
        <span class="boo-engine-opt-name">Сервер (Python 3.12)</span>
        <span class="boo-engine-opt-desc">Полная stdlib, файлы ЕГЭ и match/case</span>
      </button>
      <button type="button" class="boo-engine-option" data-engine-option="skulpt" role="menuitemradio" onclick="window.setPythonEngineMode('skulpt')">
        <span class="boo-engine-opt-name">Браузер (Skulpt)</span>
        <span class="boo-engine-opt-desc">Мгновенный запуск простых скриптов</span>
      </button>
    `;
    codeWin.appendChild(pop);
    document.addEventListener('pointerdown', (e) => {
      if (pop.classList.contains('hidden')) return;
      if (e.target.closest?.('#boo-engine-popover, #boo-engine-switch-btn')) return;
      closeEnginePopover();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !pop.classList.contains('hidden')) {
        closeEnginePopover();
      }
    });
    updateEngineSwitchUi();
    return pop;
  }

  window.toggleEnginePopover = function (evt) {
    if (evt) {
      evt.stopPropagation();
      evt.preventDefault();
    }
    const pop = ensureEnginePopover();
    const btn = document.getElementById('boo-engine-switch-btn');
    if (!pop || !btn) return;
    const willOpen = pop.classList.contains('hidden');
    if (willOpen) {
      updateEngineSwitchUi();
      const cw = document.getElementById('code-window');
      if (cw) {
        const cwRect = cw.getBoundingClientRect();
        const bRect = btn.getBoundingClientRect();
        pop.style.right = `${Math.max(8, Math.round(cwRect.right - bRect.right))}px`;
        pop.style.bottom = `${Math.max(32, Math.round(cwRect.bottom - bRect.top + 6))}px`;
      }
      pop.classList.remove('hidden');
      btn.setAttribute('aria-expanded', 'true');
    } else {
      closeEnginePopover();
    }
  };

  // ------------------------------------------------------------------
  // EGE CODE TEMPLATES (insert at cursor with full Undo support)
  // ------------------------------------------------------------------
  const EGE_TEMPLATES = {
    file: "with open('file.txt') as f:\n    s = f.read().strip()\n",
    itertools: "from itertools import product, permutations\n\nfor p in product('АБВГ', repeat=4):\n    s = ''.join(p)\n",
    lru_cache: "from functools import lru_cache\nimport sys\nsys.setrecursionlimit(10**6)\n\n@lru_cache(None)\ndef f(n):\n    ...\n",
    base: "def to_base(n, base):\n    res = ''\n    while n > 0:\n        res = str(n % base) + res\n        n //= base\n    return res or '0'\n",
    divs: "def divs(n):\n    d = set()\n    for i in range(2, int(n**0.5) + 1):\n        if n % i == 0:\n            d.add(i)\n            d.add(n // i)\n    return sorted(d)\n",
    masks_ip: "from fnmatch import fnmatch\nfrom ipaddress import ip_network\n",
  };
  window.BOO_EGE_TEMPLATES = EGE_TEMPLATES;

  window.insertCodeTemplate = function (key) {
    const snippet = EGE_TEMPLATES[key];
    if (!snippet) return false;
    if (cmView) {
      const sel = cmView.state.selection.main;
      cmView.dispatch({
        changes: { from: sel.from, to: sel.to, insert: snippet },
        selection: { anchor: sel.from + snippet.length },
        scrollIntoView: true,
        userEvent: 'input',
      });
      cmView.focus();
    } else if (backingTextarea) {
      const start = backingTextarea.selectionStart || 0;
      const end = backingTextarea.selectionEnd || 0;
      const val = backingTextarea.value || '';
      backingTextarea.value = val.slice(0, start) + snippet + val.slice(end);
      backingTextarea.selectionStart = backingTextarea.selectionEnd = start + snippet.length;
      if (typeof window.onCodeEditorInput === 'function') window.onCodeEditorInput(backingTextarea.value);
      backingTextarea.focus();
    }
    document.querySelectorAll('.boo-templates-submenu[open]').forEach((d) => { d.open = false; });
    document.querySelectorAll('details.boo-more-menu[open]').forEach((d) => { d.open = false; });
    return true;
  };

  function loadSavedFontSize() {
    try {
      const saved = parseInt(localStorage.getItem(FONT_STORAGE_KEY) || '14', 10);
      if (Number.isFinite(saved)) return Math.max(MIN_FONT, Math.min(MAX_FONT, saved));
    } catch (_) {}
    return 14;
  }

  function saveFontSize(px) {
    try { localStorage.setItem(FONT_STORAGE_KEY, String(px)); } catch (_) {}
  }

  let cmView = null;
  let themeCompartment = null;
  let langCompartment = null;
  let readOnlyCompartment = null;
  let placeholderCompartment = null;
  let wrapCompartment = null;
  let isLineWrapping = false;
  let currentFontSize = loadSavedFontSize();
  let currentIsDark = false;
  let currentReadOnly = false;
  let currentLang = 'python';
  let syncingFromCM = false;
  let syncingToCM = false;
  let backingTextarea = null;
  let origValueDesc = null;
  let origReadOnlyDesc = null;
  let origSelStartDesc = null;
  let origSelEndDesc = null;

  // Dock & terminal state
  let isDockedRight = false;
  let savedFloatingRect = null;
  let termPoppedOut = false;
  let termCollapsed = true;
  let termActiveTab = 'output';
  let termExpandedHeight = (() => {
    try {
      const v = parseInt(localStorage.getItem(TERM_HEIGHT_KEY) || '190', 10);
      if (Number.isFinite(v)) return Math.max(110, Math.min(420, v));
    } catch (_) {}
    return 190;
  })();

  function getStdinLines() {
    const el = document.getElementById('boo-inline-stdin');
    if (!el) return null;
    const raw = String(el.value || '');
    if (!raw.length) return null;
    return raw.replace(/\r\n/g, '\n').split('\n');
  }

  let activeRunStdinQueue = null;
  window.resetIdeStdinQueue = function () {
    const lines = getStdinLines();
    activeRunStdinQueue = lines ? lines.slice() : null;
  };
  window.consumeIdeStdinLine = function (promptText) {
    if (activeRunStdinQueue && activeRunStdinQueue.length > 0) {
      const nextVal = activeRunStdinQueue.shift();
      const termConsole = document.getElementById('terminal-console-output');
      if (termConsole) {
        const echo = document.createElement('div');
        echo.className = 'text-slate-400 text-[11px] font-mono whitespace-pre-wrap';
        echo.textContent = `${promptText ? String(promptText) : '> '} ${nextVal}`;
        termConsole.appendChild(echo);
      }
      return nextVal;
    }
    return null;
  };

  function makeThemeExtension(cm, isDark, fontPx) {
    const hl = isDark ? cm.booDarkHighlight : cm.booLightHighlight;
    return [
      cm.makeBaseTheme(isDark, fontPx),
      cm.syntaxHighlighting(hl),
    ];
  }

  function makeLanguageExtension(cm, fileNameOrMode) {
    const lower = String(fileNameOrMode || '').toLowerCase();
    if (lower === 'text' || lower.endsWith('.txt') || lower.endsWith('.csv')) {
      currentLang = 'text';
      return [];
    }
    currentLang = 'python';
    return [
      cm.python(),
      cm.autocompletion({
        override: [cm.booPythonCompletionSource],
        activateOnTyping: true,
        maxRenderedOptions: 12,
      }),
    ];
  }

  function syncBackingCursorAndNotify(view, docChanged) {
    if (!backingTextarea || syncingToCM) return;
    syncingFromCM = true;
    try {
      const nextVal = view.state.doc.toString();
      if (docChanged && origValueDesc?.set) {
        origValueDesc.set.call(backingTextarea, nextVal);
      }
      if (docChanged && typeof window.onCodeEditorInput === 'function') {
        window.onCodeEditorInput(nextVal);
      }
      if (typeof window.updateStatusBarCursorPos === 'function') {
        window.updateStatusBarCursorPos(docChanged);
      }
    } finally {
      syncingFromCM = false;
    }
  }

  function updateStatusBarFontLabel(px) {
    const lbl = document.getElementById('boo-font-size-label');
    if (lbl) lbl.textContent = `${px}px`;
    const settingsVal = document.getElementById('font-size-val');
    if (settingsVal) settingsVal.textContent = `${px}px`;
  }

  function applyFontSize(px) {
    const clamped = Math.max(MIN_FONT, Math.min(MAX_FONT, Math.round(Number(px) || 14)));
    currentFontSize = clamped;
    saveFontSize(clamped);
    updateStatusBarFontLabel(clamped);
    const cm = window.BooCM6;
    if (cmView && cm && themeCompartment) {
      cmView.dispatch({
        effects: themeCompartment.reconfigure(makeThemeExtension(cm, currentIsDark, clamped)),
      });
    }
  }

  function applyTheme(isDark) {
    currentIsDark = Boolean(isDark);
    const codeWin = document.getElementById('code-window');
    if (codeWin) codeWin.classList.toggle('boo-dark-ide', currentIsDark);
    const cm = window.BooCM6;
    if (cmView && cm && themeCompartment) {
      cmView.dispatch({
        effects: themeCompartment.reconfigure(makeThemeExtension(cm, currentIsDark, currentFontSize)),
      });
    }
  }

  function setValueInternal(text, options = {}) {
    const next = String(text ?? '');
    if (backingTextarea && origValueDesc?.set) {
      origValueDesc.set.call(backingTextarea, next);
    }
    if (!cmView || syncingFromCM) return;
    const cur = cmView.state.doc.toString();
    if (cur === next) return;
    syncingToCM = true;
    try {
      cmView.dispatch({
        changes: { from: 0, to: cmView.state.doc.length, insert: next },
        annotations: options.silent ? [] : undefined,
      });
    } finally {
      syncingToCM = false;
    }
  }

  function setReadOnlyInternal(flag) {
    currentReadOnly = Boolean(flag);
    if (backingTextarea && origReadOnlyDesc?.set) {
      origReadOnlyDesc.set.call(backingTextarea, currentReadOnly);
    }
    const cm = window.BooCM6;
    if (cmView && cm && readOnlyCompartment) {
      cmView.dispatch({
        effects: readOnlyCompartment.reconfigure([
          cm.EditorState.readOnly.of(currentReadOnly),
          cm.EditorView.editable.of(!currentReadOnly),
        ]),
      });
    }
  }

  function mountCM6() {
    const cm = window.BooCM6;
    const container = document.getElementById('editor-canvas-container');
    const textarea = document.getElementById('code-editor-textarea');
    if (!cm || !container || !textarea || cmView) return Boolean(cmView);

    backingTextarea = textarea;
    currentReadOnly = Boolean(textarea.readOnly);

    const parent = textarea.parentElement;
    if (!parent) return false;

    const host = document.createElement('div');
    host.id = 'boo-cm6-host';
    parent.appendChild(host);

    // Save native descriptors before proxying
    const proto = HTMLTextAreaElement.prototype;
    origValueDesc = Object.getOwnPropertyDescriptor(proto, 'value');
    origReadOnlyDesc = Object.getOwnPropertyDescriptor(proto, 'readOnly');
    origSelStartDesc = Object.getOwnPropertyDescriptor(proto, 'selectionStart');
    origSelEndDesc = Object.getOwnPropertyDescriptor(proto, 'selectionEnd');

    themeCompartment = new cm.Compartment();
    langCompartment = new cm.Compartment();
    readOnlyCompartment = new cm.Compartment();
    placeholderCompartment = new cm.Compartment();
    wrapCompartment = new cm.Compartment();

    const initialCode = origValueDesc?.get ? origValueDesc.get.call(textarea) : textarea.value || '';
    const initialFile = (typeof window.getActiveEditorFileName === 'function' ? window.getActiveEditorFileName() : 'main.py') || 'main.py';

    const customKeymap = cm.Prec.highest(
      cm.keymap.of([
        {
          key: 'Mod-Enter',
          run: () => {
            if (typeof window.executeRunCode === 'function') window.executeRunCode();
            return true;
          },
        },
        {
          key: 'Mod-s',
          preventDefault: true,
          run: () => {
            if (typeof window.forceSaveCurrentCode === 'function') {
              window.forceSaveCurrentCode();
            } else if (typeof window.onCodeEditorInput === 'function' && cmView) {
              window.onCodeEditorInput(cmView.state.doc.toString());
            }
            window.booToast?.('Код сохранён', 'success');
            return true;
          },
        },
      ])
    );

    const state = cm.EditorState.create({
      doc: initialCode,
      extensions: [
        customKeymap,
        cm.EditorState.phrases.of(cm.RUSSIAN_PHRASES),
        cm.booStatusGutter,
        cm.lineNumbers(),
        cm.highlightActiveLineGutter(),
        cm.highlightSpecialChars(),
        cm.history(),
        cm.foldGutter(),
        cm.drawSelection(),
        cm.dropCursor(),
        cm.EditorState.allowMultipleSelections.of(true),
        cm.indentOnInput(),
        cm.indentUnit.of('    '),
        cm.bracketMatching(),
        cm.closeBrackets(),
        cm.rectangularSelection(),
        cm.crosshairCursor(),
        cm.highlightActiveLine(),
        cm.highlightSelectionMatches(),
        cm.search({ top: true }),
        cm.errorLineField,
        cm.traceLineField,
        cm.remoteCursorsField,
        cm.linePingField,
        themeCompartment.of(makeThemeExtension(cm, currentIsDark, currentFontSize)),
        langCompartment.of(makeLanguageExtension(cm, initialFile)),
        wrapCompartment.of(isLineWrapping ? cm.EditorView.lineWrapping : []),
        readOnlyCompartment.of([
          cm.EditorState.readOnly.of(currentReadOnly),
          cm.EditorView.editable.of(!currentReadOnly),
        ]),
        placeholderCompartment.of(cm.cmPlaceholder('# Напиши код на Python или перетащи .txt файл сюда...')),
        cm.keymap.of([
          ...cm.closeBracketsKeymap,
          ...cm.defaultKeymap,
          ...cm.searchKeymap,
          ...cm.historyKeymap,
          ...cm.foldKeymap,
          ...cm.completionKeymap,
          cm.indentWithTab,
        ]),
        cm.EditorView.updateListener.of((update) => {
          if (update.docChanged || update.selectionSet) {
            syncBackingCursorAndNotify(update.view, update.docChanged);
          }
          if (update.selectionSet || update.geometryChanged || update.viewportChanged) {
            updateSelectionBoardButton(update.view);
          }
          if (update.selectionSet) {
            scheduleEmitLocalCursor(update.view);
          }
        }),
      ],
    });

    cmView = new cm.EditorView({ state, parent: host });

    // Strict event isolation from canvas-overlay
    const editorDom = cmView.dom;
    const stopProp = (e) => {
      e.stopPropagation();
    };
    ['keydown', 'keyup', 'keypress', 'pointerdown', 'mousedown'].forEach((evt) => {
      editorDom.addEventListener(evt, stopProp);
    });
    // Line ping: click line number in gutter OR Alt+Click on any line
    editorDom.addEventListener('click', (e) => {
      if (!cmView) return;
      const gutterNumEl = e.target.closest?.('.cm-lineNumbers .cm-gutterElement');
      const isAltLineClick = e.altKey && !gutterNumEl;
      if (!gutterNumEl && !isAltLineClick) return;
      const cfg = window.trainerOsConfig || {};
      if (cfg.homework_mode && cfg.review_mode && gutterNumEl && window.BooHwReviewStage2?.openAnnotationForLine) {
        const parsed = parseInt((gutterNumEl.textContent || '').trim(), 10);
        if (Number.isFinite(parsed) && parsed >= 1) {
          window.BooHwReviewStage2.openAnnotationForLine(parsed);
          return;
        }
      }
      if (!cfg.room_mode) return;
      const ctrl = window.boostudyLessonControl?.getControl?.() || {};
      if (ctrl.code_sync === false) return;
      let lineNum = null;
      if (gutterNumEl) {
        const parsed = parseInt((gutterNumEl.textContent || '').trim(), 10);
        if (Number.isFinite(parsed) && parsed >= 1) lineNum = parsed;
      } else {
        const pos = cmView.posAtCoords({ x: e.clientX, y: e.clientY });
        if (pos !== null && pos !== undefined) {
          lineNum = cmView.state.doc.lineAt(pos).number;
        }
      }
      if (!lineNum) return;
      if (isAltLineClick) e.preventDefault();
      emitLocalLinePing(lineNum);
    });
    editorDom.addEventListener(
      'wheel',
      (e) => {
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault();
          e.stopPropagation();
          const delta = e.deltaY < 0 ? 1 : -1;
          applyFontSize(currentFontSize + delta);
          return;
        }
        e.stopPropagation();
      },
      { passive: false }
    );

    // Transparently proxy textarea.value / readOnly / selectionStart / selectionEnd
    Object.defineProperty(textarea, 'value', {
      configurable: true,
      get() {
        if (cmView) return cmView.state.doc.toString();
        return origValueDesc?.get ? origValueDesc.get.call(this) : '';
      },
      set(val) {
        setValueInternal(val, { silent: true });
      },
    });
    Object.defineProperty(textarea, 'readOnly', {
      configurable: true,
      get() {
        return currentReadOnly;
      },
      set(flag) {
        setReadOnlyInternal(flag);
      },
    });
    Object.defineProperty(textarea, 'selectionStart', {
      configurable: true,
      get() {
        if (cmView) return cmView.state.selection.main.from;
        return origSelStartDesc?.get ? origSelStartDesc.get.call(this) : 0;
      },
      set(pos) {
        if (cmView) {
          const clamped = Math.max(0, Math.min(Number(pos) || 0, cmView.state.doc.length));
          cmView.dispatch({ selection: { anchor: clamped } });
        } else if (origSelStartDesc?.set) {
          origSelStartDesc.set.call(this, pos);
        }
      },
    });
    Object.defineProperty(textarea, 'selectionEnd', {
      configurable: true,
      get() {
        if (cmView) return cmView.state.selection.main.to;
        return origSelEndDesc?.get ? origSelEndDesc.get.call(this) : 0;
      },
      set(pos) {
        if (cmView) {
          const anchor = cmView.state.selection.main.anchor;
          const head = Math.max(0, Math.min(Number(pos) || 0, cmView.state.doc.length));
          cmView.dispatch({ selection: { anchor, head } });
        } else if (origSelEndDesc?.set) {
          origSelEndDesc.set.call(this, pos);
        }
      },
    });

    // Visually hide backing textarea, legacy highlight/gutter, and legacy autocomplete popup
    textarea.classList.add('boo-cm6-backing-textarea');
    container.classList.add('boo-cm6-active');
    const legacyPopup = document.getElementById('code-autocomplete-popup');
    if (legacyPopup) legacyPopup.style.display = 'none';
    window.BooCodeAutocomplete?.hide?.();
    updateStatusBarFontLabel(currentFontSize);

    return true;
  }

  // ------------------------------------------------------------------
  // RIGHT-EDGE DOCKING FOR #code-window
  // ------------------------------------------------------------------
  function ensureDockHandle(codeWin) {
    if (!codeWin || document.getElementById('boo-code-dock-resize-handle')) return;
    const handle = document.createElement('div');
    handle.id = 'boo-code-dock-resize-handle';
    handle.title = 'Потяни, чтобы изменить ширину панели кода';
    codeWin.appendChild(handle);

    let startX = 0;
    let startWidth = 0;
    let dragging = false;

    handle.addEventListener('pointerdown', (e) => {
      if (!isDockedRight || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      dragging = true;
      startX = e.clientX;
      startWidth = codeWin.getBoundingClientRect().width;
      handle.classList.add('is-resizing');
      handle.setPointerCapture?.(e.pointerId);
    });
    handle.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = startX - e.clientX;
      const maxW = Math.min(920, window.innerWidth * 0.72);
      const nextW = Math.max(380, Math.min(maxW, startWidth + dx));
      codeWin.style.width = `${Math.round(nextW)}px`;
    });
    const stop = () => {
      if (!dragging) return;
      dragging = false;
      handle.classList.remove('is-resizing');
    };
    handle.addEventListener('pointerup', stop);
    handle.addEventListener('pointercancel', stop);
  }

  function computeSafeDockInsets(codeWin) {
    const arena = document.getElementById('trainer-arena-view') || codeWin?.offsetParent || document.documentElement;
    const arenaRect = arena.getBoundingClientRect();
    const isVisibleEl = (el) => {
      if (!el) return false;
      const cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };

    const topEls = Array.from(document.querySelectorAll('.lesson-os-system-bar, .homework-os-task-tabs'));
    let hasTopBar = false;
    let safeTop = 12;
    for (const el of topEls) {
      if (!isVisibleEl(el)) continue;
      hasTopBar = true;
      const r = el.getBoundingClientRect();
      const offset = Math.ceil(r.bottom - arenaRect.top) + 10;
      if (offset > safeTop) safeTop = offset;
    }
    if (!hasTopBar && document.querySelector('#trainer-arena-view.boostudy-mode-lesson, #trainer-arena-view.boostudy-mode-homework')) {
      safeTop = 68;
    }

    const dockEl = document.getElementById('board-dock');
    let safeBottom = 12;
    if (isVisibleEl(dockEl)) {
      const r = dockEl.getBoundingClientRect();
      const offset = Math.ceil(arenaRect.bottom - r.top) + 10;
      if (offset > safeBottom) safeBottom = offset;
    } else if (document.querySelector('#trainer-arena-view.boostudy-mode-lesson')) {
      safeBottom = 76;
    }

    const maxSafeTop = Math.max(12, Math.floor(arenaRect.height * 0.35));
    const maxSafeBottom = Math.max(12, Math.floor(arenaRect.height * 0.35));
    return {
      top: Math.min(safeTop, maxSafeTop),
      bottom: Math.min(safeBottom, maxSafeBottom),
      right: 12,
    };
  }

  function applyDockedInsets(codeWin) {
    if (!codeWin || !isDockedRight) return;
    const insets = computeSafeDockInsets(codeWin);
    codeWin.style.setProperty('--boo-dock-top', `${insets.top}px`);
    codeWin.style.setProperty('--boo-dock-bottom', `${insets.bottom}px`);
    codeWin.style.setProperty('--boo-dock-right', `${insets.right}px`);
    codeWin.style.top = `${insets.top}px`;
    codeWin.style.bottom = `${insets.bottom}px`;
    codeWin.style.right = `${insets.right}px`;
    codeWin.style.left = 'auto';
    codeWin.style.height = 'auto';
    codeWin.style.maxHeight = 'none';
  }

  function updateDockButton() {
    const btn = document.getElementById('boo-code-dock-btn');
    if (!btn) return;
    btn.classList.toggle('is-active', isDockedRight);
    btn.setAttribute('aria-pressed', String(isDockedRight));
    const text = isDockedRight ? 'Открепить окно' : 'Закрепить справа';
    btn.title = text;
    btn.setAttribute('aria-label', text);
    const label = btn.querySelector('.boo-dock-label');
    if (label) label.textContent = isDockedRight ? 'Плавающее' : 'Справа';
  }

  let dockListenersBound = false;
  function bindDockListeners() {
    if (dockListenersBound) return;
    dockListenersBound = true;
    window.addEventListener('resize', () => {
      if (!isDockedRight) return;
      const codeWin = document.getElementById('code-window');
      if (codeWin) {
        applyDockedInsets(codeWin);
        if (cmView) cmView.requestMeasure();
      }
    });
    document.addEventListener('keydown', (e) => {
      if (!isDockedRight || e.key !== 'Escape' || e.defaultPrevented) return;
      if (document.querySelector('.cm-tooltip-autocomplete, .cm-search, details.boo-more-menu[open]')) return;
      const codeWin = document.getElementById('code-window');
      if (!codeWin || codeWin.classList.contains('hidden')) return;
      window.toggleCodeWindowDock();
    });
  }

  window.computeBooCodeDockInsets = computeSafeDockInsets;

  window.toggleCodeWindowDock = function () {
    const codeWin = document.getElementById('code-window');
    if (!codeWin) return;
    ensureDockHandle(codeWin);
    bindDockListeners();
    if (!isDockedRight) {
      savedFloatingRect = {
        left: codeWin.style.left,
        top: codeWin.style.top,
        right: codeWin.style.right,
        bottom: codeWin.style.bottom,
        width: codeWin.style.width,
        height: codeWin.style.height,
        maxHeight: codeWin.style.maxHeight,
      };
      isDockedRight = true;
      codeWin.classList.add('is-docked-right');
      const targetW = Math.round(Math.max(440, Math.min(680, window.innerWidth * 0.42)));
      codeWin.style.width = `${targetW}px`;
      applyDockedInsets(codeWin);
    } else {
      isDockedRight = false;
      codeWin.classList.remove('is-docked-right');
      codeWin.style.removeProperty('--boo-dock-top');
      codeWin.style.removeProperty('--boo-dock-bottom');
      codeWin.style.removeProperty('--boo-dock-right');
      if (savedFloatingRect) {
        codeWin.style.left = savedFloatingRect.left;
        codeWin.style.top = savedFloatingRect.top;
        codeWin.style.right = savedFloatingRect.right;
        codeWin.style.bottom = savedFloatingRect.bottom;
        codeWin.style.width = savedFloatingRect.width;
        codeWin.style.height = savedFloatingRect.height;
        codeWin.style.maxHeight = savedFloatingRect.maxHeight;
      }
    }
    updateDockButton();
    if (cmView) cmView.requestMeasure();
  };

  // ------------------------------------------------------------------
  // EMBEDDED IDE TERMINAL DRAWER + STDIN + POP-OUT
  // ------------------------------------------------------------------
  function ensureEmbeddedTerminal() {
    const codeWin = document.getElementById('code-window');
    const statusBar = document.getElementById('editor-status-bar');
    const centerCol = statusBar?.parentElement || codeWin;
    if (!codeWin || !centerCol || document.getElementById('boo-ide-terminal')) return;

    const drawer = document.createElement('section');
    drawer.id = 'boo-ide-terminal';
    drawer.className = 'is-collapsed';
    drawer.style.height = `${termExpandedHeight}px`;
    drawer.setAttribute('aria-label', 'Встроенный терминал');
    drawer.innerHTML = `
      <div id="boo-ide-terminal-resizer" title="Потяни, чтобы изменить высоту терминала"></div>
      <div class="boo-ide-term-bar">
        <div class="boo-ide-term-tabs">
          <button type="button" class="boo-ide-term-tab is-active" data-ide-tab="output" onclick="window.switchIdeTerminalTab('output')">
            <i class="ph-bold ph-terminal-window"></i> Вывод
          </button>
          <button type="button" class="boo-ide-term-tab" data-ide-tab="stdin" onclick="window.switchIdeTerminalTab('stdin')">
            <i class="ph-bold ph-textbox"></i> Ввод (stdin)
          </button>
          <span id="boo-ide-exit-badge" class="text-[10px] font-bold text-slate-400 ml-1">Готов</span>
        </div>
        <div class="boo-ide-term-actions">
          <button type="button" class="boo-ide-term-btn" onclick="window.clearIdeTerminalOutput()" title="Очистить вывод" aria-label="Очистить вывод"><i class="ph-bold ph-trash"></i></button>
          <button type="button" class="boo-ide-term-btn" onclick="window.copyIdeTerminalOutput()" title="Копировать вывод" aria-label="Копировать вывод"><i class="ph-bold ph-copy"></i></button>
          <button type="button" class="boo-ide-term-btn" id="boo-ide-popout-btn" onclick="window.toggleIdeTerminalPopout()" title="Открепить в отдельное окно" aria-label="Открепить терминал"><i class="ph-bold ph-arrow-square-out"></i></button>
          <button type="button" class="boo-ide-term-btn" id="boo-ide-term-toggle-chevron" onclick="window.toggleIdeTerminal(false)" title="Свернуть терминал" aria-label="Свернуть терминал"><i class="ph-bold ph-caret-down"></i></button>
        </div>
      </div>
      <div class="boo-ide-term-body">
        <div id="boo-ide-pane-output" class="boo-ide-term-pane"></div>
        <div id="boo-ide-pane-stdin" class="boo-ide-term-pane hidden">
          <textarea id="boo-inline-stdin" spellcheck="false" placeholder="Каждая строка передаётся в очередной вызов input() без всплывающего окна..."></textarea>
        </div>
      </div>
    `;
    if (statusBar) {
      centerCol.insertBefore(drawer, statusBar);
    } else {
      centerCol.appendChild(drawer);
    }

    // Move live #terminal-console-output into embedded drawer by default
    const consoleNode = document.getElementById('terminal-console-output');
    const outputPane = document.getElementById('boo-ide-pane-output');
    const termWin = document.getElementById('terminal-window');
    if (consoleNode && outputPane) {
      outputPane.appendChild(consoleNode);
      if (termWin) termWin.classList.add('is-docked-in-code');
    }

    // Instant 60/165fps height resize handle (no CSS transition lag + synced height)
    const resizer = document.getElementById('boo-ide-terminal-resizer');
    let dragging = false;
    let startY = 0;
    let startH = 0;
    let pendingH = null;
    let resizeRaf = 0;
    let lastTermEmitAt = 0;
    let termEmitTimer = null;

    const emitTerminalDrawerState = (open, heightPx, force = false) => {
      const ctx = activeRoomContext();
      if (!ctx.roomMode || !ctx.lessonId) return;
      const socket = window.boostudyLessonSocket;
      if (!socket || !socket.connected) return;
      const ctrl = window.boostudyLessonControl?.getControl?.() || {};
      if (ctrl.code_sync === false) return;
      const winH = Math.max(240, codeWin.clientHeight || window.innerHeight || 600);
      const ratio = Math.max(0.15, Math.min(0.75, heightPx / winH));
      const doSend = () => {
        lastTermEmitAt = Date.now();
        socket.emit('lesson_room_ui', {
          lesson_id: ctx.lessonId,
          kind: 'terminal_drawer_state',
          page_id: ctx.pageId,
          open: Boolean(open),
          height: Math.round(heightPx),
          height_ratio: Math.round(ratio * 1000) / 1000,
        });
      };
      if (force || Date.now() - lastTermEmitAt >= 80) {
        if (termEmitTimer) { clearTimeout(termEmitTimer); termEmitTimer = null; }
        doSend();
      } else if (!termEmitTimer) {
        termEmitTimer = setTimeout(() => {
          termEmitTimer = null;
          doSend();
        }, Math.max(10, 80 - (Date.now() - lastTermEmitAt)));
      }
    };
    window.__booEmitTerminalDrawerState = emitTerminalDrawerState;

    resizer?.addEventListener('pointerdown', (e) => {
      if (termCollapsed || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      dragging = true;
      startY = e.clientY;
      startH = drawer.offsetHeight || termExpandedHeight;
      pendingH = startH;
      resizer.classList.add('is-resizing');
      drawer.classList.add('is-resizing');
      resizer.setPointerCapture?.(e.pointerId);
    });
    resizer?.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const maxH = Math.max(220, Math.min(560, Math.floor((codeWin.clientHeight || window.innerHeight || 600) * 0.72)));
      pendingH = Math.round(Math.max(100, Math.min(maxH, startH + (startY - e.clientY))));
      if (!resizeRaf) {
        resizeRaf = requestAnimationFrame(() => {
          resizeRaf = 0;
          if (pendingH === null) return;
          termExpandedHeight = pendingH;
          drawer.style.height = `${termExpandedHeight}px`;
          emitTerminalDrawerState(true, termExpandedHeight, false);
        });
      }
    });
    const stop = () => {
      if (!dragging) return;
      dragging = false;
      if (resizeRaf) { cancelAnimationFrame(resizeRaf); resizeRaf = 0; }
      if (pendingH !== null) {
        termExpandedHeight = pendingH;
        drawer.style.height = `${termExpandedHeight}px`;
      }
      pendingH = null;
      resizer.classList.remove('is-resizing');
      drawer.classList.remove('is-resizing');
      try { localStorage.setItem(TERM_HEIGHT_KEY, String(termExpandedHeight)); } catch (_) {}
      emitTerminalDrawerState(!termCollapsed, termExpandedHeight, true);
      if (cmView) cmView.requestMeasure();
    };
    resizer?.addEventListener('pointerup', stop);
    resizer?.addEventListener('pointercancel', stop);

    // Stop key/wheel events inside stdin from leaking to canvas-overlay
    const stdinEl = document.getElementById('boo-inline-stdin');
    if (stdinEl) {
      ['keydown', 'keyup', 'pointerdown', 'wheel'].forEach((evt) => {
        stdinEl.addEventListener(evt, (e) => e.stopPropagation());
      });
    }

    // Wire "Прикрепить" button into standalone #terminal-window header
    const termHeader = document.getElementById('terminal-window-header');
    if (termHeader && !document.getElementById('boo-term-attach-btn')) {
      const btn = document.createElement('button');
      btn.id = 'boo-term-attach-btn';
      btn.type = 'button';
      btn.className = 'text-[11px] font-bold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 rounded-md px-2 py-0.5 ml-auto mr-2 cursor-pointer no-drag';
      btn.innerHTML = '<i class="ph-bold ph-arrow-line-down-left"></i> Прикрепить';
      btn.addEventListener('click', () => window.toggleIdeTerminalPopout());
      termHeader.appendChild(btn);
    }
  }

  window.toggleIdeTerminal = function (forceOpen, options) {
    const drawer = document.getElementById('boo-ide-terminal');
    if (!drawer || termPoppedOut) return;
    const isRemote = Boolean(options && options.remote);
    const nextOpen = typeof forceOpen === 'boolean' ? forceOpen : termCollapsed;
    termCollapsed = !nextOpen;
    drawer.classList.toggle('is-collapsed', termCollapsed);
    const statusBtn = document.getElementById('boo-status-term-btn');
    if (statusBtn) statusBtn.classList.toggle('is-open', !termCollapsed);
    if (!termCollapsed) {
      const codeWin = document.getElementById('code-window');
      const winH = codeWin?.clientHeight || 0;
      const safeMax = winH >= 280 ? Math.max(120, winH - 220) : 340;
      const desiredH = Math.max(140, Math.min(termExpandedHeight || 190, safeMax));
      drawer.style.height = `${desiredH}px`;
      const dot = document.getElementById('boo-term-status-dot');
      if (dot) dot.classList.add('hidden');
    }
    if (!isRemote && typeof window.__booEmitTerminalDrawerState === 'function') {
      window.__booEmitTerminalDrawerState(!termCollapsed, termExpandedHeight, true);
    }
    setTimeout(() => { if (cmView) cmView.requestMeasure(); }, 60);
  };

  window.applyRemoteIdeTerminalState = function (payload) {
    if (!payload) return;
    const drawer = document.getElementById('boo-ide-terminal');
    const codeWin = document.getElementById('code-window');
    if (!drawer || termPoppedOut) return;
    let nextH = null;
    if (Number.isFinite(Number(payload.height_ratio)) && codeWin && codeWin.clientHeight >= 240) {
      nextH = Math.round(codeWin.clientHeight * Number(payload.height_ratio));
    } else if (Number.isFinite(Number(payload.height))) {
      nextH = Math.round(Number(payload.height));
    }
    if (nextH !== null) {
      const maxH = Math.max(220, Math.min(560, Math.floor((codeWin?.clientHeight || window.innerHeight || 600) * 0.72)));
      termExpandedHeight = Math.max(100, Math.min(maxH, nextH));
      drawer.style.height = `${termExpandedHeight}px`;
    }
    if (typeof payload.open === 'boolean') {
      window.toggleIdeTerminal(payload.open, { remote: true });
    } else if (cmView) {
      cmView.requestMeasure();
    }
  };

  window.markIdeTerminalActivity = function (isError) {
    const dot = document.getElementById('boo-term-status-dot');
    if (!dot || !termCollapsed) return;
    dot.classList.remove('hidden');
    dot.classList.toggle('is-error', Boolean(isError));
  };

  window.toggleCodeLineWrap = function () {
    isLineWrapping = !isLineWrapping;
    const cm = window.BooCM6;
    if (cmView && cm && wrapCompartment) {
      cmView.dispatch({
        effects: wrapCompartment.reconfigure(isLineWrapping ? cm.EditorView.lineWrapping : []),
      });
    }
    window.booToast?.(isLineWrapping ? 'Перенос строк включён' : 'Перенос строк выключен', 'info');
  };

  window.downloadActiveCodeFile = function () {
    const name = (typeof window.getActiveEditorFileName === 'function' ? window.getActiveEditorFileName() : 'main.py') || 'main.py';
    const content = window.BooCodeEditor?.getValue?.() ?? '';
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 500);
  };

  window.triggerUploadCodeFile = function () {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.txt,.py,.csv';
    input.onchange = () => {
      const file = input.files?.[0];
      if (!file) return;
      if (file.size > MAX_DROP_BYTES) {
        window.booToast?.(`Файл ${file.name} больше 5 MB`, 'warning');
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        window.addVirtualFSFile?.(file.name, String(reader.result ?? ''), { open: true });
      };
      reader.readAsText(file, 'utf-8');
    };
    input.click();
  };

  window.clearActiveCodeFile = function () {
    const run = () => {
      window.BooCodeEditor?.setValue?.('');
      window.BooCodeEditor?.clearErrorLine?.();
      if (typeof window.onCodeEditorInput === 'function') window.onCodeEditorInput('');
      window.BooCodeEditor?.focus?.();
    };
    if (typeof window.booConfirm === 'function') {
      Promise.resolve(window.booConfirm('Очистить содержимое активного файла?')).then((ok) => {
        if (ok) run();
      }).catch(() => {});
    } else {
      run();
    }
  };

  window.switchIdeTerminalTab = function (tab) {
    termActiveTab = tab === 'stdin' ? 'stdin' : 'output';
    document.querySelectorAll('#boo-ide-terminal .boo-ide-term-tab').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.ideTab === termActiveTab);
    });
    document.getElementById('boo-ide-pane-output')?.classList.toggle('hidden', termActiveTab !== 'output');
    document.getElementById('boo-ide-pane-stdin')?.classList.toggle('hidden', termActiveTab !== 'stdin');
    if (termCollapsed) window.toggleIdeTerminal(true);
    if (termActiveTab === 'stdin') {
      document.getElementById('boo-inline-stdin')?.focus();
    }
  };

  window.clearIdeTerminalOutput = function () {
    const node = document.getElementById('terminal-console-output');
    if (node) node.innerHTML = '<div class="text-slate-400 text-[11px]">Вывод очищен</div>';
    const badge = document.getElementById('boo-ide-exit-badge');
    if (badge) badge.textContent = 'Готов';
  };

  window.copyIdeTerminalOutput = function () {
    const node = document.getElementById('terminal-console-output');
    const txt = node ? node.innerText || '' : '';
    if (!txt.trim()) return;
    navigator.clipboard?.writeText(txt).then(() => {
      window.booToast?.('Вывод скопирован', 'success');
    }).catch(() => {});
  };

  window.toggleIdeTerminalPopout = function () {
    const drawer = document.getElementById('boo-ide-terminal');
    const termWin = document.getElementById('terminal-window');
    const consoleNode = document.getElementById('terminal-console-output');
    const dockedPane = document.getElementById('boo-ide-pane-output');
    const floatHost = document.getElementById('terminal-tab-output');
    if (!drawer || !termWin || !consoleNode) return;

    if (!termPoppedOut) {
      termPoppedOut = true;
      drawer.classList.add('is-popped-out');
      termWin.classList.remove('is-docked-in-code');
      if (floatHost) floatHost.appendChild(consoleNode);
      if (typeof window.openWindow === 'function') window.openWindow('terminal-window');
    } else {
      termPoppedOut = false;
      termWin.classList.add('is-docked-in-code');
      drawer.classList.remove('is-popped-out');
      if (dockedPane) dockedPane.appendChild(consoleNode);
      window.toggleIdeTerminal(true);
    }
    if (cmView) cmView.requestMeasure();
  };

  // ------------------------------------------------------------------
  // DRAG & DROP (.txt / .py / .csv) INTO #code-window
  // ------------------------------------------------------------------
  function bindDragAndDrop() {
    const codeWin = document.getElementById('code-window');
    if (!codeWin || codeWin.dataset.booDndBound === '1') return;
    codeWin.dataset.booDndBound = '1';

    let overlay = document.getElementById('boo-code-drop-overlay');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'boo-code-drop-overlay';
      overlay.innerHTML = `
        <i class="ph-bold ph-upload-simple text-3xl"></i>
        <div class="text-sm font-black">Отпустите, чтобы добавить файл в проект</div>
        <div class="text-[11px] font-semibold opacity-75">Поддерживаются .txt, .py, .csv до 5 MB</div>
      `;
      codeWin.appendChild(overlay);
    }

    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');

    codeWin.addEventListener('dragenter', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
      dragDepth += 1;
      codeWin.classList.add('is-file-dragover');
    });
    codeWin.addEventListener('dragover', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
    });
    codeWin.addEventListener('dragleave', (e) => {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) codeWin.classList.remove('is-file-dragover');
    });
    codeWin.addEventListener('drop', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
      dragDepth = 0;
      codeWin.classList.remove('is-file-dragover');
      const files = Array.from(e.dataTransfer.files || []);
      for (const file of files) {
        const name = String(file.name || '').trim();
        const lower = name.toLowerCase();
        if (!ALLOWED_EXTS.some((ext) => lower.endsWith(ext))) {
          window.booToast?.(`Файл ${name}: допустимы только .txt, .py, .csv`, 'warning');
          continue;
        }
        if (file.size > MAX_DROP_BYTES) {
          window.booToast?.(`Файл ${name} больше 5 MB`, 'warning');
          continue;
        }
        const reader = new FileReader();
        reader.onload = () => {
          const content = String(reader.result ?? '');
          if (typeof window.addVirtualFSFile === 'function') {
            window.addVirtualFSFile(name, content, { open: true });
          } else {
            window.booToast?.(`Файл ${name} загружен`, 'success');
          }
        };
        reader.readAsText(file, 'utf-8');
      }
    });
  }

  // ------------------------------------------------------------------
  // LIVE COLLABORATION: REMOTE CURSORS, LINE PING & CODE CARD EXPORT
  // ------------------------------------------------------------------
  const remoteCursorsMap = new Map();
  let lastCursorEmitAt = 0;
  let pendingCursorTimer = null;
  let cursorPruneTimer = null;
  let linePingClearTimer = null;
  const REMOTE_CURSOR_TTL_MS = 12000;
  const REMOTE_CURSOR_LABEL_TTL_MS = 1400;
  const LINE_PING_TTL_MS = 2600;

  function activeRoomContext() {
    const cfg = window.trainerOsConfig || {};
    const fileName = (typeof window.getActiveEditorFileName === 'function' ? window.getActiveEditorFileName() : 'main.py') || 'main.py';
    const pageId = window.activeLessonPageId || window.BooCanvasOverlay?.getActivePageId?.() || 'page_1';
    return {
      roomMode: Boolean(cfg.room_mode),
      lessonId: Number(cfg.lesson_id || 0),
      userId: Number(cfg.user_id || 0),
      pageId: String(pageId),
      fileName: String(fileName),
    };
  }

  function updateRemotePresenceBadge(visible) {
    const container = document.getElementById('editor-canvas-container') || document.getElementById('boo-cm6-host')?.parentElement;
    if (!container) return;
    let badge = document.getElementById('boo-remote-presence-badge');
    if (!visible || !visible.length) {
      if (badge) badge.hidden = true;
      return;
    }
    if (!badge) {
      badge = document.createElement('div');
      badge.id = 'boo-remote-presence-badge';
      badge.className = 'boo-remote-presence-badge';
      badge.setAttribute('aria-live', 'polite');
      if (getComputedStyle(container).position === 'static') {
        container.style.position = 'relative';
      }
      container.appendChild(badge);
    }
    const cur = visible[visible.length - 1];
    badge.innerHTML = '';
    const dot = document.createElement('span');
    dot.className = 'boo-remote-presence-dot';
    dot.style.backgroundColor = cur.color || '#5B4CE6';
    const label = document.createElement('span');
    label.textContent = cur.name || 'Участник';
    badge.appendChild(dot);
    badge.appendChild(label);
    badge.hidden = false;
  }

  function flushRemoteCursorsToCM6() {
    const cm = window.BooCM6;
    if (!cmView || !cm || !cm.setRemoteCursorsEffect) return;
    const ctx = activeRoomContext();
    const normPage = (p) => String(p || 'page_1').trim().replace(/-/g, '_');
    const normFile = (f) => String(f || 'main.py').trim().toLowerCase();
    const now = Date.now();
    const visible = [];
    for (const [uid, entry] of remoteCursorsMap.entries()) {
      const age = now - entry.updatedAt;
      if (!entry || age > REMOTE_CURSOR_TTL_MS) {
        remoteCursorsMap.delete(uid);
        continue;
      }
      if (normPage(entry.page_id) !== normPage(ctx.pageId) || normFile(entry.file_name) !== normFile(ctx.fileName)) continue;
      visible.push({
        user_id: uid,
        name: entry.name,
        color: entry.color,
        anchor: entry.anchor,
        head: entry.head,
      });
    }
    cmView.dispatch({ effects: cm.setRemoteCursorsEffect.of(visible) });
    updateRemotePresenceBadge(visible);
    if (cursorPruneTimer) {
      clearTimeout(cursorPruneTimer);
      cursorPruneTimer = null;
    }
    if (remoteCursorsMap.size > 0) {
      cursorPruneTimer = setTimeout(flushRemoteCursorsToCM6, 3000);
    }
  }

  function applyRemoteCursor(payload) {
    if (!payload) return;
    const ctx = activeRoomContext();
    if (!ctx.roomMode) return;
    const ctrl = window.boostudyLessonControl?.getControl?.() || {};
    if (ctrl.code_sync === false) {
      clearRemoteCursors();
      return;
    }
    const uid = String(payload.user_id || '');
    if (!uid || Number(uid) === ctx.userId) return;
    if (payload.hidden) {
      remoteCursorsMap.delete(uid);
      flushRemoteCursorsToCM6();
      return;
    }
    const anchor = Number.isFinite(Number(payload.anchor))
      ? Number(payload.anchor)
      : Number(payload.cursor?.start ?? 0);
    const head = Number.isFinite(Number(payload.head))
      ? Number(payload.head)
      : Number(payload.cursor?.end ?? anchor);
    if (anchor < 0 || head < 0) {
      remoteCursorsMap.delete(uid);
      flushRemoteCursorsToCM6();
      return;
    }
    const prev = remoteCursorsMap.get(uid);
    const doc = cmView?.state?.doc;
    const headLine = doc ? doc.lineAt(Math.max(0, Math.min(head, doc.length))).number : head;
    const movedLine = !prev || prev.headLine !== headLine || prev.file_name !== String(payload.file_name || 'main.py');
    const now = Date.now();
    remoteCursorsMap.set(uid, {
      name: String(payload.name || 'Участник').slice(0, 24),
      color: String(payload.color || '#5B4CE6'),
      page_id: String(payload.page_id || ctx.pageId),
      file_name: String(payload.file_name || 'main.py'),
      anchor,
      head,
      headLine,
      updatedAt: now,
      labelVisibleUntil: movedLine ? now + REMOTE_CURSOR_LABEL_TTL_MS : (prev?.labelVisibleUntil || 0),
    });
    flushRemoteCursorsToCM6();
  }

  function clearRemoteCursors(userId) {
    if (userId !== undefined && userId !== null) {
      remoteCursorsMap.delete(String(userId));
    } else {
      remoteCursorsMap.clear();
    }
    flushRemoteCursorsToCM6();
  }

  function emitLocalCursorNow(view, isFinal = false) {
    const ctx = activeRoomContext();
    if (!ctx.roomMode || !ctx.lessonId) return;
    const socket = window.boostudyLessonSocket;
    if (!socket || !socket.connected) return;
    const ctrl = window.boostudyLessonControl?.getControl?.() || {};
    if (ctrl.code_sync === false) return;
    const sel = view.state.selection.main;
    lastCursorEmitAt = Date.now();
    socket.emit('lesson_code_cursor', {
      lesson_id: ctx.lessonId,
      page_id: ctx.pageId,
      file_name: ctx.fileName,
      anchor: sel.anchor,
      head: sel.head,
      start: Math.min(sel.anchor, sel.head),
      end: Math.max(sel.anchor, sel.head),
      final: Boolean(isFinal),
    });
  }

  function scheduleEmitLocalCursor(view) {
    const elapsed = Date.now() - lastCursorEmitAt;
    if (elapsed >= 40) {
      if (pendingCursorTimer) {
        clearTimeout(pendingCursorTimer);
        pendingCursorTimer = null;
      }
      emitLocalCursorNow(view, false);
      return;
    }
    if (pendingCursorTimer) return;
    pendingCursorTimer = setTimeout(() => {
      pendingCursorTimer = null;
      if (cmView) emitLocalCursorNow(cmView, true);
    }, 40 - elapsed);
  }

  // Immediately flush final selection on mouse/touch release (never dropped by server throttle)
  let pointerSelectingInCM = false;
  document.addEventListener('pointerdown', (e) => {
    if (!cmView || !cmView.dom) return;
    if (cmView.dom.contains(e.target)) {
      pointerSelectingInCM = true;
    }
  }, true);
  (typeof window.addEventListener === 'function' ? window : document).addEventListener('pointerup', () => {
    if (!cmView) return;
    const shouldFlush = pointerSelectingInCM || (cmView.dom && (cmView.dom.contains(document.activeElement) || cmView.dom.matches(':hover')));
    pointerSelectingInCM = false;
    if (shouldFlush) {
      setTimeout(() => { if (cmView) emitLocalCursorNow(cmView, true); }, 0);
    }
  }, { passive: true });

  function applyLinePing(payload) {
    const cm = window.BooCM6;
    if (!payload || !cmView || !cm || !cm.setLinePingEffect) return;
    const ctx = activeRoomContext();
    const targetFile = String(payload.file_name || 'main.py');
    const targetPage = String(payload.page_id || ctx.pageId);
    const line = Math.max(1, Number(payload.line) || 1);
    const name = String(payload.name || 'Участник').slice(0, 24);
    const color = String(payload.color || '#D97706');

    if (targetFile !== ctx.fileName || targetPage !== ctx.pageId) {
      // Softly dot-mark another open VFS tab instead of disrupting input
      document.querySelectorAll('#editor-tabs-list .editor-tab').forEach((tab) => {
        const tName = tab.dataset.file || tab.textContent?.trim() || '';
        if (tName === targetFile) {
          tab.dataset.ping = '1';
          setTimeout(() => { delete tab.dataset.ping; }, LINE_PING_TTL_MS + 1000);
        }
      });
      return;
    }

    const clamped = Math.min(line, cmView.state.doc.lines);
    cmView.dispatch({ effects: cm.setLinePingEffect.of({ line: clamped, name, color }) });

    // Scroll into view for recipient if off-screen
    if (!payload.localOnly && Number(payload.user_id) !== ctx.userId) {
      const ln = cmView.state.doc.line(clamped);
      cmView.dispatch({ effects: cm.EditorView.scrollIntoView(ln.from, { y: 'center' }) });
    }
    if (linePingClearTimer) clearTimeout(linePingClearTimer);
    linePingClearTimer = setTimeout(() => {
      if (cmView && cm.setLinePingEffect) {
        cmView.dispatch({ effects: cm.setLinePingEffect.of(null) });
      }
    }, LINE_PING_TTL_MS);
  }

  function emitLocalLinePing(lineNum) {
    const ctx = activeRoomContext();
    if (!ctx.roomMode || !ctx.lessonId) return;
    const cfg = window.trainerOsConfig || {};
    const myName = cfg.user_name || cfg.display_name || (window.state?.role === 'teacher' ? 'Преподаватель' : 'Вы');
    applyLinePing({
      lesson_id: ctx.lessonId,
      page_id: ctx.pageId,
      file_name: ctx.fileName,
      line: lineNum,
      user_id: ctx.userId,
      name: myName,
      color: '#D97706',
      localOnly: true,
    });
    const socket = window.boostudyLessonSocket;
    if (socket && socket.connected) {
      socket.emit('lesson_code_line_ping', {
        lesson_id: ctx.lessonId,
        page_id: ctx.pageId,
        file_name: ctx.fileName,
        line: lineNum,
      });
    }
  }

  // Minimal accurate Python tokenizer for HiDPI syntax-highlighted board cards
  const PY_KEYWORDS = new Set([
    'def', 'return', 'for', 'in', 'while', 'if', 'elif', 'else', 'and', 'or', 'not',
    'import', 'from', 'as', 'with', 'class', 'try', 'except', 'finally', 'raise',
    'pass', 'break', 'continue', 'lambda', 'yield', 'global', 'nonlocal', 'assert',
    'del', 'is', 'async', 'await', 'match', 'case',
  ]);
  const PY_LITERALS = new Set(['True', 'False', 'None']);
  const PY_BUILTINS = new Set([
    'print', 'input', 'range', 'len', 'sum', 'min', 'max', 'abs', 'int', 'float',
    'str', 'list', 'dict', 'set', 'tuple', 'sorted', 'reversed', 'enumerate', 'zip',
    'map', 'filter', 'any', 'all', 'bin', 'oct', 'hex', 'ord', 'chr', 'open', 'pow', 'round',
  ]);

  function tokenizePythonLine(line, isDark) {
    const colors = isDark
      ? { kw: '#A78BFA', str: '#6EE7B7', com: '#64748B', num: '#FDBA74', fn: '#7DD3FC', lit: '#FDBA74', text: '#E2E8F0', op: '#94A3B8' }
      : { kw: '#5B4CE6', str: '#1F7A4C', com: '#8B95A7', num: '#C05621', fn: '#2563EB', lit: '#C05621', text: '#1E2433', op: '#475569' };
    const tokens = [];
    const re = /(#.*$)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(\b\d+(?:\.\d+)?\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)|([+\-*/%=<>!&|^~:;,()\[\]{}]+)/g;
    let lastIdx = 0;
    let m;
    while ((m = re.exec(line)) !== null) {
      if (m.index > lastIdx) {
        tokens.push({ text: line.slice(lastIdx, m.index), color: colors.text });
      }
      if (m[1]) {
        tokens.push({ text: m[1], color: colors.com, italic: true });
      } else if (m[2]) {
        tokens.push({ text: m[2], color: colors.str });
      } else if (m[3]) {
        tokens.push({ text: m[3], color: colors.num });
      } else if (m[4]) {
        const w = m[4];
        if (PY_KEYWORDS.has(w)) tokens.push({ text: w, color: colors.kw, bold: true });
        else if (PY_LITERALS.has(w)) tokens.push({ text: w, color: colors.lit });
        else if (PY_BUILTINS.has(w) && line[re.lastIndex] === '(') tokens.push({ text: w, color: colors.fn });
        else tokens.push({ text: w, color: colors.text });
      } else if (m[5]) {
        tokens.push({ text: m[5], color: colors.op });
      }
      lastIdx = re.lastIndex;
    }
    if (lastIdx < line.length) {
      tokens.push({ text: line.slice(lastIdx), color: colors.text });
    }
    return tokens;
  }

  function renderCodeCardPng(codeText, fileName, startLine, isDark) {
    const MAX_LINES = 60;
    let lines = String(codeText || '').replace(/\r\n/g, '\n').split('\n');
    let omitted = 0;
    if (lines.length > MAX_LINES) {
      omitted = lines.length - MAX_LINES;
      lines = lines.slice(0, MAX_LINES);
      lines.push(`# ... (ещё ${omitted} строк)`);
    }
    const endLine = startLine + lines.length - 1 - (omitted ? 1 : 0);
    const scale = 2;
    const fontSize = 14;
    const lineHeight = 22;
    const headerH = 36;
    const padX = 16;
    const padY = 12;
    const maxLineChars = Math.max(24, ...lines.map((l) => l.length));
    const gutterW = Math.max(38, String(startLine + lines.length).length * 9 + 20);
    const charW = 8.4;
    const logicalW = Math.max(320, Math.min(960, Math.round(gutterW + padX * 2 + maxLineChars * charW + 18)));
    const logicalH = headerH + padY * 2 + lines.length * lineHeight;

    const canvas = document.createElement('canvas');
    canvas.width = logicalW * scale;
    canvas.height = logicalH * scale;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    ctx.scale(scale, scale);

    const bg = isDark ? '#11141C' : '#FFFFFF';
    const headerBg = isDark ? '#161A24' : '#F4F6FA';
    const gutterBg = isDark ? '#151923' : '#F5F7FA';
    const border = isDark ? 'rgba(255,255,255,0.14)' : 'rgba(15,23,42,0.12)';
    const divider = isDark ? 'rgba(255,255,255,0.08)' : 'rgba(15,23,42,0.08)';
    const titleColor = isDark ? '#E2E8F0' : '#1E2433';
    const mutedColor = isDark ? '#8B95A7' : '#64748B';
    const numColor = isDark ? '#4B5568' : '#9AA4B2';
    const r = 12;

    const drawRoundRect = (x, y, w, h, rad) => {
      ctx.beginPath();
      ctx.moveTo(x + rad, y);
      ctx.lineTo(x + w - rad, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
      ctx.lineTo(x + w, y + h - rad);
      ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
      ctx.lineTo(x + rad, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
      ctx.lineTo(x, y + rad);
      ctx.quadraticCurveTo(x, y, x + rad, y);
      ctx.closePath();
    };

    ctx.save();
    drawRoundRect(0.5, 0.5, logicalW - 1, logicalH - 1, r);
    ctx.clip();

    // Main background + gutter + header
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, logicalW, logicalH);
    ctx.fillStyle = gutterBg;
    ctx.fillRect(0, headerH, gutterW, logicalH - headerH);
    ctx.fillStyle = headerBg;
    ctx.fillRect(0, 0, logicalW, headerH);

    // Subtle dividers
    ctx.strokeStyle = divider;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, headerH + 0.5);
    ctx.lineTo(logicalW, headerH + 0.5);
    ctx.moveTo(gutterW + 0.5, headerH);
    ctx.lineTo(gutterW + 0.5, logicalH);
    ctx.stroke();

    // Header label
    ctx.textBaseline = 'middle';
    ctx.font = "600 12.5px 'MonaspaceNeon', 'JetBrains Mono', ui-monospace, monospace";
    ctx.fillStyle = titleColor;
    const rangeLabel = startLine === endLine ? `стр. ${startLine}` : `стр. ${startLine}–${endLine}`;
    const title = `${fileName || 'main.py'}  ·  ${rangeLabel}`;
    ctx.fillText(title, 14, headerH / 2);

    ctx.font = "600 10.5px system-ui, -apple-system, 'Inter', sans-serif";
    ctx.fillStyle = mutedColor;
    ctx.textAlign = 'right';
    ctx.fillText('Python', logicalW - 14, headerH / 2);
    ctx.textAlign = 'left';

    // Code lines & syntax tokens
    lines.forEach((lineText, idx) => {
      const y = headerH + padY + idx * lineHeight + lineHeight / 2;
      ctx.font = "500 11.5px 'MonaspaceNeon', 'JetBrains Mono', ui-monospace, monospace";
      ctx.fillStyle = numColor;
      ctx.textAlign = 'right';
      ctx.fillText(String(startLine + idx), gutterW - 8, y);
      ctx.textAlign = 'left';

      let x = gutterW + 12;
      const tokens = tokenizePythonLine(lineText, isDark);
      for (const tok of tokens) {
        const style = tok.italic ? 'italic ' : '';
        const weight = tok.bold ? '600 ' : '400 ';
        ctx.font = `${style}${weight}${fontSize}px 'MonaspaceNeon', 'JetBrains Mono', ui-monospace, monospace`;
        ctx.fillStyle = tok.color;
        ctx.fillText(tok.text, x, y);
        x += ctx.measureText(tok.text).width;
      }
    });

    ctx.restore();

    drawRoundRect(0.5, 0.5, logicalW - 1, logicalH - 1, r);
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.stroke();

    return canvas.toDataURL('image/png');
  }

  function exportCodeToBoard(forceSelectionOnly = false) {
    const fileName = (typeof window.getActiveEditorFileName === 'function' ? window.getActiveEditorFileName() : 'main.py') || 'main.py';
    let text = '';
    let startLine = 1;
    if (cmView) {
      const sel = cmView.state.selection.main;
      if (!sel.empty) {
        const sLine = cmView.state.doc.lineAt(sel.from);
        const eLine = cmView.state.doc.lineAt(sel.to);
        startLine = sLine.number;
        text = cmView.state.doc.sliceString(sLine.from, eLine.to);
      } else if (forceSelectionOnly) {
        return false;
      } else {
        text = cmView.state.doc.toString();
      }
    } else {
      text = backingTextarea?.value || '';
    }
    if (!text.trim()) {
      window.booToast?.('Нечего переносить на доску — код пуст', 'warning');
      return false;
    }
    const dataUrl = renderCodeCardPng(text, fileName, startLine, currentIsDark);
    if (!dataUrl) {
      window.booToast?.('Не удалось подготовить карточку кода', 'error');
      return false;
    }
    const overlay = window.BooCanvasOverlay;
    if (overlay && typeof overlay.insertImageDataUrl === 'function') {
      overlay.insertImageDataUrl(dataUrl, `code_${fileName}.png`);
    } else if (overlay && typeof overlay.insertImageFromUrl === 'function') {
      overlay.insertImageFromUrl(dataUrl, `code_${fileName}.png`);
    } else {
      window.booToast?.('Доска сейчас недоступна', 'warning');
      return false;
    }
    hideSelectionBoardButton();
    window.booToast?.('Код добавлен на доску', 'success');
    return true;
  }

  let selectionBoardBtn = null;
  function ensureSelectionBoardButton() {
    const codeWin = document.getElementById('code-window');
    if (!codeWin) return null;
    if (selectionBoardBtn && selectionBoardBtn.isConnected) return selectionBoardBtn;
    const btn = document.createElement('button');
    btn.id = 'boo-selection-board-btn';
    btn.type = 'button';
    btn.className = 'boo-selection-board-btn hidden no-drag';
    btn.innerHTML = '<i class="ph-bold ph-chalkboard-simple" aria-hidden="true"></i> <span>На доску</span>';
    btn.title = 'Вставить выделенный код на доску';
    btn.addEventListener('mousedown', (e) => {
      e.preventDefault();
      e.stopPropagation();
    });
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      exportCodeToBoard(true);
    });
    codeWin.appendChild(btn);
    selectionBoardBtn = btn;
    return btn;
  }

  function hideSelectionBoardButton() {
    if (selectionBoardBtn) selectionBoardBtn.classList.add('hidden');
  }

  function updateSelectionBoardButton(view) {
    if (!view || !window.BooCanvasOverlay) {
      hideSelectionBoardButton();
      return;
    }
    const sel = view.state.selection.main;
    if (sel.empty) {
      hideSelectionBoardButton();
      return;
    }
    const selectedText = view.state.doc.sliceString(sel.from, sel.to);
    if (!selectedText.trim()) {
      hideSelectionBoardButton();
      return;
    }
    const btn = ensureSelectionBoardButton();
    const codeWin = document.getElementById('code-window');
    if (!btn || !codeWin) return;
    const coords = view.coordsAtPos(sel.to);
    if (!coords) {
      hideSelectionBoardButton();
      return;
    }
    const cwRect = codeWin.getBoundingClientRect();
    const top = Math.max(50, Math.min(cwRect.height - 62, coords.bottom - cwRect.top + 6));
    const left = Math.max(12, Math.min(cwRect.width - 118, coords.right - cwRect.left - 80));
    btn.style.top = `${Math.round(top)}px`;
    btn.style.left = `${Math.round(left)}px`;
    btn.classList.remove('hidden');
  }

  // ------------------------------------------------------------------
  // PUBLIC FACADE: window.BooCodeEditor
  // ------------------------------------------------------------------
  window.BooCodeEditor = {
    isActive: () => Boolean(cmView),
    getView: () => cmView,
    getValue: () => (cmView ? cmView.state.doc.toString() : (backingTextarea?.value || '')),
    setValue: (text, options) => setValueInternal(text, options),
    focus: () => {
      if (cmView) cmView.focus();
      else backingTextarea?.focus();
    },
    setFontSize: (px) => applyFontSize(px),
    getFontSize: () => currentFontSize,
    stepFontSize: (delta) => applyFontSize(currentFontSize + delta),
    setTheme: (mode) => applyTheme(mode === 'dark' || mode === true),
    isDark: () => currentIsDark,
    setReadOnly: (flag) => setReadOnlyInternal(flag),
    setLanguageByFilename: (name) => {
      const cm = window.BooCM6;
      if (cmView && cm && langCompartment) {
        cmView.dispatch({
          effects: langCompartment.reconfigure(makeLanguageExtension(cm, name)),
        });
      }
    },
    getCursorPos: () => {
      if (!cmView) return { line: 1, col: 1 };
      const pos = cmView.state.selection.main.head;
      const line = cmView.state.doc.lineAt(pos);
      return { line: line.number, col: pos - line.from + 1 };
    },
    goToLine: (lineNumber) => {
      if (!cmView) return;
      const n = Math.max(1, Math.min(Number(lineNumber) || 1, cmView.state.doc.lines));
      const ln = cmView.state.doc.line(n);
      cmView.dispatch({
        selection: { anchor: ln.from },
        scrollIntoView: true,
      });
      cmView.focus();
    },
    setErrorLine: (lineNumber, message) => {
      const cm = window.BooCM6;
      if (!cmView || !cm) return;
      const n = Number(lineNumber) || null;
      cmView.dispatch({
        effects: cm.setErrorLineEffect.of(n ? { line: n, message: message || 'Ошибка' } : null),
      });
    },
    clearErrorLine: () => {
      const cm = window.BooCM6;
      if (!cmView || !cm) return;
      cmView.dispatch({ effects: cm.setErrorLineEffect.of(null) });
    },
    setTraceLine: (lineNumber) => {
      const cm = window.BooCM6;
      if (!cmView || !cm) return;
      const n = Number(lineNumber) || null;
      cmView.dispatch({ effects: cm.setTraceLineEffect.of(n) });
      if (n && n >= 1 && n <= cmView.state.doc.lines) {
        const ln = cmView.state.doc.line(n);
        cmView.dispatch({ effects: cm.EditorView.scrollIntoView(ln.from, { y: 'center' }) });
      }
    },
    clearTraceLine: () => {
      const cm = window.BooCM6;
      if (!cmView || !cm) return;
      cmView.dispatch({ effects: cm.setTraceLineEffect.of(null) });
    },
    setAnnotationLines: (annotations) => {
      if (!cmView) return;
      const list = Array.isArray(annotations) ? annotations : [];
      const lineEls = cmView.dom.querySelectorAll('.cm-line');
      lineEls.forEach((el) => {
        el.classList.remove('boo-ann-line-private', 'boo-ann-line-student');
        el.removeAttribute('data-boo-ann-title');
      });
      const byLine = new Map();
      list.forEach((a) => {
        if (a && a.kind === 'code' && Number(a.line) >= 1) {
          const n = Number(a.line);
          const prev = byLine.get(n) || { private: false, student: false, texts: [] };
          if (a.visibility === 'student') prev.student = true;
          else prev.private = true;
          prev.texts.push(String(a.text || '').slice(0, 80));
          byLine.set(n, prev);
        }
      });
      byLine.forEach((meta, lineNum) => {
        try {
          if (lineNum > cmView.state.doc.lines) return;
          const pos = cmView.state.doc.line(lineNum).from;
          const domAt = cmView.domAtPos(pos);
          const node = domAt.node?.nodeType === 1 ? domAt.node : domAt.node?.parentElement;
          const lineEl = node?.closest?.('.cm-line');
          if (lineEl) {
            lineEl.classList.add(meta.private ? 'boo-ann-line-private' : 'boo-ann-line-student');
            lineEl.setAttribute('data-boo-ann-title', meta.texts.join(' | '));
          }
        } catch (_) {}
      });
    },
    undo: () => {
      const cm = window.BooCM6;
      if (cmView && cm) cm.undo(cmView);
    },
    redo: () => {
      const cm = window.BooCM6;
      if (cmView && cm) cm.redo(cmView);
    },
    toggleComment: () => {
      const cm = window.BooCM6;
      if (cmView && cm) cm.toggleComment(cmView);
    },
    isTerminalPoppedOut: () => termPoppedOut,
    isDockedRight: () => isDockedRight,
    applyRemoteCursor,
    clearRemoteCursors,
    applyLinePing,
    exportCodeToBoard,
    renderCodeCardPng,
    tokenizePythonLine,
    destroy: () => {
      if (cmView) {
        cmView.destroy();
        cmView = null;
      }
    },
    init: () => {
      const ok = mountCM6();
      ensureEmbeddedTerminal();
      ensureEnginePopover();
      const codeWin = document.getElementById('code-window');
      if (codeWin) {
        ensureDockHandle(codeWin);
        bindDragAndDrop();
      }
      updateDockButton();
      updateEngineSwitchUi();
      return ok;
    },
  };

  function autoInit() {
    let attempts = 0;
    const tryBoot = () => {
      attempts += 1;
      const ok = window.BooCodeEditor.init();
      if (!ok && attempts < 20) {
        setTimeout(tryBoot, 150);
      }
    };
    tryBoot();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', autoInit);
  } else {
    setTimeout(autoInit, 0);
  }
})();
