#!/usr/bin/env python3
"""
Step 1.1 & 1.2: Remove 8 confirmed junk Google Drive placeholder icons and sanitize MS Word HTML
in Tasks.content_html.

Preserves:
- Legitimate graph image 1gGhqYiE7zAs2tKEV95j-hooK4Baq221S (43 tasks in Informatics #23)
- Legitimate database diagram/table images in Informatics #3
- Semantic formatting (colspan, rowspan, border, text-align, strong/em/b/i/sup/sub)

Usage:
    python3 scripts/migrations/p2_p3_cleanup/01_clean_html_and_gdrive.py --dry-run
    python3 scripts/migrations/p2_p3_cleanup/01_clean_html_and_gdrive.py --apply
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from bs4 import BeautifulSoup, Tag

JUNK_GDRIVE_IDS = (
    '1fD8sXz2xAfoSSeHpSqtqW9fcRnp15nad',  # "Open file" button (337 tasks)
    '1sqh-0u9UwV3OY70boSQQF9knY9QjQHRY',  # alt="undefined" icon near attached files notice (123)
    '1cH0vLexVRbivNXE9qunhmUywkhQ5Brls',  # alt="undefined" icon near attached files notice (71)
    '12lRyiIXhBWchhZCg0dDcUaKn9qEh1Y1L',  # alt="undefined" icon near attached files notice (37)
    '1N2lMkBholiacPCsmbEvVOFlBqzjOtRrz',  # alt="undefined" icon in left table cell (34)
    '1-ltdNl9ilgh25ew3BF0X0NHczyHSuHO2',  # "Open file" button (29)
    '1C_UgH2l01acG-kgvGCdbNoolHjG6EwXH',  # alt="undefined" icon near attached files notice (23)
    '16h8CLQqaAuHqLpXSYd7YsrzVktg5Lz8B',  # JS popup file button (14)
)

_MSO_CLASS_RE = re.compile(r'^mso', re.I)
_DROP_STYLE_PROPS = (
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
_TABLE_TAGS = {'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'col', 'colgroup'}


def _is_empty_after_strip(tag: Tag) -> bool:
    if tag.find(['img', 'math', 'svg', 'table', 'iframe', 'video', 'audio', 'input']):
        return False
    txt = tag.get_text(' ', strip=True).replace('\xa0', '').strip()
    return not txt


def _clean_style(style_val: str) -> str:
    kept = []
    for part in style_val.split(';'):
        part = part.strip()
        if not part or ':' not in part:
            continue
        prop, val = part.split(':', 1)
        p = prop.strip().lower()
        if any(p.startswith(drop) for drop in _DROP_STYLE_PROPS):
            continue
        kept.append(f'{prop.strip()}: {val.strip()}')
    return '; '.join(kept)


def clean_html_and_gdrive(raw_html: str) -> tuple[str, dict]:
    stats = {'gdrive_imgs': 0, 'mso_classes': 0, 'table_dims': 0, 'word_styles': 0}
    if not raw_html:
        return raw_html, stats

    has_junk_gdrive = any(gid in raw_html for gid in JUNK_GDRIVE_IDS)
    has_word_junk = bool(re.search(r'(Mso[A-Za-z]|mso-|width\s*=|height\s*=|Times New Roman|line-height|margin-left)', raw_html, re.I))
    if not has_junk_gdrive and not has_word_junk:
        return raw_html, stats

    soup = BeautifulSoup(raw_html, 'html.parser')

    # 1. Remove junk Google Drive placeholder images & empty wrappers
    if has_junk_gdrive:
        for img in list(soup.find_all('img')):
            src = str(img.get('src') or '')
            if not any(gid in src for gid in JUNK_GDRIVE_IDS):
                continue
            stats['gdrive_imgs'] += 1
            parent = img.parent
            img.decompose()
            # Clean up wrapping <a> if now empty
            if isinstance(parent, Tag) and parent.name == 'a' and _is_empty_after_strip(parent):
                gp = parent.parent
                parent.decompose()
                parent = gp
            # Clean up empty <p>/<span>/<td>/<tr>/<table> ancestors
            while isinstance(parent, Tag) and parent.name in ('span', 'p', 'strong', 'em', 'td', 'th', 'tr', 'tbody', 'table'):
                if not _is_empty_after_strip(parent):
                    break
                gp = parent.parent
                parent.decompose()
                parent = gp

    # 2. Clean MS Word classes, fixed table dims, and junk inline styles
    for tag in soup.find_all(True):
        classes = tag.get('class')
        if classes:
            new_classes = [c for c in classes if not _MSO_CLASS_RE.match(str(c))]
            if len(new_classes) != len(classes):
                stats['mso_classes'] += len(classes) - len(new_classes)
                if new_classes:
                    tag['class'] = new_classes
                else:
                    del tag['class']

        if tag.name in _TABLE_TAGS:
            for attr in ('width', 'height'):
                if attr in tag.attrs:
                    del tag.attrs[attr]
                    stats['table_dims'] += 1

        if 'style' in tag.attrs:
            old_style = str(tag.get('style') or '')
            new_style = _clean_style(old_style)
            if new_style != old_style.strip().rstrip(';').strip():
                stats['word_styles'] += 1
                if new_style:
                    tag['style'] = new_style
                else:
                    del tag['style']

    out = str(soup)
    return out, stats


def fetch_tasks_jsonl() -> list[dict]:
    sql = r"""
    SELECT json_build_object('task_id', task_id, 'content_html', content_html)::text
    FROM "Tasks"
    WHERE course_id IN (1, 3)
      AND (
          content_html ~* '(1fD8sXz2xAfoSSeHpSqtqW9fcRnp15nad|1sqh-0u9UwV3OY70boSQQF9knY9QjQHRY|1cH0vLexVRbivNXE9qunhmUywkhQ5Brls|12lRyiIXhBWchhZCg0dDcUaKn9qEh1Y1L|1N2lMkBholiacPCsmbEvVOFlBqzjOtRrz|1-ltdNl9ilgh25ew3BF0X0NHczyHSuHO2|1C_UgH2l01acG-kgvGCdbNoolHjG6EwXH|16h8CLQqaAuHqLpXSYd7YsrzVktg5Lz8B|Mso[A-Za-z]|mso-|Times New Roman|line-height|margin-left|<table\y|<td\y|<tr\y|<th\y)'
      )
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
    rows = []
    for line in proc.stdout.splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def sql_escape_dollar(text: str, tag: str = 'html') -> str:
    i = 0
    delim = f'${tag}$'
    while delim in text:
        i += 1
        delim = f'${tag}{i}$'
    return f'{delim}{text}{delim}'


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--dry-run', action='store_true')
    group.add_argument('--apply', action='store_true')
    args = parser.parse_args()

    rows = fetch_tasks_jsonl()
    print(f'Fetched {len(rows)} candidate tasks from prod DB.')

    updates = []
    totals = {'gdrive_tasks': 0, 'gdrive_imgs': 0, 'mso_classes': 0, 'table_dims': 0, 'word_styles': 0}
    samples = []

    for row in rows:
        tid = int(row['task_id'])
        old_html = row['content_html'] or ''
        new_html, st = clean_html_and_gdrive(old_html)
        if new_html != old_html:
            updates.append((tid, new_html))
            if st['gdrive_imgs']:
                totals['gdrive_tasks'] += 1
            for k in ('gdrive_imgs', 'mso_classes', 'table_dims', 'word_styles'):
                totals[k] += st[k]
            if len(samples) < 5:
                samples.append((tid, st, old_html[:140].replace('\n', ' '), new_html[:140].replace('\n', ' ')))

    print(f'Tasks to update: {len(updates)}')
    print(f'Stats: {json.dumps(totals, ensure_ascii=False)}')
    for tid, st, before, after in samples:
        print(f'  SAMPLE task_id={tid} {st}\n    BEFORE: {before}\n    AFTER:  {after}')

    if args.dry_run:
        print('DRY-RUN complete. No DB changes made.')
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
