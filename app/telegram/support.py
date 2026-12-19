"""Owner-scoped requests and explicitly public replies in platform support."""
from __future__ import annotations

from core.db_models import PlatformBugReport, PlatformSupportComment, db
from app.telegram import sandbox_scope
from app.telegram.assignment_access import positive_id
from app.telegram.workspace import WorkspaceError, _item, _page
from app.utils.timezone import format_utc_iso_z

CATEGORIES = {
    'lesson': 'Занятие', 'homework': 'Домашнее задание', 'account': 'Профиль и доступ',
    'technical': 'Техническая проблема', 'general': 'Общий вопрос', 'other': 'Другое',
}


def _text(value):
    if not isinstance(value, str) or not 10 <= len(value.strip()) <= 5000:
        raise WorkspaceError('invalid_support_text', 400)
    return value.strip()


def _query():
    return sandbox_scope.scoped(PlatformBugReport.query, PlatformBugReport)


def _owned(user, raw_id, *, lock=False):
    rid = positive_id(raw_id)
    query = _query().filter_by(id=rid, user_id=user.id)
    row = (query.with_for_update() if lock else query).first() if rid else None
    if not row:
        raise WorkspaceError('operation_not_found', 404)
    return row


def _date(value, legacy=False):
    return format_utc_iso_z(value, legacy_fallback_tz='Europe/Moscow' if legacy else 'UTC') if value else None


def _replies(row):
    return [{'body': c.body, 'from_support': c.author_user_id != row.user_id, 'created_at': _date(c.created_at)}
            for c in row.support_comments if c.is_public]


def own_list(user, body):
    return _page(_query().filter_by(user_id=user.id).order_by(PlatformBugReport.id.desc()), body,
                 lambda r: _item(r.id, f'Обращение №{r.id}', CATEGORIES.get(r.category, 'Обращение'),
                                 r.status, created_at=_date(r.created_at, True)))


def own_detail(user, raw_id):
    row = _owned(user, raw_id)
    return {'id': row.id, 'category': CATEGORIES.get(row.category, 'Обращение'), 'description': row.description,
            'status': row.status, 'created_at': _date(row.created_at, True), 'replies': _replies(row)}


def create(user, data):
    category = data.get('category')
    if category not in CATEGORIES:
        raise WorkspaceError('invalid_support_category', 400)
    row = PlatformBugReport(user_id=user.id, category=category, priority='normal',
                            description=_text(data.get('text')), status='new')
    db.session.add(row)
    db.session.flush()
    return {'id': row.id, 'status': row.status}


def followup(user, data):
    row = _owned(user, data.get('id'), lock=True)
    db.session.add(PlatformSupportComment(report_id=row.id, author_user_id=user.id,
                                         body=_text(data.get('text')), is_public=True))
    if row.status == 'resolved':
        row.status = 'in_progress'
    return {'id': row.id, 'status': row.status}


def reply(user, role, data):
    from app.telegram.operations import _guard, _audit
    from app.auth.rbac_utils import has_permission
    _guard(user, role, 'support.manage')
    if not has_permission(user, 'support.view'):
        raise WorkspaceError('operation_forbidden')
    rid = positive_id(data.get('id'))
    row = _query().filter_by(id=rid).with_for_update().first() if rid else None
    if not row:
        raise WorkspaceError('operation_not_found', 404)
    comment = PlatformSupportComment(report_id=row.id, author_user_id=user.id,
                                     body=_text(data.get('text')), is_public=True)
    db.session.add(comment)
    db.session.flush()
    if row.status == 'new':
        row.status = 'in_progress'
    if row.user_id and row.user_id != user.id:
        from app.telegram.delivery import enqueue_delivery
        from app.telegram.notification_templates import render_telegram_notification
        reply_meta = {
            'ticket_id': row.id,
            'category': CATEGORIES.get(row.category, 'Обращение'),
            'reply_text': comment.body,
        }
        text, reply_markup = render_telegram_notification(
            row.user_id,
            'bug_report_reply',
            'Ответ поддержки',
            body=comment.body,
            meta=reply_meta,
        )
        enqueue_delivery(
            row.user_id,
            text,
            kind='bug_report_reply',
            dedupe_key=f'telegram:support-reply:{row.id}:{comment.id}',
            reply_markup=reply_markup,
            meta=reply_meta,
        )
    _audit(user, 'support_public_reply', 'PlatformBugReport', row.id, 'Ответ пользователю', {})
    return {'id': row.id, 'status': row.status}
