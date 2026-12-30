"""Regression & Stage 3 tests for BooStudy Live v3.39.0 + active lesson priority fix."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

from app import create_app
from core.db_models import (
    Course,
    FamilyTie,
    Lesson,
    LibraryMaterial,
    Student,
    StudentCourseEnrollment,
    TheoryBlock,
    User,
    db,
)
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
    assert_template_parity,
)


def _make_app(tmp_path, monkeypatch, *, env_mode="sandbox"):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / f"live_stage3_{env_mode}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-stage3-v3390")
    monkeypatch.setenv("CROSS_ENV_LOGIN_SECRET", "shared-hmac-stage3-v3390")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_ENV_MODE", "local")

    app = create_app()
    apply_prod_feature_flags_app(app)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["LIVE_CAPTURE_EVENTS"] = True
    app.config["_LIVE_CAPTURED_EVENTS"] = []
    is_sandbox = env_mode == "sandbox"
    monkeypatch.setenv("SANDBOX_MODE", "1" if is_sandbox else "0")
    monkeypatch.setenv("ENVIRONMENT", env_mode)
    monkeypatch.setenv("APP_ENV_MODE", env_mode)
    app.config["SANDBOX_MODE"] = is_sandbox
    app.config["ENVIRONMENT"] = env_mode
    app.config["APP_ENV_MODE"] = env_mode
    with app.app_context():
        db.create_all()
    return app


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _seed(app):
    with app.app_context():
        creator = User(username="creator_s3", role="creator", email="c@s3.test", full_name="Creator", is_active=True)
        creator.set_password("StrongPass123!")
        teacher = User(username="teacher_s3", role="tutor", email="t@s3.test", full_name="Teacher", is_active=True)
        teacher.set_password("StrongPass123!")
        st1_u = User(username="student1_s3", role="student", email="s1@s3.test", full_name="Ученик Первый", is_active=True)
        st1_u.set_password("StrongPass123!")
        st1_u.parent_link_code = "CODE-S1-339"
        st2_u = User(username="student2_s3", role="student", email="s2@s3.test", full_name="Ученик Второй", is_active=True)
        st2_u.set_password("StrongPass123!")
        parent_u = User(username="parent_s3", role="parent", email="p@s3.test", full_name="Родитель", is_active=True)
        parent_u.set_password("StrongPass123!")
        db.session.add_all([creator, teacher, st1_u, st2_u, parent_u])
        db.session.flush()

        st1 = Student(user_id=st1_u.id, name="Ученик Первый", mentor_id=teacher.id, lessons_balance=10)
        st2 = Student(user_id=st2_u.id, name="Ученик Второй", mentor_id=None, lessons_balance=5)
        db.session.add_all([st1, st2])
        db.session.flush()

        course = Course(title="Курс Python v3.39", slug="python-v339", is_active=True)
        db.session.add(course)
        db.session.flush()
        blk = TheoryBlock(
            course_id=course.id,
            task_number=1,
            position=1,
            title="Введение",
            content="<!--status:published-->\nПривет, мир!",
            author_id=creator.id,
        )
        db.session.add(blk)
        db.session.commit()
        return {
            "creator_id": creator.id,
            "teacher_id": teacher.id,
            "st1_uid": st1_u.id,
            "st1_id": st1.student_id,
            "st2_uid": st2_u.id,
            "st2_id": st2.student_id,
            "parent_uid": parent_u.id,
            "course_id": course.id,
            "block_id": blk.id,
        }


def test_part_a_future_in_progress_lesson_wins_over_completed_and_skips_zombie(tmp_path, monkeypatch):
    """Часть A: урок на +28ч, переведённый в in_progress сейчас, ВСЕГДА выигрывает у completed 'тест'.
    Старый зомби-урок in_progress (2 дня назад) по-прежнему отсекается."""
    app = _make_app(tmp_path, monkeypatch)
    g = _seed(app)
    now = datetime.now(timezone.utc)

    with app.app_context():
        zombie = Lesson(
            student_id=g["st1_id"],
            teacher_id=g["creator_id"],
            lesson_date=now - timedelta(days=2),
            started_at=now - timedelta(days=2),
            updated_at=now - timedelta(days=2),
            duration=60,
            status="in_progress",
            topic="Старый зомби",
        )
        done = Lesson(
            student_id=g["st1_id"],
            teacher_id=g["teacher_id"],
            lesson_date=now - timedelta(hours=3),
            duration=60,
            status="completed",
            topic="тест",
        )
        tomorrow = Lesson(
            student_id=g["st1_id"],
            teacher_id=g["teacher_id"],
            lesson_date=now + timedelta(hours=28),
            duration=60,
            status="planned",
            topic="Занятие по расписанию",
        )
        db.session.add_all([zombie, done, tomorrow])
        db.session.commit()
        tomorrow_id = tomorrow.lesson_id

    c_teacher = app.test_client()
    c_student = app.test_client()
    _login(c_teacher, g["teacher_id"])
    _login(c_student, g["st1_uid"])

    # До запуска: нет active_lesson (зомби отсечён), upcoming_lesson = tomorrow
    live_before = c_student.get("/api/live/dashboard-summary").get_json()
    assert live_before["active_lesson"] is None
    assert live_before["upcoming_lesson"]["lesson_id"] == tomorrow_id

    # Преподаватель запускает завтрашний урок через /lesson/<id>/start
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_start = c_teacher.post(f"/lesson/{tomorrow_id}/start", json={}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r_start.status_code == 200, r_start.get_data(as_text=True)

    # Обязательно опубликовано live-событие schedule.lesson_status_changed для ученика
    status_evts = [
        e for e in app.config["_LIVE_CAPTURED_EVENTS"]
        if e["envelope"]["type"] == "schedule.lesson_status_changed"
    ]
    assert status_evts, "Expected schedule.lesson_status_changed after /lesson/<id>/start"
    assert f"sandbox:user:{g['st1_uid']}" in status_evts[-1]["rooms"]

    # И SSR /dashboard, и /api/live/dashboard-summary показывают именно tomorrow ("Сейчас идёт урок")!
    ssr = c_student.get("/dashboard").get_data(as_text=True)
    live_after = c_student.get("/api/live/dashboard-summary").get_json()
    assert live_after["active_lesson"] is not None
    assert live_after["active_lesson"]["lesson_id"] == tomorrow_id
    assert live_after["active_lesson"]["topic"] == "Занятие по расписанию"
    assert live_after["active_lesson"]["room_url"] == f"/lesson/{tomorrow_id}/room"
    assert live_after["next_lesson"]["lesson_id"] == tomorrow_id
    assert '<span class="student-dashboard-kicker-label">Сейчас идёт урок</span>' in ssr
    assert "Занятие по расписанию" in ssr
    assert "Старый зомби" not in ssr


def test_part_b_events_rbac_privacy_and_env_isolation(tmp_path, monkeypatch):
    """Часть B: события student.*, file.*, theory.*, family.*, RBAC 403 и приватность между учениками."""
    app = _make_app(tmp_path, monkeypatch, env_mode="sandbox")
    g = _seed(app)

    c_teacher = app.test_client()
    c_creator = app.test_client()
    c_s1 = app.test_client()
    c_s2 = app.test_client()
    c_parent = app.test_client()
    _login(c_teacher, g["teacher_id"])
    _login(c_creator, g["creator_id"])
    _login(c_s1, g["st1_uid"])
    _login(c_s2, g["st2_uid"])
    _login(c_parent, g["parent_uid"])

    # 1. Family tie link -> family.tie_created
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_link = c_parent.post("/api/parent/link_child", json={"student_code_or_email": "CODE-S1-339"})
    assert r_link.status_code == 200
    fam_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "family.tie_created"]
    assert fam_evts
    assert f"sandbox:user:{g['parent_uid']}" in fam_evts[-1]["rooms"]
    assert f"sandbox:user:{g['st1_uid']}" in fam_evts[-1]["rooms"]
    assert f"sandbox:user:{g['st2_uid']}" not in fam_evts[-1]["rooms"]

    # 2. Private LibraryMaterial -> does NOT leak to student1 or student2; RBAC 403
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_priv = c_teacher.post(
        "/api/teacher/materials/upload",
        data={
            "title": "Секретный черновик",
            "category": "materials",
            "is_visible_to_students": "0",
            "file": (io.BytesIO(b"secret"), "secret.txt"),
        },
        content_type="multipart/form-data",
    )
    assert r_priv.status_code == 201, r_priv.get_data(as_text=True)
    priv_id = r_priv.get_json()["material"]["id"]
    f_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "file.uploaded"]
    assert f_evts
    assert f"sandbox:user:{g['st1_uid']}" not in f_evts[-1]["rooms"]
    assert f"sandbox:user:{g['st2_uid']}" not in f_evts[-1]["rooms"]
    assert c_s1.get(f"/api/live/files/{priv_id}").status_code == 403
    assert c_s2.get(f"/api/live/files/{priv_id}").status_code == 403

    # 3. Visible LibraryMaterial -> goes to teacher's student #1 & parent, NOT unrelated student #2
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_pub = c_teacher.post(
        "/api/teacher/materials/upload",
        data={
            "title": "Шпаргалка ЕГЭ",
            "category": "materials",
            "is_visible_to_students": "1",
            "file": (io.BytesIO(b"notes"), "guide.txt"),
        },
        content_type="multipart/form-data",
    )
    assert r_pub.status_code == 201
    pub_id = r_pub.get_json()["material"]["id"]
    f_pub = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "file.uploaded"]
    assert f_pub
    assert f"sandbox:user:{g['st1_uid']}" in f_pub[-1]["rooms"]
    assert f"sandbox:user:{g['parent_uid']}" in f_pub[-1]["rooms"]
    assert f"sandbox:user:{g['st2_uid']}" not in f_pub[-1]["rooms"]
    assert c_s1.get(f"/api/live/files/{pub_id}").status_code == 200
    assert c_s2.get(f"/api/live/files/{pub_id}").status_code == 403

    # 4. Theory course access grant -> ONLY student #1 & parent receive theory.access_changed; NOT student #2
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_enr = c_creator.post(
        "/theory/api/manage/student/course-status",
        json={"student_id": g["st1_id"], "course_id": g["course_id"], "status": "active"},
    )
    assert r_enr.status_code == 200, r_enr.get_data(as_text=True)
    t_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "theory.access_changed"]
    assert t_evts
    assert f"sandbox:user:{g['st1_uid']}" in t_evts[-1]["rooms"]
    assert f"sandbox:user:{g['st2_uid']}" not in t_evts[-1]["rooms"]
    assert len(c_s1.get("/api/live/theory-courses").get_json()["courses"]) == 1
    assert len(c_s2.get("/api/live/theory-courses").get_json()["courses"]) == 0

    # 5. Student RBAC on /api/live/student/<id>
    assert c_s1.get(f"/api/live/student/{g['st1_id']}").status_code == 200
    assert c_parent.get(f"/api/live/student/{g['st1_id']}").status_code == 200
    assert c_s2.get(f"/api/live/student/{g['st1_id']}").status_code == 403

    # 6. Student tutor unlink -> student.updated
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_unlink = c_teacher.post(f"/api/students/{g['st1_id']}/unlink_tutor")
    assert r_unlink.status_code == 200
    st_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "student.updated"]
    assert st_evts
    assert all(r.startswith("sandbox:") for r in st_evts[-1]["rooms"])

    # 7. Family tie remove -> family.tie_removed
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    r_fam_rm = c_parent.delete(f"/api/parent/unlink_child/{g['st1_uid']}")
    assert r_fam_rm.status_code == 200
    fam_rm_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "family.tie_removed"]
    assert fam_rm_evts


def test_part_b_prod_parity_templates():
    assert_template_parity("student:/dashboard", "sandbox/student_dashboard.html")
    assert_template_parity("tutor:/students", "sandbox/students.html")
    assert_template_parity("tutor:/library", "main/library.html")
    assert_template_parity("student:/theory", "sandbox/theory_experience.html")
    assert_template_parity("parent:/parents/dashboard", "sandbox/parents_dashboard.html")
