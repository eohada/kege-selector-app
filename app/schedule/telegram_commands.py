"""Teacher commands using the platform's scheduling and recurrence rules."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.auth.rbac_utils import has_permission
from app.models import FamilyTie, Lesson, Student, db
from app.schedule.ownership_service import (
    OwnershipSecurityError, OwnershipValidationError, acquire_scheduling_locks,
    check_tutor_conflict_isolated, get_active_tutor_ids_for_student, resolve_lesson_ownership_details,
)
from app.schedule.recurrence_service import (
    RecurrenceError, cancel_recurring_instance, check_student_conflict, check_teacher_availability,
    create_recurring_series, reschedule_recurring_instance,
)
from app.telegram.assignment_access import positive_id
from app.telegram.workspace import WorkspaceError
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_utc_iso_z, parse_local_to_utc, to_utc_instant, utc_now


def can_edit(user, lesson):
    if not has_permission(user, 'lesson.edit') or not lesson or not lesson.student_id:
        return False
    if lesson.teacher_id is not None:
        return lesson.teacher_id == user.id
    return get_active_tutor_ids_for_student(db.session.get(Student, lesson.student_id)) == {user.id}


def _wall_time(data, zone):
    try:
        day = date.fromisoformat(str(data.get('local_date') or ''))
        clock = datetime.strptime(str(data.get('local_time') or ''), '%H:%M').time()
        fold = data.get('fold')
        if fold not in (None, 0, 1, '0', '1'):
            raise ValueError()
        return parse_local_to_utc(day.isoformat(), clock.strftime('%H:%M'), zone,
                                  fold=fold, ambiguous_policy='reject')
    except (ValueError, TypeError) as exc:
        raise WorkspaceError('invalid_local_time', 400) from exc


def _duration(data):
    try:
        duration = int(data.get('duration') or 60)
    except (ValueError, TypeError):
        raise WorkspaceError('invalid_duration', 400)
    if not 15 <= duration <= 360:
        raise WorkspaceError('invalid_duration', 400)
    return duration


def _check_slot(user, student_id, start, duration, exclude=None, *, availability=True):
    acquire_scheduling_locks(student_id, user.id)
    if availability:
        zone = effective_timezone_name(user)
        local = start.astimezone(ZoneInfo(zone))
        available, _ = check_teacher_availability(user.id, local.date(), local.strftime('%H:%M'), duration, zone)
        if not available:
            raise WorkspaceError('teacher_unavailable', 409)
    conflict, _ = check_student_conflict(student_id, start, duration, exclude_lesson_id=exclude)
    if conflict or check_tutor_conflict_isolated(user.id, start, duration, exclude_lesson_id=exclude):
        raise WorkspaceError('schedule_conflict', 409)


def _notify(lesson, student, user, kind, old=None, reason=None):
    from app.notifications.service import notify_user
    from app.telegram import deep_links
    from app.telegram.delivery import invalidate_pending_lesson_deliveries

    if kind in {'lesson_rescheduled', 'lesson_cancelled'}:
        invalidate_pending_lesson_deliveries(lesson.lesson_id, reason=kind, commit=False)
    title = {'lesson_scheduled': 'Урок запланирован', 'lesson_rescheduled': 'Урок перенесён',
             'lesson_cancelled': 'Урок отменён'}[kind]
    meta = {'lesson_id': lesson.lesson_id, 'student_id': student.student_id, 'student_user_id': student.user_id,
            'actor_user_id': user.id, 'actor_role': 'teacher', 'start_time': lesson.lesson_date,
            'topic': lesson.topic, 'source': 'telegram'}
    if old:
        meta['old_start_time'] = old
    if reason:
        meta['reason'] = reason
    recipients = [(user.id, 'teacher')]
    if student.user_id:
        recipients.append((student.user_id, 'student'))
        parents = FamilyTie.query.filter_by(student_id=student.user_id, is_confirmed=True).filter(
            FamilyTie.access_level.in_(('full', 'schedule_only'))).all()
        recipients.extend((tie.parent_id, 'parent') for tie in parents)
    for recipient, role in set(recipients):
        notify_user(recipient, kind=kind, title=title, link_url=deep_links.lesson(lesson.lesson_id),
                    meta={**meta, 'recipient_role': role})


def _notify_series(lessons, student, user, slot_id):
    if len(lessons) <= 2:
        for lesson in lessons:
            _notify(lesson, student, user, 'lesson_scheduled')
        return
    from app.notifications.service import notify_user
    from app.telegram import deep_links
    recipients = [(user.id, 'teacher')]
    if student.user_id:
        recipients.append((student.user_id, 'student'))
        parents = FamilyTie.query.filter_by(student_id=student.user_id, is_confirmed=True).filter(
            FamilyTie.access_level.in_(('full', 'schedule_only'))).all()
        recipients.extend((tie.parent_id, 'parent') for tie in parents)
    for recipient, role in set(recipients):
        notify_user(recipient, kind='lesson_batch_scheduled', title='Запланирована серия уроков',
                    body=f'Количество занятий: {len(lessons)}', link_url=deep_links.lesson(lessons[0].lesson_id),
                    meta={'slot_id': slot_id, 'student_id': student.student_id, 'student_user_id': student.user_id,
                          'actor_user_id': user.id, 'actor_role': 'teacher', 'recipient_role': role,
                          'source': 'telegram', 'count': len(lessons)})


def create_lesson(user, data):
    if not has_permission(user, 'lesson.create'):
        raise WorkspaceError('lesson_forbidden')
    student_id = positive_id(data.get('student_id'))
    student = db.session.get(Student, student_id) if student_id else None
    from app.telegram.application import _student_ids_for_context
    if not student or not student.is_active or student_id not in _student_ids_for_context(user, 'teacher'):
        raise WorkspaceError('student_not_found', 404)
    topic = str(data.get('topic') or '').strip()
    subject = str(data.get('subject') or '').strip() or None
    if not 1 <= len(topic) <= 200 or (subject and len(subject) > 100):
        raise WorkspaceError('invalid_topic', 400)
    zone = effective_timezone_name(user)
    start = _wall_time(data, zone)
    if not utc_now() < start <= utc_now() + timedelta(days=366):
        raise WorkspaceError('invalid_local_time', 400)
    duration = _duration(data)
    try:
        teacher, subject, course = resolve_lesson_ownership_details(
            actor_user=user, student=student, requested_teacher_id=user.id,
            requested_subject=subject, requested_course_key=data.get('course_key') or None,
            requested_exam_course_id=data.get('exam_course_id') or None,
            lesson_type='regular' if data.get('recurring') is True else 'individual')
    except OwnershipSecurityError as exc:
        raise WorkspaceError('lesson_forbidden') from exc
    except OwnershipValidationError as exc:
        raise WorkspaceError('invalid_subject', 400) from exc
    _check_slot(user, student_id, start, duration)
    if data.get('recurring') is True:
        local = start.astimezone(ZoneInfo(zone))
        try:
            end = date.fromisoformat(data['end_date']) if data.get('end_date') else None
            if end and not local.date() <= end <= local.date() + timedelta(days=366):
                raise ValueError()
            slot, generated = create_recurring_series(
                actor_user=user, student_id=student_id, weekday=local.weekday(), time_hhmm=local.strftime('%H:%M'),
                duration=duration, subject=subject, timezone_str=zone, start_date=local.date(), end_date=end,
                topic=topic, skip_conflicts=True, exam_course_id=course, course_key=data.get('course_key') or None,
                fold_policy='later' if local.fold else 'earlier', commit=False)
        except (ValueError, RecurrenceError) as exc:
            raise WorkspaceError('recurrence_conflict', 409) from exc
        if not generated:
            raise WorkspaceError('schedule_conflict', 409)
        _notify_series(generated, student, user, slot.slot_id)
        skipped = [entry for reason in ('skipped_conflicts', 'skipped_availability', 'skipped_exceptions', 'skipped_existing')
                   for entry in generated.get(reason, [])]
        return {'id': slot.slot_id, 'created_count': len(generated), 'skipped': skipped}
    lesson = Lesson(student_id=student_id, teacher_id=teacher, subject=subject, exam_course_id=course,
                    lesson_date=start, topic=topic, status='planned', duration=duration, lesson_type='individual')
    db.session.add(lesson)
    db.session.flush()
    _notify(lesson, student, user, 'lesson_scheduled')
    return {'id': lesson.lesson_id}


def student_directions(user, raw_id):
    from app.telegram.application import _student_ids_for_context
    from app.schedule.subject_service import get_student_direction_options
    sid = positive_id(raw_id)
    if not sid or sid not in _student_ids_for_context(user, 'teacher'):
        raise WorkspaceError('student_not_found', 404)
    student = db.session.get(Student, sid)
    options = get_student_direction_options(student, actor_user=user, target_teacher_id=user.id)
    return [{'key': o['key'], 'label': o['label']} for o in options]


def change_lesson(user, data, *, cancel=False):
    if not has_permission(user, 'lesson.edit'):
        raise WorkspaceError('lesson_forbidden')
    lid = positive_id(data.get('id'))
    lesson = db.session.get(Lesson, lid) if lid else None
    if not can_edit(user, lesson):
        raise WorkspaceError('lesson_not_found', 404)
    # Lock using the same order as website scheduling, then reload the latest state.
    acquire_scheduling_locks(lesson.student_id, user.id)
    db.session.refresh(lesson, with_for_update=True)
    if not can_edit(user, lesson) or lesson.status not in (('planned', 'in_progress') if cancel else ('planned',)):
        raise WorkspaceError('schedule_conflict', 409)
    if data.get('expected_start') != format_utc_iso_z(lesson.lesson_date):
        raise WorkspaceError('schedule_conflict', 409)
    reason = str(data.get('reason') or '').strip()[:255] or None
    student = db.session.get(Student, lesson.student_id)
    if not student:
        raise WorkspaceError('lesson_not_found', 404)
    if cancel:
        cancel_recurring_instance(lid, reason=reason, actor_user=user, commit=False)
        _notify(lesson, student, user, 'lesson_cancelled', reason=reason)
    else:
        zone = effective_timezone_name(user)
        start = _wall_time(data, zone)
        if not utc_now() < start <= utc_now() + timedelta(days=366):
            raise WorkspaceError('invalid_local_time', 400)
        _check_slot(user, lesson.student_id, start, int(lesson.duration or 60), exclude=lid)
        old = to_utc_instant(lesson.lesson_date, assume_utc_if_naive=True)
        slot = lesson.recurring_slot
        target_zone = slot.timezone if slot else zone
        local = start.astimezone(ZoneInfo(target_zone or zone))
        try:
            reschedule_recurring_instance(lid, local.date(), local.strftime('%H:%M'), actor_user=user,
                                          fold=local.fold, reason=reason, timezone_str=target_zone, commit=False)
        except RecurrenceError as exc:
            raise WorkspaceError('schedule_conflict', 409) from exc
        _notify(lesson, student, user, 'lesson_rescheduled', old=old, reason=reason)
    return {'id': lid, 'status': lesson.status}


def _tutor_busy_intervals(teacher_id):
    # Prefilter occupied windows in one query; candidates are checked again by the scheduling service.
    from app.utils.lesson_time import lesson_storage_to_utc

    rows = (Lesson.query.with_entities(Lesson.lesson_date, Lesson.duration)
            .filter(Lesson.teacher_id == teacher_id, Lesson.status != 'cancelled', Lesson.lesson_date.isnot(None)))
    intervals = []
    for start, duration in rows:
        end = lesson_storage_to_utc(start + timedelta(minutes=int(duration or 60)))
        start = lesson_storage_to_utc(start)
        if start and end:
            intervals.append((start, end))
    return intervals


def free_slots(user, data, *, limit=None, spaced=False):
    from core.db_models import TeacherScheduleException, TeacherWeeklyAvailability
    from app.schedule.recurrence_service import time_str_to_minutes

    zone = effective_timezone_name(user)
    try:
        day = date.fromisoformat(str(data.get('date') or ''))
    except ValueError:
        raise WorkspaceError('invalid_local_time', 400)
    today = utc_now().astimezone(ZoneInfo(zone)).date()
    if not today <= day <= today + timedelta(days=90):
        raise WorkspaceError('invalid_local_time', 400)
    duration = _duration(data)
    exception = TeacherScheduleException.query.filter_by(teacher_id=user.id, exception_date=day).first()
    if exception and exception.exception_type == 'unavailable':
        return []
    if exception and exception.exception_type in {'custom_hours', 'extra_available'}:
        windows = [(exception.start_time, exception.end_time)] if exception.start_time and exception.end_time else []
    else:
        windows = [(r.start_time, r.end_time) for r in TeacherWeeklyAvailability.query.filter_by(
            teacher_id=user.id, weekday=day.weekday(), is_active=True).all()]
    minutes = [(time_str_to_minutes(start), time_str_to_minutes(end)) for start, end in windows]
    busy = _tutor_busy_intervals(user.id) if limit is not None and minutes else []
    slots = []
    next_start = None
    for minute in range(0, 24 * 60, 15):
        if not any(start <= minute and minute + duration <= end for start, end in minutes):
            continue
        clock = f'{minute // 60:02d}:{minute % 60:02d}'
        try:
            start = parse_local_to_utc(day.isoformat(), clock, zone, ambiguous_policy='reject')
        except ValueError:
            continue
        if start <= utc_now() or (next_start is not None and start < next_start):
            continue
        end = start + timedelta(minutes=duration)
        if any(start < busy_end and busy_start < end for busy_start, busy_end in busy):
            continue
        available, _ = check_teacher_availability(user.id, day, clock, duration, zone)
        if available and not check_tutor_conflict_isolated(user.id, start, duration):
            slots.append(clock)
            if spaced:
                next_start = start + timedelta(minutes=duration)
            if limit is not None and len(slots) >= limit:
                break
    return slots
