"""Run the real enqueue task with synthetic data in the disposable restore only."""

import os
from pathlib import Path
import stat
import sys
from unittest.mock import patch

import psycopg2
from psycopg2 import sql
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

from test_telegram_task_outbox import load_telegram_task


def main():
    if len(sys.argv) != 5:
        raise RuntimeError("Private socket, port, pgdata and runtime role are required")
    socket, port, pgdata, role = sys.argv[1:]
    parent = Path(pgdata).parent
    if (not port.isdigit() or not str(parent).startswith("/dev/shm/boostudy-restore-drill.")
            or parent.resolve(strict=True) != parent or parent.stat().st_uid != os.getuid()
            or Path(socket) != parent / "socket" or Path(pgdata) != parent / "pgdata"
            or not stat.S_ISSOCK((Path(socket) / f".s.PGSQL.{port}").stat().st_mode)):
        raise RuntimeError("Only the private restore cluster is accepted")
    cgroup = Path("/sys/fs/cgroup") / Path(
        next(line.split(":", 2)[2].strip() for line in Path("/proc/self/cgroup").read_text().splitlines()
             if line.startswith("0::")).lstrip("/")
    )
    if (cgroup.joinpath("memory.swap.max").read_text().strip() != "0"
            or not cgroup.joinpath("memory.max").read_text().strip().isdigit()):
        raise RuntimeError("A finite memory cap with swap disabled is required")
    for name in tuple(os.environ):
        if name.startswith("PG"):
            del os.environ[name]
    common = dict(host=socket, port=int(port), dbname="boostudy_sandbox", connect_timeout=3)
    with psycopg2.connect(user="restorecheck", **common) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, current_setting('data_directory'), "
                           "current_setting('listen_addresses'), pg_is_in_recovery()")
            if cursor.fetchone() != ("boostudy_sandbox", "restorecheck", pgdata, "", False):
                raise RuntimeError("The connection is not the socket-only restore cluster")
            cursor.execute("SELECT rolcanlogin AND NOT (rolsuper OR rolcreaterole OR rolcreatedb "
                           "OR rolreplication OR rolbypassrls) FROM pg_roles WHERE rolname = %s", (role,))
            if cursor.fetchone() != (True,):
                raise RuntimeError("An unprivileged Sandbox runtime role is required")
            cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
                           "AND table_name='Users' AND is_nullable='NO' AND column_default IS NULL "
                           "AND is_identity='NO' AND is_generated='NEVER' AND column_name <> 'id'")
            required = {row[0] for row in cursor.fetchall()} | {"username", "role"}
            values = {"username": f"__oristera_rehearsal_{os.getpid()}", "role": "student",
                      "password_hash": "!disabled-rehearsal-account!",
                      "session_version": 0, "must_change_password": False,
                      "timezone_mode": "auto", "creator_bot_mode": "ADMIN"}
            if required - values.keys():
                raise RuntimeError(f"Unreviewed required Users columns: {sorted(required - values.keys())}")
            columns = sorted(required)
            statement = sql.SQL("INSERT INTO public.\"Users\" ({}) VALUES ({}) RETURNING id").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() for _ in columns),
            )
            cursor.execute(statement, [values[column] for column in columns])
            user_id = cursor.fetchone()[0]
    connection.close()

    def database_url(user):
        return URL.create("postgresql+psycopg2", username=user, database="boostudy_sandbox",
                          port=int(port), query={"host": socket})

    app, task = load_telegram_task(database_url(role))
    from core.db_models import TelegramDelivery, UserNotificationPreference, UserProfile, db
    from core import db_models

    engine = create_engine(database_url("restorecheck"))
    try:
        inspector = inspect(engine)
        for name in ("User", "Student", "Lesson", "Assignment", "Submission",
                     "SubmissionTelegramDeadlineSent", "LessonTeacherHomeworkNote",
                     "UserProfile", "UserNotificationPreference", "TelegramDelivery"):
            table = getattr(db_models, name).__table__
            actual = {column["name"] for column in inspector.get_columns(table.name)}
            missing = set(table.columns.keys()) - actual
            if missing:
                raise RuntimeError(f"Missing restored {name} columns: {sorted(missing)}")
        actual_columns = {column["name"] for column in inspect(engine).get_columns("UserProfiles")}
        missing_columns = set(UserProfile.__table__.columns.keys()) - actual_columns
        if missing_columns:
            raise RuntimeError(f"Missing restored UserProfiles columns: {sorted(missing_columns)}")
        if not inspect(engine).has_table("UserNotificationPreferences"):
            raise RuntimeError("The restored UserNotificationPreferences table is missing")
        with engine.begin() as connection:
            connection.execute(UserProfile.__table__.insert().values(
                user_id=user_id, telegram_chat_id=-9000000000000000000 + os.getpid()))
            connection.execute(UserNotificationPreference.__table__.insert().values(
                user_id=user_id, role="student", event_kind="news", is_enabled=True))
    finally:
        engine.dispose()

    import app.telegram.delivery as delivery

    with (
        patch("app.telegram.config.is_kill_switch_active", return_value=False),
        patch.object(delivery, "is_delivery_permitted", return_value=True),
        patch.object(delivery, "send_telegram_message", return_value={"ok": True}) as transport,
        patch.object(delivery, "send_telegram_photo", side_effect=AssertionError("Unexpected send")),
    ):
        with app.app_context():
            first = task.run(user_id, "Synthetic restored Sandbox test", "news")
        with app.app_context():
            row = db.session.get(TelegramDelivery, first["delivery_id"])
            if not row or row.user_id != user_id or row.status != "pending":
                raise RuntimeError("The restored Sandbox outbox did not persist the synthetic event")
            second = task.run(user_id, "Synthetic restored Sandbox test", "news")
            if first["delivery_id"] != second["delivery_id"]:
                raise RuntimeError("The restored Sandbox outbox did not deduplicate the synthetic event")
        with app.app_context():
            if delivery.claim_due_deliveries() != [first["delivery_id"]]:
                raise RuntimeError("The restored Sandbox did not claim only the synthetic event")
            if delivery.deliver_one(first["delivery_id"])["status"] != "sent" or transport.call_count != 1:
                raise RuntimeError("The restored Sandbox simulated delivery failed")
    print("Restored Sandbox Telegram: PASS (synthetic user, durable enqueue, deduplication and mocked delivery)")


if __name__ == "__main__":
    try:
        main()
    except (psycopg2.Error, SQLAlchemyError) as error:
        cause = getattr(error, "orig", error)
        detail = getattr(getattr(cause, "diag", None), "message_primary", None)
        sys.exit(f"Restored Sandbox Telegram failed: {detail or type(error).__name__}")
    except RuntimeError as error:
        sys.exit(f"Restored Sandbox Telegram failed: {error}")
