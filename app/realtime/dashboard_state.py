"""Single Source of Truth for Student /dashboard SSR and GET /api/live/dashboard-summary (v3.39.0)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_viewer_dt, utc_now

ACTIVE_FRESHNESS_SECONDS = 12 * 3600
UPCOMING_GRACE_MINUTES = 15
_MOSCOW_TZ = ZoneInfo("Europe/Moscow")


def _resolve_viewer_tz(viewer_user: Any) -> tuple[str, ZoneInfo]:
    tz_name = "Europe/Moscow"
    try:
        tz_name = effective_timezone_name(viewer_user) or "Europe/Moscow"
        return tz_name, ZoneInfo(tz_name)
    except Exception:
        return "Europe/Moscow", ZoneInfo("Europe/Moscow")


def _to_utc(dt: datetime | None, *, naive_tz: ZoneInfo = timezone.utc) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=naive_tz).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_local(dt: datetime | None, user_tz: ZoneInfo) -> datetime | None:
    if dt is None:
        return None
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(user_tz)


def _lesson_activity_ts_utc(lesson: Any) -> datetime | None:
    """Фактическая метка последнего запуска/обновления урока для отсечения зомби-уроков.

    - Если урок явно запущен (started_at задан) — берём max(started_at, updated_at).
      (Naive started_at от transition_lesson_status хранится в московском времени.)
    - Если started_at пуст — считаем updated_at сигналом активности только если строка
      действительно обновлялась после создания (> 2 сек от created_at); иначе берём lesson_date.
    """
    started_utc = _to_utc(getattr(lesson, "started_at", None), naive_tz=_MOSCOW_TZ)
    updated_utc = _to_utc(getattr(lesson, "updated_at", None), naive_tz=timezone.utc)
    created_utc = _to_utc(getattr(lesson, "created_at", None), naive_tz=timezone.utc)
    lesson_date_utc = _to_utc(getattr(lesson, "lesson_date", None), naive_tz=timezone.utc)

    if started_utc is not None:
        candidates = [started_utc]
        if updated_utc is not None:
            candidates.append(updated_utc)
        return max(candidates)

    if updated_utc is not None and created_utc is not None:
        if (updated_utc - created_utc).total_seconds() > 2.0:
            return updated_utc
    elif updated_utc is not None and created_utc is None:
        return updated_utc

    return lesson_date_utc or updated_utc or created_utc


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
        "room_url": f"/lesson/{int(lesson.lesson_id)}/room",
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

    # 1. Приоритет 1 — in_progress (Идёт сейчас):
    #    НИКОГДА не отбрасываем урок из-за того, что его плановый lesson_date — завтра или 8ч назад.
    #    Отсекаем старые забытые зомби-уроки строго по фактическому времени старта/обновления (≤ 12 часов)
    #    и сортируем по updated_at DESC, lesson_id DESC.
    active_lesson = None
    in_progress_rows = (
        Lesson.query.filter(
            Lesson.student_id == student.student_id,
            Lesson.status == "in_progress",
        )
        .order_by(Lesson.updated_at.desc().nullslast(), Lesson.lesson_id.desc())
        .all()
    )
    active_candidates: list[tuple[datetime, int, Any]] = []
    for cand in in_progress_rows:
        act_ts = _lesson_activity_ts_utc(cand)
        if act_ts is None:
            active_candidates.append((now, int(cand.lesson_id), cand))
            continue
        age_seconds = (now - act_ts).total_seconds()
        cand_local = _to_local(getattr(cand, "lesson_date", None), user_tz)
        is_same_day_no_start = (
            getattr(cand, "started_at", None) is None
            and cand_local is not None
            and cand_local.date() == now_local.date()
        )
        # Не отсекаем слегка будущие метки (возможный skew TZ/часов) и сегодняшние без started_at;
        # старые зомби-уроки (> 12ч от последнего старта/обновления) отсекаем строго.
        if age_seconds <= ACTIVE_FRESHNESS_SECONDS or is_same_day_no_start:
            active_candidates.append((act_ts, int(cand.lesson_id), cand))
    if active_candidates:
        active_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        active_lesson = active_candidates[0][2]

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
