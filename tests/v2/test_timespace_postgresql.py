"""PostgreSQL-only ownership and concurrent default-calendar checks.

Run only from scripts/run_timespace_postgres_tests.sh against its disposable cluster.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app, db
from app.models import PersonalCalendar, PersonalEvent, ReminderDelivery, ReminderOutbox, ReminderSchedule, User, UserNotification
from app.timespace.reminder_engine import claim_due_deliveries, deliver_claim, enqueue_outbox, process_outbox, replan_schedule, snooze_delivery
from app.utils.timezone import UTC, utc_now


@pytest.fixture(scope="module")
def pg_app():
    if os.getenv("BOOSTUDY_ALLOW_TEST_POSTGRES") != "1":
        pytest.skip("PostgreSQL TimeSpace suite runs only through its isolated runner")
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": os.environ["DATABASE_URL"],
        "TIMESPACE_PERSONAL_ENABLED": True,
        "TIMESPACE_REMINDERS_ENABLED": True,
    })
    with app.app_context():
        db.create_all()
    return app


def test_pg_concurrent_default_calendar_and_owner_composite_fk(pg_app):
    suffix = uuid.uuid4().hex[:12]
    with pg_app.app_context():
        first = User(username=f"ts_owner_a_{suffix}", email=f"ts_owner_a_{suffix}@example.test", role="student", is_active=True)
        second = User(username=f"ts_owner_b_{suffix}", email=f"ts_owner_b_{suffix}@example.test", role="student", is_active=True)
        db.session.add_all([first, second])
        db.session.commit()
        first_id, second_id = first.id, second.id

    def create_calendar(name):
        with pg_app.app_context():
            client = pg_app.test_client()
            with client.session_transaction() as session:
                session["_user_id"] = str(first_id)
                session["_fresh"] = True
                session["sandbox_role"] = "student"
            return client.post("/api/timespace/calendars", json={"name": name}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(create_calendar, (f"Concurrent A {suffix}", f"Concurrent B {suffix}")))
    assert statuses == [201, 201]
    with pg_app.app_context():
        calendars = PersonalCalendar.query.filter_by(owner_user_id=first_id, deleted_at=None).all()
        assert len(calendars) == 2
        assert sum(calendar.is_default for calendar in calendars) == 1
        foreign_calendar = calendars[0]
        invalid_event = PersonalEvent(
            owner_user_id=second_id,
            calendar_id=foreign_calendar.id,
            title="Cross-owner should fail",
            temporal_kind="interval",
            starts_at=datetime(2030, 1, 1, 10, tzinfo=timezone.utc),
            ends_at=datetime(2030, 1, 1, 11, tzinfo=timezone.utc),
            timezone_name="UTC",
        )
        db.session.add(invalid_event)
        with pytest.raises(IntegrityError):
            db.session.flush()
        db.session.rollback()


def test_pg_create_reminder_outbox_respects_schedule_foreign_key(pg_app):
    suffix = uuid.uuid4().hex[:12]
    with pg_app.app_context():
        owner = User(
            username=f"ts_reminder_create_{suffix}",
            email=f"ts_reminder_create_{suffix}@example.test",
            role="student",
            is_active=True,
        )
        db.session.add(owner)
        db.session.commit()
        owner_id = owner.id

    client = pg_app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(owner_id)
        session["_fresh"] = True
        session["sandbox_role"] = "student"
    response = client.post("/api/timespace/reminders", json={
        "target_type": "standalone",
        "title": "PostgreSQL reminder insert fixture",
        "rule_kind": "absolute",
        "absolute_at": (utc_now() + timedelta(days=1)).isoformat(),
        "timezone": "UTC",
    })

    assert response.status_code == 201, response.get_json()
    schedule_id = response.get_json()["item"]["id"]
    with pg_app.app_context():
        outbox = ReminderOutbox.query.filter_by(schedule_id=schedule_id).one()
        assert outbox.event_type == "schedule_changed"
        assert outbox.target_type == "schedule"


def test_pg_claim_lease_recovery_replanning_and_snooze_are_concurrent_safe(pg_app):
    suffix = uuid.uuid4().hex[:12]
    now = utc_now().replace(microsecond=0)
    with pg_app.app_context():
        owner = User(username=f"ts_reminder_owner_{suffix}", email=f"ts_reminder_owner_{suffix}@example.test", role="student", is_active=True)
        db.session.add(owner)
        db.session.flush()
        owner_id = owner.id
        schedule = ReminderSchedule(
            schedule_id=str(uuid.uuid4()), owner_user_id=owner_id, target_type="standalone", target_id=None,
            applies_to="single", rule_kind="absolute", absolute_at=now + timedelta(minutes=30),
            timezone_name="UTC", title="PG claim fixture", channel="in_app", generation=1, revision=1,
        )
        db.session.add(schedule)
        db.session.flush()
        schedule_id = schedule.schedule_id
        deliveries = [ReminderDelivery(
            delivery_id=str(uuid.uuid4()), schedule_id=schedule_id, owner_user_id=owner_id,
            occurrence_key=f"claim-{index}", channel="in_app", due_at=now - timedelta(minutes=1),
            not_before=now - timedelta(minutes=1), status="pending", generation=1,
            idempotency_key=f"pg-claim-{suffix}-{index}", created_at=now,
        ) for index in range(2)]
        db.session.add_all(deliveries)
        db.session.commit()
        schedule_id = schedule.schedule_id
        expected_ids = {row.delivery_id for row in deliveries}

    def claim_one(_index):
        with pg_app.app_context():
            return claim_due_deliveries(now=now, limit=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(claim_one, range(2)))
    claimed_ids = [delivery_id for rows in claimed for delivery_id, _token in rows]
    assert set(claimed_ids) == expected_ids
    assert len(claimed_ids) == len(set(claimed_ids)) == 2

    with pg_app.app_context():
        recovered = claim_due_deliveries(now=now + timedelta(minutes=3), limit=5)
    assert {delivery_id for delivery_id, _token in recovered} == expected_ids

    def replan():
        with pg_app.app_context():
            replan_schedule(schedule_id, now=now)
            db.session.commit()

    def move_schedule():
        with pg_app.app_context():
            row = ReminderSchedule.query.filter_by(schedule_id=schedule_id).with_for_update().one()
            row.absolute_at = now + timedelta(minutes=90)
            row.revision += 1
            enqueue_outbox(event_type="schedule_replaced", target_type="schedule", owner_user_id=owner_id, schedule_id=schedule_id)
            db.session.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda work: work(), (replan, move_schedule)))
    with pg_app.app_context():
        process_outbox(now=now + timedelta(minutes=5))
        current = ReminderSchedule.query.filter_by(schedule_id=schedule_id).one()
        open_rows = ReminderDelivery.query.filter_by(schedule_id=schedule_id, generation=current.generation, status="pending").all()
        assert len(open_rows) == 1
        assert open_rows[0].due_at.astimezone(UTC) == now + timedelta(minutes=90)

        original = ReminderDelivery.query.filter_by(schedule_id=schedule_id, occurrence_key="sent-parent").first()
        if not original:
            original = ReminderDelivery(
                delivery_id=str(uuid.uuid4()), schedule_id=schedule_id, owner_user_id=owner_id,
                occurrence_key="sent-parent", channel="in_app", due_at=now, not_before=now,
                status="sent", generation=current.generation, idempotency_key=f"pg-sent-parent-{suffix}", sent_at=now,
            )
            db.session.add(original)
            db.session.commit()
        original_id = original.delivery_id

    def snooze():
        with pg_app.app_context():
            row = snooze_delivery(owner_id, original_id, minutes=15, now=now)
            return row.delivery_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        snoozed = list(pool.map(lambda _index: snooze(), range(2)))
    assert snoozed[0] == snoozed[1]
    with pg_app.app_context():
        assert ReminderDelivery.query.filter_by(parent_delivery_id=original_id, status="pending").count() == 1

        delivery_schedule = ReminderSchedule(
            schedule_id=str(uuid.uuid4()), owner_user_id=owner_id, target_type="standalone", target_id=None,
            applies_to="single", rule_kind="absolute", absolute_at=now - timedelta(minutes=1),
            timezone_name="UTC", title="PG internal reminder idempotency", channel="in_app", generation=1, revision=1,
        )
        db.session.add(delivery_schedule)
        db.session.flush()
        delivery = ReminderDelivery(
            delivery_id=str(uuid.uuid4()), schedule_id=delivery_schedule.schedule_id, owner_user_id=owner_id,
            occurrence_key="single", channel="in_app", due_at=now - timedelta(minutes=1),
            not_before=now - timedelta(minutes=1), status="pending", generation=1,
            idempotency_key=f"pg-inapp-delivery-{suffix}", created_at=now,
        )
        db.session.add(delivery)
        db.session.commit()
        delivery_id = delivery.delivery_id
        notifications_before = UserNotification.query.filter_by(user_id=owner_id, kind="timespace_reminder").count()

    with pg_app.app_context():
        claims = claim_due_deliveries(now=now, limit=10)
    delivery_claim = next((token for claimed_id, token in claims if claimed_id == delivery_id), None)
    assert delivery_claim

    def deliver_once(_index):
        with pg_app.app_context():
            return deliver_claim(delivery_id, delivery_claim, now=now)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(deliver_once, range(2)))
    assert sorted(results) == ["not_claimed", "sent"]
    with pg_app.app_context():
        final_delivery = ReminderDelivery.query.filter_by(delivery_id=delivery_id).one()
        assert final_delivery.status == "sent"
        assert UserNotification.query.filter_by(user_id=owner_id, kind="timespace_reminder").count() == notifications_before + 1
