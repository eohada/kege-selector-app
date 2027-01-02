"""Regression suite for v3.49.0: BooStudy /register and /invite/<token> showcase overhaul."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta

import pytest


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


def test_register_page_markup_and_contracts(csrf_client_and_app):
    client, _app = csrf_client_and_app
    resp = client.get('/register')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Required fields & legal contracts
    for token in (
        'name="csrf_token"',
        'name="username"',
        'name="full_name"',
        'name="email"',
        'name="password"',
        'name="password_confirm"',
        'name="role"',
        'name="timezone"',
        'name="agree_offer"',
        'name="agree_consent"',
        'name="agree_analytics"',
        'name="website"',
    ):
        assert token in html, f'Missing token on /register: {token}'

    # Mandatory legal links
    assert '/legal/offer' in html
    assert '/legal/privacy' in html
    assert '/legal/consent' in html
    assert '/legal' in html

    # Showcase live preview + strength meter + header switch + sections
    assert 'data-ls-live-preview' in html
    assert 'data-pw-meter' in html
    assert 'ls-auth-switch' in html
    assert 'id="first-steps"' in html
    assert 'id="reg-faq"' in html
    assert 'auth-register.js' in html
    assert 'login-showcase.css' in html
    assert 'v3.49.0' in html
    assert 'cdn.tailwindcss.com' not in html
    assert 'vendor/tailwind.min.js' not in html
    assert 'lsMascotSvg' not in html
    assert _RAW_EMOJI_RE.search(html) is None


def test_register_post_success_and_preserves_fields_on_duplicate(client_and_app):
    client, _app = client_and_app
    from app.models import User, UserProfile, db

    r1 = client.post(
        '/register',
        data={
            'username': 'showcase_student_1',
            'full_name': 'Анна Тестова',
            'email': 'anna_showcase@test.local',
            'password': 'StrongPassword123!',
            'password_confirm': 'StrongPassword123!',
            'role': 'student',
            'timezone': 'Asia/Tomsk',
            'agree_offer': '1',
            'agree_consent': '1',
        },
        follow_redirects=False,
    )
    assert r1.status_code in (200, 302, 303)

    u = User.query.filter_by(username='showcase_student_1').first()
    assert u is not None
    prof = UserProfile.query.filter_by(user_id=u.id).first()
    assert prof is not None
    assert prof.timezone == 'Asia/Tomsk'

    # Log out so duplicate POST hits /register
    client.get('/logout')

    r_dup = client.post(
        '/register',
        data={
            'username': 'showcase_student_1',
            'full_name': 'Анна Дубликат',
            'email': 'dup@test.local',
            'password': 'StrongPassword123!',
            'password_confirm': 'StrongPassword123!',
            'role': 'parent',
            'timezone': 'Asia/Novosibirsk',
            'agree_offer': '1',
            'agree_consent': '1',
        },
        follow_redirects=False,
    )
    assert r_dup.status_code == 200
    html = r_dup.get_data(as_text=True)
    assert 'Пользователь с таким логином уже существует.' in html
    assert 'value="showcase_student_1"' in html
    assert 'value="Анна Дубликат"' in html
    assert 'value="dup@test.local"' in html


def _create_invite(db, role: str, raw_token: str, *, subject: str | None = None, expired: bool = False, revoked: bool = False):
    from core.db_models import InviteLink

    token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
    now = datetime.utcnow()
    inv = InviteLink(
        token_hash=token_hash,
        email=f'{role}@invite.local',
        role=role,
        subject=subject,
        expires_at=(now - timedelta(days=1)) if expired else (now + timedelta(days=7)),
        revoked_at=now if revoked else None,
    )
    db.session.add(inv)
    db.session.commit()
    return inv


@pytest.mark.parametrize('role,expected_ru', [('tutor', 'Преподаватель'), ('student', 'Ученик')])
def test_invite_valid_renders_personalized_card(client_and_app, role, expected_ru):
    client, _app = client_and_app
    from app.models import db

    raw_token = f'valid-{role}-token-3490'
    _create_invite(db, role, raw_token, subject='Информатика ЕГЭ')

    resp = client.get(f'/invite/{raw_token}')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert expected_ru in html
    assert 'Информатика ЕГЭ' in html
    assert 'name="username"' in html
    assert 'name="timezone"' in html
    assert 'name="password"' in html
    assert 'name="password2"' in html
    assert 'data-pw-meter' in html
    assert 'cdn.tailwindcss.com' not in html
    assert _RAW_EMOJI_RE.search(html) is None


def test_invite_invalid_revoked_expired_render_styled_card_without_500(client_and_app):
    client, _app = client_and_app
    from app.models import db

    _create_invite(db, 'tutor', 'revoked-token-3490', revoked=True)
    _create_invite(db, 'student', 'expired-token-3490', expired=True)

    r404 = client.get('/invite/nonexistent-token-3490')
    assert r404.status_code == 404
    html404 = r404.get_data(as_text=True)
    assert 'Ссылка приглашения недействительна' in html404
    assert 'Перейти ко входу' in html404
    assert 'Создать обычный аккаунт' in html404
    assert 'cdn.tailwindcss.com' not in html404

    r_rev = client.get('/invite/revoked-token-3490')
    assert r_rev.status_code == 410
    assert 'Приглашение отозвано' in r_rev.get_data(as_text=True)

    r_exp = client.get('/invite/expired-token-3490')
    assert r_exp.status_code == 410
    assert 'Срок приглашения истёк' in r_exp.get_data(as_text=True)
