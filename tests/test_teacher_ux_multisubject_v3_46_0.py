"""Regression suite for v3.46.0 Teacher Daily UX, Zero-State & Multi-Subject (MT-011..MT-022)."""
from __future__ import annotations

import json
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
def ux_env(tmp_path, monkeypatch):
    _load_prod_flags(monkeypatch)
    db_file = tmp_path / "ux_v3_46_0.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-ux-v3-46-0-secret")
    monkeypatch.setenv("WTF_CSRF_ENABLED", "0")
    monkeypatch.setenv("RATELIMIT_ENABLED", "0")

    from app import create_app, db
    from app.models import (
        Assignment,
        Course,
        Enrollment,
        Lesson,
        Student,
        Subject,
        Submission,
        TeacherProfile,
        User,
        UserProfile,
        UserRole,
    )

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False

    with app.app_context():
        db.create_all()

        tutor_a = User(username="ux_tutor_a", email="ta@ux.test", password_hash=generate_password_hash("Pass1234!"), role="tutor", is_active=True)
        tutor_b = User(username="ux_tutor_b", email="tb@ux.test", password_hash=generate_password_hash("Pass1234!"), role="tutor", is_active=True)
        tutor_zero = User(username="ux_tutor_zero", email="tz@ux.test", password_hash=generate_password_hash("Pass1234!"), role="tutor", is_active=True)
        st_a_user = User(username="ux_st_a", email="sa@ux.test", password_hash=generate_password_hash("Pass1234!"), role="student", is_active=True)
        st_b_user = User(username="ux_st_b", email="sb@ux.test", password_hash=generate_password_hash("Pass1234!"), role="student", is_active=True)
        db.session.add_all([tutor_a, tutor_b, tutor_zero, st_a_user, st_b_user])
        db.session.flush()

        for u in (tutor_a, tutor_b, tutor_zero, st_a_user, st_b_user):
            db.session.add(UserRole(user_id=u.id, role=u.role))
            db.session.add(UserProfile(user_id=u.id, timezone="Asia/Tomsk"))
        for t in (tutor_a, tutor_b, tutor_zero):
            db.session.add(TeacherProfile(user_id=t.id))

        st_a = Student(name="Индивидуальный Ученик А", user_id=st_a_user.id, mentor_id=tutor_a.id, is_active=True)
        st_b = Student(name="Чужой Ученик Б", user_id=st_b_user.id, mentor_id=tutor_b.id, is_active=True)
        db.session.add_all([st_a, st_b])
        db.session.flush()

        db.session.add_all([
            Enrollment(student_id=st_a_user.id, tutor_id=tutor_a.id, subject="ЕГЭ Математика (профиль)", status="active"),
            Enrollment(student_id=st_b_user.id, tutor_id=tutor_b.id, subject="Информатика", status="active"),
        ])

        now = datetime.now(timezone.utc)
        lesson_done = Lesson(student_id=st_a.student_id, teacher_id=tutor_a.id, lesson_date=(now - timedelta(days=1)).replace(tzinfo=None), duration=60, status="completed", topic="Параметры")
        db.session.add(lesson_done)

        assign_a = Assignment(title="ДЗ по математике", assignment_type="homework", created_by_id=tutor_a.id, is_active=True)
        db.session.add(assign_a)
        db.session.flush()
        sub_a = Submission(assignment_id=assign_a.assignment_id, student_id=st_a.student_id, status="GRADED", percentage=84.0, is_late=False, graded_at=now.replace(tzinfo=None))
        db.session.add(sub_a)

        subj_math = Subject(name="Математика профиль", slug="ege_math_profile_sub")
        db.session.add(subj_math)
        db.session.flush()
        course_math = Course(title="ЕГЭ Математика (профиль)", slug="ege_math_profile_test", subject_id=subj_math.id, is_active=True)
        db.session.add(course_math)
        db.session.commit()

        ids = {
            "tutor_a_id": tutor_a.id,
            "tutor_b_id": tutor_b.id,
            "tutor_zero_id": tutor_zero.id,
            "st_a_id": st_a.student_id,
            "subj_math_id": subj_math.id,
            "course_math_id": course_math.id,
        }

    yield app, ids


def _login(client, username: str):
    resp = client.post("/login", data={"username": username, "password": "Pass1234!"}, follow_redirects=True)
    assert resp.status_code == 200
    return resp


def test_teacher_profile_replaces_student_python_novice_and_updates(ux_env):
    app, ids = ux_env
    client = app.test_client()
    _login(client, "ux_tutor_a")

    r = client.get("/workspace/profile")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "Профессиональный профиль и предметы" in body
    assert "Новичок в Python" not in body
    assert "@BooStudy_local_bot" not in body

    r_upd = client.post(
        "/api/teacher/profile/update",
        json={
            "full_name": "Павел Орлов",
            "specialization": "ЕГЭ Математика (профиль)",
            "subjects": ["ЕГЭ Математика (профиль)", "ОГЭ Математика"],
            "timezone": "Asia/Novosibirsk",
            "payout_details": "СБП +79990001122",
            "default_rate_rub": 2500,
        },
    )
    assert r_upd.status_code == 200

    from app.models import TeacherProfile, UserProfile
    with app.app_context():
        tp = TeacherProfile.query.filter_by(user_id=ids["tutor_a_id"]).first()
        up = UserProfile.query.filter_by(user_id=ids["tutor_a_id"]).first()
        assert tp is not None
        assert "ЕГЭ Математика (профиль)" in tp.get_subjects_list()
        assert tp.payout_details == "СБП +79990001122"
        assert tp.default_rate_rub == 2500
        assert up is not None and up.timezone == "Asia/Novosibirsk"


def test_teacher_todos_crud_db_and_isolation(ux_env):
    app, ids = ux_env
    client_a = app.test_client()
    _login(client_a, "ux_tutor_a")

    r_create = client_a.post("/api/teacher/todos", json={"title": "Проверить пробник по математике"})
    assert r_create.status_code == 201
    todo_id = r_create.get_json()["todo"]["id"]

    r_list = client_a.get("/api/teacher/todos")
    assert r_list.status_code == 200
    assert any(t["id"] == todo_id for t in r_list.get_json()["todos"])

    r_patch = client_a.patch(f"/api/teacher/todos/{todo_id}", json={"is_done": True})
    assert r_patch.status_code == 200
    assert r_patch.get_json()["todo"]["is_done"] is True

    # Tutor B cannot see, modify, or delete Tutor A's todo
    client_b = app.test_client()
    _login(client_b, "ux_tutor_b")
    assert not any(t["id"] == todo_id for t in client_b.get("/api/teacher/todos").get_json()["todos"])
    assert client_b.patch(f"/api/teacher/todos/{todo_id}", json={"is_done": False}).status_code == 403
    assert client_b.delete(f"/api/teacher/todos/{todo_id}").status_code == 403

    # Tutor A deletes own todo
    assert client_a.delete(f"/api/teacher/todos/{todo_id}").status_code == 200


def test_zero_state_dashboard_checklist_and_honest_metrics(ux_env):
    app, ids = ux_env
    client = app.test_client()
    _login(client, "ux_tutor_zero")

    r = client.get("/dashboard")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "Чек-лист быстрого старта" in body
    assert "Переменные и типы данных" not in body
    assert "100%" not in body.split("Посещаемость", 1)[1][:120]


def test_analytics_individual_tutor_real_data_no_fake_webinars(ux_env):
    app, ids = ux_env
    client = app.test_client()
    _login(client, "ux_tutor_a")

    r = client.get("/analytics")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "132 ч" not in body
    assert "Просмотрено в записи: 10 ч" not in body
    assert "Открыть полный список в CRM" not in body
    assert "84.0%" in body
    assert "Чужой Ученик Б" not in body


def test_self_serve_student_invite_with_subject_and_multisubject_course(ux_env):
    app, ids = ux_env
    from app.analytics.engine import AnalyticsEngine
    from app.models import Enrollment, User

    # ExamCourses.subject_id resolves math course to math Subject (not kege)
    with app.app_context():
        subj = AnalyticsEngine._subject_from_course(ids["course_math_id"])
        assert subj is not None and subj.id == ids["subj_math_id"]

    # Tutor cannot access admin task-formator
    client = app.test_client()
    _login(client, "ux_tutor_a")
    assert client.get("/admin/task-formator/legacy").status_code == 403

    # Generate student invite with subject
    r_inv = client.post("/api/teacher/invites/generate", json={"subject": "ЕГЭ Математика (профиль)"})
    assert r_inv.status_code == 200
    token = r_inv.get_json()["token"]
    assert r_inv.get_json()["subject"] == "ЕГЭ Математика (профиль)"

    # Register student via invite token -> Enrollment auto-bound to tutor_a with chosen subject
    st_client = app.test_client()
    r_reg = st_client.post(
        f"/register/student/{token}",
        data={
            "full_name": "Новый Ученик Математики",
            "username": "math_student_v346",
            "password": "StrongPassword1!",
            "password_confirm": "StrongPassword1!",
            "agree_offer": "on",
            "agree_consent": "on",
        },
        follow_redirects=False,
    )
    assert r_reg.status_code == 302

    with app.app_context():
        u = User.query.filter_by(username="math_student_v346").first()
        assert u is not None
        enr = Enrollment.query.filter_by(student_id=u.id, tutor_id=ids["tutor_a_id"]).first()
        assert enr is not None
        assert enr.subject == "ЕГЭ Математика (профиль)"
