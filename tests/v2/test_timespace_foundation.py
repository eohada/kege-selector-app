"""Isolated regression coverage for the BooStudy TimeSpace foundation."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import db
from app.models import (
    Assignment,
    Lesson,
    Student,
    Submission,
    TeacherScheduleException,
    User,
)
from app.schedule.recurrence_service import check_teacher_availability

from .conftest import login_as


UTC = timezone.utc


def _make_sources(app, role_users):
    with app.app_context():
        teacher_a = db.session.get(User, role_users['tutor_id'])
        student_a = db.session.get(Student, role_users['student_id'])
        student_a.mentor_id = teacher_a.id
        teacher_b = User(username='timespace_teacher_b', email='timespace_teacher_b@example.test', role='tutor', is_active=True)
        student_user_b = User(username='timespace_student_b', email='timespace_student_b@example.test', role='student', is_active=True)
        db.session.add_all([teacher_b, student_user_b])
        db.session.flush()
        student_b = Student(name='Synthetic Student B', user_id=student_user_b.id, mentor_id=teacher_b.id, is_active=True)
        db.session.add(student_b)
        db.session.flush()

        start = datetime(2030, 1, 1, 23, 30, tzinfo=UTC)
        lesson_a = Lesson(
            student_id=student_a.student_id,
            teacher_id=teacher_a.id,
            lesson_date=start,
            duration=90,
            status='planned',
            subject='Синтетический предмет A',
            topic='Synthetic lesson A',
        )
        lesson_b = Lesson(
            student_id=student_b.student_id,
            teacher_id=teacher_b.id,
            lesson_date=start,
            duration=45,
            status='planned',
            subject='Синтетический предмет B',
            topic='Synthetic lesson B',
        )
        assignment_a = Assignment(
            title='Synthetic homework A', assignment_type='homework', created_by_id=teacher_a.id,
            is_active=True, deadline=datetime(2030, 1, 2, 1, 0, tzinfo=UTC),
        )
        assignment_b = Assignment(
            title='Synthetic homework B', assignment_type='homework', created_by_id=teacher_b.id,
            is_active=True, deadline=datetime(2030, 1, 2, 1, 0, tzinfo=UTC),
        )
        db.session.add_all([lesson_a, lesson_b, assignment_a, assignment_b])
        db.session.flush()
        submission_a = Submission(assignment_id=assignment_a.assignment_id, student_id=student_a.student_id, status='ASSIGNED')
        submission_b = Submission(assignment_id=assignment_b.assignment_id, student_id=student_b.student_id, status='ASSIGNED')
        db.session.add_all([submission_a, submission_b])
        db.session.commit()
        return {
            'teacher_a_id': teacher_a.id,
            'teacher_b_id': teacher_b.id,
            'student_a_user_id': student_a.user_id,
            'student_b_user_id': student_user_b.id,
            'student_b_id': student_b.student_id,
            'lesson_a_id': lesson_a.lesson_id,
            'lesson_b_id': lesson_b.lesson_id,
            'assignment_a_id': assignment_a.assignment_id,
            'submission_a_id': submission_a.submission_id,
        }


def test_calendar_api_projects_real_sources_and_scopes_by_role(app, client, role_users):
    ids = _make_sources(app, role_users)
    query = '?start=2030-01-02&end=2030-01-02&timezone=Europe%2FBerlin'

    login_as(client, ids['teacher_a_id'], 'tutor')
    teacher_response = client.get('/api/schedule/calendar-items' + query)
    assert teacher_response.status_code == 200
    teacher_data = teacher_response.get_json()
    assert teacher_data['contract_version'] == 'boostudy.calendar-items.v1'
    teacher_items = teacher_data['items']
    assert {item['type'] for item in teacher_items} == {'official_lesson', 'homework_deadline'}
    assert {item['title'] for item in teacher_items} == {'Synthetic lesson A', 'Synthetic homework A'}
    lesson_item = next(item for item in teacher_items if item['type'] == 'official_lesson')
    assert lesson_item['id'] == f"lesson:{ids['lesson_a_id']}"
    assert lesson_item['temporal']['kind'] == 'interval'
    assert lesson_item['temporal']['start_at'] == '2030-01-01T23:30:00Z'
    assert lesson_item['temporal']['end_at'] == '2030-01-02T01:00:00Z'
    assert lesson_item['blocks_availability'] is True
    assert not lesson_item['capabilities']['edit']
    homework = next(item for item in teacher_items if item['type'] == 'homework_deadline')
    assert homework['id'] == f"homework_deadline:assignment:{ids['assignment_a_id']}:submission:{ids['submission_a_id']}"
    assert homework['temporal']['kind'] == 'instant'
    assert homework['temporal']['at'] == '2030-01-02T01:00:00Z'
    assert homework['metadata']['progress_percent'] is None

    for timezone_name in ('Europe/Moscow', 'Asia/Novosibirsk', 'Europe/Berlin'):
        timezone_query = f'?start=2030-01-02&end=2030-01-02&timezone={timezone_name}'
        zone_response = client.get('/api/schedule/calendar-items' + timezone_query)
        assert zone_response.status_code == 200
        zone_lesson = next(
            item for item in zone_response.get_json()['items']
            if item['type'] == 'official_lesson'
        )
        assert zone_lesson['temporal']['start_at'] == '2030-01-01T23:30:00Z'
        assert zone_lesson['temporal']['timezone'] == timezone_name

    login_as(client, ids['student_a_user_id'], 'student')
    student_response = client.get('/api/schedule/calendar-items' + query)
    assert student_response.status_code == 200
    assert {item['title'] for item in student_response.get_json()['items']} == {
        'Synthetic lesson A', 'Synthetic homework A'
    }

    login_as(client, ids['student_b_user_id'], 'student')
    other_student_response = client.get('/api/schedule/calendar-items' + query)
    assert other_student_response.status_code == 200
    assert {item['title'] for item in other_student_response.get_json()['items']} == {
        'Synthetic lesson B', 'Synthetic homework B'
    }

    login_as(client, ids['teacher_b_id'], 'tutor')
    other_teacher_response = client.get('/api/schedule/calendar-items' + query)
    assert other_teacher_response.status_code == 200
    assert {item['title'] for item in other_teacher_response.get_json()['items']} == {
        'Synthetic lesson B', 'Synthetic homework B'
    }


def test_calendar_api_validates_bounded_range_and_timezone(app, client, role_users):
    login_as(client, role_users['tutor_id'], 'tutor')
    assert client.get('/api/schedule/calendar-items?start=2030-01-01&end=2030-03-31').status_code == 400
    assert client.get('/api/schedule/calendar-items?start=2030-01-02&end=2030-01-01').status_code == 400
    assert client.get('/api/schedule/calendar-items?start=2030-01-01&end=2030-01-01&timezone=Fake%2FZone').status_code == 400


def test_homework_deadline_projection_tracks_assignment_source(app, client, role_users):
    ids = _make_sources(app, role_users)
    login_as(client, ids['student_a_user_id'], 'student')
    first = client.get(
        '/api/schedule/calendar-items?start=2030-01-02&end=2030-01-02&timezone=UTC'
    )
    first_items = first.get_json()['items']
    original = next(item for item in first_items if item['type'] == 'homework_deadline')
    assert original['temporal']['at'] == '2030-01-02T01:00:00Z'

    with app.app_context():
        assignment = db.session.get(Assignment, ids['assignment_a_id'])
        assignment.deadline = datetime(2030, 1, 3, 1, 0, tzinfo=UTC)
        db.session.commit()

    old_range = client.get(
        '/api/schedule/calendar-items?start=2030-01-02&end=2030-01-02&timezone=UTC'
    )
    new_range = client.get(
        '/api/schedule/calendar-items?start=2030-01-03&end=2030-01-03&timezone=UTC'
    )
    assert all(item['type'] != 'homework_deadline' for item in old_range.get_json()['items'])
    moved = next(item for item in new_range.get_json()['items'] if item['type'] == 'homework_deadline')
    assert moved['id'] == original['id']
    assert moved['temporal']['at'] == '2030-01-03T01:00:00Z'


def test_calendar_api_includes_year_boundary_overlap_and_deadline(app, client, role_users):
    with app.app_context():
        teacher = db.session.get(User, role_users['tutor_id'])
        student = db.session.get(Student, role_users['student_id'])
        student.mentor_id = teacher.id
        lesson = Lesson(
            student_id=student.student_id,
            teacher_id=teacher.id,
            lesson_date=datetime(2029, 12, 31, 23, 30, tzinfo=UTC),
            duration=90,
            status='planned',
            topic='Synthetic year-boundary lesson',
        )
        assignment = Assignment(
            title='Synthetic year-boundary homework',
            assignment_type='homework',
            created_by_id=teacher.id,
            is_active=True,
            deadline=datetime(2030, 1, 1, 0, 30, tzinfo=UTC),
        )
        db.session.add_all([lesson, assignment])
        db.session.flush()
        submission = Submission(
            assignment_id=assignment.assignment_id,
            student_id=student.student_id,
            status='ASSIGNED',
        )
        db.session.add(submission)
        db.session.commit()
        lesson_id = lesson.lesson_id
        assignment_id = assignment.assignment_id
        submission_id = submission.submission_id

    login_as(client, role_users['tutor_id'], 'tutor')
    response = client.get(
        '/api/schedule/calendar-items?start=2030-01-01&end=2030-01-01&timezone=UTC'
    )
    assert response.status_code == 200
    items = {item['type']: item for item in response.get_json()['items']}
    assert items['official_lesson']['id'] == f'lesson:{lesson_id}'
    assert items['official_lesson']['temporal'] == {
        'kind': 'interval',
        'start_at': '2029-12-31T23:30:00Z',
        'end_at': '2030-01-01T01:00:00Z',
        'timezone': 'UTC',
    }
    assert items['homework_deadline']['id'] == (
        f'homework_deadline:assignment:{assignment_id}:submission:{submission_id}'
    )
    assert items['homework_deadline']['temporal']['at'] == '2030-01-01T00:30:00Z'


def test_profile_timezone_round_trip_for_creator_teacher_and_student(app, client, role_users):
    role_ids = [
        (role_users['creator_id'], 'creator'),
        (role_users['tutor_id'], 'tutor'),
        (role_users['student_user_id'], 'student'),
    ]
    for user_id, role in role_ids:
        login_as(client, user_id, role)
        response = client.post('/api/profile/edit', data={
            'timezone_mode': 'manual',
            'timezone_iana': 'Asia/Novosibirsk',
        })
        assert response.status_code == 200
        with app.app_context():
            assert db.session.get(User, user_id).timezone_iana == 'Asia/Novosibirsk'
        schedule_response = client.get('/schedule')
        assert schedule_response.status_code == 200
        assert b'Asia/Novosibirsk' in schedule_response.data


def test_unconfigured_teacher_has_no_implied_availability(app, client, role_users):
    with app.app_context():
        allowed, reason = check_teacher_availability(
            role_users['tutor_id'], target_date=date(2030, 1, 7), time_hhmm='10:00', duration_min=60,
        )
        assert allowed is False
        assert 'не настроен' in reason

        db.session.add(TeacherScheduleException(
            teacher_id=role_users['tutor_id'], exception_date=date(2030, 1, 7),
            exception_type='extra_available', start_time='13:00', end_time='16:00',
        ))
        db.session.commit()
        allowed, _ = check_teacher_availability(
            role_users['tutor_id'], target_date=date(2030, 1, 7), time_hhmm='14:00', duration_min=60,
        )
        assert allowed is True
        allowed, _ = check_teacher_availability(
            role_users['tutor_id'], target_date=date(2030, 1, 7), time_hhmm='10:00', duration_min=60,
        )
        assert allowed is False

    login_as(client, role_users['tutor_id'], 'tutor')
    finder_response = client.get('/api/schedule/find-free-slots?days_ahead=3')
    assert finder_response.status_code == 200
    finder_data = finder_response.get_json()
    assert finder_data['availability_configured'] is False
    assert finder_data['slots'] == []


def test_live_teacher_schedule_has_no_static_demo_reschedule_content(client, role_users):
    login_as(client, role_users['tutor_id'], 'tutor')
    response = client.get('/schedule')
    assert response.status_code == 200
    assert b'demo_student_1' not in response.data
    assert b'demo_student_2' not in response.data
    assert b'2026-11-02 10:30' not in response.data


def test_find_time_rejects_unrelated_student_id(app, client, role_users):
    ids = _make_sources(app, role_users)
    login_as(client, ids['teacher_a_id'], 'tutor')
    response = client.get(f"/api/schedule/find-free-slots?student_id={ids['student_b_id']}")
    assert response.status_code == 403


def test_dst_local_wall_time_policy_is_explicit():
    from app.utils.timezone import parse_local_to_utc

    # On an autumn fold, the current supported policy chooses the first occurrence.
    ambiguous = parse_local_to_utc('2025-10-26', '02:30', 'Europe/Berlin')
    assert ambiguous == datetime(2025, 10, 26, 0, 30, tzinfo=UTC)

    with pytest.raises(ValueError, match='does not exist'):
        parse_local_to_utc('2025-03-30', '02:30', 'Europe/Berlin')


def test_generic_schedule_status_endpoint_cannot_confirm_conducted_lesson(app, client, role_users):
    with app.app_context():
        student = db.session.get(Student, role_users['student_id'])
        lesson = Lesson(
            student_id=student.student_id, teacher_id=role_users['tutor_id'],
            lesson_date=datetime(2030, 1, 2, 10, tzinfo=UTC), duration=60,
            status='in_progress', topic='Synthetic status transition',
        )
        db.session.add(lesson)
        db.session.commit()
        lesson_id = lesson.lesson_id
        balance_before = student.lessons_balance

    login_as(client, role_users['tutor_id'], 'tutor')
    response = client.post(f'/schedule/api/lesson/{lesson_id}/set-status', json={'status': 'completed'})
    assert response.status_code == 409
    with app.app_context():
        assert db.session.get(Lesson, lesson_id).status == 'in_progress'
        assert db.session.get(Student, role_users['student_id']).lessons_balance == balance_before
