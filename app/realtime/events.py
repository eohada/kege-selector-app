"""Единый контракт событий BooStudy Live, безопасная очередь after_commit и публикатор Redis Pub/Sub."""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import event

from app.realtime.auth import VALID_ENVS, get_live_env

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "boostudy_live:"
_QUEUE_KEY = "_boo_live_pending_events"
_HOOKS_REGISTERED_ATTR = "_boo_live_hooks_registered"

_redis_lock = threading.Lock()
_redis_clients: dict[str, Any] = {}
_local_dispatchers: list[Callable[[str, dict[str, Any], list[str]], None]] = []


def live_channel_for_env(env: str) -> str:
    norm = env if env in VALID_ENVS else "dev"
    return f"{CHANNEL_PREFIX}{norm}"


def register_local_dispatcher(fn: Callable[[str, dict[str, Any], list[str]], None]) -> None:
    """Регистрирует локальный обработчик для доставки в том же процессе (dev/tests без Redis)."""
    if fn not in _local_dispatchers:
        _local_dispatchers.append(fn)


def _get_redis_publisher(redis_url: str):
    with _redis_lock:
        client = _redis_clients.get(redis_url)
        if client is not None:
            return client
        import redis

        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            health_check_interval=30,
            decode_responses=True,
        )
        _redis_clients[redis_url] = client
        return client


def _resolve_redis_url() -> str | None:
    raw = ""
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            if current_app.config.get("TESTING") and not current_app.config.get("LIVE_FORCE_REDIS"):
                return None
            raw = str(
                current_app.config.get("LIVE_REDIS_URL")
                or current_app.config.get("SOCKETIO_MESSAGE_QUEUE")
                or current_app.config.get("REDIS_URL")
                or ""
            ).strip()
    except Exception:
        pass
    if not raw:
        raw = str(os.environ.get("LIVE_REDIS_URL") or os.environ.get("REDIS_URL") or "").strip()
    if raw and (raw.startswith("redis://") or raw.startswith("rediss://")):
        return raw
    return None


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_envelope(
    event_type: str,
    *,
    env: str,
    actor_id: int | None = None,
    entity: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": event_id or str(uuid.uuid4()),
        "type": str(event_type),
        "env": env,
        "ts": _utc_iso_now(),
        "actor_id": int(actor_id) if actor_id else None,
        "entity": dict(entity) if isinstance(entity, dict) else None,
        "payload": dict(payload) if isinstance(payload, dict) else {},
    }


def _normalize_rooms(rooms: list[str] | set[str] | tuple[str, ...] | None, env: str) -> list[str]:
    if not rooms:
        return []
    prefix = f"{env}:"
    out: set[str] = set()
    for r in rooms:
        if not r:
            continue
        s = str(r).strip()
        if not s:
            continue
        if s.startswith(prefix):
            out.add(s)
        elif ":" in s and s.split(":", 1)[0] in VALID_ENVS:
            # Никогда не позволяем пересылать событие в комнату чужого окружения.
            logger.warning("Blocked cross-env room target %r for env=%s", s, env)
            continue
        else:
            out.add(f"{prefix}{s}")
    return sorted(out)


def _capture_if_testing(envelope: dict[str, Any], full_rooms: list[str]) -> None:
    try:
        from flask import current_app, has_app_context

        if has_app_context() and current_app.config.get("LIVE_CAPTURE_EVENTS"):
            buf = current_app.config.setdefault("_LIVE_CAPTURED_EVENTS", [])
            buf.append({"envelope": envelope, "rooms": list(full_rooms)})
    except Exception:
        pass


def publish_live_event(
    event_type: str,
    *,
    entity: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    rooms: list[str] | set[str] | tuple[str, ...] | None = None,
    actor_id: int | None = None,
    env: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any] | None:
    """Публикует событие в Redis Pub/Sub (fail-open). Никогда не роняет HTTP-запрос."""
    live_env = env if env in VALID_ENVS else get_live_env()
    full_rooms = _normalize_rooms(rooms, live_env)
    if not full_rooms:
        return None

    envelope = build_envelope(
        event_type,
        env=live_env,
        actor_id=actor_id,
        entity=entity,
        payload=payload,
        event_id=event_id,
    )
    _capture_if_testing(envelope, full_rooms)

    wire = json.dumps(
        {"env": live_env, "rooms": full_rooms, "envelope": envelope},
        ensure_ascii=False,
        default=str,
    )

    redis_url = _resolve_redis_url()
    published_via_redis = False
    if redis_url:
        try:
            client = _get_redis_publisher(redis_url)
            channel = live_channel_for_env(live_env)
            client.publish(channel, wire)
            published_via_redis = True
        except Exception as exc:
            logger.warning("BooStudy Live Redis publish failed (%s): %s", event_type, exc)

    if not published_via_redis and _local_dispatchers:
        for fn in list(_local_dispatchers):
            try:
                fn(live_env, envelope, full_rooms)
            except Exception as exc:
                logger.debug("BooStudy Live local dispatch error: %s", exc)

    return envelope


def register_session_hooks(db_obj=None) -> None:
    """Идемпотентно вешает after_commit/after_rollback на класс Session SQLAlchemy (строго один раз)."""
    try:
        from sqlalchemy.orm import Session as SASession

        if getattr(SASession, _HOOKS_REGISTERED_ATTR, False):
            return

        @event.listens_for(SASession, "after_commit")
        def _flush_live_queue_after_commit(session):
            pending = session.info.pop(_QUEUE_KEY, None)
            if not pending:
                return
            for item in pending:
                try:
                    publish_live_event(**item)
                except Exception as exc:
                    logger.warning("BooStudy Live after_commit emit failed: %s", exc)

        @event.listens_for(SASession, "after_rollback")
        def _clear_live_queue_after_rollback(session):
            session.info.pop(_QUEUE_KEY, None)

        @event.listens_for(SASession, "after_soft_rollback")
        def _clear_live_queue_after_soft_rollback(session, previous_transaction):
            session.info.pop(_QUEUE_KEY, None)

        setattr(SASession, _HOOKS_REGISTERED_ATTR, True)
    except Exception as exc:
        logger.warning("Unable to register BooStudy Live SQLAlchemy hooks: %s", exc)


def enqueue_live_event(
    event_type: str,
    *,
    entity: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    rooms: list[str] | set[str] | tuple[str, ...] | None = None,
    actor_id: int | None = None,
    env: str | None = None,
) -> None:
    """Ставит событие в очередь до успешного db.session.commit(). При rollback событие сбрасывается."""
    try:
        from core.db_models import db

        register_session_hooks(db)
        live_env = env if env in VALID_ENVS else get_live_env()
        item = {
            "event_type": event_type,
            "entity": dict(entity) if isinstance(entity, dict) else None,
            "payload": dict(payload) if isinstance(payload, dict) else {},
            "rooms": list(rooms) if rooms else [],
            "actor_id": int(actor_id) if actor_id else None,
            "env": live_env,
        }
        queue = db.session.info.setdefault(_QUEUE_KEY, [])
        queue.append(item)
    except Exception as exc:
        logger.warning("BooStudy Live enqueue failed (%s): %s", event_type, exc)


def build_safe_lesson_payload(lesson: Any, *, audience: str = "student") -> dict[str, Any]:
    """Строит безопасный payload урока без утечки приватных заметок преподавателя."""
    lesson_date = getattr(lesson, "lesson_date", None)
    lesson_date_iso = None
    if lesson_date is not None:
        if getattr(lesson_date, "tzinfo", None) is None:
            lesson_date_iso = lesson_date.isoformat() + "+03:00"
        else:
            lesson_date_iso = lesson_date.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    student = getattr(lesson, "student", None)
    student_user_id = getattr(student, "user_id", None) if student is not None else None
    student_name = getattr(student, "name", None) if student is not None else None
    teacher = getattr(lesson, "teacher", None)
    teacher_name = None
    if teacher is not None:
        teacher_name = getattr(teacher, "full_name", None) or getattr(teacher, "username", None)

    data: dict[str, Any] = {
        "lesson_id": int(getattr(lesson, "lesson_id", 0) or 0),
        "student_id": int(lesson.student_id) if getattr(lesson, "student_id", None) else None,
        "student_user_id": int(student_user_id) if student_user_id else None,
        "student_name": student_name or "",
        "teacher_id": int(lesson.teacher_id) if getattr(lesson, "teacher_id", None) else None,
        "teacher_name": teacher_name or "",
        "topic": (getattr(lesson, "topic", None) or "").strip(),
        "lesson_date": lesson_date_iso,
        "duration": int(getattr(lesson, "duration", 60) or 60),
        "status": str(getattr(lesson, "status", "planned") or "planned"),
        "lesson_type": str(getattr(lesson, "lesson_type", "regular") or "regular"),
        "lesson_format": getattr(lesson, "lesson_format", None),
        "subject": getattr(lesson, "subject", None),
        "is_rescheduled": bool(getattr(lesson, "is_rescheduled", False)),
        "balance_deducted": bool(getattr(lesson, "balance_deducted", False)),
        "recurring_slot_id": getattr(lesson, "recurring_slot_id", None),
    }

    if audience == "teacher":
        data["has_notes"] = bool((getattr(lesson, "notes", None) or "").strip())

    return data


def _resolve_family_parents(student_user_id: int | None) -> list[int]:
    if not student_user_id:
        return []
    try:
        from core.db_models import FamilyTie

        rows = (
            FamilyTie.query.with_entities(FamilyTie.parent_id)
            .filter_by(student_id=int(student_user_id), is_confirmed=True)
            .all()
        )
        return sorted({int(r[0]) for r in rows if r and r[0]})
    except Exception:
        return []


def targets_for_student(student: Any, *, include_roles: tuple[str, ...] = ("creator",)) -> list[str]:
    """Собирает комнаты для событий баланса/ученика: сам ученик, его родители и наблюдатели."""
    rooms: set[str] = set()
    if student is None:
        return []
    student_user_id = getattr(student, "user_id", None)
    if student_user_id:
        uid = int(student_user_id)
        rooms.add(f"user:{uid}")
        rooms.add(f"family_of:{uid}")
        for pid in _resolve_family_parents(uid):
            rooms.add(f"user:{pid}")
    for role in include_roles:
        if role:
            rooms.add(f"role:{role}")
    return sorted(rooms)


def targets_for_lesson(
    lesson: Any,
    *,
    extra_user_ids: list[int] | set[int] | None = None,
    include_creator: bool = True,
) -> list[str]:
    """Собирает адресные комнаты для урока: преподаватель, ученик(и), родители (FamilyTie), creator."""
    rooms: set[str] = set()
    if lesson is None:
        return []

    teacher_id = getattr(lesson, "teacher_id", None)
    if teacher_id:
        rooms.add(f"user:{int(teacher_id)}")

    student_user_ids: set[int] = set()
    student = getattr(lesson, "student", None)
    if student is None and getattr(lesson, "student_id", None):
        try:
            from core.db_models import Student

            student = Student.query.get(int(lesson.student_id))
        except Exception:
            student = None

    if student is not None:
        if getattr(student, "user_id", None):
            student_user_ids.add(int(student.user_id))
        if getattr(student, "mentor_id", None):
            rooms.add(f"user:{int(student.mentor_id)}")

    # Если у урока указана группа (будущая/текущая поддержка групповых уроков)
    group_id = getattr(lesson, "group_id", None)
    if group_id:
        try:
            from core.db_models import GroupStudent, Student as StudentModel

            gs_rows = (
                GroupStudent.query.filter_by(group_id=int(group_id))
                .join(StudentModel, StudentModel.student_id == GroupStudent.student_id)
                .with_entities(StudentModel.user_id)
                .all()
            )
            for row in gs_rows:
                if row and row[0]:
                    student_user_ids.add(int(row[0]))
        except Exception:
            pass

    for suid in student_user_ids:
        rooms.add(f"user:{suid}")
        rooms.add(f"family_of:{suid}")
        for pid in _resolve_family_parents(suid):
            rooms.add(f"user:{pid}")

    if extra_user_ids:
        for euid in extra_user_ids:
            if euid:
                rooms.add(f"user:{int(euid)}")

    if include_creator:
        rooms.add("role:creator")

    return sorted(rooms)


def emit_lesson_event(
    event_type: str,
    lesson: Any,
    *,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    extra_user_ids: list[int] | set[int] | None = None,
    defer_to_commit: bool = True,
    rooms_override: list[str] | None = None,
    payload_override: dict[str, Any] | None = None,
) -> None:
    """Удобный helper для публикации безопасного события расписания после commit."""
    try:
        if payload_override is not None:
            payload = dict(payload_override)
            lesson_id = int(payload.get("lesson_id") or 0)
        else:
            payload = build_safe_lesson_payload(lesson, audience="student")
            lesson_id = int(payload.get("lesson_id") or 0)
        if extra_payload:
            payload.update(extra_payload)

        rooms = rooms_override if rooms_override is not None else targets_for_lesson(lesson, extra_user_ids=extra_user_ids)
        if not rooms:
            return

        entity = {"kind": "lesson", "id": lesson_id}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_lesson_event failed (%s): %s", event_type, exc)


def emit_balance_updated(
    student: Any,
    *,
    before: int,
    after: int,
    reason: str = "manual_update",
    actor_id: int | None = None,
    lesson_id: int | None = None,
    source_balance: str = "student_manual",
    defer_to_commit: bool = True,
) -> None:
    """Публикует событие balance.updated для ученика, его родителей и преподавателя."""
    try:
        if student is None:
            return
        rooms = set(targets_for_student(student))
        if getattr(student, "mentor_id", None):
            rooms.add(f"user:{int(student.mentor_id)}")
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")
        payload = {
            "student_id": int(student.student_id),
            "student_user_id": int(student.user_id) if getattr(student, "user_id", None) else None,
            "student_name": getattr(student, "name", "") or "",
            "before": int(before),
            "after": int(after),
            "delta": int(after) - int(before),
            "reason": str(reason)[:80],
            "source_balance": str(source_balance)[:50],
            "lesson_id": int(lesson_id) if lesson_id else None,
        }
        entity = {"kind": "student_balance", "id": int(student.student_id)}
        if defer_to_commit:
            enqueue_live_event("balance.updated", entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event("balance.updated", entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_balance_updated failed: %s", exc)


def emit_notification_created(
    user_id: int,
    *,
    notification_id: int | None = None,
    kind: str = "info",
    title: str = "",
    body: str | None = None,
    link_url: str | None = None,
    actor_id: int | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует событие notification.created строго в комнату получателя user:<id>."""
    try:
        uid = int(user_id or 0)
        if uid <= 0:
            return
        payload = {
            "notification_id": int(notification_id) if notification_id else None,
            "kind": str(kind)[:60],
            "title": str(title)[:180],
            "body": (str(body)[:300] if body else ""),
            "link_url": (str(link_url)[:300] if link_url else None),
        }
        entity = {"kind": "notification", "id": int(notification_id) if notification_id else uid}
        if defer_to_commit:
            enqueue_live_event("notification.created", entity=entity, payload=payload, rooms=[f"user:{uid}"], actor_id=actor_id)
        else:
            publish_live_event("notification.created", entity=entity, payload=payload, rooms=[f"user:{uid}"], actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_notification_created failed: %s", exc)


# ---------------------------------------------------------------------------
# Stage 2 (v3.38.0): Assignments, Submissions, Grading & Family Comments
# ---------------------------------------------------------------------------

def _iso_dt(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if getattr(value, "tzinfo", None) is None:
            return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        return None


def _assignment_tasks_count(assignment: Any) -> int:
    try:
        tasks = getattr(assignment, "tasks", None)
        if tasks is not None:
            return int(len(tasks))
    except Exception:
        pass
    return 0


def build_safe_assignment_payload(
    assignment: Any,
    *,
    audience: str = "student",
    submission: Any | None = None,
) -> dict[str, Any]:
    """Безопасный summary работы: БЕЗ условий задач, ответов/ключей и приватных заметок."""
    hide_before_start = bool(getattr(assignment, "hide_before_start", True))
    sub_status = str(getattr(submission, "status", "") or "").upper() if submission is not None else ""
    conditions_hidden = bool(
        audience != "teacher"
        and hide_before_start
        and sub_status in ("", "ASSIGNED", "NOT_STARTED")
    )
    data: dict[str, Any] = {
        "assignment_id": int(getattr(assignment, "assignment_id", 0) or 0),
        "title": (getattr(assignment, "title", None) or "Работа").strip(),
        "assignment_type": str(getattr(assignment, "assignment_type", "homework") or "homework"),
        "deadline": _iso_dt(getattr(assignment, "deadline", None)),
        "hide_before_start": hide_before_start,
        "hide_condition_until_start": hide_before_start,
        "conditions_hidden": conditions_hidden,
        "time_limit_minutes": getattr(assignment, "time_limit_minutes", None),
        "time_limit_strict": bool(getattr(assignment, "time_limit_strict", False)),
        "max_attempts_default": int(getattr(assignment, "max_attempts_default", 1) or 1),
        "is_active": bool(getattr(assignment, "is_active", True)),
        "is_archived": not bool(getattr(assignment, "is_active", True)),
        "created_by_id": int(assignment.created_by_id) if getattr(assignment, "created_by_id", None) else None,
        "tasks_count": _assignment_tasks_count(assignment),
    }
    if submission is not None:
        data["submission_id"] = int(getattr(submission, "submission_id", 0) or 0)
        data["submission_status"] = sub_status or "ASSIGNED"
    return data


def build_safe_submission_payload(
    submission: Any,
    *,
    audience: str = "student",
    assignment: Any | None = None,
    include_grade_details: bool | None = None,
) -> dict[str, Any]:
    """Безопасный summary сдачи: черновые оценки НЕ утекают ученику/родителю до завершения проверки."""
    asgn = assignment if assignment is not None else getattr(submission, "assignment", None)
    status = str(getattr(submission, "status", "ASSIGNED") or "ASSIGNED").upper()
    hide_before_start = bool(getattr(asgn, "hide_before_start", True)) if asgn is not None else False
    conditions_hidden = bool(
        audience != "teacher"
        and hide_before_start
        and status in ("ASSIGNED", "NOT_STARTED")
    )
    student = getattr(submission, "student", None)
    if student is None and getattr(submission, "student_id", None):
        try:
            from core.db_models import Student

            student = Student.query.get(int(submission.student_id))
        except Exception:
            student = None

    finalized_for_family = status in ("GRADED", "RETURNED", "PUBLISHED") or bool(
        getattr(submission, "results_published_at", None)
    )
    if include_grade_details is None:
        expose_grade = audience == "teacher" or finalized_for_family
    else:
        expose_grade = bool(include_grade_details) and (audience == "teacher" or finalized_for_family)

    data: dict[str, Any] = {
        "submission_id": int(getattr(submission, "submission_id", 0) or 0),
        "assignment_id": int(getattr(submission, "assignment_id", 0) or 0),
        "assignment_title": ((getattr(asgn, "title", None) if asgn is not None else None) or "Работа").strip(),
        "assignment_type": str((getattr(asgn, "assignment_type", "homework") if asgn is not None else "homework") or "homework"),
        "deadline": _iso_dt(getattr(asgn, "deadline", None)) if asgn is not None else None,
        "hide_before_start": hide_before_start,
        "hide_condition_until_start": hide_before_start,
        "conditions_hidden": conditions_hidden,
        "student_id": int(submission.student_id) if getattr(submission, "student_id", None) else None,
        "student_user_id": int(student.user_id) if student is not None and getattr(student, "user_id", None) else None,
        "student_name": (getattr(student, "name", "") or "") if student is not None else "",
        "status": status,
        "started_at": _iso_dt(getattr(submission, "started_at", None)),
        "submitted_at": _iso_dt(getattr(submission, "submitted_at", None)),
        "graded_at": _iso_dt(getattr(submission, "graded_at", None)),
        "results_published_at": _iso_dt(getattr(submission, "results_published_at", None)),
        "is_late": bool(getattr(submission, "is_late", False)),
        "attempt_number": int(getattr(submission, "attempt_number", 1) or 1),
        "max_score": getattr(submission, "max_score", None) if expose_grade else None,
        "total_score": getattr(submission, "total_score", None) if expose_grade else None,
        "percentage": getattr(submission, "percentage", None) if expose_grade else None,
    }
    if audience == "teacher":
        data["teacher_feedback_preview"] = (getattr(submission, "teacher_feedback", None) or "")[:240]
    elif finalized_for_family:
        # Только итоговый опубликованный комментарий (НЕ приватные заметки).
        tf = (getattr(submission, "teacher_feedback", None) or "").strip()
        if tf:
            data["teacher_feedback"] = tf[:500]
    return data


def targets_for_assignment(
    assignment: Any,
    *,
    extra_user_ids: list[int] | set[int] | None = None,
    include_creator: bool = True,
) -> list[str]:
    """Адресные комнаты для работы: владелец/преподаватель, назначенные ученики, их родители (FamilyTie), creator."""
    rooms: set[str] = set()
    if assignment is None:
        return []
    owner_id = getattr(assignment, "created_by_id", None)
    if owner_id:
        rooms.add(f"user:{int(owner_id)}")

    try:
        submissions = list(getattr(assignment, "submissions", None) or [])
    except Exception:
        submissions = []

    if not submissions and getattr(assignment, "assignment_id", None):
        try:
            from core.db_models import Submission

            submissions = Submission.query.filter_by(assignment_id=int(assignment.assignment_id)).all()
        except Exception:
            submissions = []

    student_user_ids: set[int] = set()
    for sub in submissions:
        student = getattr(sub, "student", None)
        if student is None and getattr(sub, "student_id", None):
            try:
                from core.db_models import Student

                student = Student.query.get(int(sub.student_id))
            except Exception:
                student = None
        if student is not None:
            if getattr(student, "user_id", None):
                student_user_ids.add(int(student.user_id))
            if getattr(student, "mentor_id", None):
                rooms.add(f"user:{int(student.mentor_id)}")

    for suid in student_user_ids:
        rooms.add(f"user:{suid}")
        rooms.add(f"family_of:{suid}")
        for pid in _resolve_family_parents(suid):
            rooms.add(f"user:{pid}")

    if extra_user_ids:
        for euid in extra_user_ids:
            if euid:
                rooms.add(f"user:{int(euid)}")

    if include_creator:
        rooms.add("role:creator")

    return sorted(rooms)


def targets_for_submission(
    submission: Any,
    *,
    assignment: Any | None = None,
    extra_user_ids: list[int] | set[int] | None = None,
    include_creator: bool = True,
    teacher_only: bool = False,
) -> list[str]:
    """Адресные комнаты для сдачи работы. При teacher_only=True — строго без ученика и родителей."""
    rooms: set[str] = set()
    if submission is None:
        return []
    asgn = assignment if assignment is not None else getattr(submission, "assignment", None)
    if asgn is not None and getattr(asgn, "created_by_id", None):
        rooms.add(f"user:{int(asgn.created_by_id)}")

    student = getattr(submission, "student", None)
    if student is None and getattr(submission, "student_id", None):
        try:
            from core.db_models import Student

            student = Student.query.get(int(submission.student_id))
        except Exception:
            student = None

    if student is not None:
        if getattr(student, "mentor_id", None):
            rooms.add(f"user:{int(student.mentor_id)}")
        if not teacher_only and getattr(student, "user_id", None):
            suid = int(student.user_id)
            rooms.add(f"user:{suid}")
            rooms.add(f"family_of:{suid}")
            for pid in _resolve_family_parents(suid):
                rooms.add(f"user:{pid}")

    if extra_user_ids:
        for euid in extra_user_ids:
            if euid:
                rooms.add(f"user:{int(euid)}")

    if include_creator:
        rooms.add("role:creator")

    return sorted(rooms)


def emit_assignment_event(
    event_type: str,
    assignment: Any,
    *,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    rooms_override: list[str] | None = None,
    submission: Any | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует безопасное событие работы (assignment.*) строго после commit."""
    try:
        payload = build_safe_assignment_payload(assignment, audience="student", submission=submission)
        if extra_payload:
            payload.update(extra_payload)
        rooms = rooms_override if rooms_override is not None else targets_for_assignment(assignment)
        if not rooms:
            return
        entity = {"kind": "assignment", "id": int(payload.get("assignment_id") or 0)}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_assignment_event failed (%s): %s", event_type, exc)


def emit_submission_event(
    event_type: str,
    submission: Any,
    *,
    assignment: Any | None = None,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    rooms_override: list[str] | None = None,
    teacher_only: bool = False,
    defer_to_commit: bool = True,
) -> None:
    """Публикует безопасное событие сдачи/проверки (submission.*) строго после commit."""
    try:
        audience = "teacher" if teacher_only else "student"
        payload = build_safe_submission_payload(submission, audience=audience, assignment=assignment)
        if extra_payload:
            payload.update(extra_payload)
        rooms = (
            rooms_override
            if rooms_override is not None
            else targets_for_submission(submission, assignment=assignment, teacher_only=teacher_only)
        )
        if not rooms:
            return
        entity = {"kind": "submission", "id": int(payload.get("submission_id") or 0)}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_submission_event failed (%s): %s", event_type, exc)


def emit_submission_comment_event(
    submission: Any | None = None,
    *,
    comment_id: int | None = None,
    student: Any | None = None,
    assignment: Any | None = None,
    author_id: int | None = None,
    author_name: str = "",
    author_role: str = "",
    text: str = "",
    assignment_task_id: int | None = None,
    is_family: bool = False,
    teacher_only: bool = False,
    defer_to_commit: bool = True,
) -> None:
    """Публикует submission.comment_added (комментарий к работе или комментарий для семьи)."""
    try:
        if teacher_only:
            rooms = targets_for_submission(submission, assignment=assignment, teacher_only=True) if submission is not None else (
                [f"user:{int(author_id)}", "role:creator"] if author_id else ["role:creator"]
            )
        elif is_family and student is not None:
            rset = set(targets_for_student(student))
            if getattr(student, "mentor_id", None):
                rset.add(f"user:{int(student.mentor_id)}")
            if author_id:
                rset.add(f"user:{int(author_id)}")
            rooms = sorted(rset)
        else:
            rooms = targets_for_submission(submission, assignment=assignment, teacher_only=False) if submission is not None else []
        if not rooms:
            return

        payload: dict[str, Any] = {
            "comment_id": int(comment_id) if comment_id else None,
            "submission_id": int(submission.submission_id) if submission is not None and getattr(submission, "submission_id", None) else None,
            "assignment_id": int(submission.assignment_id) if submission is not None and getattr(submission, "assignment_id", None) else None,
            "assignment_task_id": int(assignment_task_id) if assignment_task_id else None,
            "student_id": int(student.student_id) if student is not None and getattr(student, "student_id", None) else (
                int(submission.student_id) if submission is not None and getattr(submission, "student_id", None) else None
            ),
            "author_id": int(author_id) if author_id else None,
            "author_name": str(author_name or "")[:120],
            "author_role": str(author_role or "")[:40],
            "text_preview": str(text or "").strip()[:300],
            "is_family": bool(is_family),
            "teacher_only": bool(teacher_only),
        }
        entity_kind = "family_comment" if is_family else "submission_comment"
        entity_id = int(comment_id or payload.get("submission_id") or payload.get("student_id") or 0)
        entity = {"kind": entity_kind, "id": entity_id}
        if defer_to_commit:
            enqueue_live_event("submission.comment_added", entity=entity, payload=payload, rooms=rooms, actor_id=author_id)
        else:
            publish_live_event("submission.comment_added", entity=entity, payload=payload, rooms=rooms, actor_id=author_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_submission_comment_event failed: %s", exc)


# ---------------------------------------------------------------------------
# Stage 3 (v3.39.0): Students/Groups, Library/Files, Theory, Family, Task Bank
# ---------------------------------------------------------------------------

def _resolve_teacher_student_user_ids(teacher_user_id: int | None) -> set[int]:
    """Возвращает user_id всех активных учеников конкретного преподавателя (mentor + Enrollment)."""
    uids: set[int] = set()
    if not teacher_user_id:
        return uids
    tid = int(teacher_user_id)
    try:
        from core.db_models import Enrollment, Student

        for row in Student.query.with_entities(Student.user_id).filter_by(mentor_id=tid).all():
            if row and row[0]:
                uids.add(int(row[0]))
        for row in (
            Enrollment.query.with_entities(Enrollment.student_id)
            .filter(Enrollment.tutor_id == tid, Enrollment.status != "archived")
            .all()
        ):
            if row and row[0]:
                st = Student.query.get(int(row[0]))
                if st is not None and getattr(st, "user_id", None):
                    uids.add(int(st.user_id))
                else:
                    uids.add(int(row[0]))
    except Exception:
        pass
    return uids


def _resolve_course_enrolled_user_ids(course_id: int | None) -> set[int]:
    """Возвращает user_id учеников с активным доступом к курсу (StudentCourseEnrollment.is_active=True)."""
    uids: set[int] = set()
    if not course_id:
        return uids
    try:
        from core.db_models import Student, StudentCourseEnrollment

        rows = (
            StudentCourseEnrollment.query.filter_by(course_id=int(course_id), is_active=True)
            .join(Student, Student.student_id == StudentCourseEnrollment.student_id)
            .with_entities(Student.user_id)
            .all()
        )
        for row in rows:
            if row and row[0]:
                uids.add(int(row[0]))
    except Exception:
        pass
    return uids


def emit_student_event(
    event_type: str,
    student: Any | None = None,
    *,
    student_id: int | None = None,
    student_user_id: int | None = None,
    student_name: str = "",
    mentor_id: int | None = None,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    include_student: bool = True,
    defer_to_commit: bool = True,
) -> None:
    """Публикует student.created / student.updated / student.deleted / student.group_updated строго после commit."""
    try:
        sid = int(student_id or getattr(student, "student_id", 0) or 0)
        suid = int(student_user_id or getattr(student, "user_id", 0) or 0) or None
        mid = int(mentor_id or getattr(student, "mentor_id", 0) or 0) or None
        sname = str(student_name or getattr(student, "name", "") or "").strip()

        rooms: set[str] = {"role:creator"}
        if mid:
            rooms.add(f"user:{mid}")
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")
        if include_student and suid:
            rooms.add(f"user:{suid}")
            rooms.add(f"family_of:{suid}")
            for pid in _resolve_family_parents(suid):
                rooms.add(f"user:{pid}")

        payload: dict[str, Any] = {
            "student_id": sid or None,
            "student_user_id": suid,
            "student_name": sname[:160],
            "mentor_id": mid,
        }
        if extra_payload:
            payload.update(extra_payload)
        entity = {"kind": "student", "id": sid or (suid or 0)}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_student_event failed (%s): %s", event_type, exc)


def emit_file_event(
    event_type: str,
    *,
    file_id: int | None = None,
    title: str = "",
    category: str = "materials",
    teacher_id: int | None = None,
    is_visible_to_students: bool = False,
    was_visible_to_students: bool = False,
    target_student: Any | None = None,
    target_student_user_id: int | None = None,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует file.uploaded / file.updated / file.deleted / file.shared_to_student.

    Приватный файл преподавателя (is_visible_to_students=False) и файл, выданный
    конкретному ученику, НИКОГДА не рассылаются чужим ученикам.
    """
    try:
        rooms: set[str] = {"role:creator"}
        if teacher_id:
            rooms.add(f"user:{int(teacher_id)}")
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")

        target_suid = int(target_student_user_id or getattr(target_student, "user_id", 0) or 0) or None
        target_sid = int(getattr(target_student, "student_id", 0) or 0) or None

        if event_type == "file.shared_to_student" or target_suid is not None:
            if target_suid:
                rooms.add(f"user:{target_suid}")
                rooms.add(f"family_of:{target_suid}")
                for pid in _resolve_family_parents(target_suid):
                    rooms.add(f"user:{pid}")
            if target_student is not None and getattr(target_student, "mentor_id", None):
                rooms.add(f"user:{int(target_student.mentor_id)}")
        elif is_visible_to_students or was_visible_to_students:
            student_uids = _resolve_teacher_student_user_ids(teacher_id)
            for suid in student_uids:
                rooms.add(f"user:{suid}")
                rooms.add(f"family_of:{suid}")
                for pid in _resolve_family_parents(suid):
                    rooms.add(f"user:{pid}")

        payload: dict[str, Any] = {
            "file_id": int(file_id) if file_id else None,
            "title": str(title or "Материал").strip()[:200],
            "category": str(category or "materials")[:40],
            "teacher_id": int(teacher_id) if teacher_id else None,
            "is_visible_to_students": bool(is_visible_to_students),
            "target_student_id": target_sid,
            "target_student_user_id": target_suid,
        }
        if extra_payload:
            payload.update(extra_payload)
        entity = {"kind": "file", "id": int(file_id or 0)}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_file_event failed (%s): %s", event_type, exc)


def emit_theory_event(
    event_type: str,
    *,
    course_id: int | None = None,
    module_id: int | None = None,
    block_id: int | None = None,
    title: str = "",
    is_active: bool | None = None,
    student: Any | None = None,
    student_id: int | None = None,
    student_user_id: int | None = None,
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует theory.course_updated / module_updated / article_updated / access_changed.

    Закрытые/чужие курсы и черновики не утекают не-подписанным ученикам.
    """
    try:
        rooms: set[str] = {"role:creator"}
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")

        sid = int(student_id or getattr(student, "student_id", 0) or 0) or None
        suid = int(student_user_id or getattr(student, "user_id", 0) or 0) or None

        if event_type == "theory.access_changed":
            if suid:
                rooms.add(f"user:{suid}")
                rooms.add(f"family_of:{suid}")
                for pid in _resolve_family_parents(suid):
                    rooms.add(f"user:{pid}")
            if student is not None and getattr(student, "mentor_id", None):
                rooms.add(f"user:{int(student.mentor_id)}")
        else:
            rooms.add("role:tutor")
            rooms.add("role:admin")
            for esuid in _resolve_course_enrolled_user_ids(course_id):
                rooms.add(f"user:{esuid}")

        payload: dict[str, Any] = {
            "course_id": int(course_id) if course_id else None,
            "module_id": int(module_id) if module_id else None,
            "block_id": int(block_id) if block_id else None,
            "title": str(title or "").strip()[:200],
            "is_active": is_active,
            "student_id": sid,
            "student_user_id": suid,
        }
        if extra_payload:
            payload.update(extra_payload)
        entity_id = int(block_id or module_id or course_id or sid or 0)
        entity = {"kind": "theory", "id": entity_id}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_theory_event failed (%s): %s", event_type, exc)


def emit_family_event(
    event_type: str,
    *,
    parent_id: int,
    student_user_id: int,
    student_name: str = "",
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует family.tie_created / family.tie_removed для родителя, ученика и наблюдателей."""
    try:
        pid = int(parent_id or 0)
        suid = int(student_user_id or 0)
        rooms: set[str] = {"role:creator"}
        if pid:
            rooms.add(f"user:{pid}")
        if suid:
            rooms.add(f"user:{suid}")
            rooms.add(f"family_of:{suid}")
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")
        payload: dict[str, Any] = {
            "parent_id": pid or None,
            "student_user_id": suid or None,
            "student_name": str(student_name or "").strip()[:160],
        }
        if extra_payload:
            payload.update(extra_payload)
        entity = {"kind": "family_tie", "id": suid or pid}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_family_event failed (%s): %s", event_type, exc)


def emit_task_bank_event(
    event_type: str,
    *,
    task_id: int | None = None,
    task_number: int | None = None,
    title: str = "",
    actor_id: int | None = None,
    extra_payload: dict[str, Any] | None = None,
    defer_to_commit: bool = True,
) -> None:
    """Публикует task_bank.task_created / task_updated / task_deleted строго для staff-ролей."""
    try:
        rooms: set[str] = {"role:creator", "role:admin", "role:tutor"}
        if actor_id:
            rooms.add(f"user:{int(actor_id)}")
        payload: dict[str, Any] = {
            "task_id": int(task_id) if task_id else None,
            "task_number": int(task_number) if task_number else None,
            "title": str(title or "").strip()[:200],
        }
        if extra_payload:
            payload.update(extra_payload)
        entity = {"kind": "task_bank", "id": int(task_id or 0)}
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=payload, rooms=sorted(rooms), actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_task_bank_event failed (%s): %s", event_type, exc)


# ---------------------------------------------------------------------------
# Stage 4 (v3.40.0): Auth force-logout / role-changed, Admin v2 & QA Center
# ---------------------------------------------------------------------------

ADMIN_LIVE_ROOMS = ("role:creator", "role:chief_admin", "role:admin")
QA_LIVE_ROOMS = ("role:creator", "role:chief_admin", "role:admin", "role:chief_tester", "role:tester")
_SENSITIVE_KEYS = frozenset({
    "password", "password_hash", "temp_password", "token", "secret",
    "secret_key", "csrf_token", "api_key", "authorization", "cookie",
    "session_id", "reset_token", "access_token", "refresh_token",
})


def _sanitize_live_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    clean: dict[str, Any] = {}
    for k, v in payload.items():
        lk = str(k or "").strip().lower()
        if lk in _SENSITIVE_KEYS or lk.endswith(("_password", "_secret", "_token", "_hash")):
            continue
        if isinstance(v, dict):
            clean[k] = _sanitize_live_payload(v)
        elif isinstance(v, (str, int, float, bool)) or v is None:
            clean[k] = v[:300] if isinstance(v, str) else v
        elif isinstance(v, list):
            clean[k] = [
                (_sanitize_live_payload(x) if isinstance(x, dict) else (x[:160] if isinstance(x, str) else x))
                for x in v[:40]
                if isinstance(x, (str, int, float, bool, dict)) or x is None
            ]
    return clean


def emit_auth_force_logout(
    user_id: int,
    *,
    reason: str = "banned",
    message: str | None = None,
    actor_id: int | None = None,
    defer_to_commit: bool = False,
) -> None:
    """Мгновенный отзыв сессии/бан: строго в личную комнату <env>:user:<target_uid>."""
    try:
        uid = int(user_id or 0)
        if uid <= 0:
            return
        payload: dict[str, Any] = {
            "user_id": uid,
            "reason": str(reason or "banned")[:64],
            "message": str(message or "Доступ к аккаунту приостановлен")[:200],
        }
        entity = {"kind": "user", "id": uid}
        rooms = [f"user:{uid}"]
        if defer_to_commit:
            enqueue_live_event("auth.force_logout", entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event("auth.force_logout", entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_auth_force_logout failed: %s", exc)


def emit_auth_role_changed(
    user_id: int,
    *,
    old_role: str = "",
    new_role: str = "",
    actor_id: int | None = None,
    defer_to_commit: bool = False,
) -> None:
    """Мгновенное уведомление об обновлении роли/прав доступа пользователя."""
    try:
        uid = int(user_id or 0)
        if uid <= 0:
            return
        payload: dict[str, Any] = {
            "user_id": uid,
            "old_role": str(old_role or "")[:40],
            "new_role": str(new_role or "")[:40],
            "message": "Права доступа обновлены",
        }
        entity = {"kind": "user", "id": uid}
        rooms = [f"user:{uid}"]
        if defer_to_commit:
            enqueue_live_event("auth.role_changed", entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event("auth.role_changed", entity=entity, payload=payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_auth_role_changed failed: %s", exc)


def emit_admin_event(
    event_type: str,
    *,
    entity_kind: str = "admin",
    entity_id: int | str | None = None,
    payload: dict[str, Any] | None = None,
    actor_id: int | None = None,
    defer_to_commit: bool = False,
) -> None:
    """Публикует admin.* строго для role:creator, role:chief_admin, role:admin без утечки секретов."""
    try:
        safe_payload = _sanitize_live_payload(payload)
        entity: dict[str, Any] = {"kind": str(entity_kind or "admin")}
        if entity_id is not None:
            entity["id"] = entity_id
        rooms = list(ADMIN_LIVE_ROOMS)
        if defer_to_commit:
            enqueue_live_event(event_type, entity=entity, payload=safe_payload, rooms=rooms, actor_id=actor_id)
        else:
            publish_live_event(event_type, entity=entity, payload=safe_payload, rooms=rooms, actor_id=actor_id)
    except Exception as exc:
        logger.warning("BooStudy Live emit_admin_event failed (%s): %s", event_type, exc)


def emit_admin_user_banned_cascade(
    user: Any,
    *,
    is_active: bool = False,
    reason: str = "banned",
    actor_id: int | None = None,
) -> None:
    """Полный каскад бана/разбана после db.session.commit():
    - при бане: auth.force_logout целевому пользователю;
    - admin.user_banned / admin.user_updated админам;
    - student.updated преподавателю(ям) ученика, чтобы он сразу исчез/обновился в /students.
    """
    try:
        uid = int(getattr(user, "id", 0) or 0)
        if uid <= 0:
            return
        uname = str(getattr(user, "username", "") or "")
        role = str(getattr(user, "role", "") or "")
        full_name = str(getattr(user, "full_name", "") or uname)
        if not is_active:
            emit_auth_force_logout(uid, reason=reason, actor_id=actor_id, defer_to_commit=False)
            emit_admin_event(
                "admin.user_banned",
                entity_kind="user",
                entity_id=uid,
                payload={"user_id": uid, "username": uname, "role": role, "full_name": full_name, "is_active": False, "reason": reason},
                actor_id=actor_id,
                defer_to_commit=False,
            )
        else:
            emit_admin_event(
                "admin.user_updated",
                entity_kind="user",
                entity_id=uid,
                payload={"user_id": uid, "username": uname, "role": role, "full_name": full_name, "is_active": True},
                actor_id=actor_id,
                defer_to_commit=False,
            )

        # Если это ученик — уведомим преподавателя(ей) через student.updated / student.deleted
        try:
            from app.models import Enrollment, Student

            st = Student.query.filter_by(user_id=uid).first()
            teacher_ids: set[int] = set()
            for enr in Enrollment.query.with_entities(Enrollment.tutor_id).filter_by(student_id=uid).all():
                if enr and enr[0]:
                    teacher_ids.add(int(enr[0]))
            if st is not None or role == "student":
                rooms: set[str] = {"role:creator"}
                for tid in teacher_ids:
                    rooms.add(f"user:{tid}")
                ev_type = "student.updated" if is_active else "student.deleted"
                payload = {
                    "student_id": int(getattr(st, "student_id", 0) or 0) or None,
                    "student_user_id": uid,
                    "name": str(getattr(st, "name", "") or full_name)[:160],
                    "is_active": bool(is_active),
                    "reason": "banned" if not is_active else "restored",
                }
                publish_live_event(
                    ev_type,
                    entity={"kind": "student", "id": int(getattr(st, "student_id", 0) or uid)},
                    payload=payload,
                    rooms=sorted(rooms),
                    actor_id=actor_id,
                )
        except Exception as exc:
            logger.debug("student cascade on ban skipped: %s", exc)
    except Exception as exc:
        logger.warning("BooStudy Live emit_admin_user_banned_cascade failed: %s", exc)


def emit_qa_event(
    event_type: str,
    *,
    entity_kind: str = "qa",
    entity_id: int | str | None = None,
    payload: dict[str, Any] | None = None,
    actor_id: int | None = None,
    target_envs: tuple[str, ...] | None = None,
    defer_to_commit: bool = False,
) -> None:
    """Публикует qa.* СТРОГО в QA-комнаты (creator, chief_admin, admin, chief_tester, tester).

    Для QA-bridge (prod <-> sandbox) в production/sandbox автоматически доставляет событие
    в ОБА окружения (`prod` и `sandbox`) исключительно в QA-комнаты без смешивания
    обычных пользовательских комнат.
    """
    try:
        safe_payload = _sanitize_live_payload(payload)
        entity: dict[str, Any] = {"kind": str(entity_kind or "qa")}
        if entity_id is not None:
            entity["id"] = entity_id

        if target_envs is not None:
            envs = tuple(e for e in target_envs if e in VALID_ENVS)
        else:
            cur = get_live_env()
            if cur in ("prod", "sandbox"):
                envs = ("prod", "sandbox")
            else:
                envs = (cur,)

        rooms = list(QA_LIVE_ROOMS)
        for ev_env in envs:
            if defer_to_commit:
                enqueue_live_event(event_type, entity=entity, payload=safe_payload, rooms=rooms, actor_id=actor_id, env=ev_env)
            else:
                publish_live_event(event_type, entity=entity, payload=safe_payload, rooms=rooms, actor_id=actor_id, env=ev_env)
    except Exception as exc:
        logger.warning("BooStudy Live emit_qa_event failed (%s): %s", event_type, exc)
