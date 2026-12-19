"""Exercise the real Telegram enqueue task against the disposable Sandbox database."""

import importlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

from celery import Celery
from celery.exceptions import Retry
from flask import Flask
from sqlalchemy import text
from sqlalchemy.engine import URL


def load_telegram_task(database_url):
    root = Path(os.environ.get("ORISTERA_TEST_SOURCE_ROOT", Path(__file__).resolve().parents[2])).resolve()
    if not (root / "app/tasks/telegram_dispatch.py").is_file():
        raise RuntimeError("The tested source tree is missing the Telegram task")
    sys.path.insert(0, str(root))
    # Avoid application startup and unrelated task registration in this isolated test.
    for name, directory in (("app", root / "app"), ("app.tasks", root / "app/tasks")):
        package = ModuleType(name)
        package.__path__ = [str(directory)]
        sys.modules[name] = package
    celery_module = ModuleType("celery_app")
    celery_module.celery = Celery("outbox_test", broker="memory://")
    sys.modules["celery_app"] = celery_module

    from core.db_models import db

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)
    task = importlib.import_module("app.tasks.telegram_dispatch").telegram_notify_user_task
    return app, task


def check_periodic_events(app):
    from core.db_models import TelegramDelivery, UserNotificationPreference, db
    from app.tasks.telegram_daily_digest import telegram_daily_digest_task
    from app.tasks.telegram_lesson_reminders import send_lesson_30min_reminder
    from app.telegram.user_notify import notify_user_by_chat_id

    with app.app_context():
        db.session.add_all([
            UserNotificationPreference(user_id=1, role="student", event_kind=kind, is_enabled=True)
            for kind in ("daily_digest", "lesson_reminder")
        ])
        db.session.commit()

    student = SimpleNamespace(student_id=1, user_id=1, user=None)
    student_model, lesson_model, submission_model, assignment_model = (MagicMock() for _ in range(4))
    student_model.query.filter.return_value.all.return_value = [student]
    lesson_model.query.filter.return_value.order_by.return_value.all.return_value = []
    submission_model.query.join.return_value.filter.return_value.count.return_value = 0
    first_day = datetime(2026, 12, 14, 5, tzinfo=timezone.utc)
    with (
        patch.multiple("app.models", Student=student_model, Lesson=lesson_model,
                       Submission=submission_model, Assignment=assignment_model),
        patch("app.tasks.telegram_daily_digest.datetime", wraps=datetime) as clock,
    ):
        for day in (first_day, first_day, first_day + timedelta(days=1)):
            clock.now.return_value = day
            with app.app_context():
                result = telegram_daily_digest_task.run()
                if result != {"ok": True, "sent": 1}:
                    raise AssertionError("The synthetic daily digest was not queued")
    with app.app_context():
        keys = [row.dedupe_key for row in TelegramDelivery.query.filter(
            TelegramDelivery.kind == "daily_digest").order_by(TelegramDelivery.dedupe_key).all()]
        if keys != ["telegram:daily-digest:1:2026-12-14", "telegram:daily-digest:1:2026-12-15"]:
            raise AssertionError("Daily digests were not committed once per local date")

    lesson = SimpleNamespace(lesson_id=42, student=student, topic="Synthetic lesson",
                             lesson_date=first_day, tg_reminder_30min_sent=False)
    with patch("app.utils.subscription_access.get_effective_access_for_user", return_value=None):
        for scheduled_at, force in (
            (first_day, False), (first_day, False), (first_day + timedelta(days=1), False),
            (first_day, True), (first_day, True),
        ):
            lesson.lesson_date = scheduled_at
            lesson.tg_reminder_30min_sent = False
            with app.app_context():
                if not send_lesson_30min_reminder(lesson, force=force):
                    raise AssertionError("The synthetic lesson reminder was not queued")
    with app.app_context():
        reminders = TelegramDelivery.query.filter_by(kind="lesson_reminder").all()
        if len(reminders) != 4 or sum(row.dedupe_key.startswith("telegram:lesson-test:") for row in reminders) != 2:
            raise AssertionError("Lesson rescheduling or manual reminder deduplication failed")
        for key in ("telegram:homework-note:1", "telegram:homework-note:1", "telegram:homework-note:2"):
            if not notify_user_by_chat_id(123456, "Identical synthetic note", kind="homework_submitted", dedupe_key=key):
                raise AssertionError("The synthetic chat notification was not queued")
            db.session.commit()
        if TelegramDelivery.query.filter(TelegramDelivery.dedupe_key.like("telegram:homework-note:%")).count() != 2:
            raise AssertionError("Distinct notes were incorrectly deduplicated")


def check_periodic_tasks(app):
    from core.db_models import (
        LessonTeacherHomeworkNote, SubmissionTelegramDeadlineSent, TelegramDelivery, UserNotificationPreference, db, utc_now,
    )
    from app.tasks.telegram_deadlines import telegram_deadline_reminders_task
    from app.tasks.telegram_homework_notes import telegram_homework_notes_task
    from app.tasks.telegram_lesson_reminders import telegram_lesson_reminders_task

    with app.app_context():
        db.session.execute(text('CREATE TABLE "Submissions" (submission_id integer PRIMARY KEY)'))
        db.session.execute(text('INSERT INTO "Submissions" VALUES (1)'))
        SubmissionTelegramDeadlineSent.__table__.create(db.session.connection())
        db.session.add_all([
            UserNotificationPreference(user_id=1, role="student", event_kind=kind, is_enabled=True)
            for kind in ("assignment_deadline", "homework_submitted")
        ])
        db.session.commit()

    student = SimpleNamespace(user_id=1, user=None, name="Synthetic student")
    submission = SimpleNamespace(
        submission_id=1, student=student,
        assignment=SimpleNamespace(title="Synthetic assignment", deadline=utc_now() + timedelta(hours=24)),
    )
    lesson = SimpleNamespace(
        lesson_id=42, student=student, topic="Synthetic lesson",
        lesson_date=datetime.now(timezone.utc) + timedelta(minutes=30), tg_reminder_30min_sent=False,
    )
    note = SimpleNamespace(
        note_id=17, teacher_user_id=1, is_sent=False, homework_text="Synthetic note", lesson=lesson,
    )
    submissions, assignments, students, lessons, notes = (MagicMock() for _ in range(5))
    notes.remind_at = LessonTeacherHomeworkNote.remind_at
    submissions.query.join.return_value.join.return_value.filter.return_value.all.return_value = [submission]
    lessons.query.join.return_value.filter.return_value.all.return_value = [lesson]
    notes.query.filter.return_value.filter.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [note]
    notes.query.get.return_value = note
    with (
        patch.multiple("app.models", Submission=submissions, Assignment=assignments, Student=students,
                       Lesson=lessons, LessonTeacherHomeworkNote=notes),
        patch("app.utils.subscription_access.get_effective_access_for_user", return_value=None),
        patch("app.telegram.notification_templates.render_telegram_notification",
              return_value=("Synthetic note", None)),
    ):
        for expected in (1, 0):
            for task in (telegram_deadline_reminders_task, telegram_lesson_reminders_task, telegram_homework_notes_task):
                with app.app_context():
                    if task.run() != {"ok": True, "sent": expected}:
                        raise AssertionError(f"Synthetic periodic task failed: {task.name}")

    with app.app_context():
        keys = {row.dedupe_key for row in TelegramDelivery.query.filter(
            TelegramDelivery.dedupe_key.in_(["telegram:deadline:1:24h", "telegram:homework-note:17"])
        ).all()}
        if keys != {"telegram:deadline:1:24h", "telegram:homework-note:17"}:
            raise AssertionError("Periodic task outbox rows were not persisted")
        if SubmissionTelegramDeadlineSent.query.filter_by(submission_id=1, window_key="24h").count() != 1:
            raise AssertionError("The deadline marker was not persisted once")
        if TelegramDelivery.query.filter_by(kind="lesson_reminder").count() != 5:
            raise AssertionError("The lesson task did not persist exactly one additional reminder")


def main():
    host = os.environ.get("PGHOST", "")
    if (not host.startswith("/tmp/oristera-sandbox-outbox.") or not host.endswith("/socket")
            or os.environ.get("PGUSER") != "sandbox_migrator"
            or os.environ.get("PGDATABASE") != "boostudy_sandbox"):
        raise RuntimeError("The disposable Sandbox test database is required")

    app, task = load_telegram_task(URL.create(
        "postgresql+psycopg2", username="sandbox_migrator", database="boostudy_sandbox",
        query={"host": host},
    ))
    from core.db_models import TelegramDelivery, UserNotificationPreference, UserProfile, db, utc_now
    with app.app_context():
        db.session.execute(text('CREATE TABLE "Students" (student_id integer PRIMARY KEY)'))
        db.session.execute(text('ALTER TABLE "Users" ADD COLUMN role varchar(50) NOT NULL DEFAULT \'student\''))
        db.session.execute(text('INSERT INTO "Users" (id) VALUES (1)'))
        db.session.commit()
        UserProfile.__table__.create(db.engine)
        db.session.execute(UserProfile.__table__.insert().values(user_id=1, telegram_chat_id=123456))
        UserNotificationPreference.__table__.create(db.engine)
        db.session.execute(UserNotificationPreference.__table__.insert().values(
            user_id=1, role="student", event_kind="news", is_enabled=True))
        db.session.commit()
        from app.telegram.user_notify import is_notification_enabled_for_user
        if not is_notification_enabled_for_user(1, kind="news"):
            raise AssertionError("The synthetic notification preference was ignored")
        db.session.execute(UserNotificationPreference.__table__.update().values(is_enabled=False))
        db.session.commit()
        if is_notification_enabled_for_user(1, kind="news"):
            raise AssertionError("The synthetic notification opt-out was ignored")
        first = task.run(1, "Synthetic outbox test", "news")
    with app.app_context():
        row = TelegramDelivery.query.filter_by(delivery_id=first["delivery_id"]).one_or_none()
        if row is None or row.telegram_chat_id != 123456 or row.status != "pending":
            raise AssertionError("The task did not persist its pending outbox row")
        second = task.run(1, "Synthetic outbox test", "news")
        if first["delivery_id"] != second["delivery_id"]:
            raise AssertionError("Repeated events created duplicate deliveries")
    with app.app_context():
        with patch.object(task, "retry", side_effect=Retry("synthetic retry")) as retry:
            try:
                task.run(999, "Missing synthetic user", "news")
            except Retry:
                pass
            else:
                raise AssertionError("The task swallowed Celery's retry signal")
            retry.assert_called_once()
        if not db.session.is_active:
            raise AssertionError("The task left a failed database transaction open")

    delivery = importlib.import_module("app.telegram.delivery")
    with (
        patch("app.telegram.config.is_kill_switch_active", return_value=False),
        patch.object(delivery, "is_delivery_permitted", return_value=True),
        patch.object(delivery, "is_notification_enabled_for_user", return_value=True),
        patch.object(delivery, "_in_quiet_hours", return_value=False),
        patch.object(delivery, "send_telegram_photo", side_effect=AssertionError("Unexpected photo")),
        patch.object(delivery, "send_telegram_message", side_effect=[
            {"ok": False, "error_code": 429, "description": "synthetic rate limit"},
            {"ok": True},
            {"ok": True},
        ]) as transport,
    ):
        with app.app_context():
            if delivery.claim_due_deliveries() != [first["delivery_id"]]:
                raise AssertionError("The pending delivery was not claimed")
            if delivery.deliver_one(first["delivery_id"])["status"] != "retry":
                raise AssertionError("A rate limit did not schedule a retry")
        with app.app_context():
            row = db.session.get(TelegramDelivery, first["delivery_id"])
            if row.status != "retry" or row.attempt_count != 1:
                raise AssertionError("Retry state did not survive the worker context")
            row.next_attempt_at = utc_now() - timedelta(seconds=1)
            db.session.commit()
            if delivery.claim_due_deliveries() != [row.delivery_id]:
                raise AssertionError("The retry was not claimed")
            if delivery.deliver_one(row.delivery_id)["status"] != "sent":
                raise AssertionError("The retried delivery did not succeed")
            abandoned = task.run(1, "Synthetic interrupted delivery", "news")["delivery_id"]
            if delivery.claim_due_deliveries() != [abandoned]:
                raise AssertionError("The interrupted delivery was not claimed")
            row = db.session.get(TelegramDelivery, abandoned)
            row.processing_started_at = utc_now() - timedelta(minutes=11)
            db.session.commit()
        with app.app_context():
            if delivery.recover_stale_processing() != 1 or delivery.claim_due_deliveries() != [abandoned]:
                raise AssertionError("The interrupted delivery was not recovered")
            if delivery.deliver_one(abandoned)["status"] != "sent" or transport.call_count != 3:
                raise AssertionError("The recovered delivery did not succeed exactly once")
    check_periodic_events(app)
    check_periodic_tasks(app)
    print("Telegram task outbox: PASS (durable enqueue, event deduplication, retry and recovery; mocked transport)")


if __name__ == "__main__":
    main()
