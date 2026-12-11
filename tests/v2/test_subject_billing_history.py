"""Regression suite for Part A (Subject Integrity), Part B (Billing), and Part C (Student History)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.lessons.lifecycle import deduct_lesson_balance, transition_lesson_status
from app.models import (
    Course,
    Enrollment,
    Lesson,
    Student,
    StudentCourseEnrollment,
    User,
    UserSubscription,
    db,
)
from app.schedule.ownership_service import get_accessible_students_for_teacher
from .conftest import login_as


def _seed_multisubject_world(app):
    with app.app_context():
        creator = User(username="creator_sbh", email="creator_sbh@test.local", role="creator", password_hash="x", is_active=True)
        tutor_cs = User(username="tutor_cs_sbh", email="tutor_cs_sbh@test.local", role="tutor", password_hash="x", is_active=True)
        tutor_math = User(username="tutor_math_sbh", email="tutor_math_sbh@test.local", role="tutor", password_hash="x", is_active=True)
        st_user = User(username="student_sbh", email="student_sbh@test.local", role="student", password_hash="x", is_active=True)
        db.session.add_all([creator, tutor_cs, tutor_math, st_user])
        db.session.flush()

        c_inf = Course(slug="ege-inf-sbh", title="ЕГЭ по информатике", is_active=True)
        c_math = Course(slug="ege-math-sbh", title="ЕГЭ-2027: профильная математика", is_active=True)
        db.session.add_all([c_inf, c_math])
        db.session.flush()

        student = Student(
            name="Мультипредметный Ученик",
            user_id=st_user.id,
            mentor_id=creator.id,
            lessons_balance=0,
            is_active=True,
        )
        db.session.add(student)
        db.session.flush()

        sub_inf = UserSubscription(user_id=st_user.id, status="active", exam="ege", subject="inf", lessons_remaining=8)
        sub_math = UserSubscription(user_id=st_user.id, status="active", exam="ege", subject="math", lessons_remaining=8)
        db.session.add_all([sub_inf, sub_math])

        db.session.add_all([
            StudentCourseEnrollment(student_id=student.student_id, course_id=c_inf.id, is_active=True),
            StudentCourseEnrollment(student_id=student.student_id, course_id=c_math.id, is_active=True),
        ])
        db.session.commit()

        return {
            "creator_id": creator.id,
            "tutor_cs_id": tutor_cs.id,
            "tutor_math_id": tutor_math.id,
            "student_user_id": st_user.id,
            "student_id": student.student_id,
            "c_inf_id": c_inf.id,
            "c_math_id": c_math.id,
            "sub_inf_id": sub_inf.subscription_id,
            "sub_math_id": sub_math.subscription_id,
        }


def test_part_a_multisubject_options_and_strict_validation(app):
    ids = _seed_multisubject_world(app)
    with app.app_context():
        creator = db.session.get(User, ids["creator_id"])
        students = get_accessible_students_for_teacher(creator, include_all_for_admin=False)
        assert len(students) == 1
        st_entry = students[0]
        assert set(st_entry["subjects"]) == {"Информатика", "Математика"}
        opts = {o["subject"]: o for o in st_entry["subject_options"]}
        assert opts["Информатика"]["exam_course_id"] == ids["c_inf_id"]
        assert opts["Информатика"]["lessons_remaining"] == 8
        assert opts["Математика"]["exam_course_id"] == ids["c_math_id"]
        assert opts["Математика"]["lessons_remaining"] == 8

    client = app.test_client()
    login_as(client, ids["creator_id"], "creator")

    start_utc = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0).isoformat()

    # Arbitrary "Биология" MUST be rejected with 400
    bad_resp = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": ids["student_id"],
            "subject": "Биология",
            "start_time_utc": start_utc,
            "duration": 60,
            "ignore_availability": True,
        },
    )
    assert bad_resp.status_code == 400

    # Valid direction via exam_course_id succeeds and binds exam_course_id
    ok_resp = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": ids["student_id"],
            "subject": "Математика",
            "exam_course_id": ids["c_math_id"],
            "start_time_utc": start_utc,
            "duration": 120,
            "ignore_availability": True,
        },
    )
    assert ok_resp.status_code in (200, 201)
    lesson_id = ok_resp.get_json()["lesson_id"]

    with app.app_context():
        lesson = db.session.get(Lesson, lesson_id)
        assert lesson.subject == "Математика"
        assert lesson.exam_course_id == ids["c_math_id"]

    # Reject subject change on completed lesson
    with app.app_context():
        lesson = db.session.get(Lesson, lesson_id)
        transition_lesson_status(
            lesson,
            "completed",
            source="test_suite",
            reason="confirm",
            actor_user_id=ids["creator_id"],
            conducted_confirmation_reason="Подтверждено в тесте",
        )
        db.session.commit()

    lock_resp = client.post(
        f"/api/schedule/update_lesson/{lesson_id}",
        json={"subject": "Информатика", "exam_course_id": ids["c_inf_id"]},
    )
    assert lock_resp.status_code == 409


def test_part_b_multisubject_billing_no_double_deduction_and_no_inf_fallback(app):
    ids = _seed_multisubject_world(app)
    with app.app_context():
        l_inf = Lesson(
            student_id=ids["student_id"],
            teacher_id=ids["creator_id"],
            subject="Информатика",
            exam_course_id=ids["c_inf_id"],
            lesson_date=datetime.utcnow() - timedelta(days=1),
            duration=60,
            lesson_type="regular",
            status="in_progress",
        )
        l_math = Lesson(
            student_id=ids["student_id"],
            teacher_id=ids["creator_id"],
            subject="Математика",
            exam_course_id=ids["c_math_id"],
            lesson_date=datetime.utcnow() - timedelta(days=1),
            duration=120,
            lesson_type="regular",
            status="in_progress",
        )
        l_test = Lesson(
            student_id=ids["student_id"],
            teacher_id=ids["creator_id"],
            subject="Математика",
            exam_course_id=ids["c_math_id"],
            lesson_date=datetime.utcnow() - timedelta(days=1),
            duration=60,
            lesson_type="test",
            status="in_progress",
        )
        l_unknown = Lesson(
            student_id=ids["student_id"],
            teacher_id=ids["creator_id"],
            subject="Биология",
            lesson_date=datetime.utcnow() - timedelta(days=1),
            duration=60,
            lesson_type="regular",
            status="in_progress",
        )
        db.session.add_all([l_inf, l_math, l_test, l_unknown])
        db.session.commit()

        # 60m inf -> deducts 1 from sub_inf (8 -> 7); student.lessons_balance stays 0!
        transition_lesson_status(
            l_inf, "completed", source="test", reason="done",
            actor_user_id=ids["creator_id"], conducted_confirmation_reason="Подтверждено в тесте",
        )
        # Idempotent retry does not double deduct
        assert deduct_lesson_balance(l_inf, source="test", actor_user_id=ids["creator_id"]) is None

        # 120m math -> deducts 2 from sub_math (8 -> 6); student.lessons_balance stays 0!
        transition_lesson_status(
            l_math, "completed", source="test", reason="done",
            actor_user_id=ids["creator_id"], conducted_confirmation_reason="Подтверждено в тесте",
        )

        # test lesson -> skips deduction
        transition_lesson_status(
            l_test, "completed", source="test", reason="done",
            actor_user_id=ids["creator_id"], conducted_confirmation_reason="Подтверждено в тесте",
        )

        # unknown subject -> MUST NOT silently deduct from inf!
        transition_lesson_status(
            l_unknown, "completed", source="test", reason="done",
            actor_user_id=ids["creator_id"], conducted_confirmation_reason="Подтверждено в тесте",
        )
        db.session.commit()

        sub_inf = db.session.get(UserSubscription, ids["sub_inf_id"])
        sub_math = db.session.get(UserSubscription, ids["sub_math_id"])
        st = db.session.get(Student, ids["student_id"])
        assert sub_inf.lessons_remaining == 7
        assert sub_math.lessons_remaining == 6
        assert st.lessons_balance == -1  # Only l_unknown fell back to student_manual, NEVER sub_inf!

        # Introductory / trial / free / cancelled / rescheduled lessons MUST NOT deduct balance
        for non_billable_type in ("introductory", "trial", "free"):
            l_nb = Lesson(
                student_id=ids["student_id"],
                teacher_id=ids["creator_id"],
                subject="Математика",
                exam_course_id=ids["c_math_id"],
                lesson_date=datetime.utcnow() - timedelta(hours=2),
                duration=60,
                lesson_type=non_billable_type,
                status="in_progress",
            )
            db.session.add(l_nb)
            db.session.flush()
            transition_lesson_status(
                l_nb, "completed", source="test", reason="done",
                actor_user_id=ids["creator_id"], conducted_confirmation_reason="Пробное без списания",
            )

        l_cancel = Lesson(
            student_id=ids["student_id"],
            teacher_id=ids["creator_id"],
            subject="Математика",
            exam_course_id=ids["c_math_id"],
            lesson_date=datetime.utcnow() + timedelta(days=1),
            duration=60,
            lesson_type="regular",
            status="planned",
        )
        db.session.add(l_cancel)
        db.session.flush()
        transition_lesson_status(
            l_cancel, "cancelled", source="test", reason="cancel",
            actor_user_id=ids["creator_id"],
        )
        db.session.commit()
        assert db.session.get(UserSubscription, ids["sub_math_id"]).lessons_remaining == 6
        assert db.session.get(Student, ids["student_id"]).lessons_balance == -1


def test_part_c_student_history_55_lessons_pagination_filters_and_rbac(app):
    ids = _seed_multisubject_world(app)
    with app.app_context():
        db.session.add_all([
            Enrollment(student_id=ids["student_user_id"], tutor_id=ids["tutor_cs_id"], subject="Информатика", status="active"),
            Enrollment(student_id=ids["student_user_id"], tutor_id=ids["tutor_math_id"], subject="Математика", status="active"),
        ])
        now = datetime.utcnow()
        lessons = []
        for idx in range(55):
            is_math = idx % 2 == 1
            st_status = "completed" if idx < 40 else ("planned" if idx < 50 else "cancelled")
            lessons.append(
                Lesson(
                    student_id=ids["student_id"],
                    teacher_id=ids["tutor_math_id"] if is_math else ids["tutor_cs_id"],
                    subject="Математика" if is_math else "Информатика",
                    exam_course_id=ids["c_math_id"] if is_math else ids["c_inf_id"],
                    topic=f"Тема урока #{idx + 1} {'Производная' if is_math else 'Графы'}",
                    lesson_date=now - timedelta(days=55 - idx),
                    duration=90 if is_math else 60,
                    status=st_status,
                    balance_deducted=(st_status == "completed"),
                )
            )
        db.session.add_all(lessons)
        db.session.commit()

    client = app.test_client()
    login_as(client, ids["creator_id"], "creator")

    dash = client.get(f"/student/{ids['student_id']}/dashboard")
    assert dash.status_code == 200
    html = dash.get_data(as_text=True)
    assert "История обучения и уроки" in html
    assert "Проведён" in html
    assert "Запланирован" in html

    p1 = client.get(f"/api/students/{ids['student_id']}/lessons-history?page=1&per_page=20").get_json()
    p2 = client.get(f"/api/students/{ids['student_id']}/lessons-history?page=2&per_page=20").get_json()
    p3 = client.get(f"/api/students/{ids['student_id']}/lessons-history?page=3&per_page=20").get_json()
    assert len(p1["items"]) == 20 and p1["pagination"]["has_more"] is True
    assert len(p2["items"]) == 20 and p2["pagination"]["has_more"] is True
    assert len(p3["items"]) == 15 and p3["pagination"]["has_more"] is False
    assert p1["summary"]["total_count"] == 55
    assert p1["summary"]["completed_count"] == 40

    # Search + subject filter
    q_math = client.get(
        f"/api/students/{ids['student_id']}/lessons-history?q=Производная&status=completed"
    ).get_json()
    assert q_math["pagination"]["total"] > 0
    assert all(item["subject"] == "Математика" and item["status"] == "completed" for item in q_math["items"])

    # Tutor RBAC isolation: tutor_cs must ONLY see CS lessons, never Math tutor's lessons
    tutor_client = app.test_client()
    login_as(tutor_client, ids["tutor_cs_id"], "tutor")
    t_hist = tutor_client.get(f"/api/students/{ids['student_id']}/lessons-history?per_page=100").get_json()
    assert t_hist["summary"]["total_count"] == 28
    assert all(item["teacher_id"] == ids["tutor_cs_id"] for item in t_hist["items"])
