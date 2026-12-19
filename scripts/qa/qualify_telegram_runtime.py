"""Qualify committed Telegram and rollback sources against a disposable schema copy.

Read a trusted schema-only pg_dump from stdin. Nothing connects to a live database.
The probe processes accept only the private PostgreSQL and Redis Unix sockets.
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

BASE = 'time_engine_recurring_fold_20261126'
REVISIONS = ('telegram_commands_20261218', 'telegram_digests_20261218', 'telegram_roles_20261219', 'family_comments_20261220')
FILES = ('telegram_command_receipts_20261218.py', 'telegram_digest_preferences_20261218.py',
         'telegram_role_preferences_20261219.py', 'family_comments_20261220.py')
TABLES = {'telegram_command_receipts', 'telegram_digest_preferences', 'telegram_role_preferences', 'family_learning_comments'}
SOURCE_PATHS = ('app', 'core', 'migrations', 'templates', 'celery_app.py', 'wsgi.py',
                'scripts/ops/sandbox_baseline_worker.py', 'scripts/ops/sandbox_telegram_poller.py',
                'scripts/ops/sandbox_telegram_egress.py')
ROOT = Path(__file__).resolve().parents[2]
PROBE = Path(__file__).with_name('telegram_runtime_probe.py').resolve()
SOURCE_BASE = 'cfd5ff60fea3668699c6e64b7406211f46e06564'


def validate_dump(dump):
    if not dump or len(dump) > 32 * 1024 * 1024 or b'PostgreSQL database dump' not in dump[:1024]:
        raise RuntimeError('Expected a bounded, trusted schema-only PostgreSQL dump')
    if re.search(rb'(?m)^(?:COPY [^\r\n]+ FROM stdin;|INSERT INTO |-- Data for Name:|'
                 rb'SELECT pg_catalog\.setval\(|\\(?!(?:un)?restrict [A-Za-z0-9]+\r?$))', dump):
        raise RuntimeError('Data or unsupported psql commands are not allowed')


def run(command, *, env, data=None, cwd=None):
    result = subprocess.run(command, input=data, capture_output=True, env=env, cwd=cwd, timeout=180)
    if result.returncode:
        raise RuntimeError(f'{Path(command[0]).name} failed ({result.returncode})')
    return result.stdout


def verify_source_scope(candidate, rollback, env):
    for sha in (candidate, rollback):
        if not re.fullmatch(r'[0-9a-f]{40}', sha):
            raise RuntimeError('A full commit SHA is required')
        run(['git', 'merge-base', '--is-ancestor', SOURCE_BASE, sha], env=env, cwd=ROOT)

    def changes(sha):
        output = run(['git', 'diff', '--no-renames', '--name-status', SOURCE_BASE, sha], env=env, cwd=ROOT)
        return [line.split('\t', 1) for line in output.decode().splitlines()]

    allowed_migrations = {'migrations/versions/' + name for name in FILES}
    candidate_changes = changes(candidate)
    migrations = set()
    for status, path in candidate_changes:
        if path.startswith('app/ai_lab/') or path == 'core/db_models.py' or re.search(r'tutor.?core', path, re.I):
            raise RuntimeError('Candidate changes protected code')
        if path.startswith('migrations/'):
            if status != 'A' or path not in allowed_migrations:
                raise RuntimeError('Candidate contains an unreviewed migration')
            migrations.add(path)
    if migrations != allowed_migrations:
        raise RuntimeError('Candidate does not contain the exact reviewed migration chain')
    if set(map(tuple, changes(rollback))) != {
            ('M', 'app/runtime_state.py'), ('M', 'tests/test_runtime_state_migrations.py')}:
        raise RuntimeError('Rollback contains changes outside the reviewed readiness fix')


def export_source(sha, destination, env):
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise RuntimeError('A full commit SHA is required')
    resolved = run(['git', 'rev-parse', '--verify', sha + '^{commit}'], env=env, cwd=ROOT).decode().strip()
    if resolved != sha:
        raise RuntimeError('Commit identity mismatch')
    listing = run(['git', 'ls-tree', '-r', sha, '--', *SOURCE_PATHS], env=env, cwd=ROOT)
    if any(line.startswith((b'120000 ', b'160000 ')) for line in listing.splitlines()):
        raise RuntimeError('Source contains a symlink or submodule')
    # Older rollback revisions may predate optional source paths.
    existing = run(['git', 'ls-tree', '--name-only', sha, '--', *SOURCE_PATHS], env=env, cwd=ROOT).decode().splitlines()
    if not existing:
        raise RuntimeError('Committed source is empty')
    destination.mkdir()
    archive = subprocess.Popen(['git', '-c', 'core.autocrlf=false', 'archive', '--format=tar', sha, '--', *existing],
                               cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        extract = subprocess.run(['tar', '-xf', '-', '--no-same-owner', '-C', str(destination)],
                                 stdin=archive.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env=env, timeout=180)
    finally:
        archive.stdout.close()
    if archive.wait(timeout=30) or extract.returncode:
        raise RuntimeError('Could not export the committed source')


def apply_migration(connection, source, filename, revision, previous):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect, text

    spec = importlib.util.spec_from_file_location('qualification_' + revision, source / 'migrations/versions' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.revision != revision or module.down_revision != previous:
        raise RuntimeError('Unexpected migration chain')
    with Operations.context(MigrationContext.configure(connection)):
        module.upgrade()
    updated = connection.execute(text('UPDATE alembic_version SET version_num=:new WHERE version_num=:old'),
                                 {'new': revision, 'old': previous})
    if updated.rowcount != 1:
        raise RuntimeError('Unexpected revision during migration')
    inspector = inspect(connection)
    table = ('telegram_command_receipts', 'telegram_digest_preferences', 'telegram_role_preferences',
             'family_learning_comments')[REVISIONS.index(revision)]
    if not any(key['referred_table'] == 'Users' for key in inspector.get_foreign_keys(table)):
        raise RuntimeError('Missing user foreign key')
    if not (inspector.get_pk_constraint(table)['constrained_columns'] if table == 'telegram_role_preferences'
            else inspector.get_unique_constraints(table)):
        raise RuntimeError('Missing uniqueness constraint')


def migrate(engine, source, after_step):
    previous = BASE
    for filename, revision in zip(FILES, REVISIONS):
        with engine.begin() as connection:
            apply_migration(connection, source, filename, revision, previous)
        after_step(revision)
        previous = revision


def rehearse_atomic_schema(database_engine, source, candidate_revision):
    """Exercise the rendered transaction and its failure paths on a disposable DB."""
    from sqlalchemy import inspect, text
    from sqlalchemy.exc import DBAPIError
    from render_telegram_schema import render

    with database_engine.begin() as connection:
        for statement in (
            'CREATE ROLE boostudy_sandbox_migrator NOLOGIN',
            'CREATE ROLE boostudy_sandbox_runtime NOLOGIN',
            'GRANT USAGE, CREATE ON SCHEMA public TO boostudy_sandbox_migrator',
            'GRANT REFERENCES (id) ON TABLE "Users" TO boostudy_sandbox_migrator',
            'GRANT REFERENCES (student_id) ON TABLE "Students" TO boostudy_sandbox_migrator',
            'GRANT SELECT, UPDATE ON TABLE alembic_version TO boostudy_sandbox_migrator',
        ):
            connection.exec_driver_sql(statement)
        oid = connection.execute(text('SELECT oid::bigint FROM pg_database WHERE datname=current_database()')).scalar_one()

    sources = [(source / 'migrations/versions' / name).read_bytes() for name in FILES]
    sql = render(sources, candidate_revision, oid)

    def expect_guard_failure(statement):
        try:
            with database_engine.begin() as connection:
                connection.exec_driver_sql(statement)
        except DBAPIError as error:
            if getattr(error.orig, 'pgcode', None) != 'P0001':
                raise
        else:
            raise RuntimeError('Unsafe schema transaction was accepted')

    expect_guard_failure(render(sources, candidate_revision, oid + 1))
    with database_engine.begin() as connection:
        connection.exec_driver_sql('GRANT UPDATE ON TABLE "Users" TO boostudy_sandbox_migrator')
    expect_guard_failure(sql)
    with database_engine.begin() as connection:
        connection.exec_driver_sql('REVOKE UPDATE ON TABLE "Users" FROM boostudy_sandbox_migrator')
        connection.exec_driver_sql('GRANT boostudy_sandbox_migrator TO boostudy_sandbox_runtime')
    expect_guard_failure(sql)
    with database_engine.begin() as connection:
        connection.exec_driver_sql('REVOKE boostudy_sandbox_migrator FROM boostudy_sandbox_runtime')
    for interrupted_revision in REVISIONS:
        marker = f"SET version_num = '{interrupted_revision}'"
        if sql.count(marker) != 1:
            raise RuntimeError('Missing migration interruption point')
        # Insert a real SQL error immediately after the corresponding migration.
        statement_end = sql.index(';', sql.index(marker)) + 1
        interrupted = sql[:statement_end] + '\nSELECT 1 / 0;\n' + sql[statement_end:]
        try:
            with database_engine.begin() as connection:
                connection.exec_driver_sql(interrupted)
        except DBAPIError as error:
            if getattr(error.orig, 'pgcode', None) != '22012':
                raise
        else:
            raise RuntimeError('Interrupted migration unexpectedly committed')
        with database_engine.connect() as connection:
            if set(inspect(connection).get_table_names()) & TABLES:
                raise RuntimeError('Interrupted migration left tables behind')
            if connection.execute(text('SELECT version_num FROM alembic_version')).scalars().all() != [BASE]:
                raise RuntimeError('Interrupted migration changed the revision')

    with database_engine.begin() as connection:
        connection.exec_driver_sql(sql)
    with database_engine.begin() as connection:
        revision = connection.execute(text('SELECT version_num FROM alembic_version')).scalars().all()
        if revision != [REVISIONS[-1]] or not TABLES <= set(inspect(connection).get_table_names()):
            raise RuntimeError('Atomic migration did not produce the expected schema')
        for table in sorted(TABLES):
            allowed = {'SELECT', 'INSERT'} | ({'UPDATE'} if table != 'telegram_command_receipts' else set())
            for privilege in ('SELECT', 'INSERT', 'UPDATE', 'DELETE'):
                granted = connection.execute(text('SELECT has_table_privilege(:role, :table, :privilege)'),
                    {'role': 'boostudy_sandbox_runtime', 'table': table, 'privilege': privilege}).scalar_one()
                if granted != (privilege in allowed):
                    raise RuntimeError('Unexpected runtime table privilege')
            if table != 'telegram_role_preferences' and not connection.execute(text('SELECT has_sequence_privilege(:role, :sequence, :privilege)'),
                    {'role': 'boostudy_sandbox_runtime', 'sequence': table + '_id_seq', 'privilege': 'USAGE'}).scalar_one():
                raise RuntimeError('Missing runtime sequence privilege')
        for role in ('boostudy_sandbox_migrator', 'boostudy_sandbox_runtime'):
            if connection.execute(text('SELECT has_table_privilege(:role, :table, :privilege)'),
                    {'role': role, 'table': '"Users"', 'privilege': 'UPDATE'}).scalar_one():
                raise RuntimeError('Unexpected user table write privilege')
        connection.exec_driver_sql('SET LOCAL ROLE boostudy_sandbox_runtime')
        for table in sorted(TABLES):
            connection.exec_driver_sql('SELECT * FROM ' + table + ' LIMIT 0')
    expect_guard_failure(sql)


def main():
    from sqlalchemy import create_engine, inspect, text
    from celery import Celery
    import redis
    from rehearse_telegram_schema import schema_hash

    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate-revision', required=True)
    parser.add_argument('--rollback-revision', required=True)
    parser.add_argument('--base-revision', required=True, choices=[BASE])
    args = parser.parse_args()
    dump = sys.stdin.buffer.read(32 * 1024 * 1024 + 1)
    validate_dump(dump)
    if os.geteuid() == 0:
        raise RuntimeError('Run the disposable PostgreSQL cluster as an unprivileged user')

    with tempfile.TemporaryDirectory(prefix='telegram-qual-', dir='/tmp') as tmp_name:
        tmp = Path(tmp_name)
        env = {'PATH': os.environ['PATH'], 'LANG': 'C.UTF-8', 'HOME': tmp_name, 'PYTHON_DOTENV_DISABLED': '1'}
        verify_source_scope(args.candidate_revision, args.rollback_revision, env)
        candidate, rollback = tmp / 'candidate', tmp / 'rollback'
        export_source(args.candidate_revision, candidate, env)
        export_source(args.rollback_revision, rollback, env)
        data, database = str(tmp / 'data'), 'telegram_qualification_test'
        run(['initdb', '-D', data, '-A', 'trust', '--no-locale', '-E', 'UTF8'], env=env)
        run(['pg_ctl', '-D', data, '-l', str(tmp / 'postgres.log'), '-o',
             f"-c listen_addresses='' -c timezone=UTC -c unix_socket_permissions=0700 -k {tmp}", '-w', 'start'], env=env)
        redis_process = None
        processes = []
        engine = None
        try:
            run(['createdb', '-h', tmp_name, database], env=env)
            run(['psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-h', tmp_name, '-d', database], env=env, data=dump)
            engine = create_engine(f'postgresql+psycopg2:///{database}?host={tmp}')
            with engine.begin() as connection:
                tables = set(inspect(connection).get_table_names())
                if connection.execute(text('SHOW timezone')).scalar_one() != 'UTC':
                    raise RuntimeError('Qualification PostgreSQL must use UTC')
                if not {'Users', 'alembic_version'} <= tables or tables & TABLES:
                    raise RuntimeError('Unexpected baseline tables')
                if connection.execute(text('SELECT count(*) FROM alembic_version')).scalar_one() != 0:
                    raise RuntimeError('The dump must not contain data')
                connection.execute(text('INSERT INTO alembic_version(version_num) VALUES (:revision)'),
                                   {'revision': args.base_revision})

            atomic_database = 'boostudy_sandbox'
            run(['createdb', '-h', tmp_name, atomic_database], env=env)
            run(['psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-h', tmp_name, '-d', atomic_database],
                env=env, data=dump)
            atomic_engine = create_engine(f'postgresql+psycopg2:///{atomic_database}?host={tmp}')
            try:
                with atomic_engine.begin() as connection:
                    connection.execute(text('INSERT INTO alembic_version(version_num) VALUES (:revision)'),
                                       {'revision': args.base_revision})
                rehearse_atomic_schema(atomic_engine, candidate, args.candidate_revision)
            finally:
                atomic_engine.dispose()

            redis_socket = str(tmp / 'redis.sock')
            redis_process = subprocess.Popen(['redis-server', '--port', '0', '--unixsocket', redis_socket,
                '--unixsocketperm', '700', '--save', '', '--appendonly', 'no', '--dir', tmp_name],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            client = redis.Redis(unix_socket_path=redis_socket)
            for _ in range(100):
                try:
                    if client.ping():
                        break
                except redis.RedisError:
                    if redis_process.poll() is not None:
                        raise RuntimeError('Disposable Redis exited') from None
                    time.sleep(.05)
            else:
                raise RuntimeError('Disposable Redis did not start')
            broker = 'redis+socket://' + redis_socket + '?virtual_host=1'
            backend = 'redis+socket://' + redis_socket + '?virtual_host=2'
            env.update(ENVIRONMENT='local', DATABASE_URL=f'postgresql+psycopg2:///{database}?host={tmp}',
                       REDIS_URL='unix://' + redis_socket, CELERY_BROKER_URL=broker, CELERY_RESULT_BACKEND=backend,
                       ORISTERA_TELEGRAM_QUAL_TMP=tmp_name, SECRET_KEY='qualification-only',
                       TRAINER_SHARED_SECRET='qualification-only', BOOSTUDY_SKIP_DATABASE_BOOTSTRAP='1',
                       BOOSTUDY_BACKGROUND_WORKERS_ENABLED='0', DISABLE_BACKGROUND_WORKERS='1',
                       TELEGRAM_DELIVERY_DISABLED='1', TELEGRAM_ECOSYSTEM_V1_ENABLED='1',
                       BOOSTUDY_TIMESPACE_PERSONAL_ENABLED='1',
                       TELEGRAM_MINI_APP_ENABLED='1', TELEGRAM_MINI_APP_PILOT_ONLY='0',
                       TELEGRAM_DEV_BOT_TOKEN='synthetic-telegram-token')

            def probe(mode, source):
                result = subprocess.run([sys.executable, '-B', str(PROBE), mode], cwd=source, env=env,
                                        capture_output=True, timeout=120)
                lines = [line for line in result.stdout.decode().splitlines() if line.startswith('TELEGRAM_QA_')]
                if result.returncode or len(lines) != 1 or not lines[0].startswith('TELEGRAM_QA_RESULT '):
                    raise RuntimeError(f'{mode} failed: {lines[-1] if lines else "no probe result"}')
                return json.loads(lines[0].removeprefix('TELEGRAM_QA_RESULT '))

            def start(mode, source):
                process = subprocess.Popen([sys.executable, '-B', str(PROBE), mode], cwd=source, env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                processes.append(process)
                return process

            def stop(process):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)

            dump_args = ['pg_dump', '-h', tmp_name, '-d', database, '--schema-only', '--no-owner', '--no-acl']
            for table in sorted(TABLES):
                dump_args.extend(['--exclude-table=public.' + table, '--exclude-table=public.' + table + '_*'])
            before = schema_hash(run(dump_args, env=env))
            migrate(engine, candidate, lambda _: probe('rollback-ready', rollback))
            with engine.connect() as connection:
                if set(inspect(connection).get_table_names()) != tables | TABLES:
                    raise RuntimeError('Migration changed unexpected tables')
            if schema_hash(run(dump_args, env=env)) != before:
                raise RuntimeError('Migration modified the existing schema')
            result = probe('candidate', candidate)
            if not all(result.get(key) for key in ('personal_tasks', 'bank_isolation', 'role_persistence', 'family_comments')):
                raise RuntimeError('Personal tasks, bank isolation or role persistence were not qualified')
            probe('rollback', rollback)

            celery = Celery('telegram-qualification', broker=broker)
            worker = start('worker-candidate', candidate)
            expected = {'app.tasks.telegram_workspace_digest.workspace_digest_task',
                        'app.tasks.telegram_workspace_reminders.workspace_reminders_task'}

            def wait_worker(process, required):
                for _ in range(60):
                    if process.poll() is not None:
                        raise RuntimeError('Qualification Worker exited')
                    replies = celery.control.inspect(timeout=1).registered() or {}
                    if len(replies) == 1:
                        tasks = {name for names in replies.values() for name in names if name.startswith('app.')}
                        if tasks == required:
                            return tasks
                    time.sleep(.5)
                raise RuntimeError('Qualification Worker did not register the expected tasks')

            spec = importlib.util.spec_from_file_location('qualified_worker_contract',
                candidate / 'scripts/ops/sandbox_baseline_worker.py')
            contract = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(contract)
            tasks = wait_worker(worker, set(contract.TASKS | contract.TELEGRAM_TASKS))
            if any('delivery_dispatch' in task for task in tasks):
                raise RuntimeError('External delivery must not be registered')
            beat = start('beat', candidate)
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                if worker.poll() is not None or beat.poll() is not None:
                    raise RuntimeError('Qualification Worker or Beat exited')
                with engine.connect() as connection:
                    counts = dict(connection.execute(text('SELECT kind, count(*) FROM "TelegramDeliveries" '
                        "WHERE kind IN ('workspace_digest','lesson_reminder_60','assignment_deadline_1h','personal_task_due') GROUP BY kind")).all())
                if counts == {'workspace_digest': 1, 'lesson_reminder_60': 1, 'assignment_deadline_1h': 1, 'personal_task_due': 1}:
                    break
                time.sleep(.25)
            else:
                raise RuntimeError('Beat did not produce the expected synthetic outbox records')
            # Run several accelerated Beat cycles to exercise deduplication.
            time.sleep(3)
            stop(beat)
            broker_client = redis.Redis(unix_socket_path=redis_socket, db=1)
            deadline = time.monotonic() + 15
            while broker_client.llen('celery') or broker_client.hlen('unacked'):
                if time.monotonic() >= deadline or worker.poll() is not None:
                    raise RuntimeError('New tasks did not drain before rollback')
                time.sleep(.25)
            stop(worker)
            if broker_client.llen('celery') or broker_client.hlen('unacked'):
                raise RuntimeError('Rollback would leave pending new tasks')

            def notify(process, marker):
                celery.send_task('app.tasks.notifications.send_notification_task', args=[102, marker], ignore_result=True)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    with engine.connect() as connection:
                        count = connection.execute(text('SELECT count(*) FROM "UserNotifications" WHERE body=:body'),
                                                   {'body': marker}).scalar_one()
                    if count == 1:
                        return
                    if process.poll() is not None:
                        raise RuntimeError('Qualification Worker exited')
                    time.sleep(.25)
                raise RuntimeError('Worker failed its synthetic notification')

            worker = start('worker-candidate', candidate)
            wait_worker(worker, set(contract.TASKS | contract.TELEGRAM_TASKS))
            notify(worker, 'QA candidate restarted')
            stop(worker)
            old_worker = start('worker-rollback', rollback)
            old_tasks = wait_worker(old_worker, set(contract.TASKS))
            if old_tasks & expected:
                raise RuntimeError('Rollback Worker unexpectedly registered new tasks')
            notify(old_worker, 'QA rollback')
            with engine.connect() as connection:
                counts = dict(connection.execute(text('SELECT kind, count(*) FROM "TelegramDeliveries" '
                    "WHERE kind IN ('workspace_digest','lesson_reminder_60','assignment_deadline_1h') GROUP BY kind")).all())
            if counts != {'workspace_digest': 1, 'lesson_reminder_60': 1, 'assignment_deadline_1h': 1}:
                raise RuntimeError('Repeated Beat cycles duplicated deliveries')
        finally:
            for process in reversed(processes):
                stop(process)
            if engine is not None:
                engine.dispose()
            if redis_process is not None:
                redis_process.terminate()
                redis_process.wait(timeout=10)
            run(['pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop'], env=env)
        print(json.dumps({'status': 'PASS', 'candidate': args.candidate_revision, 'rollback': args.rollback_revision,
            'schema_revision': REVISIONS[-1], 'existing_schema_sha256': before,
            'checks': ['all_migrations', 'atomic_schema_and_scoped_grants', 'previous_web_ready_at_each_revision', 'candidate_ready',
                       'five_roles', 'parent_isolation', 'learning_evidence', 'proof_replay', 'work_lifecycle', 'personal_tasks', 'bank_isolation', 'role_persistence', 'family_comments', 'attachment',
                       'lesson_cancel', 'bot_navigation_and_confirmation', 'administration', 'creator_metrics',
                       'beat_worker_outbox', 'deadline_reminders', 'personal_task_reminders', 'deduplication',
                       'worker_restart', 'queue_drained_before_rollback', 'rollback_worker']},
            sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'Qualification failed: {error}', file=sys.stderr)
        raise SystemExit(1) from None
