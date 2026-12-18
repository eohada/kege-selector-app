"""Unified clean import gateway: sanitize -> localize media -> KaTeX validate -> dedup -> insert."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Iterable

from .classifier import classify_official
from .cleaner import compute_content_fingerprint, normalize_short_answer, sanitize_html
from .dedup import load_existing_keys
from .math_norm import extract_formulas, normalize_tex_delimiters, validate_formulas_batch
from .media import localize_html_images


@dataclass
class IncomingTask:
    course_id: int
    task_number: int
    site_task_id: str
    source_key: str
    source_name: str
    source_url: str
    content_html: str
    answer: str = ''
    solution_text: str = ''
    solution_source: str = 'sdamgia'
    bank_origin: str = 'scraped'
    attached_files: str | None = None
    source_prefix: str = 'imp'
    base_url: str = ''
    prototype_status: str = 'real'


def sql_str(val: str | None, tag: str = 'v') -> str:
    if val is None:
        return 'NULL'
    i = 0
    delim = f'${tag}$'
    while delim in val:
        i += 1
        delim = f'${tag}{i}$'
    return f'{delim}{val}{delim}'


def run_import(
    tasks: Iterable[IncomingTask],
    *,
    course_id: int,
    valid_numbers: set[int] | None = None,
    part1_numbers: set[int] | None = None,
    dry_run: bool = True,
    download_media: bool = True,
    chunk_size: int = 250,
    url_cache: dict[str, str | None] | None = None,
) -> dict:
    """Process incoming tasks through all quality gates and optionally insert into prod DB."""
    if valid_numbers is None:
        valid_numbers = set(range(1, 20)) if course_id == 3 else set(range(1, 28))
    if part1_numbers is None:
        part1_numbers = set(range(1, 13)) if course_id == 3 else set(range(1, 28))

    existing = load_existing_keys(course_id)
    stats = {
        'received': 0,
        'skipped_invalid_number': 0,
        'skipped_empty_html': 0,
        'skipped_duplicates': 0,
        'rejected_media': 0,
        'rejected_katex': 0,
        'rejected_no_answer': 0,
        'ready_to_insert': 0,
        'inserted_tasks': 0,
        'inserted_solutions': 0,
        'saved_images': 0,
        'katex_formulas_checked': 0,
    }
    media_cache = url_cache if url_cache is not None else {}
    prepared: list[tuple[IncomingTask, str, str, str, str, str, bool]] = []
    # (task, clean_html, norm_answer, fp, ingest_status, clean_solution, is_active)

    all_formula_items: list[tuple[str, str, bool]] = []
    candidate_by_key: dict[str, IncomingTask] = {}

    for t in tasks:
        stats['received'] += 1
        if t.task_number not in valid_numbers:
            stats['skipped_invalid_number'] += 1
            continue

        clean_html = normalize_tex_delimiters(sanitize_html(t.content_html))
        if not clean_html:
            stats['skipped_empty_html'] += 1
            continue

        fp = compute_content_fingerprint(clean_html)
        attached = (t.attached_files or '').strip()

        # Anti-duplicate check before media download
        if (
            (t.source_key and t.source_key in existing['source_keys'])
            or (t.site_task_id and (t.task_number, t.site_task_id) in existing['site_pairs'])
            or (fp and (t.task_number, fp, attached) in existing['fp_tuples'])
        ):
            stats['skipped_duplicates'] += 1
            continue

        # Media localization
        clean_html, saved_cnt, failed_cnt = localize_html_images(
            clean_html,
            base_url=t.base_url,
            source_prefix=t.source_prefix,
            download=download_media,
            url_cache=media_cache,
        )
        stats['saved_images'] += saved_cnt

        clean_sol = normalize_tex_delimiters(sanitize_html(t.solution_text)) if t.solution_text else ''
        if clean_sol:
            clean_sol, sol_saved, sol_failed = localize_html_images(
                clean_sol,
                base_url=t.base_url,
                source_prefix=t.source_prefix,
                download=download_media,
                url_cache=media_cache,
            )
            stats['saved_images'] += sol_saved
            failed_cnt += sol_failed

        if failed_cnt > 0:
            stats['rejected_media'] += 1
            continue

        # Reserve keys inside batch
        if t.source_key:
            existing['source_keys'].add(t.source_key)
        if t.site_task_id:
            existing['site_pairs'].add((t.task_number, t.site_task_id))
        if fp:
            existing['fp_tuples'].add((t.task_number, fp, attached))

        norm_ans = normalize_short_answer(t.answer) if t.task_number in part1_numbers else (t.answer or '').strip()

        # Activation contract check (part 1 requires short answer; part 2 requires answer or solution)
        if t.task_number in part1_numbers:
            if not norm_ans:
                stats['rejected_no_answer'] += 1
                continue
        else:
            if not norm_ans and not clean_sol:
                stats['rejected_no_answer'] += 1
                continue

        fkey = t.source_key or f'{t.task_number}:{t.site_task_id}'
        candidate_by_key[fkey] = t
        for expr, disp in extract_formulas(clean_html):
            all_formula_items.append((fkey, expr, disp))
            stats['katex_formulas_checked'] += 1
        if clean_sol:
            for expr, disp in extract_formulas(clean_sol):
                all_formula_items.append((fkey, expr, disp))
                stats['katex_formulas_checked'] += 1

        prepared.append((t, clean_html, norm_ans, fp, 'ready', clean_sol, True))

    # Batch KaTeX validation
    katex_errors = validate_formulas_batch(all_formula_items)
    bad_keys = set(katex_errors.keys())
    final_rows = []
    for item in prepared:
        t = item[0]
        fkey = t.source_key or f'{t.task_number}:{t.site_task_id}'
        if fkey in bad_keys:
            stats['rejected_katex'] += 1
            continue
        final_rows.append(item)

    stats['ready_to_insert'] = len(final_rows)

    print(f'Pipeline summary: {json.dumps(stats, ensure_ascii=False)}')
    if bad_keys:
        sample_bad = list(bad_keys)[:5]
        for bk in sample_bad:
            print(f'  KATEX REJECT {bk}: {katex_errors[bk][0][:140]}')

    for idx, (t, html_v, ans_v, _fp, _st, sol_v, _act) in enumerate(final_rows[:5], 1):
        print(f'  SAMPLE {idx}: #{t.task_number} [{t.site_task_id}] ans={ans_v!r} sol_len={len(sol_v)} html={html_v[:120]!r}')

    if dry_run or not final_rows:
        return stats

    # Chunked transactional inserts into Tasks + TaskSolutions
    for start in range(0, len(final_rows), chunk_size):
        chunk = final_rows[start:start + chunk_size]
        sql_lines = ['BEGIN;']
        for t, html_v, ans_v, fp, ingest_st, sol_v, is_act in chunk:
            sol_source = (t.solution_source or 'scraped')[:20]
            is_off, off_note = classify_official(
                course_id=int(t.course_id),
                task_number=int(t.task_number),
                source_name=t.source_name,
                bank_origin=t.bank_origin,
                content_html=html_v,
                source_key=t.source_key,
            )
            sql_lines.append(
                f"""WITH ins AS (
    INSERT INTO "Tasks" (
        course_id, task_number, site_task_id, source_key, source_name, source_url,
        content_html, answer, attached_files, bank_origin, bank_category,
        content_fingerprint, prototype_status, ingest_status, is_active,
        is_official, official_note, last_scraped
    ) VALUES (
        {int(t.course_id)}, {int(t.task_number)}, {sql_str(t.site_task_id, 'sid')},
        {sql_str(t.source_key, 'sk')}, {sql_str(t.source_name, 'sn')}, {sql_str(t.source_url, 'su')},
        {sql_str(html_v, 'html')}, {sql_str(ans_v or None, 'ans')}, {sql_str(t.attached_files, 'att')},
        {sql_str(t.bank_origin, 'bo')}, 'exam', {sql_str(fp or None, 'fp')},
        {sql_str(t.prototype_status, 'ps')}, {sql_str(ingest_st, 'is')},
        {'TRUE' if is_act else 'FALSE'},
        {'TRUE' if is_off else 'FALSE'}, {sql_str(off_note, 'on')}, NOW()
    )
    ON CONFLICT (source_key) DO NOTHING
    RETURNING task_id
)"""
                + (
                    f"""
INSERT INTO "TaskSolutions" (task_id, solution_text, source, created_at, updated_at, needs_manual_review)
SELECT task_id, {sql_str(sol_v, 'sol')}, {sql_str(sol_source, 'ss')}, NOW(), NOW(), FALSE
FROM ins
ON CONFLICT (task_id) DO NOTHING;"""
                    if sol_v
                    else "\nSELECT task_id FROM ins;"
                )
            )
            stats['inserted_tasks'] += 1
            if sol_v:
                stats['inserted_solutions'] += 1
        sql_lines.append('COMMIT;')
        payload = '\n'.join(sql_lines) + '\n'
        subprocess.run(
            [
                'ssh', 'boostudy-admin',
                'sudo -n docker exec -i boostudy-db-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q\'',
            ],
            input=payload,
            text=True,
            capture_output=True,
            check=True,
        )
        print(f'  Inserted chunk {start + 1}..{start + len(chunk)} / {len(final_rows)}')

    return stats
