from __future__ import annotations

import html
import hashlib
import json
import logging
import os
from typing import Iterable
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

from flask import current_app, has_app_context

from app.models import db, User, Student, UserNotification, FamilyTie, Tasks, PendingAssignmentNotification, Lesson, moscow_now, BotAdmin
from app.runtime_state import get_json, set_json
from app.utils.relationship_scope import get_parent_user_ids_for_student

logger = logging.getLogger(__name__)

ASSIGNMENT_NOTIFY_DEBOUNCE_SECONDS = 300
NOTIFICATION_DEDUPE_SECONDS = 120


def _json_safe_notification_meta(meta: dict | None) -> dict | None:
    """Normalize temporal metadata before storing it in JSON-backed records."""
    if meta is None:
        return None
    if not isinstance(meta, dict):
        raise TypeError('Notification metadata must be a dictionary.')

    def serialize(value):
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        raise TypeError(f'Unsupported notification metadata value: {type(value).__name__}')

    try:
        return json.loads(json.dumps(meta, ensure_ascii=False, default=serialize))
    except (TypeError, ValueError) as exc:
        raise ValueError('Notification metadata must contain JSON-compatible values; dates are stored as ISO 8601 strings.') from exc


def _absolute_link_url(link_url: str | None) -> str | None:
    raw = (link_url or '').strip()
    if not raw:
        return None
    if raw.startswith(('http://', 'https://')):
        return raw
    base = (os.environ.get('APP_URL') or '').strip()
    if not base and has_app_context():
        base = (current_app.config.get('APP_URL') or current_app.config.get('BASE_URL') or '').strip()
    if not base:
        return raw
    return urljoin(base.rstrip('/') + '/', raw.lstrip('/'))


def _notification_dedupe_key(user_id: int, kind: str, title: str, body: str | None, link_url: str | None, meta: dict | None) -> str:
    payload = {
        'user_id': int(user_id),
        'kind': kind or 'generic',
        'title': title or '',
        'body': body or '',
        'link_url': link_url or '',
        'meta': meta or {},
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha1(raw.encode('utf-8')).hexdigest()
    return f'notification:dedupe:{digest}'


def _recent_duplicate_notification(user_id: int, kind: str, title: str, body: str | None, link_url: str | None, meta: dict | None) -> bool:
    key = _notification_dedupe_key(user_id, kind, title, body, link_url, meta)
    try:
        if get_json(key):
            return True
        set_json(key, {'seen': True}, ttl_seconds=NOTIFICATION_DEDUPE_SECONDS)
    except Exception:
        pass
    return False


def _get_student_user(student: Student) -> User | None:
    if not student:
        return None
    if getattr(student, 'user_id', None):
        u = User.query.get(student.user_id)
        if u and u.role == 'student':
            return u
    try:
        u = User.query.get(student.student_id)
        if u and u.role == 'student':
            return u
    except Exception:
        pass
    return None


def _get_parent_user_ids_for_student_user(student_user_id: int) -> list[int]:
    try:
        return get_parent_user_ids_for_student(student_user_id)
    except Exception as e:
        logger.warning(f"Failed to load FamilyTies for student_user_id={student_user_id}: {e}")
        return []


def notify_user(user_id: int, *, kind: str, title: str, body: str | None = None, link_url: str | None = None, meta: dict | None = None) -> None:
    meta = _json_safe_notification_meta(meta)
    u = User.query.get(user_id)
    if u and (getattr(u, 'is_demo_user', False) or not getattr(u, 'is_active', True)):
        return
    # Check the actor before removing private fields from the family payload.
    actor_uid = meta.get('actor_user_id') if isinstance(meta, dict) else None
    if u and not getattr(u, 'is_qa_pool', False) and actor_uid is not None:
        try:
            actor_u = User.query.get(int(actor_uid))
            if actor_u and getattr(actor_u, 'is_qa_pool', False):
                return
        except (ValueError, TypeError, OverflowError):
            return
    if u and u.role == 'parent' and not (meta or {}).get('recipient_role'):
        from app.telegram.family_access import parent_event_area
        if parent_event_area(kind) or kind == 'lesson_comment':
            meta = {**(meta or {}), 'recipient_role': 'parent'}
    if meta and meta.get('recipient_role') == 'parent':
        from app.telegram.family_access import (
            DIRECT_REQUEST_REPLY_EVENTS,
            FAMILY_EVENTS,
            parent_recipient_allowed,
            parent_student_name,
        )
        direct_reply_allowed = False
        if kind in DIRECT_REQUEST_REPLY_EVENTS:
            from core.db_models import CallRequest, LessonRescheduleRequest
            try:
                call_req_id = meta.get('call_request_id')
                resc_req_id = meta.get('reschedule_request_id')
                if call_req_id:
                    cr = db.session.get(CallRequest, int(call_req_id))
                    direct_reply_allowed = bool(cr and int(cr.created_by_user_id) == int(user_id))
                elif resc_req_id:
                    rr = db.session.get(LessonRescheduleRequest, int(resc_req_id))
                    direct_reply_allowed = bool(rr and int(rr.requested_by_user_id) == int(user_id))
            except (TypeError, ValueError):
                direct_reply_allowed = False
            if not direct_reply_allowed:
                return
        elif kind not in FAMILY_EVENTS:
            if not parent_recipient_allowed(user_id, kind, meta):
                return
            # A parent receives an event notice, never a private teacher comment or chat text.
            original = meta
            allowed_keys = {
                'recipient_role', 'student_id', 'student_user_id', 'lesson_id', 'assignment_id',
                'submission_id', 'lesson_task_id', 'material_id', 'comment_id', 'status', 'start_time', 'old_start_time', 'source',
            }
            if str(kind or '').lower() == 'assignment_assigned':
                allowed_keys |= {
                    'assignment_title', 'assignment_type', 'tasks_count', 'task_numbers',
                    'unnumbered_tasks_count', 'deadline', 'deadline_at',
                }
            meta = {k: v for k, v in original.items() if k in allowed_keys}
            if str(kind or '').lower() == 'assignment_assigned':
                # Rebuild parent body strictly from safe exam task-number counts (never free-form teacher notes).
                safe_summary = _format_summary_from_counts_meta(meta)
                if safe_summary:
                    atype_label = {
                        'homework': 'Домашняя работа',
                        'classwork': 'Классная работа',
                        'exam': 'Проверочная работа',
                        'test': 'Проверочная работа',
                        'manual_review': 'Работа без правильных ответов',
                    }.get(str(meta.get('assignment_type') or '').strip().lower())
                    body = f'{atype_label}: {safe_summary}' if atype_label else safe_summary
                else:
                    body = None
            else:
                body = None
            from app.telegram.family_access import parent_event_area
            if parent_event_area(kind) == 'finance':
                remaining = original.get('lessons_remaining')
                if isinstance(remaining, int) and not isinstance(remaining, bool):
                    meta['lessons_remaining'] = remaining
                try:
                    delta = int(original.get('delta'))
                    meta['delta'] = f'{delta:+d}'
                except (TypeError, ValueError, OverflowError):
                    pass
            meta['family_safe'] = True
            meta['student_name'] = parent_student_name(meta)
    link_url = _absolute_link_url(link_url)
    if _recent_duplicate_notification(user_id, kind, title, body, link_url, meta):
        logger.info('Skipped duplicate notification user_id=%s kind=%s title=%s', user_id, kind, title)
        return

    n = UserNotification(
        user_id=user_id,
        kind=kind or 'generic',
        title=title,
        body=body,
        link_url=link_url,
        meta=meta,
    )
    db.session.add(n)
    try:
        from app.realtime.events import emit_notification_created
        emit_notification_created(
            user_id=user_id,
            notification_id=getattr(n, 'id', None),
            kind=kind or 'generic',
            title=title or '',
            body=body,
            link_url=link_url,
            actor_id=int(actor_uid) if actor_uid is not None else None,
            defer_to_commit=True,
        )
    except Exception:
        pass

    # Mirror important in-app notifications to Telegram when the user has it enabled.
    # This keeps the platform notification model and Telegram delivery in sync.
    try:
        from app.telegram.delivery import enqueue_delivery
        from app.telegram.notification_templates import render_telegram_notification
        from app.telegram.event_policy import EventContext, should_suppress_notification

        actor_id = meta.get('actor_user_id') if meta else None
        event_ctx = EventContext(
            event_kind=kind,
            actor_user_id=int(actor_id) if actor_id is not None else None,
            actor_role=meta.get('actor_role') if meta else None,
            subject_user_id=meta.get('student_user_id') or meta.get('student_id') if meta else None,
            entity_type=meta.get('entity_type') if meta else None,
            entity_id=meta.get('entity_id') or meta.get('lesson_id') or meta.get('assignment_id') if meta else None,
            batch_id=meta.get('batch_id') if meta else None,
            source=meta.get('source', 'web') if meta else 'web',
        )
        suppress, reason = should_suppress_notification(
            event_ctx,
            int(user_id),
            recipient_role=meta.get('recipient_role') if meta else None,
        )
        if suppress:
            logger.info(
                "telegram_notification_mirror_suppressed user_id=%s kind=%s reason=%s",
                user_id, kind, reason,
            )
            return

        from app.telegram.user_notify import is_notification_enabled_for_user
        recipient_role = meta.get('recipient_role') if meta else None
        if not is_notification_enabled_for_user(int(user_id), role=recipient_role, kind=kind):
            logger.info(
                "telegram_notification_mirror_suppressed_by_preference user_id=%s kind=%s role=%s",
                user_id, kind, recipient_role,
            )
            return

        telegram_text, reply_markup = render_telegram_notification(
            user_id=int(user_id),
            kind=kind,
            title=title,
            body=body,
            link_url=link_url,
            meta=meta,
        )
        db.session.flush()
        enqueue_delivery(
            int(user_id),
            telegram_text,
            kind=kind,
            notification_id=n.notification_id,
            reply_markup=reply_markup,
            meta=meta,
            lesson_id=meta.get('lesson_id') if meta else None,
            student_id=meta.get('student_id') if meta else None,
        )
    except Exception as e:
        # Do not commit an in-app notification without its durable outbox row.
        # The Telegram HTTP call happens later in Celery, outside this DB
        # transaction, so transport failure still cannot break the domain write.
        logger.error('Could not enqueue Telegram mirror for notification user_id=%s kind=%s: %s', user_id, kind, e, exc_info=True)
        raise


def notify_family_tie(parent_id: int, student_id: int, *, kind: str, title: str, body: str | None = None, tie_id: int | None = None, meta: dict | None = None) -> None:
    """Unified notification helper for parent/student relation events."""
    payload = dict(meta or {})
    if tie_id is not None:
        payload.setdefault('tie_id', tie_id)

    parent_body = body
    student_body = body
    if kind == 'family_link_created':
        parent_body = body or 'Создана связь с ребёнком.'
        student_body = body or 'К вашему аккаунту привязали родителя.'
    elif kind == 'family_link_confirmed':
        parent_body = body or 'Связь с ребёнком подтверждена.'
        student_body = body or 'Связь с родителем подтверждена.'
    elif kind == 'family_link_updated':
        parent_body = body or 'Параметры семейной связи были обновлены.'
        student_body = body or 'Параметры семейной связи были обновлены.'
    elif kind == 'family_link_removed':
        parent_body = body or 'Связь с ребёнком удалена.'
        student_body = body or 'Связь с родителем удалена.'

    notify_user(parent_id, kind=kind, title=title, body=parent_body, meta=payload)
    notify_user(student_id, kind=kind, title=title, body=student_body, meta=payload)


def notify_admins_critical_error(title: str, body: str, meta: dict | None = None) -> None:
    """Создаёт уведомление kind=system_critical_error для всех админов бота (BotAdmin)."""
    try:
        admins = BotAdmin.query.filter_by(is_active=True).all()
        for ba in admins:
            notify_user(ba.user_id, kind='system_critical_error', title=title, body=body, meta=meta)
    except Exception as e:
        logger.warning("Could not notify admins of critical error: %s", e)


def _pluralize_tasks(count: int) -> str:
    n = abs(int(count or 0))
    if n % 10 == 1 and n % 100 != 11:
        return 'задание'
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return 'задания'
    return 'заданий'


def _parse_exam_task_number(raw) -> int | None:
    """Strictly validate an official exam task number (positive int). Never substitute DB IDs or order_index."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        num = int(raw)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _group_assignment_task_numbers(assignment_tasks: Iterable) -> tuple[list[tuple[int, int]], int]:
    """
    Group tasks strictly by official exam number (Tasks.task_number).
    Accepts AssignmentTask instances, Tasks instances, integer task IDs, or dicts with 'task_number'.
    Returns (sorted_numbered_pairs[(num, count), ...], unnumbered_count).
    """
    raw_items = list(assignment_tasks or [])
    if not raw_items:
        return [], 0

    counts: dict[int, int] = {}
    unnumbered = 0
    lookup_ids: list[int] = []

    for item in raw_items:
        if item is None:
            continue
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            if item > 0:
                lookup_ids.append(item)
            continue
        if isinstance(item, dict):
            num = _parse_exam_task_number(item.get('task_number'))
            if num is not None:
                counts[num] = counts.get(num, 0) + 1
            else:
                tid = item.get('task_id')
                if isinstance(tid, int) and not isinstance(tid, bool) and tid > 0 and 'task_number' not in item:
                    lookup_ids.append(tid)
                else:
                    unnumbered += 1
            continue
        # AssignmentTask (has .task or .task_id) or Tasks (has .task_number directly)
        task_obj = getattr(item, 'task', None)
        if task_obj is not None:
            num = _parse_exam_task_number(getattr(task_obj, 'task_number', None))
            if num is not None:
                counts[num] = counts.get(num, 0) + 1
            else:
                unnumbered += 1
            continue
        if hasattr(item, 'task_number'):
            num = _parse_exam_task_number(getattr(item, 'task_number', None))
            if num is not None:
                counts[num] = counts.get(num, 0) + 1
            else:
                unnumbered += 1
            continue
        tid = getattr(item, 'task_id', None)
        if isinstance(tid, int) and not isinstance(tid, bool) and tid > 0:
            lookup_ids.append(tid)
        else:
            unnumbered += 1

    if lookup_ids:
        id_to_num = {
            int(row.task_id): _parse_exam_task_number(row.task_number)
            for row in db.session.query(Tasks.task_id, Tasks.task_number).filter(Tasks.task_id.in_(set(lookup_ids))).all()
        }
        for tid in lookup_ids:
            num = id_to_num.get(tid)
            if num is not None:
                counts[num] = counts.get(num, 0) + 1
            else:
                unnumbered += 1

    sorted_numbered = sorted(counts.items(), key=lambda pair: pair[0])
    return sorted_numbered, unnumbered


def _format_groups(sorted_numbered: list[tuple[int, int]], unnumbered: int, *, compact: bool = False) -> str:
    total = sum(cnt for _, cnt in sorted_numbered) + int(unnumbered or 0)
    if total <= 0:
        return 'нет заданий'
    if compact:
        parts = [f"{cnt} {_pluralize_tasks(cnt)} №{num}" for num, cnt in sorted_numbered]
        if unnumbered > 0:
            parts.append(f"{unnumbered} {_pluralize_tasks(unnumbered)} без номера")
        return ', '.join(parts)

    lines = [f"Состав работы ({total} {_pluralize_tasks(total)}):"]
    for num, cnt in sorted_numbered:
        lines.append(f"• Задание №{num} — {cnt} шт.")
    if unnumbered > 0:
        lines.append(f"• Без номера — {unnumbered} шт.")
    return '\n'.join(lines)


def _format_summary_from_counts_meta(meta: dict | None, *, compact: bool = True) -> str:
    if not isinstance(meta, dict):
        return ''
    raw_map = meta.get('task_numbers')
    counts: dict[int, int] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            num = _parse_exam_task_number(k)
            try:
                cnt = int(v)
            except (TypeError, ValueError):
                cnt = 0
            if num is not None and cnt > 0:
                counts[num] = counts.get(num, 0) + cnt
    try:
        unnumbered = max(0, int(meta.get('unnumbered_tasks_count') or 0))
    except (TypeError, ValueError):
        unnumbered = 0
    if not counts and unnumbered <= 0:
        return ''
    return _format_groups(sorted(counts.items(), key=lambda pair: pair[0]), unnumbered, compact=compact)


def format_assignment_tasks_summary(assignment_tasks: Iterable, compact: bool = False) -> str:
    """
    Canonical formatter for homework composition notifications across Telegram and in-app channels.
    Groups strictly by official exam number (task.task_number) sorted numerically ascending.
    Never substitutes internal task.id, assignment_task.id, site_task_id, or order_index.
    """
    sorted_numbered, unnumbered = _group_assignment_task_numbers(assignment_tasks)
    return _format_groups(sorted_numbered, unnumbered, compact=compact)


def build_task_number_summary(task_ids: Iterable[int]) -> str:
    return format_assignment_tasks_summary(task_ids, compact=True)


def build_task_number_counts(task_ids: Iterable[int]) -> dict[int, int]:
    sorted_numbered, _ = _group_assignment_task_numbers(task_ids)
    return {int(num): int(cnt) for num, cnt in sorted_numbered}


def build_task_number_breakdown(assignment_tasks: Iterable) -> tuple[dict[int, int], int]:
    """Return (dict[exam_number, count], unnumbered_count) strictly from task.task_number."""
    sorted_numbered, unnumbered = _group_assignment_task_numbers(assignment_tasks)
    return {int(num): int(cnt) for num, cnt in sorted_numbered}, int(unnumbered)


def notify_student_and_parents(student: Student, *, kind: str, title: str, body: str | None = None, link_url: str | None = None, meta: dict | None = None) -> None:
    st_user = _get_student_user(student)
    if not st_user:
        return

    student_name = getattr(student, 'name', None) or getattr(st_user, 'username', None)
    student_meta = dict(meta or {})
    student_meta.setdefault('student_name', student_name)
    student_meta.setdefault('student_id', getattr(student, 'student_id', None))
    student_meta.setdefault('student_user_id', st_user.id)
    student_meta.setdefault('recipient_role', 'student')

    notify_user(st_user.id, kind=kind, title=title, body=body, link_url=link_url, meta=student_meta)
    for parent_id in _get_parent_user_ids_for_student_user(st_user.id):
        parent_meta = dict(student_meta)
        parent_meta['parent_id'] = parent_id
        parent_meta['recipient_role'] = 'parent'
        notify_user(parent_id, kind=kind, title=title, body=body, link_url=link_url, meta=parent_meta)


def _merge_task_ids(existing: list[int] | None, new_ids: list[int]) -> list[int]:
    merged = set(int(x) for x in (existing or []) if x)
    merged.update(int(x) for x in (new_ids or []) if x)
    return sorted(merged)


def enqueue_assignment_notification(*, lesson: Lesson, assignment_type: str, task_ids: list[int], link_url: str | None = None) -> None:
    """Ставит уведомление о заданиях в очередь (дебаунс 5 минут)."""
    if not lesson or not lesson.lesson_id or not lesson.student_id:
        return
    try:
        if lesson.lesson_date:
            cutoff = moscow_now() - timedelta(hours=18)
            if lesson.lesson_date < cutoff:
                logger.info('Skip assignment notification for stale lesson_id=%s lesson_date=%s', lesson.lesson_id, lesson.lesson_date)
                return
    except Exception:
        pass

    atype = (assignment_type or 'homework').strip().lower()
    if atype not in {'homework', 'classwork', 'exam'}:
        atype = 'homework'

    normalized_ids = [int(tid) for tid in (task_ids or []) if tid]
    if not normalized_ids:
        return

    now = moscow_now()
    pending = PendingAssignmentNotification.query.filter_by(
        lesson_id=lesson.lesson_id,
        assignment_type=atype
    ).first()

    if pending:
        pending.task_ids = _merge_task_ids(pending.task_ids, normalized_ids)
        pending.last_activity_at = now
        if link_url:
            pending.link_url = link_url
    else:
        pending = PendingAssignmentNotification(
            lesson_id=lesson.lesson_id,
            student_id=lesson.student_id,
            assignment_type=atype,
            task_ids=_merge_task_ids([], normalized_ids),
            link_url=link_url,
            created_at=now,
            last_activity_at=now,
        )
        db.session.add(pending)


def process_pending_assignment_notifications(*, debounce_seconds: int | None = None, force: bool = False) -> int:
    """Обрабатывает очередь отложенных уведомлений о заданиях."""
    threshold_seconds = debounce_seconds if debounce_seconds is not None else ASSIGNMENT_NOTIFY_DEBOUNCE_SECONDS
    now = moscow_now()

    query = PendingAssignmentNotification.query
    if not force:
        cutoff = now - timedelta(seconds=threshold_seconds)
        query = query.filter(PendingAssignmentNotification.last_activity_at <= cutoff)

    query = query.order_by(PendingAssignmentNotification.last_activity_at.asc())
    if db.engine.dialect.name != 'sqlite':
        query = query.with_for_update(skip_locked=True)
    pending_rows = query.all()
    if not pending_rows:
        db.session.rollback()
        return 0

    sent = 0
    for pending in pending_rows:
        try:
            lesson = Lesson.query.get(pending.lesson_id)
            if not lesson or not lesson.student:
                db.session.delete(pending)
                continue
            try:
                if lesson.lesson_date and lesson.lesson_date < (now - timedelta(hours=18)):
                    db.session.delete(pending)
                    continue
            except Exception:
                pass

            task_ids = [int(tid) for tid in (pending.task_ids or []) if tid]
            if not task_ids:
                db.session.delete(pending)
                continue

            atype = (pending.assignment_type or 'homework').strip().lower()
            label = {'homework': 'Домашняя работа', 'classwork': 'Классная работа', 'exam': 'Проверочная работа'}.get(atype, 'Задания')
            title = f"Новые задания — {label}"
            summary = format_assignment_tasks_summary(task_ids, compact=True)
            task_numbers, unnumbered_count = build_task_number_breakdown(task_ids)
            body = f"{label}: {summary}"
            link_url = pending.link_url

            notify_student_and_parents(
                lesson.student,
                kind='assignment_assigned',
                title=title,
                body=body,
                link_url=link_url,
                meta={
                    'lesson_id': lesson.lesson_id,
                    'assignment_type': atype,
                    'assignment_title': label,
                    'tasks_count': len(task_ids),
                    'task_numbers': task_numbers,
                    'unnumbered_tasks_count': unnumbered_count,
                },
            )

            db.session.delete(pending)
            sent += 1
        except Exception as e:
            logger.warning(f"Failed to process pending assignment notification {pending.pending_id}: {e}")

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"Could not commit pending assignment notifications: {e}")

    return sent
