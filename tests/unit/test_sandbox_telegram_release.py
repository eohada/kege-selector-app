from copy import deepcopy
import importlib
from types import SimpleNamespace

import pytest


@pytest.fixture
def release(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts' / 'ops'))
    return importlib.import_module('sandbox_telegram_release')


class Crash(BaseException):
    pass


class FakeSandbox:
    def __init__(self, module, crash_at=None):
        self.module = module
        self.state = {'active_port': 19000}
        self.persisted = deepcopy(self.state)
        self.port = 19000
        self.slots = {19000: 'old-web', 19001: 'old-standby'}
        self.current_worker = 'old-worker'
        self.running = True
        self.revision = 'base'
        self.services = {}
        self.events = []
        self.crash_at = crash_at
        self.release = SimpleNamespace(SLOTS={19000: (), 19001: ()}, smoke=self.smoke,
                                       public_ready=lambda: None)
        self.sha = 'a' * 40
        self.record = {'source_revision': self.sha, 'image_id': 'candidate', 'rollback_image_id': 'bridge',
                       'database_oid': 123, 'runtime': self.runtime()}

    def event(self, name):
        self.events.append(name)
        if len(self.events) == self.crash_at:
            raise Crash(name)

    def save(self):
        self.persisted = deepcopy(self.state)
        self.event('save')

    def restart(self):
        self.state = deepcopy(self.persisted)
        return self.module.Workflow(self.state, self)

    def proof(self, sha):
        assert sha == self.sha
        return self.record

    def preflight_web(self):
        pass

    def backup(self):
        return 'r-a09.1-20261219T000000Z'

    def ensure_backup(self, transition):
        assert transition['backup_id'] == self.backup()

    def runtime(self):
        peer = next(p for p in self.slots if p != self.port)
        return {'port': self.port, 'web': self.slots[self.port], 'standby': self.slots[peer],
                'worker': self.current_worker}

    def route(self):
        return self.port

    def schema(self, proof):
        return self.revision

    def slot_image(self, port):
        return self.slots[port]

    def slot(self, port, image, telegram):
        assert port != self.port
        assert telegram == (image == 'candidate')
        self.slots[port] = image
        self.event('slot-' + image)

    def ready_slot(self, port, image):
        assert self.slots[port] == image

    def switch(self, source, target):
        assert self.port == source
        assert self.slots[target] in ('old-web', 'bridge', 'candidate')
        self.port = target
        self.event('switch')
        self.state['active_port'] = target
        self.save()

    def idle(self):
        assert self.running

    def absent(self, *names):
        assert not set(names) & self.services.keys()

    def migrate(self, proof):
        assert self.slots[self.port] == 'bridge' and self.current_worker == 'bridge' and self.running
        self.revision = 'expanded'
        self.event('migrate')

    def worker_image(self):
        return self.current_worker

    def worker_ready(self, telegram):
        assert self.running
        assert telegram == (self.current_worker == 'candidate')

    def stop_worker(self):
        assert self.running
        self.running = False
        self.event('stop-worker')

    def worker(self, image, telegram):
        assert telegram == (image == 'candidate')
        self.current_worker, self.running = image, True
        self.event('worker-' + image)

    def named(self, name):
        assert name == self.module.WORKER
        return {'Image': self.current_worker, 'State': {'Running': self.running}}

    def worker_object(self):
        return self.named(self.module.WORKER)

    def reconcile(self, transition):
        assert self.slots[transition['source']] in (transition['original_web'], transition['image'])
        assert self.slots[transition['bridge']] in (transition['original_standby'], transition['bridge_image'])
        self.save()

    def validate_transition(self, transition):
        assert self.current_worker in (transition['original_worker'], transition['bridge_image'], transition['image'])
        assert self.slots[transition['source']] in (transition['original_web'], transition['image'])
        assert self.slots[transition['bridge']] in (transition['original_standby'], transition['bridge_image'])

    def resume_worker(self, obj):
        self.running = True
        self.event('resume-worker')

    def start_beat(self, image):
        assert self.running and self.current_worker == image
        self.services[self.module.BEAT] = image
        self.event('beat')

    def remove(self, names, image):
        for name in names:
            if name in self.services:
                assert self.services.pop(name) == image
                self.event('remove-' + name)

    def check_running(self, name, image):
        assert self.services[name] == image

    check_healthy = check_running

    def transport(self, proof):
        for name in (self.module.EGRESS, self.module.POLLER):
            self.services[name] = proof['image_id']
            self.event('start-' + name)

    def smoke(self, port, peer):
        assert port != peer
        self.event('smoke')


def test_full_release_rollback_and_resume(release):
    driver = FakeSandbox(release)
    workflow = release.Workflow(driver.state, driver)
    workflow.stage(driver.sha)
    assert driver.port == 19001 and driver.current_worker == 'bridge' and driver.revision == 'expanded'
    workflow.verify(driver.sha)
    workflow.publish()
    workflow.verify(driver.sha)
    workflow.transport()
    workflow.verify(driver.sha)
    workflow.rollback()
    assert driver.port == 19001 and driver.current_worker == 'bridge' and driver.revision == 'expanded'
    assert not driver.services
    workflow.verify(driver.sha)
    workflow.stage(driver.sha)
    workflow.publish()
    workflow.verify(driver.sha)


def test_every_interrupted_mutation_recovers_without_downgrading_data(release):
    reference = FakeSandbox(release)

    def run(driver):
        workflow = release.Workflow(driver.state, driver)
        workflow.stage(driver.sha)
        workflow.publish()
        workflow.transport()
        workflow.rollback()

    run(reference)
    for stop in range(1, len(reference.events) + 1):
        driver = FakeSandbox(release, crash_at=stop)
        with pytest.raises(Crash):
            run(driver)
        driver.crash_at = None
        workflow = driver.restart()
        before = driver.revision
        workflow.recover()
        assert driver.revision == before
        assert driver.running
        if driver.state.get('telegram_release', {}).get('phase') == 'live':
            workflow.verify(driver.sha)
        elif driver.revision == 'expanded':
            assert driver.port == 19001 and driver.current_worker == 'bridge'
            workflow.verify(driver.sha)
        else:
            assert driver.port == 19000 and driver.current_worker == 'old-worker'
        assert not driver.state.get('release_transition')


def test_changed_schema_or_qualification_never_starts_release(release):
    driver = FakeSandbox(release)
    driver.revision = 'unknown'
    with pytest.raises(Exception):
        release.Workflow(driver.state, driver).stage(driver.sha)
    assert not driver.events and not driver.state.get('release_transition')

    driver = FakeSandbox(release)
    driver.record['runtime']['worker'] = 'another-worker'
    with pytest.raises(Exception):
        release.Workflow(driver.state, driver).stage(driver.sha)
    assert not driver.events and not driver.state.get('release_transition')


def test_unexpected_worker_is_never_stopped(release):
    driver = FakeSandbox(release)
    workflow = release.Workflow(driver.state, driver)
    workflow.stage(driver.sha)
    workflow.publish()
    driver.current_worker = 'unknown'
    before = len(driver.events)
    with pytest.raises(Exception):
        workflow.rollback()
    assert 'stop-worker' not in driver.events[before:]
    assert driver.revision == 'expanded'
