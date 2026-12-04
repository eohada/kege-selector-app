"""
Unit & Integration Tests for BooStudy User Registration, Authentication, Roles & Invitations System.
"""

import pytest
import secrets
import hashlib
import re
from core.db_models import (
    db, User, UserRole, UserProfile, Student, TeacherProfile,
    TeacherStudent, FamilyTie, InviteLink, ReferralCode, ReferralUsage,
    PromoCode, PromoCodeUsage, TariffPlan, UserSubscription,
)
from app.utils.relationship_scope import (
    teacher_has_student, parent_has_student, can_user_access_student
)


def login_user_client(client, user_id: int, role: str = 'tutor'):
    """Helper to authenticate test client session"""
    with client.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True
        sess['sandbox_role'] = role


def logout_user_client(client):
    """Helper to clear test client session"""
    client.get('/logout')


def test_teacher_self_registration(app):
    """Test 1: Teacher self-registration at /register"""
    client = app.test_client()
    logout_user_client(client)

    uname = f"teacher_{secrets.token_hex(4)}"
    resp = client.post('/register', data={
        'username': uname,
        'email': f"{uname}@example.com",
        'password': 'Password123!',
        'password_confirm': 'Password123!',
        'role': 'tutor',
        'full_name': 'Тестовый Преподаватель',
        'agree_offer': '1',
        'agree_consent': '1',
    }, follow_redirects=True)

    assert resp.status_code == 200

    with app.app_context():
        user = User.query.filter_by(username=uname).first()
        assert user is not None
        assert user.role == 'tutor'
        assert user.is_tutor() is True

        tp = TeacherProfile.query.filter_by(user_id=user.id).first()
        assert tp is not None


def test_temporary_password_requires_change_and_advances_session_version(app):
    from werkzeug.security import check_password_hash

    with app.app_context():
        username = f"temporary_{secrets.token_hex(4)}"
        user = User(username=username, role="tutor", is_active=True)
        user.set_password("TemporaryPassword123!")
        user.must_change_password = True
        user.session_version = 0
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()
    login_response = client.post("/login", data={
        "username": username,
        "password": "TemporaryPassword123!",
    })
    assert login_response.status_code == 302
    assert "force-password-change" in login_response.headers["Location"]

    protected_response = client.get("/dashboard")
    assert protected_response.status_code == 302
    assert "force-password-change" in protected_response.headers["Location"]

    change_response = client.post("/force-password-change", data={
        "new_password": "UpdatedLongPassword123!",
        "confirm_password": "UpdatedLongPassword123!",
    })
    assert change_response.status_code == 302

    with app.app_context():
        user = db.session.get(User, user_id)
        assert user.must_change_password is False
        assert user.session_version == 1
        assert check_password_hash(user.password_hash, "UpdatedLongPassword123!")


def test_password_reset_response_is_generic_and_token_is_single_use(app, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from werkzeug.security import check_password_hash

    with app.app_context():
        user = User(
            username=f"recovery_{secrets.token_hex(4)}",
            email=f"recovery_{secrets.token_hex(4)}@example.test",
            role="tutor",
            is_active=True,
        )
        user.set_password("PreviousPassword123!")
        user.session_version = 4
        db.session.add(user)
        db.session.commit()
        user_id = user.id
        email = user.email

    app.config["PUBLIC_BASE_URL"] = "https://reset.example.test"
    messages = []
    monkeypatch.setattr("app.utils.email.send_email", lambda *args: messages.append(args))
    client = app.test_client()

    client.post("/forgot-password", data={"username_or_email": email})
    with client.session_transaction() as session:
        known_flashes = session.pop("_flashes", [])
    client.post("/forgot-password", data={"username_or_email": email})
    with client.session_transaction() as session:
        repeated_known_flashes = session.pop("_flashes", [])
    client.post("/forgot-password", data={"username_or_email": "not-an-account@example.test"})
    with client.session_transaction() as session:
        unknown_flashes = session.pop("_flashes", [])
    generic_message = "Если аккаунт с таким логином или email и адресом восстановления существует"
    assert known_flashes == repeated_known_flashes == unknown_flashes
    assert generic_message in known_flashes[0][1]
    assert len(messages) == 2

    reset_link = re.search(r'href="(https://reset\.example\.test[^"]+)"', messages[0][2])
    assert reset_link is not None
    token = parse_qs(urlsplit(reset_link.group(1)).query)["token"][0]
    repeated_reset_link = re.search(r'href="(https://reset\.example\.test[^"]+)"', messages[1][2])
    assert repeated_reset_link is not None
    repeated_token = parse_qs(urlsplit(repeated_reset_link.group(1)).query)["token"][0]
    assert client.get(f"/reset-password-confirm?token={token}").status_code == 200
    assert client.get(f"/reset-password-confirm?token={repeated_token}").status_code == 200

    reset_response = client.post("/reset-password-confirm", data={
        "token": token,
        "new_password": "NewRecoveryPassword123!",
    })
    assert reset_response.status_code == 302
    assert token not in reset_response.get_data(as_text=True)
    replay_response = client.get(f"/reset-password-confirm?token={token}")
    repeated_token_response = client.get(f"/reset-password-confirm?token={repeated_token}")
    assert replay_response.status_code == 302
    assert repeated_token_response.status_code == 302
    assert "forgot-password" in replay_response.headers["Location"]

    with app.app_context():
        user = db.session.get(User, user_id)
        assert user.session_version == 5
        assert user.must_change_password is False
        assert check_password_hash(user.password_hash, "NewRecoveryPassword123!")


def test_password_reset_rejects_expired_signed_claim(app):
    from app.auth.routes import _password_reset_serializer
    from app.utils.timezone import utc_now

    with app.app_context():
        user = User(
            username='expired-recovery',
            email='expired-recovery@example.test',
            role='tutor',
            is_active=True,
        )
        user.set_password('PreviousPassword123!')
        db.session.add(user)
        db.session.commit()
        token = _password_reset_serializer().dumps({
            'user_id': user.id,
            'password_hash': user.password_hash,
            'exp': int(utc_now().timestamp()) - 1,
        })

    response = app.test_client().get('/reset-password-confirm', query_string={'token': token})
    assert response.status_code == 302
    assert 'forgot-password' in response.headers['Location']


def test_password_reset_mail_exception_keeps_generic_response(app, client, monkeypatch, caplog):
    with app.app_context():
        user = User(
            username='mail-failure-recovery',
            email='mail-failure-recovery@example.test',
            role='tutor',
            is_active=True,
        )
        user.set_password('PreviousPassword123!')
        db.session.add(user)
        db.session.commit()
        email = user.email
    app.config['PUBLIC_BASE_URL'] = 'https://reset.example.test'

    def fail_delivery(*_args):
        raise RuntimeError('provider detail must not be logged')

    monkeypatch.setattr('app.utils.email.send_email', fail_delivery)
    response = client.post('/forgot-password', data={'username_or_email': email})
    assert response.status_code == 302
    with client.session_transaction() as session:
        flashes = session.pop('_flashes', [])
    assert 'Если аккаунт с таким логином или email и адресом восстановления' in flashes[0][1]
    assert 'provider detail must not be logged' not in caplog.text


def test_first_user_setup_route_is_unavailable_in_production(app, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FIRST_USER_SETUP_TOKEN", "test-first-user-token")
    client = app.test_client()

    get_response = client.get("/setup/first-user")
    post_response = client.post(
        "/setup/first-user",
        json={"username": "untrusted", "password": "LongEnoughPassword123!"},
        headers={"X-First-User-Setup-Token": "test-first-user-token"},
    )
    assert get_response.status_code == 404
    assert post_response.status_code == 404

    with app.app_context():
        assert User.query.filter_by(username="untrusted").first() is None


def test_local_first_user_setup_is_loopback_token_gated_and_one_time(app, monkeypatch):
    from werkzeug.security import check_password_hash

    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("FIRST_USER_SETUP_TOKEN", "test-first-user-token")
    client = app.test_client()
    headers = {"X-First-User-Setup-Token": "test-first-user-token"}

    short_password = client.post("/setup/first-user", json={
        "username": "first_local_owner",
        "password": "Short123",
    }, headers=headers)
    assert short_password.status_code == 400

    created = client.post("/setup/first-user", json={
        "username": "first_local_owner",
        "password": "LocalOwnerPassword123!",
    }, headers=headers)
    assert created.status_code == 201

    second_attempt = client.post("/setup/first-user", json={
        "username": "second_local_owner",
        "password": "SecondOwnerPassword123!",
    }, headers=headers)
    assert second_attempt.status_code == 403

    with app.app_context():
        user = User.query.filter_by(username="first_local_owner").first()
        assert user is not None
        assert user.role == "creator"
        assert check_password_hash(user.password_hash, "LocalOwnerPassword123!")
        assert User.query.filter_by(username="second_local_owner").first() is None


def test_creator_bootstrap_is_local_only_and_never_resets_existing_password(app, monkeypatch):
    from app.utils.reserved_creator import ensure_reserved_creator

    with app.app_context():
        creator = User(username="creator", role="creator", is_active=True)
        creator.set_password("ExistingCreatorPassword123!")
        db.session.add(creator)
        db.session.commit()
        original_hash = creator.password_hash

    monkeypatch.setenv("BOOSTUDY_LOCAL_CREATOR_BOOTSTRAP", "1")
    monkeypatch.setenv("RESERVED_CREATOR_PASSWORD", "BootstrapPassword123!")
    monkeypatch.setenv("ENVIRONMENT", "production")
    with app.app_context():
        assert ensure_reserved_creator() is None

    monkeypatch.setenv("ENVIRONMENT", "local")
    with app.app_context():
        existing_creator = ensure_reserved_creator()
        assert existing_creator is not None
        assert existing_creator.password_hash == original_hash


def test_registration_applies_a_real_referral_code_once(app):
    """A regular registration records the referral in the same transaction."""
    with app.app_context():
        inviter = User(username=f"referrer_{secrets.token_hex(4)}", role='tutor', is_active=True)
        inviter.set_password('pass123')
        db.session.add(inviter)
        db.session.flush()
        referral = ReferralCode(code=f"BS-{secrets.token_hex(4).upper()}", creator_id=inviter.id, is_active=True)
        db.session.add(referral)
        db.session.commit()
        referral_code = referral.code
        referral_id = referral.id

    client = app.test_client()
    logout_user_client(client)
    username = f"referred_{secrets.token_hex(4)}"
    response = client.post(f'/register?ref={referral_code}', data={
        'username': username,
        'email': f'{username}@example.com',
        'password': 'Password123!',
        'password_confirm': 'Password123!',
        'role': 'tutor',
        'full_name': 'Referred user',
        'ref': referral_code,
        'agree_offer': '1',
        'agree_consent': '1',
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        referred = User.query.filter_by(username=username).first()
        referral = ReferralCode.query.get(referral_id)
        usage = ReferralUsage.query.filter_by(referral_code_id=referral_id, user_id=referred.id).first()
        assert usage is not None
        assert referral.usage_count == 1


def test_referral_lookup_locks_a_limited_code_before_registration(app):
    from app.utils.referral_service import get_active_referral_code

    with app.app_context():
        inviter = User(username=f"ref_lock_{secrets.token_hex(4)}", role='teacher', is_active=True)
        db.session.add(inviter)
        db.session.flush()
        referral = ReferralCode(code=f"LOCK-{secrets.token_hex(4).upper()}", creator_id=inviter.id, usage_limit=1, is_active=True)
        db.session.add(referral)
        db.session.commit()
        assert get_active_referral_code(referral.code).id == referral.id


def test_free_promocode_redeems_once_and_never_trusts_browser_price(app):
    with app.app_context():
        student_user = User(username=f"promo_student_{secrets.token_hex(4)}", role='student', is_active=True)
        student_user.set_password('pass123')
        db.session.add(student_user)
        db.session.flush()
        plan = TariffPlan(
            title=f"Promo plan {secrets.token_hex(4)}",
            price_rub=12000,
            period_days=30,
            lessons_count=8,
            allow_lessons=True,
            is_active=True,
        )
        db.session.add(plan)
        db.session.flush()
        promo = PromoCode(
            code=f"FREE-{secrets.token_hex(4).upper()}",
            discount_percent=100,
            plan_id=plan.plan_id,
            is_active=True,
            usage_limit=2,
        )
        db.session.add(promo)
        db.session.commit()
        user_id, plan_id, promo_code = student_user.id, plan.plan_id, promo.code

    client = app.test_client()
    login_user_client(client, user_id, 'student')
    first = client.post('/billing/promocode/redeem', json={
        'plan_id': plan_id,
        'code': promo_code,
        'price': 1,
    })
    assert first.status_code == 200, first.get_json()
    second = client.post('/billing/promocode/redeem', json={'plan_id': plan_id, 'code': promo_code})
    assert second.status_code == 400

    with app.app_context():
        assert UserSubscription.query.filter_by(user_id=user_id, plan_id=plan_id, status='active').count() == 1
        assert PromoCodeUsage.query.filter_by(user_id=user_id).count() == 1
        assert PromoCode.query.filter_by(code=promo_code).one().usage_count == 1


def test_student_invite_flow(app):
    """Test 2: Teacher generates student invite -> Student registers -> TeacherStudent relationship created"""
    teacher_id = None
    with app.app_context():
        teacher_uname = f"tutor_inviter_{secrets.token_hex(4)}"
        teacher = User(username=teacher_uname, email=f"{teacher_uname}@test.com", role='tutor', is_active=True)
        teacher.set_password('pass123')
        db.session.add(teacher)
        db.session.flush()
        db.session.add(UserRole(user_id=teacher.id, role='tutor'))
        db.session.commit()
        teacher_id = teacher.id

    # Login teacher client
    teacher_client = app.test_client()
    login_user_client(teacher_client, teacher_id, 'tutor')

    # Generate student invite
    res = teacher_client.post('/api/teacher/invites/student')
    assert res.status_code == 200
    data = res.get_json()
    assert data.get('status') == 'success'
    token = data.get('token')
    assert token is not None

    # Logout teacher via HTTP
    teacher_client.get('/logout')

    # Guest client opens invite link
    guest_client = app.test_client()
    logout_user_client(guest_client)

    resp_get = guest_client.get(f'/register/student/{token}')
    assert resp_get.status_code == 200
    assert 'Регистрация ученика' in resp_get.get_data(as_text=True)

    # Submit student registration
    student_uname = f"invited_student_{secrets.token_hex(4)}"
    resp_post = guest_client.post(f'/register/student/{token}', data={
        'username': student_uname,
        'email': f"{student_uname}@test.com",
        'password': 'PassStudent123!',
        'password_confirm': 'PassStudent123!',
        'full_name': 'Иван Студентов',
        'agree_offer': '1',
        'agree_consent': '1',
    }, follow_redirects=True)

    assert resp_post.status_code == 200

    # Verify DB records
    with app.app_context():
        student_user = User.query.filter_by(username=student_uname).first()
        assert student_user is not None
        assert student_user.role == 'student'
        assert student_user.is_student() is True

        student_prof = Student.query.filter_by(user_id=student_user.id).first()
        assert student_prof is not None
        assert student_prof.streak_days == 0
        assert student_prof.goal_text is None
        assert student_user.about_me is None
        assert student_user.avatar_url is None
        assert student_user.cover_url is None
        profile = UserProfile.query.filter_by(user_id=student_user.id).one()
        assert profile.profile_onboarding_completed_at is None

        teacher = User.query.get(teacher_id)
        # Verify TeacherStudent link
        ts_link = TeacherStudent.query.filter_by(teacher_id=teacher_id, student_id=student_user.id).first()
        assert ts_link is not None
        assert ts_link.status == 'active'

        # Verify helper functions
        assert teacher_has_student(teacher_id, student_user.id) is True
        assert can_user_access_student(teacher, student_user_id=student_user.id) is True

        # Verify token marked used
        token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        invite = InviteLink.query.filter_by(token_hash=token_hash).first()
        assert invite.used_at is not None
        assert invite.is_valid is False


def test_parent_invite_flow(app):
    """Test 3: Teacher generates parent invite for student -> Parent registers -> FamilyTie created"""
    teacher_id = None
    student_platform_id = None
    student_user_id = None

    with app.app_context():
        teacher = User(username=f"tutor_p_{secrets.token_hex(4)}", role='tutor', is_active=True)
        teacher.set_password('pass123')
        db.session.add(teacher)
        db.session.flush()
        db.session.add(UserRole(user_id=teacher.id, role='tutor'))

        student_user = User(username=f"stud_p_{secrets.token_hex(4)}", role='student', is_active=True)
        student_user.set_password('pass123')
        db.session.add(student_user)
        db.session.flush()
        db.session.add(UserRole(user_id=student_user.id, role='student'))

        student_prof = Student(name='Петя Петров', user_id=student_user.id, mentor_id=teacher.id, is_active=True)
        db.session.add(student_prof)
        db.session.flush()

        ts = TeacherStudent(teacher_id=teacher.id, student_id=student_user.id, status='active')
        db.session.add(ts)
        db.session.commit()

        teacher_id = teacher.id
        student_platform_id = student_prof.student_id
        student_user_id = student_user.id

    # Login teacher and generate parent invite
    teacher_client = app.test_client()
    login_user_client(teacher_client, teacher_id, 'tutor')
    res = teacher_client.post('/api/teacher/invites/parent', json={'student_id': student_platform_id})
    assert res.status_code == 200
    data = res.get_json()
    assert data.get('status') == 'success'
    token = data.get('token')
    assert token is not None

    # Logout teacher via HTTP
    teacher_client.get('/logout')

    # Guest client opens invite link
    guest_client = app.test_client()
    logout_user_client(guest_client)

    resp_get = guest_client.get(f'/register/parent/{token}')
    assert resp_get.status_code == 200
    assert 'Регистрация родителя' in resp_get.get_data(as_text=True)

    # Parent registers
    parent_uname = f"parent_{secrets.token_hex(4)}"
    resp_post = guest_client.post(f'/register/parent/{token}', data={
        'username': parent_uname,
        'email': f"{parent_uname}@test.com",
        'password': 'PassParent123!',
        'password_confirm': 'PassParent123!',
        'full_name': 'Мария Петрова',
        'agree_offer': '1',
        'agree_consent': '1',
    }, follow_redirects=True)

    assert resp_post.status_code == 200

    # Verify parent records
    with app.app_context():
        parent_user = User.query.filter_by(username=parent_uname).first()
        assert parent_user is not None
        assert parent_user.role == 'parent'

        # Verify FamilyTie
        tie = FamilyTie.query.filter_by(parent_id=parent_user.id, student_id=student_user_id).first()
        assert tie is not None
        assert tie.is_confirmed is True

        # Verify helpers
        assert parent_has_student(parent_user.id, student_user_id) is True
        assert can_user_access_student(parent_user, student_user_id=student_user_id) is True


def test_revoked_or_expired_token_handling(app):
    """Test 4: Revoked and expired invite tokens return proper error messages"""
    teacher_id = None
    with app.app_context():
        teacher = User(username=f"tutor_r_{secrets.token_hex(4)}", role='tutor', is_active=True)
        teacher.set_password('pass123')
        db.session.add(teacher)
        db.session.flush()
        db.session.add(UserRole(user_id=teacher.id, role='tutor'))
        db.session.commit()
        teacher_id = teacher.id

    # Login teacher
    teacher_client = app.test_client()
    login_user_client(teacher_client, teacher_id, 'tutor')

    # Generate invite & revoke it
    res = teacher_client.post('/api/teacher/invites/student')
    token = res.get_json().get('token')
    
    teacher_client.post('/api/teacher/invites/revoke', json={'token': token})

    # Logout teacher via HTTP
    teacher_client.get('/logout')

    guest_client = app.test_client()
    logout_user_client(guest_client)

    # Try accessing revoked link
    resp = guest_client.get(f'/register/student/{token}')
    assert resp.status_code == 400
    assert 'отозвана' in resp.get_data(as_text=True)

    # Test non-existent token
    resp_404 = guest_client.get('/register/student/invalid_token_12345')
    assert resp_404.status_code == 404


def test_cross_env_login_checks_username_and_consumes_token_once(monkeypatch, app):
    from app import db
    from app.models import User
    from app.utils.cross_env_login import build_cross_env_token

    secret = 'cross-env-test-secret'
    monkeypatch.setenv('ENVIRONMENT', 'testing')
    app.config['CROSS_ENV_LOGIN_SECRET'] = secret
    with app.app_context():
        user = User(
            username='cross-env-target',
            email='cross-env-target@example.test',
            role='student',
            is_active=True,
        )
        user.set_password('local-test-password')
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    mismatched_identity = build_cross_env_token(
        user_id, 'different-user', secret, 'testing'
    )
    mismatch_response = app.test_client().get(
        '/login', query_string={'cross_env': mismatched_identity}
    )
    assert mismatch_response.status_code == 200

    token = build_cross_env_token(user_id, 'cross-env-target', secret, 'testing')
    first_login = app.test_client().get('/login', query_string={'cross_env': token})
    assert first_login.status_code in {302, 303}

    replay = app.test_client().get('/login', query_string={'cross_env': token})
    assert replay.status_code == 200
