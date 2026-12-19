"""Record a student's response to a current lesson reminder."""
from __future__ import annotations

import hashlib
import hmac
import re
from datetime import timedelta

from app.auth.rbac_utils import has_permission
from app.models import Lesson, Student, User, UserProfile, db
from app.telegram import sandbox_scope
from app.telegram.application import available_contexts
from app.telegram.workspace import WorkspaceError
from app.utils.datetime_utc import coerce_to_utc
from app.utils.timezone import format_utc_iso_z, utc_now

RESPONSES = {'ontime': 'Приду вовремя', 'late': 'Опаздываю', 'skip': 'Не приду'}


def rsvp_signature(start):
    return hashlib.sha256(format_utc_iso_z(start).encode()).hexdigest()[:12]


def rsvp_context(chat_id, lesson_id, response, signature=None, *, lock=False):
    if response not in RESPONSES or not isinstance(lesson_id, int) or isinstance(lesson_id, bool):
        raise WorkspaceError('invalid_rsvp', 400)
    profile = UserProfile.query.filter_by(telegram_chat_id=chat_id).first()
    user = db.session.get(User, profile.user_id, populate_existing=True) if profile else None
    if (not user or not user.is_active or 'student' not in available_contexts(user)
            or not has_permission(user, 'schedule.view')
            or (sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id))):
        raise WorkspaceError('invalid_rsvp')
    query = sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=lesson_id).populate_existing()
    lesson = (query.with_for_update() if lock else query).first()
    student = db.session.get(Student, lesson.student_id, populate_existing=True) if lesson and lesson.student_id else None
    start = coerce_to_utc(lesson.lesson_date) if lesson else None
    now = utc_now()
    if (not lesson or lesson.status != 'planned' or not student or not student.is_active
            or student.user_id != user.id or not start or not now < start <= now + timedelta(minutes=35)
            or (signature is not None and (not isinstance(signature, str) or not re.fullmatch(r'[0-9a-f]{12}', signature)
                                           or not hmac.compare_digest(signature, rsvp_signature(start))))):
        raise WorkspaceError('invalid_rsvp')
    return user, lesson, student, start


def record_rsvp(chat_id, lesson_id, response, signature=None):
    from app.notifications.service import notify_user
    from app.telegram.command_store import execute_once

    user, _, _, start = rsvp_context(chat_id, lesson_id, response, signature)
    stamp = format_utc_iso_z(start)
    key = 'rsvp-' + hashlib.sha256(f'{lesson_id}:{stamp}'.encode()).hexdigest()

    def save():
        _, lesson, student, _ = rsvp_context(chat_id, lesson_id, response, rsvp_signature(start), lock=True)
        recipients = (User.query.filter(User.is_active.is_(True), User.role.in_(('creator', 'chief_admin'))))
        for recipient in sandbox_scope.scoped(recipients, User).all():
            role = 'creator' if recipient.role == 'creator' else 'admin'
            notify_user(recipient.id, kind='lesson_reminder_response', title='Ответ на напоминание об уроке',
                        body=f'{student.name or "Ученик"} · {lesson.topic or "Занятие"} · {RESPONSES[response]}',
                        meta={'recipient_role': role, 'actor_user_id': user.id, 'actor_role': 'student',
                              'lesson_id': lesson_id, 'start_at': stamp,
                              'workspace_lesson_rsvp': True})
        return {'id': lesson_id, 'response': response}

    return execute_once(user, 'student', 'lesson.rsvp', {
        'idempotency_key': key, 'confirmed': True, 'lesson_id': lesson_id, 'start': stamp, 'response': response,
    }, save)


def rsvp_recipient_allowed(user_id, meta):
    user = db.session.get(User, user_id, populate_existing=True)
    lesson = sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=meta.get('lesson_id')).populate_existing().first()
    student = db.session.get(Student, lesson.student_id, populate_existing=True) if lesson and lesson.student_id else None
    return bool(user and user.is_active and user.role in ('creator', 'chief_admin')
                and (not sandbox_scope.enabled() or sandbox_scope.visible_record(db.session, User, user_id))
                and student and student.is_active and student.user_id == meta.get('actor_user_id')
                and lesson and lesson.status == 'planned' and lesson.lesson_date
                and format_utc_iso_z(lesson.lesson_date) == meta.get('start_at'))
