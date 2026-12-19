from types import SimpleNamespace
from pathlib import Path

import pytest
import yaml

from scripts.ops import sandbox_baseline_worker as worker


@pytest.fixture
def sandbox_env():
    return {
        'ENVIRONMENT': 'sandbox',
        'TELEGRAM_DELIVERY_DISABLED': '1',
        'DATABASE_URL': 'postgresql://boostudy_sandbox_runtime:synthetic@sandbox-db:5432/boostudy_sandbox',
        'REDIS_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/0',
        'SOCKETIO_MESSAGE_QUEUE': 'redis://:synthetic@redis-sandbox-ra092:6379/0',
        'CELERY_BROKER_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/1',
        'CELERY_RESULT_BACKEND': 'redis://:synthetic@redis-sandbox-ra092:6379/2',
        'A05_BOARD_PERSIST_BROKER_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/1',
    }


def test_sandbox_telegram_tasks_are_opt_in(sandbox_env, monkeypatch):
    worker.validate(sandbox_env)
    assert worker.qualified_tasks(sandbox_env) == worker.TASKS
    sandbox_env['TELEGRAM_ECOSYSTEM_V1_ENABLED'] = '1'
    worker.validate(sandbox_env)
    assert worker.qualified_tasks(sandbox_env) == worker.TASKS | worker.TELEGRAM_TASKS
    assert 'app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task' in worker.qualified_tasks(sandbox_env)
    assert not any('delivery_dispatch' in task for task in worker.qualified_tasks(sandbox_env))


@pytest.mark.parametrize('name', ['TELEGRAM_BOT_TOKEN', 'TELEGRAM_DEV_BOT_TOKEN', 'MAIN_BOT_TOKEN',
                                  'BOT_TOKEN', 'QA_BOT_TOKEN', 'TELEGRAM_TESTERS_BOT_TOKEN'])
def test_sandbox_worker_rejects_bot_credentials(sandbox_env, name):
    sandbox_env[name] = 'not-a-placeholder'
    with pytest.raises(RuntimeError, match='Telegram credentials'):
        worker.validate(sandbox_env)


def test_sandbox_worker_registers_only_qualified_tasks(sandbox_env, monkeypatch):
    sandbox_env['TELEGRAM_ECOSYSTEM_V1_ENABLED'] = '1'
    monkeypatch.setattr(worker.os, 'environ', sandbox_env)
    monkeypatch.setattr(worker.importlib, 'import_module', lambda name: None)
    registry = dict.fromkeys(worker.TASKS | worker.TELEGRAM_TASKS | {'app.tasks.unqualified.task', 'celery.chain'})
    calls = []
    celery = SimpleNamespace(tasks=registry, conf=SimpleNamespace(update=lambda **kwargs: None),
                             loader=SimpleNamespace(import_default_modules=lambda: None),
                             worker_main=lambda args: calls.append(args))
    import sys
    monkeypatch.setitem(sys.modules, 'celery_app', SimpleNamespace(celery=celery))
    worker.main()
    assert set(registry) == worker.TASKS | worker.TELEGRAM_TASKS | {'celery.chain'}
    assert len(calls) == 1


def test_sandbox_beat_keeps_only_fixed_workspace_tasks():
    tasks = sorted(worker.WORKSPACE_BEAT_TASKS)
    schedule = {str(index): {'task': task, 'schedule': 60.0, 'args': ['untrusted'],
                             'options': {'queue': 'other'}} for index, task in enumerate(tasks)}
    schedule['other'] = {'task': 'app.tasks.other', 'schedule': 1.0}
    assert worker.workspace_beat_schedule(schedule) == {
        task: {'task': task, 'schedule': 60.0} for task in tasks}
    with pytest.raises(RuntimeError, match='Beat contract'):
        worker.workspace_beat_schedule({'one': schedule['0']})
    with pytest.raises(RuntimeError, match='Beat contract'):
        worker.workspace_beat_schedule({**schedule, 'duplicate': schedule['0']})
    with pytest.raises(RuntimeError, match='Beat contract'):
        worker.workspace_beat_schedule({**schedule, '0': {'task': tasks[0], 'schedule': 5.0}})


def test_sandbox_beat_requires_opt_in_and_never_uses_bot_credentials(sandbox_env, monkeypatch):
    monkeypatch.setattr(worker.os, 'environ', sandbox_env)
    with pytest.raises(RuntimeError, match='Beat is disabled'):
        worker.main(beat=True)
    sandbox_env['TELEGRAM_ECOSYSTEM_V1_ENABLED'] = '1'
    sandbox_env['TELEGRAM_BOT_TOKEN'] = 'not-a-placeholder'
    with pytest.raises(RuntimeError, match='Telegram credentials'):
        worker.main(beat=True)


def test_sandbox_beat_starts_with_restricted_schedule(sandbox_env, monkeypatch):
    import sys

    sandbox_env['TELEGRAM_ECOSYSTEM_V1_ENABLED'] = '1'
    monkeypatch.setattr(worker.os, 'environ', sandbox_env)
    monkeypatch.setattr(worker.importlib, 'import_module', lambda name: None)
    registry = dict.fromkeys(worker.TASKS | worker.TELEGRAM_TASKS)
    schedule = {task: {'task': task, 'schedule': 60.0} for task in worker.WORKSPACE_BEAT_TASKS}
    schedule['other'] = {'task': 'app.tasks.other', 'schedule': 1.0}
    updates, starts = [], []
    conf = SimpleNamespace(beat_schedule=schedule, update=lambda **kwargs: updates.append(kwargs))
    celery = SimpleNamespace(tasks=registry, conf=conf,
        loader=SimpleNamespace(import_default_modules=lambda: None), start=lambda args: starts.append(args))
    monkeypatch.setitem(sys.modules, 'celery_app', SimpleNamespace(celery=celery))
    worker.main(beat=True)
    assert set(updates[-1]['beat_schedule']) == worker.WORKSPACE_BEAT_TASKS
    assert starts == [['beat', '--loglevel=WARNING', '--schedule=/tmp/oristera-telegram-beat-schedule',
                       '--pidfile=/tmp/oristera-telegram-beat.pid']]


def test_sandbox_beat_compose_is_opt_in_and_isolated():
    root = Path(__file__).resolve().parents[2]
    compose = yaml.safe_load((root / 'ops/compose/production/docker-compose.sandbox-baseline.yml').read_text())
    service = compose['services']['telegram-beat']
    assert service['profiles'] == ['telegram']
    assert service['image'] == compose['services']['worker']['image']
    assert service['networks'] == ['sandbox'] and 'ports' not in service
    assert service['read_only'] and service['cap_drop'] == ['ALL']
    assert service['command'][-1] == 'telegram-beat'
