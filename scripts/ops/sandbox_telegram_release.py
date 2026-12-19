"""Coordinated Sandbox-only Telegram release, using the existing release lock.

The additive schema is never downgraded. The compatible bridge Web remains
available throughout, including after an interrupted release.
"""
import json
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import runpy
import time

import sandbox_baseline as b
import sandbox_telegram_qualification as q


OVERLAY = Path('/opt/boostudy-infra/ops/compose/production/docker-compose.sandbox-telegram.yml')
TRANSPORT = OVERLAY.with_name('docker-compose.sandbox-telegram-poller.yml')
BEAT = 'oristera-sandbox-telegram-beat'
POLLER = 'oristera-sandbox-telegram-poller'
EGRESS = 'oristera-sandbox-telegram-egress'
WORKER = 'oristera-sandbox-worker'
PROJECT = 'oristera-sandbox'
DOCTOR = Path('/opt/boostudy-infra/scripts/infrastructure_doctor.py')
DOCTOR_SHA = '131fc0ddc50eb606869872bbbb98ed7e1f99a9ea9c6ff68690455809977d8745'


def fail(reason):
    q.fail(reason)


class Sandbox:
    def __init__(self, state, release):
        self.state, self.release = state, release

    def save(self):
        b.save(self.state)

    def route(self):
        text = self.release.block(b.NGINX.read_text())
        matches = [port for port in self.release.SLOTS if text == self.release.route(port)]
        if len(matches) != 1:
            fail('route-changed')
        return matches[0]

    def slot_image(self, port):
        obj = self.named(self.release.SLOTS[port][1])
        if not obj:
            return None
        if (obj['Config'].get('Labels') or {}).get('com.docker.compose.project') != PROJECT:
            fail('unexpected-slot-owner')
        return obj['Image']

    def runtime(self):
        port = self.release.current(self.state)
        peer = next(p for p in self.release.SLOTS if p != port)
        images = self.state['images']
        if self.slot_image(peer) != images[self.release.SLOTS[peer][2]]:
            fail('standby-image-changed')
        worker = self.worker_image()
        if worker != images['SANDBOX_WORKER_IMAGE']:
            fail('worker-image-changed')
        self.worker_ready(False)
        return {'port': port, 'web': self.slot_image(port), 'standby': self.slot_image(peer), 'worker': worker}

    def idle(self):
        b.sandbox_idle(WORKER)

    def preflight_web(self):
        import verify_telegram_sandbox_web_env as credentials
        try:
            credentials.validate(credentials.DEFAULT_PATH)
            credentials.validate_poller(credentials.POLLER_PATH)
            web = credentials.read_values(credentials.DEFAULT_PATH, credentials.KEYS, 0)
            ids = credentials.read_values(credentials.POLLER_PATH, credentials.POLLER_KEYS, 0)
            if web['TELEGRAM_BOT_TOKEN'].partition(':')[0] != ids['TELEGRAM_SANDBOX_BOT_ID']:
                fail('test-bot-identity-mismatch')
        except (OSError, ValueError, UnicodeError):
            fail('invalid-test-bot-configuration')

    def backup(self):
        if hashlib.sha256(DOCTOR.read_bytes()).hexdigest() != DOCTOR_SHA:
            fail('backup-doctor-changed')
        doctor = runpy.run_path(str(DOCTOR))
        identity, local = doctor['inspect_latest_backup'](Path('/var/backups/boostudy/r-a09.1'), 30)
        if not identity or local.get('status') != 'pass':
            fail('backup-not-fresh')
        remote = doctor['check_offsite_upload']('boostudy-drive-backup-upload.service', identity, 30)
        if remote.get('status') != 'pass':
            fail('offsite-backup-not-verified')
        return identity

    def ensure_backup(self, transition):
        try:
            stamp = datetime.strptime(transition['backup_id'], 'r-a09.1-%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
        except (KeyError, ValueError):
            age = -1
        if not -0.1 <= age <= 30:
            transition['backup_id'] = self.backup()
            self.save()

    def absent(self, *names):
        existing = set(b.out(['docker', 'ps', '-a', '--format', '{{.Names}}']).splitlines())
        if existing.intersection(names):
            fail('unexpected-runtime')

    def proof(self, sha):
        if not b.SHA.fullmatch(sha):
            fail('invalid-revision')
        proof = self.release.private_record(q.EVIDENCE, sha)
        if (proof.get('status') != 'PASS' or proof.get('scope') != 'sandbox-only'
                or proof.get('source_revision') != sha or proof.get('rollback_revision') != q.ROLLBACK_SHA
                or any(proof.get('checks', {}).get(key) is not True for key in q.CHECKS)
                or q.image_revision(proof.get('image_id', '')) != sha
                or q.image_revision(proof.get('rollback_image_id', '')) != q.ROLLBACK_SHA):
            fail('invalid-qualification')
        return proof

    def qualify(self, sha, image, rollback_image, branch, rollback_branch):
        if self.state.get('release_transition') or self.state.get('telegram_release'):
            fail('release-transition-pending')
        self.absent(BEAT, POLLER, EGRESS)
        before = self.runtime()
        if (q.image_revision(before['web']) != q.BASE_WEB_SHA
                or q.image_revision(before['worker']) != q.BASE_WORKER_SHA):
            fail('unexpected-baseline-revision')
        self.idle()
        q.published_source(sha, branch, rollback_branch)
        q.verify_image_source(image, sha)
        q.verify_image_source(rollback_image, q.ROLLBACK_SHA)
        proof = q.qualify(sha, image, rollback_image)
        if self.runtime() != before:
            fail('runtime-changed-during-qualification')
        self.idle()
        q.save_evidence({**proof, 'runtime': before, 'branch': branch, 'rollback_branch': rollback_branch})

    def build(self, sha, branch, rollback_branch):
        if self.state.get('release_transition') or self.state.get('telegram_release'):
            fail('release-transition-pending')
        self.absent(BEAT, POLLER, EGRESS)
        self.idle()
        q.published_source(sha, branch, rollback_branch)
        images = {'image_id': q.build_image(sha), 'rollback_image_id': q.build_image(q.ROLLBACK_SHA)}
        q.save_build({'status': 'PASS', 'source_revision': sha, 'rollback_revision': q.ROLLBACK_SHA,
                      'branch': branch, 'rollback_branch': rollback_branch, **images})

    def qualify_build(self, sha, branch, rollback_branch):
        if not b.SHA.fullmatch(sha):
            fail('invalid-revision')
        record = self.release.private_record(q.BUILDS, sha)
        if (record.get('status') != 'PASS' or record.get('source_revision') != sha
                or record.get('rollback_revision') != q.ROLLBACK_SHA or record.get('branch') != branch
                or record.get('rollback_branch') != rollback_branch):
            fail('invalid-build-record')
        self.qualify(sha, record['image_id'], record['rollback_image_id'], branch, rollback_branch)

    def compose(self, telegram, transport, *args):
        # The baseline helper verifies every pinned image before Compose is used.
        b.compose('config', '--quiet')
        command = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(b.IMAGE_ENV),
                   '-f', str(b.COMPOSE)]
        if telegram:
            command += ['-f', str(OVERLAY)]
        if transport:
            command += ['-f', str(TRANSPORT)]
        b.run([*command, *args], timeout=300)

    def slot(self, port, image, telegram):
        if port == self.route() or not b.IMAGE.fullmatch(image):
            fail('unsafe-slot-replacement')
        self.slot_image(port)  # Reject a container owned by another Compose project.
        service, name, key = self.release.SLOTS[port]
        self.state['images'][key] = image
        b.pin_images(self.state)
        self.save()
        self.compose(telegram, False, '--profile', 'standby', 'up', '-d', '--no-deps', '--no-build',
                     '--pull', 'never', '--force-recreate', service)
        self.ready_slot(port, image)

    def ready_slot(self, port, image):
        if self.slot_image(port) != image:
            fail('slot-image-changed')
        b.ready(self.release.SLOTS[port][1])

    def switch(self, source, target):
        self.release.switch(source, target)
        self.release.public_ready()
        self.state['active_port'] = target
        self.save()

    def migrate(self, proof):
        live, _ = q.snapshot()
        if any(live.get(key) != proof.get(key) for key in live):
            fail('live-schema-changed')
        if b.sql(q.DATABASE, "SELECT count(*) FROM pg_roles WHERE rolname='boostudy_sandbox_migrator'") != '0':
            fail('migration-role-already-exists')
        sql = q.rendered_sql(proof['image_id'], proof['source_revision'], live['database_oid'])
        prepare = '''BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL statement_timeout='60s';
CREATE ROLE boostudy_sandbox_migrator NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT USAGE, CREATE ON SCHEMA public TO boostudy_sandbox_migrator;
GRANT REFERENCES (id) ON TABLE public."Users" TO boostudy_sandbox_migrator;
GRANT REFERENCES (student_id) ON TABLE public."Students" TO boostudy_sandbox_migrator;
GRANT SELECT, UPDATE ON TABLE public.alembic_version TO boostudy_sandbox_migrator;
'''
        b.sql(q.DATABASE, prepare.encode() + sql + b'\nCOMMIT;\n')

    def schema(self, proof):
        if b.database_oid(q.DATABASE) != proof['database_oid']:
            fail('database-identity-changed')
        revision = b.sql(q.DATABASE, 'SELECT version_num FROM alembic_version ORDER BY version_num')
        if revision == q.BASE:
            if b.digest(q.schema_dump()) != proof['schema_sha256']:
                fail('base-schema-changed')
            return 'base'
        if revision != q.TARGET:
            fail('unexpected-schema-revision')
        if (b.digest(q.schema_dump(exclude_new=True)) != proof['schema_sha256']
                or b.digest(q.schema_dump(new_only=True)) != proof['new_schema_sha256']):
            fail('expanded-schema-changed')
        return 'expanded'

    def worker_image(self):
        obj = self.worker_object()
        if not obj:
            fail('worker-missing')
        return obj['Image']

    def worker_object(self):
        obj = self.named(WORKER)
        if obj and (obj['Config'].get('Labels') or {}).get('com.docker.compose.project') != PROJECT:
            fail('unexpected-worker-owner')
        return obj

    def worker_ready(self, telegram):
        if not telegram:
            b.worker_ready()
            return
        probe = '''import logging,runpy
logging.disable(logging.CRITICAL)
from celery_app import celery
expected=runpy.run_path('/oristera/sandbox_worker.py')['qualified_tasks']({'TELEGRAM_ECOSYSTEM_V1_ENABLED':'1'})
reply=celery.control.inspect(timeout=3).registered()
assert reply and len(reply)==1
actual={name for names in reply.values() for name in names if name.startswith('app.')}
assert actual==expected
'''
        for _ in range(30):
            state = b.inspect(WORKER)
            if state['RestartCount'] or not state['State']['Running']:
                fail('worker-exited')
            result = b.run(['docker', 'exec', '-i', WORKER, 'python', '-B', '-'], data=probe.encode(),
                           check=False, timeout=15)
            if not result.returncode:
                return
            time.sleep(2)
        fail('worker-not-ready')

    def stop_worker(self):
        obj = self.worker_object()
        if not obj:
            fail('worker-missing')
        b.run(['docker', 'stop', '--time', '120', obj['Id']], timeout=135)

    def resume_worker(self, obj):
        if (obj['Config'].get('Labels') or {}).get('com.docker.compose.project') != PROJECT:
            fail('unexpected-worker-owner')
        b.run(['docker', 'start', obj['Id']])

    def worker(self, image, telegram):
        self.worker_object()
        self.state['images']['SANDBOX_WORKER_IMAGE'] = image
        b.pin_images(self.state)
        self.save()
        self.compose(telegram, False, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never',
                     '--force-recreate', 'worker')
        if self.worker_image() != image:
            fail('worker-image-changed')
        self.worker_ready(telegram)

    def named(self, name):
        result = b.run(['docker', 'inspect', name], check=False)
        return json.loads(result.stdout)[0] if not result.returncode else None

    def reconcile(self, transition):
        allowed = {transition['source']: (transition['original_web'], transition['image']),
                   transition['bridge']: (transition['original_standby'], transition['bridge_image'])}
        for port, images in allowed.items():
            actual = self.slot_image(port)
            if actual not in images:
                fail('slot-image-changed')
            self.state['images'][self.release.SLOTS[port][2]] = actual
        self.state['images']['SANDBOX_WORKER_IMAGE'] = self.worker_image()
        b.pin_images(self.state)
        self.save()

    def validate_transition(self, transition):
        for port, allowed in ((transition['source'], (transition['original_web'], transition['image'])),
                              (transition['bridge'], (transition['original_standby'], transition['bridge_image']))):
            if self.slot_image(port) not in (*allowed, None):
                fail('slot-image-changed')
        worker = self.worker_object()
        if worker and worker['Image'] not in (transition['original_worker'], transition['bridge_image'], transition['image']):
            fail('worker-image-changed')

    def managed(self, name, image):
        obj = self.named(name)
        if obj and (obj['Image'] != image or (obj['Config'].get('Labels') or {}).get(
                'com.docker.compose.project') != PROJECT):
            fail('unexpected-managed-container')
        return obj

    def start_beat(self, image):
        self.absent(BEAT)
        self.compose(True, False, '--profile', 'telegram', 'up', '-d', '--no-deps', '--no-build',
                     '--pull', 'never', 'telegram-beat')
        self.check_running(BEAT, image)
        time.sleep(3)
        self.check_running(BEAT, image)

    def check_running(self, name, image):
        obj = self.managed(name, image)
        if not obj or not obj['State']['Running'] or obj['RestartCount']:
            fail('runtime-not-running')

    def check_healthy(self, name, image):
        self.check_running(name, image)
        obj = self.managed(name, image)
        if obj['State'].get('Health', {}).get('Status') != 'healthy':
            fail('runtime-not-healthy')

    def remove(self, names, image):
        for name in names:
            obj = self.managed(name, image)
            if not obj:
                continue
            if obj['State']['Running']:
                b.run(['docker', 'stop', '--time', '120', obj['Id']], timeout=135)
            b.run(['docker', 'rm', obj['Id']])

    def transport(self, proof):
        self.absent(POLLER, EGRESS)
        script = Path(__file__).with_name('verify_telegram_sandbox_transport.py')
        b.run(['env', 'PYTHONPATH=/opt/boostudy-infra', 'python3', str(script), '--candidate-revision',
               proof['source_revision'], '--image-id', proof['image_id'], '--source-repo', str(q.SOURCE_REPO)])
        self.state['images']['SANDBOX_TELEGRAM_IMAGE'] = proof['image_id']
        b.pin_images(self.state)
        self.save()
        self.compose(True, True, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'telegram-egress')
        self.check_running(EGRESS, proof['image_id'])
        for _ in range(20):
            obj = self.managed(EGRESS, proof['image_id'])
            if obj['State'].get('Health', {}).get('Status') == 'healthy':
                break
            time.sleep(1)
        else:
            fail('egress-not-healthy')
        self.compose(True, True, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'telegram-poller')
        for _ in range(60):
            self.check_running(POLLER, proof['image_id'])
            obj = self.managed(POLLER, proof['image_id'])
            if obj['State'].get('Health', {}).get('Status') == 'healthy':
                return
            time.sleep(1)
        fail('poller-not-healthy')


class Workflow:
    def __init__(self, state, driver):
        self.state, self.d = state, driver

    def checked(self, transition):
        proof = self.d.proof(transition['sha'])
        if (proof['image_id'] != transition['image'] or proof['rollback_image_id'] != transition['bridge_image']
                or proof['database_oid'] != transition['database_oid']):
            fail('qualification-changed')
        return proof

    def stage(self, sha):
        if self.state.get('release_transition'):
            fail('release-transition-pending')
        proof = self.d.proof(sha)
        self.d.preflight_web()
        previous = self.state.get('telegram_release')
        if previous:
            if previous.get('phase') != 'rolled-back' or previous.get('sha') != sha:
                fail('release-transition-pending')
            self.checked(previous)
            if (self.d.schema(proof) != 'expanded' or self.d.route() != previous['bridge']
                    or self.d.worker_image() != previous['bridge_image']):
                fail('rollback-state-changed')
            self.d.ready_slot(previous['bridge'], previous['bridge_image'])
            self.d.worker_ready(False)
            self.d.absent(BEAT, POLLER, EGRESS)
            self.d.idle()
            t = {**previous, 'phase': 'staging-candidate'}
            self.state.pop('telegram_release')
            self.state['release_transition'] = t
            self.d.save()
            try:
                self.d.slot(t['source'], t['image'], True)
                self.d.release.smoke(t['source'], t['bridge'])
                t['phase'] = 'staged'
                self.d.save()
            except Exception:
                self.restore(t)
                raise
            return
        runtime = self.d.runtime()
        if runtime != proof.get('runtime') or self.d.schema(proof) != 'base':
            fail('qualification-input-changed')
        self.d.absent(BEAT, POLLER, EGRESS)
        self.d.idle()
        backup_id = self.d.backup()
        source = runtime['port']
        target = next(port for port in self.d.release.SLOTS if port != source)
        t = {'kind': 'telegram', 'phase': 'preparing-bridge', 'sha': sha, 'source': source, 'bridge': target,
             'image': proof['image_id'], 'bridge_image': proof['rollback_image_id'],
             'original_web': runtime['web'], 'original_standby': runtime['standby'],
             'original_worker': runtime['worker'], 'database_oid': proof['database_oid'], 'backup_id': backup_id}
        self.state['release_transition'] = t
        self.d.save()
        try:
            self.d.slot(target, t['bridge_image'], False)
            self.d.switch(source, target)
            self.d.idle()
            self.d.stop_worker()
            self.d.worker(t['bridge_image'], False)
            t['phase'] = 'migrating'
            self.d.save()
            self.d.idle()
            self.d.migrate(proof)
            if self.d.schema(proof) != 'expanded':
                fail('migration-not-applied')
            t['phase'] = 'staging-candidate'
            self.d.save()
            self.d.slot(source, t['image'], True)
            self.d.release.smoke(source, target)
            t['phase'] = 'staged'
            self.d.save()
        except Exception:
            self.restore(t)
            raise

    def publish(self):
        t = self.state.get('release_transition') or {}
        if t.get('phase') != 'staged':
            fail('not-staged')
        proof = self.checked(t)
        if self.d.schema(proof) != 'expanded' or self.d.route() != t['bridge']:
            fail('staged-state-changed')
        self.d.ready_slot(t['bridge'], t['bridge_image'])
        self.d.ready_slot(t['source'], t['image'])
        if self.d.worker_image() != t['bridge_image']:
            fail('worker-image-changed')
        self.d.worker_ready(False)
        self.d.absent(BEAT, POLLER, EGRESS)
        self.d.ensure_backup(t)
        self.d.idle()
        t['phase'] = 'publishing'
        t['candidate_worker_possible'] = True
        self.d.save()
        try:
            self.d.stop_worker()
            self.d.worker(t['image'], True)
            self.d.start_beat(t['image'])
            self.d.switch(t['bridge'], t['source'])
            self.d.release.smoke(t['source'], t['bridge'])
            t['phase'] = 'live'
            self.state['telegram_release'] = t
            self.state.pop('release_transition')
            self.d.save()
        except Exception:
            self.restore(t)
            raise

    def restore(self, t):
        proof = self.checked(t)
        schema = self.d.schema(proof)
        self.d.validate_transition(t)
        t['phase'] = 'rolling-back'
        self.state['release_transition'] = t
        self.d.save()
        if schema == 'base':
            if self.d.slot_image(t['source']) != t['original_web']:
                fail('original-web-changed')
            self.d.ready_slot(t['source'], t['original_web'])
            if self.d.route() == t['bridge']:
                self.d.switch(t['bridge'], t['source'])
            elif self.d.route() != t['source']:
                fail('route-changed')
            self.d.slot(t['bridge'], t['original_standby'], False)
            self.restore_worker(t, t['original_worker'])
            self.d.reconcile(t)
            self.state.pop('release_transition', None)
            self.d.save()
            return
        # Stop new producers before returning traffic to the compatible bridge.
        self.d.remove((POLLER, EGRESS, BEAT), t['image'])
        t.pop('transport', None)
        if self.d.route() != t['bridge']:
            if self.d.route() != t['source']:
                fail('route-changed')
            if self.d.slot_image(t['bridge']) != t['bridge_image']:
                self.d.slot(t['bridge'], t['bridge_image'], False)
            self.d.ready_slot(t['bridge'], t['bridge_image'])
            self.d.switch(t['source'], t['bridge'])
        else:
            self.d.ready_slot(t['bridge'], t['bridge_image'])
        self.restore_worker(t, t['bridge_image'])
        if self.d.slot_image(t['source']) is None:
            self.d.slot(t['source'], t['image'], True)
        self.d.reconcile(t)
        self.state['active_port'] = t['bridge']
        t['phase'] = 'rolled-back'
        self.state['telegram_release'] = t
        self.state.pop('release_transition', None)
        self.d.save()

    def restore_worker(self, t, desired):
        obj = self.d.worker_object()
        if not obj:
            fallback = t['image'] if t.get('candidate_worker_possible') else t['bridge_image']
            self.d.worker(fallback, fallback == t['image'])
            obj = self.d.worker_object()
        worker = obj['Image']
        if worker not in (t['original_worker'], t['bridge_image'], t['image']):
            fail('worker-image-changed')
        # A stopped worker is restarted with its own image before checking the queue.
        if not obj['State']['Running']:
            self.d.resume_worker(obj)
        self.d.worker_ready(worker == t['image'])
        self.d.idle()
        if worker != desired:
            self.d.stop_worker()
            self.d.worker(desired, desired == t['image'])

    def rollback(self):
        t = self.state.get('release_transition') or self.state.get('telegram_release')
        if not t:
            fail('no-telegram-release')
        if t['phase'] == 'rolled-back':
            if self.d.schema(self.checked(t)) != 'expanded' or self.d.route() != t['bridge']:
                fail('rollback-state-changed')
            return
        self.restore(t)

    def recover(self):
        t = self.state.get('release_transition')
        if t:
            self.restore(t)
            return
        t = self.state.get('telegram_release') or {}
        if t.get('transport') == 'starting':
            self.d.remove((POLLER, EGRESS), t['image'])
            t.pop('transport')
            self.d.save()

    def verify(self, sha):
        t = self.state.get('telegram_release') or self.state.get('release_transition')
        if not t or t['sha'] != sha or self.d.schema(self.checked(t)) != 'expanded':
            fail('release-not-found')
        if t['phase'] == 'live':
            if self.d.route() != t['source'] or self.d.worker_image() != t['image']:
                fail('live-state-changed')
            self.d.ready_slot(t['source'], t['image'])
            self.d.ready_slot(t['bridge'], t['bridge_image'])
            self.d.worker_ready(True)
            self.d.check_running(BEAT, t['image'])
            if t.get('transport') == 'starting':
                fail('transport-transition-pending')
            if t.get('transport') == 'active':
                self.d.check_healthy(EGRESS, t['image'])
                self.d.check_healthy(POLLER, t['image'])
            else:
                self.d.absent(POLLER, EGRESS)
        elif t['phase'] == 'staged':
            self.d.absent(BEAT, POLLER, EGRESS)
            if self.d.route() != t['bridge'] or self.d.worker_image() != t['bridge_image']:
                fail('staged-state-changed')
            self.d.ready_slot(t['source'], t['image'])
            self.d.ready_slot(t['bridge'], t['bridge_image'])
            self.d.worker_ready(False)
        elif t['phase'] == 'rolled-back':
            self.d.absent(BEAT, POLLER, EGRESS)
            if self.d.route() != t['bridge'] or self.d.worker_image() != t['bridge_image']:
                fail('rollback-state-changed')
            self.d.ready_slot(t['bridge'], t['bridge_image'])
            self.d.worker_ready(False)
        else:
            fail('release-transition-pending')
        self.d.release.public_ready()

    def transport(self):
        t = self.state.get('telegram_release') or {}
        if t.get('phase') != 'live':
            fail('release-not-live')
        self.verify(t['sha'])
        proof = self.checked(t)
        self.d.absent(POLLER, EGRESS)
        t['transport'] = 'starting'
        self.d.save()
        try:
            self.d.transport(proof)
            t['transport'] = 'active'
            self.d.save()
        except Exception:
            self.d.remove((POLLER, EGRESS), t['image'])
            t.pop('transport', None)
            self.d.save()
            raise
