"""Rehearse Telegram migrations on a disposable schema-only PostgreSQL copy.

Read a trusted pg_dump --schema-only stream from stdin. No application database
connection is accepted. The temporary server listens on a private Unix socket.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


BASE = 'time_engine_recurring_fold_20261126'
REVISIONS = ('telegram_commands_20261218', 'telegram_digests_20261218', 'telegram_roles_20261219', 'family_comments_20261220')
TABLES = {'telegram_command_receipts', 'telegram_digest_preferences', 'telegram_role_preferences', 'family_learning_comments'}
VERSIONS = Path(__file__).resolve().parents[2] / 'migrations' / 'versions'


def run(args, *, data=None):
    result = subprocess.run(args, input=data, capture_output=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed with exit code {result.returncode}')
    return result.stdout


def schema_hash(dump):
    normalized = re.sub(rb'(?m)^\\(?:un)?restrict [^\r\n]*[\r\n]*', b'', dump)
    return hashlib.sha256(normalized).hexdigest()


def migrations():
    previous = BASE
    for filename, revision in zip(('telegram_command_receipts_20261218', 'telegram_digest_preferences_20261218',
                                   'telegram_role_preferences_20261219', 'family_comments_20261220'), REVISIONS):
        spec = importlib.util.spec_from_file_location(filename, VERSIONS / (filename + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if module.revision != revision or module.down_revision != previous:
            raise RuntimeError('Unexpected migration chain')
        yield module
        previous = revision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-revision', required=True, choices=[BASE])
    args = parser.parse_args()
    dump = sys.stdin.buffer.read(32 * 1024 * 1024 + 1)
    if not dump or len(dump) > 32 * 1024 * 1024 or b'PostgreSQL database dump' not in dump[:1024]:
        raise RuntimeError('Expected a bounded PostgreSQL schema dump')
    with tempfile.TemporaryDirectory(prefix='telegram-schema-', dir='/tmp') as tmp:
        data = str(Path(tmp) / 'data')
        database = 'telegram_rehearsal_test'
        run(['initdb', '-D', data, '-A', 'trust', '--no-locale', '-E', 'UTF8'])
        run(['pg_ctl', '-D', data, '-l', str(Path(tmp) / 'server.log'), '-o',
             f"-c listen_addresses='' -c timezone=UTC -c unix_socket_permissions=0700 -k {tmp}", '-w', 'start'])
        try:
            run(['createdb', '-h', tmp, database])
            run(['psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-h', tmp, '-d', database], data=dump)
            engine = create_engine(f'postgresql+psycopg2:///{database}?host={tmp}')
            dump_args = ['pg_dump', '-h', tmp, '-d', database, '--schema-only', '--no-owner', '--no-acl']
            for table in sorted(TABLES):
                dump_args.extend(['--exclude-table=public.' + table, '--exclude-table=public.' + table + '_*'])
            with engine.begin() as connection:
                inspector = inspect(connection)
                before_tables = set(inspector.get_table_names())
                if not {'Users', 'alembic_version'} <= before_tables or before_tables & TABLES:
                    raise RuntimeError('Unexpected baseline tables')
                if connection.execute(text('SELECT count(*) FROM alembic_version')).scalar_one() != 0:
                    raise RuntimeError('The supplied dump contains version data')
                connection.execute(text('INSERT INTO alembic_version(version_num) VALUES (:revision)'),
                                   {'revision': args.base_revision})
            before_hash = schema_hash(run(dump_args))
            with engine.begin() as connection:
                with Operations.context(MigrationContext.configure(connection)):
                    for module in migrations():
                        module.upgrade()
                        result = connection.execute(text('UPDATE alembic_version SET version_num=:new WHERE version_num=:old'),
                                                    {'new': module.revision, 'old': module.down_revision})
                        if result.rowcount != 1:
                            raise RuntimeError('Unexpected migration revision')
                inspector = inspect(connection)
                if set(inspector.get_table_names()) != before_tables | TABLES:
                    raise RuntimeError('Migration changed unexpected tables')
                for table in TABLES:
                    if not any(fk['referred_table'] == 'Users' for fk in inspector.get_foreign_keys(table)):
                        raise RuntimeError('Missing user foreign key')
                if not inspector.get_unique_constraints('telegram_command_receipts') or not inspector.get_unique_constraints('telegram_digest_preferences'):
                    raise RuntimeError('Missing uniqueness constraints')
                if inspector.get_pk_constraint('telegram_role_preferences')['constrained_columns'] != ['user_id']:
                    raise RuntimeError('Missing role preference uniqueness')
            after_hash = schema_hash(run(dump_args))
            if before_hash != after_hash:
                raise RuntimeError('Existing schema changed')
            engine.dispose()
            print(json.dumps({'status': 'PASS', 'base_revision': BASE, 'revision': REVISIONS[-1],
                              'added_tables': sorted(TABLES), 'existing_schema_sha256': after_hash}, sort_keys=True))
        finally:
            run(['pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop'])


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'Schema rehearsal failed: {error}', file=sys.stderr)
        raise SystemExit(1) from None
