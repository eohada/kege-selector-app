"""Isolated tests for the durable, in-app TimeSpace reminder engine."""
from datetime import datetime, timedelta, timezone

import pytest

from app import db
from app.models import ReminderDelivery, ReminderSchedule, TelegramDelivery, UserNotification
from app.timespace.reminder_engine import dispatch_due, process_outbox
from app.utils.timezone import UTC

from .conftest import login_as


def _enable(app):
    app.config["TIMESPACE_PERSONAL_ENABLED"] = True
    app.config["TIMESPACE_REMINDERS_ENABLED"] = True


def test_reminder_source_links_can_be_built_without_request_context(app):
    from flask import url_for

    from app.timespace.reminder_sources import _route_url

    with app.app_context():
        background_urls = (
            _route_url("lessons.lesson_view", lesson_id=123),
            _route_url("assignments.submission_view", submission_id=456),
        )
    with app.test_request_context():
        request_urls = (
            url_for("lessons.lesson_view", lesson_id=123),
            url_for("assignments.submission_view", submission_id=456),
        )
    assert background_urls == request_urls


def test_standalone_absolute_reminder_is_durable_in_app_and_snooze_is_idempotent(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    due = datetime(2035, 4, 5, 12, 0, tzinfo=UTC)
    created = client.post("/api/timespace/reminders", json={
        "target_type": "standalone", "title": "Позвонить преподавателю",
        "rule_kind": "absolute", "absolute_at": due.isoformat(), "timezone": "UTC",
    })
    assert created.status_code == 201, created.get_json()
    schedule = created.get_json()["item"]
    assert client.get("/api/timespace/reminders").get_json()["items"][0]["id"] == schedule["id"]
    calendar_items = client.get("/api/schedule/calendar-items?start=2035-04-05&end=2035-04-05&timezone=UTC").get_json()["items"]
    assert any(item["type"] == "personal_reminder" and item["source"]["entity_id"] == schedule["id"] for item in calendar_items)

    with app.app_context():
        assert process_outbox(now=due - timedelta(minutes=1))["processed"] == 1
        delivery = ReminderDelivery.query.filter_by(schedule_id=schedule["id"], status="pending").one()
        assert delivery.not_before.replace(tzinfo=UTC) == due
        result = dispatch_due(now=due)
        assert result["sent"] == 1
        delivery_id = delivery.delivery_id
        notification_id = delivery.notification_id
        notification = db.session.get(UserNotification, notification_id)
        assert notification.kind == "timespace_reminder"
        assert notification.telegram_sent is False
        assert TelegramDelivery.query.filter_by(notification_id=notification_id).count() == 0

    pref = client.get("/api/timespace/reminder-preferences").get_json()["item"]
    changed_prefs = client.put("/api/timespace/reminder-preferences", json={
        "revision": pref["revision"], "in_app_enabled": True, "quiet_hours_enabled": False,
        "timezone": "UTC",
    })
    assert changed_prefs.status_code == 200, changed_prefs.get_json()
    with app.app_context():
        process_outbox(now=due + timedelta(minutes=1))
        assert ReminderDelivery.query.filter_by(schedule_id=schedule["id"]).count() == 1
        assert UserNotification.query.filter_by(kind="timespace_reminder").count() == 1

    response = client.get("/api/timespace/reminder-notifications")
    assert response.status_code == 200
    notification = response.get_json()["items"][0]
    assert notification["delivery_id"] == delivery_id
    assert client.post(f"/api/timespace/reminder-notifications/{notification['id']}/read").status_code == 200

    first = client.post(f"/api/timespace/reminder-deliveries/{delivery_id}/snooze", json={"minutes": 15})
    second = client.post(f"/api/timespace/reminder-deliveries/{delivery_id}/snooze", json={"minutes": 30})
    assert first.status_code == second.status_code == 200
    assert first.get_json()["delivery"]["id"] == second.get_json()["delivery"]["id"]


def test_owner_scope_revision_and_quiet_hours_are_enforced(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    created = client.post("/api/timespace/reminders", json={
        "target_type": "standalone", "title": "Проверить список",
        "rule_kind": "absolute", "absolute_at": "2035-04-05T12:00:00Z", "timezone": "UTC",
    })
    schedule = created.get_json()["item"]
    prefs = client.put("/api/timespace/reminder-preferences", json={
        "in_app_enabled": True, "quiet_hours_enabled": True,
        "quiet_start": "23:00", "quiet_end": "08:00", "timezone": "Asia/Novosibirsk", "revision": 0,
    })
    assert prefs.status_code == 200, prefs.get_json()
    assert prefs.get_json()["item"]["quiet_start"] == "23:00"

    stale = client.patch(f"/api/timespace/reminders/{schedule['id']}", json={"revision": schedule["revision"] + 1, "is_active": False})
    assert stale.status_code == 409
    updated = client.patch(f"/api/timespace/reminders/{schedule['id']}", json={"revision": schedule["revision"], "is_active": False})
    assert updated.status_code == 200, updated.get_json()
    assert updated.get_json()["item"]["is_active"] is False

    other_user = role_users["tutor_id"]
    login_as(client, other_user, "tutor")
    assert client.get("/api/timespace/reminders").get_json()["items"] == []
    assert client.patch(f"/api/timespace/reminders/{schedule['id']}", json={"revision": 1, "is_active": True}).status_code == 404
    assert client.get("/api/timespace/reminder-notifications").get_json()["items"] == []


def test_create_idempotency_rejects_key_reuse_with_a_different_rule(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    payload = {"target_type": "standalone", "title": "Купить тетрадь", "rule_kind": "absolute",
               "absolute_at": "2035-04-05T12:00:00Z", "timezone": "UTC"}
    headers = {"Idempotency-Key": "timespace-reminder-idempotency-1"}
    first = client.post("/api/timespace/reminders", json=payload, headers=headers)
    replay = client.post("/api/timespace/reminders", json=payload, headers=headers)
    changed = client.post("/api/timespace/reminders", json={**payload, "title": "Другой план"}, headers=headers)
    assert first.status_code == 201
    assert replay.status_code == 200 and replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["item"]["id"] == first.get_json()["item"]["id"]
    assert changed.status_code == 409


def test_quiet_hours_cross_midnight_and_dst_wall_time_resolution(app):
    from app.models import TimeSpaceReminderPreference
    from app.timespace.reminder_engine import _inside_quiet, _wall_time

    preference = TimeSpaceReminderPreference(
        owner_user_id=1, quiet_hours_enabled=True, quiet_start=datetime.strptime("23:00", "%H:%M").time(),
        quiet_end=datetime.strptime("08:00", "%H:%M").time(), timezone_name="Asia/Novosibirsk",
    )
    due = datetime(2035, 4, 5, 17, 30, tzinfo=UTC)  # 00:30 next day local
    assert _inside_quiet(due, preference) == datetime(2035, 4, 6, 1, 0, tzinfo=UTC)  # 08:00 local
    assert _wall_time(datetime(2025, 3, 30).date(), datetime.strptime("02:30", "%H:%M").time(), "Europe/Berlin") is None
    first_fold = _wall_time(datetime(2025, 10, 26).date(), datetime.strptime("02:30", "%H:%M").time(), "Europe/Berlin")
    assert first_fold == datetime(2025, 10, 26, 0, 30, tzinfo=UTC)


def test_deadline_point_reminder_is_distinct_from_a_late_pre_deadline_notice():
    from types import SimpleNamespace

    from app.timespace.reminder_engine import _source_is_stale
    from app.timespace.reminder_sources import SourceOccurrence

    deadline = datetime(2035, 4, 5, 12, 0, tzinfo=UTC)
    schedule = SimpleNamespace(
        is_active=True, deleted_at=None, rule_kind="relative", relative_anchor="deadline",
        offset_seconds=0, target_type="homework_deadline",
    )
    source = SourceOccurrence("assignment:42", "Synthetic assignment", "UTC", deadline_at=deadline)

    assert _source_is_stale(schedule, source, deadline, deadline) is None
    assert _source_is_stale(schedule, source, deadline + timedelta(minutes=6), deadline) == "skipped"
    assert _source_is_stale(schedule, source, deadline, deadline - timedelta(minutes=30)) == "skipped"


def test_standalone_repeat_count_month_end_and_dst_gap_are_bounded():
    from types import SimpleNamespace

    from app.timespace.reminder_engine import _standalone_repeats

    monthly = SimpleNamespace(
        absolute_at=datetime(2035, 1, 31, 9, 0, tzinfo=UTC), timezone_name="UTC",
        repeat_rule={"frequency": "monthly", "interval": 1, "month_day": "last", "count": 3},
        title="Month end",
    )
    month_occurrences = _standalone_repeats(
        monthly, datetime(2035, 1, 31, 8, 59, tzinfo=UTC), datetime(2035, 4, 5, 0, 0, tzinfo=UTC),
    )
    assert [row[0][:10] for row in month_occurrences] == ["2035-01-31", "2035-02-28", "2035-03-31"]

    dst_series = SimpleNamespace(
        absolute_at=datetime(2025, 3, 23, 1, 30, tzinfo=UTC), timezone_name="Europe/Berlin",
        repeat_rule={"frequency": "weekly", "interval": 1, "weekdays": [6]}, title="Sunday after DST",
    )
    dst_occurrences = _standalone_repeats(
        dst_series, datetime(2025, 3, 29, 12, 0, tzinfo=UTC), datetime(2025, 4, 10, 0, 0, tzinfo=UTC),
    )
    assert [row[0][:10] for row in dst_occurrences] == ["2025-04-06"]


def test_reminder_routes_reject_impersonation_and_worker_flag_is_off_by_default(app, client, role_users, monkeypatch):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    with client.session_transaction() as user_session:
        user_session["impersonator_id"] = role_users["tutor_id"]
    assert client.get("/api/timespace/reminders").status_code == 403

    from celery_app import make_celery
    monkeypatch.delenv("TIMESPACE_REMINDERS_WORKER_ENABLED", raising=False)
    celery = make_celery(app)
    assert "timespace-reminders" not in celery.conf.beat_schedule
    monkeypatch.setenv("TIMESPACE_REMINDERS_WORKER_ENABLED", "1")
    enabled_celery = make_celery(app)
    assert enabled_celery.conf.beat_schedule["timespace-reminders"]["schedule"] == 15.0


def test_event_move_replans_relative_delivery_and_calendar_projection_is_owner_scoped(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    event_response = client.post("/api/timespace/events", json={
        "title": "Подготовка к пробнику", "timezone": "UTC", "temporal_kind": "interval",
        "start_local": "2035-04-05T15:00", "end_local": "2035-04-05T16:00",
    })
    assert event_response.status_code == 201, event_response.get_json()
    event_item = event_response.get_json()["item"]
    schedule_response = client.post("/api/timespace/reminders", json={
        "target_type": "personal_event", "target_id": event_item["id"], "timezone": "UTC",
        "rule_kind": "relative", "relative_anchor": "start", "offset_seconds": -1800,
    })
    assert schedule_response.status_code == 201, schedule_response.get_json()
    schedule = schedule_response.get_json()["item"]
    now = datetime(2035, 4, 5, 14, 0, tzinfo=UTC)
    with app.app_context():
        process_outbox(now=now)
        before = ReminderDelivery.query.filter_by(schedule_id=schedule["id"], status="pending").one()
        assert before.due_at.replace(tzinfo=UTC) == datetime(2035, 4, 5, 14, 30, tzinfo=UTC)

    projection = client.get("/api/schedule/calendar-items?start=2035-04-05&end=2035-04-05&timezone=UTC").get_json()
    projected = next(item for item in projection["items"] if item["id"] == f"personal_event:{event_item['id']}")
    assert projected["capabilities"]["configure_reminder"] is True
    assert projected["metadata"]["active_reminder_count"] == 1

    moved = client.patch(f"/api/timespace/events/{event_item['id']}", json={
        "revision": event_item["revision"], "start_local": "2035-04-05T17:00", "end_local": "2035-04-05T18:00",
    })
    assert moved.status_code == 200, moved.get_json()
    with app.app_context():
        process_outbox(now=now)
        deliveries = ReminderDelivery.query.filter_by(schedule_id=schedule["id"]).order_by(ReminderDelivery.generation).all()
        assert len(deliveries) == 2
        assert deliveries[0].status == "cancelled"
        assert deliveries[1].due_at.replace(tzinfo=UTC) == datetime(2035, 4, 5, 16, 30, tzinfo=UTC)

    login_as(client, role_users["tutor_id"], "tutor")
    foreign = client.get("/api/timespace/reminders").get_json()
    assert foreign["items"] == []
    assert client.get("/api/schedule/calendar-items?start=2035-04-05&end=2035-04-05&timezone=UTC").get_json()["items"] == []
