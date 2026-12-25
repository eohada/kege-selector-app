import {
  EditorState,
  Compartment,
  StateEffect,
  StateField,
  RangeSetBuilder,
  Prec,
} from '@codemirror/state';
import {
  EditorView,
  keymap,
  lineNumbers,
  highlightActiveLine,
  highlightActiveLineGutter,
  drawSelection,
  dropCursor,
  rectangularSelection,
  crosshairCursor,
  highlightSpecialChars,
  Decoration,
  gutter,
  GutterMarker,
  placeholder as cmPlaceholder,
} from '@codemirror/view';
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
  undo,
  redo,
  toggleComment,
  moveLineUp,
  moveLineDown,
  copyLineDown,
  copyLineUp,
} from '@codemirror/commands';
import {
  indentUnit,
  indentOnInput,
  bracketMatching,
  foldGutter,
  foldKeymap,
  syntaxHighlighting,
  HighlightStyle,
  defaultHighlightStyle,
} from '@codemirror/language';
import { python } from '@codemirror/lang-python';
import {
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
} from '@codemirror/autocomplete';
import {
  search,
  searchKeymap,
  highlightSelectionMatches,
} from '@codemirror/search';
import { tags as t } from '@lezer/highlight';

const PYTHON_BUILTINS = [
  { label: 'print', type: 'function', info: 'Вывод значений в консоль' },
  { label: 'input', type: 'function', info: 'Чтение строки из stdin' },
  { label: 'range', type: 'function', info: 'Диапазон целых чисел' },
  { label: 'len', type: 'function', info: 'Длина объекта' },
  { label: 'sum', type: 'function', info: 'Сумма элементов' },
  { label: 'min', type: 'function', info: 'Минимум' },
  { label: 'max', type: 'function', info: 'Максимум' },
  { label: 'abs', type: 'function', info: 'Модуль числа' },
  { label: 'int', type: 'function', info: 'Преобразование к целому' },
  { label: 'float', type: 'function', info: 'Преобразование к дробному' },
  { label: 'str', type: 'function', info: 'Преобразование к строке' },
  { label: 'list', type: 'function', info: 'Список' },
  { label: 'dict', type: 'function', info: 'Словарь' },
  { label: 'set', type: 'function', info: 'Множество' },
  { label: 'tuple', type: 'function', info: 'Кортеж' },
  { label: 'sorted', type: 'function', info: 'Отсортированный список' },
  { label: 'reversed', type: 'function', info: 'Обратный итератор' },
  { label: 'enumerate', type: 'function', info: 'Пары (индекс, значение)' },
  { label: 'zip', type: 'function', info: 'Объединение последовательностей' },
  { label: 'map', type: 'function', info: 'Применить функцию ко всем элементам' },
  { label: 'filter', type: 'function', info: 'Фильтрация по условию' },
  { label: 'any', type: 'function', info: 'Истинно, если хотя бы один элемент истинен' },
  { label: 'all', type: 'function', info: 'Истинно, если все элементы истинны' },
  { label: 'bin', type: 'function', info: 'Двоичная запись числа' },
  { label: 'oct', type: 'function', info: 'Восьмеричная запись числа' },
  { label: 'hex', type: 'function', info: 'Шестнадцатеричная запись числа' },
  { label: 'ord', type: 'function', info: 'Код символа Unicode' },
  { label: 'chr', type: 'function', info: 'Символ по коду Unicode' },
  { label: 'open', type: 'function', info: 'Открыть файл (например open("27_A.txt"))' },
  { label: 'pow', type: 'function', info: 'Возведение в степень' },
  { label: 'round', type: 'function', info: 'Округление числа' },
  { label: 'divmod', type: 'function', info: 'Частное и остаток' },
  { label: 'bool', type: 'function', info: 'Логическое значение' },
  { label: 'isinstance', type: 'function', info: 'Проверка типа объекта' },
  { label: 'type', type: 'function', info: 'Тип объекта' },
  { label: 'readline', type: 'method', info: 'Прочитать строку из файла' },
  { label: 'readlines', type: 'method', info: 'Прочитать все строки файла' },
  { label: 'read', type: 'method', info: 'Прочитать файл целиком' },
  { label: 'split', type: 'method', info: 'Разбить строку на список' },
  { label: 'strip', type: 'method', info: 'Убрать пробелы и переводы строк' },
  { label: 'replace', type: 'method', info: 'Заменить подстроку' },
  { label: 'join', type: 'method', info: 'Склеить строки через разделитель' },
  { label: 'count', type: 'method', info: 'Количество вхождений' },
  { label: 'index', type: 'method', info: 'Индекс первого вхождения' },
  { label: 'find', type: 'method', info: 'Поиск подстроки (-1 если нет)' },
  { label: 'startswith', type: 'method', info: 'Начинается ли строка с...' },
  { label: 'endswith', type: 'method', info: 'Заканчивается ли строка на...' },
  { label: 'lower', type: 'method', info: 'В нижний регистр' },
  { label: 'upper', type: 'method', info: 'В верхний регистр' },
  { label: 'isdigit', type: 'method', info: 'Состоит ли из цифр' },
  { label: 'isalpha', type: 'method', info: 'Состоит ли из букв' },
  { label: 'append', type: 'method', info: 'Добавить элемент в конец списка' },
  { label: 'extend', type: 'method', info: 'Расширить список элементами' },
  { label: 'insert', type: 'method', info: 'Вставить элемент по индексу' },
  { label: 'pop', type: 'method', info: 'Удалить и вернуть элемент' },
  { label: 'remove', type: 'method', info: 'Удалить первое вхождение' },
  { label: 'sort', type: 'method', info: 'Сортировка списка на месте' },
  { label: 'reverse', type: 'method', info: 'Развернуть список на месте' },
  { label: 'copy', type: 'method', info: 'Поверхностная копия' },
  { label: 'clear', type: 'method', info: 'Очистить коллекцию' },
  { label: 'add', type: 'method', info: 'Добавить элемент в множество' },
  { label: 'keys', type: 'method', info: 'Ключи словаря' },
  { label: 'values', type: 'method', info: 'Значения словаря' },
  { label: 'items', type: 'method', info: 'Пары (ключ, значение)' },
  { label: 'get', type: 'method', info: 'Значение по ключу со значением по умолчанию' },
  { label: 'itertools', type: 'module', info: 'Комбинаторика: product, permutations, combinations' },
  { label: 'product', type: 'function', info: 'Декартово произведение' },
  { label: 'permutations', type: 'function', info: 'Перестановки' },
  { label: 'combinations', type: 'function', info: 'Сочетания' },
  { label: 'lru_cache', type: 'function', info: 'Мемоизация функции (functools)' },
  { label: 'fnmatch', type: 'module', info: 'Маски строк для задания 25' },
  { label: 'ipaddress', type: 'module', info: 'IP-сети для задания 13' },
  { label: 'True', type: 'keyword' },
  { label: 'False', type: 'keyword' },
  { label: 'None', type: 'keyword' },
  { label: 'def', type: 'keyword' },
  { label: 'return', type: 'keyword' },
  { label: 'for', type: 'keyword' },
  { label: 'while', type: 'keyword' },
  { label: 'if', type: 'keyword' },
  { label: 'elif', type: 'keyword' },
  { label: 'else', type: 'keyword' },
  { label: 'in', type: 'keyword' },
  { label: 'not', type: 'keyword' },
  { label: 'and', type: 'keyword' },
  { label: 'or', type: 'keyword' },
  { label: 'import', type: 'keyword' },
  { label: 'from', type: 'keyword' },
  { label: 'with', type: 'keyword' },
  { label: 'as', type: 'keyword' },
  { label: 'break', type: 'keyword' },
  { label: 'continue', type: 'keyword' },
  { label: 'pass', type: 'keyword' },
  { label: 'try', type: 'keyword' },
  { label: 'except', type: 'keyword' },
  { label: 'lambda', type: 'keyword' },
];

const BUILTIN_LABELS = new Set(PYTHON_BUILTINS.map((item) => item.label));

function booPythonCompletionSource(context) {
  const word = context.matchBefore(/[A-Za-z_][A-Za-z0-9_]*/);
  if (!word) return null;
  if (word.from === word.to && !context.explicit) return null;

  const docText = context.state.doc.toString();
  const localIds = new Set();
  const regex = /\b([A-Za-z_][A-Za-z0-9_]{1,})\b/g;
  let match;
  let scanned = 0;
  while ((match = regex.exec(docText)) !== null && scanned < 2000) {
    scanned += 1;
    const id = match[1];
    if (id !== word.text && !BUILTIN_LABELS.has(id)) {
      localIds.add(id);
    }
  }

  const options = [];
  for (const item of PYTHON_BUILTINS) {
    options.push(item);
  }
  for (const id of localIds) {
    options.push({ label: id, type: 'variable' });
  }

  return {
    from: word.from,
    options,
    validFor: /^[A-Za-z_][A-Za-z0-9_]*$/,
  };
}

const RUSSIAN_PHRASES = {
  'Find': 'Найти',
  'Replace': 'Заменить',
  'next': 'далее',
  'previous': 'назад',
  'all': 'все',
  'match case': 'регистр',
  'by word': 'слово',
  'regexp': 'regex',
  'replace': 'заменить',
  'replace all': 'заменить все',
  'close': 'закрыть',
  'Go to line': 'Перейти к строке',
  'go': 'перейти',
};

const booLightHighlight = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.definitionKeyword], color: '#4f46e5', fontWeight: '700' },
  { tag: [t.string, t.special(t.string), t.docString], color: '#047857' },
  { tag: [t.comment, t.lineComment, t.blockComment], color: '#64748b', fontStyle: 'italic' },
  { tag: [t.number, t.integer, t.float, t.bool, t.null], color: '#c2410c', fontWeight: '600' },
  { tag: [t.function(t.variableName), t.function(t.propertyName)], color: '#0369a1', fontWeight: '600' },
  { tag: [t.className, t.typeName], color: '#7c3aed', fontWeight: '700' },
  { tag: [t.operator, t.compareOperator, t.arithmeticOperator, t.logicOperator], color: '#334155' },
  { tag: [t.variableName], color: '#0f172a' },
  { tag: [t.punctuation, t.bracket], color: '#475569' },
  { tag: t.invalid, color: '#be123c', textDecoration: 'underline wavy #e11d48' },
]);

const booDarkHighlight = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.definitionKeyword], color: '#cba6f7', fontWeight: '700' },
  { tag: [t.string, t.special(t.string), t.docString], color: '#a6e3a1' },
  { tag: [t.comment, t.lineComment, t.blockComment], color: '#7f849c', fontStyle: 'italic' },
  { tag: [t.number, t.integer, t.float, t.bool, t.null], color: '#fab387', fontWeight: '600' },
  { tag: [t.function(t.variableName), t.function(t.propertyName)], color: '#89b4fa', fontWeight: '600' },
  { tag: [t.className, t.typeName], color: '#f9e2af', fontWeight: '700' },
  { tag: [t.operator, t.compareOperator, t.arithmeticOperator, t.logicOperator], color: '#89dceb' },
  { tag: [t.variableName], color: '#cdd6f4' },
  { tag: [t.punctuation, t.bracket], color: '#9399b2' },
  { tag: t.invalid, color: '#f38ba8', textDecoration: 'underline wavy #f38ba8' },
]);

function makeBaseTheme(isDark, fontSizePx = 14) {
  const bg = isDark ? '#1e1e2e' : '#fdfdfd';
  const fg = isDark ? '#cdd6f4' : '#0f172a';
  const gutterBg = isDark ? '#181825' : '#f8fafc';
  const gutterBorder = isDark ? '#313244' : '#e2e8f0';
  const gutterFg = isDark ? '#6c7086' : '#94a3b8';
  const activeLine = isDark ? 'rgba(137, 180, 250, 0.08)' : 'rgba(79, 70, 229, 0.05)';
  const activeGutterBg = isDark ? '#25263a' : '#eef2ff';
  const activeGutterFg = isDark ? '#cdd6f4' : '#4338ca';
  const selBg = isDark ? 'rgba(137, 180, 250, 0.25)' : 'rgba(79, 70, 229, 0.16)';
  const caret = isDark ? '#f5e0dc' : '#4f46e5';

  return EditorView.theme({
    '&': {
      height: '100%',
      backgroundColor: bg,
      color: fg,
      fontSize: `${fontSizePx}px`,
      fontFamily: "'MonaspaceNeon', 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
    },
    '.cm-scroller': {
      overflow: 'auto',
      lineHeight: '1.62',
      fontFamily: "'MonaspaceNeon', 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
    },
    '.cm-content': {
      padding: '14px 0 36px 0',
      caretColor: caret,
    },
    '.cm-line': {
      padding: '0 16px 0 12px',
    },
    '.cm-cursor, .cm-dropCursor': {
      borderLeftColor: caret,
      borderLeftWidth: '2px',
    },
    '&.cm-focused': {
      outline: 'none',
    },
    '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
      backgroundColor: selBg,
    },
    '.cm-gutters': {
      backgroundColor: gutterBg,
      color: gutterFg,
      borderRight: `1px solid ${gutterBorder}`,
      minWidth: '48px',
      userSelect: 'none',
    },
    '.cm-activeLine': {
      backgroundColor: activeLine,
    },
    '.cm-activeLineGutter': {
      backgroundColor: activeGutterBg,
      color: activeGutterFg,
      fontWeight: '700',
    },
    '.cm-foldGutter .cm-gutterElement': {
      padding: '0 4px',
      cursor: 'pointer',
      color: gutterFg,
    },
    '.cm-matchingBracket': {
      backgroundColor: isDark ? 'rgba(166, 227, 161, 0.22)' : 'rgba(16, 185, 129, 0.18)',
      outline: `1px solid ${isDark ? '#a6e3a1' : '#10b981'}`,
      borderRadius: '2px',
    },
    '.cm-boo-error-line': {
      backgroundColor: isDark ? 'rgba(243, 139, 168, 0.18) !important' : 'rgba(244, 63, 94, 0.12) !important',
      boxShadow: isDark ? 'inset 3px 0 0 #f38ba8' : 'inset 3px 0 0 #e11d48',
    },
    '.cm-boo-trace-line': {
      backgroundColor: isDark ? 'rgba(137, 220, 235, 0.18) !important' : 'rgba(6, 182, 212, 0.14) !important',
      boxShadow: isDark ? 'inset 3px 0 0 #89dceb' : 'inset 3px 0 0 #0891b2',
    },
    '.cm-boo-error-dot': {
      display: 'inline-block',
      width: '8px',
      height: '8px',
      borderRadius: '999px',
      backgroundColor: isDark ? '#f38ba8' : '#e11d48',
      boxShadow: isDark ? '0 0 0 2px rgba(243,139,168,0.28)' : '0 0 0 2px rgba(225,29,72,0.2)',
    },
    '.cm-boo-trace-arrow': {
      color: isDark ? '#89dceb' : '#0891b2',
      fontWeight: '900',
      fontSize: '11px',
      lineHeight: '1',
    },
    '.cm-panels': {
      backgroundColor: gutterBg,
      color: fg,
      borderTop: `1px solid ${gutterBorder}`,
      borderBottom: `1px solid ${gutterBorder}`,
    },
    '.cm-search': {
      padding: '6px 10px',
      fontSize: '12px',
      fontFamily: "system-ui, -apple-system, 'Inter', sans-serif",
      display: 'flex',
      flexWrap: 'wrap',
      gap: '6px',
      alignItems: 'center',
    },
    '.cm-search input, .cm-search button': {
      fontSize: '12px',
      borderRadius: '6px',
    },
    '.cm-tooltip': {
      backgroundColor: isDark ? '#1e1e2e' : '#ffffff',
      border: `1px solid ${gutterBorder}`,
      borderRadius: '10px',
      boxShadow: '0 10px 30px rgba(15, 23, 42, 0.18)',
      overflow: 'hidden',
    },
    '.cm-tooltip-autocomplete > ul > li': {
      padding: '4px 10px',
      fontSize: '12px',
    },
    '.cm-tooltip-autocomplete > ul > li[aria-selected]': {
      backgroundColor: isDark ? '#45475a' : '#4f46e5',
      color: '#ffffff',
    },
    '.cm-selectionMatch': {
      backgroundColor: isDark ? 'rgba(249, 226, 175, 0.18)' : 'rgba(250, 204, 21, 0.28)',
      borderRadius: '2px',
    },
  }, { dark: isDark });
}

class BooErrorDotMarker extends GutterMarker {
  constructor(message) {
    super();
    this.message = message || 'Ошибка';
  }
  toDOM() {
    const el = document.createElement('span');
    el.className = 'cm-boo-error-dot';
    el.title = this.message;
    return el;
  }
}

class BooTraceArrowMarker extends GutterMarker {
  toDOM() {
    const el = document.createElement('span');
    el.className = 'cm-boo-trace-arrow';
    el.textContent = '▸';
    el.title = 'Текущая строка выполнения';
    return el;
  }
}

const setErrorLineEffect = StateEffect.define();
const setTraceLineEffect = StateEffect.define();

const errorLineField = StateField.define({
  create() {
    return { line: null, message: '', decos: Decoration.none };
  },
  update(state, tr) {
    let { line, message } = state;
    if (line !== null && tr.docChanged) {
      // Clear error line automatically when user edits it
      let touched = false;
      const errLineInfo = tr.startState.doc.line(Math.min(Math.max(1, line), tr.startState.doc.lines));
      tr.changes.iterChangedRanges((fromA, toA) => {
        if (fromA <= errLineInfo.to && toA >= errLineInfo.from) {
          touched = true;
        }
      });
      if (touched) {
        line = null;
        message = '';
      }
    }
    for (const eff of tr.effects) {
      if (eff.is(setErrorLineEffect)) {
        line = eff.value ? Number(eff.value.line) || null : null;
        message = eff.value ? String(eff.value.message || '') : '';
      }
    }
    const builder = new RangeSetBuilder();
    if (line && line >= 1 && line <= tr.state.doc.lines) {
      const lineObj = tr.state.doc.line(line);
      builder.add(lineObj.from, lineObj.from, Decoration.line({ class: 'cm-boo-error-line' }));
    }
    return { line, message, decos: builder.finish() };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.decos),
});

const traceLineField = StateField.define({
  create() {
    return { line: null, decos: Decoration.none };
  },
  update(state, tr) {
    let { line } = state;
    for (const eff of tr.effects) {
      if (eff.is(setTraceLineEffect)) {
        line = eff.value ? Number(eff.value) || null : null;
      }
    }
    const builder = new RangeSetBuilder();
    if (line && line >= 1 && line <= tr.state.doc.lines) {
      const lineObj = tr.state.doc.line(line);
      builder.add(lineObj.from, lineObj.from, Decoration.line({ class: 'cm-boo-trace-line' }));
    }
    return { line, decos: builder.finish() };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.decos),
});

const booStatusGutter = gutter({
  class: 'cm-boo-status-gutter',
  markers: (view) => {
    const builder = new RangeSetBuilder();
    const errState = view.state.field(errorLineField, false);
    const traceState = view.state.field(traceLineField, false);
    const marks = [];
    if (errState?.line && errState.line >= 1 && errState.line <= view.state.doc.lines) {
      const ln = view.state.doc.line(errState.line);
      marks.push({ pos: ln.from, marker: new BooErrorDotMarker(errState.message) });
    }
    if (traceState?.line && traceState.line >= 1 && traceState.line <= view.state.doc.lines) {
      const ln = view.state.doc.line(traceState.line);
      if (!marks.some((m) => m.pos === ln.from)) {
        marks.push({ pos: ln.from, marker: new BooTraceArrowMarker() });
      }
    }
    marks.sort((a, b) => a.pos - b.pos);
    for (const m of marks) {
      builder.add(m.pos, m.pos, m.marker);
    }
    return builder.finish();
  },
  initialSpacer: () => new BooErrorDotMarker(''),
});

window.BooCM6 = {
  EditorState,
  EditorView,
  Compartment,
  StateEffect,
  StateField,
  RangeSetBuilder,
  Prec,
  keymap,
  lineNumbers,
  highlightActiveLine,
  highlightActiveLineGutter,
  drawSelection,
  dropCursor,
  rectangularSelection,
  crosshairCursor,
  highlightSpecialChars,
  Decoration,
  cmPlaceholder,
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
  undo,
  redo,
  toggleComment,
  moveLineUp,
  moveLineDown,
  copyLineDown,
  copyLineUp,
  indentUnit,
  indentOnInput,
  bracketMatching,
  foldGutter,
  foldKeymap,
  syntaxHighlighting,
  HighlightStyle,
  defaultHighlightStyle,
  python,
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
  search,
  searchKeymap,
  highlightSelectionMatches,
  booPythonCompletionSource,
  booLightHighlight,
  booDarkHighlight,
  makeBaseTheme,
  RUSSIAN_PHRASES,
  errorLineField,
  traceLineField,
  setErrorLineEffect,
  setTraceLineEffect,
  booStatusGutter,
  version: '6.x-boostudy-1',
};
