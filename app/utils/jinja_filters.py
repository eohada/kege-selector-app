"""
Jinja2 фильтры для шаблонов
"""
import html as html_lib
import json
import re
from urllib.parse import quote, urljoin, urlsplit
from typing import Optional

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from app.auth.rbac_utils import mask_contact_info
from flask import url_for, request
from flask_login import current_user
from markupsafe import Markup, escape


def ui_icon(key, size="sm", title=None, decorative=True, extra_class=""):
    """
    Render a Lucide SVG icon inline.
    Usage in Jinja: {{ ui_icon('nav.students', 'md') }}
    """
    from app.utils.icons import get_icon_svg_inner

    size = str(size or "sm")
    if size not in ("sm", "md", "lg"):
        size = "sm"

    svg_class = f"ui-icon ui-icon--{size}"
    if extra_class:
        svg_class = f"{svg_class} {extra_class}"

    inner = get_icon_svg_inner(str(key or ""))

    wrapper_aria = ' aria-hidden="true"' if decorative else ""
    aria_attr = ' aria-hidden="true"' if decorative else ""
    role_attr = "" if decorative else ' role="img"'
    label_attr = ""
    if (not decorative) and title:
        label_attr = f' aria-label="{escape(str(title))}"'

    if inner:
        html = (
            f'<span class="ui-icon-slot ui-icon-slot--{escape(size)}"'
            f"{wrapper_aria}>"
            f'<svg class="{escape(svg_class)}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
            f"{aria_attr}{role_attr}{label_attr} focusable=\"false\">"
            f"{inner}"
            f"</svg>"
            f"</span>"
        )
    else:
        sprite_href = url_for("static", filename="icons/sprite.svg") + f"#{escape(str(key or '').replace('.', '-'))}"
        html = (
            f'<span class="ui-icon-slot ui-icon-slot--{escape(size)}" '
            f'data-asset-key="{escape(str(key or ""))}"'
            f"{wrapper_aria}>"
            f'<svg class="{escape(svg_class)}"{aria_attr}{role_attr}{label_attr} focusable="false">'
            f'<use href="{escape(sprite_href)}"></use>'
            f"</svg>"
            f"</span>"
        )
    return Markup(html)


def _deduplicate_latex_blocks(html: str) -> str:
    """Удаляет подряд идущие одинаковые блоки $...$ и $$...$$ (убирает дубликат и текст между ними)."""
    if not html or not html.strip():
        return html
    for pattern, delimiter in [
        (re.compile(r'\$\$([^$]+?)\$\$'), '$$'),
        (re.compile(r'\$([^$]+?)\$'), '$'),
    ]:
        matches = list(pattern.finditer(html))
        to_remove = []
        for i in range(len(matches) - 1):
            c1 = matches[i].group(1).strip()
            c2 = matches[i + 1].group(1).strip()
            if c1 == c2:
                to_remove.append((matches[i].end(), matches[i + 1].end()))
        for start, end in reversed(to_remove):
            html = html[:start] + ' ' + html[end:]
    return html


# Паттерн: текст формулы-дубликата без степеней (цифры склеены: 144^26 → 14426)
_MANGLED_FORMULA_PATTERN = re.compile(
    r'^\s*[\d\s·⋅\+−\-]+\s*$'
)


def _remove_duplicate_formula_text_after_katex(soup: BeautifulSoup) -> None:
    """Удаляет дублирующий текст формулы, идущий сразу после элемента .katex."""
    for katex in soup.find_all('span', class_=lambda c: c and 'katex' in (c if isinstance(c, str) else ' '.join(c))):
        n = katex.next_sibling
        if n is None:
            continue
        text = None
        if hasattr(n, 'string') and getattr(n, 'string', None) is not None:
            text = (n.string or '').strip()
        elif getattr(n, 'name', None) and n.name and getattr(n, 'get_text', None):
            text = n.get_text(strip=True) if hasattr(n, 'get_text') else ''
        if not text or len(text) > 300:
            continue
        # Удалить дубликат в виде «склеенных» чисел (6·144^26 → 486·14426+11·1275−48)
        if 15 <= len(text) <= 250 and _MANGLED_FORMULA_PATTERN.match(text):
            if hasattr(n, 'replace_with'):
                n.replace_with('')
            elif hasattr(n, 'decompose'):
                n.decompose()
            continue
        if '=' not in text:
            continue
        formula_like = any(s in text for s in ('¬', '≡', '∧', '∨', '^', ' v ', '\\lor', '\\land', '\\neg', '\\equiv'))
        if formula_like or ('(' in text and ')' in text and len(text) < 120):
            if hasattr(n, 'replace_with'):
                n.replace_with('')
            elif hasattr(n, 'decompose'):
                n.decompose()


def _remove_duplicate_plain_formula_in_text(soup: BeautifulSoup) -> None:
    """Удаляет в текстовых узлах повтор формулы в виде склеенных чисел (144^26 и следом 14426)."""
    for text_node in soup.find_all(string=True):
        if text_node.parent and text_node.parent.name in ('script', 'style'):
            continue
        text = (text_node.string or '')
        stripped = text.strip()
        if len(stripped) < 25 or len(stripped) > 500:
            continue
        # Ищем с конца подстроку, похожую на дубликат (только цифры, ·, +, −)
        for sep in ('  ', ' ', '−', '\n'):
            idx = stripped.rfind(sep)
            if idx < 10:
                continue
            tail = stripped[idx:].strip()
            if 15 <= len(tail) <= 220 and _MANGLED_FORMULA_PATTERN.match(tail):
                before = stripped[:idx].rstrip()
                if len(before) >= 10 and re.search(r'[·⋅\d]', before[-15:]):
                    try:
                        text_node.replace_with(before)
                    except Exception:
                        pass
                break


def deduplicate_formulas(html):
    """
    Убирает дублирование формул в HTML заданий: одинаковые подряд идущие $...$ / $$...$$,
    дублирующий текст после .katex и склеенные копии формул (144^26 → 14426).
    """
    if not html:
        return html
    try:
        html = _deduplicate_latex_blocks(html)
        soup = BeautifulSoup(html, 'html.parser')
        _remove_duplicate_formula_text_after_katex(soup)
        _remove_duplicate_plain_formula_in_text(soup)
        return str(soup)
    except Exception:
        return html


_KOMPEGE_ORIGIN = "https://kompege.ru"
# Корневые пути, которые относятся к этой платформе (остальные корневые src в заданиях — с kompege.ru).
_PLATFORM_MEDIA_PREFIXES = (
    "/static/",
    "/uploads/",
    "/attachments/",
    "/media/",
    "/storage/",
    "/internal/",
    "/theory/uploads/",
)


def _resolve_site_base(site_base: Optional[str]) -> str:
    if site_base is not None:
        return str(site_base).rstrip("/")
    try:
        return (request.url_root or "").rstrip("/")
    except RuntimeError:
        return ""


def _normalize_root_media_url(raw: str, site_base: str) -> str:
    """Абсолютный URL для src медиа: платформа vs kompege для корневых путей."""
    v = (raw or "").strip()
    if not v:
        return v
    if v.startswith("//"):
        return "https:" + v
    if not v.startswith("/") or v.startswith("//"):
        return v
    low = v.lower()
    for p in _PLATFORM_MEDIA_PREFIXES:
        if low.startswith(p.lower()):
            return (site_base + v) if site_base else v
    return _KOMPEGE_ORIGIN + v


def _maybe_proxy_kompege_media_url(raw: str) -> str:
    v = (raw or '').strip()
    if not v:
        return v
    # Inline task images should be loaded by the browser directly. Proxying them through
    # BooStudy makes page rendering depend on server -> kompege.ru connectivity; on prod
    # that path can time out while the user's browser can still open the image normally.
    return v


def _resolve_task_media_url(raw: str, source_url: Optional[str], site_base: str) -> str:
    v = (raw or "").strip()
    if not v:
        return v
    if v.startswith(("data:", "blob:", "mailto:", "tel:")):
        return v
    if v.startswith("//") or re.match(r"^[a-z][a-z0-9+.-]*://", v, re.I):
        return _normalize_root_media_url(v, site_base)
    if v.startswith("/"):
        return _normalize_root_media_url(v, site_base)
    src_base = (source_url or "").strip()
    if src_base:
        try:
            return urljoin(src_base, v)
        except Exception:
            pass
    return v


def _basename_from_url_or_path(raw: str) -> str:
    v = (raw or '').strip()
    if not v:
        return ''
    try:
        if '://' in v or v.startswith('//'):
            path = urlsplit(v if not v.startswith('//') else 'https:' + v).path
        else:
            path = v.split('?', 1)[0]
    except Exception:
        path = v.split('?', 1)[0]
    return path.replace('\\', '/').rstrip('/').split('/')[-1].strip().lower()


def _build_attachment_src_map(attached_files) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for item in normalize_task_attachments(attached_files):
        if not isinstance(item, dict):
            continue
        target = str(item.get('preview_url') or item.get('download_url') or item.get('url') or item.get('source_url') or '').strip()
        if not target:
            continue
        for key in (
            item.get('name'),
            item.get('path'),
            item.get('url'),
            item.get('source_url'),
            item.get('download_url'),
        ):
            base = _basename_from_url_or_path(str(key or ''))
            if base and base not in mapped:
                mapped[base] = target
    return mapped


def normalize_task_content_urls(html, site_base: Optional[str] = None):
    """
    Нормализует src у img/source/iframe/video в HTML задания:
    - //host/... → https://host/...
    - /static/, /uploads/, ... → корень текущего сайта (если известен)
    - прочие /... (типично /images/ с kompege) → https://kompege.ru/...
    """
    if not html or not isinstance(html, str):
        return html
    html = strip_task_author_signatures(html)
    # Полноширинный обратный слэш U+FF3C — KaTeX не распознаёт как начало \\(, \\).
    html = html.replace("\uFF3C", "\\")
    sb = _resolve_site_base(site_base)
    try:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all(["img", "source", "iframe", "video"]):
            if tag.get("src"):
                normalized_src = _normalize_root_media_url(tag["src"], sb)
                tag["src"] = _maybe_proxy_kompege_media_url(normalized_src)
        return str(soup)
    except Exception:
        return html


def normalize_task_content_assets(
    html,
    attached_files=None,
    source_url: Optional[str] = None,
    site_base: Optional[str] = None,
):
    """
    Normalize media inside a task condition using task attachments too.
    Fixes legacy HTML like <img src="step-02.png"> when step-02.png lives in attached_files.
    """
    if not html or not isinstance(html, str):
        return html
    html = strip_task_author_signatures(html)
    attachment_map = _build_attachment_src_map(attached_files)
    sb = _resolve_site_base(site_base)
    try:
        soup = BeautifulSoup(html.replace("\uFF3C", "\\"), "html.parser")
        for tag in soup.find_all(["img", "source", "iframe", "video"]):
            src = str(tag.get("src") or "").strip()
            if not src:
                continue
            base = _basename_from_url_or_path(src)
            if base and base in attachment_map:
                tag["src"] = attachment_map[base]
            else:
                tag["src"] = _resolve_task_media_url(src, source_url, sb)
            tag["src"] = _maybe_proxy_kompege_media_url(str(tag.get("src") or ""))
        return str(soup)
    except Exception:
        return normalize_task_content_urls(html, site_base=site_base)


def task_content_absolute_urls(html):
    """
    Обратная совместимость: раньше все src="/ подставлялись под сайт и ломали /images/ с kompege.
    Теперь делегирует normalize_task_content_urls.
    """
    return normalize_task_content_urls(html)


def mask_contact_if_tutor(value):
    """
    Маскирует контактную информацию, если текущий пользователь - тьютор.
    Используется в шаблонах для защиты приватности учеников.
    
    Args:
        value: Контактная информация (телефон, email)
        
    Returns:
        Замаскированная или оригинальная информация в зависимости от роли
    """
    if not value:
        return value
    
    if current_user.is_authenticated and current_user.is_tutor():
        return mask_contact_info(value)
    
    return value


def strip_attachment_links(html):
    """
    Убирает из HTML контента задания ссылки на вложения (файлы),
    чтобы не дублировать их с отдельным блоком attached_files.
    Удаляет <a> ведущие на kompege.ru/…/files/, /uploads/, .txt, .py, .csv и т.п.
    """
    if not html or not isinstance(html, str):
        return html
    try:
        soup = BeautifulSoup(html, 'html.parser')
        file_ext_re = re.compile(r'\.(txt|py|csv|xlsx?|docx?|pdf|zip|rar|7z|dat|json|xml)(\?|$)', re.I)
        file_path_re = re.compile(r'(/files/|/uploads/|/media/|/attached/)', re.I)
        changed = False
        for a_tag in soup.find_all('a', href=True):
            href = a_tag['href']
            if file_ext_re.search(href) or file_path_re.search(href):
                parent = a_tag.parent
                # Если ссылка оборачивает изображение (частый кейс таблиц-картинок),
                # не удаляем саму картинку — только "снимаем" ссылку.
                if a_tag.find('img'):
                    a_tag.unwrap()
                else:
                    a_tag.decompose()
                if parent and parent.name in ('p', 'div', 'span', 'li') and not parent.get_text(strip=True):
                    parent.decompose()
                changed = True
        return str(soup) if changed else html
    except Exception:
        return html


def prepare_guest_task_content(html, task_number=None, source_url=None):
    """Готовит снимок условия для ученика без ответов, видео-разборов и ссылок на банк."""
    if not html or not isinstance(html, str):
        return html or ''
    try:
        soup = BeautifulSoup(html, 'html.parser')
        for node in soup.select('.answerWrap, iframe, .link'):
            node.decompose()
        for anchor in soup.find_all('a', href=True):
            label = anchor.get_text(' ', strip=True).lower()
            href = str(anchor.get('href') or '').strip()
            if 'источник условия' in label or (source_url and href == str(source_url).strip()):
                anchor.decompose()
        cleaned = str(soup)
        try:
            number = int(task_number)
        except (TypeError, ValueError):
            number = None
        if number in {19, 20, 21}:
            markers = {}
            for item in (19, 20, 21):
                match = re.search(rf'(?is)<b>\s*Задание\s+{item}\.?\s*</b>', cleaned)
                if match:
                    markers[item] = match
            if number == 19:
                end = markers.get(20)
                cleaned = cleaned[:end.start()] if end else cleaned
            elif number == 20 and 20 in markers:
                end = markers.get(21)
                cleaned = cleaned[markers[20].start():end.start() if end else None]
            elif number == 21 and 21 in markers:
                cleaned = cleaned[markers[21].start():]
        # Удаляем упоминание номера темы (например: "(Тема 106: ...)" -> "(...)")
        cleaned = re.sub(r'\(Тема\s+\d+:\s*([^\)]+)\)', r'(\1)', cleaned)
        cleaned = re.sub(r'Тема\s+\d+:\s*', '', cleaned)
        return strip_attachment_links(cleaned)
    except Exception:
        return strip_attachment_links(html)


_BLEACH_ALLOWED_TAGS = [
    'p', 'br', 'b', 'i', 'u', 'em', 'strong', 'sub', 'sup', 'small',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'ul', 'ol', 'li', 'dl', 'dt', 'dd',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td', 'caption', 'colgroup', 'col',
    'a', 'img', 'figure', 'figcaption',
    'pre', 'code', 'blockquote', 'hr',
    'span', 'div', 'section', 'article',
    'math', 'semantics', 'mrow', 'mi', 'mn', 'mo', 'msup', 'msub',
    'mfrac', 'mroot', 'msqrt', 'munder', 'mover', 'mtable', 'mtr', 'mtd',
    'annotation',
    'svg', 'path', 'line', 'circle', 'rect', 'polygon', 'polyline', 'text', 'tspan', 'g', 'use', 'defs', 'symbol', 'marker',
]

_BLEACH_ALLOWED_ATTRS = {
    '*': ['class', 'id', 'style', 'data-*', 'role', 'aria-label', 'aria-hidden', 'title', 'dir', 'lang'],
    'a': ['href', 'target', 'rel', 'download'],
    'img': ['src', 'alt', 'width', 'height', 'loading', 'class'],
    'table': ['border', 'cellpadding', 'cellspacing', 'align', 'valign'],
    'tr': ['align', 'valign'],
    'td': ['colspan', 'rowspan', 'align', 'valign'],
    'th': ['colspan', 'rowspan', 'scope', 'align', 'valign'],
    'col': ['span'],
    'colgroup': ['span'],
    'svg': ['viewBox', 'width', 'height', 'fill', 'stroke', 'xmlns', 'style', 'class'],
    'path': ['d', 'fill', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-linecap', 'stroke-linejoin', 'opacity', 'fill-opacity'],
    'line': ['x1', 'y1', 'x2', 'y2', 'stroke', 'stroke-width', 'stroke-dasharray', 'opacity'],
    'circle': ['cx', 'cy', 'r', 'fill', 'stroke', 'stroke-width', 'opacity'],
    'rect': ['x', 'y', 'width', 'height', 'rx', 'ry', 'fill', 'stroke', 'stroke-width', 'opacity'],
    'polygon': ['points', 'fill', 'stroke', 'stroke-width', 'opacity'],
    'polyline': ['points', 'fill', 'stroke', 'stroke-width', 'opacity'],
    'text': ['x', 'y', 'dx', 'dy', 'font-size', 'font-weight', 'font-family', 'fill', 'text-anchor', 'dominant-baseline', 'opacity'],
    'tspan': ['x', 'y', 'dx', 'dy', 'font-size', 'font-weight', 'fill', 'text-anchor'],
    'marker': ['id', 'viewBox', 'refX', 'refY', 'markerWidth', 'markerHeight', 'orient'],
    'use': ['href', 'xlink:href'],
    'annotation': ['encoding'],
}


def sanitize_html(html):
    """
    Пропускает HTML через bleach с белым списком тегов/атрибутов,
    затем помечает результат как safe для Jinja2.
    """
    if not html:
        return ''
    html = _strip_known_authors_raw(str(html))
    try:
        import bleach
        from markupsafe import Markup
        cleaned = bleach.clean(
            str(html),
            tags=_BLEACH_ALLOWED_TAGS,
            attributes=_BLEACH_ALLOWED_ATTRS,
            protocols=['http', 'https', 'mailto', 'data'],
            strip=True,
        )
        return Markup(cleaned)
    except Exception:
        # Fallback без bleach: сохраняем HTML-структуру (p/table/img), но чистим опасные узлы/атрибуты.
        from markupsafe import Markup
        try:
            soup = BeautifulSoup(str(html), 'html.parser')
            for tag in soup.find_all(['script', 'style', 'iframe', 'object', 'embed']):
                tag.decompose()
            for tag in soup.find_all(True):
                attrs = dict(tag.attrs or {})
                for attr_name, attr_value in list(attrs.items()):
                    low_name = str(attr_name).lower()
                    if low_name.startswith('on'):
                        tag.attrs.pop(attr_name, None)
                        continue
                    if low_name in ('href', 'src', 'xlink:href'):
                        val = attr_value if isinstance(attr_value, str) else ' '.join(attr_value) if isinstance(attr_value, list) else str(attr_value)
                        if val.strip().lower().startswith('javascript:'):
                            tag.attrs.pop(attr_name, None)
            return Markup(str(soup))
        except Exception:
            # Крайний fallback: не ломаем страницу, отдаём исходник как safe-string.
            return Markup(str(html))


_PYTHON_KW_RE = re.compile(
    r'^(?:def\s|class\s|if\s|elif\s|else:|while\s|for\s|import\s|from\s|return\b|yield\b|try:|except\b|finally:|with\s|break\b|continue\b|pass\b|raise\b|assert\b)'
)
_PYTHON_ASSIGN_RE = re.compile(
    r'^[a-zA-Z_][a-zA-Z0-9_,\s]*\s*(?:=|\+=|-=|\*=|/=|//=|%=|\*\*=|&=|\|=|\^=|<<=|>>=)\s*[^=].*$'
)
_PYTHON_CALL_RE = re.compile(
    r'^(?:print|input|open|len|range|int|str|float|list|set|dict|min|max|sum)\s*\(.*\)'
)


def _is_python_code_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    clean_s = re.sub(r'^`{1,3}|`{1,3}$', '', s).strip()
    if not clean_s:
        return False
    clean_line = re.sub(r'^`{1,3}|`{1,3}$', '', line)
    if (clean_line.startswith('  ') or clean_line.startswith('\t') or clean_line.startswith('&nbsp;&nbsp;')) and not re.match(r'^\s*[-*•\d+\.]\s', clean_s):
        return True
    if _PYTHON_KW_RE.match(clean_s):
        return True
    if _PYTHON_ASSIGN_RE.match(clean_s):
        return True
    if _PYTHON_CALL_RE.match(clean_s):
        return True
    if clean_s.startswith('#'):
        return True
    return False


def _reformat_code_in_html_paragraphs(html_str: str) -> str:
    # 1. Backtick blocks spanning multiple lines or paragraphs
    pattern = re.compile(
        r'(?<!`)`{1,3}(?:(?:python|py|pas|cpp|c|java|js)\s*(?:<br\s*/?>|\n))?([\s\S]*?)`{1,3}(?!`)'
    )
    def _repl(m):
        content = m.group(1)
        if '\n' in content or '<br' in content or '</p>' in content:
            clean = re.sub(r'</p>\s*<p[^>]*>', '\n\n', content)
            clean = re.sub(r'<br\s*/?>', '\n', clean)
            clean = re.sub(r'</?(?:p|div|span)[^>]*>', '', clean)
            clean = html_lib.unescape(clean)
            esc = html_lib.escape(clean.strip(), quote=False)
            return f'</p><pre><code class="language-python">{esc}</code></pre><p>'
        return m.group(0)

    s = pattern.sub(_repl, html_str)

    # 2. Individual paragraphs with <br> code
    def _p_replacer(match):
        p_body = match.group(1)
        if '<pre' in p_body or '<table' in p_body or '<ul' in p_body or '<ol' in p_body:
            return match.group(0)
        lines = [l.strip('\r') for l in re.split(r'<br\s*/?>|\n', p_body, flags=re.IGNORECASE)]
        if len(lines) < 2:
            return match.group(0)
        code_flags = [_is_python_code_line(html_lib.unescape(l)) for l in lines]
        if sum(code_flags) < 2:
            return match.group(0)

        result = []
        curr_text = []
        curr_code = []

        def flush_text():
            if curr_text:
                t = '<br>'.join(curr_text).strip()
                if t:
                    result.append(f'<p>{t}</p>')
                curr_text.clear()

        def flush_code():
            if curr_code:
                raw_code = '\n'.join([html_lib.unescape(cl).replace('&nbsp;', ' ') for cl in curr_code])
                raw_code = re.sub(r'^`{1,3}\s*|\s*`{1,3}$', '', raw_code.strip())
                esc_code = html_lib.escape(raw_code.rstrip(), quote=False)
                result.append(f'<pre><code class="language-python">{esc_code}</code></pre>')
                curr_code.clear()

        for line, is_code in zip(lines, code_flags):
            if is_code:
                flush_text()
                curr_code.append(line)
            else:
                if curr_code:
                    flush_code()
                curr_text.append(line)
        flush_text()
        flush_code()
        return ''.join(result)

    s = re.sub(r'<p>(.*?)</p>', _p_replacer, s, flags=re.DOTALL | re.IGNORECASE)

    # 3. Merge consecutive <pre> tags (separated only by empty paragraphs or whitespace)
    merge_re = re.compile(r'</code></pre>\s*(?:<p>\s*(?:&nbsp;|\s|<br\s*/?>)*\s*</p>\s*)*<pre><code[^>]*>', re.IGNORECASE)
    s = merge_re.sub('\n\n', s)

    # 4. Clean stray backticks left around code or in empty paragraphs
    s = re.sub(r'<p>\s*`{1,3}\s*</p>', '', s)
    s = re.sub(r'<p>\s*`{1,3}\s*<br\s*/?>', '<p>', s)
    s = re.sub(r'<br\s*/?>\s*`{1,3}\s*</p>', '</p>', s)
    s = re.sub(r'<p>\s*(?:&nbsp;|\s)*</p>', '', s)
    return s


def normalize_task_plain_text_to_html(raw_text: Optional[str]) -> str:
    """
    Преобразует plain text / markdown условия в безопасный структурированный HTML
    с подсветкой блоков кода Python, сохранением отступов, инлайн-форматированием и переносами.
    """
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return '<div class="task-text"></div>'

    code_blocks = []

    def repl_fence(match):
        code = match.group(1)
        idx = len(code_blocks)
        clean = re.sub(r'^`{1,3}\s*|\s*`{1,3}$', '', code.strip())
        code_blocks.append(clean.rstrip())
        return f"\n\n__CODE_BLOCK_{idx}__\n\n"

    # 1. Backtick blocks: ```python ... ``` or multiline `...`
    text = re.sub(r'```(?:[a-zA-Z0-9_-]+)?\n?([\s\S]*?)```', repl_fence, text)
    text = re.sub(r'(?<!`)`\n?([\s\S]*?\n[\s\S]*?)`(?!`)', repl_fence, text)

    # 2. Heuristic detection of unquoted Python code blocks
    lines = text.split('\n')
    new_lines = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith('__CODE_BLOCK_'):
            new_lines.append(line)
            i += 1
            continue

        if _is_python_code_line(line):
            block = [line]
            j = i + 1
            empty_streak = []
            while j < len(lines):
                next_line = lines[j]
                if next_line.strip().startswith('__CODE_BLOCK_'):
                    break
                if not next_line.strip():
                    empty_streak.append(next_line)
                    j += 1
                    continue
                if _is_python_code_line(next_line):
                    block.extend(empty_streak)
                    empty_streak = []
                    block.append(next_line)
                    j += 1
                else:
                    break

            significant = len(block) >= 2 or (len(block) == 1 and re.match(r'^\s*(?:def|while|for|class|if)\b', re.sub(r'^`{1,3}', '', block[0]).strip()))
            if significant:
                idx = len(code_blocks)
                raw_code = '\n'.join(block)
                clean_code = re.sub(r'^`{1,3}\s*|\s*`{1,3}$', '', raw_code.strip())
                code_blocks.append(clean_code.rstrip())
                new_lines.append(f'__CODE_BLOCK_{idx}__')
                i = j - len(empty_streak)
                continue
            else:
                new_lines.append(line)
                i += 1
        else:
            new_lines.append(line)
            i += 1

    text = '\n'.join(new_lines)

    # 3. Split by paragraphs and assemble safe HTML
    raw_paragraphs = [p.strip() for p in re.split(r'\n{2,}', text) if p.strip()]
    html_pieces = []

    for para in raw_paragraphs:
        m = re.match(r'^__CODE_BLOCK_(\d+)__$', para.strip())
        if m:
            c_idx = int(m.group(1))
            code_str = code_blocks[c_idx]
            escaped_code = html_lib.escape(code_str, quote=False)
            html_pieces.append(f'<pre><code class="language-python">{escaped_code}</code></pre>')
            continue

        sub_chunks = re.split(r'(__CODE_BLOCK_\d+__)', para)
        for chunk in sub_chunks:
            cm = re.match(r'^__CODE_BLOCK_(\d+)__$', chunk.strip())
            if cm:
                c_idx = int(cm.group(1))
                code_str = code_blocks[c_idx]
                escaped_code = html_lib.escape(code_str, quote=False)
                html_pieces.append(f'<pre><code class="language-python">{escaped_code}</code></pre>')
            else:
                s = chunk.strip()
                if not s:
                    continue
                esc = html_lib.escape(s)
                # Bold: **text** (safeguarded against degree operators like 10**9)
                esc = re.sub(r'(?<!\*)\*\*(?!\s)([^\*]+?)(?<!\s)\*\*(?!\*)', r'<strong>\1</strong>', esc)
                # Italic: *text*
                esc = re.sub(r'(?<![\*\w])\*(?!\s)([^\*]+?)(?<!\s)\*(?![\*\w])', r'<em>\1</em>', esc)
                # Inline code: `text`
                esc = re.sub(r'`([^`\n]+)`', r'<code>\1</code>', esc)
                # Preserve linebreaks within text paragraph
                esc = esc.replace('\n', '<br>')
                html_pieces.append(f'<p>{esc}</p>')

    if not html_pieces:
        return '<div class="task-text"></div>'
    return '<div class="task-text">' + ''.join(html_pieces) + '</div>'



_HTML_TAG_PATTERN = re.compile(r"<[a-zA-Z!?][^>]*>")
_AUTHOR_SIGNATURE_RE = re.compile(
    r'^\s*\(\s*'
    r'(?:'
    r'[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.\s*)?[А-ЯЁ][а-яё-]+'
    r'|'
    r'[А-ЯЁ][а-яё-]+\s+[А-ЯЁ]\.?'
    r'|'
    r'[А-ЯЁ][а-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.?'
    r')'
    r'\s*\)\s*',
    re.IGNORECASE,
)
_LEADING_PARENS_RE = re.compile(r'^\s*\(([^)]{1,120})\)\s*')
_LEADING_HTML_AUTHOR_RE = re.compile(
    r'^\s*[\(\[]\s*(?:<a\b[^>]*>[^<]+</a>|[А-ЯЁ][а-яёА-ЯЁ0-9\s\.\-№«»"\',]{1,60})\s*[\)\]]\s*'
)
_FORCE_REMOVE_AUTHOR_RE = re.compile(
    r'\(\s*(?:<a\b[^>]*>\s*)?Иглин\s*К\.?(?:\s*</a>)?\s*\)\s*',
    re.IGNORECASE,
)
_FORCE_REMOVE_AUTHOR_SIMPLE_RE = re.compile(r'\(\s*Иглин\s*[КK]\.?\s*\)\s*', re.IGNORECASE)
_FORCE_REMOVE_KARPACHEV_RE = re.compile(
    r'\(\s*(?:<a\b[^>]*>\s*)?(?:И\.\s*)?Карпач[её]в(?:\s*</a>)?\s*\)\s*',
    re.IGNORECASE,
)
_FORCE_REMOVE_AUTHOR_NAMES_RE = re.compile(
    r'\(\s*(?:<a\b[^>]*>\s*)?'
    r'(?:'
    r'М\.\s*Рубцов[аы]|'
    r'С\.?\s*А\.?\s*Скопинцев[аы]|'
    r'А\.\s*Сражаев|'
    r'М\.?\s*В\.?\s*Кузнецов[аы]|'
    r'М\.\s*Ишимов|'
    r'А\.\s*Богданов|'
    r'А\.\s*Рогов|'
    r'Е\.\s*Джобс|'
    r'А\.\s*Калинин|'
    r'В\.\s*Лашин|'
    r'О\.?\s*Лысенков|'
    r'Лысенков\s*О\.?|'
    r'Л\.\s*Шастин|'
    r'М\.\s*Попков|'
    r'Д\.\s*Бахтиев|'
    r'В\.\s*Шубинкин|'
    r'Д\.\s*Статный'
    r')'
    r'(?:\s*</a>)?\s*\)\s*',
    re.IGNORECASE,
)
_VISIBLE_AUTHOR_PREFIX_RE = re.compile(
    r'^\s*\(\s*'
    r'(?:'
    r'[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?\s*)?[А-ЯЁA-Z][а-яёa-z-]{2,}'
    r'|'
    r'[А-ЯЁA-Z][а-яёa-z-]{2,}\s+[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?)?'
    r')'
    r'\s*\)\s*',
    re.IGNORECASE,
)
_LEADING_AUTHOR_TEXT_RE = re.compile(
    r'^\s*\(\s*'
    r'(?:'
    r'[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?\s*)?[А-ЯЁA-Z][а-яёa-z-]{2,}'
    r'|'
    r'[А-ЯЁA-Z][а-яёa-z-]{2,}\s+[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?)?'
    r')'
    r'\s*\)\s*',
    re.IGNORECASE,
)
_INLINE_OPEN_TAGS_RE = r'(?:<(?:strong|b|em|i|span|a)\b[^>]*>\s*)+'
_INLINE_CLOSE_TAGS_RE = r'(?:</(?:strong|b|em|i|span|a)>\s*)+'
_LEADING_AUTHOR_WRAPPED_RE = re.compile(
    r'^\s*'
    + _INLINE_OPEN_TAGS_RE
    + r'\s*[\(\[]\s*'
    + r'(?:'
    + r'[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?\s*)?[А-ЯЁA-Z][а-яёa-z-]{2,}'
    + r'|'
    + r'[А-ЯЁA-Z][а-яёa-z-]{2,}\s+[А-ЯЁA-Z]\.?\s*(?:[А-ЯЁA-Z]\.?)?'
    + r')'
    + r'\s*[\)\]]*'
    + _INLINE_CLOSE_TAGS_RE,
    re.IGNORECASE,
)
_LEADING_AUTHOR_NODE_RE = re.compile(
    r'^\s*'
    r'(?:<(?:strong|b|em|i|span)\b[^>]*>\s*)*'
    r'(?:'
    r'<a\b[^>]*>'
    r'(?:<(?:strong|b|em|i|span)\b[^>]*>\s*)*'
    r'[\(\[]?[А-ЯЁA-Z][а-яёА-ЯЁa-zA-Z0-9\s\.\-№«»"\':;/]{1,80}[\)\]]?'
    r'(?:\s*</(?:strong|b|em|i|span)>)*'
    r'\s*</a>'
    r'|'
    r'[\(\[]\s*(?:<a\b[^>]*>[^<]+</a>|[А-ЯЁ][а-яёА-ЯЁ0-9\s\.\-№«»"\',]{1,60})\s*[\)\]]'
    r')'
    r'(?:\s*</(?:strong|b|em|i|span)>)*'
    r'(?:[\s\xa0]|&nbsp;)*'
)


def _strip_leading_author_from_fragment(fragment_html: str) -> str:
    """Remove a leading author signature even when it is wrapped in inline tags."""
    if not fragment_html:
        return fragment_html
    out = str(fragment_html)
    for _ in range(4):
        prev = out
        out = _LEADING_AUTHOR_NODE_RE.sub('', out, count=1)
        out = _LEADING_AUTHOR_WRAPPED_RE.sub('', out, count=1)
        out = _FORCE_REMOVE_AUTHOR_RE.sub('', out, count=1)
        out = _FORCE_REMOVE_AUTHOR_SIMPLE_RE.sub('', out, count=1)
        out = _FORCE_REMOVE_KARPACHEV_RE.sub('', out, count=1)
        out = _FORCE_REMOVE_AUTHOR_NAMES_RE.sub('', out, count=1)
        out = _LEADING_AUTHOR_TEXT_RE.sub('', out, count=1)
        if out == prev:
            break
    return out


def _strip_leading_empty_inline_tags(fragment_html: str) -> str:
    if not fragment_html:
        return fragment_html
    out = str(fragment_html)
    for _ in range(5):
        prev = out
        out = re.sub(
            r'^\s*<(strong|b|em|i|span|a)\b[^>]*>(?:[\s\xa0]|&nbsp;|<(strong|b|em|i|span|a)\b[^>]*>\s*</\2>)*</\1>(?:[\s\xa0]|&nbsp;)*',
            '',
            out,
            count=1,
            flags=re.IGNORECASE,
        )
        out = re.sub(
            r'^\s*<(strong|b|em|i|span|a)\b[^>]*>\s*</\1>\s*',
            '',
            out,
            count=1,
            flags=re.IGNORECASE,
        )
        if out == prev:
            break
    out = re.sub(r'^(?:[\s\xa0]|&nbsp;)+', '', out)
    return out


def _strip_visible_author_prefix_from_block(block: Tag) -> bool:
    visible = block.get_text("", strip=False).replace("\xa0", " ")
    match = _VISIBLE_AUTHOR_PREFIX_RE.match(visible)
    if not match:
        return False
    chars_left = match.end()
    changed = False
    for text_node in list(block.find_all(string=True)):
        raw = str(text_node)
        raw_visible = raw.replace("\xa0", " ")
        if chars_left <= 0:
            break
        if len(raw_visible) <= chars_left:
            chars_left -= len(raw_visible)
            text_node.extract()
            changed = True
            continue
        text_node.replace_with(raw[chars_left:])
        chars_left = 0
        changed = True
        break
    if changed:
        for inline in list(block.find_all(["strong", "b", "em", "i", "span", "a"])):
            if not inline.get_text(strip=True) and not inline.find(["img", "source", "iframe", "video"]):
                inline.decompose()
    return changed


def _looks_like_author_signature(text_inside_parens: str) -> bool:
    """
    Эвристика для legacy-подписей составителей:
    "И. Карпачев", "С.А. Скопинцева", "Иглин К." и т.п.
    """
    if not text_inside_parens:
        return False
    raw = str(text_inside_parens)
    # В source часто внутри скобок есть <a ...>И.О.Фамилия</a>.
    raw = re.sub(r"<[^>]+>", "", raw)
    normalized = ' '.join(raw.replace('\xa0', ' ').split())
    if not normalized:
        return False
    if not re.search(r'[А-ЯЁа-яё]', normalized):
        return False
    # Для подписи обычно характерны инициалы/точки и короткая длина.
    if ('.' in normalized and len(normalized) <= 48):
        return True
    # Фолбэк для "Фамилия И" / "Фамилия И И"
    if re.fullmatch(r'[А-ЯЁ][а-яё-]+\s+[А-ЯЁ](?:\s+[А-ЯЁ])?', normalized):
        return True
    return False


def _strip_leading_author_parenthesized(text: str) -> str:
    if not text:
        return text
    m = _LEADING_PARENS_RE.match(text)
    if not m:
        return text
    inside = m.group(1)
    if _looks_like_author_signature(inside):
        return text[m.end():]
    return text


def _split_row_cells(line: str) -> list[str]:
    line = (line or "").strip()
    if not line:
        return []
    if "\t" in line:
        cells = [c.strip() for c in line.split("\t")]
    elif "|" in line:
        cells = [c.strip() for c in line.split("|")]
    elif ";" in line:
        cells = [c.strip() for c in line.split(";")]
    else:
        cells = [c.strip() for c in re.split(r"\s{2,}", line)]
    return [c for c in cells if c]


def _looks_like_table_lines(lines: list[str]) -> tuple[bool, list[list[str]]]:
    rows: list[list[str]] = []
    for line in lines:
        cells = _split_row_cells(line)
        if len(cells) < 2:
            continue
        rows.append(cells)
    if len(rows) < 3:
        return False, []
    col_count = len(rows[0])
    if col_count < 2 or col_count > 12:
        return False, []
    if any(len(r) != col_count for r in rows):
        return False, []
    short_cell_ratio = 0.0
    total_cells = sum(len(r) for r in rows)
    if total_cells > 0:
        short_cells = sum(1 for r in rows for c in r if len(c) <= 20)
        short_cell_ratio = short_cells / total_cells
    if short_cell_ratio < 0.85:
        return False, []
    return True, rows


def convert_text_tables_to_html(html_content: Optional[str], task_number: Optional[int] = None) -> str:
    """
    Преобразует псевдотаблицы (строки с разделителями) в HTML-таблицы.
    Полезно для legacy-задач, где таблица хранится текстом.
    """
    if not html_content:
        return html_content or ""
    try:
        num = int(task_number) if task_number is not None else None
    except Exception:
        num = None
    if num not in {12, 18, 22}:
        return str(html_content)
    try:
        soup = BeautifulSoup(str(html_content), "html.parser")
        for block in soup.find_all(["p", "div"]):
            if not isinstance(block, Tag):
                continue
            if block.find(["table", "ul", "ol", "img", "iframe", "video", "pre", "code"]):
                continue
            text = block.get_text("\n", strip=True)
            if not text or "\n" not in text:
                continue
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            looks_like_table, rows = _looks_like_table_lines(lines)
            if not looks_like_table:
                continue
            table = soup.new_tag("table")
            tbody = soup.new_tag("tbody")
            table.append(tbody)
            for row in rows:
                tr = soup.new_tag("tr")
                for cell in row:
                    td = soup.new_tag("td")
                    td.string = cell
                    tr.append(td)
                tbody.append(tr)
            block.replace_with(table)
        return str(soup)
    except Exception:
        return str(html_content)


def _strip_author_signatures_from_html(decoded_html: str) -> str:
    """
    Удаляет подписи составителей в начале условий:
    (И. Карпачев), (С.А. Скопинцева), (Иглин К.), [Д. Бахтиев] и подобные.
    """
    if not decoded_html:
        return decoded_html

    # Сначала проверяем удаление с самого начала фрагмента (включая <p>...</p>)
    p_match = re.match(r'^\s*(<p\b[^>]*>)', decoded_html, re.IGNORECASE)
    if p_match:
        prefix = p_match.group(1)
        body = decoded_html[len(prefix):]
        stripped_body = _strip_leading_author_from_fragment(body)
        stripped_body = _strip_leading_empty_inline_tags(stripped_body)
        if stripped_body != body:
            decoded_html = prefix + stripped_body

    text_first = _strip_leading_author_from_fragment(decoded_html)
    text_first = _strip_leading_empty_inline_tags(text_first)
    text_first = _FORCE_REMOVE_AUTHOR_RE.sub('', text_first)
    text_first = _FORCE_REMOVE_AUTHOR_SIMPLE_RE.sub('', text_first)
    text_first = _FORCE_REMOVE_KARPACHEV_RE.sub('', text_first)
    text_first = _FORCE_REMOVE_AUTHOR_NAMES_RE.sub('', text_first)
    text_first = _strip_leading_author_parenthesized(text_first)
    text_first = _AUTHOR_SIGNATURE_RE.sub('', text_first, count=1)
    try:
        soup = BeautifulSoup(text_first, 'html.parser')
        checked_blocks = 0
        for block in soup.find_all(['p', 'div', 'span']):
            if checked_blocks >= 6:
                break
            checked_blocks += 1
            inner = block.decode_contents() or ''
            if not inner.strip():
                continue
            stripped_inner = _strip_leading_author_from_fragment(inner)
            stripped_inner = _FORCE_REMOVE_AUTHOR_RE.sub('', stripped_inner)
            stripped_inner = _FORCE_REMOVE_AUTHOR_SIMPLE_RE.sub('', stripped_inner)
            stripped_inner = _FORCE_REMOVE_KARPACHEV_RE.sub('', stripped_inner)
            stripped_inner = _FORCE_REMOVE_AUTHOR_NAMES_RE.sub('', stripped_inner)
            stripped_inner = _LEADING_HTML_AUTHOR_RE.sub('', stripped_inner, count=1)
            stripped_inner = _strip_leading_author_parenthesized(stripped_inner)
            stripped_inner = _AUTHOR_SIGNATURE_RE.sub('', stripped_inner, count=1)
            stripped_inner = re.sub(
                r'^\s*[\(\[]\s*[А-ЯЁA-Z]\.\s*[А-ЯЁA-Z]\.\s*[А-ЯЁA-Z][а-яёa-z-]+\s*[\)\]]\s*',
                '',
                stripped_inner,
                count=1,
            )
            stripped_inner = re.sub(
                r'^\s*[\(\[]\s*[А-ЯЁA-Z][а-яёa-z-]+\s*[А-ЯЁA-Z]\.\s*[\)\]]\s*',
                '',
                stripped_inner,
                count=1,
            )
            stripped_inner = re.sub(
                r'^\s*[\(\[]\s*[А-ЯЁA-Z][а-яёa-z-]+\s*[\)\]]\s*',
                '',
                stripped_inner,
                count=1,
            )
            stripped_inner = _strip_leading_empty_inline_tags(stripped_inner)
            if stripped_inner != inner:
                block.clear()
                frag = BeautifulSoup(stripped_inner, 'html.parser')
                for child in list(frag.contents):
                    block.append(child)
                continue
            _strip_visible_author_prefix_from_block(block)
        return str(soup)
    except Exception:
        return text_first


def strip_task_author_signatures(html_content: Optional[str]) -> str:
    """Public Jinja/API helper: remove leading author/surname signatures from task text."""
    if not html_content:
        return html_content or ''
    return _strip_author_signatures_from_html(str(html_content))


def normalize_task_logic_operators(text: str) -> str:
    """
    Нормализует логические операторы:
    \\/ -> ∨ (дизъюнкция, U+2228)
    /\\ -> ∧ (конъюнкция, U+2227)
    изолированные -> -> → (импликация, U+2192)
    Не затрагивает теги, ссылки и блоки кода.
    """
    if not text:
        return text or ''
    out = text

    # Замена \\/ на ∨ (если это не часть HTML-тега или URL)
    if r'\/' in out:
        out = re.sub(r'(?<![<a-zA-Z0-9_\-.:/])\\/(?![a-zA-Z0-9_\-.:/])', '∨', out)
        out = out.replace(r' \/ ', ' ∨ ')
        out = out.replace(r')\/', ') ∨ ')
        out = out.replace(r'\/¬', ' ∨ ¬')
        out = out.replace(r'\/ ¬', ' ∨ ¬')
        out = out.replace(r'\/~', ' ∨ ~')
        out = out.replace(r'\/ (', ' ∨ (')
        out = out.replace(r'\/(', ' ∨ (')

    # Замена /\\ на ∧
    if '/\\' in out:
        out = re.sub(r'(?<![<a-zA-Z0-9_\-.:/])\/\\(?![a-zA-Z0-9_\-.:/])', '∧', out)
        out = out.replace(' /\\ ', ' ∧ ')
        out = out.replace(')/\\', ') ∧ ')
        out = out.replace('/\\¬', ' ∧ ¬')
        out = out.replace('/\\ ¬', ' ∧ ¬')
        out = out.replace('/\\ (', ' ∧ (')
        out = out.replace('/\\(', ' ∧ (')

    # Замена изолированных -> и -&gt; на → (импликация)
    if ' -> ' in out:
        out = out.replace(' -> ', ' → ')
    if ' -&gt; ' in out:
        out = out.replace(' -&gt; ', ' → ')
    out = re.sub(r'(?<=[a-zA-Z0-9_\)])\s*(?:->|-&gt;)\s*(?=[a-zA-Z0-9_\(¬~])', ' → ', out)

    return out


def clean_task_condition(html_content: Optional[str]) -> str:
    """
    Публичный Jinja/API helper: удаляет авторские подписи и нормализует логические операторы.
    """
    if not html_content:
        return html_content or ''
    cleaned = _strip_author_signatures_from_html(str(html_content))
    return normalize_task_logic_operators(cleaned)


def _strip_known_authors_raw(html_text: str) -> str:
    if not html_text:
        return html_text
    out = str(html_text)
    out = _FORCE_REMOVE_AUTHOR_RE.sub('', out)
    out = _FORCE_REMOVE_AUTHOR_SIMPLE_RE.sub('', out)
    out = _FORCE_REMOVE_KARPACHEV_RE.sub('', out)
    out = _FORCE_REMOVE_AUTHOR_NAMES_RE.sub('', out)
    return out


_JUNK_GDRIVE_IDS = (
    '1fD8sXz2xAfoSSeHpSqtqW9fcRnp15nad',
    '1sqh-0u9UwV3OY70boSQQF9knY9QjQHRY',
    '1cH0vLexVRbivNXE9qunhmUywkhQ5Brls',
    '12lRyiIXhBWchhZCg0dDcUaKn9qEh1Y1L',
    '1N2lMkBholiacPCsmbEvVOFlBqzjOtRrz',
    '1-ltdNl9ilgh25ew3BF0X0NHczyHSuHO2',
    '1C_UgH2l01acG-kgvGCdbNoolHjG6EwXH',
    '16h8CLQqaAuHqLpXSYd7YsrzVktg5Lz8B',
)
_WORD_DROP_STYLE_PREFIXES = (
    'mso-',
    'font-family',
    'line-height',
    'margin-left',
    'margin-right',
    'margin-top',
    'margin-bottom',
    'text-indent',
    'tab-stops',
    'width',
    'min-width',
    'max-width',
    'height',
)
_LOCAL_ATTACHMENT_PREFIXES = ('/storage/', '/static/', '/media/', '/uploads/')


def _sanitize_task_html_runtime(html_str: str) -> str:
    """Защитная очистка GDrive-заглушек, MS Word атрибутов и обёртка таблиц в task-table-scroll."""
    if not html_str:
        return html_str
    needs_work = (
        any(gid in html_str for gid in _JUNK_GDRIVE_IDS)
        or bool(re.search(r'(Mso[A-Za-z]|mso-|Times New Roman|line-height|margin-left|<table\b)', html_str, re.I))
    )
    if not needs_work:
        return html_str
    try:
        from bs4 import BeautifulSoup, Tag
    except Exception:
        return html_str

    soup = BeautifulSoup(html_str, 'html.parser')

    def _is_empty(t: Tag) -> bool:
        if t.find(['img', 'math', 'svg', 'table', 'iframe', 'video', 'audio', 'input']):
            return False
        return not t.get_text(' ', strip=True).replace('\xa0', '').strip()

    for img in list(soup.find_all('img')):
        src = str(img.get('src') or '')
        if not any(gid in src for gid in _JUNK_GDRIVE_IDS):
            continue
        parent = img.parent
        img.decompose()
        if isinstance(parent, Tag) and parent.name == 'a' and _is_empty(parent):
            gp = parent.parent
            parent.decompose()
            parent = gp
        while isinstance(parent, Tag) and parent.name in ('span', 'p', 'strong', 'em', 'td', 'th', 'tr', 'tbody', 'table'):
            if not _is_empty(parent):
                break
            gp = parent.parent
            parent.decompose()
            parent = gp

    for tag in soup.find_all(True):
        classes = tag.get('class')
        if classes:
            kept_cls = [c for c in classes if not re.match(r'^mso', str(c), re.I)]
            if len(kept_cls) != len(classes):
                if kept_cls:
                    tag['class'] = kept_cls
                else:
                    del tag['class']
        if tag.name in {'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'col', 'colgroup'}:
            for attr in ('width', 'height'):
                if attr in tag.attrs:
                    del tag.attrs[attr]
        if 'style' in tag.attrs:
            kept_styles = []
            for part in str(tag.get('style') or '').split(';'):
                part = part.strip()
                if not part or ':' not in part:
                    continue
                prop, val = part.split(':', 1)
                if not any(prop.strip().lower().startswith(p) for p in _WORD_DROP_STYLE_PREFIXES):
                    kept_styles.append(f'{prop.strip()}: {val.strip()}')
            if kept_styles:
                tag['style'] = '; '.join(kept_styles)
            else:
                del tag['style']

    for table in list(soup.find_all('table')):
        parent = table.parent
        if isinstance(parent, Tag) and 'task-table-scroll' in (parent.get('class') or []):
            continue
        wrapper = soup.new_tag('div', attrs={'class': 'task-table-scroll'})
        table.wrap(wrapper)

    return str(soup)


def prepare_task_content_html(raw_content: Optional[str]) -> str:
    """
    Подготавливает контент задания к рендеру:
    plain-text -> HTML с переносами, HTML -> без изменений.
    """
    text = (raw_content or '').strip()
    if not text:
        return '<div class="task-text"></div>'
    # Часть контента в legacy-хранилище бывает:
    # - HTML-escaped: &lt;table&gt;
    # - JSON-escaped: \"...\", \u003c...\u003e, \\n
    # - завёрнута в JSON-строку целиком.
    decoded = text
    # Попытка распаковать JSON-строку вида "\"<p>..</p>\""
    if len(decoded) >= 2 and decoded[0] == '"' and decoded[-1] == '"':
        try:
            loaded = json.loads(decoded)
            if isinstance(loaded, str) and loaded.strip():
                decoded = loaded.strip()
        except Exception:
            pass
    decoded = (
        decoded
        .replace("\\u003c", "<")
        .replace("\\u003e", ">")
        .replace("\\u0026", "&")
        # NOTE: .replace("\\/", "/") intentionally removed to preserve boolean disjunction \/
    )
    # Заменяем экранированные закрывающие теги и протоколы, если они были экранированы
    decoded = re.sub(r'<\s*\\/', '</', decoded)
    decoded = re.sub(r'(https?:)\\/\\/', r'\1//', decoded)
    # Важно: не ломаем LaTeX-команды вида \neg, \neq, \nu и т.п.
    # Декодируем escaped-newline только в позициях, похожих на реальные переносы.
    decoded = re.sub(r"\\r\\n(?=(?:\s*<)|\s|$)", "\n", decoded)
    decoded = re.sub(r"\\n(?=(?:\s*<)|\s|$)", "\n", decoded)
    # Исторически часть заданий хранится как HTML, но экранированный (&lt;table&gt;...).
    decoded = html_lib.unescape(decoded)
    decoded = _strip_author_signatures_from_html(decoded)
    decoded = normalize_task_logic_operators(decoded)
    if _HTML_TAG_PATTERN.search(decoded):
        if '<p' in decoded and ('<br' in decoded or '\n' in decoded):
            decoded = _reformat_code_in_html_paragraphs(decoded)
        return _sanitize_task_html_runtime(decoded)
    return _sanitize_task_html_runtime(normalize_task_plain_text_to_html(decoded))


def _normalize_attachment_entry(item) -> Optional[dict]:
    if not item:
        return None
    if isinstance(item, str):
        item = {"url": item}
    if not isinstance(item, dict):
        return None

    path = str(item.get("path") or "").strip()
    raw_url = str(item.get("url") or item.get("href") or "").strip()
    name = str(item.get("name") or item.get("filename") or "").strip()

    if path:
        path = path.replace("\\", "/")
        fallback_name = path.split("/")[-1].split("?")[0]
        if not name:
            name = fallback_name or "file"
        download_url = path + (f"?download_name={name}" if name else "")
        preview_sep = "&" if "?" in path else "?"
        preview_url = path + f"{preview_sep}inline=1"
        return {
            "name": name,
            "path": path,
            "url": raw_url or path,
            "download_url": download_url,
            "preview_url": preview_url,
            "source_url": raw_url or path,
            "is_local": True,
        }

    if not raw_url:
        return None
    is_local_url = False
    if raw_url.startswith("//"):
        raw_url = "https:" + raw_url
    elif raw_url.startswith(_LOCAL_ATTACHMENT_PREFIXES):
        is_local_url = True
    elif raw_url.startswith("/"):
        raw_url = "https://kompege.ru" + raw_url

    fallback_name = raw_url.split("/")[-1].split("?")[0]
    if not name:
        name = fallback_name or "file"

    download_url = raw_url
    if not is_local_url and (raw_url.startswith("https://kompege.ru/") or raw_url.startswith("http://kompege.ru/")):
        try:
            download_url = url_for("assignments.attached_proxy") + "?url=" + quote(raw_url, safe="")
        except Exception:
            download_url = raw_url

    return {
        "name": name,
        "url": raw_url,
        "download_url": str(download_url),
        "preview_url": str(download_url),
        "source_url": raw_url,
        "is_local": is_local_url,
    }


def normalize_task_attachments(value) -> list[dict]:
    """
    Унифицированный список вложений для рендера в шаблонах.
    """
    if not value:
        return []
    data = value
    if isinstance(value, str):
        try:
            data = json.loads(value)
        except Exception:
            return []
    if not isinstance(data, list):
        return []

    normalized = []
    for item in data:
        entry = _normalize_attachment_entry(item)
        if entry:
            normalized.append(entry)
    return normalized


def init_jinja_filters(app):
    """Инициализация Jinja2 фильтров"""
    app.jinja_env.filters['mask_contact'] = mask_contact_if_tutor
    app.jinja_env.filters['deduplicate_formulas'] = deduplicate_formulas
    app.jinja_env.filters['task_content_absolute_urls'] = task_content_absolute_urls
    app.jinja_env.filters['normalize_task_content_urls'] = normalize_task_content_urls
    app.jinja_env.filters['normalize_task_content_assets'] = normalize_task_content_assets
    app.jinja_env.filters['strip_attachment_links'] = strip_attachment_links
    app.jinja_env.filters['prepare_guest_task_content'] = prepare_guest_task_content
    app.jinja_env.filters['sanitize_html'] = sanitize_html
    app.jinja_env.filters['prepare_task_content_html'] = prepare_task_content_html
    app.jinja_env.filters['strip_task_author_signatures'] = strip_task_author_signatures
    app.jinja_env.filters['clean_task_condition'] = clean_task_condition
    app.jinja_env.filters['normalize_task_logic_operators'] = normalize_task_logic_operators
    app.jinja_env.filters['convert_text_tables_to_html'] = convert_text_tables_to_html
    app.jinja_env.filters['normalize_task_plain_text_to_html'] = normalize_task_plain_text_to_html
    app.jinja_env.filters['normalize_task_attachments'] = normalize_task_attachments
    from app.utils.streak_service import pluralize_days
    app.jinja_env.filters['pluralize_days'] = pluralize_days
    
    from app.utils.xp_service import get_rank_title, get_xp_for_level
    app.jinja_env.filters['get_rank_title'] = get_rank_title
    app.jinja_env.globals['get_xp_for_level'] = get_xp_for_level
    
    from app.utils.achievement_service import ACHIEVEMENTS_REGISTRY, get_student_unlocked_achievement_keys
    app.jinja_env.globals['ACHIEVEMENTS_REGISTRY'] = ACHIEVEMENTS_REGISTRY
    app.jinja_env.globals['get_student_unlocked_achievement_keys'] = get_student_unlocked_achievement_keys

    app.jinja_env.globals["ui_icon"] = ui_icon
    app.jinja_env.globals["ui_icon_global"] = ui_icon
