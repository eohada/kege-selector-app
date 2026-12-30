from __future__ import annotations

import logging

from flask import request, jsonify, redirect, url_for, flash
from flask_login import login_required, current_user

from app.notifications import notifications_bp
from app.models import db, UserNotification
from core.audit_logger import audit_logger

logger = logging.getLogger(__name__)


@notifications_bp.route('/notifications')
@login_required
def notifications_list():
    """Retired web notification centre kept only for old bookmarks."""
    return redirect(url_for('main.dashboard'))


@notifications_bp.route('/notifications/unread-count')
@login_required
def notifications_unread_count():
    cnt = UserNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'success': True, 'unread_count': cnt})


@notifications_bp.route('/notifications/recent')
@login_required
def notifications_recent():
    """Recent in-app notifications for the live header bell popover."""
    try:
        limit = min(max(int(request.args.get('limit', 12) or 12), 1), 30)
    except (TypeError, ValueError):
        limit = 12
    items = (
        UserNotification.query
        .filter_by(user_id=current_user.id)
        .order_by(UserNotification.created_at.desc(), UserNotification.notification_id.desc())
        .limit(limit)
        .all()
    )
    unread_count = UserNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({
        'success': True,
        'unread_count': int(unread_count or 0),
        'items': [
            {
                'id': n.notification_id,
                'kind': n.kind or 'generic',
                'title': n.title or '',
                'body': n.body or '',
                'link_url': n.link_url or '',
                'is_read': bool(n.is_read),
                'created_at': (n.created_at.isoformat() if n.created_at else ''),
            }
            for n in items
        ],
    })


@notifications_bp.route('/notifications/<int:notification_id>/read', methods=['POST'])
@login_required
def notification_mark_read(notification_id: int):
    n = UserNotification.query.filter_by(notification_id=notification_id, user_id=current_user.id).first()
    if not n:
        return jsonify({'success': False, 'error': 'Not found'}), 404
    n.is_read = True
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='notification_mark_read', entity='UserNotification', entity_id=notification_id, error=str(e))
        return jsonify({'success': False, 'error': 'DB error'}), 500

    try:
        audit_logger.log(
            action='notification_mark_read',
            entity='UserNotification',
            entity_id=notification_id,
            status='success',
        )
    except Exception:
        pass
    unread_count = UserNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'success': True, 'unread_count': int(unread_count or 0)})


def _wants_json_response() -> bool:
    xrw = (request.headers.get('X-Requested-With') or '').lower()
    accept = (request.headers.get('Accept') or '').lower()
    return xrw == 'xmlhttprequest' or request.is_json or ('application/json' in accept and 'text/html' not in accept)


@notifications_bp.route('/notifications/read-all', methods=['POST'])
@login_required
def notifications_mark_all_read():
    try:
        updated = UserNotification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
        db.session.commit()
        try:
            audit_logger.log(
                action='notifications_mark_all_read',
                entity='UserNotification',
                status='success',
                metadata={'updated': int(updated or 0)},
            )
        except Exception:
            pass
    except Exception as e:
        db.session.rollback()
        logger.error(f"Failed to mark all notifications read: {e}", exc_info=True)
        audit_logger.log_error(action='notifications_mark_all_read', entity='UserNotification', error=str(e))
        if _wants_json_response():
            return jsonify({'success': False, 'error': 'DB error'}), 500
        flash('Не удалось отметить уведомления прочитанными.', 'danger')
        return redirect(url_for('main.dashboard'))

    if _wants_json_response():
        return jsonify({'success': True, 'updated': int(updated or 0), 'unread_count': 0})
    flash('Уведомления отмечены как прочитанные.', 'success')
    return redirect(url_for('main.dashboard'))
