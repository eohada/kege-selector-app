"""Regression suite for v3.45.0 Multi-Teacher Security & Launch Gate (MT-001..MT-010)."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash


def _load_prod_flags(monkeypatch) -> None:
    flags_path = Path(__file__).resolve().parents[1] / "config" / "prod_feature_flags.json"
    if flags_path.exists():
        data = json.loads(flags_path.read_text(encoding="utf-8"))
        for k, v in (data.get("flags") or {}).items():
            monkeypatch.setenv(k, str(v))


@pytest.fixture()
def mt_env(tmp_path, monkeypatch):
    _load_prod_flags(monkeypatch)
    db_file = tmp_path / "mt_v3_45_0.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-mt-v3-45-0-secret")
    monkeypatch.setenv("WTF_CSRF_ENABLED", "0")
    monkeypatch.setenv("RATELIMIT_ENABLED", "0")

    from app import create_app, db
    from app.models import (
        Assignment,
        CallRequest,
        Course,
        Enrollment,
        InviteLink,
        Lesson,
        LessonRescheduleRequest,
        Student,
        Submission,
        TaskTemplate,
        TeacherProfile,
        TeacherStudent,
        TeacherStudentNote,
        TheoryBlock,
        User,
        UserProfile,
        UserRole,
    )

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False

    with app.app_context():
        db.create_all()

        # Create admin, tutor_a, tutor_b, student_a, student_b, shared_student
        admin = User(username="mt_admin", email="admin@mt.test", password_hash=generate_password_hash("Pass1234!"), role="admin", is_active=True)
        tutor_a = User(username="mt_tutor_a", email="ta@mt.test", password_hash=generate_password_hash("Pass1234!"), role="tutor", is_active=True)
        tutor_b = User(username="mt_tutor_b", email="tb@mt.test", password_hash=generate_password_hash("Pass1234!"), role="tutor", is_active=True)
        # Intentionally create extra dummy users so student_a's User.id collides with student_b's Student.student_id
        st_a_user = User(username="mt_student_a", email="sa@mt.test", password_hash=generate_password_hash("Pass1234!"), role="student", is_active=True)
        st_b_user = User(username="mt_student_b", email="sb@mt.test", password_hash=generate_password_hash("Pass1234!"), role="student", is_active=True)
        st_shared_user = User(username="mt_student_shared", email="ss@mt.test", password_hash=generate_password_hash("Pass1234!"), role="student", is_active=True)

        db.session.add_all([admin, tutor_a, tutor_b, st_a_user, st_b_user, st_shared_user])
        db.session.flush()

        for u in (admin, tutor_a, tutor_b, st_a_user, st_b_user, st_shared_user):
            db.session.add(UserRole(user_id=u.id, role=u.role))
            db.session.add(UserProfile(user_id=u.id, timezone="Europe/Moscow"))

        # Force ID collision: Student B gets student_id == st_a_user.id!
        st_a = Student(student_id=101, name="Ученик Альфа", user_id=st_a_user.id, mentor_id=tutor_a.id, is_active=True)
        st_b = Student(student_id=st_a_user.id, name="Секретный Волков Б", user_id=st_b_user.id, mentor_id=tutor_b.id, is_active=True)
        st_shared = Student(student_id=103, name="Общий Ученик", user_id=st_shared_user.id, mentor_id=tutor_a.id, is_active=True)
        db.session.add_all([st_a, st_b, st_shared])
        db.session.flush()

        db.session.add_all([
            Enrollment(student_id=st_a_user.id, tutor_id=tutor_a.id, subject="Информатика", status="active"),
            Enrollment(student_id=st_b_user.id, tutor_id=tutor_b.id, subject="Математика", status="active"),
            Enrollment(student_id=st_shared_user.id, tutor_id=tutor_a.id, subject="Информатика", status="active"),
            Enrollment(student_id=st_shared_user.id, tutor_id=tutor_b.id, subject="Математика", status="active"),
        ])

        now = datetime.now(timezone.utc)
        lesson_a = Lesson(student_id=st_shared.student_id, teacher_id=tutor_a.id, lesson_date=(now + timedelta(days=1)).replace(tzinfo=None), duration=60, status="planned", topic="Урок А")
        lesson_b = Lesson(student_id=st_b.student_id, teacher_id=tutor_b.id, lesson_date=(now + timedelta(days=1)).replace(tzinfo=None), duration=60, status="planned", topic="Секретный Урок Б")
        lesson_shared_b = Lesson(student_id=st_shared.student_id, teacher_id=tutor_b.id, lesson_date=(now + timedelta(days=2)).replace(tzinfo=None), duration=60, status="planned", topic="Математика Б")
        db.session.add_all([lesson_a, lesson_b, lesson_shared_b])
        db.session.flush()

        reschedule_b = LessonRescheduleRequest(
            lesson_id=lesson_shared_b.lesson_id,
            student_id=st_shared.student_id,
            requested_by_user_id=st_shared_user.id,
            requested_date=now + timedelta(days=3),
            comment="Перенос математики Б",
            status="pending",
        )
        call_b = CallRequest(student_id=st_b.student_id, created_by_user_id=st_b_user.id, message="Секретный звонок Б", status="new")
        db.session.add_all([reschedule_b, call_b])

        course = Course(title="ЕГЭ Информатика", slug="ege_inf_mt", is_active=True)
        db.session.add(course)
        db.session.flush()
        block = TheoryBlock(course_id=course.id, task_number=1, title="Графы", content="<!--status:published-->Тест", author_id=admin.id)
        db.session.add(block)

        tpl_b = TaskTemplate(name="Чужой шаблон Б", template_type="homework", created_by=tutor_b.id, is_active=True)
        tpl_a = TaskTemplate(name="Мой шаблон А", template_type="homework", created_by=tutor_a.id, is_active=True)
        db.session.add_all([tpl_a, tpl_b])

        # Assignments: one created by admin for st_a (MT-009), one created by tutor_b for st_shared (MT-008)
        assign_admin_for_a = Assignment(title="Админское ДЗ для А", assignment_type="homework", created_by_id=admin.id, is_active=True)
        assign_b_for_shared = Assignment(title="ДЗ от Б для Общего", assignment_type="homework", created_by_id=tutor_b.id, is_active=True)
        db.session.add_all([assign_admin_for_a, assign_b_for_shared])
        db.session.flush()

        sub_admin_a = Submission(assignment_id=assign_admin_for_a.assignment_id, student_id=st_a.student_id, status="SUBMITTED")
        sub_b_shared = Submission(assignment_id=assign_b_for_shared.assignment_id, student_id=st_shared.student_id, status="SUBMITTED")
        db.session.add_all([sub_admin_a, sub_b_shared])
        db.session.commit()

        ids = {
            "admin_id": admin.id,
            "tutor_a_id": tutor_a.id,
            "tutor_b_id": tutor_b.id,
            "st_a_id": st_a.student_id,
            "st_a_uid": st_a_user.id,
            "st_b_id": st_b.student_id,
            "st_b_uid": st_b_user.id,
            "st_shared_id": st_shared.student_id,
            "st_shared_uid": st_shared_user.id,
            "lesson_a_id": lesson_a.lesson_id,
            "lesson_b_id": lesson_b.lesson_id,
            "lesson_shared_b_id": lesson_shared_b.lesson_id,
            "reschedule_b_id": reschedule_b.id,
            "course_id": course.id,
            "block_id": block.id,
            "tpl_a_id": tpl_a.template_id,
            "tpl_b_id": tpl_b.template_id,
            "sub_b_shared_id": sub_b_shared.submission_id,
        }

    yield app, ids


def _login(client, username: str):
    resp = client.post("/login", data={"username": username, "password": "Pass1234!"}, follow_redirects=True)
    assert resp.status_code == 200
    return resp


def test_mt001_and_mt004_id_collision_and_profile_acl(mt_env):
    app, ids = mt_env
    client = app.test_client()
    _login(client, "mt_tutor_a")

    # /students must NOT leak st_b even though st_b.student_id == st_a.user_id
    r_students = client.get("/students")
    assert r_students.status_code == 200
    assert "Секретный Волков Б" not in r_students.get_data(as_text=True)

    # /students?scope=all must also stay scoped for tutor
    r_students_all = client.get("/students?scope=all")
    assert r_students_all.status_code == 200
    assert "Секретный Волков Б" not in r_students_all.get_data(as_text=True)

    # /api/global-search must NOT leak st_b or lesson_b
    r_search = client.get("/api/global-search?q=Волков")
    assert r_search.status_code == 200
    payload = r_search.get_json()
    assert payload["results"]["students"] == []

    # /dashboard must NOT leak st_b
    r_dash = client.get("/dashboard")
    assert r_dash.status_code == 200
    assert "Секретный Волков Б" not in r_dash.get_data(as_text=True)

    # /requests must NOT leak call_b or reschedule_b
    r_req = client.get("/requests")
    assert r_req.status_code == 200
    body_req = r_req.get_data(as_text=True)
    assert "Секретный звонок Б" not in body_req
    assert "Перенос математики Б" not in body_req

    # MT-004: /workspace/people/<st_b_uid> must return 403
    r_prof = client.get(f"/workspace/people/{ids['st_b_uid']}")
    assert r_prof.status_code == 403


def test_mt002_and_mt003_student_and_lesson_idors_blocked(mt_env):
    app, ids = mt_env
    client = app.test_client()
    _login(client, "mt_tutor_a")

    assert client.post(f"/api/student/{ids['st_b_id']}/update", json={"name": "Hacked"}).status_code == 403
    assert client.post(f"/api/student/{ids['st_b_id']}/delete").status_code == 403
    assert client.post(
        f"/api/user/{ids['st_b_uid']}/lessons-remaining",
        json={"delta": 10, "reason": "hack"},
    ).status_code == 403
    assert client.get(f"/student/{ids['st_b_id']}/edit").status_code == 403
    assert client.post(
        f"/student/{ids['st_b_id']}/statistics/update",
        json={"task_number": 1, "mode": "add", "manual_correct": 5},
    ).status_code == 403
    assert client.post(
        f"/student/{ids['st_b_id']}/statistics/reset",
        json={"task_number": 1},
    ).status_code == 403
    assert client.post(f"/student/{ids['st_b_id']}/start-lesson").status_code == 403

    # MT-003: lesson IDORs
    assert client.post(f"/lesson/{ids['lesson_b_id']}/delete").status_code == 403
    assert client.post(f"/lesson/{ids['lesson_b_id']}/start").status_code == 403
    assert client.post(
        "/api/lessons/balance/adjust",
        json={"student_id": ids["st_b_id"], "lesson_date": "2027-02-01T12:00:00"},
    ).status_code == 403


def test_mt005_and_mt006_theory_and_templates_isolated(mt_env):
    app, ids = mt_env
    client = app.test_client()
    _login(client, "mt_tutor_a")

    # MT-005: global theory mutations forbidden for ordinary tutor
    assert client.post("/theory/api/manage/course/activation", json={"course_id": ids["course_id"], "is_active": False}).status_code == 403
    assert client.post("/theory/api/manage/course/save", json={"title": "Hacked Course"}).status_code == 403
    assert client.post("/theory/api/manage/block/save", json={"id": ids["block_id"], "title": "Hacked"}).status_code == 403
    assert client.post("/theory/api/manage/block/delete", json={"id": ids["block_id"]}).status_code == 403

    # MT-005: student theory IDOR blocked for st_b
    assert client.get(f"/theory/api/manage/student/{ids['st_b_id']}/theory-profile").status_code == 403
    assert client.post("/theory/api/manage/student/course-status", json={"student_id": ids["st_b_id"], "course_id": ids["course_id"], "status": "none"}).status_code == 403
    assert client.post("/theory/api/manage/student/access-toggle", json={"student_id": ids["st_b_id"], "course_id": ids["course_id"], "task_number": 1, "can_view": False}).status_code == 403
    assert client.post("/theory/api/manage/student/access-batch", json={"student_id": ids["st_b_id"], "course_id": ids["course_id"], "action": "lock_all"}).status_code == 403

    # MT-006: templates isolated
    r_tpls = client.get("/api/templates")
    assert r_tpls.status_code == 200
    tpl_names = [t["name"] for t in r_tpls.get_json()["templates"]]
    assert "Мой шаблон А" in tpl_names
    assert "Чужой шаблон Б" not in tpl_names

    assert client.get(f"/templates/{ids['tpl_b_id']}/edit").status_code == 403
    assert client.post(f"/templates/{ids['tpl_b_id']}/delete").status_code == 403


def test_mt008_and_mt009_shared_student_isolation_and_assignments_list(mt_env):
    app, ids = mt_env
    client_a = app.test_client()
    _login(client_a, "mt_tutor_a")

    # Shared student: tutor_a cannot resolve tutor_b's lesson reschedule or delete/start tutor_b's lesson
    assert client_a.post(
        f"/parents/api/teacher/reschedule-requests/{ids['reschedule_b_id']}/resolve",
        json={"decision": "declined"},
    ).status_code == 403
    assert client_a.post(f"/lesson/{ids['lesson_shared_b_id']}/start").status_code == 403

    # Shared student private notes isolated between tutor_a and tutor_b
    r_set_a = client_a.post(f"/api/student/{ids['st_shared_id']}/private-notes", json={"notes": "Секретная заметка А"})
    assert r_set_a.status_code == 200
    assert r_set_a.get_json()["notes"] == "Секретная заметка А"

    client_b = app.test_client()
    _login(client_b, "mt_tutor_b")
    r_get_b = client_b.get(f"/api/student/{ids['st_shared_id']}/private-notes")
    assert r_get_b.status_code == 200
    assert r_get_b.get_json()["notes"] == ""

    r_set_b = client_b.post(f"/api/student/{ids['st_shared_id']}/private-notes", json={"notes": "Заметка Б"})
    assert r_set_b.status_code == 200
    assert client_a.get(f"/api/student/{ids['st_shared_id']}/private-notes").get_json()["notes"] == "Секретная заметка А"

    # MT-009: /assignments shows admin-created assignment for tutor_a's student, NOT tutor_b's assignment
    r_assign = client_a.get("/assignments")
    assert r_assign.status_code == 200
    body = r_assign.get_data(as_text=True)
    assert "Админское ДЗ для А" in body
    assert "ДЗ от Б для Общего" not in body


def test_mt007_tutor_invite_lifecycle_and_permissions(mt_env):
    app, ids = mt_env
    from app import db
    from app.auth.permissions import ALL_PERMISSIONS
    from app.models import InviteLink, TeacherProfile, User, UserProfile, UserRole

    assert "onboarding.invite" in ALL_PERMISSIONS
    assert "onboarding.view" in ALL_PERMISSIONS

    raw_revoked = secrets.token_urlsafe(24)
    raw_valid = secrets.token_urlsafe(24)
    with app.app_context():
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        inv_rev = InviteLink(
            token_hash=hashlib.sha256(raw_revoked.encode()).hexdigest(),
            email="revoked_tutor",
            role="tutor",
            created_by_user_id=ids["admin_id"],
            created_at=now,
            expires_at=now + timedelta(days=7),
            revoked_at=now,
        )
        inv_ok = InviteLink(
            token_hash=hashlib.sha256(raw_valid.encode()).hexdigest(),
            email="new_tutor_ok",
            role="tutor",
            created_by_user_id=ids["admin_id"],
            created_at=now,
            expires_at=now + timedelta(days=7),
        )
        db.session.add_all([inv_rev, inv_ok])
        db.session.commit()

    client = app.test_client()
    # Revoked token rejected with 410
    assert client.get(f"/invite/{raw_revoked}").status_code == 410
    assert client.get(f"/register?token={raw_revoked}").status_code == 410

    # /register?token=<valid_tutor> redirects to /invite/<token>
    r_redir = client.get(f"/register?token={raw_valid}", follow_redirects=False)
    assert r_redir.status_code == 302
    assert f"/invite/{raw_valid}" in r_redir.headers["Location"]

    # Accept valid invite -> creates User + UserRole('tutor') + TeacherProfile + UserProfile(tz)
    r_post = client.post(
        f"/invite/{raw_valid}",
        data={"username": "invited_tutor_v345", "password": "StrongPassword1!", "password2": "StrongPassword1!", "timezone": "Asia/Tomsk"},
        follow_redirects=False,
    )
    assert r_post.status_code == 302

    with app.app_context():
        u = User.query.filter_by(username="invited_tutor_v345").first()
        assert u is not None
        assert u.role == "tutor"
        assert u.is_active is True
        assert UserRole.query.filter_by(user_id=u.id, role="tutor").first() is not None
        assert TeacherProfile.query.filter_by(user_id=u.id).first() is not None
        prof = UserProfile.query.filter_by(user_id=u.id).first()
        assert prof is not None and prof.timezone == "Asia/Tomsk"


def test_mt010_livekit_gate_allows_own_tutor_and_blocks_other_tutor(mt_env, monkeypatch):
    app, ids = mt_env
    from app.models import Lesson, User
    from app.services.livekit_service import LiveKitService

    monkeypatch.setenv("LIVEKIT_MODE", "pilot")
    monkeypatch.setenv("LIVEKIT_PILOT_USER_IDS", "999999")
    monkeypatch.setenv("LIVEKIT_API_KEY", "test_key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "test_secret")
    monkeypatch.setenv("LIVEKIT_URL", "wss://livekit.example.test")

    app.config["TESTING"] = False
    try:
        with app.app_context():
            tutor_a = User.query.get(ids["tutor_a_id"])
            lesson_a = Lesson.query.get(ids["lesson_a_id"])
            lesson_b = Lesson.query.get(ids["lesson_b_id"])
            assert LiveKitService.is_enabled_for_user(tutor_a, lesson=lesson_a) is True
            assert LiveKitService.is_enabled_for_user(tutor_a, lesson=lesson_b) is False
    finally:
        app.config["TESTING"] = True
