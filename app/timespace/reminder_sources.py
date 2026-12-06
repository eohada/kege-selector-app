"""Owner-scoped adapters from reminder targets to current domain facts."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import current_app, has_request_context, url_for
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import (
    Assignment,
    Lesson,
    PersonalEvent,
    PersonalEventException,
    PersonalEventSeries,
    PersonalTask,
    PlannedTaskBlock,
    ReminderOutbox,
    ReminderSchedule,
    Student,
    StudySession,
    Submission,
    User,
    db,
)
from app.timespace.flags import reminders_enabled
from app.timespace.recurrence import count_actual_occurrences, matches_occurrence, occurrence_key
from app.utils.timezone import UTC, format_utc_iso_z, to_utc_instant, utc_now


@dataclass(frozen=True)
class SourceOccurrence:
    occurrence_key: str
    title: str
    timezone_name: str
    starts_at: datetime | None = None
    deadline_at: datetime | None = None
    local_date: date | None = None
    valid_until: datetime | None = None
    link_url: str | None = None
    source_status: str = "active"


def _route_url(endpoint: str, **values) -> str:
    if has_request_context():
        return url_for(endpoint, **values)
    adapter = current_app.url_map.bind(
        current_app.config.get("SERVER_NAME") or "localhost",
        script_name=current_app.config.get("APPLICATION_ROOT") or "/",
        url_scheme=current_app.config.get("PREFERRED_URL_SCHEME") or "https",
    )
    return adapter.build(endpoint, values, force_external=False)


def _wall_instant(day: date, at: time, timezone_name: str, fold: int = 0) -> datetime | None:
    zone = ZoneInfo(timezone_name)
    wall = datetime.combine(day, at.replace(tzinfo=None))
    candidates = []
    for candidate_fold in ((fold,) if fold in (0, 1) else (0, 1)):
        candidate = wall.replace(tzinfo=zone, fold=candidate_fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == wall and candidate not in candidates:
            candidates.append(candidate)
    return min(candidates) if candidates else None


def _active_status(value: str | None) -> bool:
    return str(value or "").strip().lower() not in {
        "cancelled", "canceled", "deleted", "completed", "complete", "finished", "graded", "submitted", "expired", "no_show", "no-show",
    }


def _personal_event(schedule: ReminderSchedule, lock: bool) -> list[SourceOccurrence] | None:
    query = PersonalEvent.query.filter_by(id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None, archived_at=None)
    if lock:
        query = query.with_for_update()
    row = query.first()
    if not row:
        return None
    if not _active_status(row.status):
        return []
    if row.temporal_kind == "all_day":
        return [SourceOccurrence("single", row.title, row.timezone_name, local_date=row.starts_on, valid_until=None)]
    start = to_utc_instant(row.starts_at, assume_utc_if_naive=True)
    end = to_utc_instant(row.ends_at, assume_utc_if_naive=True) if row.ends_at else None
    return [SourceOccurrence("single", row.title, row.timezone_name, starts_at=start, valid_until=end)]


def _series_occurrence(series: PersonalEventSeries, key: str, exception: PersonalEventException | None, *, count_checked: bool = False) -> SourceOccurrence | None:
    try:
        day = date.fromisoformat(key.split("T", 1)[0])
    except (TypeError, ValueError):
        return None
    if day < series.starts_on or not matches_occurrence(series, day):
        return None
    rule = series.recurrence or {}
    if rule.get("until") and day > date.fromisoformat(rule["until"]):
        return None
    if rule.get("count") and not count_checked and count_actual_occurrences(series, day + timedelta(days=1)) > int(rule["count"]):
        return None
    if exception and exception.canceled:
        return None
    override = (exception.override or {}) if exception else {}
    title = str(override.get("title", series.title))
    timezone_name = str(override.get("timezone", series.timezone_name))
    starts_at = None
    local_date = day
    end_at = None
    if series.starts_local_time:
        starts_at = _wall_instant(day, series.starts_local_time, series.timezone_name, int(series.fold_policy or 0))
        if starts_at is None:
            return None
        end_at = starts_at + timedelta(minutes=int(series.duration_minutes or 1))
    if override.get("starts_at"):
        starts_at = datetime.fromisoformat(str(override["starts_at"]).replace("Z", "+00:00")).astimezone(UTC)
        end_at = datetime.fromisoformat(str(override["ends_at"]).replace("Z", "+00:00")).astimezone(UTC)
        timezone_name = str(override.get("timezone") or series.timezone_name)
        local_date = starts_at.astimezone(ZoneInfo(timezone_name)).date()
    elif override.get("start_date") or override.get("starts_on"):
        local_date = date.fromisoformat(str(override.get("start_date") or override.get("starts_on")))
    return SourceOccurrence(
        key, title, timezone_name, starts_at=starts_at,
        local_date=local_date if starts_at is None else None,
        valid_until=end_at,
    )


def _series(schedule: ReminderSchedule, now: datetime, end_at: datetime, lock: bool) -> list[SourceOccurrence] | None:
    query = PersonalEventSeries.query.filter_by(
        id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None, archived_at=None,
    )
    if lock:
        query = query.with_for_update()
    series = query.first()
    if not series or not _active_status(series.status):
        return None
    exception_query = PersonalEventException.query.filter_by(owner_user_id=schedule.owner_user_id, series_id=series.id)
    if lock:
        exception_query = exception_query.with_for_update()
    exception_rows = exception_query.order_by(PersonalEventException.id).limit(5001).all()
    if len(exception_rows) > 5000:
        raise ValueError("series has too many reminder exceptions to expand safely")
    exceptions = {row.occurrence_key: row for row in exception_rows}
    if schedule.applies_to == "single":
        if not schedule.occurrence_key:
            return None
        occurrence = _series_occurrence(series, schedule.occurrence_key, exceptions.get(schedule.occurrence_key))
        return [occurrence] if occurrence else []

    if schedule.rule_kind != "relative":
        return None
    zone = ZoneInfo(series.timezone_name)
    if schedule.relative_anchor == "date":
        day_adjust = int(schedule.day_offset or 0)
        source_start = (now.astimezone(zone).date() - timedelta(days=day_adjust + 2))
        source_end = (end_at.astimezone(zone).date() - timedelta(days=day_adjust - 2))
    else:
        delta = timedelta(seconds=int(schedule.offset_seconds or 0))
        source_start = (now - delta).astimezone(zone).date() - timedelta(days=2)
        source_end = (end_at - delta).astimezone(zone).date() + timedelta(days=3)
    cursor = max(series.starts_on, source_start)
    actual_count = count_actual_occurrences(series, cursor) if (series.recurrence or {}).get("count") and cursor > series.starts_on else 0
    result: dict[str, SourceOccurrence] = {}
    examined = 0
    while cursor < source_end:
        examined += 1
        if examined > 20000:
            raise ValueError("series reminder expansion exceeded its bounded date scan")
        if (series.recurrence or {}).get("until") and cursor > date.fromisoformat(series.recurrence["until"]):
            break
        if matches_occurrence(series, cursor):
            if (series.recurrence or {}).get("count") and actual_count >= int(series.recurrence["count"]):
                break
            key_time = getattr(series, "occurrence_key_time", None) or series.starts_local_time
            key = occurrence_key(cursor, key_time)
            if series.starts_local_time and _wall_instant(cursor, series.starts_local_time, series.timezone_name, int(series.fold_policy or 0)) is None:
                cursor += timedelta(days=1)
                continue
            actual_count += 1
            occurrence = _series_occurrence(series, key, exceptions.get(key), count_checked=True)
            if occurrence:
                result[key] = occurrence
        cursor += timedelta(days=1)

    # A moved occurrence remains keyed by its original local start. Project it
    # when its effective anchor enters the bounded due window.
    for key, exception in exceptions.items():
        if key in result or exception.canceled:
            continue
        moved = _series_occurrence(series, key, exception)
        if not moved:
            continue
        if moved.starts_at and now - timedelta(days=2) <= moved.starts_at <= end_at + timedelta(days=2):
            result[key] = moved
        elif moved.local_date and source_start <= moved.local_date < source_end:
            result[key] = moved
        if len(result) > 500:
            raise ValueError("series reminder expansion exceeded 500 occurrences")
    return list(result.values())


def resolve_target(schedule: ReminderSchedule, *, now: datetime | None = None, end_at: datetime | None = None, lock: bool = False) -> list[SourceOccurrence] | None:
    """Return currently visible target facts, or None when permission/source is lost."""
    now = now or utc_now()
    end_at = end_at or now + timedelta(days=45)
    if schedule.target_type == "standalone":
        return [SourceOccurrence("single", schedule.title or "Напоминание", schedule.timezone_name)]
    if schedule.target_type == "personal_event":
        return _personal_event(schedule, lock)
    if schedule.target_type == "personal_series":
        return _series(schedule, now, end_at, lock)
    if schedule.target_type == "personal_task":
        query = PersonalTask.query.filter_by(id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None, archived_at=None)
        row = query.with_for_update().first() if lock else query.first()
        if not row or row.status != "active":
            return None
        return [SourceOccurrence("single", row.title, row.timezone_name, deadline_at=to_utc_instant(row.deadline_at, assume_utc_if_naive=True) if row.deadline_at else None, local_date=row.planned_on)]
    if schedule.target_type == "planned_task_block":
        query = PlannedTaskBlock.query.filter_by(id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None)
        row = query.with_for_update().first() if lock else query.first()
        if not row or row.status != "planned" or not row.task or row.task.deleted_at:
            return None
        return [SourceOccurrence("single", row.task.title, row.timezone_name, starts_at=to_utc_instant(row.starts_at, assume_utc_if_naive=True), valid_until=to_utc_instant(row.ends_at, assume_utc_if_naive=True))]
    if schedule.target_type == "study_session":
        query = StudySession.query.filter_by(id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None)
        row = query.with_for_update().first() if lock else query.first()
        if not row or row.status != "planned":
            return None
        return [SourceOccurrence("single", row.title, row.timezone_name, starts_at=to_utc_instant(row.starts_at, assume_utc_if_naive=True), valid_until=to_utc_instant(row.ends_at, assume_utc_if_naive=True))]
    if schedule.target_type == "lesson":
        query = Lesson.query.filter_by(lesson_id=schedule.target_id)
        lesson = query.with_for_update().first() if lock else query.first()
        if not lesson or not lesson.lesson_date or not _active_status(lesson.status):
            return None
        from app.schedule.ownership_service import can_user_view_lesson
        owner = User.query.get(schedule.owner_user_id)
        allowed, _reason = can_user_view_lesson(owner, lesson)
        if not allowed:
            return None
        start_at = to_utc_instant(lesson.lesson_date, assume_utc_if_naive=True)
        return [SourceOccurrence("single", (lesson.topic or lesson.subject or "Занятие").strip(), schedule.timezone_name, starts_at=start_at, valid_until=start_at + timedelta(minutes=max(1, int(lesson.duration or 60))), link_url=_route_url("lessons.lesson_view", lesson_id=lesson.lesson_id))]
    if schedule.target_type == "homework_deadline":
        query = Assignment.query.filter_by(assignment_id=schedule.target_id, is_active=True)
        assignment = query.with_for_update().first() if lock else query.first()
        if not assignment or not assignment.deadline:
            return None
        from app.schedule.calendar_read_model import _student_ids_for_actor, _submission_query
        owner = User.query.get(schedule.owner_user_id)
        if not owner:
            return None
        visible_students = _student_ids_for_actor(owner)
        allowed_submission = _submission_query(owner, visible_students).filter(Assignment.assignment_id == assignment.assignment_id).first()
        if not allowed_submission:
            return None
        if not _active_status(allowed_submission.status):
            return []
        due = to_utc_instant(assignment.deadline, assume_utc_if_naive=True)
        return [SourceOccurrence("single", assignment.title, schedule.timezone_name, deadline_at=due, valid_until=due, link_url=_route_url("assignments.submission_view", submission_id=allowed_submission.submission_id), source_status=str(allowed_submission.status or "active"))]
    return None


_SOURCE_TYPES = {}


def _after_flush(session: Session, _flush_context) -> None:
    try:
        from flask import has_app_context

        if not has_app_context() or not reminders_enabled():
            return
    except Exception:
        return
    from app.models import Assignment, PersonalEvent, PersonalEventException, PersonalEventSeries, PersonalTask, PlannedTaskBlock, StudySession

    changes: dict[tuple[str, int], str] = {}
    mapping = (
        (PersonalEvent, "personal_event"),
        (PersonalEventSeries, "personal_series"),
        (PersonalEventException, "personal_series"),
        (PersonalTask, "personal_task"),
        (PlannedTaskBlock, "planned_task_block"),
        (StudySession, "study_session"),
        (Lesson, "lesson"),
    )
    for obj in (*session.new, *session.dirty, *session.deleted):
        object_type = type(obj)
        source_type = next((name for cls, name in mapping if object_type is cls), None)
        target_id = None
        if source_type:
            if object_type is Lesson:
                target_id = getattr(obj, "lesson_id", None)
            elif object_type is PersonalEventException:
                target_id = getattr(obj, "series_id", None)
            else:
                target_id = getattr(obj, "id", None)
            target_id = target_id or getattr(obj, "series_id", None)
        elif object_type is Assignment:
            source_type, target_id = "homework_deadline", getattr(obj, "assignment_id", None)
        elif object_type is Submission:
            source_type, target_id = "homework_deadline", getattr(obj, "assignment_id", None)
        if not source_type or not target_id:
            continue
        if source_type == "personal_event" and getattr(obj, "series_id", None):
            source_type, target_id = "personal_series", obj.series_id
        with session.no_autoflush:
            exists = session.query(ReminderSchedule.schedule_id).filter_by(
                target_type=source_type, target_id=int(target_id), is_active=True, deleted_at=None,
            ).limit(1).first()
        if exists:
            changes[(source_type, int(target_id))] = "source_deleted" if object_type is not Submission and obj in session.deleted else "source_changed"
    for (source_type, target_id), event_type in changes.items():
        session.add(ReminderOutbox(
            outbox_id=__import__("uuid").uuid4().hex,
            event_type=event_type,
            target_type=source_type,
            target_id=target_id,
            available_at=utc_now(),
            created_at=utc_now(),
        ))


event.listen(Session, "after_flush", _after_flush)
