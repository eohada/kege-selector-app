"""Regression suite for v3.47.0: Owner Control Center, Atomic Student Transfer, KPI/SLA & Payroll (MT-023..MT-030)."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash


@pytest.fixture
def client_and_app(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('BOOSTUDY_BACKGROUND_WORKERS_ENABLED', '0')
    monkeypatch.setenv('WTF_CSRF_ENABLED', 'False')

    # Apply prod feature flags
    flags_path = os.path.join(os.path.dirname(__file__), '..', 'config', 'prod_feature_flags.json')
    if os.path.isfile(flags_path):
        with open(flags_path, 'r', encoding='utf-8') as f:
            flags = json.load(f)
        for k, v in flags.items():
            if k not in ('DATABASE_URL', 'BOOSTUDY_SKIP_DATABASE_BOOTSTRAP'):
                monkeypatch.setenv(k, str(v))

    from app import create_app
    from app.models import db

    app = create_app()
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False

    with app.app_context():
        db.create_all()
        yield app.test_client(), app
        db.session.remove()
        db.drop_all()


def _create_user(db, User, UserRole, username, role, full_name=None):
    u = User(
        username=username,
        email=f'{username}@test.local',
        password_hash=generate_password_hash('Pass1234!'),
        role=role,
        is_active=True,
    )
    if full_name and hasattr(u, 'full_name'):
        u.full_name = full_name
    db.session.add(u)
    db.session.flush()
    db.session.add(UserRole(user_id=u.id, role=role))
    db.session.commit()
    return u


def _login(client, username, password='Pass1234!'):
    return client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)


def test_rbac_blocks_non_admin_on_teacher_control_endpoints(client_and_app):
    client, app = client_and_app
    from app.models import User, UserRole, db

    with app.app_context():
        _create_user(db, User, UserRole, 't_rbac', 'tutor')
        _create_user(db, User, UserRole, 's_rbac', 'student')
        _create_user(db, User, UserRole, 'p_rbac', 'parent')

    for uname in ('t_rbac', 's_rbac', 'p_rbac'):
        _login(client, uname)
        assert client.get('/admin/teachers').status_code == 403
        assert client.get('/admin/api/teachers/overview').status_code == 403
        assert client.get('/admin/api/teachers/kpi').status_code == 403
        assert client.get('/admin/api/teachers/payroll').status_code == 403
        assert client.post('/admin/api/teachers/transfer/preview', json={}).status_code == 403
        assert client.post('/admin/api/teachers/transfer/execute', json={}).status_code == 403
        assert client.post('/admin/api/teachers/payroll/generate', json={}).status_code == 403
        assert client.get('/admin/api/teachers/payroll/export.csv').status_code == 403
        client.get('/logout')


def test_atomic_student_transfer_moves_future_keeps_completed_and_revokes_access(client_and_app):
    client, app = client_and_app
    from app.models import (
        Assignment,
        AuditLog,
        Enrollment,
        Lesson,
        Student,
        Submission,
        TeacherStudent,
        User,
        UserRole,
        db,
        utc_now,
    )

    with app.app_context():
        admin = _create_user(db, User, UserRole, 'adm_tr', 'admin')
        t1 = _create_user(db, User, UserRole, 'tutor_from', 'tutor')
        t2 = _create_user(db, User, UserRole, 'tutor_to', 'tutor')
        s_user = _create_user(db, User, UserRole, 'stud_tr', 'student')

        st = Student(name='Иван Переводной', user_id=s_user.id, lessons_balance=5, mentor_id=t1.id)
        db.session.add(st)
        db.session.flush()

        db.session.add(Enrollment(student_id=s_user.id, tutor_id=t1.id, subject='Информатика ЕГЭ', status='active'))
        db.session.add(TeacherStudent(teacher_id=t1.id, student_id=s_user.id, status='active'))

        now = utc_now()
        past_done = Lesson(
            student_id=st.student_id,
            teacher_id=t1.id,
            lesson_date=now - timedelta(days=3),
            duration=60,
            status='completed',
            topic='Прошлый проведённый урок',
        )
        future_planned = Lesson(
            student_id=st.student_id,
            teacher_id=t1.id,
            lesson_date=now + timedelta(days=2),
            duration=60,
            status='planned',
            topic='Будущий урок',
        )
        db.session.add_all([past_done, future_planned])
        db.session.flush()

        asgn = Assignment(title='ДЗ на проверке', assignment_type='homework', created_by_id=t1.id, is_active=True)
        db.session.add(asgn)
        db.session.flush()
        sub = Submission(assignment_id=asgn.assignment_id, student_id=st.student_id, status='SUBMITTED', submitted_at=now - timedelta(hours=5))
        db.session.add(sub)
        db.session.commit()

        t1_id, t2_id, st_id, su_id, past_id, fut_id, asgn_id = (
            t1.id, t2.id, st.student_id, s_user.id, past_done.lesson_id, future_planned.lesson_id, asgn.assignment_id
        )

    _login(client, 'adm_tr')
    r_prev = client.post(
        '/admin/api/teachers/transfer/preview',
        json={
            'from_teacher_id': t1_id,
            'to_teacher_id': t2_id,
            'student_ids': [st_id],
            'move_future_lessons': True,
            'reassign_pending_assignments': True,
        },
    )
    assert r_prev.status_code == 200
    prev = r_prev.get_json()['preview']
    assert prev['counts']['students'] == 1
    assert prev['counts']['future_lessons'] == 1
    assert prev['counts']['completed_lessons_preserved'] == 1
    assert prev['counts']['pending_submissions'] == 1

    r_exec = client.post(
        '/admin/api/teachers/transfer/execute',
        json={
            'from_teacher_id': t1_id,
            'to_teacher_id': t2_id,
            'student_ids': [st_id],
            'move_future_lessons': True,
            'reassign_pending_assignments': True,
            'reason': 'Перераспределение нагрузки',
        },
    )
    assert r_exec.status_code == 200
    summary = r_exec.get_json()['summary']
    assert summary['moved_future_lessons'] == 1
    assert summary['reassigned_submissions'] == 1

    with app.app_context():
        assert Lesson.query.get(past_id).teacher_id == t1_id
        assert Lesson.query.get(fut_id).teacher_id == t2_id
        assert Assignment.query.get(asgn_id).created_by_id == t2_id
        assert Student.query.get(st_id).lessons_balance == 5
        audit = AuditLog.query.filter_by(action='teacher_student_transfer').first()
        assert audit is not None

    # Old tutor loses access (403 on /workspace/people & blocked on /student/<id>), new tutor gains access (200)
    client.get('/logout')
    _login(client, 'tutor_from')
    assert client.get(f'/workspace/people/{su_id}').status_code == 403
    assert client.get(f'/student/{st_id}').status_code in (302, 403)

    client.get('/logout')
    _login(client, 'tutor_to')
    assert client.get(f'/workspace/people/{su_id}').status_code == 200


def test_kpi_sla_and_cancellation_initiator(client_and_app):
    client, app = client_and_app
    from app.lessons.lifecycle import transition_lesson_status
    from app.models import (
        Assignment,
        Enrollment,
        Lesson,
        Student,
        Submission,
        User,
        UserRole,
        db,
        utc_now,
    )

    with app.app_context():
        _create_user(db, User, UserRole, 'adm_kpi', 'admin')
        t1 = _create_user(db, User, UserRole, 'tutor_kpi', 'tutor')
        su = _create_user(db, User, UserRole, 'stud_kpi', 'student')
        st = Student(name='Ученик KPI', user_id=su.id)
        db.session.add(st)
        db.session.flush()
        db.session.add(Enrollment(student_id=su.id, tutor_id=t1.id, subject='Информатика', status='active'))

        now = utc_now()
        l_done = Lesson(student_id=st.student_id, teacher_id=t1.id, lesson_date=now - timedelta(days=2), duration=90, status='completed')
        l_canc = Lesson(student_id=st.student_id, teacher_id=t1.id, lesson_date=now - timedelta(days=1), duration=60, status='planned')
        db.session.add_all([l_done, l_canc])
        db.session.flush()

        transition_lesson_status(l_canc, 'cancelled', source='test', reason='test', actor_user_id=t1.id)
        assert l_canc.cancelled_by_role == 'teacher'
        assert l_canc.cancelled_by_user_id == t1.id

        a1 = Assignment(title='HW1', assignment_type='homework', created_by_id=t1.id, is_active=True)
        db.session.add(a1)
        db.session.flush()
        # Graded in 6 hours + 1 stale submission >48h
        s_graded = Submission(
            assignment_id=a1.assignment_id,
            student_id=st.student_id,
            status='GRADED',
            submitted_at=now - timedelta(hours=10),
            graded_at=now - timedelta(hours=4),
        )
        s_stale = Submission(
            assignment_id=a1.assignment_id,
            student_id=st.student_id,
            status='SUBMITTED',
            submitted_at=now - timedelta(hours=60),
        )
        db.session.add_all([s_graded, s_stale])
        db.session.commit()
        t1_id = t1.id

    _login(client, 'adm_kpi')
    resp = client.get('/admin/api/teachers/kpi?period=30d')
    assert resp.status_code == 200
    data = resp.get_json()
    row = next(r for r in data['rows'] if r['teacher_id'] == t1_id)
    assert row['completed_lessons'] == 1
    assert row['completed_hours'] == 1.5
    assert row['avg_grading_hours'] == 6.0
    assert row['stale_submissions_48h'] == 1
    assert row['teacher_cancelled_lessons'] == 1
    assert row['health_status'] in ('warning', 'critical')


def test_payroll_calculation_workflow_csv_and_teacher_profile_isolation(client_and_app):
    client, app = client_and_app
    from app.models import (
        Lesson,
        Student,
        TeacherPayout,
        TeacherProfile,
        TeacherRate,
        User,
        UserRole,
        db,
        utc_now,
    )

    with app.app_context():
        _create_user(db, User, UserRole, 'adm_pay', 'admin')
        t1 = _create_user(db, User, UserRole, 'tutor_pay_a', 'tutor')
        t2 = _create_user(db, User, UserRole, 'tutor_pay_b', 'tutor')
        su = _create_user(db, User, UserRole, 'stud_pay', 'student')
        st = Student(name='Ученик Payroll', user_id=su.id)
        db.session.add(st)
        db.session.flush()

        db.session.add(TeacherProfile(user_id=t1.id, default_rate_rub=1500))
        db.session.add(TeacherProfile(user_id=t2.id, default_rate_rub=2000))
        db.session.add(
            TeacherRate(
                teacher_id=t1.id,
                subject='Информатика',
                rate_rub=1800,
                rate_unit='lesson',
                effective_from=date(2026, 1, 1),
                is_active=True,
            )
        )

        now = utc_now()
        # 2 completed lessons for t1: one matching Информатика (1800), one fallback (1500) => 3300
        db.session.add_all([
            Lesson(student_id=st.student_id, teacher_id=t1.id, subject='Информатика', lesson_date=now - timedelta(days=2), duration=60, status='completed'),
            Lesson(student_id=st.student_id, teacher_id=t1.id, subject='Математика', lesson_date=now - timedelta(days=1), duration=60, status='completed'),
            Lesson(student_id=st.student_id, teacher_id=t1.id, subject='Информатика', lesson_date=now + timedelta(days=1), duration=60, status='planned'),
            Lesson(student_id=st.student_id, teacher_id=t2.id, subject='Физика', lesson_date=now - timedelta(days=1), duration=60, status='completed'),
        ])
        db.session.commit()
        t1_id, t2_id = t1.id, t2.id
        p_start = (now - timedelta(days=5)).date().isoformat()
        p_end = now.date().isoformat()

    _login(client, 'adm_pay')
    r_gen = client.post(
        '/admin/api/teachers/payroll/generate',
        json={'teacher_id': t1_id, 'period_start': p_start, 'period_end': p_end, 'adjustment_rub': 200, 'adjustment_note': 'Премия'},
    )
    assert r_gen.status_code == 200
    gen = r_gen.get_json()['generated'][0]
    assert gen['lessons_count'] == 2
    assert gen['total_amount_rub'] == 3500
    payout_id = gen['id']

    # Transition draft -> approved -> paid
    r_app = client.patch(f'/admin/api/teachers/payroll/{payout_id}', json={'status': 'approved'})
    assert r_app.status_code == 200 and r_app.get_json()['payout']['status'] == 'approved'
    r_paid = client.patch(f'/admin/api/teachers/payroll/{payout_id}', json={'status': 'paid'})
    assert r_paid.status_code == 200
    assert r_paid.get_json()['payout']['status'] == 'paid'
    assert r_paid.get_json()['payout']['paid_at'] is not None

    # UTF-8 BOM CSV export
    r_csv = client.get(f'/admin/api/teachers/payroll/export.csv?payout_id={payout_id}')
    assert r_csv.status_code == 200
    assert r_csv.data.startswith(b'\xef\xbb\xbf')
    text_csv = r_csv.data.decode('utf-8-sig')
    assert '3500' in text_csv
    assert 'Выплачено' in text_csv

    # Read-only isolation in teacher profile & API
    client.get('/logout')
    _login(client, 'tutor_pay_a')
    r_prof = client.get('/workspace/profile')
    assert r_prof.status_code == 200
    html = r_prof.get_data(as_text=True)
    assert 'Мои занятия и начисления' in html
    assert '3500' in html

    # Tutor A cannot request Tutor B's payroll
    assert client.get(f'/api/teacher/my-payroll?teacher_id={t2_id}').status_code == 403
    r_self = client.get('/api/teacher/my-payroll')
    assert r_self.status_code == 200
    assert len(r_self.get_json()['payroll']['payouts']) == 1

    # Tutor B sees 0 payouts of Tutor A
    client.get('/logout')
    _login(client, 'tutor_pay_b')
    r_b = client.get('/api/teacher/my-payroll')
    assert r_b.status_code == 200
    assert len(r_b.get_json()['payroll']['payouts']) == 0
