"""Automated SVG layout & sanitizer checker for BooStudy theory SVGs."""
from __future__ import annotations

import math
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

ALLOWED_TAGS = {
    'svg', 'g', 'path', 'line', 'circle', 'ellipse',
    'rect', 'polyline', 'polygon', 'text', 'tspan',
}
DISALLOWED_TAGS = {'defs', 'marker', 'linearGradient', 'radialGradient', 'style', 'script', 'clipPath', 'mask'}
TRANSLATE_RE = re.compile(r'translate\(\s*([+-]?\d+(?:\.\d+)?)(?:[\s,]+([+-]?\d+(?:\.\d+)?))?\s*\)')


def local_tag(el: ET.Element) -> str:
    return el.tag.split('}', 1)[-1]


def parse_float(val: str | None, default: float = 0.0) -> float:
    if val is None:
        return default
    m = re.match(r'[+-]?\d+(?:\.\d+)?', val.strip())
    return float(m.group(0)) if m else default


def est_width(text: str, font_size: float) -> float:
    w = 0.0
    for ch in text:
        if ch in ' iIl.,;:!|()[]{}·′’\'':
            w += font_size * 0.36
        elif ch in 'mwMWжшщфюЖШЩФЮ':
            w += font_size * 0.82
        elif ch.isupper() or ch in 'ΣΠΩΔ≥≤≠≈√π∞':
            w += font_size * 0.68
        else:
            w += font_size * 0.62
    return w


def text_bbox(el: ET.Element, tx: float, ty: float) -> tuple[float, float, float, float, str] | None:
    font_size = parse_float(el.get('font-size'), 12.0)
    x = parse_float(el.get('x'), 0.0) + tx
    y = parse_float(el.get('y'), 0.0) + ty
    anchor = (el.get('text-anchor') or 'start').strip()

    tspans = [c for c in list(el) if local_tag(c) == 'tspan']
    lines: list[tuple[str, float, float, float]] = []
    if tspans:
        cur_y = y
        for sp in tspans:
            txt = (sp.text or '').strip()
            if not txt:
                continue
            sp_fs = parse_float(sp.get('font-size'), font_size)
            sp_x = parse_float(sp.get('x'), x - tx) + tx if sp.get('x') is not None else x
            if sp.get('y') is not None:
                cur_y = parse_float(sp.get('y'), 0.0) + ty
            elif sp.get('dy') is not None:
                cur_y += parse_float(sp.get('dy'), 0.0)
            lines.append((txt, sp_x, cur_y, sp_fs))
    else:
        txt = ''.join(el.itertext()).strip()
        if txt:
            lines.append((txt, x, y, font_size))

    if not lines:
        return None

    x0, y0, x1, y1 = math.inf, math.inf, -math.inf, -math.inf
    joined = ' / '.join(l[0] for l in lines)
    for txt, lx, ly, fs in lines:
        w = est_width(txt, fs)
        if anchor == 'middle':
            bx0, bx1 = lx - w / 2, lx + w / 2
        elif anchor == 'end':
            bx0, bx1 = lx - w, lx
        else:
            bx0, bx1 = lx, lx + w
        by0, by1 = ly - fs * 0.85, ly + fs * 0.22
        x0 = min(x0, bx0)
        y0 = min(y0, by0)
        x1 = max(x1, bx1)
        y1 = max(y1, by1)
    return (x0, y0, x1, y1, joined)


def bbox_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], tol: float = 2.0) -> bool:
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox > tol and oy > tol


def seg_intersects_rect(x1: float, y1: float, x2: float, y2: float, rx0: float, ry0: float, rx1: float, ry1: float) -> bool:
    # Check axis-aligned lines quickly (axes)
    if abs(y1 - y2) < 1.5:  # horizontal line
        ly = (y1 + y2) / 2
        lx0, lx1 = min(x1, x2), max(x1, x2)
        return (ry0 + 1.0 < ly < ry1 - 1.0) and (lx1 > rx0 + 1.0 and lx0 < rx1 - 1.0)
    if abs(x1 - x2) < 1.5:  # vertical line
        lx = (x1 + x2) / 2
        ly0, ly1 = min(y1, y2), max(y1, y2)
        return (rx0 + 1.0 < lx < rx1 - 1.0) and (ly1 > ry0 + 1.0 and ly0 < ry1 - 1.0)
    return False


def circle_crosses_rect(cx: float, cy: float, r: float, rx0: float, ry0: float, rx1: float, ry1: float) -> bool:
    # Check if circle circumference passes strictly through the interior of text bbox
    closest_x = max(rx0, min(cx, rx1))
    closest_y = max(ry0, min(cy, ry1))
    dist_min = math.hypot(closest_x - cx, closest_y - cy)
    corners = [(rx0, ry0), (rx1, ry0), (rx0, ry1), (rx1, ry1)]
    dist_max = max(math.hypot(px - cx, py - cy) for px, py in corners)
    return dist_min < r - 2.0 and dist_max > r + 2.0


def walk(el: ET.Element, tx: float, ty: float, texts, rects, lines, circles, tag_issues):
    tag = local_tag(el)
    if tag in DISALLOWED_TAGS or tag not in ALLOWED_TAGS:
        tag_issues.append(f'BAD_TAG:{tag}')
    tf = el.get('transform') or ''
    m = TRANSLATE_RE.search(tf)
    if m:
        tx += float(m.group(1))
        ty += float(m.group(2) or 0.0)

    if tag == 'text':
        tb = text_bbox(el, tx, ty)
        if tb:
            texts.append(tb)
        return
    if tag == 'rect':
        x = parse_float(el.get('x'), 0.0) + tx
        y = parse_float(el.get('y'), 0.0) + ty
        w = parse_float(el.get('width'), 0.0)
        h = parse_float(el.get('height'), 0.0)
        fill = (el.get('fill') or '').lower()
        rects.append((x, y, x + w, y + h, w, h, fill))
    elif tag == 'line':
        x1 = parse_float(el.get('x1'), 0.0) + tx
        y1 = parse_float(el.get('y1'), 0.0) + ty
        x2 = parse_float(el.get('x2'), 0.0) + tx
        y2 = parse_float(el.get('y2'), 0.0) + ty
        stroke = (el.get('stroke') or '').lower()
        lines.append((x1, y1, x2, y2, stroke))
    elif tag == 'circle':
        cx = parse_float(el.get('cx'), 0.0) + tx
        cy = parse_float(el.get('cy'), 0.0) + ty
        r = parse_float(el.get('r'), 0.0)
        fill = (el.get('fill') or '').lower()
        stroke = (el.get('stroke') or '').lower()
        circles.append((cx, cy, r, fill, stroke))

    for child in list(el):
        walk(child, tx, ty, texts, rects, lines, circles, tag_issues)


def check_svg(path: pathlib.Path) -> list[str]:
    issues: list[str] = []
    tree = ET.parse(path)
    root = tree.getroot()
    vb = [float(v) for v in re.split(r'[\s,]+', (root.get('viewBox') or '0 0 800 500').strip())]
    vx0, vy0, vw, vh = vb
    vx1, vy1 = vx0 + vw, vy0 + vh

    texts, rects, lines, circles, tag_issues = [], [], [], [], []
    walk(root, 0.0, 0.0, texts, rects, lines, circles, tag_issues)
    issues.extend(tag_issues)

    # 1. viewBox overflow (margin >= 12px)
    margin = 12.0
    for x0, y0, x1, y1, txt in texts:
        if x0 < vx0 + margin or y0 < vy0 + margin or x1 > vx1 - margin or y1 > vy1 - margin:
            issues.append(f'VIEWBOX({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f} vs {vw:.0f}x{vh:.0f}): "{txt[:35]}"')

    # 2. Pill rect overflow (only check small background pills, h <= 64, w < vw * 0.92)
    pill_rects = [r for r in rects if 14 <= r[5] <= 64 and 30 <= r[4] < vw * 0.96 and r[6] not in ('none', '')]
    for x0, y0, x1, y1, txt in texts:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        for rx0, ry0, rx1, ry1, rw, rh, _ in pill_rects:
            if rx0 - 20 <= cx <= rx1 + 20 and ry0 + 2 <= cy <= ry1 - 2:
                # Single-line or pill label sitting inside this rect
                if x0 < rx0 + 4 or x1 > rx1 - 4:
                    issues.append(f'PILL_OVERFLOW(text={x1-x0:.0f}px vs rect={rw:.0f}px): "{txt[:40]}"')

    # 3. Text-to-text overlaps
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            a, b = texts[i], texts[j]
            if bbox_overlap(a[:4], b[:4], tol=1.5):
                issues.append(f'TEXT_OVERLAP: "{a[4][:25]}" <-> "{b[4][:25]}"')

    # 4. Text overlapping long axis lines (length >= 160px) or large circles (r >= 90px, fill=none)
    # Ignore texts backed by a white pill rect (fill=#fff/#ffffff/#f8fafc etc.)
    white_pills = [r for r in rects if r[6] in ('#fff', '#ffffff', '#fafbff', '#f8fafc', '#fefce8', '#eef2ff', '#ecfdf5', '#fff1f2', '#fffbeb', '#f5f3ff') and r[4] < vw * 0.85 and r[5] <= 72]

    def has_backing_pill(tb):
        x0, y0, x1, y1 = tb[:4]
        for rx0, ry0, rx1, ry1, *_ in white_pills:
            if rx0 <= x0 + 4 and rx1 >= x1 - 4 and ry0 <= y0 + 4 and ry1 >= y1 - 4:
                return True
        return False

    axis_lines = [l for l in lines if math.hypot(l[2] - l[0], l[3] - l[1]) >= 160 and l[4] in ('#475569', '#334155', '#0f172a', '#64748b', '#94a3b8')]
    big_circles = [c for c in circles if c[2] >= 90 and c[3] in ('none', '')]

    for tb in texts:
        if has_backing_pill(tb):
            continue
        x0, y0, x1, y1, txt = tb
        for lx1, ly1, lx2, ly2, _ in axis_lines:
            if seg_intersects_rect(lx1, ly1, lx2, ly2, x0, y0, x1, y1):
                issues.append(f'AXIS_COLLISION: "{txt[:30]}"')
                break
        for ccx, ccy, cr, _, _ in big_circles:
            if circle_crosses_rect(ccx, ccy, cr, x0, y0, x1, y1):
                issues.append(f'CIRCLE_COLLISION: "{txt[:30]}"')
                break

    return issues


def main() -> int:
    assets_dir = pathlib.Path('content/theory_math/ege_math_profile/assets')
    svgs = sorted(assets_dir.glob('*.svg'))
    total_issues = 0
    files_with_issues = 0
    for svg in svgs:
        issues = check_svg(svg)
        if issues:
            files_with_issues += 1
            total_issues += len(issues)
            print(f'[{len(issues):2d}] {svg.name}')
            for iss in issues:
                print('    -', iss)
    print(f'\nSUMMARY: {len(svgs)} SVGs checked, {files_with_issues} with issues, {total_issues} total issues')
    return 0 if total_issues == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
