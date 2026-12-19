#!/usr/bin/env python3
"""Run only reviewed tasks against the isolated Sandbox runtime."""
import importlib
import os
import sys
from urllib.parse import urlsplit


TASKS = frozenset({
    "app.tasks.code_check.check_code_task",
    "app.tasks.notifications.send_notification_task",
    "app.tasks.submissions.process_submission_task",
    "app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task",
})
TELEGRAM_TASKS = frozenset({
    "app.tasks.telegram_dispatch.telegram_notify_user_task",
    "app.tasks.telegram_workspace_digest.workspace_digest_task",
    "app.tasks.telegram_workspace_reminders.workspace_reminders_task",
})
WORKSPACE_BEAT_TASKS = frozenset({
    "app.tasks.telegram_workspace_digest.workspace_digest_task",
    "app.tasks.telegram_workspace_reminders.workspace_reminders_task",
})
PLACEHOLDER_TOKEN = "000000000:STAGING_ONLY_NO_DELIVERY"


def telegram_enabled(env):
    return env.get("TELEGRAM_ECOSYSTEM_V1_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def qualified_tasks(env):
    return TASKS | TELEGRAM_TASKS if telegram_enabled(env) else TASKS


def validate(env):
    if env.get("ENVIRONMENT") != "sandbox" or env.get("TELEGRAM_DELIVERY_DISABLED") != "1":
        raise RuntimeError("Sandbox side effects must be disabled")
    if (env.get("TELEGRAM_BOT_TOKEN") not in {None, "", PLACEHOLDER_TOKEN}
            or any(env.get(key) for key in ("TELEGRAM_DEV_BOT_TOKEN", "MAIN_BOT_TOKEN", "BOT_TOKEN",
                                            "QA_BOT_TOKEN", "TELEGRAM_TESTERS_BOT_TOKEN"))):
        raise RuntimeError("Sandbox must not contain Telegram credentials")
    db = urlsplit(env.get("DATABASE_URL", ""))
    if (db.scheme not in {"postgresql", "postgresql+psycopg2"} or db.hostname != "sandbox-db"
            or db.port not in {None, 5432} or db.path != "/boostudy_sandbox"
            or db.username != "boostudy_sandbox_runtime"):
        raise RuntimeError("Unexpected Sandbox database")
    for key, database in (("REDIS_URL", "/0"), ("SOCKETIO_MESSAGE_QUEUE", "/0"),
                          ("CELERY_BROKER_URL", "/1"), ("CELERY_RESULT_BACKEND", "/2"),
                          ("A05_BOARD_PERSIST_BROKER_URL", "/1")):
        url = urlsplit(env.get(key, ""))
        if (url.scheme != "redis" or url.hostname != "redis-sandbox-ra092" or url.port != 6379
                or url.path != database or not url.password):
            raise RuntimeError("Unexpected Sandbox Redis")


def workspace_beat_schedule(schedule):
    """Keep only the reviewed periodic tasks, with no inherited routing or arguments."""
    entries = [entry for entry in schedule.values() if entry.get("task") in WORKSPACE_BEAT_TASKS]
    if (len(entries) != len(WORKSPACE_BEAT_TASKS) or {entry["task"] for entry in entries} != WORKSPACE_BEAT_TASKS
            or any(entry.get("schedule") != 60.0 for entry in entries)):
        raise RuntimeError("Unexpected workspace Beat contract")
    return {entry["task"]: {"task": entry["task"], "schedule": 60.0} for entry in entries}


def main(*, beat=False):
    validate(os.environ)
    if beat and not telegram_enabled(os.environ):
        raise RuntimeError("Sandbox Telegram Beat is disabled")
    sys.path.insert(0, "/app")
    from celery_app import celery

    tasks = qualified_tasks(os.environ)
    for name in sorted(tasks):
        importlib.import_module(name.rsplit(".", 1)[0])
    celery.loader.import_default_modules()
    registered = celery.tasks
    if not tasks <= set(registered):
        raise RuntimeError("Sandbox task registration is incomplete")
    for name in tuple(registered):
        if name.startswith("app.") and name not in tasks:
            registered.pop(name)
    celery.conf.update(include=(), imports=())
    if beat:
        celery.conf.update(beat_schedule=workspace_beat_schedule(celery.conf.beat_schedule))
        celery.start(["beat", "--loglevel=WARNING", "--schedule=/tmp/oristera-telegram-beat-schedule",
                      "--pidfile=/tmp/oristera-telegram-beat.pid"])
        return
    celery.worker_main(["worker", "--loglevel=INFO", "--concurrency=1", "--without-gossip", "--without-mingle"])


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["telegram-beat"]):
        raise SystemExit("Usage: sandbox_baseline_worker.py [telegram-beat]")
    main(beat=bool(sys.argv[1:]))
