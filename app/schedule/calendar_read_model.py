"""Read-only, role-scoped calendar projections for existing domain sources."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from flask import session, url_for
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import joinedload, selectinload

from app.models import (
    Assignment,
    Lesson,
    PersonalCalendar,
    PersonalEvent,
    PersonalEventException,
    PersonalEventSeries,
    PersonalTask,
    PlannedTaskBlock,
    ReminderSchedule,
    Student,
    StudySession,
    Submission,
    TeacherScheduleException,
    TeacherWeeklyAvailability,
    User,
    db,
)
from app.schedule.ownership_service import can_user_view_lesson, get_accessible_students_for_teacher
from app.schedule.subject_service import format_direction_label, normalize_direction_tokens
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import (
    UTC,
    canonical_timezone_name,
    format_utc_iso_z,
    get_timezone,
    is_valid_timezone,
    to_utc_instant,
)

CONTRACT_VERSION = "boostudy.calendar-items.v1"
MAX_RANGE_DAYS = 62
MAX_ITEMS = 500
MAX_OFFSET = 5000


class CalendarReadModelForbidden(Exception):
    """Raised when the actor has no supported schedule read scope."""


def _parse_date(value: str | None, field_name: str) -> date:
    try:
        if not value:
            raise ValueError
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an ISO date (YYYY-MM-DD)") from exc


def _resolve_admin_teacher_scope(actor: User, raw_scope: str | None) -> tuple[str, int | None]:
    """Resolve optional admin/creator teacher_scope ('mine' | 'all' | 'teacher:<id>')."""
    if not (actor.is_creator() or actor.is_admin()):
        return ("role_default", None)
    val = (raw_scope or "").strip().lower()
    if val == "mine":
        return ("mine", int(actor.id))
    if val.startswith("teacher:"):
        raw_id = val.split(":", 1)[1].strip()
        try:
            target_id = int(raw_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("teacher_scope must contain a numeric teacher id") from exc
        if target_id <= 0:
            raise ValueError("teacher_scope teacher id must be positive")
        return ("teacher", target_id)
    if val in ("", "all"):
        return ("all", None)
    raise ValueError("teacher_scope must be 'mine', 'all', or 'teacher:<id>'")


def _student_ids_for_actor(
    actor: User,
    scope_mode: str = "all",
    scope_teacher_id: int | None = None,
) -> set[int] | None:
    """Resolve only student records already related to the actor by supported policy."""
    if actor.is_creator() or actor.is_admin():
        if scope_mode == "mine":
            visible = get_accessible_students_for_teacher(actor, include_all_for_admin=False)
            return {int(row["student_id"]) for row in visible if row.get("student_id")}
        if scope_mode == "teacher" and scope_teacher_id:
            target_user = db.session.get(User, int(scope_teacher_id))
            if not target_user:
                return set()
            visible = get_accessible_students_for_teacher(target_user, include_all_for_admin=False)
            return {int(row["student_id"]) for row in visible if row.get("student_id")}
        return None

    if actor.is_student():
        student = Student.query.filter_by(user_id=actor.id).first()
        if student:
            return {int(student.student_id)}
        return set()

    if actor.is_tutor():
        visible = get_accessible_students_for_teacher(actor)
        return {int(row["student_id"]) for row in visible if row.get("student_id")}

    if actor.is_parent():
        from app.utils.relationship_scope import get_confirmed_student_user_ids_for_parent

        child_user_ids = get_confirmed_student_user_ids_for_parent(actor.id) or []
        if not child_user_ids:
            return set()
        students = Student.query.filter(Student.user_id.in_(child_user_ids)).all()
        return {int(student.student_id) for student in students}

    raise CalendarReadModelForbidden("No supported calendar read scope for this role")


def _lesson_query(
    actor: User,
    visible_student_ids: set[int] | None,
    scope_mode: str = "all",
    scope_teacher_id: int | None = None,
):
    from app.utils.qa_visibility import apply_lesson_qa_filter
    query = apply_lesson_qa_filter(Lesson.query, actor=actor)
    if actor.is_creator() or actor.is_admin():
        if scope_mode in {"mine", "teacher"} and scope_teacher_id:
            return query.filter(Lesson.teacher_id == scope_teacher_id)
        return query
    if visible_student_ids is None:
        return query
    if not visible_student_ids:
        return query.filter(False)

    if actor.is_tutor():
        from sqlalchemy import and_, or_

        return query.filter(or_(
            Lesson.teacher_id == actor.id,
            and_(Lesson.teacher_id.is_(None), Lesson.student_id.in_(visible_student_ids)),
        ))

    return query.filter(Lesson.student_id.in_(visible_student_ids))


def _lesson_item(lesson: Lesson, viewer_tz: str) -> dict[str, Any] | None:
    start = to_utc_instant(lesson.lesson_date, assume_utc_if_naive=True)
    if start is None:
        return None
    duration_minutes = max(1, int(lesson.duration or 60))
    end = start + timedelta(minutes=duration_minutes)
    status = str(lesson.status or "unknown")
    student = lesson.student
    source_id = int(lesson.lesson_id)
    from app.utils.qa_visibility import is_lesson_qa
    course_obj = getattr(lesson, "exam_course", None)
    d_exam, d_subj, d_lvl, d_name = normalize_direction_tokens(
        subject=lesson.subject,
        title=course_obj.title if course_obj else None,
        slug=course_obj.slug if course_obj else None,
    )
    direction_label = format_direction_label(d_exam, d_subj, d_lvl, fallback_name=lesson.subject or d_name)
    return {
        "id": f"lesson:{source_id}",
        "type": "official_lesson",
        "source": {
            "domain": "lesson",
            "entity_id": source_id,
            "revision": format_utc_iso_z(lesson.updated_at) if lesson.updated_at else None,
        },
        "owner_id": int(lesson.teacher_id) if lesson.teacher_id is not None else None,
        "title": (lesson.topic or "").strip() or (lesson.subject or "").strip() or "Занятие",
        "category": lesson.subject or lesson.lesson_type or "lesson",
        "temporal": {
            "kind": "interval",
            "start_at": format_utc_iso_z(start),
            "end_at": format_utc_iso_z(end),
            "timezone": viewer_tz,
        },
        "status": status,
        "relations": {
            "student_id": int(lesson.student_id) if lesson.student_id is not None else None,
            "teacher_id": int(lesson.teacher_id) if lesson.teacher_id is not None else None,
            "recurring_slot_id": int(lesson.recurring_slot_id) if lesson.recurring_slot_id is not None else None,
        },
        "capabilities": {
            "view": True,
            "open_source": True,
            "enter_room": True,
            "edit": False,
            "move": False,
            "resize": False,
            "delete": False,
            "complete": False,
            "duplicate": False,
            "configure_reminder": False,
        },
        "links": {
            "open_source": url_for("lessons.lesson_view", lesson_id=source_id),
            "enter_room": url_for("lessons.lesson_interactive_room", lesson_id=source_id),
        },
        "visibility": "official_lesson_policy",
        "blocks_availability": status in {"planned", "in_progress"},
        "series_id": f"lesson_series:{lesson.recurring_slot_id}" if lesson.recurring_slot_id else None,
        "occurrence_key": lesson.recurrence_key,
        "metadata": {
            "duration_minutes": duration_minutes,
            "lesson_type": lesson.lesson_type,
            "is_rescheduled": bool(lesson.is_rescheduled),
            "student_name": student.name if student else None,
            "subject": lesson.subject,
            "exam_course_id": int(lesson.exam_course_id) if lesson.exam_course_id is not None else None,
            "direction_label": direction_label,
            "is_qa": is_lesson_qa(lesson),
        },
    }


def _submission_query(
    actor: User,
    visible_student_ids: set[int] | None,
    scope_mode: str = "all",
    scope_teacher_id: int | None = None,
):
    from app.utils.qa_visibility import apply_submission_qa_filter
    query = apply_submission_qa_filter(
        Submission.query.join(Assignment, Submission.assignment_id == Assignment.assignment_id)
        .filter(Assignment.is_active.is_(True))
        .options(
            joinedload(Submission.assignment).selectinload(Assignment.tasks),
            joinedload(Submission.student),
        ),
        actor=actor,
    )

    if actor.is_creator() or actor.is_admin():
        if scope_mode in {"mine", "teacher"} and scope_teacher_id:
            query = query.filter(Assignment.created_by_id == scope_teacher_id)
            if visible_student_ids is not None:
                if not visible_student_ids:
                    return query.filter(False)
                query = query.filter(Submission.student_id.in_(visible_student_ids))
            return query
        return query

    if actor.is_student():
        if not visible_student_ids:
            return query.filter(False)
        return query.filter(Submission.student_id.in_(visible_student_ids))

    if actor.is_tutor():
        if not visible_student_ids:
            return query.filter(False)
        return query.filter(
            Assignment.created_by_id == actor.id,
            Submission.student_id.in_(visible_student_ids),
        )

    if actor.is_parent():
        if not visible_student_ids:
            return query.filter(False)
        return query.filter(Submission.student_id.in_(visible_student_ids))

    raise CalendarReadModelForbidden("No supported assignment read scope for this role")


def _homework_item(submission: Submission, viewer_tz: str) -> dict[str, Any] | None:
    assignment = submission.assignment
    if not assignment or not assignment.deadline:
        return None
    due_at = to_utc_instant(assignment.deadline, assume_utc_if_naive=True)
    if due_at is None:
        return None

    assignment_id = int(assignment.assignment_id)
    submission_id = int(submission.submission_id)
    student_id = int(submission.student_id)
    return {
        "id": f"homework_deadline:assignment:{assignment_id}:submission:{submission_id}",
        "type": "homework_deadline",
        "source": {
            "domain": "assignment_submission",
            "assignment_id": assignment_id,
            "submission_id": submission_id,
            "revision": format_utc_iso_z(assignment.updated_at) if assignment.updated_at else None,
        },
        "owner_id": int(assignment.created_by_id),
        "title": assignment.title,
        "category": assignment.assignment_type,
        "temporal": {"kind": "instant", "at": format_utc_iso_z(due_at), "timezone": viewer_tz},
        "status": str(submission.status or "unknown"),
        "relations": {
            "assignment_id": assignment_id,
            "submission_id": submission_id,
            "student_id": student_id,
        },
        "capabilities": {
            "view": True,
            "open_source": True,
            "enter_room": False,
            "edit": False,
            "move": False,
            "resize": False,
            "delete": False,
            "complete": False,
            "duplicate": False,
            "configure_reminder": False,
        },
        "links": {"open_source": url_for("assignments.submission_view", submission_id=submission_id)},
        "visibility": "assignment_source_policy",
        "blocks_availability": False,
        "series_id": None,
        "occurrence_key": None,
        "metadata": {
            "task_count": len(assignment.tasks or []),
            "student_name": submission.student.name if submission.student else None,
            "progress_percent": None,
        },
    }


def _add_reminder_projection(items: list[dict[str, Any]], actor: User, *, start_at: datetime, end_at: datetime) -> bool:
    """Expose only the actor's reminder controls/counts and standalone reminders."""
    from app.timespace.flags import reminders_enabled

    if not reminders_enabled() or session.get("impersonator_id") is not None or session.get("is_impersonating"):
        return False
    owner_id = int(actor.id)
    rows = ReminderSchedule.query.filter_by(owner_user_id=owner_id, is_active=True, deleted_at=None).order_by(
        ReminderSchedule.schedule_id,
    ).limit(2001).all()
    truncated = len(rows) > 2000
    rows = rows[:2000]
    rules: dict[tuple[str, int], list[ReminderSchedule]] = {}
    for row in rows:
        if row.target_id is not None:
            rules.setdefault((row.target_type, int(row.target_id)), []).append(row)

    for item in items:
        item_type = item.get("type")
        source = item.get("source") or {}
        relations = item.get("relations") or {}
        target_type = {
            "official_lesson": "lesson",
            "homework_deadline": "homework_deadline",
            "personal_task": "personal_task",
            "planned_task_block": "planned_task_block",
            "study_session": "study_session",
        }.get(item_type)
        matches: list[ReminderSchedule] = []
        if target_type == "homework_deadline" and source.get("assignment_id") is not None:
            matches = rules.get((target_type, int(source["assignment_id"])), [])
        elif target_type and source.get("entity_id") is not None:
            matches = rules.get((target_type, int(source["entity_id"])), [])
        elif item_type == "personal_event":
            series_id = relations.get("series_id")
            occurrence = item.get("occurrence_key") or relations.get("occurrence_key")
            if series_id:
                matches = [row for row in rules.get(("personal_series", int(series_id)), [])
                           if row.applies_to == "series" or row.occurrence_key == occurrence]
            elif source.get("entity_id") is not None:
                matches = rules.get(("personal_event", int(source["entity_id"])), [])
        if item_type in {"official_lesson", "homework_deadline", "personal_event", "personal_task", "planned_task_block", "study_session"}:
            item.setdefault("capabilities", {})["configure_reminder"] = True
            item.setdefault("metadata", {})["active_reminder_count"] = len(matches)

    # Independent absolute reminders are first-class instants in this projection.
    for row in rows:
        if row.target_type != "standalone" or row.rule_kind != "absolute":
            continue
        if row.repeat_rule:
            from app.timespace.reminder_engine import _standalone_repeats
            occurrences = _standalone_repeats(row, start_at, end_at)
            for key, due_at, _source in occurrences:
                item_id = f"reminder:{row.schedule_id}:{key}"
                items.append({
                    "id": item_id, "type": "personal_reminder",
                    "source": {"domain": "timespace_reminder", "entity_id": row.schedule_id, "revision": row.revision},
                    "owner_id": owner_id, "title": row.title or "Напоминание", "category": "reminder",
                    "temporal": {"kind": "instant", "at": format_utc_iso_z(due_at), "timezone": row.timezone_name},
                    "status": "active", "relations": {},
                    "capabilities": {"view": True, "edit": True, "move": True, "resize": False, "delete": True,
                                      "restore": False, "duplicate": True, "complete": False, "open_source": False,
                                      "enter_room": False, "configure_reminder": True},
                    "links": {}, "visibility": "owner_private", "blocks_availability": False,
                    "series_id": None, "occurrence_key": key,
                    "metadata": {"note": row.note, "active_reminder_count": 0}, "_sort": format_utc_iso_z(due_at),
                })
        else:
            due_at = to_utc_instant(row.absolute_at, assume_utc_if_naive=True)
            if due_at is None or due_at < start_at or due_at >= end_at:
                continue
            item_id = f"reminder:{row.schedule_id}:single"
            items.append({
                "id": item_id, "type": "personal_reminder",
                "source": {"domain": "timespace_reminder", "entity_id": row.schedule_id, "revision": row.revision},
                "owner_id": owner_id, "title": row.title or "Напоминание", "category": "reminder",
                "temporal": {"kind": "instant", "at": format_utc_iso_z(due_at), "timezone": row.timezone_name},
                "status": "active", "relations": {},
                "capabilities": {"view": True, "edit": True, "move": True, "resize": False, "delete": True,
                                  "restore": False, "duplicate": True, "complete": False, "open_source": False,
                                  "enter_room": False, "configure_reminder": True},
                "links": {}, "visibility": "owner_private", "blocks_availability": False,
                "series_id": None, "occurrence_key": None,
                "metadata": {"note": row.note, "active_reminder_count": 0}, "_sort": format_utc_iso_z(due_at),
            })
    return truncated


def _availability_projection(teacher_id: int, start_date: date, end_date: date, viewer_tz: str) -> dict[str, Any]:
    weekly = (
        TeacherWeeklyAvailability.query.filter_by(teacher_id=teacher_id, is_active=True)
        .order_by(TeacherWeeklyAvailability.weekday, TeacherWeeklyAvailability.start_time)
        .all()
    )
    exceptions = (
        TeacherScheduleException.query.filter(
            TeacherScheduleException.teacher_id == teacher_id,
            TeacherScheduleException.exception_date >= start_date,
            TeacherScheduleException.exception_date <= end_date,
        )
        .order_by(TeacherScheduleException.exception_date)
        .all()
    )
    return {
        "configured": bool(weekly),
        "timezone": viewer_tz,
        "weekly": [
            {
                "id": int(row.id),
                "weekday": int(row.weekday),
                "start_time": row.start_time,
                "end_time": row.end_time,
            }
            for row in weekly
        ],
        "exceptions": [
            {
                "id": int(row.id),
                "date": row.exception_date.isoformat(),
                "type": row.exception_type,
                "start_time": row.start_time,
                "end_time": row.end_time,
            }
            for row in exceptions
        ],
    }


def build_calendar_read_model(
    actor: User,
    *,
    start: str | None,
    end: str | None,
    timezone_name: str | None = None,
    limit: int = 200,
    offset: int = 0,
    teacher_scope: str | None = None,
) -> dict[str, Any]:
    """Build a bounded calendar projection without mutating domain sources."""
    if not actor or not getattr(actor, "is_authenticated", False):
        raise CalendarReadModelForbidden("Authentication required")
    if actor.is_parent() or actor.is_student() or actor.is_tutor() or actor.is_creator() or actor.is_admin():
        pass
    else:
        raise CalendarReadModelForbidden("No supported calendar read scope for this role")

    start_date = _parse_date(start, "start")
    end_date = _parse_date(end, "end")
    if end_date < start_date:
        raise ValueError("end must be on or after start")
    if (end_date - start_date).days + 1 > MAX_RANGE_DAYS:
        raise ValueError(f"Calendar range cannot exceed {MAX_RANGE_DAYS} days")
    limit = max(1, min(int(limit), MAX_ITEMS))
    offset = max(0, int(offset))
    if offset > MAX_OFFSET:
        raise ValueError(f"Calendar offset cannot exceed {MAX_OFFSET}; narrow the date range")
    source_limit = limit + offset + 1

    selected_tz = timezone_name or effective_timezone_name(actor)
    if not is_valid_timezone(selected_tz):
        raise ValueError("timezone must be a valid IANA timezone")
    viewer_tz = canonical_timezone_name(selected_tz)
    zone = get_timezone(viewer_tz)
    window_start = datetime.combine(start_date, time.min, tzinfo=zone).astimezone(UTC)
    window_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone).astimezone(UTC)

    scope_mode, scope_teacher_id = _resolve_admin_teacher_scope(actor, teacher_scope)
    visible_student_ids = _student_ids_for_actor(actor, scope_mode, scope_teacher_id)
    items: list[dict[str, Any]] = []
    personal_truncated = False
    scoped_lessons = _lesson_query(actor, visible_student_ids, scope_mode, scope_teacher_id)
    max_duration = scoped_lessons.with_entities(func.max(func.coalesce(Lesson.duration, 60))).scalar() or 60
    query = scoped_lessons.filter(
        Lesson.lesson_date >= window_start - timedelta(minutes=max(1, int(max_duration))),
        Lesson.lesson_date < window_end,
    ).options(joinedload(Lesson.student)).order_by(Lesson.lesson_date.asc(), Lesson.lesson_id.asc()).limit(source_limit)
    lessons = query.all()
    lesson_truncated = len(lessons) == source_limit
    for lesson in lessons[:source_limit - 1]:
        allowed, _reason = can_user_view_lesson(actor, lesson)
        if not allowed or not lesson.lesson_date:
            continue
        start_at = to_utc_instant(lesson.lesson_date, assume_utc_if_naive=True)
        if start_at is None:
            continue
        end_at = start_at + timedelta(minutes=max(1, int(lesson.duration or 60)))
        if start_at >= window_end or end_at <= window_start:
            continue
        item = _lesson_item(lesson, viewer_tz)
        if item:
            items.append(item)

    assignments_query = _submission_query(
        actor, visible_student_ids, scope_mode, scope_teacher_id
    ).filter(
        Assignment.deadline >= window_start,
        Assignment.deadline < window_end,
    ).order_by(Assignment.deadline.asc(), Submission.submission_id.asc()).limit(source_limit)
    submissions = assignments_query.all()
    homework_truncated = len(submissions) == source_limit
    for submission in submissions[:source_limit - 1]:
        item = _homework_item(submission, viewer_tz)
        if item:
            items.append(item)

    # Personal records are owner-only. Impersonation is intentionally excluded;
    # callers receive no private projection while acting as another account.
    from flask import session as flask_session
    from app.timespace.flags import personal_domain_enabled
    if personal_domain_enabled() and not flask_session.get("impersonator_id") and not flask_session.get("is_impersonating"):
        owner_id = int(actor.id)
        calendars = PersonalCalendar.query.filter_by(owner_user_id=owner_id, deleted_at=None, archived_at=None, is_visible=True).all()
        calendar_ids = {int(row.id) for row in calendars}
        if calendar_ids:
            calendar_name_by_id = {int(row.id): row.name for row in calendars}
            calendar_color_by_id = {int(row.id): (row.color_token or "blue") for row in calendars}
            event_rows = PersonalEvent.query.filter(
                PersonalEvent.owner_user_id == owner_id,
                PersonalEvent.calendar_id.in_(calendar_ids),
                PersonalEvent.deleted_at.is_(None),
                PersonalEvent.archived_at.is_(None),
                or_(
                    and_(PersonalEvent.starts_at < window_end, or_(PersonalEvent.ends_at.is_(None), PersonalEvent.ends_at > window_start)),
                    and_(PersonalEvent.starts_on < end_date + timedelta(days=1), PersonalEvent.ends_on > start_date),
                ),
            ).order_by(PersonalEvent.id).limit(source_limit).all()
            personal_truncated = personal_truncated or len(event_rows) == source_limit
            for event in event_rows:
                temporal = {"kind": event.temporal_kind, "timezone": viewer_tz if event.temporal_kind != "all_day" else event.timezone_name}
                if event.temporal_kind == "all_day":
                    if event.starts_on >= end_date + timedelta(days=1) or event.ends_on <= start_date:
                        continue
                    temporal.update({"start_date": event.starts_on.isoformat(), "end_date": event.ends_on.isoformat()})
                    sort_key = event.starts_on.isoformat()
                else:
                    event_start = to_utc_instant(event.starts_at, assume_utc_if_naive=True)
                    event_end = to_utc_instant(event.ends_at, assume_utc_if_naive=True) if event.ends_at else None
                    if not event_start or event_start >= window_end or (event_end and event_end <= window_start):
                        continue
                    if event.temporal_kind == "instant" and event_start < window_start:
                        continue
                    temporal["start_at"] = format_utc_iso_z(event_start)
                    if event_end:
                        temporal["end_at"] = format_utc_iso_z(event_end)
                    sort_key = format_utc_iso_z(event_start)
                ev_color = event.color_token or calendar_color_by_id.get(event.calendar_id) or "blue"
                items.append({
                    "id": f"personal_event:{event.id}", "type": "personal_event",
                    "source": {"domain": "timespace_event", "entity_id": event.id, "revision": event.revision},
                    "owner_id": owner_id, "title": event.title, "category": ev_color,
                    "temporal": temporal, "status": event.status,
                    "relations": {"calendar_id": event.calendar_id, "series_id": event.series_id, "occurrence_key": event.occurrence_key},
                    "capabilities": {"view": True, "edit": True, "move": event.temporal_kind != "all_day", "resize": event.temporal_kind == "interval", "delete": True, "restore": False, "duplicate": True, "complete": False, "open_source": False, "enter_room": False, "configure_reminder": False},
                    "links": {}, "visibility": "owner_private", "blocks_availability": False,
                    "series_id": f"personal_series:{event.series_id}" if event.series_id else None,
                    "occurrence_key": event.occurrence_key,
                    "metadata": {"description": event.description, "private_note": event.private_note, "calendar_name": calendar_name_by_id.get(event.calendar_id), "color_token": ev_color, "source_timezone": event.timezone_name},
                    "_sort": sort_key,
                })

            from app.timespace.recurrence import dst_gap_occurrences, expand_series
            lower_series_date = start_date - timedelta(days=31)
            upper_series_date = end_date + timedelta(days=2)
            series_rows = PersonalEventSeries.query.filter(
                PersonalEventSeries.owner_user_id == owner_id,
                PersonalEventSeries.calendar_id.in_(calendar_ids),
                PersonalEventSeries.deleted_at.is_(None), PersonalEventSeries.archived_at.is_(None),
            ).order_by(PersonalEventSeries.id).limit(source_limit).all()
            personal_truncated = personal_truncated or len(series_rows) == source_limit
            series_ids = [int(series.id) for series in series_rows]
            exceptions_by_series: dict[int, dict[str, PersonalEventException]] = {}
            if series_ids:
                exception_rows = PersonalEventException.query.filter(
                    PersonalEventException.owner_user_id == owner_id,
                    PersonalEventException.series_id.in_(series_ids),
                ).all()
                for exception in exception_rows:
                    exceptions_by_series.setdefault(int(exception.series_id), {})[exception.occurrence_key] = exception
            for series in series_rows:
                exceptions = exceptions_by_series.get(int(series.id), {})
                for occ in expand_series(
                    series, lower_series_date, upper_series_date, exceptions,
                    range_start_utc=window_start, range_end_utc=window_end,
                    visible_start_date=start_date, visible_end_date=end_date + timedelta(days=1),
                ):
                    temporal = {"kind": "interval" if occ["starts_at"] else "all_day", "timezone": viewer_tz if occ["starts_at"] else series.timezone_name}
                    if occ["starts_at"]:
                        temporal.update({"start_at": format_utc_iso_z(occ["starts_at"]), "end_at": format_utc_iso_z(occ["ends_at"])})
                    else:
                        temporal.update({"start_date": occ["starts_on"].isoformat(), "end_date": occ["ends_on"].isoformat()})
                    occ_color = occ["color_token"] or calendar_color_by_id.get(series.calendar_id) or "blue"
                    items.append({
                        "id": f"personal_series:{series.id}:{occ['occurrence_key']}", "type": "personal_event",
                        "source": {"domain": "timespace_event_series", "entity_id": series.id, "revision": series.revision},
                        "owner_id": owner_id, "title": occ["title"], "category": occ_color,
                        "temporal": temporal, "status": occ["status"],
                        "relations": {"calendar_id": series.calendar_id, "series_id": series.id, "occurrence_key": occ["occurrence_key"], "exception_id": occ["exception_id"]},
                        "capabilities": {"view": True, "edit": True, "move": temporal["kind"] == "interval", "resize": temporal["kind"] == "interval", "delete": True, "restore": False, "duplicate": False, "complete": False, "open_source": False, "enter_room": False, "configure_reminder": False},
                        "links": {}, "visibility": "owner_private", "blocks_availability": False,
                        "series_id": f"personal_series:{series.id}", "occurrence_key": occ["occurrence_key"],
                        "metadata": {"description": occ["description"], "private_note": occ["private_note"], "calendar_name": calendar_name_by_id.get(series.calendar_id), "color_token": occ_color, "series_timezone": series.timezone_name, "series_start_date": series.starts_on.isoformat(), "series_local_time": series.starts_local_time.isoformat(timespec="minutes") if series.starts_local_time else None, "series_duration_minutes": series.duration_minutes, "recurrence": series.recurrence or {}, "occurrence_revision": occ["revision"], "dst_gap_skips_in_range": dst_gap_occurrences(series, start_date - timedelta(days=2), end_date + timedelta(days=2))},
                        "_sort": occ["starts_at"].isoformat() if occ["starts_at"] else occ["starts_on"].isoformat(),
                    })

            task_rows = PersonalTask.query.filter(
                PersonalTask.owner_user_id == owner_id, PersonalTask.deleted_at.is_(None),
                PersonalTask.archived_at.is_(None), PersonalTask.planned_on >= start_date,
                PersonalTask.planned_on < end_date + timedelta(days=1),
            ).order_by(PersonalTask.planned_on, PersonalTask.id).limit(source_limit).all()
            personal_truncated = personal_truncated or len(task_rows) == source_limit
            for task in task_rows:
                if task.calendar_id and task.calendar_id not in calendar_ids:
                    continue
                items.append({"id": f"personal_task:{task.id}", "type": "personal_task", "source": {"domain": "timespace_task", "entity_id": task.id, "revision": task.revision},
                    "owner_id": owner_id, "title": task.title, "category": task.priority,
                    "temporal": {"kind": "date_only", "date": task.planned_on.isoformat(), "timezone": viewer_tz},
                    "status": task.status, "relations": {"calendar_id": task.calendar_id},
                    "capabilities": {"view": True, "edit": True, "move": True, "resize": False, "delete": True, "restore": False, "duplicate": False, "complete": task.status == "active", "open_source": False, "enter_room": False, "configure_reminder": False},
                    "links": {}, "visibility": "owner_private", "blocks_availability": False, "series_id": None, "occurrence_key": None,
                    "metadata": {"description": task.description, "deadline_at": format_utc_iso_z(task.deadline_at) if task.deadline_at else None, "checklist": task.checklist or [], "priority": task.priority, "source_timezone": task.timezone_name}, "_sort": task.planned_on.isoformat()})

            blocks = PlannedTaskBlock.query.join(PersonalTask, PlannedTaskBlock.task_id == PersonalTask.id).filter(
                PlannedTaskBlock.owner_user_id == owner_id, PlannedTaskBlock.deleted_at.is_(None),
                PersonalTask.deleted_at.is_(None), PlannedTaskBlock.starts_at < window_end,
                PlannedTaskBlock.ends_at > window_start,
            ).options(joinedload(PlannedTaskBlock.task)).order_by(PlannedTaskBlock.starts_at, PlannedTaskBlock.id).limit(source_limit).all()
            personal_truncated = personal_truncated or len(blocks) == source_limit
            for block in blocks:
                items.append({"id": f"planned_task_block:{block.id}", "type": "planned_task_block", "source": {"domain": "timespace_task_block", "entity_id": block.id, "revision": block.revision},
                    "owner_id": owner_id, "title": block.task.title, "category": "task", "temporal": {"kind": "interval", "start_at": format_utc_iso_z(block.starts_at), "end_at": format_utc_iso_z(block.ends_at), "timezone": block.timezone_name},
                    "status": block.status, "relations": {"task_id": block.task_id}, "capabilities": {"view": True, "edit": True, "move": True, "resize": True, "delete": True, "restore": False, "duplicate": False, "complete": False, "open_source": False, "enter_room": False, "configure_reminder": False},
                    "links": {}, "visibility": "owner_private", "blocks_availability": False, "series_id": None, "occurrence_key": None, "metadata": {"task_id": block.task_id}, "_sort": format_utc_iso_z(block.starts_at)})

            study_rows = StudySession.query.filter(
                StudySession.owner_user_id == owner_id, StudySession.deleted_at.is_(None),
                StudySession.calendar_id.in_(calendar_ids), StudySession.starts_at < window_end,
                StudySession.ends_at > window_start,
            ).order_by(StudySession.starts_at, StudySession.id).limit(source_limit).all()
            personal_truncated = personal_truncated or len(study_rows) == source_limit
            submission_ids = {study.source_id for study in study_rows if study.source_type == "submission" and study.source_id}
            owned_submission_links = {}
            if submission_ids:
                own_student = Student.query.filter_by(user_id=owner_id).first()
                if own_student:
                    allowed_submissions = (
                        Submission.query.join(Assignment, Submission.assignment_id == Assignment.assignment_id)
                        .filter(Submission.student_id == own_student.student_id,
                                Submission.submission_id.in_(submission_ids), Assignment.is_active.is_(True))
                        .all()
                    )
                    owned_submission_links = {row.submission_id: url_for("assignments.submission_view", submission_id=row.submission_id) for row in allowed_submissions}
            for study in study_rows:
                source_link = owned_submission_links.get(study.source_id) if study.source_type == "submission" else None
                items.append({"id": f"study_session:{study.id}", "type": "study_session", "source": {"domain": "timespace_study_session", "entity_id": study.id, "revision": study.revision},
                    "owner_id": owner_id, "title": study.title, "category": "study", "temporal": {"kind": "interval", "start_at": format_utc_iso_z(study.starts_at), "end_at": format_utc_iso_z(study.ends_at), "timezone": study.timezone_name},
                    "status": study.status, "relations": {"task_id": study.task_id, "source_type": study.source_type, "source_id": study.source_id},
                    "capabilities": {"view": True, "edit": True, "move": True, "resize": True, "delete": True, "restore": False, "duplicate": False, "complete": study.status == "planned", "open_source": bool(source_link), "enter_room": False, "configure_reminder": False},
                    "links": {"open_source": source_link} if source_link else {}, "visibility": "owner_private", "blocks_availability": False, "series_id": None, "occurrence_key": None, "metadata": {"goal": study.goal}, "_sort": format_utc_iso_z(study.starts_at)})

    personal_truncated = _add_reminder_projection(
        items, actor, start_at=window_start, end_at=window_end,
    ) or personal_truncated

    for item in items:
        item.setdefault("_sort", item["temporal"].get("start_at") or item["temporal"].get("at") or item["temporal"].get("start_date") or item["temporal"].get("date") or "")
    items.sort(key=lambda item: (item["_sort"], item["id"]))
    truncated = lesson_truncated or homework_truncated or personal_truncated or len(items) > limit + offset
    items = items[offset:offset + limit]
    for item in items:
        item.pop("_sort", None)

    availability = None
    if actor.is_tutor() or actor.is_creator() or actor.is_admin():
        avail_teacher_id = int(scope_teacher_id) if (scope_mode in {"mine", "teacher"} and scope_teacher_id) else int(actor.id)
        availability = _availability_projection(avail_teacher_id, start_date, end_date, viewer_tz)

    return {
        "contract_version": CONTRACT_VERSION,
        "range": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "timezone": viewer_tz,
            "start_at": format_utc_iso_z(window_start),
            "end_at_exclusive": format_utc_iso_z(window_end),
        },
        "items": items,
        "availability": availability,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "returned": len(items),
            "truncated": truncated,
            "next_offset": offset + len(items) if truncated and items and offset + len(items) <= MAX_OFFSET else None,
            "cap_reached": bool(truncated and (not items or offset + len(items) > MAX_OFFSET)),
        },
    }
