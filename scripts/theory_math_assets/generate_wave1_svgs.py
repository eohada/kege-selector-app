"""Generate clean light-theme SVG illustrations for Wave 1 (EGE Profile Math)."""
from __future__ import annotations

import math
from pathlib import Path
import xml.etree.ElementTree as ET

OUT_DIR = Path('/mnt/Main/projects/kege_selector_app_current/content/theory_math/ege_math_profile/assets')
OUT_DIR.mkdir(parents=True, exist_ok=True)

FONT = 'Inter, -apple-system, BlinkMacSystemFont, sans-serif'
BG = '#FFFFFF'
CARD = '#F8FAFC'
GRID = '#E2E8F0'
AXIS = '#475569'
TEXT = '#0F172A'
MUTED = '#64748B'
INDIGO = '#4F46E5'
INDIGO_SOFT = '#EEF2FF'
EMERALD = '#059669'
EMERALD_SOFT = '#ECFDF5'
ROSE = '#E11D48'
ROSE_SOFT = '#FFF1F2'
AMBER = '#D97706'
AMBER_SOFT = '#FFFBEB'
BLUE = '#2563EB'
BLUE_SOFT = '#EFF6FF'
PURPLE = '#7C3AED'
PURPLE_SOFT = '#F5F3FF'


def arrow_head(x: float, y: float, dx: float, dy: float, color: str = AXIS, size: float = 9) -> str:
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    x1, y1 = x - ux * size + px * (size * 0.45), y - uy * size + py * (size * 0.45)
    x2, y2 = x - ux * size - px * (size * 0.45), y - uy * size - py * (size * 0.45)
    return f'<polygon points="{x:.1f},{y:.1f} {x1:.1f},{y1:.1f} {x2:.1f},{y2:.1f}" fill="{color}"/>'


def svg_wrap(w: int, h: int, body: str) -> str:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">\n'
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="18" fill="{BG}" stroke="{GRID}" stroke-width="2"/>\n'
        f'{body}\n'
        f'</svg>\n'
    )


def make_unit_circle_full() -> str:
    w, h = 760, 600
    cx, cy, r = 380, 310, 172
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="20" fill="{TEXT}">Тригонометрическая окружность: углы и координаты</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{MUTED}">Координата x = cos α, координата y = sin α</text>',
        f'<line x1="{cx-r-56}" y1="{cy}" x2="{cx+r+56}" y2="{cy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(cx + r + 59, cy, 1, 0, AXIS),
        f'<text x="{cx+r+66}" y="{cy+5}" font-family="{FONT}" font-size="14" fill="{INDIGO}">cos α (x)</text>',
        f'<line x1="{cx}" y1="{cy+r+46}" x2="{cx}" y2="{cy-r-46}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(cx, cy - r - 50, 0, -1, AXIS),
        f'<text x="{cx+12}" y="{cy-r-46}" font-family="{FONT}" font-size="14" fill="{EMERALD}">sin α (y)</text>',
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{INDIGO}" stroke-width="2.6"/>',
    ]

    # Projection guides in Q1
    for deg, col in ((30, PURPLE), (45, BLUE), (60, EMERALD)):
        ang = math.radians(deg)
        px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
        parts.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{px:.1f}" y2="{cy}" stroke="{col}" stroke-width="1.2" stroke-dasharray="4 4"/>')
        parts.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{cx}" y2="{py:.1f}" stroke="{col}" stroke-width="1.2" stroke-dasharray="4 4"/>')
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{px:.1f}" y2="{py:.1f}" stroke="{col}" stroke-width="1.5" stroke-dasharray="2 2"/>')

    # Axis ticks for Q1 projections
    for val, lbl, col in ((0.5, '1/2', EMERALD), (math.sqrt(2)/2, '√2/2', BLUE), (math.sqrt(3)/2, '√3/2', PURPLE)):
        parts.append(f'<text x="{cx + r*val:.1f}" y="{cy+18}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{col}">{lbl}</text>')
        parts.append(f'<text x="{cx - 8}" y="{cy - r*val + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="11" fill="{col}">{lbl}</text>')

    angles = [
        (0, '0 (2π)', '(1; 0)', 16, -16, 16, 20, 'start'),
        (30, 'π/6', '(√3/2; 1/2)', 16, -8, 16, 6, 'start'),
        (45, 'π/4', '(√2/2; √2/2)', 16, -10, 16, 4, 'start'),
        (60, 'π/3', '(1/2; √3/2)', 14, -14, 14, 0, 'start'),
        (90, 'π/2', '(0; 1)', 16, -24, 16, -10, 'start'),
        (120, '2π/3', '(-1/2; √3/2)', -14, -14, -14, 0, 'end'),
        (135, '3π/4', '(-√2/2; √2/2)', -16, -10, -16, 4, 'end'),
        (150, '5π/6', '(-√3/2; 1/2)', -16, -8, -16, 6, 'end'),
        (180, 'π', '(-1; 0)', -16, -16, -16, 20, 'end'),
        (210, '7π/6', '(-√3/2; -1/2)', -16, 14, -16, 28, 'end'),
        (225, '5π/4', '(-√2/2; -√2/2)', -16, 18, -16, 32, 'end'),
        (240, '4π/3', '(-1/2; -√3/2)', -14, 22, -14, 36, 'end'),
        (270, '3π/2', '(0; -1)', 16, 20, 16, 34, 'start'),
        (300, '5π/3', '(1/2; -√3/2)', 14, 22, 14, 36, 'start'),
        (315, '7π/4', '(√2/2; -√2/2)', 16, 18, 16, 32, 'start'),
        (330, '11π/6', '(√3/2; -1/2)', 16, 14, 16, 28, 'start'),
    ]
    for deg, rad_lbl, coord_lbl, dx1, dy1, dx2, dy2, anchor in angles:
        ang = math.radians(deg)
        px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
        is_card = deg % 90 == 0
        dot_color = INDIGO if is_card else EMERALD
        dot_r = 6 if is_card else 4.5
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{dot_r}" fill="{dot_color}" stroke="{BG}" stroke-width="2"/>')
        parts.append(f'<text x="{px+dx1:.1f}" y="{py+dy1:.1f}" text-anchor="{anchor}" font-family="{FONT}" font-size="13" fill="{TEXT}">{rad_lbl}</text>')
        parts.append(f'<text x="{px+dx2:.1f}" y="{py+dy2:.1f}" text-anchor="{anchor}" font-family="{FONT}" font-size="10.5" fill="{MUTED}">{coord_lbl}</text>')

    # Legend pill at bottom with generous width
    parts.append(f'<rect x="34" y="544" width="692" height="36" rx="10" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.5"/>')
    parts.append(f'<text x="{w/2}" y="567" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">Радиус окружности R = 1  ·  Полный оборот = 360° = 2π  ·  Направление «+» против часовой стрелки</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_trig_signs() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Знаки тригонометрических функций по четвертям</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Зелёный — функция положительна (+), розовый — отрицательна (−)</text>',
    ]
    specs = [
        ('sin α  (y)', ('+', '+', '−', '−')),
        ('cos α  (x)', ('+', '−', '−', '+')),
        ('tg α  (y/x)', ('+', '−', '+', '−')),
        ('ctg α  (x/y)', ('+', '−', '+', '−')),
    ]
    for idx, (label, signs) in enumerate(specs):
        bx = 28 + idx * 182
        by = 76
        bw, bh = 160, 190
        cx, cy, r = bx + bw / 2, by + 100, 56
        parts.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.5"/>')
        parts.append(f'<text x="{cx}" y="{by+24}" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">{label}</text>')
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{BG}" stroke="{AXIS}" stroke-width="1.8"/>')
        # 4 quadrants fills via pie paths
        quads = [
            (cx + 22, cy - 10, cx + 18, cy - 34, 'I'),
            (cx - 22, cy - 10, cx - 18, cy - 34, 'II'),
            (cx - 22, cy + 22, cx - 18, cy + 40, 'III'),
            (cx + 22, cy + 22, cx + 18, cy + 40, 'IV'),
        ]
        # Draw subtle tinted circles inside quadrants using simple quadrant paths
        q_paths = [
            f'M {cx} {cy} L {cx} {cy-r} A {r} {r} 0 0 1 {cx+r} {cy} Z',
            f'M {cx} {cy} L {cx-r} {cy} A {r} {r} 0 0 1 {cx} {cy-r} Z',
            f'M {cx} {cy} L {cx} {cy+r} A {r} {r} 0 0 1 {cx-r} {cy} Z',
            f'M {cx} {cy} L {cx+r} {cy} A {r} {r} 0 0 1 {cx} {cy+r} Z',
        ]
        for q_idx, qp in enumerate(q_paths):
            sgn = signs[q_idx]
            fill = EMERALD_SOFT if sgn == '+' else ROSE_SOFT
            tcol = EMERALD if sgn == '+' else ROSE
            parts.append(f'<path d="{qp}" fill="{fill}" stroke="{AXIS}" stroke-width="1.2"/>')
            tx, ty, rx, ry, rom = quads[q_idx]
            parts.append(f'<text x="{tx}" y="{ty}" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{tcol}">{sgn}</text>')
            parts.append(f'<text x="{rx}" y="{ry}" text-anchor="middle" font-family="{FONT}" font-size="9.5" fill="{MUTED}">{rom}</text>')
        parts.append(f'<text x="{cx}" y="{by+176}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">{"y > 0 сверху" if idx==0 else ("x > 0 справа" if idx==1 else "один знак x и y")}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_reduction_scheme() -> str:
    w, h = 760, 420
    cx, cy, r = 240, 225, 130
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Правило формул приведения (два простых шага)</text>',
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{CARD}" stroke="{INDIGO}" stroke-width="2.4"/>',
        f'<line x1="{cx-r-44}" y1="{cy}" x2="{cx+r+44}" y2="{cy}" stroke="{EMERALD}" stroke-width="3.5"/>',
        f'<line x1="{cx}" y1="{cy+r+40}" x2="{cx}" y2="{cy-r-40}" stroke="{ROSE}" stroke-width="3.5"/>',
        # Dots
        f'<circle cx="{cx+r}" cy="{cy}" r="7" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="{cx-r}" cy="{cy}" r="7" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="{cx}" cy="{cy-r}" r="7" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="{cx}" cy="{cy+r}" r="7" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>',
        # Axis labels
        f'<text x="{cx+r+16}" y="{cy-12}" font-family="{FONT}" font-size="13" fill="{EMERALD}">0, 2π, 4π…</text>',
        f'<text x="{cx-r-16}" y="{cy-12}" text-anchor="end" font-family="{FONT}" font-size="13" fill="{EMERALD}">π, 3π, −π…</text>',
        f'<text x="{cx}" y="{cy-r-18}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">π/2, 5π/2, −3π/2…</text>',
        f'<text x="{cx}" y="{cy+r+24}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">3π/2, 7π/2, −π/2…</text>',
        # Right panel: 2 steps
        f'<rect x="440" y="78" width="290" height="122" rx="14" fill="{EMERALD_SOFT}" stroke="#A7F3D0" stroke-width="2"/>',
        f'<text x="462" y="106" font-family="{FONT}" font-size="14" fill="{EMERALD}">Шаг 1. Менять ли функцию?</text>',
        f'<text x="462" y="132" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Опора на π, 2π, kπ (горизонталь):</text>',
        f'<text x="476" y="150" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">НЕТ → sin↔sin, cos↔cos, tg↔tg</text>',
        f'<text x="462" y="174" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Опора на π/2, 3π/2 (вертикаль):</text>',
        f'<text x="476" y="191" font-family="{FONT}" font-size="12.5" fill="{ROSE}">ДА → sin↔cos, tg↔ctg</text>',
        f'<rect x="440" y="218" width="290" height="106" rx="14" fill="{AMBER_SOFT}" stroke="#FDE68A" stroke-width="2"/>',
        f'<text x="462" y="246" font-family="{FONT}" font-size="14" fill="{AMBER}">Шаг 2. Какой ставить знак?</text>',
        f'<text x="462" y="272" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Считаем угол α острым (0 &lt; α &lt; π/2).</text>',
        f'<text x="462" y="292" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Определяем четверть и знак</text>',
        f'<text x="462" y="311" font-family="{FONT}" font-size="12.5" fill="{AMBER}">ИСХОДНОЙ (левой!) функции.</text>',
        f'<rect x="440" y="340" width="290" height="44" rx="10" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.5"/>',
        f'<text x="585" y="367" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">sin(3π/2 − α): меняем, III ч. → −cos α</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege6_eq_map() -> str:
    w, h = 760, 390
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Карта ограничений (ОДЗ) в задании №6</text>',
        f'<text x="{w/2}" y="58" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Проверь ловушку ДО записи ответа!</text>',
    ]
    cards = [
        ('Дробь', 'A(x) / B(x) = c', 'B(x) ≠ 0', 'Нельзя сокращать или домножать, теряя запрет нулевого знаменателя.', INDIGO_SOFT, INDIGO),
        ('Корень чётной степени', '√f(x) = g(x)', 'g(x) ≥ 0  (и f ≥ 0)', 'При возведении в квадрат появляются корни с g(x) < 0 — их отбрасываем!', ROSE_SOFT, ROSE),
        ('Логарифм', 'logₐ f(x) = logₐ g(x)', 'f(x) > 0  и  g(x) > 0', 'Уравнение logₐ f = c: достаточно проверить, что f = aᶜ > 0.', EMERALD_SOFT, EMERALD),
        ('Неизвестное в основании', 'log_f(x) b = c', 'f(x) > 0  и  f(x) ≠ 1', 'Самая частая потеря балла — забыть про f(x) = 1 и f(x) ≤ 0.', AMBER_SOFT, AMBER),
        ('Показательное', 'a^f(x) = a^g(x)', 'a > 0,  a ≠ 1', 'После перехода к f(x) = g(x) никаких дополнительных ограничений нет.', BLUE_SOFT, BLUE),
        ('Кубический корень', '∛f(x) = g(x)', 'Ограничений нет', 'Кубический корень существует из любого действительного числа (и «−»).', PURPLE_SOFT, PURPLE),
    ]
    for idx, (title, formula, cond, desc, bg, fg) in enumerate(cards):
        col = idx % 3
        row = idx // 3
        x = 28 + col * 240
        y = 78 + row * 148
        parts.append(f'<rect x="{x}" y="{y}" width="224" height="132" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x+14}" y="{y+26}" font-family="{FONT}" font-size="13.5" fill="{fg}">{title}</text>')
        parts.append(f'<text x="{x+14}" y="{y+52}" font-family="{FONT}" font-size="14" fill="{TEXT}">{formula}</text>')
        parts.append(f'<rect x="{x+12}" y="{y+64}" width="200" height="24" rx="7" fill="{BG}" stroke="{fg}" stroke-width="1"/>')
        parts.append(f'<text x="{x+112}" y="{y+81}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{fg}">{cond}</text>')
        # simple manual wrap
        words = desc.split()
        lines, cur = [], ''
        for word in words:
            if len(cur) + len(word) + 1 <= 31:
                cur = (cur + ' ' + word).strip()
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        for li, ln in enumerate(lines[:3]):
            safe_ln = ln.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            parts.append(f'<text x="{x+14}" y="{y+106+li*13}" font-family="{FONT}" font-size="10.5" fill="{TEXT}">{safe_ln}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege6_root_picking() -> str:
    w, h = 760, 260
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Подбор наибольшего отрицательного корня в №6</text>',
        f'<text x="{w/2}" y="58" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: x = 1 + 6k  и  x = 3 + 6k  (k ∈ ℤ) — проверяем соседние значения k!</text>',
        # Number line
        f'<line x1="60" y1="150" x2="700" y2="150" stroke="{AXIS}" stroke-width="2.5"/>',
        arrow_head(704, 150, 1, 0, AXIS),
        f'<text x="712" y="155" font-family="{FONT}" font-size="14" fill="{AXIS}">x</text>',
        # Zero vertical marker
        f'<line x1="430" y1="95" x2="430" y2="205" stroke="{INDIGO}" stroke-width="2" stroke-dasharray="6 5"/>',
        f'<text x="430" y="88" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">0</text>',
    ]
    # Map x from -8 to +6 -> 110..670
    x_map = lambda v: 430 + v * 40
    for v in range(-8, 7):
        px = x_map(v)
        parts.append(f'<line x1="{px}" y1="145" x2="{px}" y2="155" stroke="{AXIS}" stroke-width="1.5"/>')
        parts.append(f'<text x="{px}" y="175" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">{v}</text>')
    # Series 1: 1 + 6k (blue): -5, +1
    for v, lbl in ((-5, 'k=−1'), (1, 'k=0')):
        px = x_map(v)
        parts.append(f'<circle cx="{px}" cy="150" r="8" fill="{BLUE}" stroke="{BG}" stroke-width="2"/>')
        parts.append(f'<text x="{px}" y="128" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{BLUE}">{lbl} → {v}</text>')
    # Series 2: 3 + 6k (emerald): -3, +3
    for v, lbl in ((-3, 'k=−1'), (3, 'k=0')):
        px = x_map(v)
        col = EMERALD if v != -3 else ROSE
        parts.append(f'<circle cx="{px}" cy="150" r="9" fill="{col}" stroke="{BG}" stroke-width="2"/>')
        parts.append(f'<text x="{px}" y="200" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{col}">{lbl} → {v}</text>')
    # Highlight winner
    parts.append(f'<rect x="130" y="216" width="500" height="30" rx="9" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.5"/>')
    parts.append(f'<text x="{w/2}" y="236" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">Ответ: −3 (ближе всего к 0 слева — проверяйте ОБЕ серии!)</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege7_rules() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Две главные формулы-ловушки в задании №7</text>',
        # Left card: log power extraction
        f'<rect x="30" y="64" width="335" height="226" rx="16" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="197" y="96" text-anchor="middle" font-family="{FONT}" font-size="15.5" fill="{INDIGO}">Вынос степеней из логарифма</text>',
        f'<rect x="65" y="114" width="265" height="68" rx="12" fill="{BG}" stroke="#C7D2FE" stroke-width="1.5"/>',
        f'<text x="197" y="156" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{TEXT}">log_(aᵏ)(bᵐ) = (m / k) · logₐ b</text>',
        f'<text x="54" y="212" font-family="{FONT}" font-size="13" fill="{EMERALD}">• Степень m из АРГУМЕНТА → в числитель (m)</text>',
        f'<text x="54" y="238" font-family="{FONT}" font-size="13" fill="{ROSE}">• Степень k из ОСНОВАНИЯ → в знаменатель (1/k)</text>',
        f'<text x="54" y="266" font-family="{FONT}" font-size="12" fill="{MUTED}">Пример: log₈ 16 = log_(2³)(2⁴) = 4/3</text>',
        # Right card: sqrt(a^2) = |a|
        f'<rect x="395" y="64" width="335" height="226" rx="16" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="562" y="96" text-anchor="middle" font-family="{FONT}" font-size="15.5" fill="{ROSE}">Корень из квадрата — всегда модуль!</text>',
        f'<rect x="430" y="114" width="265" height="68" rx="12" fill="{BG}" stroke="#FECDD3" stroke-width="1.5"/>',
        f'<text x="562" y="156" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{TEXT}">√(a²) = |a|</text>',
        f'<rect x="424" y="198" width="132" height="58" rx="10" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.4"/>',
        f'<text x="490" y="222" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">если a ≥ 0</text>',
        f'<text x="490" y="242" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{TEXT}">|a| = a</text>',
        f'<rect x="570" y="198" width="132" height="58" rx="10" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.4"/>',
        f'<text x="636" y="222" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{AMBER}">если a &lt; 0</text>',
        f'<text x="636" y="242" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{TEXT}">|a| = −a</text>',
        f'<text x="562" y="276" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">Пример: при x ≤ 3  √((x−3)²) = 3 − x</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege7_complementary() -> str:
    w, h = 760, 340
    cx, cy, r = 230, 185, 108
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Парные углы в №7: сумма 90° и сумма 180°</text>',
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{CARD}" stroke="{INDIGO}" stroke-width="2.2"/>',
        f'<line x1="{cx-r-24}" y1="{cy}" x2="{cx+r+24}" y2="{cy}" stroke="{AXIS}" stroke-width="1.8"/>',
        f'<line x1="{cx}" y1="{cy+r+24}" x2="{cx}" y2="{cy-r-24}" stroke="{AXIS}" stroke-width="1.8"/>',
    ]
    a = math.radians(24)
    b = math.radians(90 - 24)
    c = math.radians(180 - 24)
    pts = [
        (a, 'α = 24°', EMERALD, 10, -6, 'start'),
        (b, '90°−α = 66°', BLUE, 10, -8, 'start'),
        (c, '180°−α = 156°', ROSE, -10, -8, 'end'),
    ]
    for ang, lbl, col, dx, dy, anchor in pts:
        px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{px:.1f}" y2="{py:.1f}" stroke="{col}" stroke-width="2"/>')
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="6" fill="{col}" stroke="{BG}" stroke-width="2"/>')
        parts.append(f'<text x="{px+dx:.1f}" y="{py+dy:.1f}" text-anchor="{anchor}" font-family="{FONT}" font-size="12" fill="{col}">{lbl}</text>')
    # Horizontal dashed connecting alpha and 180-alpha
    parts.append(f'<line x1="{cx+r*math.cos(a):.1f}" y1="{cy-r*math.sin(a):.1f}" x2="{cx+r*math.cos(c):.1f}" y2="{cy-r*math.sin(c):.1f}" stroke="{ROSE}" stroke-width="1.3" stroke-dasharray="5 4"/>')

    # Right info boxes
    parts.append(f'<rect x="385" y="72" width="345" height="106" rx="14" fill="{BLUE_SOFT}" stroke="{BLUE}" stroke-width="1.8"/>')
    parts.append(f'<text x="408" y="102" font-family="{FONT}" font-size="14.5" fill="{BLUE}">Дополнение до 90° (кофункция)</text>')
    parts.append(f'<text x="408" y="130" font-family="{FONT}" font-size="13.5" fill="{TEXT}">sin(90° − α) = cos α   ·   cos(90° − α) = sin α</text>')
    parts.append(f'<text x="408" y="156" font-family="{FONT}" font-size="12.5" fill="{MUTED}">⇒ sin²17° + sin²73° = sin²17° + cos²17° = 1</text>')

    parts.append(f'<rect x="385" y="196" width="345" height="106" rx="14" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.8"/>')
    parts.append(f'<text x="408" y="226" font-family="{FONT}" font-size="14.5" fill="{ROSE}">Дополнение до 180° (смежные углы)</text>')
    parts.append(f'<text x="408" y="254" font-family="{FONT}" font-size="13.5" fill="{TEXT}">sin(180° − α) = sin α   ·   cos(180° − α) = −cos α</text>')
    parts.append(f'<text x="408" y="280" font-family="{FONT}" font-size="12.5" fill="{MUTED}">⇒ cos 120° = cos(180° − 60°) = −cos 60° = −1/2</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege13_arc_selection() -> str:
    w, h = 760, 460
    cx, cy, r = 245, 258, 128
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Эталонный отбор корней на отрезке [3π/2; 3π]</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: корни x = ±π/3 + 2πk (cos x = 1/2) и x = π + 2πk</text>',
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{CARD}" stroke="{GRID}" stroke-width="2.5"/>',
        f'<line x1="{cx-r-44}" y1="{cy}" x2="{cx+r+44}" y2="{cy}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(cx + r + 48, cy, 1, 0, AXIS),
        f'<text x="{cx+r+55}" y="{cy+5}" font-family="{FONT}" font-size="13" fill="{AXIS}">x</text>',
        f'<line x1="{cx}" y1="{cy+r+42}" x2="{cx}" y2="{cy-r-42}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(cx, cy - r - 46, 0, -1, AXIS),
        f'<text x="{cx+10}" y="{cy-r-40}" font-family="{FONT}" font-size="13" fill="{AXIS}">y</text>',
    ]
    # Highlighted arc from 3pi/2 (270 deg) CCW to 3pi (540 deg == 180 deg) = 270 deg arc!
    # Draw in 3 smooth 90-degree segments so it's unmistakable
    arc_segments = [
        (270, 360),
        (0, 90),
        (90, 180),
    ]
    for d1, d2 in arc_segments:
        a1, a2 = math.radians(d1), math.radians(d2)
        x1, y1 = cx + r * math.cos(a1), cy - r * math.sin(a1)
        x2, y2 = cx + r * math.cos(a2), cy - r * math.sin(a2)
        parts.append(f'<path d="M {x1:.1f} {y1:.1f} A {r} {r} 0 0 0 {x2:.1f} {y2:.1f}" fill="none" stroke="{INDIGO}" stroke-width="7" stroke-linecap="round"/>')

    # Endpoints 3pi/2 and 3pi (clearly offset from axis lines!)
    for deg, lbl, dx, dy, anchor in ((270, '3π/2', 14, 24, 'start'), (180, '3π', -16, -14, 'end')):
        ang = math.radians(deg)
        px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
        parts.append(f'<rect x="{px-6:.1f}" y="{py-6:.1f}" width="12" height="12" fill="{INDIGO}" stroke="{BG}" stroke-width="2"/>')
        parts.append(f'<text x="{px+dx:.1f}" y="{py+dy:.1f}" text-anchor="{anchor}" font-family="{FONT}" font-size="14" fill="{INDIGO}">{lbl}</text>')

    # Selected root points on arc
    roots = [
        (300, '5π/3', 16, 18, 'start', EMERALD),
        (60, '7π/3', 14, -12, 'start', EMERALD),
        (180, '3π', -18, -14, 'end', ROSE),
    ]
    # Vertical line x = 1/2
    hx = cx + r * 0.5
    parts.append(f'<line x1="{hx:.1f}" y1="{cy-r-8}" x2="{hx:.1f}" y2="{cy+r+8}" stroke="{EMERALD}" stroke-width="1.5" stroke-dasharray="5 4"/>')
    parts.append(f'<text x="{hx+4:.1f}" y="{cy+16}" font-family="{FONT}" font-size="11" fill="{EMERALD}">1/2</text>')
    for deg, lbl, dx, dy, anchor, col in roots:
        ang = math.radians(deg)
        px, py = cx + r * math.cos(ang), cy - r * math.sin(ang)
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="7" fill="{col}" stroke="{BG}" stroke-width="2"/>')
        if deg != 180:
            parts.append(f'<text x="{px+dx:.1f}" y="{py+dy:.1f}" text-anchor="{anchor}" font-family="{FONT}" font-size="14" fill="{col}">{lbl}</text>')

    # Calculation card on right
    parts.append(f'<rect x="448" y="88" width="286" height="290" rx="14" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="2"/>')
    parts.append(f'<text x="470" y="118" font-family="{FONT}" font-size="14.5" fill="{INDIGO}">Обязательные элементы для ФИПИ</text>')
    checks = [
        ('1. Подписаны оси координат', TEXT),
        ('2. Отмечены концы отрезка 3π/2 и 3π', TEXT),
        ('3. Выделена дуга (против часовой)', INDIGO),
        ('4. Нанесены точки корней', EMERALD),
        ('5. Показан расчёт каждой точки:', TEXT),
    ]
    for i, (txt, col) in enumerate(checks):
        parts.append(f'<text x="470" y="{148 + i*26}" font-family="{FONT}" font-size="12.5" fill="{col}">{txt}</text>')
    parts.append(f'<rect x="466" y="274" width="250" height="86" rx="10" fill="{BG}" stroke="#C7D2FE" stroke-width="1.4"/>')
    parts.append(f'<text x="480" y="298" font-family="{FONT}" font-size="13" fill="{EMERALD}">2π − π/3 = 5π/3</text>')
    parts.append(f'<text x="480" y="322" font-family="{FONT}" font-size="13" fill="{EMERALD}">2π + π/3 = 7π/3</text>')
    parts.append(f'<text x="480" y="346" font-family="{FONT}" font-size="13" fill="{ROSE}">конец отрезка: 3π</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege13_odz() -> str:
    w, h = 760, 400
    cx, cy, r = 230, 224, 118
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Исключение посторонних корней по ОДЗ: cos x &gt; 0</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: log₂(cos x) определён только в правой полуплоскости</text>',
        # Left forbidden half-circle
        f'<path d="M {cx} {cy-r} A {r} {r} 0 0 0 {cx} {cy+r} Z" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="2" stroke-dasharray="6 5"/>',
        # Right allowed half-circle
        f'<path d="M {cx} {cy-r} A {r} {r} 0 0 1 {cx} {cy+r} Z" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="4"/>',
        f'<line x1="{cx-r-34}" y1="{cy}" x2="{cx+r+34}" y2="{cy}" stroke="{AXIS}" stroke-width="1.8"/>',
        f'<line x1="{cx}" y1="{cy+r+30}" x2="{cx}" y2="{cy-r-30}" stroke="{AXIS}" stroke-width="1.8"/>',
        # Excluded poles pi/2 and -pi/2 (hollow circles!)
        f'<circle cx="{cx}" cy="{cy-r}" r="7" fill="{BG}" stroke="{ROSE}" stroke-width="3"/>',
        f'<circle cx="{cx}" cy="{cy+r}" r="7" fill="{BG}" stroke="{ROSE}" stroke-width="3"/>',
        f'<text x="{cx+14}" y="{cy-r-6}" font-family="{FONT}" font-size="13" fill="{ROSE}">π/2 (выколота!)</text>',
        f'<text x="{cx+14}" y="{cy+r+18}" font-family="{FONT}" font-size="13" fill="{ROSE}">−π/2 (выколота!)</text>',
        f'<text x="{cx-56}" y="{cy-38}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">cos x &lt; 0</text>',
        f'<text x="{cx-56}" y="{cy-20}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">запрещено</text>',
        f'<text x="{cx+56}" y="{cy-38}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">cos x &gt; 0</text>',
        f'<text x="{cx+56}" y="{cy-20}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">допустимо</text>',
        # Valid root vs excluded root (sin x = 1/2 -> pi/6 OK, 5pi/6 OUT)
        f'<circle cx="{cx+r*math.cos(math.radians(30)):.1f}" cy="{cy-r*math.sin(math.radians(30)):.1f}" r="7" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<text x="{cx+r*math.cos(math.radians(30))+14:.1f}" y="{cy-r*math.sin(math.radians(30))+4:.1f}" font-family="{FONT}" font-size="13" fill="{EMERALD}">π/6 ✓</text>',
        f'<circle cx="{cx+r*math.cos(math.radians(150)):.1f}" cy="{cy-r*math.sin(math.radians(150)):.1f}" r="7" fill="{BG}" stroke="{ROSE}" stroke-width="3"/>',
        f'<text x="{cx+r*math.cos(math.radians(150))-14:.1f}" y="{cy-r*math.sin(math.radians(150))+4:.1f}" text-anchor="end" font-family="{FONT}" font-size="13" fill="{ROSE}">5π/6 ✕</text>',
        # Explanation panel
        f'<rect x="430" y="92" width="306" height="252" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="2"/>',
        f'<text x="452" y="124" font-family="{FONT}" font-size="14.5" fill="{TEXT}">Правило работы с ОДЗ в №13</text>',
        f'<text x="452" y="156" font-family="{FONT}" font-size="12.5" fill="{TEXT}">1. Запишите все ограничения сразу</text>',
        f'<text x="466" y="174" font-family="{FONT}" font-size="11.5" fill="{MUTED}">(знам. ≠ 0, корень ≥ 0, логарифм &gt; 0).</text>',
        f'<text x="452" y="204" font-family="{FONT}" font-size="12.5" fill="{TEXT}">2. Нанесите корни и ОДЗ на ОДНУ</text>',
        f'<text x="466" y="222" font-family="{FONT}" font-size="11.5" fill="{MUTED}">тригонометрическую окружность.</text>',
        f'<text x="452" y="252" font-family="{FONT}" font-size="12.5" fill="{ROSE}">3. Недопустимые серии сразу отбросьте</text>',
        f'<text x="466" y="270" font-family="{FONT}" font-size="11.5" fill="{ROSE}">с явным пояснением (cos x ≤ 0).</text>',
        f'<text x="452" y="308" font-family="{FONT}" font-size="12" fill="{EMERALD}">Итог: в ответ (а) идёт только π/6 + 2πk.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege13_criteria() -> str:
    w, h = 820, 260
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Критерии оценивания задания №13 (ФИПИ)</text>',
    ]
    cols = [
        ('2 балла', 'Идеальное решение', '• Верно решён (а) с учётом ОДЗ\n• Верно выполнен отбор в (б)\n• Каждый корень обоснован', EMERALD_SOFT, EMERALD),
        ('1 балл', 'Частичный балл', '• Верно решён (а), ошибка в (б)\n• ИЛИ одна описка в (а), но\n  логика и отбор верны', AMBER_SOFT, AMBER),
        ('0 баллов', 'Критические ошибки', '• Потеряна серия корней\n• Не учтена ОДЗ\n• Деление на cos x без cos x = 0', ROSE_SOFT, ROSE),
    ]
    for i, (badge, title, body, bg, fg) in enumerate(cols):
        x = 24 + i * 264
        parts.append(f'<rect x="{x}" y="62" width="244" height="172" rx="14" fill="{bg}" stroke="{fg}" stroke-width="2"/>')
        parts.append(f'<rect x="{x+14}" y="78" width="90" height="28" rx="9" fill="{fg}"/>')
        parts.append(f'<text x="{x+59}" y="97" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{BG}">{badge}</text>')
        parts.append(f'<text x="{x+14}" y="130" font-family="{FONT}" font-size="14.5" fill="{TEXT}">{title}</text>')
        for li, line in enumerate(body.splitlines()):
            parts.append(f'<text x="{x+14}" y="{156 + li*21}" font-family="{FONT}" font-size="11.5" fill="{TEXT}">{line}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'unit-circle-full.svg': make_unit_circle_full(),
    'trig-signs-quadrants.svg': make_trig_signs(),
    'reduction-formulas-scheme.svg': make_reduction_scheme(),
    'ege6-eq-types-map.svg': make_ege6_eq_map(),
    'ege6-trig-root-picking.svg': make_ege6_root_picking(),
    'ege7-log-power-rules.svg': make_ege7_rules(),
    'ege7-complementary-angles.svg': make_ege7_complementary(),
    'ege13-arc-selection.svg': make_ege13_arc_selection(),
    'ege13-odz-excluded.svg': make_ege13_odz(),
    'ege13-criteria-checklist.svg': make_ege13_criteria(),
}

for fname, content in ASSETS.items():
    p = OUT_DIR / fname
    p.write_text(content, encoding='utf-8')
    # Verify strict XML well-formedness & allowed tags only
    root = ET.fromstring(content.encode('utf-8'))
    allowed = {'svg', 'g', 'path', 'line', 'circle', 'ellipse', 'rect', 'polyline', 'polygon', 'text', 'tspan'}
    for el in root.iter():
        tag = el.tag.rsplit('}', 1)[-1]
        assert tag in allowed, f'{fname}: forbidden tag <{tag}>'
    print(f'OK {fname}: {len(content)} bytes')
