"""Generate clean light-theme SVG illustrations for Wave 6 (EGE Profile Math: 204, 18, 19)."""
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


def make_param0_roots() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Расположение корней квадратного трёхчлена (старший коэф. p &gt; 0)</text>',
    ]
    cards = [
        (24, 'Оба корня больше M', EMERALD_SOFT, EMERALD, 'D ≥ 0, f(M) &gt; 0, x₀ &gt; M', 'both_gt'),
        (266, 'M между корнями', ROSE_SOFT, ROSE, 'f(M) &lt; 0  (D &gt; 0 само!)', 'between'),
        (508, 'Оба корня внутри (A; B)', INDIGO_SOFT, INDIGO, 'D ≥ 0, f(A)&gt;0, f(B)&gt;0, A&lt;x₀&lt;B', 'inside'),
    ]
    for x, title, bg, fg, cond, kind in cards:
        parts.append(f'<rect x="{x}" y="58" width="228" height="208" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x+114}" y="84" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{fg}">{title}</text>')
        ay = 166
        parts.append(f'<line x1="{x+20}" y1="{ay}" x2="{x+208}" y2="{ay}" stroke="{AXIS}" stroke-width="1.8"/>')
        if kind == 'both_gt':
            cx = x + 136
            pts = [f'{cx + t*26:.1f},{ay + 24 - 0.8*(t*t)*24:.1f}' for t in [-2.0 + 0.2*i for i in range(21)]]
            # Wait: y upward means minus t^2 for downward? No, parabola opening UP: y = ay + 24 - k*t^2!
            pts = [f'{cx + t*26:.1f},{ay + 24 - (t*t)*18:.1f}' for t in [-2.1 + 0.2*i for i in range(22)]]
            parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{fg}" stroke-width="2.5"/>')
            mx = x + 58
            parts.append(f'<circle cx="{mx}" cy="{ay}" r="4.5" fill="{ROSE}"/>')
            parts.append(f'<text x="{mx}" y="{ay+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">M</text>')
            parts.append(f'<text x="{cx}" y="{ay+38}" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{fg}">x₀</text>')
        elif kind == 'between':
            cx = x + 114
            pts = [f'{cx + t*26:.1f},{ay + 26 - (t*t)*16:.1f}' for t in [-2.3 + 0.2*i for i in range(24)]]
            parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{fg}" stroke-width="2.5"/>')
            mx = cx + 8
            parts.append(f'<circle cx="{mx}" cy="{ay}" r="4.5" fill="{INDIGO}"/>')
            parts.append(f'<text x="{mx}" y="{ay-10}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{INDIGO}">M</text>')
        else:
            cx = x + 114
            pts = [f'{cx + t*24:.1f},{ay + 24 - (t*t)*18:.1f}' for t in [-2.1 + 0.2*i for i in range(22)]]
            parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{fg}" stroke-width="2.5"/>')
            parts.append(f'<circle cx="{x+44}" cy="{ay}" r="4.5" fill="{ROSE}"/>')
            parts.append(f'<circle cx="{x+184}" cy="{ay}" r="4.5" fill="{ROSE}"/>')
            parts.append(f'<text x="{x+44}" y="{ay+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">A</text>')
            parts.append(f'<text x="{x+184}" y="{ay+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">B</text>')
        parts.append(f'<rect x="{x+12}" y="218" width="204" height="34" rx="8" fill="{BG}" stroke="{fg}" stroke-width="1.2"/>')
        parts.append(f'<text x="{x+114}" y="239" text-anchor="middle" font-family="{FONT}" font-size="10.8" fill="{fg}">{cond}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_param0_shift_pencil() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Два главных движения прямой в задачах с параметром</text>',
        # Left: parallel shift y = kx + a
        f'<rect x="26" y="58" width="342" height="208" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Параллельный сдвиг: y = x + a</text>',
        f'<line x1="66" y1="192" x2="328" y2="192" stroke="{AXIS}" stroke-width="1.6"/>',
        f'<line x1="197" y1="226" x2="197" y2="104" stroke="{AXIS}" stroke-width="1.6"/>',
        f'<line x1="112" y1="224" x2="220" y2="116" stroke="{BLUE}" stroke-width="2"/>',
        f'<line x1="142" y1="224" x2="250" y2="116" stroke="{INDIGO}" stroke-width="2.6"/>',
        f'<line x1="172" y1="224" x2="280" y2="116" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="197" y="248" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">Наклон фиксирован (k = 1), едет вверх/вниз на a</text>',
        # Right: pencil y - y0 = a(x - x0)
        f'<rect x="392" y="58" width="342" height="208" rx="14" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{ROSE}">Пучок прямых: y − y₀ = a(x − x₀)</text>',
        f'<line x1="432" y1="192" x2="694" y2="192" stroke="{AXIS}" stroke-width="1.6"/>',
        f'<line x1="563" y1="226" x2="563" y2="104" stroke="{AXIS}" stroke-width="1.6"/>',
    ]
    px, py = 532, 162
    for dx, dy, col in ((90, 0, BLUE), (90, -45, INDIGO), (90, 45, EMERALD), (40, -56, AMBER)):
        parts.append(f'<line x1="{px-dx}" y1="{py-dy}" x2="{px+dx}" y2="{py+dy}" stroke="{col}" stroke-width="2"/>')
    parts += [
        f'<circle cx="{px}" cy="{py}" r="5.5" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>',
        f'<text x="{px-10}" y="{py-10}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{ROSE}">(x₀; y₀)</text>',
        f'<text x="563" y="248" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">Вращается вокруг неподвижной точки (x₀; y₀)!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_param0_circle_tangent() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Окружность: касание (d = R) и ловушка полуокружности</text>',
        # Left: tangent condition d = R
        f'<rect x="26" y="58" width="342" height="208" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Касание прямой и окружности</text>',
        f'<circle cx="170" cy="164" r="52" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2.4"/>',
        f'<circle cx="170" cy="164" r="4" fill="{INDIGO}"/>',
        f'<line x1="170" y1="164" x2="207" y2="127" stroke="{ROSE}" stroke-width="2.2"/>',
        f'<line x1="146" y1="66" x2="268" y2="188" stroke="{EMERALD}" stroke-width="2.4"/>',
        f'<text x="194" y="156" font-family="{FONT}" font-size="12" fill="{ROSE}">d = R</text>',
        f'<text x="160" y="178" text-anchor="end" font-family="{FONT}" font-size="11" fill="{INDIGO}">(x₀; y₀)</text>',
        f'<text x="197" y="246" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">d = |Ax₀ + By₀ + C| / √(A² + B²) = R</text>',
        # Right: semicircle trap y = sqrt(R^2 - x^2)
        f'<rect x="392" y="58" width="342" height="208" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{AMBER}">Ловушка полуокружности!</text>',
        f'<line x1="450" y1="184" x2="676" y2="184" stroke="{AXIS}" stroke-width="1.8"/>',
        f'<line x1="563" y1="226" x2="563" y2="104" stroke="{AXIS}" stroke-width="1.8"/>',
        # Lower forbidden dashed semicircle
        f'<path d="M 505 184 A 58 58 0 0 0 621 184" fill="none" stroke="#94A3B8" stroke-width="1.8" stroke-dasharray="5 4"/>',
        # Upper active semicircle
        f'<path d="M 505 184 A 58 58 0 0 1 621 184" fill="none" stroke="{EMERALD}" stroke-width="3.6"/>',
        f'<text x="563" y="118" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">только верх (y ≥ 0)</text>',
        f'<text x="563" y="220" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">нижней дуги НЕТ</text>',
        f'<text x="563" y="248" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">y = √(R² − x²)  ⇔  x² + y² = R² и y ≥ 0</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege18_xoa_scan() -> str:
    w, h = 760, 310
    ox, oy = 180, 224
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Плоскость xOa: сканирование горизонталями a = const</text>',
        f'<line x1="56" y1="{oy}" x2="404" y2="{oy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(408, oy, 1, 0, AXIS),
        f'<text x="416" y="{oy+4}" font-family="{FONT}" font-size="12.5" fill="{AXIS}">x</text>',
        f'<line x1="{ox}" y1="274" x2="{ox}" y2="70" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox, 66, 0, -1, AXIS),
        f'<text x="{ox-10}" y="76" text-anchor="end" font-family="{FONT}" font-size="12.5" fill="{AXIS}">a</text>',
    ]
    # Parabola a = (x-1)^2 - 1 (vertex at x=1 -> 220, a=-1 -> 260? Better a = x^2*0.015 -> shifted upward!)
    pts = []
    for i in range(60):
        xv = -2.2 + 4.4 * i / 59
        av = xv * xv
        pts.append(f'{ox + xv*52:.1f},{oy - av*26:.1f}')
    parts += [
        f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>',
        # Excluded ODZ vertical line x = 1
        f'<line x1="{ox+52}" y1="74" x2="{ox+52}" y2="270" stroke="{ROSE}" stroke-width="1.6" stroke-dasharray="6 4"/>',
        f'<text x="{ox+58}" y="88" font-family="{FONT}" font-size="11" fill="{ROSE}">ОДЗ: x ≠ 1</text>',
        # Hollow point (1, 1)
        f'<circle cx="{ox+52}" cy="{oy-26}" r="6" fill="{BG}" stroke="{ROSE}" stroke-width="2.6"/>',
        # Horizontal scan lines
        f'<line x1="66" y1="{oy}" x2="394" y2="{oy}" stroke="{EMERALD}" stroke-width="1.8" stroke-dasharray="5 4"/>',
        f'<line x1="66" y1="{oy-26}" x2="394" y2="{oy-26}" stroke="{AMBER}" stroke-width="1.8" stroke-dasharray="5 4"/>',
        f'<line x1="66" y1="{oy-70}" x2="394" y2="{oy-70}" stroke="{EMERALD}" stroke-width="1.8" stroke-dasharray="5 4"/>',
        f'<text x="72" y="{oy-6}" font-family="{FONT}" font-size="10.5" fill="{EMERALD}">a = 0 → 1 кор.</text>',
        f'<text x="72" y="{oy-32}" font-family="{FONT}" font-size="10.5" fill="{AMBER}">a = 1 → 1 кор.!</text>',
        f'<text x="72" y="{oy-76}" font-family="{FONT}" font-size="10.5" fill="{EMERALD}">a &gt; 1 → 2 кор.</text>',
        # Right summary box
        f'<rect x="444" y="68" width="290" height="206" rx="14" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.8"/>',
        f'<text x="466" y="98" font-family="{FONT}" font-size="14" fill="{INDIGO}">Алгоритм чтения в xOa</text>',
        f'<text x="466" y="130" font-family="{FONT}" font-size="12" fill="{TEXT}">1. Нарисуйте график a = f(x).</text>',
        f'<text x="466" y="156" font-family="{FONT}" font-size="12" fill="{ROSE}">2. Выколите запрещённые линии ОДЗ.</text>',
        f'<text x="466" y="182" font-family="{FONT}" font-size="12" fill="{TEXT}">3. Ведите линейку a = const снизу</text>',
        f'<text x="480" y="200" font-family="{FONT}" font-size="12" fill="{TEXT}">вверх и считайте пересечения!</text>',
        f'<text x="466" y="232" font-family="{FONT}" font-size="12" fill="{EMERALD}">4. Все критические a (вершины,</text>',
        f'<text x="480" y="250" font-family="{FONT}" font-size="12" fill="{EMERALD}">касания, дыры) считаем ТОЧНО.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege18_xoy_module() -> str:
    w, h = 760, 290
    ox, oy = 210, 178
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Плоскость xOy: окружность и подвижная «галочка» y = |x − a|</text>',
        f'<line x1="60" y1="{oy}" x2="386" y2="{oy}" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(390, oy, 1, 0, AXIS),
        f'<line x1="{ox}" y1="252" x2="{ox}" y2="70" stroke="{AXIS}" stroke-width="1.8"/>',
        arrow_head(ox, 66, 0, -1, AXIS),
        # Fixed circle x^2 + y^2 = r^2
        f'<circle cx="{ox}" cy="{oy}" r="56" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2.5"/>',
        # Moving V-shapes (tangent right, centered, far left)
        f'<polyline points="{ox-136},{oy-76} {ox-60},{oy} {ox+16},{oy-76}" fill="none" stroke="{MUTED}" stroke-width="1.8" stroke-dasharray="4 3"/>',
        f'<polyline points="{ox-78},{oy-78} {ox},{oy} {ox+78},{oy-78}" fill="none" stroke="{EMERALD}" stroke-width="2.6"/>',
        f'<polyline points="{ox-16},{oy-76} {ox+79},{oy} {ox+155},{oy-76}" fill="none" stroke="{ROSE}" stroke-width="2.4"/>',
        f'<circle cx="{ox+79}" cy="{oy}" r="4.5" fill="{ROSE}"/>',
        f'<text x="{ox+79}" y="{oy+18}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{ROSE}">a = R√2</text>',
        f'<text x="{ox+8}" y="{oy+18}" text-anchor="start" font-family="{FONT}" font-size="11" fill="{EMERALD}">a = 0</text>',
        # Right explanation
        f'<rect x="424" y="68" width="310" height="188" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="446" y="98" font-family="{FONT}" font-size="14" fill="{INDIGO}">Моменты касания «галочки»:</text>',
        f'<text x="446" y="130" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Ветвь y = x − a (или −x + a) касается</text>',
        f'<text x="446" y="150" font-family="{FONT}" font-size="12.5" fill="{TEXT}">окружности x² + y² = R², когда</text>',
        f'<text x="446" y="176" font-family="{FONT}" font-size="13" fill="{ROSE}">d = |a| / √2 = R  ⇔  a = ±R√2!</text>',
        f'<text x="446" y="210" font-family="{FONT}" font-size="12" fill="{EMERALD}">При |a| &lt; R√2 — пересекают (2 или 4).</text>',
        f'<text x="446" y="232" font-family="{FONT}" font-size="12" fill="{MUTED}">При a = ±R — вершина ровно на окр.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege18_symmetry() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Метод симметрии (инвариантности): НЕОБХОДИМОСТЬ + ДОСТАТОЧНОСТЬ</text>',
        # Step 1
        f'<rect x="28" y="68" width="214" height="162" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="135" y="98" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">Шаг 1. Симметрия</text>',
        f'<text x="135" y="128" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Если x₀ — корень,</text>',
        f'<text x="135" y="148" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">то −x₀ (или x* − x₀)</text>',
        f'<text x="135" y="168" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">ТОЖЕ корень!</text>',
        f'<text x="135" y="206" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Корни ходят парами!</text>',
        arrow_head(264, 149, 1, 0, AXIS, 9),
        f'<line x1="246" y1="149" x2="262" y2="149" stroke="{AXIS}" stroke-width="2.2"/>',
        # Step 2
        f'<rect x="272" y="68" width="214" height="162" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>',
        f'<text x="379" y="98" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{AMBER}">Шаг 2. Необходимость</text>',
        f'<text x="379" y="128" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Нечётное число корней</text>',
        f'<text x="379" y="148" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">возможно, только если</text>',
        f'<text x="379" y="172" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{AMBER}">x = 0 (центр симметрии!)</text>',
        f'<text x="379" y="206" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Находим кандидатов a₁, a₂…</text>',
        arrow_head(508, 149, 1, 0, AXIS, 9),
        f'<line x1="490" y1="149" x2="506" y2="149" stroke="{AXIS}" stroke-width="2.2"/>',
        # Step 3
        f'<rect x="516" y="68" width="216" height="162" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="624" y="98" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">Шаг 3. Достаточность</text>',
        f'<text x="624" y="128" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Подставляем КАЖДОЕ aᵢ</text>',
        f'<text x="624" y="148" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">в исходное уравнение и</text>',
        f'<text x="624" y="168" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">считаем ВСЕ корни!</text>',
        f'<text x="624" y="206" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">Без шага 3 → 0–1 балл!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege19_scoring_map() -> str:
    w, h = 760, 260
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Карта 4 первичных баллов задания №19 (ФИПИ)</text>',
    ]
    cols = [
        (26, 'Пункт (а) · 1 балл', '«ДА» → ОДИН ПРИМЕР', 'Выпишите конкретные числа', 'и проверьте ВСЕ условия!', EMERALD_SOFT, EMERALD),
        (266, 'Пункт (б) · 1 балл', '«НЕТ» → ДОКАЗАТЕЛЬСТВО', 'От противного: чётность,', 'остатки, оценка суммы.', AMBER_SOFT, AMBER),
        (506, 'Пункт (в) · 2 балла', 'ОЦЕНКА + ПРИМЕР', '1) Доказать границу (≤ или ≥)', '2) Показать рабочий пример!', INDIGO_SOFT, INDIGO),
    ]
    for x, badge, title, l1, l2, bg, fg in cols:
        parts += [
            f'<rect x="{x}" y="60" width="226" height="172" rx="14" fill="{bg}" stroke="{fg}" stroke-width="2"/>',
            f'<rect x="{x+16}" y="78" width="194" height="30" rx="9" fill="{fg}"/>',
            f'<text x="{x+113}" y="98" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{BG}">{badge}</text>',
            f'<text x="{x+113}" y="138" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{TEXT}">{title}</text>',
            f'<text x="{x+113}" y="168" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">{l1}</text>',
            f'<text x="{x+113}" y="190" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">{l2}</text>',
        ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege19_mod9() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Золотое свойство ЕГЭ №19: n ≡ S(n) (mod 9)</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Число и сумма его цифр ВСЕГДА дают одинаковый остаток при делении на 9 (и на 3!)</text>',
        # Formula cards
        f'<rect x="34" y="78" width="330" height="86" rx="13" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="199" y="108" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Почему это работает?</text>',
        f'<text x="199" y="134" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">100a + 10b + c = 99a + 9b + (a + b + c)</text>',
        f'<text x="199" y="152" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Значит n − S(n) ВСЕГДА делится на 9!</text>',
        f'<rect x="396" y="78" width="330" height="86" rx="13" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="561" y="108" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">Что это даёт в задачах?</text>',
        f'<text x="561" y="134" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">S(n) не меняется при перестановке цифр</text>',
        f'<text x="561" y="152" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Разность двух перестановок делится на 9!</text>',
        # Remainders 0..8 strip
        f'<text x="{w/2}" y="192" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{AXIS}">9 возможных остатков при делении на 9:</text>',
    ]
    for r in range(9):
        x = 64 + r * 72
        col = EMERALD if r == 0 else INDIGO
        bg = EMERALD_SOFT if r == 0 else CARD
        parts.append(f'<rect x="{x}" y="204" width="56" height="38" rx="9" fill="{bg}" stroke="{col}" stroke-width="1.5"/>')
        parts.append(f'<text x="{x+28}" y="229" text-anchor="middle" font-family="{FONT}" font-size="15" fill="{col}">{r}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege19_sum_invariant() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Нижняя оценка суммы k различных чисел и идея инварианта</text>',
        # Left: staircase 1+2+3+4+5
        f'<rect x="26" y="58" width="342" height="186" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">Минимум суммы k различных натуральных</text>',
    ]
    for i in range(5):
        bh = 18 + i * 16
        bx = 76 + i * 48
        by = 196 - bh
        parts.append(f'<rect x="{bx}" y="{by}" width="38" height="{bh}" rx="5" fill="{INDIGO}"/>')
        parts.append(f'<text x="{bx+19}" y="{by-6}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">{i+1}</text>')
    parts += [
        f'<text x="197" y="226" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">1 + 2 + … + k = k(k + 1) / 2</text>',
        # Right: invariants
        f'<rect x="392" y="58" width="342" height="186" rx="14" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{ROSE}">Что искать в задачах «на доске» (инвариант)?</text>',
        f'<text x="414" y="118" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Чётность суммы всех чисел</text>',
        f'<text x="414" y="144" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Остаток суммы по mod 3 или mod 9</text>',
        f'<text x="414" y="170" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Чётность числа нечётных чисел</text>',
        f'<text x="414" y="196" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Наименьший / наибольший элемент</text>',
        f'<text x="414" y="224" font-family="{FONT}" font-size="12" fill="{EMERALD}">Если величина не меняется — запрет доказан!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'param0-roots-location.svg': make_param0_roots(),
    'param0-shift-vs-pencil.svg': make_param0_shift_pencil(),
    'param0-circle-tangent.svg': make_param0_circle_tangent(),
    'ege18-xoa-scan.svg': make_ege18_xoa_scan(),
    'ege18-xoy-circle-module.svg': make_ege18_xoy_module(),
    'ege18-symmetry-scheme.svg': make_ege18_symmetry(),
    'ege19-scoring-map.svg': make_ege19_scoring_map(),
    'ege19-mod9-digits.svg': make_ege19_mod9(),
    'ege19-sum-bound-invariant.svg': make_ege19_sum_invariant(),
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
