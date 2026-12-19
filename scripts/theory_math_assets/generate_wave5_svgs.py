"""Generate clean light-theme SVG illustrations for Wave 5 (EGE Profile Math: 15, 16, 14, 17)."""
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


def make_ege15_interval_bounce() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Метод интервалов: чётная кратность и изолированная точка</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: (x − 2)² · (x + 1) / (x − 4) ≤ 0  — проверяем «отскок» знака в точке x = 2!</text>',
        # Number line
        f'<line x1="60" y1="146" x2="700" y2="146" stroke="{AXIS}" stroke-width="2.4"/>',
        arrow_head(704, 146, 1, 0, AXIS),
        f'<text x="714" y="151" font-family="{FONT}" font-size="13" fill="{AXIS}">x</text>',
        # Shaded valid region [-1; 4)
        f'<rect x="200" y="138" width="350" height="16" rx="4" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.2"/>',
        # Sign curve / wave above/below axis
        f'<path d="M 80 112 Q 140 84 200 146 Q 280 202 375 146 Q 462 202 550 146 Q 620 84 680 112" fill="none" stroke="{INDIGO}" stroke-width="2.6"/>',
        # Points: -1 solid, 2 solid (even!), 4 hollow
        f'<circle cx="200" cy="146" r="7" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="375" cy="146" r="8" fill="{AMBER}" stroke="{BG}" stroke-width="2"/>',
        f'<circle cx="550" cy="146" r="7" fill="{BG}" stroke="{ROSE}" stroke-width="3"/>',
        f'<text x="200" y="176" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">−1</text>',
        f'<text x="375" y="176" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{AMBER}">2 (чётн.)</text>',
        f'<text x="550" y="176" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">4 (вык.)</text>',
        # Signs
        f'<text x="130" y="118" text-anchor="middle" font-family="{FONT}" font-size="18" fill="{MUTED}">+</text>',
        f'<text x="288" y="196" text-anchor="middle" font-family="{FONT}" font-size="18" fill="{EMERALD}">−</text>',
        f'<text x="462" y="196" text-anchor="middle" font-family="{FONT}" font-size="18" fill="{EMERALD}">−</text>',
        f'<text x="625" y="118" text-anchor="middle" font-family="{FONT}" font-size="18" fill="{MUTED}">+</text>',
        # Top label at x=2 bounce
        f'<rect x="275" y="80" width="200" height="28" rx="8" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.3"/>',
        f'<text x="375" y="99" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{AMBER}">Знак НЕ меняется (отскок)!</text>',
        # Bottom legend
        f'<rect x="76" y="218" width="608" height="50" rx="11" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.5"/>',
        f'<text x="{w/2}" y="239" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">Ловушка ЕГЭ: в нестрогом неравенстве (x − 2)²·f(x) ≤ 0 корень x = 2 даёт 0 ≤ 0!</text>',
        f'<text x="{w/2}" y="257" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">Ответ: [−1; 4)  — если x = 2 лежит между плюсами, пишем его отдельно: {2}!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege15_odz_intersection() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Двойная числовая прямая: пересечение «Решение ∩ ОДЗ»</text>',
        # Line 1: Solution
        f'<text x="42" y="96" font-family="{FONT}" font-size="13" fill="{INDIGO}">Решение:</text>',
        f'<line x1="138" y1="92" x2="700" y2="92" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(704, 92, 1, 0, AXIS),
        f'<rect x="240" y="84" width="320" height="16" rx="4" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.4"/>',
        f'<circle cx="240" cy="92" r="6" fill="{INDIGO}"/>',
        f'<circle cx="560" cy="92" r="6" fill="{INDIGO}"/>',
        f'<text x="240" y="118" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">−2</text>',
        f'<text x="560" y="118" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">5</text>',
        # Line 2: ODZ
        f'<text x="42" y="160" font-family="{FONT}" font-size="13" fill="{EMERALD}">ОДЗ:</text>',
        f'<line x1="138" y1="156" x2="700" y2="156" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(704, 156, 1, 0, AXIS),
        f'<rect x="340" y="148" width="330" height="16" rx="4" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.4"/>',
        f'<circle cx="340" cy="156" r="6" fill="{BG}" stroke="{EMERALD}" stroke-width="2.5"/>',
        f'<circle cx="450" cy="156" r="6" fill="{BG}" stroke="{ROSE}" stroke-width="2.5"/>',
        f'<text x="340" y="182" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">0 (вык.)</text>',
        f'<text x="450" y="182" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">1 (≠ 1)</text>',
        # Vertical guides
        f'<line x1="340" y1="74" x2="340" y2="212" stroke="{EMERALD}" stroke-width="1.2" stroke-dasharray="4 4"/>',
        f'<line x1="450" y1="74" x2="450" y2="212" stroke="{ROSE}" stroke-width="1.2" stroke-dasharray="4 4"/>',
        f'<line x1="560" y1="74" x2="560" y2="212" stroke="{INDIGO}" stroke-width="1.2" stroke-dasharray="4 4"/>',
        # Result pill
        f'<rect x="130" y="220" width="500" height="44" rx="11" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.6"/>',
        f'<text x="{w/2}" y="240" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{AMBER}">Итог (общая часть):  (0; 1) ∪ (1; 5]</text>',
        f'<text x="{w/2}" y="256" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Одна лишняя точка x = 1 или квадратная скобка у 0 снижают балл с 2 до 1!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege15_rationalization() -> str:
    w, h = 760, 310
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Метод рационализации (замены множителей) на ОДЗ</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{MUTED}">Заменяем сложные разности на многочлены ТОГО ЖЕ знака — и решаем методом интервалов!</text>',
    ]
    rows = [
        ('log_a f − log_a g', '(a − 1) · (f − g)', 'a &gt; 0, a ≠ 1, f &gt; 0, g &gt; 0', INDIGO_SOFT, INDIGO),
        ('log_a f', '(a − 1) · (f − 1)', 'a &gt; 0, a ≠ 1, f &gt; 0', BLUE_SOFT, BLUE),
        ('a^f − a^g', '(a − 1) · (f − g)', 'a &gt; 0, a ≠ 1', EMERALD_SOFT, EMERALD),
        ('|f| − |g|', '(f − g) · (f + g)', 'ограничений нет', AMBER_SOFT, AMBER),
        ('√f − √g', 'f − g', 'f ≥ 0, g ≥ 0', ROSE_SOFT, ROSE),
    ]
    for i, (lhs, rhs, cond, bg, fg) in enumerate(rows):
        y = 74 + i * 44
        parts.append(f'<rect x="30" y="{y}" width="218" height="36" rx="9" fill="{bg}" stroke="{fg}" stroke-width="1.4"/>')
        parts.append(f'<text x="139" y="{y+23}" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{TEXT}">{lhs}</text>')
        parts.append(f'<text x="272" y="{y+23}" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{fg}">⇔</text>')
        parts.append(f'<rect x="296" y="{y}" width="204" height="36" rx="9" fill="{BG}" stroke="{fg}" stroke-width="1.4"/>')
        parts.append(f'<text x="398" y="{y+23}" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{fg}">{rhs}</text>')
        parts.append(f'<rect x="514" y="{y}" width="216" height="36" rx="9" fill="{CARD}" stroke="{GRID}" stroke-width="1.2"/>')
        parts.append(f'<text x="622" y="{y+22}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">{cond}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege16_credit_compare() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Аннуитетный vs дифференцированный кредит</text>',
        # Left: annuity
        f'<rect x="26" y="58" width="342" height="236" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="86" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">Аннуитетный (равные платежи X)</text>',
        # Bars all equal height
        f'<rect x="66" y="132" width="44" height="90" rx="5" fill="{INDIGO}"/>',
        f'<rect x="132" y="132" width="44" height="90" rx="5" fill="{INDIGO}"/>',
        f'<rect x="198" y="132" width="44" height="90" rx="5" fill="{INDIGO}"/>',
        f'<rect x="264" y="132" width="44" height="90" rx="5" fill="{INDIGO}"/>',
        f'<text x="88" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 1</text>',
        f'<text x="154" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 2</text>',
        f'<text x="220" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 3</text>',
        f'<text x="286" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 4</text>',
        f'<text x="197" y="122" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{INDIGO}">X = const каждый год</text>',
        f'<text x="197" y="272" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">((Sk − X)k − X)k − X = 0</text>',
        # Right: differentiated
        f'<rect x="392" y="58" width="342" height="236" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="563" y="86" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">Дифференцированный (долг − S/n)</text>',
        # Decreasing bars (principal + shrinking interest)
        f'<rect x="432" y="114" width="44" height="108" rx="5" fill="{EMERALD}"/>',
        f'<rect x="498" y="134" width="44" height="88" rx="5" fill="{EMERALD}"/>',
        f'<rect x="564" y="154" width="44" height="68" rx="5" fill="{EMERALD}"/>',
        f'<rect x="630" y="174" width="44" height="48" rx="5" fill="{EMERALD}"/>',
        f'<text x="454" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 1</text>',
        f'<text x="520" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 2</text>',
        f'<text x="586" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 3</text>',
        f'<text x="652" y="240" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{TEXT}">год 4</text>',
        f'<text x="563" y="106" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{EMERALD}">выплата = S/n + % на остаток</text>',
        f'<text x="563" y="272" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Всего = S + (r/100)·S·(n+1)/2</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege16_table_scheme() -> str:
    w, h = 760, 286
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Универсальная таблица модели для кредита и вклада</text>',
    ]
    headers = ['Год / мес.', 'Долг до %', 'Долг после %', 'Выплата', 'Остаток долга']
    xs = [30, 146, 290, 444, 586]
    ws = [116, 144, 154, 142, 144]
    for x, wd, htxt in zip(xs, ws, headers):
        parts.append(f'<rect x="{x}" y="62" width="{wd-4}" height="38" rx="8" fill="{INDIGO}" />')
        parts.append(f'<text x="{x+(wd-4)/2}" y="86" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{BG}">{htxt}</text>')
    data = [
        ['1', 'S', 'S · k', 'X₁ = S·k − S₁', 'S₁'],
        ['2', 'S₁', 'S₁ · k', 'X₂ = S₁·k − S₂', 'S₂'],
        ['…', '…', '…', '…', '…'],
        ['n', 'S_(n−1)', 'S_(n−1) · k', 'X_n = S_(n−1)·k', '0'],
    ]
    for r_idx, row in enumerate(data):
        y = 108 + r_idx * 36
        bg = CARD if r_idx % 2 == 0 else BG
        for x, wd, val in zip(xs, ws, row):
            parts.append(f'<rect x="{x}" y="{y}" width="{wd-4}" height="32" rx="6" fill="{bg}" stroke="{GRID}" stroke-width="1"/>')
            parts.append(f'<text x="{x+(wd-4)/2}" y="{y+21}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">{val}</text>')
    parts.append(f'<text x="{w/2}" y="258" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">Множитель роста: k = 1 + r/100   ·   Сумма всех процентов = (Сумма выплат) − S</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege16_optimization() -> str:
    w, h = 760, 290
    ox, oy = 120, 232
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Ловушка оптимизации: вершина нецелая → проверяем соседей!</text>',
        f'<line x1="70" y1="{oy}" x2="430" y2="{oy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(434, oy, 1, 0, AXIS),
        f'<text x="442" y="{oy+4}" font-family="{FONT}" font-size="12" fill="{AXIS}">x</text>',
        f'<line x1="{ox}" y1="{oy+12}" x2="{ox}" y2="72" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox, 68, 0, -1, AXIS),
        f'<text x="{ox-10}" y="76" text-anchor="end" font-family="{FONT}" font-size="12" fill="{AXIS}">F(x)</text>',
    ]
    # Parabola peaking at x_v = 270 (representing 4.7), comparing 4 (236) vs 5 (284)
    pts = []
    for i in range(60):
        px = 140 + 260 * i / 59
        u = (px - 270) / 100.0
        py = 96 + 115 * u * u
        pts.append(f'{px:.1f},{py:.1f}')
    parts += [
        f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="2.8"/>',
        # Peak x = 4.7
        f'<line x1="270" y1="96" x2="270" y2="{oy}" stroke="{MUTED}" stroke-width="1.4" stroke-dasharray="4 4"/>',
        f'<circle cx="270" cy="96" r="5" fill="{BG}" stroke="{MUTED}" stroke-width="2"/>',
        f'<text x="270" y="84" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">x* = 4,7</text>',
        # Left neighbor 4
        f'<circle cx="230" cy="114" r="6" fill="{ROSE}"/>',
        f'<text x="218" y="114" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{ROSE}">F(4)</text>',
        f'<text x="230" y="{oy+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">4</text>',
        # Right neighbor 5 (closer to peak => winner!)
        f'<circle cx="288" cy="100" r="7" fill="{EMERALD}" stroke="{BG}" stroke-width="2"/>',
        f'<text x="300" y="104" font-family="{FONT}" font-size="12" fill="{EMERALD}">F(5) MAX</text>',
        f'<text x="288" y="{oy+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">5</text>',
        # Right rule box
        f'<rect x="466" y="74" width="266" height="178" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>',
        f'<text x="488" y="106" font-family="{FONT}" font-size="14" fill="{AMBER}">Правило целого ответа</text>',
        f'<text x="488" y="138" font-family="{FONT}" font-size="12" fill="{TEXT}">1. Находим непрерывный x*.</text>',
        f'<text x="488" y="164" font-family="{FONT}" font-size="12" fill="{TEXT}">2. Если x* дробный — считаем</text>',
        f'<text x="502" y="184" font-family="{FONT}" font-size="12" fill="{INDIGO}">ОБА соседа: ⌊x*⌋ и ⌈x*⌉!</text>',
        f'<text x="488" y="214" font-family="{FONT}" font-size="12" fill="{EMERALD}">3. Сравниваем значения F</text>',
        f'<text x="502" y="234" font-family="{FONT}" font-size="12" fill="{EMERALD}">и пишем оба расчёта в бланк.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege14_cube_section() -> str:
    w, h = 760, 320
    # Isometric cube coordinates
    A = (120, 226)
    B = (250, 250)
    C = (324, 198)
    D = (194, 174)
    A1 = (120, 108)
    B1 = (250, 132)
    C1 = (324, 80)
    D1 = (194, 56)
    # Section points: M midpoint AA1, N midpoint B1C1, K midpoint CD
    M = (120, 167)
    P = (185, 120)  # on A1B1
    N = (287, 106)  # on B1C1
    K = (259, 224)  # on CD (approx)
    def ln(p1, p2, col=AXIS, sw=2, dash=''):
        da = f' stroke-dasharray="{dash}"' if dash else ''
        return f'<line x1="{p1[0]}" y1="{p1[1]}" x2="{p2[0]}" y2="{p2[1]}" stroke="{col}" stroke-width="{sw}"{da}/>'
    parts = [
        f'<text x="{w/2}" y="30" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Построение сечения: параллельные грани дают параллельные следы</text>',
        # Hidden edges
        ln(A, D, '#94A3B8', 1.6, '5 4'),
        ln(D, C, '#94A3B8', 1.6, '5 4'),
        ln(D, D1, '#94A3B8', 1.6, '5 4'),
        # Section polygon
        f'<polygon points="{M[0]},{M[1]} {P[0]},{P[1]} {N[0]},{N[1]} {K[0]},{K[1]}" fill="{INDIGO_SOFT}" fill-opacity="0.72" stroke="{INDIGO}" stroke-width="2.5"/>',
        # Visible edges
        ln(A, B), ln(B, C), ln(A1, B1), ln(B1, C1), ln(C1, D1), ln(D1, A1),
        ln(A, A1), ln(B, B1), ln(C, C1),
        # Parallel pair highlight
        ln(M, P, EMERALD, 3),
        ln(K, N, EMERALD, 3),
        # Labels
        f'<text x="{A[0]-12}" y="{A[1]+6}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{TEXT}">A</text>',
        f'<text x="{B[0]}" y="{B[1]+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">B</text>',
        f'<text x="{C[0]+10}" y="{C[1]+6}" font-family="{FONT}" font-size="11.5" fill="{TEXT}">C</text>',
        f'<text x="{A1[0]-12}" y="{A1[1]+4}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{TEXT}">A₁</text>',
        f'<text x="{B1[0]+2}" y="{B1[1]+16}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">B₁</text>',
        f'<text x="{C1[0]+10}" y="{C1[1]+4}" font-family="{FONT}" font-size="11.5" fill="{TEXT}">C₁</text>',
        f'<circle cx="{M[0]}" cy="{M[1]}" r="5" fill="{INDIGO}"/>',
        f'<text x="{M[0]-10}" y="{M[1]+4}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{INDIGO}">M</text>',
        f'<circle cx="{P[0]}" cy="{P[1]}" r="5" fill="{EMERALD}"/>',
        f'<text x="{P[0]-8}" y="{P[1]-6}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD}">P</text>',
        f'<circle cx="{N[0]}" cy="{N[1]}" r="5" fill="{EMERALD}"/>',
        f'<text x="{N[0]+10}" y="{N[1]+4}" font-family="{FONT}" font-size="12" fill="{EMERALD}">N</text>',
        f'<circle cx="{K[0]}" cy="{K[1]}" r="5" fill="{ROSE}"/>',
        f'<text x="{K[0]+10}" y="{K[1]+14}" font-family="{FONT}" font-size="12" fill="{ROSE}">K</text>',
        # Right explanation box
        f'<rect x="392" y="64" width="342" height="222" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="414" y="96" font-family="{FONT}" font-size="14" fill="{INDIGO}">3 железных правила сечений</text>',
        f'<text x="414" y="130" font-family="{FONT}" font-size="12.5" fill="{TEXT}">1. Соединяем точки ТОЛЬКО</text>',
        f'<text x="428" y="149" font-family="{FONT}" font-size="12" fill="{MUTED}">внутри одной грани (одной плоскости).</text>',
        f'<text x="414" y="182" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">2. Параллельные грани:</text>',
        f'<text x="428" y="201" font-family="{FONT}" font-size="12" fill="{TEXT}">линии пересечения параллельны!</text>',
        f'<text x="414" y="234" font-family="{FONT}" font-size="12.5" fill="{ROSE}">3. Метод следов:</text>',
        f'<text x="428" y="253" font-family="{FONT}" font-size="12" fill="{TEXT}">продлеваем прямую до пересечения</text>',
        f'<text x="428" y="271" font-family="{FONT}" font-size="12" fill="{TEXT}">с ребром / плоскостью основания.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege14_ttp() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Теорема о трёх перпендикулярах (ТТП)</text>',
        # Plane parallelogram
        f'<polygon points="62,226 300,226 368,148 130,148" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="90" y="216" font-family="{FONT}" font-size="12" fill="{INDIGO}">α</text>',
        # Line l in plane alpha
        f'<line x1="168" y1="218" x2="314" y2="158" stroke="{TEXT}" stroke-width="2.6"/>',
        f'<text x="322" y="164" font-family="{FONT}" font-size="12.5" fill="{TEXT}">a</text>',
        # Foot H, point M above, foot K on line a
        f'<circle cx="174" cy="184" r="4.5" fill="{EMERALD}"/>',
        f'<circle cx="174" cy="84" r="4.5" fill="{INDIGO}"/>',
        f'<circle cx="244" cy="186" r="4.5" fill="{ROSE}"/>',
        # Perpendicular MH
        f'<line x1="174" y1="84" x2="174" y2="184" stroke="{EMERALD}" stroke-width="2.6"/>',
        # Projection HK
        f'<line x1="174" y1="184" x2="244" y2="186" stroke="{BLUE}" stroke-width="2.4" stroke-dasharray="5 3"/>',
        # Slant MK
        f'<line x1="174" y1="84" x2="244" y2="186" stroke="{ROSE}" stroke-width="2.6"/>',
        # Right angles
        f'<polyline points="174,170 188,170 188,184" fill="none" stroke="{EMERALD}" stroke-width="1.6"/>',
        f'<text x="162" y="84" text-anchor="end" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">M</text>',
        f'<text x="162" y="192" text-anchor="end" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">H</text>',
        f'<text x="254" y="200" font-family="{FONT}" font-size="12.5" fill="{ROSE}">K</text>',
        f'<text x="162" y="136" text-anchor="end" font-family="{FONT}" font-size="11" fill="{EMERALD}">перп.</text>',
        f'<text x="218" y="128" font-family="{FONT}" font-size="11" fill="{ROSE}">наклонная</text>',
        f'<text x="208" y="177" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{BLUE}">проекция</text>',
        # Right card
        f'<rect x="404" y="64" width="328" height="196" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="426" y="96" font-family="{FONT}" font-size="14" fill="{EMERALD}">Работает в ОБЕ стороны!</text>',
        f'<text x="426" y="128" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Прямая:  HK ⊥ a  ⇒  MK ⊥ a</text>',
        f'<text x="426" y="154" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Обратная:  MK ⊥ a  ⇒  HK ⊥ a</text>',
        f'<rect x="426" y="174" width="284" height="66" rx="10" fill="{BG}" stroke="{EMERALD}" stroke-width="1.2"/>',
        f'<text x="440" y="197" font-family="{FONT}" font-size="11.5" fill="{INDIGO}">В бланке №14 обязательно укажите:</text>',
        f'<text x="440" y="216" font-family="{FONT}" font-size="11.5" fill="{TEXT}">1) MH ⊥ α   2) HK — проекция MK на α</text>',
        f'<text x="440" y="232" font-family="{FONT}" font-size="11.5" fill="{TEXT}">3) прямая a ⊂ α и HK ⊥ a (или MK ⊥ a).</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege14_coord_normal() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Координатный метод в №14: нормаль к плоскости</text>',
        # Coordinate axes in 3D
        f'<line x1="150" y1="210" x2="150" y2="74" stroke="{INDIGO}" stroke-width="2.4"/>',
        arrow_head(150, 70, 0, -1, INDIGO, 8),
        f'<text x="150" y="62" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">z</text>',
        f'<line x1="150" y1="210" x2="320" y2="210" stroke="{EMERALD}" stroke-width="2.4"/>',
        arrow_head(324, 210, 1, 0, EMERALD, 8),
        f'<text x="334" y="214" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">y</text>',
        f'<line x1="150" y1="210" x2="72" y2="256" stroke="{ROSE}" stroke-width="2.4"/>',
        arrow_head(68, 258, -78, 46, ROSE, 8),
        f'<text x="58" y="272" text-anchor="end" font-family="{FONT}" font-size="12.5" fill="{ROSE}">x</text>',
        # Plane tilted with normal n
        f'<polygon points="150,196 290,196 250,126 110,126" fill="{INDIGO_SOFT}" fill-opacity="0.7" stroke="{INDIGO}" stroke-width="2"/>',
        f'<line x1="200" y1="160" x2="226" y2="96" stroke="{ROSE}" stroke-width="3"/>',
        arrow_head(228, 92, 26, -64, ROSE, 9),
        f'<text x="238" y="96" font-family="{FONT}" font-size="13" fill="{ROSE}">n = (A; B; C)</text>',
        # Right formulas card
        f'<rect x="372" y="62" width="362" height="202" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="1.8"/>',
        f'<text x="394" y="92" font-family="{FONT}" font-size="14" fill="{INDIGO}">Плоскость Ax + By + Cz + D = 0</text>',
        f'<text x="394" y="124" font-family="{FONT}" font-size="12.5" fill="{TEXT}">• Угол (прямая, прямая):  cos φ = |u·v| / (|u||v|)</text>',
        f'<text x="394" y="154" font-family="{FONT}" font-size="12.5" fill="{ROSE}">• Угол (прямая, плоскость):  sin φ = |u·n| / (|u||n|)</text>',
        f'<text x="394" y="184" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">• Угол (плоск., плоск.):  cos φ = |n₁·n₂| / (|n₁||n₂|)</text>',
        f'<text x="394" y="218" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">• Расстояние до плоскости:</text>',
        f'<text x="410" y="242" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">d = |Ax₀ + By₀ + Cz₀ + D| / √(A² + B² + C²)</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege17_four_points() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Четыре точки на одной окружности: 2 главных признака</text>',
        # Left: equal inscribed angles
        f'<rect x="26" y="58" width="342" height="206" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">Признак 1: равные углы на отрезок</text>',
        f'<circle cx="197" cy="156" r="56" fill="{BG}" stroke="{INDIGO}" stroke-width="1.8" stroke-dasharray="5 4"/>',
        f'<line x1="150" y1="186" x2="244" y2="186" stroke="{TEXT}" stroke-width="2.4"/>',
        f'<polyline points="150,186 164,110 244,186" fill="none" stroke="{EMERALD}" stroke-width="2"/>',
        f'<polyline points="150,186 226,108 244,186" fill="none" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="142" y="196" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">A</text>',
        f'<text x="252" y="196" font-family="{FONT}" font-size="12" fill="{TEXT}">B</text>',
        f'<text x="160" y="102" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD}">C</text>',
        f'<text x="234" y="102" font-family="{FONT}" font-size="12" fill="{ROSE}">D</text>',
        f'<text x="197" y="242" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">∠ACB = ∠ADB (C, D с одной стороны) ⇒ A,B,C,D на окр.</text>',
        # Right: opposite angles sum 180
        f'<rect x="392" y="58" width="342" height="206" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">Признак 2: сумма противоположных 180°</text>',
        f'<circle cx="563" cy="156" r="56" fill="{BG}" stroke="{EMERALD}" stroke-width="1.8" stroke-dasharray="5 4"/>',
        f'<polygon points="516,126 608,122 612,188 514,192" fill="{EMERALD_SOFT}" fill-opacity="0.6" stroke="{TEXT}" stroke-width="2"/>',
        f'<text x="506" y="122" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD}">A</text>',
        f'<text x="618" y="120" font-family="{FONT}" font-size="12" fill="{TEXT}">B</text>',
        f'<text x="622" y="196" font-family="{FONT}" font-size="12" fill="{EMERALD}">C</text>',
        f'<text x="504" y="200" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">D</text>',
        f'<text x="563" y="242" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">∠A + ∠C = 180°  ⇒  A, B, C, D на одной окр.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege17_orthocenter() -> str:
    w, h = 760, 290
    Ax, Ay = 88, 232
    Bx, By = 352, 232
    Cx, Cy = 184, 78
    # Altitudes feet on BC and AC and AB
    H1x, H1y = 184, 232  # C1 on AB
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Ортоцентр H и треугольник высот (любимый сюжет №17)</text>',
        f'<polygon points="{Ax},{Ay} {Bx},{By} {Cx},{Cy}" fill="{CARD}" stroke="{INDIGO}" stroke-width="2.4"/>',
        # Altitude CC1
        f'<line x1="{Cx}" y1="{Cy}" x2="{H1x}" y2="{H1y}" stroke="{ROSE}" stroke-width="2"/>',
        # Approximate altitude feet A1 on BC, B1 on AC (computed cleanly below)
    ]
    def proj(px, py, x1, y1, x2, y2):
        vx, vy = x2 - x1, y2 - y1
        t = ((px - x1) * vx + (py - y1) * vy) / (vx * vx + vy * vy)
        return (x1 + t * vx, y1 + t * vy)
    A1x, A1y = proj(Ax, Ay, Bx, By, Cx, Cy)
    B1x, B1y = proj(Bx, By, Ax, Ay, Cx, Cy)
    # Intersection of CC1 (x=184) and AA1
    t_h = (184 - Ax) / (A1x - Ax)
    Hx, Hy = 184, Ay + t_h * (A1y - Ay)
    parts += [
        f'<line x1="{Ax}" y1="{Ay}" x2="{A1x:.1f}" y2="{A1y:.1f}" stroke="{ROSE}" stroke-width="2"/>',
        f'<line x1="{Bx}" y1="{By}" x2="{B1x:.1f}" y2="{B1y:.1f}" stroke="{ROSE}" stroke-width="2"/>',
        # Similar triangle A1B1C
        f'<polygon points="{A1x:.1f},{A1y:.1f} {B1x:.1f},{B1y:.1f} {Cx},{Cy}" fill="{EMERALD_SOFT}" fill-opacity="0.7" stroke="{EMERALD}" stroke-width="2"/>',
        f'<circle cx="{Hx:.1f}" cy="{Hy:.1f}" r="5.5" fill="{ROSE}" stroke="{BG}" stroke-width="1.5"/>',
        f'<text x="{Ax-12}" y="{Ay+6}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">A</text>',
        f'<text x="{Bx+12}" y="{By+6}" font-family="{FONT}" font-size="12" fill="{TEXT}">B</text>',
        f'<text x="{Cx}" y="{Cy-10}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">C</text>',
        f'<text x="{A1x+10:.1f}" y="{A1y-2:.1f}" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">A₁</text>',
        f'<text x="{B1x-10:.1f}" y="{B1y-2:.1f}" text-anchor="end" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">B₁</text>',
        f'<text x="{H1x}" y="{H1y+18}" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{ROSE}">C₁</text>',
        f'<text x="{Hx-10:.1f}" y="{Hy-8:.1f}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{ROSE}">H</text>',
        # Right summary box
        f'<rect x="392" y="64" width="342" height="196" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>',
        f'<text x="414" y="96" font-family="{FONT}" font-size="14" fill="{EMERALD}">Главные факты об ортоцентре</text>',
        f'<text x="414" y="128" font-family="{FONT}" font-size="12" fill="{TEXT}">• Четырёхугольник CA₁HB₁ вписанный</text>',
        f'<text x="426" y="146" font-family="{FONT}" font-size="11.5" fill="{MUTED}">(∠A₁ + ∠B₁ = 90° + 90° = 180°!)</text>',
        f'<text x="414" y="176" font-family="{FONT}" font-size="12" fill="{TEXT}">• A, B, A₁, B₁ лежат на окружности</text>',
        f'<text x="426" y="194" font-family="{FONT}" font-size="11.5" fill="{MUTED}">с диаметром AB (∠AA₁B = ∠AB₁B = 90°).</text>',
        f'<text x="414" y="224" font-family="{FONT}" font-size="12" fill="{INDIGO}">• ΔA₁B₁C ∼ ΔABC с k = |cos C|!</text>',
        f'<text x="414" y="244" font-family="{FONT}" font-size="11.5" fill="{ROSE}">• Симметрия H отн. стороны лежит на окр.</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege17_tangents_trapezoid() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Две касающиеся окружности и «крылья» трапеции</text>',
        # Left: 2 tangent circles
        f'<rect x="26" y="58" width="342" height="206" rx="14" fill="{BLUE_SOFT}" stroke="{BLUE}" stroke-width="1.8"/>',
        f'<text x="197" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{BLUE}">Внешнее касание и общая касательная</text>',
        f'<circle cx="132" cy="166" r="46" fill="{BG}" stroke="{BLUE}" stroke-width="2.2"/>',
        f'<circle cx="212" cy="186" r="36" fill="{BG}" stroke="{EMERALD}" stroke-width="2.2"/>',
        # Line of centers
        f'<line x1="132" y1="166" x2="212" y2="186" stroke="{AXIS}" stroke-width="1.8" stroke-dasharray="4 3"/>',
        # Common bottom external tangent approximate
        f'<line x1="76" y1="212" x2="274" y2="226" stroke="{ROSE}" stroke-width="2.4"/>',
        f'<text x="132" y="162" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{BLUE}">R</text>',
        f'<text x="212" y="182" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{EMERALD}">r</text>',
        f'<text x="197" y="250" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{ROSE}">Отрезок касательной: L = 2√(R · r)</text>',
        # Right: trapezoid wings
        f'<rect x="392" y="58" width="342" height="206" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>',
        f'<text x="563" y="84" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{AMBER}">Трапеция: крылья и формула площади</text>',
        # Trapezoid ABCD
        f'<polygon points="498,112 628,112 678,208 448,208" fill="{BG}" stroke="{TEXT}" stroke-width="2.2"/>',
        # Wings shaded
        f'<polygon points="498,112 563,144 448,208" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.2"/>',
        f'<polygon points="628,112 563,144 678,208" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.2"/>',
        f'<line x1="498" y1="112" x2="678" y2="208" stroke="{AXIS}" stroke-width="1.8"/>',
        f'<line x1="628" y1="112" x2="448" y2="208" stroke="{AXIS}" stroke-width="1.8"/>',
        f'<text x="563" y="128" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{INDIGO}">S_в</text>',
        f'<text x="563" y="192" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{INDIGO}">S_н</text>',
        f'<text x="498" y="162" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{EMERALD}">S₁</text>',
        f'<text x="628" y="162" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{EMERALD}">S₂</text>',
        f'<text x="563" y="236" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">S₁ = S₂ = √(S_в · S_н)</text>',
        f'<text x="563" y="253" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{AMBER}">S = (√S_в + √S_н)²</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'ege15-interval-bounce.svg': make_ege15_interval_bounce(),
    'ege15-odz-intersection.svg': make_ege15_odz_intersection(),
    'ege15-rationalization-map.svg': make_ege15_rationalization(),
    'ege16-credit-compare.svg': make_ege16_credit_compare(),
    'ege16-table-scheme.svg': make_ege16_table_scheme(),
    'ege16-optimization-int.svg': make_ege16_optimization(),
    'ege14-cube-section.svg': make_ege14_cube_section(),
    'ege14-ttp-scheme.svg': make_ege14_ttp(),
    'ege14-coord-normal.svg': make_ege14_coord_normal(),
    'ege17-four-points-circle.svg': make_ege17_four_points(),
    'ege17-orthocenter-heights.svg': make_ege17_orthocenter(),
    'ege17-tangent-circles-trapezoid.svg': make_ege17_tangents_trapezoid(),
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
