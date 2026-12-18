"""Start the isolated Sandbox worker against its own Redis broker."""
from __future__ import annotations

import importlib
import os
from urllib.parse import unquote, urlsplit


QUALIFIED_TASKS = frozenset({
    'app.tasks.code_check.check_code_task',
    'app.tasks.notifications.send_notification_task',
    'app.tasks.telegram_dispatch.telegram_notify_user_task',
    'app.tasks.telegram_deadlines.telegram_deadline_reminders_task',
    'app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task',
    'app.tasks.telegram_homework_notes.telegram_homework_notes_task',
    'app.tasks.telegram_daily_digest.telegram_daily_digest_task',
})


def _redis_url(name: str) -> str:
    value = (os.environ.get(name) or '').strip()
    parsed = urlsplit(value)
    if (
        parsed.scheme != 'redis'
        or parsed.hostname != 'redis-sandbox'
        or parsed.port != 6379
        or parsed.path != '/0'
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError(f'{name} must point to the isolated Sandbox Redis database')
    return value


def _validate_sandbox_environment() -> tuple[str, str]:
    if (os.environ.get('ORISTERA_SANDBOX_WORKER') or '').strip() != '1':
        raise RuntimeError('This entrypoint is reserved for the isolated Sandbox worker')
    if (os.environ.get('ENVIRONMENT') or '').strip().lower() != 'local':
        raise RuntimeError('Sandbox worker must use its local, non-production application mode')
    if (os.environ.get('DISABLE_BACKGROUND_WORKERS') or '').strip().lower() not in {
        '1', 'true', 'yes', 'on'
    }:
        raise RuntimeError('Sandbox worker requires background side effects to remain disabled')
    if (os.environ.get('TELEGRAM_DELIVERY_DISABLED') or '').strip().lower() not in {'1', 'true', 'yes'}:
        raise RuntimeError('Sandbox worker requires Telegram delivery to remain disabled')
    if any((os.environ.get(name) or '').strip() for name in (
        'TELEGRAM_BOT_TOKEN', 'TELEGRAM_DEV_BOT_TOKEN', 'MAIN_BOT_TOKEN', 'BOT_TOKEN',
        'QA_BOT_TOKEN', 'TELEGRAM_TESTERS_BOT_TOKEN',
    )):
        raise RuntimeError('Sandbox worker must not receive Telegram bot credentials')

    database_url = (os.environ.get('DATABASE_URL') or '').strip()
    database = urlsplit(database_url)
    database_name = unquote(database.path.lstrip('/'))
    if (
        database.scheme not in {'postgres', 'postgresql', 'postgresql+psycopg2'}
        or database.hostname != 'db'
        or database.port not in {None, 5432}
        or database_name != 'boostudy_sandbox'
    ):
        raise RuntimeError('Sandbox worker may only connect to boostudy_sandbox')

    return _redis_url('CELERY_BROKER_URL'), _redis_url('CELERY_RESULT_BACKEND')


def configure_celery():
    broker_url, result_backend = _validate_sandbox_environment()

    from celery_app import celery

    importlib.import_module('app.tasks.code_check')
    importlib.import_module('app.tasks.notifications')
    importlib.import_module('app.tasks.telegram_dispatch')
    importlib.import_module('app.tasks.telegram_deadlines')
    importlib.import_module('app.tasks.telegram_lesson_reminders')
    importlib.import_module('app.tasks.telegram_homework_notes')
    importlib.import_module('app.tasks.telegram_daily_digest')
    celery.conf.update(
        broker_url=broker_url,
        result_backend=result_backend,
        task_always_eager=False,
        task_ignore_result=True,
    )
    registered_tasks = celery.tasks
    missing = QUALIFIED_TASKS - set(registered_tasks)
    if missing:
        raise RuntimeError('Sandbox worker image is missing a qualified task')
    for task_name in tuple(registered_tasks):
        if task_name.startswith('app.') and task_name not in QUALIFIED_TASKS:
            registered_tasks.pop(task_name, None)
    celery.conf.update(include=(), imports=())
    return celery


def healthcheck() -> None:
    broker_url, _ = _validate_sandbox_environment()
    from celery import Celery

    health_app = Celery('oristera-sandbox-worker-health', broker=broker_url)
    replies = health_app.control.inspect(timeout=3).ping() or {}
    if not any(
        isinstance(reply, dict) and reply.get('ok') == 'pong'
        for reply in replies.values()
    ):
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    import sys

    arguments = sys.argv[1:] if argv is None else argv
    if arguments == ['healthcheck']:
        healthcheck()
        return
    if arguments:
        raise SystemExit('Usage: python -m app.sandbox_worker_entrypoint [healthcheck]')
    celery = configure_celery()
    celery.worker_main(['worker', '--loglevel=info', '--concurrency=1'])


if __name__ == '__main__':
    main()
