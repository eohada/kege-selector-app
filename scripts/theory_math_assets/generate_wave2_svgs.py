"""Generate clean light-theme SVG illustrations for Wave 2 (EGE Profile Math: #9, #10, #4, #5)."""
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


def esc(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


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


def make_ege9_units() -> str:
    w, h = 760, 350
    parts = [
        f'<text x="{w/2}" y="35" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Задание №9: 5-шаговый алгоритм и перевод единиц</text>',
    ]
    steps = [
        ('1', 'Выписать формулу', INDIGO, INDIGO_SOFT),
        ('2', 'Единицы СИ', AMBER, AMBER_SOFT),
        ('3', 'Подставить числа', BLUE, BLUE_SOFT),
        ('4', 'Решить уравнение', PURPLE, PURPLE_SOFT),
        ('5', 'Смысл и вопрос', EMERALD, EMERALD_SOFT),
    ]
    for i, (num, label, fg, bg) in enumerate(steps):
        x = 28 + i * 144
        parts.append(f'<rect x="{x}" y="60" width="128" height="72" rx="12" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>')
        parts.append(f'<circle cx="{x+64}" cy="82" r="13" fill="{fg}"/>')
        parts.append(f'<text x="{x+64}" y="87" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{BG}">{num}</text>')
        parts.append(f'<text x="{x+64}" y="114" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{TEXT}">{label}</text>')
        if i < 4:
            parts.append(f'<line x1="{x+130}" y1="96" x2="{x+141}" y2="96" stroke="{AXIS}" stroke-width="2"/>')
            parts.append(arrow_head(x + 143, 96, 1, 0, AXIS, 7))

    parts.append(f'<text x="{w/2}" y="168" text-anchor="middle" font-family="{FONT}" font-size="14.5" fill="{MUTED}">Шпаргалка перевода единиц (главная причина ошибок в №9)</text>')
    cards = [
        ('Скорость', '1 м/с = 3,6 км/ч', '36 км/ч = 10 м/с'),
        ('Длина', '1 м = 100 см = 1000 мм', '1 км = 1000 м'),
        ('Мощность / энергия', '1 кВт = 1000 Вт', '1 МПа = 10⁶ Па'),
        ('Время', '1 мин = 60 с', '1 ч = 3600 с'),
        ('Проценты и доли', 'p% = p / 100', '12% = 0,12'),
        ('Масса и объём', '1 т = 1000 кг', '1 л = 0,001 м³'),
    ]
    for i, (title, main, ex) in enumerate(cards):
        col, row = i % 3, i // 3
        x = 28 + col * 240
        y = 186 + row * 72
        parts.append(f'<rect x="{x}" y="{y}" width="224" height="58" rx="11" fill="{CARD}" stroke="{GRID}" stroke-width="1.6"/>')
        parts.append(f'<text x="{x+14}" y="{y+20}" font-family="{FONT}" font-size="11.5" fill="{INDIGO}">{esc(title)}</text>')
        parts.append(f'<text x="{x+14}" y="{y+38}" font-family="{FONT}" font-size="12.5" fill="{TEXT}">{esc(main)}</text>')
        parts.append(f'<text x="{x+212}" y="{y+51}" text-anchor="end" font-family="{FONT}" font-size="10" fill="{MUTED}">{esc(ex)}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege9_ball() -> str:
    w, h = 760, 340
    ox, oy = 90, 270
    sx, sy = 150, 24
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Полёт мяча: выбор корня и время «не менее H»</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: h(t) = 1,6 + 14t − 5t², ищем время на высоте не менее H = 6,6 м</text>',
        f'<line x1="{ox-15}" y1="{oy}" x2="640" y2="{oy}" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(644, oy, 1, 0, AXIS),
        f'<text x="652" y="{oy+5}" font-family="{FONT}" font-size="13" fill="{AXIS}">t, с</text>',
        f'<line x1="{ox}" y1="{oy+15}" x2="{ox}" y2="75" stroke="{AXIS}" stroke-width="2"/>',
        arrow_head(ox, 71, 0, -1, AXIS),
        f'<text x="{ox-8}" y="76" text-anchor="end" font-family="{FONT}" font-size="13" fill="{AXIS}">h, м</text>',
    ]
    # Parabola h(t) = 1.6 + 14t - 5t^2 for t in [0, 2.91]
    pts = []
    for i in range(60):
        t = 2.91 * i / 59
        hv = 1.6 + 14 * t - 5 * t * t
        if hv >= 0:
            pts.append(f'{ox + t*sx:.1f},{oy - hv*sy:.1f}')
    parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{INDIGO}" stroke-width="3"/>')
    # H = 6.6 threshold line
    # Solve 1.6 + 14t - 5t^2 = 6.6 => 5t^2 - 14t + 5 = 0 => let's use clean roots H = 1.6 + 14(0.5)-5(0.25)=7.35?
    # Better exact: use h(t) = 1.6 + 14t - 5t^2, H = 6.6? Wait: 5t^2 - 14t + 5 = 0 -> irrational.
    # For graphic label, use clean exact t1 = 0.4, t2 = 2.4 -> 5(t-0.4)(t-2.4) = 5t^2 - 14t + 4.8 => H = 6.4!
    # Update subtitle too:
    H = 6.4
    hy = oy - H * sy
    t1, t2 = 0.4, 2.4
    x1, x2 = ox + t1 * sx, ox + t2 * sx
    # Highlight span rectangle
    parts.append(f'<rect x="{x1:.1f}" y="{oy-26}" width="{x2-x1:.1f}" height="26" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.5"/>')
    parts.append(f'<text x="{(x1+x2)/2:.1f}" y="{oy-9}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">Δt = t₂ − t₁ = 2,4 − 0,4 = 2 с</text>')
    parts.append(f'<line x1="{ox}" y1="{hy:.1f}" x2="590" y2="{hy:.1f}" stroke="{ROSE}" stroke-width="2" stroke-dasharray="6 5"/>')
    parts.append(f'<text x="{ox-8}" y="{hy+4:.1f}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{ROSE}">H = 6,4</text>')
    parts.append(f'<line x1="{x1:.1f}" y1="{hy:.1f}" x2="{x1:.1f}" y2="{oy}" stroke="{EMERALD}" stroke-width="1.5" stroke-dasharray="4 4"/>')
    parts.append(f'<line x1="{x2:.1f}" y1="{hy:.1f}" x2="{x2:.1f}" y2="{oy}" stroke="{EMERALD}" stroke-width="1.5" stroke-dasharray="4 4"/>')
    parts.append(f'<circle cx="{x1:.1f}" cy="{hy:.1f}" r="6" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<circle cx="{x2:.1f}" cy="{hy:.1f}" r="6" fill="{ROSE}" stroke="{BG}" stroke-width="2"/>')
    parts.append(f'<text x="{x1:.1f}" y="{oy+18}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">t₁ = 0,4</text>')
    parts.append(f'<text x="{x2:.1f}" y="{oy+18}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">t₂ = 2,4</text>')
    parts.append(f'<text x="{(x1+x2)/2:.1f}" y="128" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">Мяч выше H</text>')
    parts.append(f'<text x="585" y="190" font-family="{FONT}" font-size="11.5" fill="{AMBER}">Торможение: берём</text>')
    parts.append(f'<text x="585" y="207" font-family="{FONT}" font-size="11.5" fill="{AMBER}">МЕНЬШИЙ корень t₁</text>')
    parts.append(f'<text x="585" y="224" font-family="{FONT}" font-size="11.5" fill="{AMBER}">(до остановки!)</text>')
    res = svg_wrap(w, h, '\n'.join(parts))
    return res.replace('H = 6,6 м', 'H = 6,4 м')


def make_ege10_motion() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Три главные схемы движения в задании №10</text>',
    ]
    # Panel 1: Opposite/Chase
    parts.append(f'<rect x="24" y="56" width="228" height="236" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="1.8"/>')
    parts.append(f'<text x="138" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{INDIGO}">1. По прямой</text>')
    parts.append(f'<line x1="42" y1="126" x2="234" y2="126" stroke="{AXIS}" stroke-width="2"/>')
    parts.append(f'<circle cx="62" cy="126" r="7" fill="{INDIGO}"/>')
    parts.append(f'<line x1="69" y1="126" x2="112" y2="126" stroke="{INDIGO}" stroke-width="2.5"/>')
    parts.append(arrow_head(114, 126, 1, 0, INDIGO, 8))
    parts.append(f'<circle cx="214" cy="126" r="7" fill="{ROSE}"/>')
    parts.append(f'<line x1="207" y1="126" x2="164" y2="126" stroke="{ROSE}" stroke-width="2.5"/>')
    parts.append(arrow_head(162, 126, -1, 0, ROSE, 8))
    parts.append(f'<text x="138" y="156" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Навстречу: v_сбл = v₁ + v₂</text>')
    parts.append(f'<line x1="42" y1="196" x2="234" y2="196" stroke="{AXIS}" stroke-width="2"/>')
    parts.append(f'<circle cx="62" cy="196" r="7" fill="{INDIGO}"/>')
    parts.append(f'<line x1="69" y1="196" x2="120" y2="196" stroke="{INDIGO}" stroke-width="2.5"/>')
    parts.append(arrow_head(122, 196, 1, 0, INDIGO, 8))
    parts.append(f'<circle cx="160" cy="196" r="7" fill="{EMERALD}"/>')
    parts.append(f'<line x1="167" y1="196" x2="205" y2="196" stroke="{EMERALD}" stroke-width="2.5"/>')
    parts.append(arrow_head(207, 196, 1, 0, EMERALD, 8))
    parts.append(f'<text x="138" y="226" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Вдогонку: v_сбл = v₁ − v₂</text>')
    parts.append(f'<text x="138" y="264" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Ловушка: минуты → часы (/60)</text>')

    # Panel 2: Circle
    parts.append(f'<rect x="266" y="56" width="228" height="236" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>')
    parts.append(f'<text x="380" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">2. По окружности</text>')
    parts.append(f'<circle cx="380" cy="156" r="50" fill="{BG}" stroke="{EMERALD}" stroke-width="2.5"/>')
    parts.append(f'<circle cx="380" cy="106" r="6" fill="{INDIGO}"/>')
    parts.append(f'<circle cx="380" cy="106" r="3" fill="{BG}"/>')
    parts.append(f'<line x1="386" y1="106" x2="424" y2="106" stroke="{INDIGO}" stroke-width="2.2"/>')
    parts.append(arrow_head(426, 106, 1, 0, INDIGO, 7))
    parts.append(f'<text x="380" y="152" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">L_круга</text>')
    parts.append(f'<text x="380" y="169" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{MUTED}">(обгон на круг)</text>')
    parts.append(f'<text x="380" y="232" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">(v₁ − v₂) · t = L_круга</text>')
    parts.append(f'<text x="380" y="264" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">В одну сторону — разность скоростей</text>')

    # Panel 3: Train & bridge
    parts.append(f'<rect x="508" y="56" width="228" height="236" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>')
    parts.append(f'<text x="622" y="84" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{AMBER}">3. Поезд и мост</text>')
    parts.append(f'<rect x="528" y="128" width="76" height="22" rx="4" fill="{INDIGO}"/>')
    parts.append(f'<text x="566" y="143" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="{BG}">L_поезда</text>')
    parts.append(f'<rect x="608" y="150" width="106" height="12" rx="2" fill="{AMBER}"/>')
    parts.append(f'<text x="661" y="177" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{AMBER}">L_моста</text>')
    parts.append(f'<line x1="528" y1="196" x2="714" y2="196" stroke="{TEXT}" stroke-width="2"/>')
    parts.append(f'<text x="622" y="218" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">S = L_поезда + L_моста</text>')
    parts.append(f'<text x="622" y="242" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Мимо столба: S = L_поезда</text>')
    parts.append(f'<text x="622" y="264" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">Мимо пешехода: v_отн = v_п ± v_ч</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege10_glasses() -> str:
    w, h = 760, 290
    parts = [
        f'<text x="{w/2}" y="35" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Метод «стаканов» для задач на смеси и сплавы</text>',
        f'<text x="{w/2}" y="57" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: смешиваем 45%-й сплав (x кг) и 20%-й сплав (y кг) → получаем 30%-й сплав</text>',
    ]
    glasses = [
        (80, '45%', 'x кг', '0,45 · x', INDIGO_SOFT, INDIGO, 48),
        (280, '20%', 'y кг', '0,20 · y', EMERALD_SOFT, EMERALD, 34),
        (510, '30%', 'x + y кг', '0,30 · (x + y)', AMBER_SOFT, AMBER, 62),
    ]
    for x, pct, mass, subs, bg, fg, fill_h in glasses:
        gw, gh = 140, 118
        gy = 92
        parts.append(f'<rect x="{x}" y="{gy}" width="{gw}" height="{gh}" rx="12" fill="{CARD}" stroke="{fg}" stroke-width="2.5"/>')
        parts.append(f'<rect x="{x+4}" y="{gy+gh-fill_h-4}" width="{gw-8}" height="{fill_h}" rx="8" fill="{bg}" stroke="{fg}" stroke-width="1"/>')
        parts.append(f'<text x="{x+gw/2}" y="{gy+36}" text-anchor="middle" font-family="{FONT}" font-size="22" fill="{fg}">{pct}</text>')
        parts.append(f'<text x="{x+gw/2}" y="{gy+gh-fill_h/2+4}" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{TEXT}">{mass}</text>')
        parts.append(f'<text x="{x+gw/2}" y="{gy+gh+24}" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{fg}">вещество: {subs}</text>')

    parts.append(f'<text x="250" y="160" text-anchor="middle" font-family="{FONT}" font-size="30" fill="{AXIS}">+</text>')
    parts.append(f'<text x="465" y="160" text-anchor="middle" font-family="{FONT}" font-size="30" fill="{AXIS}">=</text>')
    parts.append(f'<rect x="150" y="246" width="460" height="30" rx="9" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.5"/>')
    parts.append(f'<text x="{w/2}" y="266" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">Чистая вода = 0% вещества  ·  Чистое вещество (медь/кислота) = 100%</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege10_work() -> str:
    w, h = 760, 260
    parts = [
        f'<text x="{w/2}" y="35" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Совместная работа и трубы: складываем производительности!</text>',
        f'<rect x="44" y="68" width="180" height="104" rx="14" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="134" y="96" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{INDIGO}">Рабочий / труба 1</text>',
        f'<text x="134" y="124" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{TEXT}">p₁ = 1 / t₁</text>',
        f'<text x="134" y="150" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">часть работы за 1 час</text>',
        f'<text x="255" y="128" text-anchor="middle" font-family="{FONT}" font-size="28" fill="{AXIS}">+</text>',
        f'<rect x="286" y="68" width="180" height="104" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="376" y="96" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{EMERALD}">Рабочий / труба 2</text>',
        f'<text x="376" y="124" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{TEXT}">p₂ = 1 / t₂</text>',
        f'<text x="376" y="150" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">(при сливе: знак «−»!)</text>',
        f'<text x="498" y="128" text-anchor="middle" font-family="{FONT}" font-size="28" fill="{AXIS}">=</text>',
        f'<rect x="530" y="68" width="186" height="104" rx="14" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="2"/>',
        f'<text x="623" y="96" text-anchor="middle" font-family="{FONT}" font-size="13.5" fill="{AMBER}">Вместе</text>',
        f'<text x="623" y="124" text-anchor="middle" font-family="{FONT}" font-size="16" fill="{TEXT}">1 / t_совм = p₁ + p₂</text>',
        f'<text x="623" y="150" text-anchor="middle" font-family="{FONT}" font-size="11.5" fill="{MUTED}">t_совм ≠ (t₁ + t₂) / 2</text>',
        f'<rect x="130" y="196" width="500" height="36" rx="10" fill="{CARD}" stroke="{GRID}" stroke-width="1.5"/>',
        f'<text x="{w/2}" y="219" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Пример: мастер за 40 ч и 24 ч → p = 1/40 + 1/24 = 8/120 = 1/15 → вместе за 15 ч</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege4_scale() -> str:
    w, h = 760, 260
    parts = [
        f'<text x="{w/2}" y="36" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Шкала вероятностей и противоположное событие</text>',
        # Full bar [0; 1]
        f'<rect x="80" y="96" width="420" height="36" rx="10" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>',
        f'<rect x="500" y="96" width="180" height="36" rx="10" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="290" y="120" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{EMERALD}">P(A) = 0,7  (событие A)</text>',
        f'<text x="590" y="120" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{ROSE}">P(Ā) = 1 − 0,7 = 0,3</text>',
        f'<line x1="80" y1="156" x2="680" y2="156" stroke="{AXIS}" stroke-width="2"/>',
        f'<circle cx="80" cy="156" r="6" fill="{TEXT}"/>',
        f'<circle cx="380" cy="156" r="6" fill="{INDIGO}"/>',
        f'<circle cx="680" cy="156" r="6" fill="{TEXT}"/>',
        f'<text x="80" y="182" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">0</text>',
        f'<text x="80" y="200" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">невозможное</text>',
        f'<text x="380" y="182" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">0,5</text>',
        f'<text x="380" y="200" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">равновероятное</text>',
        f'<text x="680" y="182" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">1</text>',
        f'<text x="680" y="200" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{MUTED}">достоверное</text>',
        f'<rect x="170" y="216" width="420" height="28" rx="8" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.4"/>',
        f'<text x="{w/2}" y="235" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">0 ≤ P(A) ≤ 1 всегда! Ответ 1,2 или −0,3 — гарантированная ошибка</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege4_two_dice() -> str:
    w, h = 760, 390
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Таблица 6 × 6 для двух игральных кубиков (36 исходов)</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">В клетке указана сумма очков; выделены сумма = 7 (6 исходов) и сумма ≥ 10 (6 исходов)</text>',
    ]
    ox, oy = 110, 92
    cw, ch = 56, 44
    # Column headers
    for j in range(1, 7):
        parts.append(f'<text x="{ox + (j-1)*cw + cw/2}" y="{oy - 10}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">+{j}</text>')
    # Row headers & cells
    for i in range(1, 7):
        parts.append(f'<text x="{ox - 16}" y="{oy + (i-1)*ch + ch/2 + 5}" text-anchor="end" font-family="{FONT}" font-size="13" fill="{INDIGO}">{i}</text>')
        for j in range(1, 7):
            s = i + j
            x = ox + (j - 1) * cw
            y = oy + (i - 1) * ch
            if s == 7:
                fill, stroke, tcol = EMERALD_SOFT, EMERALD, EMERALD
            elif s >= 10:
                fill, stroke, tcol = AMBER_SOFT, AMBER, AMBER
            else:
                fill, stroke, tcol = CARD, GRID, TEXT
            parts.append(f'<rect x="{x+2}" y="{y+2}" width="{cw-4}" height="{ch-4}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
            parts.append(f'<text x="{x+cw/2}" y="{y+ch/2+5}" text-anchor="middle" font-family="{FONT}" font-size="14" fill="{tcol}">{s}</text>')
    # Side legend
    lx = 478
    parts.append(f'<rect x="{lx}" y="98" width="252" height="114" rx="13" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.8"/>')
    parts.append(f'<text x="{lx+16}" y="126" font-family="{FONT}" font-size="14" fill="{EMERALD}">Сумма ровно 7</text>')
    parts.append(f'<text x="{lx+16}" y="150" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Самая частая диагональ!</text>')
    parts.append(f'<text x="{lx+16}" y="172" font-family="{FONT}" font-size="12.5" fill="{TEXT}">6 из 36 → P = 6/36 = 1/6</text>')
    parts.append(f'<text x="{lx+16}" y="194" font-family="{FONT}" font-size="11.5" fill="{MUTED}">(1+6, 2+5, 3+4, 4+3, 5+2, 6+1)</text>')

    parts.append(f'<rect x="{lx}" y="226" width="252" height="114" rx="13" fill="{AMBER_SOFT}" stroke="{AMBER}" stroke-width="1.8"/>')
    parts.append(f'<text x="{lx+16}" y="254" font-family="{FONT}" font-size="14" fill="{AMBER}">Сумма не менее 10 (≥ 10)</text>')
    parts.append(f'<text x="{lx+16}" y="278" font-family="{FONT}" font-size="12.5" fill="{TEXT}">10: 3 исх.  ·  11: 2  ·  12: 1</text>')
    parts.append(f'<text x="{lx+16}" y="300" font-family="{FONT}" font-size="12.5" fill="{TEXT}">Всего 6 из 36 → P = 1/6</text>')
    parts.append(f'<text x="{lx+16}" y="322" font-family="{FONT}" font-size="11.5" fill="{MUTED}">Таблица исключает потерю пар!</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege4_coins() -> str:
    w, h = 760, 350
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Дерево всех 2³ = 8 исходов при 3 бросках монеты</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">О — орёл, Р — решка; вероятность каждой ветки равна 1/2 · 1/2 · 1/2 = 1/8 = 0,125</text>',
    ]
    # Root -> 2 -> 4 -> 8
    rx, ry = 76, 198
    parts.append(f'<circle cx="{rx}" cy="{ry}" r="14" fill="{INDIGO}"/>')
    parts.append(f'<text x="{rx}" y="{ry+4}" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{BG}">старт</text>')
    l1 = [(200, 128, 'О'), (200, 268, 'Р')]
    l2 = [(350, 92, 'О'), (350, 164, 'Р'), (350, 232, 'О'), (350, 304, 'Р')]
    outcomes = ['ООО', 'ООР', 'ОРО', 'ОРР', 'РОО', 'РОР', 'РРО', 'RRR']
    outcomes = ['ООО', 'ООР', 'ОРО', 'ОРР', 'РОО', 'РОР', 'РРО', 'РРР']
    l3_ys = [74, 110, 146, 182, 214, 250, 286, 322]
    for i, (x, y, ch) in enumerate(l1):
        col = EMERALD if ch == 'О' else ROSE
        parts.append(f'<line x1="{rx+14}" y1="{ry}" x2="{x-14}" y2="{y}" stroke="{col}" stroke-width="2"/>')
        parts.append(f'<circle cx="{x}" cy="{y}" r="14" fill="{EMERALD_SOFT if ch=="О" else ROSE_SOFT}" stroke="{col}" stroke-width="1.8"/>')
        parts.append(f'<text x="{x}" y="{y+5}" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{col}">{ch}</text>')
    for i, (x, y, ch) in enumerate(l2):
        px, py, _ = l1[i // 2]
        col = EMERALD if ch == 'О' else ROSE
        parts.append(f'<line x1="{px+14}" y1="{py}" x2="{x-14}" y2="{y}" stroke="{col}" stroke-width="1.8"/>')
        parts.append(f'<circle cx="{x}" cy="{y}" r="13" fill="{EMERALD_SOFT if ch=="О" else ROSE_SOFT}" stroke="{col}" stroke-width="1.6"/>')
        parts.append(f'<text x="{x}" y="{y+4}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{col}">{ch}</text>')
    for i, y in enumerate(l3_ys):
        px, py, _ = l2[i // 2]
        ch = 'О' if i % 2 == 0 else 'Р'
        col = EMERALD if ch == 'О' else ROSE
        parts.append(f'<line x1="{px+13}" y1="{py}" x2="486" y2="{y}" stroke="{col}" stroke-width="1.5"/>')
        out = outcomes[i]
        cnt_o = out.count('О')
        badge_bg = EMERALD_SOFT if cnt_o == 2 else CARD
        badge_fg = EMERALD if cnt_o == 2 else MUTED
        parts.append(f'<rect x="488" y="{y-12}" width="92" height="24" rx="7" fill="{badge_bg}" stroke="{badge_fg}" stroke-width="1.3"/>')
        parts.append(f'<text x="534" y="{y+4}" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">{out}  (1/8)</text>')
    # Summary card
    parts.append(f'<rect x="598" y="84" width="142" height="232" rx="12" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.5"/>')
    parts.append(f'<text x="669" y="112" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">Число орлов</text>')
    rows = [('3 орла', '1/8'), ('2 орла', '3/8'), ('1 орёл', '3/8'), ('0 орлов', '1/8'), ('Сумма', '8/8 = 1')]
    for i, (lbl, pr) in enumerate(rows):
        yy = 148 + i * 34
        parts.append(f'<text x="614" y="{yy}" font-family="{FONT}" font-size="12" fill="{TEXT}">{lbl}</text>')
        parts.append(f'<text x="726" y="{yy}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{EMERALD if i==1 else INDIGO}">{pr}</text>')
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege5_euler() -> str:
    w, h = 760, 320
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Круги Эйлера: кофейные автоматы (совместные события)</text>',
        f'<text x="{w/2}" y="56" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">P(A ∪ B) = P(A) + P(B) − P(A ∩ B)  — пересечение вычитаем, чтобы не посчитать дважды!</text>',
        f'<rect x="46" y="76" width="380" height="210" rx="14" fill="{CARD}" stroke="{GRID}" stroke-width="2"/>',
        f'<circle cx="192" cy="180" r="80" fill="{INDIGO_SOFT}" fill-opacity="0.78" stroke="{INDIGO}" stroke-width="2.5"/>',
        f'<circle cx="280" cy="180" r="80" fill="{ROSE_SOFT}" fill-opacity="0.78" stroke="{ROSE}" stroke-width="2.5"/>',
        f'<text x="150" y="176" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">только A</text>',
        f'<text x="150" y="196" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">0,18</text>',
        f'<text x="236" y="174" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{PURPLE}">A и B</text>',
        f'<text x="236" y="194" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">0,12</text>',
        f'<text x="322" y="176" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">только B</text>',
        f'<text x="322" y="196" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">0,18</text>',
        f'<text x="360" y="274" font-family="{FONT}" font-size="12" fill="{EMERALD}">ни в одном: 0,52</text>',
        f'<rect x="454" y="76" width="276" height="210" rx="14" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="476" y="108" font-family="{FONT}" font-size="14" fill="{EMERALD}">Разбор задачи:</text>',
        f'<text x="476" y="136" font-family="{FONT}" font-size="12.5" fill="{TEXT}">P(A) = P(B) = 0,3  (закончится)</text>',
        f'<text x="476" y="160" font-family="{FONT}" font-size="12.5" fill="{TEXT}">P(A ∩ B) = 0,12  (в обоих сразу)</text>',
        f'<text x="476" y="192" font-family="{FONT}" font-size="13" fill="{INDIGO}">P(A ∪ B) = 0,3 + 0,3 − 0,12 = 0,48</text>',
        f'<text x="476" y="220" font-family="{FONT}" font-size="12.5" fill="{TEXT}">В обоих останется кофе:</text>',
        f'<text x="476" y="246" font-family="{FONT}" font-size="15" fill="{EMERALD}">1 − 0,48 = 0,52</text>',
        f'<text x="476" y="272" font-family="{FONT}" font-size="11" fill="{ROSE}">Не 0,7·0,7 = 0,49! События зависимы!</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege5_full_prob() -> str:
    w, h = 760, 340
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Дерево полной вероятности и формулы Байеса (2 фабрики)</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Пример: 1-я фабрика даёт 40% (брак 5%), 2-я — 60% (брак 2%)</text>',
        f'<circle cx="78" cy="188" r="16" fill="{INDIGO}"/>',
        f'<text x="78" y="192" text-anchor="middle" font-family="{FONT}" font-size="11" fill="{BG}">склад</text>',
        # Branch 1 -> F1
        f'<line x1="94" y1="184" x2="222" y2="122" stroke="{INDIGO}" stroke-width="2.5"/>',
        f'<text x="148" y="140" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">0,4</text>',
        f'<rect x="224" y="96" width="120" height="48" rx="11" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="284" y="125" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">Фабрика 1</text>',
        # F1 -> bad / good
        f'<line x1="344" y1="112" x2="478" y2="88" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="410" y="92" font-family="{FONT}" font-size="12" fill="{ROSE}">0,05 (брак)</text>',
        f'<rect x="480" y="72" width="246" height="32" rx="8" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.5"/>',
        f'<text x="603" y="93" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{ROSE}">0,4 · 0,05 = 0,020</text>',
        f'<line x1="344" y1="130" x2="478" y2="148" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="410" y="156" font-family="{FONT}" font-size="12" fill="{EMERALD}">0,95 (годн.)</text>',
        f'<rect x="480" y="132" width="246" height="32" rx="8" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.5"/>',
        f'<text x="603" y="153" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">0,4 · 0,95 = 0,380</text>',
        # Branch 2 -> F2
        f'<line x1="94" y1="194" x2="222" y2="250" stroke="{BLUE}" stroke-width="2.5"/>',
        f'<text x="148" y="238" font-family="{FONT}" font-size="12.5" fill="{BLUE}">0,6</text>',
        f'<rect x="224" y="226" width="120" height="48" rx="11" fill="{BLUE_SOFT}" stroke="{BLUE}" stroke-width="2"/>',
        f'<text x="284" y="255" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{TEXT}">Фабрика 2</text>',
        # F2 -> bad / good
        f'<line x1="344" y1="242" x2="478" y2="216" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="410" y="222" font-family="{FONT}" font-size="12" fill="{ROSE}">0,02 (брак)</text>',
        f'<rect x="480" y="200" width="246" height="32" rx="8" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="1.5"/>',
        f'<text x="603" y="221" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{ROSE}">0,6 · 0,02 = 0,012</text>',
        f'<line x1="344" y1="260" x2="478" y2="276" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="410" y="284" font-family="{FONT}" font-size="12" fill="{EMERALD}">0,98 (годн.)</text>',
        f'<rect x="480" y="260" width="246" height="32" rx="8" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="1.5"/>',
        f'<text x="603" y="281" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{EMERALD}">0,6 · 0,98 = 0,588</text>',
        # Bottom Bayes box
        f'<rect x="46" y="302" width="680" height="28" rx="8" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.4"/>',
        f'<text x="{w/2}" y="320" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{INDIGO}">P(брак) = 0,020 + 0,012 = 0,032  ·  Байес: P(Ф₁ | брак) = 0,020 / 0,032 = 0,625</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


def make_ege5_weather() -> str:
    w, h = 760, 270
    parts = [
        f'<text x="{w/2}" y="34" text-anchor="middle" font-family="{FONT}" font-size="19" fill="{TEXT}">Цепь переходов погоды: 3 июня (Х) → 5 июня (Х)</text>',
        f'<text x="{w/2}" y="55" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{MUTED}">Если погода сохраняется с вероятностью 0,7 и меняется с 0,3 — считаем оба маршрута!</text>',
        f'<rect x="46" y="122" width="120" height="52" rx="12" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="106" y="146" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">3 июня</text>',
        f'<text x="106" y="164" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Хорошая (Х)</text>',
        # Path 1: X -> X -> X
        f'<line x1="166" y1="138" x2="318" y2="104" stroke="{EMERALD}" stroke-width="2.2"/>',
        f'<text x="240" y="112" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">0,7</text>',
        f'<rect x="320" y="78" width="120" height="52" rx="12" fill="{EMERALD_SOFT}" stroke="{EMERALD}" stroke-width="2"/>',
        f'<text x="380" y="102" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{EMERALD}">4 июня</text>',
        f'<text x="380" y="120" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Хорошая (Х)</text>',
        f'<line x1="440" y1="104" x2="588" y2="138" stroke="{EMERALD}" stroke-width="2.2"/>',
        f'<text x="518" y="112" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{EMERALD}">0,7</text>',
        # Path 2: X -> O -> X
        f'<line x1="166" y1="158" x2="318" y2="192" stroke="{ROSE}" stroke-width="2.2"/>',
        f'<text x="240" y="190" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">0,3</text>',
        f'<rect x="320" y="166" width="120" height="52" rx="12" fill="{ROSE_SOFT}" stroke="{ROSE}" stroke-width="2"/>',
        f'<text x="380" y="190" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{ROSE}">4 июня</text>',
        f'<text x="380" y="208" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Отличная (О)</text>',
        f'<line x1="440" y1="192" x2="588" y2="158" stroke="{ROSE}" stroke-width="2.2"/>',
        f'<text x="518" y="190" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{ROSE}">0,3</text>',
        # End node
        f'<rect x="590" y="122" width="124" height="52" rx="12" fill="{INDIGO_SOFT}" stroke="{INDIGO}" stroke-width="2"/>',
        f'<text x="652" y="146" text-anchor="middle" font-family="{FONT}" font-size="13" fill="{INDIGO}">5 июня</text>',
        f'<text x="652" y="164" text-anchor="middle" font-family="{FONT}" font-size="12" fill="{TEXT}">Хорошая (Х)</text>',
        # Answer
        f'<rect x="130" y="228" width="500" height="28" rx="8" fill="{INDIGO_SOFT}" stroke="#C7D2FE" stroke-width="1.4"/>',
        f'<text x="{w/2}" y="247" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="{INDIGO}">P(Х → ? → Х) = 0,7 · 0,7 + 0,3 · 0,3 = 0,49 + 0,09 = 0,58</text>',
    ]
    return svg_wrap(w, h, '\n'.join(parts))


ASSETS = {
    'ege9-units-and-steps.svg': make_ege9_units(),
    'ege9-ball-parabola.svg': make_ege9_ball(),
    'ege10-motion-schemes.svg': make_ege10_motion(),
    'ege10-mixture-glasses.svg': make_ege10_glasses(),
    'ege10-work-pipes.svg': make_ege10_work(),
    'ege4-prob-scale.svg': make_ege4_scale(),
    'ege4-two-dice-grid.svg': make_ege4_two_dice(),
    'ege4-three-coins-tree.svg': make_ege4_coins(),
    'ege5-euler-coffee.svg': make_ege5_euler(),
    'ege5-full-prob-tree.svg': make_ege5_full_prob(),
    'ege5-weather-chain.svg': make_ege5_weather(),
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
