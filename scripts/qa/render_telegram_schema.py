#!/usr/bin/env python3
"""Render the reviewed Sandbox transaction. This tool never connects to a database."""
import argparse
import hashlib
import importlib.util
import io
import re
import subprocess
import sys
import types
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations


ROOT = Path(__file__).resolve().parents[2]
BASE = 'time_engine_recurring_fold_20261126'
REVISIONS = ('telegram_commands_20261218', 'telegram_digests_20261218', 'telegram_roles_20261219', 'family_comments_20261220')
FILES = ('telegram_command_receipts_20261218.py', 'telegram_digest_preferences_20261218.py',
         'telegram_role_preferences_20261219.py', 'family_comments_20261220.py')
HASHES = ('d90d7a833ba5b1244d155f71c46e1e6002901f838eeb2e508d7ab026bd6fa282',
          '81b866f4b5f1c6c2e57beca6e5f35579aef45bbb8ab35c55401682e92af6157e',
          '1527c4cf386856f09c008a2185bbf6c122c9eda08d307804495a71411994e430',
          'c3d5dafd8884ce8dc339d07a54d82225694154c5e9710c0aaa0fdfddb78ea3c1')


def render(sources, candidate, database_oid):
    if not re.fullmatch(r'[0-9a-f]{40}', candidate) or not 0 < database_oid < 2**32:
        raise ValueError('A full commit SHA and valid database OID are required')
    if len(sources) != len(FILES) or any(hashlib.sha256(data).hexdigest() != expected
                                         for data, expected in zip(sources, HASHES)):
        raise ValueError('Migration source differs from the reviewed files')

    output = io.StringIO()
    output.write(f'''-- Candidate {candidate}. Requires the shared release lock and verified server attestation.
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public;
DO $guard$ BEGIN
  IF current_database() <> 'boostudy_sandbox' OR
     (SELECT oid::bigint FROM pg_database WHERE datname = current_database()) <> {database_oid} THEN
    RAISE EXCEPTION 'Unexpected Sandbox database identity';
  END IF;
  IF NOT pg_try_advisory_xact_lock(72901518201002) THEN
    RAISE EXCEPTION 'Another Telegram schema transaction is active';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'boostudy_sandbox_migrator'
      AND NOT (rolcanlogin OR rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)) OR
     NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'boostudy_sandbox_runtime'
      AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)) OR
     EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
      WHERE r.rolname = 'boostudy_sandbox_migrator') OR
     EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid
      WHERE r.rolname = 'boostudy_sandbox_migrator') THEN
    RAISE EXCEPTION 'Unsafe Sandbox migration role';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND c.relname <> 'alembic_version' AND
      (has_table_privilege('boostudy_sandbox_migrator', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER') OR
       has_any_column_privilege('boostudy_sandbox_migrator', c.oid, 'INSERT,UPDATE'))) THEN
    RAISE EXCEPTION 'Migration role can modify existing data';
  END IF;
END $guard$;
SET LOCAL ROLE boostudy_sandbox_migrator;
LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE;
DO $guard$ BEGIN
  IF (SELECT count(*) FROM public.alembic_version) <> 1 OR
     NOT EXISTS (SELECT 1 FROM public.alembic_version WHERE version_num = '{BASE}') OR
     to_regclass('public.telegram_command_receipts') IS NOT NULL OR
     to_regclass('public.telegram_digest_preferences') IS NOT NULL OR
     to_regclass('public.telegram_role_preferences') IS NOT NULL OR
     to_regclass('public.family_learning_comments') IS NOT NULL OR
     to_regclass('public.family_learning_comments_id_seq') IS NOT NULL OR
     to_regclass('public.telegram_command_receipts_id_seq') IS NOT NULL OR
     to_regclass('public.telegram_digest_preferences_id_seq') IS NOT NULL THEN
    RAISE EXCEPTION 'Unexpected Sandbox schema';
  END IF;
END $guard$;
''')
    context = MigrationContext.configure(dialect_name='postgresql', opts={'as_sql': True, 'output_buffer': output})
    previous = BASE
    for data, revision in zip(sources, REVISIONS):
        module = types.ModuleType('reviewed_' + revision)
        exec(compile(data, revision, 'exec'), module.__dict__)
        if module.revision != revision or module.down_revision != previous:
            raise ValueError('Unexpected migration chain')
        with Operations.context(context):
            module.upgrade()
        output.write(f"UPDATE public.alembic_version SET version_num = '{revision}' WHERE version_num = '{previous}';\n")
        previous = revision
    output.write(f'''GRANT SELECT, INSERT ON TABLE public.telegram_command_receipts TO boostudy_sandbox_runtime;
GRANT SELECT, INSERT, UPDATE ON TABLE public.telegram_digest_preferences TO boostudy_sandbox_runtime;
GRANT SELECT, INSERT, UPDATE ON TABLE public.telegram_role_preferences TO boostudy_sandbox_runtime;
GRANT SELECT, INSERT, UPDATE ON TABLE public.family_learning_comments TO boostudy_sandbox_runtime;
GRANT USAGE ON SEQUENCE public.telegram_command_receipts_id_seq, public.telegram_digest_preferences_id_seq,
  public.family_learning_comments_id_seq
  TO boostudy_sandbox_runtime;
DO $guard$ BEGIN
  IF (SELECT count(*) FROM public.alembic_version) <> 1 OR
     NOT EXISTS (SELECT 1 FROM public.alembic_version WHERE version_num = '{REVISIONS[-1]}') THEN
    RAISE EXCEPTION 'Unexpected final Sandbox revision';
  END IF;
END $guard$;
''')
    return output.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate-revision', required=True)
    parser.add_argument('--database-oid', type=int, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-f]{40}', args.candidate_revision):
        parser.error('A full commit SHA is required')
    resolved = subprocess.run(['git', 'rev-parse', '--verify', args.candidate_revision + '^{commit}'],
                              cwd=ROOT, capture_output=True, check=True).stdout.decode().strip()
    if resolved != args.candidate_revision:
        parser.error('Commit identity mismatch')
    sources = [subprocess.run(['git', 'show', f'{resolved}:migrations/versions/{name}'], cwd=ROOT,
                              capture_output=True, check=True).stdout for name in FILES]
    body = render(sources, resolved, args.database_oid)
    sys.stdout.write('BEGIN;\n' + body + 'COMMIT;\n')


if __name__ == '__main__':
    main()
