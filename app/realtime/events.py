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
