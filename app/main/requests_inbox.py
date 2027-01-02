"""Единый инбокс обращений родителей/учеников и запросов на перенос для преподавателя (v3.44.3)."""
from __future__ import annotations

import logging
import re
from typing import Any

from flask import abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from app.auth.rbac_utils import get_user_scope
from app.main import main_bp
from app.models import CallRequest, LessonRescheduleRequest, Student, User, db, utc_now
from app.utils.relationship_scope import can_user_access_student

logger = logging.getLogger(__name__)

_TOPIC_RE = re.compile(r'^\[([^\]]{1,120})\]\s*(.*)$', re.DOTALL)

CALL_STATUS_META: dict[str, dict[str, str]] = {
    'new': {'label': 'Новое', 'group': 'new', 'tone': 'amber'},
    'seen': {'label': 'В работе', 'group': 'in_progress', 'tone': 'indigo'},
    'in_progress': {'label': 'В работе', 'group': 'in_progress', 'tone': 'indigo'},
    'scheduled': {'label': 'В работе', 'group': 'in_progress', 'tone': 'indigo'},
    'resolved': {'label': 'Решено', 'group': 'closed', 'tone': 'emerald'},
    'closed': {'label': 'Решено', 'group': 'closed', 'tone': 'emerald'},
    'declined': {'label': 'Отклонено', 'group': 'closed', 'tone': 'rose'},
}

ALLOWED_CALL_STATUSES = frozenset({'new', 'in_progress', 'resolved', 'declined', 'seen', 'scheduled', 'closed'})
CALL_OPEN_STATUSES = ('new', 'in_progress', 'seen', 'scheduled')
CALL_CLOSED_STATUSES = ('resolved', 'closed', 'declined')

RESCHEDULE_STATUS_META: dict[str, dict[str, str]] = {
    'pending': {'label': 'Ожидает', 'tone': 'amber'},
    'approved': {'label': 'Одобрено', 'tone': 'emerald'},
    'declined': {'label': 'Отклонено', 'tone': 'rose'},
    'cancelled': {'label': 'Отменено', 'tone': 'slate'},
}


def split_call_request_message(raw_message: str | None) -> tuple[str, str]:
    """Извлекает пару (тема, текст) из поля CallRequest.message."""
    text = (raw_message or '').strip()
    if not text:
        return 'Обращение', ''
    match = _TOPIC_RE.match(text)
    if match:
        topic = match.group(1).strip() or 'Обращение'
        body = match.group(2).strip()
        return topic, body
    return 'Запрос на созвон', text


def _sender_role_label(user: User | None) -> tuple[str, str]:
    if not user:
        return 'other', 'Пользователь'
    role = str(getattr(user, 'role', '') or '').lower()
    if role == 'parent' or (hasattr(user, 'is_parent') and user.is_parent()):
        return 'parent', 'Родитель'
    if role == 'student' or (hasattr(user, 'is_student') and user.is_student()):
        return 'student', 'Ученик'
    return role or 'other', 'Пользователь'


def _user_display_name(user: User | None) -> str:
    if not user:
        return 'Пользователь'
    return (getattr(user, 'full_name', None) or getattr(user, 'username', None) or f'Пользователь #{user.id}').strip()


def _teacher_allowed_student_ids(user) -> tuple[bool, list[int]]:
    """Возвращает (can_see_all, student_pk_ids) строго из Students.student_id."""
    scope = get_user_scope(user)
    if scope.get('can_see_all'):
        return True, []
    pk_ids: set[int] = set()
    for raw_sid in (scope.get('student_pk_ids') or []):
        try:
            pk_ids.add(int(raw_sid))
        except (TypeError, ValueError):
            continue
    return False, sorted(pk_ids)


def _is_teacher_like(user) -> bool:
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_student() or user.is_parent():
        return False
    return True


def count_open_requests_for_teacher(user) -> dict[str, int]:
    """Считает открытые обращения (CallRequest) и ожидающие переносы (LessonRescheduleRequest)."""
    if not _is_teacher_like(user):
        return {'call_new': 0, 'call_open': 0, 'reschedule_pending': 0, 'total': 0}
    try:
        can_see_all, sids = _teacher_allowed_student_ids(user)
        if not can_see_all and not sids:
            return {'call_new': 0, 'call_open': 0, 'reschedule_pending': 0, 'total': 0}

        from app.utils.qa_visibility import apply_active_student_user_filter
        call_q = apply_active_student_user_filter(
            CallRequest.query.join(Student, Student.student_id == CallRequest.student_id).filter(CallRequest.status == 'new')
        )
        call_open_q = apply_active_student_user_filter(
            CallRequest.query.join(Student, Student.student_id == CallRequest.student_id).filter(CallRequest.status.in_(CALL_OPEN_STATUSES))
        )
        resc_q = apply_active_student_user_filter(
            LessonRescheduleRequest.query.join(Student, Student.student_id == LessonRescheduleRequest.student_id).filter(LessonRescheduleRequest.status == 'pending')
        )
        if not can_see_all:
            call_q = call_q.filter(CallRequest.student_id.in_(sids))
            call_open_q = call_open_q.filter(CallRequest.student_id.in_(sids))
            resc_q = resc_q.join(Lesson, LessonRescheduleRequest.lesson_id == Lesson.lesson_id).filter(
                LessonRescheduleRequest.student_id.in_(sids),
                Lesson.teacher_id == user.id,
            )

        call_new = call_q.count()
        call_open = call_open_q.count()
        resc_pending = resc_q.count()
        return {
            'call_new': int(call_new),
            'call_open': int(call_open),
            'reschedule_pending': int(resc_pending),
            'total': int(call_open + resc_pending),
        }
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return {'call_new': 0, 'call_open': 0, 'reschedule_pending': 0, 'total': 0}


def serialize_call_request(req: CallRequest) -> dict[str, Any]:
    topic, body = split_call_request_message(req.message)
    sender = req.created_by
    student = req.student
    resolver = getattr(req, 'resolver', None)
    sender_role, sender_role_label = _sender_role_label(sender)
    status_key = str(req.status or 'new').lower()
    st_meta = CALL_STATUS_META.get(status_key, {'label': status_key, 'group': 'new', 'tone': 'slate'})
    return {
        'id': req.id,
        'student_id': req.student_id,
        'student_name': (student.name if student and student.name else f'Ученик #{req.student_id}'),
        'created_by_user_id': req.created_by_user_id,
        'sender_name': _user_display_name(sender),
        'sender_role': sender_role,
        'sender_role_label': sender_role_label,
        'topic': topic,
        'message': body,
        'raw_message': req.message or '',
        'preferred_at': req.preferred_at.isoformat() if req.preferred_at else None,
        'status': status_key,
        'status_label': st_meta['label'],
        'status_group': st_meta['group'],
        'status_tone': st_meta['tone'],
        'source': req.source or '',
        'teacher_response': getattr(req, 'teacher_response', None) or '',
        'resolved_by_name': _user_display_name(resolver) if resolver else '',
        'resolved_at': req.resolved_at.isoformat() if getattr(req, 'resolved_at', None) else None,
        'created_at': req.created_at.isoformat() if req.created_at else None,
        'updated_at': req.updated_at.isoformat() if req.updated_at else None,
    }


def serialize_reschedule_request_for_inbox(req: LessonRescheduleRequest) -> dict[str, Any]:
    lesson = req.lesson
    student = req.student
    requester = req.requester
    resolver = req.resolver
    sender_role, sender_role_label = _sender_role_label(requester)
    status_key = str(req.status or 'pending').lower()
    st_meta = RESCHEDULE_STATUS_META.get(status_key, {'label': status_key, 'tone': 'slate'})
    return {
        'id': req.id,
        'lesson_id': req.lesson_id,
        'lesson_topic': (lesson.topic if lesson and lesson.topic else f'Урок #{req.lesson_id}'),
        'lesson_date': lesson.lesson_date.isoformat() if lesson and lesson.lesson_date else None,
        'student_id': req.student_id,
        'student_name': (student.name if student and student.name else f'Ученик #{req.student_id}'),
        'requested_by_user_id': req.requested_by_user_id,
        'sender_name': _user_display_name(requester),
        'sender_role': sender_role,
        'sender_role_label': sender_role_label,
        'requested_date': req.requested_date.isoformat() if req.requested_date else None,
        'comment': req.comment or '',
        'status': status_key,
        'status_label': st_meta['label'],
        'status_tone': st_meta['tone'],
        'teacher_response': req.teacher_response or '',
        'resolved_by_name': _user_display_name(resolver) if resolver else '',
        'created_at': req.created_at.isoformat() if req.created_at else None,
        'resolved_at': req.resolved_at.isoformat() if req.resolved_at else None,
    }


def _apply_call_status_filter(query, status_filter: str):
    sf = (status_filter or 'all').strip().lower()
    if sf == 'new':
        return query.filter(CallRequest.status == 'new')
    if sf == 'in_progress':
        return query.filter(CallRequest.status.in_(('in_progress', 'seen', 'scheduled')))
    if sf == 'open':
        return query.filter(CallRequest.status.in_(CALL_OPEN_STATUSES))
    if sf == 'closed':
        return query.filter(CallRequest.status.in_(CALL_CLOSED_STATUSES))
    if sf in ALLOWED_CALL_STATUSES:
        return query.filter(CallRequest.status == sf)
    return query


@main_bp.route('/requests')
@main_bp.route('/workspace/requests')
@login_required
def teacher_requests_inbox():
    """Единый центр обращений родителей/учеников и запросов на перенос уроков."""
    if not _is_teacher_like(current_user):
        abort(403)

    can_see_all, allowed_sids = _teacher_allowed_student_ids(current_user)
    student_id_filter = request.args.get('student_id', type=int)
    if student_id_filter is not None:
        student_obj = db.session.get(Student, student_id_filter)
        if not student_obj or not can_user_access_student(
            current_user,
            student_user_id=student_obj.user_id,
            student_platform_id=student_obj.student_id,
        ):
            abort(403)

    tab = (request.args.get('tab') or 'calls').strip().lower()
    if tab not in {'calls', 'reschedule'}:
        tab = 'calls'
    highlight = (request.args.get('highlight') or '').strip()
    if not tab and highlight.startswith('reschedule_'):
        tab = 'reschedule'
    if request.args.get('tab') is None and highlight.startswith('reschedule_'):
        tab = 'reschedule'

    call_status = (request.args.get('status') or 'all').strip().lower()
    resc_status = (request.args.get('resc_status') or 'all').strip().lower()

    call_items: list[dict[str, Any]] = []
    resc_items: list[dict[str, Any]] = []
    filter_student = db.session.get(Student, student_id_filter) if student_id_filter else None

    if can_see_all or allowed_sids:
        from app.utils.qa_visibility import apply_active_student_user_filter
        call_q = apply_active_student_user_filter(
            CallRequest.query.join(Student, Student.student_id == CallRequest.student_id).options(
                joinedload(CallRequest.student),
                joinedload(CallRequest.created_by),
                joinedload(CallRequest.resolver),
            )
        )
        if not can_see_all:
            call_q = call_q.filter(CallRequest.student_id.in_(allowed_sids))
        if student_id_filter is not None:
            call_q = call_q.filter(CallRequest.student_id == student_id_filter)
        call_q = _apply_call_status_filter(call_q, call_status)
        call_rows = call_q.order_by(CallRequest.created_at.desc(), CallRequest.id.desc()).limit(150).all()
        call_items = [serialize_call_request(r) for r in call_rows]

        resc_q = apply_active_student_user_filter(
            LessonRescheduleRequest.query.join(Student, Student.student_id == LessonRescheduleRequest.student_id).options(
                joinedload(LessonRescheduleRequest.lesson),
                joinedload(LessonRescheduleRequest.student),
                joinedload(LessonRescheduleRequest.requester),
                joinedload(LessonRescheduleRequest.resolver),
            )
        )
        if not can_see_all:
            resc_q = resc_q.filter(LessonRescheduleRequest.student_id.in_(allowed_sids))
        if student_id_filter is not None:
            resc_q = resc_q.filter(LessonRescheduleRequest.student_id == student_id_filter)
        if resc_status and resc_status != 'all':
            resc_q = resc_q.filter(LessonRescheduleRequest.status == resc_status)
        resc_rows = resc_q.order_by(LessonRescheduleRequest.created_at.desc(), LessonRescheduleRequest.id.desc()).limit(150).all()
        resc_items = [serialize_reschedule_request_for_inbox(r) for r in resc_rows]

    counts = count_open_requests_for_teacher(current_user)
    call_counts = {
        'new': sum(1 for c in call_items if c['status_group'] == 'new'),
        'in_progress': sum(1 for c in call_items if c['status_group'] == 'in_progress'),
        'closed': sum(1 for c in call_items if c['status_group'] == 'closed'),
        'all': len(call_items),
    }
    resc_counts = {
        'pending': sum(1 for r in resc_items if r['status'] == 'pending'),
        'approved': sum(1 for r in resc_items if r['status'] == 'approved'),
        'declined': sum(1 for r in resc_items if r['status'] == 'declined'),
        'all': len(resc_items),
    }

    return render_template(
        'sandbox/requests_inbox.html',
        active_page='requests',
        tab=tab,
        highlight=highlight,
        call_status=call_status,
        resc_status=resc_status,
        filter_student=filter_student,
        call_items=call_items,
        resc_items=resc_items,
        counts=counts,
        call_counts=call_counts,
        resc_counts=resc_counts,
    )


@main_bp.route('/api/teacher/call-requests', methods=['GET'])
@login_required
def api_teacher_call_requests():
    if not _is_teacher_like(current_user):
        abort(403)
    can_see_all, allowed_sids = _teacher_allowed_student_ids(current_user)
    student_id_filter = request.args.get('student_id', type=int)
    if student_id_filter is not None:
        student_obj = db.session.get(Student, student_id_filter)
        if not student_obj or not can_user_access_student(
            current_user,
            student_user_id=student_obj.user_id,
            student_platform_id=student_obj.student_id,
        ):
            abort(403)
    if not can_see_all and not allowed_sids:
        return jsonify({'success': True, 'requests': [], 'counts': count_open_requests_for_teacher(current_user)}), 200
    from app.utils.qa_visibility import apply_active_student_user_filter
    query = apply_active_student_user_filter(
        CallRequest.query.join(Student, Student.student_id == CallRequest.student_id).options(
            joinedload(CallRequest.student),
            joinedload(CallRequest.created_by),
            joinedload(CallRequest.resolver),
        )
    )
    if not can_see_all:
        query = query.filter(CallRequest.student_id.in_(allowed_sids))
    if student_id_filter is not None:
        query = query.filter(CallRequest.student_id == student_id_filter)
    query = _apply_call_status_filter(query, request.args.get('status') or 'all')
    rows = query.order_by(CallRequest.created_at.desc(), CallRequest.id.desc()).limit(100).all()
    return jsonify({
        'success': True,
        'requests': [serialize_call_request(r) for r in rows],
        'counts': count_open_requests_for_teacher(current_user),
    }), 200


@main_bp.route('/api/teacher/call-requests/<int:req_id>/update', methods=['POST'])
@login_required
def api_teacher_update_call_request(req_id: int):
    """Асинхронное обновление статуса и ответа преподавателя по CallRequest."""
    if not _is_teacher_like(current_user):
        abort(403)
    req = CallRequest.query.options(
        joinedload(CallRequest.student),
        joinedload(CallRequest.created_by),
        joinedload(CallRequest.resolver),
    ).get(req_id)
    if not req:
        return jsonify({'success': False, 'error': 'Обращение не найдено'}), 404
    student = req.student or db.session.get(Student, req.student_id)
    if not student or not can_user_access_student(
        current_user,
        student_user_id=student.user_id,
        student_platform_id=student.student_id,
    ):
        abort(403)

    data = request.get_json(silent=True) or request.form or {}
    new_status = str(data.get('status') or '').strip().lower()
    if new_status and new_status not in ALLOWED_CALL_STATUSES:
        return jsonify({'success': False, 'error': 'Недопустимый статус обращения'}), 400

    teacher_response_provided = ('teacher_response' in data) or ('response' in data) or ('note' in data)
    teacher_response = None
    if teacher_response_provided:
        raw_resp = data.get('teacher_response')
        if raw_resp is None:
            raw_resp = data.get('response')
        if raw_resp is None:
            raw_resp = data.get('note')
        teacher_response = str(raw_resp or '').strip()[:2000]

    changed = False
    if new_status and new_status != req.status:
        req.status = new_status
        changed = True
    if teacher_response_provided:
        req.teacher_response = teacher_response or None
        changed = True

    if req.status in CALL_CLOSED_STATUSES:
        req.resolved_by_user_id = current_user.id
        req.resolved_at = utc_now()
    elif new_status in {'new', 'in_progress', 'seen', 'scheduled'}:
        req.resolved_by_user_id = None
        req.resolved_at = None

    db.session.commit()

    # Отправляем уведомление автору обращения при ответе или смене статуса
    if changed and req.created_by_user_id and int(req.created_by_user_id) != int(current_user.id):
        try:
            from app.notifications.service import notify_user
            sender = req.created_by or db.session.get(User, req.created_by_user_id)
            is_parent_recipient = bool(sender and sender.is_parent())
            topic, _ = split_call_request_message(req.message)
            st_meta = CALL_STATUS_META.get(str(req.status or 'new').lower(), {'label': 'Обновлено'})
            teacher_name = _user_display_name(current_user)
            resp_text = (req.teacher_response or '').strip()
            body_text = resp_text or f"Статус обращения изменён на «{st_meta['label']}»."
            link_url = '/parents/dashboard' if is_parent_recipient else f'/student/{req.student_id}/call-request'
            notify_user(
                int(req.created_by_user_id),
                kind='parent_contact_request_resolved',
                title=f"Обращение «{topic}»: {st_meta['label']}",
                body=body_text,
                link_url=link_url,
                meta={
                    'call_request_id': req.id,
                    'student_id': req.student_id,
                    'student_name': student.name if student else '',
                    'topic': topic,
                    'status': req.status,
                    'status_label': st_meta['label'],
                    'teacher_name': teacher_name,
                    'teacher_response': resp_text,
                    'recipient_role': 'parent' if is_parent_recipient else 'student',
                    'actor_user_id': current_user.id,
                },
            )
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.warning('Failed to notify requester for call_request=%s', req.id, exc_info=True)

    refreshed = CallRequest.query.options(
        joinedload(CallRequest.student),
        joinedload(CallRequest.created_by),
        joinedload(CallRequest.resolver),
    ).get(req.id)
    return jsonify({
        'success': True,
        'request': serialize_call_request(refreshed or req),
        'counts': count_open_requests_for_teacher(current_user),
    }), 200


@main_bp.route('/api/parent/contact-requests', methods=['GET'])
@login_required
def api_parent_contact_requests():
    """Список собственных обращений родителя со статусами и ответами преподавателя."""
    if not current_user.is_parent():
        abort(403)
    rows = (
        CallRequest.query
        .options(joinedload(CallRequest.student), joinedload(CallRequest.resolver))
        .filter(
            CallRequest.created_by_user_id == current_user.id,
        )
        .order_by(CallRequest.created_at.desc(), CallRequest.id.desc())
        .limit(30)
        .all()
    )
    return jsonify({'success': True, 'requests': [serialize_call_request(r) for r in rows]}), 200
