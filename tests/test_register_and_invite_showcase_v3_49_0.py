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
    assert 'v3.49.1' in html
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


def test_student_and_parent_invite_routes_v3_49_1(client_and_app):
    client, _app = client_and_app
    from app.models import Enrollment, FamilyTie, Student, TeacherStudent, User, UserProfile, UserRole, db
    from core.db_models import InviteLink
    from werkzeug.security import generate_password_hash

    teacher = User(
        username='inv_teacher_3491',
        email='inv_teacher_3491@test.local',
        password_hash=generate_password_hash('Pass1234!'),
        role='tutor',
        is_active=True,
    )
    db.session.add(teacher)
    db.session.flush()
    db.session.add(UserRole(user_id=teacher.id, role='tutor'))
    db.session.add(UserProfile(user_id=teacher.id, first_name='Александр', last_name='Преподаватель'))

    existing_student_user = User(
        username='inv_child_3491',
        email='inv_child_3491@test.local',
        password_hash=generate_password_hash('Pass1234!'),
        role='student',
        is_active=True,
    )
    db.session.add(existing_student_user)
    db.session.flush()
    db.session.add(UserRole(user_id=existing_student_user.id, role='student'))
    st = Student(name='Мария Ученица', user_id=existing_student_user.id, is_active=True)
    db.session.add(st)
    db.session.flush()

    now = datetime.utcnow()
    raw_st_tok = 'student-valid-tok-3491'
    raw_pa_tok = 'parent-valid-tok-3491'
    db.session.add(InviteLink(
        token_hash=hashlib.sha256(raw_st_tok.encode('utf-8')).hexdigest(),
        role='student',
        subject='ЕГЭ Информатика',
        teacher_id=teacher.id,
        created_by_user_id=teacher.id,
        expires_at=now + timedelta(days=7),
    ))
    db.session.add(InviteLink(
        token_hash=hashlib.sha256(raw_pa_tok.encode('utf-8')).hexdigest(),
        role='parent',
        student_id=st.student_id,
        teacher_id=teacher.id,
        created_by_user_id=teacher.id,
        expires_at=now + timedelta(days=7),
    ))
    db.session.commit()

    # 1. GET /register/student/<valid_token> & alias /invite/student/<valid_token>
    for path in (f'/register/student/{raw_st_tok}', f'/invite/student/{raw_st_tok}'):
        r = client.get(path)
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert 'login-showcase.css' in html
        assert 'auth-register.js' in html
        assert 'vendor/tailwind.min.js' not in html
        assert 'cdn.tailwindcss.com' not in html
        assert 'data-ls-live-preview' in html
        assert 'data-pw-meter' in html
        assert 'Александр Преподаватель' in html
        assert 'ЕГЭ Информатика' in html
        assert 'name="timezone"' in html
        assert 'v3.49.1' in html
        assert _RAW_EMOJI_RE.search(html) is None

    # 2. POST /register/student/<valid_token> registers student & links to teacher
    r_post = client.post(
        f'/register/student/{raw_st_tok}',
        data={
            'full_name': 'Иван Новый',
            'username': 'ivan_new_3491',
            'email': 'ivan_new_3491@test.local',
            'timezone': 'Asia/Tomsk',
            'password': 'StrongPassword123!',
            'password_confirm': 'StrongPassword123!',
            'agree_offer': '1',
            'agree_consent': '1',
        },
        follow_redirects=False,
    )
    assert r_post.status_code in (302, 303)
    new_st_user = User.query.filter_by(username='ivan_new_3491').first()
    assert new_st_user is not None
    assert UserProfile.query.filter_by(user_id=new_st_user.id).first().timezone == 'Asia/Tomsk'
    assert TeacherStudent.query.filter_by(teacher_id=teacher.id, student_id=new_st_user.id).first() is not None
    assert Enrollment.query.filter_by(tutor_id=teacher.id, student_id=new_st_user.id).first() is not None
    client.get('/logout')

    # 3. GET /register/student/<used_or_invalid_token> renders styled card (no legacy tailwind)
    r_used = client.get(f'/register/student/{raw_st_tok}')
    assert r_used.status_code == 400
    used_html = r_used.get_data(as_text=True)
    assert 'login-showcase.css' in used_html
    assert 'vendor/tailwind.min.js' not in used_html
    assert 'Приглашение уже использовано' in used_html

    r_404 = client.get('/register/student/no-such-token-3491')
    assert r_404.status_code == 404
    html_404 = r_404.get_data(as_text=True)
    assert 'login-showcase.css' in html_404
    assert 'Ссылка приглашения недействительна' in html_404

    # 4. GET /register/parent/<valid_token> & invalid
    for path in (f'/register/parent/{raw_pa_tok}', f'/invite/parent/{raw_pa_tok}'):
        rp = client.get(path)
        assert rp.status_code == 200
        phtml = rp.get_data(as_text=True)
        assert 'Регистрация родителя' in phtml
        assert 'Мария Ученица' in phtml
        assert 'login-showcase.css' in phtml
        assert 'auth-register.js' in phtml
        assert 'vendor/tailwind.min.js' not in phtml
        assert _RAW_EMOJI_RE.search(phtml) is None

    rp_404 = client.get('/register/parent/no-such-token-3491')
    assert rp_404.status_code == 404
    assert 'login-showcase.css' in rp_404.get_data(as_text=True)
    assert 'vendor/tailwind.min.js' not in rp_404.get_data(as_text=True)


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
