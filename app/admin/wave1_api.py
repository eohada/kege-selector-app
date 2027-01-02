"""Wave 1 functional upgrade endpoints for BooStudy Control Center v3.14.0.

Covers:
  - /admin/users: bulk actions, CSV export, rich inspector summary, toggle-active, reset-password
  - /admin/permissions: bulk category/copy updates, change history
  - /admin/qa: interactive test-case runner CRUD (detail, status, edit, duplicate, delete)
  - /admin/telegram-links: toggle notifications, direct/test message, retry failed delivery
"""
from __future__ import annotations

import csv
import html
import io
import json
import logging
import secrets
import string
from datetime import datetime, timezone

from flask import Response, jsonify, request
from flask_login import current_user, login_required

from app.admin import admin_bp
from app.models import (
    AuditLog,
    FamilyTie,
    Lesson,
    RolePermission,
    Student,
    TariffPlan,
    TelegramDelivery,
    User,
    UserProfile,
    UserRole,
    UserSubscription,
    db,
)
from core.audit_logger import audit_logger
from core.db_models import TestCase, TestStep

logger = logging.getLogger(__name__)

EDITABLE_ROLES = {
    'chief_admin', 'chief_tester', 'content_maker', 'tutor',
    'designer', 'tester', 'student', 'parent',
}
PROTECTED_ROLES = {'creator', 'admin'}
VALID_TC_STATUSES = {'DRAFT', 'ACTIVE', 'PASSED', 'FAILED'}


def _require_admin():
    if not (current_user.is_authenticated and (current_user.is_admin() or current_user.is_creator())):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    return None


def _is_creator_user(user: User | None) -> bool:
    if not user:
        return False
    return str(getattr(user, 'role', '') or '').lower() == 'creator'


def _gen_temp_password(length: int = 12) -> str:
    alphabet_low = string.ascii_lowercase
    alphabet_up = string.ascii_uppercase
    alphabet_dig = string.digits
    chars = [
        secrets.choice(alphabet_up),
        secrets.choice(alphabet_low),
        secrets.choice(alphabet_dig),
        secrets.choice(alphabet_dig),
    ]
    pool = alphabet_low + alphabet_up + alphabet_dig
    chars.extend(secrets.choice(pool) for _ in range(max(0, length - len(chars))))
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def _fmt_dt(dt) -> str:
    if not dt:
        return '—'
    try:
        return dt.strftime('%d.%m.%Y %H:%M')
    except Exception:
        return str(dt)


def _safe_user_full_name(u: User, prof: UserProfile | None = None) -> str:
    if prof:
        parts = [p for p in [getattr(prof, 'first_name', None), getattr(prof, 'last_name', None)] if p]
        if parts:
            return ' '.join(parts)
    return getattr(u, 'full_name', None) or u.username or f'User #{u.id}'


def _parse_int_list(raw) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    seen = set()
    for item in raw:
        try:
            val = int(item)
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in seen:
            seen.add(val)
            out.append(val)
    return out


# ===========================================================================
# 1. USERS — CSV EXPORT, BULK ACTIONS, SUMMARY, TOGGLE ACTIVE, RESET PASSWORD
# ===========================================================================

@admin_bp.route('/admin/users/export.csv', methods=['GET'])
@login_required
def admin_users_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    from app.utils.qa_visibility import apply_user_qa_filter

    role_filter = (request.args.get('role') or '').strip().lower()
    status_filter = (request.args.get('status') or '').strip().lower()
    q_filter = (request.args.get('q') or '').strip().lower()
    ids_raw = (request.args.get('ids') or '').strip()

    query = apply_user_qa_filter(User.query, actor=current_user)
    if ids_raw:
        id_list = []
        for token in ids_raw.split(','):
            token = token.strip()
            if token.isdigit():
                id_list.append(int(token))
        if id_list:
            query = query.filter(User.id.in_(id_list))

    users = query.order_by(User.id.asc()).all()
    user_ids = [u.id for u in users]
    profiles = (
        {p.user_id: p for p in UserProfile.query.filter(UserProfile.user_id.in_(user_ids)).all()}
        if user_ids else {}
    )

    def _matches_role_group(actual: str, grp: str) -> bool:
        if not grp or grp == 'all':
            return True
        if grp == 'teacher':
            return actual in {'teacher', 'tutor'}
        if grp == 'admin':
            return actual in {'admin', 'creator'}
        if grp == 'tester':
            return actual in {'tester', 'chief_tester'}
        if grp == 'content_maker':
            return actual in {'content_maker', 'designer'}
        return actual == grp

    buf = io.StringIO()
    buf.write('\ufeff')  # UTF-8 BOM for Excel
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(['id', 'username', 'name', 'role', 'status', 'email', 'telegram', 'created_at'])

    exported = 0
    for u in users:
        role_l = str(u.role or '').lower()
        is_act = True if getattr(u, 'is_active', True) is None else bool(u.is_active)
        if not _matches_role_group(role_l, role_filter):
            continue
        if status_filter == 'active' and not is_act:
            continue
        if status_filter == 'blocked' and is_act:
            continue
        prof = profiles.get(u.id)
        name = _safe_user_full_name(u, prof)
        if q_filter:
            hay = f"{name} {u.username or ''} {u.email or ''} {u.id}".lower()
            if q_filter not in hay:
                continue
        tg_str = ''
        if prof and prof.telegram_chat_id:
            clean_tg = str(prof.telegram_id or '').lstrip('@').strip()
            tg_str = f"@{clean_tg}" if clean_tg else str(prof.telegram_chat_id)
        writer.writerow([
            u.id,
            u.username or '',
            name,
            u.role or '',
            'active' if is_act else 'blocked',
            u.email or '',
            tg_str,
            u.created_at.strftime('%Y-%m-%d %H:%M') if u.created_at else '',
        ])
        exported += 1

    audit_logger.log(
        action='export_users_csv',
        entity='User',
        status='success',
        metadata={'exported': exported, 'role': role_filter, 'status': status_filter},
    )
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="boostudy_users_{stamp}.csv"'},
    )


@admin_bp.route('/admin/users/bulk', methods=['POST'])
@login_required
def admin_users_bulk():
    denied = _require_admin()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    action = str(data.get('action') or '').strip().lower()
    user_ids = _parse_int_list(data.get('user_ids'))

    if action not in {'block', 'unblock', 'delete'}:
        return jsonify({'ok': False, 'success': False, 'message': 'Недопустимое действие'}), 400
    if not user_ids:
        return jsonify({'ok': False, 'success': False, 'message': 'Не выбраны пользователи'}), 400
    if len(user_ids) > 200:
        return jsonify({'ok': False, 'success': False, 'message': 'Максимум 200 пользователей за раз'}), 400

    targets = User.query.filter(User.id.in_(user_ids)).all()
    affected_ids: list[int] = []
    skipped_protected: list[int] = []

    try:
        for u in targets:
            if u.id == current_user.id or _is_creator_user(u):
                skipped_protected.append(u.id)
                continue
            if action in {'block', 'delete'} and getattr(u, 'is_qa_pool', False) and str(u.username or '').startswith('qa_pool_'):
                skipped_protected.append(u.id)
                continue
            if action == 'block':
                from app.utils.user_lifecycle import set_user_active_state
                set_user_active_state(u, False, actor_user=current_user, reason='bulk_block', bump_session_version=True)
                affected_ids.append(u.id)
            elif action == 'unblock':
                from app.utils.user_lifecycle import set_user_active_state
                set_user_active_state(u, True, actor_user=current_user, reason='bulk_unblock', bump_session_version=False)
                affected_ids.append(u.id)
            elif action == 'delete':
                # Cleanly delete user via cascade-safe helper
                try:
                    UserRole.query.filter_by(user_id=u.id).delete()
                    UserProfile.query.filter_by(user_id=u.id).delete()
                    FamilyTie.query.filter((FamilyTie.parent_id == u.id) | (FamilyTie.student_id == u.id)).delete()
                    UserSubscription.query.filter_by(user_id=u.id).delete()
                    st = Student.query.filter_by(user_id=u.id).first()
                    if st:
                        st.user_id = None
                    db.session.delete(u)
                    db.session.flush()
                    affected_ids.append(u.id)
                except Exception as del_err:
                    db.session.rollback()
                    logger.warning('Bulk delete failed for user_id=%s: %s', u.id, del_err)
                    return jsonify({
                        'ok': False,
                        'success': False,
                        'message': f'Не удалось удалить пользователя #{u.id} (есть связанные данные). Используйте блокировку.',
                    }), 409

        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Bulk user action error: %s', exc, exc_info=True)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка выполнения массового действия'}), 500

    try:
        from app.realtime.events import emit_admin_event, emit_admin_user_banned_cascade, emit_auth_force_logout
        if action == 'block':
            for u in targets:
                if u.id in affected_ids:
                    emit_admin_user_banned_cascade(u, is_active=False, reason='bulk_block', actor_id=current_user.id)
        elif action == 'unblock':
            for u in targets:
                if u.id in affected_ids:
                    emit_admin_user_banned_cascade(u, is_active=True, reason='bulk_unblock', actor_id=current_user.id)
        elif action == 'delete':
            for uid in affected_ids:
                emit_auth_force_logout(uid, reason='deleted', message='Аккаунт удалён', actor_id=current_user.id)
                emit_admin_event('admin.user_deleted', entity_kind='user', entity_id=uid, payload={'user_id': uid}, actor_id=current_user.id)
    except Exception as exc:
        logger.debug('BooStudy Live bulk user emit skipped: %s', exc)

    audit_logger.log(
        action=f'users_bulk_{action}',
        entity='User',
        status='success',
        metadata={'affected_ids': affected_ids, 'skipped_protected': skipped_protected},
    )
    label_map = {
        'block': 'Заблокировано',
        'unblock': 'Разблокировано',
        'delete': 'Удалено',
    }
    msg = f"{label_map[action]}: {len(affected_ids)}"
    if skipped_protected:
        msg += f" · защищено и пропущено: {len(skipped_protected)}"
    return jsonify({
        'ok': True,
        'success': True,
        'action': action,
        'affected': len(affected_ids),
        'affected_ids': affected_ids,
        'skipped_protected': skipped_protected,
        'message': msg,
    })


@admin_bp.route('/admin/users/<int:user_id>/toggle-active', methods=['POST'])
@login_required
def admin_user_toggle_active(user_id: int):
    denied = _require_admin()
    if denied:
        return denied

    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'ok': False, 'success': False, 'message': 'Пользователь не найден'}), 404
    if user.id == current_user.id:
        return jsonify({'ok': False, 'success': False, 'message': 'Нельзя заблокировать собственный аккаунт'}), 400
    if _is_creator_user(user):
        return jsonify({'ok': False, 'success': False, 'message': 'Аккаунт создателя защищён от блокировки'}), 403

    data = request.get_json(silent=True) or {}
    if isinstance(data.get('is_active'), bool):
        new_active = data['is_active']
    else:
        new_active = not bool(user.is_active)

    try:
        from app.utils.user_lifecycle import set_user_active_state
        set_user_active_state(
            user,
            bool(new_active),
            actor_user=current_user,
            reason='toggle_active',
            bump_session_version=(not new_active),
        )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Toggle active failed for user_id=%s: %s', user_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка сохранения статуса'}), 500

    try:
        from app.realtime.events import emit_admin_user_banned_cascade
        emit_admin_user_banned_cascade(
            user,
            is_active=bool(new_active),
            reason='banned' if not new_active else 'unbanned',
            actor_id=current_user.id,
        )
    except Exception as exc:
        logger.debug('BooStudy Live toggle-active emit skipped: %s', exc)

    audit_logger.log(
        action='user_status_toggle',
        entity='User',
        entity_id=user.id,
        status='success',
        metadata={'is_active': new_active, 'username': user.username},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'user_id': user.id,
        'is_active': new_active,
        'message': 'Аккаунт активирован' if new_active else 'Аккаунт заблокирован',
    })


@admin_bp.route('/admin/users/<int:user_id>/reset-password', methods=['POST'])
@login_required
def admin_user_reset_password(user_id: int):
    denied = _require_admin()
    if denied:
        return denied

    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'ok': False, 'success': False, 'message': 'Пользователь не найден'}), 404
    if _is_creator_user(user) and not current_user.is_creator():
        return jsonify({'ok': False, 'success': False, 'message': 'Сбросить пароль создателя может только создатель'}), 403

    temp_password = _gen_temp_password(12)
    try:
        user.set_password(temp_password)
        user.must_change_password = True
        user.session_version = int(getattr(user, 'session_version', 0) or 0) + 1
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Password reset failed for user_id=%s: %s', user_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка сброса пароля'}), 500

    try:
        from app.realtime.events import emit_admin_event, emit_auth_force_logout
        emit_auth_force_logout(
            user.id,
            reason='password_reset',
            message='Пароль сброшен администратором. Войдите заново.',
            actor_id=current_user.id,
        )
        emit_admin_event(
            'admin.user_updated',
            entity_kind='user',
            entity_id=user.id,
            payload={'user_id': user.id, 'username': user.username, 'password_reset': True},
            actor_id=current_user.id,
        )
    except Exception as exc:
        logger.debug('BooStudy Live reset-password emit skipped: %s', exc)

    audit_logger.log(
        action='user_password_reset',
        entity='User',
        entity_id=user.id,
        status='success',
        metadata={'target_username': user.username, 'must_change_password': True},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'user_id': user.id,
        'username': user.username,
        'temp_password': temp_password,
        'message': 'Временный пароль сгенерирован. Скопируйте его — повторно он не показывается.',
    })


@admin_bp.route('/admin/users/<int:user_id>/summary', methods=['GET'])
@login_required
def admin_user_summary(user_id: int):
    denied = _require_admin()
    if denied:
        return denied

    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'ok': False, 'message': 'Пользователь не найден'}), 404

    prof = UserProfile.query.filter_by(user_id=user.id).first()
    student = Student.query.filter_by(user_id=user.id).first()

    # Subscriptions & lessons balance
    subs = (
        UserSubscription.query.filter_by(user_id=user.id)
        .order_by(UserSubscription.subscription_id.desc())
        .limit(10)
        .all()
    )
    plan_ids = [s.plan_id for s in subs if s.plan_id]
    plans_map = (
        {p.plan_id: p.title for p in TariffPlan.query.filter(TariffPlan.plan_id.in_(plan_ids)).all()}
        if plan_ids else {}
    )
    active_subs = []
    lessons_remaining_total = 0
    for s in subs:
        if s.status == 'active':
            lessons_remaining_total += int(s.lessons_remaining or 0)
            active_subs.append({
                'subscription_id': s.subscription_id,
                'title': plans_map.get(s.plan_id) or 'Индивидуальный доступ',
                'lessons_remaining': int(s.lessons_remaining or 0),
                'ends_at': s.ends_at.strftime('%d.%m.%Y') if s.ends_at else 'Бессрочно',
            })

    # Lessons count (canonical: completed lessons count matches teacher view)
    lessons_count = 0
    lessons_total_count = 0
    if student:
        lessons_count = Lesson.query.filter_by(student_id=student.student_id, status='completed').count()
        lessons_total_count = Lesson.query.filter_by(student_id=student.student_id).count()
    elif str(user.role or '').lower() in {'teacher', 'tutor'}:
        lessons_count = Lesson.query.filter_by(teacher_id=user.id, status='completed').count()
        lessons_total_count = Lesson.query.filter_by(teacher_id=user.id).count()
    student_lessons_balance = int(student.lessons_balance or 0) if student else None
    canonical_lessons_balance = student_lessons_balance if student_lessons_balance is not None else lessons_remaining_total
    clean_tg_username = str(prof.telegram_id or '').lstrip('@').strip() if prof else ''

    # Family ties
    parent_ties = FamilyTie.query.filter_by(student_id=user.id).all()
    child_ties = FamilyTie.query.filter_by(parent_id=user.id).all()
    rel_ids = list({t.parent_id for t in parent_ties} | {t.student_id for t in child_ties})
    rel_users = {u.id: u for u in User.query.filter(User.id.in_(rel_ids)).all()} if rel_ids else {}
    parents = [
        {'id': t.parent_id, 'username': rel_users[t.parent_id].username, 'confirmed': bool(t.is_confirmed)}
        for t in parent_ties if t.parent_id in rel_users
    ]
    children = [
        {'id': t.student_id, 'username': rel_users[t.student_id].username, 'confirmed': bool(t.is_confirmed)}
        for t in child_ties if t.student_id in rel_users
    ]

    # Last 5 audit events for this user (either actor or target entity)
    audit_rows = (
        AuditLog.query.filter(
            (AuditLog.user_id == user.id)
            | ((AuditLog.entity == 'User') & (AuditLog.entity_id == user.id))
        )
        .order_by(AuditLog.id.desc())
        .limit(5)
        .all()
    )
    audit_events = [
        {
            'id': a.id,
            'action': a.action,
            'entity': a.entity or '—',
            'status': str(a.status or 'SUCCESS').upper(),
            'when': _fmt_dt(a.timestamp),
        }
        for a in audit_rows
    ]

    # Extra roles
    extra_roles = [r.role for r in UserRole.query.filter_by(user_id=user.id).all()]

    is_protected = user.id == current_user.id or _is_creator_user(user)
    return jsonify({
        'ok': True,
        'user': {
            'id': user.id,
            'username': user.username,
            'full_name': _safe_user_full_name(user, prof),
            'email': user.email or '',
            'role': user.role,
            'extra_roles': extra_roles,
            'is_active': bool(user.is_active),
            'created_at': _fmt_dt(user.created_at),
            'last_login': _fmt_dt(user.last_login),
            'presence_last_seen_at': _fmt_dt(user.presence_last_seen_at),
            'must_change_password': bool(getattr(user, 'must_change_password', False)),
        },
        'telegram': {
            'linked': bool(prof and prof.telegram_chat_id),
            'chat_id': prof.telegram_chat_id if prof else None,
            'username': clean_tg_username,
            'notifications_enabled': bool(prof.telegram_notifications_enabled) if prof else False,
        },
        'subscriptions': {
            'active_count': len(active_subs),
            'lessons_remaining_total': lessons_remaining_total,
            'student_lessons_balance': student_lessons_balance,
            'lessons_balance': canonical_lessons_balance,
            'items': active_subs,
        },
        'lessons_count': lessons_count,
        'lessons_total_count': lessons_total_count,
        'family': {'parents': parents, 'children': children},
        'audit_events': audit_events,
        'permissions': {
            'can_modify': not is_protected,
            'can_reset_password': (not _is_creator_user(user)) or current_user.is_creator(),
            'can_impersonate': user.id != current_user.id and (not _is_creator_user(user) or current_user.is_creator()),
        },
    })


# ===========================================================================
# 2. PERMISSIONS — BULK CATEGORY / COPY + CHANGE HISTORY
# ===========================================================================

@admin_bp.route('/admin/permissions/bulk', methods=['POST'])
@login_required
def admin_permissions_bulk():
    denied = _require_admin()
    if denied:
        return denied

    from app.auth.permissions import ALL_PERMISSIONS, DEFAULT_ROLE_PERMISSIONS

    data = request.get_json(silent=True) or {}
    mode = str(data.get('mode') or '').strip().lower()

    try:
        if mode == 'category':
            role = str(data.get('role') or '').strip().lower()
            category = str(data.get('category') or '').strip()
            enabled = data.get('enabled')
            if role not in EDITABLE_ROLES or not isinstance(enabled, bool):
                return jsonify({'ok': False, 'success': False, 'message': 'Некорректные параметры роли или статуса'}), 400
            keys = [k for k, meta in ALL_PERMISSIONS.items() if (meta.get('category') or 'other') == category]
            if not keys:
                return jsonify({'ok': False, 'success': False, 'message': 'Категория не найдена'}), 404

            existing = {
                r.permission_name: r
                for r in RolePermission.query.filter(
                    RolePermission.role == role,
                    RolePermission.permission_name.in_(keys),
                ).all()
            }
            changed = 0
            for k in keys:
                row = existing.get(k)
                if row is None:
                    db.session.add(RolePermission(role=role, permission_name=k, is_enabled=enabled))
                    changed += 1
                elif bool(row.is_enabled) != enabled:
                    row.is_enabled = enabled
                    changed += 1
            db.session.commit()
            audit_logger.log(
                action='bulk_permission_category',
                entity='RolePermission',
                status='success',
                metadata={'role': role, 'category': category, 'enabled': enabled, 'changed': changed},
            )
            return jsonify({
                'ok': True,
                'success': True,
                'mode': 'category',
                'role': role,
                'category': category,
                'enabled': enabled,
                'keys': keys,
                'changed': changed,
                'message': f'Категория «{category}» для {role}: {"включена" if enabled else "снята"} ({len(keys)} прав)',
            })

        if mode == 'copy':
            source_role = str(data.get('source_role') or '').strip().lower()
            target_role = str(data.get('target_role') or '').strip().lower()
            if source_role not in (EDITABLE_ROLES | PROTECTED_ROLES):
                return jsonify({'ok': False, 'success': False, 'message': 'Некорректная исходная роль'}), 400
            if target_role not in EDITABLE_ROLES:
                return jsonify({'ok': False, 'success': False, 'message': 'Нельзя перезаписать защищённую системную роль'}), 400
            if source_role == target_role:
                return jsonify({'ok': False, 'success': False, 'message': 'Выберите разные роли'}), 400

            src_rows = {r.permission_name: bool(r.is_enabled) for r in RolePermission.query.filter_by(role=source_role).all()}
            src_defaults = set(DEFAULT_ROLE_PERMISSIONS.get(source_role, []))
            dst_rows = {r.permission_name: r for r in RolePermission.query.filter_by(role=target_role).all()}

            added = 0
            removed = 0
            state_map: dict[str, bool] = {}
            for k in ALL_PERMISSIONS.keys():
                desired = src_rows[k] if k in src_rows else (k in src_defaults)
                state_map[k] = desired
                row = dst_rows.get(k)
                if row is None:
                    db.session.add(RolePermission(role=target_role, permission_name=k, is_enabled=desired))
                    if desired:
                        added += 1
                elif bool(row.is_enabled) != desired:
                    if desired:
                        added += 1
                    else:
                        removed += 1
                    row.is_enabled = desired
            db.session.commit()
            audit_logger.log(
                action='bulk_permission_copy',
                entity='RolePermission',
                status='success',
                metadata={'source_role': source_role, 'target_role': target_role, 'added': added, 'removed': removed},
            )
            return jsonify({
                'ok': True,
                'success': True,
                'mode': 'copy',
                'source_role': source_role,
                'target_role': target_role,
                'added': added,
                'removed': removed,
                'permissions': state_map,
                'message': f'Права скопированы: {source_role} -> {target_role} (+{added} / -{removed})',
            })

        return jsonify({'ok': False, 'success': False, 'message': 'Неизвестный режим bulk-операции'}), 400
    except Exception as exc:
        db.session.rollback()
        logger.error('Bulk permission error: %s', exc, exc_info=True)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка массового обновления прав'}), 500


@admin_bp.route('/admin/permissions/history', methods=['GET'])
@login_required
def admin_permissions_history():
    denied = _require_admin()
    if denied:
        return denied

    rows = (
        AuditLog.query.filter(
            AuditLog.action.in_(['toggle_permission', 'bulk_permission_category', 'bulk_permission_copy'])
        )
        .order_by(AuditLog.id.desc())
        .limit(40)
        .all()
    )
    actor_ids = [r.user_id for r in rows if r.user_id]
    actors = {u.id: u.username for u in User.query.filter(User.id.in_(actor_ids)).all()} if actor_ids else {}

    items = []
    for r in rows:
        meta = {}
        if r.meta_data:
            try:
                parsed = json.loads(r.meta_data)
                if isinstance(parsed, dict):
                    meta = parsed
            except Exception:
                meta = {}
        items.append({
            'id': r.id,
            'action': r.action,
            'actor': f"@{actors[r.user_id]}" if r.user_id in actors else 'System',
            'when': _fmt_dt(r.timestamp),
            'meta': meta,
        })
    return jsonify({'ok': True, 'items': items})


# ===========================================================================
# 3. QA CENTER / TESTERS — INTERACTIVE TEST CASE RUNNER
# ===========================================================================

def _serialize_test_case(tc: TestCase) -> dict:
    return {
        'id': tc.id,
        'title': tc.title,
        'description': tc.description or '',
        'area': tc.area or 'Общее',
        'status': str(tc.status or 'ACTIVE').upper(),
        'assigned_to_id': tc.assigned_to_id,
        'assigned_to_name': tc.assigned_to.username if tc.assigned_to else '',
        'created_at': _fmt_dt(tc.created_at),
        'updated_at': _fmt_dt(tc.updated_at),
        'steps': [
            {
                'id': s.id,
                'step_number': s.step_number,
                'action_text': s.action_text,
                'expected_result': s.expected_result or '',
                'is_completed': bool(s.is_completed),
            }
            for s in (tc.steps or [])
        ],
    }


@admin_bp.route('/admin/qa/test-cases/<int:tc_id>', methods=['GET'])
@login_required
def admin_qa_test_case_detail(tc_id: int):
    denied = _require_admin()
    if denied:
        return denied
    tc = db.session.get(TestCase, tc_id)
    if not tc:
        return jsonify({'ok': False, 'message': 'Тест-кейс не найден'}), 404
    return jsonify({'ok': True, 'test_case': _serialize_test_case(tc)})


@admin_bp.route('/admin/qa/test-cases/<int:tc_id>/status', methods=['POST'])
@login_required
def admin_qa_test_case_status(tc_id: int):
    denied = _require_admin()
    if denied:
        return denied
    tc = db.session.get(TestCase, tc_id)
    if not tc:
        return jsonify({'ok': False, 'success': False, 'message': 'Тест-кейс не найден'}), 404
    data = request.get_json(silent=True) or {}
    new_status = str(data.get('status') or '').strip().upper()
    if new_status not in VALID_TC_STATUSES:
        return jsonify({'ok': False, 'success': False, 'message': 'Невалидный статус тест-кейса'}), 400
    try:
        tc.status = new_status
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Update TC status error: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка сохранения статуса'}), 500
    audit_logger.log(
        action='update_test_case_status',
        entity='TestCase',
        entity_id=tc.id,
        status='success',
        metadata={'new_status': new_status},
    )
    return jsonify({'ok': True, 'success': True, 'test_case_id': tc.id, 'status': new_status, 'message': f'Кейс #{tc.id}: {new_status}'})


@admin_bp.route('/admin/qa/test-cases/<int:tc_id>/edit', methods=['POST'])
@login_required
def admin_qa_test_case_edit(tc_id: int):
    denied = _require_admin()
    if denied:
        return denied
    tc = db.session.get(TestCase, tc_id)
    if not tc:
        return jsonify({'ok': False, 'success': False, 'message': 'Тест-кейс не найден'}), 404
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    if not title:
        return jsonify({'ok': False, 'success': False, 'message': 'Название обязательно'}), 400
    try:
        tc.title = title[:300]
        if 'area' in data:
            tc.area = str(data.get('area') or 'Общее').strip()[:100] or 'Общее'
        if 'description' in data:
            tc.description = str(data.get('description') or '').strip()
        if 'assigned_to_id' in data:
            aid = data.get('assigned_to_id')
            tc.assigned_to_id = int(aid) if str(aid or '').isdigit() else None
        if isinstance(data.get('steps'), list):
            TestStep.query.filter_by(test_case_id=tc.id).delete()
            for idx, s in enumerate(data['steps'], start=1):
                if isinstance(s, dict):
                    act = str(s.get('action_text') or '').strip()
                    exp = str(s.get('expected_result') or '').strip()
                else:
                    act = str(s).strip()
                    exp = ''
                if act:
                    db.session.add(TestStep(test_case_id=tc.id, step_number=idx, action_text=act, expected_result=exp))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Edit TC error: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка сохранения кейса'}), 500
    audit_logger.log(action='edit_test_case', entity='TestCase', entity_id=tc.id, status='success', metadata={'title': tc.title})
    return jsonify({'ok': True, 'success': True, 'test_case': _serialize_test_case(tc), 'message': f'Тест-кейс #{tc.id} обновлён'})


@admin_bp.route('/admin/qa/test-cases/<int:tc_id>/duplicate', methods=['POST'])
@login_required
def admin_qa_test_case_duplicate(tc_id: int):
    denied = _require_admin()
    if denied:
        return denied
    src = db.session.get(TestCase, tc_id)
    if not src:
        return jsonify({'ok': False, 'success': False, 'message': 'Тест-кейс не найден'}), 404
    try:
        copy_tc = TestCase(
            title=f"{src.title} (копия)"[:300],
            description=src.description,
            area=src.area,
            assigned_to_id=src.assigned_to_id,
            created_by_id=current_user.id,
            status='ACTIVE',
        )
        db.session.add(copy_tc)
        db.session.flush()
        for idx, s in enumerate(src.steps or [], start=1):
            db.session.add(TestStep(
                test_case_id=copy_tc.id,
                step_number=idx,
                action_text=s.action_text,
                expected_result=s.expected_result,
                is_completed=False,
            ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Duplicate TC error: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка дублирования кейса'}), 500
    audit_logger.log(action='duplicate_test_case', entity='TestCase', entity_id=copy_tc.id, status='success', metadata={'source_id': tc_id})
    return jsonify({'ok': True, 'success': True, 'test_case': _serialize_test_case(copy_tc), 'message': f'Создана копия #{copy_tc.id}'})


@admin_bp.route('/admin/qa/test-cases/<int:tc_id>/delete', methods=['POST'])
@login_required
def admin_qa_test_case_delete(tc_id: int):
    denied = _require_admin()
    if denied:
        return denied
    tc = db.session.get(TestCase, tc_id)
    if not tc:
        return jsonify({'ok': False, 'success': False, 'message': 'Тест-кейс не найден'}), 404
    title = tc.title
    try:
        db.session.delete(tc)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Delete TC error: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка удаления кейса'}), 500
    audit_logger.log(action='delete_test_case', entity='TestCase', entity_id=tc_id, status='success', metadata={'title': title})
    return jsonify({'ok': True, 'success': True, 'deleted_id': tc_id, 'message': f'Тест-кейс #{tc_id} удалён'})


# ===========================================================================
# 4. TELEGRAM LINKS — TOGGLE, DIRECT SEND, RETRY FAILED DELIVERY
# ===========================================================================

@admin_bp.route('/admin/telegram-links/<int:user_id>/toggle-notifications', methods=['POST'])
@login_required
def admin_telegram_toggle_notifications(user_id: int):
    denied = _require_admin()
    if denied:
        return denied
    prof = UserProfile.query.filter_by(user_id=user_id).first()
    if not prof:
        return jsonify({'ok': False, 'message': 'Профиль пользователя не найден'}), 404
    data = request.get_json(silent=True) or {}
    if isinstance(data.get('enabled'), bool):
        new_val = data['enabled']
    else:
        new_val = not bool(prof.telegram_notifications_enabled)
    try:
        prof.telegram_notifications_enabled = new_val
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('TG toggle notifications failed user_id=%s: %s', user_id, exc)
        return jsonify({'ok': False, 'message': 'Ошибка обновления настройки'}), 500
    audit_logger.log(
        action='telegram_toggle_notifications',
        entity='UserProfile',
        entity_id=user_id,
        status='success',
        metadata={'enabled': new_val},
    )
    return jsonify({
        'ok': True,
        'user_id': user_id,
        'enabled': new_val,
        'message': 'Уведомления включены' if new_val else 'Уведомления выключены',
    })


@admin_bp.route('/admin/telegram-links/<int:user_id>/send-test', methods=['POST'])
@login_required
def admin_telegram_send_test(user_id: int):
    denied = _require_admin()
    if denied:
        return denied
    user = db.session.get(User, user_id)
    prof = UserProfile.query.filter_by(user_id=user_id).first()
    if not user or not prof or not prof.telegram_chat_id:
        return jsonify({'ok': False, 'message': 'У пользователя не привязан Telegram'}), 404

    data = request.get_json(silent=True) or {}
    text = str(data.get('text') or '').strip()
    if not text:
        return jsonify({'ok': False, 'message': 'Введите текст сообщения'}), 400
    if len(text) > 3500:
        return jsonify({'ok': False, 'message': 'Сообщение слишком длинное (максимум 3500 символов)'}), 400

    from app.telegram.notifications import send_telegram_message

    now_utc = datetime.now(timezone.utc)
    dedupe_key = f"admin_direct:{user_id}:{int(now_utc.timestamp() * 1000)}:{secrets.token_hex(4)}"
    delivery = TelegramDelivery(
        user_id=user_id,
        telegram_chat_id=prof.telegram_chat_id,
        kind='admin_direct',
        payload={'text': text, 'sent_by': current_user.id},
        priority='high',
        dedupe_key=dedupe_key,
        status='pending',
        attempt_count=1,
        last_attempt_at=now_utc,
    )
    try:
        resp = send_telegram_message(
            int(prof.telegram_chat_id),
            html.escape(text),
            parse_mode='HTML',
        )
        ok = bool(isinstance(resp, dict) and resp.get('ok'))
        if ok:
            delivery.status = 'sent'
            delivery.sent_at = datetime.now(timezone.utc)
            delivery.last_error = None
        else:
            delivery.status = 'failed'
            delivery.last_error = (
                str(resp.get('description') or f"HTTP {resp.get('error_code')}")
                if isinstance(resp, dict) else 'No response from Telegram API'
            )
        db.session.add(delivery)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Admin TG direct send error user_id=%s: %s', user_id, exc)
        return jsonify({'ok': False, 'message': 'Ошибка отправки сообщения'}), 500

    audit_logger.log(
        action='telegram_admin_direct_send',
        entity='TelegramDelivery',
        entity_id=delivery.delivery_id,
        status='success' if ok else 'error',
        metadata={'target_user_id': user_id, 'chat_id': int(prof.telegram_chat_id), 'error': delivery.last_error},
    )
    if ok:
        return jsonify({
            'ok': True,
            'delivery_id': delivery.delivery_id,
            'status': 'sent',
            'message': f'Сообщение доставлено @{user.username}',
        })
    return jsonify({
        'ok': False,
        'delivery_id': delivery.delivery_id,
        'status': 'failed',
        'message': f'Не удалось доставить: {delivery.last_error}',
    }), 502


@admin_bp.route('/admin/telegram-links/deliveries/<int:delivery_id>/retry', methods=['POST'])
@login_required
def admin_telegram_retry_delivery(delivery_id: int):
    denied = _require_admin()
    if denied:
        return denied

    delivery = db.session.get(TelegramDelivery, delivery_id)
    if not delivery:
        return jsonify({'ok': False, 'message': 'Запись доставки не найдена'}), 404
    if str(delivery.status or '').lower() not in {'failed', 'error', 'retry'}:
        return jsonify({'ok': False, 'message': 'Повторять можно только ошибочные доставки'}), 400
    if not delivery.telegram_chat_id:
        return jsonify({'ok': False, 'message': 'Не указан chat_id получателя'}), 400

    payload_text = str((delivery.payload or {}).get('text') or '').strip()
    if not payload_text:
        return jsonify({'ok': False, 'message': 'Текст уведомления пуст'}), 400

    from app.telegram.notifications import send_telegram_message

    try:
        delivery.attempt_count = int(delivery.attempt_count or 0) + 1
        delivery.last_attempt_at = datetime.now(timezone.utc)
        resp = send_telegram_message(
            int(delivery.telegram_chat_id),
            html.escape(payload_text),
            parse_mode='HTML',
        )
        ok = bool(isinstance(resp, dict) and resp.get('ok'))
        if ok:
            delivery.status = 'sent'
            delivery.sent_at = datetime.now(timezone.utc)
            delivery.last_error = None
        else:
            delivery.status = 'failed'
            delivery.last_error = (
                str(resp.get('description') or f"HTTP {resp.get('error_code')}")
                if isinstance(resp, dict) else 'No response from Telegram API'
            )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Admin TG retry error delivery_id=%s: %s', delivery_id, exc)
        return jsonify({'ok': False, 'message': 'Ошибка повторной отправки'}), 500

    audit_logger.log(
        action='telegram_delivery_retry',
        entity='TelegramDelivery',
        entity_id=delivery.delivery_id,
        status='success' if ok else 'error',
        metadata={'attempts': delivery.attempt_count, 'error': delivery.last_error},
    )
    if ok:
        return jsonify({
            'ok': True,
            'delivery_id': delivery.delivery_id,
            'status': 'sent',
            'attempts': delivery.attempt_count,
            'message': f'Доставка #{delivery.delivery_id} успешно повторена',
        })
    return jsonify({
        'ok': False,
        'delivery_id': delivery.delivery_id,
        'status': 'failed',
        'attempts': delivery.attempt_count,
        'message': f'Повтор не удался: {delivery.last_error}',
    }), 502


# ===========================================================================
# 5. RELEASE UPDATE FEEDBACK ANALYTICS & CSV EXPORT
# ===========================================================================

def _require_creator():
    if not (current_user.is_authenticated and current_user.is_creator()):
        return jsonify({'ok': False, 'success': False, 'message': 'Действие доступно только Создателю'}), 403
    return None


@admin_bp.route('/admin/telegram-links/releases/<int:proposal_id>/feedback', methods=['GET'])
@login_required
def admin_release_feedback_detail(proposal_id: int):
    denied = _require_admin()
    if denied:
        return denied
    from app.telegram.release_feedback import get_release_feedback_stats
    data = get_release_feedback_stats(proposal_id)
    if data['proposal']['status'] == 'unknown' and not data['responses']:
        return jsonify({'ok': False, 'message': 'Релиз не найден'}), 404
    return jsonify({'ok': True, 'can_manage': bool(current_user.is_creator()), **data})


@admin_bp.route('/admin/telegram-links/releases/<int:proposal_id>', methods=['PATCH'])
@login_required
def admin_release_update_edit(proposal_id: int):
    denied = _require_creator()
    if denied:
        return denied
    from app.telegram.release_updates import (
        AUDIENCE_META,
        ReleaseUpdateProposal,
        get_effective_sent_audiences,
    )
    from app.telegram.release_feedback import get_release_feedback_stats

    proposal = db.session.get(ReleaseUpdateProposal, proposal_id)
    if not proposal:
        return jsonify({'ok': False, 'message': 'Релиз не найден'}), 404
    if proposal.status in {'cancelled', 'sending'}:
        return jsonify({'ok': False, 'message': 'Этот релиз нельзя редактировать'}), 409

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        proposal.title = str(data.get('title') or '').strip()[:200]
    if 'silent' in data:
        proposal.silent = bool(data.get('silent'))

    sent_set = set(get_effective_sent_audiences(proposal))
    editable_fields = {
        'students': 'text_students',
        'tutors': 'text_teachers',
        'parents': 'text_parents',
        'admins': 'text_admins',
    }
    updated_labels = []
    for aud_key, field in editable_fields.items():
        if field in data:
            if aud_key in sent_set and proposal.status == 'sent':
                continue
            setattr(proposal, field, str(data.get(field) or '').strip())
            updated_labels.append(AUDIENCE_META[aud_key]['label'])

    db.session.commit()
    try:
        from app.realtime.events import publish_event
        publish_event('admin.release_updated', {'proposal_id': proposal.id, 'version': proposal.version})
    except Exception:
        pass

    fresh = get_release_feedback_stats(proposal.id)
    msg = 'Изменения сохранены'
    if updated_labels:
        msg = f'Сохранено: {", ".join(updated_labels)}'
    return jsonify({'ok': True, 'message': msg, 'can_manage': True, **fresh})


@admin_bp.route('/admin/telegram-links/releases/<int:proposal_id>/send', methods=['POST'])
@login_required
def admin_release_update_send(proposal_id: int):
    denied = _require_creator()
    if denied:
        return denied
    from app.telegram.release_updates import AUDIENCE_META, dispatch_proposal_audiences
    from app.telegram.release_feedback import get_release_feedback_stats

    data = request.get_json(silent=True) or {}
    audiences = data.get('audiences')
    if not isinstance(audiences, list):
        return jsonify({'ok': False, 'message': 'Укажите список ролей для отправки.'}), 400

    res = dispatch_proposal_audiences(
        proposal_id,
        audiences,
        silent=bool(data.get('silent', False)) if 'silent' in data else None,
        send_creator_copy=bool(data.get('send_creator_copy', False)),
    )
    status_code = int(res.pop('status_code', 200 if res.get('ok') else 409))
    if not res.get('ok'):
        return jsonify({'ok': False, 'message': res.get('error') or 'Не удалось отправить релиз', **res}), status_code

    disp_labels = [AUDIENCE_META[a]['label'] for a in res.get('dispatched_audiences', []) if a in AUDIENCE_META]
    fresh = get_release_feedback_stats(proposal_id)
    try:
        from app.realtime.events import publish_event
        publish_event('admin.release_sent', {
            'proposal_id': proposal_id,
            'sent_audiences': res.get('sent_audiences', []),
            'sent_count': res.get('sent_count', 0),
        })
    except Exception:
        pass
    msg = f'Отправлено ({res.get("sent_count", 0)} сообщ.): {", ".join(disp_labels)}'
    return jsonify({'ok': True, 'message': msg, 'can_manage': True, **res, **fresh}), 200


@admin_bp.route('/admin/telegram-links/releases/<int:proposal_id>/feedback.csv', methods=['GET'])
@login_required
def admin_release_feedback_csv(proposal_id: int):
    denied = _require_admin()
    if denied:
        return denied
    from app.telegram.release_feedback import get_release_feedback_stats
    data = get_release_feedback_stats(proposal_id)
    ver = data['proposal']['version'] or str(proposal_id)
    buf = io.StringIO()
    buf.write('\ufeff')
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(['Версия', 'ID пользователя', 'Имя', 'Логин', 'Роль', 'Реакция', 'Оценка (1-5)', 'Комментарий', 'Время'])
    for r in data['responses']:
        writer.writerow([
            ver,
            r.get('user_id') or '',
            r.get('full_name') or '',
            r.get('username') or '',
            r.get('role') or '',
            r.get('emoji_label') or r.get('emoji') or '',
            r.get('rating') if r.get('rating') is not None else '',
            r.get('comment') or '',
            r.get('comment_at') or r.get('updated_at') or '',
        ])
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="release_feedback_v{ver}.csv"'},
    )
