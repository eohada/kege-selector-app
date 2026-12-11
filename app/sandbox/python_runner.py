"""
Песочница Python для запуска кода ученика (ЕГЭ информатика).

Раннер в subprocess; файлы задания — в cwd. Доступны только: re, itertools, collections,
ipaddress, functools, math, sys (setrecursionlimit/getrecursionlimit), turtle; остальное через __import__ недоступно.
Turtle реализован headless-вектором: запуск кода никогда не открывает системное окно.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 65_536


def truncate_output_head_tail(text: str, max_chars: int = _MAX_OUTPUT_CHARS) -> str:
    """Truncate large stdout/stderr while preserving first and last lines within max_chars."""
    if not text or len(text) <= max_chars:
        return text or ""
    if max_chars <= 128:
        return text[:max_chars]
    total_chars = len(text)
    total_lines = text.count('\n') + 1
    head_budget = (max_chars - 160) // 2
    tail_budget = max_chars - 160 - head_budget
    head = text[:head_budget]
    if '\n' in head and head.rfind('\n') > 0:
        head = head[:head.rfind('\n') + 1]
    tail = text[-tail_budget:]
    if '\n' in tail:
        nl = tail.find('\n')
        if nl >= 0 and nl + 1 < len(tail):
            tail = tail[nl + 1:]
    shown_chars = len(head) + len(tail)
    shown_lines = (head.count('\n') + (1 if head and not head.endswith('\n') else 0)) + (
        tail.count('\n') + (1 if tail and not tail.endswith('\n') else 0)
    )
    omitted_chars = max(1, total_chars - shown_chars)
    omitted_lines = max(0, total_lines - shown_lines)
    marker = (
        f"\n... [вывод сокращён до {max_chars} симв.: пропущено {omitted_chars} симв."
        + (f" (~{omitted_lines} строк)" if total_lines > 2 and omitted_lines > 0 else "")
        + ", показаны начало и конец] ...\n"
    )
    if len(head) + len(marker) + len(tail) > max_chars:
        avail = max(0, max_chars - len(marker))
        head = head[: avail // 2]
        tail = tail[-(avail - len(head)) :] if avail > len(head) else ""
    return f"{head}{marker}{tail}"


# Строка кода для python -c: читает JSON с программой и пользовательским stdin.
# Лимиты рекурсии в _SysStub зашиты в раннер (см. setrecursionlimit).
PYTHON_RUNNER = r"""
import sys as _py_sys
import io
import json as _json
import os
import builtins as _builtins
import math as _math
import types as _types
from collections import deque as _collections_deque

_MAX_OUTPUT_CHARS = 65536


class _BoundedHeadTailTextIO:
    def __init__(self, max_chars=_MAX_OUTPUT_CHARS):
        self.max_chars = max_chars
        self.encoding = 'utf-8'
        self._head_limit = 31500
        self._tail_limit = 31500
        self._head_chunks = []
        self._head_len = 0
        self._tail_lines = _collections_deque()
        self._tail_chars = 0
        self._pending_tail = ''
        self._total_chars = 0
        self._total_lines = 0
        self._tail_dropped = False
        self._head_full = False

    def isatty(self):
        return False

    def writable(self):
        return True

    def flush(self):
        pass

    def _push_tail(self, text):
        if not text:
            return
        self._pending_tail += text
        parts = self._pending_tail.splitlines(True)
        if parts and not parts[-1].endswith('\n'):
            self._pending_tail = parts.pop()
        else:
            self._pending_tail = ''
        for line in parts:
            self._tail_lines.append(line)
            self._tail_chars += len(line)
        if len(self._pending_tail) > self._tail_limit:
            self._tail_lines.clear()
            self._tail_chars = 0
            self._pending_tail = self._pending_tail[-self._tail_limit:]
            self._tail_dropped = True
        while self._tail_chars + len(self._pending_tail) > self._tail_limit and self._tail_lines:
            popped = self._tail_lines.popleft()
            self._tail_chars -= len(popped)
            self._tail_dropped = True
            if not self._tail_lines and len(self._pending_tail) < self._tail_limit:
                rem = self._tail_limit - len(self._pending_tail)
                if rem > 0 and len(popped) > rem:
                    kept = popped[-rem:]
                    self._tail_lines.append(kept)
                    self._tail_chars += len(kept)
                    break

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        n = len(s)
        if n == 0:
            return 0
        self._total_chars += n
        self._total_lines += s.count('\n')
        if not self._head_full:
            if self._head_len + n <= self._head_limit:
                self._head_chunks.append(s)
                self._head_len += n
                return n
            take = self._head_limit - self._head_len
            if take > 0:
                self._head_chunks.append(s[:take])
                self._head_len += take
                rest = s[take:]
            else:
                rest = s
            self._head_full = True
            self._push_tail(rest)
            return n
        self._push_tail(s)
        return n

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def getvalue(self):
        head_raw = ''.join(self._head_chunks)
        tail_raw = ''.join(self._tail_lines) + self._pending_tail
        if not self._tail_dropped and self._total_chars <= self.max_chars:
            return head_raw + tail_raw
        if '\n' in head_raw:
            cut = head_raw.rfind('\n')
            if cut > 0:
                head_raw = head_raw[:cut + 1]
        if '\n' in tail_raw:
            nl = tail_raw.find('\n')
            if nl >= 0 and nl + 1 < len(tail_raw):
                tail_raw = tail_raw[nl + 1:]
        shown_chars = len(head_raw) + len(tail_raw)
        shown_lines = head_raw.count('\n') + tail_raw.count('\n')
        omitted_chars = max(1, self._total_chars - shown_chars)
        omitted_lines = max(0, self._total_lines - shown_lines)
        marker = (
            f"\n... [вывод сокращён до {self.max_chars} симв.: пропущено {omitted_chars} симв."
            + (f" (~{omitted_lines} строк)" if self._total_lines > 2 and omitted_lines > 0 else "")
            + ", показаны начало и конец] ...\n"
        )
        if len(head_raw) + len(marker) + len(tail_raw) > self.max_chars:
            budget = max(0, self.max_chars - len(marker))
            half = budget // 2
            if len(head_raw) > half:
                head_raw = head_raw[:half]
                if '\n' in head_raw and head_raw.rfind('\n') > 0:
                    head_raw = head_raw[:head_raw.rfind('\n') + 1]
            rem = max(0, budget - len(head_raw))
            if len(tail_raw) > rem:
                tail_raw = tail_raw[-rem:] if rem > 0 else ''
                if '\n' in tail_raw:
                    nl = tail_raw.find('\n')
                    if nl >= 0 and nl + 1 < len(tail_raw):
                        tail_raw = tail_raw[nl + 1:]
            shown_chars = len(head_raw) + len(tail_raw)
            omitted_chars = max(1, self._total_chars - shown_chars)
            marker = (
                f"\n... [вывод сокращён до {self.max_chars} симв.: пропущено {omitted_chars} симв."
                + (f" (~{omitted_lines} строк)" if self._total_lines > 2 and omitted_lines > 0 else "")
                + ", показаны начало и конец] ...\n"
            )
            if len(head_raw) + len(marker) + len(tail_raw) > self.max_chars:
                avail = max(0, self.max_chars - len(marker))
                head_raw = head_raw[: avail // 2]
                tail_raw = tail_raw[-(avail - len(head_raw)) :] if avail > len(head_raw) else ''
        return f"{head_raw}{marker}{tail_raw}"

_cwd = os.getcwd()
_cwd_real = os.path.realpath(_cwd)
_real_open = open
_real_sys = _py_sys
_readonly_paths = set()
_write_opened_paths = set()
_MAX_WRITE_FILES = 16

def _safe_open(path, mode='r', encoding=None, **kw):
    if not isinstance(path, (str, bytes, os.PathLike)):
        raise TypeError('Некорректный путь к файлу')
    path_str = os.fspath(path)
    if isinstance(path_str, bytes):
        path_str = path_str.decode('utf-8', errors='strict')
    if not path_str or '\x00' in path_str:
        raise ValueError('Некорректное имя файла')
    if not isinstance(mode, str) or not mode or any(ch not in 'rwaxbt+U' for ch in mode):
        raise ValueError(f'Некорректный режим открытия файла: {mode}')

    candidate = os.path.join(_cwd_real, path_str) if not os.path.isabs(path_str) else path_str
    abs_norm = os.path.abspath(candidate)
    if os.path.islink(abs_norm):
        raise PermissionError('Доступ к символическим ссылкам запрещён')
    abs_path = os.path.realpath(abs_norm)
    if abs_path != _cwd_real and not abs_path.startswith(_cwd_real + os.sep):
        raise PermissionError('Доступ к файлам за пределами рабочей директории запрещён')
    rel_name = os.path.relpath(abs_path, _cwd_real)
    if rel_name.startswith('.boostudy_') or os.path.basename(abs_path).startswith('.boostudy_'):
        raise PermissionError('Доступ к служебным файлам песочницы запрещён')

    is_write = any(c in mode for c in 'wax+')
    if is_write:
        if abs_path in _readonly_paths:
            raise PermissionError(
                f"Файл задания '{os.path.basename(path_str)}' доступен только для чтения; запишите результат в новый файл."
            )
        if abs_path not in _write_opened_paths and len(_write_opened_paths) >= _MAX_WRITE_FILES:
            raise OSError(f'Превышен лимит создаваемых файлов (макс. {_MAX_WRITE_FILES})')
        _write_opened_paths.add(abs_path)
        parent_dir = os.path.dirname(abs_path)
        if parent_dir and parent_dir != _cwd_real:
            os.makedirs(parent_dir, exist_ok=True)
        if 'x' in mode and os.path.exists(abs_path):
            raise FileExistsError(f"Файл уже существует: {path_str}")
        if 'b' in mode:
            return _real_open(abs_path, mode, **kw)
        return _real_open(abs_path, mode, encoding=encoding or 'utf-8', **kw)

    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Файл не найден: {path_str}")
    if 'b' in mode:
        return _real_open(abs_path, mode, **kw)
    return _real_open(abs_path, mode, encoding=encoding or 'utf-8', **kw)

class _SysStub:
    version = _real_sys.version
    version_info = _real_sys.version_info

    def setrecursionlimit(self, n):
        n = int(n)
        if n > 5000:
            n = 5000
        elif n < 100:
            n = 100
        _real_sys.setrecursionlimit(n)

    def getrecursionlimit(self):
        return _real_sys.getrecursionlimit()

    def __getattr__(self, name):
        raise AttributeError(f"в песочнице недоступно: sys.{name}")

_sys_stub = _SysStub()

# Allowed modules are loaded lazily via _safe_import on demand.

class _FakeTurtleModule(_types.SimpleNamespace):
    def __init__(self):
        super().__init__()
        self._lines = []
        self._dots = []
        self._bg = 'white'
        self._default = None
        self.Turtle = self._make_turtle_class()

    def _make_turtle_class(self):
        module = self
        class _FakeTurtle:
            def __init__(self):
                self.x = 0.0
                self.y = 0.0
                self.heading = 0.0
                self.down = True
                self.pen_color = 'black'
                self.pen_width = 2.0

            def _line_to(self, x, y):
                x = float(x)
                y = float(y)
                if self.down:
                    module._lines.append((self.x, self.y, x, y, self.pen_color, self.pen_width))
                self.x, self.y = x, y

            def forward(self, distance):
                rad = _math.radians(self.heading)
                self._line_to(self.x + _math.cos(rad) * float(distance), self.y + _math.sin(rad) * float(distance))
            fd = forward

            def backward(self, distance):
                self.forward(-float(distance))
            bk = backward
            back = backward

            def right(self, angle):
                self.heading -= float(angle)
            rt = right

            def left(self, angle):
                self.heading += float(angle)
            lt = left

            def penup(self):
                self.down = False
            pu = up = penup

            def pendown(self):
                self.down = True
            pd = down = pendown

            def goto(self, x, y=None):
                if y is None:
                    x, y = x
                self._line_to(x, y)
            setpos = setposition = goto

            def setx(self, x):
                self._line_to(x, self.y)

            def sety(self, y):
                self._line_to(self.x, y)

            def home(self):
                self._line_to(0, 0)
                self.heading = 0.0

            def setheading(self, angle):
                self.heading = float(angle)
            seth = setheading

            def position(self):
                return (self.x, self.y)
            pos = position

            def xcor(self):
                return self.x

            def ycor(self):
                return self.y

            def color(self, *args):
                if args:
                    self.pen_color = args[0]
                return (self.pen_color, self.pen_color)

            def pencolor(self, *args):
                if args:
                    self.pen_color = args[0]
                return self.pen_color

            def width(self, value=None):
                if value is not None:
                    self.pen_width = max(1.0, float(value))
                return self.pen_width
            pensize = width

            def speed(self, *_args, **_kwargs):
                return 0

            def dot(self, size=6, color=None):
                module._dots.append((self.x, self.y, float(size), color or self.pen_color))

            def circle(self, radius, extent=None, steps=None):
                radius = float(radius)
                extent = 360.0 if extent is None else float(extent)
                steps = int(steps or max(12, abs(extent) // 12))
                step = extent / max(1, steps)
                for _i in range(max(1, steps)):
                    self.left(step)
                    self.forward(2 * _math.pi * radius * abs(step) / 360.0)

            def hideturtle(self): pass
            def showturtle(self): pass
            def clear(self): module._lines.clear(); module._dots.clear()
            def reset(self): self.clear(); self.home()
        return _FakeTurtle

    def _get_default(self):
        if self._default is None:
            self._default = self.Turtle()
        return self._default

    def __getattr__(self, name):
        if name in {'forward', 'fd', 'backward', 'back', 'bk', 'right', 'rt', 'left', 'lt', 'penup', 'pu', 'up', 'pendown', 'pd', 'down', 'goto', 'setpos', 'setposition', 'setx', 'sety', 'home', 'setheading', 'seth', 'position', 'pos', 'xcor', 'ycor', 'color', 'pencolor', 'width', 'pensize', 'speed', 'dot', 'circle', 'hideturtle', 'showturtle', 'clear', 'reset'}:
            return getattr(self._get_default(), name)
        if name in {'done', 'mainloop', 'exitonclick', 'update'}:
            return lambda *_a, **_k: None
        if name == 'screensize':
            return lambda *_a, **_k: None
        if name == 'bgcolor':
            def _bg(*args):
                if args:
                    self._bg = args[0]
                return self._bg
            return _bg
        raise AttributeError(name)

    def _boostudy_export_svg(self, path):
        if not self._lines and not self._dots:
            return
        items = self._lines or [(0, 0, 1, 1, 'transparent', 1)]
        xs = [p for line in items for p in (line[0], line[2])]
        ys = [p for line in items for p in (line[1], line[3])]
        for x, y, size, _color in self._dots:
            xs.extend([x - size, x + size])
            ys.extend([y - size, y + size])
        pad = 24
        min_x, max_x = min(xs) - pad, max(xs) + pad
        min_y, max_y = min(ys) - pad, max(ys) + pad
        w, h = max(1, max_x - min_x), max(1, max_y - min_y)
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{min_x} {-max_y} {w} {h}" width="{int(w)}" height="{int(h)}">',
            f'<rect x="{min_x}" y="{-max_y}" width="{w}" height="{h}" fill="{self._bg}"/>',
        ]
        for x1, y1, x2, y2, color, width in self._lines:
            parts.append(f'<line x1="{x1}" y1="{-y1}" x2="{x2}" y2="{-y2}" stroke="{color}" stroke-width="{width}" stroke-linecap="round"/>')
        for x, y, size, color in self._dots:
            parts.append(f'<circle cx="{x}" cy="{-y}" r="{size / 2}" fill="{color}"/>')
        parts.append('</svg>')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(''.join(parts))

_turtle_instance = None

def _get_turtle():
    global _turtle_instance
    if _turtle_instance is None:
        _turtle_instance = _FakeTurtleModule()
    return _turtle_instance

_io_stub = _types.SimpleNamespace(
    StringIO=io.StringIO,
    BytesIO=io.BytesIO,
    TextIOWrapper=io.TextIOWrapper,
    BufferedReader=io.BufferedReader,
    BufferedWriter=io.BufferedWriter,
    DEFAULT_BUFFER_SIZE=io.DEFAULT_BUFFER_SIZE,
    SEEK_SET=io.SEEK_SET,
    SEEK_CUR=io.SEEK_CUR,
    SEEK_END=io.SEEK_END,
)

_ALLOWED_STDLIB_MAP = {
    're': 're',
    'itertools': 'itertools',
    'collections': 'collections',
    'collection': 'collections',
    'math': 'math',
    'fnmatch': 'fnmatch',
    'ipaddress': 'ipaddress',
    'functools': 'functools',
    'string': 'string',
    'csv': 'csv',
    'json': 'json',
    'random': 'random',
    'statistics': 'statistics',
    'decimal': 'decimal',
    'fractions': 'fractions',
    'bisect': 'bisect',
    'heapq': 'heapq',
    'copy': 'copy',
    'datetime': 'datetime',
    'operator': 'operator',
    'typing': 'typing',
}
_LOADED_MODULES = {
    'math': _math,
    'io': _io_stub,
    'sys': _sys_stub,
}
_real_import = _builtins.__import__

def _load_allowed_module(name):
    if name == 'turtle':
        return _get_turtle()
    if name in _LOADED_MODULES:
        return _LOADED_MODULES[name]
    target = _ALLOWED_STDLIB_MAP.get(name)
    if not target:
        return None
    mod = _real_import(target)
    _LOADED_MODULES[name] = mod
    _LOADED_MODULES[target] = mod
    return mod

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError('Относительные импорты недоступны в песочнице')
    root_name = name.split('.', 1)[0]
    mod = _load_allowed_module(name) or _load_allowed_module(root_name)
    if mod is None:
        raise ImportError(
            "Модуль '" + name + "' недоступен в песочнице. См. «Доступные библиотеки» в подсказке к редактору кода."
        )
    return mod

_payload = _json.loads(_py_sys.stdin.read())
if not isinstance(_payload, dict) or not isinstance(_payload.get('code'), str) or not isinstance(_payload.get('input', ''), str):
    raise ValueError('Некорректный запрос песочницы')
for _ro_name in (_payload.get('readonly_files') or []):
    if isinstance(_ro_name, str) and _ro_name:
        _readonly_paths.add(os.path.realpath(os.path.abspath(os.path.join(_cwd_real, _ro_name))))
code = _payload['code']
_py_sys.stdin = io.StringIO(_payload.get('input', ''))
out = _BoundedHeadTailTextIO(_MAX_OUTPUT_CHARS)
err = _BoundedHeadTailTextIO(_MAX_OUTPUT_CHARS)
_py_sys.stdout = out
_py_sys.stderr = err
try:
    safe_builtins = {
        'print': print, 'len': len, 'range': range, 'list': list, 'dict': dict, 'str': str,
        'int': int, 'float': float, 'sum': sum, 'min': min, 'max': max, 'abs': abs,
        'sorted': sorted, 'map': map, 'filter': filter, 'zip': zip, 'enumerate': enumerate,
        'tuple': tuple, 'set': set, 'frozenset': frozenset, 'bool': bool, 'True': True,
        'False': False, 'None': None, 'round': round, 'repr': repr, 'ascii': ascii,
        'any': any, 'all': all, 'open': _safe_open, 'input': input, '__import__': _safe_import,
        'type': type, 'isinstance': isinstance, 'issubclass': issubclass, 'chr': chr, 'ord': ord,
        'hex': hex, 'bin': bin, 'pow': pow, 'reversed': reversed, 'bytes': bytes, 'bytearray': bytearray,
        'format': format, 'hash': hash, 'id': id, 'object': object, 'slice': slice, 'complex': complex,
        'divmod': divmod, 'callable': callable, 'iter': iter, 'next': next, 'super': super,
        'property': property, 'staticmethod': staticmethod, 'classmethod': classmethod,
        '__build_class__': _builtins.__build_class__,
        'Exception': Exception, 'ValueError': ValueError,
        'TypeError': TypeError, 'KeyError': KeyError, 'IndexError': IndexError,
        'StopIteration': StopIteration, 'FileNotFoundError': FileNotFoundError,
        'ImportError': ImportError, 'ModuleNotFoundError': ModuleNotFoundError,
        'ZeroDivisionError': ZeroDivisionError, 'RuntimeError': RuntimeError,
        'AttributeError': AttributeError, 'OverflowError': OverflowError,
        'RecursionError': RecursionError, 'AssertionError': AssertionError,
        'NameError': NameError, 'UnboundLocalError': UnboundLocalError,
        'SyntaxError': SyntaxError, 'OSError': OSError, 'MemoryError': MemoryError,
        'LookupError': LookupError, 'ArithmeticError': ArithmeticError,
        'FloatingPointError': FloatingPointError, 'UnicodeError': UnicodeError,
        'UnicodeDecodeError': UnicodeDecodeError, 'UnicodeEncodeError': UnicodeEncodeError,
        'NotImplementedError': NotImplementedError, 'BufferError': BufferError,
        'EOFError': EOFError,
    }
    safe = {
        '__builtins__': safe_builtins,
        'math': _math,
        'sys': _sys_stub,
        'os': None,
    }
    for _pre_name in ('re', 'itertools', 'collections', 'collection', 'fnmatch', 'ipaddress', 'functools'):
        if _pre_name in code:
            safe[_pre_name] = _load_allowed_module(_pre_name)
    if 'turtle' in code:
        safe['turtle'] = _get_turtle()
    exec(code, safe)
except Exception as e:
    err.write(f"{type(e).__name__}: {e}")
if _turtle_instance is not None and (_turtle_instance._lines or _turtle_instance._dots):
    try:
        _turtle_instance._boostudy_export_svg(os.path.join(_cwd, '.boostudy_turtle.svg'))
    except Exception:
        pass
_py_sys.stdout = _real_sys.__stdout__
_py_sys.stderr = _real_sys.__stderr__
_out_text = out.getvalue()
_err_text = err.getvalue()
if _out_text:
    _real_sys.__stdout__.write(_out_text)
_real_sys.__stdout__.flush()
if _err_text:
    _real_sys.__stderr__.write(_err_text)
_real_sys.__stderr__.flush()
"""

_COMPILED_PYTHON_RUNNER = compile(PYTHON_RUNNER, '<boostudy_sandbox>', 'exec')


def execute_forked_sandbox(source: str, input_text: str = "", readonly_files: list[str] | None = None) -> None:
    """Execute compiled PYTHON_RUNNER in an already-isolated forked child process."""
    import io as _local_io
    sys.stdin = _local_io.StringIO(
        json.dumps(
            {"code": source, "input": input_text, "readonly_files": list(readonly_files or [])},
            ensure_ascii=False,
        )
    )
    sys.stdout = open(1, "w", encoding="utf-8", closefd=False)
    sys.stderr = open(2, "w", encoding="utf-8", closefd=False)
    sys.__stdout__ = sys.stdout
    sys.__stderr__ = sys.stderr
    exec(_COMPILED_PYTHON_RUNNER, {"__name__": "__main__"})


def normalize_leading_tabs_to_spaces(code: str, tab_width: int = 4) -> str:
    """Заменяет ведущие табы на пробелы в каждой строке (как ожидает PyCharm при 4 пробелах)."""
    if not code or '\t' not in code:
        return code
    lines = code.split('\n')
    out: list[str] = []
    for line in lines:
        i = 0
        while i < len(line) and line[i] in ' \t':
            i += 1
        prefix, rest = line[:i], line[i:]
        prefix = prefix.replace('\t', ' ' * tab_width)
        out.append(prefix + rest)
    return '\n'.join(out)


def _sandbox_timeout_seconds(code: str, explicit: int | None) -> int:
    """Лимит выполнения кода из редактора в работах (по умолчанию 30 с)."""
    if explicit is not None:
        return explicit
    return 30


# Файл PostScript пишет раннер (tk canvas) в cwd песочницы.
TURTLE_PS_NAME = '.boostudy_turtle.ps'
TURTLE_SVG_NAME = '.boostudy_turtle.svg'
_MAX_TURTLE_PNG = 2_500_000  # ~3.3MB base64

def _postscript_to_png_b64(ps_path: str) -> str | None:
    """PostScript → PNG (нужен ghostscript: gs) или ImageMagick: convert."""
    if not os.path.isfile(ps_path) or os.path.getsize(ps_path) < 8:
        return None
    gs = shutil.which('gs')
    if gs:
        out_png: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as t:
                out_png = t.name
            r = subprocess.run(
                [
                    gs,
                    '-dSAFER',
                    '-dBATCH',
                    '-dNOPAUSE',
                    '-sDEVICE=png16m',
                    '-dGraphicsAlphaBits=4',
                    '-dTextAlphaBits=4',
                    # Без -dEPSCrop: иначе по %%BoundingBox иногда срезались края, совпавшие с холстом
                    '-r150',
                    f'-sOutputFile={out_png}',
                    ps_path,
                ],
                capture_output=True,
                text=True,
                timeout=25,
            )
            if r.returncode == 0 and out_png and os.path.isfile(out_png) and os.path.getsize(out_png) > 0:
                with open(out_png, 'rb') as f:
                    b = f.read()
                if len(b) <= _MAX_TURTLE_PNG:
                    return base64.b64encode(b).decode('ascii')
        except Exception:
            pass
        finally:
            if out_png and os.path.isfile(out_png):
                try:
                    os.unlink(out_png)
                except OSError:
                    pass
    cvt = shutil.which('convert')
    if cvt:
        out_png2: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as t:
                out_png2 = t.name
            r = subprocess.run(
                [cvt, '-density', '150', ps_path, out_png2],
                capture_output=True,
                timeout=25,
            )
            if r.returncode == 0 and out_png2 and os.path.isfile(out_png2) and os.path.getsize(out_png2) > 0:
                with open(out_png2, 'rb') as f:
                    b = f.read()
                if len(b) <= _MAX_TURTLE_PNG:
                    return base64.b64encode(b).decode('ascii')
        except Exception:
            pass
        finally:
            if out_png2 and os.path.isfile(out_png2):
                try:
                    os.unlink(out_png2)
                except OSError:
                    pass
    return None


def _svg_to_b64(svg_path: str) -> str | None:
    if not os.path.isfile(svg_path) or os.path.getsize(svg_path) < 8:
        return None
    try:
        with open(svg_path, 'rb') as f:
            b = f.read()
        if not (b"<line" in b or b"<circle" in b or b"<path" in b):
            return None
        if len(b) <= _MAX_TURTLE_PNG:
            return base64.b64encode(b).decode('ascii')
    except Exception:
        return None
    return None


def _normalize_task_file_items(
    task_files: list | None,
    readonly_files: set[str] | None = None,
) -> tuple[list[tuple[str, bytes, bool]], list[str]]:
    """Normalize (name, bytes[, readonly]) tuples and return (items, readonly_names)."""
    ro_set = set(readonly_files or ())
    normalized: list[tuple[str, bytes, bool]] = []
    ro_names: list[str] = []
    for item in task_files or []:
        if not isinstance(item, (tuple, list)) or len(item) < 2:
            continue
        raw_name = str(item[0] or "").strip().replace("\\", "/")
        raw_bytes = bytes(item[1])
        is_ro = bool(item[2]) if len(item) >= 3 else (raw_name in ro_set)
        if is_ro:
            ro_names.append(raw_name)
        normalized.append((raw_name, raw_bytes, is_ro))
    for ro_name in ro_set:
        if ro_name and ro_name not in ro_names:
            ro_names.append(ro_name)
    return normalized, ro_names


def _collect_local_created_files(
    tmpdir: str,
    initial_snapshots: dict[str, bytes],
    readonly_names: set[str],
    max_files: int = 8,
    max_file_bytes: int = 2 * 1024 * 1024,
) -> list[dict]:
    """Collect newly created or updated writable files inside the local sandbox directory."""
    created: list[dict] = []
    root_real = os.path.realpath(tmpdir)
    for walk_root, _dirs, filenames in os.walk(root_real):
        for fname in sorted(filenames):
            if fname.startswith('.boostudy_'):
                continue
            full_path = os.path.join(walk_root, fname)
            if os.path.islink(full_path):
                continue
            rel_name = os.path.relpath(full_path, root_real).replace(os.sep, '/')
            if rel_name in readonly_names:
                continue
            try:
                size = os.path.getsize(full_path)
                if size > max_file_bytes:
                    continue
                with open(full_path, 'rb') as fh:
                    raw = fh.read(max_file_bytes + 1)
                if len(raw) > max_file_bytes:
                    continue
                if rel_name in initial_snapshots and initial_snapshots[rel_name] == raw:
                    continue
                created.append({
                    'name': rel_name,
                    'size': len(raw),
                    'content_b64': base64.b64encode(raw).decode('ascii'),
                })
                if len(created) >= max_files:
                    return created
            except OSError:
                continue
    return created


def run_python_sandbox_detailed(
    code: str,
    timeout_sec: int | None = None,
    task_files: list | None = None,
    input_text: str = "",
    readonly_files: set[str] | None = None,
) -> dict:
    """Запуск кода Python в песочнице. Возвращает dict {stdout, stderr, turtle_b64, created_files}."""
    code_in = code or ''
    if not isinstance(input_text, str) or len(input_text.encode('utf-8')) > 65_536:
        return {'stdout': '', 'stderr': 'Входные данные превышают допустимый размер.', 'turtle_b64': None, 'created_files': []}
    normalized_files, ro_names = _normalize_task_file_items(task_files, readonly_files=readonly_files)

    endpoint_configured = bool((os.environ.get('PYTHON_TASK_SANDBOX_URL') or '').strip())
    if endpoint_configured:
        try:
            from app.python_sandbox_client import run_python_code
            result = run_python_code(
                code_in,
                task_files=normalized_files,
                input_text=input_text,
            )
            return {
                'stdout': truncate_output_head_tail((result.get('stdout') or '').strip()),
                'stderr': truncate_output_head_tail((result.get('stderr') or '').strip()),
                'turtle_b64': result.get('turtle_b64'),
                'created_files': result.get('created_files') or [],
            }
        except Exception as exc:
            logger.error('Isolated Python runner call failed (%s)', type(exc).__name__)
            safe_msg = str(exc) if 'превыш' in str(exc).lower() else 'Изолированный запуск Python временно недоступен.'
            return {'stdout': '', 'stderr': safe_msg, 'turtle_b64': None, 'created_files': []}

    environment = (os.environ.get('ENVIRONMENT') or 'local').strip().lower()
    local_runner_enabled = (os.environ.get('BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER') or '').strip().lower() in {
        '1', 'true', 'yes', 'on',
    }
    if environment not in {'local', 'development', 'dev', 'testing'} or not local_runner_enabled:
        return {'stdout': '', 'stderr': 'Изолированный запуск Python временно недоступен.', 'turtle_b64': None, 'created_files': []}

    tsec = _sandbox_timeout_seconds(code, timeout_sec)
    cmd: list[str] = [sys.executable, '-c', PYTHON_RUNNER]
    try:
        with tempfile.TemporaryDirectory(prefix='boostudy_sandbox_') as tmpdir:
            root_real = os.path.realpath(tmpdir)
            initial_snapshots: dict[str, bytes] = {}
            for fname, fbytes, _is_ro in normalized_files:
                if not fname or fname.startswith('/') or '..' in fname.split('/'):
                    continue
                fpath = os.path.realpath(os.path.join(root_real, fname))
                if fpath != root_real and not fpath.startswith(root_real + os.sep):
                    continue
                os.makedirs(os.path.dirname(fpath), exist_ok=True)
                with open(fpath, 'wb') as f:
                    f.write(fbytes)
                initial_snapshots[fname] = fbytes
            proc = subprocess.run(
                cmd,
                input=json.dumps(
                    {'code': code_in, 'input': input_text, 'readonly_files': ro_names},
                    ensure_ascii=False,
                ),
                capture_output=True,
                text=True,
                timeout=tsec,
                cwd=tmpdir,
            )
            stdout = truncate_output_head_tail((proc.stdout or '').strip())
            stderr = truncate_output_head_tail((proc.stderr or '').strip())
            turtle_b64: str | None = None
            if 'turtle' in (code or '').lower():
                ps = os.path.join(tmpdir, TURTLE_PS_NAME)
                svg = os.path.join(tmpdir, TURTLE_SVG_NAME)
                turtle_b64 = _postscript_to_png_b64(ps) or _svg_to_b64(svg)
            if not turtle_b64 and (not stdout) and (not stderr) and 'turtle' in (code or '').lower():
                stdout = (
                    '[turtle] Код выполнен. В программе нет видимых линий или точек. Можно добавить print(...).'
                )
            created_files = _collect_local_created_files(tmpdir, initial_snapshots, set(ro_names))
            return {
                'stdout': stdout,
                'stderr': stderr,
                'turtle_b64': turtle_b64,
                'created_files': created_files,
            }
    except subprocess.TimeoutExpired:
        return {'stdout': '', 'stderr': 'Превышено время выполнения (макс. {} с).'.format(tsec), 'turtle_b64': None, 'created_files': []}
    except Exception as e:
        return {'stdout': '', 'stderr': str(e), 'turtle_b64': None, 'created_files': []}


def run_python_sandbox(
    code: str,
    timeout_sec: int | None = None,
    task_files: list | None = None,
    input_text: str = "",
) -> tuple[str, str, str | None]:
    """Запуск кода Python в песочнице. Возвращает (stdout, stderr, base64 png или None)."""
    result = run_python_sandbox_detailed(
        code,
        timeout_sec=timeout_sec,
        task_files=task_files,
        input_text=input_text,
    )
    return result['stdout'], result['stderr'], result['turtle_b64']
