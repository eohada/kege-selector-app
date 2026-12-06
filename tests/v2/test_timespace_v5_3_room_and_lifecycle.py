"""Regression tests for Phase V.3 Lesson Room entry unification & schedule start lifecycle."""
from datetime import datetime, timedelta, timezone

from app import db
from app.models import Enrollment, Lesson, Student, User

from .conftest import login_as

UTC = timezone.utc


def _seed_lesson(app, role_users):
    with app.app_context():
        teacher_a = db.session.get(User, role_users["tutor_id"])
        student_a = db.session.get(Student, role_users["student_id"])
        student_a.mentor_id = teacher_a.id
        teacher_b = User(
            username="v53_foreign_tutor",
            email="v53_foreign_tutor@example.test",
            role="tutor",
            is_active=True,
        )
        db.session.add(teacher_b)
        db.session.flush()

        start = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=2)
        lesson = Lesson(
            student_id=student_a.student_id,
            teacher_id=teacher_a.id,
            lesson_date=start,
            duration=60,
            status="planned",
            subject="Информатика ЕГЭ",
            topic="Phase V.3 Canonical Room Entry",
        )
        db.session.add(lesson)
        db.session.commit()
        return int(lesson.lesson_id), int(teacher_b.id), start


def test_calendar_read_model_and_events_expose_canonical_room_url(app, client, role_users):
    lesson_id, _foreign_tutor_id, start = _seed_lesson(app, role_users)
    day_start = (start - timedelta(days=1)).strftime("%Y-%m-%d")
    day_end = (start + timedelta(days=2)).strftime("%Y-%m-%d")
    expected_room = f"/lesson/{lesson_id}/room"

    login_as(client, role_users["tutor_id"], "tutor")
    cal_resp = client.get(f"/api/schedule/calendar-items?start={day_start}&end={day_end}&timezone=Europe/Moscow")
    assert cal_resp.status_code == 200
    items = [it for it in cal_resp.get_json()["items"] if it["type"] == "official_lesson" and it["source"]["entity_id"] == lesson_id]
    assert len(items) == 1
    assert items[0]["capabilities"]["enter_room"] is True
    assert items[0]["links"]["enter_room"].endswith(expected_room)

    ev_resp = client.get(f"/api/schedule/events?start={day_start}&end={day_end}&timezone=Europe/Moscow")
    assert ev_resp.status_code == 200
    events = [ev for ev in ev_resp.get_json()["events"] if ev["lesson_id"] == lesson_id]
    assert len(events) == 1
    assert events[0]["room_url"].endswith(expected_room)
    assert events[0]["teacher_id"] == role_users["tutor_id"]
    assert events[0]["capabilities"]["enter_room"] is True
    assert events[0]["capabilities"]["edit"] is True
    assert events[0]["capabilities"]["move"] is True

    login_as(client, role_users["student_user_id"], "student")
    s_ev_resp = client.get(f"/api/schedule/events?start={day_start}&end={day_end}&timezone=Europe/Moscow")
    assert s_ev_resp.status_code == 200
    s_events = [ev for ev in s_ev_resp.get_json()["events"] if ev["lesson_id"] == lesson_id]
    assert len(s_events) == 1
    assert s_events[0]["room_url"].endswith(expected_room)
    assert s_events[0]["capabilities"]["enter_room"] is True
    assert s_events[0]["capabilities"]["edit"] is False
    assert s_events[0]["capabilities"]["move"] is False


def test_create_lesson_room_url_opens_without_404_and_start_status_preserves_in_progress(app, client, role_users):
    with app.app_context():
        teacher_a = db.session.get(User, role_users["tutor_id"])
        student_a = db.session.get(Student, role_users["student_id"])
        student_a.mentor_id = teacher_a.id
        db.session.add(
            Enrollment(
                student_id=role_users["student_user_id"],
                tutor_id=role_users["tutor_id"],
                subject="Информатика ЕГЭ",
                status="active",
            )
        )
        db.session.commit()

    login_as(client, role_users["tutor_id"], "tutor")
    start_utc = (datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    create_resp = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": role_users["student_id"],
            "subject": "Информатика ЕГЭ",
            "topic": "Immediate Room Check",
            "start_time_utc": start_utc,
            "duration": 60,
            "timezone": "Europe/Moscow",
            "ignore_availability": True,
        },
    )
    assert create_resp.status_code in (200, 201)
    data = create_resp.get_json()
    lesson_id = int(data["lesson_id"])
    assert data["room_url"].endswith(f"/lesson/{lesson_id}/room")
    assert "/lessons/room/" not in data["room_url"]

    room_resp = client.get(data["room_url"], follow_redirects=True)
    assert room_resp.status_code == 200

    # Foreign teacher cannot mutate lesson status (IDOR check)
    foreign_id_holder, foreign_uid, _ = _seed_lesson(app, role_users)
    login_as(client, foreign_uid, "tutor")
    idor_resp = client.post(f"/schedule/api/lesson/{lesson_id}/set-status", json={"status": "in_progress"})
    assert idor_resp.status_code == 403

    # Owner starts lesson via schedule API -> enters in_progress, sets started_at, does NOT auto-complete
    login_as(client, role_users["tutor_id"], "tutor")
    start_resp = client.post(f"/schedule/api/lesson/{lesson_id}/set-status", json={"status": "in_progress"})
    assert start_resp.status_code == 200
    assert start_resp.get_json()["success"] is True
    with app.app_context():
        lesson = db.session.get(Lesson, lesson_id)
        assert lesson.status == "in_progress"
        assert lesson.started_at is not None
        assert bool(lesson.balance_deducted) is False
        assert db.session.get(Lesson, foreign_id_holder) is not None
