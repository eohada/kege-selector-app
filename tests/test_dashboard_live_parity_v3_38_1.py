"""Regression tests for v3.38.1: Single Source of Truth SSR == Live parity for student /dashboard."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import create_app
from core.db_models import Lesson, Student, User, db
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
    assert_template_parity,
)


def _make_app(tmp_path, monkeypatch):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / "dash_parity_v3381.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-parity-v3381")
    monkeypatch.setenv("CROSS_ENV_LOGIN_SECRET", "shared-hmac-secret-v3381")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_ENV_MODE", "local")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    app = create_app()
    apply_prod_feature_flags_app(app)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["LIVE_CAPTURE_EVENTS"] = True
    app.config["_LIVE_CAPTURED_EVENTS"] = []
    monkeypatch.setenv("SANDBOX_MODE", "1")
    monkeypatch.setenv("ENVIRONMENT", "sandbox")
    monkeypatch.setenv("APP_ENV_MODE", "sandbox")
    app.config["SANDBOX_MODE"] = True
    app.config["ENVIRONMENT"] = "sandbox"
    app.config["APP_ENV_MODE"] = "sandbox"
    with app.app_context():
        db.create_all()
    return app


def _login(client, user: User):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True


def _seed(app):
    with app.app_context():
        creator = User(username="creator_p", role="creator", email="c@p.test", full_name="Creator", is_active=True)
        creator.set_password("StrongPass123!")
        teacher = User(username="sb_teacher_1", role="tutor", email="t@p.test", full_name="Teacher", is_active=True)
        teacher.set_password("StrongPass123!")
        student_u = User(username="sb_student_1", role="student", email="s@p.test", full_name="Student", is_active=True)
        student_u.set_password("StrongPass123!")
        db.session.add_all([creator, teacher, student_u])
        db.session.flush()
        st = Student(user_id=student_u.id, name="Алексей", mentor_id=teacher.id, lessons_balance=5)
        db.session.add(st)
        db.session.flush()

        # Reproduce exact sandbox ghost lessons: stale in_progress from creator 2 days ago
        stale_dt = datetime.now(timezone.utc) - timedelta(days=2)
        ghost_1 = Lesson(
            student_id=st.student_id,
            teacher_id=creator.id,
            lesson_date=stale_dt,
            duration=60,
            status="in_progress",
            topic="[SB] Живой урок: Графы и Python",
        )
        ghost_2 = Lesson(
            student_id=st.student_id,
            teacher_id=creator.id,
            lesson_date=stale_dt + timedelta(minutes=47),
            duration=60,
            status="in_progress",
            topic="[SB] Живой урок: Графы и Python",
        )
        db.session.add_all([ghost_1, ghost_2])
        db.session.commit()
        return {
            "creator_id": creator.id,
            "teacher_id": teacher.id,
            "student_user_id": student_u.id,
            "student_id": st.student_id,
            "ghost_1_id": ghost_1.lesson_id,
            "ghost_2_id": ghost_2.lesson_id,
        }


def test_ssr_and_live_dashboard_summary_parity_ignores_stale_ghosts(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    g = _seed(app)

    c_teacher = app.test_client()
    c_student = app.test_client()
    with c_teacher.session_transaction() as sess:
        sess["_user_id"] = str(g["teacher_id"])
        sess["_fresh"] = True
    with c_student.session_transaction() as sess:
        sess["_user_id"] = str(g["student_user_id"])
        sess["_fresh"] = True

    # Step 1: Teacher creates fresh lesson "Тест Live" via real TimeSpace endpoint
    start_utc = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_create = c_teacher.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": g["student_id"],
            "topic": "Тест Live",
            "duration": 60,
            "start_time_utc": start_utc,
            "timezone": "Europe/Moscow",
            "ignore_availability": True,
        },
    )
    assert r_create.status_code == 200, r_create.get_data(as_text=True)
    created_id = r_create.get_json()["lesson_id"]

    # schedule.lesson_created MUST reach sandbox:user:<student_uid>
    captured = app.config["_LIVE_CAPTURED_EVENTS"]
    created_evts = [e for e in captured if e["envelope"]["type"] == "schedule.lesson_created"]
    assert created_evts, "Expected schedule.lesson_created event!"
    assert f"sandbox:user:{g['student_user_id']}" in created_evts[-1]["rooms"]

    # SSR /dashboard and GET /api/live/dashboard-summary MUST agree: planned "Тест Live", NO ghost "Графы"!
    ssr_1 = c_student.get("/dashboard").get_data(as_text=True)
    live_1 = c_student.get("/api/live/dashboard-summary").get_json()
    assert live_1["active_lesson"] is None
    assert live_1["next_lesson"]["lesson_id"] == created_id
    assert live_1["next_lesson"]["topic"] == "Тест Live"
    assert "Тест Live" in ssr_1
    assert "[SB] Живой урок: Графы и Python" not in ssr_1
    assert '<span class="student-dashboard-kicker-label">Сейчас идёт урок</span>' not in ssr_1

    # Step 2: Teacher launches "Тест Live" (in_progress)
    with app.app_context():
        l = db.session.get(Lesson, created_id)
        l.status = "in_progress"
        l.lesson_date = datetime.now(timezone.utc)
        db.session.commit()

    ssr_2 = c_student.get("/dashboard").get_data(as_text=True)
    live_2 = c_student.get("/api/live/dashboard-summary").get_json()
    assert live_2["active_lesson"] is not None
    assert live_2["active_lesson"]["lesson_id"] == created_id
    assert live_2["active_lesson"]["topic"] == "Тест Live"
    assert '<span class="student-dashboard-kicker-label">Сейчас идёт урок</span>' in ssr_2
    assert "Тест Live" in ssr_2
    assert "[SB] Живой урок: Графы и Python" not in ssr_2

    # Step 3: Teacher completes "Тест Live" -> NO rollback to ghost "Графы"!
    with app.app_context():
        l = db.session.get(Lesson, created_id)
        l.status = "completed"
        db.session.commit()

    ssr_3 = c_student.get("/dashboard").get_data(as_text=True)
    live_3 = c_student.get("/api/live/dashboard-summary").get_json()
    assert live_3["active_lesson"] is None
    assert live_3["next_lesson"]["lesson_id"] == created_id
    assert live_3["next_lesson"]["topic"] == "Тест Live"
    assert '<span class="student-dashboard-kicker-label">Сейчас идёт урок</span>' not in ssr_3
    assert "[SB] Живой урок: Графы и Python" not in ssr_3


def test_prod_parity_templates():
    assert_template_parity("student:/dashboard", "sandbox/student_dashboard.html")
    assert_template_parity("tutor:/schedule", "sandbox/teacher_timespace_v5.html")
