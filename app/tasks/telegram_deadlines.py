"""Периодические напоминания о дедлайнах сдачи работ (Telegram, антиспам через БД)."""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import timedelta, timezone

from celery_app import celery

logger = logging.getLogger(__name__)


@celery.task(name='app.tasks.telegram_deadlines.telegram_deadline_reminders_task')
def telegram_deadline_reminders_task() -> dict:
    return produce_deadline_reminders()


def produce_deadline_reminders() -> dict:
    from app.models import Submission, Assignment, Student, db
    from core.db_models import SubmissionTelegramDeadlineSent, utc_now, MOSCOW_TZ
    from app.telegram.notifications import _esc
    from app.telegram.user_notify import notify_user_by_id
    from app.telegram.sessions import ecosystem_enabled
    from app.utils.datetime_utc import effective_timezone_name
    from app.utils.lesson_time import lesson_storage_to_local

    now = utc_now()
    sent = 0
    failures = 0
    try:
        q = (
            Submission.query.join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            .join(Student, Student.student_id == Submission.student_id)
            .filter(
                Submission.status.in_(['ASSIGNED', 'IN_PROGRESS', 'RETURNED']),
                Assignment.deadline.isnot(None),
                Assignment.is_active == True,  # noqa: E712  не уведомляем по архивным
                Student.user_id.isnot(None),
            )
        )
        if ecosystem_enabled():
            from sqlalchemy import or_
            from app.telegram import sandbox_scope
            q = q.filter(or_(
                Assignment.deadline.between(now + timedelta(hours=22), now + timedelta(hours=26)),
                Assignment.deadline.between(now + timedelta(minutes=40), now + timedelta(minutes=80)),
            ))
            q = sandbox_scope.scoped(sandbox_scope.scoped(q, Assignment), Student)
        # Materialize rows before entering the loop.
        # Committing inside the loop closes the transaction, so a live server-side
        # cursor would become invalid mid-iteration.
        for sub in q.all():
            try:
                assignment = sub.assignment
                if not assignment or not assignment.deadline or not sub.student or not sub.student.user_id:
                    continue
                dl = assignment.deadline
                if ecosystem_enabled():
                    from app.utils.datetime_utc import coerce_to_utc
                    dl_utc = coerce_to_utc(dl)
                elif getattr(dl, 'tzinfo', None) is None:
                    dl_utc = dl.replace(tzinfo=MOSCOW_TZ).astimezone(timezone.utc)
                else:
                    dl_utc = dl.astimezone(timezone.utc)
                delta = dl_utc - now
                if delta.total_seconds() <= 0:
                    continue
                window_key = None
                if timedelta(hours=22) <= delta <= timedelta(hours=26):
                    window_key = '24h'
                elif timedelta(minutes=40) <= delta <= timedelta(minutes=80):
                    window_key = '1h'
                if not window_key:
                    continue
                if ecosystem_enabled():
                    from app.telegram.user_notify import is_notification_enabled_for_user
                    kind = f'assignment_deadline_{window_key}'
                    uid = int(sub.student.user_id)
                    if not all(is_notification_enabled_for_user(uid, 'student', k)
                               for k in ('assignment_deadline', kind)):
                        continue
                    from app.utils.timezone import format_utc_iso_z
                    meta = {'recipient_role': 'student', 'submission_id': sub.submission_id,
                            'deadline_at': format_utc_iso_z(dl_utc), 'expires_at': format_utc_iso_z(dl_utc)}
                    from app.telegram.reminders import reminder_allowed
                    if not reminder_allowed(uid, kind, meta):
                        continue
                else:
                    kind, meta = 'assignment_deadline', None
                marker = SubmissionTelegramDeadlineSent.query.filter_by(
                    submission_id=sub.submission_id,
                    window_key=window_key,
                ).first()
                legacy_key = f'telegram:deadline:{sub.submission_id}:{window_key}'
                dedupe_key = legacy_key
                if meta:
                    from app.models import TelegramDelivery
                    fingerprint = hashlib.sha256(meta['deadline_at'].encode()).hexdigest()
                    dedupe_key = f'{legacy_key}:{fingerprint}'
                    if TelegramDelivery.query.filter_by(dedupe_key=dedupe_key).first():
                        continue
                    old = TelegramDelivery.query.filter_by(dedupe_key=legacy_key).first()
                    if old and ((old.payload or {}).get('meta') or {}).get('deadline_at') in (None, meta['deadline_at']):
                        continue
                    if marker and not old and not TelegramDelivery.query.filter(
                        TelegramDelivery.dedupe_key.like(legacy_key + ':%')).first():
                        continue
                elif marker:
                    continue

                title = (assignment.title or 'Работа').strip()
                recipient = sub.student.user
                recipient_tz = effective_timezone_name(recipient) if recipient else 'Europe/Moscow'
                deadline_local = lesson_storage_to_local(dl_utc, recipient_tz)
                deadline_line = deadline_local.strftime('%d.%m в %H:%M') if deadline_local else ''
                base = (os.environ.get('APP_URL') or '').strip().rstrip('/')
                link = f'{base}/submissions/{sub.submission_id}' if base else ''
                if window_key == '24h':
                    head = 'Дедлайн через ~24 ч'
                else:
                    head = 'Дедлайн примерно через час'
                msg = (
                    f'⏰ <b>{_esc(head)}</b>\n\n'
                    f'📄 {_esc(title)}\n'
                    f'🗓 До: {_esc(deadline_line)}\n'
                )
                if link:
                    msg += f'\n🔗 {link}'
                reply_markup = None
                if link:
                    reply_markup = {'inline_keyboard': [[{'text': '📄 К работе', 'url': link}]]}
                if meta:
                    from urllib.parse import urlencode
                    from app.telegram.v3.ui import get_mini_app_url
                    mini_app = get_mini_app_url()
                    if mini_app.startswith('https://'):
                        target = mini_app + '?' + urlencode({'section': 'homework', 'context': 'student',
                            'assignment_id': assignment.assignment_id, 'submission_id': sub.submission_id})
                        reply_markup = {'inline_keyboard': [[{'text': 'К работе', 'web_app': {'url': target}}]]}

                uid = int(sub.student.user_id)
                if meta:
                    # Scope and preferences were checked above. Queue during quiet hours so
                    # the outbox can defer or expire the reminder at delivery time.
                    from app.telegram.delivery import enqueue_delivery
                    delivery = enqueue_delivery(uid, msg, kind=kind, reply_markup=reply_markup,
                                                meta=meta, dedupe_key=dedupe_key)
                    queued = delivery.status in {'pending', 'processing', 'retry', 'sent'}
                else:
                    queued = notify_user_by_id(uid, msg, kind=kind, reply_markup=reply_markup, dedupe_key=dedupe_key)
                if queued:
                    if not marker:
                        from sqlalchemy.exc import IntegrityError
                        try:
                            with db.session.begin_nested():
                                db.session.add(SubmissionTelegramDeadlineSent(
                                    submission_id=sub.submission_id, window_key=window_key))
                                db.session.flush()
                        except IntegrityError:
                            if not SubmissionTelegramDeadlineSent.query.filter_by(
                                    submission_id=sub.submission_id, window_key=window_key).first():
                                raise
                    db.session.commit()
                    sent += 1
            except Exception as loop_err:
                db.session.rollback()
                failures += 1
                logger.warning('deadline reminder skip submission %s: %s', getattr(sub, 'submission_id', None), loop_err)
                continue
    except Exception as e:
        logger.error('telegram_deadline_reminders_task: %s', e, exc_info=True)
        return {'ok': False, 'error': str(e), 'sent': sent}
    return {'ok': failures == 0, 'sent': sent}
