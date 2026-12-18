"""Exercise the real Telegram enqueue task against the disposable Sandbox database."""

import importlib
import os
from datetime import timedelta
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch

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
    print("Telegram task outbox: PASS (durable enqueue, deduplication, rollback, retry and recovery; mocked transport)")


if __name__ == "__main__":
    main()
