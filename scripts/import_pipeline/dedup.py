"""Database deduplication key loader for the clean import pipeline."""
from __future__ import annotations

import json
import subprocess


def load_existing_keys(course_id: int) -> dict[str, set]:
    """Load existing dedup keys for a course from prod PostgreSQL."""
    sql = f"""
    SELECT json_build_object(
        'task_number', task_number,
        'site_task_id', COALESCE(site_task_id, ''),
        'source_key', COALESCE(source_key, ''),
        'fingerprint', COALESCE(content_fingerprint, ''),
        'attached', COALESCE(attached_files, '')
    )::text
    FROM "Tasks"
    WHERE course_id = {int(course_id)};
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
    keys = {
        'source_keys': set(),
        'site_pairs': set(),
        'fp_tuples': set(),
    }
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        sk = row['source_key'].strip()
        if sk:
            keys['source_keys'].add(sk)
        sid = row['site_task_id'].strip()
        if sid:
            keys['site_pairs'].add((int(row['task_number']), sid))
        fp = row['fingerprint'].strip()
        if fp:
            keys['fp_tuples'].add((int(row['task_number']), fp, row['attached'].strip()))
    return keys
