"""
Telegram notifications triggered by Flask / Celery events.

All send_* functions are synchronous (urllib) — safe to call from Flask
request handlers, Celery tasks, or background threads without the bot's asyncio loop.
"""
from __future__ import annotations

import html
import json
import logging
import os
import urllib.request
import urllib.error
from datetime import date
from typing import Optional

from sqlalchemy import text
from app.telegram.config import APP_URL, BOT_TOKEN, telegram_proxy_parts
from app.telegram.db import get_session

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Low-level senders
# ---------------------------------------------------------------------------

def _bot_token() -> str | None:
    return BOT_TOKEN or None


def _tg_post(method: str, payload: dict, timeout: int = 10) -> Optional[dict]:
    """Generic Telegram Bot API POST."""
    from app.qa.sandbox_mode import is_sandbox_mode, record_sandbox_tg_message
    if is_sandbox_mode():
        # Intercept the exact final Bot API payload right before HTTP dispatch (1-to-1 parity).
        final_payload = dict(payload or {})
        meta_kind = str(final_payload.pop('_sandbox_event_kind', '') or '')
        return record_sandbox_tg_message(
            chat_id=final_payload.get('chat_id'),
            text=final_payload.get('text') if final_payload.get('text') is not None else (final_payload.get('caption') or ''),
            reply_markup=final_payload.get('reply_markup'),
            bot_type='main',
            method=method,
            parse_mode=final_payload.get('parse_mode'),
            raw_payload=final_payload,
            event_kind=meta_kind or method,
        )
    if os.environ.get('TELEGRAM_DELIVERY_DISABLED', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return {'ok': False, 'error_code': 403, 'description': 'Telegram delivery disabled'}
    token = _bot_token()
    if not token:
        logger.warning('_tg_post: no bot token configured')
        return None
    from app.telegram.config import telegram_bot_api_url
    url = telegram_bot_api_url(token, method)
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=data,
        headers={'Content-Type': 'application/json', 'User-Agent': 'BooStudyBot/1.0'},
    )
    opener = urllib.request.build_opener()
    proxy = telegram_proxy_parts()
    if proxy:
        proxy_url = str(proxy.get('url', ''))
        if proxy_url:
            opener.add_handler(urllib.request.ProxyHandler({'http': proxy_url, 'https': proxy_url}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        logger.error('Telegram %s HTTP %s', method, e.code)
        e.close()
        return {'ok': False, 'error_code': e.code, 'description': 'Telegram request rejected'}
    except Exception as e:
        logger.error('Telegram %s failed (%s)', method, type(e).__name__)
        return None


def send_telegram_message(
    chat_id: int,
    text_body: str,
    parse_mode: str | None = 'HTML',
    reply_markup: dict | None = None,
    disable_web_page_preview: bool = True,
    disable_notification: bool = False,
) -> Optional[dict]:
    """Send a text message."""
    if os.environ.get('TELEGRAM_DELIVERY_DISABLED', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return {'ok': False, 'error_code': 403, 'description': 'Telegram delivery disabled'}
    from app.telegram.config import TELEGRAM_MOCK_MODE
    payload: dict = {
        'chat_id': chat_id,
        'text': text_body,
        'disable_web_page_preview': disable_web_page_preview,
    }
    if disable_notification:
        payload['disable_notification'] = True
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if reply_markup:
        payload['reply_markup'] = reply_markup
        
    if TELEGRAM_MOCK_MODE or os.environ.get('TELEGRAM_MOCK_MODE') == '1':
        # В режиме мока просто логируем в файл
        log_file = os.path.join(os.getcwd(), 'logs', 'telegram_mock.log')
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f"--- MOCK TELEGRAM MESSAGE ---\n")
            f.write(f"To Chat ID: {chat_id}\n")
            f.write(f"Message:\n{text_body}\n")
            if reply_markup:
                f.write(f"Keyboard: {json.dumps(reply_markup, ensure_ascii=False)}\n")
            f.write("-" * 30 + "\n\n")
        logger.info(f"MOCK TELEGRAM: message 'sent' to {chat_id}")
        return {'ok': True, 'result': {'message_id': 999999}}
        
    return _tg_post('sendMessage', payload)


def send_telegram_photo(
    chat_id: int,
    photo_url: str | None = None,
    file_id: str | None = None,
    caption: str | None = None,
    parse_mode: str | None = 'HTML',
    reply_markup: dict | None = None,
) -> Optional[dict]:
    """Send a photo by URL or file_id."""
    photo = file_id or photo_url
    if not photo:
        logger.warning('send_telegram_photo: no photo_url or file_id provided')
        return None
    payload: dict = {'chat_id': chat_id, 'photo': photo}
    if caption:
        payload['caption'] = caption
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if reply_markup:
        payload['reply_markup'] = reply_markup
    return _tg_post('sendPhoto', payload, timeout=20)


# ---------------------------------------------------------------------------
# Submission notifications
# ---------------------------------------------------------------------------

def notify_teacher_manual_review(submission_id: int) -> bool:
    """Уведомить автора задания о поступлении работы на ручную проверку."""
    from app.telegram.user_notify import user_allows_telegram_notification, get_profile_for_user, notify_user_by_id

    session = get_session()
    try:
        row = session.execute(text("""
            SELECT s.submission_id, a.title, a.created_by_id,
                   st.name AS student_name, up.telegram_chat_id
            FROM "Submissions" s
            JOIN "Assignments" a  ON a.assignment_id = s.assignment_id
            JOIN "Students"    st ON st.student_id   = s.student_id
            JOIN "UserProfiles" up ON up.user_id     = a.created_by_id
            WHERE s.submission_id = :sid
        """), {'sid': submission_id}).fetchone()

        if not row:
            return False

        _, title, teacher_uid, student_name, chat_id = row
        if not chat_id:
            return False

        prof = get_profile_for_user(int(teacher_uid))
        if not user_allows_telegram_notification(prof, 'homework_submitted'):
            return False

        grade_url = f'{(APP_URL or "").rstrip("/")}/submissions/{submission_id}/grade'
        msg = (
            '📝 <b>Работа ожидает проверки</b>\n\n'
            f'📄 {_esc(title or "Без названия")}\n'
            f'👤 {_esc(student_name or "Ученик")}\n'
            f'\n🔗 {grade_url}'
        )
        markup = {'inline_keyboard': [[{'text': '✅ Проверить', 'url': grade_url}]]}
        return notify_user_by_id(int(teacher_uid), msg, kind='homework_submitted', reply_markup=markup)
    except Exception as e:
        logger.error('notify_teacher_manual_review error: %s', e, exc_info=True)
        return False


def notify_submission_submitted_to_staff(submission_id: int) -> int:
    """Уведомить учителя и всех создателей о сдаче работы. Возвращает кол-во отправок."""
    from app.telegram.user_notify import user_allows_telegram_notification, get_profile_for_user

    session = get_session()
    sent = 0
    try:
        row = session.execute(text("""
            SELECT s.submission_id, a.title, a.created_by_id, st.name
            FROM "Submissions" s
            JOIN "Assignments" a ON a.assignment_id = s.assignment_id
            JOIN "Students"    st ON st.student_id   = s.student_id
            WHERE s.submission_id = :sid
        """), {'sid': submission_id}).fetchone()
        if not row:
            return 0
        _, title, teacher_uid, student_name = row

        admin_rows = session.execute(text(
            "SELECT id FROM \"Users\" WHERE role IN ('creator','chief_admin')"
        )).fetchall()
        admin_ids = [r[0] for r in admin_rows]

        base = (APP_URL or '').rstrip('/')
        grade_url = f'{base}/submissions/{submission_id}/grade' if base else ''
        msg = (
            '📤 <b>Работа сдана на проверку</b>\n\n'
            f'📄 {_esc(title or "Без названия")}\n'
            f'👤 {_esc(student_name or "Ученик")}\n'
        )
        if grade_url:
            msg += f'\n🔗 {grade_url}'
        markup = None
        if grade_url:
            markup = {'inline_keyboard': [[{'text': '✅ Открыть проверку', 'url': grade_url}]]}

        seen: set[int] = set()

        def _send(uid: int, kind: str | None) -> None:
            nonlocal sent
            p = get_profile_for_user(int(uid))
            if not p or not p.telegram_chat_id:
                return
            cid = int(p.telegram_chat_id)
            if cid in seen:
                return
            if not user_allows_telegram_notification(p, kind):
                return
            from app.telegram.user_notify import notify_user_by_id
            if notify_user_by_id(int(uid), msg, kind=kind, reply_markup=markup):
                sent += 1
                seen.add(cid)

        if teacher_uid:
            _send(int(teacher_uid), 'homework_submitted')
        for aid in admin_ids:
            if teacher_uid and aid == int(teacher_uid):
                continue
            _send(int(aid), None)
        return sent
    except Exception as e:
        logger.error('notify_submission_submitted_to_staff: %s', e, exc_info=True)
        return sent


def notify_student_graded(submission_id: int) -> bool:
    """Уведомить ученика о проверке/возврате работы."""
    from app.telegram.user_notify import notify_user_by_id

    session = get_session()
    try:
        row = session.execute(text("""
            SELECT a.title, st.user_id, s.status
            FROM "Submissions" s
            JOIN "Assignments" a ON a.assignment_id = s.assignment_id
            JOIN "Students"    st ON st.student_id   = s.student_id
            WHERE s.submission_id = :sid
        """), {'sid': submission_id}).fetchone()
        if not row:
            return False

        title, student_uid, status = row
        if not student_uid:
            return False

        status_map = {
            'GRADED':       '✅ Проверено',
            'RETURNED':     '↩️ На доработку',
        }
        status_text = status_map.get(status, f'Статус: {status}')
        view_url = f'{(APP_URL or "").rstrip("/")}/submissions/{submission_id}' if APP_URL else ''
        msg = f'📝 <b>{status_text}</b>\n\n📄 {_esc(title or "Работа")}\n'
        if view_url:
            msg += f'\n🔗 {view_url}'
        markup = None
        if view_url:
            markup = {'inline_keyboard': [[{'text': '📄 Посмотреть', 'url': view_url}]]}
        kind = 'homework_returned' if status == 'RETURNED' else 'homework_checked'
        return notify_user_by_id(int(student_uid), msg, kind=kind, reply_markup=markup)
    except Exception as e:
        logger.error('notify_student_graded: %s', e, exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Gradebook notification
# ---------------------------------------------------------------------------

def notify_new_gradebook_entry(
    *, student_user_id: int, student_id: int, entry_title: str, score_text: str,
) -> bool:
    """Retired in Telegram Next 2.1: gradebook merged with homework/assignments."""
    logger.info("notify_new_gradebook_entry called but retired; student_user_id=%s", student_user_id)
    return False


# ---------------------------------------------------------------------------
# Lesson notifications
# ---------------------------------------------------------------------------

def notify_lesson_started_for_lesson(lesson_id: int, *, actor_user_id: int | None = None) -> None:
    """Уведомить преподавателя о старте урока через канонический шаблон."""
    try:
        from app.models import Lesson, UserProfile
        from app.telegram.notification_templates import render_telegram_notification
        from app.telegram.user_notify import notify_user_by_chat_id
        lesson = Lesson.query.get(lesson_id)
        if not lesson:
            return
        try:
            from app.telegram.lesson_events import queue_student_lesson_started
            queue_student_lesson_started(lesson, actor_user_id)
        except Exception:
            from app.models import db
            db.session.rollback()
            logger.warning('Student lesson-start notification failed for lesson %s', lesson_id, exc_info=True)
        st = lesson.student
        if actor_user_id:
            prof = UserProfile.query.filter_by(user_id=int(actor_user_id)).first()
            if prof and prof.telegram_chat_id:
                st_name = ' '.join(part for part in [
                    getattr(st.user, 'first_name', None) if getattr(st, 'user', None) else None,
                    getattr(st.user, 'last_name', None) if getattr(st, 'user', None) else None,
                ] if part).strip() or getattr(st, 'name', None) or 'Ученик'
                lesson_topic = lesson.topic or 'Занятие'
                meta = {
                    'student_name': st_name,
                    'subject': lesson_topic,
                    'lesson_id': lesson.lesson_id,
                    'recipient_role': 'teacher',
                }
                text, markup = render_telegram_notification(
                    user_id=int(actor_user_id),
                    kind='lesson_started',
                    title='Урок начинается',
                    meta=meta,
                )
                notify_user_by_chat_id(int(prof.telegram_chat_id), text, kind='lesson_started', reply_markup=markup)
                from app.models import db
                db.session.commit()
    except Exception as e:
        logger.warning('notify_lesson_started_for_lesson %s: %s', lesson_id, e, exc_info=True)


def notify_lesson_started_to_student(*, student_user_id: int, lesson_id: int, topic: str, room_url: str | None = None) -> bool:
    """Урок переведён в статус in_progress — уведомление ученику."""
    from app.telegram.user_notify import notify_user_by_id

    if room_url is None:
        base = (APP_URL or '').rstrip('/')
        room_url = f'{base}/lesson/{lesson_id}/classwork-tasks' if base else ''
    msg = f'▶️ <b>Урок начался</b>\n\n{_esc(topic or "Занятие")}\n'
    if room_url:
        msg += f'\n🔗 {room_url}'
    markup = None
    if room_url:
        markup = {'inline_keyboard': [[{'text': '🚪 В классную комнату', 'url': room_url}]]}
    queued = notify_user_by_id(int(student_user_id), msg, kind='lesson_started_student', reply_markup=markup)
    if queued:
        try:
            from app.models import db
            db.session.commit()
        except Exception:
            pass
    return queued


def notify_lesson_finished_for_teacher(
    *,
    lesson_id: int,
    teacher_user_id: int | None = None,
    actor_chat_id: int | None = None,
) -> bool:
    """Queue a private prompt only for the current lesson owner."""
    from app.models import db
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.lesson_events import _lesson, teacher_lesson_prompt_allowed
    from app.telegram.user_notify import is_notification_enabled_for_user

    lesson = _lesson(int(lesson_id))
    if not lesson or lesson.status != 'completed':
        return False
    owner_id = lesson.teacher_id
    if owner_id is None and lesson.student_id:
        from app.models import Student
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        owners = get_active_tutor_ids_for_student(db.session.get(Student, lesson.student_id))
        owner_id = next(iter(owners)) if len(owners) == 1 else None
    if owner_id is None or not teacher_lesson_prompt_allowed(owner_id, lesson.lesson_id):
        return False
    if not is_notification_enabled_for_user(owner_id, role='teacher', kind='teacher_hw_note_reminder'):
        return False
    student_name = getattr(lesson.student, 'name', None) or 'Ученик'
    msg = ('<b>Урок завершён</b>\n\n'
           f'Ученик: <b>{_esc(student_name)}</b>\n'
           f'Урок: <b>{_esc(lesson.topic or "Занятие")}</b>\n'
           f'Длительность: {int(lesson.duration or 60)} мин\n\n'
           'Оставьте личную заметку по ДЗ и выберите время напоминания.')
    markup = {'inline_keyboard': [[{'text': 'Оставить ДЗ', 'callback_data': f'lesson_hw_note:{lesson.lesson_id}'}]]}
    enqueue_delivery(owner_id, msg, kind='teacher_hw_note_reminder', reply_markup=markup,
                     dedupe_key=f'telegram:lesson-hw-prompt:{lesson.lesson_id}:{owner_id}',
                     meta={'recipient_role': 'teacher', 'lesson_id': lesson.lesson_id,
                           'workspace_lesson_hw_prompt': True}, lesson_id=lesson.lesson_id)
    db.session.commit()
    return True


# ---------------------------------------------------------------------------
# Subscription expiry notification
# ---------------------------------------------------------------------------

def notify_subscription_expiring(
    *, student_user_id: int, days_left: int, subscription_end: str,
) -> bool:
    """Retired in Telegram Next 2.1: replaced by lesson balance accounting."""
    logger.info("notify_subscription_expiring called but retired; student_user_id=%s", student_user_id)
    return False


# ---------------------------------------------------------------------------
# Bug report reply notification
# ---------------------------------------------------------------------------

def notify_bug_report_reply(*, student_chat_id: int, report_id: int, reply_text: str) -> bool:
    """Отправить ученику ответ на баг-репорт (прямой send, не через user_notify)."""
    msg = (
        f'💬 <b>Ответ от команды BooStudy</b>\n\n'
        f'📌 По репорту <b>#{report_id}</b>:\n\n'
        f'{_esc(reply_text)}'
    )
    from app.telegram.user_notify import notify_user_by_chat_id
    return notify_user_by_chat_id(int(student_chat_id), msg, kind='bug_report_reply')


# ---------------------------------------------------------------------------
# Daily digest notification
# ---------------------------------------------------------------------------

def notify_daily_digest(*, student_user_id: int, digest_date: date, lessons_today: list, pending_count: int) -> bool:
    """Утренний дайджест для ученика."""
    from app.telegram.user_notify import notify_user_by_id

    lines = ['☀️ <b>Доброе утро! Твой план на сегодня:</b>', '']

    if lessons_today:
        lines.append('<b>📅 Уроки:</b>')
        for lesson in lessons_today:
            time_str = lesson.get('time', '—')
            topic = _esc((lesson.get('topic') or 'Занятие')[:50])
            lines.append(f'  • {time_str} — {topic}')
        lines.append('')
    else:
        lines.append('📅 Уроков сегодня нет\n')

    if pending_count > 0:
        lines.append(f'📋 Незавершённых заданий: <b>{pending_count}</b>')
    else:
        lines.append('✅ Все задания выполнены!')

    base = (APP_URL or '').rstrip('/')
    if base:
        lines.append(f'\n🔗 {base}')

    msg = '\n'.join(lines)
    return notify_user_by_id(
        int(student_user_id), msg, kind='daily_digest',
        dedupe_key=f'telegram:daily-digest:{student_user_id}:{digest_date.isoformat()}',
    )


def notify_lesson_reminder_response_to_creators(
    *,
    student_user_id: int,
    student_chat_id: int,
    student_username: str | None,
    student_first_name: str | None,
    student_last_name: str | None,
    lesson_id: int | None,
    lesson_topic: str | None,
    lesson_time: str | None,
    response_kind: str,
    response_label: str,
    original_text: str,
) -> int:
    """Сообщить создателям, как ученик ответил на напоминание."""
    from app.models import User, UserProfile
    from app.telegram.user_notify import notify_user_by_chat_id

    username = (student_username or '').strip().lstrip('@')
    full_name = ' '.join(part for part in [student_first_name, student_last_name] if part).strip()
    if username:
        student_tag = f'@{username}'
    elif full_name:
        student_tag = full_name
    else:
        student_tag = f'chat_id {student_chat_id}'

    lesson_ref = f'#{lesson_id}' if lesson_id else '—'
    topic = (lesson_topic or 'Занятие').strip()
    time_line = f'🕐 Начало: <b>{_esc(lesson_time or "—")}</b>\n' if lesson_time else ''

    report = (
        '⏰ <b>Ответ на напоминание об уроке</b>\n\n'
        f'👤 Ученик: <b>{_esc(student_tag)}</b>\n'
        f'🆔 Платформа: <code>{int(student_user_id)}</code>\n'
        f'📚 Урок: <b>{_esc(lesson_ref)}</b>\n'
        f'📄 Тема: <b>{_esc(topic)}</b>\n'
        f'{time_line}'
        f'✅ Ответ: <b>{_esc(response_label)}</b>\n\n'
        '<b>Текст уведомления:</b>\n'
        f'<pre>{html.escape((original_text or "").strip())}</pre>'
    )

    recipients = (
        User.query
        .join(UserProfile, UserProfile.user_id == User.id)
        .filter(UserProfile.telegram_chat_id.isnot(None))
        .filter(User.role.in_(('creator', 'chief_admin')))
        .all()
    )

    sent = 0
    for creator in recipients:
        profile = UserProfile.query.filter_by(user_id=creator.id).first()
        chat_id = getattr(profile, 'telegram_chat_id', None)
        if not chat_id:
            continue
        try:
            if notify_user_by_chat_id(int(chat_id), report, kind='lesson_reminder'):
                sent += 1
        except Exception:
            logger.warning('lesson reminder response report failed creator_id=%s', creator.id, exc_info=True)
    return sent


def notify_lesson_balance_changed(
    *,
    student_user_id: int,
    before: int | None,
    after: int | None,
    reason: str | None = None,
    source: str = 'manual',
) -> bool:
    """
    Сообщить ученику об изменении баланса уроков и при необходимости о низком остатке.

    source:
      - manual: ручное изменение админом/создателем
      - lesson: списание после урока
      - tariff: назначение/продление тарифа
    """
    from app.notifications.service import notify_user

    if after is None:
        return False

    before_val = int(before) if before is not None else None
    after_val = int(after)
    reason_text = (reason or '').strip()

    diff = after_val - (before_val if before_val is not None else after_val)
    if diff == 0:
        return False

    delta_str = f"+{diff}" if diff > 0 else str(diff)
    meta = {
        'delta': delta_str,
        'lessons_remaining': after_val,
        'reason': reason_text,
        'student_user_id': int(student_user_id),
        'recipient_role': 'student',
    }

    def notify_balance(kind, title, body):
        notify_user(int(student_user_id), kind=kind, title=title, body=body, link_url='/billing', meta=meta)
        from app.utils.relationship_scope import get_parent_user_ids_for_student
        for parent_id in get_parent_user_ids_for_student(int(student_user_id)):
            notify_user(parent_id, kind=kind, title=title, link_url='/billing',
                        meta={**meta, 'recipient_role': 'parent'})

    # 1. Notify balance change (creates in-app UserNotification, mirrors to Telegram if enabled)
    notify_balance(
        kind='lesson_balance_changed',
        title='Баланс занятий обновлён',
        body=f'Изменение: {delta_str}. Остаток уроков: {after_val}.' + (f' {reason_text}' if reason_text else ''),
    )

    # 2. Critical threshold warnings (only on deduction, diff < 0)
    if diff < 0:
        crossed_to_zero = (before_val is not None and before_val > 0) and after_val <= 0
        crossed_to_low = (before_val is None or before_val > 2) and (0 < after_val <= 2)

        if crossed_to_zero:
            notify_balance(
                kind='package_exhausted',
                title='Оплаченные уроки закончились',
                body='Баланс уроков исчерпан. Для продолжения занятий пополните баланс.',
            )
        elif crossed_to_low:
            notify_balance(
                kind='low_lessons',
                title='Заканчивается оплаченный пакет',
                body=f'Осталось занятий: {after_val}. Рекомендуем продлить абонемент.',
            )

    try:
        from app.models import db
        db.session.commit()
    except Exception:
        pass
    return True


def notify_teacher_homework_note_reminder(note_id: int) -> bool:
    """Queue the private note only while its owner still has access to the lesson."""
    from app.models import LessonTeacherHomeworkNote
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.lesson_events import teacher_lesson_prompt_allowed
    from app.telegram.user_notify import is_notification_enabled_for_user

    note = LessonTeacherHomeworkNote.query.get(int(note_id))
    if not note or note.is_sent:
        return False

    if (not teacher_lesson_prompt_allowed(note.teacher_user_id, note.lesson_id)
            or not is_notification_enabled_for_user(note.teacher_user_id, role='teacher', kind='teacher_hw_note_reminder')):
        return False

    lesson = note.lesson
    student_name = getattr(lesson.student, 'name', None) if lesson and lesson.student else 'Ученик'
    msg = (f'<b>Напоминание о ДЗ</b>\nУченик: {_esc(student_name)}\n\n'
           f'{_esc((note.homework_text or "").strip())}')
    enqueue_delivery(note.teacher_user_id, msg, kind='teacher_hw_note_reminder',
                     dedupe_key=f'telegram:homework-note:{note_id}', lesson_id=note.lesson_id,
                     meta={'recipient_role': 'teacher', 'lesson_id': note.lesson_id,
                           'note_id': note.note_id, 'workspace_lesson_hw_note': True})
    note.is_sent = True
    from core.db_models import moscow_now
    note.reminder_sent_at = moscow_now()
    return True


# ---------------------------------------------------------------------------
# Submission status hook
# ---------------------------------------------------------------------------

def on_submission_status_changed(submission) -> None:
    """
    Hook вызывается при смене статуса Submission.
    Диспетчеризует нужное Telegram-уведомление.
    """
    from app.constants import SubmissionStatus

    sid = (
        getattr(submission, 'submission_id', None)
        or (submission.get('submission_id') if isinstance(submission, dict) else None)
    )
    status = (
        getattr(submission, 'status', None)
        or (submission.get('status') if isinstance(submission, dict) else None)
    )

    if not sid or not status:
        return
    if isinstance(status, str):
        status = status.strip().upper()

    if status == SubmissionStatus.NEEDS_MANUAL_REVIEW:
        try:
            notify_teacher_manual_review(sid)
        except Exception:
            logger.exception('on_submission_status_changed: notify_teacher_manual_review failed for %s', sid)

    elif status in (SubmissionStatus.SUBMITTED, SubmissionStatus.NEEDS_MANUAL_REVIEW):
        try:
            notify_submission_submitted_to_staff(sid)
        except Exception:
            logger.exception('on_submission_status_changed: notify_submission_submitted_to_staff failed for %s', sid)

    elif status in (SubmissionStatus.GRADED, SubmissionStatus.RETURNED):
        try:
            notify_student_graded(sid)
        except Exception:
            logger.exception('on_submission_status_changed: notify_student_graded failed for %s', sid)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _esc(value: str) -> str:
    return html.escape(str(value)) if value else ''


def _get_teacher_user_id(submission_id: int) -> Optional[int]:
    session = get_session()
    try:
        row = session.execute(text("""
            SELECT a.created_by_id FROM "Submissions" s
            JOIN "Assignments" a ON a.assignment_id = s.assignment_id
            WHERE s.submission_id = :sid
        """), {'sid': submission_id}).fetchone()
        return row[0] if row else None
    except Exception:
        return None
