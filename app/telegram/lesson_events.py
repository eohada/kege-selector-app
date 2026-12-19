"""Scoped Telegram delivery for a teacher starting an existing lesson."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from app.models import Lesson, Student, TelegramDelivery, User, UserNotification, db
from app.auth.rbac_utils import has_permission
from app.telegram import sandbox_scope
from app.telegram.application import available_contexts
from app.telegram.sessions import ecosystem_enabled
from app.utils.datetime_utc import coerce_to_utc
from app.utils.timezone import format_utc_iso_z, utc_now


def teacher_lesson_prompt_allowed(user_id, lesson_id):
    """Authorize a private homework-note prompt against the current lesson owner."""
    if not isinstance(user_id, int) or not isinstance(lesson_id, int):
        return False
    lesson = _lesson(lesson_id)
    user = db.session.get(User, user_id, populate_existing=True)
    if (not lesson or lesson.status != 'completed' or not user or not user.is_active
            or not set(available_contexts(user)) & {'teacher', 'tutor'}
            or not has_permission(user, 'schedule.view')):
        return False
    if lesson.teacher_id is not None:
        return lesson.teacher_id == user_id
    from app.schedule.ownership_service import get_active_tutor_ids_for_student
    student = db.session.get(Student, lesson.student_id) if lesson.student_id else None
    return get_active_tutor_ids_for_student(student) == {user_id}


def teacher_lesson_prompt_for_chat(chat_id, lesson_id):
    """Resolve only the current private Telegram binding before exposing a lesson."""
    from app.models import UserProfile
    profile = UserProfile.query.filter_by(telegram_chat_id=chat_id).first()
    return (profile.user_id if profile and teacher_lesson_prompt_allowed(profile.user_id, lesson_id)
            else None)


def _lesson(lesson_id):
    if not isinstance(lesson_id, int) or isinstance(lesson_id, bool):
        return None
    return sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=lesson_id).populate_existing().first()


def student_lesson_started_allowed(user_id, lesson_id):
    if not ecosystem_enabled():
        return False
    lesson = _lesson(lesson_id)
    if not lesson or lesson.status != 'in_progress' or not lesson.student_id:
        return False
    student = db.session.get(Student, lesson.student_id, populate_existing=True)
    user = db.session.get(User, user_id, populate_existing=True)
    return bool(student and student.is_active and student.user_id == user_id and user and user.is_active
                and 'student' in available_contexts(user) and has_permission(user, 'schedule.view'))


def queue_student_lesson_started(lesson, actor_user_id):
    if not ecosystem_enabled() or not actor_user_id or not lesson or not lesson.student_id:
        return False
    lesson = sandbox_scope.scoped(Lesson.query, Lesson).filter_by(
        lesson_id=lesson.lesson_id).populate_existing().with_for_update().first()
    if not lesson or lesson.status != 'in_progress':
        return False
    student = db.session.get(Student, lesson.student_id)
    if not student or not student.user_id or student.user_id == actor_user_id:
        return False
    if lesson.teacher_id is not None:
        if lesson.teacher_id != actor_user_id:
            return False
    else:
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        if get_active_tutor_ids_for_student(student) != {actor_user_id}:
            return False
    if not student_lesson_started_allowed(student.user_id, lesson.lesson_id):
        return False
    now = utc_now()
    expires = (coerce_to_utc(lesson.started_at) or now) + timedelta(
        minutes=max(15, min(int(lesson.duration or 60), 360)))
    if expires <= now:
        return False
    existing = UserNotification.query.filter_by(user_id=student.user_id, kind='lesson_started_student').filter(
        UserNotification.meta['lesson_id'].as_integer() == lesson.lesson_id).first()
    if existing:
        return False

    from app.telegram.config import is_mini_app_enabled
    from app.telegram.v3.ui import get_mini_app_url
    from app.notifications.service import notify_user

    url = get_mini_app_url()
    parsed = urlsplit(url)
    markup = None
    if is_mini_app_enabled() and parsed.scheme == 'https' and parsed.netloc and not parsed.username and not parsed.password:
        link = url + '?' + urlencode({'context': 'student', 'section': 'schedule', 'item_id': lesson.lesson_id})
        markup = {'inline_keyboard': [[{'text': 'Открыть занятие', 'web_app': {'url': link}}]]}
    meta = {'recipient_role': 'student', 'lesson_id': lesson.lesson_id, 'student_id': student.student_id,
            'student_user_id': student.user_id, 'workspace_lesson_event': True,
            'actor_user_id': actor_user_id, 'subject': str(lesson.topic or 'Занятие')[:120],
            'expires_at': format_utc_iso_z(expires)}
    notify_user(student.user_id, kind='lesson_started_student', title='Урок начался',
                body=meta['subject'], link_url=f'/lesson/{lesson.lesson_id}/room', meta=meta)
    db.session.flush()
    notification = UserNotification.query.filter_by(user_id=student.user_id, kind='lesson_started_student').filter(
        UserNotification.meta['lesson_id'].as_integer() == lesson.lesson_id).first()
    if notification and markup:
        delivery = TelegramDelivery.query.filter_by(notification_id=notification.notification_id).first()
        if delivery:
            delivery.payload = {**(delivery.payload or {}), 'reply_markup': markup}
    db.session.commit()
    return notification is not None
