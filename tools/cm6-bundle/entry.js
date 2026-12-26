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
  WidgetType,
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
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.definitionKeyword], color: '#5B4CE6', fontWeight: '600' },
  { tag: [t.string, t.special(t.string), t.docString], color: '#1F7A4C' },
  { tag: [t.comment, t.lineComment, t.blockComment], color: '#8B95A7', fontStyle: 'italic' },
  { tag: [t.number, t.integer, t.float, t.bool, t.null], color: '#C05621', fontWeight: '500' },
  { tag: [t.function(t.variableName), t.function(t.propertyName)], color: '#2563EB', fontWeight: '500' },
  { tag: [t.className, t.typeName], color: '#6D28D9', fontWeight: '600' },
  { tag: [t.operator, t.compareOperator, t.arithmeticOperator, t.logicOperator], color: '#475569' },
  { tag: [t.variableName], color: '#1E2433' },
  { tag: [t.punctuation, t.bracket], color: '#64748B' },
  { tag: t.invalid, color: '#BE123C', textDecoration: 'underline wavy rgba(225, 29, 72, 0.7)' },
]);

const booDarkHighlight = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.definitionKeyword], color: '#A78BFA', fontWeight: '600' },
  { tag: [t.string, t.special(t.string), t.docString], color: '#6EE7B7' },
  { tag: [t.comment, t.lineComment, t.blockComment], color: '#64748B', fontStyle: 'italic' },
  { tag: [t.number, t.integer, t.float, t.bool, t.null], color: '#FDBA74', fontWeight: '500' },
  { tag: [t.function(t.variableName), t.function(t.propertyName)], color: '#7DD3FC', fontWeight: '500' },
  { tag: [t.className, t.typeName], color: '#C4B5FD', fontWeight: '600' },
  { tag: [t.operator, t.compareOperator, t.arithmeticOperator, t.logicOperator], color: '#94A3B8' },
  { tag: [t.variableName], color: '#E2E8F0' },
  { tag: [t.punctuation, t.bracket], color: '#94A3B8' },
  { tag: t.invalid, color: '#FDA4AF', textDecoration: 'underline wavy rgba(251, 113, 133, 0.75)' },
]);

function makeBaseTheme(isDark, fontSizePx = 14) {
  const bg = isDark ? '#11141C' : '#FFFFFF';
  const fg = isDark ? '#E2E8F0' : '#1E2433';
  const gutterBg = isDark ? '#151923' : '#F5F7FA';
  const gutterFg = isDark ? '#4B5568' : '#9AA4B2';
  const gutterBorder = isDark ? '1px solid rgba(255, 255, 255, 0.08)' : '1px solid rgba(15, 23, 42, 0.08)';
  const activeLine = isDark ? 'rgba(129, 140, 248, 0.06)' : 'rgba(99, 102, 241, 0.038)';
  const activeGutterFg = isDark ? '#C7D2FE' : '#4338CA';
  const selBg = isDark ? 'rgba(129, 140, 248, 0.24)' : 'rgba(99, 102, 241, 0.14)';
  const caret = isDark ? '#C7D2FE' : '#5B4CE6';
  const panelBg = isDark ? '#161A24' : '#F4F6FA';
  const panelBorder = isDark ? 'rgba(255, 255, 255, 0.07)' : 'rgba(15, 23, 42, 0.07)';
  const inputBg = isDark ? '#11141C' : '#FFFFFF';
  const inputBorder = isDark ? 'rgba(255, 255, 255, 0.12)' : 'rgba(15, 23, 42, 0.12)';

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
      padding: '12px 0 36px 0',
      caretColor: caret,
    },
    '.cm-line': {
      padding: '0 16px 0 10px',
    },
    '.cm-cursor, .cm-dropCursor': {
      borderLeftColor: caret,
      borderLeftWidth: '1.75px',
    },
    '&.cm-focused': {
      outline: 'none',
    },
    '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
      backgroundColor: selBg,
    },
    /* Delicate visible gutter separation with compact horizontal rhythm */
    '.cm-gutters': {
      backgroundColor: gutterBg,
      color: gutterFg,
      borderRight: gutterBorder,
      paddingLeft: '0px',
      minWidth: '0px',
      userSelect: 'none',
      fontVariantNumeric: 'tabular-nums',
    },
    '.cm-lineNumbers .cm-gutterElement': {
      padding: '0 6px 0 10px',
      minWidth: '34px',
      fontSize: '0.84em',
      transition: 'color 140ms ease',
    },
    '.cm-activeLine': {
      backgroundColor: activeLine,
    },
    '.cm-activeLineGutter': {
      backgroundColor: activeLine,
      color: activeGutterFg,
      fontWeight: '600',
      borderLeft: 'none',
      boxShadow: 'none',
    },
    '.cm-lineNumbers .cm-activeLineGutter': {
      borderLeft: 'none',
      boxShadow: isDark ? 'inset 2px 0 0 #818CF8' : 'inset 2px 0 0 #5B4CE6',
    },
    '.cm-foldGutter': {
      width: '14px',
      minWidth: '14px',
    },
    '.cm-foldGutter .cm-activeLineGutter, .cm-boo-status-gutter .cm-activeLineGutter': {
      borderLeft: 'none',
      boxShadow: 'none',
    },
    '.cm-foldGutter .cm-gutterElement': {
      padding: '0',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      cursor: 'pointer',
      color: gutterFg,
      opacity: '0.24',
      transition: 'opacity 150ms cubic-bezier(0.2, 0, 0, 1)',
    },
    '.cm-gutters:hover .cm-foldGutter .cm-gutterElement': {
      opacity: '0.88',
    },
    /* Calm bracket highlight — zero harsh green boxes */
    '.cm-matchingBracket, &.cm-focused .cm-matchingBracket': {
      backgroundColor: isDark ? 'rgba(129, 140, 248, 0.22)' : 'rgba(99, 102, 241, 0.14)',
      outline: 'none',
      borderRadius: '3px',
      boxShadow: isDark ? 'inset 0 -1px 0 rgba(129, 140, 248, 0.55)' : 'inset 0 -1px 0 rgba(99, 102, 241, 0.45)',
    },
    '.cm-nonmatchingBracket': {
      backgroundColor: isDark ? 'rgba(251, 113, 133, 0.2)' : 'rgba(225, 29, 72, 0.12)',
      borderRadius: '3px',
    },
    '.cm-boo-error-line': {
      backgroundColor: isDark ? 'rgba(251, 113, 133, 0.13) !important' : 'rgba(244, 63, 94, 0.08) !important',
      boxShadow: isDark ? 'inset 2px 0 0 #FB7185' : 'inset 2px 0 0 #E11D48',
    },
    '.cm-boo-trace-line': {
      backgroundColor: isDark ? 'rgba(125, 211, 252, 0.13) !important' : 'rgba(14, 165, 233, 0.1) !important',
      boxShadow: isDark ? 'inset 2px 0 0 #7DD3FC' : 'inset 2px 0 0 #0284C7',
    },
    '.cm-boo-error-dot': {
      display: 'inline-block',
      width: '6px',
      height: '6px',
      borderRadius: '999px',
      backgroundColor: isDark ? '#FB7185' : '#E11D48',
    },
    '.cm-boo-trace-arrow': {
      color: isDark ? '#7DD3FC' : '#0284C7',
      fontWeight: '800',
      fontSize: '11px',
      lineHeight: '1',
    },
    '.cm-panels': {
      backgroundColor: panelBg,
      color: fg,
      borderTop: `1px solid ${panelBorder}`,
      borderBottom: `1px solid ${panelBorder}`,
      zIndex: '25',
    },
    '.cm-search': {
      padding: '7px 12px',
      fontSize: '12px',
      fontFamily: "system-ui, -apple-system, 'Inter', sans-serif",
      display: 'flex',
      flexWrap: 'wrap',
      gap: '6px',
      alignItems: 'center',
    },
    '.cm-search input.cm-textfield': {
      backgroundColor: inputBg,
      color: fg,
      border: `1px solid ${inputBorder}`,
      borderRadius: '7px',
      padding: '3px 8px',
      fontSize: '12px',
      outline: 'none',
    },
    '.cm-search input.cm-textfield:focus': {
      borderColor: '#6366F1',
      boxShadow: '0 0 0 2px rgba(99, 102, 241, 0.16)',
    },
    '.cm-search button.cm-button': {
      backgroundImage: 'none',
      backgroundColor: inputBg,
      color: fg,
      border: `1px solid ${inputBorder}`,
      borderRadius: '7px',
      padding: '3px 9px',
      fontSize: '11.5px',
      fontWeight: '600',
      cursor: 'pointer',
    },
    '.cm-search button.cm-button:hover': {
      borderColor: '#6366F1',
      color: isDark ? '#E0E7FF' : '#4338CA',
    },
    '.cm-search label': {
      fontSize: '11px',
      color: gutterFg,
      display: 'inline-flex',
      alignItems: 'center',
      gap: '3px',
    },
    '.cm-search button[name="close"]': {
      color: gutterFg,
      fontSize: '15px',
      padding: '0 5px',
      cursor: 'pointer',
    },
    '.cm-tooltip': {
      backgroundColor: isDark ? '#1A2030' : '#FFFFFF',
      color: fg,
      border: `1px solid ${inputBorder}`,
      borderRadius: '10px',
      boxShadow: isDark ? '0 14px 36px rgba(0, 0, 0, 0.45)' : '0 12px 32px rgba(15, 23, 42, 0.14)',
      overflow: 'hidden',
      zIndex: '120',
      fontFamily: "'MonaspaceNeon', 'JetBrains Mono', ui-monospace, monospace",
    },
    '.cm-tooltip-autocomplete > ul': {
      padding: '4px',
      maxHeight: '220px',
    },
    '.cm-tooltip-autocomplete > ul > li': {
      padding: '4px 10px',
      fontSize: '12px',
      borderRadius: '6px',
      display: 'flex',
      alignItems: 'center',
      gap: '6px',
    },
    '.cm-tooltip-autocomplete > ul > li[aria-selected]': {
      backgroundColor: isDark ? 'rgba(99, 102, 241, 0.34)' : '#EEF2FF',
      color: isDark ? '#FFFFFF' : '#312E81',
    },
    '.cm-completionIcon': {
      width: '14px',
      fontSize: '10px',
      fontWeight: '700',
      opacity: '0.85',
      textAlign: 'center',
    },
    '.cm-completionDetail': {
      fontSize: '10.5px',
      opacity: '0.6',
      marginLeft: 'auto',
    },
    '.cm-selectionMatch': {
      backgroundColor: isDark ? 'rgba(253, 186, 116, 0.16)' : 'rgba(250, 204, 21, 0.24)',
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
const setRemoteCursorsEffect = StateEffect.define();
const setLinePingEffect = StateEffect.define();

function booColorToRgba(color, alpha = 0.24) {
  const s = String(color || '').trim();
  const hex = s.match(/^#([0-9a-f]{6})([0-9a-f]{2})?$/i);
  if (hex) {
    const n = parseInt(hex[1], 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
  }
  const hex3 = s.match(/^#([0-9a-f]{3})([0-9a-f])?$/i);
  if (hex3) {
    const [r, g, b] = hex3[1].split('').map((c) => parseInt(c + c, 16));
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  const rgb = s.match(/^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)/i);
  if (rgb) {
    return `rgba(${Math.round(Number(rgb[1]))}, ${Math.round(Number(rgb[2]))}, ${Math.round(Number(rgb[3]))}, ${alpha})`;
  }
  const hsl = s.match(/^hsla?\(\s*([\d.]+)\s*,\s*([\d.]+)%\s*,\s*([\d.]+)%/i);
  if (hsl) {
    return `hsla(${hsl[1]}, ${hsl[2]}%, ${hsl[3]}%, ${alpha})`;
  }
  return `rgba(220, 38, 38, ${alpha})`;
}

class BooRemoteCaretWidget extends WidgetType {
  constructor(name, color) {
    super();
    this.name = String(name || 'Участник').slice(0, 24);
    this.color = String(color || '#5B4CE6');
  }
  eq(other) {
    return other.name === this.name && other.color === this.color;
  }
  toDOM() {
    // Clean caret ONLY — no floating name label overlapping lines above
    const wrap = document.createElement('span');
    wrap.className = 'cm-boo-remote-caret';
    wrap.style.borderLeftColor = this.color;
    wrap.style.setProperty('--boo-caret-color', this.color);
    wrap.setAttribute('aria-label', this.name);
    return wrap;
  }
  ignoreEvent() {
    return true;
  }
}

class BooLinePingLabelWidget extends WidgetType {
  constructor(name, color) {
    super();
    this.name = String(name || 'Участник').slice(0, 24);
    this.color = String(color || '#D97706');
  }
  eq(other) {
    return other.name === this.name && other.color === this.color;
  }
  toDOM() {
    const el = document.createElement('span');
    el.className = 'cm-boo-line-ping-label';
    el.style.color = this.color;
    el.textContent = `↑ ${this.name}`;
    return el;
  }
  ignoreEvent() {
    return true;
  }
}

const remoteCursorsField = StateField.define({
  create() {
    return { list: [], decos: Decoration.none };
  },
  update(state, tr) {
    let list = state.list;
    let changed = false;
    for (const eff of tr.effects) {
      if (eff.is(setRemoteCursorsEffect)) {
        list = Array.isArray(eff.value) ? eff.value : [];
        changed = true;
      }
    }
    if (!changed && tr.docChanged && list.length > 0) {
      list = list.map((cur) => {
        if (!cur) return cur;
        const a = Number(cur.anchor);
        const h = Number(cur.head);
        if (!Number.isFinite(a) || !Number.isFinite(h)) return cur;
        return {
          ...cur,
          anchor: tr.changes.mapPos(Math.max(0, Math.min(a, state.docLen ?? tr.startState.doc.length)), 1),
          head: tr.changes.mapPos(Math.max(0, Math.min(h, state.docLen ?? tr.startState.doc.length)), 1),
        };
      });
    }
    if (!changed && !tr.docChanged) return state;
    const docLen = tr.state.doc.length;
    const items = [];
    for (const cur of list) {
      if (!cur) continue;
      const rawAnchor = Number.isFinite(Number(cur.anchor))
        ? Number(cur.anchor)
        : (Number.isFinite(Number(cur.start)) ? Number(cur.start) : Number(cur.from));
      const rawHead = Number.isFinite(Number(cur.head))
        ? Number(cur.head)
        : (Number.isFinite(Number(cur.end)) ? Number(cur.end) : (Number.isFinite(Number(cur.to)) ? Number(cur.to) : rawAnchor));
      if (!Number.isFinite(rawAnchor) || !Number.isFinite(rawHead)) continue;
      const anchor = Math.max(0, Math.min(rawAnchor, docLen));
      const head = Math.max(0, Math.min(rawHead, docLen));
      const from = Math.min(anchor, head);
      const to = Math.max(anchor, head);
      const color = String(cur.color || '#DC2626');
      if (to > from) {
        const bgColor = booColorToRgba(color, 0.26);
        items.push({
          from,
          to,
          sortOrder: 0,
          deco: Decoration.mark({
            class: 'cm-boo-remote-sel cm-remote-selection',
            attributes: { style: `background-color: ${bgColor} !important;` },
          }),
        });
      }
      items.push({
        from: head,
        to: head,
        sortOrder: 1,
        deco: Decoration.widget({
          widget: new BooRemoteCaretWidget(cur.name, color),
          side: 1,
        }),
      });
    }
    items.sort((a, b) => a.from - b.from || a.sortOrder - b.sortOrder || a.to - b.to);
    const builder = new RangeSetBuilder();
    for (const it of items) {
      builder.add(it.from, it.to, it.deco);
    }
    return { list, docLen, decos: builder.finish() };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.decos),
});

const linePingField = StateField.define({
  create() {
    return { ping: null, decos: Decoration.none };
  },
  update(state, tr) {
    let ping = state.ping;
    let changed = false;
    for (const eff of tr.effects) {
      if (eff.is(setLinePingEffect)) {
        ping = eff.value || null;
        changed = true;
      }
    }
    if (!changed && !tr.docChanged) return state;
    const builder = new RangeSetBuilder();
    if (ping && ping.line >= 1 && ping.line <= tr.state.doc.lines) {
      const ln = tr.state.doc.line(ping.line);
      builder.add(ln.from, ln.from, Decoration.line({ class: 'cm-boo-line-ping' }));
      builder.add(
        ln.to,
        ln.to,
        Decoration.widget({
          widget: new BooLinePingLabelWidget(ping.name, ping.color),
          side: 1,
        }),
      );
    }
    return { ping, decos: builder.finish() };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.decos),
});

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
  remoteCursorsField,
  linePingField,
  setRemoteCursorsEffect,
  setLinePingEffect,
  booStatusGutter,
  booColorToRgba,
  version: '6.x-boostudy-3-v3291',
};
