"""Bounded server-side SVG renderers for declarative theory visualizations."""
from __future__ import annotations

import html
import json
import math
from typing import Any

from app.theory.math_validation import MathAnswerError, evaluate_numeric_expression


MAX_JSON_LENGTH = 12_000
MAX_FUNCTIONS = 4
MAX_PRIMITIVES = 60
MAX_SAMPLES = 360
SVG_NS = 'http://www.w3.org/2000/svg'


def _load_spec(raw: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, dict):
        data = raw
    else:
        if len(raw or '') > MAX_JSON_LENGTH:
            raise ValueError('Описание визуализации слишком длинное.')
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError('Ожидается корректный JSON.') from exc
    if not isinstance(data, dict):
        raise ValueError('Корнем описания должен быть JSON-объект.')
    return data


def _number(value: Any, name: str, minimum: float, maximum: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Поле {name} должно быть числом.') from exc
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f'Поле {name} вне разрешённого диапазона.')
    return result


def _fmt(value: float) -> str:
    if abs(value) < 1e-9:
        value = 0.0
    text = f'{value:.3f}'.rstrip('0').rstrip('.')
    if not text or text == '-0':
        return '0'
    return text


def _nice_step(span: float, max_ticks: int) -> float:
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw_step = span / max(1, max_ticks - 1)
    exponent = math.floor(math.log10(raw_step))
    magnitude = 10 ** exponent
    for factor in (1.0, 2.0, 2.5, 5.0, 10.0):
        candidate = factor * magnitude
        if span / candidate <= max_ticks - 0.5:
            return candidate
    return 10.0 * magnitude


def _estimate_text_width(text: str, font_size: float = 12.5) -> float:
    width = 0.0
    for ch in text:
        if ch in ' iIl.,;:!|()[]{}':
            width += font_size * 0.36
        elif ch in 'mwMWжшщфюЖШЩФЮ':
            width += font_size * 0.82
        elif ch.isupper():
            width += font_size * 0.68
        else:
            width += font_size * 0.60
    return max(width, font_size * 0.8)


def _clip_segment(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
) -> tuple[float, float, float, float] | None:
    """Liang-Barsky line segment clipping to an axis-aligned rectangle."""
    dx = x1 - x0
    dy = y1 - y0
    p = (-dx, dx, -dy, dy)
    q = (x0 - x_min, x_max - x0, y0 - y_min, y_max - y0)
    u1, u2 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if pi == 0:
            if qi < 0:
                return None
        else:
            t = qi / pi
            if pi < 0:
                if t > u2:
                    return None
                if t > u1:
                    u1 = t
            else:
                if t < u1:
                    return None
                if t < u2:
                    u2 = t
    return (x0 + u1 * dx, y0 + u1 * dy, x0 + u2 * dx, y0 + u2 * dy)


def _label_with_pill(
    text_raw: str,
    x: float,
    y: float,
    *,
    anchor: str = 'start',
    css_class: str = 'theory-plot-point-label',
    font_size: float = 12.5,
    pad_x: float = 5.0,
    pad_y: float = 3.0,
    min_x: float | None = None,
    max_x: float | None = None,
    min_y: float | None = None,
    max_y: float | None = None,
) -> str:
    est_w = _estimate_text_width(text_raw, font_size)
    box_w = est_w + 2 * pad_x
    box_h = font_size + 2 * pad_y + 2.0

    if anchor == 'middle':
        rect_x = x - box_w / 2
    elif anchor == 'end':
        rect_x = x - box_w + pad_x
    else:
        rect_x = x - pad_x
    rect_y = y - font_size - pad_y + 1.0

    shift_x = 0.0
    shift_y = 0.0
    if min_x is not None and rect_x < min_x:
        shift_x = min_x - rect_x
    elif max_x is not None and rect_x + box_w > max_x:
        shift_x = max_x - (rect_x + box_w)
    if min_y is not None and rect_y < min_y:
        shift_y = min_y - rect_y
    elif max_y is not None and rect_y + box_h > max_y:
        shift_y = max_y - (rect_y + box_h)

    rect_x += shift_x
    rect_y += shift_y
    text_x = x + shift_x
    text_y = y + shift_y
    escaped = html.escape(text_raw, quote=True)
    return (
        f'<rect x="{_fmt(rect_x)}" y="{_fmt(rect_y)}" width="{_fmt(box_w)}" height="{_fmt(box_h)}" '
        f'rx="4" fill="#ffffff" fill-opacity="0.92" stroke="#e2e8f0" stroke-width="0.75"/>'
        f'<text x="{_fmt(text_x)}" y="{_fmt(text_y)}" text-anchor="{anchor}" class="{css_class}">{escaped}</text>'
    )


def render_function_plot(raw_spec: str | dict[str, Any]) -> str:
    """Render a bounded 2D plot; expressions use the safe math AST evaluator."""
    spec = _load_spec(raw_spec)
    x_min = _number(spec.get('x_min', -5), 'x_min', -1000, 1000)
    x_max = _number(spec.get('x_max', 5), 'x_max', -1000, 1000)
    y_min = _number(spec.get('y_min', -5), 'y_min', -1000, 1000)
    y_max = _number(spec.get('y_max', 5), 'y_max', -1000, 1000)
    if x_min >= x_max or y_min >= y_max:
        raise ValueError('Минимум каждой оси должен быть меньше максимума.')
    functions = spec.get('functions', [])
    if not isinstance(functions, list) or not 1 <= len(functions) <= MAX_FUNCTIONS:
        raise ValueError(f'Укажите от 1 до {MAX_FUNCTIONS} функций.')
    width, height = 720, 440
    pad_left, pad_right, pad_top, pad_bottom = 54, 28, 28, 44
    base_w = width - pad_left - pad_right
    base_h = height - pad_top - pad_bottom
    aspect = str(spec.get('aspect', 'equal')).lower()
    if aspect == 'equal':
        unit_scale = min(base_w / (x_max - x_min), base_h / (y_max - y_min))
        plot_w, plot_h = (x_max - x_min) * unit_scale, (y_max - y_min) * unit_scale
        plot_left = pad_left + (base_w - plot_w) / 2
        plot_top = pad_top + (base_h - plot_h) / 2
        x_map = lambda x: plot_left + (x - x_min) * unit_scale
        y_map = lambda y: plot_top + plot_h - (y - y_min) * unit_scale
    elif aspect == 'stretch':
        plot_w, plot_h = base_w, base_h
        plot_left, plot_top = pad_left, pad_top
        x_map = lambda x: plot_left + (x - x_min) / (x_max - x_min) * plot_w
        y_map = lambda y: plot_top + plot_h - (y - y_min) / (y_max - y_min) * plot_h
    else:
        raise ValueError('aspect допускает только equal или stretch.')
    plot_right, plot_bottom = plot_left + plot_w, plot_top + plot_h
    parts = [
        f'<figure class="theory-visualization theory-function-plot" role="img" aria-label="{html.escape(str(spec.get("title") or "График функции"), quote=True)}">',
        f'<div class="theory-svg-scroll"><svg xmlns="{SVG_NS}" viewBox="0 0 {width} {height}" class="theory-plot-svg" preserveAspectRatio="xMidYMid meet" aria-hidden="true">',
        '<rect width="100%" height="100%" rx="18" fill="#ffffff"/>',
        f'<rect x="{_fmt(plot_left)}" y="{_fmt(plot_top)}" width="{_fmt(plot_w)}" height="{_fmt(plot_h)}" fill="#fafbff" stroke="#cbd5e1" stroke-width="1"/>',
    ]

    # Grid lines and ticks with guaranteed readable spacing (<= 11 X, <= 9 Y).
    x_step = _nice_step(x_max - x_min, 10)
    if (plot_w / max(1.0, (x_max - x_min) / x_step)) < 46:
        x_step = _nice_step(x_max - x_min, max(4, int(plot_w // 48) + 1))
    y_step = _nice_step(y_max - y_min, 8)
    if (plot_h / max(1.0, (y_max - y_min) / y_step)) < 36:
        y_step = _nice_step(y_max - y_min, max(4, int(plot_h // 38) + 1))

    for axis_min, axis_max, step, mapper, is_x in (
        (x_min, x_max, x_step, x_map, True),
        (y_min, y_max, y_step, y_map, False),
    ):
        first = math.ceil((axis_min - 1e-9) / step) * step
        value = first
        iterations = 0
        while value <= axis_max + step * 1e-6 and iterations < 20:
            if abs(value) < step * 1e-6:
                value = 0.0
            if axis_min - 1e-9 <= value <= axis_max + 1e-9:
                pos = mapper(value)
                label_text = html.escape(_fmt(value))
                if is_x:
                    parts.append(
                        f'<line x1="{_fmt(pos)}" y1="{_fmt(plot_top)}" x2="{_fmt(pos)}" y2="{_fmt(plot_bottom)}" stroke="#e2e8f0" stroke-width="1"/>'
                    )
                    parts.append(
                        f'<line x1="{_fmt(pos)}" y1="{_fmt(plot_bottom)}" x2="{_fmt(pos)}" y2="{_fmt(plot_bottom + 4)}" stroke="#94a3b8" stroke-width="1"/>'
                    )
                    parts.append(
                        f'<text x="{_fmt(pos)}" y="{_fmt(plot_bottom + 19)}" text-anchor="middle" class="theory-plot-label">{label_text}</text>'
                    )
                else:
                    parts.append(
                        f'<line x1="{_fmt(plot_left)}" y1="{_fmt(pos)}" x2="{_fmt(plot_right)}" y2="{_fmt(pos)}" stroke="#e2e8f0" stroke-width="1"/>'
                    )
                    parts.append(
                        f'<line x1="{_fmt(plot_left - 4)}" y1="{_fmt(pos)}" x2="{_fmt(plot_left)}" y2="{_fmt(pos)}" stroke="#94a3b8" stroke-width="1"/>'
                    )
                    parts.append(
                        f'<text x="{_fmt(plot_left - 9)}" y="{_fmt(pos + 4)}" text-anchor="end" class="theory-plot-label">{label_text}</text>'
                    )
            value += step
            iterations += 1

    intervals = spec.get('intervals', [])
    if isinstance(intervals, list):
        for interval in intervals[:12]:
            if not isinstance(interval, dict):
                continue
            left = _number(interval.get('x_min'), 'intervals[].x_min', x_min, x_max)
            right = _number(interval.get('x_max'), 'intervals[].x_max', x_min, x_max)
            if left >= right:
                raise ValueError('В каждом выделенном интервале x_min должен быть меньше x_max.')
            parts.append(
                f'<rect x="{_fmt(x_map(left))}" y="{_fmt(plot_top)}" width="{_fmt(x_map(right) - x_map(left))}" '
                f'height="{_fmt(plot_h)}" fill="#fef3c7" fill-opacity="0.52"/>'
            )

    if x_min <= 0 <= x_max:
        x0 = x_map(0)
        parts.append(
            f'<line x1="{_fmt(x0)}" y1="{_fmt(plot_top)}" x2="{_fmt(x0)}" y2="{_fmt(plot_bottom)}" stroke="#475569" stroke-width="2"/>'
        )
        parts.append(
            f'<text x="{_fmt(min(x0 + 8, plot_right - 14))}" y="{_fmt(plot_top + 14)}" class="theory-plot-axis">y</text>'
        )
    if y_min <= 0 <= y_max:
        y0 = y_map(0)
        parts.append(
            f'<line x1="{_fmt(plot_left)}" y1="{_fmt(y0)}" x2="{_fmt(plot_right)}" y2="{_fmt(y0)}" stroke="#475569" stroke-width="2"/>'
        )
        parts.append(
            f'<text x="{_fmt(plot_right - 12)}" y="{_fmt(max(y0 - 7, plot_top + 14))}" class="theory-plot-axis">x</text>'
        )

    palette = ['#4f46e5', '#059669', '#e11d48', '#d97706']
    legend = []
    sampled_functions: list[list[tuple[float, float] | None]] = []
    jump_threshold = (y_max - y_min) * 0.48
    for fn_index, function in enumerate(functions):
        if not isinstance(function, dict) or not isinstance(function.get('expression'), str):
            raise ValueError('У каждой функции должны быть expression и необязательный label.')
        expression = function['expression'].strip()
        if len(expression) > 160:
            raise ValueError('Выражение графика слишком длинное.')
        color = palette[fn_index]
        previous: tuple[float, float] | None = None
        segments: list[str] = []
        samples: list[tuple[float, float] | None] = []
        for sample_index in range(MAX_SAMPLES + 1):
            x = x_min + (x_max - x_min) * sample_index / MAX_SAMPLES
            try:
                y = evaluate_numeric_expression(expression, {'x': x})
            except (MathAnswerError, ArithmeticError, ValueError, OverflowError):
                previous = None
                samples.append(None)
                continue
            if not math.isfinite(y) or abs(y) > max(abs(y_min), abs(y_max), 1) * 50:
                previous = None
                samples.append(None)
                continue
            current = (x, y)
            samples.append(current)
            if previous:
                # Break at poles/discontinuities instead of drawing a false bridge.
                if abs(current[1] - previous[1]) < jump_threshold:
                    clipped = _clip_segment(
                        previous[0], previous[1], current[0], current[1],
                        x_min, x_max, y_min, y_max,
                    )
                    if clipped is not None:
                        cx0, cy0, cx1, cy1 = clipped
                        segments.append(
                            f'M {_fmt(x_map(cx0))} {_fmt(y_map(cy0))} L {_fmt(x_map(cx1))} {_fmt(y_map(cy1))}'
                        )
            previous = current
        if not segments:
            raise ValueError(f'Не удалось построить график функции {fn_index + 1}.')
        parts.append(
            f'<path d="{" ".join(segments)}" fill="none" stroke="{color}" stroke-width="3" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
        )
        sampled_functions.append(samples)
        legend_label = str(function.get('label') or f'y = {expression}')[:120]
        legend.append((color, legend_label))

    # Guide lines under points and labels.
    for line in spec.get('lines', [])[:12] if isinstance(spec.get('lines', []), list) else []:
        if not isinstance(line, dict) or line.get('axis') not in {'x', 'y'}:
            continue
        axis = line['axis']
        value = _number(line.get('value'), 'lines[].value', x_min if axis == 'x' else y_min, x_max if axis == 'x' else y_max)
        color = '#0ea5e9' if axis == 'x' else '#f97316'
        if axis == 'x':
            pos = x_map(value)
            parts.append(f'<line x1="{_fmt(pos)}" y1="{_fmt(plot_top)}" x2="{_fmt(pos)}" y2="{_fmt(plot_bottom)}" stroke="{color}" stroke-dasharray="7 5" stroke-width="2"/>')
        else:
            pos = y_map(value)
            parts.append(f'<line x1="{_fmt(plot_left)}" y1="{_fmt(pos)}" x2="{_fmt(plot_right)}" y2="{_fmt(pos)}" stroke="{color}" stroke-dasharray="7 5" stroke-width="2"/>')

    if spec.get('show_intersections') is True and len(sampled_functions) > 1:
        shown: list[tuple[float, float]] = []
        for left_index in range(len(sampled_functions)):
            for right_index in range(left_index + 1, len(sampled_functions)):
                left_values, right_values = sampled_functions[left_index], sampled_functions[right_index]
                for sample_index in range(min(len(left_values), len(right_values)) - 1):
                    a0, a1 = left_values[sample_index], left_values[sample_index + 1]
                    b0, b1 = right_values[sample_index], right_values[sample_index + 1]
                    if None in (a0, a1, b0, b1):
                        continue
                    d0, d1 = a0[1] - b0[1], a1[1] - b1[1]
                    if d0 == 0 or d0 * d1 >= 0:
                        continue
                    ratio = abs(d0) / (abs(d0) + abs(d1))
                    x = a0[0] + (a1[0] - a0[0]) * ratio
                    y = a0[1] + (a1[1] - a0[1]) * ratio
                    if x_min <= x <= x_max and y_min <= y <= y_max and all(
                        math.hypot(x - px, y - py) > (x_max - x_min) / 80 for px, py in shown
                    ):
                        shown.append((x, y))
        for x, y in shown[:24]:
            parts.append(
                f'<circle cx="{_fmt(x_map(x))}" cy="{_fmt(y_map(y))}" r="5" fill="#0f172a" stroke="#fff" stroke-width="2"/>'
            )

    # Optional declarative points with readable white pill backgrounds clamped inside the plot area.
    for point in spec.get('points', [])[:30] if isinstance(spec.get('points', []), list) else []:
        if not isinstance(point, dict):
            continue
        x = _number(point.get('x'), 'points[].x', x_min, x_max)
        y = _number(point.get('y'), 'points[].y', y_min, y_max)
        px, py = x_map(x), y_map(y)
        raw_label = str(point.get('label') or f'({_fmt(x)}; {_fmt(y)})')[:60]
        parts.append(f'<circle cx="{_fmt(px)}" cy="{_fmt(py)}" r="4.8" fill="#0f172a" stroke="#ffffff" stroke-width="1.8"/>')
        near_right = px > plot_right - max(95.0, _estimate_text_width(raw_label, 12.0) + 18.0)
        near_top = py < plot_top + 28.0
        anchor = 'end' if near_right else 'start'
        lx = px - 10 if near_right else px + 10
        ly = py + 18 if near_top else py - 10
        if 'dx' in point:
            lx = px + _number(point.get('dx'), 'points[].dx', -200, 200)
            anchor = 'start'
        if 'dy' in point:
            ly = py + _number(point.get('dy'), 'points[].dy', -200, 200)
        parts.append(
            _label_with_pill(
                raw_label,
                lx,
                ly,
                anchor=anchor,
                css_class='theory-plot-point-label',
                font_size=12.0,
                pad_x=5.0,
                pad_y=2.5,
                min_x=plot_left + 3,
                max_x=plot_right - 3,
                min_y=plot_top + 3,
                max_y=plot_bottom - 3,
            )
        )

    parts.append('</svg></div>')
    if legend:
        parts.append(
            '<figcaption class="theory-plot-legend">'
            + ''.join(f'<span><i style="background:{color}"></i>{html.escape(label)}</span>' for color, label in legend)
            + '</figcaption>'
        )
    parts.append('</figure>')
    return ''.join(parts)


_LABEL_POS_OFFSETS: dict[str, tuple[float, float, str]] = {
    'top': (0.0, -14.0, 'middle'),
    'bottom': (0.0, 22.0, 'middle'),
    'left': (-12.0, 5.0, 'end'),
    'right': (12.0, 5.0, 'start'),
    'top-left': (-10.0, -11.0, 'end'),
    'top-right': (10.0, -11.0, 'start'),
    'bottom-left': (-10.0, 20.0, 'end'),
    'bottom-right': (10.0, 20.0, 'start'),
}


def render_geometry(raw_spec: str | dict[str, Any]) -> str:
    """Render a bounded geometry diagram with adaptive viewBox and crisp label pills."""
    spec = _load_spec(raw_spec)
    primitives = spec.get('items', [])
    if not isinstance(primitives, list) or len(primitives) > MAX_PRIMITIVES:
        raise ValueError(f'Чертёж должен содержать не более {MAX_PRIMITIVES} примитивов.')

    points: dict[str, tuple[float, float]] = {}
    for item in primitives:
        if isinstance(item, dict) and item.get('type') == 'point':
            name = str(item.get('name') or '')
            if not name or len(name) > 12 or name in points:
                raise ValueError('Имя каждой точки должно быть коротким и уникальным.')
            points[name] = (
                _number(item.get('x'), f'{name}.x', -1000, 1000),
                _number(item.get('y'), f'{name}.y', -1000, 1000),
            )
    if len(points) > 30:
        raise ValueError('На чертеже допускается не более 30 точек.')

    def point(name: Any) -> tuple[float, float]:
        if str(name) not in points:
            raise ValueError(f'Не найдена точка «{name}».')
        return points[str(name)]

    # Compute content bounding box across all primitives including circles & label pills.
    min_x, min_y = math.inf, math.inf
    max_x, max_y = -math.inf, -math.inf

    def include_point(x: float, y: float) -> None:
        nonlocal min_x, min_y, max_x, max_y
        min_x = min(min_x, x)
        min_y = min(min_y, y)
        max_x = max(max_x, x)
        max_y = max(max_y, y)

    def include_box(x0: float, y0: float, x1: float, y1: float) -> None:
        include_point(x0, y0)
        include_point(x1, y1)

    point_label_specs: list[tuple[str, float, float, str]] = []
    text_label_specs: list[tuple[str, float, float, str]] = []

    for item in primitives:
        if not isinstance(item, dict):
            continue
        kind = item.get('type')
        if kind == 'point':
            x, y = point(item['name'])
            include_box(x - 6, y - 6, x + 6, y + 6)
            label_text = str(item.get('label') or item['name'])[:30]
            pos = str(item.get('label_pos') or '').strip().lower()
            default_dx, default_dy, anchor = _LABEL_POS_OFFSETS.get(pos, (10.0, -10.0, 'start'))
            dx = _number(item['dx'], 'point.dx', -300, 300) if 'dx' in item else default_dx
            dy = _number(item['dy'], 'point.dy', -300, 300) if 'dy' in item else default_dy
            if isinstance(item.get('anchor'), str) and item['anchor'] in {'start', 'middle', 'end'}:
                anchor = item['anchor']
            lx, ly = x + dx, y + dy
            est_w = _estimate_text_width(label_text, 13.0) + 10.0
            rx = lx - est_w / 2 if anchor == 'middle' else (lx - est_w + 5 if anchor == 'end' else lx - 5)
            include_box(rx, ly - 16, rx + est_w, ly + 6)
            point_label_specs.append((label_text, lx, ly, anchor))
        elif kind == 'circle':
            cx, cy = point(item.get('center'))
            radius = _number(item.get('radius'), 'circle.radius', 1, 500)
            include_box(cx - radius, cy - radius, cx + radius, cy + radius)
        elif kind == 'polygon':
            names = item.get('points', [])
            if not isinstance(names, list) or not 3 <= len(names) <= 12:
                raise ValueError('У многоугольника должно быть от 3 до 12 вершин.')
            for name in names:
                px, py = point(name)
                include_point(px, py)
        elif kind in {'segment', 'line', 'ray'}:
            x1, y1 = point(item.get('from'))
            x2, y2 = point(item.get('to'))
            include_point(x1, y1)
            include_point(x2, y2)
        elif kind == 'angle':
            a, vertex, b = point(item.get('a')), point(item.get('vertex')), point(item.get('b'))
            radius = _number(item.get('radius', 28), 'angle.radius', 8, 120)
            include_box(vertex[0] - radius, vertex[1] - radius, vertex[0] + radius, vertex[1] + radius)
            _ = (a, b)
        elif kind == 'label':
            lx = _number(item.get('x'), 'label.x', -1000, 1000)
            ly = _number(item.get('y'), 'label.y', -1000, 1000)
            anchor = item.get('anchor') if item.get('anchor') in {'start', 'middle', 'end'} else 'start'
            text_raw = str(item.get('text') or '')[:80]
            est_w = _estimate_text_width(text_raw, 13.0) + 10.0
            rx = lx - est_w / 2 if anchor == 'middle' else (lx - est_w + 5 if anchor == 'end' else lx - 5)
            include_box(rx, ly - 16, rx + est_w, ly + 6)
            text_label_specs.append((text_raw, lx, ly, anchor))

    if not math.isfinite(min_x):
        min_x, min_y, max_x, max_y = 0.0, 0.0, 560.0, 340.0

    padding = 40.0
    vx = math.floor(min_x - padding)
    vy = math.floor(min_y - padding)
    vw = max(240, math.ceil((max_x - min_x) + 2 * padding))
    vh = max(180, math.ceil((max_y - min_y) + 2 * padding))
    sx = lambda val: val - vx
    sy = lambda val: val - vy

    parts = [
        f'<figure class="theory-visualization theory-geometry" role="img" aria-label="{html.escape(str(spec.get("title") or "Геометрический чертёж"), quote=True)}">',
        f'<div class="theory-svg-scroll"><svg xmlns="{SVG_NS}" viewBox="0 0 {vw} {vh}" class="theory-geometry-svg" preserveAspectRatio="xMidYMid meet" aria-hidden="true">',
        f'<rect width="{vw}" height="{vh}" rx="18" fill="#ffffff"/>',
    ]

    # Render shapes first (polygons, circles, lines/segments, angles), then points & labels on top.
    shape_parts: list[str] = []
    point_dot_parts: list[str] = []
    for item in primitives:
        if not isinstance(item, dict):
            continue
        kind = item.get('type')
        color = str(item.get('color') or '#4f46e5')
        if not color.startswith('#') or len(color) not in {4, 7} or not all(c in '0123456789abcdefABCDEF' for c in color[1:]):
            color = '#4f46e5'
        if kind == 'polygon':
            names = item.get('points', [])
            if not isinstance(names, list) or not 3 <= len(names) <= 12:
                raise ValueError('У многоугольника должно быть от 3 до 12 вершин.')
            coordinates = ' '.join(f'{_fmt(sx(x))},{_fmt(sy(y))}' for x, y in (point(name) for name in names))
            fill = str(item.get('fill') or '#c7d2fe')
            if not fill.startswith('#') or len(fill) not in {4, 7} or not all(c in '0123456789abcdefABCDEF' for c in fill[1:]):
                fill = '#c7d2fe'
            shape_parts.append(
                f'<polygon points="{coordinates}" fill="{fill}" fill-opacity="0.34" stroke="{color}" stroke-width="2.4" stroke-linejoin="round"/>'
            )
        elif kind == 'circle':
            cx, cy = point(item.get('center'))
            radius = _number(item.get('radius'), 'circle.radius', 1, 500)
            shape_parts.append(
                f'<circle cx="{_fmt(sx(cx))}" cy="{_fmt(sy(cy))}" r="{_fmt(radius)}" fill="none" stroke="{color}" stroke-width="2.2"/>'
            )
        elif kind in {'segment', 'line', 'ray'}:
            x1, y1 = point(item.get('from'))
            x2, y2 = point(item.get('to'))
            if kind in {'line', 'ray'}:
                dx, dy = x2 - x1, y2 - y1
                seg_len = math.hypot(dx, dy)
                if seg_len < 1e-8:
                    raise ValueError('Для прямой и луча нужны разные точки.')
                extent = max(vw, vh) * 2
                ux, uy = dx / seg_len, dy / seg_len
                if kind == 'line':
                    x1, y1, x2, y2 = x1 - ux * extent, y1 - uy * extent, x1 + ux * extent, y1 + uy * extent
                else:
                    x2, y2 = x1 + ux * extent, y1 + uy * extent
                clipped = _clip_segment(sx(x1), sy(y1), sx(x2), sy(y2), 14, vw - 14, 14, vh - 14)
                if clipped is None:
                    continue
                lx1, ly1, lx2, ly2 = clipped
            else:
                lx1, ly1, lx2, ly2 = sx(x1), sy(y1), sx(x2), sy(y2)
            shape_parts.append(
                f'<line x1="{_fmt(lx1)}" y1="{_fmt(ly1)}" x2="{_fmt(lx2)}" y2="{_fmt(ly2)}" stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>'
            )
            if item.get('equal_marks') in {1, 2, 3} and kind == 'segment':
                dx, dy = lx2 - lx1, ly2 - ly1
                length = math.hypot(dx, dy) or 1
                mx, my = (lx1 + lx2) / 2, (ly1 + ly2) / 2
                ox, oy = -dy / length * 7, dx / length * 7
                for offset in range(int(item['equal_marks'])):
                    shift = (offset - (int(item['equal_marks']) - 1) / 2) * 7
                    cx, cy = mx + dx / length * shift, my + dy / length * shift
                    shape_parts.append(
                        f'<line x1="{_fmt(cx - ox)}" y1="{_fmt(cy - oy)}" x2="{_fmt(cx + ox)}" y2="{_fmt(cy + oy)}" stroke="{color}" stroke-width="2"/>'
                    )
        elif kind == 'angle':
            a, vertex, b = point(item.get('a')), point(item.get('vertex')), point(item.get('b'))
            radius = _number(item.get('radius', 28), 'angle.radius', 8, 120)
            ax, ay = a[0] - vertex[0], a[1] - vertex[1]
            bx, by = b[0] - vertex[0], b[1] - vertex[1]
            al, bl = math.hypot(ax, ay), math.hypot(bx, by)
            if al < 1 or bl < 1:
                raise ValueError('Угол должен иметь две ненулевые стороны.')
            vx_s, vy_s = sx(vertex[0]), sy(vertex[1])
            if item.get('right') is True:
                ux, uy = ax / al, ay / al
                vx_u, vy_u = bx / bl, by / bl
                s = min(radius * 0.65, 18.0)
                q1 = (vx_s + ux * s, vy_s + uy * s)
                q2 = (q1[0] + vx_u * s, q1[1] + vy_u * s)
                q3 = (vx_s + vx_u * s, vy_s + vy_u * s)
                shape_parts.append(
                    f'<polyline points="{_fmt(q1[0])},{_fmt(q1[1])} {_fmt(q2[0])},{_fmt(q2[1])} {_fmt(q3[0])},{_fmt(q3[1])}" fill="none" stroke="{color}" stroke-width="2"/>'
                )
            else:
                ang_a = math.atan2(ay, ax)
                ang_b = math.atan2(by, bx)
                diff = (ang_b - ang_a + math.pi) % (2 * math.pi) - math.pi
                p1 = (vx_s + math.cos(ang_a) * radius, vy_s + math.sin(ang_a) * radius)
                p2 = (vx_s + math.cos(ang_b) * radius, vy_s + math.sin(ang_b) * radius)
                sweep = 1 if diff >= 0 else 0
                shape_parts.append(
                    f'<path d="M {_fmt(p1[0])} {_fmt(p1[1])} A {_fmt(radius)} {_fmt(radius)} 0 0 {sweep} {_fmt(p2[0])} {_fmt(p2[1])}" fill="none" stroke="{color}" stroke-width="2"/>'
                )
        elif kind == 'point':
            x, y = point(item['name'])
            point_dot_parts.append(
                f'<circle cx="{_fmt(sx(x))}" cy="{_fmt(sy(y))}" r="4.8" fill="#0f172a" stroke="#ffffff" stroke-width="1.8"/>'
            )
        elif kind == 'label':
            continue
        else:
            raise ValueError(f'Тип геометрического примитива «{kind}» не поддерживается.')

    parts.extend(shape_parts)
    parts.extend(point_dot_parts)

    for label_text, lx, ly, anchor in point_label_specs:
        parts.append(
            _label_with_pill(
                label_text,
                sx(lx),
                sy(ly),
                anchor=anchor,
                css_class='theory-geometry-label',
                font_size=13.0,
                pad_x=5.0,
                pad_y=2.5,
                min_x=8,
                max_x=vw - 8,
                min_y=8,
                max_y=vh - 8,
            )
        )
    for text_raw, lx, ly, anchor in text_label_specs:
        parts.append(
            _label_with_pill(
                text_raw,
                sx(lx),
                sy(ly),
                anchor=anchor,
                css_class='theory-geometry-label',
                font_size=13.0,
                pad_x=5.0,
                pad_y=2.5,
                min_x=8,
                max_x=vw - 8,
                min_y=8,
                max_y=vh - 8,
            )
        )

    parts.append('</svg></div></figure>')
    return ''.join(parts)
