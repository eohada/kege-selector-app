from datetime import datetime, timedelta, timezone

from app.models import (
    Assignment,
    AssignmentTask,
    Enrollment,
    GroupStudent,
    Lesson,
    SchoolGroup,
    Student,
    Submission,
    Tasks,
    User,
    UserNotification,
    db,
)
from app.notifications.service import notify_user
from app.qa.classification import audit_and_classify_qa_data
from app.utils.qa_visibility import get_qa_visibility_mode

from .conftest import login_as


def _seed_real_and_qa_world(app, role_users):
    with app.app_context():
        real_tutor = db.session.get(User, role_users["tutor_id"])
        real_student_u = db.session.get(User, role_users["student_user_id"])
        real_student = db.session.get(Student, role_users["student_id"])
        creator = db.session.get(User, role_users["creator_id"])

        real_student.name = "Реальный Ученик Алексей"
        if not Enrollment.query.filter_by(tutor_id=real_tutor.id, student_id=real_student_u.id).first():
            db.session.add(Enrollment(tutor_id=real_tutor.id, student_id=real_student_u.id, subject="Информатика", status="active"))

        # QA users (teacher + primary student + ambiguous user not auto-marked)
        qa_teacher = User(
            username="qa_accept_teacher",
            email="qa_teacher@qa.example.invalid",
            role="tutor",
            is_active=True,
            is_qa_pool=True,
        )
        qa_student_u = User(
            username="qa_accept_student",
            email="qa_student@qa.example.invalid",
            role="student",
            is_active=True,
            is_qa_pool=True,
        )
        qa_unmarked_seed = User(
            username="qa_accept_pool_01",
            email="pool01@qa.example.invalid",
            role="student",
            is_active=True,
            is_qa_pool=False,  # Deliberately unmarked to verify dry-run/apply classification
        )
        ambiguous_user = User(
            username="qa_custom_manual_check",
            email="manual@real-school.ru",
            role="student",
            is_active=True,
            is_qa_pool=False,
        )
        db.session.add_all([qa_teacher, qa_student_u, qa_unmarked_seed, ambiguous_user])
        db.session.flush()

        qa_student = Student(user_id=qa_student_u.id, name="QA Тестовый Ученик", is_active=True)
        ambiguous_student = Student(user_id=ambiguous_user.id, name="Неоднозначный Пользователь", is_active=True)
        db.session.add_all([qa_student, ambiguous_student])
        db.session.flush()

        db.session.add(Enrollment(tutor_id=qa_teacher.id, student_id=qa_student_u.id, subject="Информатика", status="active"))

        now = datetime.now(timezone.utc)
        real_lesson = Lesson(
            student_id=real_student.student_id,
            teacher_id=real_tutor.id,
            lesson_date=(now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0, tzinfo=None),
            duration=60,
            status="planned",
            topic="Реальный Урок Разбор 17",
            subject="Информатика",
        )
        qa_lesson = Lesson(
            student_id=qa_student.student_id,
            teacher_id=qa_teacher.id,
            lesson_date=(now + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0, tzinfo=None),
            duration=60,
            status="planned",
            topic="QA Тестовый Урок",
            subject="Информатика",
        )
        db.session.add_all([real_lesson, qa_lesson])

        task = Tasks(task_number=1, content_html="<p>Q</p>", answer="1", max_score=1)
        db.session.add(task)
        db.session.flush()

        real_assign = Assignment(
            title="Реальная Домашняя Работа",
            assignment_type="homework",
            deadline=now + timedelta(days=2),
            created_by_id=real_tutor.id,
            is_active=True,
        )
        qa_assign = Assignment(
            title="QA Синтетическая Работа",
            assignment_type="homework",
            deadline=now + timedelta(days=2),
            created_by_id=qa_teacher.id,
            is_active=True,
        )
        db.session.add_all([real_assign, qa_assign])
        db.session.flush()

        db.session.add_all([
            AssignmentTask(assignment_id=real_assign.assignment_id, task_id=task.task_id, order_index=1, max_score=1),
            AssignmentTask(assignment_id=qa_assign.assignment_id, task_id=task.task_id, order_index=1, max_score=1),
        ])
        db.session.add_all([
            Submission(assignment_id=real_assign.assignment_id, student_id=real_student.student_id, status="SUBMITTED"),
            Submission(assignment_id=qa_assign.assignment_id, student_id=qa_student.student_id, status="SUBMITTED"),
        ])

        real_group = SchoolGroup(title="Реальная Группа", owner_user_id=real_tutor.id, status="active")
        qa_group = SchoolGroup(title="QA Тестовая Группа", owner_user_id=qa_teacher.id, status="active")
        db.session.add_all([real_group, qa_group])
        db.session.flush()
        db.session.add_all([
            GroupStudent(group_id=real_group.group_id, student_id=real_student.student_id),
            GroupStudent(group_id=qa_group.group_id, student_id=qa_student.student_id),
        ])
        db.session.commit()

        return {
            "creator_id": creator.id,
            "real_tutor_id": real_tutor.id,
            "real_student_id": real_student.student_id,
            "real_student_user_id": real_student_u.id,
            "qa_teacher_id": qa_teacher.id,
            "qa_student_id": qa_student.student_id,
            "qa_student_user_id": qa_student_u.id,
            "qa_unmarked_id": qa_unmarked_seed.id,
            "ambiguous_id": ambiguous_user.id,
            "real_lesson_id": real_lesson.lesson_id,
            "qa_lesson_id": qa_lesson.lesson_id,
        }


def test_creator_qa_visibility_modes_across_modules(app, client, role_users):
    fx = _seed_real_and_qa_world(app, role_users)
    today = datetime.now(timezone.utc).date()
    start_str = (today - timedelta(days=1)).isoformat()
    end_str = (today + timedelta(days=5)).isoformat()

    # 1. Creator defaults strictly to 'real' mode
    login_as(client, fx["creator_id"], "creator")
    mode_resp = client.get("/api/creator/qa-visibility")
    assert mode_resp.status_code == 200
    assert mode_resp.get_json()["mode"] == "real"

    # Dashboard KPIs & HTML exclude QA
    dash_html = client.get("/dashboard").data.decode("utf-8")
    assert "QA Тестовый Ученик" not in dash_html
    assert "QA Тестовый Урок" not in dash_html
    assert "Реальный Ученик Алексей" in dash_html

    # Admin users API & HTML exclude QA
    users_api_real = client.get("/api/users").get_json()["users"]
    usernames_real = {u["username"] for u in users_api_real}
    assert "qa_accept_teacher" not in usernames_real
    assert "qa_accept_student" not in usernames_real

    admin_users_html = client.get("/admin/users").data.decode("utf-8")
    assert "qa_accept_teacher" not in admin_users_html

    # Schedule calendar-items excludes QA lessons & QA teachers in 'real' mode
    cal_real = client.get(
        "/api/schedule/calendar-items",
        query_string={"start": start_str, "end": end_str, "teacher_scope": "all"},
    ).get_json()
    topics_real = {item["title"] for item in cal_real["items"]}
    assert "Реальный Урок Разбор 17" in topics_real
    assert "QA Тестовый Урок" not in topics_real

    sched_html_real = client.get("/schedule").data.decode("utf-8")
    assert "qa_accept_teacher" not in sched_html_real

    # Assignments & global search exclude QA in 'real' mode
    assign_real = client.get("/assignments").data.decode("utf-8")
    assert "Реальная Домашняя Работа" in assign_real
    assert "QA Синтетическая Работа" not in assign_real

    search_real = client.get("/api/global-search", query_string={"q": "QA"}).get_json()["results"]
    assert all(s["name"] != "QA Тестовый Ученик" for s in search_real["students"])
    assert all(l["topic"] != "QA Тестовый Урок" for l in search_real["lessons"])

    # 2. Switch Creator to 'qa' mode -> persists in session, shows ONLY QA
    sw_qa = client.post("/api/creator/qa-visibility", json={"mode": "qa"})
    assert sw_qa.status_code == 200
    assert sw_qa.get_json()["mode"] == "qa"
    assert client.get("/api/creator/qa-visibility").get_json()["mode"] == "qa"

    cal_qa = client.get(
        "/api/schedule/calendar-items",
        query_string={"start": start_str, "end": end_str, "teacher_scope": "all"},
    ).get_json()
    topics_qa = {item["title"] for item in cal_qa["items"]}
    assert "QA Тестовый Урок" in topics_qa
    assert "Реальный Урок Разбор 17" not in topics_qa

    users_api_qa = client.get("/api/users").get_json()["users"]
    usernames_qa = {u["username"] for u in users_api_qa}
    assert {"qa_accept_teacher", "qa_accept_student"}.issubset(usernames_qa)
    assert all(u["is_qa_pool"] is True for u in users_api_qa)

    assign_qa = client.get("/assignments").data.decode("utf-8")
    assert "QA Синтетическая Работа" in assign_qa
    assert "Реальная Домашняя Работа" not in assign_qa

    # 3. Switch Creator to 'all' mode -> shows both with QA tags/badges
    sw_all = client.post("/api/creator/qa-visibility", json={"mode": "all"})
    assert sw_all.status_code == 200
    cal_all = client.get(
        "/api/schedule/calendar-items",
        query_string={"start": start_str, "end": end_str, "teacher_scope": "all"},
    ).get_json()
    by_title = {item["title"]: item for item in cal_all["items"]}
    assert "Реальный Урок Разбор 17" in by_title
    assert "QA Тестовый Урок" in by_title
    assert by_title["QA Тестовый Урок"]["metadata"]["is_qa"] is True
    assert by_title["Реальный Урок Разбор 17"]["metadata"]["is_qa"] is False

    admin_users_all_html = client.get("/admin/users").data.decode("utf-8")
    assert "Тестовый" in admin_users_all_html

    # Reset back to 'real'
    assert client.post("/api/creator/qa-visibility", json={"mode": "real"}).status_code == 200


def test_qa_accounts_work_normally_and_non_admins_cannot_toggle(app, client, role_users):
    fx = _seed_real_and_qa_world(app, role_users)
    today = datetime.now(timezone.utc).date()
    start_str = (today - timedelta(days=1)).isoformat()
    end_str = (today + timedelta(days=5)).isoformat()

    # Non-admin real tutor cannot toggle QA visibility and never sees QA
    login_as(client, fx["real_tutor_id"], "tutor")
    assert client.post("/api/creator/qa-visibility", json={"mode": "qa"}).status_code == 403
    assert client.post("/api/creator/qa-visibility", json={"mode": "all"}).status_code == 403
    tutor_search = client.get("/api/global-search", query_string={"q": "QA"}).get_json()["results"]
    assert all(s["name"] != "QA Тестовый Ученик" for s in tutor_search["students"])

    # QA teacher operates normally inside their own QA schedule & student list
    login_as(client, fx["qa_teacher_id"], "tutor")
    assert client.post("/api/creator/qa-visibility", json={"mode": "real"}).status_code == 403
    qa_cal = client.get(
        "/api/schedule/calendar-items",
        query_string={"start": start_str, "end": end_str},
    ).get_json()
    assert any(item["title"] == "QA Тестовый Урок" for item in qa_cal["items"])
    assert all(item["title"] != "Реальный Урок Разбор 17" for item in qa_cal["items"])

    # QA student operates normally on their own submissions
    login_as(client, fx["qa_student_user_id"], "student")
    qa_subs = client.get("/submissions").data.decode("utf-8")
    assert "QA Синтетическая Работа" in qa_subs
    assert "Реальная Домашняя Работа" not in qa_subs

    # Cross-boundary notification from QA actor to real recipient is suppressed
    with app.app_context():
        before_cnt = UserNotification.query.filter_by(user_id=fx["real_student_user_id"]).count()
        notify_user(
            fx["real_student_user_id"],
            kind="lesson_scheduled",
            title="QA leak test",
            meta={"actor_user_id": fx["qa_teacher_id"]},
        )
        db.session.commit()
        after_cnt = UserNotification.query.filter_by(user_id=fx["real_student_user_id"]).count()
        assert after_cnt == before_cnt


def test_qa_classification_dry_run_and_idempotent_apply(app, role_users):
    fx = _seed_real_and_qa_world(app, role_users)
    with app.app_context():
        dry = audit_and_classify_qa_data(apply=False)
        assert dry["apply"] is False
        assert dry["newly_marked_count"] == 1
        assert dry["newly_marked_users"][0]["username"] == "qa_accept_pool_01"
        assert any(u["username"] == "qa_custom_manual_check" for u in dry["ambiguous_users"])
        assert db.session.get(User, fx["qa_unmarked_id"]).is_qa_pool is False
        assert db.session.get(User, fx["ambiguous_id"]).is_qa_pool is False
        assert db.session.get(User, fx["real_tutor_id"]).is_qa_pool is False

        applied = audit_and_classify_qa_data(apply=True)
        assert applied["newly_marked_count"] == 1
        assert applied["ambiguous_links"] == []
        assert db.session.get(User, fx["qa_unmarked_id"]).is_qa_pool is True
        # Real & ambiguous users stay untouched
        assert db.session.get(User, fx["ambiguous_id"]).is_qa_pool is False
        assert db.session.get(User, fx["real_tutor_id"]).is_qa_pool is False

        # Second run is strictly idempotent
        second = audit_and_classify_qa_data(apply=True)
        assert second["newly_marked_count"] == 0


def test_qa_classifier_rejects_ambiguous_prefix_and_preserves_booking_safety(app, client, role_users):
    with app.app_context():
        creator = db.session.get(User, role_users["creator_id"])
        real_tutor = db.session.get(User, role_users["tutor_id"])
        real_student = db.session.get(Student, role_users["student_id"])
        real_student_u = db.session.get(User, role_users["student_user_id"])
        if not Enrollment.query.filter_by(tutor_id=real_tutor.id, student_id=real_student_u.id).first():
            db.session.add(Enrollment(tutor_id=real_tutor.id, student_id=real_student_u.id, subject="Информатика", status="active"))

        # Must NEVER be auto-classified: qa_temp_* (even with @qa.local) and unknown qa_pool_* with @boostudy.ru
        temp_u = User(username="qa_temp_student_075cda", email="qa_temp_student_075cda@qa.local", role="student", is_active=True, is_qa_pool=False)
        unknown_pool_u = User(username="qa_pool_unknown_user", email="unknown@boostudy.ru", role="student", is_active=True, is_qa_pool=False)
        # Known pool user WITH login history -> MUST stay ambiguous
        logged_pool_u = User(
            username="qa_pool_teacher_1",
            email="qa_pool_teacher_1@boostudy.ru",
            role="teacher",
            is_active=True,
            is_qa_pool=False,
            last_login=datetime.now(timezone.utc),
        )
        # Clean known pool user with zero login/telegram/activity -> safe to classify
        clean_pool_u = User(
            username="qa_pool_student_4",
            email="qa_pool_student_4@boostudy.ru",
            role="student",
            is_active=True,
            is_qa_pool=False,
            last_login=None,
            telegram_id=None,
            telegram_chat_id=None,
        )
        db.session.add_all([temp_u, unknown_pool_u, logged_pool_u, clean_pool_u])
        db.session.commit()
        temp_id, unknown_id, logged_id, clean_id = temp_u.id, unknown_pool_u.id, logged_pool_u.id, clean_pool_u.id

        applied = audit_and_classify_qa_data(apply=True)
        ambiguous_names = {u["username"] for u in applied["ambiguous_users"]}
        assert {"qa_temp_student_075cda", "qa_pool_unknown_user", "qa_pool_teacher_1"}.issubset(ambiguous_names)
        assert db.session.get(User, temp_id).is_qa_pool is False
        assert db.session.get(User, unknown_id).is_qa_pool is False
        assert db.session.get(User, logged_id).is_qa_pool is False
        assert db.session.get(User, clean_id).is_qa_pool is True

        # QA isolation filter must NEVER weaken real booking conflict checks even in 'qa' mode
        start_dt = (datetime.now(timezone.utc) + timedelta(days=3)).replace(hour=14, minute=0, second=0, microsecond=0, tzinfo=None)
        db.session.add(
            Lesson(
                student_id=real_student.student_id,
                teacher_id=real_tutor.id,
                lesson_date=start_dt,
                duration=60,
                status="planned",
                subject="Информатика",
            )
        )
        db.session.commit()
        real_tutor_id = real_tutor.id
        real_student_id = real_student.student_id
        creator_id = creator.id

    login_as(client, creator_id, "creator")
    assert client.post("/api/creator/qa-visibility", json={"mode": "qa"}).status_code == 200
    login_as(client, real_tutor_id, "tutor")
    conflict_resp = client.post(
        "/api/schedule/create_lesson",
        json={
            "student_id": real_student_id,
            "date": start_dt.strftime("%Y-%m-%d"),
            "time": start_dt.strftime("%H:%M"),
            "timezone": "UTC",
            "duration": 60,
            "subject": "Информатика",
        },
    )
    assert conflict_resp.status_code in (400, 409)
