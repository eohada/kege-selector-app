"""Regression & parity tests for Creator acting as a full Teacher in BooStudy TimeSpace."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app import db
from app.models import (
    Assignment,
    Enrollment,
    Lesson,
    PersonalCalendar,
    PersonalEvent,
    ReminderSchedule,
    Student,
    Submission,
    TeacherScheduleException,
    TeacherWeeklyAvailability,
    User,
)
from app.schedule.ownership_service import get_accessible_students_for_teacher
from app.utils.timezone import parse_local_to_utc

from .conftest import login_as

UTC = timezone.utc


def _seed_creator_parity_world(app):
    # These parity checks explicitly exercise private TimeSpace events.
    app.config['TIMESPACE_PERSONAL_ENABLED'] = True
    with app.app_context():
        creator = User(
            username="parity_creator",
            email="parity_creator@example.test",
            role="creator",
            is_active=True,
            timezone_iana="Europe/Moscow",
        )
        creator.set_password("ParityTest123!")
        tutor_b = User(
            username="parity_tutor_b",
            email="parity_tutor_b@example.test",
            role="tutor",
            is_active=True,
            timezone_iana="Europe/Moscow",
        )
        tutor_b.set_password("ParityTest123!")
        st_creator_u = User(
            username="parity_st_c",
            email="parity_st_c@example.test",
            role="student",
            is_active=True,
        )
        st_creator_u.set_password("ParityTest123!")
        st_tutor_b_u = User(
            username="parity_st_b",
            email="parity_st_b@example.test",
            role="student",
            is_active=True,
        )
        st_tutor_b_u.set_password("ParityTest123!")
        db.session.add_all([creator, tutor_b, st_creator_u, st_tutor_b_u])
        db.session.flush()

        st_creator = Student(
            user_id=st_creator_u.id,
            mentor_id=creator.id,
            name="Ученик Создателя",
            is_active=True,
        )
        st_tutor_b = Student(
            user_id=st_tutor_b_u.id,
            mentor_id=tutor_b.id,
            name="Ученик Преподавателя Б",
            is_active=True,
        )
        db.session.add_all([st_creator, st_tutor_b])
        db.session.flush()

        db.session.add_all([
            Enrollment(student_id=st_creator_u.id, tutor_id=creator.id, subject="Информатика", status="active"),
            Enrollment(student_id=st_tutor_b_u.id, tutor_id=tutor_b.id, subject="Математика", status="active"),
        ])

        target_day = (datetime.now(UTC).astimezone(ZoneInfo("Europe/Moscow")).date() + timedelta(days=3))
        # Ensure target_day weekday differs or works deterministically
        wd = target_day.weekday()
        db.session.add(
            TeacherWeeklyAvailability(
                teacher_id=tutor_b.id,
                weekday=wd,
                start_time="08:00",
                end_time="11:00",
                is_active=True,
            )
        )

        lesson_c_start = parse_local_to_utc(target_day.isoformat(), "15:00", "Europe/Moscow")
        lesson_b_start = parse_local_to_utc(target_day.isoformat(), "09:00", "Europe/Moscow")
        lesson_c = Lesson(
            student_id=st_creator.student_id,
            teacher_id=creator.id,
            lesson_date=lesson_c_start,
            duration=60,
            status="planned",
            subject="Информатика",
            topic="Creator Personal Lesson",
        )
        lesson_b = Lesson(
            student_id=st_tutor_b.student_id,
            teacher_id=tutor_b.id,
            lesson_date=lesson_b_start,
            duration=60,
            status="planned",
            subject="Математика",
            topic="Tutor B Lesson",
        )
        db.session.add_all([lesson_c, lesson_b])
        db.session.flush()

        hw_dl = datetime.combine(target_day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=18)
        asg_c = Assignment(
            title="ДЗ Создателя",
            assignment_type="homework",
            created_by_id=creator.id,
            deadline=hw_dl,
            is_active=True,
        )
        asg_b = Assignment(
            title="ДЗ Преподавателя Б",
            assignment_type="homework",
            created_by_id=tutor_b.id,
            deadline=hw_dl,
            is_active=True,
        )
        db.session.add_all([asg_c, asg_b])
        db.session.flush()
        db.session.add_all([
            Submission(assignment_id=asg_c.assignment_id, student_id=st_creator.student_id, status="ASSIGNED"),
            Submission(assignment_id=asg_b.assignment_id, student_id=st_tutor_b.student_id, status="ASSIGNED"),
        ])

        cal_c = PersonalCalendar(owner_user_id=creator.id, name="Личный Creator", color_token="#0284c7", is_default=True)
        cal_b = PersonalCalendar(owner_user_id=tutor_b.id, name="Секретный Календарь Б", color_token="#10b981", is_default=True)
        db.session.add_all([cal_c, cal_b])
        db.session.flush()
        ev_c = PersonalEvent(
            owner_user_id=creator.id,
            calendar_id=cal_c.id,
            title="Личное дело Creator",
            temporal_kind="interval",
            starts_at=parse_local_to_utc(target_day.isoformat(), "12:00", "Europe/Moscow"),
            ends_at=parse_local_to_utc(target_day.isoformat(), "12:45", "Europe/Moscow"),
            timezone_name="Europe/Moscow",
        )
        ev_b = PersonalEvent(
            owner_user_id=tutor_b.id,
            calendar_id=cal_b.id,
            title="Личное дело Преподавателя Б",
            temporal_kind="interval",
            starts_at=parse_local_to_utc(target_day.isoformat(), "19:00", "Europe/Moscow"),
            ends_at=parse_local_to_utc(target_day.isoformat(), "19:45", "Europe/Moscow"),
            timezone_name="Europe/Moscow",
        )
        db.session.add_all([ev_c, ev_b])
        db.session.commit()

        return {
            "creator_id": creator.id,
            "tutor_b_id": tutor_b.id,
            "st_creator_id": st_creator.student_id,
            "st_tutor_b_id": st_tutor_b.student_id,
            "target_day": target_day.isoformat(),
            "weekday": wd,
            "lesson_c_id": lesson_c.lesson_id,
            "lesson_b_id": lesson_b.lesson_id,
        }


def test_creator_personal_students_availability_and_deadlines_parity(app):
    ids = _seed_creator_parity_world(app)
    with app.app_context():
        creator = db.session.get(User, ids["creator_id"])
        personal_students = get_accessible_students_for_teacher(creator, include_all_for_admin=False)
        all_students = get_accessible_students_for_teacher(creator, include_all_for_admin=True)
        assert [s["student_id"] for s in personal_students] == [ids["st_creator_id"]]
        assert {s["student_id"] for s in all_students} == {ids["st_creator_id"], ids["st_tutor_b_id"]}

    client = app.test_client()
    login_as(client, ids["creator_id"], "creator")

    # 1. Availability weekly + exceptions bound strictly to creator_id
    wd = ids["weekday"]
    save_resp = client.post(
        "/api/schedule/availability/weekly",
        json={"intervals": [{"weekday": wd, "start_time": "14:00", "end_time": "18:00"}]},
    )
    assert save_resp.status_code == 200
    assert len(save_resp.get_json()["intervals"]) == 1

    # Read own vs read-only preview of tutor B
    own_av = client.get("/api/schedule/availability/weekly").get_json()
    assert own_av["intervals"][0]["start_time"] == "14:00"
    b_av = client.get(f"/api/schedule/availability/weekly?teacher_id={ids['tutor_b_id']}").get_json()
    assert b_av["intervals"][0]["start_time"] == "08:00"

    # Verify Tutor B's availability was NOT mutated by Creator's save
    with app.app_context():
        b_rows = TeacherWeeklyAvailability.query.filter_by(teacher_id=ids["tutor_b_id"], is_active=True).all()
        assert len(b_rows) == 1 and b_rows[0].start_time == "08:00"

    # 2. Calendar read model: teacher_scope=mine shows Creator's lessons + deadlines + personal, NEVER Tutor B's
    day = ids["target_day"]
    mine_cal = client.get(
        f"/api/schedule/calendar-items?start={day}&end={day}&timezone=Europe%2FMoscow&teacher_scope=mine"
    ).get_json()
    titles = {item["title"] for item in mine_cal["items"]}
    assert "Creator Personal Lesson" in titles
    assert "ДЗ Создателя" in titles  # Proves _submission_query Creator bug is fixed!
    assert "Личное дело Creator" in titles
    assert "Tutor B Lesson" not in titles
    assert "ДЗ Преподавателя Б" not in titles
    assert "Личное дело Преподавателя Б" not in titles
    assert mine_cal["availability"]["weekly"][0]["start_time"] == "14:00"

    # 3. Calendar read model: teacher_scope=teacher:<B> shows Tutor B's lessons/availability, STILL hides Tutor B private events
    t_cal = client.get(
        f"/api/schedule/calendar-items?start={day}&end={day}&timezone=Europe%2FMoscow&teacher_scope=teacher:{ids['tutor_b_id']}"
    ).get_json()
    t_titles = {item["title"] for item in t_cal["items"]}
    assert "Tutor B Lesson" in t_titles
    assert "ДЗ Преподавателя Б" in t_titles
    assert "Creator Personal Lesson" not in t_titles
    assert "Личное дело Преподавателя Б" not in t_titles
    assert "Личное дело Creator" in t_titles
    assert t_cal["availability"]["weekly"][0]["start_time"] == "08:00"

    # 4. Find-free-slots uses Creator's availability by default and finds within 14:00-18:00 (excluding busy 15:00-16:00)
    find_resp = client.post(
        "/api/schedule/find-free-slots",
        json={"student_id": ids["st_creator_id"], "duration": 60, "start_date": day, "end_date": day},
    )
    assert find_resp.status_code == 200
    slots = [s["start_time"] for s in find_resp.get_json()["slots"]]
    assert "14:00" in slots and "16:00" in slots and "15:00" not in slots and "09:00" not in slots

    # 5. Creating a lesson outside working hours is rejected with 409; inside 16:00 succeeds with teacher_id == creator_id
    bad_utc = parse_local_to_utc(day, "09:00", "Europe/Moscow").isoformat()
    bad_create = client.post(
        "/api/schedule/create_lesson",
        json={"student_id": ids["st_creator_id"], "subject": "Информатика", "start_time_utc": bad_utc, "duration": 60},
    )
    assert bad_create.status_code == 409

    good_utc = parse_local_to_utc(day, "16:00", "Europe/Moscow").isoformat()
    good_create = client.post(
        "/api/schedule/create_lesson",
        json={"student_id": ids["st_creator_id"], "subject": "Информатика", "start_time_utc": good_utc, "duration": 60},
    )
    assert good_create.status_code == 200
    created_lid = good_create.get_json()["lesson_id"]
    with app.app_context():
        created_lesson = db.session.get(Lesson, created_lid)
        assert created_lesson is not None
        assert int(created_lesson.teacher_id) == int(ids["creator_id"])


def test_creator_recurring_list_and_tutor_privacy_boundaries(app):
    ids = _seed_creator_parity_world(app)
    client_c = app.test_client()
    login_as(client_c, ids["creator_id"], "creator")

    day = ids["target_day"]
    wd = ids["weekday"]
    client_c.post(
        "/api/schedule/availability/weekly",
        json={"intervals": [{"weekday": wd, "start_time": "10:00", "end_time": "20:00"}]},
    )

    rec_resp = client_c.post(
        "/api/schedule/recurring/create",
        json={
            "student_id": ids["st_creator_id"],
            "weekday": wd,
            "time_hhmm": "17:00",
            "duration": 60,
            "subject": "Информатика",
            "start_date": day,
        },
    )
    assert rec_resp.status_code in (200, 201)

    rec_list_mine = client_c.get("/api/schedule/recurring/list?teacher_scope=mine").get_json()["series"]
    assert len(rec_list_mine) == 1
    assert int(rec_list_mine[0]["teacher_id"]) == int(ids["creator_id"])

    # Tutor B logs in and tries to inspect Creator's scope/availability/calendars
    client_b = app.test_client()
    login_as(client_b, ids["tutor_b_id"], "tutor")

    # Tutor B passing teacher_scope=all or teacher_id=<creator> is strictly ignored / isolated to Tutor B
    cal_b = client_b.get(
        f"/api/schedule/calendar-items?start={day}&end={day}&timezone=Europe%2FMoscow&teacher_scope=teacher:{ids['creator_id']}"
    ).get_json()
    titles_b = {item["title"] for item in cal_b["items"]}
    assert "Creator Personal Lesson" not in titles_b
    assert "Личное дело Creator" not in titles_b
    assert "Tutor B Lesson" in titles_b
    assert "Личное дело Преподавателя Б" in titles_b

    av_b = client_b.get(f"/api/schedule/availability/weekly?teacher_id={ids['creator_id']}").get_json()
    assert av_b["intervals"][0]["start_time"] == "08:00"  # Strictly Tutor B's own!

    rec_b = client_b.get("/api/schedule/recurring/list?teacher_scope=all").get_json()["series"]
    assert all(int(r["teacher_id"]) == int(ids["tutor_b_id"]) for r in rec_b)

    # /schedule page renders cleanly for Creator with canTeach & separated student pools
    app.config["TIMESPACE_TEACHER_V5_ENABLED"] = True
    sched_html = client_c.get("/schedule").get_data(as_text=True)
    assert 'data-role="creator"' in sched_html
    assert 'data-can-teach="true"' in sched_html
    assert "all_accessible_students" in sched_html
    assert "admin_teachers" in sched_html
