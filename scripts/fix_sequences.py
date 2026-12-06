"""Preview or atomically repair PostgreSQL sequences on an allowlisted test database."""
from __future__ import annotations

import argparse
import os
import sys

import psycopg2
from psycopg2 import sql

from safety_gate import require_disposable_database


SEQUENCE_COLUMNS = {
    'Students': 'student_id',
    'Lessons': 'lesson_id',
    'LessonTasks': 'lesson_task_id',
    'Tasks': 'task_id',
    'UsageHistory': 'usage_id',
    'SkippedTasks': 'skipped_id',
    'BlacklistTasks': 'blacklist_id',
    'AuditLog': 'id',
}


def fix_sequences(*, apply: bool = False, confirm_target: str | None = None) -> int:
    database_url = os.environ.get('DATABASE_URL') or ''
    try:
        identity = require_disposable_database(
            database_url,
            script_name='fix_sequences.py',
            apply=apply,
            confirm_target=confirm_target,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Target: {identity}; mode={'apply' if apply else 'dry-run'}")
    connection_options = '' if apply else '-c default_transaction_read_only=on'
    try:
        conn = psycopg2.connect(database_url, options=connection_options)
    except Exception as exc:
        print(f'Connection failed ({type(exc).__name__}).', file=sys.stderr)
        return 1

    conn.autocommit = False
    try:
        with conn.cursor() as cursor:
            if apply:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext('boostudy.fix_sequences'))")

            existing_tables = {}
            for table_name, pk_column in SEQUENCE_COLUMNS.items():
                cursor.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name IN (%s, %s) LIMIT 1",
                    (table_name, table_name.lower()),
                )
                row = cursor.fetchone()
                if row:
                    existing_tables[row[0]] = (table_name, pk_column)

            if apply:
                for actual_name in existing_tables:
                    cursor.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(
                        sql.Identifier('public', actual_name)
                    ))

            failures = []
            for actual_name, (configured_name, pk_column) in existing_tables.items():
                cursor.execute(
                    sql.SQL('SELECT MAX({}) FROM {}').format(
                        sql.Identifier(pk_column), sql.Identifier('public', actual_name)
                    )
                )
                max_id = cursor.fetchone()[0]
                cursor.execute(
                    'SELECT pg_get_serial_sequence(%s, %s)',
                    (f'public."{actual_name}"', pk_column),
                )
                sequence_name = cursor.fetchone()[0]
                if not sequence_name:
                    failures.append(f'{configured_name}.{pk_column}: no owned sequence')
                    continue

                if apply:
                    target_value = int(max_id) if max_id is not None else 1
                    is_called = max_id is not None
                    cursor.execute(
                        'SELECT setval(%s::regclass, %s, %s)',
                        (sequence_name, target_value, is_called),
                    )
                    actual_value = cursor.fetchone()[0]
                    if int(actual_value) != target_value:
                        failures.append(f'{configured_name}.{pk_column}: sequence postcondition failed')
                    else:
                        print(f'[OK] {configured_name}.{pk_column} -> {target_value}')
                else:
                    next_value = (int(max_id) + 1) if max_id is not None else 1
                    print(f'[dry-run] {configured_name}.{pk_column}: max={max_id or 0}, next={next_value}')

            if failures:
                if apply:
                    conn.rollback()
                for failure in failures:
                    print(f'[ERROR] {failure}', file=sys.stderr)
                return 1
        if apply:
            conn.commit()
            print('Sequence repair committed atomically.')
        return 0
    except Exception as exc:
        conn.rollback()
        print(f'Sequence repair failed ({type(exc).__name__}); transaction rolled back.', file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Repair sequences on a disposable test database')
    parser.add_argument('--apply', action='store_true', help='Repair after explicit target verification')
    parser.add_argument('--confirm-target', help='Exact database identity from the preview')
    args = parser.parse_args()
    raise SystemExit(fix_sequences(apply=args.apply, confirm_target=args.confirm_target))
