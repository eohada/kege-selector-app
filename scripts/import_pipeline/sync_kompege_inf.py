#!/usr/bin/env python3
"""
Phase 2.2 & 2.4: Incremental sync of fresh kompege.ru tasks (numbers 1..27)
for EGE Informatics (course_id = 1) + exact-match unfreezing of existing
needs_answer / needs_answer_review tasks.

Verified kompege numbering matches current EGE (10=word search, 13=IP, 23=Executor).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_pipeline.cleaner import compute_content_fingerprint, normalize_plain_text, sanitize_html
from import_pipeline.dedup import load_existing_keys
from import_pipeline.importer import IncomingTask, run_import, sql_str

CACHE_DIR = Path('/tmp/boostudy_scrape_cache/kompege_api')
BASE_URL = 'https://kompege.ru'
HEADERS = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36'}


def fetch_kompege_number(num: int) -> list[dict]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f'num_{num}.json'
    if path.exists() and path.stat().st_size > 10:
        return json.loads(path.read_text(encoding='utf-8'))
    url = f'{BASE_URL}/api/v1/task/number/{num}'
    time.sleep(0.15)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read().decode('utf-8', errors='replace')
    data = json.loads(raw)
    path.write_text(raw, encoding='utf-8')
    return data


def _format_files_json(files: list | None) -> str | None:
    if not files:
        return None
    out = []
    for f in files:
        if not isinstance(f, dict):
            continue
        f_url = str(f.get('url') or '').strip()
        if f_url.startswith('/'):
            f_url = BASE_URL + f_url
        name = str(f.get('name') or f_url.split('/')[-1] or 'file').strip()
        if f_url:
            out.append({'name': name, 'url': f_url})
    return json.dumps(out, ensure_ascii=False) if out else None


def _source_name_from_comment(comment: str | None) -> str:
    c = (comment or '').strip()
    if not c:
        return 'КЕГЭ'
    if len(c) > 80:
        c = c[:80].strip()
    if c.lower().startswith('кегэ'):
        return c
    return f'КЕГЭ — {c}'


def _parse_triplets(item: dict) -> list[tuple[int, str, str]]:
    """Return list of (task_number, site_task_id, answer) handling 19-21 triplets."""
    num = item.get('number')
    tid = str(item.get('taskId') or '').strip()
    key = str(item.get('key') or '').strip()
    if num == 19 and '\\n' in key:
        parts = [p.strip() for p in key.split('\\n') if p.strip()]
        if len(parts) >= 3:
            return [(19, tid, parts[0]), (20, tid, parts[1]), (21, tid, parts[2])]
    if num == 19 and '\n' in key:
        parts = [p.strip() for p in key.splitlines() if p.strip()]
        if len(parts) >= 3:
            return [(19, tid, parts[0]), (20, tid, parts[1]), (21, tid, parts[2])]
    return [(int(num), tid, key)] if num is not None else []


def unfreeze_existing_from_kompege(by_num_fp: dict[tuple[int, str], list[tuple[str, bool]]], *, dry_run: bool) -> int:
    """
    Exact normalized text match unfreezing for existing needs_answer / needs_answer_review tasks
    in course_id = 1. Only activates when matched unambiguously with non-empty answer.
    """
    sql = """
    SELECT json_build_object(
        'task_id', task_id,
        'task_number', task_number,
        'ingest_status', ingest_status,
        'answer', COALESCE(answer, ''),
        'content_html', content_html,
        'attached_files', COALESCE(attached_files, '')
    )::text
    FROM "Tasks"
    WHERE course_id = 1
      AND is_active IS FALSE
      AND ingest_status IN ('needs_answer', 'needs_answer_review')
    ORDER BY task_number, task_id;
    """
    proc = subprocess.run(
        ['ssh', 'boostudy-admin', 'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At\''],
        input=sql, text=True, capture_output=True, check=True,
    )
    rows = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    updates = []
    by_num: dict[int, int] = {}
    mismatches = 0
    for r in rows:
        tid = int(r['task_id'])
        num = int(r['task_number'])
        st = r['ingest_status']
        old_ans = (r['answer'] or '').strip()
        has_files = bool((r['attached_files'] or '').strip() not in ('', '[]', 'null'))
        fp = compute_content_fingerprint(r['content_html'] or '')
        if not fp:
            continue
        candidates = by_num_fp.get((num, fp), [])
        if not candidates:
            continue
        # If task requires files, only match candidate with files
        if has_files:
            candidates = [c for c in candidates if c[1]]
        unique_answers = {c[0].strip() for c in candidates if c[0].strip()}
        if len(unique_answers) != 1:
            continue
        ans = next(iter(unique_answers))
        if st == 'needs_answer_review' and old_ans:
            if re.sub(r'\s+', ' ', old_ans) != re.sub(r'\s+', ' ', ans):
                mismatches += 1
                continue
        updates.append((tid, num, st, ans))
        by_num[num] = by_num.get(num, 0) + 1

    print(f'[UNFREEZE] checked={len(rows)} matched={len(updates)} review_mismatches={mismatches} by_num={dict(sorted(by_num.items()))}')
    if dry_run or not updates:
        return len(updates)

    sql_lines = ['BEGIN;']
    for tid, _num, _st, ans in updates:
        sql_lines.append(
            f'UPDATE "Tasks" SET answer = {sql_str(ans, "ans")}, is_active = TRUE, ingest_status = \'ready\' '
            f'WHERE task_id = {tid} AND course_id = 1;'
        )
    sql_lines.append('COMMIT;')
    subprocess.run(
        ['ssh', 'boostudy-admin', 'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\''],
        input='\n'.join(sql_lines) + '\n', text=True, capture_output=True, check=True,
    )
    print(f'[UNFREEZE] APPLIED {len(updates)} updates.')
    return len(updates)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--skip-unfreeze', action='store_true')
    args = parser.parse_args()
    if not args.dry_run and not args.apply:
        parser.error('Specify --dry-run or --apply')

    existing = load_existing_keys(1)
    print(f'Existing course_id=1 keys: source_keys={len(existing["source_keys"])}, site_pairs={len(existing["site_pairs"])}, fp_tuples={len(existing["fp_tuples"])}')

    incoming: list[IncomingTask] = []
    by_num_fp: dict[tuple[int, str], list[tuple[str, bool]]] = {}
    per_num_new: dict[int, int] = {}

    for num in range(1, 28):
        items = fetch_kompege_number(num)
        for item in items:
            raw_html = str(item.get('text') or '').strip()
            if not raw_html:
                continue
            files_json = _format_files_json(item.get('files'))
            has_files = bool(files_json)
            clean_fp = compute_content_fingerprint(sanitize_html(raw_html))
            src_name = _source_name_from_comment(item.get('comment'))
            sub_items = _parse_triplets(item)

            for sub_num, site_id, ans in sub_items:
                if clean_fp and ans:
                    by_num_fp.setdefault((sub_num, clean_fp), []).append((ans, has_files))
                if not ans or not site_id:
                    continue
                # Deduplicate before adding to import list
                src_key = f'kompege/{sub_num}/{site_id}'
                att = (files_json or '').strip()
                if (
                    src_key in existing['source_keys']
                    or (sub_num, site_id) in existing['site_pairs']
                    or (clean_fp and (sub_num, clean_fp, att) in existing['fp_tuples'])
                ):
                    continue
                # Double-check 10/13/23 numbering safety invariant
                plain = normalize_plain_text(raw_html)
                if sub_num == 10 and ('ipадрес' in plain or 'маск' in plain and 'сети' in plain):
                    sub_num = 13
                elif sub_num == 13 and ('исполнительпреобразует' in plain or 'траекториявычислений' in plain):
                    sub_num = 23

                existing['source_keys'].add(src_key)
                existing['site_pairs'].add((sub_num, site_id))
                if clean_fp:
                    existing['fp_tuples'].add((sub_num, clean_fp, att))

                incoming.append(IncomingTask(
                    course_id=1,
                    task_number=sub_num,
                    site_task_id=site_id,
                    source_key=src_key,
                    source_name=src_name,
                    source_url=f'{BASE_URL}/task',
                    content_html=raw_html,
                    answer=ans,
                    solution_text='',
                    bank_origin='scraped',
                    attached_files=files_json,
                    source_prefix='kompege',
                    base_url=BASE_URL,
                    prototype_status='real',
                ))
                per_num_new[sub_num] = per_num_new.get(sub_num, 0) + 1
        print(f'  kompege #{num:2d}: fetched={len(items):3d}, queued_new_total={len(incoming)}')

    print(f'Total NEW kompege tasks: {len(incoming)} | by_num={dict(sorted(per_num_new.items()))}')

    run_import(
        incoming,
        course_id=1,
        valid_numbers=set(range(1, 28)),
        part1_numbers=set(range(1, 28)),
        dry_run=args.dry_run,
        download_media=not args.dry_run,
        chunk_size=150,
    )

    if not args.skip_unfreeze:
        unfreeze_existing_from_kompege(by_num_fp, dry_run=args.dry_run)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
