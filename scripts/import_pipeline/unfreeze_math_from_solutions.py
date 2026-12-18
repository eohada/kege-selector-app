#!/usr/bin/env python3
"""
Step 2: Unfreeze inactive Profile Math (course_id = 3) tasks using existing TaskSolutions.
Supports --dry-run and --apply. Zero DELETE statements.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_pipeline.cleaner import normalize_short_answer
from import_pipeline.importer import sql_str

_BAD_MARKERS = re.compile(
    r'(отсутству|невозможно\s+определить|не\s+уда[ёе]тся|изображени.*не\s+приведено|услови.*неполн|нет\s+данн|график\s+не\s+задан|не\s+приведен)',
    re.I,
)
_ANS_PATTERNS = [
    re.compile(r'\*\*Ответ:\*\*\s*([^\n]+)', re.I),
    re.compile(r'Ответ:\s*([^\n]+)', re.I),
    re.compile(r'\*\*Ответ\s*[:\-–—]\*\*\s*([^\n]+)', re.I),
]
_DISPLAY_MATH_RE = re.compile(r'\$\$([^$]+)\$\$')
_SHORT_NUM_RE = re.compile(r'^-?\d+(?:[,.]\d+)?$')


def extract_answer(sol_text: str) -> str:
    if not sol_text:
        return ''
    # Strip trailing source attribution markdown line
    lines = [ln for ln in sol_text.splitlines() if 'источник решения:' not in ln.lower()]
    cleaned = '\n'.join(lines).strip()
    if not cleaned:
        return ''
    matches = []
    for pat in _ANS_PATTERNS:
        found = pat.findall(cleaned)
        if found:
            matches.append(found[-1].strip())
    if not matches:
        # reshai.online stores final result in the last display math block $$...$$
        dm = _DISPLAY_MATH_RE.findall(cleaned)
        if dm:
            last_expr = dm[-1].strip()
            # If equation chain like "k = \dfrac{...} = 2", take RHS after last '='
            if '=' in last_expr:
                last_expr = last_expr.split('=')[-1].strip()
            matches.append(last_expr)
    if not matches:
        return ''
    raw = matches[-1]
    raw = re.sub(r'[*_`]', '', raw).strip()
    raw = raw.strip('$').strip()
    raw = raw.rstrip('.').rstrip(';').strip()
    raw = re.sub(r'\\(?:mathrm|text)\{([^}]*)\}', r'\1', raw).strip()
    raw = raw.replace('{,}', ',').replace('\\,', '').replace('\u00a0', ' ').strip()
    return raw


def fetch_inactive_with_solutions() -> list[dict]:
    sql = """
    SELECT json_build_object(
        'task_id', t.task_id,
        'task_number', t.task_number,
        'ingest_status', t.ingest_status,
        'answer', COALESCE(t.answer, ''),
        'solution_text', COALESCE(ts.solution_text, '')
    )::text
    FROM "Tasks" t
    LEFT JOIN "TaskSolutions" ts ON ts.task_id = t.task_id
    WHERE t.course_id = 3
      AND t.is_active IS FALSE
      AND t.ingest_status IN ('needs_answer', 'needs_answer_review', 'needs_review')
    ORDER BY t.task_number, t.task_id;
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


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--dry-run', action='store_true')
    group.add_argument('--apply', action='store_true')
    args = parser.parse_args()

    rows = fetch_inactive_with_solutions()
    print(f'Fetched {len(rows)} inactive course_id=3 tasks (needs_answer / needs_answer_review / needs_review).')

    to_update = []
    skipped_reasons: dict[str, int] = {}
    by_num: dict[int, int] = {}

    for r in rows:
        tid = int(r['task_id'])
        num = int(r['task_number'])
        st = r['ingest_status']
        existing_ans = normalize_short_answer(r['answer'])
        sol = r['solution_text'] or ''

        if not sol.strip():
            skipped_reasons['no_solution'] = skipped_reasons.get('no_solution', 0) + 1
            continue
        if _BAD_MARKERS.search(sol):
            skipped_reasons['incomplete_condition_in_solution'] = skipped_reasons.get('incomplete_condition_in_solution', 0) + 1
            continue

        extracted_raw = extract_answer(sol)
        extracted = normalize_short_answer(extracted_raw)

        # Part 1 (1..12): must be a clean numeric short answer
        if 1 <= num <= 12:
            if not extracted:
                skipped_reasons['p1_no_extracted_answer'] = skipped_reasons.get('p1_no_extracted_answer', 0) + 1
                continue
            # Extract leading numeric token if trailing unit (e.g. "0,5 км" -> "0,5")
            if not _SHORT_NUM_RE.match(extracted):
                m_num = re.match(r'^(-?\d+(?:[,.]\d+)?)\b', extracted)
                if m_num:
                    extracted = m_num.group(1).replace('.', ',')
                else:
                    skipped_reasons['p1_non_numeric_answer'] = skipped_reasons.get('p1_non_numeric_answer', 0) + 1
                    continue
            if st == 'needs_answer_review' and existing_ans:
                if existing_ans.replace('.', ',') != extracted.replace('.', ','):
                    skipped_reasons['review_mismatch'] = skipped_reasons.get('review_mismatch', 0) + 1
                    continue
            final_ans = extracted
        # Part 2 (13..19): require clear extracted answer (or existing answer confirmed by solution)
        elif 13 <= num <= 19:
            final_ans = extracted or existing_ans
            if not final_ans:
                skipped_reasons['p2_no_answer'] = skipped_reasons.get('p2_no_answer', 0) + 1
                continue
        else:
            skipped_reasons['invalid_num'] = skipped_reasons.get('invalid_num', 0) + 1
            continue

        to_update.append((tid, num, st, final_ans, sol[-90:].replace('\n', ' ')))
        by_num[num] = by_num.get(num, 0) + 1

    print(f'Confidently unfrozen: {len(to_update)}')
    print(f'By task_number: {dict(sorted(by_num.items()))}')
    print(f'Skipped: {skipped_reasons}')
    for tid, num, st, ans, tail in to_update[:18]:
        print(f'  {tid} | #{num} | {st} | ans={ans!r} | tail={tail!r}')

    if args.dry_run or not to_update:
        return 0

    sql_lines = ['BEGIN;']
    for tid, _num, _st, ans, _tail in to_update:
        sql_lines.append(
            f'UPDATE "Tasks" SET answer = {sql_str(ans, "ans")}, is_active = TRUE, ingest_status = \'ready\' '
            f'WHERE task_id = {tid} AND course_id = 3;'
        )
    sql_lines.append('COMMIT;')
    subprocess.run(
        [
            'ssh', 'boostudy-admin',
            'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\'',
        ],
        input='\n'.join(sql_lines) + '\n',
        text=True,
        capture_output=True,
        check=True,
    )
    print(f'APPLIED {len(to_update)} unfrozen updates.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
