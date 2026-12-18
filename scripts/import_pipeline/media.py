"""Localize external/base64 images into static/task_media/ with zero external leftovers."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parents[2]
MEDIA_DIR = REPO_ROOT / 'static' / 'task_media'

_EXT_MAP = {
    'image/png': 'png',
    'image/jpeg': 'jpg',
    'image/jpg': 'jpg',
    'image/gif': 'gif',
    'image/webp': 'webp',
    'image/svg+xml': 'svg',
    'image/bmp': 'bmp',
}
_BASE64_RE = re.compile(r'^data:(image/[a-zA-Z0-9+.-]+);base64,(.+)$', re.S)


def _guess_ext(url: str, content_type: str | None) -> str:
    if content_type:
        ct = content_type.split(';', 1)[0].strip().lower()
        if ct in _EXT_MAP:
            return _EXT_MAP[ct]
    path = urllib.parse.urlparse(url).path.lower()
    for ext in ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.bmp'):
        if path.endswith(ext):
            return 'jpg' if ext == '.jpeg' else ext.lstrip('.')
    return 'png'


def download_image(url: str, *, source_prefix: str = 'imp', timeout: int = 20, referer: str | None = None) -> str | None:
    """Download image bytes and save deterministically into static/task_media/."""
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    headers = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'}
    if referer:
        headers['Referer'] = referer

    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                ct = resp.headers.get('Content-Type')
            if not data or len(data) < 20:
                return None
            # Reject HTML error pages mistakenly served as 200
            head = data[:64].lstrip().lower()
            if head.startswith(b'<!doctype html') or head.startswith(b'<html'):
                return None
            ext = _guess_ext(url, ct)
            digest = hashlib.sha256(data).hexdigest()[:16]
            filename = f'{source_prefix}_{digest}.{ext}'
            dest = MEDIA_DIR / filename
            if not dest.exists() or dest.stat().st_size == 0:
                dest.write_bytes(data)
            return f'/static/task_media/{filename}'
        except Exception:
            if attempt == 0:
                time.sleep(0.5)
    return None


def localize_html_images(
    html_str: str,
    *,
    base_url: str = '',
    source_prefix: str = 'imp',
    download: bool = True,
    url_cache: dict[str, str | None] | None = None,
) -> tuple[str, int, int]:
    """
    Replace all external and inline base64 <img src> with /static/task_media/<prefix>_<hash>.<ext>.
    Returns (updated_html, saved_count, failed_count).
    """
    if not html_str or '<img' not in html_str.lower():
        return html_str, 0, 0

    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    soup = BeautifulSoup(html_str, 'html.parser')
    saved = 0
    failed = 0
    cache = url_cache if url_cache is not None else {}

    for img in list(soup.find_all('img')):
        src = str(img.get('src') or '').strip()
        if not src:
            img.decompose()
            continue
        if src.startswith('/static/task_media/') or src.startswith('/storage/google-drive/'):
            continue

        # Inline base64
        b64m = _BASE64_RE.match(src)
        if b64m:
            mime = b64m.group(1).lower()
            raw = re.sub(r'\s+', '', b64m.group(2))
            try:
                data = base64.b64decode(raw, validate=False)
                if not data:
                    failed += 1
                    continue
                ext = _EXT_MAP.get(mime, 'png')
                digest = hashlib.sha256(data).hexdigest()[:16]
                filename = f'{source_prefix}_{digest}.{ext}'
                dest = MEDIA_DIR / filename
                if download and (not dest.exists() or dest.stat().st_size == 0):
                    dest.write_bytes(data)
                img['src'] = f'/static/task_media/{filename}'
                saved += 1
            except Exception:
                failed += 1
            continue

        # Resolve relative URL against base_url
        abs_url = urllib.parse.urljoin(base_url, src) if base_url else src
        if not abs_url.startswith(('http://', 'https://')):
            continue

        if not download:
            img['src'] = f'/static/task_media/{source_prefix}_dryrun.png'
            saved += 1
            continue

        if abs_url in cache:
            local_url = cache[abs_url]
        else:
            local_url = download_image(abs_url, source_prefix=source_prefix, referer=base_url or None)
            cache[abs_url] = local_url

        if local_url:
            img['src'] = local_url
            saved += 1
        else:
            failed += 1

    return str(soup), saved, failed
