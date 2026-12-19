"""Read-only lesson accounting and subscription history for the Telegram workspace."""
from __future__ import annotations

from datetime import timedelta
import re
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from app.lessons.lifecycle import NON_BILLABLE_LESSON_TYPES, lesson_billing_units
from app.models import AuditLog, Lesson, UserNotification, UserSubscription, db
from app.telegram.family_access import parent_students
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_utc_iso_z, local_day_bounds_utc, utc_now, utc_to_local_naive


def _lesson_scope(user, role, student):
    from app.telegram import sandbox_scope
    query = sandbox_scope.scoped(Lesson.query, Lesson).filter(Lesson.student_id == student.student_id)
    if role in {'teacher', 'tutor'}:
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        legacy = Lesson.teacher_id.is_(None) if get_active_tutor_ids_for_student(student) == {user.id} else False
        query = query.filter(or_(Lesson.teacher_id == user.id, legacy))
    return query


def _bounds(user, days, *, upcoming=False):
    zone = effective_timezone_name(user)
    today = utc_now().astimezone(ZoneInfo(zone)).date()
    if upcoming:
        _, end = local_day_bounds_utc(today + timedelta(days=days - 1), zone)
        return utc_now(), end
    start, _ = local_day_bounds_utc(today - timedelta(days=days - 1), zone)
    _, end = local_day_bounds_utc(today, zone)
    return start, end


def _upcoming(query):
    return query.filter(Lesson.status == 'planned', Lesson.balance_deducted.is_not(True),
                        Lesson.lesson_date >= utc_now(),
                        func.lower(func.coalesce(Lesson.lesson_type, 'regular')).notin_(NON_BILLABLE_LESSON_TYPES))


def finance_summary(user, role, student):
    """The caller must first authorize the student for the finance area."""
    start, end = _bounds(user, 30)
    query = _lesson_scope(user, role, student)
    deducted = query.filter(Lesson.balance_deducted.is_(True), Lesson.lesson_date >= start,
                            Lesson.lesson_date < end).count()
    _, future_end = _bounds(user, 30, upcoming=True)
    upcoming = _upcoming(query).filter(Lesson.lesson_date < future_end)
    durations = upcoming.with_entities(Lesson.duration).all()
    return {'days': 30, 'deducted_lessons': deducted, 'upcoming_lessons': len(durations),
            'estimated_units': sum(lesson_billing_units(row[0]) for row in durations)}


def finance_history(user, role, student, kind, days, page):
    """Return one bounded page. The caller must authorize the student for finance."""
    from app.telegram.workspace import WorkspaceError

    if not isinstance(kind, str) or kind not in {'lessons', 'upcoming', 'subscriptions', 'changes'}:
        raise WorkspaceError('invalid_finance_history', 400)
    if kind in {'subscriptions', 'changes'} and role not in {'student', 'parent'}:
        raise WorkspaceError('section_forbidden')
    if not (type(days) is int and days in (7, 30, 90) or days == 'all'):
        raise WorkspaceError('invalid_period', 400)
    if type(page) is not int:
        raise WorkspaceError('invalid_page', 400)
    if not 1 <= page <= 200:
        raise WorkspaceError('invalid_page', 400)
    start, end = _bounds(user, days, upcoming=kind == 'upcoming') if days != 'all' else (None, None)
    size = 20
    offset = (page - 1) * size
    if kind == 'changes':
        rows = []
        if student.user_id:
            query = UserNotification.query.filter_by(user_id=student.user_id, kind='lesson_balance_changed').filter(
                UserNotification.meta['student_user_id'].as_integer() == student.user_id,
                UserNotification.meta['recipient_role'].as_string() == 'student')
            if start:
                # Notification timestamps use the legacy Moscow wall-clock default.
                query = query.filter(UserNotification.created_at >= utc_to_local_naive(start, 'Europe/Moscow'),
                                     UserNotification.created_at < utc_to_local_naive(end, 'Europe/Moscow'))
            rows = (query.order_by(UserNotification.created_at.desc(), UserNotification.notification_id.desc())
                    .offset(offset).limit(size + 1).all())
        items = []
        for row in rows[:size]:
            meta = row.meta if isinstance(row.meta, dict) else {}
            delta, remaining = meta.get('delta'), meta.get('lessons_remaining')
            items.append({'title': 'Изменение баланса',
                          'date': format_utc_iso_z(row.created_at, assume_utc_if_naive=False,
                                                   legacy_fallback_tz='Europe/Moscow'),
                          'delta': delta if isinstance(delta, str) and re.fullmatch(r'[+-]\d{1,9}', delta) else None,
                          'remaining': remaining if type(remaining) is int else None})
    elif kind == 'subscriptions':
        if not student.user_id:
            rows = []
        else:
            query = UserSubscription.query.options(joinedload(UserSubscription.plan)).filter_by(user_id=student.user_id)
            if start:
                # Subscription started_at is stored as a naive UTC instant.
                query = query.filter(UserSubscription.started_at >= start.replace(tzinfo=None),
                                     UserSubscription.started_at < end.replace(tzinfo=None))
            rows = (query.order_by(UserSubscription.started_at.desc().nullslast(), UserSubscription.subscription_id.desc())
                    .offset(offset).limit(size + 1).all())
        items = [{'title': row.plan.title if row.plan else 'Тариф без названия',
                  'date': format_utc_iso_z(row.started_at), 'status': row.status,
                  'remaining': row.lessons_remaining} for row in rows[:size]]
    else:
        query = _lesson_scope(user, role, student)
        if kind == 'upcoming':
            query = _upcoming(query)
            if end:
                query = query.filter(Lesson.lesson_date < end)
            rows = (query.order_by(Lesson.lesson_date, Lesson.lesson_id).offset(offset).limit(size + 1).all())
        else:
            query = query.filter(Lesson.balance_deducted.is_(True))
            if start:
                query = query.filter(Lesson.lesson_date >= start, Lesson.lesson_date < end)
            lesson_ids = query.with_entities(Lesson.lesson_id).statement
            latest = (db.session.query(AuditLog.entity_id.label('lesson_id'), func.max(AuditLog.id).label('audit_id'))
                      .filter(AuditLog.entity == 'Lesson', AuditLog.action == 'lesson.balance_deducted',
                              AuditLog.status == 'success', AuditLog.entity_id.in_(lesson_ids))
                      .group_by(AuditLog.entity_id).subquery())
            rows = (query.outerjoin(latest, Lesson.lesson_id == latest.c.lesson_id)
                    .outerjoin(AuditLog, AuditLog.id == latest.c.audit_id)
                    .with_entities(Lesson, AuditLog).order_by(Lesson.lesson_date.desc().nullslast(), Lesson.lesson_id.desc())
                    .offset(offset).limit(size + 1).all())
        show_topic = role != 'parent' or student.student_id in parent_students(user, 'schedule')
        items = []
        for row in rows[:size]:
            lesson, audit = (row, None) if kind == 'upcoming' else row
            metadata = audit.get_metadata() if audit else {}
            units = metadata.get('units') if isinstance(metadata, dict) else None
            if kind == 'upcoming':
                units = lesson_billing_units(lesson.duration)
            elif type(units) is not int or units < 1:
                units = None
            items.append({'title': (lesson.topic or 'Занятие') if show_topic else 'Занятие',
                          'date': format_utc_iso_z(lesson.lesson_date), 'units': units,
                          'unlimited': isinstance(metadata, dict) and metadata.get('source_balance') == 'subscription_unlimited'})
    return {'items': items, 'page': page, 'has_more': len(rows) > size, 'kind': kind, 'days': days}
