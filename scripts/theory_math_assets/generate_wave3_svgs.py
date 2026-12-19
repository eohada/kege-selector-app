"""Generate clean light-theme SVG illustrations for Wave 3 (EGE Profile Math: 202, 11, 8, 12)."""
from __future__ import annotations

import math
from pathlib import Path
import xml.etree.ElementTree as ET

OUT_DIR = Path(__file__).resolve().parents[2] / 'content' / 'theory_math' / 'ege_math_profile' / 'assets'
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


def make_func_transformations() -> str:
    w, h = 760, 350
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Шпаргалка преобразований графиков функций</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Снаружи формулы — как ожидаешь (вдоль Oy); внутри аргумента — «наоборот» (вдоль Ox)!</text>',
    ]
    cards = [
        ('f(x) + b', 'Вверх на b (b &gt; 0)', 'Вниз на |b| (b &lt; 0)', INDIGO_SOFT, INDIGO),
        ('f(x − a)', 'Вправо на a (a &gt; 0)', 'Влево на |a| (a &lt; 0)', EMERALD_SOFT, EMERALD),
        ('−f(x)', 'Отражение от оси Ox', 'Верх и низ меняются', ROSE_SOFT, ROSE),
        ('f(−x)', 'Отражение от оси Oy', 'Лево и право меняются', AMBER_SOFT, AMBER),
        ('|f(x)|', 'Всё, что ниже Ox → вверх', 'Отражаем отрицательную часть', BLUE_SOFT, BLUE),
        ('f(|x|)', 'Правую часть → зеркально влево', 'Левую часть отбрасываем', PURPLE_SOFT, PURPLE),
    ]
    for i, (fml, l1, l2, bg, fg) in enumerate(cards):
        col, row = i % 3, i // 3
        x = 28 + col * 240
        y = 76 + row * 128
        parts.append(f'<rect x="{x}" y="{y}" width="224" height="112" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<rect x="{x+14}" y="{y+14}" width="196" height="34" rx="9" fill="{BG}" stroke="{fg}" stroke-width="1.2"/>')
        parts.append(f'<text x="{x+112}" y="{y+36}" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{fg}">y = {fml}</text>')
        parts.append(f'<text x="{x+112}" y="{y+72}" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">{l1}</text>')
        parts.append(f'<text x="{x+112}" y="{y+94}" text-anchor="middle" font-family="{FONT}" font-size="11.2" fill="{MUTED}">{l2}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_func_asymptotes() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Асимптоты и области определения главных функций ЕГЭ</text>',
    ]
    items = [
        ('Гипербола', 'y = k/(x − a) + b', 'D: x ≠ a', 'x = a  и  y = b', INDIGO_SOFT, INDIGO),
        ('Корень', 'y = a√(x − b) + c', 'D: x ≥ b', 'начало (b; c)', EMERALD_SOFT, EMERALD),
        ('Показательная', 'y = a^(x − b) + c', 'D: все x ∈ ℝ', 'гор. асимпт. y = c', AMBER_SOFT, AMBER),
        ('Логарифм', 'y = logₐ(x − b) + c', 'D: x &gt; b', 'верт. асимпт. x = b', ROSE_SOFT, ROSE),
    ]
    for i, (name, fml, dom, asym, bg, fg) in enumerate(items):
        x = 26 + i * 182
        parts.append(f'<rect x="{x}" y="60" width="166" height="178" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x+83}" y="88" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{fg}">{name}</text>')
        parts.append(f'<rect x="{x+10}" y="100" width="146" height="32" rx="8" fill="{BG}" stroke="{fg}" stroke-width="1"/>')
        parts.append(f'<text x="{x+83}" y="121" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">{fml}</text>')
        parts.append(f'<text x="{x+83}" y="160" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">{dom}</text>')
        parts.append(f'<text x="{x+83}" y="186" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{fg}">{asym}</text>')
        parts.append(f'<text x="{x+83}" y="216" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{MUTED}">читаем сразу с графика</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege11_hyperbola() -> str:
    w, h = 760, 340
    ox, oy, s = 210, 195, 36
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Считывание гиперболы f(x) = k / (x + a) + b по асимптотам</text>',
        f'<line x1="60" y1="{oy}" x2="395" y2="{oy}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(399, oy, 1, 0, AXIS),
        f'<text x="405" y="{oy+4}" font-family="{FONT}" font-size="12" fill="{AXIS}">x</text>',
        f'<line x1="{ox}" y1="305" x2="{ox}" y2="75" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(ox, 71, 0, -1, AXIS),
        f'<text x="{ox+8}" y="78" font-family="{FONT}" font-size="12" fill="{AXIS}">y</text>',
    ]
    # Asymptotes: x = 2, y = 1 => a = -2, b = 1, k = 3 => f(x) = 3/(x-2) + 1
    ax = ox + 2 * s
    ay = oy - 1 * s
    parts.append(f'<line x1="{ax}" y1="76" x2="{ax}" y2="305" stroke="{ROSE}" stroke-width="2" stroke-dasharray="6 5"/>')
    parts.append(f'<text x="{ax+4}" y="92" font-family="{FONT}" font-size="12" fill="{ROSE}">x = 2</text>')
    parts.append(f'<line x1="60" y1="{ay}" x2="395" y2="{ay}" stroke="{EMERALD}" stroke-width="2" stroke-dasharray="6 5"/>')
    parts.append(f'<text x="66" y="{ay-6}" font-family="{FONT}" font-size="12" fill="{EMERALD}">y = 1</text>')
    # Two branches of y = 2/(x-2) + 1
    for x_start, x_end in ((-3.5, 1.45), (2.55, 5.1)):
        pts = []
        for i in range(40):
            xv = x_start + (x_end - x_start) * i / 39
            yv = 2.0 / (xv - 2.0) + 1.0
            if -3.0 <= yv <= 4.3:
                pts.append(f'{ox + xv*s:.1f},{oy - yv*s:.1f}')
        parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    # Good point (3; 3)
    px, py = ox + 3 * s, oy - 3 * s
    parts.append(f'<circle cx="{px}" cy="{py}" r="6" fill="{INDIGO}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<text x="{px+10}" y="{py-4}" font-family="{FONT}" font-size="12" fill="{TEXT}">(3; 3)</text>')
    # Right explanation box
    parts.append(f'<rect x="444" y="78" width="290" height="220" rx="14" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="2"/>')
    parts.append(f'<text x="466" y="108" font-family="{FONT}" font-size="14" fill="{INDIGO}">3 шага за 10 секунд:</text>')
    parts.append(f'<text x="466" y="138" font-family="{FONT}" font-size="12.5" fill="{ROSE}">1. Верт. асимптота x = 2 ⇒ a = −2</text>')
    parts.append(f'<text x="466" y="166" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">2. Гор. асимптота y = 1 ⇒ b = 1</text>')
    parts.append(f'<text x="466" y="196" font-family="{FONT}" font-size="12.5" fill="{TEXT}">3. Подставим точку (3; 3):</text>')
    parts.append(f'<text x="480" y="220" font-family="{FONT}" font-size="13" fill="{INDIGO}">3 = k / (3 − 2) + 1 ⇒ k = 2</text>')
    parts.append(f'<rect x="466" y="242" width="246" height="36" rx="9" fill="{BG}" stroke="{INDIGO}" stroke-width="1.3"/>')
    parts.append(f'<text x="589" y="265" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">f(x) = 2 / (x − 2) + 1</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege11_parabola() -> str:
    w, h = 760, 330
    ox, oy, s = 170, 235, 36
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Поиск коэффициента a параболы по вершине и шагу на 1 клетку</text>',
        f'<line x1="60" y1="{oy}" x2="395" y2="{oy}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(399, oy, 1, 0, AXIS),
        f'<line x1="{ox}" y1="295" x2="{ox}" y2="75" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(ox, 71, 0, -1, AXIS),
    ]
    # Parabola y = 0.5*(x-2)^2 - 1? Better y = (x-2)^2 - 1 so step 1 -> +1 (super clear)
    pts = []
    for i in range(60):
        xv = -0.3 + 4.6 * i / 59
        yv = (xv - 2.0) ** 2 - 1.0
        if yv <= 4.3:
            pts.append(f'{ox + xv*s:.1f},{oy - yv*s:.1f}')
    parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    vx, vy = ox + 2 * s, oy - (-1) * s
    px, py = ox + 3 * s, oy - 0 * s
    parts.append(f'<line x1="{vx}" y1="{vy}" x2="{px}" y2="{vy}" stroke="{EMERALD}" stroke-width="2.5"/>')
    parts.append(f'<line x1="{px}" y1="{vy}" x2="{px}" y2="{py}" stroke="{ROSE}" stroke-width="2.5"/>')
    parts.append(f'<text x="{(vx+px)/2}" y="{vy-7}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">+1</text>')
    parts.append(f'<text x="{px+10}" y="{(vy+py)/2+4}" font-family="{FONT}" font-size="12" fill="{ROSE}">Δy = a</text>')
    parts.append(f'<circle cx="{vx}" cy="{vy}" r="6" fill="{INDIGO}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<text x="{vx}" y="{vy+26}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">вершина (2; −1)</text>')
    parts.append(f'<circle cx="{px}" cy="{py}" r="6" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<rect x="444" y="80" width="290" height="206" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>')
    parts.append(f'<text x="466" y="110" font-family="{FONT}" font-size="14" fill="{EMERALD}">Формула через вершину</text>')
    parts.append(f'<text x="466" y="142" font-family="{FONT}" font-size="14" fill="{TEXT}">f(x) = a(x − x₀)² + y₀</text>')
    parts.append(f'<text x="466" y="176" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Сдвиг от вершины на 1 клетку</text>')
    parts.append(f'<text x="478" y="196" font-family="{FONT}" font-size="12.5" fill="{ROSE}">вправо даёт подъём ровно на a!</text>')
    parts.append(f'<text x="466" y="226" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• На 2 клетки вправо → 4a</text>')
    parts.append(f'<text x="466" y="258" font-family="{FONT}" font-size="12" fill="{MUTED}">Пример: f(x) = 1·(x−2)² − 1 = x² − 4x + 3</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege11_trig() -> str:
    w, h = 760, 320
    ox, oy = 110, 180
    sx, sy = 44, 38
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Считывание синусоиды / косинусоиды: a · cos(x) + b</text>',
        f'<line x1="55" y1="{oy}" x2="430" y2="{oy}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(434, oy, 1, 0, AXIS),
        f'<line x1="{ox}" y1="285" x2="{ox}" y2="75" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(ox, 71, 0, -1, AXIS),
    ]
    # f(x) = 1.5*cos(x) + 0.5 => y_max=2, y_min=-1, mid=0.5, amp=1.5
    parts.append(f'<line x1="60" y1="{oy-2*sy}" x2="420" y2="{oy-2*sy}" stroke="{ROSE}" stroke-width="1.5" stroke-dasharray="5 4"/>')
    parts.append(f'<text x="{ox+12}" y="{oy-2*sy-7}" font-family="{FONT}" font-size="11.5" fill="{ROSE}">y_max = 2</text>')
    parts.append(f'<line x1="60" y1="{oy+1*sy}" x2="420" y2="{oy+1*sy}" stroke="{BLUE}" stroke-width="1.5" stroke-dasharray="5 4"/>')
    parts.append(f'<text x="{ox+12}" y="{oy+1*sy+15}" font-family="{FONT}" font-size="11.5" fill="{BLUE}">y_min = −1</text>')
    parts.append(f'<line x1="60" y1="{oy-0.5*sy}" x2="420" y2="{oy-0.5*sy}" stroke="{EMERALD}" stroke-width="2" stroke-dasharray="8 5"/>')
    parts.append(f'<text x="366" y="{oy-0.5*sy-6}" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">b = 0,5</text>')
    pts = []
    for i in range(80):
        xv = -1.0 + 7.8 * i / 79
        yv = 1.5 * math.cos(xv) + 0.5
        pts.append(f'{ox + xv*sx:.1f},{oy - yv*sy:.1f}')
    parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    # Amplitude arrow
    parts.append(f'<line x1="{ox}" y1="{oy-0.5*sy}" x2="{ox}" y2="{oy-2*sy}" stroke="{AMBER}" stroke-width="3"/>')
    parts.append(f'<text x="{ox+8}" y="{oy-1.25*sy+4}" font-family="{FONT}" font-size="12" fill="{AMBER}">a = 1,5</text>')
    # Formula card
    parts.append(f'<rect x="458" y="80" width="276" height="196" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="2"/>')
    parts.append(f'<text x="480" y="112" font-family="{FONT}" font-size="14" fill="{INDIGO}">Две универсальные формулы:</text>')
    parts.append(f'<text x="480" y="146" font-family="{FONT}" font-size="13.5" fill="{AMBER}">a = (y_max − y_min) / 2</text>')
    parts.append(f'<text x="480" y="176" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">b = (y_max + y_min) / 2</text>')
    parts.append(f'<text x="480" y="214" font-family="{FONT}" font-size="12" fill="{TEXT}">• При x = 0 график вверху → a &gt; 0</text>')
    parts.append(f'<text x="480" y="236" font-family="{FONT}" font-size="12" fill="{TEXT}">• При x = 0 график внизу → a &lt; 0</text>')
    parts.append(f'<text x="480" y="260" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Пример: a = (2 − (−1))/2 = 1,5; b = 0,5</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege8_tangent() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Геометрический смысл производной: f′(x₀) = tg α = ±Δy / Δx</text>',
    ]
    # Left: increasing tangent (+3/4 = +0.75)
    parts.append(f'<rect x="30" y="60" width="335" height="232" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>')
    parts.append(f'<text x="197" y="88" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{EMERALD}">Касательная РАСТЁТ → знак «+»</text>')
    parts.append(f'<line x1="70" y1="242" x2="320" y2="118" stroke="{INDIGO}" stroke-width="3"/>')
    parts.append(f'<line x1="118" y1="218" x2="262" y2="218" stroke="{AXIS}" stroke-width="2" stroke-dasharray="5 4"/>')
    parts.append(f'<line x1="262" y1="218" x2="262" y2="147" stroke="{EMERALD}" stroke-width="2.5"/>')
    parts.append(f'<circle cx="118" cy="218" r="5.5" fill="{INDIGO}" stroke="{BG}" stroke-width="1.5"/>')
    parts.append(f'<circle cx="262" cy="147" r="5.5" fill="{INDIGO}" stroke="{BG}" stroke-width="1.5"/>')
    parts.append(f'<text x="190" y="238" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Δx = 4</text>')
    parts.append(f'<text x="274" y="186" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">Δy = 3</text>')
    parts.append(f'<text x="197" y="274" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">f′(x₀) = +3 / 4 = +0,75</text>')
    # Right: decreasing tangent (-4/2 = -2)
    parts.append(f'<rect x="395" y="60" width="335" height="232" rx="14" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.8"/>')
    parts.append(f'<text x="562" y="88" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{ROSE}">Касательная УБЫВАЕТ → знак «−»</text>')
    parts.append(f'<line x1="468" y1="110" x2="648" y2="248" stroke="{INDIGO}" stroke-width="3"/>')
    parts.append(f'<line x1="504" y1="226" x2="620" y2="226" stroke="{AXIS}" stroke-width="2" stroke-dasharray="5 4"/>')
    parts.append(f'<line x1="504" y1="138" x2="504" y2="226" stroke="{ROSE}" stroke-width="2.5"/>')
    parts.append(f'<circle cx="504" cy="138" r="5.5" fill="{INDIGO}" stroke="{BG}" stroke-width="1.5"/>')
    parts.append(f'<circle cx="620" cy="226" r="5.5" fill="{INDIGO}" stroke="{BG}" stroke-width="1.5"/>')
    parts.append(f'<text x="562" y="244" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Δx = 2</text>')
    parts.append(f'<text x="454" y="186" text-anchor="end" font-family="{FONT}" font-size="12.5" fill="{ROSE}">Δy = 4</text>')
    parts.append(f'<text x="562" y="274" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{ROSE}">f′(x₀) = −4 / 2 = −2</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege8_f_vs_fprime() -> str:
    w, h = 760, 410
    ox, s = 380, 62
    y_top, y_bot = 152, 315
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Главная связка №8: график f(x) сверху и f′(x) снизу</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: f(x) = x³/3 − x  и  f′(x) = x² − 1  (максимум при x = −1, минимум при x = +1)</text>',
        # Vertical correspondence lines at x = -1 and x = +1
        f'<line x1="{ox-s}" y1="78" x2="{ox-s}" y2="375" stroke="{ROSE}" stroke-width="1.6" stroke-dasharray="6 5"/>',
        f'<line x1="{ox+s}" y1="78" x2="{ox+s}" y2="375" stroke="{EMERALD}" stroke-width="1.6" stroke-dasharray="6 5"/>',
        # Top axis: f(x)
        f'<line x1="90" y1="{y_top}" x2="670" y2="{y_top}" stroke="{AXIS}" stroke-width="1.6"/>',
        f'<text x="98" y="96" font-family="{FONT}" font-size="14" fill="{INDIGO}">y = f(x)  (сама функция)</text>',
        # Bottom axis: f'(x)
        f'<line x1="90" y1="{y_bot}" x2="670" y2="{y_bot}" stroke="{AXIS}" stroke-width="1.6"/>',
        f'<text x="98" y="256" font-family="{FONT}" font-size="14" fill="{PURPLE}">y = f′(x)  (производная)</text>',
    ]
    # Curve f(x) = x^3/3 - x (scaled by 50 vertically)
    pts_f = []
    for i in range(80):
        xv = -2.4 + 4.8 * i / 79
        yv = (xv ** 3) / 3.0 - xv
        pts_f.append(f'{ox + xv*s:.1f},{y_top - yv*50:.1f}')
    parts.append(f'<polyline points="{" ".join(pts_f)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    # Curve f'(x) = x^2 - 1 (scaled by 26 vertically)
    pts_fp = []
    for i in range(80):
        xv = -2.2 + 4.4 * i / 79
        yv = xv ** 2 - 1.0
        pts_fp.append(f'{ox + xv*s:.1f},{y_bot - yv*26:.1f}')
    parts.append(f'<polyline points="{" ".join(pts_fp)}" fill="none" stroke="{PURPLE}" stroke-width="3"/>')
    # Sign labels on bottom graph
    parts.append(f'<text x="{ox-1.6*s}" y="{y_bot-24}" text-anchor="middle" font-family="{FONT}" font-size="15" fill="{EMERALD}">+ (растёт)</text>')
    parts.append(f'<text x="{ox}" y="{y_bot+42}" text-anchor="middle" font-family="{FONT}" font-size="15" fill="{ROSE}">− (убывает)</text>')
    parts.append(f'<text x="{ox+1.6*s}" y="{y_bot-24}" text-anchor="middle" font-family="{FONT}" font-size="15" fill="{EMERALD}">+ (растёт)</text>')
    # Dots
    parts.append(f'<circle cx="{ox-s}" cy="{y_top - (2/3)*50:.1f}" r="6" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<text x="{ox-s}" y="{y_top - (2/3)*50 - 12:.1f}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">MAX (x=−1)</text>')
    parts.append(f'<circle cx="{ox+s}" cy="{y_top + (2/3)*50:.1f}" r="6" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<text x="{ox+s}" y="{y_top + (2/3)*50 + 20:.1f}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">MIN (x=1)</text>')
    parts.append(f'<circle cx="{ox-s}" cy="{y_bot}" r="6" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<circle cx="{ox+s}" cy="{y_bot}" r="6" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<rect x="115" y="370" width="530" height="28" rx="8" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.3"/>')
    parts.append(f'<text x="{w/2}" y="388" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">На f′(x) экстремум f(x) — это пересечение с осью Ox (+→− макс., −→+ мин.)!</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege8_area() -> str:
    w, h = 760, 290
    ox, oy = 110, 232
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Первообразная и площадь криволинейной трапеции</text>',
        f'<line x1="70" y1="{oy}" x2="430" y2="{oy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(434, oy, 1, 0, AXIS),
        f'<line x1="{ox}" y1="260" x2="{ox}" y2="70" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox, 66, 0, -1, AXIS),
    ]
    # Shaded area under y = f(x) from x=170 to x=350
    curve_pts = []
    for i in range(40):
        px = 170 + 180 * i / 39
        t = (px - 170) / 180
        py = 165 - 60 * math.sin(t * math.pi * 0.9) - 25 * t
        curve_pts.append((px, py))
    poly = [f'170,{oy}'] + [f'{x:.1f},{y:.1f}' for x, y in curve_pts] + [f'350,{oy}']
    parts.append(f'<polygon points="{" ".join(poly)}" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>')
    parts.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x,y in curve_pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    parts.append(f'<text x="170" y="{oy+20}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">a</text>')
    parts.append(f'<text x="350" y="{oy+20}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">b</text>')
    parts.append(f'<text x="260" y="185" text-anchor="middle" font-family="{FONT}" font-size="15" fill="{INDIGO}">S</text>')
    parts.append(f'<rect x="462" y="84" width="268" height="162" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="2"/>')
    parts.append(f'<text x="484" y="116" font-family="{FONT}" font-size="14" fill="{INDIGO}">Формула Ньютона — Лейбница</text>')
    parts.append(f'<text x="596" y="154" text-anchor="middle" font-family="{FONT}" font-size="20" fill="{TEXT}">S = F(b) − F(a)</text>')
    parts.append(f'<text x="484" y="190" font-family="{FONT}" font-size="12" fill="{TEXT}">• F′(x) = f(x)  — обратна производной</text>')
    parts.append(f'<text x="484" y="214" font-family="{FONT}" font-size="12" fill="{MUTED}">• Если дан график F(x) — ищем</text>')
    parts.append(f'<text x="496" y="232" font-family="{FONT}" font-size="12" fill="{MUTED}">нуль f(x) в точках экстремума F(x)</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege12_signs() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="35" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Метод интервалов для знаков производной f′(x)</text>',
        f'<line x1="70" y1="150" x2="690" y2="150" stroke="{AXIS}" stroke-width="2.5"/>',
        arrow_head(694, 150, 1, 0, AXIS),
        f'<text x="704" y="155" font-family="{FONT}" font-size="14" fill="{AXIS}">x</text>',
        f'<circle cx="270" cy="150" r="8" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="490" cy="150" r="8" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<text x="270" y="180" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">x_max</text>',
        f'<text x="490" y="180" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">x_min</text>',
        # Signs above
        f'<text x="170" y="128" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{EMERALD}">+</text>',
        f'<text x="380" y="128" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{ROSE}">−</text>',
        f'<text x="590" y="128" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{EMERALD}">+</text>',
        # Arrows below
        f'<text x="170" y="210" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">↗ f(x) растёт</text>',
        f'<text x="380" y="210" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{ROSE}">↘ f(x) убывает</text>',
        f'<text x="590" y="210" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">↗ f(x) растёт</text>',
        # Top tags
        f'<rect x="195" y="72" width="150" height="30" rx="9" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.5"/>',
        f'<text x="270" y="92" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{ROSE}">+ → − : МАКСИМУМ</text>',
        f'<rect x="415" y="72" width="150" height="30" rx="9" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.5"/>',
        f'<text x="490" y="92" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">− → + : МИНИМУМ</text>',
        f'<text x="{w/2}" y="246" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">Если знак производной не меняется (+ → + или − → −), экстремума в этой точке НЕТ!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege12_trap() -> str:
    w, h = 760, 260
    parts = [
        f'<text x="{w/2}" y="35" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Главная ловушка №12: «точка» (x) vs «значение» (y)</text>',
        f'<rect x="36" y="64" width="330" height="168" rx="15" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="201" y="98" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{INDIGO}">«Найдите ТОЧКУ максимума»</text>',
        f'<rect x="116" y="116" width="170" height="44" rx="11" fill="{BG}" stroke="{INDIGO}" stroke-width="1.6"/>',
        f'<text x="201" y="145" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{INDIGO}">Ответ: x</text>',
        f'<text x="201" y="188" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Слово «точка» → координата на оси Ox.</text>',
        f'<text x="201" y="210" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">Подставлять в y = f(x) НЕ нужно!</text>',
        f'<rect x="394" y="64" width="330" height="168" rx="15" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="2"/>',
        f'<text x="559" y="98" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{AMBER}">«Найдите НАИБ./НАИМ. ЗНАЧЕНИЕ»</text>',
        f'<rect x="444" y="116" width="230" height="44" rx="11" fill="{BG}" stroke="{AMBER}" stroke-width="1.6"/>',
        f'<text x="559" y="145" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{AMBER}">Ответ: y = f(x)</text>',
        f'<text x="559" y="188" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Слово «значение» → координата на оси Oy.</text>',
        f'<text x="559" y="210" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">Проверьте и критические точки, и концы [a; b]!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'func-transformations.svg': make_func_transformations(),
    'func-asymptotes-atlas.svg': make_func_asymptotes(),
    'ege11-hyperbola-read.svg': make_ege11_hyperbola(),
    'ege11-parabola-vertex.svg': make_ege11_parabola(),
    'ege11-trig-read.svg': make_ege11_trig(),
    'ege8-tangent-slope.svg': make_ege8_tangent(),
    'ege8-f-vs-fprime.svg': make_ege8_f_vs_fprime(),
    'ege8-antiderivative-area.svg': make_ege8_area(),
    'ege12-derivative-signs.svg': make_ege12_signs(),
    'ege12-x-vs-y-trap.svg': make_ege12_trap(),
}

if __name__ == '__main__':
    allowed = {'svg', 'g', 'path', 'line', 'circle', 'ellipse', 'rect', 'polyline', 'polygon', 'text', 'tspan'}
    for fname, content in ASSETS.items():
        p = OUT_DIR / fname
        p.write_text(content, encoding='utf-8')
        root = ET.fromstring(content.encode('utf-8'))
        for el in root.iter():
            tag = el.tag.rsplit('}', 1)[-1]
            assert tag in allowed, f'{fname}: forbidden tag <{tag}>'
        print(f'OK {fname}: {len(content)} bytes')
