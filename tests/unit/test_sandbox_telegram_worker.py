from types import SimpleNamespace

import pytest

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
