"""Tests for v3.38.0: Part A hotfixes + BooStudy Live Stage 2 (Assignments/Submissions/Grading)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from app.realtime import (
    build_safe_assignment_payload,
    build_safe_submission_payload,
    emit_assignment_event,
    emit_submission_comment_event,
    emit_submission_event,
    targets_for_assignment,
    targets_for_submission,
)
from core.db_models import Assignment, AssignmentTask, FamilyTie, Lesson, Student, Submission, Tasks, User, db
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
    assert_template_parity,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_app(tmp_path, monkeypatch, *, sandbox_mode: bool = False, env: str = "production"):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / f"boo_live_v338_{'sb' if sandbox_mode else 'prod'}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-boo-live-v338")
    monkeypatch.setenv("CROSS_ENV_LOGIN_SECRET", "shared-hmac-secret-v338")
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
    app.config["CROSS_ENV_LOGIN_SECRET"] = "shared-hmac-secret-v338"
    monkeypatch.setenv("SANDBOX_MODE", "1" if sandbox_mode else "0")
    monkeypatch.setenv("ENVIRONMENT", env)
    monkeypatch.setenv("APP_ENV_MODE", "sandbox" if sandbox_mode else "production")
    app.config["SANDBOX_MODE"] = sandbox_mode
    app.config["ENVIRONMENT"] = env
    app.config["APP_ENV_MODE"] = "sandbox" if sandbox_mode else "production"
    with app.app_context():
        db.create_all()
    return app


def _make_user(username: str, role: str) -> User:
    u = User(
        username=username,
        role=role,
        email=f"{username}@boostudy.test",
        full_name=username.replace("_", " ").title(),
        is_active=True,
    )
    u.set_password("StrongPass123!")
    db.session.add(u)
    db.session.flush()
    return u


def _login(client, user: User, extra: dict | None = None):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True
        if extra:
            sess.update(extra)


def _seed_graph():
    teacher = _make_user("teacher_w", "tutor")
    student_user = _make_user("student_w", "student")
    parent_user = _make_user("parent_w", "parent")
    stranger_student = _make_user("stranger_s", "student")
    stranger_parent = _make_user("stranger_p", "parent")
    creator = _make_user("creator_w", "creator")

    st = Student(user_id=student_user.id, name="Мария Соколова", mentor_id=teacher.id, lessons_balance=6)
    st_other = Student(user_id=stranger_student.id, name="Чужой Ученик", mentor_id=creator.id, lessons_balance=1)
    db.session.add_all([st, st_other])
    db.session.flush()
    db.session.add(FamilyTie(parent_id=parent_user.id, student_id=student_user.id, is_confirmed=True))

    task = Tasks(
        task_number=1,
        content_html="<p>СЕКРЕТНОЕ_УСЛОВИЕ_ДО_СТАРТА</p>",
        answer="СЕКРЕТНЫЙ_КЛЮЧ_42",
    )
    db.session.add(task)
    db.session.flush()

    asgn = Assignment(
        title="ДЗ по рекурсии",
        description="Описание работы",
        assignment_type="homework",
        deadline=datetime.now(timezone.utc) + timedelta(days=2),
        created_by_id=teacher.id,
        hide_before_start=True,
        is_active=True,
    )
    db.session.add(asgn)
    db.session.flush()
    db.session.add(AssignmentTask(assignment_id=asgn.assignment_id, task_id=task.task_id, order_index=1, max_score=10))
    sub = Submission(
        assignment_id=asgn.assignment_id,
        student_id=st.student_id,
        status="ASSIGNED",
        max_score=10,
        total_score=7,  # Draft score must NOT leak before GRADED!
        teacher_feedback="ПРИВАТНАЯ_ЗАМЕТКА_ЧЕРНОВИК",
    )
    db.session.add(sub)
    db.session.commit()
    return {
        "teacher": teacher,
        "student_user": student_user,
        "parent_user": parent_user,
        "stranger_student": stranger_student,
        "stranger_parent": stranger_parent,
        "creator": creator,
        "student": st,
        "task": task,
        "assignment": asgn,
        "submission": sub,
    }


def test_part_a_timespace_24h_defaults_and_ui_fixes():
    teacher_js = (ROOT / "static/js/teacher-timespace-v5.js").read_text(encoding="utf-8")
    student_js = (ROOT / "static/js/student-timespace-v4.js").read_text(encoding="utf-8")
    drawer = (ROOT / "templates/sandbox/components/_sandbox_tools_drawer.html").read_text(encoding="utf-8")
    banner = (ROOT / "templates/sandbox/components/_impersonation_banner.html").read_text(encoding="utf-8")
    css = (ROOT / "static/css/boostudy-design-system.css").read_text(encoding="utf-8")

    # 24h defaults + migrated storage key
    assert "ttp_hours_range_v2" in teacher_js
    assert "safeStorageGet('ttp_hours_range_v2') || 'full'" in teacher_js
    assert "00:00–24:00 (Сутки)" in teacher_js
    assert "startHour: 0," in student_js and "endHour: 24," in student_js
    assert "00:00–24:00 (Сутки)" in student_js

    # Impersonation error banner suppression on /schedule
    assert "isImpersonating" in teacher_js
    assert "Личные данные недоступны в режиме имперсонации" in teacher_js

    # Force Mode modal safety
    assert "sbCloseForceModal" in drawer
    assert "sb-force-modal-close-x" in drawer
    assert "z-index: 10450" in drawer
    assert "Escape" in drawer
    assert "data-modal-close" in drawer

    # Collapsible & draggable impersonation banner
    assert "boo-imp-collapse-btn" in banner
    assert "boo-imp-expand-btn" in banner
    assert "boo_imp_banner_pos_v1" in banner
    assert "boo_imp_banner_collapsed_v1" in banner
    assert "Math.hypot(dx, dy) > 4" in banner

    # Student dashboard next-lesson title clipping fix
    assert "line-height: 1.28" in css
    assert "min-height: 196px" in css

    # Zero native confirm fallback in active homework-os-room.js
    hw_room_js = (ROOT / "static/task-workspace/homework-os-room.js").read_text(encoding="utf-8")
    assert "window.confirm(" not in hw_room_js


def test_part_a_dashboard_summary_updates_after_night_lesson_completed(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=True, env="sandbox")
    with app.app_context():
        g = _seed_graph()
        # Night lesson at 01:18 UTC
        night_dt = datetime.now(timezone.utc).replace(hour=1, minute=18, second=0, microsecond=0)
        lesson = Lesson(
            student_id=g["student"].student_id,
            teacher_id=g["teacher"].id,
            lesson_date=night_dt,
            duration=60,
            status="in_progress",
            topic="Ночной разбор графов 01:18",
        )
        db.session.add(lesson)
        db.session.commit()

        client = app.test_client()
        _login(client, g["student_user"])

        r1 = client.get("/api/live/dashboard-summary")
        assert r1.status_code == 200
        d1 = r1.get_json()
        assert d1["ok"] is True
        assert d1["active_lesson"] is not None
        assert d1["active_lesson"]["lesson_id"] == lesson.lesson_id
        assert "01:18" in d1["active_lesson"]["topic"]

        # Complete the lesson -> dashboard-summary reflects it immediately
        lesson.status = "completed"
        db.session.commit()

        r2 = client.get("/api/live/dashboard-summary")
        assert r2.status_code == 200
        d2 = r2.get_json()
        assert d2["active_lesson"] is None


def test_part_b_after_commit_rollback_and_env_isolation(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=False, env="production")
    with app.app_context():
        g = _seed_graph()
        captured = app.config["_LIVE_CAPTURED_EVENTS"]
        captured.clear()

        # Enqueue then rollback -> MUST NOT emit!
        emit_assignment_event("assignment.updated", g["assignment"], actor_id=g["teacher"].id, defer_to_commit=True)
        db.session.rollback()
        assert len(captured) == 0

        # Enqueue then commit -> MUST emit with env=prod!
        emit_assignment_event("assignment.created", g["assignment"], actor_id=g["teacher"].id, defer_to_commit=True)
        emit_assignment_event("assignment.assigned", g["assignment"], actor_id=g["teacher"].id, defer_to_commit=True)
        emit_assignment_event("assignment.archived", g["assignment"], actor_id=g["teacher"].id, defer_to_commit=True)
        emit_submission_event("submission.started", g["submission"], actor_id=g["student_user"].id, defer_to_commit=True)
        emit_submission_event("submission.submitted", g["submission"], actor_id=g["student_user"].id, defer_to_commit=True)
        emit_submission_event("submission.resubmitted", g["submission"], actor_id=g["student_user"].id, defer_to_commit=True)
        emit_submission_event("submission.returned", g["submission"], actor_id=g["teacher"].id, defer_to_commit=True)
        emit_submission_event("submission.graded", g["submission"], actor_id=g["teacher"].id, defer_to_commit=True)
        emit_submission_comment_event(
            g["submission"],
            comment_id=101,
            author_id=g["teacher"].id,
            author_name="Преподаватель",
            text="Комментарий для семьи",
            is_family=True,
            student=g["student"],
            defer_to_commit=True,
        )
        db.session.commit()

        types = [item["envelope"]["type"] for item in captured]
        for expected in (
            "assignment.created",
            "assignment.assigned",
            "assignment.archived",
            "submission.started",
            "submission.submitted",
            "submission.resubmitted",
            "submission.returned",
            "submission.graded",
            "submission.comment_added",
        ):
            assert expected in types, f"Missing event {expected}"

        # Every room strictly scoped to env=prod and ZERO strangers
        for item in captured:
            assert item["envelope"]["env"] == "prod"
            rooms = set(item["rooms"])
            assert f"prod:user:{g['stranger_student'].id}" not in rooms
            assert f"prod:user:{g['stranger_parent'].id}" not in rooms
            assert all(r.startswith("prod:") for r in rooms)


def test_part_b_privacy_no_leaks_and_teacher_only_comments(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=True, env="sandbox")
    with app.app_context():
        g = _seed_graph()
        asgn_payload = build_safe_assignment_payload(g["assignment"], audience="student", submission=g["submission"])
        assert asgn_payload["conditions_hidden"] is True
        assert asgn_payload["hide_before_start"] is True
        assert "СЕКРЕТНОЕ_УСЛОВИЕ_ДО_СТАРТА" not in str(asgn_payload)
        assert "СЕКРЕТНЫЙ_КЛЮЧ_42" not in str(asgn_payload)

        # Draft score & feedback must NOT leak while status is ASSIGNED/IN_PROGRESS/SUBMITTED
        sub_student = build_safe_submission_payload(g["submission"], audience="student", assignment=g["assignment"])
        assert sub_student["conditions_hidden"] is True
        assert sub_student["total_score"] is None
        assert "teacher_feedback" not in sub_student
        assert "ПРИВАТНАЯ_ЗАМЕТКА_ЧЕРНОВИК" not in str(sub_student)

        sub_parent = build_safe_submission_payload(g["submission"], audience="parent", assignment=g["assignment"])
        assert sub_parent["total_score"] is None
        assert "teacher_feedback" not in sub_parent

        # After grading -> student & parent receive final score and published comment
        g["submission"].status = "GRADED"
        db.session.commit()
        sub_graded = build_safe_submission_payload(g["submission"], audience="parent", assignment=g["assignment"])
        assert sub_graded["total_score"] == 7
        assert sub_graded["max_score"] == 10
        assert sub_graded["teacher_feedback"] == "ПРИВАТНАЯ_ЗАМЕТКА_ЧЕРНОВИК"

        # Teacher-only comment MUST NOT target student or parent
        captured = app.config["_LIVE_CAPTURED_EVENTS"]
        captured.clear()
        emit_submission_comment_event(
            g["submission"],
            comment_id=202,
            author_id=g["teacher"].id,
            text="Строго внутренняя заметка",
            teacher_only=True,
            defer_to_commit=True,
        )
        db.session.commit()
        assert len(captured) == 1
        rooms = set(captured[0]["rooms"])
        assert f"sandbox:user:{g['teacher'].id}" in rooms
        assert f"sandbox:user:{g['student_user'].id}" not in rooms
        assert f"sandbox:user:{g['parent_user'].id}" not in rooms

        # Targets helper sanity
        a_rooms = set(targets_for_assignment(g["assignment"]))
        s_rooms = set(targets_for_submission(g["submission"]))
        assert f"user:{g['parent_user'].id}" in a_rooms and f"user:{g['parent_user'].id}" in s_rooms
        assert f"user:{g['stranger_student'].id}" not in a_rooms and f"user:{g['stranger_parent'].id}" not in s_rooms


def test_part_b_rbac_on_live_endpoints(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=False, env="production")
    with app.app_context():
        g = _seed_graph()
        aid = g["assignment"].assignment_id
        sid = g["submission"].submission_id

        c_teacher = app.test_client()
        _login(c_teacher, g["teacher"])
        assert c_teacher.get(f"/api/live/assignment/{aid}").status_code == 200
        assert c_teacher.get(f"/api/live/submission/{sid}").status_code == 200
        assert c_teacher.get("/api/live/dashboard-summary").status_code == 200

        c_student = app.test_client()
        _login(c_student, g["student_user"])
        r_a = c_student.get(f"/api/live/assignment/{aid}")
        assert r_a.status_code == 200
        assert r_a.get_json()["assignment"]["conditions_hidden"] is True
        assert c_student.get(f"/api/live/submission/{sid}").status_code == 200

        c_parent = app.test_client()
        _login(c_parent, g["parent_user"])
        assert c_parent.get(f"/api/live/assignment/{aid}").status_code == 200
        assert c_parent.get(f"/api/live/submission/{sid}").status_code == 200
        assert c_parent.get("/api/live/dashboard-summary").status_code == 200

        # Strangers strictly 403!
        c_stranger_s = app.test_client()
        _login(c_stranger_s, g["stranger_student"])
        assert c_stranger_s.get(f"/api/live/assignment/{aid}").status_code == 403
        assert c_stranger_s.get(f"/api/live/submission/{sid}").status_code == 403

        c_stranger_p = app.test_client()
        _login(c_stranger_p, g["stranger_parent"])
        assert c_stranger_p.get(f"/api/live/assignment/{aid}").status_code == 403
        assert c_stranger_p.get(f"/api/live/submission/{sid}").status_code == 403


def test_prod_parity_template_map_preserved():
    assert_template_parity("student:/dashboard", "sandbox/student_dashboard.html")
    assert_template_parity("tutor:/dashboard", "sandbox/dashboard_teacher.html")
    assert_template_parity("parent:/parents/dashboard", "sandbox/parents_dashboard.html")
    assert_template_parity("student:/schedule", "sandbox/student_timespace_v4.html")
    assert_template_parity("tutor:/schedule", "sandbox/teacher_timespace_v5.html")
    assert_template_parity("tutor:/assignments", "assignments_list.html")
