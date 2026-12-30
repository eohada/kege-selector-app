"""Single Source of Truth for Student /dashboard SSR and GET /api/live/dashboard-summary (v3.38.1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_viewer_dt, utc_now

ACTIVE_FRESHNESS_SECONDS = 6 * 3600
UPCOMING_GRACE_MINUTES = 15


def _resolve_viewer_tz(viewer_user: Any) -> tuple[str, ZoneInfo]:
    tz_name = "Europe/Moscow"
    try:
        tz_name = effective_timezone_name(viewer_user) or "Europe/Moscow"
        return tz_name, ZoneInfo(tz_name)
    except Exception:
        return "Europe/Moscow", ZoneInfo("Europe/Moscow")


def _to_local(dt: datetime | None, user_tz: ZoneInfo) -> datetime | None:
    if dt is None:
        return None
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(user_tz)


def serialize_lesson_card(lesson: Any | None, viewer_user: Any, tz_name: str | None = None) -> dict[str, Any] | None:
    if lesson is None:
        return None
    zone = tz_name or _resolve_viewer_tz(viewer_user)[0]
    try:
        date_label = format_viewer_dt(lesson.lesson_date, zone, "%d.%m в %H:%M") if lesson.lesson_date else ""
    except Exception:
        date_label = lesson.lesson_date.strftime("%d.%m в %H:%M") if lesson.lesson_date else ""
    return {
        "lesson_id": int(lesson.lesson_id),
        "topic": (getattr(lesson, "topic", None) or "Занятие без темы").strip(),
        "status": str(getattr(lesson, "status", "planned") or "planned"),
        "duration": int(getattr(lesson, "duration", 60) or 60),
        "lesson_format": getattr(lesson, "lesson_format", None) or "",
        "date_label": date_label,
        "room_url": f"/lesson/{int(lesson.lesson_id)}/classroom",
    }


def build_student_dashboard_live_state(
    student: Any | None,
    viewer_user: Any,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Единый детерминированный расчёт уроков и работ для SSR /dashboard и Live API."""
    from core.db_models import Assignment, Lesson, Submission

    tz_name, user_tz = _resolve_viewer_tz(viewer_user)
    now = now_utc if now_utc is not None else utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_local = now.astimezone(user_tz)

    if not student:
        return {
            "tz_name": tz_name,
            "active_lesson": None,
            "upcoming_lesson": None,
            "course_next_lesson": None,
            "recent_lessons": [],
            "lesson_candidates": [],
            "next_lesson": None,
            "pending_submissions": [],
            "next_assignment": None,
            "counts": {"pending": 0, "on_review": 0, "graded": 0},
        }

    # 1. Активный урок: самый свежий in_progress и СТРОГО в пределах сегодняшнего дня или ±6 часов
    #    (исключает зависшие «призрачные» уроки с прошлых дней от другого преподавателя/сида).
    active_lesson = None
    in_progress_rows = (
        Lesson.query.filter(
            Lesson.student_id == student.student_id,
            Lesson.status == "in_progress",
        )
        .order_by(Lesson.lesson_date.desc().nullslast(), Lesson.lesson_id.desc())
        .all()
    )
    for cand in in_progress_rows:
        cand_local = _to_local(cand.lesson_date, user_tz)
        if cand_local is None:
            active_lesson = cand
            break
        if cand_local.date() == now_local.date() or abs((now_local - cand_local).total_seconds()) < ACTIVE_FRESHNESS_SECONDS:
            active_lesson = cand
            break

    # 2. Ближайший предстоящий урок (planned/scheduled, с небольшим окном опоздания, ASC)
    lesson_candidates = (
        Lesson.query.filter(
            Lesson.student_id == student.student_id,
            Lesson.status.in_(["planned", "scheduled", "in_progress"]),
            Lesson.lesson_date.isnot(None),
        )
        .order_by(Lesson.lesson_date.asc(), Lesson.lesson_id.asc())
        .all()
    )
    grace_cutoff = now_local - timedelta(minutes=UPCOMING_GRACE_MINUTES)
    upcoming_lesson = next(
        (
            item
            for item in lesson_candidates
            if str(getattr(item, "status", "") or "").lower() in ("planned", "scheduled")
            and _to_local(item.lesson_date, user_tz) is not None
            and _to_local(item.lesson_date, user_tz) >= grace_cutoff
        ),
        None,
    )

    # 3. Последние не-отменённые занятия (для fallback в карточке «Последнее занятие»)
    recent_lessons = (
        Lesson.query.filter(
            Lesson.student_id == student.student_id,
            Lesson.status != "cancelled",
        )
        .order_by(Lesson.lesson_date.desc().nullslast(), Lesson.lesson_id.desc())
        .limit(6)
        .all()
    )

    next_lesson = active_lesson or upcoming_lesson or (recent_lessons[0] if recent_lessons else None)

    # 4. Работы ученика
    subs = (
        Submission.query.filter(
            Submission.student_id == student.student_id,
            Submission.status != "REVOKED",
        )
        .order_by(Submission.submission_id.desc())
        .all()
    )
    pending = [
        s for s in subs if str(getattr(s, "status", "") or "").upper() in ("ASSIGNED", "NOT_STARTED", "IN_PROGRESS", "RETURNED", "NEEDS_REVISION")
    ]
    on_review = [s for s in subs if str(getattr(s, "status", "") or "").upper() == "SUBMITTED"]
    graded = [s for s in subs if str(getattr(s, "status", "") or "").upper() == "GRADED"]

    next_assignment = None
    if pending:
        top = pending[0]
        asgn = Assignment.query.get(top.assignment_id) if top.assignment_id else None
        next_assignment = {
            "submission_id": int(top.submission_id),
            "assignment_id": int(top.assignment_id) if top.assignment_id else None,
            "title": (asgn.title if asgn else "Работа").strip(),
            "status": str(top.status or "").upper(),
            "url": f"/submissions/{int(top.submission_id)}",
        }

    return {
        "tz_name": tz_name,
        "active_lesson": active_lesson,
        "upcoming_lesson": upcoming_lesson,
        "course_next_lesson": None,
        "recent_lessons": recent_lessons,
        "lesson_candidates": lesson_candidates,
        "next_lesson": next_lesson,
        "pending_submissions": pending,
        "next_assignment": next_assignment,
        "counts": {
            "pending": len(pending),
            "on_review": len(on_review),
            "graded": len(graded),
        },
    }


def serialize_student_dashboard_live_state(
    student: Any | None,
    viewer_user: Any,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    state = build_student_dashboard_live_state(student, viewer_user, now_utc=now_utc)
    tz_name = state["tz_name"]
    return {
        "ok": True,
        "role": "student",
        "active_lesson": serialize_lesson_card(state["active_lesson"], viewer_user, tz_name),
        "upcoming_lesson": serialize_lesson_card(state["upcoming_lesson"], viewer_user, tz_name),
        "course_next_lesson": serialize_lesson_card(state["course_next_lesson"], viewer_user, tz_name),
        "next_lesson": serialize_lesson_card(state["next_lesson"], viewer_user, tz_name),
        "next_assignment": state["next_assignment"],
        "counts": state["counts"],
    }
