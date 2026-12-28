"""Regression tests for v3.30.0 production hotfixes."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from core.db_models import AuditLog, Lesson, UserNotification, db


ROOT = Path(__file__).resolve().parents[1]


def _make_test_app():
    from app import create_app
    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def test_student_dashboard_auditlog_metadata_does_not_500():
    """GET /student/<id>/dashboard must use AuditLog.get_metadata(), not missing .meta_dict."""
    from core.db_models import Student, User
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="dash_teacher_v330", email="dt330@test.local", role="teacher", is_active=True)
        teacher.set_password("TestPass123!")
        student_user = User(username="dash_student_v330", email="ds330@test.local", role="student", is_active=True)
        student_user.set_password("TestPass123!")
        db.session.add_all([teacher, student_user])
        db.session.flush()

        student = Student(name="Student V330", user_id=student_user.id, tutor_id=teacher.id)
        db.session.add(student)
        db.session.flush()

        lesson = Lesson(
            student_id=student.student_id,
            teacher_id=teacher.id,
            status="completed",
            duration=60,
            topic="Test lesson",
        )
        db.session.add(lesson)
        db.session.flush()

        audit = AuditLog(
            user_id=teacher.id,
            action="lesson.balance_deducted",
            entity="Lesson",
            entity_id=lesson.lesson_id,
            status="success",
            meta_data=json.dumps({"units": 1, "source": "regression"}),
        )
        db.session.add(audit)
        db.session.commit()

        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(teacher.id)
            sess["_fresh"] = True
        resp = client.get(f"/student/{student.student_id}/dashboard")
        assert resp.status_code == 200
        db.session.remove()
        db.drop_all()


def test_student_dashboard_empty_student_200():
    """GET /student/<id>/dashboard works with no lessons, no subscriptions, no parents."""
    from core.db_models import Student, User
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="dash_empty_teacher_v330", email="det330@test.local", role="teacher", is_active=True)
        teacher.set_password("TestPass123!")
        student_user = User(username="dash_empty_student_v330", email="des330@test.local", role="student", is_active=True)
        student_user.set_password("TestPass123!")
        db.session.add_all([teacher, student_user])
        db.session.flush()

        student = Student(name="Empty Student V330", user_id=student_user.id, tutor_id=teacher.id)
        db.session.add(student)
        db.session.commit()

        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(teacher.id)
            sess["_fresh"] = True
        resp = client.get(f"/student/{student.student_id}/dashboard")
        assert resp.status_code == 200
        db.session.remove()
        db.drop_all()


def test_boo_select_idempotency_and_custom_select_opt_outs():
    """Custom select wrappers must opt out of global BooSelect to prevent duplicate dropdowns."""
    boo_js = (ROOT / "static/js/boo-select.js").read_text(encoding="utf-8")
    assert "booSelectInit" in boo_js
    assert "customMenuReady" in boo_js
    assert ".lesson-video-custom-select" in boo_js
    assert ".as-select-wrap" in boo_js
    assert "assignment-list-select" in boo_js
    assert "sr-only" in boo_js

    boo_css = (ROOT / "static/css/boo-select.css").read_text(encoding="utf-8")
    assert "display: none !important;" in boo_css
    assert "width: 100%;" in boo_css
    assert "min-height: 44px;" in boo_css

    video_html = (ROOT / "templates/sandbox/partials/trainer_os/video_window.html").read_text(encoding="utf-8")
    for sel_id in ("livekit-select-mic", "livekit-select-cam", "livekit-select-speaker"):
        assert f'id="{sel_id}"' in video_html
        line = next(l for l in video_html.splitlines() if f'id="{sel_id}"' in l)
        assert 'data-boo-select="off"' in line

    assignments_html = (ROOT / "templates/assignments_list.html").read_text(encoding="utf-8")
    for sel_id in ('id="type"', 'id="sort"'):
        line = next(l for l in assignments_html.splitlines() if sel_id in l and "<select" in l)
        assert 'data-boo-select="off"' in line

    create_html = (ROOT / "templates/sandbox/create_assignment.html").read_text(encoding="utf-8")
    for sel_id in ('id="assignment-course"', 'id="assignment-lesson-select"', 'id="assignment-deadline-fold"'):
        line = next(l for l in create_html.splitlines() if sel_id in l and ("<select" in l or "<input" in l))
        assert 'data-boo-select="off"' in line


def test_lesson_socket_releases_db_session_and_has_client_watchdog():
    """Hot Socket.IO handlers must release DB sessions and client must have silent-socket watchdog."""
    socket_py = (ROOT / "app/lessons/lesson_socket.py").read_text(encoding="utf-8")
    for handler in (
        "def _on_board_stroke(data):",
        "def _on_presence_heartbeat(data):",
        "def _on_lesson_sync_ping(data):",
        "def _on_lesson_code_resync(data):",
    ):
        idx = socket_py.index(handler)
        chunk = socket_py[idx : idx + 3600]
        assert "_release_socket_db_session()" in chunk, f"Missing DB session release in {handler}"

    init_js = (ROOT / "static/js/trainer-os/04-board-and-init.js").read_text(encoding="utf-8")
    assert "__lessonLastSyncPongAt" in init_js
    assert "__lessonLastWatchdogReconnectAt" in init_js
    assert "state.socket.disconnect();" in init_js
    assert "state.socket.connect();" in init_js


def test_submission_grade_save_notifies_and_dispatches_telegram():
    """Completing grading (GRADED) without publish=true must notify student and trigger Celery dispatch."""
    routes_py = (ROOT / "app/assignments/routes.py").read_text(encoding="utf-8")
    assert "if student and status in ('GRADED', 'RETURNED'):" in routes_py
    assert "if commit and not scores_only and status in ('GRADED', 'RETURNED'):" in routes_py
    assert "telegram_delivery_dispatch_task.delay(limit=20)" in routes_py
