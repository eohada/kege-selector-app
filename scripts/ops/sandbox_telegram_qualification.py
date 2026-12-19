"""Qualify immutable Telegram images on disposable, network-isolated services.

Called under the Sandbox release lock. The only live database operation is a
read-only schema dump. No application credentials or user rows enter the lab.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time

import sandbox_baseline as b


DATABASE = 'boostudy_sandbox'
BASE = 'time_engine_recurring_fold_20261126'
TARGET = 'family_comments_20261220'
ROLLBACK_SHA = '4bf5c990f5d143210f1f1da875055c2e894e2023'
BASE_WEB_SHA = 'dde785e16078cbf644cac138e27c46ade46a124d'
BASE_WORKER_SHA = '212756fa96ead34f8d941329da7a85fec43ed252'
TABLES = ('telegram_command_receipts', 'telegram_digest_preferences', 'telegram_role_preferences', 'family_learning_comments')
NEW_OBJECTS = (*TABLES, 'telegram_command_receipts_id_seq', 'telegram_digest_preferences_id_seq',
               'family_learning_comments_id_seq')
PROBE = Path(__file__).resolve().parents[1] / 'qa' / 'telegram_runtime_probe.py'
RENDERER = PROBE.with_name('render_telegram_schema.py')
CONTRACT = Path(__file__).with_name('sandbox_baseline_worker.py')
EVIDENCE = b.ROOT / 'telegram-qualified'
BUILDS = b.ROOT / 'telegram-builds'
SOURCE_REPO = Path('/opt/boostudy-release')
CHECKS = frozenset({'schema_atomic', 'existing_schema_preserved', 'candidate_web', 'rollback_web', 'personal_tasks', 'bank_isolation', 'role_persistence',
                    'five_roles', 'bot_navigation', 'beat_outbox', 'deadline_reminders', 'personal_task_reminders', 'deduplication', 'worker_restart',
                    'drained_before_rollback', 'rollback_worker'})


def fail(reason):
    raise b.Failure('telegram-' + reason)


def headroom():
    available = re.search(r'(?m)^MemAvailable:\s+(\d+) kB$', Path('/proc/meminfo').read_text())
    if not available or int(available.group(1)) < 5 * 1024 * 1024 or os.getloadavg()[0] >= 4:
        fail('insufficient-lab-headroom')
    if b.sql('boostudy_prod', 'SELECT count(*) FROM "Lessons" WHERE status IN (\'in_progress\',\'started\')') != '0':
        fail('active-production-lesson')


def image_revision(image):
    if not b.IMAGE.fullmatch(image):
        fail('invalid-image')
    identity = b.out(['docker', 'image', 'inspect', '--format',
                      '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image])
    actual, _, revision = identity.partition('|')
    if actual != image or not b.SHA.fullmatch(revision):
        fail('image-provenance')
    return revision


def published_source(candidate, branch, rollback_branch, repo=SOURCE_REPO):
    for sha, name in ((candidate, branch), (ROLLBACK_SHA, rollback_branch)):
        if (not b.SHA.fullmatch(sha) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,180}', name)
                or b.run(['git', 'check-ref-format', 'refs/heads/' + name], check=False).returncode):
            fail('invalid-source-ref')
        ref = 'refs/heads/' + name
        advertised = b.out(['git', '-C', str(repo), 'ls-remote', '--exit-code', 'origin', ref], timeout=60)
        if advertised != sha + '\t' + ref:
            fail('source-not-published')
        if b.out(['git', '-C', str(repo), 'rev-parse', '--verify', sha + '^{commit}']) != sha:
            fail('source-not-present')
    for path, relative in ((PROBE, 'scripts/qa/telegram_runtime_probe.py'),
                           (RENDERER, 'scripts/qa/render_telegram_schema.py'),
                           (CONTRACT, 'scripts/ops/sandbox_baseline_worker.py')):
        source = b.run(['git', '-C', str(repo), 'show', candidate + ':' + relative]).stdout
        if path.read_bytes() != source:
            fail('installed-qualification-source-not-candidate')


def verify_image_source(image, sha, repo=SOURCE_REPO):
    if image_revision(image) != sha:
        fail('image-revision-mismatch')
    paths = ['app', 'core', 'migrations', 'templates', 'static', 'celery_app.py', 'wsgi.py', 'requirements.txt']
    listing = b.run(['git', '-C', str(repo), 'ls-tree', '-rz', sha, '--', *paths]).stdout
    manifest = []
    for entry in listing.split(b'\0'):
        if not entry:
            continue
        meta, name = entry.split(b'\t', 1)
        mode, kind, blob = meta.decode().split()
        name = name.decode()
        parts = Path(name).parts
        if (any(part in {'uploads', '__pycache__', 'logs', 'node_modules', 'dist', 'build'}
                or part.startswith('.env') for part in parts)
                or parts[-1] == '.gitignore'
                or (name != 'requirements.txt' and name.endswith(('.md', '.txt', '.log', '.pyc', '.pyo',
                                                                  '.pyd', '.so', '.egg')))):
            continue
        if mode not in {'100644', '100755'} or kind != 'blob' or not re.fullmatch(r'[0-9a-f]{40}', blob):
            fail('unsafe-source-tree')
        manifest.append((name, blob))
    if not manifest or len(manifest) > 20000:
        fail('invalid-source-manifest')
    probe = '''import hashlib,json,pathlib,sys
root=pathlib.Path('/app')
for name,expected in json.load(sys.stdin):
    path=root/name
    if not path.is_file() or path.is_symlink(): sys.exit(1)
    actual=hashlib.sha1(b'blob '+str(path.stat().st_size).encode()+b'\\0')
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(65536),b''): actual.update(chunk)
    if actual.hexdigest()!=expected: sys.exit(1)
print('PASS')
'''
    result = b.run(['docker', 'run', '--rm', '-i', '--network', 'none', '--read-only', '--cap-drop', 'ALL',
                    '--security-opt', 'no-new-privileges', '--memory', '768m', '--memory-swap', '768m',
                    '--cpus', '1', '--entrypoint', 'python', image, '-B', '-c', probe],
                   data=json.dumps(manifest).encode(), timeout=120)
    if result.stdout.strip() != b'PASS':
        fail('image-source-mismatch')


def build_image(sha, repo=SOURCE_REPO):
    if not b.SHA.fullmatch(sha):
        fail('invalid-revision')
    tag = 'oristera-telegram-build:' + sha
    found = b.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', tag], check=False)
    if not found.returncode:
        image = found.stdout.decode().strip()
        verify_image_source(image, sha, repo)
        return image
    listing = b.run(['git', '-C', str(repo), 'ls-tree', '-r', '-z', sha]).stdout
    if any(entry.startswith((b'120000 ', b'160000 ')) for entry in listing.split(b'\0') if entry):
        fail('unsafe-build-tree')
    docker_root = b.out(['docker', 'info', '--format', '{{.DockerRootDir}}'])
    headroom()
    if (not Path(docker_root).is_absolute()
            or min(shutil.disk_usage('/var/tmp').free, shutil.disk_usage(docker_root).free) < 10 * 1024**3):
        fail('insufficient-build-headroom')
    # Never retag an existing production image or build from a mutable checkout.
    with tempfile.TemporaryDirectory(prefix='oristera-telegram-build-', dir='/var/tmp') as directory:
        archive = subprocess.Popen(['git', '-C', str(repo), 'archive', '--format=tar', sha],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            extraction = subprocess.run(['tar', '-xf', '-', '--no-same-owner', '-C', directory],
                                        stdin=archive.stdout, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=180)
        finally:
            archive.stdout.close()
            if archive.poll() is None:
                try:
                    archive.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    archive.kill()
                    archive.wait()
        if archive.returncode or extraction.returncode:
            fail('invalid-build-archive')
        b.run(['docker', 'build', '--pull=false', '--resource', 'memory=2g', '--resource', 'memory-swap=2g',
               '--resource', 'cpu-quota=50000', '--build-arg', 'BOOSTUDY_REVISION=' + sha,
               '--tag', tag, directory], timeout=1800)
    image = b.out(['docker', 'image', 'inspect', '--format', '{{.Id}}', tag])
    verify_image_source(image, sha, repo)
    return image


def save_build(record):
    BUILDS.mkdir(mode=0o700, exist_ok=True)
    info = BUILDS.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        fail('unprotected-build-directory')
    b.private(BUILDS / (record['source_revision'] + '.json'), json.dumps(record, sort_keys=True, indent=2) + '\n')


def schema_dump(exclude_new=False, new_only=False):
    if exclude_new and new_only:
        fail('conflicting-dump-filters')
    args = ['docker', 'exec', '-e', 'PGOPTIONS=-c default_transaction_read_only=on -c lock_timeout=3000',
            'boostudy-db-1', 'sh', '-c',
            'exec pg_dump -U "$POSTGRES_USER" -d boostudy_sandbox --schema-only --no-owner --no-acl '
            '--lock-wait-timeout=3s "$@"', 'sh']
    if exclude_new:
        args += [option for table in TABLES for option in
                 ('--exclude-table=public.' + table, '--exclude-table=public.' + table + '_*')]
    if new_only:
        args += ['--table=public.' + name for name in NEW_OBJECTS]
    dump = b.run(args, timeout=90).stdout
    if not dump or len(dump) > 32 * 1024 * 1024 or b'PostgreSQL database dump' not in dump[:1024]:
        fail('invalid-schema-dump')
    if re.search(rb'(?m)^(?:COPY [^\r\n]+ FROM stdin;|INSERT INTO |-- Data for Name:|SELECT pg_catalog\.setval\()', dump):
        fail('schema-dump-contains-data')
    return dump


def snapshot():
    oid = b.database_oid(DATABASE)
    revision = b.sql(DATABASE, 'SELECT version_num FROM alembic_version ORDER BY version_num')
    if not oid or revision != BASE:
        fail('unexpected-live-schema')
    dump = schema_dump()
    return {'database_oid': oid, 'schema_revision': revision, 'schema_sha256': b.digest(dump)}, dump


def rendered_sql(image, sha, oid):
    if image_revision(image) != sha or not isinstance(oid, int) or not 0 < oid < 2**32:
        fail('invalid-render-input')
    code = ('import sys;from pathlib import Path;ns={"__name__":"reviewed_renderer",'
            '"__file__":"/app/scripts/qa/render_telegram_schema.py"};'
            'exec(compile(sys.stdin.buffer.read(),ns["__file__"],"exec"),ns);'
            's=[(Path("/app/migrations/versions")/n).read_bytes() for n in ns["FILES"]];'
            'sys.stdout.write(ns["render"](s,sys.argv[1],int(sys.argv[2])))')
    result = b.run(['docker', 'run', '--rm', '-i', '--network', 'none', '--read-only', '--cap-drop', 'ALL',
                    '--security-opt', 'no-new-privileges', '--entrypoint', 'python', image,
                    '-B', '-c', code, sha, str(oid)], data=RENDERER.read_bytes(), timeout=90).stdout
    if not result or len(result) > 1024 * 1024 or not result.startswith(b'-- Candidate ' + sha.encode()):
        fail('invalid-rendered-sql')
    return result


ROLE_SQL = '''
CREATE ROLE boostudy_sandbox_migrator NOLOGIN;
CREATE ROLE boostudy_sandbox_runtime NOLOGIN;
GRANT USAGE, CREATE ON SCHEMA public TO boostudy_sandbox_migrator;
GRANT REFERENCES (id) ON TABLE public."Users" TO boostudy_sandbox_migrator;
GRANT REFERENCES (student_id) ON TABLE public."Students" TO boostudy_sandbox_migrator;
GRANT SELECT, UPDATE ON TABLE public.alembic_version TO boostudy_sandbox_migrator;
'''


class Lab:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.nonce = secrets.token_hex(12)
        self.sockets = '/tmp/telegram-qual-' + self.nonce
        self.host_sockets = self.directory / 'sockets'
        self.host_sockets.mkdir(mode=0o777)
        self.host_sockets.chmod(0o777)
        self.containers = []
        self.names = []
        self.pg = None
        self.redis = None

    def create(self, image, options, command):
        name = 'oristera-telegram-qual-' + self.nonce + '-' + str(len(self.containers))
        self.names.append(name)
        args = ['docker', 'create', '--name', name, '--label', 'oristera.telegram.qual=' + self.nonce,
                '--network', 'none', '--memory-swap', options.pop('memory'),
                '--cpus', options.pop('cpus'), '--pids-limit', '128',
                '--mount', f'type=bind,src={self.host_sockets},dst={self.sockets}']
        # Memory and swap must be capped together.
        args += ['--memory', args[args.index('--memory-swap') + 1], *options.pop('flags'), image, *command]
        identity = b.out(args)
        if not re.fullmatch(r'[0-9a-f]{64}', identity):
            fail('container-identity')
        self.containers.append(identity)
        b.run(['docker', 'start', identity])
        return identity

    def wait(self, command, attempts=120):
        for _ in range(attempts):
            if command():
                return
            time.sleep(.5)
        fail('lab-timeout')

    def start_services(self):
        pg_image = b.inspect('boostudy-db-1')['Image']
        redis_image = b.inspect('oristera-sandbox-redis')['Image']
        if not all(b.IMAGE.fullmatch(image) for image in (pg_image, redis_image)):
            fail('lab-service-image')
        self.pg = self.create(pg_image, {'memory': '1g', 'cpus': '1', 'flags': [
            '--read-only', '--tmpfs', '/var/lib/postgresql/data:rw,nosuid,size=768m',
            '--tmpfs', '/var/run/postgresql:rw,nosuid,size=16m', '--tmpfs', '/tmp:rw,nosuid,size=32m',
            '--env', 'PGDATA=/var/lib/postgresql/data', '--env', 'POSTGRES_USER=root',
            '--env', 'POSTGRES_DB=boostudy_sandbox', '--env', 'POSTGRES_HOST_AUTH_METHOD=trust']},
            ['postgres', '-c', 'listen_addresses=127.0.0.1', '-c', 'timezone=UTC', '-c',
             'unix_socket_directories=' + self.sockets, '-c', 'unix_socket_permissions=0777'])
        self.wait(lambda: b.run(['docker', 'exec', self.pg, 'pg_isready', '-h', '127.0.0.1',
                                '-U', 'root', '-d', DATABASE], check=False).returncode == 0)
        self.redis = self.create(redis_image, {'memory': '128m', 'cpus': '0.5', 'flags': [
            '--user', '0:0', '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--entrypoint', 'redis-server']}, ['--port', '0', '--unixsocket', self.sockets + '/redis.sock',
            '--unixsocketperm', '700', '--save', '', '--appendonly', 'no'])
        self.wait(lambda: b.run(['docker', 'exec', self.redis, 'redis-cli', '-s', self.sockets + '/redis.sock',
                                'ping'], check=False).returncode == 0)

    def psql(self, statement, database=DATABASE):
        return b.run(['docker', 'exec', '-i', self.pg, 'psql', '-XAtq', '-U', 'root', '-d', database,
                      '-v', 'ON_ERROR_STOP=1'], data=statement, timeout=120).stdout

    def dump(self, exclude_new=False, new_only=False):
        args = ['docker', 'exec', self.pg, 'pg_dump', '-U', 'root', '-d', DATABASE,
                '--schema-only', '--no-owner', '--no-acl']
        if exclude_new:
            args += [option for table in TABLES for option in
                     ('--exclude-table=public.' + table, '--exclude-table=public.' + table + '_*')]
        if new_only:
            args += ['--table=public.' + name for name in NEW_OBJECTS]
        return b.run(args, timeout=90).stdout

    def app_options(self):
        socket = self.sockets + '/redis.sock'
        env = {'ENVIRONMENT': 'local', 'DATABASE_URL': 'postgresql+psycopg2:///' + DATABASE + '?host=' + self.sockets,
               'REDIS_URL': 'unix://' + socket, 'CELERY_BROKER_URL': 'redis+socket://' + socket + '?virtual_host=1',
               'CELERY_RESULT_BACKEND': 'redis+socket://' + socket + '?virtual_host=2',
               'ORISTERA_TELEGRAM_QUAL_TMP': self.sockets, 'SECRET_KEY': 'qualification-only',
               'TRAINER_SHARED_SECRET': 'qualification-only', 'BOOSTUDY_SKIP_DATABASE_BOOTSTRAP': '1',
               'BOOSTUDY_BACKGROUND_WORKERS_ENABLED': '0', 'DISABLE_BACKGROUND_WORKERS': '1',
               'TELEGRAM_DELIVERY_DISABLED': '1', 'TELEGRAM_ECOSYSTEM_V1_ENABLED': '1',
               'BOOSTUDY_TIMESPACE_PERSONAL_ENABLED': '1',
               'TELEGRAM_MINI_APP_ENABLED': '1', 'TELEGRAM_MINI_APP_PILOT_ONLY': '0',
               'TELEGRAM_DEV_BOT_TOKEN': 'synthetic-telegram-token', 'PYTHON_DOTENV_DISABLED': '1',
               'ORISTERA_TELEGRAM_QUAL_WORKER_CONTRACT': '/oristera/sandbox_worker.py'}
        flags = ['--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
                 '--tmpfs', '/tmp:rw,nosuid,size=128m', '--tmpfs', '/app/instance:rw,nosuid,size=16m',
                 '--tmpfs', '/app/logs:rw,nosuid,size=32m', '--workdir', '/app',
                 '--mount', f'type=bind,src={PROBE},dst=/oristera/probe.py,readonly',
                 '--mount', f'type=bind,src={CONTRACT},dst=/oristera/sandbox_worker.py,readonly', '--entrypoint', 'python']
        for key, value in env.items():
            flags += ['--env', key + '=' + value]
        return {'memory': '768m', 'cpus': '1', 'flags': flags}

    def app(self, image, mode):
        return self.create(image, self.app_options(), ['-B', '/oristera/probe.py', mode])

    def running(self, container):
        return b.out(['docker', 'inspect', '--format', '{{.State.Running}}', container]) == 'true'

    def stop(self, container):
        b.run(['docker', 'stop', '--time', '15', container], timeout=30)

    def worker_ready(self, container, telegram):
        probe = ('import os,logging,runpy;logging.disable(logging.CRITICAL);from celery_app import celery;'
                 'w=runpy.run_path("/oristera/sandbox_worker.py");'
                 'celery.conf.update(broker_url=os.environ["CELERY_BROKER_URL"],'
                 'result_backend=os.environ["CELERY_RESULT_BACKEND"]);'
                 'r=celery.control.inspect(timeout=2).registered() or {};'
                 'actual={n for names in r.values() for n in names if n.startswith("app.")};'
                 'assert len(r)==1 and actual==set(' +
                 ('w["TASKS"]|w["TELEGRAM_TASKS"]' if telegram else 'w["TASKS"]') + ')')
        def registered():
            if not self.running(container):
                fail('lab-worker-exited')
            return b.run(['docker', 'exec', container, 'python', '-B', '-c', probe],
                         check=False, timeout=15).returncode == 0
        self.wait(registered, attempts=60)

    def probe(self, image, mode):
        container = self.app(image, mode)
        result = b.run(['docker', 'wait', container], timeout=150)
        logs = b.run(['docker', 'logs', container], check=False)
        lines = [line.removeprefix(b'TELEGRAM_QA_RESULT ') for line in logs.stdout.splitlines()
                 if line.startswith(b'TELEGRAM_QA_RESULT ')]
        if result.stdout.strip() != b'0' or len(lines) != 1:
            fail('lab-probe-' + mode)
        return json.loads(lines[0])

    def close(self):
        failed = False
        for name in reversed(self.names):
            try:
                result = b.run(['docker', 'inspect', '--format',
                                '{{index .Config.Labels "oristera.telegram.qual"}}|{{.Id}}', name],
                               check=False, timeout=30)
                if result.returncode:
                    if name in self.names[:len(self.containers)]:
                        failed = True
                    continue
                label, _, identity = result.stdout.decode().strip().partition('|')
                if label != self.nonce or not re.fullmatch(r'[0-9a-f]{64}', identity):
                    failed = True
                    continue
                if b.run(['docker', 'rm', '--force', identity], check=False, timeout=45).returncode:
                    failed = True
            except Exception:
                failed = True
        if failed:
            fail('lab-cleanup-failed')


def qualify(candidate, image, rollback_image):
    if image_revision(image) != candidate or image_revision(rollback_image) != ROLLBACK_SHA:
        fail('unexpected-revision')
    # Installed probe and contract are checked against the published source before this call.
    probe_hash = hashlib.sha256(PROBE.read_bytes()).hexdigest()
    live, dump = snapshot()
    sql = rendered_sql(image, candidate, live['database_oid'])
    # The isolated database has its own OID, so render again after restoring it.
    headroom()
    with tempfile.TemporaryDirectory(prefix='oristera-telegram-qual-', dir='/var/tmp') as directory:
        lab = Lab(directory)
        try:
            lab.start_services()
            lab.psql(dump)
            lab.psql(b"INSERT INTO public.alembic_version(version_num) VALUES ('" + BASE.encode() + b"');\n" + ROLE_SQL.encode())
            lab.probe(rollback_image, 'rollback-ready')
            oid = int(lab.psql(b'SELECT oid FROM pg_database WHERE datname=current_database();').strip())
            sql = rendered_sql(image, candidate, oid)
            original = b.digest(lab.dump())
            lab.psql(b'BEGIN;\n' + sql + b'\nCOMMIT;\n')
            if lab.psql(b'SELECT version_num FROM alembic_version;').strip() != TARGET.encode():
                fail('lab-schema-revision')
            if b.digest(lab.dump(exclude_new=True)) != original:
                fail('lab-existing-schema-changed')
            new_schema = b.digest(lab.dump(new_only=True))
            lab.probe(rollback_image, 'rollback-ready')
            result = lab.probe(image, 'candidate')
            if result.get('roles') != 5 or not all(result.get(key) for key in
                    ('parent_isolation', 'work_lifecycle', 'personal_tasks', 'bank_isolation', 'role_persistence', 'bot_navigation', 'administration', 'creator_metrics', 'deadline_reminders')):
                fail('lab-product-checks')
            lab.probe(rollback_image, 'rollback')
            worker = lab.app(image, 'worker-candidate')
            lab.worker_ready(worker, telegram=True)
            beat = lab.app(image, 'beat')
            counts = b"SELECT kind || ':' || count(*) FROM \"TelegramDeliveries\" WHERE kind IN ('workspace_digest','lesson_reminder_60','assignment_deadline_1h','personal_task_due') GROUP BY kind ORDER BY kind;"
            def outbox_ready():
                if not lab.running(worker) or not lab.running(beat):
                    fail('lab-background-exited')
                return lab.psql(counts).splitlines() == [b'assignment_deadline_1h:1', b'lesson_reminder_60:1', b'personal_task_due:1', b'workspace_digest:1']
            lab.wait(outbox_ready, attempts=100)
            time.sleep(3)
            if not outbox_ready():
                fail('lab-outbox-duplicated')
            lab.stop(beat)
            drain = ['docker', 'exec', lab.redis, 'redis-cli', '-s', lab.sockets + '/redis.sock', '-n', '1']
            def drained():
                if not lab.running(worker):
                    fail('lab-worker-exited')
                return (b.out([*drain, 'llen', 'celery']) == '0' and b.out([*drain, 'hlen', 'unacked']) == '0')
            lab.wait(drained, attempts=40)
            lab.stop(worker)
            worker = lab.app(image, 'worker-candidate')
            lab.worker_ready(worker, telegram=True)
            lab.stop(worker)
            worker = lab.app(rollback_image, 'worker-rollback')
            lab.worker_ready(worker, telegram=False)
            # Registration and a real task are checked through the broker, not just container state.
            send = ('import os;from celery_app import celery;'
                    'celery.conf.update(broker_url=os.environ["CELERY_BROKER_URL"],'
                    'result_backend=os.environ["CELERY_RESULT_BACKEND"]);'
                    'celery.send_task("app.tasks.notifications.send_notification_task",'
                    'args=[102,"QA rollback image"],ignore_result=True)')
            command = lab.app_options()
            sender = lab.create(rollback_image, command, ['-B', '-c', send])
            if b.out(['docker', 'wait', sender], timeout=60) != '0':
                fail('lab-rollback-send')
            lab.wait(lambda: lab.psql(b"SELECT count(*) FROM \"UserNotifications\" WHERE body='QA rollback image';").strip() == b'1', attempts=40)
        finally:
            lab.close()
    after, _ = snapshot()
    if after != live:
        fail('live-schema-changed-during-qualification')
    return {**live, 'status': 'PASS', 'scope': 'sandbox-only', 'source_revision': candidate,
            'image_id': image, 'rollback_image_id': rollback_image, 'rollback_revision': ROLLBACK_SHA,
            'probe_sha256': probe_hash, 'new_schema_sha256': new_schema, 'checks': dict.fromkeys(CHECKS, True),
            'qualified_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}


def save_evidence(record):
    EVIDENCE.mkdir(mode=0o700, exist_ok=True)
    info = EVIDENCE.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        fail('unprotected-evidence-directory')
    b.private(EVIDENCE / (record['source_revision'] + '.json'), json.dumps(record, sort_keys=True, indent=2) + '\n')
