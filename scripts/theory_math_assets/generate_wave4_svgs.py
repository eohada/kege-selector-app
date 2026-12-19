"""Generate clean light-theme SVG illustrations for Wave 4 (EGE Profile Math: 203, 1, 2, 3)."""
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


def make_geom0_angles_circle() -> str:
    w, h = 760, 350
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Ключевые углы: параллельные прямые и окружность</text>',
        # Left card: parallel lines + transversal
        f'<rect x="26" y="58" width="342" height="264" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="197" y="86" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Параллельные прямые a ∥ b и секущая c</text>',
        f'<line x1="60" y1="138" x2="334" y2="138" stroke="{INDIGO}" stroke-width="2.5"/>',
        f'<line x1="60" y1="216" x2="334" y2="216" stroke="{INDIGO}" stroke-width="2.5"/>',
        f'<line x1="120" y1="256" x2="274" y2="100" stroke="{AXIS}" stroke-width="2.4"/>',
        f'<text x="64" y="130" font-family="{FONT}" font-size="12" fill="{INDIGO}">a</text>',
        f'<text x="64" y="208" font-family="{FONT}" font-size="12" fill="{INDIGO}">b</text>',
        f'<text x="278" y="106" font-family="{FONT}" font-size="12" fill="{AXIS}">c</text>',
        # Angle dots/labels clearly placed
        f'<text x="255" y="156" font-family="{FONT}" font-size="13" fill="{EMERALD}">α</text>',
        f'<text x="166" y="206" font-family="{FONT}" font-size="13" fill="{EMERALD}">α</text>',
        f'<text x="198" y="130" font-family="{FONT}" font-size="13" fill="{ROSE}">β</text>',
        f'<text x="198" y="234" font-family="{FONT}" font-size="13" fill="{ROSE}">β</text>',
        f'<rect x="44" y="264" width="306" height="44" rx="9" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.2"/>',
        f'<text x="197" y="282" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">Накрест лежащие и соответственные равны</text>',
        f'<text x="197" y="299" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">Односторонние в сумме: α + β = 180°</text>',
        # Right card: circle angles
        f'<rect x="392" y="58" width="342" height="264" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="563" y="86" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">Центральный и вписанный углы</text>',
    ]
    cx, cy, r = 563, 182, 68
    a_rad, b_rad, p_rad = math.radians(215), math.radians(325), math.radians(95)
    ax, ay = cx + r * math.cos(a_rad), cy - r * math.sin(a_rad)
    bx, by = cx + r * math.cos(b_rad), cy - r * math.sin(b_rad)
    px, py = cx + r * math.cos(p_rad), cy - r * math.sin(p_rad)
    parts += [
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{BG}" stroke="{AXIS}" stroke-width="2"/>',
        # Highlighted lower arc AB
        f'<path d="M {ax:.1f} {ay:.1f} A {r} {r} 0 0 0 {bx:.1f} {by:.1f}" fill="none" stroke="{AMBER}" stroke-width="4.5"/>',
        # Inscribed angle APB
        f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" stroke="{EMERALD}" stroke-width="2.2"/>',
        f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{EMERALD}" stroke-width="2.2"/>',
        # Central angle AOB
        f'<line x1="{cx}" y1="{cy}" x2="{ax:.1f}" y2="{ay:.1f}" stroke="{ROSE}" stroke-width="2" stroke-dasharray="5 4"/>',
        f'<line x1="{cx}" y1="{cy}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{ROSE}" stroke-width="2" stroke-dasharray="5 4"/>',
        f'<circle cx="{cx}" cy="{cy}" r="4.5" fill="{ROSE}"/>',
        f'<circle cx="{ax:.1f}" cy="{ay:.1f}" r="4.5" fill="{TEXT}"/>',
        f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="4.5" fill="{TEXT}"/>',
        f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{EMERALD}"/>',
        f'<text x="{ax-12:.1f}" y="{ay+14:.1f}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">A</text>',
        f'<text x="{bx+12:.1f}" y="{by+14:.1f}" text-anchor="start" font-family="{FONT}" font-size="12" fill="{TEXT}">B</text>',
        f'<text x="{px:.1f}" y="{py-10:.1f}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">P</text>',
        f'<text x="{cx}" y="{cy+26}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">2α</text>',
        f'<text x="{cx+2}" y="{py+34:.1f}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">α</text>',
        f'<text x="{cx-10}" y="{cy-6}" text-anchor="end" font-family="{FONT}" font-size="11" fill="{MUTED}">O</text>',
        f'<rect x="410" y="264" width="306" height="44" rx="9" fill="{EMERALD_SOFT}" stroke="#A7F3D0" stroke-width="1.2"/>',
        f'<text x="563" y="282" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">∠APB = ½ · ∪AB = ½ · ∠AOB</text>',
        f'<text x="563" y="299" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">Опирается на диаметр ⇒ угол 90°</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_geom0_solids_scaling() -> str:
    w, h = 760, 360
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Объёмы тел и закон подобия (масштабирования)</text>',
    ]
    cards = [
        ('Призма / цилиндр', 'V = S_осн · h', 'S_бок = P_осн · h', INDIGO_SOFT, INDIGO),
        ('Пирамида / конус', 'V = ⅓ · S_осн · h', 'S_бок.кон = π r l', EMERALD_SOFT, EMERALD),
        ('Шар и сфера', 'V = ⁴⁄₃ · π R³', 'S_сф = 4 π R²', ROSE_SOFT, ROSE),
    ]
    for i, (title, f1, f2, bg, fg) in enumerate(cards):
        x = 26 + i * 242
        parts.append(f'<rect x="{x}" y="58" width="224" height="114" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x+112}" y="86" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{fg}">{title}</text>')
        parts.append(f'<rect x="{x+16}" y="98" width="192" height="30" rx="8" fill="{BG}" stroke="{fg}" stroke-width="1"/>')
        parts.append(f'<text x="{x+112}" y="118" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{TEXT}">{f1}</text>')
        parts.append(f'<text x="{x+112}" y="152" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">{f2}</text>')

    # Scaling law panel
    parts.append(f'<rect x="26" y="196" width="708" height="136" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>')
    parts.append(f'<text x="{w/2}" y="224" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{INDIGO}">Закон подобия: если все линейные размеры увеличить в k раз</text>')
    pillars = [
        ('Длины (r, h, a, d)', '× k', 'в 2 раза → ×2', BLUE_SOFT, BLUE),
        ('Площади (S_осн, S_полн)', '× k²', 'в 2 раза → ×4', AMBER_SOFT, AMBER),
        ('Объём (V)', '× k³', 'в 2 раза → ×8', PURPLE_SOFT, PURPLE),
    ]
    for i, (lbl, mult, ex, bg, fg) in enumerate(pillars):
        x = 50 + i * 228
        parts.append(f'<rect x="{x}" y="242" width="204" height="72" rx="11" fill="{bg}" stroke="{fg}" stroke-width="1.6"/>')
        parts.append(f'<text x="{x+102}" y="264" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">{lbl}</text>')
        parts.append(f'<text x="{x+102}" y="289" text-anchor="middle" font-family="{FONT}" font-size="18" fill="{fg}">{mult}</text>')
        parts.append(f'<text x="{x+102}" y="306" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{MUTED}">{ex}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege1_right_triangle() -> str:
    w, h = 760, 320
    # Right triangle ACB with C=90 at top, A on left, B on right
    Ax, Ay = 66, 240
    Bx, By = 386, 240
    # Put C on semicircle diameter AB: center (226, 240), r=160, angle 122 deg
    Ox, Oy, r = 226, 240, 160
    ang = math.radians(122)
    Cx, Cy = Ox + r * math.cos(ang), Oy - r * math.sin(ang)
    Hx, Hy = Cx, Ay  # altitude foot
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Прямоугольный треугольник: высота CH и медиана CM</text>',
        f'<rect x="26" y="56" width="400" height="236" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        # Semicircle circumcircle hint
        f'<path d="M {Ax} {Ay} A {r} {r} 0 0 1 {Bx} {By}" fill="none" stroke="#CBD5E1" stroke-width="1.5" stroke-dasharray="5 4"/>',
        # Triangle fill
        f'<polygon points="{Ax},{Ay} {Bx},{By} {Cx:.1f},{Cy:.1f}" fill="{INDIGO_SOFT}" fill-opacity="0.55" stroke="{INDIGO}" stroke-width="2.4"/>',
        # Altitude CH
        f'<line x1="{Cx:.1f}" y1="{Cy:.1f}" x2="{Hx:.1f}" y2="{Hy}" stroke="{ROSE}" stroke-width="2.5"/>',
        # Right angle at H
        f'<polyline points="{Hx+12:.1f},{Hy} {Hx+12:.1f},{Hy-12} {Hx:.1f},{Hy-12}" fill="none" stroke="{ROSE}" stroke-width="1.6"/>',
        # Median CM
        f'<line x1="{Cx:.1f}" y1="{Cy:.1f}" x2="{Ox}" y2="{Oy}" stroke="{EMERALD}" stroke-width="2.5"/>',
        # Points
        f'<circle cx="{Ax}" cy="{Ay}" r="4.5" fill="{INDIGO}"/>',
        f'<circle cx="{Bx}" cy="{By}" r="4.5" fill="{INDIGO}"/>',
        f'<circle cx="{Cx:.1f}" cy="{Cy:.1f}" r="4.5" fill="{INDIGO}"/>',
        f'<circle cx="{Hx:.1f}" cy="{Hy}" r="4.5" fill="{ROSE}"/>',
        f'<circle cx="{Ox}" cy="{Oy}" r="4.5" fill="{EMERALD}"/>',
        # Labels carefully separated
        f'<text x="{Ax-12}" y="{Ay+5}" text-anchor="end" font-family="{FONT}" font-size="13" fill="{TEXT}">A</text>',
        f'<text x="{Bx+12}" y="{By+5}" text-anchor="start" font-family="{FONT}" font-size="13" fill="{TEXT}">B</text>',
        f'<text x="{Cx:.1f}" y="{Cy-12:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">C (90°)</text>',
        f'<text x="{Hx:.1f}" y="{Hy+20}" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{ROSE}">H</text>',
        f'<text x="{Ox}" y="{Oy+20}" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">M (середина)</text>',
        f'<text x="{Hx-10:.1f}" y="{(Cy+Hy)/2+4:.1f}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{ROSE}">h</text>',
        f'<text x="{(Cx+Ox)/2+12:.1f}" y="{(Cy+Oy)/2:.1f}" font-family="{FONT}" font-size="12" fill="{EMERALD}">m = R</text>',
        f'<text x="{Ax+28}" y="{Ay-9}" font-family="{FONT}" font-size="12" fill="{AMBER}">α</text>',
        f'<text x="{Bx-36}" y="{By-9}" font-family="{FONT}" font-size="12" fill="{BLUE}">β</text>',
        # Right formula card
        f'<rect x="448" y="56" width="286" height="236" rx="14" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.8"/>',
        f'<text x="470" y="88" font-family="{FONT}" font-size="14" fill="{INDIGO}">Золотые формулы для №1</text>',
        f'<text x="470" y="122" font-family="{FONT}" font-size="13" fill="{EMERALD}">• Медиана к гипотенузе:</text>',
        f'<text x="484" y="142" font-family="{FONT}" font-size="13" fill="{TEXT}">CM = AM = BM = c / 2 = R</text>',
        f'<text x="470" y="174" font-family="{FONT}" font-size="13" fill="{ROSE}">• Высота к гипотенузе:</text>',
        f'<text x="484" y="194" font-family="{FONT}" font-size="13" fill="{TEXT}">h² = AH · HB  и  h = ab / c</text>',
        f'<text x="470" y="226" font-family="{FONT}" font-size="13" fill="{AMBER}">• Угол между высотой и медианой:</text>',
        f'<text x="484" y="248" font-family="{FONT}" font-size="13" fill="{TEXT}">∠HCM = |α − β| = |90° − 2α|</text>',
        f'<text x="470" y="276" font-family="{FONT}" font-size="11.5" fill="{MUTED}">∠ACH = β, ∠BCH = α (подобие Δ)</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege1_inscribed_circumscribed() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Вписанный vs описанный четырёхугольник (задание №1)</text>',
        # Left: inscribed in circle
        f'<rect x="26" y="56" width="342" height="238" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{INDIGO}">ВПИСАННЫЙ (вершины на окр.)</text>',
        f'<circle cx="197" cy="162" r="58" fill="{BG}" stroke="{INDIGO}" stroke-width="2.2"/>',
        f'<polygon points="150,126 244,128 248,194 146,192" fill="{INDIGO_SOFT}" fill-opacity="0.5" stroke="{TEXT}" stroke-width="2"/>',
        f'<text x="138" y="122" text-anchor="end" font-family="{FONT}" font-size="12" fill="{INDIGO}">A</text>',
        f'<text x="256" y="124" font-family="{FONT}" font-size="12" fill="{TEXT}">B</text>',
        f'<text x="259" y="202" font-family="{FONT}" font-size="12" fill="{INDIGO}">C</text>',
        f'<text x="136" y="200" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">D</text>',
        f'<rect x="52" y="232" width="290" height="46" rx="10" fill="{BG}" stroke="{INDIGO}" stroke-width="1.3"/>',
        f'<text x="197" y="252" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">∠A + ∠C = ∠B + ∠D = 180°</text>',
        f'<text x="197" y="269" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{MUTED}">Трапеция во вписанной окр. — равнобедренная!</text>',
        # Right: circumscribed around circle
        f'<rect x="392" y="56" width="342" height="238" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{EMERALD}">ОПИСАННЫЙ (стороны касаются)</text>',
        f'<polygon points="498,112 628,112 648,210 478,210" fill="{BG}" stroke="{TEXT}" stroke-width="2.2"/>',
        f'<circle cx="563" cy="161" r="48" fill="{EMERALD_SOFT}" fill-opacity="0.7" stroke="{EMERALD}" stroke-width="2.2"/>',
        f'<text x="563" y="106" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">a</text>',
        f'<text x="563" y="226" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">c</text>',
        f'<text x="474" y="164" text-anchor="end" font-family="{FONT}" font-size="12" fill="{ROSE}">b</text>',
        f'<text x="652" y="164" font-family="{FONT}" font-size="12" fill="{ROSE}">d</text>',
        f'<text x="563" y="165" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">r</text>',
        f'<rect x="418" y="232" width="290" height="46" rx="10" fill="{BG}" stroke="{EMERALD}" stroke-width="1.3"/>',
        f'<text x="563" y="252" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">a + c = b + d   ·   S = p · r</text>',
        f'<text x="563" y="269" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Для трапеции всегда: высота h = 2r</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege1_hexagon() -> str:
    w, h = 760, 310
    cx, cy, r = 200, 168, 98
    pts = [(cx + r * math.cos(math.radians(60 * i)), cy - r * math.sin(math.radians(60 * i))) for i in range(6)]
    poly_str = ' '.join(f'{x:.1f},{y:.1f}' for x, y in pts)
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Правильный шестиугольник: 6 равносторонних треугольников</text>',
        f'<polygon points="{poly_str}" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2.4"/>',
    ]
    for x, y in pts:
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="{INDIGO}" stroke-width="1.4" stroke-dasharray="4 4"/>')
    # Short diagonal pts[0] -> pts[2]
    parts.append(f'<line x1="{pts[0][0]:.1f}" y1="{pts[0][1]:.1f}" x2="{pts[2][0]:.1f}" y2="{pts[2][1]:.1f}" stroke="{ROSE}" stroke-width="2.5"/>')
    # Long diagonal pts[0] -> pts[3]
    parts.append(f'<line x1="{pts[0][0]:.1f}" y1="{pts[0][1]:.1f}" x2="{pts[3][0]:.1f}" y2="{pts[3][1]:.1f}" stroke="{EMERALD}" stroke-width="2.5"/>')
    # Apothem from center to midpoint of bottom edge (pts[4]-pts[5])
    mx, my = (pts[4][0] + pts[5][0]) / 2, (pts[4][1] + pts[5][1]) / 2
    parts.append(f'<line x1="{cx}" y1="{cy}" x2="{mx:.1f}" y2="{my:.1f}" stroke="{AMBER}" stroke-width="2.4"/>')
    parts += [
        f'<text x="{cx+26}" y="{cy-52}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">d₁ = a√3</text>',
        f'<text x="{cx-46}" y="{cy-8}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">d₂ = 2a</text>',
        f'<text x="{cx+12}" y="{(cy+my)/2+6:.1f}" font-family="{FONT}" font-size="12" fill="{AMBER}">r</text>',
        f'<text x="{(pts[1][0]+pts[2][0])/2-12:.1f}" y="{pts[1][1]-8:.1f}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">a</text>',
        # Right cheatsheet
        f'<rect x="378" y="64" width="354" height="214" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="400" y="96" font-family="{FONT}" font-size="14" fill="{INDIGO}">Всё считается из стороны a:</text>',
        f'<text x="400" y="128" font-family="{FONT}" font-size="13" fill="{TEXT}">• Внутренний угол: 120° (в центре 60°)</text>',
        f'<text x="400" y="156" font-family="{FONT}" font-size="13" fill="{INDIGO}">• Описанная окр.: R = a</text>',
        f'<text x="400" y="184" font-family="{FONT}" font-size="13" fill="{AMBER}">• Вписанная окр.: r = a√3 / 2</text>',
        f'<text x="400" y="212" font-family="{FONT}" font-size="13" fill="{ROSE}">• Малая диаг.: a√3   ·   <tspan fill="{EMERALD}">Большая: 2a</tspan></text>',
        f'<text x="400" y="246" font-family="{FONT}" font-size="13" fill="{TEXT}">• Площадь: S = 6 · (a²√3 / 4) = 3a²√3 / 2</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege2_vector_coords() -> str:
    w, h = 760, 320
    ox, oy, s = 90, 260, 38
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Координаты вектора на сетке: из КОНЦА вычитаем НАЧАЛО</text>',
    ]
    # Grid 0..7 x 0..5
    for gx in range(8):
        x = ox + gx * s
        parts.append(f'<line x1="{x}" y1="{oy-5*s}" x2="{x}" y2="{oy}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{x}" y="{oy+16}" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{MUTED}">{gx}</text>')
    for gy in range(6):
        y = oy - gy * s
        parts.append(f'<line x1="{ox}" y1="{y}" x2="{ox+7*s}" y2="{y}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{ox-10}" y="{y+4}" text-anchor="end" font-family="{FONT}" font-size="10.5" fill="{MUTED}">{gy}</text>')
    parts += [
        f'<line x1="{ox}" y1="{oy}" x2="{ox+7*s+18}" y2="{oy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox + 7 * s + 22, oy, 1, 0, AXIS),
        f'<text x="{ox+7*s+28}" y="{oy+4}" font-family="{FONT}" font-size="12" fill="{AXIS}">x</text>',
        f'<line x1="{ox}" y1="{oy}" x2="{ox}" y2="{oy-5*s-18}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox, oy - 5 * s - 22, 0, -1, AXIS),
        f'<text x="{ox-14}" y="{oy-5*s-12}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{AXIS}">y</text>',
    ]
    # Vector AB from A(1,1) to B(5,4)
    Ax, Ay = ox + 1 * s, oy - 1 * s
    Bx, By = ox + 5 * s, oy - 4 * s
    parts += [
        # Components dashed
        f'<line x1="{Ax}" y1="{Ay}" x2="{Bx}" y2="{Ay}" stroke="{EMERALD}" stroke-width="2" stroke-dasharray="5 4"/>',
        f'<line x1="{Bx}" y1="{Ay}" x2="{Bx}" y2="{By}" stroke="{ROSE}" stroke-width="2" stroke-dasharray="5 4"/>',
        f'<text x="{(Ax+Bx)/2}" y="{Ay+18}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">Δx = 5 − 1 = +4</text>',
        f'<text x="{Bx+8}" y="{(Ay+By)/2+4}" font-family="{FONT}" font-size="12" fill="{ROSE}">Δy = 4 − 1 = +3</text>',
        # Main vector arrow
        f'<line x1="{Ax}" y1="{Ay}" x2="{Bx-5}" y2="{By+4}" stroke="{INDIGO}" stroke-width="3.2"/>',
        arrow_head(Bx, By, Bx - Ax, By - Ay, INDIGO, 11),
        f'<circle cx="{Ax}" cy="{Ay}" r="5" fill="{TEXT}" stroke="{BG}" stroke-width="1.5"/>',
        f'<text x="{Ax+6}" y="{Ay-16}" text-anchor="start" font-family="{FONT}" font-size="12" fill="{TEXT}">A(1; 1)</text>',
        f'<text x="{Bx}" y="{By-12}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">B(5; 4)</text>',
        # Right explanation box
        f'<rect x="468" y="68" width="268" height="206" rx="14" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.8"/>',
        f'<text x="490" y="98" font-family="{FONT}" font-size="14" fill="{INDIGO}">Формулы по координатам:</text>',
        f'<text x="490" y="130" font-family="{FONT}" font-size="13" fill="{TEXT}">AB = (x_кон − x_нач; y_кон − y_нач)</text>',
        f'<text x="490" y="156" font-family="{FONT}" font-size="13" fill="{INDIGO}">AB = (5 − 1; 4 − 1) = (4; 3)</text>',
        f'<text x="490" y="192" font-family="{FONT}" font-size="13" fill="{TEXT}">Длина (теорема Пифагора):</text>',
        f'<text x="490" y="216" font-family="{FONT}" font-size="14" fill="{EMERALD}">|AB| = √(4² + 3²) = √25 = 5</text>',
        f'<text x="490" y="252" font-family="{FONT}" font-size="11.5" fill="{ROSE}">Не путайте порядок вычитания!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege2_vector_ops() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Сложение и вычитание векторов на плоскости</text>',
    ]
    # 1. Triangle rule
    parts += [
        f'<rect x="24" y="58" width="228" height="208" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="138" y="86" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">Правило треугольника</text>',
        f'<line x1="56" y1="196" x2="146" y2="196" stroke="{INDIGO}" stroke-width="2.6"/>',
        arrow_head(150, 196, 1, 0, INDIGO, 8),
        f'<line x1="152" y1="196" x2="210" y2="122" stroke="{EMERALD}" stroke-width="2.6"/>',
        arrow_head(213, 118, 60, -76, EMERALD, 8),
        f'<line x1="56" y1="196" x2="207" y2="122" stroke="{ROSE}" stroke-width="2.6"/>',
        arrow_head(211, 119, 155, -76, ROSE, 8),
        f'<text x="102" y="216" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">a</text>',
        f'<text x="198" y="168" font-family="{FONT}" font-size="12" fill="{EMERALD}">b</text>',
        f'<text x="120" y="146" text-anchor="end" font-family="{FONT}" font-size="12" fill="{ROSE}">a + b</text>',
        f'<text x="138" y="246" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Конец a → начало b</text>',
    ]
    # 2. Parallelogram rule
    parts += [
        f'<rect x="266" y="58" width="228" height="208" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="380" y="86" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">Правило параллелограмма</text>',
        f'<line x1="300" y1="196" x2="400" y2="196" stroke="{INDIGO}" stroke-width="2.6"/>',
        arrow_head(404, 196, 1, 0, INDIGO, 8),
        f'<line x1="300" y1="196" x2="346" y2="124" stroke="{EMERALD}" stroke-width="2.6"/>',
        arrow_head(349, 120, 48, -74, EMERALD, 8),
        f'<line x1="350" y1="120" x2="452" y2="120" stroke="#94A3B8" stroke-width="1.5" stroke-dasharray="4 4"/>',
        f'<line x1="406" y1="196" x2="452" y2="120" stroke="#94A3B8" stroke-width="1.5" stroke-dasharray="4 4"/>',
        f'<line x1="300" y1="196" x2="447" y2="122" stroke="{ROSE}" stroke-width="2.6"/>',
        arrow_head(452, 120, 152, -76, ROSE, 8),
        f'<text x="352" y="216" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">a</text>',
        f'<text x="312" y="156" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD}">b</text>',
        f'<text x="412" y="152" font-family="{FONT}" font-size="12" fill="{ROSE}">a + b</text>',
        f'<text x="380" y="246" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Выходят из ОДНОЙ точки</text>',
    ]
    # 3. Subtraction rule
    parts += [
        f'<rect x="508" y="58" width="228" height="208" rx="14" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.8"/>',
        f'<text x="622" y="86" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{ROSE}">Вычитание a − b</text>',
        f'<line x1="544" y1="196" x2="670" y2="196" stroke="{INDIGO}" stroke-width="2.6"/>',
        arrow_head(674, 196, 1, 0, INDIGO, 8),
        f'<line x1="544" y1="196" x2="600" y2="122" stroke="{EMERALD}" stroke-width="2.6"/>',
        arrow_head(603, 118, 58, -76, EMERALD, 8),
        # Arrow from tip of b to tip of a!
        f'<line x1="604" y1="120" x2="670" y2="192" stroke="{ROSE}" stroke-width="2.6"/>',
        arrow_head(674, 195, 70, 75, ROSE, 8),
        f'<text x="610" y="216" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">a</text>',
        f'<text x="562" y="156" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD}">b</text>',
        f'<text x="652" y="148" font-family="{FONT}" font-size="12" fill="{ROSE}">a − b</text>',
        f'<text x="622" y="246" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{ROSE}">Стрелка к УМЕНЬШАЕМОМУ (a)!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege2_dot_product() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Знак скалярного произведения a · b = |a|·|b|·cos φ</text>',
    ]
    cases = [
        (24, 'Острый угол (φ &lt; 90°)', 'cos φ &gt; 0  ⇒  a · b &gt; 0', EMERALD_SOFT, EMERALD, 40),
        (266, 'Прямой угол (φ = 90°)', 'cos φ = 0  ⇒  a · b = 0', INDIGO_SOFT, INDIGO, 90),
        (508, 'Тупой угол (φ &gt; 90°)', 'cos φ &lt; 0  ⇒  a · b &lt; 0', ROSE_SOFT, ROSE, 130),
    ]
    for x, title, formula, bg, fg, deg in cases:
        parts.append(f'<rect x="{x}" y="58" width="228" height="208" rx="14" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x+114}" y="86" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{fg}">{title}</text>')
        vx, vy = x + 100 if deg > 90 else x + 64, 186
        # Vector a right
        parts.append(f'<line x1="{vx}" y1="{vy}" x2="{vx+92}" y2="{vy}" stroke="{TEXT}" stroke-width="2.6"/>')
        parts.append(arrow_head(vx + 96, vy, 1, 0, TEXT, 8))
        # Vector b at angle deg
        rad = math.radians(deg)
        bx, by = vx + 78 * math.cos(rad), vy - 78 * math.sin(rad)
        parts.append(f'<line x1="{vx}" y1="{vy}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{fg}" stroke-width="2.6"/>')
        parts.append(arrow_head(bx, by, math.cos(rad), -math.sin(rad), fg, 8))
        # Right angle mark or label
        if deg == 90:
            parts.append(f'<polyline points="{vx+14},{vy} {vx+14},{vy-14} {vx},{vy-14}" fill="none" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<text x="{vx+80}" y="{vy+18}" font-family="{FONT}" font-size="11.5" fill="{TEXT}">a</text>')
        parts.append(f'<text x="{bx+8 if deg<=90 else bx-16:.1f}" y="{by+4:.1f}" font-family="{FONT}" font-size="11.5" fill="{fg}">b</text>')
        parts.append(f'<rect x="{x+18}" y="218" width="192" height="32" rx="8" fill="{BG}" stroke="{fg}" stroke-width="1.2"/>')
        parts.append(f'<text x="{x+114}" y="239" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{fg}">{formula}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege3_liquid_cone() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Цилиндры с жидкостью и отсечённый конус (задание №3)</text>',
        # Left card: pouring liquid
        f'<rect x="26" y="56" width="342" height="238" rx="14" fill="{BLUE_SOFT}" stroke="{BLUE}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{BLUE}">Переливание: диаметр × k ⇒ высота ÷ k²</text>',
        # Narrow vessel
        f'<rect x="86" y="106" width="52" height="122" rx="4" fill="{BG}" stroke="{AXIS}" stroke-width="2"/>',
        f'<rect x="88" y="132" width="48" height="94" rx="2" fill="#BAE6FD" stroke="{BLUE}" stroke-width="1"/>',
        f'<text x="112" y="182" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{BLUE}">h</text>',
        f'<text x="112" y="246" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">d</text>',
        # Arrow
        f'<text x="174" y="176" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{BLUE}">→</text>',
        # Wide vessel (2x wider, 4x lower)
        f'<rect x="208" y="106" width="104" height="122" rx="4" fill="{BG}" stroke="{AXIS}" stroke-width="2"/>',
        f'<rect x="210" y="202" width="100" height="24" rx="2" fill="#BAE6FD" stroke="{BLUE}" stroke-width="1"/>',
        f'<text x="260" y="196" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{BLUE}">h / 4</text>',
        f'<text x="260" y="246" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">2d</text>',
        f'<text x="197" y="278" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">V = π(d/2)²·h сохраняется при переливании</text>',
        # Right card: cut cone
        f'<rect x="392" y="56" width="342" height="238" rx="14" fill="{PURPLE_SOFT}" stroke="{PURPLE}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{PURPLE}">Конус, отсечённый плоскостью</text>',
        # Full cone
        f'<polygon points="508,104 432,232 584,232" fill="{BG}" stroke="{AXIS}" stroke-width="2"/>',
        # Upper similar cone (k = 1/2)
        f'<polygon points="508,104 470,168 546,168" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        # Lower frustum label area
        f'<line x1="470" y1="168" x2="546" y2="168" stroke="{ROSE}" stroke-width="2.2"/>',
        f'<text x="508" y="156" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{INDIGO}">k³</text>',
        f'<text x="508" y="208" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">1 − k³</text>',
        # Side labels
        f'<text x="606" y="140" font-family="{FONT}" font-size="12" fill="{INDIGO}">При h_мал = h/2:</text>',
        f'<text x="606" y="162" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">V_верх = (½)³ = ⅛ V</text>',
        f'<text x="606" y="196" font-family="{FONT}" font-size="12" fill="{ROSE}">Усечённая часть:</text>',
        f'<text x="606" y="218" font-family="{FONT}" font-size="12.5" fill="{ROSE}">V_низ = ⅞ V</text>',
        f'<text x="563" y="274" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">V_мал / V_бол = k³  (не k и не k²!)</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege3_sphere_cylinder() -> str:
    w, h = 760, 300
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Классические комбинации: шар в цилиндре и в кубе</text>',
        # Left: sphere in cylinder
        f'<rect x="26" y="56" width="342" height="220" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Шар, вписанный в цилиндр</text>',
        f'<rect x="68" y="106" width="110" height="110" rx="4" fill="{BG}" stroke="{AXIS}" stroke-width="2"/>',
        f'<circle cx="123" cy="161" r="54" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="2.2"/>',
        f'<line x1="123" y1="161" x2="177" y2="161" stroke="{ROSE}" stroke-width="1.6" stroke-dasharray="4 3"/>',
        f'<text x="148" y="155" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">R</text>',
        f'<text x="54" y="164" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{AXIS}">2R</text>',
        f'<text x="198" y="132" font-family="{FONT}" font-size="12.5" fill="{TEXT}">r_ц = R,  h_ц = 2R</text>',
        f'<text x="198" y="164" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">V_ш = ⅔ · V_ц</text>',
        f'<text x="198" y="194" font-family="{FONT}" font-size="13.5" fill="{ROSE}">S_сф = S_бок.ц = 4πR²</text>',
        f'<text x="197" y="250" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Также: V_ц = 3 · V_кон (общие основание и h)</text>',
        # Right: sphere vs cube
        f'<rect x="392" y="56" width="342" height="220" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">Шар и куб с ребром a</text>',
        f'<rect x="424" y="106" width="128" height="72" rx="10" fill="{BG}" stroke="{EMERALD}" stroke-width="1.4"/>',
        f'<text x="488" y="134" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">Вписанный шар</text>',
        f'<text x="488" y="158" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">a = 2R</text>',
        f'<rect x="574" y="106" width="136" height="72" rx="10" fill="{BG}" stroke="{AMBER}" stroke-width="1.4"/>',
        f'<text x="642" y="134" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{AMBER}">Описанный шар</text>',
        f'<text x="642" y="158" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">2R = d = a√3</text>',
        f'<rect x="424" y="196" width="286" height="58" rx="10" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.3"/>',
        f'<text x="567" y="219" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">Ловушка ответа №3:</text>',
        f'<text x="567" y="239" text-anchor="middle" font-family="{FONT}" font-size="10.8" fill="{TEXT}">«Объём, делённый на π» — уберите π!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege3_composite_solid() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Составной многогранник: метод проекций с 6 сторон</text>',
        # Left: visual front L-shape / notch
        f'<rect x="26" y="58" width="320" height="206" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="186" y="84" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">Вид спереди («ступенька» / вырез)</text>',
        # Outer box dashed
        f'<rect x="96" y="106" width="180" height="114" fill="none" stroke="#94A3B8" stroke-width="1.6" stroke-dasharray="5 4"/>',
        # L-shape solid
        f'<polygon points="96,106 186,106 186,162 276,162 276,220 96,220" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2.4"/>',
        # Highlighted moved faces
        f'<line x1="186" y1="106" x2="186" y2="162" stroke="{EMERALD}" stroke-width="3.5"/>',
        f'<line x1="186" y1="162" x2="276" y2="162" stroke="{ROSE}" stroke-width="3.5"/>',
        f'<text x="234" y="138" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">вырез</text>',
        f'<text x="186" y="246" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">«Ступеньки» достраиваются до параллелепипеда!</text>',
        # Right: rule card
        f'<rect x="372" y="58" width="362" height="206" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>',
        f'<text x="394" y="88" font-family="{FONT}" font-size="14" fill="{AMBER}">Как считать быстро и без ошибок:</text>',
        f'<text x="394" y="122" font-family="{FONT}" font-size="12.5" fill="{TEXT}">1. Объём: разбить на 2–3 параллелепипеда</text>',
        f'<text x="408" y="142" font-family="{FONT}" font-size="12" fill="{MUTED}">или V_полн − V_выреза.</text>',
        f'<text x="394" y="174" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">2. Площадь внешней «ступеньки» (уголок):</text>',
        f'<text x="408" y="194" font-family="{FONT}" font-size="12" fill="{TEXT}">равна площади полного параллелепипеда!</text>',
        f'<text x="394" y="226" font-family="{FONT}" font-size="12" fill="{ROSE}">3. П-образный вырез / сквозное отверстие:</text>',
        f'<text x="408" y="246" font-family="{FONT}" font-size="11.5" fill="{ROSE}">прибавьте внутренние боковые стенки!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'geom0-angles-and-circle.svg': make_geom0_angles_circle(),
    'geom0-solids-scaling.svg': make_geom0_solids_scaling(),
    'ege1-right-triangle-hm.svg': make_ege1_right_triangle(),
    'ege1-inscribed-circumscribed.svg': make_ege1_inscribed_circumscribed(),
    'ege1-regular-hexagon.svg': make_ege1_hexagon(),
    'ege2-vector-coords.svg': make_ege2_vector_coords(),
    'ege2-vector-ops.svg': make_ege2_vector_ops(),
    'ege2-dot-product-angle.svg': make_ege2_dot_product(),
    'ege3-liquid-and-cone.svg': make_ege3_liquid_cone(),
    'ege3-sphere-in-cylinder.svg': make_ege3_sphere_cylinder(),
    'ege3-composite-solid.svg': make_ege3_composite_solid(),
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
