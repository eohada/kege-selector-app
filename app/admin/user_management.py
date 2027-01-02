"""Permission-scoped administrative user API."""
from __future__ import annotations

import logging
import re
import secrets

from flask import jsonify, request
from flask_login import current_user
from sqlalchemy import func, or_
from werkzeug.security import generate_password_hash

from app.admin import admin_bp
from app.auth.rbac_utils import has_permission, require_permission
from app.models import db, Enrollment, FamilyTie, Lesson, User, UserProfile, UserRole
from app.telegram.role_management import (
    actor_can_assign_role,
    notify_role_changed,
    set_single_role,
)
from app.utils.relationship_scope import get_family_ties_for_parent, get_family_ties_for_student
from app.utils.reserved_creator import is_reserved_creator
from app.admin.audit import record_admin_action

logger = logging.getLogger(__name__)

VALID_ROLES = {
    'creator', 'chief_admin', 'admin', 'tutor', 'teacher', 'student', 'parent',
    'tester', 'chief_tester', 'designer', 'content_maker',
}
PROFILE_FIELDS = {
    'first_name', 'last_name', 'middle_name', 'phone', 'telegram_id', 'timezone', 'avatar_url',
}
EMAIL_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
CREDENTIAL_RE = re.compile(r'(?i)(password|парол|token|токен|secret|секрет|api[_ -]?key)\s*[:=]')


def _json_object():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _parse_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {'true', '1'}:
            return True
        if normalized in {'false', '0'}:
            return False
    return None


def _reason(data):
    reason = data.get('reason')
    if not isinstance(reason, str):
        return None
    reason = reason.strip()
    if not reason or len(reason) > 300 or CREDENTIAL_RE.search(reason):
        return None
    return reason


def _last_active_creator(user: User) -> bool:
    creator_ids = [row[0] for row in db.session.query(User.id)
                   .outerjoin(UserRole, UserRole.user_id == User.id)
                   .filter(
                       User.is_active.is_(True),
                       or_(User.role == 'creator', UserRole.role == 'creator'),
                   )
                   .distinct()
                   .all()]
    return user.id in creator_ids and len(creator_ids) <= 1


def _send_password_reset_link(user: User) -> bool:
    # Import lazily because auth routes also import the application models.
    from app.auth.routes import send_password_reset_link

    try:
        return bool(send_password_reset_link(user))
    except Exception as exc:
        logger.warning('Administrative recovery email failed (%s)', type(exc).__name__)
        return False


def _user_summary(user: User, include_name: bool) -> dict:
    result = {
        'id': user.id,
        'username': user.username,
        'role': user.role,
        'role_display': user.get_role_display(),
        'is_active': bool(user.is_active),
        'is_qa_pool': bool(getattr(user, 'is_qa_pool', False)),
        'created_at': user.created_at.isoformat() if user.created_at else None,
        'last_login': user.last_login.isoformat() if user.last_login else None,
    }
    if include_name and user.profile:
        result['profile'] = {
            'first_name': user.profile.first_name,
            'last_name': user.profile.last_name,
        }
    return result


@admin_bp.route('/api/users', methods=['GET'])
@require_permission('user.admin_directory')
def api_users_list():
    role_filter = (request.args.get('role') or '').strip()
    search = (request.args.get('search') or '').strip()
    active_raw = request.args.get('is_active')
    if len(role_filter) > 50:
        return jsonify({'success': False, 'error': 'Invalid role filter'}), 400
    if len(search) > 100:
        return jsonify({'success': False, 'error': 'Search query is too long'}), 400
    active_filter = None
    if active_raw is not None:
        active_filter = _parse_bool(active_raw)
        if active_filter is None:
            return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
    try:
        page = max(1, int(request.args.get('page', '1')))
        per_page = min(100, max(1, int(request.args.get('per_page', '50'))))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid pagination'}), 400

    from app.utils.qa_visibility import apply_user_qa_filter
    query = apply_user_qa_filter(User.query, actor=current_user)
    if role_filter:
        role_ids = db.session.query(UserRole.user_id).filter(UserRole.role == role_filter)
        query = query.filter(or_(User.role == role_filter, User.id.in_(role_ids)))
    if search:
        search_filter = func.lower(User.username).contains(search.lower(), autoescape=True)
        if search.isdecimal():
            search_filter = or_(search_filter, User.id == int(search))
        query = query.filter(search_filter)
    if active_filter is not None:
        query = query.filter(User.is_active.is_(active_filter))

    total = query.with_entities(User.id).order_by(None).distinct().count()
    users = query.order_by(User.created_at.desc(), User.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    include_name = has_permission(current_user, 'user.view_details')
    return jsonify({
        'success': True,
        'users': [_user_summary(user, include_name) for user in users],
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': (total + per_page - 1) // per_page,
    }), 200


@admin_bp.route('/api/users', methods=['POST'])
@require_permission('user.create')
def api_users_create():
    data = _json_object()
    if data is None:
        return jsonify({'success': False, 'error': 'A JSON object is required'}), 400
    if 'password' in data:
        return jsonify({'success': False, 'error': 'Set passwords through the recovery link'}), 400

    username = data.get('username')
    email = data.get('email')
    role = data.get('role', 'student')
    operation_reason = _reason(data)
    if operation_reason is None:
        return jsonify({'success': False, 'error': 'A valid reason is required'}), 400
    if not isinstance(username, str) or not username.strip() or len(username.strip()) > 80:
        return jsonify({'success': False, 'error': 'A valid username is required'}), 400
    if not isinstance(email, str) or len(email.strip()) > 200 or not EMAIL_RE.fullmatch(email.strip()):
        return jsonify({'success': False, 'error': 'A valid recovery email is required'}), 400
    if not isinstance(role, str) or role not in VALID_ROLES:
        return jsonify({'success': False, 'error': 'Invalid role'}), 400
    profile_data = data.get('profile', {})
    if not isinstance(profile_data, dict):
        return jsonify({'success': False, 'error': 'profile must be an object'}), 400
    active = _parse_bool(data.get('is_active', True))
    if active is None:
        return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
    if User.query.filter_by(username=username.strip()).first():
        return jsonify({'success': False, 'error': 'Username already exists'}), 409
    if User.query.filter_by(email=email.strip()).first():
        return jsonify({'success': False, 'error': 'Recovery email already exists'}), 409
    allowed, reason = actor_can_assign_role(current_user, None, role)
    if not allowed:
        return jsonify({'success': False, 'error': reason}), 403

    safe_profile = {key: value for key, value in profile_data.items() if key in PROFILE_FIELDS}
    random_password = secrets.token_urlsafe(48)
    try:
        user = User(
            username=username.strip(),
            email=email.strip(),
            password_hash=generate_password_hash(random_password),
            role=role,
            is_active=active,
            must_change_password=True,
        )
        db.session.add(user)
        db.session.flush()
        db.session.add(UserRole(user_id=user.id, role=role))
        if safe_profile:
            db.session.add(UserProfile(user_id=user.id, **safe_profile))
        record_admin_action(
            action='user_created', entity='User', entity_id=user.id,
            reason=operation_reason, details={'role': role, 'is_active': active, 'recovery_delivery': 'pending'},
        )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Administrative user creation failed (%s)', type(exc).__name__)
        return jsonify({'success': False, 'error': 'Unable to create user'}), 500

    recovery_sent = _send_password_reset_link(user)
    record_admin_action(
        action='user_recovery_delivery', entity='User', entity_id=user.id,
        reason=operation_reason, status='success' if recovery_sent else 'pending',
        details={'recovery_email_sent': recovery_sent},
    )
    db.session.commit()
    return jsonify({
        'success': True,
        'user_id': user.id,
        'recovery_email_sent': recovery_sent,
        'message': 'User created; recovery link sent' if recovery_sent else 'User created; recovery email can be retried',
    }), 201


@admin_bp.route('/api/users/<int:user_id>', methods=['GET'])
@require_permission('user.view_details')
def api_users_get(user_id):
    user = User.query.get_or_404(user_id)
    user_data = _user_summary(user, include_name=True)
    user_data['email'] = user.email
    user_data['must_change_password'] = bool(user.must_change_password)
    if user.profile:
        user_data['profile'] = {
            'first_name': user.profile.first_name,
            'last_name': user.profile.last_name,
            'middle_name': user.profile.middle_name,
            'phone': user.profile.phone,
            'telegram_id': user.profile.telegram_id,
            'timezone': user.profile.timezone,
            'avatar_url': user.profile.avatar_url,
        }
    if user.is_student():
        family_ties = get_family_ties_for_student(user.id, include_pending=True)
        user_data['parents'] = [{
            'parent_id': ft.parent_id,
            'parent_username': ft.parent.username if ft.parent else None,
            'access_level': ft.access_level,
            'is_confirmed': ft.is_confirmed,
        } for ft in family_ties]
        enrollments = Enrollment.query.filter_by(student_id=user.id, status='active').all()
        user_data['enrollments'] = [{
            'enrollment_id': e.enrollment_id,
            'tutor_id': e.tutor_id,
            'tutor_username': e.tutor.username if e.tutor else None,
            'subject': e.subject,
            'status': e.status,
        } for e in enrollments]
    if user.is_parent():
        family_ties = get_family_ties_for_parent(user.id, include_pending=True)
        user_data['children'] = [{
            'student_id': ft.student_id,
            'student_username': ft.student.username if ft.student else None,
            'access_level': ft.access_level,
            'is_confirmed': ft.is_confirmed,
        } for ft in family_ties]
    if user.is_tutor():
        enrollments = Enrollment.query.filter_by(tutor_id=user.id, status='active').all()
        user_data['students'] = [{
            'enrollment_id': e.enrollment_id,
            'student_id': e.student_id,
            'student_username': e.student.username if e.student else None,
            'subject': e.subject,
        } for e in enrollments]
    return jsonify({'success': True, 'user': user_data}), 200


@admin_bp.route('/api/users/<int:user_id>', methods=['PUT'])
@require_permission('user.edit')
def api_users_update(user_id):
    user = User.query.get_or_404(user_id)
    if is_reserved_creator(user):
        return jsonify({'success': False, 'error': 'The reserved creator account is protected'}), 403
    data = _json_object()
    if data is None:
        return jsonify({'success': False, 'error': 'A JSON object is required'}), 400

    new_role = data.get('role', user.role)
    if not isinstance(new_role, str) or new_role not in VALID_ROLES:
        return jsonify({'success': False, 'error': 'Invalid role'}), 400
    new_active = user.is_active
    if 'is_active' in data:
        parsed_active = _parse_bool(data['is_active'])
        if parsed_active is None:
            return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
        new_active = parsed_active
    sensitive_change = new_role != user.role or new_active != bool(user.is_active)
    reason = _reason(data) if sensitive_change else None
    if sensitive_change and reason is None:
        return jsonify({'success': False, 'error': 'A valid reason is required'}), 400
    if new_role != user.role:
        allowed, message = actor_can_assign_role(current_user, user, new_role)
        if not allowed:
            return jsonify({'success': False, 'error': message}), 403
        if user.is_active and 'creator' in user.roles() and new_role != 'creator' and _last_active_creator(user):
            return jsonify({'success': False, 'error': 'The last active creator cannot be demoted'}), 409
    if new_active != bool(user.is_active):
        if current_user.id == user.id and not new_active:
            return jsonify({'success': False, 'error': 'You cannot deactivate your own account'}), 403
        if not new_active and 'creator' in user.roles() and _last_active_creator(user):
            return jsonify({'success': False, 'error': 'The last active creator cannot be deactivated'}), 409

    profile_data = data.get('profile')
    if profile_data is not None and not isinstance(profile_data, dict):
        return jsonify({'success': False, 'error': 'profile must be an object'}), 400
    username = data.get('username', user.username)
    if not isinstance(username, str) or not username.strip() or len(username.strip()) > 80:
        return jsonify({'success': False, 'error': 'A valid username is required'}), 400
    username = username.strip()
    if username != user.username and User.query.filter_by(username=username).first():
        return jsonify({'success': False, 'error': 'Username already exists'}), 409

    old_role = user.role
    changes = []
    try:
        if username != user.username:
            user.username = username
            changes.append('username')
        if new_role != user.role:
            old_role = set_single_role(user, new_role)
            changes.append('role')
        if new_active != bool(user.is_active):
            from app.utils.user_lifecycle import set_user_active_state
            set_user_active_state(user, new_active, actor_user=current_user, reason=reason, bump_session_version=False)
            changes.append('is_active')
        if sensitive_change:
            user.session_version = int(user.session_version or 0) + 1
        if profile_data is not None:
            if user.profile is None:
                user.profile = UserProfile(user_id=user.id)
                db.session.add(user.profile)
            for key, value in profile_data.items():
                if key in PROFILE_FIELDS:
                    setattr(user.profile, key, value)
            changes.append('profile')
        record_admin_action(
            action='user_updated', entity='User', entity_id=user.id,
            reason=reason, details={'changes': changes},
        )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Administrative user update failed (%s)', type(exc).__name__)
        return jsonify({'success': False, 'error': 'Unable to update user'}), 500

    if new_role != old_role:
        notify_role_changed(user, old_role, new_role, actor=current_user)
    try:
        from app.realtime.events import emit_admin_event, emit_admin_user_banned_cascade, emit_auth_role_changed
        if 'is_active' in changes:
            emit_admin_user_banned_cascade(user, is_active=bool(user.is_active), reason='api_update', actor_id=current_user.id)
        else:
            emit_admin_event(
                'admin.user_updated',
                entity_kind='user',
                entity_id=user.id,
                payload={'user_id': user.id, 'username': user.username, 'role': user.role, 'is_active': bool(user.is_active), 'changes': changes},
                actor_id=current_user.id,
            )
        if new_role != old_role:
            emit_auth_role_changed(user.id, old_role=old_role, new_role=new_role, actor_id=current_user.id)
    except Exception as exc:
        logger.debug('BooStudy Live api_users_update emit skipped: %s', exc)
    return jsonify({'success': True, 'message': 'User updated successfully'}), 200


@admin_bp.route('/api/users/<int:user_id>/reset-password', methods=['POST'])
@require_permission('user.reset_password')
def api_users_reset_password(user_id):
    user = User.query.get_or_404(user_id)
    if is_reserved_creator(user):
        return jsonify({'success': False, 'error': 'The reserved creator account is protected'}), 403
    data = _json_object()
    reason = _reason(data or {})
    if reason is None:
        return jsonify({'success': False, 'error': 'A valid reason is required'}), 400
    if not user.is_active or not user.email:
        return jsonify({'success': False, 'error': 'An active account with a recovery email is required'}), 409

    try:
        user.must_change_password = True
        user.session_version = int(user.session_version or 0) + 1
        record_admin_action(
            action='password_reset_requested', entity='User', entity_id=user.id,
            reason=reason, details={'recovery_delivery': 'pending'},
        )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Administrative password reset preparation failed (%s)', type(exc).__name__)
        return jsonify({'success': False, 'error': 'Unable to prepare password reset'}), 500

    recovery_sent = _send_password_reset_link(user)
    record_admin_action(
        action='password_reset_delivery', entity='User', entity_id=user.id,
        reason=reason, status='success' if recovery_sent else 'pending',
        details={'recovery_email_sent': recovery_sent},
    )
    db.session.commit()
    return jsonify({
        'success': True,
        'recovery_email_sent': recovery_sent,
        'message': 'Recovery link sent' if recovery_sent else 'Recovery link was not sent; retry or ask the user to request recovery',
    }), 200


@admin_bp.route('/api/users/<int:user_id>/activate', methods=['POST'])
@require_permission('user.manage_status')
def api_users_activate(user_id):
    user = User.query.get_or_404(user_id)
    if is_reserved_creator(user):
        return jsonify({'success': False, 'error': 'The reserved creator account is protected'}), 403
    data = _json_object()
    if data is None:
        return jsonify({'success': False, 'error': 'A JSON object is required'}), 400
    is_active = _parse_bool(data.get('is_active', True))
    reason = _reason(data)
    if is_active is None:
        return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
    if is_active == bool(user.is_active):
        return jsonify({'success': True, 'is_active': bool(user.is_active)}), 200
    if reason is None:
        return jsonify({'success': False, 'error': 'A valid reason is required'}), 400
    if not is_active and 'creator' in user.roles() and _last_active_creator(user):
        return jsonify({'success': False, 'error': 'The last active creator cannot be deactivated'}), 409
    if current_user.id == user.id and not is_active:
        return jsonify({'success': False, 'error': 'You cannot deactivate your own account'}), 403

    from app.utils.user_lifecycle import set_user_active_state
    lifecycle_summary = set_user_active_state(user, is_active, actor_user=current_user, reason=reason, bump_session_version=True)
    try:
        record_admin_action(
            action='user_status_changed', entity='User', entity_id=user.id,
            reason=reason, details={'is_active': is_active, 'sessions_revoked': True, 'cascade': lifecycle_summary},
        )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Administrative status update failed (%s)', type(exc).__name__)
        return jsonify({'success': False, 'error': 'Unable to update user status'}), 500

    try:
        from app.realtime.events import emit_admin_user_banned_cascade
        emit_admin_user_banned_cascade(user, is_active=bool(is_active), reason='api_activate', actor_id=current_user.id)
    except Exception as exc:
        logger.debug('BooStudy Live api_users_activate emit skipped: %s', exc)
    action = 'activated' if is_active else 'deactivated'
    return jsonify({'success': True, 'message': f'User {action} successfully', 'is_active': bool(user.is_active)}), 200


@admin_bp.route('/api/teachers', methods=['GET'])
@require_permission('teacher.view_list')
def api_teachers_list():
    try:
        page = max(1, int(request.args.get('page', '1')))
        per_page = min(100, max(1, int(request.args.get('per_page', '50'))))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid pagination'}), 400
    search = (request.args.get('search') or '').strip()
    subject = (request.args.get('subject') or '').strip()
    if len(search) > 100 or len(subject) > 100:
        return jsonify({'success': False, 'error': 'Search and subject filters must be 100 characters or fewer'}), 400
    is_active = None
    if 'is_active' in request.args:
        is_active = _parse_bool(request.args.get('is_active'))
        if is_active is None:
            return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
    sort_by = request.args.get('sort_by', 'created_at')
    sort_order = request.args.get('sort_order', 'desc').lower()
    sort_columns = {
        'created_at': User.created_at,
        'last_login': User.last_login,
        'username': User.username,
        'id': User.id,
    }
    if sort_by not in sort_columns or sort_order not in {'asc', 'desc'}:
        return jsonify({'success': False, 'error': 'Unsupported teacher sort'}), 400

    include_name = has_permission(current_user, 'user.view_details')
    teacher_role_user_ids = db.session.query(UserRole.user_id).filter(
        UserRole.role.in_({'teacher', 'tutor'})
    )
    from app.utils.qa_visibility import apply_user_qa_filter
    query = apply_user_qa_filter(User.query, actor=current_user).filter(
        or_(User.role.in_({'teacher', 'tutor'}), User.id.in_(teacher_role_user_ids))
    )
    if search:
        escaped_search = search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        pattern = f'%{escaped_search}%'
        search_filters = [User.username.ilike(pattern, escape='\\')]
        if search.isdecimal():
            search_filters.append(User.id == int(search))
        if include_name:
            profile_user_ids = db.session.query(UserProfile.user_id).filter(
                or_(
                    UserProfile.first_name.ilike(pattern, escape='\\'),
                    UserProfile.last_name.ilike(pattern, escape='\\'),
                )
            )
            search_filters.append(User.id.in_(profile_user_ids))
        query = query.filter(or_(*search_filters))
    if is_active is not None:
        query = query.filter(User.is_active.is_(is_active))
    if subject:
        matching_teacher_ids = db.session.query(Enrollment.tutor_id).filter(
            Enrollment.status == 'active',
            func.lower(Enrollment.subject) == subject.lower(),
        )
        query = query.filter(User.id.in_(matching_teacher_ids))
    total = query.with_entities(User.id).order_by(None).count()
    sort_column = sort_columns[sort_by]
    primary_sort = sort_column.asc() if sort_order == 'asc' else sort_column.desc()
    ordering = [primary_sort]
    if sort_by != 'id':
        ordering.append(User.id.desc())
    teachers = query.order_by(*ordering).offset((page - 1) * per_page).limit(per_page).all()
    teacher_ids = [teacher.id for teacher in teachers]
    active_subject_rows = db.session.query(Enrollment.tutor_id, Enrollment.subject).filter(
        Enrollment.status == 'active',
        Enrollment.tutor_id.in_(teacher_ids),
    ).distinct().order_by(Enrollment.subject.asc()).all() if teacher_ids else []
    subjects_by_teacher = {}
    for teacher_id, active_subject in active_subject_rows:
        subjects_by_teacher.setdefault(teacher_id, []).append(active_subject)
    active_student_rows = db.session.query(
        Enrollment.tutor_id,
        func.count(func.distinct(Enrollment.student_id)),
    ).filter(
        Enrollment.status == 'active',
        Enrollment.tutor_id.in_(teacher_ids),
    ).group_by(Enrollment.tutor_id).all() if teacher_ids else []
    active_students_by_teacher = dict(active_student_rows)
    lesson_status_rows = db.session.query(
        Lesson.teacher_id,
        Lesson.status,
        func.count(Lesson.lesson_id),
    ).filter(
        Lesson.teacher_id.in_(teacher_ids),
        Lesson.status.in_({'completed', 'planned', 'scheduled', 'in_progress'}),
    ).group_by(Lesson.teacher_id, Lesson.status).all() if teacher_ids else []
    lesson_counts_by_teacher = {}
    for teacher_id, lesson_status, lesson_count in lesson_status_rows:
        lesson_counts_by_teacher.setdefault(teacher_id, {})[lesson_status] = lesson_count
    return jsonify({
        'success': True,
        'teachers': [{
            'id': teacher.id,
            'username': teacher.username,
            'roles': sorted(set(teacher.roles()).intersection({'teacher', 'tutor'})),
            'is_active': bool(teacher.is_active),
            'created_at': teacher.created_at.isoformat() if teacher.created_at else None,
            'last_login': teacher.last_login.isoformat() if teacher.last_login else None,
            'display_name': (
                f"{teacher.profile.first_name or ''} {teacher.profile.last_name or ''}".strip()
                if include_name and teacher.profile else None
            ),
            'subjects': subjects_by_teacher.get(teacher.id, []),
            'active_student_count': active_students_by_teacher.get(teacher.id, 0),
            'completed_lesson_count': lesson_counts_by_teacher.get(teacher.id, {}).get('completed', 0),
            'planned_lesson_count': sum(
                lesson_counts_by_teacher.get(teacher.id, {}).get(status, 0)
                for status in ('planned', 'scheduled')
            ),
            'in_progress_lesson_count': lesson_counts_by_teacher.get(teacher.id, {}).get('in_progress', 0),
        } for teacher in teachers],
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': (total + per_page - 1) // per_page,
    }), 200


@admin_bp.route('/api/teachers/<int:user_id>/access', methods=['POST'])
@require_permission('teacher.manage_access')
def api_teacher_access_update(user_id):
    teacher = User.query.get_or_404(user_id)
    if not set(teacher.roles()).intersection({'teacher', 'tutor'}):
        return jsonify({'success': False, 'error': 'Teacher account not found'}), 404
    if is_reserved_creator(teacher):
        return jsonify({'success': False, 'error': 'The reserved creator account is protected'}), 403
    data = _json_object()
    if data is None:
        return jsonify({'success': False, 'error': 'A JSON object is required'}), 400
    is_active = _parse_bool(data.get('is_active'))
    reason = _reason(data)
    if is_active is None:
        return jsonify({'success': False, 'error': 'is_active must be true or false'}), 400
    if reason is None:
        return jsonify({'success': False, 'error': 'A valid reason is required'}), 400
    if current_user.id == teacher.id and not is_active:
        return jsonify({'success': False, 'error': 'You cannot deactivate your own account'}), 403
    changed = is_active != bool(teacher.is_active)
    if changed:
        teacher.is_active = is_active
        teacher.session_version = int(teacher.session_version or 0) + 1
        try:
            record_admin_action(
                action='teacher_access_changed', entity='User', entity_id=teacher.id,
                reason=reason, details={'is_active': is_active, 'sessions_revoked': True},
            )
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logger.error('Teacher access update failed (%s)', type(exc).__name__)
            return jsonify({'success': False, 'error': 'Unable to update teacher access'}), 500
    return jsonify({'success': True, 'user_id': teacher.id, 'is_active': bool(teacher.is_active)}), 200
