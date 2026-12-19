"""Restricted support and content review operations for the Telegram workspace."""
from __future__ import annotations

import json

from sqlalchemy import case, or_

from app.auth.rbac_utils import has_permission
from app.models import AuditLog, PlatformBugReport, TaskReview, Tasks, db
from app.telegram.assignment_access import positive_id
from app.telegram.workspace import WorkspaceError
from app.telegram import sandbox_scope
from app.utils.support_core import SUPPORT_STATUS_TRANSITIONS, normalize_support_reason


def _guard(user, role, permission):
    if role not in {'admin', 'creator'} or not has_permission(user, permission):
        raise WorkspaceError('operation_forbidden')


def support_list(user, role, body):
    _guard(user, role, 'support.view')
    from app.telegram.workspace import _item, _page
    query = sandbox_scope.scoped(PlatformBugReport.query, PlatformBugReport)
    if body.get('overview'):
        query = query.filter(PlatformBugReport.status.in_(('new', 'in_progress')))
        count = query.count()
        priority = case((PlatformBugReport.priority == 'critical', 0),
                        (PlatformBugReport.priority == 'high', 1),
                        (PlatformBugReport.priority == 'normal', 2), else_=3)
        rows = query.order_by(priority, PlatformBugReport.created_at.asc(), PlatformBugReport.id).limit(3).all()
        return {'count': count, 'items': [{'id': r.id, 'title': f'Обращение №{r.id}',
            'summary': (r.description or '').splitlines()[0][:120] if r.description else '',
            'priority': r.priority, 'status': r.status} for r in rows]}
    term = str(body.get('search') or '')[:80].strip()
    if term:
        query = query.filter(PlatformBugReport.description.ilike(f'%{term}%'))
    status = body.get('status') or 'all'
    if status != 'all':
        if status not in SUPPORT_STATUS_TRANSITIONS:
            raise WorkspaceError('invalid_status', 400)
        query = query.filter_by(status=status)
    from app.telegram.support import CATEGORIES
    return _page(query.order_by(PlatformBugReport.created_at.desc(), PlatformBugReport.id.desc()), body,
                 lambda r: _item(r.id, f'Обращение №{r.id}', CATEGORIES.get(r.category, 'Общий вопрос'), r.status,
                                 priority=r.priority, summary=(r.description or '')[:180]))


def support_detail(user, role, raw_id):
    _guard(user, role, 'support.view')
    rid = positive_id(raw_id)
    row = sandbox_scope.visible_record(db.session, PlatformBugReport, rid)
    if not row:
        raise WorkspaceError('operation_not_found', 404)
    from app.telegram.support import CATEGORIES, _replies
    return {'description': (row.description or '')[:10000], 'status': row.status, 'priority': row.priority,
            'category': CATEGORIES.get(row.category, 'Обращение'), 'replies': _replies(row),
            'can_manage': has_permission(user, 'support.manage'),
            'transitions': sorted(SUPPORT_STATUS_TRANSITIONS.get(row.status, ()))}


def _audit(user, action, entity, entity_id, reason, changes):
    db.session.add(AuditLog(user_id=user.id, action=action, entity=entity, entity_id=entity_id,
                            status='success', meta_data=json.dumps({'reason': reason, 'changes': changes,
                                                                    'source': 'telegram'}, ensure_ascii=False)))


def update_support(user, role, data):
    _guard(user, role, 'support.manage')
    if not has_permission(user, 'support.view'):
        raise WorkspaceError('operation_forbidden')
    rid, reason = positive_id(data.get('id')), normalize_support_reason(data.get('reason'))
    row = sandbox_scope.scoped(PlatformBugReport.query, PlatformBugReport).filter_by(id=rid).with_for_update().first() if rid else None
    if not row:
        raise WorkspaceError('operation_not_found', 404)
    status = data.get('status')
    if not reason or status not in SUPPORT_STATUS_TRANSITIONS.get(row.status, ()):
        raise WorkspaceError('invalid_operation', 400)
    if data.get('expected_status') != row.status:
        raise WorkspaceError('conflict', 409)
    previous, row.status = row.status, status
    _audit(user, 'support_ticket_updated', 'PlatformBugReport', rid, reason, {'status': [previous, status]})
    return {'id': rid, 'status': status}


def moderation_list(user, role, body):
    _guard(user, role, 'task.manage')
    from app.telegram.workspace import _item, _page
    query = db.session.query(Tasks, TaskReview).outerjoin(TaskReview, TaskReview.task_id == Tasks.task_id).filter(
        Tasks.is_active.is_(True), or_(Tasks.bank_category.is_(None), Tasks.bank_category != 'synthetic_adaptive_draft'))
    query = sandbox_scope.scoped(query, Tasks)
    term = str(body.get('search') or '')[:80].strip()
    if term:
        query = query.filter(Tasks.content_html.ilike(f'%{term}%'))
    query = query.filter(or_(TaskReview.status.is_(None), TaskReview.status.in_(('new', 'needs_fix'))))
    if body.get('overview'):
        return {'count': query.count()}
    return _page(query.order_by(Tasks.task_id.desc()), body,
                 lambda r: _item(r[0].task_id, f'Задача №{r[0].task_number}', '', r[1].status if r[1] else 'new'))


def moderation_detail(user, role, raw_id):
    _guard(user, role, 'task.manage')
    tid = positive_id(raw_id)
    task = sandbox_scope.visible_record(db.session, Tasks, tid)
    spec = task.answer_spec if task and isinstance(task.answer_spec, dict) else {}
    if not task or not task.is_active or task.bank_category == 'synthetic_adaptive_draft' or spec.get('synthetic_course_skill_binding'):
        raise WorkspaceError('operation_not_found', 404)
    from app.assignments.telegram_workflow import plain_html
    review = TaskReview.query.filter_by(task_id=tid).first()
    return {'description': plain_html(task.content_html)[:5000], 'status': review.status if review else 'new',
            'notes': (review.notes or '') if review else '', 'can_manage': True}


def update_moderation(user, role, data):
    _guard(user, role, 'task.manage')
    tid = positive_id(data.get('id'))
    task = sandbox_scope.scoped(Tasks.query, Tasks).filter_by(task_id=tid).with_for_update().first() if tid else None
    spec = task.answer_spec if task and isinstance(task.answer_spec, dict) else {}
    if not task or not task.is_active or task.bank_category == 'synthetic_adaptive_draft' or spec.get('synthetic_course_skill_binding'):
        raise WorkspaceError('operation_not_found', 404)
    status, notes = data.get('status'), str(data.get('notes') or '').strip()
    if status not in {'new', 'ok', 'needs_fix', 'skip'} or len(notes) > 4000:
        raise WorkspaceError('invalid_operation', 400)
    row = TaskReview.query.filter_by(task_id=tid).first()
    previous = row.status if row else 'new'
    if data.get('expected_status') != previous:
        raise WorkspaceError('conflict', 409)
    if not row:
        row = TaskReview(task_id=tid)
        db.session.add(row)
    row.status, row.notes, row.reviewer_user_id = status, notes, user.id
    _audit(user, 'task_formator_status', 'Tasks', tid, 'Telegram moderation', {'status': [previous, status]})
    return {'id': tid, 'status': status}


def activity(user, role, body):
    _guard(user, role, 'audit.view')
    from app.telegram.workspace import _item, _page
    from app.utils.timezone import format_utc_iso_z
    query = AuditLog.query.filter(AuditLog.action.in_(('support_ticket_updated', 'task_formator_status',
                                                       'support_ticket_comment_added', 'support_public_reply')))
    query = sandbox_scope.scoped(query, AuditLog)
    labels = {'support_ticket_updated': 'Изменён статус обращения', 'task_formator_status': 'Проверена задача',
              'support_ticket_comment_added': 'Добавлен комментарий к обращению',
              'support_public_reply': 'Отправлен ответ пользователю'}
    return _page(query.order_by(AuditLog.id.desc()), body,
                 lambda r: _item(r.id, labels[r.action],
                     ('Обращение' if r.entity == 'PlatformBugReport' else 'Задача') +
                     (f' №{r.entity_id}' if r.entity_id else ''), '',
                     at=format_utc_iso_z(r.timestamp) if r.timestamp else None))
