"""Regression suite for v3.48.0: BooStudy Login Showcase (/login)."""
from __future__ import annotations

import json
import os
import re

import pytest
from werkzeug.security import generate_password_hash


_RAW_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)


def _apply_prod_flags(monkeypatch) -> None:
    flags_path = os.path.join(os.path.dirname(__file__), '..', 'config', 'prod_feature_flags.json')
    if os.path.isfile(flags_path):
        with open(flags_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
        flags = payload.get('flags', payload) if isinstance(payload, dict) else {}
        for k, v in flags.items():
            if k not in ('DATABASE_URL', 'BOOSTUDY_SKIP_DATABASE_BOOTSTRAP'):
                monkeypatch.setenv(k, str(v))


@pytest.fixture
def client_and_app(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('BOOSTUDY_BACKGROUND_WORKERS_ENABLED', '0')
    monkeypatch.setenv('WTF_CSRF_ENABLED', 'False')
    _apply_prod_flags(monkeypatch)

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


@pytest.fixture
def csrf_client_and_app(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('BOOSTUDY_BACKGROUND_WORKERS_ENABLED', '0')
    _apply_prod_flags(monkeypatch)

    from app import create_app
    from app.models import db

    app = create_app()
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = True

    with app.app_context():
        db.create_all()
        yield app.test_client(), app
        db.session.remove()
        db.drop_all()


def _create_user(db, User, UserRole, username: str, role: str):
    u = User(
        username=username,
        email=f'{username}@test.local',
        password_hash=generate_password_hash('Pass1234!'),
        role=role,
        is_active=True,
    )
    db.session.add(u)
    db.session.flush()
    db.session.add(UserRole(user_id=u.id, role=role))
    db.session.commit()
    return u


def test_login_showcase_markup_and_contracts(csrf_client_and_app):
    client, _app = csrf_client_and_app
    resp = client.get('/login')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Required form contracts
    assert 'method="POST"' in html
    assert 'name="username"' in html
    assert 'id="username"' in html
    assert 'name="password"' in html
    assert 'id="password"' in html
    assert 'name="csrf_token"' in html
    assert 'name="remember"' in html
    assert 'autocomplete="username"' in html
    assert 'autocomplete="current-password"' in html

    # Showcase 3 role tabs + panels
    assert 'Ученику' in html
    assert 'Родителю' in html
    assert 'Преподавателю' in html
    assert 'data-role-tab="student"' in html
    assert 'data-role-tab="parent"' in html
    assert 'data-role-tab="tutor"' in html
    assert 'data-ls-panel="student"' in html
    assert 'data-ls-panel="parent"' in html
    assert 'data-ls-panel="tutor"' in html

    # SVG mascot + live status with version
    assert 'id="lsMascotSvg"' in html
    assert 'data-platform-status="ok"' in html
    assert 'Все системы работают' in html
    assert 'login-showcase.css' in html
    assert 'login-showcase.js' in html

    # Legal links preserved
    assert '/legal/offer' in html
    assert '/legal/privacy' in html
    assert '/legal/consent' in html
    assert '/legal' in html
    assert 'Юридические документы' in html

    # Light-theme only & zero raw emojis
    assert 'color-scheme' in html
    assert 'data-theme="dark"' not in html
    assert 'bg-slate-900' not in html
    assert _RAW_EMOJI_RE.search(html) is None


@pytest.mark.parametrize(
    'username,role,expected_loc',
    [
        ('login_student_1', 'student', ('/dashboard', '/workspace/profile', '/trainer')),
        ('login_tutor_1', 'tutor', ('/dashboard',)),
        ('login_parent_1', 'parent', ('/parents/dashboard',)),
        ('login_admin_1', 'admin', ('/dashboard',)),
    ],
)
def test_login_post_redirects_all_roles(client_and_app, username, role, expected_loc):
    client, _app = client_and_app
    from app.models import User, UserRole, db

    _create_user(db, User, UserRole, username, role)

    resp = client.post(
        '/login',
        data={
            'username': username,
            'password': 'Pass1234!',
            'remember_present': '1',
            'remember': '1',
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)
    loc = resp.headers.get('Location', '')
    assert any(loc.endswith(target) or target in loc for target in expected_loc), f'Unexpected redirect for {role}: {loc}'


def test_login_invalid_password_shows_error_without_500(client_and_app):
    client, _app = client_and_app
    from app.models import User, UserRole, db

    _create_user(db, User, UserRole, 'login_badpw_user', 'student')

    resp = client.post(
        '/login',
        data={'username': 'login_badpw_user', 'password': 'WrongPassword!'},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Неверный логин или пароль.' in html
    assert 'id="lsMascotSvg"' in html
