import json
import os
from datetime import datetime, timezone

import pytest


def _login_as(client, user_id):
    with client.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True


def _create_user(app, role, username, name, email, tz='Europe/Moscow', tz_mode='auto'):
    from app.models import db, User, Student

    u = User(
        username=username,
        email=email,
        full_name=name,
        role=role,
        is_active=True,
        timezone_iana=tz,
        timezone_mode=tz_mode,
    )
    u.set_password('TestPass123!')
    db.session.add(u)
    db.session.flush()
    st = None
    if role == 'student':
        st = Student(user_id=u.id, name=name, email=email, is_active=True, school_class=10)
        db.session.add(st)
        db.session.flush()
    db.session.commit()
    return u.id, (st.student_id if st else None)


def test_profile_page_and_edit_across_roles(app):
    from app.models import User, db

    with app.app_context():
        creator_id, _ = _create_user(app, 'creator', 'qa_creator_p6', 'Создатель П6', 'creator_p6@example.test')
        tutor_id, _ = _create_user(app, 'tutor', 'qa_tutor_p6', 'Препод П6', 'tutor_p6@example.test')
        student_id, _ = _create_user(app, 'student', 'qa_student_p6', 'Ученик П6', 'student_p6@example.test')

    for uid, role, expect_student_fields in [
        (creator_id, 'creator', False),
        (tutor_id, 'tutor', False),
        (student_id, 'student', True),
    ]:
        client = app.test_client()
        _login_as(client, uid)

        resp = client.get('/workspace/profile')
        assert resp.status_code == 200, f'{role} profile returned {resp.status_code}'
        html = resp.get_data(as_text=True)

        assert 'boostudy-interaction-canon.css' not in html
        assert 'function setModalScrollLock(' not in html
        if role == 'tutor':
            assert 'id="teacher-profile-form"' in html
            assert 'id="teacher-subjects-picker"' in html
        else:
            assert '_bsProfileScrollLock(' in html
            assert 'id="timezone-search"' in html
            assert 'openProfileEditModal()' in html

        if expect_student_fields:
            assert 'id="edit-goal-text"' in html
            assert 'id="edit-target-score"' in html
        else:
            assert 'id="edit-goal-text"' not in html
            assert 'id="edit-target-score"' not in html

        edit_resp = client.post(
            '/api/profile/edit',
            data={
                'target_user_id': str(uid),
                'full_name': f'Обновлён {role}',
                'timezone_mode': 'manual',
                'timezone_iana': 'Asia/Novosibirsk',
                'telegram_link': f'tg_{role}',
                'about_me': f'Bio {role}',
            },
        )
        assert edit_resp.status_code == 200, f'{role} edit returned {edit_resp.status_code}: {edit_resp.get_data(as_text=True)}'
        payload = edit_resp.get_json()
        assert payload and payload.get('success') is True

        with app.app_context():
            u = db.session.get(User, uid)
            assert u.full_name == f'Обновлён {role}'
            assert u.timezone_mode == 'manual'
            assert u.timezone_iana == 'Asia/Novosibirsk'

        # Reload profile page and verify new timezone persisted into rendered state
        resp2 = client.get('/workspace/profile')
        assert resp2.status_code == 200
        html2 = resp2.get_data(as_text=True)
        assert 'Asia/Novosibirsk' in html2

        # Switch back to auto timezone mode
        auto_resp = client.post(
            '/api/profile/edit',
            data={
                'target_user_id': str(uid),
                'full_name': f'Авто {role}',
                'timezone_mode': 'auto',
                'timezone_iana': 'Europe/Moscow',
            },
        )
        assert auto_resp.status_code == 200
        with app.app_context():
            u = db.session.get(User, uid)
            assert u.timezone_mode == 'auto'
            assert u.timezone_iana == 'Europe/Moscow'


def test_platform_visual_pages_render_without_global_button_canon(app):
    with app.app_context():
        creator_id, _ = _create_user(app, 'creator', 'qa_vis_creator', 'Визуал К', 'vis_c@example.test')
        tutor_id, _ = _create_user(app, 'tutor', 'qa_vis_tutor', 'Визуал Т', 'vis_t@example.test')
        student_id, _ = _create_user(app, 'student', 'qa_vis_student', 'Визуал С', 'vis_s@example.test')

    for uid, routes in [
        (creator_id, ['/dashboard', '/teacher/students', '/task-generator/bank', '/assignments/create']),
        (tutor_id, ['/dashboard', '/teacher/students', '/task-generator/bank']),
        (student_id, ['/dashboard']),
    ]:
        client = app.test_client()
        _login_as(client, uid)
        for path in routes:
            r = client.get(path, follow_redirects=True)
            assert r.status_code == 200, f'{path} for user {uid} failed with {r.status_code}'
            body = r.get_data(as_text=True)
            assert 'boostudy-interaction-canon.css' not in body
            assert 'data-timezone-badge' in body
