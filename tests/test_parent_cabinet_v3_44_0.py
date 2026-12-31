"""Comprehensive tests for Parent Cabinet v3.44.0 (with config/prod_feature_flags.json parity)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.billing.balance_ledger import record_balance_transaction
from app.family_comments import FamilyLearningComment
from app.models import (
    Assignment,
    BalanceTransaction,
    FamilyTie,
    GradebookEntry,
    Lesson,
    LessonOutcome,
    LessonRescheduleRequest,
    Student,
    Submission,
    User,
    UserNotificationPreference,
    UserProfile,
    db,
)
from tests.helpers.prod_parity import apply_prod_feature_flags_app, apply_prod_feature_flags_env


@pytest.fixture
def parent_app(tmp_path, monkeypatch):
    flags = apply_prod_feature_flags_env(monkeypatch)
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/parent_v344.db')
    monkeypatch.setenv('FLASK_ENV', 'testing')
    monkeypatch.setenv('WTF_CSRF_ENABLED', '0')
    app = create_app()
    apply_prod_feature_flags_app(app, flags)
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False

    with app.app_context():
        db.create_all()

        # Users: teacher, parent1, parent2, student1 (full), student2 (financial_only), student3 (schedule_only), stranger_student
        teacher = User(
            username='t_p344',
            email='t_p344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='tutor',
            is_active=True,
        )
        parent1 = User(
            username='p1_344',
            email='p1_344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='parent',
            is_active=True,
        )
        parent2 = User(
            username='p2_344',
            email='p2_344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='parent',
            is_active=True,
        )
        st1_u = User(
            username='s1_344',
            email='s1_344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
            parent_link_code='BS-111A',
        )
        st2_u = User(
            username='s2_344',
            email='s2_344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
            parent_link_code='BS-222B',
        )
        st3_u = User(
            username='s3_344',
            email='s3_344@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
            parent_link_code='BS-333C',
        )
        stranger_u = User(
            username='s4_stranger',
            email='s4_stranger@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
            parent_link_code='BS-999Z',
        )
        db.session.add_all([teacher, parent1, parent2, st1_u, st2_u, st3_u, stranger_u])
        db.session.flush()

        db.session.add_all([
            UserProfile(user_id=parent1.id, first_name='Елена', last_name='Смирнова'),
            UserProfile(user_id=parent2.id, first_name='Игорь', last_name='Соколов'),
            UserProfile(user_id=teacher.id, first_name='Анна', last_name='Морозова'),
        ])

        st1 = Student(user_id=st1_u.id, name='Алексей Смирнов', lessons_balance=5, mentor_id=teacher.id, target_score=85)
        st2 = Student(user_id=st2_u.id, name='Мария Смирнова', lessons_balance=2, mentor_id=teacher.id, target_score=90)
        st3 = Student(user_id=st3_u.id, name='Иван Смирнов', lessons_balance=4, mentor_id=teacher.id)
        stranger_st = Student(user_id=stranger_u.id, name='Чужой Ученик', lessons_balance=9, mentor_id=teacher.id)
        db.session.add_all([st1, st2, st3, stranger_st])
        db.session.flush()

        # Ties for parent1: st1 (full), st2 (financial_only), st3 (schedule_only)
        db.session.add_all([
            FamilyTie(parent_id=parent1.id, student_id=st1_u.id, is_confirmed=True, access_level='full'),
            FamilyTie(parent_id=parent1.id, student_id=st2_u.id, is_confirmed=True, access_level='financial_only'),
            FamilyTie(parent_id=parent1.id, student_id=st3_u.id, is_confirmed=True, access_level='schedule_only'),
        ])

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        upcoming_lesson = Lesson(
            student_id=st1.student_id,
            teacher_id=teacher.id,
            topic='Графы и рекурсия',
            lesson_date=now + timedelta(days=2),
            duration=60,
            status='planned',
            notes='PRIVATE_TEACHER_SECRET_NOTE_UPCOMING',
        )
        past_lesson = Lesson(
            student_id=st1.student_id,
            teacher_id=teacher.id,
            topic='Теория игр',
            lesson_date=now - timedelta(days=2),
            duration=75,
            status='completed',
            notes='PRIVATE_TEACHER_SECRET_NOTE_PAST',
        )
        db.session.add_all([upcoming_lesson, past_lesson])
        db.session.flush()

        db.session.add(LessonOutcome(
            lesson_id=past_lesson.lesson_id,
            covered='Задачи 19-21',
            mastery='Хорошо',
            next_action='Закрепить на ДЗ',
            homework_assigned=True,
            teacher_note='PRIVATE_OUTCOME_TEACHER_ONLY_NOTE',
            created_by_user_id=teacher.id,
        ))

        assign = Assignment(
            title='ДЗ по графам',
            assignment_type='homework',
            created_by_id=teacher.id,
            deadline=now + timedelta(days=3),
            is_active=True,
        )
        db.session.add(assign)
        db.session.flush()
        sub = Submission(
            assignment_id=assign.assignment_id,
            student_id=st1.student_id,
            status='GRADED',
            total_score=8,
            max_score=10,
            percentage=80.0,
        )
        db.session.add(sub)
        db.session.add(GradebookEntry(
            student_id=st1.student_id,
            kind='homework',
            title='ДЗ по графам',
            score=8,
            max_score=10,
            created_by_user_id=teacher.id,
        ))
        db.session.add(FamilyLearningComment(
            student_id=st1.student_id,
            author_id=teacher.id,
            lesson_id=past_lesson.lesson_id,
            request_key='req_key_parent_344_0001',
            body='Алексей отлично разобрался с задачами 19-21!',
        ))
        record_balance_transaction(
            st1.student_id,
            delta=-1,
            balance_after=5,
            reason='Урок: Теория игр',
            kind='lesson_deduction',
            lesson_id=past_lesson.lesson_id,
            actor_user_id=teacher.id,
        )
        db.session.commit()

        app.test_ids = {
            'teacher_id': teacher.id,
            'parent1_id': parent1.id,
            'parent2_id': parent2.id,
            'st1_user_id': st1_u.id,
            'st1_id': st1.student_id,
            'st2_user_id': st2_u.id,
            'st2_id': st2.student_id,
            'st3_user_id': st3_u.id,
            'st3_id': st3.student_id,
            'stranger_user_id': stranger_u.id,
            'stranger_id': stranger_st.student_id,
            'upcoming_lesson_id': upcoming_lesson.lesson_id,
            'past_lesson_id': past_lesson.lesson_id,
        }

    yield app


def _login(client, username: str, password: str = 'Pass1234!'):
    return client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)


def test_post_login_redirect_and_legacy_parent_dashboard_redirect(parent_app):
    client = parent_app.test_client()
    resp = _login(client, 'p1_344')
    assert resp.status_code in (301, 302)
    assert '/parents/dashboard' in resp.headers['Location']

    legacy = client.get('/parents/parent/dashboard', follow_redirects=False)
    assert legacy.status_code == 302
    assert '/parents/dashboard' in legacy.headers['Location']


def test_link_child_security_code_only_and_role_guard(parent_app):
    # Non-parent (student) must get 403
    st_client = parent_app.test_client()
    _login(st_client, 's1_344')
    r_forbid = st_client.post('/api/parent/link_child', json={'parent_link_code': 'BS-999Z'})
    assert r_forbid.status_code == 403

    # Parent cannot link by email or username
    p_client = parent_app.test_client()
    _login(p_client, 'p2_344')
    r_email = p_client.post('/api/parent/link_child', json={'student_code_or_email': 's4_stranger@test.local'})
    assert r_email.status_code == 400
    r_uname = p_client.post('/api/parent/link_child', json={'student_code_or_email': 's4_stranger'})
    assert r_uname.status_code == 400

    # Parent CAN link by exact valid parent_link_code
    r_ok = p_client.post('/api/parent/link_child', json={'parent_link_code': 'BS-999Z'})
    assert r_ok.status_code == 200
    assert r_ok.get_json()['success'] is True


def test_parent_dashboard_privacy_and_unified_shell(parent_app):
    client = parent_app.test_client()
    _login(client, 'p1_344')
    resp = client.get(f"/parents/dashboard?student_id={parent_app.test_ids['st1_user_id']}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Unified shell with parent role, NOT teacher
    assert 'bs-parent-shell' in html
    assert 'Кабинет родителя' in html
    assert 'Родитель' in html
    assert 'Алексей отлично разобрался с задачами 19-21!' in html
    # Private teacher notes MUST NEVER leak
    assert 'PRIVATE_TEACHER_SECRET_NOTE_UPCOMING' not in html
    assert 'PRIVATE_TEACHER_SECRET_NOTE_PAST' not in html
    assert 'PRIVATE_OUTCOME_TEACHER_ONLY_NOTE' not in html


def test_parent_routes_schedule_submissions_plan_diagnostics_comments_profile(parent_app):
    client = parent_app.test_client()
    _login(client, 'p1_344')
    ids = parent_app.test_ids

    # /schedule -> clean parent-native schedule (NO student_timespace_v4 clutter!)
    r_sched = client.get(f"/schedule?student_id={ids['st1_user_id']}")
    assert r_sched.status_code == 200
    sched_html = r_sched.get_data(as_text=True)
    assert 'Расписание и уроки' in sched_html
    assert 'Мои календари' not in sched_html
    assert '+ Создать' not in sched_html
    assert 'Корзина' not in sched_html
    assert 'Рабочая среда преподавателя' not in sched_html

    # /api/student/schedule supports parent
    r_api_sched = client.get(f"/api/student/schedule?student_id={ids['st1_user_id']}")
    assert r_api_sched.status_code == 200
    assert len(r_api_sched.get_json()['lessons']) >= 2

    # /submissions and /parents/assignments -> clean parent-native master-detail (NO student CTAs!)
    for hw_url in (f"/submissions?student_id={ids['st1_user_id']}", f"/parents/assignments?student_id={ids['st1_user_id']}"):
        r_sub = client.get(hw_url)
        assert r_sub.status_code == 200
        sub_html = r_sub.get_data(as_text=True)
        assert 'ДЗ по графам' in sub_html
        assert 'Твои работы' not in sub_html
        assert 'Начать работу' not in sub_html
        assert 'Начать →' not in sub_html

    # /family/learning-comments?role=parent == 200 (not 404!)
    r_flc = client.get(f"/family/learning-comments?role=parent&student_id={ids['st1_id']}")
    assert r_flc.status_code == 200
    assert 'Алексей отлично разобрался с задачами 19-21!' in r_flc.get_data(as_text=True)

    # Read-only plan, diagnostics, gradebook, analytics
    assert client.get(f"/student/{ids['st1_id']}/plan").status_code == 200
    assert client.get(f"/student/{ids['st1_id']}/diagnostics").status_code == 200
    assert client.get(f"/student/{ids['st1_id']}/gradebook").status_code == 200
    assert client.get(f"/student/{ids['st1_id']}/analytics").status_code == 200

    # /parents/finances and /parents/progress and /parents/faq
    r_fin = client.get(f"/parents/finances?student_id={ids['st1_user_id']}")
    assert r_fin.status_code == 200
    assert 'Урок: Теория игр' in r_fin.get_data(as_text=True)
    assert client.get(f"/parents/progress?student_id={ids['st1_user_id']}").status_code == 200
    assert client.get('/parents/faq').status_code == 200

    # /workspace/profile renders parent profile (NO student Python Level 1, NO hardcoded 14 уроков)
    r_prof = client.get('/workspace/profile')
    assert r_prof.status_code == 200
    prof_html = r_prof.get_data(as_text=True)
    assert 'bs-parent-shell' in prof_html
    assert 'Настройки уведомлений родителя' in prof_html
    assert 'Новичок в Python' not in prof_html
    assert '14 уроков' not in prof_html


def test_access_level_enforcement_and_idor_isolation(parent_app):
    client = parent_app.test_client()
    _login(client, 'p1_344')
    ids = parent_app.test_ids

    # IDOR: stranger student -> 403
    assert client.get(f"/student/{ids['stranger_id']}/plan").status_code == 403
    assert client.get(f"/student/{ids['stranger_id']}/diagnostics").status_code == 403
    assert client.get(f"/student/{ids['stranger_id']}/gradebook").status_code == 403
    assert client.get(f"/student/{ids['stranger_id']}/analytics").status_code == 403

    # financial_only child (st2): finances allowed, learning/schedule blocked (403)
    assert client.get(f"/parents/finances?student_id={ids['st2_user_id']}").status_code == 200
    assert client.get(f"/parents/progress?student_id={ids['st2_user_id']}").status_code == 403
    assert client.get(f"/submissions?student_id={ids['st2_user_id']}").status_code == 403
    assert client.get(f"/schedule?student_id={ids['st2_user_id']}").status_code == 403
    assert client.get(f"/student/{ids['st2_id']}/plan").status_code == 403

    # schedule_only child (st3): schedule allowed, finances/learning blocked (403)
    assert client.get(f"/schedule?student_id={ids['st3_user_id']}").status_code == 200
    assert client.get(f"/parents/schedule?student_id={ids['st3_user_id']}").status_code == 200
    assert client.get(f"/parents/finances?student_id={ids['st3_user_id']}").status_code == 403
    assert client.get(f"/parents/progress?student_id={ids['st3_user_id']}").status_code == 403


def test_balance_transaction_reschedule_lifecycle_child_switch_and_notifications(parent_app):
    p_client = parent_app.test_client()
    t_client = parent_app.test_client()
    _login(p_client, 'p1_344')
    _login(t_client, 't_p344')
    ids = parent_app.test_ids

    # 1. Teacher updates balance -> records BalanceTransaction
    r_bal = t_client.post(f"/student/{ids['st1_id']}/balance", data={'lessons_balance': '8'}, follow_redirects=False)
    assert r_bal.status_code in (200, 302)
    with parent_app.app_context():
        txs = BalanceTransaction.query.filter_by(student_id=ids['st1_id']).order_by(BalanceTransaction.id.desc()).all()
        assert any(t.delta == 3 and t.balance_after == 8 and t.kind == 'topup' for t in txs)

    # 2. Parent creates LessonRescheduleRequest -> teacher approves
    r_create = p_client.post('/parents/api/reschedule-requests', json={
        'lesson_id': ids['upcoming_lesson_id'],
        'comment': 'Ребёнок на олимпиаде, просим перенести на пятницу',
    })
    assert r_create.status_code == 201
    req_id = r_create.get_json()['request']['id']

    r_inbox = t_client.get('/parents/api/teacher/reschedule-requests?status=pending')
    assert r_inbox.status_code == 200
    assert any(r['id'] == req_id for r in r_inbox.get_json()['requests'])

    r_resolve = t_client.post(f'/parents/api/teacher/reschedule-requests/{req_id}/resolve', json={
        'decision': 'approved',
        'teacher_response': 'Перенёс на пятницу 18:00',
    })
    assert r_resolve.status_code == 200
    assert r_resolve.get_json()['request']['status'] == 'approved'

    # 3. Child switching saves to UserProfile.telegram_selected_child_id
    r_sw = p_client.post('/parents/api/select-child', json={'student_id': ids['st2_user_id']})
    assert r_sw.status_code == 200
    with parent_app.app_context():
        prof = UserProfile.query.filter_by(user_id=ids['parent1_id']).first()
        assert prof.telegram_selected_child_id == ids['st2_user_id']

    # 4. Parent notification preferences + quiet hours
    r_np = p_client.post('/parents/api/notification-preferences', json={
        'preferences': {'lesson_reminder': False, 'low_lessons': True},
        'quiet_hours_start': '22:00',
        'quiet_hours_end': '08:00',
    })
    assert r_np.status_code == 200
    payload = r_np.get_json()
    assert payload['quiet_hours_start'] == '22:00'
    assert payload['quiet_hours_end'] == '08:00'
    by_kind = {p['kind']: p['enabled'] for p in payload['preferences']}
    assert by_kind['lesson_reminder'] is False
    assert by_kind['low_lessons'] is True
    with parent_app.app_context():
        row = UserNotificationPreference.query.filter_by(
            user_id=ids['parent1_id'], role='parent', event_kind='lesson_reminder'
        ).first()
        assert row is not None and row.is_enabled is False


def test_v3_44_1_honest_live_balance_attendance_dashboard_and_contact_modal(parent_app):
    from app.models import CallRequest, TariffPlan, UserSubscription
    ids = parent_app.test_ids

    with parent_app.app_context():
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        # 1. Past in_progress lesson (3 days ago) MUST NOT show as "Идёт сейчас"
        stale_live = Lesson(
            student_id=ids['st1_id'],
            teacher_id=ids['teacher_id'],
            topic='Старый зависший урок',
            lesson_date=now - timedelta(days=3),
            duration=60,
            status='in_progress',
        )
        # 2. Missed lesson with student_late=True MUST show "Пропуск", NOT "Опоздание"
        missed_late = Lesson(
            student_id=ids['st1_id'],
            teacher_id=ids['teacher_id'],
            topic='Пропущенный урок',
            lesson_date=now - timedelta(days=5),
            duration=60,
            status='missed',
            student_late=True,
        )
        db.session.add_all([stale_live, missed_late])

        # 3. Student2 has student.lessons_balance=0 but active subscription with 31 remaining
        st2 = db.session.get(Student, ids['st2_id'])
        st2.lessons_balance = 0
        plan = TariffPlan(title='SENIOR+', price_rub=25000, lessons_count=32, is_active=True)
        db.session.add(plan)
        db.session.flush()
        db.session.add(UserSubscription(
            user_id=ids['st2_user_id'],
            plan_id=plan.plan_id,
            status='active',
            lessons_remaining=31,
            started_at=now - timedelta(days=2),
            ends_at=now + timedelta(days=60),
        ))
        db.session.commit()

    client = parent_app.test_client()
    _login(client, 'p1_344')

    # /dashboard highlights Обзор and has NO teacher search placeholder
    r_dash = client.get(f"/dashboard?student_id={ids['st1_user_id']}")
    assert r_dash.status_code == 200
    dash_html = r_dash.get_data(as_text=True)
    assert 'Поиск по BooStudy: ученики, уроки, задания...' not in dash_html
    assert 'class="bs-dashboard-nav-link is-active" href="/parents/dashboard"' in dash_html
    assert 'Идёт сейчас' not in dash_html

    # History view: missed lesson must NOT show Опоздание next to Пропущенный урок
    r_hist = client.get(f"/parents/schedule?student_id={ids['st1_user_id']}&view=history")
    assert r_hist.status_code == 200
    hist_html = r_hist.get_data(as_text=True)
    assert 'Пропущенный урок' in hist_html
    assert 'Опоздания: 0' in hist_html
    assert 'Пропуски: 1' in hist_html

    # Finances for st2: shows 31 (NOT false 0 / low-balance warning!)
    r_fin = client.get(f"/parents/finances?student_id={ids['st2_user_id']}")
    assert r_fin.status_code == 200
    fin_html = r_fin.get_data(as_text=True)
    assert '31' in fin_html
    assert 'SENIOR+' in fin_html
    assert 'Осталось немного занятий' not in fin_html
    assert 'v3.44' not in fin_html

    # Async parent contact request API
    r_contact = client.post('/parents/api/contact-request', json={
        'student_id': ids['st1_user_id'],
        'topic': 'Оплата и пакет занятий',
        'message': 'Хотим продлить пакет на следующий месяц',
    })
    assert r_contact.status_code == 201
    with parent_app.app_context():
        cr = CallRequest.query.filter_by(student_id=ids['st1_id'], source='parent_cabinet').first()
        assert cr is not None and 'Оплата и пакет занятий' in cr.message


def test_v3_44_2_parent_cabinet_redesign_checks(parent_app):
    ids = parent_app.test_ids

    with parent_app.app_context():
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        # Overdue unsubmitted assignment (0/3)
        overdue_asgn = Assignment(
            title='Просроченное ДЗ 0/3',
            assignment_type='homework',
            created_by_id=ids['teacher_id'],
            deadline=now - timedelta(days=2),
            is_active=True,
        )
        db.session.add(overdue_asgn)
        db.session.flush()
        overdue_sub = Submission(
            assignment_id=overdue_asgn.assignment_id,
            student_id=ids['st1_id'],
            status='ASSIGNED',
        )
        db.session.add(overdue_sub)
        # Give parent2 exactly 1 child to verify no duplicate single-child balance card
        db.session.add(FamilyTie(parent_id=ids['parent2_id'], student_id=ids['st1_user_id'], is_confirmed=True, access_level='full'))
        db.session.commit()
        overdue_sub_id = overdue_sub.submission_id

    client = parent_app.test_client()
    _login(client, 'p1_344')

    # 1. Overdue unsubmitted work MUST show "Не сдано" / "Просрочено", NOT "Ожидает проверки"
    r_hw = client.get(f"/parents/assignments?student_id={ids['st1_user_id']}&selected={overdue_sub_id}")
    assert r_hw.status_code == 200
    hw_html = r_hw.get_data(as_text=True)
    assert 'Просроченное ДЗ 0/3' in hw_html
    assert '"result_label": "Не сдано"' in hw_html or 'result_label": "Не сдано"' in hw_html
    assert 'Ожидает проверки' not in hw_html

    # 2. Schedule uses slide-over Drawer and parent-cabinet.css has zero break-all
    r_sched = client.get(f"/parents/schedule?student_id={ids['st1_user_id']}&view=week")
    assert r_sched.status_code == 200
    sched_html = r_sched.get_data(as_text=True)
    assert 'pc-lesson-drawer-backdrop' in sched_html
    assert 'openLessonDrawer' in sched_html
    css_text = Path('static/css/parent-cabinet.css').read_text(encoding='utf-8')
    assert 'break-all' not in css_text
    assert 'max-width: 1680px' in css_text

    # 3. Parent profile uses tactile toggle switches (.pc-switch) and real Telegram button
    r_prof = client.get('/workspace/profile')
    assert r_prof.status_code == 200
    prof_html = r_prof.get_data(as_text=True)
    assert 'pc-switch' in prof_html
    assert 'generateParentTgCode' in prof_html
    assert 'Подключить Telegram' in prof_html

    # 4. Quiet hours stored as integer on UserProfile (PostgreSQL-safe!)
    r_np = client.post('/parents/api/notification-preferences', json={
        'quiet_hours_start': '22:00',
        'quiet_hours_end': '08:00',
    })
    assert r_np.status_code == 200
    with parent_app.app_context():
        p = UserProfile.query.filter_by(user_id=ids['parent1_id']).first()
        assert p.tg_quiet_hours_start == 22
        assert p.tg_quiet_hours_end == 8

    # 5. FAQ uses accordion
    r_faq = client.get('/parents/faq')
    assert r_faq.status_code == 200
    assert 'pc-faq-item' in r_faq.get_data(as_text=True)

    # 6. Single-child parent finances shows "Сводка расхода" instead of duplicate "Баланс семьи"
    c2 = parent_app.test_client()
    _login(c2, 'p2_344')
    r_fin2 = c2.get('/parents/finances')
    assert r_fin2.status_code == 200
    fin2_html = r_fin2.get_data(as_text=True)
    assert 'Сводка расхода' in fin2_html
    assert 'Баланс семьи' not in fin2_html
