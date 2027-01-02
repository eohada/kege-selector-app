"""Tests for v3.50.0: Ban isolation, Analytics Center 360°, Checkpoints, Reschedules, Parent Report & invite_accept fix."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture
def client_and_app(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('BOOSTUDY_BACKGROUND_WORKERS_ENABLED', '0')
    monkeypatch.setenv('WTF_CSRF_ENABLED', 'False')

    flags_path = os.path.join(os.path.dirname(__file__), '..', 'config', 'prod_feature_flags.json')
    if os.path.isfile(flags_path):
        with open(flags_path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        flags = raw.get('flags', raw) if isinstance(raw, dict) else {}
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


def _mk_user(username: str, role: str, *, is_active: bool = True, full_name: str | None = None):
    from app.models import User, UserProfile, UserRole, db
    u = User(username=username, email=f'{username}@test.local', role=role, is_active=is_active)
    u.set_password('Secret123!')
    db.session.add(u)
    db.session.flush()
    db.session.add(UserRole(user_id=u.id, role=role))
    parts = (full_name or username).split(' ', 1)
    db.session.add(UserProfile(
        user_id=u.id,
        first_name=parts[0],
        last_name=parts[1] if len(parts) > 1 else '',
        timezone='Europe/Moscow',
    ))
    db.session.flush()
    return u


def _mk_student(user, tutor, *, name: str, is_active: bool = True):
    from app.models import Enrollment, Student, TeacherStudent, db
    st = Student(user_id=user.id, mentor_id=tutor.id, name=name, is_active=is_active)
    db.session.add(st)
    db.session.flush()
    db.session.add(TeacherStudent(teacher_id=tutor.id, student_id=user.id, status='active'))
    db.session.add(Enrollment(student_id=user.id, tutor_id=tutor.id, subject='Информатика', status='active'))
    db.session.flush()
    return st


def _login(client, user):
    with client.session_transaction() as sess:
        sess['_user_id'] = user.get_id()
        sess['_fresh'] = True


def test_ban_isolation_cascades_and_hides_everywhere(client_and_app):
    client, _app = client_and_app
    from app.models import Enrollment, FamilyTie, GroupStudent, SchoolGroup, Student, TeacherStudent, db
    from app.utils.relationship_scope import get_student_pk_ids_for_tutor, get_student_user_ids_for_tutor
    from app.utils.user_lifecycle import backfill_inactive_user_relations, set_user_active_state

    admin = _mk_user('adm1', 'admin', full_name='Admin One')
    tutor = _mk_user('tut1', 'tutor', full_name='Tutor One')
    parent = _mk_user('par1', 'parent', full_name='Parent One')
    u_active = _mk_user('st_ok', 'student', full_name='Active Student')
    u_ban = _mk_user('st_ban', 'student', full_name='Banned Student')
    u_desync = _mk_user('st_desync', 'student', is_active=False, full_name='Desync Student')

    s_active = _mk_student(u_active, tutor, name='Active Student')
    s_ban = _mk_student(u_ban, tutor, name='Banned Student')
    s_desync = _mk_student(u_desync, tutor, name='Desync Student', is_active=True)

    db.session.add(FamilyTie(parent_id=parent.id, student_id=u_ban.id, is_confirmed=True, access_level='full'))
    grp = SchoolGroup(title='Group A', owner_user_id=tutor.id, status='active')
    db.session.add(grp)
    db.session.flush()
    db.session.add(GroupStudent(group_id=grp.group_id, student_id=s_active.student_id))
    db.session.add(GroupStudent(group_id=grp.group_id, student_id=s_ban.student_id))
    db.session.commit()

    # Cascade block via set_user_active_state
    summary = set_user_active_state(u_ban, False, actor_user=admin, reason='test_block')
    db.session.commit()
    assert summary['students_updated'] == 1
    assert summary['teacher_students_archived'] == 1
    assert summary['enrollments_archived'] == 1
    assert summary['family_ties_unconfirmed'] == 1
    assert db.session.get(Student, s_ban.student_id).is_active is False
    assert TeacherStudent.query.filter_by(teacher_id=tutor.id, student_id=u_ban.id).first().status == 'archived'
    assert Enrollment.query.filter_by(tutor_id=tutor.id, student_id=u_ban.id).first().status == 'archived'
    assert FamilyTie.query.filter_by(parent_id=parent.id, student_id=u_ban.id).first().is_confirmed is False

    # Backfill catches previously desynced inactive user
    bf = backfill_inactive_user_relations()
    assert bf['updated']['students_active_but_user_inactive'] == 1
    assert bf['after']['students_active_but_user_inactive'] == 0
    assert db.session.get(Student, s_desync.student_id).is_active is False

    # Scope excludes both banned and desynced
    assert get_student_user_ids_for_tutor(tutor.id) == [u_active.id]
    assert get_student_pk_ids_for_tutor(tutor.id) == [s_active.student_id]

    # Endpoints as tutor hide banned & desynced
    _login(client, tutor)
    r_api = client.get('/api/teacher/analytics/360?mode=all&period=all')
    assert r_api.status_code == 200
    names = [s['name'] for s in r_api.get_json()['data']['catalog']['students']]
    assert names == ['Active Student']

    r_html = client.get('/teacher/analytics')
    assert r_html.status_code == 200
    body = r_html.get_data(as_text=True)
    assert 'Banned Student' not in body
    assert 'Desync Student' not in body

    r_ts = client.get('/teacher/students')
    assert r_ts.status_code == 200
    ts_body = r_ts.get_data(as_text=True)
    assert 'Banned Student' not in ts_body
    assert 'Desync Student' not in ts_body

    # Additional surfaces must hide banned & desynced users
    for surface_url in ('/students', '/api/global-search?q=Banned', '/groups', '/schedule', '/assignments', '/requests'):
        resp = client.get(surface_url, follow_redirects=True)
        assert resp.status_code == 200, f'{surface_url} -> {resp.status_code}'
        txt = resp.get_data(as_text=True)
        assert 'Banned Student' not in txt, f'Banned Student leaked into {surface_url}'
        assert 'Desync Student' not in txt, f'Desync Student leaked into {surface_url}'

    # Telegram teacher student list excludes blocked Users even if Student.is_active flipped
    from app.telegram.application import build_teacher_students
    s_ban.is_active = True
    db.session.commit()
    tg_names = [row['name'] for row in build_teacher_students(tutor)]
    assert 'Banned Student' not in tg_names

    # Admin users page still shows banned user
    _login(client, admin)
    r_adm = client.get('/admin/users')
    assert r_adm.status_code == 200
    assert 'st_ban' in r_adm.get_data(as_text=True)

    # Unban restores User.is_active & Student.is_active
    set_user_active_state(u_ban, True, actor_user=admin, reason='test_unblock')
    db.session.commit()
    assert u_ban.is_active is True
    assert db.session.get(Student, s_ban.student_id).is_active is True


def test_analytics_360_modes_rbac_reschedules_checkpoints_and_parent_report(client_and_app):
    client, _app = client_and_app
    from app.models import (
        Answer, Assignment, AssignmentTask, GradebookEntry, Lesson,
        LessonRescheduleEvent, StudentDiagnosticCheckpoint, Submission, Tasks,
        TeacherStudentNote, db,
    )

    tutor_a = _mk_user('tut_a', 'tutor', full_name='Tutor A')
    tutor_b = _mk_user('tut_b', 'tutor', full_name='Tutor B')
    ua1 = _mk_user('ua1', 'student', full_name='Ivan Petrov')
    ua2 = _mk_user('ua2', 'student', full_name='Anna Petrova')
    ub1 = _mk_user('ub1', 'student', full_name='Other Student')

    sa1 = _mk_student(ua1, tutor_a, name='Ivan Petrov')
    sa2 = _mk_student(ua2, tutor_a, name='Anna Petrova')
    sb1 = _mk_student(ub1, tutor_b, name='Other Student')

    now = datetime.now(timezone.utc)
    # Lessons + reschedule event (no double count with is_rescheduled=True)
    l1 = Lesson(student_id=sa1.student_id, teacher_id=tutor_a.id, topic='Рекурсия', status='completed', lesson_date=(now - timedelta(days=2)).replace(tzinfo=None), is_rescheduled=True)
    l2 = Lesson(student_id=sa2.student_id, teacher_id=tutor_a.id, topic='Графы', status='completed', lesson_date=(now - timedelta(days=1)).replace(tzinfo=None), is_rescheduled=False)
    db.session.add_all([l1, l2])
    db.session.flush()
    db.session.add(LessonRescheduleEvent(
        lesson_id=l1.lesson_id,
        student_id=sa1.student_id,
        teacher_id=tutor_a.id,
        old_date=now - timedelta(days=3),
        new_date=now - timedelta(days=2),
        initiated_by_role='student',
        reason='Болел',
    ))

    # Tasks & 4 work types
    t5 = Tasks(task_number=5, content_html='<p>Task 5</p>', answer='42', is_active=True)
    db.session.add(t5)
    db.session.flush()

    a_hw = Assignment(title='HW 1', assignment_type='homework', created_by_id=tutor_a.id, is_active=True)
    a_test = Assignment(title='KR 1', assignment_type='test', created_by_id=tutor_a.id, is_active=True)
    db.session.add_all([a_hw, a_test])
    db.session.flush()
    at_hw = AssignmentTask(assignment_id=a_hw.assignment_id, task_id=t5.task_id, order_index=0, max_score=1)
    at_test = AssignmentTask(assignment_id=a_test.assignment_id, task_id=t5.task_id, order_index=0, max_score=1)
    db.session.add_all([at_hw, at_test])
    db.session.flush()

    sub_hw = Submission(assignment_id=a_hw.assignment_id, student_id=sa1.student_id, status='GRADED', percentage=100.0, total_score=1, max_score=1, graded_at=now)
    sub_test = Submission(assignment_id=a_test.assignment_id, student_id=sa2.student_id, status='GRADED', percentage=0.0, total_score=0, max_score=1, graded_at=now)
    db.session.add_all([sub_hw, sub_test])
    db.session.flush()
    db.session.add(Answer(submission_id=sub_hw.submission_id, assignment_task_id=at_hw.assignment_task_id, is_correct=True, score=1, max_score=1, reviewed_at=now))
    db.session.add(Answer(submission_id=sub_test.submission_id, assignment_task_id=at_test.assignment_task_id, is_correct=False, score=0, max_score=1, reviewed_at=now))

    # Private teacher note (MUST NEVER appear in parent report!)
    db.session.add(TeacherStudentNote(teacher_id=tutor_a.id, student_id=sa1.student_id, notes='SECRET_TUTOR_NOTE_123'))
    db.session.commit()

    _login(client, tutor_a)

    # RBAC: tutor_a cannot access tutor_b's student
    r_forbid = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={sb1.student_id}')
    assert r_forbid.status_code == 403
    r_rep_forbid = client.get(f'/api/teacher/analytics/parent-report?student_ids={sb1.student_id}')
    assert r_rep_forbid.status_code == 403

    # Multi-select: 2 students together
    r_multi = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={sa1.student_id},{sa2.student_id}&period=30d')
    assert r_multi.status_code == 200
    d = r_multi.get_json()['data']
    assert d['kpi']['selected_students_count'] == 2
    assert d['kpi']['lessons_completed'] == 2
    assert d['kpi']['lessons_rescheduled'] == 1
    assert d['kpi']['reschedule_events_total'] == 1
    assert d['kpi']['avg_score'] == 50.0
    m5 = next(row for row in d['task_matrix'] if row['task_number'] == 5)
    assert m5['total'] == 2 and m5['correct'] == 1 and m5['pct'] == 50.0
    assert m5['by_type']['homework']['pct'] == 100
    assert m5['by_type']['test']['pct'] == 0

    # Create checkpoint with assignment + task_number link + gradebook sync
    r_cp = client.post('/api/teacher/analytics/checkpoints', json={
        'student_id': sa1.student_id,
        'title': 'Срез январь',
        'score_value': 20,
        'max_score': 29,
        'predicted_score': 82,
        'target_score': 90,
        'grade_text': '5',
        'teacher_comment': 'Хорошая динамика',
        'assignment_ids': [a_hw.assignment_id],
        'task_numbers': [5, 19],
        'sync_gradebook': True,
    })
    assert r_cp.status_code == 201
    cp_id = r_cp.get_json()['checkpoint_id']
    gb_id = r_cp.get_json()['gradebook_entry_id']
    assert gb_id is not None
    assert db.session.get(GradebookEntry, gb_id).checkpoint_id == cp_id

    # Edit checkpoint
    r_patch = client.patch(f'/api/teacher/analytics/checkpoints/{cp_id}', json={
        'score_value': 24,
        'grade_text': '5+',
    })
    assert r_patch.status_code == 200
    assert db.session.get(StudentDiagnosticCheckpoint, cp_id).score_value == 24.0
    assert db.session.get(GradebookEntry, gb_id).score == 24

    # Parent report excludes private note!
    r_rep = client.get(f'/api/teacher/analytics/parent-report?student_ids={sa1.student_id},{sa2.student_id}&period=30d')
    assert r_rep.status_code == 200
    rep_json = json.dumps(r_rep.get_json(), ensure_ascii=False)
    assert 'SECRET_TUTOR_NOTE_123' not in rep_json
    assert 'Срез январь' in rep_json

    # CSV export works
    r_csv = client.get(f'/api/teacher/analytics/parent-report?student_ids={sa1.student_id}&format=csv')
    assert r_csv.status_code == 200
    assert 'text/csv' in r_csv.content_type
    assert 'SECRET_TUTOR_NOTE_123' not in r_csv.get_data(as_text=True)

    # Delete checkpoint removes synced gradebook entry
    r_del = client.delete(f'/api/teacher/analytics/checkpoints/{cp_id}')
    assert r_del.status_code == 200
    assert db.session.get(StudentDiagnosticCheckpoint, cp_id) is None
    assert db.session.get(GradebookEntry, gb_id) is None


def test_admin_teacher_invite_endpoint_fixed(client_and_app):
    client, _app = client_and_app
    admin = _mk_user('adm_inv', 'admin', full_name='Admin Invite')
    _login(client, admin)
    resp = client.post('/admin/api/teachers/invites/create', json={'note': 'Test invite'})
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload.get('success') is True
    assert '/invite/' in (payload.get('invite_url') or '')


def test_v3_50_1_classwork_outcomes_consistency_and_private_exclusion(client_and_app):
    client, _app = client_and_app
    from app.models import (
        Assignment, AssignmentTask, Lesson, LessonOutcome, LessonTask,
        Student, Submission, Tasks, db,
    )

    tutor = _mk_user('tut_501', 'tutor', full_name='Tutor 501')
    tutor2 = _mk_user('tut_502', 'tutor', full_name='Tutor 502')
    u_st = _mk_user('st_501', 'student', full_name='Olga Smirnova')
    st = _mk_student(u_st, tutor, name='Olga Smirnova')
    st.notes = 'SECRET_STUDENT_CARD_NOTE'
    db.session.flush()

    now = datetime.now(timezone.utc)
    lesson = Lesson(
        student_id=st.student_id,
        teacher_id=tutor.id,
        topic='Комбинаторика 08',
        status='completed',
        lesson_date=(now - timedelta(days=1)).replace(tzinfo=None),
        notes='SECRET_LESSON_PRIVATE_NOTE',
        homework_result_notes='Разобрано ДЗ №2',
    )
    db.session.add(lesson)
    db.session.flush()

    db.session.add(LessonOutcome(
        lesson_id=lesson.lesson_id,
        covered=['Правило произведения', '№8'],
        mastery='good',
        comprehension_score=4,
        teacher_note='SECRET_OUTCOME_PRIVATE_NOTE',
        created_by_user_id=tutor.id,
    ))

    # 3 classwork tasks: 1 pending with student_submission (ungraded), 1 graded correct, 1 untouched pending
    t8_a = Tasks(task_number=8, content_html='<p>Task 8a</p>', answer='12', is_active=True)
    t8_b = Tasks(task_number=8, content_html='<p>Task 8b</p>', answer='15', is_active=True)
    t8_c = Tasks(task_number=5, content_html='<p>Task 5c</p>', answer='7', is_active=True)
    db.session.add_all([t8_a, t8_b, t8_c])
    db.session.flush()
    db.session.add_all([
        LessonTask(lesson_id=lesson.lesson_id, task_id=t8_a.task_id, assignment_type='classwork', status='pending', student_submission='12'),
        LessonTask(lesson_id=lesson.lesson_id, task_id=t8_b.task_id, assignment_type='classwork', status='graded', submission_correct=True, student_answer='15'),
        LessonTask(lesson_id=lesson.lesson_id, task_id=t8_c.task_id, assignment_type='classwork', status='pending'),
    ])

    # 2 homework submissions (1 graded, 1 assigned) -> MUST match 1/2 in BOTH work_types AND students_table!
    hw = Assignment(title='HW 501', assignment_type='homework', created_by_id=tutor.id, is_active=True)
    db.session.add(hw)
    db.session.flush()
    hw2 = Assignment(title='HW 502', assignment_type='homework', created_by_id=tutor.id, is_active=True)
    db.session.add(hw2)
    db.session.flush()
    db.session.add(Submission(assignment_id=hw.assignment_id, student_id=st.student_id, status='GRADED', percentage=80.0, total_score=4, max_score=5, graded_at=now))
    db.session.add(Submission(assignment_id=hw2.assignment_id, student_id=st.student_id, status='ASSIGNED'))
    db.session.commit()

    # RBAC: foreign tutor cannot update lesson outcome
    _login(client, tutor2)
    assert client.post(f'/api/teacher/analytics/lessons/{lesson.lesson_id}/outcome', json={'teacher_note': 'hack'}).status_code == 403

    _login(client, tutor)
    r = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    assert r.status_code == 200
    d = r.get_json()['data']

    # Classwork = honest joint lesson review (NEVER '0/0', NEVER 'ждёт проверки')
    lh = d['lesson_history'][0]
    assert lh['classwork_total'] == 3
    assert '0/0' not in lh['classwork_label']
    assert 'ждёт проверки' not in lh['classwork_label'].lower()
    assert 'разобрано: 3' in lh['classwork_label'].lower()
    assert lh['has_outcome'] is True
    assert 'Правило произведения' in lh['outcome_preview']

    # 1-to-1 consistency between KPI, HW tile, and students_table
    hw_tile = next(x for x in d['work_types_summary'] if x['key'] == 'homework')
    st_row = d['students_table'][0]
    assert d['kpi']['graded_works_count'] == hw_tile['count_graded'] == st_row['graded_count'] == 1
    assert d['kpi']['total_works_count'] == hw_tile['count_total'] == st_row['total_works'] == 2

    # Historical Student.notes surfaced in Dossier!
    assert any('SECRET_STUDENT_CARD_NOTE' in n['body'] for n in d['private_notes'])
    assert len(d['lesson_notes_feed']) == 1

    # KPI explanations present and clean
    assert 'перенос' not in d['kpi_explanations']['problem_topics']['breakdown'].lower()
    assert 'до дедлайна' in d['kpi_explanations']['hw_on_time']['breakdown'].lower()

    # Unified outcome save (matching lesson_studio_finish)
    r_upd = client.post(f'/api/teacher/analytics/lessons/{lesson.lesson_id}/outcome', json={
        'completed': 'Графы; Дейкстра',
        'repeat': 'DFS',
        'homework': 'Вариант №7',
        'private_note': 'Updated outcome note',
    })
    assert r_upd.status_code == 200
    r2 = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    od2 = r2.get_json()['data']['lesson_history'][0]['outcome_detail']
    assert 'Дейкстра' in od2['completed_text']
    assert 'DFS' in od2['repeat_text']
    assert od2['homework'] == 'Вариант №7'
    assert od2['private_note'] == 'Updated outcome note'
    assert od2['lesson_notes'].count('Итог индивидуального урока:') == 0

    # Parent report NEVER leaks any private note!
    r_rep = client.get(f'/api/teacher/analytics/parent-report?student_ids={st.student_id}&period=30d')
    assert r_rep.status_code == 200
    rep_str = json.dumps(r_rep.get_json(), ensure_ascii=False)
    for secret in ('SECRET_STUDENT_CARD_NOTE', 'SECRET_LESSON_PRIVATE_NOTE', 'SECRET_OUTCOME_PRIVATE_NOTE', 'Updated outcome note'):
        assert secret not in rep_str, f'{secret} leaked into parent report!'


def test_v3_50_2_subject_split_active_hw_drilldown_and_garbage_filter(client_and_app):
    client, _app = client_and_app
    from app.models import (
        Answer, Assignment, AssignmentTask, Course, Lesson, LessonTask,
        Submission, Tasks, db,
    )

    tutor = _mk_user('tut_502a', 'tutor', full_name='Tutor 502A')
    other_tutor = _mk_user('tut_502b', 'tutor', full_name='Tutor 502B')
    u_st = _mk_user('st_502', 'student', full_name='Ivan Petrov')
    st = _mk_student(u_st, tutor, name='Ivan Petrov')

    ec_inf = Course(title='ЕГЭ Информатика', slug='ege-inf-502', is_active=True)
    ec_math = Course(title='ЕГЭ Математика — профиль', slug='ege-math-502', is_active=True)
    db.session.add_all([ec_inf, ec_math])
    db.session.flush()

    now = datetime.now(timezone.utc)

    # Same task_number=6 in TWO different courses + active unsubmitted №11
    t6_inf = Tasks(task_number=6, course_id=ec_inf.id, content_html='<p>Inf 6</p>', answer='42', is_active=True)
    t6_math = Tasks(task_number=6, course_id=ec_math.id, content_html='<p>Math 6</p>', answer='10', is_active=True)
    t11_inf = Tasks(task_number=11, course_id=ec_inf.id, content_html='<p>Inf 11</p>', answer='99', is_active=True)
    db.session.add_all([t6_inf, t6_math, t11_inf])
    db.session.flush()

    # Graded HW with Inf №6 (CORRECT) and Math №6 (WRONG)
    asg_graded = Assignment(title='HW Graded 502', assignment_type='homework', created_by_id=tutor.id, is_active=True)
    asg_open = Assignment(title='HW Open 502', assignment_type='homework', created_by_id=tutor.id, is_active=True, deadline=now + timedelta(days=3))
    db.session.add_all([asg_graded, asg_open])
    db.session.flush()

    at_inf6 = AssignmentTask(assignment_id=asg_graded.assignment_id, task_id=t6_inf.task_id, order_index=1, max_score=1)
    at_math6 = AssignmentTask(assignment_id=asg_graded.assignment_id, task_id=t6_math.task_id, order_index=2, max_score=1)
    at_inf11 = AssignmentTask(assignment_id=asg_open.assignment_id, task_id=t11_inf.task_id, order_index=1, max_score=1)
    db.session.add_all([at_inf6, at_math6, at_inf11])
    db.session.flush()

    sub_g = Submission(assignment_id=asg_graded.assignment_id, student_id=st.student_id, status='GRADED', percentage=50.0, total_score=1, max_score=2, graded_at=now)
    sub_o = Submission(assignment_id=asg_open.assignment_id, student_id=st.student_id, status='ASSIGNED')
    db.session.add_all([sub_g, sub_o])
    db.session.flush()

    db.session.add_all([
        Answer(submission_id=sub_g.submission_id, assignment_task_id=at_inf6.assignment_task_id, value='42', is_correct=True, score=1, reviewed_at=now),
        Answer(submission_id=sub_g.submission_id, assignment_task_id=at_math6.assignment_task_id, value='7', is_correct=False, score=0, reviewed_at=now),
    ])

    # Lesson with internal '_' garbage in review_summaries + duplicate outcome block + joint classwork №6 Inf
    lesson = Lesson(
        student_id=st.student_id,
        teacher_id=tutor.id,
        topic='Разбор черепахи',
        status='completed',
        lesson_date=(now - timedelta(days=2)).replace(tzinfo=None),
        notes='Заметка до\n\nИтог индивидуального урока:\nОсвоено: №6\n\nИтог индивидуального урока:\nОсвоено: №6',
        review_summaries={
            '_studio': {'agenda': ['internal'], 'outcome': {'completed': ['№6 черепаха'], 'repeat': ['№11'], 'homework': 'HW 502', 'published': True}, 'teacher_private_note': 'PRIVATE_502'},
            '_os_workspace': {'code': 'print(1)'},
            '_os_page_workspaces': {'1': {'code': 'x=1'}},
            'task_provenance': {'abc': 123},
        },
    )
    cancelled_old = Lesson(
        student_id=st.student_id,
        teacher_id=tutor.id,
        topic='Старый отменённый',
        status='cancelled',
        lesson_date=(now - timedelta(days=90)).replace(tzinfo=None),
    )
    db.session.add_all([lesson, cancelled_old])
    db.session.flush()

    t6_inf_cw = Tasks(task_number=6, course_id=ec_inf.id, content_html='<p>Inf 6 cw</p>', answer='55', is_active=True)
    db.session.add(t6_inf_cw)
    db.session.flush()
    db.session.add(LessonTask(lesson_id=lesson.lesson_id, task_id=t6_inf_cw.task_id, assignment_type='classwork', status='pending', student_submission='55'))
    db.session.commit()

    # RBAC: foreign tutor blocked on matrix-detail
    _login(client, other_tutor)
    r_forb = client.get(f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}&task_number=6&course_key=ec:{ec_inf.id}')
    assert r_forb.status_code == 403

    # Owner tutor checks analytics payload
    _login(client, tutor)
    r = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    assert r.status_code == 200
    d = r.get_json()['data']

    # 1. Garbage '_' keys & task_provenance COMPLETELY stripped from lesson preview & outcome detail
    lh = d['lesson_history'][0]
    for bad_key in ('_os_page_workspaces', '_os_workspace', '_studio', 'task_provenance'):
        assert bad_key not in (lh['outcome_preview'] or '')
        assert bad_key not in (lh['outcome_detail']['review_summary_text'] or '')
    assert 'Итог индивидуального урока:' not in (lh['outcome_detail']['lesson_notes'] or '')
    assert lh['outcome_detail']['completed_text'] == '№6 черепаха'
    assert lh['outcome_detail']['repeat_text'] == '№11'

    # 2. Honest cancellation hint (0 in 30d, 1 all-time)
    assert d['kpi']['lessons_cancelled'] == 0
    assert d['kpi']['all_time_cancelled_count'] == 1

    # 3. Classwork coverage tile (does NOT affect %!)
    cw_tile = next(x for x in d['work_types_summary'] if x['key'] == 'classwork')
    assert cw_tile['metric_mode'] == 'coverage'
    assert '1 задач' in cw_tile['display_value']

    # 4. Subject split: Inf №6 (100%, 1/1 + 1 lesson review) != Math №6 (0%, 0/1)
    mx = {(row['course_key'], row['task_number']): row for row in d['task_matrix']}
    inf6 = mx[(f'ec:{ec_inf.id}', 6)]
    math6 = mx[(f'ec:{ec_math.id}', 6)]
    assert inf6['correct'] == 1 and inf6['total'] == 1 and inf6['pct'] == 100.0
    assert inf6['lesson_review_count'] == 1  # joint review did NOT pollute independent %!
    assert math6['correct'] == 0 and math6['total'] == 1 and math6['pct'] == 0.0 and math6['status'] == 'gap'

    # 5. Active unsubmitted HW (№11) APPEARS in matrix as 'assigned'
    inf11 = mx[(f'ec:{ec_inf.id}', 11)]
    assert inf11['status'] == 'assigned'
    assert inf11['active_hw_count'] == 1

    # 6. Drill-Down endpoint returns exact independent, lesson_review, and links
    r_md = client.get(f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}&period=30d&task_number=6&course_key=ec:{ec_inf.id}')
    assert r_md.status_code == 200
    md = r_md.get_json()['data']
    assert md['summary']['indep_correct'] == 1 and md['summary']['indep_total'] == 1
    assert md['summary']['lesson_reviews_count'] == 1
    assert md['independent'][0]['link_url'] == (
        f'/task-workspace/?context_type=submission_task&context_id={sub_g.submission_id}'
        f'&assignment_task_id={at_inf6.assignment_task_id}&review=1'
    )
    assert md['independent'][0]['student_answer'] == '42'
    assert md['independent'][0]['correct_answer'] == '42'
    assert md['lesson_reviews'][0]['link_url'] == f'/lesson/{lesson.lesson_id}/room'

    # 7. Zero native title="..." on '?' help elements in rendered HTML
    r_html = client.get('/teacher/analytics')
    assert r_html.status_code == 200
    html_txt = r_html.get_data(as_text=True)
    import re
    for m in re.finditer(r'<[^>]*a360-help-btn[^>]*>', html_txt):
        assert 'title=' not in m.group(0), f'Native title found on help btn: {m.group(0)}'
    assert 'title="Перейти к истории уроков"' not in html_txt
    assert 'title="Открыть проблемные номера"' not in html_txt


def test_v3_50_3_matrix_detail_trainer_events_notes_crud_and_unified_outcome(client_and_app):
    client, _app = client_and_app
    from app.models import (
        AnalyticsEvent, Course, Lesson, LessonOutcome, Tasks, db,
    )

    tutor = _mk_user('tut_503a', 'tutor', full_name='Tutor 503A')
    tutor2 = _mk_user('tut_503b', 'tutor', full_name='Tutor 503B')
    u_st = _mk_user('st_503', 'student', full_name='Maria Volkova')
    st = _mk_student(u_st, tutor, name='Maria Volkova')

    ec10 = Course(title='ЕГЭ Информатика (QA Приёмка)', slug='qa-ege-inf-503', is_active=True)
    db.session.add(ec10)
    db.session.flush()
    t24 = Tasks(task_number=24, course_id=ec10.id, content_html='<p>Task 24</p>', answer='1234', is_active=True)
    db.session.add(t24)
    db.session.flush()

    now = datetime.now(timezone.utc)
    # Reproduce the exact prod 500: AnalyticsEvent without assignment (previously crashed on ev.event_type!)
    db.session.add(AnalyticsEvent(
        user_id=u_st.id,
        task_id=t24.task_id,
        is_correct=False,
        task_type=24,
        mode='trainer',
        time_spent_sec=95,
        behavior_flags={'student_answer': '999'},
        timestamp=now - timedelta(days=1),
    ))
    lesson = Lesson(
        student_id=st.student_id,
        teacher_id=tutor.id,
        topic='Строки №24',
        status='in_progress',
        lesson_date=(now - timedelta(hours=2)).replace(tzinfo=None),
    )
    db.session.add(lesson)
    db.session.commit()

    # 1. matrix-detail returns 200 (NO 500!) for ec:<id>, general, and none
    _login(client, tutor)
    r_md = client.get(f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}&period=30d&course_key=ec:{ec10.id}&task_number=24')
    assert r_md.status_code == 200
    md = r_md.get_json()['data']
    assert md['summary']['indep_total'] == 1 and md['summary']['indep_correct'] == 0
    assert len(md['trainer_events']) == 1
    assert md['trainer_events'][0]['source'] == 'Тренажёр'
    assert md['trainer_events'][0]['student_answer'] == '999'
    assert md['trainer_events'][0]['correct_answer'] == '1234'
    assert md['trainer_events'][0]['time_spent_sec'] == 95
    assert client.get(f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}&period=30d&course_key=none&task_number=24').status_code == 200

    # Matrix row carries trainer_count
    r_360 = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    assert r_360.status_code == 200
    row24 = next(r for r in r_360.get_json()['data']['task_matrix'] if r['task_number'] == 24)
    assert row24['trainer_count'] == 1

    # 2. Private Notes CRUD + RBAC 403 for foreign tutor
    r_create = client.post('/api/teacher/analytics/notes/private', json={'student_id': st.student_id, 'body': 'First note'})
    assert r_create.status_code == 201
    note_id = r_create.get_json()['id']

    r_create2 = client.post('/api/teacher/analytics/notes/private', json={'student_id': st.student_id, 'body': 'Second note'})
    assert r_create2.status_code == 201
    note_id2 = r_create2.get_json()['id']
    assert note_id != note_id2

    # Foreign tutor cannot edit or delete
    _login(client, tutor2)
    assert client.patch(f'/api/teacher/analytics/notes/private/{note_id}', json={'body': 'hack'}).status_code == 403
    assert client.delete(f'/api/teacher/analytics/notes/private/{note_id}').status_code == 403

    # Owner tutor edits note 1 and deletes note 2
    _login(client, tutor)
    assert client.patch(f'/api/teacher/analytics/notes/private/{note_id}', json={'body': 'Edited first note'}).status_code == 200
    assert client.delete(f'/api/teacher/analytics/notes/private/{note_id2}').status_code == 200
    notes_after = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d').get_json()['data']['private_notes']
    assert len(notes_after) == 1
    assert notes_after[0]['body'] == 'Edited first note'

    # 3. Family Comment CRUD + RBAC
    r_fc = client.post('/api/teacher/analytics/notes/family', json={'student_id': st.student_id, 'body': 'Hello family'})
    assert r_fc.status_code == 201
    fc_id = r_fc.get_json()['id']
    _login(client, tutor2)
    assert client.patch(f'/api/teacher/analytics/notes/family/{fc_id}', json={'body': 'hack'}).status_code == 403
    assert client.delete(f'/api/teacher/analytics/notes/family/{fc_id}').status_code == 403
    _login(client, tutor)
    assert client.patch(f'/api/teacher/analytics/notes/family/{fc_id}', json={'body': 'Updated family comment'}).status_code == 200
    assert client.delete(f'/api/teacher/analytics/notes/family/{fc_id}').status_code == 200
    assert client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d').get_json()['data']['family_comments'] == []

    # 4. Unified expanded outcome sync between lesson_studio_finish AND Analytics Lesson Drawer
    r_fin = client.post(f'/lesson/{lesson.lesson_id}/studio/finish', json={
        'action': 'save_outcome',
        'outcome': {
            'completed': ['Срезы строк', 'Два указателя'],
            'repeat': ['Рекурсия'],
            'homework': 'ДЗ №24 (5 задач)',
            'next_action': 'Перейти к №26',
            'mastery': 'confident',
            'comprehension_score': 5,
            'private_note': 'PRIVATE_STUDIO_503',
        },
    })
    assert r_fin.status_code == 200
    od = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d').get_json()['data']['lesson_history'][0]['outcome_detail']
    assert 'Два указателя' in od['completed_text']
    assert od['repeat_text'] == 'Рекурсия'
    assert od['homework'] == 'ДЗ №24 (5 задач)'
    assert od['next_action'] == 'Перейти к №26'
    assert od['mastery'] == 'confident' and od['mastery_label'] == 'Уверенно'
    assert od['comprehension_score'] == 5
    assert od['private_note'] == 'PRIVATE_STUDIO_503'
    assert 'Итог индивидуального урока:' not in (od['lesson_notes'] or '')

    # Reverse sync: update from Analytics Drawer -> reflected in LessonOutcome + _studio.outcome
    r_an = client.post(f'/api/teacher/analytics/lessons/{lesson.lesson_id}/outcome', json={
        'completed': 'Срезы; Маски',
        'repeat': 'Жадные алгоритмы',
        'homework': 'Вариант №8',
        'next_action': 'Закрепить №24',
        'mastery': 'in_progress',
        'comprehension_score': 4,
        'private_note': 'PRIVATE_UPDATED_503',
    })
    assert r_an.status_code == 200
    lo_db = LessonOutcome.query.filter_by(lesson_id=lesson.lesson_id).first()
    assert lo_db.mastery == 'in_progress'
    assert lo_db.comprehension_score == 4
    assert lo_db.teacher_note == 'PRIVATE_UPDATED_503'
    l_db = db.session.get(Lesson, lesson.lesson_id)
    assert l_db.review_summaries['_studio']['outcome']['next_action'] == 'Закрепить №24'
    assert l_db.review_summaries['_studio']['outcome']['mastery'] == 'in_progress'
    assert 'Итог индивидуального урока:' not in (l_db.notes or '')


def test_v3_50_4_event_dedup_and_exact_task_deeplink(client_and_app):
    client, _app = client_and_app
    from app.models import db, Course, Tasks, Assignment, AssignmentTask, Submission, Answer, AnalyticsEvent

    tutor = _mk_user('tutor_504', 'tutor', full_name='Tutor 504')
    st_user = _mk_user('stud_504', 'student', full_name='Ученик 504')
    st = _mk_student(st_user, tutor, name='Ученик 504')

    math_course = Course(title='ЕГЭ Математика — профиль', slug='ege_math_profile_504')
    db.session.add(math_course)
    db.session.flush()

    t1 = Tasks(
        task_number=1,
        course_id=math_course.id,
        site_task_id='t504_1',
        content_html='<p>Вписанная окружность в четырёхугольник</p>',
        answer='10',
    )
    t2 = Tasks(
        task_number=2,
        course_id=math_course.id,
        site_task_id='t504_2',
        content_html='<p>Скалярное произведение векторов AB и AC</p>',
        answer='5',
    )
    t10 = Tasks(
        task_number=10,
        course_id=math_course.id,
        site_task_id='t504_10',
        content_html='<p>Математическое ожидание в лотерее</p>',
        answer='20',
    )
    db.session.add_all([t1, t2, t10])
    db.session.flush()

    now = datetime.now(timezone.utc)
    asg = Assignment(
        title='ДЗ Геометрия 504',
        assignment_type='homework',
        created_by_id=tutor.id,
        is_active=True,
        exam_course_id=math_course.id,
    )
    db.session.add(asg)
    db.session.flush()

    at1 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t1.task_id, order_index=0, max_score=2)
    at2 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t2.task_id, order_index=1, max_score=2)
    at10 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t10.task_id, order_index=9, max_score=2)
    db.session.add_all([at1, at2, at10])
    db.session.flush()

    sub = Submission(
        assignment_id=asg.assignment_id,
        student_id=st.student_id,
        status='GRADED',
        total_score=4,
        max_score=6,
        percentage=66.7,
        graded_at=now,
    )
    db.session.add(sub)
    db.session.flush()

    ans1 = Answer(submission_id=sub.submission_id, assignment_task_id=at1.assignment_task_id, value='10', is_correct=True, score=2)
    ans2 = Answer(submission_id=sub.submission_id, assignment_task_id=at2.assignment_task_id, value='5', is_correct=True, score=2)
    ans10 = Answer(submission_id=sub.submission_id, assignment_task_id=at10.assignment_task_id, value='1', is_correct=False, score=0)
    db.session.add_all([ans1, ans2, ans10])
    db.session.flush()

    # Fake/duplicate homework events — including scrambled task_type=10 for task #2!
    db.session.add_all([
        AnalyticsEvent(
            user_id=st_user.id, task_id=t2.task_id, submission_id=sub.submission_id,
            answer_id=ans2.answer_id, mode='homework_manual', task_type=10, is_correct=True, timestamp=now,
        ),
        AnalyticsEvent(
            user_id=st_user.id, task_id=t2.task_id, submission_id=sub.submission_id,
            answer_id=ans2.answer_id, mode='homework_teacher_grade', task_type=10, is_correct=True, timestamp=now,
        ),
        AnalyticsEvent(
            user_id=st_user.id, task_id=t10.task_id, submission_id=sub.submission_id,
            answer_id=ans10.answer_id, mode='homework_manual', task_type=10, is_correct=False, timestamp=now,
        ),
        AnalyticsEvent(
            user_id=st_user.id, task_id=t10.task_id, submission_id=sub.submission_id,
            answer_id=ans10.answer_id, mode=None, task_type=10, is_correct=False, timestamp=now,
        ),
        # Unlinked homework_manual (defensive check) must ALSO be excluded!
        AnalyticsEvent(
            user_id=st_user.id, task_id=t10.task_id, submission_id=None,
            answer_id=None, mode='homework_manual', task_type=10, is_correct=False, timestamp=now,
        ),
        # Genuine unlinked trainer event (task_type intentionally wrong -> Tasks.task_number=2 wins!)
        AnalyticsEvent(
            user_id=st_user.id, task_id=t2.task_id, submission_id=None,
            answer_id=None, mode='trainer', task_type=19, is_correct=False, timestamp=now,
        ),
    ])
    db.session.commit()

    _login(client, tutor)
    r = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    assert r.status_code == 200
    matrix = r.get_json()['data']['task_matrix']
    by_num = {row['task_number']: row for row in matrix}

    # №10 must have ONLY 1 attempt (from Answer), 0 trainer attempts!
    assert 10 in by_num
    assert by_num[10]['total'] == 1
    assert by_num[10]['correct'] == 0
    assert by_num[10]['trainer_count'] == 0

    # №2 must have 1 Answer (correct) + 1 genuine trainer event (incorrect) = 2 total, trainer_count=1
    assert 2 in by_num
    assert by_num[2]['total'] == 2
    assert by_num[2]['correct'] == 1
    assert by_num[2]['trainer_count'] == 1

    # №19 must NOT exist (genuine trainer event used Tasks.task_number=2, not ev.task_type=19)
    assert 19 not in by_num

    # Matrix detail for №10: exact deep-link to at10 (NOT at1!), topic hint present, 0 trainer_events
    ck = by_num[10]['course_key']
    rd = client.get(
        f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}'
        f'&period=30d&course_key={ck}&task_number=10'
    )
    assert rd.status_code == 200
    detail = rd.get_json()['data']
    assert detail['summary']['indep_total'] == 1
    assert detail['summary']['trainer_count'] == 0
    assert detail['trainer_events'] == []
    assert len(detail['independent']) == 1
    item10 = detail['independent'][0]
    assert item10['assignment_task_id'] == at10.assignment_task_id
    assert f'assignment_task_id={at10.assignment_task_id}' in item10['link_url']
    assert f'assignment_task_id={at1.assignment_task_id}' not in item10['link_url']
    assert 'Математическое ожидание' in item10['task_topic']

    # Direct navigation to exact deep-link opens workspace for at10
    r_ws = client.get(item10['link_url'])
    assert r_ws.status_code == 200

    # Safety net: /submissions/<id>/grade?assignment_task_id=<at10> redirects to at10, not at1
    r_red = client.get(f'/submissions/{sub.submission_id}/grade?assignment_task_id={at10.assignment_task_id}', follow_redirects=False)
    assert r_red.status_code in (301, 302)
    assert f'assignment_task_id={at10.assignment_task_id}' in (r_red.headers.get('Location') or '')


def test_v3_50_5_author_tasks_importer_and_manual_number_patch(client_and_app):
    client, _app = client_and_app
    from app.models import db, Course, Tasks, Assignment, AssignmentTask, Submission, Answer, AnalyticsEvent
    from app.assignments.ai_importer import _extract_task_number
    from app.analytics import AnalyticsEngine

    # 1. AI importer MUST NOT fall back to idx or digits in id
    assert _extract_task_number({'id': '7.A.2', 'prompt': 'Convert 45 deg'}, 5) == 0
    assert _extract_task_number({'prompt': 'No number here'}, 9) == 0
    assert _extract_task_number({'task_number': 13, 'prompt': 'TCP/IP'}, 1) == 13
    assert _extract_task_number({'exam_task_number': 0, 'prompt': 'Custom'}, 2) == 0

    tutor = _mk_user('tut_505a', 'tutor', full_name='Tutor 505A')
    other_tutor = _mk_user('tut_505b', 'tutor', full_name='Tutor 505B')
    st_user = _mk_user('st_505', 'student', full_name='Student 505')
    st = _mk_student(st_user, tutor, name='Student 505')

    math_course = Course(title='ЕГЭ Математика — профиль', slug='ege_math_profile_505', is_active=True)
    db.session.add(math_course)
    db.session.flush()

    t_num1 = Tasks(
        task_number=1, course_id=math_course.id, site_task_id='fipi_505_1',
        content_html='<p>Planimetry 1</p>', answer='5', is_active=True,
    )
    t_num10 = Tasks(
        task_number=10, course_id=math_course.id, site_task_id='manual:505_custom',
        created_by_id=tutor.id, content_html='<p>Математическое ожидание</p>', answer='20', is_active=True,
    )
    t_author = Tasks(
        task_number=0, course_id=math_course.id, site_task_id='manual:505_auth0',
        created_by_id=tutor.id, content_html='<p>Градусы в радианы</p>', answer='pi/4', is_active=True,
    )
    db.session.add_all([t_num1, t_num10, t_author])
    db.session.flush()

    now = datetime.now(timezone.utc)
    asg = Assignment(
        title='HW 505', assignment_type='homework', created_by_id=tutor.id,
        is_active=True, exam_course_id=math_course.id,
    )
    db.session.add(asg)
    db.session.flush()

    at1 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t_num1.task_id, order_index=0, max_score=1)
    at2 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t_author.task_id, order_index=1, max_score=1)
    at3 = AssignmentTask(assignment_id=asg.assignment_id, task_id=t_num10.task_id, order_index=2, max_score=1)
    db.session.add_all([at1, at2, at3])
    db.session.flush()

    sub = Submission(
        assignment_id=asg.assignment_id, student_id=st.student_id,
        status='GRADED', percentage=66.7, total_score=2, max_score=3, graded_at=now,
    )
    db.session.add(sub)
    db.session.flush()

    db.session.add_all([
        Answer(submission_id=sub.submission_id, assignment_task_id=at1.assignment_task_id, value='5', is_correct=True, score=1, reviewed_at=now),
        Answer(submission_id=sub.submission_id, assignment_task_id=at2.assignment_task_id, value='pi/4', is_correct=True, score=1, reviewed_at=now),
        Answer(submission_id=sub.submission_id, assignment_task_id=at3.assignment_task_id, value='1', is_correct=False, score=0, reviewed_at=now),
    ])
    db.session.commit()

    # 2. AnalyticsEngine writes real Tasks.task_number (0 and 10), never order_index+1
    AnalyticsEngine.process_submission(user_id=st_user.id, task_id=t_author.task_id, is_correct=True, mode='homework_manual', submission_id=sub.submission_id)
    AnalyticsEngine.process_submission(user_id=st_user.id, task_id=t_num10.task_id, is_correct=False, mode='homework_manual', submission_id=sub.submission_id)
    db.session.commit()
    ev_auth = AnalyticsEvent.query.filter_by(task_id=t_author.task_id).first()
    ev_10 = AnalyticsEvent.query.filter_by(task_id=t_num10.task_id).first()
    assert ev_auth.task_type == 0
    assert ev_10.task_type == 10

    # 3. Matrix displays task_number=0 as "Авторское" at the END of its course (never "№0")
    _login(client, tutor)
    r = client.get(f'/api/teacher/analytics/360?mode=custom&student_ids={st.student_id}&period=30d')
    assert r.status_code == 200
    mx = [row for row in r.get_json()['data']['task_matrix'] if row['course_key'] == f'ec:{math_course.id}']
    assert [row['task_number'] for row in mx] == [1, 10, 0]
    assert mx[-1]['is_author'] is True
    assert mx[-1]['label'] == 'Авторское'
    assert '№0' not in mx[-1]['label']

    # 4. matrix-detail?task_number=0 works cleanly
    rd0 = client.get(
        f'/api/teacher/analytics/matrix-detail?mode=custom&student_ids={st.student_id}'
        f'&period=30d&course_key=ec:{math_course.id}&task_number=0'
    )
    assert rd0.status_code == 200
    d0 = rd0.get_json()['data']
    assert d0['is_author'] is True
    assert d0['label'] == 'Авторское'
    assert len(d0['independent']) == 1
    assert d0['independent'][0]['is_manual'] is True
    assert d0['independent'][0]['can_edit_number'] is True

    # 5. PATCH /api/teacher/analytics/manual-task/<id>/number RBAC & behavior
    # Scraped FIPI task -> 403
    assert client.patch(f'/api/teacher/analytics/manual-task/{t_num1.task_id}/number', json={'task_number': 5}).status_code == 403
    # Foreign tutor -> 403
    _login(client, other_tutor)
    assert client.patch(f'/api/teacher/analytics/manual-task/{t_num10.task_id}/number', json={'task_number': 0}).status_code == 403
    # Owner tutor changes manual task 10 -> 0 ("Авторское")
    _login(client, tutor)
    rp = client.patch(f'/api/teacher/analytics/manual-task/{t_num10.task_id}/number', json={'task_number': 0})
    assert rp.status_code == 200
    assert rp.get_json()['label'] == 'Авторское'
    assert db.session.get(Tasks, t_num10.task_id).task_number == 0
