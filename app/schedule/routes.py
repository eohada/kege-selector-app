"""
Маршруты расписания
"""
import logging
import os
import re
from datetime import datetime, timedelta, time, date, timezone as dt_timezone
from flask import render_template, request, redirect, url_for, flash, jsonify, session
from flask_login import login_required, current_user

from app.schedule import schedule_bp
from app.lessons.lifecycle import LessonLifecycleError, transition_lesson_status
from app.models import (
    Lesson, Student, User, RecurringLessonSlot, RecurringSlotException, AuditLog,
    db, moscow_now, MOSCOW_TZ, TOMSK_TZ,
    LessonTask, LessonTaskTeacherComment, LessonTaskAttempt,
    LessonWhiteboard, LessonOutcome, LessonMaterialLink,
    PendingAssignmentNotification, LessonMessage, LessonTeacherHomeworkNote,
    LearningError, LearningItem, Assignment, GradebookEntry
)
from app.auth.rbac_utils import get_user_scope, has_permission
from app.notifications.service import notify_student_and_parents
from app.telegram.user_notify import notify_user_by_id
from app.utils.relationship_scope import get_parent_user_ids_for_student
from app.utils.datetime_utc import effective_timezone_name
from app.utils.lesson_time import parse_local_lesson_datetime, lesson_storage_to_local, lesson_storage_to_utc, timezone_from_name, timezone_name, lesson_display_time
from app.utils.timezone import AmbiguousLocalTimeError, NonexistentLocalTimeError, parse_iso_instant, to_utc_instant, format_utc_iso_z, format_zoned_datetime, format_zoned_time_range, parse_local_to_utc, canonical_timezone_name, today_in_timezone
from core.audit_logger import audit_logger
import secrets

logger = logging.getLogger(__name__)

RU_MONTHS_GEN = [
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
]
RU_MONTHS_NOM = [
    'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
]


def _add_months(src: date, months: int) -> date:
    month_idx = src.month - 1 + months
    year = src.year + month_idx // 12
    month = month_idx % 12 + 1
    return date(year, month, 1)


def _schedule_timezone_from_user() -> str:
    try:
        return timezone_name(effective_timezone_name(current_user))
    except Exception:
        return 'Europe/Moscow'


def _record_lesson_reschedule_event(lesson, old_dt, new_dt, actor_user=None, *, reason: str | None = None, initiated_by_role: str | None = None) -> None:
    """Record a LessonRescheduleEvent row inside the caller's DB transaction."""
    try:
        from app.models import LessonRescheduleEvent
        role = initiated_by_role
        if not role and actor_user is not None:
            raw_role = (getattr(actor_user, 'role', '') or '').lower()
            if raw_role in {'admin', 'creator', 'chief_admin'}:
                role = 'admin'
            elif raw_role in {'parent'}:
                role = 'parent'
            elif raw_role in {'student'}:
                role = 'student'
            else:
                role = 'teacher'
        if old_dt is not None and getattr(old_dt, 'tzinfo', None) is None:
            old_dt = old_dt.replace(tzinfo=timezone.utc)
        if new_dt is not None and getattr(new_dt, 'tzinfo', None) is None:
            new_dt = new_dt.replace(tzinfo=timezone.utc)
        ev = LessonRescheduleEvent(
            lesson_id=lesson.lesson_id,
            student_id=lesson.student_id,
            teacher_id=lesson.teacher_id,
            old_date=old_dt,
            new_date=new_dt,
            initiated_by_role=role or 'teacher',
            initiated_by_user_id=getattr(actor_user, 'id', None),
            reason=(reason or None),
        )
        db.session.add(ev)
    except Exception as exc:
        logger.warning('Failed to record LessonRescheduleEvent for lesson_id=%s: %s', getattr(lesson, 'lesson_id', None), exc)

def _resolve_accessible_student_ids_for_current_user() -> list[int] | None:
    """
    Lessons.student_id хранит Student.student_id.
    get_user_scope() возвращает список User.id учеников.
    Маппим User.id -> Student.student_id по user_id и fallback student_id==user.id.
    """
    if not current_user.is_authenticated:
        return []
    if current_user.is_creator() or current_user.is_admin() or current_user.is_chief_tester():
        return None

    scope = get_user_scope(current_user)
    if scope.get('can_see_all'):
        return None

    user_ids = scope.get('student_ids') or []
    if current_user.is_student() and current_user.id not in user_ids:
        user_ids = [current_user.id]

    if not user_ids:
        return []

    student_ids: list[int] = []
    try:
        # Прямой поиск всех привязанных к преподавателю/тьютору учеников (mentor_id / enrollments)
        if current_user and current_user.is_authenticated:
            if current_user.is_tutor():
                from app.schedule.ownership_service import get_accessible_students_for_teacher
                tutor_students = get_accessible_students_for_teacher(current_user)
                student_ids.extend([s['student_id'] for s in tutor_students if s.get('student_id')])
            else:
                from app.utils.qa_visibility import apply_active_student_user_filter
                my_students = apply_active_student_user_filter(
                    Student.query.filter(
                        (Student.mentor_id == current_user.id) | (Student.user_id == current_user.id)
                    )
                ).all()
                student_ids.extend([s.student_id for s in my_students if s])

        from app.utils.qa_visibility import apply_active_student_user_filter

        by_user_id = apply_active_student_user_filter(Student.query.filter(Student.user_id.in_(user_ids))).all() if user_ids else []
        student_ids.extend([s.student_id for s in by_user_id if s])
        usernames = list(dict.fromkeys([(u.username or '').strip() for u in User.query.filter(User.id.in_(user_ids), User.is_active.is_(True)).all() if (u.username or '').strip()])) if user_ids else []
        if usernames:
            by_platform = apply_active_student_user_filter(Student.query.filter(Student.platform_id.in_(usernames))).all()
            student_ids.extend([s.student_id for s in by_platform if s])
        if user_ids:
            by_legacy = apply_active_student_user_filter(Student.query.filter(Student.student_id.in_(user_ids))).all()
            student_ids.extend([s.student_id for s in by_legacy if s])
    except Exception as e:
        logger.warning(f"Schedule: failed map scope user_ids->student_ids: {e}")

    seen = set()
    out: list[int] = []
    for sid in student_ids:
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _resolve_accessible_student_ids_for_user(user: User) -> list[int] | None:
    """То же, что scope для current_user, но для token-based export."""
    if not user:
        return []
    if user.is_creator() or user.is_admin() or user.is_chief_tester():
        return None

    scope = get_user_scope(user)
    if scope.get('can_see_all'):
        return None

    user_ids = scope.get('student_ids') or []
    if user.is_student() and user.id not in user_ids:
        user_ids = [user.id]
    if not user_ids:
        return []

    student_ids: list[int] = []
    if getattr(user, 'is_tutor', None) and user.is_tutor():
        from app.schedule.ownership_service import get_accessible_students_for_teacher
        tutor_students = get_accessible_students_for_teacher(user)
        student_ids.extend([s['student_id'] for s in tutor_students if s.get('student_id')])
    from app.utils.qa_visibility import apply_active_student_user_filter
    try:
        by_user_id = apply_active_student_user_filter(Student.query.filter(Student.user_id.in_(user_ids))).all()
        student_ids.extend([s.student_id for s in by_user_id if s])
    except Exception:
        pass
    try:
        students_by_id = apply_active_student_user_filter(Student.query.filter(Student.student_id.in_(user_ids))).all()
        student_ids.extend([s.student_id for s in students_by_id if s])
    except Exception:
        pass

    seen = set()
    out: list[int] = []
    for sid in student_ids:
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _can_manage_schedule() -> bool:
    if not current_user.is_authenticated:
        return False
    if current_user.is_creator() or current_user.is_admin():
        return True
    if current_user.is_student() or current_user.is_parent():
        return False
    if getattr(current_user, 'is_tutor', None) and current_user.is_tutor():
        return True
    return bool(
        has_permission(current_user, 'tools.schedule')
        or has_permission(current_user, 'lesson.create')
        or has_permission(current_user, 'lesson.edit')
    )


def _require_lesson_in_scope(lesson: Lesson, require_write: bool = False) -> bool:
    """Проверка, что урок в области видимости пользователя с изоляцией прав."""
    if not current_user.is_authenticated:
        return False
    user_role = getattr(current_user, 'role', '')
    sb_role = session.get('sandbox_role', '')
    if user_role in ['creator', 'admin', 'chief_admin'] or sb_role in ['creator', 'admin'] or current_user.is_creator() or current_user.is_admin():
        return True

    from app.schedule.ownership_service import can_user_modify_lesson, can_user_view_lesson

    # Серверная изоляция для преподавателей (чтение и запись)
    if current_user.is_tutor():
        if getattr(lesson, 'lesson_id', None) is None and getattr(lesson, 'teacher_id', None) is None:
            from app.schedule.ownership_service import get_active_tutor_ids_for_student
            student = db.session.get(Student, lesson.student_id) if lesson.student_id else None
            return bool(student and current_user.id in get_active_tutor_ids_for_student(student))

        if require_write:
            allowed_write, _ = can_user_modify_lesson(current_user, lesson)
            return allowed_write
        else:
            allowed_read, _ = can_user_view_lesson(current_user, lesson)
            return allowed_read

    # Серверная изоляция для учеников
    if current_user.is_student():
        student = Student.query.filter_by(user_id=current_user.id).first()
        if not student:
            return False
        if require_write:
            return False  # Ученик не имеет прав на редактирование/удаление уроков
        return int(lesson.student_id) == int(student.student_id)

    # Родители и общие роли
    allowed = _resolve_accessible_student_ids_for_current_user()
    if allowed is None:
        return True
    return bool(allowed and lesson.student_id in allowed)


def _lesson_teacher_capabilities(lesson: Lesson) -> dict:
    """Authoritative per-lesson capabilities derived from ownership & lifecycle."""
    can_write = _can_manage_schedule() and _require_lesson_in_scope(lesson, require_write=True)
    st = (getattr(lesson, 'status', '') or '').strip().lower()
    is_completed = st == 'completed'
    return {
        'view': True,
        'edit': can_write,
        'move': can_write and not is_completed,
        'resize': can_write and not is_completed,
        'start': can_write and st == 'planned',
        'cancel': can_write and st in ('planned', 'in_progress'),
        'delete': can_write,
        'enter_room': True,
    }


def _purge_lessons_dependencies(lesson_ids: list[int]) -> None:
    """
    Очищает и отвязывает все зависимые сущности перед удалением записей уроков.
    Предотвращает ошибки нарушения внешних ключей (ForeignKeyViolation) в PostgreSQL.
    """
    if not lesson_ids:
        return

    # 1. Задания к уроку и их вложенные сущности (комментарии, попытки)
    lt_rows = db.session.query(LessonTask.lesson_task_id).filter(LessonTask.lesson_id.in_(lesson_ids)).all()
    lt_ids = [r[0] for r in lt_rows if r and r[0]]
    if lt_ids:
        LessonTaskTeacherComment.query.filter(LessonTaskTeacherComment.lesson_task_id.in_(lt_ids)).delete(synchronize_session=False)
        LessonTaskAttempt.query.filter(LessonTaskAttempt.lesson_task_id.in_(lt_ids)).delete(synchronize_session=False)
        LessonTask.query.filter(LessonTask.lesson_task_id.in_(lt_ids)).delete(synchronize_session=False)

    # 2. Доски Miro, итоги занятий, материалы, уведомления, сообщения, заметки, вложения, баны и навыки
    from core.db_models import LessonAttachment, LessonParticipantBan, lesson_skills
    LessonWhiteboard.query.filter(LessonWhiteboard.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonOutcome.query.filter(LessonOutcome.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonMaterialLink.query.filter(LessonMaterialLink.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonAttachment.query.filter(LessonAttachment.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonParticipantBan.query.filter(LessonParticipantBan.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    db.session.execute(lesson_skills.delete().where(lesson_skills.c.lesson_id.in_(lesson_ids)))
    PendingAssignmentNotification.query.filter(PendingAssignmentNotification.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonMessage.query.filter(LessonMessage.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
    LessonTeacherHomeworkNote.query.filter(LessonTeacherHomeworkNote.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)

    # 3. Обнуление nullable-ссылок на уроки
    LearningError.query.filter(LearningError.lesson_id.in_(lesson_ids)).update({'lesson_id': None}, synchronize_session=False)
    LearningItem.query.filter(LearningItem.lesson_id.in_(lesson_ids)).update({'lesson_id': None}, synchronize_session=False)
    Assignment.query.filter(Assignment.lesson_id.in_(lesson_ids)).update({'lesson_id': None}, synchronize_session=False)
    GradebookEntry.query.filter(GradebookEntry.lesson_id.in_(lesson_ids)).update({'lesson_id': None}, synchronize_session=False)


def _notify_lesson_reminders_changed(lesson_id: int) -> None:
    try:
        from app.timespace.flags import reminders_enabled
        if not reminders_enabled():
            return
        from app.timespace.reminder_engine import enqueue_outbox, process_outbox
        enqueue_outbox(event_type="source_changed", target_type="lesson", target_id=int(lesson_id))
        db.session.commit()
        process_outbox(limit=25)
    except Exception:
        logger.debug("Reminder outbox sync skipped for lesson %s", lesson_id, exc_info=True)


def _record_schedule_audit_sync(action: str, entity_id: int, metadata: dict) -> None:
    """Persist lesson schedule audit history synchronously so immediate Inspector reads see it."""
    try:
        from core.db_models import moscow_now
        entry = AuditLog(
            timestamp=moscow_now(),
            user_id=getattr(current_user, 'id', None) if getattr(current_user, 'is_authenticated', False) else None,
            tester_name=getattr(current_user, 'username', None) if getattr(current_user, 'is_authenticated', False) else None,
            action=action,
            entity='Lesson',
            entity_id=int(entity_id),
            status='success',
            ip_address=request.remote_addr if request else None,
            user_agent=request.headers.get('User-Agent') if request else None,
            url=request.url if request else None,
            method=request.method if request else None,
        )
        entry.set_metadata(metadata or {})
        db.session.add(entry)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.debug("Sync schedule audit log failed for %s:%s", action, entity_id, exc_info=True)

def _parse_date(value: str | None):
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except Exception:
        return None

def _dt_to_ics_utc(value: datetime) -> str:
    """Сериализация момента урока в обязательный UTC-формат iCalendar."""
    dt = lesson_storage_to_utc(value) or datetime.now(dt_timezone.utc)
    return dt.strftime('%Y%m%dT%H%M%SZ')


def _dt_to_ics_local(value: datetime, timezone: str) -> str:
    """
    Возвращаем datetime в локальной таймзоне (без 'Z'), чтобы импорт в Google Calendar
    совпадал с отображением в UI (wall time).
    """
    local = lesson_storage_to_local(value, timezone)
    return local.strftime('%Y%m%dT%H%M%S') if local else ''


def _lessons_in_local_window(query, timezone: str, start_day: date, end_day: date):
    """Фильтрует уроки по датам зрителя без небезопасного смешения aware/naive SQL."""
    result = []
    for lesson in query.all():
        local = lesson_storage_to_local(lesson.lesson_date, timezone)
        if local and start_day <= local.date() <= end_day:
            result.append(lesson)
    return result


def _is_lesson_test(lesson) -> bool:
    """Определить, относится ли урок к тестовому слою."""
    if not lesson:
        return False
    notes = str(getattr(lesson, 'notes', '') or '')
    if '__NOT_TEST__' in notes:
        return False
    if getattr(lesson, 'lesson_type', None) and str(lesson.lesson_type).strip().lower() == 'test':
        return True
    if '__TEST__' in notes:
        return True
    topic = str(getattr(lesson, 'topic', '') or '')
    if re.search(r'(?i)(тест|test|проверк|poyasa)', topic):
        return True
    return False


def _extract_clean_lesson_datetime(raw_date: str, raw_time: str, tz_name: str | None, start_time_utc: str | None = None, fold=None) -> datetime:
    """Извлечь дату и время без поломки часовых поясов и вернуть UTC aware datetime."""
    # 1. Если клиент явно прислал start_time_utc в ISO формате с Z или offset
    if start_time_utc and isinstance(start_time_utc, str):
        return parse_iso_instant(start_time_utc.strip())

    raw_date_str = str(raw_date or '').strip()
    raw_time_str = str(raw_time or '').strip()

    # 2. Если raw_date_str сам по себе является ISO строкой с Z или смещением (+/-)
    if 'T' in raw_date_str and (
        raw_date_str.endswith(('Z', 'z'))
        or re.search(r'[+-]\d{2}:?\d{2}$', raw_date_str)
    ):
        return parse_iso_instant(raw_date_str)

    # 3. Если передан локальный ввод (дата + время + таймзона)
    tz_canonical = canonical_timezone_name(tz_name or 'Europe/Moscow')

    if 'T' in raw_date_str:
        parts = raw_date_str.split('T')
        date_part = parts[0].strip()
        time_part = raw_time_str or parts[1][:5].strip()
    elif ' ' in raw_date_str:
        parts = raw_date_str.split(' ', 1)
        date_part = parts[0].strip()
        time_part = raw_time_str or parts[1][:5].strip()
    else:
        date_part = raw_date_str
        time_part = raw_time_str or '12:00'

    if not time_part:
        time_part = '12:00'
    elif len(time_part) > 5 and ':' in time_part[:5]:
        time_part = time_part[:5]

    return parse_local_to_utc(date_part, time_part, tz_canonical, fold=fold, ambiguous_policy='reject')


def _parse_local_datetime(date_str: str, time_str: str, timezone: str, start_time_utc: str | None = None, fold=None):
    return _extract_clean_lesson_datetime(date_str, time_str, timezone, start_time_utc=start_time_utc, fold=fold)


def _student_has_overlap(student_id: int, start_dt: datetime, duration_min: int, exclude_lesson_id: int | None = None) -> bool:
    if not student_id or not start_dt or not duration_min:
        return False
    start_dt_utc = lesson_storage_to_utc(start_dt)
    end_dt_utc = lesson_storage_to_utc(start_dt + timedelta(minutes=duration_min))
    if not start_dt_utc or not end_dt_utc:
        return False

    # The database stores this field as an absolute instant; convert candidate
    # values through the shared compatibility boundary before comparing.
    q = Lesson.query.filter(
        Lesson.student_id == student_id,
        Lesson.status != 'cancelled',
        Lesson.lesson_date.isnot(None),
    )
    if exclude_lesson_id:
        q = q.filter(Lesson.lesson_id != exclude_lesson_id)

    candidates = q.all()
    for l in candidates:
        if not l.lesson_date:
            continue
        if _is_lesson_test(l):
            continue
        l_start = lesson_storage_to_utc(l.lesson_date)
        l_end = lesson_storage_to_utc(l.lesson_date + timedelta(minutes=int(l.duration or 60)))
        if not l_start or not l_end:
            continue
        if (l_start < end_dt_utc) and (start_dt_utc < l_end):
            return True

    return False


def _student_parent_user_ids(student_id: int | None) -> list[int]:
    if not student_id:
        return []
    try:
        student = Student.query.get(student_id)
        if not student or not student.user_id:
            return []
        return [int(pid) for pid in get_parent_user_ids_for_student(int(student.user_id))]
    except Exception:
        return []


def _lesson_local_time_for_user(lesson: Lesson, user_id: int | None) -> str:
    if not lesson or not lesson.lesson_date:
        return '—'
    try:
        recipient = User.query.filter_by(id=user_id).first() if user_id else None
        tz_name = effective_timezone_name(recipient) if recipient else 'Europe/Moscow'
        from app.utils.timezone import format_zoned_datetime
        return format_zoned_datetime(lesson.lesson_date, tz_name)
    except Exception:
        logger.warning('Unable to format lesson timestamp for notification', exc_info=True)
        return '—'


def _absolute_app_url(path: str) -> str:
    base = (os.environ.get('APP_URL') or '').rstrip('/')
    if base:
        return f'{base}{path}'
    return path


def _notify_lesson_scheduled(lesson: Lesson, student: Student, headline: str, actor_user_id: int | None = None, old_dt: datetime | None = None) -> None:
    """Direct Telegram delivery for lesson creation/reschedule with rich notification format."""
    try:
        from app.telegram.delivery import invalidate_pending_lesson_deliveries
        is_reschedule = 'перенес' in (headline or '').lower()
        if is_reschedule:
            invalidate_pending_lesson_deliveries(lesson.lesson_id, reason='lesson_rescheduled')

        topic = (lesson.topic or '').strip() or 'Занятие по расписанию'
        lesson_url = _absolute_app_url(url_for('lessons.lesson_view', lesson_id=lesson.lesson_id))

        from app.models import User
        tutor_user = User.query.get(actor_user_id) if actor_user_id else None
        tutor_name = tutor_user.username if tutor_user else 'Преподаватель'
        student_name = getattr(student, 'name', None) or 'Ученик'

        kind = 'lesson_rescheduled' if is_reschedule else 'lesson_scheduled'
        from app.notifications.service import notify_user

        meta = {
            'lesson_id': lesson.lesson_id,
            'topic': topic,
            'subject': getattr(lesson, 'subject', 'Информатика') or 'Информатика',
            'start_time': lesson.lesson_date,
            'teacher_name': tutor_name,
            'student_name': student_name,
            'student_id': getattr(student, 'student_id', None),
            'student_user_id': getattr(student, 'user_id', None),
            'actor_user_id': actor_user_id,
            'actor_role': getattr(tutor_user, 'role', 'teacher') if tutor_user else 'teacher',
        }
        if old_dt:
            meta['old_start_time'] = old_dt

        lesson_teacher_id = lesson.teacher_id or (actor_user_id if tutor_user and tutor_user.is_tutor() else None)

        # Notify tutor (suppressed if tutor is actor)
        if lesson_teacher_id:
            teacher_meta = dict(meta)
            teacher_meta['recipient_role'] = 'teacher'
            notify_user(int(lesson_teacher_id), kind=kind, title=headline, link_url=lesson_url, meta=teacher_meta)

        # Notify student
        if student and getattr(student, 'user_id', None):
            student_meta = dict(meta)
            student_meta['recipient_role'] = 'student'
            notify_user(int(student.user_id), kind=kind, title=headline, link_url=lesson_url, meta=student_meta)

        # Notify parents
        for parent_id in _student_parent_user_ids(student.student_id if student else None):
            parent_meta = dict(meta)
            parent_meta['parent_id'] = int(parent_id)
            parent_meta['recipient_role'] = 'parent'
            notify_user(int(parent_id), kind=kind, title=headline, link_url=lesson_url, meta=parent_meta)

        try:
            db.session.commit()
        except Exception as commit_err:
            db.session.rollback()
            logger.warning('Could not commit lesson_scheduled notifications: %s', commit_err)
    except Exception as e:
        logger.warning('Direct lesson_scheduled notify failed: %s', e)


def _notify_lesson_cancelled(lesson: Lesson, student: Student, reason: str = 'Урок отменён', actor_user_id: int | None = None) -> None:
    """Notify student, teacher, and parents about a cancelled lesson, invalidating stale reminders."""
    try:
        from app.telegram.delivery import invalidate_pending_lesson_deliveries
        invalidate_pending_lesson_deliveries(lesson.lesson_id, reason='lesson_cancelled')

        topic = (lesson.topic or '').strip() or 'Занятие по расписанию'
        from app.models import User
        actor_user = User.query.get(actor_user_id) if actor_user_id else None
        teacher_name = 'Преподаватель'
        if lesson.teacher_id:
            tch = User.query.get(lesson.teacher_id)
            if tch:
                teacher_name = tch.username or 'Преподаватель'

        student_name = getattr(student, 'name', None) or 'Ученик'
        meta = {
            'lesson_id': lesson.lesson_id,
            'topic': topic,
            'subject': getattr(lesson, 'subject', 'Информатика') or 'Информатика',
            'start_time': lesson.lesson_date,
            'teacher_name': teacher_name,
            'student_name': student_name,
            'reason': reason,
            'student_id': getattr(student, 'student_id', None),
            'student_user_id': getattr(student, 'user_id', None),
            'actor_user_id': actor_user_id,
            'actor_role': getattr(actor_user, 'role', 'teacher') if actor_user else 'teacher',
        }

        from app.notifications.service import notify_user
        headline = 'Урок отменён'

        # Notify teacher
        if lesson.teacher_id:
            teacher_meta = dict(meta)
            teacher_meta['recipient_role'] = 'teacher'
            notify_user(int(lesson.teacher_id), kind='lesson_cancelled', title=headline, meta=teacher_meta)

        # Notify student
        if student and getattr(student, 'user_id', None):
            student_meta = dict(meta)
            student_meta['recipient_role'] = 'student'
            notify_user(int(student.user_id), kind='lesson_cancelled', title=headline, meta=student_meta)

        # Notify parents
        for parent_id in _student_parent_user_ids(student.student_id if student else None):
            parent_meta = dict(meta)
            parent_meta['parent_id'] = int(parent_id)
            parent_meta['recipient_role'] = 'parent'
            notify_user(int(parent_id), kind='lesson_cancelled', title=headline, meta=parent_meta)

        try:
            db.session.commit()
        except Exception as commit_err:
            db.session.rollback()
            logger.warning('Could not commit lesson_cancelled notifications: %s', commit_err)
    except Exception as e:
        logger.warning('Direct lesson_cancelled notify failed: %s', e)


def notify_scheduled_lessons_batch(
    lessons: list[Lesson],
    student: Student,
    actor_user_id: int | None = None,
    headline: str = 'Новый урок запланирован',
) -> None:
    """Grouped notification dispatch for batch lesson creation.
    
    If >= 3 planned lessons are scheduled at once, emits a single grouped
    card (lesson_batch_scheduled) and suppresses individual cards.
    If < 3 lessons, emits individual cards.
    In-app UserNotification is preserved for both.
    """
    if not lessons or not student:
        return

    planned = [l for l in lessons if getattr(l, 'status', None) == 'planned']
    if not planned:
        return

    from app.telegram.batching import BATCH_THRESHOLD, process_scheduled_lessons_batch
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.user_notify import is_notification_enabled_for_user
    from app.models import UserNotification
    import uuid

    if len(planned) < BATCH_THRESHOLD:
        for l in planned:
            _notify_lesson_scheduled(l, student, headline, actor_user_id=actor_user_id)
        return

    batch_id = f"batch_{uuid.uuid4().hex[:12]}"
    from app.models import User
    actor_user = User.query.get(actor_user_id) if actor_user_id else None
    teacher_name = 'Преподаватель'
    if planned[0].teacher_id:
        tch = User.query.get(planned[0].teacher_id)
        if tch:
            teacher_name = tch.username or 'Преподаватель'
    elif actor_user:
        teacher_name = actor_user.username or 'Преподаватель'

    schedule_url = _absolute_app_url(url_for('schedule.schedule'))
    lessons_data = [
        {
            'lesson_id': l.lesson_id,
            'topic': l.topic or l.subject or 'Занятие',
            'start_time': l.lesson_date,
            'lesson_date': l.lesson_date,
        }
        for l in planned
    ]

    # 1. Student Delivery
    if getattr(student, 'user_id', None):
        st_uid = int(student.user_id)
        st_notif = UserNotification(
            user_id=st_uid,
            kind='lesson_batch_scheduled',
            title=f'Запланировано {len(planned)} занятий',
            body=f'Преподаватель {teacher_name} запланировал {len(planned)} уроков в расписании.',
            link_url=schedule_url,
            meta={'batch_id': batch_id, 'lessons_count': len(planned), 'teacher_name': teacher_name},
        )
        db.session.add(st_notif)
        db.session.flush()

        if st_uid != actor_user_id:
            if is_notification_enabled_for_user(st_uid, role='student', kind='lesson_batch_scheduled'):
                cards = process_scheduled_lessons_batch(
                    recipient_user_id=st_uid,
                    teacher_name=teacher_name,
                    lessons_data=lessons_data,
                    batch_id=batch_id,
                    recipient_role='student',
                    schedule_url=schedule_url,
                )
                for item in cards:
                    enqueue_delivery(
                        st_uid,
                        item['text'],
                        kind='lesson_batch_scheduled',
                        notification_id=st_notif.notification_id,
                        reply_markup=item['reply_markup'],
                        meta=item.get('meta'),
                        dedupe_key=item.get('dedupe_key'),
                        priority='normal',
                    )

    # 2. Parent Delivery
    for parent_id in _student_parent_user_ids(student.student_id if student else None):
        p_uid = int(parent_id)
        p_notif = UserNotification(
            user_id=p_uid,
            kind='lesson_batch_scheduled',
            title=f'Назначено {len(planned)} занятий у ребёнка',
            body=f'Преподаватель {teacher_name} запланировал {len(planned)} уроков.',
            link_url=schedule_url,
            meta={'batch_id': batch_id, 'lessons_count': len(planned), 'teacher_name': teacher_name, 'student_id': student.student_id},
        )
        db.session.add(p_notif)
        db.session.flush()

        if p_uid != actor_user_id:
            if is_notification_enabled_for_user(p_uid, role='parent', kind='lesson_batch_scheduled'):
                p_cards = process_scheduled_lessons_batch(
                    recipient_user_id=p_uid,
                    teacher_name=teacher_name,
                    lessons_data=lessons_data,
                    batch_id=batch_id,
                    recipient_role='parent',
                    schedule_url=schedule_url,
                    student_name=student.name if student else None,
                )
                for item in p_cards:
                    enqueue_delivery(
                        p_uid,
                        item['text'],
                        kind='lesson_batch_scheduled',
                        notification_id=p_notif.notification_id,
                        reply_markup=item['reply_markup'],
                        meta=item.get('meta'),
                        dedupe_key=item.get('dedupe_key'),
                        priority='normal',
                    )

    try:
        db.session.commit()
    except Exception as commit_err:
        db.session.rollback()
        logger.warning('Could not commit batch lesson notifications: %s', commit_err)



def _tutor_has_overlap(tutor_user_id: int, start_dt: datetime, duration_min: int, exclude_lesson_id: int | None = None) -> bool:
    """
    Проверка пересечения по преподавателю (чтобы не поставить 2 урока одновременно).
    Использует строгую изоляцию уроков конкретного преподавателя (без ложных блокировок от чужих уроков общих учеников).
    """
    from app.schedule.ownership_service import check_tutor_conflict_isolated
    return check_tutor_conflict_isolated(tutor_user_id, start_dt, duration_min, exclude_lesson_id)


def _is_technical_teacher_login(name: str) -> bool:
    if not name:
        return True
    lower = name.strip().lower()
    if any(prefix in lower for prefix in ['qa_pool', 'pool_teacher', 'test_evo', 'synth_', 'mock_']):
        return True
    if lower.startswith(('user_', 'student_', 'teacher_')) and any(c.isdigit() for c in lower):
        return True
    if '_' in name and ' ' not in name:
        return True
    return False


def _resolve_human_teacher_name(user_obj, profile=None) -> str:
    if not user_obj:
        return 'Преподаватель курса'
    prof = profile
    if prof is None and hasattr(user_obj, '__dict__') and 'profile' in user_obj.__dict__:
        prof = user_obj.__dict__['profile']
    elif prof is None and hasattr(user_obj, 'id'):
        from core.db_models import UserProfile
        prof = UserProfile.query.filter_by(user_id=user_obj.id).first()
    if prof:
        first = (prof.first_name or '').strip()
        last = (prof.last_name or '').strip()
        cand_full = f"{first} {last}".strip()
        if cand_full and not _is_technical_teacher_login(cand_full):
            return cand_full
        if first and not _is_technical_teacher_login(first):
            return first
        disp = (getattr(prof, 'display_name', None) or '').strip()
        if disp and not _is_technical_teacher_login(disp):
            return disp
    fn = (getattr(user_obj, 'full_name', None) or '').strip()
    if fn and not _is_technical_teacher_login(fn):
        return fn
    uname = (getattr(user_obj, 'username', None) or '').strip()
    if uname and not _is_technical_teacher_login(uname):
        return uname
    return 'Преподаватель курса'


@schedule_bp.route('/schedule/preview/temporal-canvas')
@login_required
def schedule_preview_temporal_canvas():
    """Sprint 2.7 Temporal Canvas Preview (Zero production risk, read-only isolated preview)"""
    return schedule(preview_template='sandbox/teacher_schedule_temporal_canvas.html')


@schedule_bp.route('/schedule')
@login_required
def schedule(preview_template=None):
    """Расписание уроков"""
    user_role = (getattr(current_user, 'role', '') or '').lower()
    sb_role = (session.get('sandbox_role', '') or '').lower()
    allowed_roles = {'teacher', 'tutor', 'creator', 'admin', 'chief_admin', 'student', 'parent'}
    
    if not (user_role in allowed_roles or sb_role in allowed_roles or (current_user and current_user.is_authenticated and (current_user.is_creator() or current_user.is_admin()))):
        if not has_permission(current_user, 'schedule.view') and not has_permission(current_user, 'tools.schedule'):
            flash('У вас недостаточно прав для просмотра расписания.', 'danger')
            return redirect(url_for('main.dashboard'))

    try:
        raw_week = request.args.get('week')
        if raw_week is None:
            raw_week = request.args.get('week_offset', 0)
        week_offset = int(raw_week)
    except (ValueError, TypeError):
        week_offset = 0
    # Enforce safe navigation boundaries (+/- 2 years = 104 weeks) to prevent date overflow / excessive load
    week_offset = max(-104, min(104, week_offset))
    view_mode = (request.args.get('view') or 'week').strip().lower()
    if view_mode not in ('week', 'agenda', 'day', 'month', 'focus', 'stream'):
        view_mode = 'week'
    status_filter = request.args.get('status', '')
    category_filter = request.args.get('category', '')
    # Время зрителя: query-параметр имеет приоритет (для быстрого переключения в шапке), иначе профиль
    timezone = (request.args.get('timezone') or _schedule_timezone_from_user()).strip()
    student_filter = request.args.get('student_id', type=int)
    if current_user.is_parent():
        from app.main.routes import parents_schedule
        return parents_schedule()
    parent_children_ctx = []
    selected_parent_child = None

    timezone = timezone_name(timezone)
    display_tz = timezone_from_name(timezone)

    today = datetime.now(dt_timezone.utc).astimezone(display_tz).date()

    target_date_str = (request.args.get('date') or '').strip()
    target_date = None
    if target_date_str:
        try:
            target_date = datetime.strptime(target_date_str, '%Y-%m-%d').date()
        except ValueError:
            target_date = None

    if target_date:
        monday_today = today - timedelta(days=today.weekday())
        monday_target = target_date - timedelta(days=target_date.weekday())
        week_offset = (monday_target - monday_today).days // 7
        week_offset = max(-104, min(104, week_offset))

    month_weeks = []
    month_start = None
    month_end = None
    day_names = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

    if view_mode in ('week', 'agenda', 'focus', 'stream') or (view_mode == 'day' and not request.args.get('legacy_day')):
        week_start = today - timedelta(days=today.weekday()) + timedelta(weeks=week_offset)
        week_days = [week_start + timedelta(days=i) for i in range(7)]
        week_end = week_days[-1]
        period_start = week_start
        period_end = week_end
        if week_days[0].month == week_days[-1].month and week_days[0].year == week_days[-1].year:
            week_label = f"{week_days[0].day} — {week_days[-1].day} {RU_MONTHS_GEN[week_days[-1].month - 1]} {week_days[-1].year}"
        elif week_days[0].year == week_days[-1].year:
            week_label = f"{week_days[0].day} {RU_MONTHS_GEN[week_days[0].month - 1]} — {week_days[-1].day} {RU_MONTHS_GEN[week_days[-1].month - 1]} {week_days[-1].year}"
        else:
            week_label = f"{week_days[0].day} {RU_MONTHS_GEN[week_days[0].month - 1]} {week_days[0].year} — {week_days[-1].day} {RU_MONTHS_GEN[week_days[-1].month - 1]} {week_days[-1].year}"
    elif view_mode == 'day':
        day_date = target_date or (today + timedelta(days=week_offset))
        week_start = day_date
        week_days = [day_date]
        week_end = day_date
        period_start = day_date
        period_end = day_date
        week_label = f"{day_date.day:02d} {RU_MONTHS_GEN[day_date.month - 1]} {day_date.year}"
    else:
        month_start = _add_months(today.replace(day=1), week_offset)
        month_end = _add_months(month_start, 1) - timedelta(days=1)
        week_start = month_start
        week_end = month_end
        week_days = []
        period_start = month_start
        period_end = month_end
        week_label = f"{RU_MONTHS_NOM[month_start.month - 1]} {month_start.year}"

    slot_minutes = request.args.get('slot', 30, type=int)
    slot_minutes = slot_minutes if slot_minutes in (15, 30, 60) else 30
    day_start_hour = request.args.get('start', 0, type=int)
    day_end_hour = request.args.get('end', 23, type=int)
    if day_start_hour < 0:
        day_start_hour = 0
    if day_end_hour > 23:
        day_end_hour = 23
    if day_end_hour < day_start_hour:
        day_start_hour, day_end_hour = 7, 22
    total_minutes = (day_end_hour - day_start_hour + 1) * 60
    total_slots = int(total_minutes / slot_minutes)
    time_labels = [f"{hour:02d}:00" for hour in range(day_start_hour, day_end_hour + 1)]

    user_role = getattr(current_user, 'role', '') if current_user and current_user.is_authenticated else ''
    sb_role = session.get('sandbox_role', '')
    is_creator = (user_role in ['creator', 'admin', 'chief_admin'] or sb_role in ['creator', 'admin'] or (current_user and current_user.is_authenticated and current_user.is_creator()))

    allowed_student_ids = _resolve_accessible_student_ids_for_current_user()
    if is_creator:
        query = Lesson.query.order_by(Lesson.lesson_date.desc())
    elif current_user.is_tutor():
        # Строгая изоляция: преподаватель видит только свои уроки
        query = Lesson.query.filter(Lesson.teacher_id == current_user.id).order_by(Lesson.lesson_date.desc())
    elif current_user.is_student():
        st_user = Student.query.filter_by(user_id=current_user.id).first()
        if st_user:
            query = Lesson.query.filter(Lesson.student_id == st_user.student_id).order_by(Lesson.lesson_date.desc())
        else:
            query = Lesson.query.filter(False)
    else:
        query = Lesson.query.order_by(Lesson.lesson_date.desc())
        if allowed_student_ids is not None:
            if not allowed_student_ids:
                query = query.filter(False)
            else:
                query = query.filter(Lesson.student_id.in_(allowed_student_ids))

    if status_filter:
        query = query.filter_by(status=status_filter)

    if category_filter:
        query = query.join(Student).filter(Student.category == category_filter)

    if student_filter:
        if allowed_student_ids is not None and student_filter not in allowed_student_ids:
            flash('Доступ запрещен.', 'danger')
            return redirect(url_for('schedule.schedule', week=week_offset, timezone=timezone))
        query = query.filter(Lesson.student_id == student_filter)

    # SQL-level half-open intervals to prevent unbounded full-table scans.
    # Buffer +/- 2 days around period_start/period_end covers all possible viewer timezones (UTC-12 to UTC+14)
    sql_window_start = datetime.combine(period_start - timedelta(days=2), time.min)
    sql_window_end = datetime.combine(period_end + timedelta(days=2), time.max)
    query = query.filter(
        Lesson.lesson_date >= sql_window_start,
        Lesson.lesson_date <= sql_window_end
    )

    from app.utils.qa_visibility import apply_active_lesson_user_filter, apply_lesson_qa_filter
    query = apply_active_lesson_user_filter(apply_lesson_qa_filter(query, actor=current_user))
    lessons = query.options(db.joinedload(Lesson.student)).all()

    real_events = []
    for lesson in lessons:
        if not lesson.lesson_date:
            continue
        lesson_date_display = lesson_storage_to_local(lesson.lesson_date, timezone)
        lesson_date_local = lesson_date_display.date()
        day_index = (lesson_date_local - week_start).days
        
        if day_index < 0 or day_index >= 7:
            logger.debug(f"Урок {lesson.lesson_id} вне недели: lesson_date={lesson.lesson_date}, "
                        f"lesson_date_local={lesson_date_local}, week_start={week_start}, day_index={day_index}")
            continue
        
        if 0 <= day_index < 7:
            start_time = lesson_date_display.time()
            end_datetime = lesson_date_display + timedelta(minutes=lesson.duration)
            end_time = end_datetime.time()
            status_text = {'planned': 'Запланирован', 'in_progress': 'Идет сейчас', 'completed': 'Проведен', 'cancelled': 'Отменен'}.get(lesson.status, lesson.status)
            if not lesson.student:
                continue  # Пропускаем уроки без студента
            profile_url = url_for('students.student_profile', student_id=lesson.student.student_id)
            real_events.append({
                'lesson_id': lesson.lesson_id,
                'student': lesson.student.name,
                'student_id': lesson.student.student_id,
                'subject': lesson.subject or 'Информатика',
                'grade': f"{lesson.student.school_class} класс" if lesson.student.school_class else (lesson.student.category or 'Не указано'),
                'status': status_text,
                'status_code': lesson.status,
                'day_index': day_index,
                'start': start_time,
                'end': end_time,
                'start_time': start_time.strftime('%H:%M'),
                'profile_url': profile_url,
                'topic': lesson.topic,
                'lesson_type': lesson.lesson_type,
                'duration_minutes': int(lesson.duration or 60)  # Сохраняем исходную длительность из БД
            })

    day_columns_count = len(week_days) if view_mode in ('week', 'day') else 0
    day_events = {i: [] for i in range(day_columns_count)}
    day_start_minutes = day_start_hour * 60

    for event in real_events:
        duration_minutes = event.get('duration_minutes', 60)
        duration_minutes = max(duration_minutes, slot_minutes)
        event['start_total'] = event['start'].hour * 60 + event['start'].minute
        end_hour = event['end'].hour
        end_minute = event['end'].minute
        if end_hour * 60 + end_minute < event['start_total']:
            event['end_total'] = 1440
        else:
            event['end_total'] = end_hour * 60 + end_minute
        event['duration_minutes'] = duration_minutes
        if day_columns_count and event['day_index'] in day_events:
            day_events[event['day_index']].append(event)

    for day_index, events in day_events.items():
        events.sort(key=lambda e: (e['start_total'], e['end_total']))
        active = []
        max_columns = 1
        for event in events:
            current_start = event['start_total']
            active = [a for a in active if a['end_total'] > current_start]
            used_columns = {a['column_index'] for a in active}
            column_index = 0
            while column_index in used_columns:
                column_index += 1
            event['column_index'] = column_index
            active.append(event)
            max_columns = max(max_columns, len(active))
        for event in events:
            event['columns_total'] = max_columns
            column_width = 100 / max_columns
            event['left_percent'] = column_width * event['column_index']
            event['width_percent'] = max(column_width - 1.5, 8)

    day_events_json = {i: [] for i in range(day_columns_count)}
    for day_index, events in day_events.items():
        for event in events:
            json_event = {
                'lesson_id': event['lesson_id'],
                'student': event['student'],
                'student_id': event['student_id'],
                'subject': event['subject'],
                'grade': event['grade'],
                'status': event['status'],
                'status_code': event['status_code'],
                'lesson_type': event.get('lesson_type'),
                'topic': event.get('topic'),
                'start_time': event['start_time'],
                'profile_url': event['profile_url'],
                'lesson_url': url_for('lessons.lesson_view', lesson_id=event['lesson_id']),
                'start_total': event['start_total'],
                'duration_minutes': event.get('duration_minutes') or 60,
                'left_percent': event['left_percent'],
                'width_percent': event['width_percent']
            }
            json_event['is_conflict'] = bool((event.get('columns_total') or 1) > 1)
            day_events_json[day_index].append(json_event)

    month_lessons_map = {}
    if view_mode == 'month' and month_start and month_end:
        for l in lessons:
            if not l.student:
                continue
            dt = lesson_storage_to_local(l.lesson_date, timezone)
            day_key = dt.date().isoformat()
            month_lessons_map.setdefault(day_key, []).append({
                'time': dt.strftime('%H:%M'),
                'student_name': l.student.name,
                'status': l.status,
                'lesson_url': url_for('lessons.lesson_view', lesson_id=l.lesson_id),
            })

        grid_start = month_start - timedelta(days=month_start.weekday())
        grid_end = month_end + timedelta(days=(6 - month_end.weekday()))
        cursor = grid_start
        while cursor <= grid_end:
            week_cells = []
            for _ in range(7):
                iso = cursor.isoformat()
                items = month_lessons_map.get(iso, [])
                week_cells.append({
                    'date': cursor,
                    'iso': iso,
                    'in_month': cursor.month == month_start.month,
                    'is_today': cursor == today,
                    'day_name': day_names[cursor.weekday()],
                    'events': items[:3],
                    'events_count': len(items),
                })
                cursor += timedelta(days=1)
            month_weeks.append(week_cells)

    # Ученики для модалки создания урока и селектов расписания
    from app.schedule.ownership_service import get_accessible_students_for_teacher
    is_admin_overview_actor = bool(current_user.is_authenticated and (current_user.is_creator() or current_user.is_admin()))
    accessible_students_data = get_accessible_students_for_teacher(current_user, include_all_for_admin=False)
    accessible_sids = [s['student_id'] for s in accessible_students_data]
    all_accessible_students_data = (
        get_accessible_students_for_teacher(current_user, include_all_for_admin=True)
        if is_admin_overview_actor
        else accessible_students_data
    )
    all_accessible_sids = [s['student_id'] for s in all_accessible_students_data]
    from app.utils.qa_visibility import apply_active_student_user_filter
    if is_creator and request.args.get('view') == 'all':
        students = apply_active_student_user_filter(Student.query).order_by(Student.name.asc()).all()
    else:
        students = apply_active_student_user_filter(
            Student.query.filter(Student.student_id.in_(accessible_sids))
        ).order_by(Student.name.asc()).all() if accessible_sids else []
    statuses = ['planned', 'in_progress', 'completed', 'cancelled']
    categories = ['ЕГЭ', 'ОГЭ', 'ЛЕВЕЛАП', 'ПРОГРАММИРОВАНИЕ']

    agenda = []
    try:
        for l in lessons:
            if not l.student or not l.lesson_date:
                continue
            dt_display = lesson_storage_to_local(l.lesson_date, timezone)
            agenda.append({
                'lesson_id': l.lesson_id,
                'date': dt_display.strftime('%Y-%m-%d'),
                'time': dt_display.strftime('%H:%M'),
                'date_human': dt_display.strftime('%d.%m.%Y'),
                'student_name': l.student.name,
                'student_id': l.student.student_id,
                'status': l.status,
                'topic': l.topic,
                'duration': int(l.duration or 60),
                'lesson_url': url_for('lessons.lesson_view', lesson_id=l.lesson_id),
                'profile_url': url_for('students.student_profile', student_id=l.student.student_id),
            })
    except Exception:
        agenda = []

    agenda_week_sidebar = agenda
    try:
        if view_mode == 'week' and (not status_filter) and (current_user.is_student() or current_user.is_tutor()):
            agenda_week_sidebar = [a for a in (agenda or []) if (a.get('status') or '').lower() != 'planned']
    except Exception:
        agenda_week_sidebar = agenda

    today_display_date = moscow_now().astimezone(display_tz).date()

    if preview_template:
        tpl_name = preview_template
    elif request.args.get('legacy') == '1':
        tpl_name = 'sandbox/student_schedule.html' if current_user.is_student() else 'sandbox/teacher_schedule.html'
    elif current_user.is_student() or current_user.is_parent():
        from app.timespace.flags import student_workspace_v4_enabled
        tpl_name = 'sandbox/student_timespace_v4.html' if student_workspace_v4_enabled() else 'sandbox/student_schedule.html'
    elif request.args.get('tc') == '1':
        tpl_name = 'sandbox/teacher_schedule_temporal_canvas.html'
    else:
        from app.timespace.flags import teacher_workspace_v5_enabled
        tpl_name = 'sandbox/teacher_timespace_v5.html' if teacher_workspace_v5_enabled() else 'sandbox/teacher_schedule_temporal_canvas.html'

    teacher_names_map = {}
    admin_teachers_payload = []
    if is_creator:
        from app.utils.qa_visibility import apply_user_qa_filter, is_user_qa
        teacher_users = apply_user_qa_filter(
            User.query.options(db.joinedload(User.profile)).filter(
                User.role.in_(['tutor', 'teacher', 'creator', 'admin', 'chief_admin']),
                User.is_active == True,
            ),
            actor=current_user,
        ).all()
        seen_tids = set()
        for tu in teacher_users:
            t_name = _resolve_human_teacher_name(tu)
            teacher_names_map[tu.id] = t_name
            seen_tids.add(tu.id)
            admin_teachers_payload.append({
                'id': tu.id,
                'name': t_name,
                'role': tu.role,
                'is_self': tu.id == current_user.id,
                'is_qa': is_user_qa(tu),
            })
        t_ids = {l.teacher_id for l in lessons if getattr(l, 'teacher_id', None)} - seen_tids
        if t_ids:
            for tu in apply_user_qa_filter(
                User.query.options(db.joinedload(User.profile)).filter(User.id.in_(t_ids)),
                actor=current_user,
            ).all():
                t_name = _resolve_human_teacher_name(tu)
                teacher_names_map[tu.id] = t_name
                admin_teachers_payload.append({
                    'id': tu.id,
                    'name': t_name,
                    'role': tu.role,
                    'is_self': tu.id == current_user.id,
                    'is_qa': is_user_qa(tu),
                })
        admin_teachers_payload.sort(key=lambda t: (not t['is_self'], (t['name'] or '').lower()))

    raw_lessons_payload = []
    for l in lessons:
        if not l.lesson_date:
            continue
        local_start = lesson_storage_to_local(l.lesson_date, timezone)
        utc_instant = lesson_storage_to_utc(l.lesson_date)
        if local_start is None or utc_instant is None:
            continue
        duration_minutes = int(l.duration or 60)
        end_utc = utc_instant + timedelta(minutes=duration_minutes)
        local_end = end_utc.astimezone(display_tz)
        time_range_label = format_zoned_time_range(utc_instant, end_utc, timezone)
        raw_lessons_payload.append({
            'lesson_id': l.lesson_id,
            'student_name': l.student.name if l.student else None,
            'student_id': l.student_id,
            'student_timezone': effective_timezone_name(l.student.user) if l.student and l.student.user else 'Europe/Moscow',
            'lesson_date': format_utc_iso_z(utc_instant),
            'start_iso': format_utc_iso_z(utc_instant),
            'start_date': local_start.date().isoformat(),
            'start_time': local_start.strftime('%H:%M'),
            'end_time': local_end.strftime('%H:%M'),
            'time_range_label': time_range_label,
            'grid_top': local_start.hour * 60 + local_start.minute,
            'topic': l.topic,
            'notes': '' if (current_user.is_student() or str(getattr(current_user, 'role', '')).lower() == 'parent') else (l.notes or ''),
            'student_notes': l.student_notes or '',
            'homework': l.homework or '',
            'materials': l.materials if l.materials else [],
            'description': None if (current_user.is_student() or str(getattr(current_user, 'role', '')).lower() == 'parent') else (l.notes or None),
            'duration_minutes': duration_minutes,
            'status': l.status or 'unknown',
            'lesson_type': l.lesson_type or 'individual',
            'is_test': _is_lesson_test(l),
            'room_url': url_for('lessons.lesson_interactive_room', lesson_id=l.lesson_id),
            'teacher_id': l.teacher_id,
            'teacher_name': teacher_names_map.get(l.teacher_id) if l.teacher_id in teacher_names_map else None,
            'subject': l.subject,
            'recurring_slot_id': l.recurring_slot_id,
            'is_recurring': bool(l.recurring_slot_id),
            'is_rescheduled': bool(l.is_rescheduled),
            'slot_origin_date': l.slot_origin_date.isoformat() if l.slot_origin_date else None,
            'capabilities': _lesson_teacher_capabilities(l),
        })

    active_homework = []
    useful_materials = []
    seen_material_titles = set()
    student_notes_text = ''
    student_homework_load_state = 'not_applicable'
    teacher_name = None
    teacher_avatar = None
    student_tutors_map = {}

    if current_user.is_authenticated and current_user.is_student():
        student_homework_load_state = 'loaded'
        from app.models import Submission, Assignment
        st_obj = Student.query.filter_by(user_id=current_user.id).first()
        if not st_obj:
            cand = Student.query.get(current_user.id)
            if cand and cand.user_id is None:
                st_obj = cand
        if st_obj:
            try:
                from core.db_models import Enrollment
                user_id_val = getattr(st_obj, 'user_id', None) or current_user.id
                student_id_val = getattr(st_obj, 'student_id', None)
                enr_conditions = [Enrollment.student_id == user_id_val]
                if student_id_val and student_id_val != user_id_val:
                    enr_conditions.append(Enrollment.student_id == student_id_val)
                enrollments = Enrollment.query.filter(db.or_(*enr_conditions)).all()
                for enr in enrollments:
                    if getattr(enr, 'tutor_id', None):
                        t_user = User.query.get(enr.tutor_id)
                        if t_user:
                            student_tutors_map[enr.tutor_id] = t_user
            except Exception:
                pass

            if getattr(st_obj, 'mentor_id', None) and st_obj.mentor_id not in student_tutors_map:
                m_user = User.query.get(st_obj.mentor_id)
                if m_user:
                    student_tutors_map[st_obj.mentor_id] = m_user

            if len(student_tutors_map) == 1:
                sole_teacher = next(iter(student_tutors_map.values()))
                teacher_name = _resolve_human_teacher_name(sole_teacher)
                teacher_avatar = getattr(sole_teacher, 'avatar_url', None) or '/static/images/default-avatar.svg'
            elif len(student_tutors_map) > 1:
                # Multi-teacher scenario: prevent false attribution of an arbitrary teacher
                teacher_name = None
                teacher_avatar = None
            else:
                teacher_name = None
                teacher_avatar = None

            # Homework fetching with deduplication, timezone-aware deadlines and status support
            seen_assignment_ids = set()
            try:
                subs = (
                    Submission.query.join(Assignment, Submission.assignment_id == Assignment.assignment_id)
                    .filter(
                        Submission.student_id == st_obj.student_id,
                        Submission.status.in_(['ASSIGNED', 'IN_PROGRESS', 'RETURNED', 'SUBMITTED', 'GRADED', 'ACCEPTED']),
                        Assignment.is_active == True,
                    )
                    .options(db.contains_eager(Submission.assignment).selectinload(Assignment.tasks))
                    .order_by(Assignment.deadline.asc().nullslast())
                    .all()
                )
                for sub in subs:
                    if not sub.assignment or sub.assignment_id in seen_assignment_ids:
                        continue
                    seen_assignment_ids.add(sub.assignment_id)

                    deadline_iso = None
                    deadline_date_str = None
                    deadline_time_str = None
                    if sub.assignment.deadline:
                        dl = sub.assignment.deadline
                        if dl.tzinfo is None:
                            dl = dl.replace(tzinfo=dt_timezone.utc)
                        dl_local = dl.astimezone(display_tz)
                        deadline_iso = dl_local.isoformat()
                        deadline_date_str = dl_local.date().isoformat()
                        deadline_time_str = format_zoned_datetime(dl, timezone, '%H:%M')

                    active_homework.append({
                        'id': sub.assignment_id,
                        'submission_id': sub.submission_id,
                        'title': sub.assignment.title,
                        'deadline': deadline_iso,
                        'deadline_date': deadline_date_str,
                        'deadline_time': deadline_time_str,
                        'url': url_for('assignments.submission_view', submission_id=sub.submission_id),
                        'status': sub.status,
                        'tasks_count': len(sub.assignment.tasks) if sub.assignment.tasks else 0,
                    })
                    if len(active_homework) >= 10:
                        break
            except Exception as e:
                student_homework_load_state = 'error'
                logger.warning(f"Error fetching active homework for schedule: {e}")

            for l in sorted(lessons, key=lambda x: x.lesson_date or datetime.min, reverse=True):
                if getattr(l, 'status', None) in ('cancelled', 'canceled'):
                    continue
                if l.student_notes and l.student_notes.strip():
                    student_notes_text = l.student_notes.strip()
                    break
                elif l.notes and l.notes.strip():
                    student_notes_text = l.notes.strip()
                    break

            for l in lessons:
                if l.materials and isinstance(l.materials, list):
                    for m in l.materials:
                        m_title = m.get('title') or m.get('name')
                        material_url = m.get('url')
                        if m_title and material_url and material_url != '#' and m_title not in seen_material_titles:
                            seen_material_titles.add(m_title)
                            useful_materials.append({
                                'title': m_title,
                                'url': material_url,
                                'type': 'material',
                                'pages': m.get('pages')
                            })
                if len(useful_materials) >= 4:
                    break

    teacher_homework_items = []
    teacher_attention_items = []
    teacher_homework_load_state = 'not_applicable'
    availability_load_state = 'not_applicable'
    recurring_series_payload = []
    avail_intervals_payload = []
    avail_exceptions_payload = []

    if current_user.is_authenticated and not current_user.is_student():
        teacher_homework_load_state = 'loaded'
        availability_load_state = 'loaded'
        from app.models import Submission, Assignment, TeacherScheduleException, RecurringLessonSlot
        from app.schedule.recurrence_service import get_teacher_weekly_availability

        # 1. Homework deadlines & submissions
        try:
            hw_sids = all_accessible_sids if is_admin_overview_actor else accessible_sids
            if hw_sids:
                subs_q = (
                    Submission.query.join(Assignment, Submission.assignment_id == Assignment.assignment_id)
                    .filter(
                        Submission.student_id.in_(hw_sids),
                        Assignment.is_active == True,
                    )
                    .options(
                        db.contains_eager(Submission.assignment).selectinload(Assignment.tasks),
                        db.joinedload(Submission.student),
                    )
                    .order_by(Assignment.deadline.asc().nullslast())
                    .limit(50)
                    .all()
                )
                seen_assign = set()
                for sub in subs_q:
                    if not sub.assignment:
                        continue
                    deadline_iso = None
                    deadline_date_str = None
                    deadline_time_str = None
                    if sub.assignment.deadline:
                        dl = sub.assignment.deadline
                        if dl.tzinfo is None:
                            dl = dl.replace(tzinfo=dt_timezone.utc)
                        dl_local = dl.astimezone(display_tz)
                        deadline_iso = dl_local.isoformat()
                        deadline_date_str = dl_local.date().isoformat()
                        deadline_time_str = format_zoned_datetime(dl, timezone, '%H:%M')
                    st_name = sub.student.name if sub.student else f'Ученик #{sub.student_id}'
                    created_by_tid = getattr(sub.assignment, 'created_by_id', None)
                    h_item = {
                        'id': sub.assignment_id,
                        'submission_id': sub.submission_id,
                        'student_id': sub.student_id,
                        'student_name': st_name,
                        'teacher_id': created_by_tid,
                        'title': sub.assignment.title,
                        'deadline': deadline_iso,
                        'deadline_date': deadline_date_str,
                        'deadline_time': deadline_time_str,
                        'url': url_for('assignments.submission_view', submission_id=sub.submission_id) if sub.submission_id else url_for('assignments.assignment_view', assignment_id=sub.assignment_id),
                        'status': sub.status,
                        'tasks_count': len(sub.assignment.tasks) if sub.assignment.tasks else 0,
                    }
                    teacher_homework_items.append(h_item)

                    if sub.status in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW'):
                        teacher_attention_items.append({
                            'id': f'attn_sub_{sub.submission_id}',
                            'type': 'homework_review',
                            'severity': 'high',
                            'teacher_id': created_by_tid,
                            'student_id': sub.student_id,
                            'title': f'Проверить ДЗ: {st_name}',
                            'subtitle': sub.assignment.title,
                            'url': url_for('assignments.submission_view', submission_id=sub.submission_id),
                            'badge': 'На проверке',
                            'color': 'amber',
                            'icon': 'ph-pencil-simple-line'
                        })
        except Exception as e:
            teacher_homework_load_state = 'error'
            logger.warning(f"Error fetching teacher homework items: {e}")

        # 2. Upcoming / Live lessons for attention
        try:
            now_local = datetime.now(dt_timezone.utc).astimezone(display_tz)
            for l_item in raw_lessons_payload:
                st_code = l_item.get('status')
                if st_code == 'in_progress':
                    teacher_attention_items.insert(0, {
                        'id': f'attn_live_{l_item["lesson_id"]}',
                        'type': 'lesson_live',
                        'severity': 'urgent',
                        'teacher_id': l_item.get('teacher_id'),
                        'student_id': l_item.get('student_id'),
                        'title': f'Идёт урок: {l_item.get("student_name")}',
                        'subtitle': f'{l_item.get("subject")} • {l_item.get("topic")}',
                        'url': l_item.get('room_url'),
                        'badge': 'Прямо сейчас',
                        'color': 'rose',
                        'icon': 'ph-broadcast',
                        'lesson_id': l_item['lesson_id']
                    })
                elif st_code == 'planned' and l_item.get('start_date') == today_display_date.isoformat():
                    try:
                        l_hour, l_min = map(int, l_item.get('start_time', '00:00').split(':'))
                        l_dt = now_local.replace(hour=l_hour, minute=l_min, second=0, microsecond=0)
                        diff_sec = (l_dt - now_local).total_seconds()
                        if 0 <= diff_sec <= 7200:
                            mins_left = int(diff_sec // 60)
                            badge_txt = f'Через {mins_left} мин' if mins_left > 0 else 'Менее минуты'
                            teacher_attention_items.append({
                                'id': f'attn_up_{l_item["lesson_id"]}',
                                'type': 'lesson_upcoming',
                                'severity': 'high' if mins_left <= 30 else 'medium',
                                'teacher_id': l_item.get('teacher_id'),
                                'student_id': l_item.get('student_id'),
                                'title': f'Урок: {l_item.get("student_name")}',
                                'subtitle': f'{l_item.get("start_time")} • {l_item.get("subject")}',
                                'url': l_item.get('room_url'),
                                'badge': badge_txt,
                                'color': 'indigo',
                                'icon': 'ph-clock-countdown',
                                'lesson_id': l_item['lesson_id']
                            })
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"Error building teacher attention items: {e}")

        # 3. Recurring series
        try:
            r_query = RecurringLessonSlot.query.filter_by(is_active=True)
            if current_user.is_tutor():
                r_query = r_query.filter_by(owner_user_id=current_user.id)
            r_slots = r_query.order_by(RecurringLessonSlot.weekday.asc(), RecurringLessonSlot.time_hhmm.asc()).all()
            for rs in r_slots:
                st_name = rs.student.name if rs.student else f"Ученик #{rs.student_id}"
                recurring_series_payload.append({
                    'slot_id': rs.slot_id,
                    'teacher_id': rs.owner_user_id,
                    'student_id': rs.student_id,
                    'student_name': st_name,
                    'subject': rs.subject or 'Информатика',
                    'weekday': rs.weekday,
                    'time_hhmm': rs.time_hhmm,
                    'duration': rs.duration,
                    'timezone': rs.timezone,
                    'start_date': rs.start_date.isoformat() if rs.start_date else None,
                    'end_date': rs.end_date.isoformat() if rs.end_date else None,
                    'is_active': rs.is_active,
                    'topic': rs.topic,
                })
        except Exception as e:
            logger.warning(f"Error fetching recurring series: {e}")

        # 4. Teacher availability
        try:
            avail_intervals_payload = get_teacher_weekly_availability(current_user.id)
            excs = TeacherScheduleException.query.filter_by(teacher_id=current_user.id).order_by(TeacherScheduleException.exception_date.asc()).all()
            avail_exceptions_payload = [
                {
                    'id': e.id,
                    'exception_date': e.exception_date.isoformat(),
                    'exception_type': e.exception_type,
                    'start_time': e.start_time,
                    'end_time': e.end_time,
                    'reason': e.reason,
                }
                for e in excs
            ]
        except Exception as e:
            availability_load_state = 'error'
            logger.warning(f"Error fetching availability for schedule data: {e}")

    # Calculate weekly metrics for student view
    week_start_date = week_days[0] if week_days else period_start
    week_end_date = week_days[-1] if week_days else period_end
    week_lessons = []
    for l_data in raw_lessons_payload:
        s_date_str = l_data.get('start_date')
        if s_date_str:
            try:
                s_date = datetime.strptime(s_date_str, '%Y-%m-%d').date()
                if week_start_date <= s_date <= week_end_date:
                    week_lessons.append(l_data)
            except Exception:
                pass

    conducted_count = sum(1 for l in week_lessons if l.get('status') in ('completed', 'done'))
    planned_count = sum(1 for l in week_lessons if l.get('status') == 'planned')
    cancelled_count = sum(1 for l in week_lessons if l.get('status') in ('cancelled', 'canceled'))
    test_count = sum(1 for l in week_lessons if l.get('is_test') or l.get('lesson_type') == 'test')
    week_hw = [h for h in active_homework if (h.get('deadline_date') and week_start_date.isoformat() <= h['deadline_date'] <= week_end_date.isoformat())]
    hw_count = len(week_hw)
    total_activities = conducted_count + planned_count + hw_count + test_count
    completion_base = conducted_count + planned_count
    progress_percent = int(round((conducted_count / completion_base) * 100)) if completion_base > 0 else 0

    real_streak = 0
    if current_user.is_authenticated and current_user.is_student():
        st_candidate = Student.query.filter_by(user_id=current_user.id).first()
        if not st_candidate:
            cand = Student.query.get(current_user.id)
            if cand and cand.user_id is None:
                st_candidate = cand
        if st_candidate:
            try:
                from app.utils.streak_service import get_effective_streak
                real_streak = get_effective_streak(st_candidate, today_date=today_display_date)
            except Exception:
                real_streak = int(getattr(st_candidate, 'streak_days', 0) or 0)

    weekly_stats = {
        'conducted': conducted_count,
        'planned': planned_count,
        'cancelled': cancelled_count,
        'homework': hw_count,
        'total_active_homework': len(active_homework),
        'tests': test_count,
        'total': total_activities,
        'conducted_and_planned': completion_base,
        'percent': progress_percent,
        'streak_days': real_streak,
    }

    weekly_bars = []
    for day in week_days:
        day_iso = day.isoformat()
        d_lessons = [l for l in week_lessons if l.get('start_date') == day_iso]
        d_hw = [h for h in active_homework if (h.get('deadline_date') == day_iso or (h.get('deadline') and h['deadline'].startswith(day_iso)))]
        total_day = len(d_lessons) + len(d_hw)
        intensity = min(100, max(22, total_day * 40)) if total_day > 0 else 22
        weekly_bars.append({
            'date': day.day,
            'iso': day_iso,
            'is_today': day == today_display_date,
            'count': total_day,
            'intensity_pct': intensity,
        })

    weekly_goals = []
    for hw in active_homework[:2]:
        is_done = hw.get('status') in ('SUBMITTED', 'GRADED', 'ACCEPTED')
        weekly_goals.append({
            'id': f"hw_{hw['id']}",
            'title': f"Сдать домашнее задание: {hw['title']}",
            'completed': is_done,
            'url': hw.get('url') or '/submissions',
            'type': 'homework',
        })
    for l in week_lessons[:3]:
        is_done = l.get('status') in ('completed', 'done')
        action_prefix = "Разобрать тему" if not is_done else "Пройдена тема"
        weekly_goals.append({
            'id': f"lesson_{l['lesson_id']}",
            'title': f"{action_prefix} «{l.get('topic', 'Занятие')}»",
            'completed': is_done,
            'url': l.get('room_url') or '#',
            'type': 'lesson',
        })
    if len(weekly_goals) > 4:
        weekly_goals = weekly_goals[:4]

    RU_WEEKDAY_NAMES_FULL = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']

    weekdays_payload = []
    for index, day in enumerate(week_days):
        day_iso = day.isoformat()
        day_l = sorted([l for l in week_lessons if l.get('start_date') == day_iso], key=lambda x: x.get('start_time') or '00:00')
        day_hw = [h for h in active_homework if (h.get('deadline_date') == day_iso or (h.get('deadline') and h['deadline'].startswith(day_iso)))]
        
        events = []
        # 1. Lessons on this day
        for l in day_l:
            is_test = l.get('is_test') or l.get('lesson_type') == 'test'
            is_webinar = l.get('lesson_type') == 'webinar'
            is_done = l.get('status') in ('completed', 'done')
            is_cancelled = l.get('status') in ('cancelled', 'canceled')
            is_in_progress = l.get('status') == 'in_progress'

            if is_cancelled:
                color = 'slate'
                icon = 'ph-x-circle'
                badge = 'Отменено'
            elif is_done:
                color = 'emerald'
                icon = 'ph-check-circle'
                badge = 'Проведено'
            elif is_in_progress:
                color = 'amber'
                icon = 'ph-broadcast'
                badge = 'Идёт урок'
            elif is_test:
                color = 'rose'
                icon = 'ph-check-square-offset'
                badge = 'Контрольная работа'
            elif is_webinar:
                color = 'violet'
                icon = 'ph-video-camera'
                badge = 'Вебинар'
            else:
                color = 'indigo'
                icon = 'ph-laptop'
                badge = 'Занятие'

            action_label = 'Материалы урока →' if is_done else 'Перейти к занятию →'
            room_link = l.get('room_url') or url_for('lessons.lesson_interactive_room', lesson_id=l['lesson_id'])

            # Multi-teacher aware teacher resolution for this specific lesson
            lesson_tutor_name = None
            lesson_tutor_avatar = None
            explicit_tutor_id = getattr(l, 'teacher_id', None) or getattr(l, 'tutor_id', None) or (l.get('teacher_id') if isinstance(l, dict) else None)
            if explicit_tutor_id:
                t_obj = student_tutors_map.get(explicit_tutor_id) or User.query.get(explicit_tutor_id)
                if t_obj:
                    lesson_tutor_name = teacher_names_map.get(explicit_tutor_id) or _resolve_human_teacher_name(t_obj)
                    teacher_names_map.setdefault(explicit_tutor_id, lesson_tutor_name)
                    lesson_tutor_avatar = getattr(t_obj, 'avatar_url', None) or '/static/images/default-avatar.svg'
            if not lesson_tutor_name or lesson_tutor_name == 'Преподаватель курса':
                if teacher_name and teacher_name != 'Преподаватель курса':
                    lesson_tutor_name = teacher_name
                    lesson_tutor_avatar = teacher_avatar or lesson_tutor_avatar or '/static/images/default-avatar.svg'
                else:
                    lesson_tutor_name = None
                    lesson_tutor_avatar = None

            # Extract materials strictly belonging to THIS lesson (no cross-lesson leakage!)
            raw_lesson_materials = l.get('materials') if isinstance(l, dict) else getattr(l, 'materials', None)
            lesson_materials = []
            if raw_lesson_materials and isinstance(raw_lesson_materials, list):
                for m in raw_lesson_materials:
                    if isinstance(m, dict) and (m.get('title') or m.get('name')) and m.get('url') and m.get('url') != '#':
                        lesson_materials.append({
                            'title': m.get('title') or m.get('name'),
                            'url': m.get('url'),
                            'type': m.get('type') or 'material',
                            'pages': m.get('pages')
                        })

            lesson_note = (l.get('student_notes') or l.get('notes') or '').strip()
            lesson_topic = (l.get('topic') or '').strip()
            lesson_desc = (l.get('description') or '').strip()
            lesson_subject = (l.get('subject') if isinstance(l, dict) else getattr(l, 'subject', None)) or ''

            events.append({
                'id': f"lesson_{l['lesson_id']}",
                'type': 'lesson',
                'lesson_id': l['lesson_id'],
                'subject': lesson_subject,
                'title': lesson_topic or 'Занятие',
                'subtitle': l.get('time_range_label') or f"{l.get('start_time') or '—'} – {l.get('end_time') or '—'}",
                'time_str': l.get('time_range_label') or f"{l.get('start_time') or '—'} – {l.get('end_time') or '—'}",
                'description': lesson_desc,
                'notes': lesson_note,
                'student_notes': lesson_note,
                'teacher': {
                    'name': lesson_tutor_name or 'Преподаватель курса',
                    'full_name': lesson_tutor_name or 'Преподаватель курса',
                    'role': 'Преподаватель курса',
                    'avatar': lesson_tutor_avatar or '/static/images/default-avatar.svg'
                } if lesson_tutor_name else None,
                'materials': lesson_materials,
                'badge': badge,
                'color': color,
                'icon': icon,
                'status': l.get('status'),
                'is_recurring': bool(l.get('is_recurring')),
                'is_rescheduled': bool(l.get('is_rescheduled')),
                'recurring_slot_id': l.get('recurring_slot_id'),
                'action_label': action_label,
                'action_url': room_link,
            })

        # 2. Homework submissions due on this day
        for h in day_hw:
            d_time = h.get('deadline_time') or '—'
            hw_status = (h.get('status') or '').upper()
            is_hw_done = hw_status in ('SUBMITTED', 'GRADED', 'ACCEPTED')
            is_hw_returned = hw_status == 'RETURNED'
            is_hw_in_progress = hw_status == 'IN_PROGRESS'

            if is_hw_done:
                badge = 'ДЗ сдано'
                color = 'emerald'
                subtitle = 'Выполнено и отправлено'
                action_label = 'Посмотреть решение →'
            elif is_hw_returned:
                badge = 'На доработке'
                color = 'rose'
                subtitle = f"Доработать до {d_time}"
                action_label = 'Доработать задание →'
            elif is_hw_in_progress:
                badge = 'В процессе'
                color = 'amber'
                subtitle = f"Сдать до {d_time}"
                action_label = 'Продолжить выполнение →'
            else:
                badge = 'Домашнее задание'
                color = 'amber'
                subtitle = f"Сдать до {d_time}"
                action_label = 'Перейти к заданию →'

            events.append({
                'id': f"hw_{h['id']}",
                'type': 'homework',
                'assignment_id': h['id'],
                'subject': '',
                'title': h.get('title') or 'Домашнее задание',
                'subtitle': subtitle,
                'time_str': f"До {d_time}",
                'description': f"Количество заданий: {h.get('tasks_count')}" if h.get('tasks_count') is not None else '',
                'homework_desc': f"Количество заданий: {h.get('tasks_count')}" if h.get('tasks_count') is not None else '',
                'badge': badge,
                'color': color,
                'icon': 'ph-file-text',
                'status': h.get('status'),
                'action_label': action_label,
                'action_url': h.get('url') or '/submissions',
            })

        main_event = events[0] if events else None
        actual_events_count = len(events)
        is_today = (day == today_display_date)
        is_past = (day < today_display_date)
        is_future = (day > today_display_date)

        # Check completion status for the day
        has_actual = (actual_events_count > 0)
        day_actual_events = events
        all_lessons_done = all(e.get('status') in ('completed', 'done') for e in day_actual_events if e['type'] == 'lesson')
        all_hw_done = all((e.get('status') or '').upper() in ('SUBMITTED', 'GRADED', 'ACCEPTED') for e in day_actual_events if e['type'] == 'homework')
        is_completed = has_actual and all_lessons_done and all_hw_done
        has_uncompleted_past = is_past and has_actual and not is_completed

        weekdays_payload.append({
            'name': day_names[index],
            'short_name': day_names[index],
            'full_name': RU_WEEKDAY_NAMES_FULL[index],
            'day_name': RU_WEEKDAY_NAMES_FULL[index],
            'date': day.day,
            'month_name': RU_MONTHS_GEN[day.month - 1],
            'short_date_label': f"{day_names[index]}, {day.day} {RU_MONTHS_GEN[day.month - 1][:3]}",
            'date_badge': f"Сегодня, {day.day} {RU_MONTHS_GEN[day.month - 1]}" if is_today else f"{day.day} {RU_MONTHS_GEN[day.month - 1]}",
            'iso': day_iso,
            'is_today': is_today,
            'is_past': is_past,
            'is_future': is_future,
            'is_completed': is_completed,
            'has_uncompleted_past': has_uncompleted_past,
            'day_index': index,
            'events': events,
            'main_event': main_event,
            'events_count': actual_events_count,
        })

    # Pick default selected day
    default_selected_day_index = 0
    if target_date:
        for idx, d in enumerate(weekdays_payload):
            if d.get('iso') == target_date.isoformat():
                default_selected_day_index = idx
                break
    else:
        today_matches = [i for i, d in enumerate(weekdays_payload) if d['is_today']]
        if today_matches:
            default_selected_day_index = today_matches[0]
        else:
            with_events = [i for i, d in enumerate(weekdays_payload) if d['events_count'] > 0]
            if with_events:
                default_selected_day_index = with_events[0]

    if 'streak_days' not in weekly_stats:
        weekly_stats['streak_days'] = real_streak

    from app.timespace.flags import personal_domain_enabled, reminders_enabled, student_workspace_v4_enabled, teacher_workspace_v5_enabled
    return render_template(
        tpl_name,
        timespace_personal_enabled=personal_domain_enabled(),
        timespace_reminders_enabled=reminders_enabled(),
        timespace_student_v4_enabled=student_workspace_v4_enabled() and (current_user.is_student() or current_user.is_parent()),
        timespace_teacher_v5_enabled=teacher_workspace_v5_enabled() and not (current_user.is_student() or current_user.is_parent()),
        schedule_page_data={
            'active_user': {'id': current_user.id, 'name': getattr(current_user, 'full_name', None) or current_user.username, 'role': current_user.role},
            'is_admin': current_user.is_admin() or current_user.is_creator(),
            'is_teacher_capable': bool(current_user.is_authenticated and not current_user.is_student() and _can_manage_schedule()),
            'lessons': raw_lessons_payload,
            'weekdays': weekdays_payload,
            'default_selected_day_index': default_selected_day_index,
            'selected_day': weekdays_payload[default_selected_day_index] if weekdays_payload else None,
            'today_iso': today_display_date.isoformat(),
            'focused_date': target_date.isoformat() if target_date else (today_display_date.isoformat()),
            'view_mode': view_mode,
            'active_homework': active_homework,
            'homework_load_state': student_homework_load_state if current_user.is_student() else teacher_homework_load_state,
            'useful_materials': useful_materials,
            'student_notes_general': student_notes_text,
            'teacher_name': teacher_name,
            'teacher_avatar': teacher_avatar,
            'weekly_stats': weekly_stats,
            'stats': weekly_stats,
            'weekly_bars': weekly_bars,
            'weekly_goals': weekly_goals,
            'week_offset': week_offset,
            'week_label': week_label,
            'timezone': timezone,
            'tz_name': timezone,
            'base_url': url_for('schedule.schedule'),
            'can_manage': _can_manage_schedule(),
            'accessible_students': accessible_students_data,
            'all_accessible_students': all_accessible_students_data,
            'admin_teachers': admin_teachers_payload,
            'teacher_homework_items': teacher_homework_items,
            'attention_items': teacher_attention_items,
            'availability_load_state': availability_load_state,
            'recurring_series': recurring_series_payload,
            'availability_intervals': avail_intervals_payload,
            'availability_exceptions': avail_exceptions_payload,
            'is_temporal_canvas_preview': bool(preview_template),
        },
        week_days=week_days,
        week_label=week_label,
        time_labels=time_labels,
        day_events=day_events_json,
        slot_minutes=slot_minutes,
        total_slots=total_slots,
        day_start_hour=day_start_hour,
        day_end_hour=day_end_hour,
        week_offset=week_offset,
        status_filter=status_filter,
        category_filter=category_filter,
        timezone=timezone,
        student_filter=student_filter,
        students=students,
        statuses=statuses,
        categories=categories,
        can_manage_schedule=_can_manage_schedule(),
        is_student_view=current_user.is_student(),
        is_parent_view=current_user.is_parent(),
        parent_children=parent_children_ctx,
        selected_child=selected_parent_child,
        agenda=agenda,
        agenda_week_sidebar=agenda_week_sidebar,
        view_mode=view_mode,
        today_display_date=today_display_date,
        day_names=day_names,
        day_columns_count=day_columns_count,
        month_weeks=month_weeks,
    )


@schedule_bp.route('/teacher/lessons')
@login_required
def teacher_lessons():
    """Оставляет старый адрес доступным как переход в расписание."""
    return redirect(url_for('schedule.schedule'))

@schedule_bp.route('/schedule/create-lesson', methods=['POST'])
@login_required
def schedule_create_lesson():
    """Создание урока из расписания"""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.create') and not current_user.is_tutor()):
        flash('У вас недостаточно прав для создания уроков.', 'danger')
        return redirect(url_for('schedule.schedule'))
        
    try:
        student_id = request.form.get('student_id', type=int)
        start_time_utc = request.form.get('start_time_utc')
        lesson_date_str = request.form.get('lesson_date')
        lesson_time_str = request.form.get('lesson_time') or request.form.get('start_time')
        duration = request.form.get('duration', 60, type=int)
        is_test_form = request.form.get('is_test') in ('true', '1', 'on', True)
        lesson_type = 'test' if is_test_form else (request.form.get('lesson_type') or 'regular').strip().lower()
        timezone = (request.form.get('timezone') or _schedule_timezone_from_user()).strip()
        lesson_mode = request.form.get('lesson_mode', 'single')
        repeat_count = request.form.get('repeat_count', type=int)

        if not student_id or (not lesson_date_str and not start_time_utc):
            error_message = 'Заполните все обязательные поля'
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({
                    'success': False,
                    'error': error_message
                }), 400
            flash(error_message, 'error')
            return redirect(url_for('schedule.schedule'))

        base_lesson_datetime = _extract_clean_lesson_datetime(
            lesson_date_str, lesson_time_str, timezone, start_time_utc=start_time_utc,
            fold=request.form.get('fold'),
        )

        student = Student.query.get_or_404(student_id)
        allowed_student_ids = _resolve_accessible_student_ids_for_current_user()
        if allowed_student_ids is not None and student.student_id not in allowed_student_ids:
            error_message = 'Доступ запрещен'
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({'success': False, 'error': error_message}), 403
            flash(error_message, 'danger')
            return redirect(url_for('schedule.schedule'))

        # Явное разрешение преподавателя и предмета через ownership_service
        from app.schedule.ownership_service import (
            resolve_lesson_ownership_details,
            OwnershipValidationError,
            OwnershipSecurityError,
        )
        req_teacher_id = request.form.get('teacher_id', type=int)
        req_subject = request.form.get('subject')
        req_exam_course_id = request.form.get('exam_course_id', type=int)
        req_course_key = request.form.get('course_key')
        try:
            resolved_teacher_id, resolved_subject, resolved_course_id = resolve_lesson_ownership_details(
                actor_user=current_user,
                student=student,
                requested_teacher_id=req_teacher_id,
                requested_subject=req_subject,
                requested_exam_course_id=req_exam_course_id,
                requested_course_key=req_course_key,
                lesson_type=lesson_type,
            )
        except OwnershipValidationError as own_err:
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({'success': False, 'error': str(own_err)}), 400
            flash(str(own_err), 'danger')
            return redirect(url_for('schedule.schedule'))
        except OwnershipSecurityError as own_err:
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({'success': False, 'error': str(own_err)}), 403
            flash(str(own_err), 'danger')
            return redirect(url_for('schedule.schedule'))

        if lesson_mode == 'recurring' and repeat_count and repeat_count > 1:
            lessons_to_create = repeat_count
        else:
            lessons_to_create = 1

        effective_tutor_id = resolved_teacher_id or (current_user.id if current_user.is_tutor() else None)

        from app.schedule.ownership_service import acquire_scheduling_locks
        acquire_scheduling_locks(student_id, effective_tutor_id)

        created_lessons = []
        for week_offset in range(lessons_to_create):
            lesson_datetime = base_lesson_datetime + timedelta(weeks=week_offset)
            
            if _student_has_overlap(student_id, lesson_datetime, duration):
                if lessons_to_create == 1:
                    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                    if is_ajax:
                        return jsonify({'success': False, 'error': 'В это время ученик занят на другом уроке'}), 409
                    flash('В это время ученик занят на другом уроке', 'danger')
                    return redirect(url_for('schedule.schedule'))
                logger.warning(
                    f"Пересечение уроков: student_id={student_id}, "
                    f"start={lesson_datetime}, duration={duration}. Пропускаем."
                )
                continue

            if effective_tutor_id and _tutor_has_overlap(effective_tutor_id, lesson_datetime, duration):
                if lessons_to_create == 1:
                    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                    if is_ajax:
                        return jsonify({'success': False, 'error': 'В это время у вас уже есть занятие'}), 409
                    flash('В это время у вас уже есть занятие', 'danger')
                    return redirect(url_for('schedule.schedule'))
                logger.warning(
                    f"Пересечение уроков у преподавателя: tutor_id={effective_tutor_id}, "
                    f"start={lesson_datetime}, duration={duration}. Пропускаем."
                )
                continue
            
            new_lesson = Lesson(
                student_id=student_id,
                teacher_id=resolved_teacher_id,
                subject=resolved_subject,
                exam_course_id=resolved_course_id,
                lesson_date=lesson_datetime,
                duration=duration,
                lesson_type=lesson_type,
                status='planned'
            )
            db.session.add(new_lesson)
            created_lessons.append(new_lesson)

        if not created_lessons:
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({'success': False, 'error': 'Не удалось создать уроки из-за конфликтов расписания'}), 409
            flash('Не удалось создать уроки из-за конфликтов расписания', 'danger')
            return redirect(url_for('schedule.schedule'))

        # 1. ЖЕСТКИЙ ИЗОЛИРОВАННЫЙ КОММИТ УРОКОВ В БД
        try:
            db.session.commit()
            try:
                from app.realtime.events import emit_lesson_event
                for created_lesson in created_lessons:
                    emit_lesson_event(
                        'schedule.lesson_created',
                        created_lesson,
                        actor_id=current_user.id,
                        defer_to_commit=False,
                    )
            except Exception:
                pass
            for created_lesson in created_lessons:
                print(f"[LESSON PERSIST SUCCESS] Lesson ID={created_lesson.lesson_id}, Date={created_lesson.lesson_date}, Student={created_lesson.student_id}")
        except Exception as e:
            db.session.rollback()
            print(f"[CREATE_LESSON ERROR] Failed to commit lessons to DB: {e}")
            raise

        # 2. НЕЗАВИСИМЫЙ БЛОК ОТПРАВКИ УВЕДОМЛЕНИЙ (Ошибки отправки НЕ отменяют уроки!)
        try:
            notify_scheduled_lessons_batch(
                created_lessons,
                student,
                actor_user_id=current_user.id,
                headline='Новый урок запланирован',
            )
        except Exception as notify_err:
            print(f"[CREATE_LESSON NOTIFY WARNING] TG notification failed: {notify_err}")
        
        for created_lesson in created_lessons:
            audit_logger.log(
                action='create_lesson_from_schedule',
                entity='Lesson',
                entity_id=created_lesson.lesson_id,
                status='success',
                metadata={
                    'student_id': student_id,
                    'student_name': student.name,
                    'lesson_mode': lesson_mode,
                    'repeat_count': lessons_to_create,
                    'lesson_date': str(created_lesson.lesson_date),
                    'duration': duration,
                    'lesson_type': lesson_type
                }
            )

        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

        if lessons_to_create > 1:
            success_message = f'Создано {lessons_to_create} уроков с {student.name} (на {lessons_to_create} недель)'
            logger.info(f'Created {lessons_to_create} lessons for student {student_id} starting from {base_lesson_datetime}')
        else:
            success_message = f'Урок с {student.name} успешно создан'
            logger.info(f'Created lesson {created_lessons[0].lesson_id} for student {student_id} at {base_lesson_datetime}')

        if is_ajax:
            created_payload = []
            for l in created_lessons:
                dt_display = lesson_storage_to_local(l.lesson_date, timezone)
                created_payload.append({
                    'lesson_id': l.lesson_id,
                    'student': student.name,
                    'student_id': student.student_id,
                    'status': 'Запланирован',
                    'status_code': l.status,
                    'lesson_type': l.lesson_type,
                    'topic': l.topic,
                    'start_time': dt_display.strftime('%H:%M'),
                    'start_total': dt_display.hour * 60 + dt_display.minute,
                    'duration_minutes': int(l.duration or 60),
                    'profile_url': url_for('students.student_profile', student_id=student.student_id),
                    'lesson_url': url_for('lessons.lesson_view', lesson_id=l.lesson_id),
                })
            return jsonify({
                'success': True,
                'message': success_message,
                'created_lessons': created_payload,
            }), 200

        flash(success_message, 'success')
    except Exception as e:
        db.session.rollback()
        error_details = str(e)
        logger.error(f'Error creating lesson: {error_details}', exc_info=True)

        if 'time' in error_details.lower() or 'date' in error_details.lower() or 'strptime' in error_details.lower():
            error_message = f'Ошибка в формате даты или времени: {error_details}'
        elif 'not found' in error_details.lower() or '404' in error_details.lower():
            error_message = 'Ученик не найден'
        else:
            error_message = f'Ошибка при создании урока: {error_details}'

        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

        if is_ajax:
            return jsonify({
                'success': False,
                'error': error_message
            }), 500

        flash(error_message, 'error')

    week_offset = request.form.get('week_offset', 0, type=int)
    status_filter = request.form.get('status_filter', '')
    category_filter = request.form.get('category_filter', '')
    timezone = request.form.get('timezone') or _schedule_timezone_from_user()

    params = {'week': week_offset, 'timezone': timezone}
    if status_filter:
        params['status'] = status_filter
    if category_filter:
        params['category'] = category_filter

    return redirect(url_for('schedule.schedule', **params))


@schedule_bp.route('/schedule/api/lesson/<int:lesson_id>/reschedule', methods=['POST'])
@schedule_bp.route('/schedule/reschedule/<int:lesson_id>', methods=['POST'])
@schedule_bp.route('/api/schedule/lesson/<int:lesson_id>/reschedule', methods=['POST'])
@schedule_bp.route('/api/schedule/reschedule/<int:lesson_id>', methods=['POST'])
@login_required
def schedule_reschedule_lesson(lesson_id: int):
    """Перенос урока на другое время (AJAX и Form)."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.edit') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson, require_write=True):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    if (lesson.status or '').strip().lower() == 'completed':
        return jsonify({'success': False, 'error': 'Проведённый урок нельзя перенести.'}), 409

    start_time_utc = data.get('start_time_utc')
    date_str = (data.get('lesson_date') or data.get('new_date') or data.get('date') or '').strip()
    time_str = (data.get('lesson_time') or data.get('new_time') or data.get('time') or '').strip()
    timezone = (data.get('timezone') or _schedule_timezone_from_user()).strip()

    if not start_time_utc and (not date_str or not time_str):
        return jsonify({'success': False, 'error': 'lesson_date и lesson_time обязательны'}), 400

    try:
        new_dt = _parse_local_datetime(
            date_str, time_str, timezone,
            start_time_utc=start_time_utc, fold=data.get('fold'),
        )
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка формата даты/времени: {e}'}), 400

    duration = int(lesson.duration or 60)
    effective_tutor_id = lesson.teacher_id or (current_user.id if current_user.is_tutor() else None)
    from app.schedule.ownership_service import acquire_scheduling_locks, check_tutor_conflict_isolated
    acquire_scheduling_locks(lesson.student_id, effective_tutor_id)

    if _student_has_overlap(lesson.student_id, new_dt, duration, exclude_lesson_id=lesson.lesson_id):
        return jsonify({'success': False, 'error': 'В это время ученик занят на другом уроке'}), 409
    if effective_tutor_id and check_tutor_conflict_isolated(effective_tutor_id, new_dt, duration, exclude_lesson_id=lesson.lesson_id):
        return jsonify({'success': False, 'error': 'В это время у вас уже есть занятие'}), 409

    try:
        old_dt = lesson.lesson_date
        lesson.lesson_date = new_dt
        if old_dt != new_dt:
            lesson.is_rescheduled = True
            _record_lesson_reschedule_event(lesson, old_dt, new_dt, current_user, reason='schedule_move')
        lesson.tg_reminder_30min_sent = False
        db.session.commit()
        _notify_lesson_reminders_changed(lesson.lesson_id)
        try:
            from app.realtime.events import emit_lesson_event
            emit_lesson_event(
                'schedule.lesson_updated',
                lesson,
                actor_id=current_user.id,
                extra_payload={'rescheduled': old_dt != new_dt},
                defer_to_commit=False,
            )
        except Exception:
            pass

        try:
            if lesson.status == 'planned' and lesson.student:
                _notify_lesson_scheduled(
                    lesson,
                    lesson.student,
                    'Урок перенесён',
                    actor_user_id=current_user.id,
                    old_dt=old_dt,
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit lesson reschedule notification: {e}")
        except Exception as e:
            logger.warning(f"Failed to notify about lesson reschedule: {e}")

        reason = (data.get('reason') or '').strip()[:255] or None
        _record_schedule_audit_sync(
            action='reschedule_lesson',
            entity_id=lesson.lesson_id,
            metadata={
                'student_id': lesson.student_id,
                'old_date': format_utc_iso_z(to_utc_instant(old_dt, assume_utc_if_naive=True)) if old_dt else None,
                'new_date': format_utc_iso_z(to_utc_instant(new_dt, assume_utc_if_naive=True)) if new_dt else None,
                **({'reason': reason} if reason else {}),
            },
        )
        return jsonify({'success': True, 'reason': reason}), 200
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='reschedule_lesson', entity='Lesson', error=str(e))
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/create_lesson', methods=['POST'])
@schedule_bp.route('/sandbox/api/schedule/create', methods=['POST'])
@schedule_bp.route('/api/schedule/create', methods=['POST'])
@login_required
def create_schedule_lesson_api():
    """API создания урока с гарантией коммита в БД."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.create') and not current_user.is_tutor()):
        return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403
    data = request.get_json(force=True, silent=True) or (request.form.to_dict() if request.form else {})

    try:
        raw_student_id = data.get('student_id') or data.get('student')
        start_time_utc = data.get('start_time_utc')
        raw_date = data.get('lesson_date') or data.get('start_time') or data.get('date')
        raw_time = data.get('time') or data.get('lesson_time') or ''
        topic = data.get('topic') or data.get('notes') or 'Занятие по расписанию'
        req_tz = (data.get('timezone') or _schedule_timezone_from_user()).strip()

        if not raw_student_id or (not raw_date and not start_time_utc):
            return jsonify({'status': 'error', 'message': 'Укажите ученика и дату урока'}), 400

        try:
            clean_date = _extract_clean_lesson_datetime(
                str(raw_date or ''), str(raw_time or ''), req_tz,
                start_time_utc=start_time_utc, fold=data.get('fold'),
            )
        except NonexistentLocalTimeError:
            return jsonify({'status': 'error', 'message': 'Такого местного времени нет из-за перехода часового пояса. Выберите другое время.'}), 400
        except AmbiguousLocalTimeError:
            return jsonify({'status': 'error', 'message': 'Местное время встречается дважды. Выберите первое или второе вхождение.'}), 400
        except ValueError as err:
            return jsonify({'status': 'error', 'message': f'Некорректная дата или время: {err}'}), 400

        student = Student.query.filter(
            (Student.student_id == raw_student_id) | (Student.user_id == raw_student_id)
        ).first()

        if not student:
            return jsonify({'status': 'error', 'message': f'Ученик #{raw_student_id} не найден в БД'}), 404
        if not _require_lesson_in_scope(Lesson(student_id=student.student_id)):
            return jsonify({'status': 'error', 'message': 'Ученик вне области доступа'}), 403

        try:
            duration = int(data.get('duration') or 60)
        except (TypeError, ValueError):
            duration = 60
        if duration < 15 or duration > 360:
            return jsonify({'status': 'error', 'message': 'Некорректная длительность урока'}), 400

        is_test_req = data.get('is_test') in (True, 'true', '1', 1) or str(data.get('lesson_type', '')).strip().lower() == 'test'
        lesson_type_val = 'test' if is_test_req else (data.get('lesson_type') or 'individual').strip().lower()

        # Явное разрешение преподавателя и предмета через ownership_service
        from app.schedule.ownership_service import (
            resolve_lesson_ownership_details,
            check_tutor_conflict_isolated,
            acquire_scheduling_locks,
            OwnershipValidationError,
            OwnershipSecurityError,
        )
        req_teacher_id = data.get('teacher_id')
        req_subject = data.get('subject')
        req_exam_course_id = data.get('exam_course_id')
        req_course_key = data.get('course_key')
        try:
            resolved_teacher_id, resolved_subject, resolved_course_id = resolve_lesson_ownership_details(
                actor_user=current_user,
                student=student,
                requested_teacher_id=int(req_teacher_id) if req_teacher_id else None,
                requested_subject=str(req_subject) if req_subject else None,
                requested_exam_course_id=req_exam_course_id,
                requested_course_key=str(req_course_key) if req_course_key else None,
                lesson_type=lesson_type_val,
            )
        except OwnershipValidationError as own_err:
            return jsonify({'status': 'error', 'message': str(own_err)}), 400
        except OwnershipSecurityError as own_err:
            return jsonify({'status': 'error', 'message': str(own_err)}), 403

        effective_tutor_id = resolved_teacher_id or (current_user.id if current_user.is_tutor() else None)

        # Конкурентная сериализация через блокировку строк БД
        acquire_scheduling_locks(student.student_id, effective_tutor_id)

        # Проверка доступности преподавателя (Sprint 2.4)
        if effective_tutor_id and not is_test_req and not data.get('ignore_availability'):
            from app.schedule.recurrence_service import check_teacher_availability
            local_dt = lesson_storage_to_local(clean_date, req_tz)
            if local_dt:
                is_avail, avail_reason = check_teacher_availability(
                    effective_tutor_id,
                    local_dt.date(),
                    local_dt.strftime('%H:%M'),
                    duration,
                    req_tz,
                )
                if not is_avail:
                    return jsonify({
                        'status': 'error',
                        'message': f'Преподаватель недоступен: {avail_reason}',
                        'availability_conflict': True,
                    }), 409

        # Ветка создания повторяющейся серии (Sprint 2.4)
        if data.get('is_recurring'):
            from app.schedule.recurrence_service import create_recurring_series
            local_dt = lesson_storage_to_local(clean_date, req_tz)
            end_date_str = data.get('recurrence_end_date') or data.get('end_date')
            end_date_val = None
            if end_date_str:
                try:
                    end_date_val = datetime.strptime(str(end_date_str).strip(), '%Y-%m-%d').date()
                except Exception:
                    pass
            slot, gen_res = create_recurring_series(
                actor_user=current_user,
                student_id=student.student_id,
                weekday=local_dt.weekday(),
                time_hhmm=local_dt.strftime('%H:%M'),
                duration=duration,
                subject=resolved_subject,
                timezone_str=req_tz,
                start_date=local_dt.date(),
                end_date=end_date_val,
                topic=topic,
                skip_conflicts=bool(data.get('skip_conflicts', True)),
                fold_policy=data.get('fold_policy', 'earlier'),
                exam_course_id=resolved_course_id,
                course_key=str(req_course_key) if req_course_key else None,
            )
            if gen_res:
                try:
                    notify_scheduled_lessons_batch(
                        list(gen_res),
                        student,
                        actor_user_id=current_user.id,
                        headline='Новая серия уроков запланирована',
                    )
                except Exception as batch_err:
                    logger.warning("Failed to notify recurring batch: %s", batch_err)

            return jsonify({
                'status': 'success',
                'success': True,
                'message': f'Регулярное расписание создано! Сформировано уроков: {gen_res.get("created_count", 0)}',
                'slot_id': slot.slot_id,
                'created_count': gen_res.get('created_count', 0),
                'created': gen_res.get('created', []),
                'skipped_conflicts': gen_res.get('skipped_conflicts', []),
            }), 201

        if not is_test_req and _student_has_overlap(student.student_id, clean_date, duration):
            return jsonify({'status': 'error', 'message': 'В это время ученик занят на другом уроке'}), 409

        if effective_tutor_id and not is_test_req and check_tutor_conflict_isolated(effective_tutor_id, clean_date, duration):
            return jsonify({'status': 'error', 'message': 'В это время у вас уже есть занятие'}), 409

        notes = data.get('notes') or data.get('description') or ''
        notes_val = str(notes).strip() if notes else None
        if is_test_req and (not notes_val or '__TEST__' not in notes_val):
            notes_val = ((notes_val or '') + ' __TEST__').strip()

        homework = data.get('homework') or ''
        student_notes = data.get('student_notes') or data.get('teacher_notes') or ''
        materials_raw = data.get('materials')
        materials = []
        if isinstance(materials_raw, list):
            materials = [m for m in materials_raw if isinstance(m, dict) and m.get('name')]
        elif isinstance(materials_raw, str) and materials_raw.strip():
            try:
                import json
                parsed = json.loads(materials_raw)
                if isinstance(parsed, list):
                    materials = [m for m in parsed if isinstance(m, dict) and m.get('name')]
            except Exception:
                materials = [{'name': materials_raw.strip(), 'url': ''}]

        new_lesson = Lesson(
            student_id=student.student_id,
            teacher_id=resolved_teacher_id,
            subject=resolved_subject,
            exam_course_id=resolved_course_id,
            lesson_date=clean_date,
            topic=topic,
            notes=notes_val,
            homework=str(homework).strip() if homework else None,
            student_notes=str(student_notes).strip() if student_notes else None,
            materials=materials if materials else None,
            status=(data.get('status') or 'planned').strip().lower(),
            duration=duration,
            lesson_type=lesson_type_val,
        )

        db.session.add(new_lesson)
        db.session.commit()
        try:
            from app.realtime.events import emit_lesson_event
            emit_lesson_event(
                'schedule.lesson_created',
                new_lesson,
                actor_id=current_user.id,
                defer_to_commit=False,
            )
        except Exception:
            pass

        # 📲 ОТДЕЛЬНЫЙ ИЗОЛИРОВАННЫЙ БЛОК ТЕЛЕГРАМ-УВЕДОМЛЕНИЙ (Ошибки сети НЕ отменяют урок!)
        try:
            if new_lesson.status == 'planned':
                _notify_lesson_scheduled(
                    new_lesson,
                    student,
                    'Новый урок запланирован',
                    actor_user_id=current_user.id,
                )
        except Exception:
            logger.exception('Schedule API: lesson %s was created, but notification failed', new_lesson.lesson_id)

        return jsonify({
            'status': 'success',
            'success': True,
            'message': 'Урок успешно сохранен!',
            'lesson_id': new_lesson.lesson_id,
            'room_url': url_for('lessons.lesson_interactive_room', lesson_id=new_lesson.lesson_id),
        }), 200

    except Exception as err:
        db.session.rollback()
        import traceback
        logger.exception('Schedule API: failed to create lesson')
        return jsonify({'status': 'error', 'message': f'Ошибка БД: {str(err)}'}), 500


@schedule_bp.route('/api/schedule/update_lesson/<int:lesson_id>', methods=['POST', 'PUT'])
@schedule_bp.route('/sandbox/api/schedule/update/<int:lesson_id>', methods=['POST', 'PUT'])
@schedule_bp.route('/api/schedule/update/<int:lesson_id>', methods=['POST', 'PUT'])
@login_required
def update_schedule_lesson_api(lesson_id: int):
    """API обновления урока с поддержкой всех расширенных полей."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.edit') and not current_user.is_tutor()):
        return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403
    try:
        lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
        if not _require_lesson_in_scope(lesson, require_write=True):
            return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403
        data = request.get_json(force=True, silent=True) or request.form or {}

        if 'topic' in data:
            lesson.topic = str(data['topic']).strip() or lesson.topic
        if 'start_time_utc' in data or 'lesson_date' in data or 'start_time' in data or 'time' in data:
            start_time_utc = data.get('start_time_utc')
            raw_date = data.get('lesson_date') or data.get('start_time')
            raw_time = data.get('time') or data.get('lesson_time') or ''
            req_tz = (data.get('timezone') or _schedule_timezone_from_user()).strip()
            new_date = _extract_clean_lesson_datetime(
                str(raw_date or ''), str(raw_time or ''), req_tz,
                start_time_utc=start_time_utc, fold=data.get('fold'),
            )
        else:
            new_date = lesson.lesson_date

        new_student_id = lesson.student_id
        if 'student_id' in data:
            target_student = Student.query.filter(
                (Student.student_id == int(data['student_id'])) | (Student.user_id == int(data['student_id']))
            ).first()
            if not target_student:
                return jsonify({'status': 'error', 'message': 'Ученик не найден'}), 404
            probe = Lesson(student_id=target_student.student_id)
            if not _require_lesson_in_scope(probe):
                return jsonify({'status': 'error', 'message': 'Ученик вне области доступа'}), 403
            new_student_id = target_student.student_id

        try:
            new_duration = int(data.get('duration', lesson.duration or 60))
        except (TypeError, ValueError):
            new_duration = 60
        if new_duration < 15 or new_duration > 360:
            return jsonify({'status': 'error', 'message': 'Некорректная длительность'}), 400

        is_test_val = None
        if 'is_test' in data:
            is_test_val = data.get('is_test') in (True, 'true', '1', 1)
        elif str(data.get('lesson_type', '')).strip().lower() == 'test':
            is_test_val = True
        else:
            is_test_val = _is_lesson_test(lesson)

        from app.schedule.ownership_service import acquire_scheduling_locks, check_tutor_conflict_isolated
        effective_tutor_id = lesson.teacher_id or (current_user.id if current_user.is_tutor() else None)
        acquire_scheduling_locks(new_student_id, effective_tutor_id)

        if not is_test_val and _student_has_overlap(new_student_id, new_date, new_duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'status': 'error', 'message': 'В это время ученик занят на другом уроке'}), 409

        if effective_tutor_id and not is_test_val and check_tutor_conflict_isolated(effective_tutor_id, new_date, new_duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'status': 'error', 'message': 'В это время у вас уже есть занятие'}), 409

        # Защита от несанкционированного изменения teacher_id
        if 'teacher_id' in data and data['teacher_id'] is not None:
            if not (current_user.is_creator() or current_user.is_admin()):
                return jsonify({'status': 'error', 'message': 'Преподаватель не может изменять привязку урока к другому учителю'}), 403
            lesson.teacher_id = int(data['teacher_id'])

        if ('subject' in data and data['subject']) or ('exam_course_id' in data and data['exam_course_id'] is not None) or ('course_key' in data and data['course_key']):
            req_subj = str(data['subject']).strip() if data.get('subject') else None
            req_cid = data.get('exam_course_id')
            req_ckey = str(data['course_key']).strip() if data.get('course_key') else None
            cid_changed = (req_cid not in (None, '', 0, '0') and int(req_cid) != lesson.exam_course_id)
            subj_changed = bool(req_subj and req_subj != (lesson.subject or '').strip())
            if cid_changed or subj_changed or req_ckey:
                if lesson.status == 'completed' or bool(lesson.balance_deducted):
                    return jsonify({'status': 'error', 'message': 'Нельзя изменить предмет у завершённого или списанного урока'}), 409
                from app.schedule.ownership_service import (
                    resolve_lesson_ownership_details,
                    OwnershipValidationError,
                    OwnershipSecurityError,
                )
                target_st = db.session.get(Student, new_student_id)
                try:
                    _tid, resolved_subj, resolved_cid = resolve_lesson_ownership_details(
                        actor_user=current_user,
                        student=target_st,
                        requested_teacher_id=lesson.teacher_id,
                        requested_subject=req_subj,
                        requested_exam_course_id=req_cid,
                        requested_course_key=req_ckey,
                        lesson_type=lesson.lesson_type,
                    )
                except OwnershipValidationError as own_err:
                    return jsonify({'status': 'error', 'message': str(own_err)}), 400
                except OwnershipSecurityError as own_err:
                    return jsonify({'status': 'error', 'message': str(own_err)}), 403
                lesson.subject = resolved_subj
                lesson.exam_course_id = resolved_cid

        old_dt_upd = lesson.lesson_date
        lesson.lesson_date = new_date
        if old_dt_upd != new_date:
            lesson.is_rescheduled = True
            _record_lesson_reschedule_event(lesson, old_dt_upd, new_date, current_user, reason='schedule_update')
        lesson.student_id = new_student_id
        lesson.duration = new_duration
        if 'status' in data:
            if data['status'] not in ('planned', 'in_progress', 'completed', 'cancelled'):
                return jsonify({'status': 'error', 'message': 'Некорректный статус'}), 400
            try:
                transition_lesson_status(
                    lesson, data['status'],
                    source="schedule_lesson_update_api",
                    reason="teacher_updated_schedule_lesson_status",
                    actor_user_id=getattr(current_user, "id", None),
                )
            except LessonLifecycleError as exc:
                db.session.rollback()
                return jsonify({'status': 'error', 'message': str(exc)}), 409

        if 'notes' in data or 'description' in data:
            val = data.get('notes') if 'notes' in data else data.get('description')
            lesson.notes = str(val).strip() if val else None
        if 'homework' in data:
            val = data.get('homework')
            lesson.homework = str(val).strip() if val else None
        if 'student_notes' in data or 'teacher_notes' in data:
            val = data.get('student_notes') if 'student_notes' in data else data.get('teacher_notes')
            lesson.student_notes = str(val).strip() if val else None
        if 'materials' in data:
            materials_raw = data.get('materials')
            if isinstance(materials_raw, list):
                lesson.materials = [m for m in materials_raw if isinstance(m, dict) and m.get('name')]
            elif isinstance(materials_raw, str):
                try:
                    import json
                    parsed = json.loads(materials_raw)
                    if isinstance(parsed, list):
                        lesson.materials = [m for m in parsed if isinstance(m, dict) and m.get('name')]
                    else:
                        lesson.materials = None
                except Exception:
                    lesson.materials = [{'name': materials_raw.strip(), 'url': ''}] if materials_raw.strip() else None
            elif materials_raw is None:
                lesson.materials = None

        if 'is_test' in data:
            if is_test_val:
                lesson.lesson_type = 'test'
                if lesson.notes and '__NOT_TEST__' in lesson.notes:
                    lesson.notes = lesson.notes.replace('__NOT_TEST__', '').strip() or None
                if not lesson.notes or '__TEST__' not in lesson.notes:
                    lesson.notes = ((lesson.notes or '') + ' __TEST__').strip()
            else:
                if lesson.lesson_type == 'test':
                    lesson.lesson_type = 'individual'
                if lesson.notes and '__TEST__' in lesson.notes:
                    lesson.notes = lesson.notes.replace('__TEST__', '').strip() or None
                topic = str(getattr(lesson, 'topic', '') or '')
                if re.search(r'(?i)(тест|test|проверк|poyasa)', topic):
                    lesson.notes = ((lesson.notes or '') + ' __NOT_TEST__').strip()
        elif 'lesson_type' in data:
            lt = str(data['lesson_type']).strip().lower()
            if lt in ('regular', 'individual', 'test', 'exam', 'introductory', 'group', 'webinar'):
                lesson.lesson_type = lt

        db.session.commit()
        if old_dt_upd != new_date or 'status' in data:
            _notify_lesson_reminders_changed(lesson.lesson_id)
        try:
            from app.realtime.events import emit_lesson_event
            emit_lesson_event(
                'schedule.lesson_updated',
                lesson,
                actor_id=current_user.id,
                extra_payload={'rescheduled': old_dt_upd != new_date},
                defer_to_commit=False,
            )
        except Exception:
            pass
        if old_dt_upd != new_date:
            reason_upd = (data.get('reason') or '').strip()[:255] or None
            _record_schedule_audit_sync(
                action='reschedule_lesson',
                entity_id=lesson.lesson_id,
                metadata={
                    'student_id': lesson.student_id,
                    'old_date': format_utc_iso_z(to_utc_instant(old_dt_upd, assume_utc_if_naive=True)) if old_dt_upd else None,
                    'new_date': format_utc_iso_z(to_utc_instant(new_date, assume_utc_if_naive=True)) if new_date else None,
                    **({'reason': reason_upd} if reason_upd else {}),
                },
            )
        req_tz = (data.get('timezone') or _schedule_timezone_from_user()).strip()
        local_start = lesson_storage_to_local(lesson.lesson_date, req_tz) if lesson.lesson_date else None
        duration_min = int(lesson.duration or 60)
        local_end = (local_start + timedelta(minutes=duration_min)) if local_start else None

        updated_payload = {
            'lesson_id': lesson.lesson_id,
            'id': lesson.lesson_id,
            'student_id': lesson.student_id,
            'student_name': lesson.student.name if lesson.student else 'Ученик',
            'subject': lesson.subject or 'Информатика',
            'teacher_id': lesson.teacher_id,
            'topic': lesson.topic,
            'status': lesson.status,
            'start_date': local_start.strftime('%Y-%m-%d') if local_start else '',
            'start_time': local_start.strftime('%H:%M') if local_start else '',
            'end_time': local_end.strftime('%H:%M') if local_end else '',
            'duration_minutes': duration_min,
            'duration': duration_min,
            'lesson_type': lesson.lesson_type,
            'is_test': _is_lesson_test(lesson),
            'notes': lesson.notes,
            'description': lesson.notes,
            'homework': lesson.homework,
            'student_notes': lesson.student_notes,
            'materials': lesson.materials or [],
        }

        return jsonify({
            'status': 'success',
            'success': True,
            'message': 'Урок обновлен!',
            'lesson': updated_payload
        }), 200

    except Exception as err:
        db.session.rollback()
        logger.exception('Schedule API: failed to update lesson %s', lesson_id)
        return jsonify({'status': 'error', 'message': str(err)}), 500


def _collect_lesson_schedule_history(lesson: Lesson) -> dict:
    """Collect latest schedule change reasons/history from AuditLog & RecurringSlotException."""
    history = []
    last_cancel_reason = None
    last_reschedule_reason = None
    try:
        rows = (
            AuditLog.query.filter(
                AuditLog.entity == 'Lesson',
                AuditLog.entity_id == lesson.lesson_id,
                AuditLog.action.in_([
                    'set_lesson_status',
                    'reschedule_lesson',
                    'cancel_recurring_instance',
                    'reschedule_recurring_instance',
                ]),
            )
            .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
            .limit(8)
            .all()
        )
        for row in rows:
            meta = row.get_metadata() or {}
            reason = (meta.get('reason') or '').strip() if isinstance(meta.get('reason'), str) else ''
            entry = {
                'action': row.action,
                'timestamp': row.timestamp.isoformat() if row.timestamp else None,
                'old_status': meta.get('old_status'),
                'new_status': meta.get('new_status'),
                'old_date': meta.get('old_date'),
                'new_date': meta.get('new_date'),
                'reason': reason or None,
            }
            history.append(entry)
            if not last_cancel_reason and reason and (
                row.action == 'cancel_recurring_instance'
                or (row.action == 'set_lesson_status' and meta.get('new_status') == 'cancelled')
            ):
                last_cancel_reason = reason
            if not last_reschedule_reason and reason and row.action in ('reschedule_lesson', 'reschedule_recurring_instance'):
                last_reschedule_reason = reason

        if lesson.recurring_slot_id and lesson.slot_origin_date:
            exc = RecurringSlotException.query.filter_by(
                slot_id=lesson.recurring_slot_id,
                exception_date=lesson.slot_origin_date,
            ).first()
            if exc and exc.reason:
                if exc.action == 'skip' and not last_cancel_reason:
                    last_cancel_reason = exc.reason
                elif exc.action == 'rescheduled' and not last_reschedule_reason:
                    last_reschedule_reason = exc.reason
    except Exception:
        logger.debug("Could not collect schedule history for lesson %s", lesson.lesson_id, exc_info=True)
    created_utc = to_utc_instant(getattr(lesson, 'created_at', None), assume_utc_if_naive=True)
    return {
        'created_at': format_utc_iso_z(created_utc) if created_utc else None,
        'schedule_history': history,
        'last_cancel_reason': last_cancel_reason,
        'last_reschedule_reason': last_reschedule_reason,
    }


@schedule_bp.route('/api/schedule/lesson/<int:lesson_id>/details', methods=['GET'])
@schedule_bp.route('/schedule/api/lesson/<int:lesson_id>/details', methods=['GET'])
@login_required
def get_lesson_details_api(lesson_id: int):
    """Детальная информация об уроке для модального окна просмотра/редактирования."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson):
        return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403

    tz = _schedule_timezone_from_user()
    local_start = lesson_storage_to_local(lesson.lesson_date, tz) if lesson.lesson_date else None
    duration_min = int(lesson.duration or 60)
    local_end = (local_start + timedelta(minutes=duration_min)) if local_start else None
    hist_info = _collect_lesson_schedule_history(lesson)

    return jsonify({
        'status': 'success',
        'lesson': {
            'lesson_id': lesson.lesson_id,
            'student_id': lesson.student_id,
            'student_name': lesson.student.name if lesson.student else 'Ученик',
            'subject': lesson.subject or 'Информатика',
            'teacher_id': lesson.teacher_id,
            'topic': lesson.topic or '',
            'notes': lesson.notes or '',
            'description': lesson.notes or '',
            'homework': lesson.homework or '',
            'student_notes': lesson.student_notes or '',
            'teacher_notes': lesson.student_notes or '',
            'materials': lesson.materials or [],
            'status': lesson.status or 'planned',
            'duration_minutes': duration_min,
            'lesson_type': lesson.lesson_type or 'individual',
            'date': local_start.strftime('%Y-%m-%d') if local_start else '',
            'start_time': local_start.strftime('%H:%M') if local_start else '',
            'end_time': local_end.strftime('%H:%M') if local_end else '',
            'room_url': url_for('lessons.lesson_interactive_room', lesson_id=lesson.lesson_id),
            'is_recurring': bool(lesson.recurring_slot_id),
            'recurring_slot_id': lesson.recurring_slot_id,
            'created_at': hist_info.get('created_at'),
            'is_rescheduled': bool(lesson.is_rescheduled),
            'is_rescheduled': bool(lesson.is_rescheduled),
            'student_timezone': effective_timezone_name(lesson.student.user) if lesson.student and lesson.student.user else 'Europe/Moscow',
            'capabilities': _lesson_teacher_capabilities(lesson),
            **hist_info,
        }
    })


@schedule_bp.route('/schedule/api/lesson/<int:lesson_id>/set-status', methods=['POST'])
@login_required
def schedule_set_status(lesson_id: int):
    """Быстрое изменение статуса урока (AJAX)."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.edit') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400

    status = (data.get('status') or '').strip()
    if status not in ('planned', 'in_progress', 'completed', 'cancelled'):
        return jsonify({'success': False, 'error': 'Некорректный status'}), 400

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson, require_write=True):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    if status == 'completed':
        return jsonify({
            'success': False,
            'error': 'Проведение урока подтверждается через защищённый сценарий Lesson Room.',
        }), 409
    if lesson.status == "completed" and status != "completed":
        return jsonify({
            'success': False,
            'error': 'Проведённый урок нельзя вернуть в запланированные без отдельной корректировки баланса.',
        }), 409
    reason = (data.get('reason') or '').strip()[:255] or None
    if lesson.status == 'cancelled' and status in ('planned', 'in_progress') and lesson.lesson_date:
        duration = int(lesson.duration or 60)
        effective_tutor_id = lesson.teacher_id or (current_user.id if current_user.is_tutor() else None)
        from app.schedule.ownership_service import acquire_scheduling_locks, check_tutor_conflict_isolated
        acquire_scheduling_locks(lesson.student_id, effective_tutor_id)
        if _student_has_overlap(lesson.student_id, lesson.lesson_date, duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'success': False, 'error': 'Нельзя восстановить урок: в это время у ученика уже есть другое занятие.'}), 409
        if effective_tutor_id and check_tutor_conflict_isolated(effective_tutor_id, lesson.lesson_date, duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'success': False, 'error': 'Нельзя восстановить урок: у вас уже назначено другое занятие на это время.'}), 409

    try:
        old_status = lesson.status
        start_now = moscow_now()
        _transitioned, balance_notice = transition_lesson_status(
            lesson, status,
            source="schedule_set_status_api",
            reason=reason or "teacher_changed_lesson_status",
            actor_user_id=getattr(current_user, "id", None),
            started_at=start_now if status == 'in_progress' else None,
        )
        if status == 'in_progress' and old_status != 'in_progress' and lesson.lesson_date:
            try:
                ld_utc = lesson_storage_to_utc(lesson.lesson_date)
                lesson.student_late = bool(ld_utc and start_now > ld_utc + timedelta(minutes=15))
            except Exception:
                pass
        db.session.commit()
        _notify_lesson_reminders_changed(lesson.lesson_id)

        try:
            if status == 'in_progress' and old_status != 'in_progress':
                try:
                    from app.telegram.notifications import notify_lesson_started_for_lesson
                    notify_lesson_started_for_lesson(int(lesson.lesson_id), actor_user_id=current_user.id)
                except Exception:
                    logger.warning('notify_lesson_started_for_lesson (set_status) failed', exc_info=True)
                try:
                    from app.lessons.lesson_socket import emit_lesson_studio_updated
                    from app.lessons.routes import _lesson_studio_state, _lesson_studio_state_for_viewer
                    emit_lesson_studio_updated(
                        lesson.lesson_id,
                        _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=False),
                        status=getattr(lesson, 'status', None),
                    )
                except Exception:
                    logger.warning('emit_lesson_studio_updated (set_status) failed', exc_info=True)
            elif status == 'planned' and old_status != 'planned' and lesson.student:
                _notify_lesson_scheduled(
                    lesson,
                    lesson.student,
                    'Новый урок запланирован',
                    actor_user_id=current_user.id,
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit lesson_scheduled notification (set_status): {e}")
            elif status == 'cancelled' and old_status != 'cancelled' and lesson.student:
                _notify_lesson_cancelled(
                    lesson,
                    lesson.student,
                    reason=reason or 'Урок отменён в расписании',
                    actor_user_id=current_user.id,
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit lesson_cancelled notification (set_status): {e}")
        except Exception as e:
            logger.warning(f"Failed to notify about lesson status change: {e}")

        _record_schedule_audit_sync(
            action='set_lesson_status',
            entity_id=lesson.lesson_id,
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name if lesson.student else None,
                'old_status': old_status,
                'new_status': status,
                **({'reason': reason} if reason else {}),
            },
        )
        return jsonify({'success': True}), 200
    except LessonLifecycleError as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 409
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='set_lesson_status', entity='Lesson', error=str(e))
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/schedule/api/lesson/<int:lesson_id>/update', methods=['POST'])
@login_required
def schedule_update_lesson(lesson_id: int):
    """Инлайн-редактирование ключевых полей урока (AJAX)."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.edit') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson, require_write=True):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    duration = data.get('duration')
    lesson_type = data.get('lesson_type')
    topic = data.get('topic')
    start_time_utc = data.get('start_time_utc')
    lesson_date = data.get('lesson_date')
    lesson_time = data.get('lesson_time')
    timezone = (data.get('timezone') or _schedule_timezone_from_user()).strip()

    new_lesson_date = None
    if start_time_utc or (lesson_date is not None and lesson_time is not None):
        date_str = str(lesson_date or '').strip()
        time_str = str(lesson_time or '').strip()
        if start_time_utc or (date_str and time_str):
            try:
                new_lesson_date = _parse_local_datetime(date_str, time_str, timezone, start_time_utc=start_time_utc)
            except Exception as e:
                return jsonify({'success': False, 'error': f'Ошибка формата даты/времени: {e}'}), 400

    if duration is not None:
        try:
            duration = int(duration)
        except Exception:
            return jsonify({'success': False, 'error': 'duration должен быть числом'}), 400
        if duration < 30 or duration > 240 or (duration % 30) != 0:
            return jsonify({'success': False, 'error': 'duration: 30..240 с шагом 30'}), 400

    if lesson_type is not None:
        lesson_type = str(lesson_type).strip().lower()
        if lesson_type not in ('regular', 'individual', 'test', 'exam', 'introductory', 'group', 'webinar'):
            return jsonify({'success': False, 'error': 'Некорректный lesson_type'}), 400

    if topic is not None:
        topic = str(topic).strip()
        if len(topic) > 300:
            return jsonify({'success': False, 'error': 'topic слишком длинная'}), 400

    check_date = new_lesson_date if new_lesson_date is not None else lesson.lesson_date
    check_duration = duration if duration is not None else (lesson.duration or 60)
    
    if new_lesson_date is not None or duration is not None:
        effective_tutor_id = lesson.teacher_id or (current_user.id if current_user.is_tutor() else None)
        from app.schedule.ownership_service import acquire_scheduling_locks, check_tutor_conflict_isolated
        acquire_scheduling_locks(lesson.student_id, effective_tutor_id)
        if _student_has_overlap(lesson.student_id, check_date, check_duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'success': False, 'error': 'В это время ученик занят на другом уроке'}), 409
        if effective_tutor_id and check_tutor_conflict_isolated(effective_tutor_id, check_date, check_duration, exclude_lesson_id=lesson.lesson_id):
            return jsonify({'success': False, 'error': 'В это время у вас уже есть занятие'}), 409

    if ('subject' in data and data['subject']) or ('exam_course_id' in data and data['exam_course_id'] is not None) or ('course_key' in data and data['course_key']):
        req_subj = str(data['subject']).strip() if data.get('subject') else None
        req_cid = data.get('exam_course_id')
        req_ckey = str(data['course_key']).strip() if data.get('course_key') else None
        cid_changed = (req_cid not in (None, '', 0, '0') and int(req_cid) != lesson.exam_course_id)
        subj_changed = bool(req_subj and req_subj != (lesson.subject or '').strip())
        if cid_changed or subj_changed or req_ckey:
            if lesson.status == 'completed' or bool(lesson.balance_deducted):
                return jsonify({'success': False, 'error': 'Нельзя изменить предмет у завершённого или списанного урока'}), 409
            from app.schedule.ownership_service import (
                resolve_lesson_ownership_details,
                OwnershipValidationError,
                OwnershipSecurityError,
            )
            try:
                _tid, resolved_subj, resolved_cid = resolve_lesson_ownership_details(
                    actor_user=current_user,
                    student=lesson.student,
                    requested_teacher_id=lesson.teacher_id,
                    requested_subject=req_subj,
                    requested_exam_course_id=req_cid,
                    requested_course_key=req_ckey,
                    lesson_type=lesson_type or lesson.lesson_type,
                )
            except OwnershipValidationError as own_err:
                return jsonify({'success': False, 'error': str(own_err)}), 400
            except OwnershipSecurityError as own_err:
                return jsonify({'success': False, 'error': str(own_err)}), 403
            lesson.subject = resolved_subj
            lesson.exam_course_id = resolved_cid

    try:
        old_dt = lesson.lesson_date
        old = {
            'duration': lesson.duration,
            'lesson_type': lesson.lesson_type,
            'topic': lesson.topic,
            'lesson_date': str(lesson.lesson_date) if lesson.lesson_date else None,
        }

        if new_lesson_date is not None:
            if old_dt != new_lesson_date:
                lesson.is_rescheduled = True
                _record_lesson_reschedule_event(lesson, old_dt, new_lesson_date, current_user, reason='lesson_reschedule')
            lesson.lesson_date = new_lesson_date
        if duration is not None:
            lesson.duration = duration
        if lesson_type is not None:
            lesson.lesson_type = lesson_type
        if topic is not None:
            lesson.topic = topic

        db.session.commit()
        if new_lesson_date is not None:
            _notify_lesson_reminders_changed(lesson.lesson_id)
        try:
            from app.realtime.events import emit_lesson_event
            emit_lesson_event(
                'schedule.lesson_updated',
                lesson,
                actor_id=current_user.id,
                extra_payload={'rescheduled': new_lesson_date is not None and old_dt != new_lesson_date},
                defer_to_commit=False,
            )
        except Exception:
            pass

        try:
            if new_lesson_date is not None and lesson.status == 'planned' and lesson.student:
                from app.telegram.delivery import invalidate_pending_lesson_deliveries
                invalidate_pending_lesson_deliveries(lesson.lesson_id, reason='lesson_rescheduled')
                _notify_lesson_scheduled(
                    lesson,
                    lesson.student,
                    'Урок перенесён',
                    actor_user_id=current_user.id,
                    old_dt=old_dt,
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit lesson update reschedule notification: {e}")
        except Exception as e:
            logger.warning(f"Failed to notify about lesson update reschedule: {e}")

        if new_lesson_date is not None and old_dt != new_lesson_date:
            reason_inline = (data.get('reason') or '').strip()[:255] or None
            _record_schedule_audit_sync(
                action='reschedule_lesson',
                entity_id=lesson.lesson_id,
                metadata={
                    'student_id': lesson.student_id,
                    'old_date': format_utc_iso_z(to_utc_instant(old_dt, assume_utc_if_naive=True)) if old_dt else None,
                    'new_date': format_utc_iso_z(to_utc_instant(new_lesson_date, assume_utc_if_naive=True)) if new_lesson_date else None,
                    **({'reason': reason_inline} if reason_inline else {}),
                },
            )
        audit_logger.log(
            action='update_lesson_inline',
            entity='Lesson',
            entity_id=lesson.lesson_id,
            status='success',
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name if lesson.student else None,
                'old': old,
                'new': {
                    'duration': lesson.duration,
                    'lesson_type': lesson.lesson_type,
                    'topic': lesson.topic,
                }
            }
        )

        response_data = {
            'lesson_id': lesson.lesson_id,
            'duration_minutes': int(lesson.duration or 60),
            'lesson_type': lesson.lesson_type,
            'topic': lesson.topic,
        }
        
        if new_lesson_date is not None:
            response_data['lesson_date'] = str(lesson.lesson_date)
        
        return jsonify({
            'success': True,
            'lesson': response_data
        }), 200
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='update_lesson_inline', entity='Lesson', error=str(e))
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/schedule/api/events')
@schedule_bp.route('/api/schedule/events')
@login_required
def schedule_api_events():
    """
    JSON события для синхронизации внутри интерфейса.
    Права/видимость строго как у расписания.
    """
    if not has_permission(current_user, 'schedule.view') and not has_permission(current_user, 'tools.schedule'):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    start_str = request.args.get('start')
    end_str = request.args.get('end')
    start_date = _parse_date(start_str) if start_str else None
    end_date = _parse_date(end_str) if end_str else None
    timezone = request.args.get('timezone') or _schedule_timezone_from_user()
    timezone = timezone_name(timezone)
    display_tz = timezone_from_name(timezone)

    if current_user.is_authenticated and (current_user.is_admin() or current_user.is_creator()):
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
        raw_scope = request.args.get('teacher_scope')
        if raw_scope:
            from app.schedule.calendar_read_model import _resolve_admin_teacher_scope
            try:
                scope_mode, scope_tid = _resolve_admin_teacher_scope(current_user, raw_scope)
            except ValueError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400
            if scope_mode in ('mine', 'teacher') and scope_tid:
                q = q.filter(Lesson.teacher_id == scope_tid)
    elif current_user.is_tutor():
        q = Lesson.query.filter(Lesson.teacher_id == current_user.id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    elif current_user.is_student():
        student = Student.query.filter_by(user_id=current_user.id).first()
        if not student:
            return jsonify({'success': True, 'events': []})
        q = Lesson.query.filter(Lesson.student_id == student.student_id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    else:
        allowed = _resolve_accessible_student_ids_for_current_user()
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
        if allowed is not None:
            if not allowed:
                q = q.filter(False)
            else:
                q = q.filter(Lesson.student_id.in_(allowed))

    # Push padded date bounds into SQL so we never scan the entire Lessons table in Python.
    # ±1/2 day buffer preserves 100% accuracy across all IANA timezones before exact local filtering below.
    if start_date:
        q = q.filter(Lesson.lesson_date >= datetime.combine(start_date - timedelta(days=1), time.min))
    if end_date:
        q = q.filter(Lesson.lesson_date <= datetime.combine(end_date + timedelta(days=2), time.min))

    lessons = q.all()
    out = []
    for l in lessons:
        if not l.student or not l.lesson_date:
            continue
        dt_display = lesson_storage_to_local(l.lesson_date, timezone)
        if not dt_display:
            continue
        if start_date and dt_display.date() < start_date:
            continue
        if end_date and dt_display.date() > end_date:
            continue

        start_time_str = dt_display.strftime('%H:%M')
        out.append({
            'id': l.lesson_id,
            'lesson_id': l.lesson_id,
            'title': l.topic or (l.subject or 'Занятие'),
            'student_id': l.student.student_id,
            'student': l.student.name,
            'subject': l.subject or 'Информатика',
            'status_code': l.status,
            'lesson_type': l.lesson_type,
            'topic': l.topic,
            'duration_minutes': int(l.duration or 60),
            'start': dt_display.isoformat(),
            'start_iso': format_utc_iso_z(lesson_storage_to_utc(l.lesson_date)),
            'date': dt_display.strftime('%Y-%m-%d'),
            'start_time': start_time_str,
            'time_str': start_time_str,
            'start_total': dt_display.hour * 60 + dt_display.minute,
            'profile_url': url_for('students.student_profile', student_id=l.student.student_id),
            'lesson_url': url_for('lessons.lesson_view', lesson_id=l.lesson_id),
            'room_url': url_for('lessons.lesson_interactive_room', lesson_id=l.lesson_id),
            'teacher_id': l.teacher_id,
            'capabilities': _lesson_teacher_capabilities(l),
        })
    return jsonify({'success': True, 'events': out})


@schedule_bp.route('/schedule/api/lesson/<int:lesson_id>/delete', methods=['POST'])
@schedule_bp.route('/api/schedule/delete_lesson/<int:lesson_id>', methods=['POST', 'DELETE'])
@login_required
def schedule_delete_lesson(lesson_id: int):
    if not _can_manage_schedule():
        return jsonify({'status': 'error', 'success': False, 'error': 'Доступ запрещен'}), 403

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson, require_write=True):
        return jsonify({'status': 'error', 'success': False, 'error': 'Доступ запрещен'}), 403

    try:
        meta = {
            'student_id': lesson.student_id,
            'student_name': lesson.student.name if lesson.student else None,
            'lesson_date': str(lesson.lesson_date),
            'duration': int(lesson.duration or 60),
            'lesson_type': lesson.lesson_type,
            'status': lesson.status,
        }
        if lesson.status == 'planned' and lesson.student:
            try:
                _notify_lesson_cancelled(
                    lesson,
                    lesson.student,
                    reason='Урок отменён и удалён из расписания',
                    actor_user_id=current_user.id,
                )
            except Exception as notify_err:
                logger.warning("Could not dispatch lesson cancellation on delete: %s", notify_err)

        from app.telegram.delivery import invalidate_pending_lesson_deliveries
        live_delete_snapshot = None
        live_delete_rooms = None
        try:
            from app.realtime.events import build_safe_lesson_payload, targets_for_lesson
            live_delete_snapshot = build_safe_lesson_payload(lesson, audience='student')
            live_delete_rooms = targets_for_lesson(lesson)
        except Exception:
            pass
        invalidate_pending_lesson_deliveries(lesson_id, reason='lesson_deleted')
        _purge_lessons_dependencies([lesson_id])
        db.session.delete(lesson)
        db.session.commit()
        if live_delete_snapshot and live_delete_rooms:
            try:
                from app.realtime.events import emit_lesson_event
                emit_lesson_event(
                    'schedule.lesson_deleted',
                    None,
                    actor_id=current_user.id,
                    rooms_override=live_delete_rooms,
                    payload_override=live_delete_snapshot,
                    defer_to_commit=False,
                )
            except Exception:
                pass
        db.session.expire_all()
        _notify_lesson_reminders_changed(lesson_id)
        try:
            audit_logger.log(action='delete_lesson_from_schedule', entity='Lesson', entity_id=lesson_id, status='success', metadata=meta)
        except Exception:
            pass
        return jsonify({'status': 'success', 'success': True, 'lesson_id': lesson_id, 'message': 'Урок успешно удалён'}), 200
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='delete_lesson_from_schedule', entity='Lesson', entity_id=lesson_id, error=str(e))
        return jsonify({'status': 'error', 'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/bulk_delete_lessons', methods=['POST'])
@login_required
def schedule_bulk_delete_lessons():
    """Массовое удаление уроков: по списку ID или полная очистка тестовых занятий."""
    if not _can_manage_schedule():
        return jsonify({'status': 'error', 'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    lesson_ids = data.get('lesson_ids') or []
    delete_all_test = data.get('delete_all_test') in (True, 'true', '1', 1)

    try:
        deleted_ids = []
        if delete_all_test:
            q = Lesson.query.options(db.joinedload(Lesson.student))
            if current_user.is_tutor():
                q = q.filter(Lesson.teacher_id == current_user.id)
            else:
                allowed = _resolve_accessible_student_ids_for_current_user()
                if allowed is not None:
                    q = q.filter(Lesson.student_id.in_(allowed))
            candidates = q.all()
            for l in candidates:
                if _is_lesson_test(l):
                    deleted_ids.append(l.lesson_id)
        elif lesson_ids and isinstance(lesson_ids, list):
            clean_ids = list(dict.fromkeys([int(x) for x in lesson_ids if str(x).strip().isdigit()]))
            if clean_ids:
                q = Lesson.query.options(db.joinedload(Lesson.student)).filter(Lesson.lesson_id.in_(clean_ids))
                lessons_to_del = q.all()
                for l in lessons_to_del:
                    if _require_lesson_in_scope(l, require_write=True):
                        deleted_ids.append(l.lesson_id)

        if deleted_ids:
            from app.telegram.delivery import invalidate_pending_lesson_deliveries
            live_bulk_snapshots = []
            try:
                from app.realtime.events import build_safe_lesson_payload, targets_for_lesson
                for bl in Lesson.query.options(db.joinedload(Lesson.student)).filter(Lesson.lesson_id.in_(deleted_ids)).all():
                    live_bulk_snapshots.append((targets_for_lesson(bl), build_safe_lesson_payload(bl, audience='student')))
            except Exception:
                pass
            for dlid in deleted_ids:
                invalidate_pending_lesson_deliveries(int(dlid), reason='bulk_lesson_deleted')
            _purge_lessons_dependencies(deleted_ids)
            Lesson.query.filter(Lesson.lesson_id.in_(deleted_ids)).delete(synchronize_session=False)
            db.session.commit()
            try:
                from app.realtime.events import emit_lesson_event
                for b_rooms, b_payload in live_bulk_snapshots:
                    emit_lesson_event(
                        'schedule.lesson_deleted',
                        None,
                        actor_id=current_user.id,
                        rooms_override=b_rooms,
                        payload_override=b_payload,
                        defer_to_commit=False,
                    )
            except Exception:
                pass
            db.session.expire_all()
            for dlid in deleted_ids:
                _notify_lesson_reminders_changed(int(dlid))
        else:
            db.session.commit()

        try:
            audit_logger.log(
                action='bulk_delete_lessons',
                entity='Lesson',
                status='success',
                metadata={'deleted_count': len(deleted_ids), 'deleted_ids': deleted_ids, 'delete_all_test': delete_all_test}
            )
        except Exception:
            pass

        return jsonify({
            'status': 'success',
            'success': True,
            'deleted_count': len(deleted_ids),
            'deleted_ids': deleted_ids,
            'message': f'Успешно удалено {len(deleted_ids)} уроков'
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.exception("Failed bulk delete lessons: %s", e)
        return jsonify({'status': 'error', 'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/lesson/<int:lesson_id>/toggle_test', methods=['POST'])
@login_required
def schedule_toggle_test_lesson(lesson_id: int):
    """Быстрое переключение тестового статуса урока."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.edit') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    try:
        lesson = Lesson.query.get_or_404(lesson_id)
        if not _require_lesson_in_scope(lesson):
            return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

        currently_test = _is_lesson_test(lesson)
        if currently_test:
            lesson.lesson_type = 'individual'
            if lesson.notes and '__TEST__' in lesson.notes:
                lesson.notes = lesson.notes.replace('__TEST__', '').strip() or None
            topic = str(getattr(lesson, 'topic', '') or '')
            if re.search(r'(?i)(тест|test|проверк|poyasa)', topic):
                lesson.notes = ((lesson.notes or '') + ' __NOT_TEST__').strip()
            new_is_test = False
        else:
            lesson.lesson_type = 'test'
            if lesson.notes and '__NOT_TEST__' in lesson.notes:
                lesson.notes = lesson.notes.replace('__NOT_TEST__', '').strip() or None
            lesson.notes = ((lesson.notes or '') + ' __TEST__').strip()
            new_is_test = True

        db.session.commit()
        return jsonify({
            'status': 'success',
            'success': True,
            'is_test': new_is_test,
            'lesson_id': lesson_id,
            'lesson_type': lesson.lesson_type,
            'message': 'Урок перемещён в тестовый подслой' if new_is_test else 'Урок сделан обычным'
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.exception("Failed to toggle test lesson %s: %s", lesson_id, e)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/schedule/export.ics')
@schedule_bp.route('/schedule/export_ics')
@schedule_bp.route('/api/schedule/export_ics')
@login_required
def schedule_export_ics():
    """Экспорт видимого расписания в iCalendar (.ics) для синхронизации."""
    if not has_permission(current_user, 'schedule.view') and not has_permission(current_user, 'tools.schedule'):
        flash('У вас недостаточно прав для экспорта расписания.', 'danger')
        return redirect(url_for('schedule.schedule'))

    export_tzid = _schedule_timezone_from_user()
    today = datetime.now(dt_timezone.utc).astimezone(timezone_from_name(export_tzid)).date()

    if current_user.is_authenticated and (current_user.is_admin() or current_user.is_creator()):
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
        raw_scope = request.args.get('teacher_scope')
        if raw_scope:
            from app.schedule.calendar_read_model import _resolve_admin_teacher_scope
            try:
                scope_mode, scope_tid = _resolve_admin_teacher_scope(current_user, raw_scope)
            except ValueError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400
            if scope_mode in ('mine', 'teacher') and scope_tid:
                q = q.filter(Lesson.teacher_id == scope_tid)
    elif current_user.is_tutor():
        q = Lesson.query.filter(Lesson.teacher_id == current_user.id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    elif current_user.is_student():
        student = Student.query.filter_by(user_id=current_user.id).first()
        if not student:
            return Response("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", mimetype="text/calendar; charset=utf-8")
        q = Lesson.query.filter(Lesson.student_id == student.student_id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    else:
        allowed = _resolve_accessible_student_ids_for_current_user()
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
        if allowed is not None:
            if not allowed:
                q = q.filter(False)
            else:
                q = q.filter(Lesson.student_id.in_(allowed))

    lessons = _lessons_in_local_window(q, export_tzid, today - timedelta(days=14), today + timedelta(days=60))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//BlackNeon//Schedule//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-TIMEZONE:{export_tzid}",
    ]
    for l in lessons:
        if not l.student or not l.lesson_date:
            continue
        dt_start_local = _dt_to_ics_local(l.lesson_date, export_tzid)
        dt_end_local = _dt_to_ics_local(l.lesson_date + timedelta(minutes=int(l.duration or 60)), export_tzid)
        summary = f"Урок [{l.subject or 'Информатика'}]: {l.student.name}"
        if l.topic:
            summary = f"{summary} · {l.topic}"
        uid = f"lesson-{l.lesson_id}@black-neon"
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{_dt_to_ics_utc(datetime.now(dt_timezone.utc))}",
            f"DTSTART;TZID={export_tzid}:{dt_start_local}",
            f"DTEND;TZID={export_tzid}:{dt_end_local}",
            f"SUMMARY:{summary}",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    ics = "\r\n".join(lines) + "\r\n"

    from flask import Response
    return Response(
        ics,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=\"schedule.ics\""},
    )


@schedule_bp.route('/schedule/ics/<string:token>')
def schedule_export_ics_by_token(token: str):
    """Приватный экспорт .ics по токену (для внешней синхронизации без логина)."""
    token = (token or '').strip()
    if not token or len(token) < 16:
        from flask import abort
        abort(404)

    user = User.query.filter_by(schedule_ics_token=token).first()
    if not user or not user.is_active:
        from flask import abort
        abort(404)

    export_tzid = timezone_name(effective_timezone_name(user))
    today = datetime.now(dt_timezone.utc).astimezone(timezone_from_name(export_tzid)).date()

    if is_creator_or_admin(user):
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    elif user.is_tutor():
        q = Lesson.query.filter(Lesson.teacher_id == user.id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    elif user.is_student():
        student = Student.query.filter_by(user_id=user.id).first()
        if not student:
            return Response("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", mimetype="text/calendar; charset=utf-8")
        q = Lesson.query.filter(Lesson.student_id == student.student_id).options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
    else:
        allowed = _resolve_accessible_student_ids_for_user(user)
        q = Lesson.query.options(db.joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc())
        if allowed is not None:
            if not allowed:
                q = q.filter(False)
            else:
                q = q.filter(Lesson.student_id.in_(allowed))

    lessons = _lessons_in_local_window(q, export_tzid, today - timedelta(days=14), today + timedelta(days=60))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//BlackNeon//Schedule//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-TIMEZONE:{export_tzid}",
    ]
    for l in lessons:
        if not l.student or not l.lesson_date:
            continue
        dt_start_local = _dt_to_ics_local(l.lesson_date, export_tzid)
        dt_end_local = _dt_to_ics_local(l.lesson_date + timedelta(minutes=int(l.duration or 60)), export_tzid)
        summary = f"Урок [{l.subject or 'Информатика'}]: {l.student.name}"
        if l.topic:
            summary = f"{summary} · {l.topic}"
        uid = f"lesson-{l.lesson_id}@black-neon"
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{_dt_to_ics_utc(datetime.now(dt_timezone.utc))}",
            f"DTSTART;TZID={export_tzid}:{dt_start_local}",
            f"DTEND;TZID={export_tzid}:{dt_end_local}",
            f"SUMMARY:{summary}",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    ics = "\r\n".join(lines) + "\r\n"

    from flask import Response
    return Response(ics, mimetype="text/calendar; charset=utf-8")


@schedule_bp.route('/schedule/ics-token/regenerate', methods=['POST'])
@login_required
def schedule_regenerate_ics_token():
    """Ротация приватного токена календаря."""
    if not has_permission(current_user, 'schedule.view') and not has_permission(current_user, 'tools.schedule'):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    try:
        for _ in range(5):
            token = secrets.token_urlsafe(24)
            exists = User.query.filter(User.schedule_ics_token == token).first()
            if not exists:
                current_user.schedule_ics_token = token
                db.session.commit()
                return jsonify({'success': True, 'token': token}), 200
        return jsonify({'success': False, 'error': 'Не удалось сгенерировать токен'}), 500
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/schedule/templates/api/list')
@login_required
def schedule_templates_list():
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    allowed = _resolve_accessible_student_ids_for_current_user()
    q = RecurringLessonSlot.query.filter(RecurringLessonSlot.is_active.is_(True)).options(db.joinedload(RecurringLessonSlot.student))
    if allowed is not None:
        if not allowed:
            q = q.filter(False)
        else:
            q = q.filter(RecurringLessonSlot.student_id.in_(allowed))
    if not (current_user.is_admin() or current_user.is_creator()):
        q = q.filter((RecurringLessonSlot.owner_user_id == current_user.id) | (RecurringLessonSlot.owner_user_id.is_(None)))

    items = q.order_by(RecurringLessonSlot.student_id.asc(), RecurringLessonSlot.weekday.asc(), RecurringLessonSlot.time_hhmm.asc()).limit(500).all()
    out = []
    for t in items:
        out.append({
            'slot_id': t.slot_id,
            'student_id': t.student_id,
            'student_name': t.student.name if t.student else f"Student #{t.student_id}",
            'weekday': int(t.weekday),
            'time_hhmm': t.time_hhmm,
            'duration': int(t.duration or 60),
            'lesson_type': t.lesson_type,
            'timezone': t.timezone,
        })
    return jsonify({'success': True, 'templates': out})


@schedule_bp.route('/schedule/templates/api/create', methods=['POST'])
@login_required
def schedule_templates_create():
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.create') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get('student_id'))
    except Exception:
        return jsonify({'success': False, 'error': 'student_id обязателен'}), 400

    try:
        weekday = int(data.get('weekday'))
    except Exception:
        return jsonify({'success': False, 'error': 'weekday обязателен'}), 400
    if weekday < 0 or weekday > 6:
        return jsonify({'success': False, 'error': 'weekday 0..6'}), 400

    time_hhmm = (data.get('time_hhmm') or '').strip()
    if not time_hhmm or len(time_hhmm) != 5 or time_hhmm[2] != ':':
        return jsonify({'success': False, 'error': 'time_hhmm формат HH:MM'}), 400

    duration = data.get('duration', 60)
    try:
        duration = int(duration)
    except Exception:
        return jsonify({'success': False, 'error': 'duration должен быть числом'}), 400
    if duration < 30 or duration > 240 or (duration % 30) != 0:
        return jsonify({'success': False, 'error': 'duration: 30..240 с шагом 30'}), 400

    lesson_type = (data.get('lesson_type') or 'regular').strip()
    if lesson_type not in ('regular', 'exam', 'introductory'):
        lesson_type = 'regular'

    timezone = timezone_name(data.get('timezone') or _schedule_timezone_from_user())

    allowed = _resolve_accessible_student_ids_for_current_user()
    if allowed is not None and student_id not in allowed:
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    exists = RecurringLessonSlot.query.filter_by(student_id=student_id, weekday=weekday, time_hhmm=time_hhmm, is_active=True).first()
    if exists:
        return jsonify({'success': True, 'slot_id': exists.slot_id}), 200

    tpl = RecurringLessonSlot(
        owner_user_id=current_user.id,
        student_id=student_id,
        weekday=weekday,
        time_hhmm=time_hhmm,
        duration=duration,
        lesson_type=lesson_type,
        timezone=timezone,
        is_active=True,
    )
    db.session.add(tpl)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
    return jsonify({'success': True, 'slot_id': tpl.slot_id}), 201


@schedule_bp.route('/schedule/templates/api/delete/<int:slot_id>', methods=['POST'])
@login_required
def schedule_templates_delete(slot_id: int):
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    tpl = RecurringLessonSlot.query.get_or_404(slot_id)
    allowed = _resolve_accessible_student_ids_for_current_user()
    if allowed is not None and tpl.student_id not in allowed:
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    if not (current_user.is_admin() or current_user.is_creator()) and tpl.owner_user_id != current_user.id:
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    tpl.is_active = False
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
    return jsonify({'success': True}), 200


@schedule_bp.route('/schedule/templates/api/from-lesson/<int:lesson_id>', methods=['POST'])
@login_required
def schedule_templates_create_from_lesson(lesson_id: int):
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.create') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    timezone = timezone_name(data.get('timezone') or _schedule_timezone_from_user())

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if not _require_lesson_in_scope(lesson):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    dt_local = lesson_storage_to_local(lesson.lesson_date, timezone)

    weekday = int(dt_local.weekday())
    time_hhmm = dt_local.strftime('%H:%M')
    duration = int(lesson.duration or 60)
    lesson_type = lesson.lesson_type or 'regular'
    if lesson_type not in ('regular', 'exam', 'introductory'):
        lesson_type = 'regular'

    exists = RecurringLessonSlot.query.filter_by(student_id=lesson.student_id, weekday=weekday, time_hhmm=time_hhmm, is_active=True).first()
    if exists:
        return jsonify({'success': True, 'slot_id': exists.slot_id}), 200

    tpl = RecurringLessonSlot(
        owner_user_id=current_user.id,
        student_id=lesson.student_id,
        weekday=weekday,
        time_hhmm=time_hhmm,
        duration=duration,
        lesson_type=lesson_type,
        timezone=timezone,
        is_active=True,
    )
    db.session.add(tpl)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
    return jsonify({'success': True, 'slot_id': tpl.slot_id}), 201


@schedule_bp.route('/schedule/templates/api/apply-week', methods=['POST'])
@login_required
def schedule_templates_apply_week():
    """Сгенерировать уроки на текущую неделю по шаблонам."""
    if not _can_manage_schedule() or (not has_permission(current_user, 'lesson.create') and not current_user.is_tutor()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    try:
        week_offset = int(data.get('week_offset', 0))
    except Exception:
        week_offset = 0

    viewer_timezone = _schedule_timezone_from_user()
    today = datetime.now(dt_timezone.utc).astimezone(timezone_from_name(viewer_timezone)).date()
    week_start = today - timedelta(days=today.weekday()) + timedelta(weeks=week_offset)
    week_end = week_start + timedelta(days=6)

    allowed = _resolve_accessible_student_ids_for_current_user()
    q = RecurringLessonSlot.query.filter(RecurringLessonSlot.is_active.is_(True))
    if allowed is not None:
        if not allowed:
            q = q.filter(False)
        else:
            q = q.filter(RecurringLessonSlot.student_id.in_(allowed))
    if not (current_user.is_admin() or current_user.is_creator()):
        q = q.filter(RecurringLessonSlot.owner_user_id == current_user.id)
    templates = q.all()

    created_payload = []
    created_pairs = []
    for t in templates:
        day = week_start + timedelta(days=int(t.weekday))
        dt = _parse_local_datetime(day.strftime('%Y-%m-%d'), t.time_hhmm, t.timezone)

        target_utc = lesson_storage_to_utc(dt)
        exists = next((
            lesson for lesson in Lesson.query.filter_by(student_id=t.student_id).all()
            if lesson_storage_to_utc(lesson.lesson_date)
            and abs((lesson_storage_to_utc(lesson.lesson_date) - target_utc).total_seconds()) <= 60
        ), None)
        if exists:
            continue

        if _student_has_overlap(t.student_id, dt, int(t.duration or 60)):
            continue
        if current_user.is_tutor() and _tutor_has_overlap(current_user.id, dt, int(t.duration or 60)):
            continue

        l = Lesson(
            student_id=t.student_id,
            lesson_date=dt,
            duration=int(t.duration or 60),
            lesson_type=t.lesson_type,
            status='planned'
        )
        db.session.add(l)
        try:
            db.session.flush()
        except Exception:
            db.session.rollback()
            continue

        dt_display = lesson_storage_to_local(l.lesson_date, viewer_timezone)
        st = Student.query.get(t.student_id)
        if not st:
            continue
        created_pairs.append((l, st))
        created_payload.append({
            'lesson_id': l.lesson_id,
            'student': st.name,
            'student_id': st.student_id,
            'status': 'Запланирован',
            'status_code': l.status,
            'lesson_type': l.lesson_type,
            'topic': l.topic,
            'start_time': dt_display.strftime('%H:%M'),
            'start_total': dt_display.hour * 60 + dt_display.minute,
            'duration_minutes': int(l.duration or 60),
            'profile_url': url_for('students.student_profile', student_id=st.student_id),
            'lesson_url': url_for('lessons.lesson_view', lesson_id=l.lesson_id),
            'is_conflict': False,
        })

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    try:
        lessons_by_student = {}
        for lesson, st in created_pairs:
            if lesson.status == 'planned':
                lessons_by_student.setdefault(st, []).append(lesson)
        for st, st_lessons in lessons_by_student.items():
            notify_scheduled_lessons_batch(
                st_lessons,
                st,
                actor_user_id=current_user.id,
                headline='Новый урок запланирован',
            )
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f"Could not commit lesson_scheduled notifications (recurring slots): {e}")
    except Exception as e:
        logger.warning(f"Failed to notify about lesson_scheduled (recurring slots): {e}")

    return jsonify({'success': True, 'created_lessons': created_payload}), 200


# =========================================================================
# SPRINT 2.4: RECURRING LESSONS & TEACHER AVAILABILITY API
# =========================================================================

@schedule_bp.route('/api/schedule/recurring/preview', methods=['POST'])
@login_required
def api_schedule_recurring_preview():
    """Preview simulation of upcoming recurring occurrences and conflict detection."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get('student_id'))
        weekday = int(data.get('weekday'))
        time_hhmm = str(data.get('time_hhmm') or '').strip()
        duration = int(data.get('duration') or 60)
        timezone_str = (data.get('timezone') or _schedule_timezone_from_user()).strip()
        start_date_str = (data.get('start_date') or '').strip()
        end_date_str = (data.get('end_date') or '').strip()
        subject = (data.get('subject') or 'Информатика').strip()
        ignore_avail = bool(data.get('ignore_availability'))
        fold_policy = str(data.get('fold_policy') or 'earlier')
    except Exception as e:
        return jsonify({'success': False, 'error': f'Некорректные параметры: {e}'}), 400

    start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date() if start_date_str else today_in_timezone(timezone_str)
    end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date() if end_date_str else None

    from app.schedule.recurrence_service import preview_recurring_slot
    preview = preview_recurring_slot(
        teacher_id=current_user.id,
        student_id=student_id,
        weekday=weekday,
        time_hhmm=time_hhmm,
        duration=duration,
        tz_name=timezone_str,
        start_date=start_date,
        end_date=end_date,
        subject=subject,
        ignore_availability=ignore_avail,
        fold_policy=fold_policy,
    )
    return jsonify({'success': True, 'preview': preview}), 200


@schedule_bp.route('/api/schedule/recurring/create', methods=['POST'])
@login_required
def api_schedule_recurring_create():
    """Create a recurring series and generate occurrences within horizon."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get('student_id'))
        weekday = int(data.get('weekday'))
        time_hhmm = str(data.get('time_hhmm') or '').strip()
        duration = int(data.get('duration') or 60)
        timezone_str = (data.get('timezone') or _schedule_timezone_from_user()).strip()
        start_date_str = (data.get('start_date') or '').strip()
        end_date_str = (data.get('end_date') or '').strip()
        subject = (data.get('subject') or '').strip()
        exam_course_id = data.get('exam_course_id')
        course_key = (data.get('course_key') or '').strip() or None
        topic = (data.get('topic') or '').strip()
        skip_conflicts = bool(data.get('skip_conflicts', True))
        fold_policy = str(data.get('fold_policy') or 'earlier')
    except Exception as e:
        return jsonify({'success': False, 'error': f'Некорректные параметры: {e}'}), 400

    start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date() if start_date_str else today_in_timezone(timezone_str)
    end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date() if end_date_str else None

    from app.schedule.recurrence_service import create_recurring_series, RecurrenceConflictError, TeacherAvailabilityError
    from app.schedule.ownership_service import OwnershipValidationError, OwnershipSecurityError
    try:
        slot, gen_res = create_recurring_series(
            actor_user=current_user,
            student_id=student_id,
            weekday=weekday,
            time_hhmm=time_hhmm,
            duration=duration,
            subject=subject,
            timezone_str=timezone_str,
            start_date=start_date,
            end_date=end_date,
            topic=topic,
            skip_conflicts=skip_conflicts,
            fold_policy=fold_policy,
            exam_course_id=exam_course_id,
            course_key=course_key,
        )
        return jsonify({
            'success': True,
            'slot_id': slot.slot_id,
            'created_count': gen_res.get('created_count', 0),
            'created': gen_res.get('created', []),
            'skipped_conflicts': gen_res.get('skipped_conflicts', []),
            'skipped_exceptions': gen_res.get('skipped_exceptions', []),
        }), 201
    except (RecurrenceConflictError, TeacherAvailabilityError) as err:
        return jsonify({'success': False, 'error': str(err)}), 409
    except OwnershipSecurityError as own_sec:
        return jsonify({'success': False, 'error': str(own_sec)}), 403
    except (OwnershipValidationError, ValueError) as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as e:
        logger.error(f"Error creating recurring series: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/list', methods=['GET'])
@login_required
def api_schedule_recurring_list():
    """List all recurring series belonging to current user."""
    if not _can_manage_schedule():
        if getattr(current_user, 'is_parent', lambda: False)() or getattr(current_user, 'is_student', lambda: False)():
            return jsonify({'success': True, 'series': []}), 200
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    q = RecurringLessonSlot.query.options(db.joinedload(RecurringLessonSlot.student))
    if current_user.is_creator() or current_user.is_admin():
        raw_scope = (request.args.get('teacher_scope') or 'mine').strip()
        from app.schedule.calendar_read_model import _resolve_admin_teacher_scope
        try:
            scope_mode, scope_tid = _resolve_admin_teacher_scope(current_user, raw_scope)
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        if scope_mode in ('mine', 'teacher') and scope_tid:
            q = q.filter(RecurringLessonSlot.owner_user_id == scope_tid)
    elif current_user.is_tutor():
        q = q.filter(RecurringLessonSlot.owner_user_id == current_user.id)

    slots = q.order_by(RecurringLessonSlot.weekday.asc(), RecurringLessonSlot.time_hhmm.asc()).all()
    slot_ids = [s.slot_id for s in slots]
    ex_by_slot = {}
    future_count_by_slot = {}
    if slot_ids:
        ex_rows = (
            RecurringSlotException.query.filter(RecurringSlotException.slot_id.in_(slot_ids))
            .order_by(RecurringSlotException.exception_date.asc())
            .all()
        )
        for ex in ex_rows:
            ex_by_slot.setdefault(ex.slot_id, []).append({
                'exception_id': ex.id,
                'date': ex.exception_date.isoformat() if ex.exception_date else None,
                'action': ex.action,
                'reason': ex.reason,
            })
        now_utc = datetime.now(dt_timezone.utc).replace(tzinfo=None)
        future_lessons = Lesson.query.filter(
            Lesson.recurring_slot_id.in_(slot_ids),
            Lesson.status == 'planned',
            Lesson.lesson_date >= now_utc,
        ).with_entities(Lesson.recurring_slot_id).all()
        for (sid,) in future_lessons:
            future_count_by_slot[sid] = future_count_by_slot.get(sid, 0) + 1

    out = []
    for s in slots:
        out.append({
            'slot_id': s.slot_id,
            'teacher_id': s.owner_user_id,
            'student_id': s.student_id,
            'student_name': s.student.name if s.student else f"Ученик #{s.student_id}",
            'subject': s.subject or 'Информатика',
            'weekday': s.weekday,
            'time_hhmm': s.time_hhmm,
            'duration': s.duration,
            'timezone': s.timezone,
            'start_date': s.start_date.isoformat() if s.start_date else None,
            'end_date': s.end_date.isoformat() if s.end_date else None,
            'is_active': s.is_active,
            'topic': s.topic,
            'future_planned_count': future_count_by_slot.get(s.slot_id, 0),
            'exceptions': ex_by_slot.get(s.slot_id, []),
        })
    return jsonify({'success': True, 'series': out}), 200


@schedule_bp.route('/api/schedule/recurring/reschedule-instance', methods=['POST'])
@login_required
def api_schedule_recurring_reschedule_instance():
    """Scenario A: Reschedule a single instance of a recurring series."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    lesson_id = data.get('lesson_id')
    new_date_str = data.get('new_date')
    new_time_hhmm = data.get('new_time')
    new_duration = data.get('duration')
    reason = (data.get('reason') or '').strip()[:255] or None

    if not lesson_id or not new_date_str or not new_time_hhmm:
        return jsonify({'success': False, 'error': 'lesson_id, new_date, new_time обязательны'}), 400

    try:
        new_date = datetime.strptime(new_date_str, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'success': False, 'error': 'Некорректная дата'}), 400

    from app.schedule.recurrence_service import reschedule_recurring_instance, RecurrenceConflictError
    try:
        lesson = reschedule_recurring_instance(
            lesson_id=int(lesson_id),
            new_date=new_date,
            new_time_hhmm=new_time_hhmm,
            fold=data.get('fold'),
            new_duration=int(new_duration) if new_duration else None,
            actor_user=current_user,
            reason=reason,
        )
        try:
            audit_logger.log(
                action='reschedule_recurring_instance',
                entity='Lesson',
                entity_id=lesson.lesson_id,
                status='success',
                metadata={'new_date': new_date_str, 'new_time': new_time_hhmm, **({'reason': reason} if reason else {})},
            )
        except Exception:
            pass
        return jsonify({'success': True, 'lesson_id': lesson.lesson_id, 'new_date': new_date_str, 'new_time': new_time_hhmm, 'reason': reason}), 200
    except RecurrenceConflictError as ce:
        return jsonify({'success': False, 'error': str(ce)}), 409
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/cancel-instance', methods=['POST'])
@login_required
def api_schedule_recurring_cancel_instance():
    """Scenario D: Cancel a single instance of a recurring series."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    lesson_id = data.get('lesson_id')
    reason = (data.get('reason') or '').strip()[:255] or None
    if not lesson_id:
        return jsonify({'success': False, 'error': 'lesson_id обязателен'}), 400

    from app.schedule.recurrence_service import cancel_recurring_instance
    try:
        lesson = cancel_recurring_instance(lesson_id=int(lesson_id), reason=reason, actor_user=current_user)
        try:
            if lesson.student:
                _notify_lesson_cancelled(lesson, lesson.student, reason=reason or 'Урок серии отменён в расписании', actor_user_id=current_user.id)
                db.session.commit()
        except Exception:
            db.session.rollback()
        try:
            audit_logger.log(
                action='cancel_recurring_instance',
                entity='Lesson',
                entity_id=lesson.lesson_id,
                status='success',
                metadata={'slot_id': lesson.recurring_slot_id, **({'reason': reason} if reason else {})},
            )
        except Exception:
            pass
        return jsonify({'success': True, 'lesson_id': lesson.lesson_id, 'status': lesson.status, 'reason': reason}), 200
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/update-future', methods=['POST'])
@login_required
def api_schedule_recurring_update_future():
    """Scenario B: Modify this and all future lessons of a recurring series."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    slot_id = data.get('slot_id')
    from_date_str = data.get('from_date')
    new_weekday = data.get('new_weekday')
    new_time_hhmm = data.get('new_time')
    new_duration = data.get('duration') or 60
    new_subject = data.get('new_subject') if 'new_subject' in data else data.get('subject')
    new_exam_course_id = data.get('exam_course_id')
    new_course_key = data.get('course_key')
    new_topic = data.get('new_topic') if 'new_topic' in data else data.get('topic')
    end_date_str = data.get('end_date')
    clear_end_date = bool(data.get('clear_end_date'))

    if not slot_id or not from_date_str or new_weekday is None or not new_time_hhmm:
        return jsonify({'success': False, 'error': 'Все поля обязательны'}), 400

    try:
        from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'success': False, 'error': 'Некорректная дата'}), 400

    end_date_val = None
    if end_date_str:
        try:
            end_date_val = datetime.strptime(str(end_date_str).strip(), '%Y-%m-%d').date()
        except Exception:
            return jsonify({'success': False, 'error': 'Некорректная дата окончания серии'}), 400

    from app.schedule.recurrence_service import update_series_from_date
    try:
        old_s, new_s = update_series_from_date(
            slot_id=int(slot_id),
            from_date=from_date,
            new_weekday=int(new_weekday),
            new_time_hhmm=str(new_time_hhmm).strip(),
            new_duration=int(new_duration),
            actor_user=current_user,
            new_topic=new_topic if new_topic is not None else None,
            new_subject=new_subject if new_subject is not None else None,
            end_date=end_date_val,
            clear_end_date=clear_end_date,
            new_exam_course_id=new_exam_course_id,
            new_course_key=new_course_key,
        )
        return jsonify({'success': True, 'old_slot_id': old_s.slot_id, 'new_slot_id': new_s.slot_id}), 200
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/update-series', methods=['POST'])
@login_required
def api_schedule_recurring_update_series():
    """Scenario C: Modify whole series parameters for future uncompleted lessons."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    slot_id = data.get('slot_id')
    new_time_hhmm = data.get('new_time')
    new_duration = data.get('duration') or 60
    new_subject = data.get('subject')
    new_exam_course_id = data.get('exam_course_id')
    new_course_key = data.get('course_key')
    topic = data.get('topic')
    new_weekday = data.get('new_weekday')
    end_date_str = data.get('end_date')
    clear_end_date = bool(data.get('clear_end_date'))

    if not slot_id or not new_time_hhmm:
        return jsonify({'success': False, 'error': 'slot_id и new_time обязательны'}), 400

    end_date_val = None
    if end_date_str:
        try:
            end_date_val = datetime.strptime(str(end_date_str).strip(), '%Y-%m-%d').date()
        except Exception:
            return jsonify({'success': False, 'error': 'Некорректная дата окончания серии'}), 400

    from app.schedule.recurrence_service import update_whole_series, RecurrenceConflictError
    try:
        slot = update_whole_series(
            slot_id=int(slot_id),
            new_time_hhmm=str(new_time_hhmm).strip(),
            new_duration=int(new_duration),
            new_subject=str(new_subject).strip() if new_subject else None,
            topic=str(topic).strip() if topic is not None else None,
            actor_user=current_user,
            new_weekday=int(new_weekday) if new_weekday is not None else None,
            end_date=end_date_val,
            clear_end_date=clear_end_date,
            new_exam_course_id=new_exam_course_id,
            new_course_key=new_course_key,
        )
        return jsonify({'success': True, 'slot_id': slot.slot_id}), 200
    except RecurrenceConflictError as rce:
        return jsonify({
            'success': False,
            'error': str(rce),
            'conflict': True,
            'conflict_details': getattr(rce, 'conflict_details', []),
        }), 409
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/pause', methods=['POST'])
@login_required
def api_schedule_recurring_pause():
    """Scenario E: Pause a recurring series."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    slot_id = data.get('slot_id')
    mode = data.get('mode', 'stop_generation_only')
    reason = data.get('reason')
    if not slot_id:
        return jsonify({'success': False, 'error': 'slot_id обязателен'}), 400

    from app.schedule.recurrence_service import pause_recurring_series
    try:
        slot = pause_recurring_series(
            slot_id=int(slot_id),
            actor_user=current_user,
            mode=mode,
            reason=reason,
        )
        return jsonify({'success': True, 'slot_id': slot.slot_id, 'is_active': slot.is_active, 'mode': mode}), 200
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/schedule/recurring/resume', methods=['POST'])
@login_required
def api_schedule_recurring_resume():
    """Scenario E: Resume a recurring series."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json(silent=True) or {}
    slot_id = data.get('slot_id')
    if not slot_id:
        return jsonify({'success': False, 'error': 'slot_id обязателен'}), 400

    from app.schedule.recurrence_service import resume_recurring_series, generate_lessons_for_slot
    try:
        slot = resume_recurring_series(slot_id=int(slot_id), actor_user=current_user)
        gen_res = generate_lessons_for_slot(slot=slot, horizon_days=28, actor_user=current_user)
        return jsonify({'success': True, 'slot_id': slot.slot_id, 'is_active': slot.is_active, 'created_count': gen_res.get('created_count', 0)}), 200
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@schedule_bp.route('/api/student/schedule', methods=['GET'])
@login_required
def api_student_schedule_concept_d():
    """Returns JSON schedule for current student user (Concept D)."""
    student = None
    if current_user.is_student():
        student = Student.query.filter_by(user_id=current_user.id).first()
    elif current_user.is_parent():
        from app.parents.routes import build_parent_children_context
        req_sid = request.args.get('student_id', type=int)
        p_ctx = build_parent_children_context(current_user, req_sid)
        sel = p_ctx['selected']
        if sel and sel['can_schedule'] and sel['student']:
            student = sel['student']
    elif current_user.is_creator() or current_user.is_admin():
        st_id = request.args.get('student_id')
        if st_id:
            student = db.session.get(Student, int(st_id))
    if not student and not current_user.is_parent():
        student = Student.query.filter_by(user_id=current_user.id).first()

    if not student:
        return jsonify({'status': 'success', 'lessons': []}), 200

    lessons = Lesson.query.filter_by(student_id=student.student_id).order_by(Lesson.lesson_date.asc()).all()
    res = []
    for l in lessons:
        res.append({
            'lesson_id': l.lesson_id,
            'subject': l.subject,
            'topic': l.topic,
            'status': l.status,
            'start_time': l.start_time.isoformat() if l.start_time else None,
            'duration': l.duration,
            'is_recurring': bool(l.recurring_slot_id),
            'recurring_slot_id': l.recurring_slot_id,
            'is_rescheduled': bool(l.is_rescheduled),
            'slot_origin_date': l.slot_origin_date.isoformat() if l.slot_origin_date else None,
        })
    return jsonify({'status': 'success', 'lessons': res}), 200


# =========================================================================
# AVAILABILITY ENDPOINTS
# =========================================================================

@schedule_bp.route('/api/schedule/availability/weekly', methods=['GET', 'POST'])
@login_required
def api_schedule_availability_weekly():
    """Manage weekly working hours intervals for teacher."""
    if not _can_manage_schedule() or not current_user.is_tutor():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    from app.schedule.recurrence_service import get_teacher_weekly_availability, set_teacher_weekly_availability
    if request.method == 'GET':
        target_teacher_id = current_user.id
        if current_user.is_creator() or current_user.is_admin():
            req_tid = request.args.get('teacher_id', type=int)
            if req_tid:
                target_teacher_id = req_tid
        intervals = get_teacher_weekly_availability(target_teacher_id)
        return jsonify({'success': True, 'intervals': intervals, 'teacher_id': target_teacher_id}), 200

    data = request.get_json(silent=True) or {}
    intervals_in = data.get('intervals', [])
    try:
        saved = set_teacher_weekly_availability(current_user.id, intervals_in)
        return jsonify({'success': True, 'intervals': saved}), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


@schedule_bp.route('/api/schedule/availability/exceptions', methods=['GET'])
@login_required
def api_schedule_availability_exceptions_list():
    """List date exceptions for teacher."""
    if not _can_manage_schedule() or not current_user.is_tutor():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    from app.models import TeacherScheduleException
    target_teacher_id = current_user.id
    if current_user.is_creator() or current_user.is_admin():
        req_tid = request.args.get('teacher_id', type=int)
        if req_tid:
            target_teacher_id = req_tid
    excs = TeacherScheduleException.query.filter_by(teacher_id=target_teacher_id).order_by(TeacherScheduleException.exception_date.asc()).all()
    out = [
        {
            'id': e.id,
            'exception_date': e.exception_date.isoformat(),
            'exception_type': e.exception_type,
            'start_time': e.start_time,
            'end_time': e.end_time,
            'reason': e.reason,
        }
        for e in excs
    ]
    return jsonify({'success': True, 'exceptions': out}), 200


@schedule_bp.route('/api/schedule/availability/exceptions/add', methods=['POST'])
@login_required
def api_schedule_availability_exceptions_add():
    """Add or update date exception for teacher."""
    if not _can_manage_schedule() or not current_user.is_tutor():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    data = request.get_json(silent=True) or {}
    exc_date_str = data.get('exception_date') or data.get('date')
    exc_type = data.get('exception_type') or 'unavailable'
    start_time = data.get('start_time')
    end_time = data.get('end_time')
    reason = data.get('reason')
    resolution_action = data.get('resolution_action')

    if not exc_date_str:
        return jsonify({'success': False, 'error': 'exception_date обязательна'}), 400

    try:
        exc_date = datetime.strptime(str(exc_date_str).strip(), '%Y-%m-%d').date()
    except Exception:
        return jsonify({'success': False, 'error': 'Некорректная дата'}), 400

    from app.schedule.recurrence_service import add_teacher_schedule_exception, TeacherExceptionConflictError
    try:
        exc = add_teacher_schedule_exception(
            teacher_id=current_user.id,
            exception_date=exc_date,
            exception_type=exc_type,
            start_time=start_time,
            end_time=end_time,
            reason=reason,
            resolution_action=resolution_action,
            tz_name=_schedule_timezone_from_user(),
            actor_user=current_user,
        )
        return jsonify({'success': True, 'exception_id': exc.id}), 201
    except TeacherExceptionConflictError as tece:
        return jsonify({
            'success': False,
            'error': str(tece),
            'conflict': True,
            'affected_lessons': tece.affected_lessons,
        }), 409
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


@schedule_bp.route('/api/schedule/availability/exceptions/delete/<int:exception_id>', methods=['POST'])
@login_required
def api_schedule_availability_exceptions_delete(exception_id: int):
    """Delete date exception."""
    if not _can_manage_schedule() or not current_user.is_tutor():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    from app.schedule.recurrence_service import delete_teacher_schedule_exception
    success = delete_teacher_schedule_exception(exception_id, current_user.id)
    return jsonify({'success': success}), 200 if success else 404


@schedule_bp.route('/api/schedule/find-free-slots', methods=['GET', 'POST'])
@login_required
def api_schedule_find_free_slots():
    """Smart time finder: recommend non-conflicting slots within teacher working hours."""
    if not _can_manage_schedule():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    from app.schedule.recurrence_service import get_teacher_weekly_availability
    from app.models import TeacherScheduleException, Lesson
    from app.utils.timezone import parse_local_to_utc

    req_data = request.get_json(silent=True) or request.args
    try:
        duration = int(req_data.get('duration') or 60)
        days_ahead = int(req_data.get('days_ahead') or 7)
        step_minutes = int(req_data.get('step_minutes') or 30)
        limit_slots = int(req_data.get('limit') or 50)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректная длительность или период поиска'}), 400
    if duration < 15 or duration > 360:
        return jsonify({'success': False, 'error': 'duration должен быть от 15 до 360 минут'}), 400
    if days_ahead < 1 or days_ahead > 62:
        return jsonify({'success': False, 'error': 'days_ahead должен быть от 1 до 62'}), 400
    if step_minutes not in (15, 30, 60):
        step_minutes = 30
    limit_slots = max(1, min(limit_slots, 120))

    raw_student_id = req_data.get('student_id') if hasattr(req_data, 'get') else None
    try:
        student_id = int(raw_student_id) if raw_student_id not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректный student_id'}), 400

    teacher_id = current_user.id
    if current_user.is_creator() or current_user.is_admin():
        raw_teacher_id = req_data.get('teacher_id') if hasattr(req_data, 'get') else None
        if raw_teacher_id not in (None, ''):
            try:
                parsed_tid = int(raw_teacher_id)
                if parsed_tid > 0:
                    teacher_id = parsed_tid
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Некорректный teacher_id'}), 400
    tz_str = _schedule_timezone_from_user()
    tz = timezone_from_name(tz_str)
    today = datetime.now(dt_timezone.utc).astimezone(tz).date()

    raw_start_date = (req_data.get('start_date') or '').strip() if hasattr(req_data, 'get') else ''
    raw_end_date = (req_data.get('end_date') or '').strip() if hasattr(req_data, 'get') else ''
    try:
        search_start = datetime.strptime(raw_start_date, '%Y-%m-%d').date() if raw_start_date else today
        if raw_end_date:
            search_end = datetime.strptime(raw_end_date, '%Y-%m-%d').date()
        else:
            search_end = search_start + timedelta(days=days_ahead - 1)
    except ValueError:
        return jsonify({'success': False, 'error': 'Некорректный формат start_date/end_date (YYYY-MM-DD)'}), 400
    if search_end < search_start:
        search_end = search_start
    if (search_end - search_start).days > 61:
        search_end = search_start + timedelta(days=61)
    span_days = (search_end - search_start).days + 1

    raw_weekdays = req_data.get('weekdays') if isinstance(req_data, dict) else None
    allowed_weekdays = None
    if isinstance(raw_weekdays, list) and len(raw_weekdays) > 0:
        try:
            allowed_weekdays = {int(x) for x in raw_weekdays if 0 <= int(x) <= 6}
        except (TypeError, ValueError):
            allowed_weekdays = None

    def _parse_hm_filter(val, default_val):
        if not val or ':' not in str(val):
            return default_val
        try:
            h, m = map(int, str(val).strip().split(':')[:2])
            return max(0, min(24 * 60, h * 60 + m))
        except Exception:
            return default_val

    pref_start_min = _parse_hm_filter(req_data.get('time_from') if hasattr(req_data, 'get') else None, 0)
    pref_end_min = _parse_hm_filter(req_data.get('time_to') if hasattr(req_data, 'get') else None, 24 * 60)

    # 1. Weekly availability map
    weekly = get_teacher_weekly_availability(teacher_id)
    avail_map = {}
    for item in weekly:
        avail_map.setdefault(int(item['weekday']), []).append(item)

    # 2. Exceptions
    exceptions = TeacherScheduleException.query.filter_by(teacher_id=teacher_id).filter(
        TeacherScheduleException.exception_date >= search_start,
        TeacherScheduleException.exception_date <= search_end
    ).all()
    exc_map = {e.exception_date.isoformat(): e for e in exceptions}

    student_tz_str = None
    if student_id:
        if not (current_user.is_creator() or current_user.is_admin()):
            from app.schedule.ownership_service import get_accessible_students_for_teacher
            accessible_ids = {
                int(row['student_id'])
                for row in get_accessible_students_for_teacher(current_user)
                if row.get('student_id')
            }
            if student_id not in accessible_ids:
                return jsonify({'success': False, 'error': 'Доступ к расписанию ученика запрещён'}), 403
        st_obj = Student.query.options(db.joinedload(Student.user)).get(student_id)
        if st_obj and st_obj.user:
            student_tz_str = effective_timezone_name(st_obj.user)

    # 3. Existing lessons
    window_start = datetime.combine(search_start, datetime.min.time(), tzinfo=tz).astimezone(dt_timezone.utc)
    window_end = datetime.combine(search_end, datetime.max.time(), tzinfo=tz).astimezone(dt_timezone.utc)

    teacher_lessons = Lesson.query.filter(
        Lesson.teacher_id == teacher_id,
        Lesson.status.in_(['planned', 'in_progress']),
        Lesson.lesson_date >= window_start.replace(tzinfo=None),
        Lesson.lesson_date <= window_end.replace(tzinfo=None)
    ).all()

    student_lessons = []
    if student_id:
        student_lessons = Lesson.query.filter(
            Lesson.student_id == student_id,
            Lesson.status.in_(['planned', 'in_progress']),
            Lesson.lesson_date >= window_start.replace(tzinfo=None),
            Lesson.lesson_date <= window_end.replace(tzinfo=None)
        ).all()

    busy_intervals_utc = []
    for l in teacher_lessons + student_lessons:
        if not l.lesson_date:
            continue
        l_utc = lesson_storage_to_utc(l.lesson_date)
        if not l_utc:
            continue
        dur = max(1, int(l.duration or 60))
        busy_intervals_utc.append((l_utc, l_utc + timedelta(minutes=dur)))

    recommended_slots = []
    seen_slots = set()
    truncated_slots = False
    RU_WD_NAMES = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
    st_tz_obj = timezone_from_name(student_tz_str) if student_tz_str else None

    for day_idx in range(span_days):
        cur_date = search_start + timedelta(days=day_idx)
        wd = cur_date.weekday()
        if allowed_weekdays is not None and wd not in allowed_weekdays:
            continue
        iso_date = cur_date.isoformat()

        day_intervals = [
            (item.get('start_time'), item.get('end_time'))
            for item in avail_map.get(wd, [])
            if item.get('is_active', True)
        ]

        exc = exc_map.get(iso_date)
        if exc:
            if exc.exception_type == 'unavailable':
                continue
            if exc.exception_type in ('custom_hours', 'extra_available'):
                if not exc.start_time or not exc.end_time:
                    continue
                day_intervals = [(exc.start_time, exc.end_time)]

        now_utc = datetime.now(dt_timezone.utc)
        for start_str, end_str in day_intervals:
            try:
                sh, sm = map(int, start_str.split(':'))
                eh, em = map(int, end_str.split(':'))
            except (AttributeError, TypeError, ValueError):
                logger.warning('Ignoring malformed availability interval for teacher %s on weekday %s', teacher_id, wd)
                continue

            start_minute = max(sh * 60 + sm, pref_start_min)
            end_minute = min(eh * 60 + em, pref_end_min)
            if start_minute < 0 or end_minute > 24 * 60 or start_minute >= end_minute:
                continue

            candidate_minute = start_minute
            while candidate_minute + duration <= end_minute:
                candidate_time = f'{candidate_minute // 60:02d}:{candidate_minute % 60:02d}'
                try:
                    candidate_start_utc = parse_local_to_utc(iso_date, candidate_time, tz_str)
                except (TypeError, ValueError):
                    candidate_minute += step_minutes
                    continue
                candidate_end_utc = candidate_start_utc + timedelta(minutes=duration)
                candidate_end_local = candidate_end_utc.astimezone(tz)

                if candidate_start_utc > now_utc:
                    has_collision = any(
                        max(candidate_start_utc, busy_start) < min(candidate_end_utc, busy_end)
                        for busy_start, busy_end in busy_intervals_utc
                    )
                    key = candidate_start_utc.isoformat()
                    if not has_collision and key not in seen_slots:
                        if len(recommended_slots) >= limit_slots:
                            truncated_slots = True
                            break
                        seen_slots.add(key)
                        slot_row = {
                            'date': iso_date,
                            'weekday': wd,
                            'weekday_name': RU_WD_NAMES[wd],
                            'date_label': f"{RU_WD_NAMES[wd]}, {cur_date.day} {RU_MONTHS_GEN[cur_date.month - 1]}",
                            'start_time': candidate_time,
                            'end_time': candidate_end_local.strftime('%H:%M'),
                            'start_iso': format_utc_iso_z(candidate_start_utc),
                            'end_iso': format_utc_iso_z(candidate_end_utc),
                            'duration': duration,
                            'is_today': cur_date == today,
                        }
                        if st_tz_obj:
                            st_start_loc = candidate_start_utc.astimezone(st_tz_obj)
                            st_end_loc = candidate_end_utc.astimezone(st_tz_obj)
                            slot_row['student_timezone'] = student_tz_str
                            slot_row['student_date'] = st_start_loc.date().isoformat()
                            slot_row['student_start_time'] = st_start_loc.strftime('%H:%M')
                            slot_row['student_end_time'] = st_end_loc.strftime('%H:%M')
                        recommended_slots.append(slot_row)
                candidate_minute += step_minutes
            if truncated_slots:
                break
        if truncated_slots:
            break

    return jsonify({
        'success': True,
        'availability_configured': bool(weekly),
        'has_date_overrides': bool(exc_map),
        'search_range': {'start_date': search_start.isoformat(), 'end_date': search_end.isoformat()},
        'student_busy_known_scope': 'official_lessons_only' if student_id else None,
        'total_found': len(recommended_slots),
        'truncated': truncated_slots,
        'slots': recommended_slots,
    }), 200


@schedule_bp.route('/api/schedule/calendar-items', methods=['GET'])
@login_required
def api_schedule_calendar_items():
    """Read-only, bounded calendar projection of existing authorized sources."""
    from app.schedule.calendar_read_model import (
        CalendarReadModelForbidden,
        build_calendar_read_model,
    )

    try:
        raw_limit = request.args.get('limit', '200')
        limit = int(raw_limit)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'limit must be an integer'}), 400
    try:
        offset = int(request.args.get('offset', '0'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'offset must be an integer'}), 400

    try:
        result = build_calendar_read_model(
            current_user,
            start=request.args.get('start'),
            end=request.args.get('end'),
            timezone_name=request.args.get('timezone'),
            limit=limit,
            offset=offset,
            teacher_scope=request.args.get('teacher_scope'),
        )
    except CalendarReadModelForbidden as exc:
        return jsonify({'success': False, 'error': str(exc)}), 403
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception:
        logger.exception('Calendar read model projection failed for user %s', current_user.id)
        return jsonify({'success': False, 'error': 'Не удалось загрузить календарные данные.'}), 500

    return jsonify({'success': True, **result}), 200


@schedule_bp.route('/api/schedule/lesson/<int:lesson_id>/previous-summary', methods=['GET'])
@login_required
def api_lesson_previous_summary(lesson_id: int):
    """Read-only previous lesson summary strictly scoped to the same student and subject."""
    if not (current_user.is_tutor() or current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403
    lesson = db.session.get(Lesson, lesson_id)
    if not lesson:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    if not (current_user.is_admin() or current_user.is_creator()) and lesson.teacher_id and int(lesson.teacher_id) != int(current_user.id):
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403
    from app.schedule.previous_lesson_summary import get_previous_lesson_summary
    from app.utils.datetime_utc import effective_timezone_name
    tz_name = effective_timezone_name(current_user)
    summary = get_previous_lesson_summary(lesson, tz_name=tz_name)
    return jsonify({'ok': True, 'summary': summary})


