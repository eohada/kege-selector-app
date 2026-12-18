#!/usr/bin/env python3
"""
Step 2: Localize external kpolyakov.spb.ru GIFs and extract inline data:image/*;base64
images from Tasks.content_html into static/task_media/.

- External GIFs -> static/task_media/kpolyakov_<basename> -> /static/task_media/kpolyakov_<basename>
- Inline base64 -> static/task_media/b64_<sha256[:16]>.<ext> -> /static/task_media/b64_<sha256[:16]>.<ext>

Zero DELETE statements. Updates run in a single PostgreSQL transaction.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MEDIA_DIR = REPO_ROOT / 'static' / 'task_media'

_KPOLYAKOV_RE = re.compile(r'https?://kpolyakov\.spb\.ru/[^\s"\'<>]+', re.I)
_BASE64_RE = re.compile(r'data:image/([a-zA-Z0-9+.-]+);base64,([A-Za-z0-9+/=\s]+)')

_EXT_MAP = {
    'png': 'png',
    'jpeg': 'jpg',
    'jpg': 'jpg',
    'gif': 'gif',
    'webp': 'webp',
    'svg+xml': 'svg',
    'bmp': 'bmp',
}


def sql_escape_dollar(text: str, tag: str = 'media') -> str:
    i = 0
    delim = f'${tag}$'
    while delim in text:
        i += 1
        delim = f'${tag}{i}$'
    return f'{delim}{text}{delim}'


def fetch_candidates() -> list[dict]:
    sql = r"""
    SELECT json_build_object('task_id', task_id, 'content_html', content_html)::text
    FROM "Tasks"
    WHERE content_html ILIKE '%kpolyakov.spb.ru%'
       OR content_html ~ 'data:image/[a-zA-Z0-9+.-]+;base64,'
    ORDER BY task_id;
    """
    proc = subprocess.run(
        [
            'ssh', 'boostudy-admin',
            'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At\'',
        ],
        input=sql,
        text=True,
        capture_output=True,
        check=True,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def download_kpolyakov(url: str, dest: Path) -> bool:
    if dest.exists() and dest.stat().st_size > 0:
        return True
    req = urllib.request.Request(
        url,
        headers={'User-Agent': 'Mozilla/5.0 (compatible; BooStudyMediaLocalizer/1.0)'},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        if not data:
            return False
        dest.write_bytes(data)
        return True
    except Exception as exc:
        print(f'  WARN failed to download {url}: {exc}')
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--dry-run', action='store_true')
    group.add_argument('--apply', action='store_true')
    args = parser.parse_args()

    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    rows = fetch_candidates()
    print(f'Fetched {len(rows)} tasks containing kpolyakov URLs or inline base64 images.')

    kpoly_map: dict[str, str] = {}
    kpoly_failed: set[str] = set()
    b64_files: dict[str, int] = {}
    updates: list[tuple[int, str]] = []
    stats = {'kpoly_tasks': 0, 'kpoly_refs': 0, 'b64_tasks': 0, 'b64_refs': 0}

    for row in rows:
        tid = int(row['task_id'])
        html = row['content_html'] or ''
        new_html = html
        changed_k = 0
        changed_b = 0

        # 1. Replace kpolyakov.spb.ru URLs
        for url in set(_KPOLYAKOV_RE.findall(new_html)):
            if url in kpoly_failed:
                continue
            if url not in kpoly_map:
                base_name = os.path.basename(url.split('?', 1)[0]) or hashlib.sha256(url.encode()).hexdigest()[:12] + '.gif'
                safe_name = 'kpolyakov_' + re.sub(r'[^a-zA-Z0-9._-]', '_', base_name)
                dest = MEDIA_DIR / safe_name
                if args.apply:
                    ok = download_kpolyakov(url, dest)
                    if not ok:
                        kpoly_failed.add(url)
                        continue
                kpoly_map[url] = f'/static/task_media/{safe_name}'
            local_url = kpoly_map[url]
            cnt = new_html.count(url)
            if cnt:
                new_html = new_html.replace(url, local_url)
                changed_k += cnt

        # 2. Extract inline base64 images
        def _replace_b64(match: re.Match) -> str:
            nonlocal changed_b
            subtype = match.group(1).lower()
            raw_b64 = re.sub(r'\s+', '', match.group(2))
            ext = _EXT_MAP.get(subtype, 'png')
            try:
                img_bytes = base64.b64decode(raw_b64, validate=False)
            except Exception:
                return match.group(0)
            if not img_bytes:
                return match.group(0)
            digest = hashlib.sha256(img_bytes).hexdigest()[:16]
            filename = f'b64_{digest}.{ext}'
            dest = MEDIA_DIR / filename
            if args.apply and (not dest.exists() or dest.stat().st_size == 0):
                dest.write_bytes(img_bytes)
            b64_files[filename] = b64_files.get(filename, 0) + 1
            changed_b += 1
            return f'/static/task_media/{filename}'

        new_html = _BASE64_RE.sub(_replace_b64, new_html)

        if changed_k:
            stats['kpoly_tasks'] += 1
            stats['kpoly_refs'] += changed_k
        if changed_b:
            stats['b64_tasks'] += 1
            stats['b64_refs'] += changed_b
        if new_html != html:
            updates.append((tid, new_html))

    print(f'Tasks to update: {len(updates)}')
    print(f'Unique kpolyakov URLs: {len(kpoly_map)} (failed: {len(kpoly_failed)})')
    print(f'Unique base64 files: {len(b64_files)}')
    print(f'Stats: {json.dumps(stats, ensure_ascii=False)}')

    if args.dry_run:
        print('DRY-RUN complete. No files downloaded and no DB changes made.')
        return 0

    if not updates:
        print('Nothing to update.')
        return 0

    sql_lines = ['BEGIN;']
    for tid, new_html in updates:
        sql_lines.append(
            f'UPDATE "Tasks" SET content_html = {sql_escape_dollar(new_html)} WHERE task_id = {tid};'
        )
    sql_lines.append('COMMIT;')
    sql_payload = '\n'.join(sql_lines) + '\n'

    proc = subprocess.run(
        [
            'ssh', 'boostudy-admin',
            'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\'',
        ],
        input=sql_payload,
        text=True,
        capture_output=True,
        check=True,
    )
    print(f'APPLIED {len(updates)} updates in single transaction. RC={proc.returncode}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
