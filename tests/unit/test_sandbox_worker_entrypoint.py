import sys
from types import SimpleNamespace

import pytest

from app.sandbox_worker_entrypoint import main


def _sandbox_environment(monkeypatch):
    monkeypatch.setenv('ORISTERA_SANDBOX_WORKER', '1')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('DISABLE_BACKGROUND_WORKERS', '1')
    monkeypatch.setenv('TELEGRAM_DELIVERY_DISABLED', '1')
    for name in ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_DEV_BOT_TOKEN', 'MAIN_BOT_TOKEN', 'BOT_TOKEN',
                 'QA_BOT_TOKEN', 'TELEGRAM_TESTERS_BOT_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(
        'DATABASE_URL',
        'postgresql+psycopg2://sandbox_user:secret@db/boostudy_sandbox',
    )
    monkeypatch.setenv('CELERY_BROKER_URL', 'redis://sandbox-user:secret@redis-sandbox:6379/0')
    monkeypatch.setenv('CELERY_RESULT_BACKEND', 'redis://sandbox-user:secret@redis-sandbox:6379/0')


def test_sandbox_entrypoint_overrides_local_memory_broker(monkeypatch):
    _sandbox_environment(monkeypatch)
    monkeypatch.setattr('app.sandbox_worker_entrypoint.importlib.import_module', lambda _name: None)
    calls = []
    task_registry = {
        'celery.chain': object(),
        'app.tasks.code_check.check_code_task': object(),
        'app.tasks.notifications.send_notification_task': object(),
        'app.tasks.telegram_dispatch.telegram_notify_user_task': object(),
        'app.tasks.telegram_deadlines.telegram_deadline_reminders_task': object(),
        'app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task': object(),
        'app.tasks.telegram_homework_notes.telegram_homework_notes_task': object(),
        'app.tasks.telegram_daily_digest.telegram_daily_digest_task': object(),
        'app.tasks.telegram_broadcast.process_telegram_broadcast_batch': object(),
        'app.tasks.submissions.process_submission_task': object(),
    }
    fake_celery = SimpleNamespace(
        conf={},
        tasks=task_registry,
        worker_main=lambda argv: calls.append(argv),
    )
    monkeypatch.setitem(sys.modules, 'celery_app', SimpleNamespace(celery=fake_celery))

    main([])

    assert fake_celery.conf == {
        'broker_url': 'redis://sandbox-user:secret@redis-sandbox:6379/0',
        'result_backend': 'redis://sandbox-user:secret@redis-sandbox:6379/0',
        'task_always_eager': False,
        'task_ignore_result': True,
        'include': (),
        'imports': (),
    }
    assert set(task_registry) == {
        'celery.chain',
        'app.tasks.code_check.check_code_task',
        'app.tasks.notifications.send_notification_task',
        'app.tasks.telegram_dispatch.telegram_notify_user_task',
        'app.tasks.telegram_deadlines.telegram_deadline_reminders_task',
        'app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task',
        'app.tasks.telegram_homework_notes.telegram_homework_notes_task',
        'app.tasks.telegram_daily_digest.telegram_daily_digest_task',
    }
    assert calls == [['worker', '--loglevel=info', '--concurrency=1']]


def test_sandbox_entrypoint_fails_closed_when_qualified_task_is_missing(monkeypatch):
    _sandbox_environment(monkeypatch)
    monkeypatch.setattr('app.sandbox_worker_entrypoint.importlib.import_module', lambda _name: None)
    fake_celery = SimpleNamespace(conf={}, tasks={
        'app.tasks.code_check.check_code_task': object(),
    })
    monkeypatch.setitem(sys.modules, 'celery_app', SimpleNamespace(celery=fake_celery))

    with pytest.raises(RuntimeError, match='missing a qualified task'):
        main([])


def test_sandbox_entrypoint_healthcheck_pings_its_worker(monkeypatch):
    _sandbox_environment(monkeypatch)
    calls = []
    fake_health_app = SimpleNamespace(
        control=SimpleNamespace(
            inspect=lambda timeout: SimpleNamespace(
                ping=lambda: {'celery@sandbox': {'ok': 'pong'}} if timeout == 3 else {},
            ),
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        'celery',
        SimpleNamespace(Celery=lambda name, broker: calls.append((name, broker)) or fake_health_app),
    )

    main(['healthcheck'])
    assert calls == [('oristera-sandbox-worker-health', 'redis://sandbox-user:secret@redis-sandbox:6379/0')]


def test_sandbox_entrypoint_healthcheck_fails_without_worker_reply(monkeypatch):
    _sandbox_environment(monkeypatch)
    fake_health_app = SimpleNamespace(
        control=SimpleNamespace(inspect=lambda timeout: SimpleNamespace(ping=lambda: {})),
    )
    monkeypatch.setitem(
        sys.modules,
        'celery',
        SimpleNamespace(Celery=lambda name, broker: fake_health_app),
    )

    with pytest.raises(SystemExit) as exc_info:
        main(['healthcheck'])
    assert exc_info.value.code == 1


@pytest.mark.parametrize('database_url', [
    'postgresql://sandbox_user:secret@db/boostudy_prod',
    'postgresql://sandbox_user:secret@prod-db/boostudy_sandbox',
    'sqlite:///:memory:',
])
def test_sandbox_entrypoint_rejects_non_sandbox_database(monkeypatch, database_url):
    _sandbox_environment(monkeypatch)
    monkeypatch.setenv('DATABASE_URL', database_url)
    monkeypatch.delitem(sys.modules, 'celery_app', raising=False)

    with pytest.raises(RuntimeError, match='only connect to boostudy_sandbox'):
        main([])


def test_sandbox_entrypoint_rejects_non_sandbox_redis(monkeypatch):
    _sandbox_environment(monkeypatch)
    monkeypatch.setenv('CELERY_BROKER_URL', 'redis://production-redis:6379/0')
    monkeypatch.delitem(sys.modules, 'celery_app', raising=False)

    with pytest.raises(RuntimeError, match='isolated Sandbox Redis database'):
        main([])


@pytest.mark.parametrize('name', ['TELEGRAM_BOT_TOKEN', 'MAIN_BOT_TOKEN', 'QA_BOT_TOKEN'])
def test_sandbox_entrypoint_rejects_telegram_credentials(monkeypatch, name):
    _sandbox_environment(monkeypatch)
    monkeypatch.setenv(name, 'synthetic-token')
    with pytest.raises(RuntimeError, match='must not receive Telegram bot credentials'):
        main([])


def test_sandbox_entrypoint_requires_delivery_to_be_disabled(monkeypatch):
    _sandbox_environment(monkeypatch)
    monkeypatch.setenv('TELEGRAM_DELIVERY_DISABLED', '0')
    with pytest.raises(RuntimeError, match='delivery to remain disabled'):
        main([])
