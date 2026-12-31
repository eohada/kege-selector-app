"""Tests for Requests Inbox & Assignment No-Deadline Fix v3.44.3 (prod feature flags parity)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.models import (
    Assignment,
    CallRequest,
    FamilyTie,
    Lesson,
    LessonRescheduleRequest,
    Student,
    Submission,
    TelegramDelivery,
    User,
    UserNotification,
    UserProfile,
    db,
)
from tests.helpers.prod_parity import apply_prod_feature_flags_app, apply_prod_feature_flags_env


def _login(client, username: str, password: str = 'Pass1234!'):
    return client.post('/login', data={'username': username, 'password': password}, follow_redirects=False)


@pytest.fixture
def inbox_app(tmp_path, monkeypatch):
    flags = apply_prod_feature_flags_env(monkeypatch)
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/v3443.db')
    monkeypatch.setenv('FLASK_ENV', 'testing')
    monkeypatch.setenv('WTF_CSRF_ENABLED', '0')
    monkeypatch.setenv('APP_BASE_URL', 'https://sandbox.boostudy.ru')
    app = create_app()
    apply_prod_feature_flags_app(app, flags)
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False

    with app.app_context():
        db.create_all()

        teacher1 = User(
            username='t1_3443',
            email='t1_3443@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='tutor',
            is_active=True,
        )
        teacher2 = User(
            username='t2_3443',
            email='t2_3443@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='tutor',
            is_active=True,
        )
        parent1 = User(
            username='parent_elena',
            email='elena@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='parent',
            is_active=True,
        )
        student1_user = User(
            username='alex_3443',
            email='alex_3443@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
        )
        student2_user = User(
            username='other_3443',
            email='other_3443@test.local',
            password_hash=generate_password_hash('Pass1234!'),
            role='student',
            is_active=True,
        )
        db.session.add_all([teacher1, teacher2, parent1, student1_user, student2_user])
        db.session.flush()

        db.session.add_all([
            UserProfile(
                user_id=teacher1.id,
                first_name='Мария',
                last_name='Петрова',
                telegram_chat_id=100001,
                telegram_notifications_enabled=True,
                tg_notify_new_message=True,
            ),
            UserProfile(
                user_id=teacher2.id,
                first_name='Игорь',
                last_name='Соколов',
                telegram_chat_id=100002,
                telegram_notifications_enabled=True,
                tg_notify_new_message=True,
            ),
            UserProfile(
                user_id=parent1.id,
                first_name='Елена',
                last_name='Смирнова',
                telegram_chat_id=200001,
                telegram_notifications_enabled=True,
                tg_notify_new_message=True,
            ),
            UserProfile(user_id=student1_user.id, first_name='Алексей', last_name='Смирнов'),
            UserProfile(user_id=student2_user.id, first_name='Дарья', last_name='Иванова'),
        ])

        student1 = Student(
            user_id=student1_user.id,
            name='Алексей Смирнов',
            mentor_id=teacher1.id,
            is_active=True,
        )
        student2 = Student(
            user_id=student2_user.id,
            name='Дарья Иванова',
            mentor_id=teacher2.id,
            is_active=True,
        )
        db.session.add_all([student1, student2])
        db.session.flush()

        tie = FamilyTie(
            parent_id=parent1.id,
            student_id=student1_user.id,
            access_level='full',
            is_confirmed=True,
        )
        lesson1 = Lesson(
            student_id=student1.student_id,
            teacher_id=teacher1.id,
            topic='Разбор задания 24',
            lesson_date=datetime.utcnow() + timedelta(days=2),
            duration=60,
            status='planned',
        )
        db.session.add_all([tie, lesson1])
        db.session.commit()

        ids = {
            'teacher1_id': teacher1.id,
            'teacher2_id': teacher2.id,
            'parent1_id': parent1.id,
            'student1_user_id': student1_user.id,
            'student1_id': student1.student_id,
            'student2_id': student2.student_id,
            'lesson1_id': lesson1.lesson_id,
        }

    yield app, ids


def test_parent_contact_request_telegram_and_inbox_flow(inbox_app):
    app, ids = inbox_app
    client = app.test_client()

    # 1. Parent creates contact request
    assert _login(client, 'parent_elena').status_code in (302, 303)
    res = client.post(
        '/parents/api/contact-request',
        json={
            'student_id': ids['student1_user_id'],
            'topic': 'Успеваемость',
            'preferred_at': '2027-01-15T18:30',
            'message': 'Хотели бы обсудить подготовку к пробнику.',
        },
    )
    assert res.status_code == 201, res.get_data(as_text=True)
    req_id = res.get_json()['id']

    with app.app_context():
        cr = db.session.get(CallRequest, req_id)
        assert cr is not None
        assert cr.created_by_user_id == ids['parent1_id']
        assert cr.status == 'new'

        notif = UserNotification.query.filter_by(user_id=ids['teacher1_id'], kind='parent_contact_request').order_by(UserNotification.notification_id.desc()).first()
        assert notif is not None
        assert f'/requests?highlight=call_{req_id}' in (notif.link_url or '')
        assert '/dashboard' not in (notif.link_url or '')

        delivery = TelegramDelivery.query.filter_by(user_id=ids['teacher1_id'], kind='parent_contact_request').order_by(TelegramDelivery.delivery_id.desc()).first()
        assert delivery is not None
        d_text = delivery.payload.get('text', '')
        d_markup = delivery.payload.get('reply_markup')
        assert 'Елена Смирнова' in d_text
        assert 'Родитель:' in d_text
        assert 'Алексей Смирнов' in d_text
        assert 'Успеваемость' in d_text
        assert 'Хотели бы обсудить подготовку к пробнику.' in d_text
        assert '15 января' in d_text
        assert d_markup is not None
        markup_str = json.dumps(d_markup, ensure_ascii=False)
        assert f'/requests?highlight=call_{req_id}' in markup_str
        assert '/student/' not in markup_str

    # 2. Parent cannot access teacher inbox
    assert client.get('/requests').status_code == 403
    assert client.get('/workspace/requests').status_code == 403
    assert client.get('/api/teacher/call-requests').status_code == 403

    # 3. Student cannot access teacher inbox
    client.get('/logout')
    assert _login(client, 'alex_3443').status_code in (302, 303)
    assert client.get('/requests').status_code == 403
    assert client.get('/api/teacher/call-requests').status_code == 403

    # 4. Foreign teacher cannot view or modify this request (IDOR -> 403)
    client.get('/logout')
    assert _login(client, 't2_3443').status_code in (302, 303)
    assert client.get(f"/requests?student_id={ids['student1_id']}").status_code == 403
    assert client.post(
        f'/api/teacher/call-requests/{req_id}/update',
        json={'status': 'resolved', 'teacher_response': 'hack'},
    ).status_code == 403
    page_t2 = client.get('/requests')
    assert page_t2.status_code == 200
    assert 'Хотели бы обсудить подготовку к пробнику.' not in page_t2.get_data(as_text=True)

    # 5. Owner teacher sees request and resolves it with a response
    client.get('/logout')
    assert _login(client, 't1_3443').status_code in (302, 303)
    page_t1 = client.get(f'/requests?highlight=call_{req_id}')
    assert page_t1.status_code == 200
    html_t1 = page_t1.get_data(as_text=True)
    assert 'Елена Смирнова' in html_t1
    assert 'Алексей Смирнов' in html_t1
    assert 'Хотели бы обсудить подготовку к пробнику.' in html_t1
    assert f'href="/student/{ids["student1_id"]}/dashboard"' in html_t1

    upd = client.post(
        f'/api/teacher/call-requests/{req_id}/update',
        json={'status': 'resolved', 'teacher_response': 'Созвонимся в пятницу в 19:00.'},
    )
    assert upd.status_code == 200, upd.get_data(as_text=True)
    upd_json = upd.get_json()
    assert upd_json['success'] is True
    assert upd_json['request']['status'] == 'resolved'
    assert upd_json['request']['teacher_response'] == 'Созвонимся в пятницу в 19:00.'

    with app.app_context():
        cr = db.session.get(CallRequest, req_id)
        assert cr.status == 'resolved'
        assert cr.teacher_response == 'Созвонимся в пятницу в 19:00.'
        assert cr.resolved_by_user_id == ids['teacher1_id']
        assert cr.resolved_at is not None

        p_notif = UserNotification.query.filter_by(user_id=ids['parent1_id'], kind='parent_contact_request_resolved').order_by(UserNotification.notification_id.desc()).first()
        assert p_notif is not None
        assert 'Созвонимся в пятницу в 19:00.' in (p_notif.body or '')

        p_delivery = TelegramDelivery.query.filter_by(user_id=ids['parent1_id'], kind='parent_contact_request_resolved').order_by(TelegramDelivery.delivery_id.desc()).first()
        assert p_delivery is not None
        p_text = p_delivery.payload.get('text', '')
        assert 'Созвонимся в пятницу в 19:00.' in p_text
        assert 'Решено' in p_text

    # 6. Parent dashboard displays the resolved request and teacher's reply
    client.get('/logout')
    assert _login(client, 'parent_elena').status_code in (302, 303)
    pd = client.get('/parents/dashboard')
    assert pd.status_code == 200
    pd_html = pd.get_data(as_text=True)
    assert 'Мои обращения' in pd_html
    assert 'Созвонимся в пятницу в 19:00.' in pd_html
    assert 'Решено' in pd_html


def test_reschedule_request_deep_link_and_teacher_inbox(inbox_app):
    app, ids = inbox_app
    client = app.test_client()

    assert _login(client, 'parent_elena').status_code in (302, 303)
    res = client.post(
        '/parents/api/reschedule-requests',
        json={
            'lesson_id': ids['lesson1_id'],
            'requested_date': '2027-01-20T16:00:00Z',
            'comment': 'Не успеваем с кружка.',
        },
    )
    assert res.status_code == 201, res.get_data(as_text=True)
    resc_id = res.get_json()['request']['id']

    with app.app_context():
        delivery = TelegramDelivery.query.filter_by(user_id=ids['teacher1_id'], kind='lesson_reschedule_requested').first()
        assert delivery is not None
        d_text = delivery.payload.get('text', '')
        assert 'Елена Смирнова' in d_text
        assert 'Алексей Смирнов' in d_text
        assert f'/requests?tab=reschedule&highlight=reschedule_{resc_id}' in json.dumps(delivery.payload.get('reply_markup'), ensure_ascii=False)

    client.get('/logout')
    assert _login(client, 't1_3443').status_code in (302, 303)
    page = client.get(f'/requests?tab=reschedule&highlight=reschedule_{resc_id}')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'Разбор задания 24' in html
    assert 'Не успеваем с кружка.' in html

    resolve_res = client.post(
        f'/parents/api/teacher/reschedule-requests/{resc_id}/resolve',
        json={'decision': 'approved', 'teacher_response': 'Ок, перенёс на среду.'},
    )
    assert resolve_res.status_code == 200
    with app.app_context():
        rr = db.session.get(LessonRescheduleRequest, resc_id)
        assert rr.status == 'approved'
        p_del = TelegramDelivery.query.filter_by(user_id=ids['parent1_id'], kind='lesson_reschedule_resolved').first()
        assert p_del is not None
        assert 'Ок, перенёс на среду.' in p_del.payload.get('text', '')


def test_assignment_no_deadline_reset_and_restore(inbox_app):
    app, ids = inbox_app
    with app.app_context():
        past_dl = datetime.now(timezone.utc) - timedelta(days=5)
        assignment = Assignment(
            title='ДЗ с прошлым дедлайном',
            assignment_type='homework',
            deadline=past_dl,
            hard_deadline=True,
            created_by_id=ids['teacher1_id'],
            is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()
        sub = Submission(
            assignment_id=assignment.assignment_id,
            student_id=ids['student1_id'],
            status='ASSIGNED',
        )
        db.session.add(sub)
        db.session.commit()
        aid = assignment.assignment_id
        sub_id = sub.submission_id

    from app.assignments.routes import _submission_deadline_passed, _submission_hard_deadline_blocks

    with app.app_context():
        a = db.session.get(Assignment, aid)
        s = db.session.get(Submission, sub_id)
        assert _submission_deadline_passed(a) is True
        assert _submission_hard_deadline_blocks(s, a) is True

    client = app.test_client()
    assert _login(client, 't1_3443').status_code in (302, 303)

    # Clear deadline via no_deadline=1 even when hard_deadline=True is passed
    r_clear = client.post(
        f'/assignments/{aid}/update',
        json={
            'title': 'ДЗ без дедлайна',
            'no_deadline': True,
            'clear_deadline': True,
            'deadline': '',
            'hard_deadline': True,
        },
    )
    assert r_clear.status_code == 200, r_clear.get_data(as_text=True)
    assert r_clear.get_json()['success'] is True

    with app.app_context():
        a = db.session.get(Assignment, aid)
        s = db.session.get(Submission, sub_id)
        assert a.deadline is None
        assert a.hard_deadline is False
        assert _submission_deadline_passed(a) is False
        assert _submission_hard_deadline_blocks(s, a) is False

    # Re-open edit page: no_deadline is true and deadline is empty
    edit_page = client.get(f'/assignments/{aid}/edit')
    assert edit_page.status_code == 200
    edit_html = edit_page.get_data(as_text=True)
    assert '"no_deadline": true' in edit_html or '"no_deadline":true' in edit_html
    assert '"hard_deadline": false' in edit_html or '"hard_deadline":false' in edit_html

    # Reverse case: set a new future deadline
    future_iso = (datetime.now(timezone.utc) + timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:00Z')
    r_restore = client.post(
        f'/assignments/{aid}/update',
        json={
            'title': 'ДЗ с новым дедлайном',
            'no_deadline': False,
            'clear_deadline': False,
            'deadline': future_iso,
            'hard_deadline': True,
        },
    )
    assert r_restore.status_code == 200, r_restore.get_data(as_text=True)
    with app.app_context():
        a = db.session.get(Assignment, aid)
        assert a.deadline is not None
        assert a.hard_deadline is True
        assert _submission_deadline_passed(a) is False

    # Clearing solely with empty deadline string (no explicit no_deadline flag) also clears deadline
    r_empty = client.post(
        f'/assignments/{aid}/update',
        json={
            'title': 'ДЗ очищенное строкой',
            'deadline': '',
            'hard_deadline': True,
        },
    )
    assert r_empty.status_code == 200
    with app.app_context():
        a = db.session.get(Assignment, aid)
        assert a.deadline is None
        assert a.hard_deadline is False
