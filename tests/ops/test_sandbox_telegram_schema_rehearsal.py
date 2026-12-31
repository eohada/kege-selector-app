"""Exercise the release fingerprints and guarded SQL on private PostgreSQL clusters."""
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

pytestmark = pytest.mark.live_infra

from scripts.qa.render_telegram_schema import FILES, render


@pytest.mark.skipif(os.geteuid() == 0 or not all(shutil.which(x) for x in ('initdb', 'pg_ctl', 'pg_dump', 'psql')),
                    reason='Requires unprivileged PostgreSQL tools')
def test_schema_fingerprints_match_after_guarded_migration(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / 'scripts' / 'ops'))
    q = importlib.import_module('sandbox_telegram_qualification')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    clusters = []

    def run(args, *, data=None, cluster=None, timeout=60, check=True):
        local_env = {**env, **({'PGHOST': str(cluster), 'PGUSER': 'root'} if cluster else {})}
        try:
            return subprocess.run(args, input=data, capture_output=True, env=local_env, timeout=timeout, check=check)
        except subprocess.CalledProcessError as error:
            raise AssertionError(error.stderr.decode(errors='replace')) from error

    with tempfile.TemporaryDirectory(prefix='telegram-schema-test-', dir='/tmp') as tmp:
        try:
            for name in ('live', 'clone'):
                directory = Path(tmp) / name
                directory.mkdir(mode=0o700)
                data = directory / 'data'
                run(['initdb', '-D', str(data), '-A', 'trust', '--no-locale', '-E', 'UTF8', '-U', 'root'])
                run(['pg_ctl', '-D', str(data), '-l', str(directory / 'server.log'), '-o',
                     f"-c listen_addresses='' -c unix_socket_permissions=0700 -k {directory}", '-w', 'start'])
                clusters.append((directory, data))
                run(['createdb', q.DATABASE], cluster=directory)

            def sql(directory, statement):
                return run(['psql', '-XAtq', '-v', 'ON_ERROR_STOP=1', '-d', q.DATABASE],
                           data=statement, cluster=directory).stdout

            live, clone = (item[0] for item in clusters)
            sql(live, b'CREATE TABLE "Users" (id integer PRIMARY KEY); '
                      b'CREATE TABLE "Students" (student_id integer PRIMARY KEY); '
                      b'CREATE TABLE alembic_version (version_num varchar(64) PRIMARY KEY); '
                      b"INSERT INTO alembic_version VALUES ('time_engine_recurring_fold_20261126'); "
                      b'INSERT INTO "Users" VALUES (1);')

            def docker_to_local(args, data=None, timeout=180, check=True):
                if args[:2] != ['docker', 'exec']:
                    raise AssertionError('Unexpected command')
                if 'boostudy-db-1' in args:
                    index = args.index('sh')
                    extras = args[index + 4:]
                    command = ['pg_dump', '-d', q.DATABASE, '--schema-only', '--no-owner', '--no-acl', *extras]
                    directory = live
                elif args[2] == 'clone':
                    command, directory = args[3:], clone
                else:
                    raise AssertionError('Unexpected container')
                return run(command, data=data, cluster=directory, timeout=timeout, check=check)

            monkeypatch.setattr(q.b, 'run', docker_to_local)
            base = q.schema_dump()
            original_hash = q.b.digest(base)
            sql(clone, base)
            sql(clone, b"INSERT INTO alembic_version VALUES ('time_engine_recurring_fold_20261126');")
            sources = [(root / 'migrations' / 'versions' / name).read_bytes() for name in FILES]
            for directory in (live, clone):
                sql(directory, q.ROLE_SQL.encode())
                oid = int(sql(directory, b'SELECT oid FROM pg_database WHERE datname=current_database();'))
                transaction = render(sources, 'a' * 40, oid).encode()
                sql(directory, b'BEGIN;\n' + transaction + b'\nCOMMIT;')
            lab = object.__new__(q.Lab)
            lab.pg = 'clone'
            assert q.b.digest(q.schema_dump(exclude_new=True)) == original_hash
            assert q.b.digest(lab.dump(exclude_new=True)) == original_hash
            assert q.b.digest(q.schema_dump(new_only=True)) == q.b.digest(lab.dump(new_only=True))
            assert sql(live, b'SELECT count(*) FROM "Users";').strip() == b'1'
            assert sql(live, b'SELECT version_num FROM alembic_version;').strip() == q.TARGET.encode()
        finally:
            for _, data in reversed(clusters):
                run(['pg_ctl', '-D', str(data), '-m', 'fast', '-w', 'stop'], check=False)
