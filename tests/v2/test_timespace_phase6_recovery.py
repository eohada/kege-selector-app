"""Phase VI regression tests for TimeSpace stability, reminders, history, deletes, personal workspace and multi-subject."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app import db
from app.models import (
    Enrollment,
    Lesson,
    LessonAttachment,
    LessonParticipantBan,
    PersonalCalendar,
    PersonalEvent,
    PersonalTask,
    PlannedTaskBlock,
    RecurringLessonSlot,
    ReminderDelivery,
    ReminderSchedule,
    Student,
    Tasks,
    TeacherScheduleException,
    User,
    UserNotification,
)
from app.timespace.reminder_engine import dispatch_due, process_outbox
from app.utils.timezone import parse_local_to_utc

from .conftest import login_as

UTC = timezone.utc


def _future_day_and_weekday(offset_days: int = 4) -> tuple[date, int]:
    d = (datetime.now(UTC).astimezone(ZoneInfo("Europe/Moscow")).date() + timedelta(days=offset_days))
    return d, d.weekday()


def test_recurring_update_future_deactivates_old_slot_without_duplicates(app, client, role_users):
    with app.app_context():
        db.session.add(
            Enrollment(
                student_id=role_users["student_user_id"],
                tutor_id=role_users["tutor_id"],
                subject="Математика",
                status="active",
            )
        )
        db.session.commit()

    login_as(client, role_users["tutor_id"], "tutor")
    start_day, wd = _future_day_and_weekday(3)

    created = client.post(
        "/api/schedule/recurring/create",
        json={
            "student_id": role_users["student_id"],
            "weekday": wd,
            "time_hhmm": "16:00",
            "duration": 60,
            "subject": "Информатика",
            "timezone": "Europe/Moscow",
            "start_date": start_day.isoformat(),
        },
    )
    assert created.status_code == 201, created.get_json()
    old_slot_id = created.get_json()["slot_id"]

    new_wd = (wd + 1) % 7
    updated = client.post(
        "/api/schedule/recurring/update-future",
        json={
            "slot_id": old_slot_id,
            "from_date": start_day.isoformat(),
            "new_weekday": new_wd,
            "new_time": "17:30",
            "duration": 90,
            "new_subject": "Математика",
            "new_topic": "Обновлённая серия",
        },
    )
    assert updated.status_code == 200, updated.get_json()
    new_slot_id = updated.get_json()["new_slot_id"]
    assert new_slot_id != old_slot_id

    with app.app_context():
        old_slot = db.session.get(RecurringLessonSlot, old_slot_id)
        new_slot = db.session.get(RecurringLessonSlot, new_slot_id)
        assert old_slot.is_active is False
        assert new_slot.is_active is True

    listing = client.get("/api/schedule/recurring/list")
    assert listing.status_code == 200
    active_ids = [item["slot_id"] for item in listing.get_json()["series"] if item.get("is_active", True)]
    assert old_slot_id not in active_ids
    assert new_slot_id in active_ids


def test_delete_lesson_purges_attachments_bans_and_skills(app, client, role_users):
    with app.app_context():
        lesson = Lesson(
            student_id=role_users["student_id"],
            teacher_id=role_users["tutor_id"],
            lesson_date=datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=5),
            duration=60,
            status="planned",
            subject="Информатика",
            topic="Удаление с зависимостями",
        )
        db.session.add(lesson)
        db.session.flush()

        task_row = Tasks(task_number=27, content_html="<p>Demo</p>", answer="42")
        db.session.add(task_row)
        db.session.flush()

        db.session.add(
            LessonAttachment(
                lesson_id=lesson.lesson_id,
                file_name="notes.txt",
                file_path="/tmp/notes.txt",
                file_size=12,
                target="theory",
            )
        )
        db.session.add(
            LessonParticipantBan(
                lesson_id=lesson.lesson_id,
                user_id=role_users["student_user_id"],
                banned_by_user_id=role_users["tutor_id"],
                is_active=True,
            )
        )
        db.session.commit()
        lesson_id = int(lesson.lesson_id)

    login_as(client, role_users["tutor_id"], "tutor")
    resp = client.post(f"/schedule/api/lesson/{lesson_id}/delete", json={})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["success"] is True

    with app.app_context():
        assert db.session.get(Lesson, lesson_id) is None
        assert LessonAttachment.query.filter_by(lesson_id=lesson_id).count() == 0
        assert LessonParticipantBan.query.filter_by(lesson_id=lesson_id).count() == 0


def test_reschedule_records_history_reasons_and_syncs_snoozed_reminders(app, client, role_users):
    app.config["TIMESPACE_PERSONAL_ENABLED"] = True
    app.config["TIMESPACE_REMINDERS_ENABLED"] = True
    login_as(client, role_users["tutor_id"], "tutor")

    target_day, _ = _future_day_and_weekday(4)
    start_dt = parse_local_to_utc(target_day.isoformat(), "18:00", "Europe/Moscow")

    with app.app_context():
        lesson = Lesson(
            student_id=role_users["student_id"],
            teacher_id=role_users["tutor_id"],
            lesson_date=start_dt,
            duration=60,
            status="planned",
            subject="Информатика",
            topic="История переносов",
        )
        db.session.add(lesson)
        db.session.commit()
        lesson_id = int(lesson.lesson_id)

    rem = client.post(
        "/api/timespace/reminders",
        json={
            "target_type": "lesson",
            "target_id": lesson_id,
            "title": "Подготовка к уроку",
            "rule_kind": "relative",
            "offset_minutes": 30,
            "timezone": "Europe/Moscow",
        },
    )
    assert rem.status_code == 201, rem.get_json()
    schedule_id = rem.get_json()["item"]["id"]

    with app.app_context():
        process_outbox(now=start_dt - timedelta(hours=2))
        assert ReminderDelivery.query.filter_by(schedule_id=schedule_id, status="pending").count() == 1

    new_day = target_day + timedelta(days=1)
    resched = client.post(
        f"/schedule/api/lesson/{lesson_id}/reschedule",
        json={
            "date": new_day.isoformat(),
            "time": "19:30",
            "reason": "Просьба ученика о переносе",
        },
    )
    assert resched.status_code == 200, resched.get_json()

    details = client.get(f"/api/schedule/lesson/{lesson_id}/details")
    assert details.status_code == 200
    payload = details.get_json()["lesson"]
    assert payload["created_at"]
    assert payload["is_rescheduled"] is True
    assert payload["last_reschedule_reason"] == "Просьба ученика о переносе"
    assert any(
        entry.get("action") == "reschedule_lesson"
        and entry.get("reason") == "Просьба ученика о переносе"
        and entry.get("old_date")
        and entry.get("new_date")
        for entry in (payload.get("schedule_history") or [])
    )

    with app.app_context():
        pending_after = ReminderDelivery.query.filter_by(schedule_id=schedule_id, status="pending").all()
        assert len(pending_after) == 1
        expected_due = parse_local_to_utc(new_day.isoformat(), "19:30", "Europe/Moscow") - timedelta(minutes=30)
        assert pending_after[0].not_before.replace(tzinfo=UTC) == expected_due


def test_snoozed_reminder_actually_delivers_when_due(app, client, role_users):
    app.config["TIMESPACE_PERSONAL_ENABLED"] = True
    app.config["TIMESPACE_REMINDERS_ENABLED"] = True
    login_as(client, role_users["tutor_id"], "tutor")

    due = datetime(2035, 5, 10, 14, 0, tzinfo=UTC)
    rem = client.post(
        "/api/timespace/reminders",
        json={
            "target_type": "standalone",
            "title": "Проверить ДЗ",
            "rule_kind": "absolute",
            "absolute_at": due.isoformat(),
            "timezone": "UTC",
        },
    )
    assert rem.status_code == 201, rem.get_json()
    schedule_id = rem.get_json()["item"]["id"]

    with app.app_context():
        process_outbox(now=due - timedelta(minutes=5))
        first_dispatch = dispatch_due(now=due)
        assert first_dispatch["sent"] == 1
        first_delivery = ReminderDelivery.query.filter_by(schedule_id=schedule_id, status="sent").one()
        delivery_id = first_delivery.delivery_id

    snooze = client.post(
        f"/api/timespace/reminder-deliveries/{delivery_id}/snooze",
        json={"minutes": 10},
    )
    assert snooze.status_code == 200, snooze.get_json()
    snooze_until = datetime.fromisoformat(snooze.get_json()["delivery"]["due_at"].replace("Z", "+00:00"))

    with app.app_context():
        snoozed_delivery_row = ReminderDelivery.query.filter_by(
            schedule_id=schedule_id, parent_delivery_id=delivery_id, status="pending"
        ).one()
        assert snoozed_delivery_row.not_before.replace(tzinfo=UTC) == snooze_until
        second_dispatch = dispatch_due(now=snooze_until)
        assert second_dispatch["sent"] == 1, f"Expected snoozed delivery to send, got {second_dispatch}"
        refreshed = db.session.get(ReminderDelivery, snoozed_delivery_row.delivery_id)
        assert refreshed.status == "sent"
        assert UserNotification.query.filter_by(kind="timespace_reminder").count() == 2


def test_personal_calendar_color_propagation_duplicate_and_task_block_cascade(app, client, role_users):
    app.config["TIMESPACE_PERSONAL_ENABLED"] = True
    login_as(client, role_users["tutor_id"], "tutor")

    cal = client.post(
        "/api/timespace/calendars",
        json={"name": "Личное", "color_token": "teal", "idempotency_key": "p6-cal-1"},
    )
    assert cal.status_code == 201, cal.get_json()
    cal_item = cal.get_json()["item"]

    ev = client.post(
        "/api/timespace/events",
        json={
            "calendar_id": cal_item["id"],
            "title": "Созвон с методистом",
            "temporal_kind": "interval",
            "start_local": "2035-06-10T11:00",
            "end_local": "2035-06-10T12:00",
            "timezone": "Europe/Moscow",
            "idempotency_key": "p6-ev-1",
        },
    )
    assert ev.status_code == 201, ev.get_json()
    ev_id = ev.get_json()["item"]["id"]

    # Propagate calendar color update (P01)
    cal_upd = client.patch(
        f"/api/timespace/calendars/{cal_item['id']}",
        json={"revision": cal_item["revision"], "color_token": "amber"},
    )
    assert cal_upd.status_code == 200, cal_upd.get_json()

    items_resp = client.get("/api/schedule/calendar-items?start=2035-06-10&end=2035-06-10&timezone=Europe/Moscow")
    assert items_resp.status_code == 200
    personal_ev_items = [it for it in items_resp.get_json()["items"] if it["type"] == "personal_event" and it["source"]["entity_id"] == ev_id]
    assert len(personal_ev_items) == 1
    assert personal_ev_items[0]["category"] == "amber"

    # Duplicate to offset_days=7 (P03)
    dup = client.post(
        f"/api/timespace/events/{ev_id}/duplicate",
        json={"offset_days": 7, "idempotency_key": "p6-dup-1"},
    )
    assert dup.status_code == 201, dup.get_json()
    dup_item = dup.get_json()["item"]
    assert dup_item["id"] != ev_id
    assert "2035-06-17" in dup_item["temporal"]["start_at"]

    # Task + PlannedTaskBlock cascade delete & restore (P06/P07)
    task = client.post(
        "/api/timespace/tasks",
        json={
            "title": "Подготовить разбор",
            "checklist": [{"text": "Вариант 1", "done": False}],
            "timezone": "Europe/Moscow",
            "idempotency_key": "p6-task-1",
        },
    )
    assert task.status_code == 201, task.get_json()
    task_id = task.get_json()["item"]["id"]

    blk = client.post(
        f"/api/timespace/tasks/{task_id}/blocks",
        json={
            "start_local": "2035-06-10T15:00",
            "end_local": "2035-06-10T16:00",
            "timezone": "Europe/Moscow",
            "idempotency_key": "p6-blk-1",
        },
    )
    assert blk.status_code == 201, blk.get_json()
    blk_id = blk.get_json()["id"]

    del_resp = client.delete(f"/api/timespace/task/{task_id}")
    assert del_resp.status_code == 200, del_resp.get_json()

    with app.app_context():
        assert db.session.get(PersonalTask, task_id).deleted_at is not None
        assert db.session.get(PlannedTaskBlock, blk_id).deleted_at is not None

    rest_resp = client.post(f"/api/timespace/task/{task_id}/restore", json={})
    assert rest_resp.status_code == 200, rest_resp.get_json()

    with app.app_context():
        assert db.session.get(PersonalTask, task_id).deleted_at is None
        assert db.session.get(PlannedTaskBlock, blk_id).deleted_at is None


def test_availability_exception_uses_user_timezone_and_multi_subject_lessons(app, client, role_users):
    with app.app_context():
        tutor = db.session.get(User, role_users["tutor_id"])
        tutor.timezone_iana = "Asia/Novosibirsk"
        st_user = db.session.get(User, role_users["student_user_id"])
        db.session.add_all([
            Enrollment(student_id=st_user.id, tutor_id=tutor.id, subject="Информатика", status="active"),
            Enrollment(student_id=st_user.id, tutor_id=tutor.id, subject="Математика", status="active"),
        ])
        db.session.commit()

    login_as(client, role_users["tutor_id"], "tutor")
    exc_day, _ = _future_day_and_weekday(6)
    # Create a lesson at 01:00 Asia/Novosibirsk (= 18:00Z previous UTC day) to prove local TZ conflict check runs
    early_dt = parse_local_to_utc(exc_day.isoformat(), "01:00", "Asia/Novosibirsk").strftime("%Y-%m-%dT%H:%M:%SZ")
    early_lesson = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": role_users["student_id"],
            "start_time_utc": early_dt,
            "duration": 60,
            "subject": "Информатика",
            "topic": "Ночной слот по НСК",
            "ignore_availability": True,
        },
    )
    assert early_lesson.status_code in (200, 201), early_lesson.get_json()

    conflict_exc = client.post(
        "/api/schedule/availability/exceptions/add",
        json={
            "exception_date": exc_day.isoformat(),
            "exception_type": "unavailable",
            "reason": "Отпуск тест",
        },
    )
    assert conflict_exc.status_code == 409, conflict_exc.get_json()

    exc = client.post(
        "/api/schedule/availability/exceptions/add",
        json={
            "exception_date": exc_day.isoformat(),
            "exception_type": "unavailable",
            "reason": "Отпуск тест",
            "resolution_action": "keep",
        },
    )
    assert exc.status_code in (200, 201), exc.get_json()

    with app.app_context():
        row = TeacherScheduleException.query.filter_by(
            teacher_id=role_users["tutor_id"], exception_date=exc_day
        ).first()
        assert row is not None
        assert row.exception_type == "unavailable"

    day1, _ = _future_day_and_weekday(2)
    dt1 = parse_local_to_utc(day1.isoformat(), "10:00", "Asia/Novosibirsk").strftime("%Y-%m-%dT%H:%M:%SZ")
    dt2 = parse_local_to_utc(day1.isoformat(), "12:00", "Asia/Novosibirsk").strftime("%Y-%m-%dT%H:%M:%SZ")
    l1 = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": role_users["student_id"],
            "start_time_utc": dt1,
            "duration": 60,
            "subject": "Информатика",
            "topic": "Урок по информатике",
            "ignore_availability": True,
        },
    )
    l2 = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": role_users["student_id"],
            "start_time_utc": dt2,
            "duration": 60,
            "subject": "Математика",
            "topic": "Урок по математике",
            "ignore_availability": True,
        },
    )
    assert l1.status_code in (200, 201), l1.get_json()
    assert l2.status_code in (200, 201), l2.get_json()
    with app.app_context():
        created_1 = db.session.get(Lesson, l1.get_json()["lesson_id"])
        created_2 = db.session.get(Lesson, l2.get_json()["lesson_id"])
        assert created_1.subject == "Информатика"
        assert created_2.subject == "Математика"
