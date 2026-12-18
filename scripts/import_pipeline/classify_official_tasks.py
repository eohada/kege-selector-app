#!/usr/bin/env python3
"""
Step 3.2: Classify all active tasks in course_id = 1 (Informatics) and course_id = 3 (Profile Math)
into is_official (TRUE/FALSE) and official_note using scripts/import_pipeline/classifier.py.
Supports --dry-run and --apply. Zero DELETE statements.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_pipeline.classifier import classify_official
from import_pipeline.importer import sql_str


def fetch_tasks() -> list[dict]:
    sql = """
    SELECT json_build_object(
        'task_id', task_id,
        'course_id', course_id,
        'task_number', task_number,
        'source_name', COALESCE(source_name, ''),
        'source_key', COALESCE(source_key, ''),
        'bank_origin', COALESCE(bank_origin, ''),
        'content_html', content_html
    )::text
    FROM "Tasks"
    WHERE course_id IN (1, 3) AND is_active IS TRUE
    ORDER BY course_id, task_number, task_id;
    """
    proc = subprocess.run(
        ['ssh', 'boostudy-admin', 'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At\''],
        input=sql, text=True, capture_output=True, check=True,
    )
    return [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not args.dry_run and not args.apply:
        parser.error('Specify --dry-run or --apply')

    rows = fetch_tasks()
    print(f'Fetched {len(rows)} active tasks in course_id IN (1, 3).')

    by_course_flag: Counter = Counter()
    by_course_note: dict[int, Counter] = {1: Counter(), 3: Counter()}
    special_12_27: Counter = Counter()
    updates: list[tuple[int, bool, str | None]] = []

    for r in rows:
        tid = int(r['task_id'])
        cid = int(r['course_id'])
        num = int(r['task_number'])
        is_off, note = classify_official(
            course_id=cid,
            task_number=num,
            source_name=r['source_name'],
            bank_origin=r['bank_origin'],
            content_html=r['content_html'],
            source_key=r['source_key'],
        )
        by_course_flag[(cid, is_off)] += 1
        by_course_note[cid][note or 'ОФИЦИАЛЬНОЕ (ФИПИ / реальная волна)'] += 1
        if cid == 1 and num in (12, 27):
            special_12_27[(num, is_off, note or 'ОФИЦИАЛЬНОЕ')] += 1
        updates.append((tid, is_off, note))

    for cid in (1, 3):
        off_c = by_course_flag[(cid, True)]
        unoff_c = by_course_flag[(cid, False)]
        print(f'\n=== course_id={cid}: official={off_c}, unofficial={unoff_c} ===')
        for note, cnt in by_course_note[cid].most_common():
            print(f'  {cnt:5d} | {note}')

    print('\n=== Informatics #12 & #27 breakdown ===')
    for (num, is_off, note), cnt in sorted(special_12_27.items()):
        print(f'  #{num} | is_official={is_off} | {cnt:4d} | {note}')

    if args.dry_run:
        print('\nDRY-RUN complete. No DB changes made.')
        return 0

    # Batch updates using VALUES chunks inside single transaction
    sql_lines = ['BEGIN;']
    for start in range(0, len(updates), 500):
        chunk = updates[start:start + 500]
        vals = ','.join(
            f"({tid}, {'TRUE' if is_off else 'FALSE'}, {sql_str(note, 'n')})"
            for tid, is_off, note in chunk
        )
        sql_lines.append(
            f'UPDATE "Tasks" t SET is_official = v.is_off, official_note = v.note '
            f'FROM (VALUES {vals}) AS v(tid, is_off, note) WHERE t.task_id = v.tid;'
        )
    sql_lines.append('COMMIT;')
    subprocess.run(
        ['ssh', 'boostudy-admin', 'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\''],
        input='\n'.join(sql_lines) + '\n', text=True, capture_output=True, check=True,
    )
    print(f'\nAPPLIED official classification to {len(updates)} active tasks.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
