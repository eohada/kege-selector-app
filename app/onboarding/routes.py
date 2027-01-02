from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
import logging

from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash

from app.onboarding import onboarding_bp
from app.models import db, InviteLink, User, UserProfile, Student, moscow_now
from app.auth.rbac_utils import has_permission
from core.audit_logger import audit_logger

logger = logging.getLogger(__name__)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _find_invite_by_token(token: str) -> InviteLink | None:
    token_hash = _hash_token(token)
    invite = InviteLink.query.filter_by(token_hash=token_hash).first()
    if not invite:
        return None
    if not hmac.compare_digest(invite.token_hash, token_hash):
        return None
    return invite


@onboarding_bp.route('/onboarding/invites')
@login_required
def invites_list():
    if not has_permission(current_user, 'onboarding.view'):
        abort(403)
    invites = InviteLink.query.order_by(InviteLink.created_at.desc(), InviteLink.invite_id.desc()).limit(200).all()
    return render_template('onboarding_invites.html', invites=invites)


@onboarding_bp.route('/onboarding/invites/create', methods=['POST'])
@login_required
def invites_create():
    if not has_permission(current_user, 'onboarding.invite'):
        abort(403)

    login_identifier = (request.form.get('email') or request.form.get('login') or '').strip()
    if not login_identifier:
        login_identifier = (request.form.get('username') or '').strip()
    role = (request.form.get('role') or 'student').strip().lower()
    note = (request.form.get('note') or '').strip() or None
    student_id = request.form.get('student_id', type=int)

    if not login_identifier:
        flash('Укажите логин (имя для входа после регистрации).', 'danger')
        return redirect(url_for('onboarding.invites_list'))

    valid_roles = {'creator', 'chief_admin', 'admin', 'tutor', 'student', 'parent', 'tester', 'chief_tester', 'designer', 'content_maker'}
    if role not in valid_roles:
        role = 'student'

    token = secrets.token_urlsafe(32)
    token_hash = _hash_token(token)

    invite = InviteLink(
        token_hash=token_hash,
        email=login_identifier,
        role=role,
        note=note,
        student_id=student_id or None,
        created_by_user_id=current_user.id,
        created_at=moscow_now(),
        expires_at=(moscow_now() + timedelta(days=7)).replace(tzinfo=None),
    )
    db.session.add(invite)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='create_invite', entity='InviteLink', error=str(e))
        flash('Не удалось создать приглашение.', 'danger')
        return redirect(url_for('onboarding.invites_list'))

    try:
        audit_logger.log(
            action='create_invite',
            entity='InviteLink',
            entity_id=invite.invite_id,
            status='success',
            metadata={
                'login': invite.email,
                'role': invite.role,
                'student_id': invite.student_id,
                'expires_at': invite.expires_at.isoformat() if invite.expires_at else None,
            },
        )
    except Exception:
        pass

    accept_url = url_for('onboarding.invite_accept', token=token, _external=True)
    flash(f'Приглашение создано. Ссылка: {accept_url}', 'success')
    return redirect(url_for('onboarding.invites_list'))


def _build_invite_view_context(invite) -> dict:
    ctx = {'inviter_name': None, 'student_name': None}
    if not invite:
        return ctx
    try:
        if getattr(invite, 'teacher_id', None):
            teacher = db.session.get(User, invite.teacher_id)
            if teacher:
                ctx['inviter_name'] = getattr(teacher, 'full_name', None) or teacher.username
    except Exception:
        pass
    try:
        if getattr(invite, 'student_id', None):
            st = db.session.get(Student, invite.student_id)
            if st:
                ctx['student_name'] = st.name or (st.user.username if getattr(st, 'user', None) else None)
    except Exception:
        pass
    return ctx


@onboarding_bp.route('/invite/<token>', methods=['GET', 'POST'])
def invite_accept(token: str):
    invite = _find_invite_by_token(token)
    if not invite:
        flash('Ссылка приглашения недействительна.', 'danger')
        return render_template('invite_accept.html', invite=None, invalid_reason='not_found'), 404

    if getattr(invite, 'revoked_at', None):
        flash('Приглашение было отозвано администратором.', 'danger')
        return render_template('invite_accept.html', invite=None, invalid_reason='revoked'), 410

    try:
        if invite.expires_at:
            exp = invite.expires_at.replace(tzinfo=None) if invite.expires_at.tzinfo else invite.expires_at
            if moscow_now().replace(tzinfo=None) > exp:
                flash('Срок действия приглашения истёк.', 'danger')
                return render_template('invite_accept.html', invite=None, invalid_reason='expired'), 410
    except Exception:
        pass

    if invite.used_at:
        flash('Приглашение уже использовано. Войдите в систему.', 'info')
        return redirect(url_for('auth.login'))

    invite_ctx = _build_invite_view_context(invite)

    if request.method == 'GET':
        return render_template('invite_accept.html', invite=invite, token=token, **invite_ctx)

    password = (request.form.get('password') or '')
    password2 = (request.form.get('password2') or '')
    username = (request.form.get('username') or '').strip()
    requested_tz = (request.form.get('timezone') or 'Europe/Moscow').strip() or 'Europe/Moscow'
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(requested_tz)
    except Exception:
        requested_tz = 'Europe/Moscow'

    if len(password) < 8:
        flash('Пароль должен быть не короче 8 символов.', 'danger')
        return render_template('invite_accept.html', invite=invite, token=token, username=username, timezone=requested_tz, **invite_ctx), 400
    if password != password2:
        flash('Пароли не совпадают.', 'danger')
        return render_template('invite_accept.html', invite=invite, token=token, username=username, timezone=requested_tz, **invite_ctx), 400

    if not username:
        username = (invite.email or '')[:80].strip()
    username = username.strip()
    if not username:
        username = f"user{secrets.randbelow(100000)}"

    if User.query.filter_by(username=username).first():
        flash('Пользователь с таким логином уже существует. Выберите другой логин или войдите.', 'warning')
        return render_template('invite_accept.html', invite=invite, token=token, username=username, timezone=requested_tz, **invite_ctx), 400

    normalized_role = (invite.role or 'student').strip().lower()
    if normalized_role == 'teacher':
        normalized_role = 'tutor'

    user = User(
        username=username,
        email=None,
        password_hash=generate_password_hash(password),
        role=normalized_role,
        is_active=True,
        created_at=moscow_now(),
    )
    db.session.add(user)
    db.session.flush()

    from app.models import UserRole, TeacherProfile
    db.session.add(UserRole(user_id=user.id, role=normalized_role))
    db.session.add(UserProfile(user_id=user.id, timezone=requested_tz))
    if normalized_role in ('tutor', 'teacher'):
        db.session.add(TeacherProfile(user_id=user.id))

    try:
        if invite.student_id and invite.role == 'student':
            st = Student.query.get(invite.student_id)
            if st:
                st.user_id = user.id
    except Exception as e:
        logger.warning(f"Failed to link invite to Student: {e}")

    invite.used_at = moscow_now().replace(tzinfo=None)
    invite.used_by_user_id = user.id

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='invite_accept', entity='InviteLink', entity_id=invite.invite_id, error=str(e))
        flash('Не удалось создать аккаунт. Попробуйте ещё раз.', 'danger')
        return render_template('invite_accept.html', invite=invite, token=token), 500

    flash('Аккаунт создан. Теперь войдите.', 'success')
    return redirect(url_for('auth.login'))

