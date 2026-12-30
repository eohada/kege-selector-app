"""Durable Telegram outbox: idempotent enqueue, retry and recovery."""
from datetime import timedelta
import hashlib
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError

from core.db_models import TelegramDelivery, UserNotification, UserProfile, db, utc_now
from app.telegram.config import is_delivery_permitted
from app.telegram.notifications import send_telegram_message, send_telegram_photo
from app.telegram.user_notify import (
    _KIND_TO_ATTR, _QUIET_HOURS_BYPASS, _in_quiet_hours,
    normalize_notification_kind, is_notification_enabled_for_user,
)

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
RETRY_DELAYS = (60, 300, 900, 3600, 21600)


def make_dedupe_key(user_id, text, kind=None, notification_id=None):
    raw = json.dumps([int(user_id), normalize_notification_kind(kind), text or '', notification_id], ensure_ascii=False, separators=(',', ':'))
    return 'telegram:%s' % hashlib.sha256(raw.encode()).hexdigest()


def enqueue_delivery(
    user_id,
    text,
    *,
    kind=None,
    notification_id=None,
    priority=None,
    dedupe_key=None,
    reply_markup=None,
    photo_url=None,
    caption=None,
    meta=None,
    lesson_id=None,
    student_id=None,
    disable_notification=False,
):
    kind = normalize_notification_kind(kind) or 'generic'
    from app.telegram.registry import NotificationTypeRegistry, PRIORITY_RANK
    definition = NotificationTypeRegistry.get(kind)
    priority = str(priority or (definition.priority if definition else 'normal')).strip().lower()
    if priority not in PRIORITY_RANK:
        priority = 'normal'
    dedupe_key = dedupe_key or make_dedupe_key(user_id, text, kind, notification_id)
    existing = TelegramDelivery.query.filter_by(dedupe_key=dedupe_key).first()
    if existing:
        return existing
    profile = UserProfile.query.filter_by(user_id=int(user_id)).first()
    payload = {'text': text}
    if disable_notification:
        payload['disable_notification'] = True
    if reply_markup:
        payload['reply_markup'] = reply_markup
    if photo_url:
        payload['photo_url'] = photo_url
        payload['caption'] = caption if caption is not None else text
    if meta:
        payload['meta'] = meta
    if lesson_id is not None:
        payload['lesson_id'] = int(lesson_id)
    if student_id is not None:
        payload['student_id'] = int(student_id)

    row = TelegramDelivery(
        user_id=int(user_id),
        notification_id=notification_id,
        telegram_chat_id=getattr(profile, 'telegram_chat_id', None),
        kind=kind,
        payload=payload,
        priority=priority,
        dedupe_key=dedupe_key,
    )
    try:
        from app.qa.sandbox_mode import is_sandbox_mode, record_sandbox_tg_message
        if is_sandbox_mode() and not (payload or {}).get('skip_sandbox_intercept'):
            # Build the EXACT same Bot API payload that _deliver_one passes to send_telegram_message/photo.
            target_chat = getattr(profile, 'telegram_chat_id', None) or int(user_id)
            if photo_url:
                exact_method = 'sendPhoto'
                exact_payload = {
                    'chat_id': int(target_chat),
                    'photo': photo_url,
                    'caption': caption if caption is not None else str(text or ''),
                    'parse_mode': 'HTML',
                }
                if reply_markup:
                    exact_payload['reply_markup'] = reply_markup
            else:
                exact_method = 'sendMessage'
                exact_payload = {
                    'chat_id': int(target_chat),
                    'text': str(text or ''),
                    'parse_mode': 'HTML',
                    'disable_web_page_preview': True,
                }
                if disable_notification:
                    exact_payload['disable_notification'] = True
                if reply_markup:
                    exact_payload['reply_markup'] = reply_markup
            record_sandbox_tg_message(
                chat_id=target_chat,
                text=str(exact_payload.get('text') if 'text' in exact_payload else exact_payload.get('caption') or ''),
                reply_markup=reply_markup,
                bot_type='main',
                method=exact_method,
                parse_mode='HTML',
                raw_payload=exact_payload,
                event_kind=kind,
            )
            row.status = 'sent'
            if hasattr(row, 'sent_at'):
                row.sent_at = utc_now()
    except Exception as _sb_exc:
        logger.debug('sandbox enqueue_delivery intercept skipped: %s', _sb_exc)
    try:
        with db.session.begin_nested():
            db.session.add(row)
            db.session.flush()
        return row
    except IntegrityError:
        # Another producer won the unique dedupe race. The savepoint keeps the
        # caller's outer transaction usable; return the canonical row.
        existing = TelegramDelivery.query.filter_by(dedupe_key=dedupe_key).first()
        if existing:
            return existing
        raise


def enqueue_direct_delivery(user_id, chat_id, text, *, kind='demo_lead', dedupe_key=None, reply_markup=None):
    """Queue a message to an explicit operational chat without using user preferences.

    This is used for server-owned destinations such as the demo lead inbox.
    The lead is already persisted before this function is called; a Telegram
    outage therefore cannot roll back or hide the lead.
    """
    dedupe_key = dedupe_key or make_dedupe_key(user_id, text, kind)
    row = enqueue_delivery(
        user_id,
        text,
        kind=kind,
        priority='high',
        dedupe_key=dedupe_key,
        reply_markup=reply_markup,
    )
    row.telegram_chat_id = int(chat_id)
    row.payload = {
        'text': text,
        'direct_chat_id': int(chat_id),
        **({'reply_markup': reply_markup} if reply_markup else {}),
    }
    db.session.commit()
    return row


def claim_due_deliveries(limit=50, *, user_ids=None):
    from app.telegram.config import is_kill_switch_active
    from app.telegram.registry import PRIORITY_RANK
    if is_kill_switch_active():
        logger.info('telegram_delivery_claim_suppressed_by_emergency_kill_switch')
        return []

    now = utc_now()
    query = (
        TelegramDelivery.query
        .filter(TelegramDelivery.status.in_(['pending', 'retry']), TelegramDelivery.next_attempt_at <= now)
        .order_by(case(PRIORITY_RANK, value=func.lower(TelegramDelivery.priority),
                       else_=PRIORITY_RANK['normal']).desc(),
                  TelegramDelivery.created_at.asc(), TelegramDelivery.delivery_id.asc())
    )
    if user_ids is not None:
        query = query.filter(TelegramDelivery.user_id.in_(user_ids))
    # SQLite does not support FOR UPDATE SKIP LOCKED
    if db.engine.dialect.name != 'sqlite':
        query = query.with_for_update(skip_locked=True)

    rows = query.limit(int(limit)).all()
    for row in rows:
        row.status = 'processing'
        row.processing_started_at = now
        row.last_attempt_at = now
        row.attempt_count = int(row.attempt_count or 0) + 1
    db.session.commit()
    logger.info('telegram_delivery_claimed count=%s limit=%s', len(rows), limit)
    return [row.delivery_id for row in rows]


def _quiet_release(profile):
    from app.utils.timezone import LEGACY_TIMEZONE
    now = datetime.now(timezone.utc)
    start = getattr(profile, 'tg_quiet_hours_start', None)
    end = getattr(profile, 'tg_quiet_hours_end', None)
    if start is None or end is None:
        return now + timedelta(hours=1)
    release = now.astimezone(LEGACY_TIMEZONE).replace(minute=0, second=0, microsecond=0)
    for _ in range(25):
        release += timedelta(hours=1)
        hour = release.hour
        quiet = (start <= hour < end) if start <= end else (hour >= start or hour < end)
        if not quiet:
            return release.astimezone(timezone.utc)
    return now + timedelta(hours=1)


def _finish(row, status, error=None, next_attempt_at=None):
    row.status = status
    row.last_error = (str(error)[:1000] if error else None)
    if next_attempt_at:
        row.next_attempt_at = next_attempt_at
    if status == 'sent':
        row.sent_at = utc_now()
        if row.notification_id:
            n = db.session.get(UserNotification, row.notification_id)
            if n:
                n.telegram_sent = True
    elif status == 'simulated':
        row.sent_at = utc_now()
        if row.notification_id:
            n = db.session.get(UserNotification, row.notification_id)
            if n:
                n.telegram_sent = False
    db.session.commit()
    logger.info('telegram_delivery_finished delivery_id=%s status=%s attempts=%s', row.delivery_id, status, row.attempt_count)
    try:
        import re as _re
        from app.telemetry.product_events import emit_telegram_event
        ev_status = 'ok' if status in {'sent', 'simulated', 'cancelled'} else ('warning' if status == 'retry' else 'error')
        meta = (row.payload or {}).get('meta') or {}
        err_str = str(error or '')
        err_code = ''
        if status in {'failed', 'retry'}:
            for code_tag in ('429', '403', '400', '500', '502', '503'):
                if code_tag in err_str:
                    err_code = f'TG_{code_tag}'
                    break
            if not err_code:
                err_code = 'TG_DELIVERY_FAILED' if status == 'failed' else 'TG_DELIVERY_RETRY'
        _KIND_LABELS = {
            'timespace_reminder': 'Напоминание',
            'lesson_scheduled': 'Новый урок',
            'lesson_rescheduled': 'Перенос урока',
            'lesson_cancelled': 'Отмена урока',
            'lesson_reminder': 'Напоминание об уроке',
            'lesson_started': 'Урок начался',
            'assignment_assigned': 'Новое ДЗ',
            'assignment_graded': 'Проверка работы',
            'homework_checked': 'Проверка работы',
            'homework_returned': 'Возврат ДЗ',
            'assignment_submitted': 'Сдача ДЗ',
            'teacher_homework_submitted': 'Сдача ДЗ',
            'teacher_hw_note_reminder': 'Заметка к уроку',
            'achievement': 'Достижение',
            'storage_file_shared': 'Файл в хранилище',
            'operational_alert': 'Системное уведомление',
            'bug_report_reply': 'Ответ поддержки',
        }
        kind_label = _KIND_LABELS.get(str(row.kind or '').lower(), str(row.kind or 'Уведомление'))
        action_text = f'Уведомление: {kind_label}' if status == 'sent' else f'Ошибка отправки: {kind_label} ({status})'
        raw_text = str((row.payload or {}).get('text') or '')
        clean_text = _re.sub(r'<[^>]+>', ' ', raw_text)
        clean_text = _re.sub(r'\s+', ' ', clean_text).strip()
        clean_text = _re.sub(r'\bBS-[A-Z0-9]{4,12}\b', 'BS-***', clean_text, flags=_re.IGNORECASE)
        preview = clean_text[:160]
        target_text = preview or f'delivery #{row.delivery_id}'
        if status in {'failed', 'retry'} and err_str:
            target_text = f'{target_text} — {err_str[:120]}'
        recipient_user = db.session.get(User, int(row.user_id)) if row.user_id else None
        recipient_role = meta.get('recipient_role') or (getattr(recipient_user, 'role', None) if recipient_user else None) or 'system'
        recipient_name = ''
        if recipient_user:
            uname = getattr(recipient_user, 'username', None)
            full_name = getattr(recipient_user, 'full_name', None) or getattr(recipient_user, 'name', None) or ''
            recipient_name = f"{full_name} (@{uname}, #{recipient_user.id})".strip() if uname else f"{full_name} (#{recipient_user.id})".strip()
        emit_telegram_event(
            action=action_text,
            actor_role=recipient_role,
            actor_id=row.user_id,
            actor_name=recipient_name or None,
            section='ТГ-бот · Уведомления',
            target=target_text,
            status=ev_status,
            error_summary=err_str[:300] if status in {'failed', 'retry'} else '',
            error_code=err_code,
            technical={
                'delivery_id': row.delivery_id,
                'kind': row.kind,
                'status': status,
                'attempt_count': int(row.attempt_count or 0),
                'chat_id': row.telegram_chat_id,
            },
        )
    except Exception:
        pass


def validate_delivery_freshness(row: TelegramDelivery) -> tuple[bool, str | None]:
    """Verify event validity and pre-send object state before dispatching.

    Enforces managed event validity policies:
    1. Check expires_at (if explicitly provided in payload or payload['meta']).
    2. Check lesson state (if lesson_id present: lesson exists, not cancelled, reminder not in past).
    3. Check submission state (if submission_id present: submission exists, not already graded for review alerts).
    4. Check family tie state (if student-specific notification to parent: tie exists and is confirmed).
    """
    now = utc_now()
    payload = row.payload or {}
    meta = payload.get('meta') or {}
    if meta.get('workspace_lesson_hw_prompt'):
        from app.telegram.lesson_events import teacher_lesson_prompt_allowed
        if (row.kind != 'teacher_hw_note_reminder'
                or not teacher_lesson_prompt_allowed(row.user_id, meta.get('lesson_id'))):
            return False, 'lesson_hw_prompt_scope_changed'
    if meta.get('workspace_lesson_hw_note'):
        from app.models import LessonTeacherHomeworkNote
        from app.telegram.lesson_events import teacher_lesson_prompt_allowed
        note = db.session.get(LessonTeacherHomeworkNote, meta.get('note_id'), populate_existing=True) if meta.get('note_id') else None
        if (row.kind != 'teacher_hw_note_reminder' or not note or note.teacher_user_id != row.user_id
                or note.lesson_id != meta.get('lesson_id') or not teacher_lesson_prompt_allowed(row.user_id, note.lesson_id)):
            return False, 'lesson_hw_note_scope_changed'
    if meta.get('workspace_lesson_event'):
        from app.telegram.lesson_events import student_lesson_started_allowed
        if (row.kind != 'lesson_started_student'
                or not student_lesson_started_allowed(row.user_id, meta.get('lesson_id'))):
            return False, 'lesson_start_scope_changed'
    from app.telegram.registry import WORKSPACE_REMINDER_KINDS
    if row.kind in WORKSPACE_REMINDER_KINDS:
        from app.telegram.reminders import reminder_allowed
        if not reminder_allowed(row.user_id, row.kind, meta):
            return False, 'reminder_scope_changed'
    # Older queued child events may lack a recipient role or a verified family scope.
    # They cannot be safely reconstructed from an ambiguous legacy student ID.
    if (payload.get('student_id') or meta.get('student_id')) and not meta.get('recipient_role'):
        from core.db_models import User
        recipient = db.session.get(User, row.user_id)
        if recipient and recipient.is_parent():
            return False, 'family tie unconfirmed or revoked'
    if meta.get('recipient_role') == 'parent' and row.kind != 'workspace_digest':
        from app.telegram.family_access import FAMILY_EVENTS, parent_recipient_allowed
        if row.kind not in FAMILY_EVENTS and (not meta.get('family_safe') or
                not parent_recipient_allowed(row.user_id, row.kind, meta)):
            return False, 'family_scope_changed'
    scoped_lesson_kinds = {'lesson_scheduled', 'lesson_rescheduled', 'lesson_cancelled',
                           'lesson_reminder', 'lesson_material_added'}
    scoped_balance_kinds = {'lesson_balance_changed', 'low_lessons', 'package_exhausted'}
    role = meta.get('recipient_role')
    if ((row.kind in scoped_lesson_kinds and role in {'student', 'parent', 'teacher', 'tutor'}
         and (payload.get('lesson_id') or meta.get('lesson_id')))
            or (row.kind in scoped_balance_kinds and role in {'student', 'parent'})):
        from app.telegram.notification_templates import workspace_notification_target
        scoped_meta = dict(meta)
        if row.kind in scoped_lesson_kinds:
            if (payload.get('lesson_id') and meta.get('lesson_id')
                    and str(payload['lesson_id']) != str(meta['lesson_id'])):
                return False, 'lesson_scope_changed'
            scoped_meta['lesson_id'] = payload.get('lesson_id') or meta.get('lesson_id')
        if not workspace_notification_target(row.user_id, role, row.kind, scoped_meta):
            return False, 'lesson_scope_changed' if row.kind in scoped_lesson_kinds else 'balance_scope_changed'
    if row.kind == 'family_learning_comment':
        from app.family_comments import comment_recipient_allowed
        if not comment_recipient_allowed(row.user_id, meta):
            return False, 'family_comment_revoked'
    if meta.get('workspace_lesson_rsvp'):
        from app.telegram.lesson_rsvp import rsvp_recipient_allowed
        if not rsvp_recipient_allowed(row.user_id, meta):
            return False, 'lesson_rsvp_scope_changed'
    if row.kind == 'workspace_digest':
        from app.telegram.digests import digest_allowed
        if not digest_allowed(row.user_id, meta):
            return False, 'digest_scope_changed'

    # 1. Check explicit expiration timestamp
    expires_at_raw = payload.get('expires_at') or meta.get('expires_at')
    if expires_at_raw:
        try:
            if isinstance(expires_at_raw, (int, float)):
                exp_dt = datetime.fromtimestamp(expires_at_raw, tz=timezone.utc)
            elif isinstance(expires_at_raw, str):
                from app.utils.datetime_utc import coerce_to_utc
                exp_dt = coerce_to_utc(expires_at_raw)
            else:
                exp_dt = expires_at_raw
            if exp_dt and now > exp_dt:
                return False, 'expired_by_policy'
        except Exception:
            pass

    # 2. Re-validate Lesson object state
    lesson_id = payload.get('lesson_id') or meta.get('lesson_id')
    if lesson_id is not None:
        try:
            from core.db_models import Lesson
            lesson = db.session.get(Lesson, int(lesson_id))
            if not lesson:
                return False, 'lesson_not_found'
            if getattr(lesson, 'status', None) == 'cancelled' and row.kind in ('lesson_reminder', 'lesson_scheduled', 'lesson_rescheduled'):
                return False, 'lesson_cancelled'
            if row.kind in ('lesson_reminder', 'lesson_scheduled', 'lesson_rescheduled'):
                l_date = getattr(lesson, 'lesson_date', None)
                if l_date is not None:
                    from app.utils.datetime_utc import coerce_to_utc
                    l_dt = coerce_to_utc(l_date)
                    if l_dt and now > l_dt:
                        return False, 'lesson_already_started'
        except Exception as e:
            logger.debug('Error checking lesson state for delivery %s: %s', row.delivery_id, e)
            return False, 'lesson_validation_failed'

    # 3. Re-validate Submission object state
    submission_id = payload.get('submission_id') or meta.get('submission_id')
    if submission_id is not None:
        try:
            from core.db_models import Submission
            sub = db.session.get(Submission, int(submission_id))
            if not sub:
                return False, 'submission_not_found'
            if row.kind in ('teacher_homework_submitted', 'homework_submitted', 'review_queue'):
                sub_status = str(getattr(sub, 'status', '')).upper()
                # Auto-grading on submit can set status='GRADED' and graded_at=submitted_at
                # immediately while results_published_at is still NULL. Never cancel the
                # teacher's submission alert unless a teacher actually published the review.
                published_at = getattr(sub, 'results_published_at', None)
                if published_at is not None and sub_status in ('CHECKED', 'GRADED', 'COMPLETED'):
                    return False, 'submission_already_graded'
        except Exception as e:
            logger.debug('Error checking submission state for delivery %s: %s', row.delivery_id, e)
            return False, 'submission_validation_failed'

    # 4. Re-validate FamilyTie state
    student_id = payload.get('student_id') or meta.get('student_id')
    if student_id and meta.get('recipient_role') == 'parent':
        try:
            from app.models import FamilyTie, Student
            student = db.session.get(Student, int(student_id))
            if not student or not student.user_id:
                return False, 'student_not_found'
            tie = FamilyTie.query.filter_by(parent_id=row.user_id, student_id=student.user_id, is_confirmed=True).first()
            if not tie:
                return False, 'family tie unconfirmed or revoked'
        except Exception as e:
            logger.debug('Error checking family tie for delivery %s: %s', row.delivery_id, e)
            return False, 'family_validation_failed'

    # 5. Validity policies: deferred deliveries (quiet hours, scheduled retry) must never expire prematurely
    if row.next_attempt_at:
        from app.utils.datetime_utc import coerce_to_utc
        next_att = coerce_to_utc(row.next_attempt_at)
        if next_att and next_att > now:
            return True, None

    # Transient reminders without a lesson object expire after 24h
    if row.kind == 'lesson_reminder' and lesson_id is None and row.created_at:
        try:
            from app.utils.datetime_utc import coerce_to_utc
            c_dt = coerce_to_utc(row.created_at)
            if c_dt and (now - c_dt).total_seconds() > 24 * 3600:
                return False, 'expired_by_policy'
        except Exception:
            pass

    return True, None


def deliver_one(delivery_id):
    return _deliver_one(delivery_id)


def deliver_sandbox_one(delivery_id, sender, allowed_ids):
    """Use only the separately verified Sandbox bot for explicitly seeded QA accounts."""
    import os
    from app.models import User
    from app.telegram import sandbox_scope

    if (not sandbox_scope.enabled() or os.environ.get('TELEGRAM_DELIVERY_DISABLED') != '1'
            or os.environ.get('TELEGRAM_SANDBOX_POLLER_ENABLED') != '1' or not callable(sender)):
        return {'ok': False, 'status': 'skipped'}
    raw = os.environ.get('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '').split(',')
    if (not raw or any(not item.isascii() or not item.isdigit() or len(item) > 19 for item in raw)
            or frozenset(map(int, raw)) != frozenset(allowed_ids)):
        return {'ok': False, 'status': 'skipped'}
    row = db.session.get(TelegramDelivery, delivery_id)
    if not row or row.status != 'processing':
        return {'ok': False, 'status': 'skipped'}
    user = User.query.filter(User.id == row.user_id, User.id.in_(sandbox_scope.users()), User.is_active.is_(True)).first()
    profile = UserProfile.query.filter_by(user_id=row.user_id).first() if user else None
    if not profile or profile.telegram_chat_id not in allowed_ids:
        return {'ok': False, 'status': 'skipped'}
    if ((row.payload or {}).get('direct_chat_id') is not None
            or row.telegram_chat_id != profile.telegram_chat_id):
        _finish(row, 'cancelled', 'Sandbox recipient changed or direct delivery is forbidden')
        return {'ok': False, 'status': 'cancelled'}
    expected_chat = profile.telegram_chat_id

    def guarded_sender(chat_id, payload):
        if chat_id != expected_chat or chat_id not in allowed_ids:
            return {'ok': False, 'error_code': 400, 'description': 'Sandbox recipient changed'}
        return sender(chat_id, payload)

    return _deliver_one(delivery_id, sandbox_sender=guarded_sender)


def _deliver_one(delivery_id, *, sandbox_sender=None):
    row = db.session.get(TelegramDelivery, delivery_id)
    if not row or row.status != 'processing':
        return {'ok': False, 'status': 'skipped'}
    direct_chat_id = (row.payload or {}).get('direct_chat_id')
    profile = UserProfile.query.filter_by(user_id=row.user_id).first()
    if not direct_chat_id:
        chat_id = getattr(profile, 'telegram_chat_id', None)
        if not chat_id:
            _finish(row, 'cancelled', 'telegram chat is not linked')
            return {'ok': False, 'status': 'cancelled'}
    else:
        chat_id = int(direct_chat_id)

    if not direct_chat_id and not getattr(profile, 'telegram_notifications_enabled', False):
        _finish(row, 'cancelled', 'telegram notifications disabled')
        return {'ok': False, 'status': 'cancelled'}

    # Check if the user previously blocked the bot and hasn't unblocked (/start) yet
    if not direct_chat_id and getattr(profile, 'telegram_blocked_at', None) is not None:
        _finish(row, 'failed', 'bot blocked by user (awaiting user unblock /start)')
        return {'ok': False, 'status': 'failed', 'reason': 'bot_blocked'}

    # Verify event validity and pre-send object state (lesson cancelled, tie revoked, etc.)
    is_valid, cancel_reason = validate_delivery_freshness(row)
    if not is_valid:
        logger.info('telegram_delivery_invalidated delivery_id=%s reason=%s', row.delivery_id, cancel_reason)
        _finish(row, 'cancelled', f'invalidated: {cancel_reason}')
        return {'ok': False, 'status': 'cancelled', 'reason': cancel_reason}

    # Respect granular user preferences and role-based opt-outs
    meta = (row.payload or {}).get('meta') or {}
    role = meta.get('recipient_role') or meta.get('role')
    if role == 'tutor':
        role = 'teacher'
    if not direct_chat_id and not is_notification_enabled_for_user(row.user_id, role=role, kind=row.kind):
        _finish(row, 'cancelled', f'notification kind disabled by user preference: {row.kind} (role: {role})')
        return {'ok': False, 'status': 'cancelled', 'reason': 'disabled_by_preference'}

    if not direct_chat_id and row.kind not in _QUIET_HOURS_BYPASS and _in_quiet_hours(profile):
        row.status = 'retry'
        row.next_attempt_at = _quiet_release(profile)
        db.session.commit()
        return {'ok': False, 'status': 'deferred_quiet_hours'}

    # Emergency Kill Switch guard: safely pause delivery and keep in queue without finishing
    from app.telegram.config import is_kill_switch_active
    if is_kill_switch_active():
        logger.warning('telegram_delivery_paused_by_emergency_kill_switch delivery_id=%s', row.delivery_id)
        row.status = 'retry'
        row.next_attempt_at = utc_now() + timedelta(seconds=60)
        row.last_error = 'paused: emergency kill switch active'
        db.session.commit()
        return {'ok': False, 'status': 'paused', 'paused': True}

    # Safety guard: Dev allowlist enforcement
    if sandbox_sender is None and not is_delivery_permitted(chat_id, user_id=row.user_id):
        logger.info('telegram_delivery_dev_dry_run delivery_id=%s user_id=%s chat_id=%s (simulated mode)', row.delivery_id, row.user_id, chat_id)
        _finish(row, 'simulated', error='[dev_dry_run] delivered simulated (dry-run mode active)')
        return {'ok': True, 'status': 'simulated', 'dry_run': True}

    retry_delay = 0
    try:
        if sandbox_sender is not None:
            result = sandbox_sender(int(chat_id), row.payload or {})
        elif row.payload.get('photo_url'):
            result = send_telegram_photo(
                int(chat_id),
                row.payload.get('photo_url'),
                caption=row.payload.get('caption'),
                parse_mode='HTML',
            )
        else:
            result = send_telegram_message(
                int(chat_id),
                row.payload.get('text', ''),
                reply_markup=row.payload.get('reply_markup'),
                disable_notification=bool((row.payload or {}).get('disable_notification')),
            )
        if result and result.get('ok'):
            msg_id = (result.get('result') or {}).get('message_id') if isinstance(result.get('result'), dict) else None
            if msg_id is not None:
                new_payload = dict(row.payload or {})
                new_payload['provider_message_id'] = int(msg_id)
                row.payload = new_payload
            _finish(row, 'sent')
            return {'ok': True, 'status': 'sent', 'provider_message_id': msg_id}
        code = (result or {}).get('error_code')
        description = (result or {}).get('description', 'telegram rejected message')
        retryable = code == 429 or (isinstance(code, int) and code >= 500)
        if code == 429:
            try:
                retry_delay = min(86400, max(0, int((result or {}).get('retry_after') or 0)))
            except (TypeError, ValueError, OverflowError):
                retry_delay = 0
        if not retryable:
            if code == 403 or (isinstance(description, str) and 'blocked' in description.lower()):
                logger.warning('telegram_user_blocked_bot delivery_id=%s', row.delivery_id)
                if profile:
                    profile.telegram_blocked_at = utc_now()
                    db.session.commit()
            _finish(row, 'failed', description)
            return {'ok': False, 'status': 'failed'}
        raise RuntimeError(description)
    except Exception as exc:
        if row.attempt_count >= MAX_ATTEMPTS:
            _finish(row, 'failed', exc)
            return {'ok': False, 'status': 'failed'}
        delay = max(retry_delay, RETRY_DELAYS[min(row.attempt_count - 1, len(RETRY_DELAYS) - 1)])
        _finish(row, 'retry', exc, utc_now() + timedelta(seconds=delay))
        return {'ok': False, 'status': 'retry'}


def recover_stale_processing(timeout_minutes=10, *, user_ids=None):
    cutoff = utc_now() - timedelta(minutes=timeout_minutes)
    query = TelegramDelivery.query.filter_by(status='processing').filter(TelegramDelivery.processing_started_at < cutoff)
    if user_ids is not None:
        query = query.filter(TelegramDelivery.user_id.in_(user_ids))
    rows = query.all()
    for row in rows:
        row.status = 'retry'
        row.next_attempt_at = utc_now()
        row.last_error = 'recovered stale processing claim'
    db.session.commit()
    return len(rows)


def invalidate_pending_lesson_deliveries(lesson_id: int, reason: str = 'lesson_rescheduled', *, commit: bool = True) -> int:
    """Cancels any pending or retrying deliveries for a given lesson (e.g. after reschedule or cancellation)."""
    deliveries = TelegramDelivery.query.filter(
        TelegramDelivery.status.in_(['pending', 'retry']),
        TelegramDelivery.kind.in_(['lesson_reminder', 'lesson_scheduled', 'lesson_rescheduled'])
    ).all()
    count = 0
    lid_str = str(lesson_id)
    for d in deliveries:
        payload = d.payload or {}
        p_lid = payload.get('lesson_id') or (payload.get('meta') or {}).get('lesson_id')
        if p_lid == lesson_id or (p_lid is None and lid_str in json.dumps(payload)):
            d.status = 'cancelled'
            d.last_error = f'invalidated: {reason}'
            count += 1
    if count and commit:
        db.session.commit()
        logger.info('invalidated_lesson_deliveries lesson_id=%s count=%s reason=%s', lesson_id, count, reason)
    return count
