"""HTML sanitization, Word cleanup, and content fingerprinting."""
from __future__ import annotations

import hashlib
import re
from bs4 import BeautifulSoup, Tag

JUNK_GDRIVE_IDS = (
    '1fD8sXz2xAfoSSeHpSqtqW9fcRnp15nad',
    '1sqh-0u9UwV3OY70boSQQF9knY9QjQHRY',
    '1cH0vLexVRbivNXE9qunhmUywkhQ5Brls',
    '12lRyiIXhBWchhZCg0dDcUaKn9qEh1Y1L',
    '1N2lMkBholiacPCsmbEvVOFlBqzjOtRrz',
    '1-ltdNl9ilgh25ew3BF0X0NHczyHSuHO2',
    '1C_UgH2l01acG-kgvGCdbNoolHjG6EwXH',
    '16h8CLQqaAuHqLpXSYd7YsrzVktg5Lz8B',
)
_DROP_STYLE_PREFIXES = (
    'mso-', 'font-family', 'line-height', 'margin-left', 'margin-right',
    'margin-top', 'margin-bottom', 'text-indent', 'tab-stops',
    'width', 'min-width', 'max-width', 'height',
)
_TABLE_TAGS = {'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'col', 'colgroup'}


def _is_empty_node(tag: Tag) -> bool:
    if tag.find(['img', 'math', 'svg', 'table', 'iframe', 'video', 'audio']):
        return False
    return not tag.get_text(' ', strip=True).replace('\xa0', '').strip()


def sanitize_html(raw_html: str) -> str:
    """Clean MS Word junk, fixed table dims, and service placeholder icons."""
    if not raw_html:
        return ''
    raw_html = raw_html.replace('\u00ad', '')
    soup = BeautifulSoup(raw_html, 'html.parser')

    # Drop script/style/noscript/iframe tags
    for bad in list(soup.find_all(['script', 'style', 'noscript', 'iframe', 'object', 'embed'])):
        bad.decompose()

    # Remove known junk GDrive placeholder icons
    for img in list(soup.find_all('img')):
        src = str(img.get('src') or '')
        if not any(gid in src for gid in JUNK_GDRIVE_IDS):
            continue
        parent = img.parent
        img.decompose()
        if isinstance(parent, Tag) and parent.name == 'a' and _is_empty_node(parent):
            gp = parent.parent
            parent.decompose()
            parent = gp
        while isinstance(parent, Tag) and parent.name in ('span', 'p', 'strong', 'em', 'td', 'th', 'tr', 'tbody', 'table'):
            if not _is_empty_node(parent):
                break
            gp = parent.parent
            parent.decompose()
            parent = gp

    for tag in soup.find_all(True):
        classes = tag.get('class')
        if classes:
            kept = [c for c in classes if not re.match(r'^mso', str(c), re.I)]
            if kept:
                tag['class'] = kept
            else:
                del tag['class']
        if tag.name in _TABLE_TAGS:
            for attr in ('width', 'height', 'align', 'valign'):
                if attr in tag.attrs and attr in ('width', 'height'):
                    del tag.attrs[attr]
        if 'style' in tag.attrs:
            kept_styles = []
            for part in str(tag.get('style') or '').split(';'):
                part = part.strip()
                if not part or ':' not in part:
                    continue
                prop, val = part.split(':', 1)
                if not any(prop.strip().lower().startswith(p) for p in _DROP_STYLE_PREFIXES):
                    kept_styles.append(f'{prop.strip()}: {val.strip()}')
            if kept_styles:
                tag['style'] = '; '.join(kept_styles)
            else:
                del tag['style']

    return str(soup).strip()


def normalize_plain_text(html_str: str) -> str:
    """Normalized text for deduplication fingerprint."""
    soup = BeautifulSoup(html_str or '', 'html.parser')
    txt = soup.get_text(' ', strip=True)
    txt = txt.replace('\xa0', ' ').replace('\u200b', '').lower()
    txt = re.sub(r'\s+', '', txt)
    txt = re.sub(r'[^a-zа-яё0-9]', '', txt)
    return txt


def compute_content_fingerprint(html_str: str) -> str:
    norm = normalize_plain_text(html_str)
    # Include formula/figure image signatures so tasks with identical text
    # ("Найдите корень уравнения") and different SVG formulas do not collide!
    if html_str and '<img' in html_str.lower():
        soup = BeautifulSoup(html_str, 'html.parser')
        img_sigs = []
        for img in soup.find_all('img'):
            alt = (img.get('alt') or '').strip()
            src = (img.get('src') or '').strip()
            if alt:
                img_sigs.append(re.sub(r'\s+', '', alt.lower()))
            elif src:
                img_sigs.append(src.split('/')[-1].lower())
        if img_sigs:
            norm = norm + '|' + '|'.join(img_sigs)
    if not norm:
        return ''
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()


def normalize_short_answer(raw: str | None) -> str:
    """Normalize short answer (Russian decimal comma, trim whitespace/trailing period)."""
    if raw is None:
        return ''
    s = str(raw).strip()
    s = s.replace('\xa0', ' ').replace('−', '-').replace('–', '-').replace('—', '-')
    s = re.sub(r'^ответ\s*[:\-–—.]?\s*', '', s, flags=re.I).strip()
    s = s.rstrip('.').strip()
    # Replace decimal dot with comma for pure numeric values
    if re.fullmatch(r'-?\d+\.\d+', s):
        s = s.replace('.', ',')
    # Remove spaces inside pure numeric answers (e.g. "1 500" -> "1500")
    if re.fullmatch(r'-?\d+(?: \d{3})+(?:[,.]\d+)?', s):
        s = s.replace(' ', '')
    return s
