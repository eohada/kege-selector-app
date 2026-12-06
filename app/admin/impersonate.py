import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, current_app, flash, redirect, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from core.audit_logger import audit_logger
from core.db_models import User, db
from app.auth.rbac_utils import require_role

admin_impersonate_bp = Blueprint('admin_impersonate', __name__, url_prefix='/admin/impersonate')
ADMIN_ROLES = {'creator', 'admin', 'chief_admin'}
PRIVILEGED_TARGET_ROLES = {'creator', 'admin', 'chief_admin', 'chief_tester'}
IMPERSONATION_TTL = timedelta(minutes=15)


def _impersonation_enabled() -> bool:
    if current_app.config.get('TESTING'):
        return True
    environment = (
        current_app.config.get('ENVIRONMENT')
        or current_app.config.get('ENV')
        or current_app.config.get('FLASK_ENV')
        or ''
    ).strip().lower()
    return (
        environment in {'local', 'development', 'dev'}
        and current_app.config.get('ADMIN_IMPERSONATION_ENABLED') is True
    )


def _target_is_in_qa_pool(user: User) -> bool:
    if current_app.config.get('TESTING'):
        return True
    configured_ids = current_app.config.get('ADMIN_IMPERSONATION_TARGET_IDS', ())
    try:
        allowed_ids = {int(value) for value in configured_ids}
    except (TypeError, ValueError):
        return False
    return user.id in allowed_ids


def _target_roles(user: User) -> set[str]:
    roles = {str(user.role or '').lower()}
    role_loader = getattr(user, 'roles', None)
    if callable(role_loader):
        try:
            for role in role_loader():
                value = getattr(role, 'role', role)
                if value:
                    roles.add(str(value).lower())
        except Exception:
            return set()
    return roles


def _validated_reason() -> str:
    reason = (request.form.get('reason') or '').strip()
    if not reason or len(reason) > 300:
        abort(400, description='A reason of 1–300 characters is required.')
    if re.search(r'(?i)\b(password|token|secret|api[_-]?key)\s*[:=]', reason):
        abort(400, description='Do not include credentials in the reason.')
    return reason


def _record(action: str, *, actor_id: int, target_id: int | None, reason: str) -> None:
    audit_logger.log(
        action=action,
        entity='User',
        entity_id=target_id,
        status='success',
        metadata={
            'source_admin_user_id': actor_id,
            'effective_user_id': target_id,
            'reason': reason,
        },
    )


@admin_impersonate_bp.before_app_request
def _expire_impersonation():
    expires_at = session.get('admin_impersonation_expires_at')
    if not expires_at:
        return None
    try:
        expires = datetime.fromisoformat(expires_at)
        if expires.tzinfo is None:
            raise ValueError('timezone required')
    except (TypeError, ValueError):
        expires = datetime.min.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) < expires:
        return None
    for key in (
        'admin_impersonation_expires_at',
        'admin_impersonation_started_at',
        'admin_impersonation_reason',
        'admin_impersonation_target_id',
        'impersonator_id',
        'is_impersonating',
    ):
        session.pop(key, None)
    logout_user()
    return redirect(url_for('auth.login'))


def _start_for_user(target_user: User):
    if not _impersonation_enabled():
        abort(404)
    actor_role = (current_user.role or '').lower()
    if actor_role not in ADMIN_ROLES or not current_user.is_active:
        abort(403)
    if session.get('impersonator_id') or session.get('is_impersonating'):
        abort(403)
    target_roles = _target_roles(target_user)
    if (
        not target_user.is_active
        or target_roles.intersection(PRIVILEGED_TARGET_ROLES)
        or not target_roles.intersection({'teacher', 'tutor', 'student', 'parent', 'tester'})
    ):
        abort(403)
    if not _target_is_in_qa_pool(target_user):
        abort(403)

    reason = _validated_reason()
    now = datetime.now(timezone.utc)
    expires = now + IMPERSONATION_TTL
    session['impersonator_id'] = current_user.id
    session['admin_impersonation_target_id'] = target_user.id
    session['admin_impersonation_reason'] = reason
    session['admin_impersonation_started_at'] = now.isoformat()
    session['admin_impersonation_expires_at'] = expires.isoformat()
    session['is_impersonating'] = True
    _record('impersonation_start', actor_id=current_user.id, target_id=target_user.id, reason=reason)
    login_user(target_user, remember=False)
    flash(f'Вы вошли под аккаунтом {target_user.username}. Режим ограничен 15 минутами.', 'info')
    return redirect(url_for('main.dashboard'))


@admin_impersonate_bp.route('/start', methods=['POST'])
@login_required
@require_role('creator', 'admin', 'chief_admin')
def start_impersonating():
    target_username = (request.form.get('username') or '').strip()
    target_user = User.query.filter_by(username=target_username).first()
    if not target_user:
        abort(404)
    return _start_for_user(target_user)


@admin_impersonate_bp.route('/<target_identifier>', methods=['POST'])
@admin_impersonate_bp.route('/<int:user_id>', methods=['POST'])
@login_required
@require_role('creator', 'admin', 'chief_admin')
def impersonate_user(target_identifier=None, user_id=None):
    target = target_identifier if target_identifier is not None else user_id
    if isinstance(target, str) and target.isdigit():
        target = int(target)
    if isinstance(target, int):
        target_user = db.session.get(User, target)
    else:
        target_user = User.query.filter_by(username=target).first()
    if not target_user:
        abort(404)
    return _start_for_user(target_user)


@admin_impersonate_bp.route('/stop', methods=['POST'])
@admin_impersonate_bp.route('/exit', methods=['POST'])
@login_required
def stop_impersonating():
    actor_id = session.get('impersonator_id')
    target_id = session.get('admin_impersonation_target_id')
    reason = session.get('admin_impersonation_reason') or 'No reason recorded'
    if not actor_id:
        abort(403)
    original_user = db.session.get(User, actor_id)
    restored = bool(original_user and original_user.is_active and (original_user.role or '').lower() in ADMIN_ROLES)
    if restored:
        _record('impersonation_stop', actor_id=actor_id, target_id=target_id, reason=reason)
        login_user(original_user, remember=False)
        flash('Вы вернулись в административную сессию.', 'success')
    else:
        logout_user()
    for key in (
        'impersonator_id',
        'admin_impersonation_target_id',
        'admin_impersonation_reason',
        'admin_impersonation_started_at',
        'admin_impersonation_expires_at',
        'is_impersonating',
    ):
        session.pop(key, None)
    return redirect(url_for('main.dashboard') if restored else url_for('auth.login'))
