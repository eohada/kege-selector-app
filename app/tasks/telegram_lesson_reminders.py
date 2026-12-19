"""Напоминания за 30 минут до урока (Celery beat, часто и с узким окном)."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from celery_app import celery

logger = logging.getLogger(__name__)


def send_lesson_30min_reminder(lesson, *, force: bool = False) -> bool:
    """Send the same 30-minute lesson reminder used by the periodic task."""
    from app.models import Student, db
    from app.telegram.user_notify import notify_user_by_id
    from app.telegram.notifications import _esc
    from app.utils.datetime_utc import effective_timezone_name
    from app.utils.lesson_time import lesson_storage_to_local, lesson_storage_to_utc
    from app.utils.subscription_access import get_effective_access_for_user

    if not lesson or not getattr(lesson, 'lesson_id', None):
        return False
    if not force and getattr(lesson, 'tg_reminder_30min_sent', False):
        return False

    student = getattr(lesson, 'student', None)
    if not student and getattr(lesson, 'student_id', None):
        student = Student.query.get(lesson.student_id)
    if not student or not student.user_id:
        logger.info('lesson_reminder skipped lesson=%s: no linked student user', getattr(lesson, 'lesson_id', None))
        return False

    topic = _esc((lesson.topic or 'Занятие')[:60])
    base = (os.environ.get('APP_URL') or '').rstrip('/')
    room_url = f'{base}/lesson/{lesson.lesson_id}/classwork-tasks' if base else ''

    tz_name = 'Europe/Moscow'
    try:
        if getattr(student, 'user', None):
            tz_name = effective_timezone_name(student.user)
    except Exception:
        tz_name = 'Europe/Moscow'
    lesson_dt = lesson_storage_to_local(lesson.lesson_date, tz_name)
    time_str = lesson_dt.strftime('%H:%M') if lesson_dt else '—'

    balance_note = ''
    try:
        eff = get_effective_access_for_user(int(student.user_id))
        lessons_remaining = getattr(eff, 'lessons_remaining', None)
        if lessons_remaining is not None:
            lessons_remaining = int(lessons_remaining)
            if lessons_remaining <= 0:
                balance_note = '\n\n⚠️ <b>Предстоящий урок в текущий момент находится вне текущего тарифного плана</b>'
            elif lessons_remaining <= 5:
                balance_note = f'\n\n⚠️ <b>На балансе осталось {lessons_remaining} уроков.</b>'
    except Exception:
        balance_note = ''

    msg = (
        f'⏰ <b>Урок через 30 минут!</b>\n\n'
        f'📚 {topic}\n'
        f'🕐 Начало: {time_str}\n'
    )
    msg += balance_note
    if room_url:
        msg += f'\n🔗 {room_url}'
    rows = [[
        {'text': '✅ Приду вовремя', 'callback_data': f'lesson_rsvp:ontime:{lesson.lesson_id}'},
        {'text': '⏳ Опаздываю', 'callback_data': f'lesson_rsvp:late:{lesson.lesson_id}'},
        {'text': '❌ Не приду', 'callback_data': f'lesson_rsvp:skip:{lesson.lesson_id}'},
    ]]
    if room_url:
        rows.append([{'text': '🚪 Войти в класс', 'url': room_url}])

    scheduled_at = lesson_storage_to_utc(lesson.lesson_date)
    if force:
        dedupe_key = f'telegram:lesson-test:{uuid4()}'
    elif scheduled_at:
        dedupe_key = f'telegram:lesson-reminder:{lesson.lesson_id}:{student.user_id}:{scheduled_at.isoformat()}'
    else:
        return False
    from app.telegram.sessions import ecosystem_enabled
    from app.telegram.user_notify import is_notification_enabled_for_user
    kind, meta = 'lesson_reminder', None
    if ecosystem_enabled() and not force:
        if not is_notification_enabled_for_user(student.user_id, 'student', 'lesson_reminder'):
            return False
        from app.utils.timezone import format_utc_iso_z
        kind = 'lesson_reminder_30'
        meta = {'recipient_role': 'student', 'lesson_id': lesson.lesson_id, 'student_id': student.student_id,
                'start_at': format_utc_iso_z(scheduled_at), 'expires_at': format_utc_iso_z(scheduled_at)}
    ok = notify_user_by_id(
        int(student.user_id), msg, kind=kind, reply_markup={'inline_keyboard': rows}, dedupe_key=dedupe_key,
        **({'meta': meta} if meta else {}),
    )
    if ok:
        if not force:
            lesson.tg_reminder_30min_sent = True
        db.session.commit()
    return bool(ok)


@celery.task(name='app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task')
def telegram_lesson_reminders_task() -> dict:
    """
    Проверяет все запланированные уроки в окне примерно [29м20с, 30м40с] от начала.
    Если напоминание ещё не отправлено — отправляет и ставит флаг.
    """
    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled():
        return {'ok': True, 'sent': 0}
    from app.models import Lesson, Student, db
    from app.utils.lesson_time import lesson_storage_to_utc

    now = datetime.now(timezone.utc).replace(microsecond=0)
    window_start = now + timedelta(minutes=29, seconds=20)
    window_end = now + timedelta(minutes=30, seconds=40)
    sent = 0

    try:
        candidates = (
            Lesson.query
            .join(Student, Student.student_id == Lesson.student_id)
            .filter(
                Lesson.status == 'planned',
                Lesson.tg_reminder_30min_sent == False,
                Student.user_id.isnot(None),
            )
            .all()
        )
        lessons = [
            lesson for lesson in candidates
            if (lesson_storage_to_utc(lesson.lesson_date) is not None
                and window_start <= lesson_storage_to_utc(lesson.lesson_date) <= window_end)
        ]
        logger.info(
            'lesson_reminder scan window=%s..%s candidates=%s',
            window_start,
            window_end,
            len(lessons),
        )

        for lesson in lessons:
            try:
                if send_lesson_30min_reminder(lesson):
                    sent += 1
            except Exception as loop_err:
                db.session.rollback()
                logger.warning('lesson_reminder skip lesson %s: %s', getattr(lesson, 'lesson_id', None), loop_err)

    except Exception as e:
        logger.error('telegram_lesson_reminders_task: %s', e, exc_info=True)
        return {'ok': False, 'error': str(e), 'sent': sent}

    return {'ok': True, 'sent': sent}
